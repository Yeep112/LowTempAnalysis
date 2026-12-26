"""量測即時圖、Telegram 小圖共用的座標軸寫法（v2.146.0 從 sweep_ui 拿出來；不用 Tk）。只改顯示，資料不動。"""
from __future__ import annotations


_CLS = None


def _one_prefix():
    """一個軸只用一種單位的刻度（matplotlib 用到才載入）。"""
    global _CLS
    if _CLS is None:
        from matplotlib.ticker import EngFormatter

        class OnePrefix(EngFormatter):
            """v2.166.0：整個軸共用一個前綴，刻度只寫數字，單位寫在軸名稱（I (μA)、dV/dI (kΩ)）——和分析頁一樣。
            以前每一格各自換前綴，同一個軸會出現 1.0002 kΩ、1 kΩ、999.8 Ω，要自己換算才看得出差多少。"""
            name, sym = "", None
            _lta_scale, _lta_unit = 1.0, ""

            def format_ticks(self, values):
                from ..core.measurement import si_scale
                import numpy as np
                lo, hi = self.axis.get_view_interval() if self.axis is not None else (0.0, 0.0)
                self._lta_scale, self._lta_unit = si_scale(np.array([lo, hi], float), self.unit)
                if self.axis is not None and self.sym is not None:
                    text = f"{self.sym} ({self._lta_unit})" if self.sym and self._lta_unit else self.sym or self._lta_unit
                    if self.axis.label.get_text() != text:
                        self.axis.label.set_text(text)
                v = [float(x) / self._lta_scale for x in values]
                step = min((abs(b - a) for a, b in zip(v, v[1:]) if b != a), default=max((abs(x) for x in v), default=1.0) or 1.0)
                nd = 0
                while nd < 9 and abs(step * 10 ** nd - round(step * 10 ** nd)) > 1e-3 * max(step * 10 ** nd, 1e-9):      # 分得出相鄰兩格的最少位數
                    nd += 1
                import matplotlib
                minus = "\u2212" if matplotlib.rcParams["axes.unicode_minus"] else "-"
                return [f"{0.0 if abs(x) < step * 1e-6 else x:.{nd}f}".replace("-", minus) for x in v]

            def __call__(self, x, pos=None):                  # 滑鼠停著看的數字：照同一個單位
                return f"{x / self._lta_scale:.6g} {self._lta_unit}".strip()
        _CLS = OnePrefix
    return _CLS


def eng_axis(axis, unit, name=None):
    """這個軸的刻度用好讀的單位（μA、mV、mK…），整個軸同一種；沒有單位的照原本的。
    name 有給就寫軸名稱：有單位的寫「I (μA)」，單位跟著刻度換。"""
    from matplotlib.ticker import EngFormatter, ScalarFormatter
    cur = axis.get_major_formatter()
    if unit:
        if not isinstance(cur, _one_prefix()) or cur.unit != unit:
            cur = _one_prefix()(unit=unit)
            axis.set_major_formatter(cur)
        if name is not None:
            cur.sym = str(name)
            cur.format_ticks([])                              # 名稱先寫好（畫的時候會照當時的範圍再換一次單位）
    else:
        if isinstance(cur, EngFormatter):
            axis.set_major_formatter(ScalarFormatter())
        if name is not None:
            axis.label.set_text(str(name))


def min_span(lo, hi, frac=1e-3):
    """幾乎是平的曲線（1000.00x Ω）：上下範圍至少是數值的 frac，不要把最後一位的雜訊放大成一整張圖。"""
    mid, half = 0.5 * (lo + hi), 0.5 * (hi - lo)
    need = 0.5 * frac * abs(mid)
    return (lo, hi) if half >= need else (mid - need, mid + need)
