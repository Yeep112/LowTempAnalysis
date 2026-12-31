"""上下掃比較（v2.81.0，改進清單第 34 項）：同一筆裡來回掃的，自動拆成去程、回程，
畫兩條的差，標出遲滯在哪裡、多寬（例如切換電流 vs 回復電流、磁滯、充電效應）。"""
from __future__ import annotations

import numpy as np

from ..core import junction as JN
from ..core.registry import P, Result, analysis
from ..analysis2d._common import fmt_current
from ._common import curves_of, axis_scale, empty_page, sweep_legs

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


FIND_N, FIND_S = 60, 3.0       # 找有回程的資料：最多看幾筆、最多花幾秒（在主執行緒，不能久）


def find_return_runs(app, limit=8):
    """清單裡（現在的量測方式、種類）有來回掃的 run，從選到的那一筆附近往外找；最多 limit 筆。"""
    import time
    from ..core.registry import Item
    rows = [int(r) for r in app.tree.get_children() if str(r).isdigit()]
    sel = [int(r) for r in app.tree.selection() if str(r).isdigit()]
    c0 = sel[0] if sel else (rows[-1] if rows else 0)
    t_end, out, unit = time.perf_counter() + FIND_S, [], None
    if sel:
        try:
            unit = Item(app._get_ds(sel[0]), "", "C0").curve().x.unit
        except (ValueError, KeyError, TypeError, AttributeError, IndexError, OSError):
            unit = None
    for rid in sorted(rows, key=lambda r: abs(r - c0))[:FIND_N]:
        if len(out) >= limit or time.perf_counter() > t_end:
            break
        try:
            c = Item(app._get_ds(rid), str(rid), "C0").curve()
            if legs_xy(c.x.values, c.y.values) is not None:
                out.append((unit is not None and c.x.unit != unit, rid))
        except (ValueError, KeyError, TypeError, AttributeError, IndexError, OSError):
            continue                                         # 這一筆讀不出曲線：看下一筆
    same = [r for other, r in out if not other]             # 先給橫軸一樣的（電流就找電流的）
    return sorted(same or [r for _o, r in out])


def select_return_runs(app):
    """「找有來回掃的資料」按鈕：選最近的一筆；其他的寫在狀態列。"""
    got = find_return_runs(app)
    if not got:
        app.status("這個清單附近的資料都只往一個方向掃；量測時來回各掃一次，才看得到遲滯", "warn")
        return None
    sel = [int(r) for r in app.tree.selection() if str(r).isdigit()]
    c0 = sel[0] if sel else got[0]
    pick = min(got, key=lambda r: abs(r - c0))
    app.select_run_ids([pick])
    app.status(f"選了 run {pick}（有來回掃）" + (f"；附近還有 run {'、'.join(str(r) for r in got if r != pick)}" if len(got) > 1 else ""), "ok")
    return pick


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


def _damping(it, c, area):
    """超導的 I–V（給電流、量電壓）→ core/junction.damping；其他的 → None。"""
    if c.x.unit != "A" or c.y.unit != "V":
        return None
    from ..core.ivkind import verdict
    v = verdict(it)
    if not v or v["sc"] != "yes":
        return None
    return JN.damping(c.x.values, c.y.values, sweep_legs(c.x.values), area)


def _size(q, it, lines, cards, rows, doubt):
    """阻尼、電容寫進文字、結果卡（第一筆的）、CSV。"""
    if not q:
        return
    lines += ["  " + t for t in JN.damping_words(q, fmt_current)]
    rows.append([it.run_id, it.T, q["ic"], q["ir"], q["ratio"], *("" if v != v else v for v in (q["beta"], q["RN"], q["C"], q["c_area"]))])
    if len(rows) > 1:
        return
    cards.append(("I_r ÷ I_c", f"{q['ratio']:.2f}"))
    if np.isfinite(q["beta"]):
        cards += [("β_c", JN.number(q["beta"])), ("電容 C", f"{JN.number(q['C'] * 1e15)} fF")]
        why = "這一筆每 μm² 大到平行板不可能：是發熱，不是電容" if q["c_area"] > JN.PLATE else JN.HEAT
        doubt.update({"β_c": why, "電容 C": why})


@analysis("1D", NAME, group="看圖", icon="⇄", order=38, params=[
    P("k", "門檻（雜訊的幾倍）", 5.0, tip="去程和回程差超過「雜訊 × 這個倍數」的地方才算遲滯"),
    JN.area_param(),
], help="同一筆裡來回掃的：去程、回程各一條，下面畫兩條的差；標出差很大的範圍（遲滯）和寬度。"
        "例如超導 IV 的切換電流和回復電流、閘極的遲滯、磁滯。超導的 IV 另外從回復電流算接面的阻尼 β_c 和電容。")
def sweep_compare(fig, items, p):
    curves = curves_of(items)
    sx, xl = axis_scale([c.x for c in curves])
    sy, yl = axis_scale([c.y for c in curves])
    yu = yl.rsplit("(", 1)[-1].rstrip(")") if yl.endswith(")") else ""
    ax = fig.add_subplot(211)
    axd = fig.add_subplot(212, sharex=ax)
    lines, cards, rows, back, doubt = [], [], [], [], {}
    area = JN.area_of(p)
    for it, c in zip(items, curves):
        q = _damping(it, c, area)
        h = hysteresis(c.x.values, c.y.values, float(p["k"]))
        if h is None:
            lines.append(f"run {it.run_id}：只有單向掃描（沒有回程），沒辦法比較")
            _size(q, it, lines, cards, back, doubt)
            continue
        (xf, yf), (xb, yb) = h["fwd"], h["back"]
        ax.plot(xf / sx, yf / sy, "-", color=it.color, lw=1.2, label=f"{it.label} 去程")
        ax.plot(xb / sx, yb / sy, "--", color=it.color, lw=1.2, label=f"{it.label} 回程")
        axd.plot(h["xs"] / sx, h["d"] / sy, color=it.color, lw=1)
        for a, b in h["regions"]:
            axd.axvspan(a / sx, b / sx, color=it.color, alpha=0.12, lw=0, gid="nohover")
            ax.axvspan(a / sx, b / sx, color=it.color, alpha=0.06, lw=0, gid="nohover")
        unit = xl.rsplit("(", 1)[-1].rstrip(")") if "(" in xl else ""
        reg = "、".join(f"{a / sx:.4g} ~ {b / sx:.4g} {unit}（寬 {(b - a) / sx:.3g} {unit}）" for a, b in h["regions"][:6]) or "沒有"
        dmax = f"{h['max_d'] / sy:.4g} {yu}".strip()
        lines.append(f"run {it.run_id}  {it.label}：遲滯的範圍 {reg}；最大差 {dmax} 在 {h['x_at_max'] / sx:.4g} {unit}")
        rows += [[it.run_id, a, b, b - a] for a, b in h["regions"]]
        if not cards:
            tot = sum(b - a for a, b in h["regions"])
            cards = [("遲滯寬度", f"{tot / sx:.4g} {unit}"), ("最大差", dmax),
                     ("在", f"{h['x_at_max'] / sx:.4g} {unit}")]
        _size(q, it, lines, cards, back, doubt)
    axd.axhline(0, color="0.6", lw=0.6)
    export = {"hysteresis": (["run_id", "x_start (SI)", "x_end (SI)", "width (SI)"], rows)} if ax.lines else {}
    if back:
        export["retrapping"] = (["run_id", "T (K)", "Ic switching (A)", "Ir retrapping (A)", "Ir/Ic", "beta_c", "R_N (Ohm)", "C (F)", "C per area (fF/um2)"], back)
    if not ax.lines:                                      # v2.131.0 寫原因；v2.136.0 不畫空的座標軸、給按鈕
        empty_page(fig, "選到的資料都只往一個方向掃，沒有回程可以比較",
                   "要選同一筆裡來回掃的資料（例如電流 0 → 最大 → 0，或 −最大 → 最大 → −最大）")
        return Result(text="\n".join(lines), cards=cards, doubt=doubt, export=export, actions=[("找有來回掃的資料", select_return_runs)])
    ax.set_ylabel(yl)
    axd.set_ylabel("去程 − 回程" + (f" ({yu})" if yu else f"（{curves[0].y.sym}）"))
    axd.set_xlabel(xl)
    if len(items) <= 6:
        ax.legend(fontsize=7)
    return Result(text="\n".join(lines), cards=cards, doubt=doubt, export=export,
        hint="上：實線去程、虛線回程；下：兩條的差，色塊 = 差超過門檻（遲滯）的範圍")
