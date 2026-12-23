"""上下掃比較（v2.81.0，改進清單第 34 項）：同一筆裡來回掃的，自動拆成去程、回程，
畫兩條的差，標出遲滯在哪裡、多寬（例如切換電流 vs 回復電流、磁滯、充電效應）。"""
from __future__ import annotations

import numpy as np

from ..core.registry import P, Result, analysis
from ._common import curves_of, axis_scale, sweep_legs

NAME = "上下掃比較（遲滯在哪裡、多寬）"


def legs_xy(x, y):
    """去程、回程各接成一條（照 x 排好、同一個 x 取平均）。回傳 ((xf, yf), (xb, yb))；沒有回程 → None。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    legs = sweep_legs(x)
    fwd = [(x[a:b], y[a:b]) for a, b, f in legs if f]
    back = [(x[a:b], y[a:b]) for a, b, f in legs if not f]
    if not back:
        return None

    def merge(parts):
        xx = np.concatenate([q[0] for q in parts])
        yy = np.concatenate([q[1] for q in parts])
        ok = np.isfinite(xx) & np.isfinite(yy)
        ux, inv = np.unique(xx[ok], return_inverse=True)
        return ux, np.bincount(inv, weights=yy[ok]) / np.bincount(inv)
    return merge(fwd), merge(back)


def hysteresis(x, y, k=5.0):
    """回傳 dict(xs, d, thr, regions=[(x0, x1)], max_d, x_at_max)；regions = |去 − 回| 超過 k × 雜訊的連續範圍。"""
    got = legs_xy(x, y)
    if got is None:
        return None
    (xf, yf), (xb, yb) = got
    lo, hi = max(xf.min(), xb.min()), min(xf.max(), xb.max())
    if hi <= lo:
        return None
    xs = np.linspace(lo, hi, max(200, min(len(xf), 4000)))
    d = np.interp(xs, xf, yf) - np.interp(xs, xb, yb)
    noise = 1.4826 * np.median(np.abs(np.diff(d) - np.median(np.diff(d)))) / np.sqrt(2) if d.size > 3 else 0.0
    thr = max(k * noise, 1e-3 * np.nanmax(np.abs(np.r_[yf, yb])))
    big = np.abs(d) > thr
    regions, start = [], None
    for i, b in enumerate(big):
        if b and start is None:
            start = i
        if (not b or i == len(big) - 1) and start is not None:
            end = i if b else i - 1
            if end > start:
                regions.append((float(xs[start]), float(xs[end])))
            start = None
    k_max = int(np.nanargmax(np.abs(d)))
    return dict(xs=xs, d=d, thr=thr, regions=regions, max_d=float(d[k_max]), x_at_max=float(xs[k_max]),
                fwd=(xf, yf), back=(xb, yb))


@analysis("1D", NAME, group="看資料", icon="⇄", order=38, params=[
    P("k", "門檻（雜訊的幾倍）", 5.0, tip="去程和回程差超過「雜訊 × 這個倍數」的地方才算遲滯"),
], help="同一筆裡來回掃的：去程、回程各一條，下面畫兩條的差；標出差很大的範圍（遲滯）和寬度。"
        "例如超導 IV 的切換電流和回復電流、閘極的遲滯、磁滯。")
def sweep_compare(fig, items, p):
    curves = curves_of(items)
    sx, xl = axis_scale([c.x for c in curves])
    sy, yl = axis_scale([c.y for c in curves])
    ax = fig.add_subplot(211)
    axd = fig.add_subplot(212, sharex=ax)
    lines, cards, rows = [], [], []
    for it, c in zip(items, curves):
        h = hysteresis(c.x.values, c.y.values, float(p["k"]))
        if h is None:
            lines.append(f"run {it.run_id}：只有單向掃描（沒有回程），沒辦法比較")
            continue
        (xf, yf), (xb, yb) = h["fwd"], h["back"]
        ax.plot(xf / sx, yf / sy, "-", color=it.color, lw=1.2, label=f"{it.label} 去程")
        ax.plot(xb / sx, yb / sy, "--", color=it.color, lw=1.2, label=f"{it.label} 回程")
        axd.plot(h["xs"] / sx, h["d"] / sy, color=it.color, lw=1)
        for a, b in h["regions"]:
            axd.axvspan(a / sx, b / sx, color=it.color, alpha=0.12, lw=0, gid="nohover")
            ax.axvspan(a / sx, b / sx, color=it.color, alpha=0.06, lw=0, gid="nohover")
        reg = "、".join(f"{a / sx:.4g} ~ {b / sx:.4g}（寬 {(b - a) / sx:.3g}）" for a, b in h["regions"][:6]) or "沒有"
        unit = xl.rsplit("(", 1)[-1].rstrip(")") if "(" in xl else ""
        lines.append(f"run {it.run_id}  {it.label}：遲滯的範圍 {reg} {unit}；最大差 {h['max_d'] / sy:.4g} 在 {h['x_at_max'] / sx:.4g} {unit}")
        rows += [[it.run_id, a, b, b - a] for a, b in h["regions"]]
        if not cards:
            tot = sum(b - a for a, b in h["regions"])
            cards = [("遲滯寬度", f"{tot / sx:.4g} {unit}"), ("最大差", f"{h['max_d'] / sy:.4g}"),
                     ("在", f"{h['x_at_max'] / sx:.4g} {unit}")]
    axd.axhline(0, color="0.6", lw=0.6)
    if not ax.lines:                                      # v2.131.0：以前畫兩張空白的圖，看不出為什麼
        ax.text(0.5, 0.5, "選到的都只有單向掃描（沒有回程），沒辦法比較", transform=ax.transAxes, ha="center", va="center",
                fontsize=11, color="0.4")
    ax.set_ylabel(yl)
    axd.set_ylabel("去程 − 回程")
    axd.set_xlabel(xl)
    if len(items) <= 6:
        ax.legend(fontsize=7)
    return Result(text="\n".join(lines), cards=cards, export={"hysteresis": (
        ["run_id", "x_start (SI)", "x_end (SI)", "width (SI)"], rows)},
        hint="上：實線去程、虛線回程；下：兩條的差，色塊 = 差超過門檻（遲滯）的範圍")
