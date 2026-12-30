"""選了但是沒有畫出來的：一定寫是哪幾筆、為什麼（v2.205.0，使用者 2026-12-30：「好像沒有包含所有選取數據」）。
一筆不能用不要讓整頁畫不出來；也不要默默少一條線。"""
from __future__ import annotations

from .runfilter import run_span


def said(out):
    """[(run 編號, 為什麼)…] → 文字結果最上面的幾行，同樣原因的放一起。"""
    by = {}
    for run, why in out or ():
        by.setdefault(why, set()).add(int(run))
    return [f"⚠ {run_span(r, most=8)} 沒有畫：{why}" for why, r in by.items()]


def with_T(items):
    """要對溫度畫的功能：沒有溫度的拿掉 → (留下的, 拿掉的)；全部都沒有 → 不拿掉（那個功能自己說要溫度）。"""
    keep = [it for it in items if getattr(it, "T", None) is not None]
    return (keep, [it for it in items if getattr(it, "T", None) is None]) if keep else (list(items), [])


NO_T = "沒有溫度（描述沒寫 T_…K）。在清單按 F2 可以自己填"


def tell(res, out):
    """寫在一個 Result 的文字最上面。"""
    t = said(out)
    if t and hasattr(res, "text"):
        res.text = "\n".join(t) + "\n" + (res.text or "")
    return res
