"""曲線 + 微分：上下對照（X 軸連動縮放）或疊在同一張（左 Y 軸微分、右 Y 軸曲線；v2.70.0）。"""
import numpy as np

from ..core.registry import P, Result, analysis
from ._common import (PREFIXES, SWEEP_MODES, TWIN_MULTI, curves_of, axis_scale, split_sweep, plot_sweep, add_sweep_key,
                      contrast_color, twin_axes, align_zero, TWIN_PARAMS, robust_ylim, style_twin, erasable_curve,
                      erasable_on_line, want_smooth, smooth_window, smooth_ylim, plot_smooth_over, METHODS as _METHODS,
                      place_twin, side_param_1d, show_side)
from .derivative import DERIV_PARAMS, derivatives, derivative_legs, transform, d_unit, si_text
from ._common import D_ORDERS
from dataclasses import replace
from ._common import METHODS


NAME = "曲線 + 微分 上下對照"
NAME_OV = "曲線 + 微分 疊圖"            # v2.70.0：同一張，左 Y 軸微分、右 Y 軸曲線
PARAMS = [
    P("xpre", "X 軸單位前綴", "自動", PREFIXES),
    *DERIV_PARAMS,
    P("offset_c", "曲線平移（Y 單位/條）", 0.0),
    P("offset_d", "微分平移（Y 單位/條）", 0.0),
]


@analysis("1D", NAME, group="看圖", icon="⇅", order=30, params=PARAMS + [side_param_1d()],
          help="上：原始曲線；下：微分。縮放上面那張，下面會跟著動。")
def curve_and_derivative(fig, items, p):
    return _cd(fig, items, p, twin=False)


@analysis("1D", NAME_OV, group="看圖", icon="⇅", order=31, params=PARAMS + TWIN_PARAMS, store=NAME,
          help="微分（實線，左邊的 Y 軸）和原始曲線（虛線，右邊的 Y 軸）疊在同一張，轉變的位置直接對得到。和「上下對照」共用參數。")
def curve_and_derivative_ov(fig, items, p):
    return _cd(fig, items, p, twin=True)


NAME_OV2 = "曲線 + 二次微分 疊圖"                  # v2.74.0：二次微分也有「微分在上、曲線在下」（自己的設定）
PARAMS2 = [replace(q, default=D_ORDERS[1]) if q.key == "d_order" else q for q in PARAMS]


@analysis("1D", NAME_OV2, group="看圖", icon="⇅", order=31.5, params=PARAMS2 + TWIN_PARAMS,
          help="二次微分（d²V/dI²，左邊的 Y 軸）在上面、原始曲線（右邊的 Y 軸）在下面：台階、轉折變成尖峰，位置直接對得到。")
def curve_and_derivative_ov2(fig, items, p):
    return _cd(fig, items, p, twin=True)


def sweep_legs_of(c):
    """這條曲線來回掃了幾段（決定平滑的點數用）。"""
    from ._common import sweep_legs
    try:
        return sweep_legs(c.x.values)
    except Exception:
        return [0]


def _cd(fig, items, p, twin):
    curves = curves_of(items)
    sx, xl = axis_scale([c.x for c in curves], p["xpre"])
    sy, yl = axis_scale([c.y for c in curves])
    ders, dl, sd = derivatives(curves, p)
    legs = derivative_legs(curves, p)
    per_run = twin and p.get("tw_multi", TWIN_MULTI[0]) == TWIN_MULTI[0] and len(items) > 1
    if twin:                                          # 疊在同一張：ax2（微分）在左軸、ax1（曲線）是右軸
        pairs, used = twin_axes(fig, len(items), per_run)
    else:
        ax1, ax2 = fig.subplots(2, 1, sharex=True)
        pairs, used = [(ax2, ax1)] * len(items), [(ax2, ax1)]
    lines = []
    hidden_raw = False
    single = len(items) == 1 or per_run
    smooth = twin and want_smooth(p, ders)               # v2.73.0：使用者選了才平滑（預設原始的微分整條都畫）
    sm_legs, w_sm = None, 0
    if smooth:
        w_sm = smooth_window(np.median([len(c.x.values) for c in curves]) / max(1, len(sweep_legs_of(curves[0]))))
        sm_legs = derivative_legs(curves, dict(p, method=_METHODS[1], window=w_sm, order=min(int(p.get("order", 3)), 3)))
    for k, (it, c, (x, d), (fx, fd, bx, bd)) in enumerate(zip(items, curves, ders, legs)):
        ki = k
        if pairs[k] is None:
            continue
        ax2, ax1 = pairs[k]
        if per_run:
            k = 0                                     # 每筆自己一張：不用平移
        ckw = dict(lw=1.8, zorder=5) if twin else dict(lw=1.2)        # 疊圖：曲線實線、粗一點、畫在微分上面
        lab = f"{it.label}（曲線，右軸）" if twin else it.label
        ln = plot_sweep(ax1, *split_sweep(c.x.values / sx, c.y.values / sy + k * p["offset_c"],
                                          p.get("sweep", SWEEP_MODES[0])),
                        contrast_color(it.color) if (twin and single) else it.color, lab, rid=it.run_id, **ckw)
        for l_ in ln:
            l_.lta_owner_label = it.label
        erasable_curve(ax1, it, c, sx, sy, k * p["offset_c"], p.get("sweep", SWEEP_MODES[0]))
        if len(x):
            od = k * p["offset_d"]
            raw_ln = plot_sweep(ax2, fx / sx, transform(fd, sd) + od, bx / sx, transform(bd, sd) + od,
                                it.color, f"{it.label}（微分，左軸）" if twin else it.label,
                                **(dict(lw=0.9, alpha=0.75) if twin else dict(lw=1.1)))
            if smooth:                                   # 使用者選了平滑：原始的細線還在，再加一條平滑的粗線
                sfx, sfd, sbx, sbd = sm_legs[ki]
                plot_smooth_over(ax2, raw_ln, sfx / sx, transform(sfd, sd) + od, sbx / sx, transform(sbd, sd) + od,
                                 it.color, f"{it.label}", w_sm, it.label)
                fx, fd, bx, bd = sfx, sfd, sbx, sbd             # 橡皮擦的點放在平滑的線上（看得到的那條）
            erasable_on_line(ax2, it, c, c.x.values, fx / sx, transform(fd, sd) + od, bx / sx, transform(bd, sd) + od,
                             sx=sx, sweep=p.get("sweep", SWEEP_MODES[0]))
            lines.append(f"run {it.run_id:>4}  {it.label:<14} 微分最大值 {si_text(np.nanmax(d), d_unit(curves, p))}")
    if twin:
        for ax2, ax1 in used:
            ax1.set_ylabel(yl + "（粗線）")
            ax2.set_ylabel(dl)
            ax1.set_zorder(ax2.get_zorder() + 1)          # 曲線那一層在上面、背景透明
            ax1.patch.set_visible(False)
            st_ = smooth_ylim(ax2, p)                     # 平滑的那條完整看得到
            hidden_raw = hidden_raw or bool(st_)
            if st_ is None and p.get("tw_clip", False):
                robust_ylim(ax2)
            place_twin(ax2, ax1, p)                        # v2.73.0：預設曲線放下面、微分放上面
            l2, l1 = ax2.get_lines(), ax1.get_lines()
            if l2 and l1 and (per_run or single):
                style_twin(ax2, ax1, l2[0].get_color(), l1[0].get_color())
            if per_run:
                ax2.set_title(ax2.get_lines()[0].get_label() if ax2.get_lines() else "", fontsize=9)
        used[-1][0].set_xlabel(xl)
        if not per_run:
            ax2, ax1 = used[0]
            h1, l1 = ax2.get_legend_handles_labels()
            h2, l2 = ax1.get_legend_handles_labels()
            ax2.legend(h1 + h2, l1 + l2, fontsize=8, loc="upper left", bbox_to_anchor=(1.12, 1), borderaxespad=0)
        noisy = [it.run_id for it, (x_, d_) in zip(items, ders) if len(d_) > 20
                 and np.nanstd(np.diff(d_)) > 1.5 * abs(np.nanmedian(d_))]
        if noisy and p.get("method") != METHODS[1] and not smooth:
            lines.append(f"run {noisy[0]} 的微分雜訊比數值還大：想看趨勢可以在參數「微分要不要平滑」選「原始的 + 平滑的」"
                         "（原始的還在），或「微分方法」選 Savitzky-Golay、用 lock-in 量的 dV/dI")
        if smooth:
            lines.append(f"粗線 = Savitzky-Golay 平滑 {w_sm} 點的微分（一格就跳上去的照樣一格寬，和雜訊差不多高的窄峰會變矮）"
                         + ("；原始的微分沒畫（「只畫平滑的」）" if hidden_raw else "；細線 = 原始的微分"))
        hint = ("細線 = 微分（左邊的 Y 軸，原始的、整條都畫）、粗線 = 原始曲線（右邊的 Y 軸，畫在上面）；軸的字和線同色"
                if not smooth else f"微分：細線 = 原始的、粗線 = 平滑 {w_sm} 點；右邊的 Y 軸 = 原始曲線")
        if noisy and not smooth and p.get("method") != METHODS[1]:
            hint += "；雜訊大想看趨勢：參數「微分要不要平滑」"
        return Result(text="\n".join(lines), hint=hint)
    ax2, ax1 = used[0]
    ax1.set_ylabel(yl)
    ax2.set_ylabel(dl)
    ax2.set_xlabel(xl)
    keyed = add_sweep_key(ax1)
    if len(items) > 1:
        ax1.legend(fontsize=8, loc="upper left", bbox_to_anchor=(1.01, 1), borderaxespad=0)
    elif keyed:
        ax1.legend(fontsize=8, loc="best")
    side_text, acts = show_side([ax1, ax2], items, curves, p)
    return Result(text="\n".join(([side_text] if side_text else []) + lines), actions=acts)
