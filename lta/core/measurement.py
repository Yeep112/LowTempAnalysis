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


_SUP = dict(zip("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹"))
_SUP_BACK = {v: k for k, v in _SUP.items()}
_SUPS = "⁰¹²³⁴⁵⁶⁷⁸⁹"


def _sup(k, tex=False):
    """次方：1 = 不寫；2 → ²（mathtext：^{2}）。"""
    return "" if k == 1 else (f"^{{{k}}}" if tex else "".join(_SUP[c] for c in str(k)))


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
    t = t.replace("\\,", " ")
    t = re.sub(r"\^\{?([0-9]+)\}?", lambda m: "".join(_SUP[c] for c in m.group(1)), t)
    t = re.sub(r"_\{([^}]*)\}", r"_\1", t)
    t = t.replace("_⊥", "⊥").replace("_∥", "∥")              # v2.165.0：dV/dB⊥（以前文字結果寫成 dV/dB_⊥）
    return t.replace("$", "").replace("{", "").replace("}", "")


def unit_in(label):
    """軸的名字「B⊥ (mT)」→ 單位「mT」；沒有寫單位 → 空字串。"""
    s = plain(str(label or "")).strip()
    return s.rpartition("(")[2].rstrip(")").strip() if s.endswith(")") else ""


def at(label, value, fmt="+.4g"):
    """軸的名字和一個值 → 「B⊥ = +1.5 mT」（v2.218.0：以前寫「B⊥ (mT) = +1.5」「B⊥ = -4」，單位要自己找）。"""
    s, u = plain(str(label or "")).strip(), unit_in(label)
    name = s.rpartition("(")[0].strip() if u else s
    return f"{name} = {value:{fmt}} {u}".strip()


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


# v2.165.0（使用者 2026-12-26「將微分過後的數據再微分一次就是二次微分，要注意座標軸表示的正確度」）：
# 已經是 dV/dI 的量再對 I 微分 → d²V/dI²（以前寫成 ddV/dI/dI）；對別的量再微分 → d²V/(dI dV_g)
_DERIV_TEX = re.compile(r"\$d(?:\^\{\d+\})?(.+?)/(\(d.+\)|d.+)\$")
_DERIV_TXT = re.compile(rf"d[{_SUPS}]*(\(.+\)|[^/]+)/(\(d.+\)|d.+)")


def split_deriv(sym):
    """微分的符號拆開：'$dV/dI$' → ('V', [('I', 1)], True)；'d²foo/dI²' → ('foo', [('I', 2)], False)；不是微分 → None。"""
    t = str(sym or "")
    tex = _DERIV_TEX.fullmatch(t)
    m = tex or _DERIV_TXT.fullmatch(t)
    if m is None:
        return None
    num, den = m.group(1), m.group(2)
    if den.startswith("(") and den.endswith(")"):
        den = den[1:-1]
    dens = []
    for part in den.split("\\," if tex else " "):
        q = re.fullmatch(r"d(.+?)(?:\^\{(\d+)\})?" if tex else rf"d(.+?)([{_SUPS}]*)", part)
        if q is None:
            return None
        dens.append((q.group(1), int("".join(_SUP_BACK.get(c, c) for c in (q.group(2) or "1")))))
    return num, dens, bool(tex)


def deriv_times(sym, den_sym=None):
    """這個符號已經微分過幾次（den_sym 有給 = 只算對它的）：'$d^{2}V/dI^{2}$' → 2、'V' → 0。"""
    got = split_deriv(sym)
    if got is None:
        return 0
    _num, dens, tex = got
    return sum(k for d, k in dens if den_sym is None or plain(f"${d}$" if tex else d) == plain(den_sym))


def _as_num(text):
    """放在 d 後面的名稱：裡面有空格、除號、加減號就加括號（d(V / V₀)/dI），不然看不出哪些是被微分的。"""
    t = plain(text).replace(" (norm.)", "(norm.)")
    whole = len(t) > 1 and (t[0], t[-1]) in (("|", "|"), ("(", ")"))
    return f"({t})" if re.search(r"[\s/+−-]", t) and not whole else t


def deriv_symbol(num_sym: str, den_sym: str, order: int = 1) -> str:
    """微分的符號：dV/dI、dI/dV、d²I/dV_g²（mathtext，次方和下標疊在一起，例如 $d^{2}I/dV_{g}^{2}$）。
    num_sym 本身就是微分（$dV/dI$）→ 次數加上去：$d^{2}V/dI^{2}$；對別的量 → $d^{2}V/(dI\\,dV_{g})$。"""
    order = max(1, int(order or 1))
    got, d_tex = split_deriv(num_sym), math_sym(den_sym)
    if got is None:
        base = math_sym(num_sym)
        tex = base is not None and d_tex is not None
        base, dens = (base if tex else _as_num(num_sym)), []      # 看不懂的名稱：用一般文字
    else:
        base, dens, was = got
        tex = was and d_tex is not None
        if was and not tex:
            base, dens = plain(f"${base}$"), [(plain(f"${d}$"), k) for d, k in dens]
    den = d_tex if tex else plain(den_sym)
    same = [i for i, (d, _k) in enumerate(dens) if plain(f"${d}$" if tex else d) == plain(den_sym)]
    if same:
        dens[same[0]] = (dens[same[0]][0], dens[same[0]][1] + order)
    else:
        dens.append((den, order))
    parts = [f"d{d}{_sup(k, tex)}" for d, k in dens]
    under = parts[0] if len(parts) == 1 else "(" + ("\\," if tex else " ").join(parts) + ")"
    out = f"d{_sup(sum(k for _d, k in dens), tex)}{base}/{under}"
    return f"${out}$" if tex else out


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


_COUNTER = re.compile(r"(^|_)(counts?|counter|index|repeats?|iterations?|shots?)($|_)", re.I)


def is_counter(name: str) -> bool:
    """掃描軸只是第幾次讀數（count、index…），不是物理量（v2.199.0）。"""
    return bool(_COUNTER.search(str(name or "")))


def is_lockin_name(name: str) -> bool:
    """量測參數名稱看起來是 lock-in 通道（例如 meas_voltage_Lockin1）。"""
    return bool(_LOCKIN_NAME.search(str(name or "")))


def ac_slope(I, V) -> bool:
    """lock-in 的通道（還沒除以激發電流）量到的是哪一種形狀：dV/dI（直流偏壓 + 小交流激發）→ True；V–I（掃的就是交流電流自己）→ False（v2.208.0）。
    V–I 的回到正常態之後一直跟著電流變大；dV/dI 的停在定值，Ic 那裡還會先衝高再掉下來。看不出來（沒有幾條有電壓）→ False（照以前當成 V）。"""
    from .ridge import noise_of
    I, V = (np.atleast_2d(np.asarray(a, float)) for a in (I, V))
    if I.shape != V.shape or V.shape[1] < 24:
        return False
    s, votes = noise_of(V), []
    for r in np.unique(np.linspace(0, len(V) - 1, 60).astype(int)):
        ok = np.isfinite(I[r]) & np.isfinite(V[r])
        if ok.sum() < 24:
            continue
        x, y = np.abs(I[r][ok]), np.abs(V[r][ok])
        o = np.argsort(x, kind="stable")
        x, y = x[o], y[o]
        y = np.median(np.stack([y[:-2], y[1:-1], y[2:]]), axis=0)
        x = x[1:-1]
        last, mid = y[x > 0.92 * x[-1]], y[(x > 0.7 * x[-1]) & (x < 0.8 * x[-1])]
        if len(last) < 2 or len(mid) < 2 or not np.median(last) > 6 * (s if s > 0 else 0.0):
            continue
        end, half = float(np.median(last)), float(np.median(mid))
        if y.max() - end > max(0.4 * end, 8 * s):
            votes.append(True)
        elif half > 0.3 * end:                                              # 這一段都已經回到正常態
            votes.append(end - half < 0.07 * end)
    return bool(votes) and float(np.mean(votes)) > 0.5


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


_PRE_ALL = [(1e-15, "f"), (1e-12, "p"), *_PREFIXES, (1e6, "M"), (1e9, "G"), (1e12, "T")]
_SCALES = ("A", "V", "Ω", "Ohm", "ohm", "S", "Hz", "W", "F", "H")      # 前面可以加 k、M 的單位
_SMALL_ONLY = ("T", "K", "s", "m")                                    # 只往小的換（mT、mK、ms）：沒有人寫 kT、kK
READABLE = 2000                                                       # 換算後最大的數字要小於這個


def split_unit(unit):
    """'Ω/A²' → ('Ω', [('A', 2)])、'Ω·A⁻¹·T⁻¹' → ('Ω', [('A', 1), ('T', 1)])、'mV' → ('mV', [])。"""
    t = str(unit or "")
    if "⁻" in t:
        num, *parts = t.split("·")
        parts = [q.replace("⁻", "", 1) for q in parts]
    else:
        num, sep, den = t.partition("/")
        parts = den.split("/") if sep else []
    out = []
    for part in parts:
        m = re.fullmatch(rf"(.+?)([{_SUPS}]*)", part.strip())
        if m is None:
            return t, []
        out.append((m.group(1), int("".join(_SUP_BACK[c] for c in m.group(2)) or 1)))
    return num, out


def join_unit(num, dens):
    """split_unit 反過來：('Ω', [('A', 2)]) → 'Ω/A²'；分母有兩種 → 'Ω·A⁻¹·T⁻¹'（不用括號：別的地方會從軸名稱的最後一個括號讀單位）。"""
    if not dens:
        return num
    if len(dens) == 1:
        return f"{num or '1'}/{dens[0][0]}{_sup(dens[0][1])}"
    return "·".join([num or "1"] + [f"{u}⁻{_SUP['1'] if k == 1 else _sup(k)}" for u, k in dens])


def _pick(mx, prefixes):
    """第一個讓數字小於 READABLE 的前綴；都不行 → 最大的那個。"""
    return next(((p, s) for p, s in prefixes if mx / p < READABLE), prefixes[-1])


def _auto_scale(mx, unit, per=None):
    """自動挑前綴：(除數, 顯示單位)。一般在 n～k 之間；放不下時（v2.165.0，以前圖上只寫 1e7 之類的次方）：
    分母是電流（二次微分的 Ω/A）、或 X 軸現在用 mV 這種小單位 → 分母換成 mA、μA、nA（1×10⁷ Ω/A = 10 Ω/μA；per = X 軸的倍率，
    優先用一樣的）；其他 → MΩ、GΩ、MΩ/V；太小 → pA、fA。"""
    num, dens = split_unit(unit)
    small = num in _SMALL_ONLY
    if num not in _SCALES and not small and num != "1":
        return 1.0, unit                                              # °、%、a.u.…：前面不加 k、m
    if num != "1" and mx / 1e-9 < 0.01:
        p, s = _pick(mx, _PRE_ALL)
        return p, s + unit
    normal = [(1.0, "")] if num == "1" else ([q for q in _PREFIXES if q[0] <= 1.0] if small else _PREFIXES)
    p, s = _pick(mx, normal)
    if mx / p < READABLE:
        return p, s + unit if num != "1" else unit
    if dens and dens[0][0] in _SCALES + _SMALL_ONLY and (num == "1" or (per < 0.999 if per else dens[0][0] == "A")):
        u, k = dens[0]
        ways = [(1e-3, "m"), (1e-6, "μ"), (1e-9, "n")]
        if per:                                                       # 和 X 軸同一個單位（I (μA) → Ω/μA）；還是放不下才往下換
            ways = [w for w in ways if np.isclose(w[0], per)] + [w for w in ways if w[0] < per * 0.999]
        for q, w in ways or [(1e-9, "n")]:
            f = q ** -k
            p2, s2 = _pick(mx / f, normal)
            if mx / f / p2 < READABLE and (per or p2 <= 1.0):
                break
        name = join_unit(num, [(w + u, k)] + dens[1:])
        return f * p2, (s2 + name if num != "1" else name)
    if small or num == "1":
        return 1.0, unit
    p, s = _pick(mx, _PRE_ALL)
    return p, s + unit


def si_scale(values, unit: str, choice: str = "自動", name: str = None, per: float = None):
    """回傳 (除數, 顯示單位)。例：1.2e-3 A → (1e-6, 'μA')。name：軸的參數名稱（電壓單位不套用在閘極；
    v2.96.0：這個參數在 ✎ 軸名稱固定了單位 → 用那個）。per：微分的分母（X 軸）現在顯示的倍率，見 _auto_scale。"""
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
    return (1.0, unit) if mx == 0 else _auto_scale(mx, unit, per)


def si_text(v, unit, digits=5):
    """SI 的數字寫成看得懂的：687.42、"Ω" → 「687.42 Ω」、3.1e-5、"S" → 「31 μS」；沒有單位就只寫數字。"""
    if not unit or not np.isfinite(v):
        return f"{v:.{digits}g}"
    sc, u = si_scale(np.array([abs(float(v))]), unit)
    if round(abs(v / sc), 9) >= 10 ** digits and u[:-len(unit)] in _PRE_POW:                    # 位數不夠寫：進一級，不要寫成 1.85e+03 μV（v2.219.0）
        up = _POW_PRE.get(_PRE_POW[u[:-len(unit)]] + 3)
        if up is not None:
            sc, u = sc * 1000, up + unit
    return f"{v / sc:.{digits}g} {u}"


_RATIO = {("V", "A"): "Ω", ("A", "V"): "S"}
_PRE_POW = {"f": -15, "p": -12, "n": -9, "μ": -6, "u": -6, "m": -3, "": 0, "k": 3, "M": 6, "G": 9, "T": 12}
_POW_PRE = {v: k for k, v in _PRE_POW.items() if k != "u"}


def derivative_unit(y_unit: str, x_unit: str) -> str:
    """y 的單位 ÷ x 的單位，寫成最簡單的樣子：V÷A = Ω、A÷V = S、Ω÷A = Ω/A、(Ω/A)÷A = Ω/A²、(V/T)÷T = V/T²、
    (Ω/A)÷T = Ω·A⁻¹·T⁻¹、沒有單位÷A = 1/A。帶前綴的也可以（圖上的單位）：mV÷μA = kΩ、(Ω/μA)÷μA = Ω/μA²。"""
    yu, xu = str(y_unit or ""), str(x_unit or "")
    if not xu:
        return yu
    for (top, bottom), out in _RATIO.items():
        if yu.endswith(top) and xu.endswith(bottom) and yu[:-1] in _PRE_POW and xu[:-1] in _PRE_POW:
            got = _POW_PRE.get(_PRE_POW[yu[:-1]] - _PRE_POW[xu[:-1]])
            if got is not None:
                return got + out
    num, dens = split_unit(yu)
    for i, (u, k) in enumerate(dens):
        if u == xu:
            return join_unit(num, dens[:i] + [(u, k + 1)] + dens[i + 1:])
    return join_unit(num, dens + [(xu, 1)])


def rescale_unit(mx, unit):
    """圖上已經換過單位的數字（最大 mx，單位例如 Ω/μA）太大或太小 → (再除以多少, 新的單位)；剛好、或前面不能加前綴 → (1.0, unit)。"""
    num, dens = split_unit(unit)
    base = next((b for b in sorted(_SCALES, key=len, reverse=True) if num.endswith(b) and num[:-len(b)] in _PRE_POW), None)
    if base is None or not np.isfinite(mx) or not mx > 0 or 0.1 <= mx < READABLE:
        return 1.0, unit
    now = _PRE_POW[num[:-len(base)]]
    want = int(np.clip(3 * np.floor((np.log10(mx) + now) / 3), -15, 12))
    return 10.0 ** (want - now), join_unit(_POW_PRE[want] + base, dens)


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
    turned: object = None         # 蛇形掃：哪幾條是反方向掃的（已經翻成和第一條一樣的順序；v2.208.0）；一般 = None
    fixed: bool = False           # 固定電流掃磁場（閘極）量的，已經換成每個磁場一條 I–V（v2.213.0，`by_bias`）
    even: object = None           # 每個磁場的電流點不一樣多，換到同一組電流過（v2.218.0，`evenout.even` 的說明）；一般 = None
    flat: object = None           # 電壓平掉的地方拿掉過：平在多少（v2.206.0，`limits.Trimmed`）
    first: int = 0                # 只用了整張圖的一段（磁場來回掃的）：從整張圖的第幾條開始（v2.213.0，`legs.Outward`）
    src: object = None            # 好幾筆接成一張的：{"run": 每一條是哪一筆, "row": 是那一筆的第幾條…}（v2.219.0，`beside`）；一般 = None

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


def unfold(fast, z):
    """蛇形掃（一條往上、下一條往下）：反過來的那幾條翻成和第一條一樣的順序 → (fast, z, 哪幾條翻過)；不是 → (fast, z, None)。
    以前每一條的順序不一樣，色圖整張是空白的（v2.208.0）。"""
    if len(fast) < 2 or fast.shape[1] < 3:
        return fast, z, None
    a = fast[:, -1] - fast[:, 0]
    way = np.sign(np.where(np.isfinite(a), a, 0.0))
    first = way[np.flatnonzero(way)[0]] if way.any() else 0.0
    turned = way == -first
    if not first or not turned.any():
        return fast, z, None
    with np.errstate(all="ignore"):
        ref, step = np.nanmedian(fast[way == first], axis=0), float(np.nanmedian(np.abs(np.diff(fast, axis=1))))
        if not step > 0 or np.nanmin(np.diff(ref) * first) < 0 or np.nanmax(np.abs(np.nanmedian(fast[turned][:, ::-1], axis=0) - ref)) > step:
            return fast, z, None                                              # 不是同一段電流反過來掃（例如一條 0 → +I、一條 0 → −I）
    fast, z = np.array(fast), np.array(z)
    fast[turned], z[turned] = fast[turned][:, ::-1], z[turned][:, ::-1]
    return fast, z, turned


def by_bias(slow, fast, z, units):
    """固定電流（電壓）、掃磁場或閘極量的（v2.213.0，使用者 2026-12-31「1-10」）：這種圖要換成「每個磁場一條 I–V」，找 Ic、JDE、切線那些功能才能用。
    slow、fast、z = 參數名稱。慢軸是供應的電流（電壓）、快軸是磁場或閘極、量的是另一個 → True。"""
    u = lambda n: (units or {}).get(n, "")      # noqa: E731
    return axis_condition(slow, u(slow)) is None and axis_condition(fast, u(fast)) in ("field", "gate") and detect_mode(u(slow), u(z), slow) in ("current_bias", "voltage_bias")


def turn_axes(S, F, Z):
    """(慢軸 × 快軸) → 兩個軸對調。快軸是讀回來的磁場、每一條的值差一點點的：先內插到同一組磁場，換過來每一條 I–V 才是同一個磁場。"""
    with np.errstate(all="ignore"):
        ref = np.nanmedian(F, axis=0)
        step = float(np.nanmedian(np.abs(np.diff(ref)))) if len(ref) > 1 else 0.0
        off = np.nanmax(np.abs(F - ref)) if np.isfinite(F).any() else 0.0
    if step > 0 and 0.1 * step < off and np.isfinite(F).all() and len(ref) > 2 and (np.diff(ref) > 0).all() | (np.diff(ref) < 0).all():
        way = 1 if ref[-1] > ref[0] else -1
        rows = [np.where((way * ref < f.min() - step) | (way * ref > f.max() + step), np.nan, np.interp(way * ref, f, z))      # 兩頭差不到一格的用最靠近的那一點
                for f, z in ((way * a[o], b[o]) for a, b in zip(F, Z) for o in [np.argsort(way * a, kind="stable")])]
        Z, F = np.array(rows), np.tile(ref, (len(F), 1))
    return F.T.copy(), S.T.copy(), Z.T.copy()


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
