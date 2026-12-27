"""1D 量測的範本（v2.89.0，第 2 階段）：IV（給 I 量 V）、VI（給 V 量 I）、閘極掃描。純函式，引擎、控制台、測試共用。

一次量測 = 一個 spec（dict）：
    {"template": "IV" | "VI" | "gate",
     "sweep": "I",                        # 掃哪個輸出（引擎設定裡的名稱）
     "start": -1e-6, "stop": 1e-6, "points": 201,
     "twoway": False,                     # 來回：start → stop → start（同一個 run，LowTempAnalysis 會分成兩段）
     "delay": 0.05,                       # 每一點設好之後等多久再讀（秒）
     "read": ["V"],                       # 要記的讀值
     "fixed": {"I": 1e-7},                # 量之前先（走斜坡）設好的其他輸出，例如閘極掃描時的偏壓電流
     "after": "zero" | "start" | "stay",  # 量完掃描的輸出：歸零（電流源的預設）、回起點、留著（閘極的預設）
     "label": "I+_1, V+_2, V-_3, I-_4",   # 自己加的說明（接點…），和範本、溫度組成 run 的名字
     "folder": "D:\\data\\…\\樣品資料夾",  # .db 放哪（同實驗室的 init_database.py：notebook 的資料夾）
     "new_db": False}                     # True：開新的 .db；False：接著用這個資料夾最新的
每一點之間一樣照輸出的速率走（點距太大時中間會補斜坡），每一個設定值都先檢查上限。
"""
from __future__ import annotations

import math
import ntpath
import os

from . import config as C
from . import safety as S

TEMPLATES = {
    "IV": {"title": "IV（給 I 量 V，4 點）", "kinds": ("current",), "read_unit": "V", "after": "zero"},
    "VI": {"title": "VI（給 V 量 I，2 點）", "kinds": ("other",), "units": ("V",), "read_unit": "A", "after": "zero"},
    "gate": {"title": "閘極掃描", "kinds": ("gate",), "read_unit": None, "after": "stay"},
}
MAX_POINTS = 100_000


class SpecError(ValueError):
    pass


def check_folder(text):
    """資料放哪：一定要完整的路徑（v2.167.0）。只寫「abc」會存進程式自己的資料夾——找不到、更新時也可能不見。空白 = 還沒選。"""
    s = str(text or "").strip().strip('"').strip()                         # 「複製路徑」會多一對引號
    if s and not (ntpath.isabs(s) or os.path.isabs(s)):
        raise SpecError(f"資料夾要寫完整的路徑（例如 D:\\data\\樣品），或按「選…」；只寫「{s}」不知道要存到哪裡")
    return s


def sweepable(cfg, template):
    """這個範本可以掃哪些輸出（照 kind、單位）。"""
    t = TEMPLATES.get(template)
    if not t:
        return []
    out = []
    for n, o in (cfg.get("outputs") or {}).items():
        if o.get("kind") not in t["kinds"]:
            continue
        if t.get("units") and o.get("unit") not in t["units"]:
            continue
        out.append(n)
    return out


def default_reads(cfg, template):
    t = TEMPLATES.get(template) or {}
    rds = cfg.get("readings") or {}
    want = t.get("read_unit")
    picked = [n for n, r in rds.items() if want is None or r.get("unit") == want]
    if template == "gate":          # 閘極掃描：電壓、電流都記（不記溫度這種慢的讀值以外的全部）
        picked = [n for n, r in rds.items() if r.get("unit") in ("V", "A")]
    return picked or list(rds)[:1]


def setpoints(start, stop, points, twoway=False):
    try:
        start, stop, n = float(start), float(stop), int(points)
    except (TypeError, ValueError):
        raise SpecError("起點、終點要是數字，點數要是整數")
    if not all(map(math.isfinite, (start, stop))):
        raise SpecError("起點、終點要是有限的數字")
    if n < 2:
        raise SpecError("至少 2 點")
    if n * (2 if twoway else 1) > MAX_POINTS:
        raise SpecError(f"點數太多（最多 {MAX_POINTS}）")
    tiny = 1e-12 * max(abs(start), abs(stop))                       # 掃過 0 的那一點剛好是 0，不要寫進 8.7e-19（v2.169.0）
    xs = [0.0 if abs(v) < tiny else v for v in (start + (stop - start) * i / (n - 1) for i in range(n))]
    if twoway:
        xs = xs + xs[-2::-1]
    return xs


def check_settle(spec):
    """「先等」的設定（1D：開始掃之前；2D：每條之前）：(秒數, 等溫度穩定?, 範圍 K)。v2.96.0 起 1D 也有。"""
    try:
        settle = float(spec.get("settle") or 0.0)
    except (TypeError, ValueError):
        raise SpecError("先等的秒數要是數字")
    if not (0 <= settle <= 3600):
        raise SpecError("先等要在 0～3600 秒")
    settle_temp = bool(spec.get("settle_temp"))
    try:
        settle_tol = float(spec.get("settle_tol") or 0.002)
    except (TypeError, ValueError):
        raise SpecError("溫度穩定的範圍要是數字（K）")
    if settle_temp and settle <= 0:
        raise SpecError("等溫度穩定：「先等 s」要填最多等幾秒")
    if settle_temp and not (0 < settle_tol <= 10):
        raise SpecError("溫度穩定的範圍要在 0～10 K（例如 2m = 2 mK）")
    return settle, settle_temp, settle_tol


WAIT_MAX_S = 24 * 3600


def near_tol(T, percent=1.0):
    """「到了」的範圍（K）：差 percent % 以內，至少 5 mK（和分析頁「同一個溫度」的算法一樣的下限）。"""
    return max(abs(float(T)) * float(percent) / 100.0, 0.005)


def check_wait(spec):
    """量之前先等樣品到某個溫度（v2.169.0）：{"wait_T": K, "wait_tol": K, "wait_max": 最多等幾秒}；沒設定 → {}。
    **軟體不控制冷凍機的溫度**，只看 Fridge log 的 CH9 到了沒有；到不了就不量（不在錯的溫度量），排隊停在這一個。"""
    if spec.get("wait_T") in (None, ""):
        return {}
    try:
        T = float(spec["wait_T"])
        tol = float(spec.get("wait_tol") or near_tol(T))
        most = float(spec.get("wait_max") or 3 * 3600)
    except (TypeError, ValueError):
        raise SpecError("要等到幾 K、差多少算到了、最多等多久，都要是數字")
    if not (0 < T <= 400):
        raise SpecError("要等的溫度要在 0～400 K")
    if not (0 < tol <= 0.2 * T + 0.005):
        raise SpecError(f"「到了」的範圍太大（{tol:g} K）：要在 {T:g} K 的 20 % 以內")
    if not (60 <= most <= WAIT_MAX_S):
        raise SpecError("最多等的時間要在 1 分鐘～24 小時")
    return {"wait_T": T, "wait_tol": tol, "wait_max": most}


def fmt_T(T):
    """寫進 run 名字的溫度：1.6K、20mK。"""
    return f"{T * 1e3:.0f}mK" if T < 1 else f"{T:.3g}K"


def check(cfg, spec, current=None, confirm=False):
    """檢查一次量測：每個設定值都在上限內、輸出和讀值都存在。回傳 (整理好的 spec, setpoints)。
    current = 目前各輸出的值（大幅改變要確認，例如閘極一次 > 5 V）。"""
    outs = cfg.get("outputs") or {}
    rds = cfg.get("readings") or {}
    tpl = spec.get("template")
    if tpl not in TEMPLATES:
        raise SpecError(f"不認得的範本 {tpl}")
    name = spec.get("sweep")
    if name not in outs:
        raise SpecError(f"沒有 {name} 這個輸出")
    if name not in sweepable(cfg, tpl):
        raise SpecError(f"{name} 不能用來做「{TEMPLATES[tpl]['title']}」")
    o = outs[name]
    xs = setpoints(spec.get("start"), spec.get("stop"), spec.get("points"), bool(spec.get("twoway")))
    try:
        delay = float(spec.get("delay", 0.0))
    except (TypeError, ValueError):
        raise SpecError("每點等待要是數字（秒）")
    if not (0 <= delay <= 600):
        raise SpecError("每點等待要在 0～600 秒")
    settle, settle_temp, settle_tol = check_settle(spec)
    reads = [r for r in (spec.get("read") or []) if r]
    if not reads:
        raise SpecError("至少要記一個讀值")
    for r in reads:
        if r not in rds:
            raise SpecError(f"沒有 {r} 這個讀值")
    cur = current or {}
    big = (cfg.get("safety") or {}).get("big_change")
    S.check_target(name, o, min(xs), confirm=True)
    S.check_target(name, o, max(xs), confirm=True)
    S.check_target(name, o, xs[0], confirm=confirm, current=cur.get(name), big_change=big)   # 走到起點：大幅改變要確認
    fixed = {}
    for fn, fv in (spec.get("fixed") or {}).items():
        if fn == name:
            raise SpecError(f"{fn} 是掃描的輸出，不能同時固定")
        if fn not in outs:
            raise SpecError(f"沒有 {fn} 這個輸出")
        fixed[fn] = S.check_target(fn, outs[fn], fv, confirm=confirm, current=cur.get(fn), big_change=big)
    after = spec.get("after") or TEMPLATES[tpl]["after"]
    if after not in ("zero", "start", "stay"):
        raise SpecError("量完要「歸零」「回起點」或「留著」")
    clean = {"template": tpl, "sweep": name, "start": xs[0], "stop": float(spec.get("stop")), "points": int(spec.get("points")),
             "twoway": bool(spec.get("twoway")), "delay": delay, "read": reads, "fixed": fixed, "after": after,
             "label": str(spec.get("label") or "").strip(), "folder": check_folder(spec.get("folder")),
             "new_db": bool(spec.get("new_db")), "settle": settle, "settle_temp": settle_temp, "settle_tol": settle_tol}
    clean.update(check_wait(spec))
    return clean, xs


def estimate_seconds(cfg, spec, xs, current=None, t_read=0.02):
    """大約要多久：走到起點＋固定值的斜坡、每一點（等待＋讀值＋點之間的斜坡）、量完的斜坡。"""
    outs = cfg.get("outputs") or {}
    o = outs[spec["sweep"]]
    rate = float(o["rate"])
    cur = current or {}
    t = 0.0
    for fn, fv in (spec.get("fixed") or {}).items():
        t += S.ramp_seconds(cur.get(fn) or 0.0, fv, outs[fn]["rate"])
    t += S.ramp_seconds(cur.get(spec["sweep"]) or 0.0, xs[0], rate)
    step = abs(xs[1] - xs[0]) if len(xs) > 1 else 0.0
    per = max(spec.get("delay", 0.0), 0.0) + t_read + max(step / rate - S.DT, 0.0)
    t += per * len(xs) + float(spec.get("settle") or 0.0)      # 先等（等溫度穩定：最多等這麼久）
    if spec.get("after") == "zero":
        t += S.ramp_seconds(xs[-1], 0.0, rate)
    elif spec.get("after") == "start":
        t += S.ramp_seconds(xs[-1], xs[0], rate)
    return t


def run_name(spec, cfg, temp_txt=""):
    """run 的名字（寫進 .db 的 sample_name）：範本_說明, T_溫度（和實驗室 notebook 的寫法一樣用逗號分開）。"""
    o = (cfg.get("outputs") or {}).get(spec["sweep"], {})
    head = {"IV": "IV", "VI": "VI", "gate": f"{C.db_name(spec['sweep'], o)}_sweep"}[spec["template"]]
    parts = [head + ("_" + spec["label"] if spec.get("label") else "")]
    for fn, fv in (spec.get("fixed") or {}).items():
        fo = (cfg.get("outputs") or {}).get(fn, {})
        parts.append(f"{fn}_{fv:g}{fo.get('unit', '')}")
    if temp_txt:
        parts.append("T_" + temp_txt)
    return ", ".join(parts)


def fmt_seconds(s):
    s = int(round(s))
    if s < 60:
        return f"{s} 秒"
    if s < 3600:
        return f"{s // 60} 分 {s % 60} 秒"
    return f"{s // 3600} 小時 {s % 3600 // 60} 分"


# ---------------------------------------------------------------------------
# v2.92.0：2D 量測（第 3 階段）：慢軸（磁場、閘極）一條一條走，每一條快軸（電流、另一個閘極）從頭掃到尾
# spec 多 "slow"、"slow_start"、"slow_stop"、"slow_points"；快軸照 1D 的 "sweep"、"start"、"stop"、"points"。
# 每一條快軸掃完照速率走回起點（不跳），再換下一個慢軸值。寫進 .db 的量測值依賴 [慢軸, 快軸]（同 do2d）。
# ---------------------------------------------------------------------------
TEMPLATES2D = {
    "IV_B": {"title": "IV vs 磁場（磁場 × 電流）", "slow": ("field",), "fast": ("current",), "read_unit": "V"},
    "IV_gate": {"title": "IV vs 閘極（閘極 × 電流）", "slow": ("gate",), "fast": ("current",), "read_unit": "V"},
    "dualgate": {"title": "雙閘極（閘極 × 閘極）", "slow": ("gate",), "fast": ("gate",), "read_unit": None},
}
MAX_POINTS_2D = 500_000


def is_2d(spec):
    return bool((spec or {}).get("slow"))


def axis_choices(cfg, template, which):
    t = TEMPLATES2D.get(template)
    if not t:
        return []
    return [n for n, o in (cfg.get("outputs") or {}).items() if o.get("kind") in t[which]]


def check2d(cfg, spec, current=None, confirm=False):
    """2D：回傳 (整理好的 spec, 慢軸的值, 快軸的值)。每個值都檢查上限；慢軸、快軸不能是同一個輸出。"""
    outs = cfg.get("outputs") or {}
    rds = cfg.get("readings") or {}
    tpl = spec.get("template")
    if tpl not in TEMPLATES2D:
        raise SpecError(f"不認得的 2D 範本 {tpl}")
    slow, fast = spec.get("slow"), spec.get("sweep")
    for name, which, lab in ((slow, "slow", "慢軸"), (fast, "fast", "快軸")):
        if name not in outs:
            raise SpecError(f"{lab}：沒有 {name} 這個輸出")
        if name not in axis_choices(cfg, tpl, which):
            raise SpecError(f"{lab} {name} 不能用來做「{TEMPLATES2D[tpl]['title']}」")
    if slow == fast:
        raise SpecError("慢軸和快軸不能是同一個輸出")
    ss = setpoints(spec.get("slow_start"), spec.get("slow_stop"), spec.get("slow_points"))
    fs = setpoints(spec.get("start"), spec.get("stop"), spec.get("points"))
    if len(ss) * len(fs) > MAX_POINTS_2D:
        raise SpecError(f"點數太多（{len(ss)} × {len(fs)}，最多 {MAX_POINTS_2D}）")
    try:
        delay = float(spec.get("delay", 0.0))
    except (TypeError, ValueError):
        raise SpecError("每點等待要是數字（秒）")
    if not (0 <= delay <= 600):
        raise SpecError("每點等待要在 0～600 秒")
    settle, settle_temp, settle_tol = check_settle(spec)
    reads = [r for r in (spec.get("read") or []) if r]
    if not reads:
        raise SpecError("至少要記一個讀值")
    for r in reads:
        if r not in rds:
            raise SpecError(f"沒有 {r} 這個讀值")
    if bool(spec.get("twoway")) and len(ss) * len(fs) * 2 > MAX_POINTS_2D:
        raise SpecError(f"來回要量兩倍的點（{2 * len(ss) * len(fs)}），最多 {MAX_POINTS_2D}")
    cur = current or {}
    big = (cfg.get("safety") or {}).get("big_change")
    for name, xs in ((slow, ss), (fast, fs)):
        S.check_target(name, outs[name], min(xs), confirm=True)
        S.check_target(name, outs[name], max(xs), confirm=True)
        S.check_target(name, outs[name], xs[0], confirm=confirm, current=cur.get(name), big_change=big)
    fixed = {}
    for fn, fv in (spec.get("fixed") or {}).items():
        if fn in (slow, fast):
            raise SpecError(f"{fn} 是掃描的輸出，不能同時固定")
        if fn not in outs:
            raise SpecError(f"沒有 {fn} 這個輸出")
        fixed[fn] = S.check_target(fn, outs[fn], fv, confirm=confirm, current=cur.get(fn), big_change=big)
    after = spec.get("after") or ("zero" if outs[fast].get("kind") == "current" else "stay")
    if after not in ("zero", "start", "stay"):
        raise SpecError("量完要「歸零」「回起點」或「留著」")
    clean = {"template": tpl, "slow": slow, "slow_start": ss[0], "slow_stop": ss[-1], "slow_points": len(ss),
             "sweep": fast, "start": fs[0], "stop": fs[-1], "points": len(fs), "twoway": bool(spec.get("twoway")),
             "settle": settle, "settle_temp": settle_temp, "settle_tol": settle_tol, "delay": delay,
             "read": reads, "fixed": fixed, "after": after, "label": str(spec.get("label") or "").strip(),
             "folder": check_folder(spec.get("folder")), "new_db": bool(spec.get("new_db"))}
    clean.update(check_wait(spec))
    return clean, ss, fs


def estimate2d(cfg, spec, ss, fs, current=None, t_read=0.02):
    outs = cfg.get("outputs") or {}
    cur = current or {}
    fo, so = outs[spec["sweep"]], outs[spec["slow"]]
    t = sum(S.ramp_seconds(cur.get(fn) or 0.0, fv, outs[fn]["rate"]) for fn, fv in (spec.get("fixed") or {}).items())
    t += S.ramp_seconds(cur.get(spec["slow"]) or 0.0, ss[0], so["rate"])
    t += S.ramp_seconds(cur.get(spec["sweep"]) or 0.0, fs[0], fo["rate"])
    step = abs(fs[1] - fs[0]) if len(fs) > 1 else 0.0
    line = len(fs) * (max(spec.get("delay", 0.0), 0.0) + t_read + max(step / float(fo["rate"]) - S.DT, 0.0))
    two = bool(spec.get("twoway"))
    back = 0.0 if two else S.ramp_seconds(fs[-1], fs[0], fo["rate"])     # 來回：回程本身就走回起點
    sstep = S.ramp_seconds(ss[0], ss[1], so["rate"]) if len(ss) > 1 else 0.0
    t += len(ss) * (line * (2 if two else 1) + float(spec.get("settle") or 0.0)) + (len(ss) - 1) * (back + sstep)
    if spec.get("after") == "zero":
        t += S.ramp_seconds(fs[0] if two else fs[-1], 0.0, fo["rate"])
    return t


def run_name2d(spec, cfg, temp_txt=""):
    outs = cfg.get("outputs") or {}
    so = outs.get(spec["slow"], {})
    fo = outs.get(spec["sweep"], {})
    head = {"IV_B": f"IV vs {spec['slow']}", "IV_gate": f"IV vs {C.db_name(spec['slow'], so)}",
            "dualgate": f"{C.db_name(spec['slow'], so)} x {C.db_name(spec['sweep'], fo)}"}[spec["template"]]
    parts = [head + ("_" + spec["label"] if spec.get("label") else "")]
    for fn, fv in (spec.get("fixed") or {}).items():
        parts.append(f"{fn}_{fv:g}{outs.get(fn, {}).get('unit', '')}")
    if temp_txt:
        parts.append("T_" + temp_txt)
    return ", ".join(parts)


def expand_fixed(spec, values):
    """排隊用：「固定」填好幾個值（例如閘極 0, 5, 10）→ 每個值一個 spec。"""
    fixed = dict(spec.get("fixed") or {})
    if len(fixed) != 1 or not values:
        return [spec]
    name = next(iter(fixed))
    return [dict(spec, fixed={name: v}) for v in values]


# ---------------------------------------------------------------------------
# v2.169.0（使用者 2026-12-27 同意）：每個溫度量正、負兩張 2D（電流 0 → +最大、0 → −最大），排成一串
# ---------------------------------------------------------------------------
MAX_TEMPS = 30


def one_side(spec):
    """表單上的電流範圍 → (單邊最大, 單邊幾點)：−1 μA → 1 μA、101 點 → 1 μA、51 點；本來就從 0 開始的照舊。"""
    a, b, n = float(spec["start"]), float(spec["stop"]), int(spec["points"])
    top = max(abs(a), abs(b))
    if a * b < 0 and abs(b - a) > 0:
        n = int(round((n - 1) * top / abs(b - a))) + 1
    return top, max(n, 2)


def pair_specs(spec, temps, top=None, points=None, percent=1.0, most=3 * 3600.0):
    """每個溫度兩個 2D：電流 0 → +top、0 → −top；其他（慢軸、讀值、等待、說明、資料夾）照 spec。照 temps 的順序。
    兩張的慢軸都從同一邊掃：磁鐵有磁滯，一張往上、一張往下的話中心會錯開，疊起來比就不準了。
    電流都從 0 開始：量到的都是「從超導跳出去」的電流，正負才能直接比。"""
    if not is_2d(spec):
        raise SpecError("這是 2D 用的（慢軸 × 電流）")
    if not temps:
        raise SpecError("要量哪幾個溫度？例如 1.6, 2, 2.4")
    if len(temps) > MAX_TEMPS:
        raise SpecError(f"一次最多 {MAX_TEMPS} 個溫度")
    top0, n0 = one_side(spec)
    top, n = abs(float(top if top is not None else top0)), int(points if points is not None else n0)
    if not top > 0:
        raise SpecError("電流掃到多少要大於 0")
    out = []
    for T in temps:
        T = float(T)
        for sign in (1.0, -1.0):
            one = dict(spec, start=0.0, stop=sign * top, points=n, twoway=False, after="zero", wait_T=T,
                       wait_tol=near_tol(T, percent), wait_max=float(most))
            one.update(check_wait(one))
            out.append(one)
    return out


def side_text(spec):
    """排隊清單上分得出是哪一張：「2 K，I 0 → −10 μA」；不是這種量測 → ""。"""
    if not spec.get("wait_T"):
        return ""
    T = float(spec["wait_T"])
    out = f"{T * 1e3:.0f} mK" if T < 1 else f"{T:.3g} K"
    a, b = float(spec.get("start") or 0.0), float(spec.get("stop") or 0.0)
    if is_2d(spec) and a == 0.0 and b:
        out += f"，{spec['sweep']} 0 → " + ("＋" if b > 0 else "−")
    return out
