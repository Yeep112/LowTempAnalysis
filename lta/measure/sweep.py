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
    xs = [start + (stop - start) * i / (n - 1) for i in range(n)]
    if twoway:
        xs = xs + xs[-2::-1]
    return xs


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
             "label": str(spec.get("label") or "").strip(), "folder": str(spec.get("folder") or ""),
             "new_db": bool(spec.get("new_db"))}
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
    t += per * len(xs)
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
