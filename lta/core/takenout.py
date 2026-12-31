"""自己拿掉、改過的數據要寫出來（v2.217.0）。

v2.216.0 起移除跳點之後線會接起來（使用者要的），圖上就看不出哪裡拿掉過；放進論文、給別人看的時候一定要說。
→ 每一張圖都算一次，文字結果寫一行、論文圖說寫一句。兩種來源：
  raw    原始資料上拿掉的跳點（core/spikes.py）：只算這張圖真的用到的那個量測值（spikes.USED）
  curve  在這一頁算出來的線上拿掉的點（JDE、描線…的 tr_exclude）：由頁面放進 Result.taken = {run: 幾點}
手動修過（平滑、補點、接回去）的本來就有寫（noise_ui.note）；圖說另外用 fixed 寫一句。
"""
from __future__ import annotations

from . import spikes as SP


def count(runs, res=None, used=None):
    """這張圖 → {"raw": {run: 幾點}, "curve": {run: 幾點}}，沒有的不放。runs：畫的是哪幾筆；used：用到的 (run, 量測值)。"""
    want = {int(r) for r in runs}
    raw = {}
    for r, ch in sorted(SP.USED if used is None else used):
        n = len(SP.removed(r, ch)) if r in want else 0
        if n:
            raw[r] = raw.get(r, 0) + n
    curve = {int(r): int(n) for r, n in (getattr(res, "taken", None) or {}).items() if n}
    return {k: v for k, v in (("raw", raw), ("curve", curve)) if v}


def _who(got, most=6):
    return "、".join(f"run {r} 的 {n} 點" for r, n in list(got.items())[:most]) + (f"…共 {len(got)} 筆" if len(got) > most else "")


def lines(got):
    """文字結果要多寫的那幾行。"""
    out = []
    if "raw" in got:
        out.append(f"手動拿掉原始資料的 {sum(got['raw'].values())} 點（{_who(got['raw'])}）：沒有畫、沒有拿來算，線直接接到下一點；原始 .db 沒有動")
    if "curve" in got:
        out.append(f"手動拿掉線上的 {sum(got['curve'].values())} 點（{_who(got['curve'])}）：沒有畫、沒有拿來算，線直接接到下一點")
    return out


def total(got):
    return sum(n for v in (got or {}).values() for n in v.values())


def caption(got, fixed=0, zh=False):
    """論文圖說的句子（0～2 句）。"""
    n, out = total(got), []
    if n:
        out.append(f"手動拿掉 {n} 點，線直接接到下一個有的點" if zh else f"Lines connect the remaining data; {n} data point{'s were' if n > 1 else ' was'} removed by hand")
    if fixed:
        out.append(f"原始資料手動修過 {fixed} 處" if zh else f"The data were corrected by hand at {fixed} place{'s' if fixed > 1 else ''}")
    return out
