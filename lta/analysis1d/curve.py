"""曲線：原始量測資料（I→V 畫 V vs I；V→I 畫 I vs V），保留掃描順序可看遲滯。"""
import numpy as np

from ..core.common import word_ink
from ..core.registry import P, Result, analysis, item_value
from ..core.measurement import deriv_symbol, derivative_unit, plain, si_text, unit_in
from ._common import (LAYOUTS, STYLES, PREFIXES, SWEEP_MODES, SWEEP_TIP, curves_of, axis_scale, make_axes,
                      style_kw, finish, split_sweep, plot_sweep, sweep_difference, erasable_curve, side_param_1d, show_side)


def _offset_defaults(items, p):
    """逐筆設定表顯示的平移：第 k 條 = k × 疊圖平移；在表裡改某一筆就只動那一條。"""
    return {it.run_id: {"item_offset": round(k * float(p.get("offset", 0) or 0), 6)} for k, it in enumerate(items)}


ITEM_OFFSET = P("item_offset", "平移（這一筆）", 0.0, per_item=True,
                tip="手動調整某一條的上下位置；沒改的照「疊圖平移」排")


@analysis("1D", "曲線（IV / VI）", group="看圖", icon="∿", order=10, item_defaults=_offset_defaults, params=[
    P("xpre", "X 軸單位前綴", "自動", PREFIXES),
    P("ypre", "Y 軸單位前綴", "自動", PREFIXES),
    P("layout", "排列", LAYOUTS[0], LAYOUTS),
    P("offset", "疊圖平移（Y 軸單位/條）", 0.0),
    P("style", "線型", STYLES[0], STYLES),
    P("sweep", "去程 / 回程", SWEEP_MODES[0], SWEEP_MODES, tip=SWEEP_TIP),
    P("hyst", "下面加畫「去程 − 回程」（遲滯）", False, aux=True, shared=True,
      tip="來回掃描時，把去程和回程內插到同樣的掃描值相減：switching 與 retrapping 的差距、遲滯範圍一眼看出來"),
    side_param_1d(),
    ITEM_OFFSET,
], help="原始資料：X = 施加的量、Y = 量到的值。可以另外畫去程 − 回程看遲滯。")
def curve(fig, items, p):
    curves = curves_of(items)
    sx, xl = axis_scale([c.x for c in curves], p["xpre"])
    sy, yl = axis_scale([c.y for c in curves], p["ypre"])
    overlay = p["layout"] == LAYOUTS[0]
    ax_h = None
    if p.get("hyst") and (overlay or len(items) == 1):
        gs = fig.add_gridspec(2, 1, height_ratios=[2.2, 1])
        ax0 = fig.add_subplot(gs[0])
        ax_h = fig.add_subplot(gs[1], sharex=ax0)
        axes, used = [ax0] * len(items), [ax0]
    else:
        axes, used = make_axes(fig, len(items), p["layout"])
    rows, lines, drawn = [], [], 0
    for k, (it, c, ax) in enumerate(zip(items, curves, axes)):
        if ax is None:
            continue
        off = item_value(p, "item_offset", it, k * p["offset"]) if overlay else 0.0
        fx, fy, bx, by = split_sweep(c.x.values / sx, c.y.values / sy + off, p.get("sweep", SWEEP_MODES[0]))
        drawn += len(plot_sweep(ax, fx, fy, bx, by, it.color, it.label, lw=1.3, rid=it.run_id, **style_kw(p["style"])))
        erasable_curve(ax, it, c, sx, sy, off, p.get("sweep", SWEEP_MODES[0]))
        if not overlay:
            ax.set_title(it.label, fontsize=9)
        rows += [[it.run_id, it.T, a, b] for a, b in zip(c.x.values, c.y.values)]
        okf = np.isfinite(c.x.values) & np.isfinite(c.y.values)       # 移除的跳點是 NaN
        slope = np.polyfit(c.x.values[okf], c.y.values[okf], 1)[0] if okf.sum() > 1 else np.nan
        xf = c.x.values[np.isfinite(c.x.values)]
        if not len(xf):                                  # v2.149.0：正在量、還沒有點的 run（以前這裡丟出 numpy 的英文錯誤，整張圖畫不出來）
            lines.append(f"run {it.run_id:>4}  {it.label:<14} {c.mode_short}  還沒有資料點（可能還在量測中）")
            continue
        lines.append(f"run {it.run_id:>4}  {it.label:<14} {c.mode_short}  {len(c.x.values):>6} 點  "
                     f"{plain(c.x.sym)}: {xf.min() / sx:+.4g} ~ {xf.max() / sx:+.4g} {unit_in(xl)}   "
                     f"直線斜率 {plain(deriv_symbol(c.y.sym, c.x.sym))} = {si_text(slope, derivative_unit(c.y.unit, c.x.unit))}")
    if lines and all("還沒有資料點" in ln for ln in lines):
        raise ValueError("選的 run 都還沒有資料點（可能還在量測中）：等量出幾個點再按 F5 重新整理")
    if not drawn:
        raise ValueError("選的資料沒有回程（只往一個方向掃）：「去程 / 回程」改選「兩者」或「只看去程」"
                         if p.get("sweep") == SWEEP_MODES[2] else "沒有可以畫的資料點")
    finish(used, xl, yl, overlay, len(items))
    cards = []
    if p.get("hyst"):
        hl = _hysteresis(ax_h, items, curves, sx, sy, xl, yl)
        lines += [""] + hl
        for ln in hl[1:2]:
            if "最大差" in ln:
                cards.append(("最大遲滯", ln.split("最大差")[1].split("　")[0].strip()))
        if ax_h is not None:
            used[0].set_xlabel("")
            used[0].tick_params(labelbottom=False)
    c0 = curves[0]
    side_text, acts = show_side(used, items, curves, p)
    if side_text:
        lines = [side_text] + lines                      # 放最前面：筆數多時寫在最後看不到
    if len(items) <= 4 and c0.x.unit == "A":              # v2.164.0：正、負電流兩半都有 → 一鍵疊在一起比
        lo, hi = (max((float(np.nanmax(s * c.x.values)) for c in curves if len(c.x.values)), default=0.0) for s in (-1, 1))
        if min(lo, hi) > 0.2 * max(lo, hi):
            from .mirror import NAME as MIRROR
            acts = list(acts) + [("正負對折比較", lambda app: app.features.select(MIRROR))]
    return Result(text="\n".join(lines), cards=cards, actions=acts, export={"data": (
        ["run_id", "T_K", f"{c0.x.name} ({c0.x.unit})", f"{c0.y.name} ({c0.y.unit})"], rows)})


def _hysteresis(ax, items, curves, sx, sy, xl, yl):
    """下面那張：去程 − 回程。文字結果列出最大差距和遲滯範圍（差距 > 10% 最大值的掃描範圍）。"""
    out = ["去程 − 回程（遲滯）："]
    if ax is None:
        return out + ["  「排列」改成疊圖（或只選一筆）才會畫在下面"]
    any_drawn, ux, uy = False, unit_in(xl), unit_in(yl)
    for it, c in zip(items, curves):
        xg, d = sweep_difference(c.x.values, c.y.values)
        if not len(xg):
            out.append(f"  run {it.run_id:>4}：只往一個方向掃，沒有回程")
            continue
        any_drawn = True
        ax.plot(xg / sx, d / sy, color=it.color, lw=1.2, label=it.label)
        k = int(np.nanargmax(np.abs(d)))
        big = np.abs(d) > 0.1 * np.nanmax(np.abs(d))
        rng = (f"{xg[big].min() / sx:+.4g} ~ {xg[big].max() / sx:+.4g} {ux}").rstrip() if big.any() else "—"
        out.append(f"  run {it.run_id:>4}  最大差 {d[k] / sy:+.4g} {uy} @ {xg[k] / sx:+.4g} {ux}　遲滯範圍 {rng}")
    ax.axhline(0, color="0.6", lw=0.8, gid="nohover")
    name, _, u = yl.partition(" (")
    ax.set_ylabel(f"Δ{name}（去 − 回）" + (f" ({u}" if u else ""), fontsize=8)
    ax.set_xlabel(xl)
    if not any_drawn:
        ax.set_yticks([])                                 # 沒有東西：不畫 0–1 的刻度（v2.136.0）
        ax.text(0.5, 0.5, "沒有回程可以相減", ha="center", va="center", transform=ax.transAxes, color=word_ink("0.5", ax))
    return out
