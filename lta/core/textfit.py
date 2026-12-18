"""一行放得下的文字（v2.85.0）：放不下就從後面切掉、加「…」。不用 Tk（measure 由呼叫的人給），自我測試不開視窗也能測。"""
from __future__ import annotations


def fit_text(text, width, measure):
    """一行放得下的文字：放不下就從後面切掉、加「…」（二分搜尋，最多量 log₂(長度) 次）。measure(字串) → 像素。"""
    text = str(text or "").replace("\n", " ")
    if width <= 0 or measure(text) <= width:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if measure(text[:mid].rstrip() + "…") <= width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + "…"
