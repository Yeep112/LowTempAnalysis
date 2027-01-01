"""量測引擎：唯一持有儀器的程式。介面（控制台、之後的 LowTempAnalysis 量測頁）只透過 127.0.0.1 的連線送指令。

- 同一台電腦同時只能有一個引擎（`engine.json` 記 pid；那個 pid 還活著就不開第二個）——IVVI 在序列埠，一次只能一個程式開。
- 每個輸出一律：上限檢查 → 斜坡（每 0.1 秒最多走 rate×0.1）。一次只做一件事；做的中途可以「停止這次」或「安全停止」。
- 讀寫儀器出錯（沒回應…）→ 自動安全收尾，狀態寫原因。
- 連線：127.0.0.1、隨機 port、每次啟動新的隨機金鑰（存在 engine.json，只有這個使用者讀得到）；一行 JSON 一個指令。
"""
from __future__ import annotations

import json
import math
import os
import secrets
import socketserver
import threading
import time
from collections import deque

from . import backend as B
from . import config as C
from . import paths as P
from . import ranges as R
from . import safety as S
from . import sweep as SW
from ..core import receivemark as RM

INFO = "engine.json"


class TempNotReady(RuntimeError):
    """等不到要的溫度：這一個不量（不在錯的溫度量），排隊停在這裡（v2.169.0）。"""


class EngineBusy(RuntimeError):
    pass


def info_path():
    return P.path(INFO)


def read_info():
    try:
        with open(info_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def running_info():
    """還活著的引擎的連線資訊；沒有 → None。"""
    d = read_info()
    if d and RM.pid_alive(d.get("pid")):
        return d
    return None


class Engine:
    def __init__(self, cfg, backend, mode, sleep=time.sleep, dt=S.DT):
        self.cfg, self.bk, self.mode = cfg, backend, mode
        self.sleep, self.dt = sleep, dt
        self.values = {}
        self.readings = {}
        self.job = None              # {"name", "target", "start", "t0", "steps", "done"}
        self.state = "idle"          # idle／ramping／measuring／stopping／error
        self.data = None             # v2.89.0：這次（或上一次）1D 量測的點：{"x", "ys", "xname", …}
        self.result = None           # 上一次量完的：{"db", "run_id", "name", "points", "aborted"}
        self.data_lock = threading.Lock()
        self.queue = []              # v2.92.0：排隊 [{"id", "spec", "confirm", "name", "points", "seconds", "dim"}]
        self.queue_on = False        # 排隊在跑（一個做完自動接下一個）
        self.queue_done = []         # v2.94.0：排隊做完的（最近 20 個）[{"id", "name", "run_id", "aborted", "dim"}]
        self._qid = 0
        self.queue_file = ""         # v2.94.0：排隊存在本機（serve() 設定；測試不設就不存）
        self.notify = None           # v2.94.0：量完通知（serve() 設成 notify.send_done；測試換成假的）
        self._batch = []             # 這一串排隊量完的 run（整串做完時一起通知）
        self._batch_on = False
        self._current_qid = None     # 正在量的是排隊的第幾號（不是排隊的 → None）
        self._current_item = None    # 正在量的那一項（等不到溫度時放回排隊最前面；v2.169.0）
        self._batch_t0 = None        # v2.95.0：這一串排隊什麼時候開始（Telegram 總結寫實際花了多久）
        self.read_temp = self._read_temp   # v2.95.0：等溫度穩定用（測試換成假的）
        self.temps = self._temps           # v2.169.0：等到某個溫度用（測試換成假的）
        self.clock = time.time             # 等了多久（測試換成假的）
        self.error = ""
        self.log = deque(maxlen=200)
        self._abort = threading.Event()
        self._lock = threading.RLock()
        self._worker = None
        # v2.148.0（安全停止馬上回應）：
        self._halt = threading.Event()       # 安全停止要接手：量測那一段連「不能中斷」的歸零也放手（歸零改由安全停止照順序做）
        self._released = threading.Event()   # 量測／斜坡那一段已經不碰儀器了（安全停止等這個再開始，同一時間只有一段在動儀器）
        self._released.set()
        self._stopper = None                 # 正在跑安全停止的執行緒（連按兩下不要開第二段）
        self._stop_lock = threading.Lock()   # 收尾一次只跑一份（出錯的自動收尾和按鈕的安全停止不會交錯）
        self.out_on = None                   # 輸出開關：True 開、False 關、None 不知道（只在待命時讀；量測中不另外問儀器）

    # ---- 紀錄、狀態 ----
    def note(self, msg):
        self.log.append(f"{time.strftime('%H:%M:%S')} {msg}")

    def _scale(self, spec):
        return R.scale_of(spec, self.cfg.get("ranges"))

    def _phys(self, name, raw):
        return raw / self._scale(self.cfg["outputs"][name])

    def refresh(self):
        for name, o in (self.cfg.get("outputs") or {}).items():
            try:
                self.values[name] = self._phys(name, float(self.bk.get(o["param"])))
            except (B.BackendError, TypeError, ValueError, R.RangeError) as e:
                self.values[name] = None
                self.note(f"讀不到 {name}：{e}")
        for name, r in (self.cfg.get("readings") or {}).items():
            try:
                self.readings[name] = float(self.bk.get(r["param"])) / self._scale(r)
            except (B.BackendError, TypeError, ValueError, R.RangeError):
                self.readings[name] = None
        self._read_switches()

    def _read_switches(self):
        """輸出開關現在是開還是關（只給介面顯示；能不能開始量還是 _need_output_on 當場再讀一次）。讀不到 → None。"""
        offs = self.cfg.get("off") or []
        if not offs:
            self.out_on = None
            return
        on = True
        for off in offs:
            try:
                if self._is_off(self.bk.get(off["param"]), off.get("value", 0)):
                    on = False
            except (B.BackendError, KeyError, TypeError, ValueError):
                self.out_on = None
                return
        self.out_on = on

    def _phase(self, why=None, name=None, target=None):
        """現在在做哪一小段（走到起點、量完歸零、安全停止的哪個輸出…）：只給介面顯示。"""
        with self._lock:
            if self.job is not None:
                if why:
                    self.job["phase"] = {"why": why, "name": name, "target": target}
                else:
                    self.job.pop("phase", None)

    def status(self):
        with self._lock:
            job = dict(self.job) if self.job else None
        outs = {}
        for name, o in (self.cfg.get("outputs") or {}).items():
            outs[name] = {"value": self.values.get(name), "unit": o.get("unit", ""), "kind": o.get("kind"),
                          "max_abs": o.get("max_abs"), "rate": o.get("rate")}
        rds = {n: {"value": self.readings.get(n), "unit": r.get("unit", "")}
               for n, r in (self.cfg.get("readings") or {}).items()}
        return {"mode": self.mode, "state": self.state, "error": self.error, "job": job, "outputs": outs,
                "readings": rds, "log": list(self.log)[-30:], "profile": self.cfg.get("profile"),
                "fridge": self.cfg.get("fridge"), "ranges": dict(self.cfg.get("ranges") or {}),
                "result": dict(self.result) if self.result else None,
                "data_n": len(self.data["x"]) if self.data else 0,
                "queue": [dict({k: q[k] for k in ("id", "name", "points", "seconds", "dim")}, wait_T=(q.get("spec") or {}).get("wait_T"))
                          for q in self.queue],                                    # wait_T：先等樣品到幾 K（v2.169.0；沒有 = None）
                "queue_on": self.queue_on, "queue_done": list(self.queue_done[-20:]), "output_on": self.out_on}

    def set_ranges(self, ranges):
        """換 range／gain（v0.2.0）：只能在沒有動的時候換（換到一半換算會錯）。數值要 > 0；範圍外的由介面先問過。"""
        clean = {}
        for k, v in (ranges or {}).items():
            fv = float(v)
            if not (fv > 0) or math.isinf(fv):
                raise S.LimitError(f"{k} 要是大於 0 的數字")
            clean[str(k)] = fv
        with self._lock:
            if self.state in ("ramping", "measuring", "stopping"):
                raise EngineBusy("正在動，等這次做完再換 range／gain")
            new = dict(self.cfg.get("ranges") or {}, **clean)
            for name, o in list((self.cfg.get("outputs") or {}).items()) + list((self.cfg.get("readings") or {}).items()):
                R.scale_of(o, new)                     # 換了以後每個換算都要算得出來
            old = dict(self.cfg.get("ranges") or {})
            self.cfg["ranges"] = new
            if hasattr(self.bk, "set_hardware"):          # 只有模擬儀器有：模擬使用者也撥了開關
                self.bk.set_hardware(new)
            changed = [f"{k} {R.fmt(old.get(k))}→{R.fmt(v)}" for k, v in clean.items() if old.get(k) != v]
            if changed:
                self.note("range／gain：" + "、".join(changed))
            self.values = {}
        return new

    @staticmethod
    def _is_off(v, off_value):
        """輸出開關讀到的值是不是「關」（驅動程式可能回 0、False、"off"）。"""
        t = {"0", "0.0", "off", "false"}
        a, b = str(v).strip().lower(), str(off_value).strip().lower()
        return a == b or (a in t and b in t)

    def _need_output_on(self, names):
        """v2.146.0：安全停止最後會把輸出關掉。沒有重新打開就開始量，電流設了也不會真的出去，整筆量到的只有雜訊、看不出錯；
        先設了電流再去開輸出，會直接跳一大步到樣品上。所以輸出是關的就不開始、不設值，說清楚要做什麼。
        軟體不替你打開真的輸出；模擬儀器沒有面板可以按，自己打開並記一筆。只看這次要用到的那台儀器。"""
        outs = self.cfg.get("outputs") or {}
        for off in self.cfg.get("off") or []:
            inst = str(off.get("param") or "").split(".")[0] + "."
            used = [n for n in names if n in outs and str(outs[n].get("param") or "").startswith(inst)]
            if not used:
                continue
            try:
                v = self.bk.get(off["param"])
            except (B.BackendError, KeyError) as e:
                self.note(f"讀不到輸出開關 {off.get('param')}（{e}）：請看一下儀器面板，輸出有沒有開")
                continue
            if not self._is_off(v, off.get("value", 0)):
                continue
            if self.mode == "sim":
                self.bk.set(off["param"], 1)
                self.out_on = True
                self.note("模擬儀器：輸出重新打開了（真實儀器要自己到面板上打開）")
                continue
            raise EngineBusy(f"{'、'.join(used)} 的輸出是關的（{off['param']}；安全停止最後會關掉它）：現在開始量只會量到雜訊。"
                             "先確認設定值是 0，再到儀器面板（或 notebook）把輸出打開，然後再按一次")

    # ---- 動作 ----
    def set_output(self, name, target, confirm=False, wait=False):
        outs = self.cfg.get("outputs") or {}
        if name not in outs:
            raise S.LimitError(f"沒有 {name} 這個輸出")
        o = outs[name]
        with self._lock:
            if self.state in ("ramping", "measuring", "stopping"):
                raise EngineBusy("正在動，等這次做完或按「停止這次」")
            if self.state == "error":
                raise EngineBusy(f"之前出錯了（{self.error}），先按「安全停止」或重新連線")
            cur = self.values.get(name)
            if cur is None:
                cur = self._phys(name, float(self.bk.get(o["param"])))
            target = S.check_target(name, o, target, confirm=confirm, current=cur,
                                    big_change=(self.cfg.get("safety") or {}).get("big_change"))
            if target != 0:                                          # 歸零永遠可以
                self._need_output_on([name])
            steps = S.ramp(cur, target, o["rate"], self.dt)
            self.job = {"name": name, "target": target, "start": cur, "t0": time.time(), "steps": len(steps), "done": 0,
                        "seconds": S.ramp_seconds(cur, target, o["rate"])}
            self.state = "ramping"
            self._abort.clear()
            self._released.clear()
            self.note(f"{name}：{cur:g} → {target:g} {o.get('unit', '')}（約 {self.job['seconds']:.0f} 秒）")
            self._worker = threading.Thread(target=self._run_ramp, args=(name, steps), daemon=True)
            self._worker.start()
        if wait:
            self._worker.join()
        return self.job

    def _apply(self, name, value):
        o = self.cfg["outputs"][name]
        self.bk.set(o["param"], value * self._scale(o))
        self.values[name] = value

    def _run_ramp(self, name, steps):
        try:
            for i, v in enumerate(steps):
                if self._abort.is_set():
                    self.note(f"{name}：停在 {self.values.get(name):g}")
                    break
                self._apply(name, v)
                with self._lock:
                    if self.job:
                        self.job["done"] = i + 1
                if i + 1 < len(steps):
                    self.sleep(self.dt)
            else:
                self.note(f"{name}：到了 {steps[-1]:g}" if steps else f"{name}：已經是目標值")
            with self._lock:
                if self.state == "ramping":
                    self.state, self.job = "idle", None
        except B.BackendError as e:
            self._fail(f"{name}：{e}")
        except Exception as e:                            # v2.148.0：沒想到的錯也一樣收尾（以前這一段會直接結束，狀態卡在「斜坡中」）
            self._fail(f"{name}：{type(e).__name__}：{e}")
        finally:
            self._released.set()

    # ---- 1D 量測（v2.89.0）----
    def _current_values(self):
        cur = dict(self.values)
        for n, o in (self.cfg.get("outputs") or {}).items():
            if cur.get(n) is None:
                try:
                    cur[n] = self._phys(n, float(self.bk.get(o["param"])))
                except (B.BackendError, TypeError, ValueError, R.RangeError):
                    cur[n] = None
        return cur

    def plan_sweep(self, spec, confirm=False):
        """只檢查、不動：回傳 {"spec", "points", "seconds", "name", "db", "dim"}（介面開始前顯示）。2D：spec 有 "slow"。"""
        cur = self._current_values()
        from . import dbwriter as DW
        from . import square as SQ
        if SQ.is_square(spec):                               # v2.222.0：方波（走磁場 → 試電流 → 方波）
            return SQ.plan(self.cfg, spec, cur, confirm)
        if SW.is_2d(spec):
            clean, ss, fs = SW.check2d(self.cfg, spec, current=cur, confirm=confirm)
            db = DW.pick_db(clean["folder"], clean["new_db"]) if clean["folder"] else ""
            return {"spec": clean, "points": len(ss) * len(fs) * (2 if clean.get("twoway") else 1), "seconds": SW.estimate2d(self.cfg, clean, ss, fs, cur),
                    "name": SW.run_name2d(clean, self.cfg), "db": db, "dim": 2, "shape": [len(ss), len(fs)]}
        clean, xs = SW.check(self.cfg, spec, current=cur, confirm=confirm)
        db = DW.pick_db(clean["folder"], clean["new_db"]) if clean["folder"] else ""
        return {"spec": clean, "points": len(xs), "seconds": SW.estimate_seconds(self.cfg, clean, xs, cur),
                "name": SW.run_name(clean, self.cfg), "db": db, "dim": 1}

    def start_sweep(self, spec, confirm=False, wait=False, qid=None):
        with self._lock:
            if self.state in ("ramping", "measuring", "stopping"):
                raise EngineBusy("正在動，等這次做完或按「停止這次」")
            if self.state == "error":
                raise EngineBusy(f"之前出錯了（{self.error}），先按「安全停止」或重新連線")
            plan = self.plan_sweep(spec, confirm=confirm)
            if not plan["db"]:
                raise SW.SpecError("還沒選樣品資料夾（.db 要放哪）")
            from . import square as SQ
            todo, two, square = plan["spec"], plan["dim"] == 2, SQ.is_square(plan["spec"])
            clean = SQ.view(todo) if square else todo        # 方波的設定不一樣：下面共用的那幾行看的是 view
            self._need_output_on([clean["sweep"], clean.get("slow"), clean.get("field")] + list(clean.get("fixed") or {}))
            xs = SW.setpoints(clean["start"], clean["stop"], clean["points"], clean["twoway"] and not two)
            o = self.cfg["outputs"][clean["sweep"]]
            so = self.cfg["outputs"][clean["slow"]] if two else {}
            with self.data_lock:
                self.data = {"x": [], "s": [], "d": [], "ys": {r: [] for r in clean["read"]}, "xname": clean["sweep"],
                             "xunit": o.get("unit", ""), "yunits": {r: self.cfg["readings"][r].get("unit", "")
                                                                    for r in clean["read"]},
                             "sname": clean.get("slow"), "sunit": so.get("unit", ""), "dim": plan["dim"],
                             "shape": plan.get("shape"), "slow_values": (SW.setpoints(clean["slow_start"], clean["slow_stop"],
                                                                                      clean["slow_points"]) if two else None),
                             "name": plan["name"], "db": plan["db"], "run_id": None, "run_id_back": None,
                             "twoway": bool(two and clean.get("twoway")), "template": clean["template"]}
            self.result = None
            title = "方波" if square else (SW.TEMPLATES2D if two else SW.TEMPLATES)[clean["template"]]["title"]
            self.job = {"name": f"量測 {title}", "kind": "sweep", "target": clean["stop"],
                        "start": clean["start"], "t0": time.time(), "steps": plan["points"], "done": 0,
                        "seconds": plan["seconds"]}
            self.state = "measuring"
            self._current_qid = qid
            if qid is None:
                self._current_item = None
            self._abort.clear()
            self._released.clear()
            self.note(f"開始量測：{plan['name']}（{plan['points']} 點，約 {SW.fmt_seconds(plan['seconds'])}）→ {plan['db']}")
            work = (lambda *a: SQ.run(self, *a)) if square else self._run_sweep2d if two else self._run_sweep
            self._worker = threading.Thread(target=work, args=(todo, xs, plan), daemon=True)
            self._worker.start()
        if wait:
            self._worker.join()
        return dict(self.job or {}, db=plan["db"], name=plan["name"])

    def _ramp_to(self, name, target, abortable=True, why=""):
        """照速率走到 target。abortable=False：「停止這次」不打斷（量完、被停止之後的歸零）；
        安全停止（_halt）一律打斷——它自己會照順序把每個輸出降到 0，兩段不能同時動同一個輸出。why：給介面看的說明。"""
        o = self.cfg["outputs"][name]
        cur = self.values.get(name)
        if cur is None:
            cur = self._phys(name, float(self.bk.get(o["param"])))
        steps = S.ramp(cur, target, o["rate"], self.dt)
        if steps and why:
            self._phase(why, name, target)
        try:
            for v in steps:
                if self._halt.is_set() or (abortable and self._abort.is_set()):
                    return False
                self._apply(name, v)
                self.sleep(self.dt)
        finally:
            if steps and why:
                self._phase()
        return True

    def _step_to(self, name, prev, x, o):
        """點和點之間：點距比速率大就中間補斜坡，最後到 x。被停止（停止這次、安全停止）→ False，停在走到的地方、不跳到下一點
        （v2.148.0：以前這一段不看停止，兩點隔很遠時要等它走完）。"""
        for v in S.ramp(prev, x, o["rate"], self.dt)[:-1]:
            if self._abort.is_set() or self._halt.is_set():
                return False
            self._apply(name, v)
            self.sleep(self.dt)
        if self._abort.is_set() or self._halt.is_set():
            return False
        self._apply(name, x)
        return True

    def _wait(self, seconds):
        """等 seconds 秒（每 0.1 秒看一次「停止這次」）；被停止 → False。"""
        left = float(seconds or 0)
        while left > 1e-9:
            if self._abort.is_set() or self._halt.is_set():
                return False
            step = min(0.1, left)
            self.sleep(step)
            left -= step
        return not (self._abort.is_set() or self._halt.is_set())

    SETTLE_READS = 3          # 等溫度穩定：最近幾筆 Fridge log（不同時間）的變化都在範圍內才算穩定
    SETTLE_POLL = 5.0         # 每幾秒看一次 Fridge log

    def _read_temp(self):
        """樣品溫度最新的一筆 {"value", "time"（秒，同 time.time()）, "stale"}；讀不到 → None。"""
        try:
            from . import fridgelog as FL
            got = FL.latest(FL.find_dir(self.cfg), FL.SAMPLE)
            return dict(got, time=got["time"].timestamp()) if got else None     # v2.169.0：以前直接回傳 datetime，_settle 一比就出錯，量測會中斷
        except Exception:
            return None

    def _temps(self, n=None):
        """樣品溫度最近幾筆 [(秒, K)]（舊 → 新）；太久沒更新、讀不到 → []。模擬時是模擬的溫度。"""
        n = n or self.SETTLE_READS
        if self._sim_temp() is not None:
            now = time.time()
            self._sim_log = (getattr(self, "_sim_log", None) or [])[-20:] + [(now, self._sim_temp())]
            return self._sim_log[-n:]
        try:
            from . import fridgelog as FL
            root = FL.find_dir(self.cfg)
            got = FL.latest(root, FL.SAMPLE)
            if not got or got["stale"]:
                return []
            rows = [(t.timestamp(), v) for t, v in FL.recent(root, n, FL.SAMPLE)]
            return [q for q in rows if rows[-1][0] - q[0] <= 1.5 * FL.STALE_S]       # 中間斷過的，以前那幾筆不算
        except Exception:
            return []

    def _sim_temp(self):
        """模擬模式正在模擬的樣品溫度（K）；真實儀器、沒有在模擬 → None。"""
        fn = getattr(self.bk, "temp", None)
        return fn() if self.mode == "sim" and fn is not None else None

    def _wait_temp(self, spec):
        """量之前先等樣品（Fridge log CH9）到 wait_T：最近 3 筆都在 ± wait_tol 裡才開始（v2.169.0）。沒設定 → 馬上 True。
        **軟體不控制冷凍機的溫度**：要變溫度的時候通知使用者去設，這裡只看到了沒有。這段時間輸出都不動（還沒走到起點，電流是上一個量完歸零的 0）。
        按停止 → False；等太久 → TempNotReady（不在錯的溫度量）。"""
        T = spec.get("wait_T")
        if not T:
            return True
        tol, most = float(spec["wait_tol"]), float(spec["wait_max"])
        if self.mode == "sim" and hasattr(self.bk, "go_to_temp"):
            self.bk.go_to_temp(T)
            self._sim_log = []
        t0, told, now_T = time.time(), False, None
        poll = 0.2 if self._sim_temp() is not None else 3 * self.SETTLE_POLL        # Fridge log 一分鐘才一筆：每 15 秒看一次就夠
        try:
            while True:
                rows = self.temps()
                now_T = rows[-1][1] if rows else None
                if len(rows) >= self.SETTLE_READS and all(abs(v - T) <= tol for _t, v in rows[-self.SETTLE_READS:]):
                    self.note(f"樣品到 {SW.fmt_T(T)} 了（{now_T:.4g} K）" + (f"，等了 {SW.fmt_seconds(time.time() - t0)}" if told else ""))
                    return True
                waited = self.clock() - t0
                if waited >= most:
                    raise TempNotReady(f"等了 {SW.fmt_seconds(waited)}，樣品還沒到 {SW.fmt_T(T)}"
                                       + (f"（現在 {now_T:.4g} K）" if now_T is not None else "（讀不到 Fridge log 的 CH9）"))
                if not told:
                    told = True
                    self.note(f"等樣品到 {SW.fmt_T(T)}（現在 " + (f"{now_T:.4g} K" if now_T is not None else "讀不到") + "）：請把冷凍機設到這個溫度，到了會自己開始量")
                    self._send_notice("temp", {"T": T, "now": now_T, "left": len(self.queue), "name": (self.data or {}).get("name"), "mode": self.mode})
                with self._lock:
                    if self.job is not None:
                        self.job["wait"] = {"T": T, "tol": tol, "now": now_T, "since": t0, "most": most}
                        self.job["t0"] = time.time()                       # 量測還沒開始：「還要多久」從到了才算
                if not self._wait(poll):
                    return False
        finally:
            with self._lock:
                if self.job is not None:
                    self.job.pop("wait", None)
                    self.job["t0"] = time.time()

    def _not_started(self, plan, e):
        """等不到溫度：什麼都還沒量，也沒動過輸出 → 不用安全收尾；放回排隊最前面、排隊暫停、通知。"""
        item, self._current_item = self._current_item, None
        with self._lock:
            if item is not None:
                self.queue.insert(0, item)
            self._current_qid, self.queue_on = None, False
            self.result = {"db": plan["db"], "run_id": None, "name": plan["name"], "points": 0, "aborted": True, "error": str(e)}
            if self.state == "measuring":
                self.state, self.job = "idle", None
        self._released.set()
        self._save_queue()
        self.note(f"✗ {e}：這一個先不量" + (f"，放回排隊最前面，排隊暫停（還有 {len(self.queue)} 個）" if item is not None else ""))
        self._send_notice("temp_late", dict(self.result, left=len(self.queue)))
        self._batch, self._batch_on = [], False

    def _settle(self, spec):
        """慢軸換值之後先等：固定秒數，或（v2.95.0）等到樣品溫度（Fridge log CH9）穩定，最多等 settle 秒。被停止 → False。"""
        n = float(spec.get("settle") or 0.0)
        if n <= 0:
            return True
        if not spec.get("settle_temp"):
            return self._wait(n)
        tol = float(spec.get("settle_tol") or 0.002)
        t_start = time.time()
        seen, waited = [], 0.0
        while waited < n - 1e-9:
            if self._abort.is_set():
                return False
            r = self.read_temp()
            if r and not r.get("stale") and r.get("value") is not None and float(r.get("time") or 0) >= t_start:
                if not seen or seen[-1][0] != r["time"]:
                    seen.append((r["time"], float(r["value"])))
            recent = [v for _t, v in seen[-self.SETTLE_READS:]]
            if len(recent) >= self.SETTLE_READS and max(recent) - min(recent) <= tol:
                self.note(f"溫度穩定了（{recent[-1]:.4g} K，最近 {len(recent)} 筆差 {max(recent) - min(recent):.2g} K），"
                          f"等了 {waited:.0f} 秒")
                return True
            step = min(self.SETTLE_POLL, n - waited)
            if not self._wait(step):
                return False
            waited += step
        if len(seen) < self.SETTLE_READS:
            self.note(f"等了 {n:.0f} 秒：讀不到夠新的 Fridge log 溫度（CH9），照樣開始")
        else:
            recent = [v for _t, v in seen[-self.SETTLE_READS:]]
            self.note(f"等了 {n:.0f} 秒溫度還沒穩定（最近 {len(recent)} 筆差 {max(recent) - min(recent):.2g} K），照樣開始")
        return True

    def _temp_meta(self):
        if self._sim_temp() is not None:                  # 模擬的溫度（run 的名字才會有 T，分析頁才配得起來）
            return self._sim_temp()
        try:
            from . import fridgelog as FL
            got = FL.latest(FL.find_dir(self.cfg), FL.SAMPLE)
            if got and not got["stale"]:
                return got["value"]
        except Exception:
            pass
        return None

    def _run_sweep(self, spec, xs, plan):
        from . import dbwriter as DW
        name = spec["sweep"]
        o = self.cfg["outputs"][name]
        rds = self.cfg["readings"]
        writer = None
        aborted = False
        try:
            aborted = not self._wait_temp(spec)                       # 0. 等樣品到要的溫度（沒設定就馬上過；這時候輸出都還沒動）
            for fn, fv in (spec["fixed"] if not aborted else {}).items():     # 1. 固定的輸出（例如偏壓電流）先走斜坡
                self.note(f"量測前：{fn} → {fv:g}")
                if not self._ramp_to(fn, fv, why="量測前"):
                    aborted = True
                    break
            if not aborted:                                          # 2. 掃描的輸出走到起點
                aborted = not self._ramp_to(name, xs[0], why="走到起點")
            if not aborted and spec.get("settle"):                   # v2.96.0：開始掃之前先等（等溫度穩定）
                aborted = not self._settle(spec)
            if not aborted:
                T = self._temp_meta()
                temp_txt = SW.fmt_T(T) if T is not None else ""
                run = SW.run_name(spec, self.cfg, temp_txt)
                xdb = C.db_name(name, o)
                params = [(xdb, o.get("unit", ""), [])] + [(C.db_name(r, rds[r], reading=True), rds[r].get("unit", ""),
                                                            [xdb]) for r in spec["read"]]
                meta = {"template": spec["template"], "spec": spec, "ranges": dict(self.cfg.get("ranges") or {}),
                        "T_sample_start": T, "mode": self.mode, "app": "LowTempAnalysis"}
                writer = DW.make(self.mode, plan["db"], params, run, SW.TEMPLATES[spec["template"]]["title"].split("（")[0],
                                 meta, getattr(self.bk, "station", None))
                with self.data_lock:
                    self.data.update(name=run, run_id=writer.run_id)
                self.note(f"run {writer.run_id}：{run}")
                prev = xs[0]
                for i, x in enumerate(xs):                           # 3. 一點一點：設定 → 等 → 讀 → 寫
                    if self._abort.is_set():
                        aborted = True
                        break
                    if not (self._step_to(name, prev, x, o) if i else (self._apply(name, x) or True)):   # 點距比速率大：中間補斜坡
                        aborted = True
                        break
                    prev = x
                    if spec["delay"] and not self._wait(spec["delay"]):      # 每點等的時間也看得到停止（最長可以設 600 秒）
                        aborted = True
                        break
                    row = {xdb: x}
                    ys = {}
                    for r in spec["read"]:
                        val = float(self.bk.get(rds[r]["param"])) / self._scale(rds[r])
                        row[C.db_name(r, rds[r], reading=True)] = val
                        ys[r] = val
                        self.readings[r] = val
                    writer.add(row)
                    with self.data_lock:
                        self.data["x"].append(x)
                        for r, v in ys.items():
                            self.data["ys"][r].append(v)
                    with self._lock:
                        if self.job:
                            self.job["done"] = i + 1
            if writer is not None:
                writer.finish()
            after = spec["after"]
            self._abort.clear()
            if after == "zero" or (aborted and o.get("kind") == "current"):
                self._ramp_to(name, 0.0, abortable=False, why="停止：歸零" if aborted else "量完歸零")
            elif after == "start" and not aborted:
                self._ramp_to(name, xs[0], abortable=False, why="量完回起點")
            self._released.set()                                     # 之後只剩記錄和通知，不碰儀器了
            n = len(self.data["x"]) if self.data else 0
            self.result = {"db": plan["db"], "run_id": writer.run_id if writer else None, "name": (self.data or {}).get("name"),
                           "points": n, "aborted": aborted}
            self.note(("量測停在第 %d 點" % n if aborted else "量測完成：%d 點" % n)
                      + (f"（run {writer.run_id}）" if writer else ""))
            with self._lock:
                if self.state == "measuring":
                    self.state, self.job = "idle", None
            self._finished(not aborted)
        except TempNotReady as e:
            self._not_started(plan, e)
        except (B.BackendError, DW.WriterError, S.LimitError, R.RangeError, OSError, TypeError, ValueError) as e:
            self._sweep_failed(writer, plan, e)
        except Exception as e:                            # v2.148.0：沒想到的錯也一樣自動安全收尾（以前執行緒直接結束：
            self._sweep_failed(writer, plan, RuntimeError(f"{type(e).__name__}：{e}"))   # 電流留在原地、狀態卡在「量測中」）
        finally:
            self._released.set()

    def _finished(self, ok):
        """一筆量完（或被停止）：記到排隊做完的清單、通知、接下一個。"""
        res = dict(self.result or {})
        if self._current_qid is not None:
            self.queue_done.append({"id": self._current_qid, "name": res.get("name"), "run_id": res.get("run_id"),
                                    "run_id_back": res.get("run_id_back"), "aborted": bool(res.get("aborted")),
                                    "dim": res.get("dim", 1)})
            self.queue_done = self.queue_done[-20:]
            self._current_qid = None
            self._save_queue()
        if res.get("run_id") is not None and not res.get("aborted"):
            self._batch.append(res)
        nxt = self._queue_next(ok)
        whole = bool(self._batch) and self._batch_on and (not self.queue_on or not ok) and nxt is None
        self._send_notice("run", res)
        if whole:
            self._send_notice("queue", {"runs": list(self._batch), "left": len(self.queue), "stopped": not ok,
                                        "elapsed": time.time() - self._batch_t0 if self._batch_t0 else None})
        if not self.queue_on:
            self._batch, self._batch_on = [], False
        return nxt

    def _send_notice(self, kind, payload):
        fn = self.notify
        if fn is None:
            return
        with self.data_lock:
            data = json.loads(json.dumps(self.data)) if self.data else None
        threading.Thread(target=self._notice_safe, args=(fn, kind, payload, data), daemon=True).start()

    def _notice_safe(self, fn, kind, payload, data):
        try:
            fn(kind, payload, data)
        except Exception as e:                            # 通知失敗不能影響量測
            self.note(f"通知沒有傳出去：{e}")

    def _sweep_failed(self, writer, plan, e):
        try:
            if writer is not None:
                try:
                    writer.finish()
                except Exception:
                    pass
            self.result = {"db": plan["db"], "run_id": writer.run_id if writer else None,
                           "name": (self.data or {}).get("name"), "points": len((self.data or {}).get("x") or []),
                           "aborted": True, "error": str(e)}
            if self.queue_on:
                self.queue_on = False
                self.note(f"排隊暫停：出錯了（還有 {len(self.queue)} 個在排）")
            if self._current_qid is not None:
                self.queue_done.append({"id": self._current_qid, "name": self.result.get("name"),
                                        "run_id": self.result.get("run_id"), "aborted": True, "dim": 1, "error": str(e)})
                self._current_qid = None
                self._save_queue()
            self._send_notice("error", dict(self.result))
            self._batch, self._batch_on = [], False
        finally:                                          # 上面記錄、通知哪一步出錯，自動安全收尾都一定要做（v2.148.0）
            self._fail(f"量測中斷：{e}")

    def _run_sweep2d(self, spec, xs, plan):
        """2D：慢軸一個值一個值走（照速率），每個值先等「穩定時間」，快軸從起點掃到終點、再照速率走回起點。
        v2.94.0「來回」：快軸掃到終點後一點一點掃回起點，回程寫進另一個 run（「…, 回程」），兩個 run 都是完整的格子。"""
        from . import dbwriter as DW
        fast, slow = spec["sweep"], spec["slow"]
        fo, so = self.cfg["outputs"][fast], self.cfg["outputs"][slow]
        rds = self.cfg["readings"]
        ss = SW.setpoints(spec["slow_start"], spec["slow_stop"], spec["slow_points"])
        two = bool(spec.get("twoway"))
        settle = float(spec.get("settle") or 0.0)
        writer = back = None
        aborted = False
        try:
            aborted = not self._wait_temp(spec)                       # 等樣品到要的溫度（沒設定就馬上過；這時候輸出都還沒動）
            for fn, fv in (spec["fixed"] if not aborted else {}).items():
                self.note(f"量測前：{fn} → {fv:g}")
                if not self._ramp_to(fn, fv, why="量測前"):
                    aborted = True
                    break
            if not aborted:
                aborted = not (self._ramp_to(slow, ss[0], why="走到起點") and self._ramp_to(fast, xs[0], why="走到起點"))
            if not aborted:
                T = self._temp_meta()
                temp_txt = SW.fmt_T(T) if T is not None else ""
                run = SW.run_name2d(spec, self.cfg, temp_txt)
                sdb, xdb = C.db_name(slow, so), C.db_name(fast, fo)
                params = [(sdb, so.get("unit", ""), []), (xdb, fo.get("unit", ""), [])] + \
                    [(C.db_name(r, rds[r], reading=True), rds[r].get("unit", ""), [sdb, xdb]) for r in spec["read"]]
                meta = {"template": spec["template"], "spec": spec, "ranges": dict(self.cfg.get("ranges") or {}),
                        "T_sample_start": T, "mode": self.mode, "app": "LowTempAnalysis", "dim": 2}
                title = SW.TEMPLATES2D[spec["template"]]["title"].split("（")[0]
                st = getattr(self.bk, "station", None)
                writer = DW.make(self.mode, plan["db"], params, run + (", 去程" if two else ""), title,
                                 dict(meta, direction="up") if two else meta, st)
                if two:
                    back = DW.make(self.mode, plan["db"], params, run + ", 回程", title, dict(meta, direction="down"), st)
                with self.data_lock:
                    self.data.update(name=run, run_id=writer.run_id, run_id_back=back.run_id if back else None)
                self.note(f"run {writer.run_id}：{run}" + (f"（回程 run {back.run_id}）" if back else ""))
                k = 0

                def one(x, sv, w, d):
                    if spec["delay"] and not self._wait(spec["delay"]):
                        return False
                    row = {sdb: sv, xdb: x}
                    ys = {}
                    for r in spec["read"]:
                        val = float(self.bk.get(rds[r]["param"])) / self._scale(rds[r])
                        row[C.db_name(r, rds[r], reading=True)] = val
                        ys[r] = val
                        self.readings[r] = val
                    w.add(row)
                    with self.data_lock:
                        self.data["x"].append(x)
                        self.data["s"].append(sv)
                        self.data["d"].append(d)
                        for r, v in ys.items():
                            self.data["ys"][r].append(v)
                    return True

                def line(pts, sv, w, d):
                    nonlocal k
                    prev = pts[0]
                    for i, x in enumerate(pts):
                        if self._abort.is_set():
                            return False
                        if not (self._step_to(fast, prev, x, fo) if i else (self._apply(fast, x) or True)):
                            return False
                        prev = x
                        if not one(x, sv, w, d):
                            return False
                        k += 1
                        with self._lock:
                            if self.job:
                                self.job["done"] = k
                    return True

                for j, sv in enumerate(ss):
                    if self._abort.is_set() or not self._ramp_to(slow, sv, why="換下一條"):
                        aborted = True
                        break
                    if j and not two and not self._ramp_to(fast, xs[0], why="回到起點"):   # 快軸照速率走回起點（不跳）
                        aborted = True
                        break
                    if settle and not self._settle(spec):                  # 換了慢軸的值：等溫度、磁場穩定
                        aborted = True
                        break
                    if not line(xs, sv, writer, 1):
                        aborted = True
                        break
                    if two and not line(xs[::-1], sv, back, -1):           # 回程：一點一點掃回起點（寫進回程的 run）
                        aborted = True
                        break
            for w in (writer, back):
                if w is not None:
                    w.finish()
            self._abort.clear()
            if spec["after"] == "zero" or (aborted and fo.get("kind") == "current"):
                self._ramp_to(fast, 0.0, abortable=False, why="停止：歸零" if aborted else "量完歸零")
            elif spec["after"] == "start" and not aborted:
                self._ramp_to(fast, xs[0], abortable=False, why="量完回起點")
            self._released.set()
            n = len(self.data["x"]) if self.data else 0
            self.result = {"db": plan["db"], "run_id": writer.run_id if writer else None, "name": (self.data or {}).get("name"),
                           "points": n, "aborted": aborted, "dim": 2, "run_id_back": back.run_id if back else None}
            self.note(("2D 量測停在第 %d 點" % n if aborted else "2D 量測完成：%d 點" % n)
                      + (f"（run {writer.run_id}" + (f"、回程 run {back.run_id}" if back else "") + "）" if writer else ""))
            with self._lock:
                if self.state == "measuring":
                    self.state, self.job = "idle", None
            self._finished(not aborted)
        except TempNotReady as e:
            self._not_started(plan, e)
        except (B.BackendError, DW.WriterError, S.LimitError, R.RangeError, OSError, TypeError, ValueError) as e:
            if back is not None:
                try:
                    back.finish()
                except Exception:
                    pass
            self._sweep_failed(writer, plan, e)
        except Exception as e:                            # 沒想到的錯：一樣自動安全收尾（同 1D）
            if back is not None:
                try:
                    back.finish()
                except Exception:
                    pass
            self._sweep_failed(writer, plan, RuntimeError(f"{type(e).__name__}：{e}"))
        finally:
            self._released.set()

    # ---- 排隊（v2.92.0；v2.94.0 存在本機、調順序、修改、做完的清單）----
    QKEYS = ("id", "spec", "confirm", "name", "points", "seconds", "dim")

    def _save_queue(self):
        if not self.queue_file:
            return
        try:
            tmp = self.queue_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"queue": [{k: q.get(k) for k in self.QKEYS} for q in self.queue],
                           "done": self.queue_done[-20:], "qid": self._qid, "saved": time.strftime("%Y-%m-%d %H:%M")},
                          f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.queue_file)
        except (OSError, TypeError, ValueError) as e:
            self.note(f"排隊存不了：{e}")

    def load_queue(self, path):
        """引擎開的時候讀上次排的（排隊維持暫停：要按「開始排隊」才會動）。"""
        self.queue_file = path
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            return 0
        items = [q for q in (d.get("queue") or []) if isinstance(q, dict) and isinstance(q.get("spec"), dict)]
        with self._lock:
            self.queue = [dict({k: q.get(k) for k in self.QKEYS}, id=int(q.get("id") or 0)) for q in items]
            self.queue_done = [x for x in (d.get("done") or []) if isinstance(x, dict)][-20:]
            self._qid = max([int(d.get("qid") or 0)] + [q["id"] for q in self.queue])
            self.queue_on = False
        if self.queue:
            self.note(f"上次排的 {len(self.queue)} 個還在（{d.get('saved', '')}）：排隊暫停中，按「▶ 開始排隊」才會量")
        return len(self.queue)

    def _item(self, spec, confirm):
        plan = self.plan_sweep(spec, confirm=confirm)
        if not plan["db"]:
            raise SW.SpecError("還沒選樣品資料夾（.db 要放哪）")
        side = SW.side_text(plan["spec"])                    # 「2 K，I 0 → −」：同一串裡分得出是哪一張
        return {"spec": spec, "confirm": bool(confirm), "name": plan["name"] + (f"（{side}）" if side else ""), "points": plan["points"],
                "seconds": plan["seconds"], "dim": plan["dim"]}

    def enqueue(self, spec, confirm=False):
        """加到排隊（先檢查：上限、讀值、資料夾；大幅改變要在這時候確認）。"""
        item = self._item(spec, confirm)
        with self._lock:
            self._qid += 1
            item["id"] = self._qid
            self.queue.append(item)
        self._save_queue()
        self.note(f"排隊 #{item['id']}：{item['name']}（{item['points']} 點）")
        return item

    def queue_get(self, qid=None):
        """排的東西（含 spec）：修改、存成批次用。"""
        with self._lock:
            return [dict(q) for q in self.queue if qid is None or q["id"] == int(qid)]

    def queue_update(self, qid, spec, confirm=False):
        """改排隊裡的一項（一樣先檢查）。"""
        item = self._item(spec, confirm)
        with self._lock:
            for k, q in enumerate(self.queue):
                if q["id"] == int(qid):
                    item["id"] = q["id"]
                    self.queue[k] = item
                    break
            else:
                raise SW.SpecError(f"排隊裡沒有 #{qid}（可能已經開始量了）")
        self._save_queue()
        self.note(f"排隊 #{qid} 改成：{item['name']}")
        return item

    def queue_move(self, qid, index):
        """把 #qid 移到第 index 個（0 起算；超出範圍就放最前或最後）。"""
        with self._lock:
            k = next((i for i, q in enumerate(self.queue) if q["id"] == int(qid)), None)
            if k is None:
                raise SW.SpecError(f"排隊裡沒有 #{qid}")
            item = self.queue.pop(k)
            index = max(0, min(int(index), len(self.queue)))
            self.queue.insert(index, item)
            order = [q["id"] for q in self.queue]
        self._save_queue()
        return order

    def unqueue(self, qid=None):
        with self._lock:
            before = len(self.queue)
            self.queue = [] if qid is None else [q for q in self.queue if q["id"] != int(qid)]
            if not self.queue:
                self.queue_on = False
            n = before - len(self.queue)
        self._save_queue()
        return n

    def clear_done(self):
        with self._lock:
            self.queue_done = []
        self._save_queue()

    def queue_start(self):
        """開始排隊：現在沒在動就馬上做第一個，之後一個做完自動接下一個。"""
        with self._lock:
            if not self.queue:
                raise SW.SpecError("排隊是空的")
            self.queue_on = True
            if not self._batch_on:
                self._batch, self._batch_on, self._batch_t0 = [], True, time.time()
            idle = self.state == "idle"
        self.note(f"排隊開始：{len(self.queue)} 個")
        if idle:
            self._queue_next(True)
        return len(self.queue)

    def queue_pause(self):
        self.queue_on = False
        self.note(f"排隊暫停（還有 {len(self.queue)} 個；這一個照常做完）")

    def _queue_next(self, ok):
        """上一個做完：沒問題就接下一個；被停止或出錯就暫停排隊（排的東西留著）。"""
        if not self.queue_on:
            return None
        if not ok:
            self.queue_on = False
            self.note(f"排隊暫停：上一個被停止（還有 {len(self.queue)} 個）")
            return None
        with self._lock:
            if not self.queue:
                self.queue_on = False
                self.note("排隊全部做完")
                return None
            item = self.queue.pop(0)
        self._save_queue()
        self._current_item = item
        try:
            return self.start_sweep(item["spec"], confirm=item["confirm"], qid=item["id"])
        except (SW.SpecError, S.LimitError, EngineBusy, B.BackendError, R.RangeError, OSError, ValueError) as e:
            self.queue_on = False
            with self._lock:
                self.queue.insert(0, item)                # 開始不了：放回最前面（不要不見）
            self._save_queue()
            self.note(f"✗ 排隊 #{item['id']} 開始不了（{e}），排隊暫停")
            return None

    def wait_idle(self, timeout=60.0):
        """測試用：等目前的量測和排隊都做完。"""
        t0 = time.time()
        while time.time() - t0 < timeout:
            w = self._worker
            if w is not None and w.is_alive():
                w.join(0.05)
                continue
            if self.state != "measuring" and not (self.queue_on and self.queue):
                return True
            time.sleep(0.01)
        return False

    def get_data(self, since=0):
        with self.data_lock:
            d = self.data
            if not d:
                return {"n": 0, "x": [], "ys": {}}
            since = max(0, int(since))
            return {"n": len(d["x"]), "since": since, "x": d["x"][since:], "ys": {k: v[since:] for k, v in d["ys"].items()},
                    "s": d.get("s", [])[since:], "d": d.get("d", [])[since:], "sname": d.get("sname"), "sunit": d.get("sunit"), "dim": d.get("dim", 1),
                    "shape": d.get("shape"), "slow_values": d.get("slow_values"),
                    "xname": d["xname"], "xunit": d["xunit"], "yunits": d["yunits"], "name": d["name"], "db": d["db"],
                    "run_id": d["run_id"], "run_id_back": d.get("run_id_back"), "twoway": bool(d.get("twoway")),
                    "template": d["template"]}

    def _fail(self, why):
        with self._lock:
            self.error = why
            self.state = "error"
            self.job = None
        self.note(f"✗ {why} → 自動安全收尾")
        try:
            self._safe_stop_run()
        finally:
            with self._lock:
                t = self._stopper
                if not (t is not None and t.is_alive()):      # 這時候使用者又按了安全停止：狀態交給那一段，不要閃回「出錯」
                    self.state = "error"

    def abort(self, wait=5.0):
        """「停止這次」：量測那一段自己收尾（電流源照速率歸零），做完才回到待命。
        wait：最多等它幾秒（介面送來的只等一下就回，視窗不會卡住；v2.148.0）。
        還沒收尾完就不把狀態改成待命——以前等 5 秒就當作停了，其實還在降電流，這時候又能按開始。"""
        self._abort.set()
        w = self._worker
        if wait and w and w is not threading.current_thread():
            w.join(timeout=float(wait))
        with self._lock:
            if self.state in ("ramping", "measuring") and not (w is not None and w.is_alive()):
                self.state, self.job = "idle", None

    STOP_WAIT_S = 5.0        # 安全停止最多等量測那一段放手幾秒（正常不到一步；儀器沒回應才會等到）

    def _stop_seconds(self):
        """安全停止大概要多久（每個要歸零的輸出照速率算；只給介面顯示）。"""
        tot = 0.0
        for name, _zero in S.stop_plan(self.cfg, self.values):
            o, v = self.cfg["outputs"][name], self.values.get(name)
            if v is not None and o.get("rate"):
                tot += S.ramp_seconds(v, 0.0, o["rate"])
        return tot

    def safe_stop(self, wait=False):
        """停止正在做的，依序：電流歸零 → 閘極慢慢降回 0 →（設定要的話）磁場 → 其他 → 關輸出。排隊一起暫停。
        v2.148.0：馬上回來、狀態馬上是「安全停止中」（以前要先等量測那一段把電流降完，最多 5 秒，介面跟著卡住，
        超過 5 秒還會變成兩段程式同時在降同一個輸出）。量測那一段看到 _halt 就放手，歸零由這裡照同樣的順序做。"""
        self.queue_on = False
        with self._lock:
            t = self._stopper
            if t is None or not t.is_alive():                 # 已經在停了（連按兩下）就不再開一段
                self._halt.set()
                self._abort.set()
                self.state = "stopping"
                self.job = {"name": "安全停止", "kind": "stop", "target": 0, "start": 0, "t0": time.time(), "steps": 0, "done": 0,
                            "seconds": self._stop_seconds()}
                t = self._stopper = threading.Thread(target=self._safe_stop_thread, daemon=True)
                t.start()
        if wait:
            t.join()

    def _safe_stop_thread(self):
        ok = False
        try:
            if not self._released.wait(self.STOP_WAIT_S) and not self._stop_lock.locked():
                self.note("✗ 安全停止：量測那一段還沒停下來（儀器可能沒回應），照樣開始歸零")
            ok = self._safe_stop_run()
        except Exception as e:                                # 沒想到的錯：不能讓狀態卡在「安全停止中」
            self.note(f"✗ 安全停止：出錯了（{type(e).__name__}：{e}）——請到儀器上手動處理")
        finally:
            self._halt.clear()
            with self._lock:
                self.job = None
                if ok:
                    self.state, self.error = "idle", ""
                else:
                    self.state = "error"
                    self.error = self.error or "安全停止沒有全部完成，看紀錄裡的 ✗"

    def _safe_stop_run(self):
        with self._stop_lock:                                 # 一次只跑一份（順序和以前一樣）
            self.note("安全停止：開始")
            ok = True
            try:
                self.refresh()
            except Exception as e:                            # 讀值讀不到不能擋住歸零（照記得的值降；v2.148.0）
                self.note(f"安全停止：讀現在的值時出錯（{type(e).__name__}：{e}），照記得的值歸零")
            for name, _zero in S.stop_plan(self.cfg, self.values):
                o = self.cfg["outputs"][name]
                cur = self.values.get(name)
                self._phase("安全停止", name, 0.0)             # 只是給介面看做到哪
                try:
                    if cur is None:
                        cur = self._phys(name, float(self.bk.get(o["param"])))
                    for v in S.ramp(cur, 0.0, o["rate"], self.dt):
                        self._apply(name, v)
                        self.sleep(self.dt)
                    self.note(f"安全停止：{name} → 0")
                except Exception as e:                        # 哪一種錯都一樣：記下來，接著做下一個輸出（不能因為一個就整個停掉）
                    ok = False
                    self.note(f"✗ 安全停止：{name} 沒辦法歸零（{e}）——請到儀器上手動處理")
            self._phase("安全停止", None, None)
            for off in self.cfg.get("off") or []:
                try:
                    self.bk.set(off["param"], off.get("value", 0))
                    self.out_on = False
                    self.note(f"安全停止：關掉 {off['param']}")
                except Exception as e:
                    ok = False
                    self.note(f"✗ 安全停止：關不掉 {off.get('param')}（{e}）")
            self.note("安全停止：完成" if ok else "安全停止：有項目沒完成，看上面 ✗")
            return ok


# ---------------------------------------------------------------------------
# 連線（127.0.0.1、金鑰、一行 JSON）
# ---------------------------------------------------------------------------
def handle(engine, req, token):
    if not secrets.compare_digest(str(req.get("token", "")), token):
        return {"ok": False, "error": "金鑰不對"}
    cmd = req.get("cmd")
    try:
        if cmd == "ping":
            return {"ok": True, "mode": engine.mode, "pid": os.getpid()}
        if cmd == "status":
            if engine.state in ("idle", "error"):
                engine.refresh()
            return {"ok": True, "status": engine.status()}
        if cmd == "set":
            job = engine.set_output(req.get("name"), req.get("value"), confirm=bool(req.get("confirm")))
            return {"ok": True, "job": job}
        if cmd == "plan":
            return {"ok": True, "plan": engine.plan_sweep(req.get("spec") or {}, confirm=bool(req.get("confirm")))}
        if cmd == "sweep":
            return {"ok": True, "job": engine.start_sweep(req.get("spec") or {}, confirm=bool(req.get("confirm")))}
        if cmd == "enqueue":
            return {"ok": True, "item": engine.enqueue(req.get("spec") or {}, confirm=bool(req.get("confirm")))}
        if cmd == "unqueue":
            return {"ok": True, "removed": engine.unqueue(req.get("id"))}
        if cmd == "queue_start":
            return {"ok": True, "n": engine.queue_start()}
        if cmd == "queue_pause":
            engine.queue_pause()
            return {"ok": True}
        if cmd == "queue_get":
            return {"ok": True, "items": engine.queue_get(req.get("id"))}
        if cmd == "queue_update":
            return {"ok": True, "item": engine.queue_update(req.get("id"), req.get("spec") or {},
                                                            confirm=bool(req.get("confirm")))}
        if cmd == "queue_move":
            return {"ok": True, "order": engine.queue_move(req.get("id"), req.get("index", 0))}
        if cmd == "clear_done":
            engine.clear_done()
            return {"ok": True}
        if cmd == "data":
            return {"ok": True, "data": engine.get_data(req.get("since") or 0)}
        if cmd == "ranges":
            return {"ok": True, "ranges": engine.set_ranges(req.get("ranges") or {})}
        if cmd == "sim_sample":                              # 模擬的樣品：1 kΩ 假負載／超導接面（只有模擬模式有）
            if engine.mode != "sim" or req.get("kind") not in ("load", "junction"):
                return {"ok": False, "error": "只有模擬模式可以選模擬的樣品"}
            engine.bk.sample = req["kind"]
            engine.note("模擬的樣品：" + ("超導接面（Ic 隨磁場、溫度變）" if req["kind"] == "junction" else "1 kΩ 電阻"))
            return {"ok": True, "kind": engine.bk.sample}
        if cmd == "abort":
            engine.abort(wait=0.3)                            # 介面不等它收尾完（電流歸零可能要好幾秒）；做到哪看狀態
            return {"ok": True}
        if cmd == "safe_stop":
            engine.safe_stop()
            return {"ok": True}
        if cmd == "shutdown":
            return {"ok": True, "shutdown": True}
        return {"ok": False, "error": f"不認得的指令 {cmd}"}
    except S.NeedConfirm as e:
        return {"ok": False, "need_confirm": True, "error": str(e)}
    except (S.LimitError, EngineBusy, B.BackendError, R.RangeError, SW.SpecError) as e:
        return {"ok": False, "error": str(e)}
    except OSError as e:
        return {"ok": False, "error": f"檔案或資料夾的問題：{e}"}
    except (TypeError, ValueError) as e:
        return {"ok": False, "error": f"數值不對：{e}"}


class _Handler(socketserver.StreamRequestHandler):
    def handle(self):
        line = self.rfile.readline(1_000_000)
        try:
            req = json.loads(line.decode("utf-8"))
        except ValueError:
            req = {}
        resp = handle(self.server.engine, req if isinstance(req, dict) else {}, self.server.token)
        self.wfile.write((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
        if resp.get("shutdown"):
            threading.Thread(target=self.server.stop, daemon=True).start()


class Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, engine, write_info=True):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.engine = engine
        self.token = secrets.token_hex(16)
        self.write_info = write_info
        if write_info:
            d = running_info()
            if d and d.get("pid") != os.getpid():
                self.server_close()
                raise EngineBusy(f"已經有一個量測引擎在跑（pid {d.get('pid')}）：同時只能一個程式控制儀器")
            tmp = info_path() + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"port": self.server_address[1], "token": self.token, "pid": os.getpid(),
                           "mode": engine.mode, "started": time.time()}, f)
            os.replace(tmp, info_path())

    def stop(self):
        try:
            self.engine.abort()
        finally:
            self.shutdown()

    def server_close(self):
        super().server_close()
        if getattr(self, "write_info", False):
            d = read_info()
            if d and d.get("pid") == os.getpid():
                try:
                    os.remove(info_path())
                except OSError:
                    pass


def serve(mode="sim", log=print):
    """`python -m lta measure engine [--real]`：開引擎、等指令，直到收到 shutdown。"""
    cfg = C.load(sim=(mode == "sim"))
    if mode == "real":
        from . import auth
        probs = C.real_mode_problems(cfg, auth.is_authorized())
        if probs:
            raise EngineBusy("真實模式還不能用：" + "；".join(probs))
    bk = B.make(cfg, mode)
    for m in bk.connect():
        log(m)
    eng = Engine(cfg, bk, mode)
    eng.refresh()
    eng.load_queue(P.path(f"queue_{mode}.json"))      # v2.94.0：上次排的還在（暫停中）
    from . import notify as NT
    eng.notify = NT.send_done
    srv = Server(eng)
    log(f"量測引擎（{'模擬' if mode == 'sim' else '真實'}）在 127.0.0.1:{srv.server_address[1]}")
    try:
        srv.serve_forever(poll_interval=0.2)
    finally:
        srv.server_close()
        bk.close()
