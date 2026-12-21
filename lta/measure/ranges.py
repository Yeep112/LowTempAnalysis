"""range／gain（v0.2.0，使用者 2026-12-21）：下拉選單＋可以手動輸入。

- 選項用 1、2、5 × 10ⁿ（使用者會用 2e-6、5e-6）：Irange 1e-7～1e-3（A／V）、Vrange 1e-3～1e1、Gain 1～1e4。
- 手動輸入任何正數都可以（也認 2u、5n、1k 這種寫法）；不在常用範圍內 → 回「要確認」，不是直接擋。
- 換算：輸出、讀值的設定可以寫 `"scale_from": {"name": "Irange", "k": 1000, "pow": -1}` → scale = k × range^pow
  （notebook 的 IVVI 版：`Irange_division = 1000 / Irange`；讀值 `meas = 原始值 / Gain` → `{"name": "Gain_K2", "pow": 1}`）。
  上限、速率是**物理值**，所以改 range 不用重新確認安全數值；但 range、gain 都是儀器上的實體開關，介面改的時候一定要提醒（switch_note）。
"""
from __future__ import annotations

import math

SPEC = {
    "Irange": {"lo": 1e-7, "hi": 1e-3, "unit": "A/V", "label": "電流 range", "where": "電流源模組（IVVI 的 S4c 等）上的 range 開關"},
    "Vrange": {"lo": 1e-3, "hi": 1e1, "unit": "V/V", "label": "電壓 range", "where": "電壓源模組上的 range 開關"},
    "Gain_K1": {"lo": 1.0, "hi": 1e4, "unit": "", "label": "K1 放大倍率", "where": "接 K1 那台放大器上的倍率"},
    "Gain_K2": {"lo": 1.0, "hi": 1e4, "unit": "", "label": "K2 放大倍率", "where": "接 K2 那台放大器上的倍率"},
    "Gain_L1": {"lo": 1.0, "hi": 1e4, "unit": "", "label": "lock-in 1 放大倍率", "where": "接 lock-in 1 那台放大器上的倍率"},
    "Gain_L2": {"lo": 1.0, "hi": 1e4, "unit": "", "label": "lock-in 2 放大倍率", "where": "接 lock-in 2 那台放大器上的倍率"},
}
ORDER = ("Irange", "Vrange", "Gain_K1", "Gain_K2", "Gain_L1", "Gain_L2")
_SUFFIX = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3, "k": 1e3, "K": 1e3, "M": 1e6}


class RangeError(ValueError):
    pass


def options(lo, hi):
    """lo～hi 之間的 1、2、5 × 10ⁿ（含兩端）。"""
    out = []
    e = int(math.floor(math.log10(lo))) - 1
    while True:
        for m in (1, 2, 5):
            v = float(f"{m}e{e}")
            if v > hi * (1 + 1e-9):
                return out
            if v >= lo * (1 - 1e-9):
                out.append(v)
        e += 1


def options_for(name):
    s = SPEC.get(name)
    return options(s["lo"], s["hi"]) if s else []


def fmt(v):
    """1e-06 → 1e-6、2e-06 → 2e-6、10.0 → 10、0.001 → 1e-3（和 notebook 的寫法一樣短）。"""
    if v is None:
        return ""
    v = float(v)
    if v != 0 and (abs(v) < 0.01 or abs(v) >= 1e4):
        e = int(math.floor(math.log10(abs(v))))
        m = v / 10 ** e
        if abs(m - round(m)) < 1e-9:
            m = round(m)
            if abs(m) == 10:
                m, e = m // 10, e + 1
        return f"{m:g}e{e}"
    return f"{v:g}"


def parse(text):
    """'2e-6'、'2u'、'5 n'、'1k' → float；不是正數 → RangeError。"""
    t = str(text).strip().replace(" ", "")
    if not t:
        raise RangeError("沒有填")
    mult = 1.0
    if t[-1] in _SUFFIX and not t[-1].isdigit():
        mult, t = _SUFFIX[t[-1]], t[:-1]
    try:
        v = float(t) * mult
    except ValueError:
        raise RangeError(f"「{text}」不是數字（可以寫 2e-6、2u、1k）")
    if not (v > 0) or math.isinf(v):
        raise RangeError("要是大於 0 的數字")
    return v


def check(name, value):
    """回傳 (數值, 要不要確認的說明 or "")：不在常用範圍內要使用者確認一次。"""
    v = parse(value) if isinstance(value, str) else float(value)
    if not (v > 0):
        raise RangeError("要是大於 0 的數字")
    s = SPEC.get(name)
    if s and not (s["lo"] * (1 - 1e-9) <= v <= s["hi"] * (1 + 1e-9)):
        return v, f"{s['label']} {fmt(v)} 不在平常的範圍（{fmt(s['lo'])}～{fmt(s['hi'])}），確定嗎？"
    return v, ""


def scale_of(spec, ranges):
    """輸出／讀值的換算倍數：有 scale_from 就用 range 算（k × range^pow），沒有就用 scale。"""
    sf = spec.get("scale_from") if isinstance(spec, dict) else None
    if sf:
        name = sf.get("name")
        r = (ranges or {}).get(name)
        if r is None:
            raise RangeError(f"還沒設定 {name}（在控制台的 range／gain 選）")
        r = float(r)
        if not (r > 0):
            raise RangeError(f"{name} 要大於 0")
        sc = float(sf.get("k", 1.0)) * r ** float(sf.get("pow", 1))
    else:
        sc = float(spec.get("scale", 1.0) or 1.0)
    if sc == 0 or math.isnan(sc) or math.isinf(sc):
        raise RangeError("換算倍數不能是 0")
    return sc


def switch_note(name, value):
    """改 range／gain 時要提醒的話：軟體改了不會動到儀器上的實體開關。"""
    s = SPEC.get(name) or {}
    where = s.get("where") or "儀器上的開關"
    return f"請確認{where}也是 {fmt(value)}。\n軟體只改換算，不會去動儀器上的開關；兩邊不一樣，數值會差很多倍。"
