"""量測即時圖、Telegram 小圖共用的座標軸寫法（v2.146.0 從 sweep_ui 拿出來；不用 Tk）。只改顯示，資料不動。"""
from __future__ import annotations


def eng_axis(axis, unit, name=None):
    """這個軸的刻度用工程記號加單位（2 µA、−4 mV、50 mK）；沒有單位的照原本的。name 有給就順便寫軸名稱：
    刻度已經帶單位（還可能是 µ、m）時名稱不再寫「(A)」，才不會看成 2 µA (A)。"""
    from matplotlib.ticker import EngFormatter, ScalarFormatter
    cur = axis.get_major_formatter()
    if unit:
        if not isinstance(cur, EngFormatter) or cur.unit != unit:
            axis.set_major_formatter(EngFormatter(unit=unit, sep=" "))
    elif isinstance(cur, EngFormatter):
        axis.set_major_formatter(ScalarFormatter())
    if name is not None:
        axis.label.set_text(str(name))


def min_span(lo, hi, frac=1e-3):
    """幾乎是平的曲線（1000.00x Ω）：上下範圍至少是數值的 frac，不要把最後一位的雜訊放大成一整張圖。"""
    mid, half = 0.5 * (lo + hi), 0.5 * (hi - lo)
    need = 0.5 * frac * abs(mid)
    return (lo, hi) if half >= need else (mid - need, mid + need)
