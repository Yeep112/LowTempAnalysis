"""量測模式：把「施加什麼、量什麼」抽象化，讓分析不必寫死 appl_current / meas_voltage。

‧ 1D：Curve  = 一個掃描軸 (source) → 一個量測值 (measured)
‧ 2D：Map2D  = 慢軸 (slow，例如磁場、閘極) × 快軸 (fast，例如電流) → 量測值 (z)

新增量測方式時通常只要改這個檔案：
  1. 參數名稱 → 符號：在 SYMBOLS 加一行（例如 "appl_gate": "Vg"）
  2. 新的模式：在 MODES 加一筆，並在 detect_mode() 加判斷規則
分析功能用 modes=("current_bias",) 之類宣告自己支援哪些模式，介面會自動擋掉不適用的資料。
"""
from __future__ import annotations

import re
import threading
from contextlib import contextmanager
from dataclasses import dataclass

import numpy as np

# ---------------------------------------------------------------------------
# 量測模式
# ---------------------------------------------------------------------------
MODES = {
    "current_bias": dict(short="I→V", label="施加電流、量電壓（current bias）"),
    "voltage_bias": dict(short="V→I", label="施加電壓、量電流（voltage bias）"),
    "transfer":     dict(short="Vg→I", label="掃閘極電壓、量電流（轉移曲線，FET）"),
    "generic":      dict(short="X→Y", label="其他（一般曲線）"),
}


def detect_mode(source_unit: str, measured_unit: str, source_name: str = "") -> str:
    """依掃描軸與量測值的單位判斷模式。新的模式在這裡加規則。
    掃的是閘極電壓（appl_TG、appl_BG7…）、量電流 → transfer（轉移曲線），不是 V→I 的偏壓量測。"""
    if source_unit in ("V", "") and measured_unit == "A" and source_name and is_gate(source_name, source_unit):
        return "transfer"
    if source_unit == "A" and measured_unit == "V":
        return "current_bias"
    if source_unit == "V" and measured_unit == "A":
        return "voltage_bias"
    return "generic"


# 參數名稱 → 圖上的符號（找不到時依單位猜：A→I、V→V、T→B、K→T）
SYMBOLS = {
    "appl_current": "I", "meas_current_K1": "I", "meas_current_K2": "I",
    "appl_voltage": "V", "meas_voltage_K1": "V", "meas_voltage_K2": "V",
    "field": "B",                      # x_field / y_field / z_field 依樣品的 holder（field_symbol）
    "gate": "Vg", "appl_gate": "Vg", "gate_voltage": "Vg",
    "temperature": "T", "angle": "θ",
}
_UNIT_SYMBOL = {"A": "I", "V": "V", "T": "B", "K": "T", "deg": "θ", "Hz": "f", "Ohm": "R"}


# ---------------------------------------------------------------------------
# 樣品放在哪一種 holder → 三個方向的磁場哪個垂直樣品（使用者 2026-12-16）
#   平行板：y 垂直樣品（B⊥）、x、z 平行樣品（B∥x、B∥z）
#   垂直板：z 垂直樣品（B⊥）、x、y 平行樣品（B∥x、B∥y）
# 每個資料庫（樣品）記一個，介面開資料庫時設定 FIELD_HOLDER；沒設過當平行板（和以前一樣 y = B⊥），介面會問。
# ---------------------------------------------------------------------------
HOLDERS = ("平行板", "垂直板", "不分方向")
HOLDER_PERP = {"平行板": "y", "垂直板": "z", "不分方向": None}
HOLDER_HELP = {"平行板": "y 垂直樣品（B⊥）；x、z 平行樣品（B∥x、B∥z）",
               "垂直板": "z 垂直樣品（B⊥）；x、y 平行樣品（B∥x、B∥y）",
               "不分方向": "照磁鐵的方向寫 Bx、By、Bz"}
FIELD_HOLDER = "平行板"
_FIELD_AXIS = re.compile(r"(?:^|_)([xyz])_?field$", re.I)
_HOLDER_TL = threading.local()          # 畫某一筆時暫時用那一段 run 的 holder（同一個資料庫中途換過 holder）


def current_holder():
    """現在用的 holder：holder_as() 暫時指定的（這個執行緒）> FIELD_HOLDER（這個資料庫的預設）。"""
    return getattr(_HOLDER_TL, "holder", None) or FIELD_HOLDER


@contextmanager
def holder_as(h):
    """with holder_as("垂直板"): …　這段裡的軸名稱照這個 holder（只影響這個執行緒；None = 不改）。"""
    old = getattr(_HOLDER_TL, "holder", None)
    _HOLDER_TL.holder = h if h in HOLDERS else old
    try:
        yield
    finally:
        _HOLDER_TL.holder = old


_DESC_DIR = re.compile(r"(?<![A-Za-z0-9])B_?([xyzXYZ])(?![A-Za-z0-9])")


def desc_dirs(text):
    """實驗描述裡寫的磁場方向：「…, T_30mk, By」→ {'y'}；沒寫 → set()。"""
    return {m.group(1).lower() for m in _DESC_DIR.finditer(str(text or ""))}


def dir_mismatch(desc, axis, holder=None):
    """描述寫的方向（By、Bz…）和實際磁鐵的方向不一樣 → 提醒文字；一樣或沒寫 → ""。"""
    said = desc_dirs(desc)
    if not axis or not said or axis in said:
        return ""
    w = "、".join("B" + a for a in sorted(said))
    return f"實驗描述寫 {w}，但這筆掃的是 {axis} 方向的磁鐵（{field_symbol(axis, holder)}）"


def field_axis(name):
    """磁場參數是哪個方向的磁鐵：x_field、magnet_z_field、zfield → 'z'；不是 → None。"""
    m = _FIELD_AXIS.search(str(name or ""))
    return m.group(1).lower() if m else None


def field_symbol(axis, holder=None):
    """某個方向的磁場在圖上的符號：垂直樣品 B⊥、平行樣品 B∥x / B∥y / B∥z（兩個平行方向分得出來）。"""
    perp = HOLDER_PERP.get(holder or current_holder(), "y")
    if perp is None:
        return f"B{axis}"
    return "B⊥" if axis == perp else f"B∥{axis}"


def field_role(name, holder=None):
    """'perp'（垂直樣品）、'inplane'（平行樣品）、None（不是 x/y/z 磁場或不分方向）。"""
    ax = field_axis(name)
    perp = HOLDER_PERP.get(holder or current_holder(), "y")
    if ax is None or perp is None:
        return None
    return "perp" if ax == perp else "inplane"


# ---------------------------------------------------------------------------
# 外加條件：磁場 / 電場（閘極）/ 無外加 —— 介面用它把資料與功能分成三大類
# ---------------------------------------------------------------------------
CONDITIONS = {
    "field": dict(icon="", short="磁場", label="磁場 B"),
    "gate":  dict(icon="⚡", short="電場 × 電流", label="電場 × 電流（閘極電壓 Vg × I 或 V_ds）"),
    "dualgate": dict(icon="⚡⚡", short="電場 × 電場", label="電場 × 電場（雙閘極 V_bottom × V_top）"),
    "none":  dict(icon="○", short="無外加", label="無外加（只有溫度等）"),
}

# 閘極電壓的來源（電場從樣品哪一側來）。介面「⚡ 閘極設定」可以逐個參數修改。
GATE_ROLES_INFO = {
    "name":   dict(sym="V$_\\mathrm{g}$", plain="Vg", label="依參數名稱（appl_BG → V_BG、appl_TG → V_TG，其他 → V_g）"),
    "bottom": dict(sym="V$_\\mathrm{bottom}$", plain="V_bottom", label="底部閘極 V_bottom（電場來自樣品底部）"),
    "top":    dict(sym="V$_\\mathrm{top}$", plain="V_top", label="頂部閘極 V_top（電場來自樣品上方）"),
    "gate":   dict(sym="V$_\\mathrm{g}$", plain="Vg", label="一般閘極 Vg（不區分上下）"),
}
DEFAULT_GATE_ROLE = "name"       # 沒設定的閘極：名稱有 BG / TG 寫 V_BG / V_TG，其他寫 V_g（「✎ 軸名稱與閘極」可以改）
GATE_ROLES: dict = {}            # 參數名稱 → "bottom" / "top" / "gate"；沒列出的用 DEFAULT_GATE_ROLE

# appl_TG、appl_TG7、appl_BG2、vg、gate…（後面可以接編號，例如第 7 號閘極 TG7）
_GATE_RE = re.compile(r"(^|_)(v?tg\d*|v?bg\d*|vg\d*|gate\w*|v_?gate\w*|top_?gate\w*|bottom_?gate\w*|back_?gate\w*)($|_)",
                      re.I)


def is_field(name: str, unit: str) -> bool:
    return name.endswith("_field") or name == "field" or unit == "T"


def is_gate(name: str, unit: str = "V") -> bool:
    """閘極電壓參數：名稱像 appl_TG、appl_BG、gate、Vg…，單位是 V。"""
    return unit in ("V", "") and bool(_GATE_RE.search(name or ""))


_GATE_TAG_RE = re.compile(r"(?:^|_)v?((?:tg|bg)\d*)(?:$|_)", re.I)


def gate_tag(name: str) -> str:
    """'appl_BG' → 'BG'、'appl_TG7' → 'TG7'；名稱裡沒有 BG / TG → ''。"""
    m = _GATE_TAG_RE.search(name or "")
    return m.group(1).upper() if m else ""


def gate_role(name: str) -> str:
    role = GATE_ROLES.get(name, DEFAULT_GATE_ROLE)
    return role if role in GATE_ROLES_INFO else DEFAULT_GATE_ROLE


def axis_condition(name: str, unit: str):
    if is_field(name, unit):
        return "field"
    if is_gate(name, unit):
        return "gate"
    return None


def run_condition(setpoints, units) -> str:
    """一筆量測的外加條件：有磁場掃描軸 → field；兩個以上掃描軸是閘極 → dualgate（電場 × 電場）；
    有一個閘極掃描軸 → gate（電場 × 電流 等）；都沒有 → none。"""
    conds_l = [axis_condition(n, (units or {}).get(n, "")) for n in setpoints]
    conds = set(conds_l)
    if "field" not in conds and conds_l.count("gate") >= 2:
        return "dualgate"
    if "field" in conds:
        return "field"
    if "gate" in conds:
        return "gate"
    return "none"


_SUP = {"2": "²", "3": "³", "1": "¹", "0": "⁰"}


def plain(text: str) -> str:
    """把圖上用的符號（例如 V$_\\mathrm{bottom}$、$d^{2}I/dV_{g}^{2}$）換成一般文字 V_bottom、d²I/dV_g²，
    給清單、狀態列、匯出的欄位名稱用。"""
    if not text or "$" not in text:
        return text
    t = re.sub(r"\$_\\mathrm\{([^}]*)\}\$", r"_\1", text)
    t = re.sub(r"\$_\{?([^}$]*)\}?\$", r"_\1", t)
    t = re.sub(r"\\mathrm\{([^}]*)\}", r"\1", t)
    t = t.replace("\\perp", "⊥").replace("\\parallel ", "∥").replace("\\parallel", "∥")
    t = t.replace("\\theta", "θ").replace("\\mu", "μ")
    t = re.sub(r"\^\{?([0-9])\}?", lambda m: _SUP.get(m.group(1), m.group(1)), t)
    t = re.sub(r"_\{([^}]*)\}", r"_\1", t)
    return t.replace("$", "").replace("{", "").replace("}", "")


def math_sym(sym: str) -> str:
    """圖上的符號 → mathtext 本體（不含 $）：V$_\\mathrm{bottom}$ → V_{\\mathrm{bottom}}、Vg → V_{g}、B⊥ → B_{\\perp}。
    看不懂的名稱（例如參數原名）回傳 None。"""
    s = str(sym or "")
    m = re.fullmatch(r"([A-Za-zθ])\$_\\mathrm\{([^}]*)\}\$", s)
    if m:
        return f"{m.group(1)}_{{\\mathrm{{{m.group(2)}}}}}"
    s = s.replace("θ", "\\theta")
    m = re.fullmatch(r"([A-Z]|\\theta)(⊥|∥[xyz]?|[a-z]{1,3}|[0-9])?", s)
    if not m:
        return None
    base, sub = m.group(1), m.group(2)
    if not sub:
        return base
    if sub.startswith("∥"):
        return f"{base}_{{\\parallel {sub[1:]}}}" if sub[1:] else f"{base}_{{\\parallel}}"
    return f"{base}_{{\\perp}}" if sub == "⊥" else f"{base}_{{{sub}}}"


def tex_safe(text: str) -> str:
    """字串裡有 $...$ 數學式時，其他地方的 ⊥ 也換成數學符號（數學式的字型沒有 ⊥，會變成方塊）。"""
    t = str(text)
    if "$" not in t or ("⊥" not in t and "∥" not in t):
        return t
    parts = t.split("$")
    for k in range(0, len(parts), 2):                # 偶數段 = 數學式外面
        parts[k] = re.sub(r"∥([xyz]?)", lambda m_: f"$_{{\\parallel {m_.group(1)}}}$" if m_.group(1)
                          else "$_{\\parallel}$", parts[k].replace("⊥", "$_{\\perp}$"))
    return "$".join(parts)


def deriv_symbol(num_sym: str, den_sym: str, order: int = 1) -> str:
    """微分的符號：dV/dI、dI/dV、d²I/dV_g²（mathtext，次方和下標疊在一起，例如 $d^{2}I/dV_{g}^{2}$）。"""
    n, d = math_sym(num_sym), math_sym(den_sym)
    if n is None or d is None:                      # 看不懂的名稱：用一般文字
        sup = "²" if order == 2 else ""
        return f"d{sup}{plain(num_sym)}/d{plain(den_sym)}{sup}"
    if order == 2:
        return f"$d^{{2}}{n}/d{d}^{{2}}$"
    return f"$d{n}/d{d}$"


# 使用者自訂的符號：參數名稱 → 圖上的寫法（例如 appl_voltage → V$_\\mathrm{ds}$）；介面「✎ 軸名稱」設定
CUSTOM_SYMBOLS: dict = {}


def user_symbol(text: str) -> str:
    """使用者打的符號 → 圖上用的寫法：V_ds → V$_\\mathrm{ds}$、I_{ds} → I$_\\mathrm{ds}$、B⊥、$\\theta$ 照用。"""
    t = str(text or "").strip()
    if not t or "$" in t:
        return t
    m = re.fullmatch(r"([^_\s]+)_\{?([^{}\s]+)\}?", t)
    if m:
        return f"{m.group(1)}$_\\mathrm{{{m.group(2)}}}$"
    return t


# v2.95.0（使用者 2026-12-21：微分後有兩個單位「dV/dI (nA) (Ω)」「I (nA) (μA)」）：名稱或自訂的軸名稱本身帶單位
# （參數叫「I (nA)」、或以前在 ✎ 軸名稱打了「I (nA)」）→ 單位一律由軟體照換算後的數值加上去，名稱裡的拿掉。
_UNIT_TAIL = re.compile(r"\s*[(\[（]\s*(?:[pnuµμmkMG]?(?:A|V|T|K|Ohm|ohm|Ω|S|Hz|W)|deg|°|%)\s*[)\]）]\s*$")


def strip_unit(text: str) -> str:
    """'I (nA)' → 'I'、'V_ds [mV]' → 'V_ds'、'$V_g$ (V)' → '$V_g$'；只有單位（'(nA)'）或沒帶單位的照原樣。"""
    t = str(text or "")
    out = _UNIT_TAIL.sub("", t)
    return out if out.strip() else t


def symbol(name: str, unit: str) -> str:
    custom = CUSTOM_SYMBOLS.get(name)
    if custom:
        return strip_unit(user_symbol(custom))
    return strip_unit(auto_symbol(name, unit))


_LOCKIN_NAME = re.compile(r"lock.?in|lockin|sr8[36]0|sr7265|_li\d*($|_)", re.I)


def is_lockin_name(name: str) -> bool:
    """量測參數名稱看起來是 lock-in 通道（例如 meas_voltage_Lockin1）。"""
    return bool(_LOCKIN_NAME.search(str(name or "")))


def auto_symbol(name: str, unit: str) -> str:
    """沒有自訂時的符號（依參數名稱、閘極設定、單位判斷）。
    lock-in 量的電壓 / 電流標成 V_ac / I_ac：交流振幅和直流的 V、I 看起來像，但物理意義不同（也不是 dV/dI）。"""
    if is_lockin_name(name) and unit in ("V", "A") and name not in CUSTOM_SYMBOLS:
        return "V$_\\mathrm{ac}$" if unit == "V" else "I$_\\mathrm{ac}$"
    if is_gate(name, unit) and not is_field(name, unit):
        role = gate_role(name)
        if role == "name":
            tag = gate_tag(name)
            return f"V$_\\mathrm{{{tag}}}$" if tag else GATE_ROLES_INFO["gate"]["sym"]
        return GATE_ROLES_INFO[role]["sym"]
    if field_axis(name) and unit in ("T", "mT", "G", "Oe", ""):
        return field_symbol(field_axis(name))
    if name in SYMBOLS:
        return SYMBOLS[name]
    for key, sym in SYMBOLS.items():
        if name.endswith(key):
            return sym
    return _UNIT_SYMBOL.get(unit, name)


# ---------------------------------------------------------------------------
# 單位前綴：自動挑 n / μ / m / （無）/ k，讓數字落在好讀的範圍
# ---------------------------------------------------------------------------
_PREFIXES = [(1e-9, "n"), (1e-6, "μ"), (1e-3, "m"), (1.0, ""), (1e3, "k")]
PREFIX_CHOICES = ["自動", "n", "μ", "m", "無"]


# 介面「電流單位」「磁場單位」：{"A": 1e-6, "T": 1e-3} = 所有圖的電流用 μA、磁場用 mT；沒設定 = 自動
UNIT_OVERRIDE: dict = {}
UNIT_CHOICES = {"自動": None, "nA": 1e-9, "μA": 1e-6, "mA": 1e-3, "A": 1.0}
FIELD_CHOICES = {"自動": None, "nT": 1e-9, "μT": 1e-6, "mT": 1e-3, "T": 1.0}     # v2.56.0（磁場存的是 T）
VOLT_CHOICES = {"自動": None, "nV": 1e-9, "μV": 1e-6, "mV": 1e-3, "V": 1.0}       # v2.74.0（使用者 2026-12-17）：量到的電壓、偏壓
VOLT_MAX_SHOWN = 1e5     # 電壓單位：換算後的數字超過這麼大（例如 ±20 V 的閘極用 μV）→ 那一軸照自動（閘極電壓不跟著變）


def _volt_skip(values, p, name):
    """電壓單位不套用在這一軸：閘極電壓（名稱像 appl_BG、V_g），或換算後數字大得不合理。"""
    if name and is_gate(name, "V"):
        return True
    v = np.asarray(values, float)
    v = v[np.isfinite(v)]
    return bool(v.size) and float(np.max(np.abs(v))) / p > VOLT_MAX_SHOWN


# v2.89.1：資料庫裡的單位帶前綴（實驗室的 ScaledParameter 常寫 unit="nA"、"μV"）→ 讀進來時換成 SI 基本單位
# （數值一起乘上去）。以前直接把 nA 的數字當成 A：軸的單位自動挑錯（−1000…1000 標成 μA、「I (nA) (nA)」），
# 微分 dV/dI、電阻、Ic 等全部差了前綴的倍數。
_UNIT_PREFIX = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3, "k": 1e3, "M": 1e6, "G": 1e9}
_BASE_UNITS = ("A", "V", "T", "K", "Ohm", "ohm", "Ω", "S", "Hz", "W")


def base_unit(unit):
    """'nA' → ('A', 1e-9)；'μV' → ('V', 1e-6)；'kOhm' → ('Ohm', 1e3)；'A'、'deg'、'' → (原樣, 1.0)。"""
    u = str(unit or "").strip()
    if len(u) >= 2 and u not in _BASE_UNITS and u[0] in _UNIT_PREFIX and u[1:] in _BASE_UNITS:
        return u[1:], _UNIT_PREFIX[u[0]]
    return u, 1.0


# ---------------------------------------------------------------------------
# v2.96.0（使用者 2026-12-21）：✎ 軸名稱改成選單：先選是哪一種數據（電流、電壓、磁場、背電極…），
# 名稱、顯示單位都有預設選項（也可以自己打）。PARAM_UNIT = {參數名稱: "nA"}：這一軸固定用這個單位（比「電流單位」優先）。
# ---------------------------------------------------------------------------
AXIS_KINDS = {
    "current": dict(label="電流", unit="A", units=["pA", "nA", "μA", "mA", "A"],
                    names=["I", "I_ds", "I_bias", "I_sd", "I_dc", "I_ac"]),
    "voltage": dict(label="電壓", unit="V", units=["nV", "μV", "mV", "V"],
                    names=["V", "V_ds", "V_bias", "V_sd", "V_xx", "V_xy", "V_ac"]),
    "bg": dict(label="背電極（底閘極）", unit="V", units=["mV", "V"], names=["V_bg", "V_BG", "V_bottom", "V_g"], role="bottom"),
    "tg": dict(label="頂電極（上閘極）", unit="V", units=["mV", "V"], names=["V_tg", "V_TG", "V_top"], role="top"),
    "gate": dict(label="閘極（不分上下）", unit="V", units=["mV", "V"], names=["V_g", "V_gate"], role="gate"),
    "field": dict(label="磁場", unit="T", units=["μT", "mT", "T"], names=["B", "B⊥", "B∥", "B_x", "B_y", "B_z"]),
    "temp": dict(label="溫度", unit="K", units=["mK", "K"], names=["T", "T_MXC", "T_sample"]),
    "res": dict(label="電阻", unit="Ohm", units=[], names=["R", "R_xx", "R_xy", "R_2pt"]),
    "angle": dict(label="角度", unit="deg", units=[], names=["θ", "φ"]),
    "other": dict(label="其他", unit=None, units=[], names=[]),
}
PARAM_UNIT: dict = {}            # 參數名稱 → 顯示單位（例如 "nA"）；沒列出的照自動／「電流單位」
PARAM_KIND: dict = {}            # 參數名稱 → AXIS_KINDS 的 key（使用者選的；沒選的用 kind_of 猜）


def kind_of(name: str, unit: str) -> str:
    """參數是哪一種數據：使用者選過的優先，不然依單位、名稱猜（閘極依「閘極」的設定分上下）。"""
    k = PARAM_KIND.get(name)
    if k in AXIS_KINDS:
        return k
    u = str(unit or "")
    if u == "A":
        return "current"
    if u == "V":
        if is_gate(name, "V") and not is_field(name, u):
            role = gate_role(name)
            if role == "name":                           # 依名稱：appl_BG → 背電極、appl_TG → 頂電極
                tag = str(gate_tag(name) or "").upper()
                role = "bottom" if tag.startswith("BG") else ("top" if tag.startswith("TG") else "gate")
            return {"bottom": "bg", "top": "tg"}.get(role, "gate")
        return "voltage"
    if u == "T" or field_axis(name):
        return "field"
    if u == "K":
        return "temp"
    if u in ("Ohm", "ohm", "Ω"):
        return "res"
    if u == "deg":
        return "angle"
    return "other"


def parse_unit(text: str, axis_unit: str):
    """使用者打的顯示單位 → (除數, 顯示的寫法)；和這一軸的單位對不上（例如電流軸打 mV）→ None。
    'nA' → (1e-9, 'nA')、'uA' → (1e-6, 'μA')、'A' → (1, 'A')、'kΩ'（電阻軸 Ohm）→ (1e3, 'kΩ')。"""
    t = str(text or "").strip().replace("µ", "μ")
    if not t or t == "自動":
        return None
    if t.startswith("u") and len(t) > 1:
        t = "μ" + t[1:]
    base, p = base_unit(t)
    same = {"Ohm", "ohm", "Ω"}
    if base == axis_unit or (base in same and axis_unit in same):
        return p, t
    return None


def si_scale(values, unit: str, choice: str = "自動", name: str = None):
    """回傳 (除數, 顯示單位)。例：1.2e-3 A → (1e-6, 'μA')。name：軸的參數名稱（電壓單位不套用在閘極；
    v2.96.0：這個參數在 ✎ 軸名稱固定了單位 → 用那個）。"""
    if unit in ("", None):
        return 1.0, ""
    if name and name in PARAM_UNIT and (not choice or choice == "自動"):
        got = parse_unit(PARAM_UNIT[name], unit)
        if got:
            return got
    if (not choice or choice == "自動") and unit in UNIT_OVERRIDE \
            and not (unit == "V" and _volt_skip(values, UNIT_OVERRIDE[unit], name)):
        p = UNIT_OVERRIDE[unit]
        prefix = {1e-9: "n", 1e-6: "μ", 1e-3: "m", 1.0: ""}.get(p, "")
        return p, prefix + unit
    if choice and choice != "自動":
        p = {"n": 1e-9, "μ": 1e-6, "u": 1e-6, "m": 1e-3, "無": 1.0, "": 1.0}[choice]
        return p, ("" if p == 1.0 else choice.replace("u", "μ")) + unit
    v = np.asarray(values, float)
    v = v[np.isfinite(v)]
    mx = float(np.max(np.abs(v))) if v.size else 0.0
    if mx == 0:
        return 1.0, unit
    for p, s in _PREFIXES:
        if mx / p < 2000:
            return p, s + unit
    return 1.0, unit


def derivative_unit(y_unit: str, x_unit: str) -> str:
    if (y_unit, x_unit) == ("V", "A"):
        return "Ω"
    if (y_unit, x_unit) == ("A", "V"):
        return "S"
    return f"{y_unit}/{x_unit}" if x_unit else y_unit


# ---------------------------------------------------------------------------
# 資料物件
# ---------------------------------------------------------------------------
@dataclass
class Axis:
    name: str
    unit: str
    values: np.ndarray            # SI 單位

    @property
    def sym(self):
        return symbol(self.name, self.unit)

    def scaled(self, choice="自動"):
        """回傳 (縮放後的數值, 軸標籤)，例如 (array, 'I (μA)')"""
        p, u = si_scale(self.values, self.unit, choice, name=self.name)
        return self.values / p, f"{self.sym} ({u})" if u else self.sym


@dataclass
class Curve:
    """1D：source → measured。"""
    x: Axis
    y: Axis
    mode: str

    @property
    def mode_short(self):
        return MODES.get(self.mode, MODES["generic"])["short"]


@dataclass
class Map2D:
    """2D：slow × fast → z，三者都是 (N_slow, N_fast) 陣列。"""
    slow: Axis
    fast: Axis
    z: Axis
    mode: str                     # 由 fast / z 判斷（例如快軸電流、量電壓 = current_bias）

    @property
    def slow_1d(self):
        return self.slow.values[:, 0]


def reshape_grid(slow, fast, z):
    """依「慢軸第一次改變的位置」把 1D 資料排成 (N_slow, N_fast)。未完成的量測會截掉最後不完整的一列。"""
    total = min(len(slow), len(fast), len(z))
    if total == 0:
        raise ValueError("這筆 run 沒有資料點（可能還在量測中，或量測值都是空的）")
    slow, fast, z = slow[:total], fast[:total], z[:total]
    changes = np.flatnonzero(slow != slow[0])
    nf = int(changes[0]) if len(changes) else total
    if nf <= 0:
        raise ValueError("無法判斷快軸的點數")
    ns = total // nf
    used = ns * nf
    return slow[:used].reshape(ns, nf), fast[:used].reshape(ns, nf), z[:used].reshape(ns, nf)


def order_setpoints(data: dict, setpoints: list) -> list:
    """把掃描軸排成 [最慢, ..., 最快]（依數值改變的次數）。"""
    def n_changes(name):
        v = data[name]
        return int(np.count_nonzero(np.diff(v) != 0)) if len(v) > 1 else 0
    return sorted(setpoints, key=n_changes)


# ---------------------------------------------------------------------------
# 同一組的所有溫度（v2.72.0）
# ---------------------------------------------------------------------------
_T_TOKEN = re.compile(r"(?i)(?<![A-Za-z0-9])T\s*[_=]?\s*[0-9]*[.p]?[0-9]+\s*(?:mK|K)(?![A-Za-z])")


def temp_group_key(name):
    """名稱拿掉溫度（T_1.2K、T_300mK、T=0.05K、T1p2K）之後的樣子：一樣的算同一組（每個溫度量一次的那一組）。"""
    s_ = _T_TOKEN.sub("T_*", str(name or ""))
    return re.sub(r"\s+", " ", s_).strip().lower()


def parse_t_range(text):
    """「0.03-0.5」「0.1~1」「<0.5」「>1」「0.05 – 0.3 K」「30mK-0.5K」→ (最低, 最高)（K；沒寫的那邊是 None）。看不懂 → (None, None)。"""
    t = str(text or "").strip().replace("～", "~").replace("–", "-").replace("—", "-").replace("，", ",")
    num = r"([0-9]*\.?[0-9]+(?:e-?[0-9]+)?)\s*(mK|K)?"

    def val(v, u):
        x = float(v)
        return x / 1000 if (u or "").lower() == "mk" else x
    m = re.fullmatch(r"\s*[<≤]=?\s*" + num + r"\s*", t, re.I)
    if m:
        return None, val(*m.groups())
    m = re.fullmatch(r"\s*[>≥]=?\s*" + num + r"\s*", t, re.I)
    if m:
        return val(*m.groups()), None
    m = re.fullmatch(r"\s*" + num + r"\s*(?:-|~|to|,)\s*" + num + r"\s*", t, re.I)
    if m:
        a, b = val(m.group(1), m.group(2) or m.group(4)), val(m.group(3), m.group(4))
        return min(a, b), max(a, b)
    return None, None
