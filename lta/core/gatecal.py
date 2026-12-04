"""閘極電壓 → 載子濃度 n、化學勢 μ、位移場 D（平行板電容模型）。

每個閘極參數（例如 appl_BG、appl_TG）有自己的介電層：材料（ε_r）、厚度 d、電荷中性點（Dirac 點）V₀。
設定存在每個資料庫（介面「⚡ 閘極換算」；per_run_settings.json 的 "__gatecal__"），批次分析也讀得到。

  幾何電容   C = ε₀ ε_r / d                                  [F/m²]
  載子濃度   n = C (V_g − V₀) / e                           [m⁻²]（正 = 電子、負 = 電洞）
  雙閘極     n = [C_b (V_b − V_b0) + C_t (V_t − V_t0)] / e
             D = [C_b (V_b − V_b0) − C_t (V_t − V_t0)] / (2 ε₀)  [V/m]（常用 V/nm）
  化學勢     μ = sgn(n) ħ v_F √(π |n|)                        （石墨烯的線性 Dirac 能帶，g = 4）
  量子電容   e (V_g − V₀) = e² n / C + μ(n)                   （勾選時解這個二次方程式；介電層很薄時差比較多）
"""
from __future__ import annotations

import numpy as np

EPS0 = 8.8541878128e-12          # F/m
E = 1.602176634e-19              # C
HBAR = 1.054571817e-34           # J·s

# 常見介電層的相對介電常數（介面下拉選單）
MATERIALS = {
    "SiO₂": 3.9,
    "hBN": 3.5,
    "Al₂O₃": 9.0,
    "HfO₂": 25.0,
    "自訂": None,
}
# 沒設定時的預設（依參數名稱 / 閘極設定猜：底部閘極 → 280 nm SiO₂，頂部閘極 → 30 nm hBN）
DEFAULTS = {
    "bottom": dict(material="SiO₂", eps_r=3.9, d_nm=280.0, V0=0.0),
    "top": dict(material="hBN", eps_r=3.5, d_nm=30.0, V0=0.0),
}
OPTS_DEFAULT = dict(vF=1.0e6, qc=False)

GATE_CAL: dict = {}              # 參數名稱 → dict(material, eps_r, d_nm, V0)；"__opts__" → dict(vF, qc)


def _side(name):
    from .measurement import gate_role
    role = gate_role(name)
    if role in ("bottom", "top"):
        return role
    low = (name or "").lower()
    if "tg" in low or "top" in low:
        return "top"
    return "bottom"


def get(name):
    """這個閘極參數的介電層設定（沒設定 → 預設值，回傳的 dict 有 default=True）。"""
    cal = GATE_CAL.get(name)
    if isinstance(cal, dict) and cal.get("d_nm"):
        out = dict(DEFAULTS[_side(name)])
        out.update({k: cal[k] for k in ("material", "eps_r", "d_nm", "V0") if cal.get(k) is not None})
        out["default"] = False
        out["hist"] = dict(cal.get("hist") or {})
        return out
    out = dict(DEFAULTS[_side(name)])
    out["default"] = True
    return out


def opts():
    o = dict(OPTS_DEFAULT)
    o.update({k: v for k, v in (GATE_CAL.get("__opts__") or {}).items() if v is not None})
    return o


def capacitance(cal):
    """幾何電容 [F/m²]。"""
    return EPS0 * float(cal["eps_r"]) / (float(cal["d_nm"]) * 1e-9)


def mu_of_n(n_m2, vF=None):
    """化學勢 [eV]：μ = sgn(n) ħ v_F √(π|n|)。"""
    vF = opts()["vF"] if vF is None else vF
    n = np.asarray(n_m2, float)
    return np.sign(n) * HBAR * vF * np.sqrt(np.pi * np.abs(n)) / E


def density(Vg, cal, qc=None, vF=None):
    """閘極電壓 [V] → 載子濃度 [m⁻²]。qc=True：含石墨烯量子電容（e ΔV = e²n/C + μ）。"""
    o = opts()
    qc = o["qc"] if qc is None else qc
    vF = o["vF"] if vF is None else vF
    C = capacitance(cal)
    dV = np.asarray(Vg, float) - float(cal.get("V0") or 0.0)
    if not qc:
        return C * dV / E
    a = E ** 2 / C                       # J·m²
    b = HBAR * vF * np.sqrt(np.pi)       # J·m
    x = (-b + np.sqrt(b * b + 4 * a * E * np.abs(dV))) / (2 * a)     # √|n|
    return np.sign(dV) * x * x


def dual_offsets(name_b, name_t):
    """雙閘極 n–D 用的中性點 (V_b0, V_t0, 說明)：「⚡ 閘極換算」有設定這一對閘極的雙閘極中性點（例如電荷中性線擬合
    自動校正的 D = 0 點）就用它，否則用兩個閘極各自的 V₀。"""
    d = GATE_CAL.get("__dual__")
    if isinstance(d, dict) and d.get("b") == name_b and d.get("t") == name_t \
            and d.get("Vb0") is not None and d.get("Vt0") is not None:
        return (float(d["Vb0"]), float(d["Vt0"]),
                str(d.get("src") or "雙閘極中性點（閘極換算）") + (f"，{d['time']}" if d.get("time") else ""))
    return float(get(name_b).get("V0") or 0.0), float(get(name_t).get("V0") or 0.0), "各閘極的 V₀"


def dual(Vb, Vt, cal_b, cal_t, offsets=None):
    """雙閘極 → (n [m⁻²], D [V/m])。D 正 = 從底部指向頂部。offsets = (V_b0, V_t0)；None = 各自的 V₀。"""
    vb0, vt0 = offsets if offsets is not None else (float(cal_b.get("V0") or 0.0), float(cal_t.get("V0") or 0.0))
    qb = capacitance(cal_b) * (np.asarray(Vb, float) - vb0)
    qt = capacitance(cal_t) * (np.asarray(Vt, float) - vt0)
    return (qb + qt) / E, (qb - qt) / (2 * EPS0)


def describe(name, cal=None):
    """'appl_BG：SiO₂ 280 nm（ε_r 3.9），V₀ = −2.09 V，C = 12.3 nF/cm²' """
    cal = cal or get(name)
    C = capacitance(cal)
    txt = (f"{name}：{cal.get('material') or ''} {cal['d_nm']:g} nm（ε_r {cal['eps_r']:g}），"
           f"V₀ = {cal.get('V0') or 0:+g} V，C = {C * 1e5:.3g} nF/cm²，"
           f"每 1 V = {C / E / 1e16:.3g}×10¹² cm⁻²").replace("-", "−")
    return txt + ("（⚠ 預設值，請在「⚡ 閘極換算」填實際的介電層與 Dirac 點）" if cal.get("default") else "")


def mat_ascii(cal):
    """'SiO₂' → 'SiO2'（圖上下標用的 mathtext）。"""
    m = str(cal.get("material") or "")
    if not m or m == "自訂":
        return ""
    return m.translate(str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789"))


def side_text(name):
    return "底部閘極（基板背面）" if _side(name) == "bottom" else "頂部閘極（樣品正面）"


def formula_lines(name, cal=None):
    """給使用者看的計算方式（帶入實際的數字）：介電層、電容、n 的換算式。"""
    cal = cal or get(name)
    C = capacitance(cal)
    k = C / E / 1e16                                     # 每伏特多少 10¹² cm⁻²
    V0 = float(cal.get("V0") or 0.0)
    mat = cal.get("material") or "自訂"
    lines = [f"{name}：{side_text(name)}，介電層 {mat}，d = {cal['d_nm']:g} nm，ε_r = {cal['eps_r']:g}，V₀ = {V0:+g} V"
             + ("　⚠ 預設值：請到「工具 → ⚡ 閘極換算」填這個樣品的實際值" if cal.get("default") else ""),
             f"　C = ε₀·ε_r / d = 8.854×10⁻¹² × {cal['eps_r']:g} / ({cal['d_nm']:g}×10⁻⁹ m) = {C:.4g} F/m²"
             f"（{C * 1e5:.4g} nF/cm²）",
             f"　n = C·(V_g − V₀) / e = {k:.4g} × (V_g − ({V0:+g} V))  [10¹² cm⁻²]（e = 1.602×10⁻¹⁹ C）"]
    if not cal.get("default"):
        lines.append("　來源：" + provenance_text(name))
    return [t.replace("+-", "−").replace("(-", "(−") for t in lines]


def mu_formula(vF=None):
    vF = opts()["vF"] if vF is None else vF
    k = HBAR * vF * np.sqrt(np.pi * 1e16) / E               # n = 1×10¹² cm⁻² 時的 μ
    return (f"μ = sgn(n)·ħ·v_F·√(π|n|)（石墨烯 Dirac 能帶），v_F = {vF:.3g} m/s → "
            f"μ = {k:.4g} eV × sgn(n)·√|n / 10¹² cm⁻²|")


def short(name, cal=None):
    """結果卡用：'SiO₂ 280 nm · V₀ −2.09 V'"""
    cal = cal or get(name)
    return (f"{cal.get('material') or '自訂'} {cal['d_nm']:g} nm, V₀ {float(cal.get('V0') or 0):+.3g}"
            + ("*" if cal.get("default") else "")).replace("+-", "−").replace("-", "−")


def gate_labels(ax_b, ax_t):
    """雙閘極兩個軸的符號：兩個都是預設的 V_g 時改用名稱（appl_BG → V_BG、appl_TG → V_TG），才分得出來。"""
    sb, st = ax_b.sym, ax_t.sym
    if sb == st:
        def nm(a):
            tail = a.name.split("_")[-1] if "_" in a.name else a.name
            return f"V$_\\mathrm{{{tail}}}$"
        sb, st = nm(ax_b), nm(ax_t)
    return sb, st


KEYS = ("material", "eps_r", "d_nm", "V0")
KEY_TEXT = {"material": "材料", "eps_r": "ε_r", "d_nm": "厚度 d", "V0": "V₀"}
LOG_MAX = 120


def _now():
    import time
    return time.strftime("%Y-%m-%d %H:%M")


def record_changes(g, changes, src):
    """把 changes（{參數: {key: 值}}）寫進 g，有變的值記下來源與時間（hist），並加進變更紀錄（__log__）。回傳新的 g。"""
    g = dict(g)
    log = list(g.get("__log__") or [])
    t = _now()
    for name, kw in changes.items():
        base = get(name)
        old = dict(g.get(name) or {})
        explicit = bool(old.get("d_nm"))
        new = {k: base[k] for k in KEYS if k in base}
        new.update({k: old[k] for k in KEYS if k in old})
        hist = dict(old.get("hist") or {})
        for k, v in kw.items():
            if k not in KEYS or v is None:
                continue
            before = new.get(k)
            changed = before != v
            if changed or not explicit or k not in hist:
                if changed or not explicit:
                    hist[k] = {"src": str(src or "手動"), "t": t}
                if changed:
                    log.append({"t": t, "name": name, "key": k, "old": before, "new": v, "src": str(src or "手動")})
            new[k] = v
        new["hist"] = hist
        g[name] = new
    g["__log__"] = log[-LOG_MAX:]
    return g


def record_dual(g, nb, nt, vb0, vt0, src, keep_time=False, old=None):
    """雙閘極 n–D 的中性點（含來源、時間），有變的話加進變更紀錄。"""
    g = dict(g)
    old = old if old is not None else (g.get("__dual__") or {})
    t = old.get("t") if keep_time and old.get("t") else _now()
    g["__dual__"] = dict(b=nb, t=nt, Vb0=float(vb0), Vt0=float(vt0), src=str(src or ""), time=t)
    if (old.get("Vb0"), old.get("Vt0")) != (float(vb0), float(vt0)):
        log = list(g.get("__log__") or [])
        log.append({"t": _now(), "name": f"{nb} × {nt}", "key": "雙閘極中性點",
                    "old": None if old.get("Vb0") is None else f"({old.get('Vb0'):+.4g}, {old.get('Vt0'):+.4g})",
                    "new": f"({float(vb0):+.4g}, {float(vt0):+.4g})", "src": str(src or "")})
        g["__log__"] = log[-LOG_MAX:]
    return g


def provenance_text(name, long=False):
    """'厚度 d：斜率反推 run 228（2026-12-04 13:20）· V₀：手動（…）'；沒設定 → '預設值'。"""
    cal = GATE_CAL.get(name)
    if not isinstance(cal, dict) or not cal.get("d_nm"):
        return f"{name}：預設值（還沒設定）" if long else "預設值（還沒設定）"
    hist = cal.get("hist") or {}
    parts = []
    for k in ("d_nm", "V0", "eps_r", "material"):
        h = hist.get(k)
        if h:
            parts.append(f"{KEY_TEXT[k]}：{h.get('src')}（{h.get('t')}）")
    if not parts:
        parts = ["（舊版設定，沒有來源紀錄）"]
    txt = " · ".join(parts)
    return f"{name}：{txt}" if long else txt


def dual_provenance_text():
    d = GATE_CAL.get("__dual__")
    if not isinstance(d, dict) or d.get("Vb0") is None:
        return ""
    return (f"雙閘極中性點（D = 0）{d.get('b')} = {d['Vb0']:+.4g} V、{d.get('t')} = {d['Vt0']:+.4g} V："
            f"{d.get('src') or '手動'}" + (f"（{d.get('time')}）" if d.get("time") else ""))


def log_text(g):
    """變更紀錄（新的在上面）。"""
    rows = []
    for e in reversed(list(g.get("__log__") or [])):
        k = KEY_TEXT.get(e.get("key"), e.get("key"))
        fmt = (lambda v: "—" if v is None else (f"{v:g}" if isinstance(v, (int, float)) else str(v)))
        rows.append(f"{e.get('t')}　{e.get('name')}　{k}：{fmt(e.get('old'))} → {fmt(e.get('new'))}　（{e.get('src')}）")
    return "\n".join(rows)


def apply(data):
    GATE_CAL.clear()
    GATE_CAL.update(data or {})
