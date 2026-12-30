"""色圖的顏色怎麼對到數值：上下限、gamma、「看弱的結構」（v2.205.0 從 gui/clim_ui.py 搬過來：匯出的程式碼在 Jupyter 裡也要畫得一樣，不能碰 tkinter）。"""
from __future__ import annotations

import math

import numpy as np
from matplotlib.colors import Normalize, PowerNorm

TWO_SIDED = {"RdBu_r", "RdBu", "coolwarm", "seismic", "bwr", "PuOr", "PiYG"}


def color_meshes(fig):
    """圖裡所有可調色階的色圖（add_map 畫的，掛著 lta_grid）。"""
    out = []
    for ax in fig.axes:
        for art in list(ax.images) + list(ax.collections):
            if getattr(art, "lta_grid", None) is not None and hasattr(art, "set_clim"):
                out.append(art)
    return out


def two_sided(mesh, lo, hi):
    """兩頭不同顏色、中間是 0 的（V 對 I、磁場、差值用的紅藍）：gamma 要從 0 往兩邊算。"""
    return mesh.get_cmap().name in TWO_SIDED and lo < 0 < hi and min(-lo, hi) >= 0.2 * max(-lo, hi)


def apply_norm(mesh, lo, hi, gamma):
    """把色階套到一張色圖（gamma ≠ 1 用 PowerNorm）；色條會跟著更新。"""
    lo, hi = float(lo), float(hi)
    if not (math.isfinite(lo) and math.isfinite(hi)) or hi <= lo:
        return
    g = float(gamma or 1.0)
    if abs(g - 1.0) < 1e-3:
        mesh.set_norm(Normalize(vmin=lo, vmax=hi))
    elif two_sided(mesh, lo, hi):
        mesh.set_norm(SignedPower(g, lo, hi))
    else:
        mesh.set_norm(PowerNorm(gamma=g, vmin=lo, vmax=hi))


class SignedPower(Normalize):
    """有正有負的（中間白色 = 0）也能放大弱的：0 留在原來的顏色，正、負兩邊各自是 |值| 的 gamma 次方。"""

    def __init__(self, gamma, vmin=None, vmax=None, clip=False):
        super().__init__(vmin, vmax, clip)
        self.gamma = float(gamma)

    def _f(self, v):
        return np.sign(v) * np.ma.abs(v) ** self.gamma

    def __call__(self, value, clip=None):
        value, one = self.process_value(value)
        self.autoscale_None(value)
        a, b = self._f(float(self.vmin)), self._f(float(self.vmax))
        out = np.ma.array((self._f(value) - a) / (b - a), mask=np.ma.getmask(value))
        return out[0] if one else out

    def inverse(self, value):
        a, b = self._f(float(self.vmin)), self._f(float(self.vmax))
        v = np.ma.asarray(value, float) * (b - a) + a
        return np.sign(v) * np.ma.abs(v) ** (1.0 / self.gamma)


WEAK = 0.5            # 「看弱的結構」：顏色照數值的平方根（實測：比背景高 6 Ω、最亮 100 多 Ω 的圖，兩者的顏色差從 8 % 變 19 %）


def weak_helps(mesh):
    """放大弱的有沒有用：大部分的值已經在顏色的中間，拉大下面那一段反而把它們擠在一起（平方根在 1/4 以下才是放大）。"""
    lo, hi = (float(v) for v in mesh.get_clim())
    v = float(np.median(finite_values(mesh))) if finite_values(mesh).size else lo
    t = abs(v) / max(-lo, hi) if two_sided(mesh, lo, hi) else (v - lo) / ((hi - lo) or 1.0)
    return t < 0.25


def show_weak(mesh):
    """弱的結構放大：顏色多留給小的值，上下限不變。已經是 log、自己調過的不動。"""
    if type(mesh.norm) is not Normalize:
        return False
    lo, hi = (float(v) for v in mesh.get_clim())
    if not (math.isfinite(lo) and math.isfinite(hi)) or hi <= lo:
        return False
    apply_norm(mesh, lo, hi, WEAK)
    return True


def finite_values(mesh, limit=400_000):
    Z = np.asarray(mesh.lta_grid[2], float).ravel()
    Z = Z[np.isfinite(Z)]
    if Z.size > limit:                                   # 大色圖：取樣就夠畫分布
        Z = Z[:: int(math.ceil(Z.size / limit))]
    return Z
