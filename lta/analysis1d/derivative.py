"""微分：I→V 為 dV/dI（Ω），V→I 為 dI/dV（S）；也可以畫倒數（例如 V→I 的 dV/dI）。"""
import numpy as np

from ..core.registry import P, Result, analysis, item_value
from ..core.measurement import si_scale, derivative_unit
from ._common import (LAYOUTS, METHODS, PREFIXES, SWEEP_MODES, SWEEP_TIP, curves_of, axis_scale, make_axes,
                      finish, compute_derivative, derivative_label, sweep_legs, _join, plot_sweep)

from .curve import ITEM_OFFSET, _offset_defaults  # noqa: E402  逐筆平移（與曲線相同）

DIRECTIONS = ["dY/dX（I→V 為 dV/dI、V→I 為 dI/dV）", "dX/dY（倒數）"]

# 給其他分析共用的參數
DERIV_PARAMS = [
    P("method", "微分方法", METHODS[0], METHODS),
    P("window", "平滑點數（SG）", 11),
    P("order", "多項式階數（SG）", 3),
    P("merge", "同一掃描值取平均", True),
    P("direction", "微分方向", DIRECTIONS[0], DIRECTIONS),
    P("ylog", "Y 軸用 log10", False),
    P("sweep", "去程 / 回程", SWEEP_MODES[0], SWEEP_MODES, tip=SWEEP_TIP),
]


def _deriv(x, y, p, inverse):
    x, d = compute_derivative(x, y, p["method"], p["window"], p["order"], p["merge"])
    if inverse:
        with np.errstate(divide="ignore", invalid="ignore"):
            d = 1.0 / d
        d[~np.isfinite(d)] = np.nan
    return x, d


def derivative_legs(curves, p):
    """每條曲線的 (去程 x, 去程 d, 回程 x, 回程 d)：每一段分開微分（不把去程、回程平均在一起）。"""
    inverse = p["direction"] == DIRECTIONS[1]
    mode = p.get("sweep", SWEEP_MODES[3])
    out = []
    for c in curves:
        x, y = c.x.values, c.y.values
        if mode == SWEEP_MODES[3] or mode not in SWEEP_MODES:
            out.append((*_deriv(x, y, p, inverse), np.array([]), np.array([])))
            continue
        fwd, back = [], []
        for a, b, f in sweep_legs(x):
            if b - a < 3 or (f and mode == SWEEP_MODES[2]) or (not f and mode == SWEEP_MODES[1]):
                continue
            seg = _deriv(x[a:b], y[a:b], p, inverse)
            if len(seg[0]):
                (fwd if f else back).append(seg)
        out.append((*_join(fwd), *_join(back)))
    return out


def derivatives(curves, p):
    """回傳 [(x SI, d SI)]（去程、回程接在一起，中間用 NaN 斷開）、軸標籤、縮放用的除數"""
    legs = derivative_legs(curves, p)
    out = [_join([(fx, fd)] + ([(bx, bd)] if len(bx) else [])) if len(fx) else (bx, bd)
           for fx, fd, bx, bd in legs]
    inverse = p["direction"] == DIRECTIONS[1]
    c0 = curves[0]
    num, den = (c0.x, c0.y) if inverse else (c0.y, c0.x)
    unit = derivative_unit(num.unit, den.unit)
    if p["ylog"]:
        return out, derivative_label(c0, inverse, log=True), None
    allv = np.concatenate([d for _, d in out if len(d)]) if out else np.array([])
    sd, u = si_scale(allv, unit)
    return out, derivative_label(c0, inverse, unit_text=u), sd


def transform(d, sd):
    """log 模式 sd=None：取 log10（負值與 0 去掉）"""
    if sd is None:
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.log10(np.where(d > 0, d, np.nan))
    return d / sd


@analysis("1D", "微分 dV/dI · dI/dV", group="常用", icon="∂", order=20, item_defaults=_offset_defaults, params=[
    P("xpre", "X 軸單位前綴", "自動", PREFIXES),
    P("layout", "排列", LAYOUTS[0], LAYOUTS),
    *DERIV_PARAMS,
    P("offset", "疊圖平移（Y 軸單位/條）", 0.0),
    ITEM_OFFSET,
], help="相鄰點差分 = notebook 做法；Savitzky-Golay = 先平滑再微分，雜訊較小。")
def derivative(fig, items, p):
    curves = curves_of(items)
    sx, xl = axis_scale([c.x for c in curves], p["xpre"])
    ders, yl, sd = derivatives(curves, p)
    legs = derivative_legs(curves, p)
    overlay = p["layout"] == LAYOUTS[0]
    axes, used = make_axes(fig, len(items), p["layout"])
    rows, lines = [], []
    for k, (it, (x, d), (fx, fd, bx, bd), ax) in enumerate(zip(items, ders, legs, axes)):
        if ax is None or not len(x):
            continue
        off = item_value(p, "item_offset", it, k * p["offset"]) if overlay else 0.0
        plot_sweep(ax, fx / sx, transform(fd, sd) + off, bx / sx, transform(bd, sd) + off, it.color, it.label, lw=1.2)
        if not overlay:
            ax.set_title(it.label, fontsize=9)
        rows += [[it.run_id, it.T, a, b] for a, b in zip(x, d) if np.isfinite(a)]
        center = np.abs(x) <= 0.05 * np.nanmax(np.abs(x))
        zero = np.nanmedian(d[center]) if center.any() else np.nan
        k_max = int(np.nanargmax(d)) if np.isfinite(d).any() else 0
        lines.append(f"run {it.run_id:>4}  {it.label:<14} 零偏壓附近 {zero:.5g}   "
                     f"最大 {d[k_max]:.5g} @ {x[k_max] / sx:+.4g}   （SI 單位）")
    finish(used, xl, yl, overlay, len(items))
    return Result(text="\n".join(lines), export={"derivative": (
        ["run_id", "T_K", "x (SI)", "derivative (SI)"], rows)})
