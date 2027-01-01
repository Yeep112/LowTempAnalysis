"""資料清單搜尋框的條件：名稱裡的 key=value（例如 BG=20、BG=-20..20、TG_10=-3V）與溫度 T=1.6、T=1..2。

    value_condition("BG=-20..20") → 條件物件；不是 key=value 的寫法（或值看不懂）→ None（照舊當成文字搜尋）
    value_condition("T=0.35|0.8|1.6") → 其中一個就算（v2.216.0，清單上面「只看」那一列點好幾個時）
    cond.match(exp_name, T_K) → True / False
"""
import re
from functools import lru_cache

_NUM = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"
_TOKEN = re.compile(rf"^([A-Za-z][A-Za-z0-9]*)(?:_\d+)?\s*=\s*({_NUM})?\s*(?:(?:\.\.|~|:)\s*({_NUM})?)?\s*([a-zA-Zμ]*)$")
_SCALE = {"": 1.0, "v": 1.0, "mv": 1e-3, "uv": 1e-6, "μv": 1e-6, "k": 1.0, "mk": 1e-3,
          "t": 1.0, "mt": 1e-3, "a": 1.0, "ma": 1e-3, "ua": 1e-6, "μa": 1e-6, "na": 1e-9}


def _scale(unit):
    return _SCALE.get((unit or "").lower())


class ValueCondition:
    def __init__(self, key, lo, hi, exact, unit=""):
        self.key, self.lo, self.hi, self.exact, self.unit = key, lo, hi, exact, unit

    def _ok(self, v):
        if v is None:
            return False
        if self.exact:
            return abs(v - self.lo) <= 1e-9 + 1e-6 * abs(self.lo)
        return (self.lo is None or v >= self.lo - 1e-12) and (self.hi is None or v <= self.hi + 1e-12)

    def values(self, exp_name):
        """名稱裡這個 key 的所有值（換成基本單位：V、K…），例如 'BG_26=20V' → [20.0]。"""
        out = []
        pat = re.compile(rf"(?<![A-Za-z0-9]){re.escape(self.key)}(?:_\d+)?\s*=\s*({_NUM})\s*([a-zA-Zμ]*)", re.I)
        for num, unit in pat.findall(str(exp_name or "")):
            sc = _scale(unit)
            if sc is None:                                 # 後面接的不是單位（例如 BG=20V,）→ 只取數字
                sc = 1.0
            out.append(float(num) * sc)
        return out

    def match(self, exp_name, T_K=None):
        if self.key.lower() == "t":
            if T_K is not None:
                if self.exact and float(f"{self.lo:.3g}") == self.lo:      # 三位以內的（T=2.4）：溫度計自己會抖，2.401 K 也是同一個溫度（v2.216.0，和圖例 _t3 一樣）
                    return float(f"{float(T_K):.3g}") == self.lo or self._ok(float(T_K))
                return self._ok(float(T_K))
            return any(self._ok(v) for v in self.values(exp_name))
        ax = _FIELD_KEY.fullmatch(self.key)
        if ax:                                             # v2.164.0：By=-2.5mT、B=-5..5（沒寫單位 = 照名稱裡寫的那個數字）；沒寫磁場的 = 0
            got = field_settings(exp_name)
            axis = ax.group(1).lower()
            hit = [f for f in got if not axis or f[0] == axis]
            if hit:
                return any(self._ok(f[1] if self.unit else f[2]) for f in hit)
            return not got and self._ok(0.0)
        return any(self._ok(v) for v in self.values(exp_name))


class OneOf(ValueCondition):
    """「T=0.35|0.8」：其中一個符合就算（v2.216.0）。"""

    def __init__(self, key, parts):
        super().__init__(key, parts[0].lo, parts[-1].hi, False, parts[0].unit)
        self.parts = parts

    def match(self, exp_name, T_K=None):
        return any(p.match(exp_name, T_K) for p in self.parts)


def value_condition(token):
    """搜尋框的一個詞 → ValueCondition；不是條件 → None。
    BG=20（等於）、BG=-20..20 / BG=-20~20（範圍，含兩端）、BG=..0、BG=5..（單邊）、可以加單位 BG=500mV、T=40mK；T=0.35|0.8 = 其中一個就算。"""
    t = str(token or "").strip().replace("−", "-").replace("～", "~").replace("｜", "|")
    if "|" in t and "=" in t:
        key, _, rest = t.partition("=")
        parts = [value_condition(f"{key}={v}") for v in rest.split("|") if v.strip()]
        return OneOf(parts[0].key, parts) if parts and all(p is not None for p in parts) else None
    m = _TOKEN.match(t)
    if not m:
        return None
    key, a, b, unit = m.group(1), m.group(2), m.group(3), m.group(4)
    rng = any(sep in t.split("=", 1)[1] for sep in ("..", "~", ":"))
    sc = _scale(unit)
    if sc is None or (a is None and b is None):
        return None
    lo = float(a) * sc if a is not None else None
    hi = float(b) * sc if b is not None else None
    if not rng:
        return ValueCondition(key, lo, lo, True, unit)
    if lo is not None and hi is not None and lo > hi:
        lo, hi = hi, lo
    return ValueCondition(key, lo, hi, False, unit)


_UNITS_TEXT = "V、mV、K、mK、T、mT、A、mA、μA、nA"


def token_problem(token):
    """看起來想寫條件（有 =）但看不懂時，回傳一句說明；沒問題或不是條件 → None。
    例：'BG=2O' → '「BG=2O」：2O 不是數字（例如 BG=20、BG=-20..20）'"""
    t = str(token or "").strip().replace("−", "-").replace("～", "~")
    if "=" not in t or value_condition(t) is not None or t.startswith(("#", "-#")):     # #標籤（v2.77.0）
        return None
    key, _, val = t.partition("=")
    key, val = key.strip(), val.strip()
    if "|" in val.replace("｜", "|"):                      # T=0.35|0.8o：說是哪一個看不懂
        return next((p for v in val.replace("｜", "|").split("|") for p in [token_problem(f"{key}={v}")] if p), None)
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9]*(?:_\d+)?", key):
        return f"「{token}」：= 左邊要是名稱裡的代號（例如 BG、TG、T）"
    k = key.split("_")[0]
    if not val:
        return f"「{token}」：= 後面要填數字或範圍（例如 {k}=20、{k}=-20..20）"
    m = re.fullmatch(rf"(.*?)\s*([a-zA-Zμ]*)", val)
    body, unit = (m.group(1), m.group(2)) if m else (val, "")
    if unit and _scale(unit) is None and re.fullmatch(rf"{_NUM}(?:\s*(?:\.\.|~|:)\s*{_NUM})?", body or ""):
        if re.search(r"[oO]", unit):                   # 2O、4OmK：多半是把 0 打成字母 O
            last = re.split(r"\.\.|~|:", val)[-1].strip()
            return f"「{token}」：{last} 不是數字（0 打成字母 O 了嗎？例如 {k}=20）"
        return f"「{token}」：{unit} 不是認得的單位（可以用 {_UNITS_TEXT}）"
    parts = re.split(r"\.\.|~|:", val, maxsplit=1)
    for part in parts:
        p_ = part.strip()
        if p_ and not re.fullmatch(rf"{_NUM}\s*[a-zA-Zμ]*", p_):
            return f"「{token}」：{p_} 不是數字（例如 {k}=20、{k}=-20..20）"
    if re.search(r"\.{3,}|\.\.\s*\.\.", val):
        return f"「{token}」：範圍寫成 {k}=-20..20（兩個點）"
    return f"「{token}」看不懂：寫成 {k}=20、{k}=-20..20 或 {k}=..0"


_VSET = re.compile(rf"(?<![A-Za-z0-9])([A-Za-z][A-Za-z0-9]*?)(?:_\d+)?\s*=\s*({_NUM})\s*(mV|V)(?![A-Za-z])")


def voltage_settings(name):
    """名稱裡固定的電壓設定（單位 V / mV）：'IV, BG_26=20V, TG_10=-15V, I=4e-8' → [('BG', 20.0), ('TG', -15.0)]（V）。"""
    out = []
    for key, num, unit in _VSET.findall(str(name or "")):
        out.append((key, float(num) * (1e-3 if unit == "mV" else 1.0)))
    return out


def voltage_text(name):
    """清單的「閘極」欄：'BG=20, TG=−15'（V；沒有就空字串）。"""
    return ", ".join(f"{k}={v:g}".replace("-", "−") for k, v in voltage_settings(name))


# ---------------------------------------------------------------- 名稱裡固定的磁場（v2.164.0，使用者 2026-12-26：掃 IV 時停在某個磁場）
_FIELD_KEY = re.compile(r"[Bb]_?([xyzXYZ]?)")
_FSET = re.compile(rf"(?<![A-Za-z0-9])B_?([xyzXYZ]?)[_\s=]*({_NUM})\s*(mT|uT|μT|µT|kG|T|G|Oe)(?![A-Za-z])(?!\s*_?(?:to(?![A-Za-z])|→|~|->|\.\.))(?!\s*_\s*{_NUM}\s*(?:mT|uT|μT|µT|kG|T|G|Oe)(?![A-Za-z]))")
_FSCALE = {"T": 1.0, "mT": 1e-3, "uT": 1e-6, "μT": 1e-6, "µT": 1e-6, "kG": 0.1, "G": 1e-4, "Oe": 1e-4}


@lru_cache(maxsize=4096)
def field_settings(name):
    """名稱裡固定的磁場：'IV_I+_1, …, T_2.4k, By_-2.5mT, I+_I-' → (('y', -0.0025, -2.5, 'mT'),)：(方向, T, 寫的數字, 寫的單位)。
    只寫方向（By）、寫的是範圍（By_-2mT_to_2mT、By_-10mT_10mT，掃磁場）、沒寫單位的不算。"""
    out = []
    for ax, num, unit in _FSET.findall(str(name or "").replace("−", "-")):
        v = float(num)
        out.append((ax.lower(), v * _FSCALE[unit], v, unit.replace("µ", "μ").replace("uT", "μT")))
    return tuple(out)


def field_text(name):
    """清單的「磁場」欄：'By −2.5 mT'；名稱裡沒寫 = 沒有磁場 → ''。"""
    return ", ".join(f"B{ax} {v:g} {u}".replace("-", "−") for ax, _t, v, u in field_settings(name))


def varies(infos):
    """這幾筆的條件哪幾樣不一樣（名稱裡寫的）→ {"T", "B", "gate"} 的子集：圖例只寫不一樣的那幾樣（v2.172.0，使用者 2026-12-27「要標記區分一下當下磁場」）。"""
    return {k for k in ("T", "B", "gate") if len({_ASPECT[k][0](i) for i in infos}) > 1}


def condition(info, vary):
    """這一筆在「不一樣的那幾樣」上是多少：「By −0.5 mT」「2.4 K、By 1 mT」。沒寫磁場 = B = 0。"""
    return "、".join(t for k in ("T", "B", "gate") if k in vary for t in [_ASPECT[k][1](info)] if t)


# ---------------------------------------------------------------- 標題寫相同的、圖例只寫不同的（v2.174.0，使用者 2026-12-27 20:33～20:35）
# 「相同的例如溫度 可以寫在標題 對於其他分析亦是如此」「在 label 中主要要描述的都是區分不同的」「label 也要標記哪一 run 最後回來找資料才會迅速」
_TTOK = re.compile(rf"T[_=]?\s*({_NUM})\s*(m?)[kK]")
# 「I_0_I+」「I_I+_0」寫的是電流從哪掃到哪，不是接點 0（v2.223.0：以前當成接點，寫了這個的量測全部變成「共用接點 0」，兩個樣品會合成一個、往回走的會當成接點對調）
PIN_A, PIN_Z = r"(?<![A-Za-z])(?<![^A-Za-z][IV]_)(?<!^[IV]_)", r"(?!_[IV][+-](?!_\d))"
_PTOK = re.compile(r"[IV][+-]?_\d+")


def _name(info):
    return str(getattr(info, "exp_name", "") or "")


def _t3(info):
    """溫度（三位有效數字）：量測時溫度計自己會抖，2.400 和 2.401 K 是同一個溫度。"""
    T = getattr(info, "T_K", None)
    return None if T is None else float(f"{T:.3g}")


def _t_text(info):
    from .common import fmt_T
    T = getattr(info, "T_K", None)
    return fmt_T(T) if T is not None else ""


def sweep_side(info):
    """清單記得的範圍：施加的電流（電壓）只掃一邊 → ("I", 1) / ("I", −1)；兩邊都有、不知道 → None。"""
    for name, r in (getattr(info, "ranges", None) or {}).items():
        sym = "I" if "current" in name else "V" if "voltage" in name else None
        if sym is None or not name.startswith("appl"):
            continue
        lo, hi = float(r[0]), float(r[1])
        top = max(abs(lo), abs(hi))
        if not top > 0 or min(abs(lo), abs(hi)) > 0.05 * top:
            return None
        return sym, 1 if hi > -lo else -1
    return None


def _way(info):
    from ..analysis2d.ic_trace import scan_up
    return scan_up(info)


def _pieces(name):
    """描述拆成一段一段 [(比對用的鍵, 原本的字)]：溫度、磁場、閘極照數值比（T_2.4k = T_2.40K），其他照字比（不分大小寫）。第一段「IV_I+_1」拆成「IV」和「I+_1」。"""
    out = []
    for k, part in enumerate(str(name or "").replace("−", "-").split(",")):
        t = part.strip()
        if not t:
            continue
        m = re.fullmatch(rf"(.+?)_({_PIN})", t) if k == 0 else None
        for q in ([m[1], m[2]] if m else [t]):
            T = _TTOK.fullmatch(q)
            B, V = field_settings(q) if _FSET.fullmatch(q) else (), voltage_settings(q) if _VSET.fullmatch(q) else []
            key = ("T", float(f"{float(T[1]) * (1e-3 if T[2] else 1):.3g}")) if T else ("B", B[0][0], round(B[0][1], 9)) if B else ("V", V[0]) if V else ("", re.sub(r"\s+", "", q).casefold())
            out.append((key, q))
    return out


def _rest(info):
    """描述裡溫度、磁場、閘極、接點以外的字（「I_0_I+」「from -11mT」）。"""
    return tuple(t for key, t in _pieces(_name(info)) if key[0] == "" and not _PTOK.fullmatch(t))


def _wiring(info):
    from .devices import wiring
    return wiring(_name(info))


_ASPECT = {                              # 哪一樣 → (比對用的值, 寫出來的字)
    "T": (_t3, _t_text),
    "B": (lambda i: tuple((ax, round(t, 9)) for ax, t, _v, _u in field_settings(_name(i))), lambda i: field_text(_name(i)) or "B = 0"),
    "gate": (lambda i: tuple(voltage_settings(_name(i))), lambda i: voltage_text(_name(i))),
    "pins": (lambda i: _wiring(i)[1], lambda i: _wiring(i)[0]),
    "side": (sweep_side, lambda i: "" if sweep_side(i) is None else "{} {} 0".format(sweep_side(i)[0], ">" if sweep_side(i)[1] > 0 else "<")),
    "way": (_way, lambda i: {True: "往上掃", False: "往下掃"}.get(_way(i), "")),
}


def tell_apart(infos):
    """圖例用：每一筆只寫和別筆不同的條件 → {run: "By −0.5 mT"、"2.4 K、I > 0"…}；都一樣（重複量的）→ ""。
    溫度、磁場、閘極、接點：不一樣就寫。還分不出來的，再加電流往哪邊掃、磁場往哪邊掃、描述裡其他不同的字（最多兩段）。"""
    infos = list(infos)
    if len(infos) < 2:
        return {i.run_id: "" for i in infos}
    use = [k for k in ("T", "B", "gate", "pins") if len({_ASPECT[k][0](i) for i in infos}) > 1]
    text = lambda i: "、".join(t for k in use for t in [_ASPECT[k][1](i)] if t)      # noqa: E731

    def twins():
        """現在寫出來一模一樣的那幾組。"""
        got = {}
        for i in infos:
            got.setdefault(text(i), []).append(i)
        return [g for g in got.values() if len(g) > 1]
    for k in ("side", "way"):
        if any(len({_ASPECT[k][0](i) for i in g}) > 1 for g in twins()):
            use.append(k)
    out = {i.run_id: text(i) for i in infos}
    for g in twins():
        words = {i.run_id: _rest(i) for i in g}
        same = set.intersection(*(set(w) for w in words.values()))
        for i in g:
            mine = [w for w in words[i.run_id] if w not in same and not (("side" in use or "way" in use) and re.fullmatch(r"[IV]_0_[IV][+-]", w))][:2]
            out[i.run_id] = "、".join(t for t in (out[i.run_id], *mine) if t)
    return out


def written(info):
    """只有一筆時圖例寫的條件：溫度，加上描述裡寫的磁場、閘極（沒寫的不寫）：「2.4 K、By −0.5 mT」。"""
    return "、".join(t for t in (_t_text(info), field_text(_name(info)), voltage_text(_name(info))) if t)


def run_span(ids, most=4, pieces=4):
    """很多筆 run 寫成一段（v2.183.0，使用者 2026-12-28）：「run 29, 30」；多於 most 筆：「run 31–78（48 筆）」、跳號的分段「run 31–46、63–78（32 筆）」；
    斷成太多段（例如只選奇數的）：「run 31–77 裡的 24 筆」。沒有 → ""。"""
    ids = sorted({int(i) for i in ids or ()})
    if not ids:
        return ""
    if len(ids) <= most:
        return "run " + ", ".join(map(str, ids))
    cut = [0, *(k + 1 for k in range(len(ids) - 1) if ids[k + 1] != ids[k] + 1), len(ids)]
    part = [(ids[a], ids[b - 1]) for a, b in zip(cut, cut[1:])]
    if len(part) > pieces:
        return f"run {ids[0]}–{ids[-1]} 裡的 {len(ids)} 筆"
    return "run " + "、".join(str(a) if a == b else f"{a}–{b}" for a, b in part) + f"（{len(ids)} 筆）"


def labels(infos):
    """每一筆的圖例名字：不同的條件＋ run 編號 → {run: "By −0.5 mT (53)"}；沒有不同的（重複量的）→「run 53」。只有一筆 → 描述裡寫的條件都寫。"""
    infos = list(infos)
    say = tell_apart(infos) if len(infos) > 1 else {i.run_id: written(i) for i in infos}
    return {r: f"{t} ({r})" if t else f"run {r}" for r, t in say.items()}


def shared(infos):
    """這幾筆都一樣的條件：「2.4 K · By −0.5 mT」（標題放不下整段描述時用）。磁場、閘極描述裡有寫才寫。"""
    infos = [i for i in infos if i is not None]
    say = {"T": _t_text, "B": lambda i: field_text(_name(i)), "gate": lambda i: voltage_text(_name(i))}
    return " · ".join(t for k, how in say.items() if infos and len({_ASPECT[k][0](i) for i in infos}) == 1 for t in [how(infos[0])] if t)


def legend_title(infos):
    """圖例上面那一行小字：溫度不一樣才寫 Temperature（以前固定寫，只有磁場不一樣時是錯的；v2.174.0）。"""
    return "Temperature" if varies(infos) == {"T"} else None


def common_name(infos):
    """標題用：好幾筆的描述裡相同的部分，照第一筆的順序：「IV_I+_1, V+_2, V-_3, I-_4, T_2.4K」。描述一樣 → 整個描述；沒有相同的 → ""。
    溫度都一樣、但描述寫法不同或沒寫 → 補在最後。"""
    infos = list(infos)
    names = [_name(i).strip() for i in infos]
    if not names or not all(names):
        return ""
    if len(set(names)) == 1:
        return names[0]
    every = [_pieces(n) for n in names]
    both = set.intersection(*({k for k, _t in p} for p in every))
    keep = [(k, t) for k, t in every[0] if k in both]
    out = ""
    for n, (_k, t) in enumerate(keep):
        glue = "" if not n else "_" if n == 1 and _PTOK.fullmatch(t) and keep[0] == every[0][0] and not _PTOK.fullmatch(keep[0][1]) and every[0][1][1] == t else ", "
        out += glue + t
    if not any(k[0] == "T" for k, _t in keep):
        T = {_t3(i) for i in infos}
        if len(T) == 1 and None not in T:
            out = ", ".join(x for x in (out, _t_text(infos[0])) if x)
    return out


# 描述裡可以省略的部分（已經有自己的欄、或每筆都一樣）：只影響清單的顯示，資料庫不動
_PIN = r"[IV][+-]?_\d+"
OMIT = {"pins": ("接點", "I+_1, V+_2"), "T": ("溫度", "T_2.4K"), "B": ("磁場", "By_-2.5mT"), "gate": ("閘極電壓", "BG_26=20V")}


def shorten(name, omit):
    """照 omit（OMIT 的 key）把描述的那幾段拿掉；全部拿光就照原本的。"""
    if not omit:
        return name
    out = []
    for part in str(name or "").split(","):
        t = part.strip()
        if "pins" in omit:
            t = re.sub(rf"^([A-Za-z]+)_{_PIN}$", r"\1", t)        # 'IV_I+_1' → 'IV'
            if re.fullmatch(_PIN, t):
                continue
        if ("T" in omit and re.fullmatch(rf"T[_=]?\s*{_NUM}\s*m?[kK]", t)) or ("gate" in omit and _VSET.fullmatch(t)) \
                or ("B" in omit and _FSET.fullmatch(t.replace("−", "-"))):
            continue
        if t:
            out.append(t)
    return ", ".join(out) or name


# ---------------------------------------------------------------- run 編號清單（v2.140.0）：261, 289-290, 316
_RUNS = re.compile(r"(\d+)(?:-(\d+))?")


def tokens(text):
    """搜尋框的字拆成一個一個詞：逗號、頓號、分號、空白都可以分開；「run 261」「run261」的 run 可以寫也可以不寫；1 - 5 中間可以有空白。"""
    t = str(text or "").replace("，", ",").replace("、", ",").replace("；", ",").replace(";", ",").replace("–", "-").replace("～", "~")
    t = re.sub(r"(?<![\w.])(\d+)\s+-\s+(\d+)(?![\w.])", r"\1-\2", t)
    t = re.sub(r"(?i)(?<![\w])runs?\s*(?=\d)", "", t)
    parts = re.split(r"[\s,]+", t) if re.search(r"\d\s*,\s*\d|,\s", t) or not re.search(r"[A-Za-z=]", t) else t.split()
    return [p for p in parts if p]


def run_list(text):
    """這幾個詞裡的 run 編號：[(從, 到)]。只有一個單獨的數字 → 也算（但那時名稱裡有這個數字的也會列出來）。"""
    out = []
    for p in tokens(text):
        m = _RUNS.fullmatch(p)
        if m:
            a, b = int(m.group(1)), int(m.group(2) or m.group(1))
            out.append((min(a, b), max(a, b)))
    return out


def split_runs(text):
    """(run 編號的範圍, 其他的詞)。兩個以上的編號 = 「或」（列出每一個）；只有一個數字、沒有範圍 → 照舊當一般的詞。"""
    runs = run_list(text)
    toks = tokens(text)
    if len(runs) < 2:
        return [], toks
    return runs, [t for t in toks if not _RUNS.fullmatch(t)]
