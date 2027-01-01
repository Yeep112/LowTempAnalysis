"""方波（±I 輪流切換）：走磁場 → 直接用方波試電流，找「只有一邊有電阻」的 → 量方波（v2.222.0，使用者 2027-01-01「軟體量測的部分也順帶修改」）。

和給使用者的 notebook（square_nb.py）同一套做法：
  · 磁場一定讀回來對過才加電流（第一版讀不到就安靜跳過，結果在錯的磁場量了一輪）。
  · 每個磁場都先走到 from、再往上走過去：磁場有磁滯，走法不一樣，正負差最多的位置會移。
  · **不用 IV 去猜電流**：掃 IV 會改變樣品的狀態（卡住的磁通會記得前一次的磁場、前一次掃的方向；有的樣品正負輪流掃幾次之後兩邊會變得差不多）。
    方波只有一邊會跳，狀態和掃 IV 不一樣 → 直接把電流由小到大、每一個都 ±I 各試兩輪，看哪一段只有一邊有電阻。找到什麼就是方波真的會發生的。
  · wash：每個磁場先正、負各掃到更大的電流一次，洗掉卡住的磁通，都從一樣的狀態開始。
  · 一段磁場（a ~ b）→ 每一格都試，挑範圍最寬、左右兩格也可以的；走過去再細一點試一次，照方波真的時間切、先切 +I 和先切 −I 各 3 輪都是同一邊才算
    （只有先切 +I 的話，「先跳的那一邊讓另一邊變大」的樣品也會畫出一模一樣的方波）。
安全和其他量測一樣：上限、速率、停止、出錯自動收尾都走引擎的（engine._ramp_to／_step_to／_sweep_failed）。
"""
from __future__ import annotations

import math
import statistics as ST

from . import config as C
from . import ranges as R
from . import safety as S
from . import sweep as SW

KEY = "square"
NEAR_B = 0.15e-3                                          # 讀回來的磁場差多少以內才加電流（T）
MAX_FIELDS, MAX_FIND = 12, 60
QUICK = 0.3                                               # 試電流的時候，每一下之前在 0 停多久（秒）
WASH_POINTS = 41                                          # 洗磁通的那一次分幾點走


def is_square(spec):
    return (spec or {}).get("template") == KEY


def parse_fields(text, unit=1e-3):
    """「-1.8, 1.6」「-2.6~-1.2, 0.9~2.3」（mT）→ [-1.8e-3, (0.9e-3, 2.3e-3)…]。空的、看不懂的 → SpecError。"""
    out = []
    for part in str(text or "").replace("，", ",").replace("、", ",").replace("；", ",").split(","):
        part = part.strip().replace("−", "-").replace("～", "~").replace("到", "~").replace(" ", "")
        if not part:
            continue
        try:
            got = [float(x) * unit for x in part.split("~")]
        except ValueError:
            raise SW.SpecError(f"磁場看不懂：「{part}」。一個磁場寫 1.6，一段寫 0.9~2.3，用逗號分開")
        if len(got) > 2:
            raise SW.SpecError(f"一段磁場只要頭和尾：「{part}」")
        out.append(got[0] if len(got) == 1 else (min(got), max(got)))
    if not out:
        raise SW.SpecError("要在哪些磁場量？一個磁場寫 1.6，要程式自己找就寫一段 0.9~2.3（mT）")
    return out


def _mT(B):
    return f"{1e3 * B:.4g}".replace("-", "−") + " mT"


def _ua(x):
    return f"{1e6 * x:.4g} μA"


SIDE = {1: "+I", -1: "−I"}


def find_grid(a, b, step):
    n = max(2, int(round((b - a) / step)) + 1)
    return [a + (b - a) * k / (n - 1) for k in range(n)]


def ladder(spec, step):
    """試電流的那幾個：start → top。"""
    n = max(1, int(round((spec["top"] - spec["start"]) / step)))
    return [spec["start"] + (spec["top"] - spec["start"]) * k / n for k in range(n + 1)]


def check(cfg, spec, current=None, confirm=False):
    """檢查：電流 ±top、每一個磁場、起點都在上限內；回傳整理好的 spec。數值不合理 → SpecError。"""
    outs, rds = cfg.get("outputs") or {}, cfg.get("readings") or {}
    I, fld = spec.get("sweep"), spec.get("field")
    if (outs.get(I) or {}).get("kind") != "current":
        raise SW.SpecError("方波要選電流源")
    if (outs.get(fld) or {}).get("kind") != "field":
        raise SW.SpecError("方波要選磁場")
    read = spec.get("read")
    if (rds.get(read) or {}).get("unit") != "V":
        raise SW.SpecError("方波要選一個電壓的讀值")

    def num(key, what, lo=None, whole=False, top=None):
        try:
            v = float(spec[key])
        except (KeyError, TypeError, ValueError):
            raise SW.SpecError(f"「{what}」要填數字")
        if not math.isfinite(v) or (lo is not None and v < lo) or (top is not None and v > top):
            raise SW.SpecError(f"「{what}」不合理：{v:g}")
        return int(round(v)) if whole else v
    top = num("top", "電流最大")
    if not top > 0:
        raise SW.SpecError("「電流最大」要大於 0")
    big = (cfg.get("safety") or {}).get("big_change")
    for v in (top, -top):
        S.check_target(I, outs[I], v, confirm=True)
    clean = {"template": KEY, "sweep": I, "field": fld, "read": read, "top": top}
    clean["start"] = num("start", "從多少開始試", 0.0) if spec.get("start") not in (None, "", 0) else top / 2
    clean["step"] = num("step", "電流一格") if spec.get("step") else float(f"{top / 75:.2g}")
    if not 0 < clean["start"] < top or not 0 < clean["step"] <= top / 5:
        raise SW.SpecError("「從多少開始試」要比「電流最大」小，電流一格也不能太大")
    clean["fine"] = 0.4 * clean["step"]
    clean["wash"] = num("wash", "洗磁通掃到") if spec.get("wash") not in (None, "", 0) else None
    if clean["wash"]:
        if clean["wash"] < top:
            raise SW.SpecError("「洗磁通掃到」要比「電流最大」大")
        S.check_target(I, outs[I], clean["wash"], confirm=True)
    amp = spec.get("amp")
    clean["amp"] = None if amp in (None, "", 0) else abs(num("amp", "方波電流"))
    if clean["amp"] and clean["amp"] >= top:
        raise SW.SpecError("「方波電流」要比「電流最大」小")
    fields = list(spec.get("fields") or [])
    if not fields:
        raise SW.SpecError("要在哪些磁場量？")
    if len(fields) > MAX_FIELDS:
        raise SW.SpecError(f"一次最多 {MAX_FIELDS} 個磁場")
    clean["fields"] = [float(b) if isinstance(b, (int, float)) else (float(min(b)), float(max(b))) for b in fields]
    clean["find_step"] = num("find_step", "找的時候一格", 1e-6) if spec.get("find_step") else 0.3e-3
    way = spec.get("from")
    clean["from"] = None if way in (None, "") else num("from", "先走到")
    ends = [b for f in clean["fields"] for b in (f if isinstance(f, tuple) else (f,))]
    for b in ends + ([] if clean["from"] is None else [clean["from"]]):
        S.check_target(fld, outs[fld], b, confirm=confirm, current=(current or {}).get(fld), big_change=big)
    for f in clean["fields"]:
        if isinstance(f, tuple) and len(find_grid(f[0], f[1], clean["find_step"])) > MAX_FIND:
            raise SW.SpecError(f"{_mT(f[0])} ~ {_mT(f[1])} 每 {_mT(clean['find_step'])} 一格太多了（最多 {MAX_FIND} 個磁場）")
    both = num("points", "每一邊讀幾次", 1, True, 10000) if spec.get("points") not in (None, "") else 50      # v2.222.0 排的：兩邊一樣多，只寫一個數字
    for key, what, lo, hi, usual in (("cycles", "交替幾輪", 1, 10000, 20), ("n_plus", "+I 讀幾次", 1, 10000, both), ("n_minus", "−I 讀幾次", 1, 10000, both), ("ivs", "量完再掃 IV 幾次", 0, 50, 1)):
        clean[key] = num(key, what, lo, True, hi) if spec.get(key) not in (None, "") else usual
    for key, what, usual in (("rest", "在 0 停多久", 1.0), ("wait", "加電流後等多久", 0.3), ("hold", "每一邊停多久", 8.0), ("iv_wait", "IV 每點等", 0.02), ("b_wait", "磁場到了再等", 10.0)):
        clean[key] = num(key, what, 0.0, top=600.0) if spec.get(key) not in (None, "") else usual
    clean["v_th"] = num("v_th", "電壓超過多少算跳", 0.0) if spec.get("v_th") else None
    clean.update(label=str(spec.get("label") or "").strip(), folder=SW.check_folder(spec.get("folder")), new_db=bool(spec.get("new_db")))
    return clean


def view(clean):
    """方波的設定 → 引擎開始量測時共用的那幾個名字（掃描的輸出、從哪到哪、讀哪一個）。"""
    return {"template": KEY, "sweep": clean["sweep"], "field": clean["field"], "start": 0.0, "stop": clean["top"], "points": len(ladder(clean, clean["step"])),
            "twoway": False, "fixed": {}, "read": [clean["read"]]}


def name_of(clean, temp_txt="", B=None):
    """run 的名字後半：說明, T_…, By_…mT（分析頁靠這個認溫度、磁場）。"""
    parts = [clean["label"]] if clean["label"] else []
    parts += [f"T_{temp_txt}"] if temp_txt else []
    parts += [f"{clean['axis']}_{1e3 * B:.4g}mT"] if B is not None else []
    return ", ".join(parts)


def iv_grid(clean):
    """選做的 IV：前面粗、start 之後細。"""
    low = find_grid(0.0, clean["start"], 2 * clean["step"])
    return low[:-1] + ladder(clean, clean["fine"])


def points_of(clean):
    """每個磁場最多讀幾次（進度用；兩邊都有電阻就停，通常用不到這麼多）。"""
    rough, fine = 4 * len(ladder(clean, clean["step"])), 4 * len(ladder(clean, clean["fine"]))
    return [(rough * len(find_grid(f[0], f[1], clean["find_step"])) if isinstance(f, tuple) else 0) + fine + clean["cycles"] * (clean["n_plus"] + clean["n_minus"]) + 4 * clean["ivs"] * len(iv_grid(clean))
            for f in clean["fields"]]


def plan(cfg, spec, current=None, confirm=False):
    """只檢查、不動（同 Engine.plan_sweep 的格式）。時間照「試到一半就兩邊都有電阻」估。"""
    clean = check(cfg, spec, current, confirm)
    o, fo = cfg["outputs"][clean["sweep"]], cfg["outputs"][clean["field"]]
    clean["axis"] = {"x_field": "Bx", "y_field": "By", "z_field": "Bz"}.get(C.db_name(clean["field"], fo), clean["field"])
    up = lambda x: 2 * S.ramp_seconds(0, x, o["rate"])      # noqa: E731
    one = QUICK + clean["wait"] / 3 + 0.1 + up(0.5 * (clean["start"] + clean["top"]))
    rough, fine = (0.5 * 4 * len(ladder(clean, clean[k])) * one for k in ("step", "fine"))
    wash = 2 * (up(clean["wash"]) + WASH_POINTS * (clean["iv_wait"] + 0.02) + clean["rest"]) if clean["wash"] else 0.0
    wave = 2 * ((clean["cycles"] + 8) * (clean["rest"] + clean["wait"] + up(clean["amp"] or 0.8 * clean["top"])) + clean["cycles"] * (clean["hold"] + 0.01 * (clean["n_plus"] + clean["n_minus"])))
    ivs = 2 * clean["ivs"] * (2 * len(iv_grid(clean)) * (clean["iv_wait"] + 0.02) + up(clean["top"]) + clean["rest"] + wash)
    secs, here = 0.0, 0.0 if (current or {}).get(clean["field"]) is None else float(current[clean["field"]])
    for f in clean["fields"]:
        way = [clean["from"]] if clean["from"] is not None else []
        n = len(find_grid(f[0], f[1], clean["find_step"])) if isinstance(f, tuple) else 0
        stops = way + ([f[0], f[1]] + way + [0.5 * (f[0] + f[1])] if n else [f])
        for b in stops:
            secs += S.ramp_seconds(here, b, fo["rate"])
            here = b
        secs += n * (rough + wash + 2) + fine + 4 * wash + wave + ivs + clean["b_wait"]
    from . import dbwriter as DW
    db = DW.pick_db(clean["folder"], clean["new_db"]) if clean["folder"] else ""
    text = "、".join(f"{_mT(f[0])}～{_mT(f[1])}（找）" if isinstance(f, tuple) else _mT(f) for f in clean["fields"])
    return {"spec": clean, "points": sum(points_of(clean)), "seconds": secs, "name": f"方波 {text}", "db": db, "dim": 1}


# ---------------------------------------------------------------------------
# 判斷（純函式；notebook 裡同一套）
# ---------------------------------------------------------------------------
def kind_of(plus, minus, n):
    """±I 各試 n 次、有電阻的次數 → 1／−1 = 只有那一邊、而且每次都有；0 = 都沒有；2 = 其他（兩邊都有、時有時無）。"""
    if not plus and not minus:
        return 0
    return 1 if (plus, minus) == (n, 0) else -1 if (plus, minus) == (0, n) else 2


def longest(got):
    """[(電流, kind_of)…] 裡「只有一邊有電阻」最長的一段 → (哪一邊, 從多少, 到多少)；沒有 → (0, 0.0, 0.0)。"""
    best, k = (0, 0.0, 0.0), 0
    while k < len(got):
        m = k
        while m + 1 < len(got) and got[m + 1][1] == got[k][1]:
            m += 1
        if abs(got[k][1]) == 1 and (best[0] == 0 or got[m][0] - got[k][0] > best[2] - best[1]):
            best = (got[k][1], got[k][0], got[m][0])
        k = m + 1
    return best


def why_not(got):
    """沒有「只有一邊有電阻」的電流，是哪一種（寫在紀錄裡，知道要改哪一格）。"""
    kinds = [k for _a, k in got]
    if not any(kinds):
        return f"到 {_ua(got[-1][0])} 兩邊都還是超導：電流最大不夠"
    if kinds[0] == 2:
        return f"{_ua(got[0][0])} 就兩邊都有電阻了：「從多少開始試」改小"
    return "沒有「只有一邊有電阻」的電流（兩邊差不多同時跳）"


def ranked(rows):
    """rows = [(磁場, 哪一邊, 從多少, 到多少)…]（由小到大）→ 可以用的，好的排前面：左右的磁場也可以（同一邊）的、寬的、在中間的。"""
    wide = [q[1] * (q[3] - q[2] + 1e-15) if q[1] else 0.0 for q in rows]
    near = [min(math.copysign(1, wide[k]) * x for x in wide[max(k - 1, 0):k + 2]) for k in range(len(rows))]
    use = [k for k in range(len(rows)) if wide[k]]
    mid = ST.mean(use) if use else 0.0
    return [rows[k] for k in sorted(use, key=lambda k: (-max(near[k], 0.0), -abs(wide[k]), abs(k - mid)))]


# ---------------------------------------------------------------------------
# 量
# ---------------------------------------------------------------------------
class _Stop(Exception):
    """按了停止：一路退出去，照其他量測的方式收尾。"""


class Runner:
    def __init__(self, eng, spec, plan_):
        self.e, self.sp, self.plan = eng, spec, plan_
        self.o, self.fo = eng.cfg["outputs"][spec["sweep"]], eng.cfg["outputs"][spec["field"]]
        self.rd = eng.cfg["readings"][spec["read"]]
        self.xdb, self.bdb, self.ydb = C.db_name(spec["sweep"], self.o), C.db_name(spec["field"], self.fo), C.db_name(spec["read"], self.rd, reading=True)
        self.writer, self.runs, self.waves, self.done, self.th = None, [], [], 0, None

    # ---- 一步一步 ----
    def must(self, ok):
        if not ok:
            raise _Stop()

    def volt(self):
        v = float(self.e.bk.get(self.rd["param"])) / self.e._scale(self.rd)
        self.e.readings[self.sp["read"]] = v
        return v

    def rest(self):
        """電流回 0、停一下；回傳電壓的零點。"""
        self.must(self.e._ramp_to(self.sp["sweep"], 0.0))
        self.must(self.e._wait(self.sp["rest"]))
        return ST.median([self.volt() for _ in range(5)])

    def go(self, B, settle):
        """走到 B：電流先回 0；讀回來對過才往下（不對 → 出錯、自動收尾，不會加電流）。"""
        from . import backend as BK
        self.must(self.e._ramp_to(self.sp["sweep"], 0.0))
        self.must(self.e._ramp_to(self.sp["field"], B, why=f"磁場走到 {_mT(B)}"))
        self.must(self.e._wait(settle))
        now = self.e._phys(self.sp["field"], float(self.e.bk.get(self.fo["param"])))
        if abs(now - B) > NEAR_B:
            raise BK.BackendError(f"磁場讀到 {_mT(now)}，要的是 {_mT(B)}：沒有加電流")

    def open(self, title, params, name, xname, xunit, yunits):
        """開一筆 run，即時曲線也換成這一筆。"""
        from . import dbwriter as DW
        sp, e = self.sp, self.e
        meta = {"template": KEY, "spec": sp, "ranges": dict(e.cfg.get("ranges") or {}), "T_sample_start": self.T, "mode": e.mode, "app": "LowTempAnalysis"}
        self.writer = DW.make(e.mode, self.plan["db"], params, name, title, meta, getattr(e.bk, "station", None))
        self.runs.append(self.writer.run_id)
        with e.data_lock:
            e.data.update(x=[], s=[], d=[], ys={k: [] for k in yunits}, xname=xname, xunit=xunit, yunits=dict(yunits), name=name, run_id=self.writer.run_id)
        return self.writer

    def add(self, row, x, ys):
        self.writer.add(row)
        with self.e.data_lock:
            self.e.data["x"].append(x)
            for k, v in ys.items():
                self.e.data["ys"][k].append(v)

    def tick(self, n=1):
        self.done += n
        with self.e._lock:
            if self.e.job:
                self.e.job["done"] = min(self.done, self.plan["points"])

    def close(self):
        w, self.writer = self.writer, None
        if w is not None:
            w.finish()

    def say(self, text):
        """狀態列：現在是哪一段（只給介面看）。"""
        with self.e._lock:
            if self.e.job is not None:
                self.e.job["phase"] = {"why": text, "note": True}

    def sweep(self, sign, save, back=False):
        """IV 的一段：0 → sign × top；back：接著從 sign × top → 0。每一點存檔。"""
        grid = iv_grid(self.sp)
        prev = sign * grid[-1] if back else 0.0
        if not back:
            self.rest()
        for x in grid[::-1] if back else grid:
            self.must(self.e._step_to(self.sp["sweep"], prev, sign * x, self.o))
            prev = sign * x
            self.must(self.e._wait(self.sp["iv_wait"]))
            save(prev, self.volt())
            self.tick()

    def scale(self):
        """電壓超過多少算有電阻：填的；沒填就到最大電流讀一次，取它的 5 %（至少雜訊的 10 倍）。"""
        if self.sp["v_th"]:
            return self.sp["v_th"]
        self.rest()
        quiet = [self.volt() for _ in range(9)]
        zero = ST.median(quiet)
        self.must(self.e._ramp_to(self.sp["sweep"], self.sp["top"], why="先看最大電流的電壓"))
        self.must(self.e._wait(self.sp["wait"]))
        top = abs(ST.median([self.volt() for _ in range(3)]) - zero)
        self.must(self.e._ramp_to(self.sp["sweep"], 0.0))
        noise = 1.4826 * ST.median(abs(v - zero) for v in quiet)
        if top <= max(20 * noise, 1e-12):
            self.e.note("⚠ 掃到最大電流都沒有電壓：可能還是超導（電流最大不夠），或接線、讀值不對")
        return max(0.05 * top, 10 * noise, 1e-12)

    def try_wave(self, amp, cycles, pause, first=1):
        """+amp、−amp 輪流 cycles 次（first = 先切哪一邊）→ (+ 有電阻幾次, − 有電阻幾次, {1／−1: 最後一次的電壓})。"""
        n, last = {1: 0, -1: 0}, {}
        for _ in range(cycles):
            for s in (first, -first):
                self.must(self.e._ramp_to(self.sp["sweep"], 0.0))
                self.must(self.e._wait(pause))
                v0 = ST.median([self.volt() for _ in range(3)])
                self.must(self.e._ramp_to(self.sp["sweep"], s * amp))
                self.must(self.e._wait(self.sp["wait"] / 3))
                last[s] = ST.median([self.volt() for _ in range(3)]) - v0
                n[s] += abs(last[s]) > self.th
        self.must(self.e._ramp_to(self.sp["sweep"], 0.0))
        return n[1], n[-1], last

    def climb(self, step, save=None):
        """電流由小到大，每一個 ±I 各試兩輪；兩邊都每次有電阻就停。→ [(電流, kind_of)…]。"""
        out = []
        for amp in ladder(self.sp, step):
            p, m, last = self.try_wave(amp, 2, QUICK)
            out.append((amp, kind_of(p, m, 2)))
            if save:
                save(amp, last)
            self.tick(4)
            if p == m == 2:
                break
        return out

    def wash(self, first=1):
        """正、負各掃到 wash 一次：把卡住的磁通洗掉，每個磁場都從一樣的狀態開始。沒填就不做。
        接下來要先量哪一邊，就先洗那一邊：+I、−I 的經過剛好鏡像，比起來才公平。"""
        for sign in (first, -first) if self.sp["wash"] else ():
            self.rest()
            prev = 0.0
            for k in range(1, WASH_POINTS):
                x = sign * self.sp["wash"] * k / (WASH_POINTS - 1)
                self.must(self.e._step_to(self.sp["sweep"], prev, x, self.o))
                prev = x
                self.must(self.e._wait(self.sp["iv_wait"]))
            self.must(self.e._ramp_to(self.sp["sweep"], 0.0))

    # ---- 找 → 定電流 → 量方波 ----
    def find(self, a, b):
        """一段磁場：每一個都洗掉、試電流（存成一筆 switch_map）→ ranked 的結果。"""
        sp, e, Bs, rows = self.sp, self.e, find_grid(a, b, self.sp["find_step"]), []
        y = {"V_plus": "V", "V_minus": "V"}
        tail = name_of(sp, self.temp)
        self.open("switch_map", [(self.bdb, "T", []), (self.xdb, "A", [])] + [(n, u, [self.bdb, self.xdb]) for n, u in y.items()], "switch_map" + (f"_{tail}" if tail else ""), sp["sweep"], "A", y)
        for k, B in enumerate(Bs, 1):
            self.go(B, min(2.0, sp["b_wait"]))
            self.say(f"找磁場和電流：{_mT(B)}，第 {k} / {len(Bs)} 個")
            self.wash()
            with e.data_lock:                              # 即時曲線：這個磁場的電流 → 正、負兩邊的電壓
                e.data.update(x=[], s=[], d=[], ys={n: [] for n in y})
            got = self.climb(sp["step"], lambda amp, v, B=B: self.add({self.bdb: B, self.xdb: amp, "V_plus": v[1], "V_minus": v[-1]}, amp, {"V_plus": v[1], "V_minus": v[-1]}))
            on, lo, hi = longest(got)
            rows.append((B, on, lo, hi))
            e.note(f"{_mT(B)}：" + (f"只有 {SIDE[on]} 有電阻，{_ua(lo)} ~ {_ua(hi)}" if on else why_not(got)))
        self.close()
        good = ranked(rows)
        if not good:
            e.note(f"✗ {_mT(a)} ~ {_mT(b)}：這一段磁場都沒有「只有一邊有電阻」的電流，不量方波")
        return good

    def settle(self, B, on=None):
        """停在 B：洗掉、細一點再試一次，定方波的電流；照方波真的時間、先切哪一邊都試，各 3 輪都對才算。→ 電流，不行 → None。"""
        self.say(f"{_mT(B)} 定方波的電流")
        self.wash()
        got = self.climb(self.sp["fine"])
        s, lo, hi = longest(got)
        if not s or on not in (None, s):
            self.e.note(f"✗ {_mT(B)}：" + ("再試一次的時候沒有了" if on else why_not(got)))
            return None
        edge = self.sp["fine"]
        amp = self.sp["amp"] if self.sp["amp"] and lo + edge <= self.sp["amp"] <= hi - edge else 0.5 * (lo + hi)
        for first in (1, -1):                              # 先切 +I、先切 −I 都要是同一邊：不然只是先後順序造成的（先跳的那一邊讓另一邊的 Ic 變大），不是二極體
            self.wash(first)
            p, m, _v = self.try_wave(amp, 3, self.sp["rest"], first)
            if kind_of(p, m, 3) != s:
                self.e.note(f"✗ {_mT(B)}：{_ua(amp)}，先切 {SIDE[first]}：3 輪裡 +I {p} 次、−I {m} 次有電阻"
                            + ("。換一邊先切，有電阻的就換邊：是先後順序造成的，不是二極體" if kind_of(p, m, 3) == -s else "，沒有每次都對"))
                return None
        self.e.note(f"✓ {_mT(B)}：{_ua(lo)} ~ {_ua(hi)} 只有 {SIDE[s]} 有電阻，方波用 {_ua(amp)}（先切 +I、先切 −I 都一樣）" + ("（填的不在裡面，改用正中間）" if self.sp["amp"] and amp != self.sp["amp"] else "")
                    + ("。⚠ 範圍很窄，容易切錯" if hi - lo < 2 * edge else ""))
        return amp

    def iv(self, B):
        """正、負各掃 ivs 次，往外（0 → ±I）、往回（±I → 0）各存一筆（v2.223.0 起有往回走）：分析頁「超導二極體的 IV」四筆一起選就是論文那張圖。
        每一邊之前都先洗過；不洗的話照 + − − + 的順序，看得出會不會記得前一次掃的方向。
        量完方波才做：掃 IV 會改變樣品的狀態。"""
        order = (([1, -1] if self.sp["wash"] else [1, -1, -1, 1]) * self.sp["ivs"])[:2 * self.sp["ivs"]]
        for n, s in enumerate(order):
            self.say(f"{_mT(B)} 量 IV：第 {n + 1} / {len(order)} 次")
            self.wash(s)
            sign = "+" if s > 0 else "-"
            for back, tail in ((False, f"I_0_I{sign}"), (True, f"I_I{sign}_0")):
                self.open("IV", [(self.xdb, "A", []), (self.ydb, "V", [self.xdb])], "IV_" + name_of(self.sp, self.temp, B) + f", {tail}", self.sp["sweep"], "A", {self.sp["read"]: "V"})
                self.sweep(s, lambda i, v: self.add({self.xdb: i, self.ydb: v}, i, {self.sp["read"]: v}), back)
                self.close()
            self.must(self.e._ramp_to(self.sp["sweep"], 0.0))

    def wave(self, B, amp):
        """0 → +amp 讀 n_plus 次 → 0 → −amp 讀 n_minus 次 … 輪流，連時間一起存（分析頁「±I 輪流切換」畫成電流、電壓兩個軸的那張圖）。先洗掉、切 2 輪不算。"""
        sp, k = self.sp, 0
        self.say(f"{_mT(B)} 量方波：先切 2 輪不算")
        self.wash()
        p, m, _v = self.try_wave(amp, 2, sp["rest"])
        if abs(kind_of(p, m, 2)) != 1:
            self.e.note(f"✗ {_mT(B)}：開始之前切 2 輪，不是每次都只有一邊有電阻，沒有量")
            return False
        y = {sp["read"]: "V", sp["sweep"]: "A"}
        self.open("IV_switch", [("count", "", []), (self.xdb, "A", ["count"]), (self.ydb, "V", ["count"]), ("elapsed_time", "s", ["count"])], "IV_switch_" + name_of(sp, self.temp, B), "count", "", y)
        run, t0 = self.writer.run_id, self.e.clock()
        for c in range(sp["cycles"]):
            self.say(f"{_mT(B)} 量方波：第 {c + 1} / {sp['cycles']} 輪")
            for s, n in ((1, sp["n_plus"]), (-1, sp["n_minus"])):
                self.rest()
                self.must(self.e._ramp_to(sp["sweep"], s * amp))
                self.must(self.e._wait(sp["wait"]))
                for _n in range(n):
                    v = self.volt()
                    self.add({"count": k, self.xdb: s * amp, self.ydb: v, "elapsed_time": self.e.clock() - t0}, k, {sp["read"]: v, sp["sweep"]: s * amp})
                    k += 1
                    self.tick()
                    self.must(self.e._wait(sp["hold"] / n))
        self.close()
        self.waves.append(run)
        self.e.note(f"run {run}：{_mT(B)} 的方波，{sp['cycles']} 輪")
        return True

    def all(self):
        self.T = self.e._temp_meta()
        self.temp = SW.fmt_T(self.T) if self.T is not None else ""
        goal, way = 0, self.sp["from"]
        for f, n in zip(self.sp["fields"], points_of(self.sp)):
            goal += n
            if way is not None:
                self.go(way, 0.0)
            find = isinstance(f, (tuple, list))
            if self.th is None:
                if way is None:                            # 在先走到的那個磁場看就好，不用多走一趟
                    self.go(f[0] if find else f, min(2.0, self.sp["b_wait"]))
                self.th = self.scale()
            for B, on, *_w in (self.find(*f)[:3] if find else [(f, None)]):      # 找到的最好三個，一個一個走過去真的試
                if find and way is not None:
                    self.go(way, 0.0)
                self.go(B, self.sp["b_wait"])
                amp = self.settle(B, on)
                if amp is not None and self.wave(B, amp):
                    self.iv(B)
                    break
            self.done = goal                               # 兩邊都有電阻就停的那些也算過去了，進度才不會卡住
            self.tick(0)


def run(eng, spec, _xs, plan_):
    """引擎的背景執行緒跑這個（和 _run_sweep 同樣的收尾）。"""
    from . import backend as BK
    from . import dbwriter as DW
    job, aborted, name = Runner(eng, spec, plan_), False, spec["sweep"]
    try:
        try:
            job.all()
        except _Stop:
            aborted = True
        job.close()
        eng._abort.clear()
        eng._ramp_to(name, 0.0, abortable=False, why="停止：歸零" if aborted else "量完歸零")
        eng._released.set()                                # 之後只剩記錄和通知，不碰儀器了
        eng.result = {"db": plan_["db"], "run_id": (job.waves or job.runs or [None])[-1], "runs": list(job.waves or job.runs), "name": plan_["name"],
                      "points": job.done, "aborted": aborted, "waves": len(job.waves), "fields": len(spec["fields"])}
        n = len(spec["fields"])
        eng.note("方波停在一半（已經量到的有存）" if aborted else f"方波量完：{n} 個磁場裡量了 {len(job.waves)} 個" + ("" if len(job.waves) == n else "，其他的為什麼沒量看上面的 ✗"))
        with eng._lock:
            if eng.state == "measuring":
                eng.state, eng.job = "idle", None
        eng._finished(not aborted)
    except (BK.BackendError, DW.WriterError, S.LimitError, R.RangeError, OSError, TypeError, ValueError) as e:
        eng._sweep_failed(job.writer, plan_, e)
    except Exception as e:                                 # 沒想到的錯：一樣自動安全收尾（同 _run_sweep）
        eng._sweep_failed(job.writer, plan_, RuntimeError(f"{type(e).__name__}：{e}"))
    finally:
        eng._released.set()
