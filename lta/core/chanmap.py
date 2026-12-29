"""🔌 指定通道（v2.130.0）：別的實驗室的 qcodes 資料，欄位名稱、單位和我們不一樣 → 使用者說「這一欄是什麼」，之後照這樣讀。

在讀資料庫那一層（core/db.QDB）就換成軟體認得的名稱和 SI 單位，所以全部的分析、批次、Notebook 都一起生效；**不改原始的 .db**。

一欄的設定：{"as": 種類（KINDS 的 key）, "unit": 資料的單位（空白 = 照資料庫寫的）, "factor": 再乘以多少}
    {"dac_ch1": {"as": "cur", "factor": 1e-6},      # DAC 輸出 1 V = 1 μA
     "Bz_set":  {"as": "bz", "unit": "G"},           # 高斯
     "time":    {"as": "skip"}}

存的地方：<.db 資料夾>/01 Figure/gui/channels.json（{db 檔名: 設定}）；勾了「其他資料庫也這樣」再存進 gui_settings.json 的 channels_default。
純 Python + numpy，沒有 Tk。"""
from __future__ import annotations

import json
import math
import os
import re

from .measurement import is_counter, base_unit, field_axis, is_gate, is_lockin_name, plain, symbol

# key: (介面上的說明, 換成的名稱, 單位, 是不是「施加的」→ 掃描軸)
KINDS = {
    "cur": ("施加的電流 I（偏壓電流）", "appl_current", "A", True),
    "vapp": ("施加的電壓 V（偏壓、V_ds）", "appl_voltage", "V", True),
    "bg": ("閘極：底部 BG", "appl_BG", "V", True),
    "tg": ("閘極：頂部 TG", "appl_TG", "V", True),
    "gate": ("閘極：不分上下", "appl_gate", "V", True),
    "bx": ("磁場 x 方向", "x_field", "T", True),
    "by": ("磁場 y 方向", "y_field", "T", True),
    "bz": ("磁場 z 方向", "z_field", "T", True),
    "temp": ("溫度 T（掃描軸）", "temperature", "K", True),
    "vdc": ("量到的電壓（直流）", "meas_voltage_K2", "V", False),
    "vac": ("量到的電壓（lock-in 振幅）", "meas_voltage_Lockin1", "V", False),
    "phase": ("lock-in 相位", "meas_phase_Lockin1", "deg", False),
    "imeas": ("量到的電流", "meas_current", "A", False),
    "res": ("電阻 R（已經換算好）", "meas_resistance", "Ω", False),
    "tmeas": ("一起記錄的溫度", "meas_temperature", "K", False),
    "skip": ("忽略這一欄", "", None, False),
}
KEEP = "keep"
KEEP_LABEL = "照原本的（不改）"
UNITS = {"A": ["A", "mA", "μA", "nA", "pA"], "V": ["V", "mV", "μV", "nV"], "T": ["T", "mT", "μT", "G", "kG", "Oe", "kOe"],
         "K": ["K", "mK"], "Ω": ["Ω", "kΩ", "MΩ"], "deg": ["deg", "rad"]}
_ODD = {"G": ("T", 1e-4), "Gauss": ("T", 1e-4), "gauss": ("T", 1e-4), "kG": ("T", 1e-1), "Oe": ("T", 1e-4), "kOe": ("T", 1e-1),
        "rad": ("deg", 180 / math.pi), "degree": ("deg", 1.0), "degrees": ("deg", 1.0), "°": ("deg", 1.0),
        "Amps": ("A", 1.0), "amp": ("A", 1.0), "Volts": ("V", 1.0), "volt": ("V", 1.0), "Volt": ("V", 1.0), "Tesla": ("T", 1.0),
        "Kelvin": ("K", 1.0), "ohms": ("Ohm", 1.0), "Ohms": ("Ohm", 1.0)}


def si(unit):
    """單位 → (SI 單位, 乘多少)：mT → (T, 1e-3)、G → (T, 1e-4)、nA → (A, 1e-9)；看不懂 → (原樣, 1)。"""
    u = str(unit or "").strip()
    return _ODD[u] if u in _ODD else base_unit(u)


def clean(cfg):
    """讀進來的設定只留看得懂的（檔案被改壞也不會讓資料庫打不開）。"""
    out = {}
    for name, c in (cfg if isinstance(cfg, dict) else {}).items():
        if not isinstance(c, dict) or c.get("as") not in KINDS:
            continue
        try:
            f = float(c.get("factor", 1.0) or 1.0)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(f) or f == 0:
            continue
        out[str(name)] = {"as": c["as"], "unit": str(c.get("unit") or "").strip(), "factor": f}
    return out


# ------------------------------------------------------------------ 存、讀
def path_for(db_path):
    return os.path.join(os.path.dirname(os.path.abspath(str(db_path))), "01 Figure", "gui", "channels.json")


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _defaults():
    from . import paths as P
    return _read(P.file("gui_settings.json")).get("channels_default") or {}


def load(db_path):
    """這個資料庫的設定：自己的優先，再來是「其他資料庫也這樣」的。都沒有 → {}（和以前一模一樣）。
    這個資料庫存過（就算是空的）就不套預設。"""
    own = _read(path_for(db_path)).get(os.path.basename(str(db_path)))
    return clean(own if own is not None else _defaults())


def save(db_path, cfg):
    p = path_for(db_path)
    d = _read(p)
    d[os.path.basename(str(db_path))] = clean(cfg)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(p + ".tmp", p)
    return p


# ------------------------------------------------------------------ 套用
def targets(cfg, names):
    """{原本的名稱: 換成的名稱 或 None（忽略）}，只列 names 裡有、有設定的。同一種指定了兩欄：第二欄起加 _2、_3。
    不會和沒有改名的欄撞名。"""
    used = {n for n in names if n not in cfg}
    out = {}
    for n, c in cfg.items():                # 照設定的順序（不照欄位順序）：讀清單和讀資料時編號才會一樣
        if n not in names:
            continue
        base = KINDS[c["as"]][1]
        if c["as"] == "skip":
            out[n] = None
            continue
        new, k = base, 2
        while new in used:
            new, k = _numbered(base, k), k + 1
        used.add(new)
        out[n] = new
    return out


def _numbered(base, k):
    """加編號但保留辨認用的字尾：x_field → 2_x_field（結尾要是 _field）、其他 → appl_BG2 / meas_voltage_K2_2。"""
    if base.endswith("_field"):
        return f"m{k}_{base}"
    return f"{base}{k}" if re.search(r"(BG|TG|gate)$", base) else f"{base}_{k}"


def factor(cfg, name, db_unit):
    """這一欄的原始數字 × 多少 = SI。"""
    c = cfg.get(name)
    if c is None:
        return base_unit(db_unit)[1]
    return si(c["unit"] or db_unit)[1] * c["factor"]


def describe(cfg, params, units, deps):
    """run 的欄位說明換成新的：回傳 (params, units, deps, targets)。units 是 SI 單位；deps = {名稱: 依賴哪些掃描軸}。
    · 忽略的欄拿掉。
    · 量測值指定成「施加的」（例如實際量到的電流）→ 變成掃描軸。
    · 掃描軸指定成量測值 → 變成量測值，依賴剩下的掃描軸。"""
    names = list(dict.fromkeys(list(params) + list(deps)))
    tg = targets(cfg, names)
    if not tg:
        return list(params), dict(units), {k: list(v) for k, v in deps.items()}, {}
    setp = [n for n in names if any(n in v for v in deps.values())]
    meas = [n for n in names if deps.get(n)]
    ax = [n for n in setp if tg.get(n, n) is not None and not (n in tg and not KINDS[cfg[n]["as"]][3])]
    ax += [n for n in names if n in tg and tg[n] is not None and KINDS[cfg[n]["as"]][3] and n not in ax]
    mv = [n for n in meas if tg.get(n, n) is not None and n not in ax]
    mv += [n for n in setp if n in tg and tg[n] is not None and n not in ax and n not in mv]
    new = lambda n: tg.get(n, n)                                                   # noqa: E731
    moved = {n for n in ax if n not in setp}                                       # 量測值升成掃描軸
    out_deps = {}
    for m in mv:
        d = [q for q in deps.get(m, []) if q in ax] if deps.get(m) else [q for q in ax if q not in moved]
        src = set(deps.get(m) or setp)
        d += [q for q in ax if q in moved and set(deps.get(q, [])) <= src and q not in d]
        out_deps[new(m)] = [new(q) for q in d]
    for q in ax:
        out_deps[new(q)] = []
    out_units = {}
    for n, u in units.items():
        if new(n) is not None:
            out_units[new(n)] = KINDS[cfg[n]["as"]][2] if n in tg else u
    keep = [new(n) for n in params if new(n) is not None]
    return keep, out_units, out_deps, tg


def origins(cfg, names, raw_units):
    """{換成的名稱: "原本的名稱（單位 × 倍數）"}：滑鼠移到 run 上看得到現在的 I 是哪一欄來的。"""
    out = {}
    for old, new in targets(cfg, names).items():
        if new is not None:
            c = cfg[old]
            u = c["unit"] or raw_units.get(old, "") or "沒有單位"
            out[new] = f"{old}（{u}" + (f" × {c['factor']:g}" if c["factor"] != 1.0 else "") + "）"
    return out


def signature(cfg, names):
    """設定的指紋（範圍快取用：改了設定，以前算好的範圍就不能用）。沒有設定 → ""。"""
    part = {n: cfg[n] for n in names if n in cfg}
    return json.dumps(part, sort_keys=True, ensure_ascii=False) if part else ""


# ------------------------------------------------------------------ 猜
_FIELD = re.compile(r"(field|magnet|(?:^|[^a-z])b[xyz]?(?:[^a-z]|$))", re.I)
_FIELD_DIR = re.compile(r"(?:b|field|magnet)[_ ]?([xyz])(?:[^a-z]|$)|(?:^|_)([xyz])[_ ]?(?:field|magnet)", re.I)
_BACK = re.compile(r"(?:^|[^a-z])(?:v?bg|back|bottom|si)[_ ]?(?:gate|g)?\d*(?:[^a-z]|$)|backgate|bottomgate", re.I)
_TOP = re.compile(r"(?:^|[^a-z])(?:v?tg|top)[_ ]?(?:gate|g)?\d*(?:[^a-z]|$)|topgate", re.I)
_GATE = re.compile(r"gate|plunger|(?:^|[^a-z])v?g\d*(?:[^a-z]|$)", re.I)
_LI = re.compile(r"lock.?in|(?:^|[^a-z])li\d*(?:[^a-z]|$)|sr8[36]0|mfli|amplitude|(?:^|_)(?:r|x)$", re.I)
_PHASE = re.compile(r"phase|theta|θ", re.I)


def guess(name, unit, applied, label=""):
    """依名稱、標籤、單位猜這一欄是什麼 → KINDS 的 key；看不出來 → None。只用來先填好選單，使用者按「套用」才生效。"""
    text = f"{name} {label}".strip()
    u = si(unit)[0]
    if u == "T" or (applied and u in ("", "V", "A") and re.search(r"field|magnet", text, re.I)):
        m = _FIELD_DIR.search(text)
        d = field_axis(name) or ((m.group(1) or m.group(2)).lower() if m else "z")
        return "b" + d if applied else None
    if u == "K":
        return "temp" if applied else "tmeas"
    if u in ("Ohm", "ohm", "Ω"):
        return None if applied else "res"
    if u == "deg" or (not applied and _PHASE.search(text)):
        return None if applied else "phase"
    if applied:
        if u in ("V", ""):
            for key, rx in (("bg", _BACK), ("tg", _TOP), ("gate", _GATE)):
                if rx.search(text):
                    return key
        return {"A": "cur", "V": "vapp"}.get(u)
    if u == "A":
        return "imeas"
    if u == "V":
        return "vac" if is_lockin_name(name) or _LI.search(text) else "vdc"
    return None


def known(name, unit, applied):
    """軟體本來就認得這一欄嗎（不用指定）。"""
    u = str(unit or "")
    if u != si(u)[0] and base_unit(u)[1] == 1.0:                    # 高斯、rad…：軟體不會自己換
        return False
    b = base_unit(u)[0]
    if applied:
        if not u and is_counter(name):                               # 第幾次讀數：不是電流、電壓，也不用指定（v2.199.0）
            return True
        if b == "T":
            return field_axis(name) is not None
        return b in ("A", "K") or (b == "V" and (is_gate(name, "V") or bool(re.search(r"volt|bias|v_?ds|v_?sd", name, re.I))))
    return b in ("A", "V", "Ohm", "ohm", "Ω", "K", "deg")


def unknown_runs(runs):
    """主要的軸（最快的掃描軸、第一個量測值）軟體認不出來的 run 有幾筆、是哪些欄 → (筆數, [名稱])。開資料庫時提醒用：
    只看主要的軸，附帶記錄的欄（時間、頻率…）認不出來沒關係。"""
    n, names = 0, []
    for r in runs:
        bad = [q for q, ap in [(q, True) for q in r.setpoints[-1:]] + [(q, False) for q in r.measured[:1]]
               if not known(q, r.units.get(q, ""), ap)]
        n += bool(bad)
        names += [q for q in bad if q not in names]
    return n, names


def scan(db_path):
    """資料庫裡全部的欄（原本的名稱）→ [dict(name, unit, label, applied, n, lo, hi)]：n = 用在幾筆 run、
    lo / hi = 最後一筆有它的 run 的最小、最大值（原本的單位）。只讀。"""
    from .db import QDB, _raw_units
    db = QDB(db_path, channels={})
    runs = db.runs()
    found, last = {}, {}
    for r in runs:
        for q in r.parameters:
            c = found.setdefault(q, {"name": q, "unit": "", "label": "", "applied": False, "n": 0, "lo": None, "hi": None})
            c["n"] += 1
            c["applied"] = c["applied"] or q in r.setpoints
            if r.n_points:
                last[q] = r
    con = db._connect()
    try:
        done = {}
        for q, r in last.items():
            done.setdefault(r.run_id, (r, []))[1].append(q)
        for r, qs in done.values():
            text = con.execute("select run_description from runs where run_id=?", (r.run_id,)).fetchone()[0]
            units, labels = _raw_units(text), {}
            try:
                labels = {s["name"]: str(s.get("label") or "") for s in json.loads(text)["interdependencies"]["paramspecs"]}
            except (ValueError, KeyError, TypeError):
                labels = {}
            quote = lambda s: '"' + s.replace('"', '""') + '"'                       # noqa: E731
            row = con.execute("select " + ", ".join(f"min({quote(q)}), max({quote(q)})" for q in qs)
                              + f" from (select * from {quote(r.table)} limit 200000)").fetchone()
            for k, q in enumerate(qs):
                found[q].update(unit=units.get(q, ""), label=labels.get(q, ""), lo=_num(row[2 * k]), hi=_num(row[2 * k + 1]))
    finally:
        con.close()
    return sorted(found.values(), key=lambda c: (not c["applied"], -c["n"])), runs


def _num(v):
    return float(v) if isinstance(v, (int, float)) and math.isfinite(v) else None


def preview(cfg, runs, limit=3):
    """套用之後會讀成什麼：[(run, 橫軸…, 縱軸)] 的文字，每一種欄位組合舉一筆。runs 是原本的（scan 回傳的）。"""
    out, seen = [], set()
    for r in reversed(runs):
        key = tuple(r.parameters)
        if key in seen or not r.setpoints or not r.measured:
            continue
        seen.add(key)
        deps = {m: list(r.setpoints) for m in r.measured}
        deps.update({s: [] for s in r.setpoints})
        _p, units, d, _t = describe(cfg, r.parameters, r.units, deps)
        ys = [q for q in d if d[q]]
        if not ys:
            out.append(f"run {r.run_id}：⚠ 沒有剩下可以畫的（掃描軸或量測值全部忽略了）")
        else:
            xs = d[ys[0]]
            show = lambda q: f"{plain(symbol(q, units.get(q, '')))}（{units.get(q) or '沒有單位'}）"     # noqa: E731
            out.append(f"run {r.run_id}：量 " + "、".join(show(q) for q in ys) + "，掃 " + "、".join(show(q) for q in xs))
        if len(out) >= limit:
            break
    return out


def check(cfg, channels):
    """設定有沒有說不通的地方 → [提醒文字]。"""
    out = []
    kinds = {}
    for c in channels:
        s = cfg.get(c["name"])
        if s is None:
            continue
        want = KINDS[s["as"]][2]
        if want is None:
            continue
        have = si(s["unit"] or c["unit"])[0]
        if have and {have, want} - {"Ohm", "ohm", "Ω"} and have != want and s["factor"] == 1.0:
            out.append(f"{c['name']}：資料的單位是 {s['unit'] or c['unit']}，指定成「{KINDS[s['as']][0]}」（{want}）。"
                       f"如果是轉換過的訊號（例如 1 V = 1 μA），在「再乘以」填換算倍數，不然數字會錯")
        kinds.setdefault(s["as"], []).append(c["name"])
    ap = [c for c in channels if c["applied"]]
    if ap and all(cfg.get(c["name"], {}).get("as") == "skip" for c in ap) \
            and not any(KINDS[s["as"]][3] for s in cfg.values()):
        out.append("掃描軸全部都忽略了：至少要留一個")
    return out
