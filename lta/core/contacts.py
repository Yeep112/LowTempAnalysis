"""接線表：哪兩個 pad 之間的通道長度（與寬度）。給 TLM（傳輸線法）用。

接線表放在 .db 旁邊，檔名 接線表.csv（或 contacts.csv），第一列是標題：

    pad_a, pad_b, length_um, width_um
    37, 38, 2, 2
    38, 13, 4, 2

width_um 可以省略（用分析裡填的通道寬度）。順序不重要（37-38 和 38-37 一樣）。
也可以直接在分析參數的「接線表」框裡打：37-38: 2, 38-13: 4（單位 μm）。
"""
from __future__ import annotations

import csv
import os
import re

from .db import _RE_PIN

TABLE_NAMES = ("接線表.csv", "contacts.csv", "contact_table.csv")
_RE_PAIR = re.compile(r"(?<![\d.])(\d{1,3})\s*(?:-|–|~|to)\s*(\d{1,3})(?![\d.])")
_RE_NUM = re.compile(r"\d+")


def pads_of(name: str):
    """實驗名稱裡的 pad：'VI_I_20, V_46' → ('20', '46')；4 點（I+ V+ V- I-）→ 量電壓的那一對 V+、V-。
    看不出來回傳 None。"""
    pins = _RE_PIN.findall(name or "")
    if len(pins) >= 4:
        v = [p for p in pins if p.upper().startswith("V")]
        pins = v[:2] if len(v) >= 2 else pins[1:3]
    if len(pins) >= 2:
        a, b = (_RE_NUM.search(p).group() for p in pins[:2])
        return (a, b) if a != b else None
    m = _RE_PAIR.search(re.sub(r"T_[\d.]+\s*m?K", "", name or ""))
    return (m.group(1), m.group(2)) if m and m.group(1) != m.group(2) else None


def _key(a, b):
    a, b = str(a).strip(), str(b).strip()
    return tuple(sorted((a, b), key=lambda s: (len(s), s)))


def parse_inline(text: str) -> dict:
    """'37-38: 2, 38-13: 4 / 3' → {('37','38'): (2.0, None), ('13','38'): (4.0, 3.0)}（長度 / 寬度 μm）。"""
    out = {}
    for tok in re.split(r"[,;\n，；]+", str(text or "")):
        tok = tok.strip()
        if not tok:
            continue
        if ":" not in tok and "：" not in tok:
            raise ValueError(f"接線表格式：pad-pad: 長度（μm），例如 37-38: 2；看不懂「{tok}」")
        pair, _, val = tok.replace("：", ":").partition(":")
        m = _RE_PAIR.search(pair)
        if not m:
            raise ValueError(f"接線表：「{pair.strip()}」看不出是哪兩個 pad（例如 37-38）")
        nums = [float(x) for x in re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", val)]
        if not nums:
            raise ValueError(f"接線表：「{tok}」缺少長度")
        out[_key(m.group(1), m.group(2))] = (nums[0], nums[1] if len(nums) > 1 else None)
    return out


def find_table(db_path: str):
    """.db 旁邊的接線表路徑（沒有就 None）。"""
    folder = os.path.dirname(db_path or "")
    if not folder:
        return None
    for n in TABLE_NAMES:
        path = os.path.join(folder, n)
        if os.path.isfile(path):
            return path
    return None


def read_table(path: str) -> dict:
    """讀 CSV 接線表 → {(pad, pad): (長度 μm, 寬度 μm 或 None)}。"""
    out = {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    if not rows:
        return out
    head = [h.strip().lower() for h in rows[0]]
    has_head = not all(re.fullmatch(r"[-+\d.eE]*", h) for h in head)
    def col(*names, default=None):
        for n in names:
            if n in head:
                return head.index(n)
        return default
    ia, ib = col("pad_a", "a", "pad1", default=0), col("pad_b", "b", "pad2", default=1)
    il, iw = col("length_um", "length", "l_um", "l", default=2), col("width_um", "width", "w_um", "w", default=3)
    for r in rows[1 if has_head else 0:]:
        if len(r) <= max(ia, ib, il) or not r[ia].strip():
            continue
        try:
            L = float(r[il])
        except ValueError:
            continue
        W = None
        if iw is not None and len(r) > iw and r[iw].strip():
            try:
                W = float(r[iw])
            except ValueError:
                W = None
        out[_key(r[ia], r[ib])] = (L, W)
    return out


def lookup(table: dict, pads):
    if not pads:
        return None
    return table.get(_key(*pads))
