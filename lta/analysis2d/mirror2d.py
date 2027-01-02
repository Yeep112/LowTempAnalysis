"""正負對折 2D（v2.164.0，使用者 2026-12-26 的量法：同一段磁場，一張掃 0 → +I、一張掃 0 → −I）。

I < 0 那一張繞 I = 0 翻過來，和 I > 0 那一張在同一個 B、同一個 |I| 比：
  · 差的色圖 |V⁺| − |V⁻|：紅 = 正電流那邊先有電壓，藍 = 負電流那邊先有，白 = 一樣（= V 對 I 的偶部分的兩倍）
  · Ic⁺(B)、|Ic⁻|(B) 疊在一起；虛線 = 把 |Ic⁻| 的磁場也繞 B₀ 反過來：時間反轉只要求 Ic⁺(B) = |Ic⁻|(−B)，疊得起來 = 差別是磁場造成的
  · η(B) =（Ic⁺ − |Ic⁻|）÷（Ic⁺ + |Ic⁻|）
也可以是一筆正負都掃的；第二張還在量也能先看（只比兩張都有的磁場）。
"""
from __future__ import annotations

import numpy as np

from ..core import measurement as M
from ..core import evenout as EO
from ..core import hues as HU
from ..core import fridgelog as FL
from ..core import gapless as GL
from ..core import izero as IZ
from ..core import limits as LM
from ..core import oneway as OW
from ..core.registry import P, Result, analysis, sharp
from ._common import (see_both, CMAPS, IC_SECTION, IC_EDGE_M, IC_METHODS, IC_TRACE_M, RANGES, add_map, color_limits, current_unit, fmt_current, halves, ic_find_params, is_slope, load_view, near_T, pre_order,
                      switching_current)
from . import _izero as I0
from . import _reading as RE
from .dynes_fulton import _ic_shared

NAME = "正負對折 2D（Ic⁺、|Ic⁻| 對磁場）"
LEFT = ["差：|V⁺| − |V⁻|（紅 = 正電流先有電壓、藍 = 負電流先有）", "接成一張（上半 I > 0、下半 I < 0）"]


def combine(hp, hn, like):
    """兩半 → 一張 −I ~ +I 的 Map2D（只留兩邊都有的磁場）；拿它去用和「Ic vs B」同一套的找 Ic。回傳 (Map2D, B, g, V⁺, V⁻) 或 None。"""
    op, on = np.argsort(hp["B"], kind="stable"), np.argsort(hn["B"], kind="stable")
    Bp, Bn = hp["B"][op], hn["B"][on]
    step = min(np.median(np.abs(np.diff(np.unique(b)))) if len(np.unique(b)) > 1 else np.inf for b in (Bp, Bn))
    pick = []
    for i, b in enumerate(Bp):
        j = int(np.argmin(np.abs(Bn - b)))
        if abs(Bn[j] - b) <= 0.6 * step:
            pick.append((i, j))
    if len(pick) < 3:
        return None
    P_, N_ = [hp["rows"][op[i]] for i, _j in pick], [hn["rows"][on[j]] for _i, j in pick]
    lo = max(np.median([r[0][0] for r in P_]), np.median([r[0][0] for r in N_]))
    hi = min(np.median([r[0][-1] for r in P_]), np.median([r[0][-1] for r in N_]))
    if hi <= lo:
        return None
    n = int(max(np.median([len(r[0]) for r in P_]), np.median([len(r[0]) for r in N_])))
    g = np.linspace(lo, hi, max(n, 8))
    Vp, Vn = (np.array([np.interp(g, x, y, left=y[0], right=np.nan) for x, y in rs]) for rs in (P_, N_))
    B = np.array([Bp[i] for i, _j in pick])
    k = 1 if lo <= 1e-3 * hi else 0                          # 0 只留一次
    F = np.concatenate([-g[::-1], g[k:]])
    Z = np.concatenate([Vn[:, ::-1], Vp[:, k:]], axis=1)
    ax = lambda a, v: M.Axis(a.name, a.unit, v)      # noqa: E731
    m = M.Map2D(ax(like.slow, np.tile(B[:, None], (1, len(F)))), ax(like.fast, np.tile(F, (len(B), 1))), ax(like.z, Z), like.mode)
    return m, B, g, Vp, Vn


def flip_match(B, a, b, scale=False):
    """把 b 的磁場繞 B₀ 反過來，哪個 B₀ 和 a 最合（v2.207.0 起和「描出隨磁場變的 Ic」同一套 best_flip：以前自己找一次，有幾個磁場沒有超導、或電流零點偏掉時會差 0.2～1.4 mT）。
    回傳 dict(B0, curve, rms, plain) 或 None。plain = 不反過來時的差。"""
    from .ic_trace import best_flip
    fl = best_flip(B, a, B, b, scale=scale)
    if fl is None:
        return None
    rms = lambda d: float(np.sqrt(np.nanmean(d ** 2))) if np.isfinite(d).any() else np.nan      # noqa: E731
    return dict(B0=fl["B0"], err=fl["err"], curve=fl["curve"], rms=rms(a - fl["curve"]), plain=rms(a - b))


def _levels(text):
    out = []
    for t in str(text or "").replace("，", ",").replace("、", ",").split(","):
        try:
            v = float(t)
        except ValueError:
            continue
        if v > 0:
            out.append(v)
    return out[:4]


def choose(items):
    """選的幾張 → (I > 0 那張, I < 0 那張, {1: 一半, −1: 一半})：一張正負都有就用它；不然溫度一樣、編號最近的一對。
    一路從 −I 掃到 +I 的（一邊切換、一邊退回）：另外有反過來掃的那一張就各取切換的那一半（v2.207.0）。"""
    got = [(it, halves(it.map2d())) for it in items]
    both = [(it, h) for it, h in got if len(h) == 2]
    if both:
        it0, h0 = both[0]
        other = next((w for w in both[1:] if h0[1]["out"] != h0[-1]["out"] and w[1][1]["out"] != h0[1]["out"] and w[1][-1]["out"] != h0[-1]["out"] and near_T(w[0].T, it0.T)), None)
        if other is None:
            return it0, it0, h0
        a, b = ((it0, h0), other) if h0[1]["out"] else (other, (it0, h0))
        return a[0], b[0], {1: a[1][1], -1: b[1][-1]}
    pos, neg = [(it, h) for it, h in got if 1 in h], [(it, h) for it, h in got if -1 in h]
    if not pos or not neg:
        only = "正" if pos else "負"
        raise ValueError(f"選到的只有{only}電流的：再選一張{'負' if only == '正' else '正'}電流的 2D（按住 Ctrl 點），或選正負都有掃的那一筆")
    (ip, a), (in_, b) = min(((x, y) for x in pos for y in neg),
                            key=lambda q: (q[0][0].T != q[1][0].T, q[0][1][1]["out"] != q[1][1][-1]["out"], abs(q[0][0].run_id - q[1][0].run_id)))
    return ip, in_, {1: a[1], -1: b[-1]}


def _warm(items, p, progress):
    """背景先看正、負兩張中間有沒有重新降溫（冷凍機 log；使用者 2026-12-28 同意兩次，v2.187.0）、電流零點偏多少（v2.206.0）：畫圖時直接拿，畫面不會停住。"""
    try:
        ip, in_, _h = choose(items)
    except ValueError:                                                      # 只有一邊的：畫圖時會說
        return
    if len(items) > 1:
        FL.between([ip, in_])
    if p.get("ic_method") == IC_TRACE_M:
        from .ic_trace import own_lines
        I0.of_maps(ip, in_, own_lines([ip, in_], p, load_view(ip).f_scale or 1.0))


def _trace_params():
    from .ic_trace import trace_params
    return trace_params(lambda p: p.get("ic_method") == IC_TRACE_M, needs="切換電流選「描出隨磁場變的那條」")


def _traced_pair(ip, in_, p, B):
    """描線：正、負兩張各自描（手動移過、刪掉的點也算），取兩邊都有的磁場 → ((Ic⁺, |Ic⁻|), "")；描不到 → (None, 為什麼)。"""
    from .switch_compare import traced
    out = []
    for it, k in ((ip, 0), (in_, 1)):
        got, why = traced(it, I0.without(p))
        if got is None or not np.isfinite(got[k]).any():
            return None, why or "有一邊描不到隨磁場變的線 → 這次改用「電壓門檻」，參數沒有改"
        S = np.asarray(sharp(it).map2d().slow.values, float)
        S = np.nanmedian(S, axis=1) if S.ndim == 2 else S
        out.append(np.array([got[k][int(np.nanargmin(np.abs(S - b)))] for b in B], float))
    return tuple(out), ""


@analysis("2D", NAME, group="比較（正負、溫度）", icon="⇋", order=121, multi=True, needs_sc="Ic", modes=("current_bias",), conditions=("field",), compute=_warm, params=[
    P("left", "左邊畫", LEFT[0], LEFT, tip="差：最容易看出哪個磁場、哪個電流兩邊不一樣；接成一張：和一次掃 −I ~ +I 的圖一樣"),
    *ic_find_params(IC_TRACE_M, edge="trace", tip_bg="兩半用同一個門檻。"),      # v2.204.0：預設描線，和「切換電流 Ic vs B」一樣
    *_trace_params(),
    I0.param(IC_SECTION),
    P("steps_mV", "後面的台階也比：電壓（mV，逗號分開；空白 = 不比）", "",
      tip="有好幾個電壓台階時，第一個 Ic 只看得到第一個台階。填台階中間的電壓，例如 1, 1.8：每個電壓各畫一對「電壓第一次到這裡的電流」"),
    P("flipB", "虛線：把 |Ic⁻| 的磁場也反過來", True, tip="時間反轉只要求 Ic⁺(B) = |Ic⁻|(−B)。中心 B₀（殘留磁場）由軟體找最合的"),
    P("cmap2", "接成一張時的色盤", "magma", CMAPS, active=lambda p: p.get("left") == LEFT[1], needs="左邊畫選「接成一張」",
      tip="差的色圖固定用紅–白–藍（白 = 兩邊一樣），不受這裡影響"),
], help="選兩張 2D：一張掃 0 → +I、一張掃 0 → −I（同一段磁場）。畫兩邊的差、Ic⁺(B) 和 |Ic⁻|(B)、η(B)，"
        "並檢查把磁場反過來兩條疊不疊得起來。一筆正負都掃的也可以。")
def mirror2d(fig, items, p):
    lines, actions = [], []
    ip, in_, h = choose(items)
    left_out = [it.run_id for it in items if it is not ip and it is not in_]
    comb = combine(h[1], h[-1], ip.map2d())
    if comb is None:
        raise ValueError("兩張沒有一樣的磁場（或電流範圍沒有重疊），沒辦法比：磁場的範圍和點數要一樣")
    m, B, g, Vp, Vn = comb
    v = load_view(ip)
    if p.get("ic_method") == IC_TRACE_M:                                    # 一邊在這段磁場完全不變也拿來比（v2.208.0）
        from .ic_trace import own_lines
        p = own_lines([ip, in_], p, v.f_scale or 1.0)
    odd = not is_slope(m) and (pre_order(m) or 0) % 2 == 0
    bs = B / v.s_scale
    tag = {1: "", -1: ""} if ip is in_ else {1: f" ({ip.run_id})", -1: f" ({in_.run_id})"}      # 圖例寫是哪一筆（v2.174.0）
    who = f"run {ip.run_id}" if ip is in_ else f"run {ip.run_id}（I > 0）、{in_.run_id}（I < 0）"
    lines.append(f"{who}：{len(B)} 個磁場兩邊都有" + (f"（一張 {len(h[1]['B'])}、一張 {len(h[-1]['B'])} 個）" if len(h[1]["B"]) != len(h[-1]["B"]) else ""))
    if ip is not in_ and not near_T(ip.T, in_.T, 0.02):
        lines.append(f"⚠ 兩張的溫度不一樣（{ip.T:g} K、{in_.T:g} K）")
    from .ic_trace import PART, part_only
    halfway = part_only(dict(B=h[1]["B"], run=ip.run_id), dict(B=h[-1]["B"], run=in_.run_id), v.s_scale, v.s_label.partition("(")[2].rstrip(")"), "差最多") if ip is not in_ else ""      # 一張還在量（v2.206.0）
    if left_out:
        lines.append("沒有用到：run " + "、".join(str(r) for r in left_out) + "（一次比一對）")
    note = []
    pp = dict(p, ic_method=IC_METHODS[0]) if p.get("ic_method") == IC_EDGE_M else p
    find = m
    if sharp(ip) is not ip or sharp(in_) is not in_:                # 開了平滑：找 Ic 用沒平滑的（v2.175.0）
        a_, b_ = halves(sharp(ip).map2d()), halves(sharp(in_).map2d())
        again = combine(a_[1], b_[-1], sharp(ip).map2d()) if 1 in a_ and -1 in b_ else None
        find = again[0] if again is not None and again[0].z.values.shape == m.z.values.shape else m
    got = None
    if p.get("ic_method") == IC_TRACE_M:
        got, why = _traced_pair(ip, in_, p, B)
        if got is None:
            note.append("⚠ " + why)
            pp = dict(p, ic_method=IC_METHODS[0])
    Icp, Icn = got or _ic_shared(ip, find, pp, note)
    if p.get("ic_method") != IC_TRACE_M:
        from .switch_compare import strays
        note += [t for t in [strays(find, (Icp, Icn))] if t]
    else:
        from ._small import note as two_kinds
        from .ic_trace import dead_of, places_of
        note += two_kinds(find, p, ip.run_id if ip is in_ else None)
        note += places_of([ip] if ip is in_ else [ip, in_], p) + dead_of([ip] if ip is in_ else [ip, in_], p, v.s_scale or 1.0, v.s_label.partition("(")[2].rstrip(")"))      # 沒有超導的磁場（v2.207.0）
    lines += note
    step = float(np.median(np.diff(g)))
    cs, cu = current_unit(np.concatenate([Icp, Icn]))
    off, off_n = (I0.value(p, cs, it.run_id) for it in (ip, in_))
    zero = I0.of_maps(ip, in_, p) if p.get("ic_method") == IC_TRACE_M else None
    if off or off_n:                                                        # 扣掉電流零點（v2.206.0）：以下都是樣品真的電流，左邊的圖也是
        Icp, Icn, Vp, Vn = Icp + off, Icn - off_n, IZ.move(g, Vp, off), IZ.move(g, Vn, -off_n)
        m = M.Map2D(m.slow, M.Axis(m.fast.name, m.fast.unit, np.where(m.fast.values >= 0, m.fast.values + off, m.fast.values + off_n)), m.z, m.mode)
    bare = [EO.plain(q) for q in (ip.map2d(), in_.map2d())]                   # 每個磁場的電流點不一樣多的（v2.218.0）：左邊的圖畫沒有加雜訊的那一份
    if EO.of(ip) or EO.of(in_):
        q = [halves(b) for b in bare]
        q = combine(q[0][1], q[1][-1], bare[0]) if 1 in q[0] and -1 in q[1] else None
        if q is not None and q[0].z.values.shape == m.z.values.shape:
            Vp, Vn = (IZ.move(g, q[3], off), IZ.move(g, q[4], -off_n)) if off or off_n else q[3:]
            m = M.Map2D(m.slow, m.fast, q[0].z, m.mode)

    gs = fig.add_gridspec(2, 2, width_ratios=[1.35, 1], height_ratios=[1.4, 1])
    ax, ax2 = fig.add_subplot(gs[:, 0]), fig.add_subplot(gs[0, 1])
    ax3 = fig.add_subplot(gs[1, 1], sharex=ax2)
    zname = v.z_label.partition(" (")[0]
    if p.get("left", LEFT[0]) == LEFT[0]:
        D = (Vp + Vn if odd else Vp - Vn) / v.z_scale
        fin = np.abs(D[np.isfinite(D)])
        top = float(np.percentile(fin, 98)) if fin.size else 1.0
        unit = v.z_label.partition(" (")[2].rstrip(")")
        add_map(fig, ax, np.tile(bs[:, None], (1, len(g))), np.tile(g / v.f_scale, (len(B), 1)), D, "RdBu_r", (-(top or 1.0), top or 1.0),
                f"|{zname}⁺| − |{zname}⁻|" + (f" ({unit})" if unit else ""))
        fname, _, fu = v.f_label.partition(" (")
        ax.set_ylabel(f"|{fname}| ({fu}" if fu else f"|{fname}|")
        ax.plot(bs, Icp / v.f_scale, ".", ms=3, color="k", label="Ic⁺" + tag[1])
        ax.plot(bs, Icn / v.f_scale, ".", ms=3, color="#2ca02c", label="|Ic⁻|" + tag[-1])
    else:
        Z = m.z.values / v.z_scale
        add_map(fig, ax, m.slow.values / v.s_scale, m.fast.values / v.f_scale, Z, p.get("cmap2", "magma"), color_limits(Z, RANGES[0]), v.z_label)
        ax.set_ylabel(v.f_label)
        ax.plot(bs, Icp / v.f_scale, ".", ms=3, color="cyan", label="Ic⁺" + tag[1])
        ax.plot(bs, -Icn / v.f_scale, ".", ms=3, color="lime", label="−|Ic⁻|" + tag[-1])
    ax.set_xlabel(v.s_label)
    ax.legend(fontsize=7, loc="lower right")

    far = {s_: LM.past(it_, p, s_, bs * v.s_scale + v.origin) for it_, s_ in ((ip, 1), (in_, -1))}
    lp, = ax2.plot(*GL.join(bs, Icp / cs, stop=far[1]), "o-", ms=3, lw=1.2, color=HU.PLUS, label="Ic⁺" + tag[1])      # 少幾個磁場：線接到下一點（v2.216.0）
    see_both(lp, ax2.plot(*GL.join(bs, Icn / cs, stop=far[-1]), "s-", ms=3, lw=1.2, color=HU.MINUS, label="|Ic⁻|" + tag[-1])[0])
    for it_, s_ in ((ip, 1), (in_, -1)):                                    # 電流沒掃到 Ic 的磁場（v2.206.0）
        LM.arrows(ax2, it_, p, v.s_scale, cs, {s_: HU.SIGN[1 if s_ > 0 else -1]}, origin=v.origin, label=s_ > 0)
    extra = {}
    for q in _levels(p.get("steps_mV")):
        a, b = (np.array([switching_current(g, sg * V[k] if odd else V[k], q * 1e-3) for k in range(len(B))], float) for sg, V in ((1, Vp), (-1, Vn)))
        extra[q] = (a, b)
        ax2.plot(bs, a / cs, "-", lw=1, color=HU.PLUS, alpha=0.55, label=f"到 {q:g} mV")
        ax2.plot(bs, b / cs, "-", lw=1, color=HU.MINUS, alpha=0.55, label="_nolegend_")
        if np.isfinite(a - b).any():
            lines.append(f"電壓到 {q:g} mV：正、負平均 {fmt_current(np.nanmean(a))}、{fmt_current(np.nanmean(b))}，平均差 {RE.signed(np.nanmean(RE.minus(a, b)) / cs)} {cu}")
    d, s = RE.minus(Icp, Icn), Icp + Icn
    with np.errstate(divide="ignore", invalid="ignore"):
        eta = np.where(s > 0, d / s, np.nan) * 100
    cards, fl = [], None
    if np.isfinite(d).any():
        k = int(np.nanargmax(np.abs(d)))
        lines.append(f"差最多：{RE.signed(d[k] / cs)} {cu} @ {M.at(v.s_label, bs[k], '.4g')}（η = {RE.pct(eta[k], 1)}）；每個電流點 {fmt_current(step)}")
        cards = [("差最多", f"{RE.signed(d[k] / cs)} {cu}"), ("η", RE.pct(eta[k], 1)), ("在", f"{bs[k]:.4g} {v.s_label.partition('(')[2].rstrip(')')}")]
        fl = flip_match(B, Icp, Icn, h[1]["out"] != h[-1]["out"]) if p.get("flipB", True) else None
        su = v.s_label.partition("(")[2].rstrip(")")
        if fl:
            from .ic_trace import pm
            b0 = fl["B0"] / v.s_scale
            c0 = " ± ".join(pm(b0, max(fl["err"] / v.s_scale, 1e-6))[:2])      # 中心也寫 ±（v2.213.0；寫法和「描出隨磁場變的 Ic」一樣）
            ax2.plot(bs, fl["curve"] / cs, "--", lw=1.3, color=HU.MINUS, label=f"|Ic⁻|{tag[-1]}，B 反過來")
            ax3.axvline(b0, color="0.6", lw=0.9, ls=":", gid="nohover")
            r, q = fl["rms"], fl["plain"]
            if q <= 1.5 * step:
                lines.append(f"兩條平均只差 {fmt_current(q)}（不到兩個電流點）：看不出不對稱")
            elif r <= 0.5 * q:
                lines.append(f"磁場反過來就疊得起來：平均差 {fmt_current(q)} → {fmt_current(r)}（中心 B₀ = {c0} {su}）")
                lines.append("  = 差別會跟著磁場反號，是磁場造成的（渦旋、電流分布不均勻、或真的二極體效應都會這樣，還要再分）")
            else:
                lines.append(f"磁場反過來還是疊不起來：平均差 {fmt_current(q)} → {fmt_current(r)}（最合的中心 {c0} {su}）")
                lines.append("  = 不全是磁場造成的：兩張之間溫度或磁通飄了、發熱、殘留磁通，或樣品本身就不對稱")
        elif p.get("flipB", True):                                          # 找不到中心（v2.208.0：以前會拿「整條差一截」湊一個假的）
            from .ic_trace import why_no_center
            q = float(np.sqrt(np.nanmean(d ** 2)))
            why = why_no_center(B, Icp, B, Icn, su, v.s_scale)
            lines.append(f"兩條平均只差 {fmt_current(q)}（不到兩個電流點）：看不出不對稱" if q <= 1.5 * step else
                         f"磁場反過來{'還是疊不起來' if '疊不起來' in why else '疊不疊得起來看不出來'}：平均差 {fmt_current(q)}。中心 B₀：{why}")
    ax2.set_ylabel(f"Ic ({cu})")
    ax2.legend(fontsize=7)
    ax2.tick_params(labelbottom=False)
    ax3.plot(*GL.join(bs, eta, stop=far[1] | far[-1]), "o-", ms=3, lw=1.1, color=HU.ODD)
    ax3.axhline(0, color="0.6", lw=0.8, gid="nohover")
    ax3.set_ylabel("η (%)")
    ax3.set_xlabel(v.s_label)
    if not np.isfinite(Icp).any() or not np.isfinite(Icn).any():
        lines.append("有一邊找不到切換點：到「切換電流怎麼找」調門檻，或改用「斜率變化最大」")
    ue = cu.replace("μ", "u")
    head = [v.s_label, f"Ic+ ({ue})", f"|Ic-| ({ue})", f"Ic+ - |Ic-| ({ue})", "eta (%)"] + ([f"|Ic-| flipped B ({ue})"] if fl else [])
    tab = [[bs[i], Icp[i] / cs, Icn[i] / cs, d[i] / cs, eta[i]] + ([fl["curve"][i] / cs] if fl else []) for i in range(len(B))]
    for q, (a, b) in extra.items():
        head += [f"I+ at {q:g} mV ({ue})", f"|I-| at {q:g} mV ({ue})"]
        for i, r in enumerate(tab):
            r += [a[i] / cs, b[i] / cs]
    slow = OW.of_two(dict(h[1], side=1, ic=Icp), dict(h[-1], side=-1, ic=Icn), lambda q: q["ic"], step)      # 一邊是切換、一邊是退回（v2.207.0）
    lines = OW.said([slow], [(ip if slow["side"] > 0 else in_).run_id], "正負差多少") + lines if slow else lines
    two, pair = [ip] if ip is in_ else [ip, in_], [(ip.run_id, in_.run_id)]
    cooled = FL.between(two, pair)                                          # 只寫有／沒有／看不出來和 run 編號
    lines = [t for t in cooled if t[0] == "⚠"] + lines + [t for t in cooled if t[0] != "⚠"]
    from .diode import COOLED
    said, why0 = I0.words(zero, p, cs, cu, float(np.nanmax(np.abs(d))) if np.isfinite(d).any() else 0.0, runs=(ip.run_id, in_.run_id)) if zero is not None or off or off_n else ([], "")
    lines = [t for t in (halfway, *said) if t[:1] == "⚠"] + lines + [t for t in said if t[0] != "⚠"]
    actions += I0.buttons(zero, p, cs, cu, (ip.run_id, in_.run_id))
    doubt = {c[0]: COOLED for c in cards if c[0] in ("差最多", "η")} if FL.apart(two, pair) else {c[0]: OW.MIXED for c in cards if c[0] in ("差最多", "η")} if slow else {c[0]: why0 or PART for c in cards if (why0 or halfway) and c[0] in ("差最多", "η", *(("在",) if halfway else ()))}
    if any(t.startswith("⚠ 描線混了兩種") for t in lines):
        from .ic_trace import PLACES
        doubt = {**doubt, **{c[0]: PLACES for c in cards if c[0] in ("差最多", "η")}}
    return Result(text="\n".join(lines), cards=cards, doubt=doubt, actions=actions, export={"Ic": (head, tab)},
                  hint="左：紅 = 正電流那邊先有電壓、藍 = 負電流那邊先有；右上虛線和藍線疊在一起 = 差別是磁場造成的；右下 η(B)")
