"""曲線 + 微分：上下對照（X 軸連動縮放）或疊在同一張（左 Y 軸微分、右 Y 軸曲線；v2.70.0）。"""
import numpy as np

from ..core.registry import P, Result, analysis
from ._common import PREFIXES, SWEEP_MODES, curves_of, axis_scale, split_sweep, plot_sweep, add_sweep_key, contrast_color
from .derivative import DERIV_PARAMS, derivatives, derivative_legs, transform


NAME = "曲線 + 微分 上下對照"
NAME_OV = "曲線 + 微分 疊圖"            # v2.70.0：同一張，左 Y 軸微分、右 Y 軸曲線
PARAMS = [
    P("xpre", "X 軸單位前綴", "自動", PREFIXES),
    *DERIV_PARAMS,
    P("offset_c", "曲線平移（Y 單位/條）", 0.0),
    P("offset_d", "微分平移（Y 單位/條）", 0.0),
]


@analysis("1D", NAME, group="看資料", icon="⇅", order=30, params=PARAMS,
          help="上：原始曲線；下：微分。縮放上面那張，下面會跟著動。")
def curve_and_derivative(fig, items, p):
    return _cd(fig, items, p, twin=False)


@analysis("1D", NAME_OV, group="看資料", icon="⇅", order=31, params=PARAMS, store=NAME,
          help="微分（實線，左邊的 Y 軸）和原始曲線（虛線，右邊的 Y 軸）疊在同一張，轉變的位置直接對得到。和「上下對照」共用參數。")
def curve_and_derivative_ov(fig, items, p):
    return _cd(fig, items, p, twin=True)


def _cd(fig, items, p, twin):
    curves = curves_of(items)
    sx, xl = axis_scale([c.x for c in curves], p["xpre"])
    sy, yl = axis_scale([c.y for c in curves])
    ders, dl, sd = derivatives(curves, p)
    legs = derivative_legs(curves, p)
    if twin:                                          # 疊在同一張：ax2（微分）在左軸、ax1（曲線）是右軸
        ax2 = fig.add_subplot(111)
        ax1 = ax2.twinx()
    else:
        ax1, ax2 = fig.subplots(2, 1, sharex=True)
    lines = []
    single = len(items) == 1
    for k, (it, c, (x, d), (fx, fd, bx, bd)) in enumerate(zip(items, curves, ders, legs)):
        ckw = dict(ls="--", lw=1.0, alpha=0.85) if twin else dict(lw=1.2)
        lab = f"{it.label}（曲線，右軸）" if twin else it.label
        ln = plot_sweep(ax1, *split_sweep(c.x.values / sx, c.y.values / sy + k * p["offset_c"],
                                          p.get("sweep", SWEEP_MODES[0])),
                        contrast_color(it.color) if (twin and single) else it.color, lab, **ckw)
        for l_ in ln:
            l_.lta_owner_label = it.label
        if len(x):
            od = k * p["offset_d"]
            plot_sweep(ax2, fx / sx, transform(fd, sd) + od, bx / sx, transform(bd, sd) + od,
                       it.color, it.label, lw=1.1)
            lines.append(f"run {it.run_id:>4}  {it.label:<14} 微分最大值 {np.nanmax(d):.5g}（SI）")
    ax1.set_ylabel(yl + ("（虛線）" if twin else ""))
    ax2.set_ylabel(dl)
    ax2.set_xlabel(xl)
    if twin:
        h1, l1 = ax2.get_legend_handles_labels()
        h2, l2 = ax1.get_legend_handles_labels()
        ax2.legend(h1 + h2, l1 + l2, fontsize=8, loc="upper left", bbox_to_anchor=(1.12, 1), borderaxespad=0)
        return Result(text="\n".join(lines), hint="實線 = 微分（左邊的 Y 軸）、虛線 = 原始曲線（右邊的 Y 軸）")
    keyed = add_sweep_key(ax1)
    if len(items) > 1:
        ax1.legend(fontsize=8, loc="upper left", bbox_to_anchor=(1.01, 1), borderaxespad=0)
    elif keyed:
        ax1.legend(fontsize=8, loc="best")
    return Result(text="\n".join(lines))
