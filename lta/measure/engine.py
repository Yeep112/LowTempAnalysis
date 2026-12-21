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
        self.state = "idle"          # idle／ramping／stopping／error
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
                "fridge": self.cfg.get("fridge"), "ranges": dict(self.cfg.get("ranges") or {})}

    def set_ranges(self, ranges):
        """換 range／gain（v0.2.0）：只能在沒有動的時候換（換到一半換算會錯）。數值要 > 0；範圍外的由介面先問過。"""
        clean = {}
        for k, v in (ranges or {}).items():
            fv = float(v)
            if not (fv > 0) or math.isinf(fv):
                raise S.LimitError(f"{k} 要是大於 0 的數字")
            clean[str(k)] = fv
        with self._lock:
            if self.state in ("ramping", "stopping"):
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
            if self.state in ("ramping", "stopping"):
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
            if self.state == "ramping":
                self.state, self.job = "idle", None

    def safe_stop(self, wait=False):
        """停止正在做的，依序：電流歸零 → 閘極慢慢降回 0 →（設定要的話）磁場 → 其他 → 關輸出。"""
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
    except (S.LimitError, EngineBusy, B.BackendError, R.RangeError) as e:
        return {"ok": False, "error": str(e)}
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
