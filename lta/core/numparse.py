"""數字輸入的各種寫法（v2.80.0）：1n、1e-9、1 nA、2.5k、−3 m、500μ 都看得懂。

- 單位前綴：p n μ/u m k M G（「m」= milli；「M」= mega）。
- 參數名稱寫了單位（例如「門檻（μA）」），打「1 nA」會換成那個單位（= 0.001）；沒寫就是基本單位（A、V、T…）。
- 純數字（1e-9、-3、0.5）照原本的意思，不換算。
"""
from __future__ import annotations

import re

PREFIX = {"p": 1e-12, "n": 1e-9, "μ": 1e-6, "µ": 1e-6, "u": 1e-6, "m": 1e-3, "": 1.0,
          "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9}
UNITS = ("A", "V", "T", "Ω", "ohm", "Ohm", "Hz", "s", "K", "G", "Oe", "W", "F")
_NUM = r"[+\-−]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+\-−]?\d+)?"
_RX = re.compile(r"^\s*(" + _NUM + r")\s*([pnμµumkKMG]?)\s*(" + "|".join(UNITS) + r")?\s*$")
_LABEL_UNIT = re.compile(r"[（(]\s*([pnμµumkMG]?)(" + "|".join(UNITS) + r")\b[^）)]*[）)]")


def label_prefix(label):
    """參數名稱裡的單位前綴的倍數：「門檻（μA）」→ 1e-6；沒寫單位 → None。"""
    m = _LABEL_UNIT.search(str(label or ""))
    if not m:
        return None
    return PREFIX.get(m.group(1), 1.0)


def parse(text, label=""):
    """文字 → 數字（float）；看不懂 → ValueError。純數字照原本的意思；有單位前綴才換算。"""
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return float(text)
    s = str(text).strip().replace("−", "-").replace("–", "-").replace(",", "")
    try:
        return float(s)
    except ValueError:
        pass
    m = _RX.match(s)
    if not m:
        raise ValueError(f"看不懂的數字：{text!r}")
    num, pre, unit = m.group(1).replace("−", "-"), m.group(2), m.group(3) or ""
    if pre == "K" and not unit:                 # 「4K」：溫度 4 K，不是 4000
        pre, unit = "", "K"
    if not pre:
        return float(num)
    val = float(num) * PREFIX[pre]
    lp = label_prefix(label)
    return val / lp if lp else val


def explain(text, label=""):
    """打的不是純數字時，換算後的值（顯示用）：「1 nA」→「= 0.001」；純數字或看不懂 → ""。"""
    s = str(text or "").strip()
    if not s:
        return ""
    try:
        float(s.replace("−", "-").replace(",", ""))
        return ""
    except ValueError:
        pass
    try:
        v = parse(s, label)
    except ValueError:
        return "⚠ 看不懂這個數字（可以打 1e-9、1n、1 nA）"
    return f"= {v:.6g}"
