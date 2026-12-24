"""資料清單搜尋框的條件：名稱裡的 key=value（例如 BG=20、BG=-20..20、TG_10=-3V）與溫度 T=1.6、T=1..2。

    value_condition("BG=-20..20") → 條件物件；不是 key=value 的寫法（或值看不懂）→ None（照舊當成文字搜尋）
    cond.match(exp_name, T_K) → True / False
"""
import re

_NUM = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"
_TOKEN = re.compile(rf"^([A-Za-z][A-Za-z0-9]*)(?:_\d+)?\s*=\s*({_NUM})?\s*(?:(?:\.\.|~|:)\s*({_NUM})?)?\s*([a-zA-Zμ]*)$")
_SCALE = {"": 1.0, "v": 1.0, "mv": 1e-3, "uv": 1e-6, "μv": 1e-6, "k": 1.0, "mk": 1e-3,
          "t": 1.0, "mt": 1e-3, "a": 1.0, "ma": 1e-3, "ua": 1e-6, "μa": 1e-6, "na": 1e-9}


def _scale(unit):
    return _SCALE.get((unit or "").lower())


class ValueCondition:
    def __init__(self, key, lo, hi, exact):
        self.key, self.lo, self.hi, self.exact = key, lo, hi, exact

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
                return self._ok(float(T_K))
            return any(self._ok(v) for v in self.values(exp_name))
        return any(self._ok(v) for v in self.values(exp_name))


def value_condition(token):
    """搜尋框的一個詞 → ValueCondition；不是條件 → None。
    BG=20（等於）、BG=-20..20 / BG=-20~20（範圍，含兩端）、BG=..0、BG=5..（單邊）、可以加單位 BG=500mV、T=40mK。"""
    t = str(token or "").strip().replace("−", "-").replace("～", "~")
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
        return ValueCondition(key, lo, lo, True)
    if lo is not None and hi is not None and lo > hi:
        lo, hi = hi, lo
    return ValueCondition(key, lo, hi, False)


_UNITS_TEXT = "V、mV、K、mK、T、mT、A、mA、μA、nA"


def token_problem(token):
    """看起來想寫條件（有 =）但看不懂時，回傳一句說明；沒問題或不是條件 → None。
    例：'BG=2O' → '「BG=2O」：2O 不是數字（例如 BG=20、BG=-20..20）'"""
    t = str(token or "").strip().replace("−", "-").replace("～", "~")
    if "=" not in t or value_condition(t) is not None or t.startswith(("#", "-#")):     # #標籤（v2.77.0）
        return None
    key, _, val = t.partition("=")
    key, val = key.strip(), val.strip()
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
