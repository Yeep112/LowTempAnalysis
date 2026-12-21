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
        self._qid = 0
        self.error = ""
        self.log = deque(maxlen=200)
        self._abort = threading.Event()
        self._lock = threading.RLock()
        self._worker = None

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
                "queue": [{k: q[k] for k in ("id", "name", "points", "seconds", "dim")} for q in self.queue],
                "queue_on": self.queue_on}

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
            steps = S.ramp(cur, target, o["rate"], self.dt)
            self.job = {"name": name, "target": target, "start": cur, "t0": time.time(), "steps": len(steps), "done": 0,
                        "seconds": S.ramp_seconds(cur, target, o["rate"])}
            self.state = "ramping"
            self._abort.clear()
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
        if SW.is_2d(spec):
            clean, ss, fs = SW.check2d(self.cfg, spec, current=cur, confirm=confirm)
            db = DW.pick_db(clean["folder"], clean["new_db"]) if clean["folder"] else ""
            return {"spec": clean, "points": len(ss) * len(fs), "seconds": SW.estimate2d(self.cfg, clean, ss, fs, cur),
                    "name": SW.run_name2d(clean, self.cfg), "db": db, "dim": 2, "shape": [len(ss), len(fs)]}
        clean, xs = SW.check(self.cfg, spec, current=cur, confirm=confirm)
        db = DW.pick_db(clean["folder"], clean["new_db"]) if clean["folder"] else ""
        return {"spec": clean, "points": len(xs), "seconds": SW.estimate_seconds(self.cfg, clean, xs, cur),
                "name": SW.run_name(clean, self.cfg), "db": db, "dim": 1}

    def start_sweep(self, spec, confirm=False, wait=False):
        with self._lock:
            if self.state in ("ramping", "measuring", "stopping"):
                raise EngineBusy("正在動，等這次做完或按「停止這次」")
            if self.state == "error":
                raise EngineBusy(f"之前出錯了（{self.error}），先按「安全停止」或重新連線")
            plan = self.plan_sweep(spec, confirm=confirm)
            if not plan["db"]:
                raise SW.SpecError("還沒選樣品資料夾（.db 要放哪）")
            clean = plan["spec"]
            two = plan["dim"] == 2
            xs = SW.setpoints(clean["start"], clean["stop"], clean["points"], clean["twoway"])
            o = self.cfg["outputs"][clean["sweep"]]
            so = self.cfg["outputs"][clean["slow"]] if two else {}
            with self.data_lock:
                self.data = {"x": [], "s": [], "ys": {r: [] for r in clean["read"]}, "xname": clean["sweep"],
                             "xunit": o.get("unit", ""), "yunits": {r: self.cfg["readings"][r].get("unit", "")
                                                                    for r in clean["read"]},
                             "sname": clean.get("slow"), "sunit": so.get("unit", ""), "dim": plan["dim"],
                             "shape": plan.get("shape"), "slow_values": (SW.setpoints(clean["slow_start"], clean["slow_stop"],
                                                                                      clean["slow_points"]) if two else None),
                             "name": plan["name"], "db": plan["db"], "run_id": None, "template": clean["template"]}
            self.result = None
            title = (SW.TEMPLATES2D if two else SW.TEMPLATES)[clean["template"]]["title"]
            self.job = {"name": f"量測 {title}", "kind": "sweep", "target": clean["stop"],
                        "start": clean["start"], "t0": time.time(), "steps": plan["points"], "done": 0,
                        "seconds": plan["seconds"]}
            self.state = "measuring"
            self._abort.clear()
            self.note(f"開始量測：{plan['name']}（{plan['points']} 點，約 {SW.fmt_seconds(plan['seconds'])}）→ {plan['db']}")
            self._worker = threading.Thread(target=self._run_sweep2d if two else self._run_sweep, args=(clean, xs, plan),
                                            daemon=True)
            self._worker.start()
        if wait:
            self._worker.join()
        return dict(self.job or {}, db=plan["db"], name=plan["name"])

    def _ramp_to(self, name, target, abortable=True):
        o = self.cfg["outputs"][name]
        cur = self.values.get(name)
        if cur is None:
            cur = self._phys(name, float(self.bk.get(o["param"])))
        for v in S.ramp(cur, target, o["rate"], self.dt):
            if abortable and self._abort.is_set():
                return False
            self._apply(name, v)
            self.sleep(self.dt)
        return True

    def _temp_meta(self):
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
            for fn, fv in spec["fixed"].items():                      # 1. 固定的輸出（例如偏壓電流）先走斜坡
                self.note(f"量測前：{fn} → {fv:g}")
                if not self._ramp_to(fn, fv):
                    aborted = True
                    break
            if not aborted:                                          # 2. 掃描的輸出走到起點
                aborted = not self._ramp_to(name, xs[0])
            if not aborted:
                T = self._temp_meta()
                temp_txt = (f"{T * 1e3:.0f}mK" if T < 1 else f"{T:.3g}K") if T is not None else ""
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
                    if i:
                        for v in S.ramp(prev, x, o["rate"], self.dt)[:-1]:   # 點距比速率大：中間補斜坡
                            self._apply(name, v)
                            self.sleep(self.dt)
                    self._apply(name, x)
                    prev = x
                    if spec["delay"]:
                        self.sleep(spec["delay"])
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
                self._ramp_to(name, 0.0, abortable=False)
            elif after == "start" and not aborted:
                self._ramp_to(name, xs[0], abortable=False)
            n = len(self.data["x"]) if self.data else 0
            self.result = {"db": plan["db"], "run_id": writer.run_id if writer else None, "name": (self.data or {}).get("name"),
                           "points": n, "aborted": aborted}
            self.note(("量測停在第 %d 點" % n if aborted else "量測完成：%d 點" % n)
                      + (f"（run {writer.run_id}）" if writer else ""))
            with self._lock:
                if self.state == "measuring":
                    self.state, self.job = "idle", None
            self._queue_next(not aborted)
        except (B.BackendError, DW.WriterError, S.LimitError, R.RangeError, OSError, TypeError, ValueError) as e:
            self._sweep_failed(writer, plan, e)

    def _sweep_failed(self, writer, plan, e):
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
        self._fail(f"量測中斷：{e}")

    def _run_sweep2d(self, spec, xs, plan):
        """2D：慢軸一個值一個值走（照速率），每個值快軸從起點掃到終點、再照速率走回起點。"""
        from . import dbwriter as DW
        fast, slow = spec["sweep"], spec["slow"]
        fo, so = self.cfg["outputs"][fast], self.cfg["outputs"][slow]
        rds = self.cfg["readings"]
        ss = SW.setpoints(spec["slow_start"], spec["slow_stop"], spec["slow_points"])
        writer = None
        aborted = False
        try:
            for fn, fv in spec["fixed"].items():
                self.note(f"量測前：{fn} → {fv:g}")
                if not self._ramp_to(fn, fv):
                    aborted = True
                    break
            if not aborted:
                aborted = not (self._ramp_to(slow, ss[0]) and self._ramp_to(fast, xs[0]))
            if not aborted:
                T = self._temp_meta()
                temp_txt = (f"{T * 1e3:.0f}mK" if T < 1 else f"{T:.3g}K") if T is not None else ""
                run = SW.run_name2d(spec, self.cfg, temp_txt)
                sdb, xdb = C.db_name(slow, so), C.db_name(fast, fo)
                params = [(sdb, so.get("unit", ""), []), (xdb, fo.get("unit", ""), [])] + \
                    [(C.db_name(r, rds[r], reading=True), rds[r].get("unit", ""), [sdb, xdb]) for r in spec["read"]]
                meta = {"template": spec["template"], "spec": spec, "ranges": dict(self.cfg.get("ranges") or {}),
                        "T_sample_start": T, "mode": self.mode, "app": "LowTempAnalysis", "dim": 2}
                writer = DW.make(self.mode, plan["db"], params, run,
                                 SW.TEMPLATES2D[spec["template"]]["title"].split("（")[0], meta,
                                 getattr(self.bk, "station", None))
                with self.data_lock:
                    self.data.update(name=run, run_id=writer.run_id)
                self.note(f"run {writer.run_id}：{run}")
                k = 0
                for j, sv in enumerate(ss):
                    if self._abort.is_set() or not self._ramp_to(slow, sv):
                        aborted = True
                        break
                    if j and not self._ramp_to(fast, xs[0]):          # 快軸照速率走回起點（不跳）
                        aborted = True
                        break
                    prev = xs[0]
                    for i, x in enumerate(xs):
                        if self._abort.is_set():
                            aborted = True
                            break
                        if i:
                            for v in S.ramp(prev, x, fo["rate"], self.dt)[:-1]:
                                self._apply(fast, v)
                                self.sleep(self.dt)
                        self._apply(fast, x)
                        prev = x
                        if spec["delay"]:
                            self.sleep(spec["delay"])
                        row = {sdb: sv, xdb: x}
                        ys = {}
                        for r in spec["read"]:
                            val = float(self.bk.get(rds[r]["param"])) / self._scale(rds[r])
                            row[C.db_name(r, rds[r], reading=True)] = val
                            ys[r] = val
                            self.readings[r] = val
                        writer.add(row)
                        k += 1
                        with self.data_lock:
                            self.data["x"].append(x)
                            self.data["s"].append(sv)
                            for r, v in ys.items():
                                self.data["ys"][r].append(v)
                        with self._lock:
                            if self.job:
                                self.job["done"] = k
                    if aborted:
                        break
            if writer is not None:
                writer.finish()
            self._abort.clear()
            if spec["after"] == "zero" or (aborted and fo.get("kind") == "current"):
                self._ramp_to(fast, 0.0, abortable=False)
            elif spec["after"] == "start" and not aborted:
                self._ramp_to(fast, xs[0], abortable=False)
            n = len(self.data["x"]) if self.data else 0
            self.result = {"db": plan["db"], "run_id": writer.run_id if writer else None, "name": (self.data or {}).get("name"),
                           "points": n, "aborted": aborted, "dim": 2}
            self.note(("2D 量測停在第 %d 點" % n if aborted else "2D 量測完成：%d 點" % n)
                      + (f"（run {writer.run_id}）" if writer else ""))
            with self._lock:
                if self.state == "measuring":
                    self.state, self.job = "idle", None
            self._queue_next(not aborted)
        except (B.BackendError, DW.WriterError, S.LimitError, R.RangeError, OSError, TypeError, ValueError) as e:
            self._sweep_failed(writer, plan, e)

    # ---- 排隊（v2.92.0）----
    def enqueue(self, spec, confirm=False):
        """加到排隊（先檢查：上限、讀值、資料夾；大幅改變要在這時候確認）。"""
        plan = self.plan_sweep(spec, confirm=confirm)
        if not plan["db"]:
            raise SW.SpecError("還沒選樣品資料夾（.db 要放哪）")
        with self._lock:
            self._qid += 1
            item = {"id": self._qid, "spec": spec, "confirm": bool(confirm), "name": plan["name"], "points": plan["points"],
                    "seconds": plan["seconds"], "dim": plan["dim"]}
            self.queue.append(item)
        self.note(f"排隊 #{item['id']}：{item['name']}（{item['points']} 點）")
        return item

    def unqueue(self, qid=None):
        with self._lock:
            before = len(self.queue)
            self.queue = [] if qid is None else [q for q in self.queue if q["id"] != int(qid)]
            if not self.queue:
                self.queue_on = False
            return before - len(self.queue)

    def queue_start(self):
        """開始排隊：現在沒在動就馬上做第一個，之後一個做完自動接下一個。"""
        with self._lock:
            if not self.queue:
                raise SW.SpecError("排隊是空的")
            self.queue_on = True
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
        try:
            return self.start_sweep(item["spec"], confirm=item["confirm"])
        except (SW.SpecError, S.LimitError, EngineBusy, B.BackendError, R.RangeError, OSError, ValueError) as e:
            self.queue_on = False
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
                    "s": d.get("s", [])[since:], "sname": d.get("sname"), "sunit": d.get("sunit"), "dim": d.get("dim", 1),
                    "shape": d.get("shape"), "slow_values": d.get("slow_values"),
                    "xname": d["xname"], "xunit": d["xunit"], "yunits": d["yunits"], "name": d["name"], "db": d["db"],
                    "run_id": d["run_id"], "template": d["template"]}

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
                self.state = "error"

    def abort(self):
        self._abort.set()
        if self._worker and self._worker is not threading.current_thread():
            self._worker.join(timeout=5)
        with self._lock:
            if self.state in ("ramping", "measuring"):
                self.state, self.job = "idle", None

    def safe_stop(self, wait=False):
        """停止正在做的，依序：電流歸零 → 閘極慢慢降回 0 →（設定要的話）磁場 → 其他 → 關輸出。排隊一起暫停。"""
        self.queue_on = False
        self.abort()
        with self._lock:
            self.state = "stopping"
            self.job = {"name": "安全停止", "target": 0, "start": 0, "t0": time.time(), "steps": 0, "done": 0, "seconds": 0}
        t = threading.Thread(target=self._safe_stop_thread, daemon=True)
        t.start()
        if wait:
            t.join()

    def _safe_stop_thread(self):
        ok = self._safe_stop_run()
        with self._lock:
            self.job = None
            if ok:
                self.state, self.error = "idle", ""
            else:
                self.state = "error"

    def _safe_stop_run(self):
        self.note("安全停止：開始")
        ok = True
        self.refresh()
        for name, _zero in S.stop_plan(self.cfg, self.values):
            o = self.cfg["outputs"][name]
            cur = self.values.get(name)
            try:
                if cur is None:
                    cur = self._phys(name, float(self.bk.get(o["param"])))
                for v in S.ramp(cur, 0.0, o["rate"], self.dt):
                    self._apply(name, v)
                    self.sleep(self.dt)
                self.note(f"安全停止：{name} → 0")
            except (B.BackendError, S.LimitError, TypeError, ValueError) as e:
                ok = False
                self.note(f"✗ 安全停止：{name} 沒辦法歸零（{e}）——請到儀器上手動處理")
        for off in self.cfg.get("off") or []:
            try:
                self.bk.set(off["param"], off.get("value", 0))
                self.note(f"安全停止：關掉 {off['param']}")
            except (B.BackendError, KeyError) as e:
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
        if cmd == "data":
            return {"ok": True, "data": engine.get_data(req.get("since") or 0)}
        if cmd == "ranges":
            return {"ok": True, "ranges": engine.set_ranges(req.get("ranges") or {})}
        if cmd == "abort":
            engine.abort()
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
    srv = Server(eng)
    log(f"量測引擎（{'模擬' if mode == 'sim' else '真實'}）在 127.0.0.1:{srv.server_address[1]}")
    try:
        srv.serve_forever(poll_interval=0.2)
    finally:
        srv.server_close()
        bk.close()
