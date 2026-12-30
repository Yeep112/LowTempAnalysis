"""固定一個磁場，Ic 對溫度；有兩種 Ic 的各畫一條（v2.206.0，使用者 2026-12-30「1-13」第 7 項）。

「最大的 Ic 對溫度」每個溫度取的是不同磁場的最大值，小台階（第一個 Ic）常常不在那裡。停在同一個磁場看，才看得出兩個 Ic 是不是同一個東西：
一起到 0 = 同一種超導；一個先到 0 = 兩種（例如接面和電極自己）。哪個磁場：空白 = 最多溫度都分得出兩種的那個；沒有兩種的 = Ic 最大的地方。"""
from __future__ import annotations

import numpy as np

from ..core.registry import P
from . import _average as AV
from . import _small as SM
from ._common import to_float

ON, AT = "tr_cutT", "tr_cutB"
NEAR = 1                 # 讀前後各一個磁場的中位數：每次跳的電流本來就會差一點


def params(section):
    return [P(ON, "加畫：固定一個磁場的 Ic 對溫度", False, aux=True, shared=True,
              tip="三個以上的溫度才有。每個溫度讀同一個磁場（前後三個磁場的中位數）；有些磁場會先跳一小步的，第一個、第二個 Ic 各畫一條：看是不是一起變小、一起到 0"),
            P(AT, "「固定一個磁場」用哪個磁場（圖上的單位，空白 = 自動）", "", section=section, shared=True, active=lambda p: bool(p.get(ON)), needs="圖上方「＋ 加畫：固定一個磁場的 Ic 對溫度」",
              tip="自動 = 最多溫度都分得出兩種 Ic 的那個磁場；沒有兩種的 = Ic 最大的地方")]


def _kinds(m, kind):
    """一張描線 → (第一個, 第二個, 哪幾個磁場分得出兩種)；沒有兩種的磁場兩個一樣。"""
    y = np.where(np.isfinite(m[kind]), m[kind], np.where(np.asarray(m["two"], bool), np.nan, m["d" if kind == "v" else "v"]))
    z = SM.other(m, y, kind)
    one, two = (z, y) if m.get("use") == 2 else (y, z)
    return one, two, np.asarray(m["two"], bool)


def read(q, B, kind):
    """一組的一邊在磁場 B（和 q["B"] 同一個軸）→ (第一個, 第二個, 分得出兩種嗎, 一格電流)；那裡沒有描到 → None。平均過的：幾張各讀一次再平均。"""
    got = []
    for m in AV.members(q):
        x = np.asarray(m["B"], float) + (m.get("zero", 0.0) if "zero" in m and "zero" not in q else 0.0)
        cell = float(np.median(np.abs(np.diff(x)))) if len(x) > 1 else 0.0
        j = int(np.argmin(np.abs(x - B)))
        if abs(x[j] - B) > 0.6 * cell:
            continue
        s = slice(max(j - NEAR, 0), j + NEAR + 1)
        one, two, on = (w[s] for w in _kinds(m, kind))
        if np.isfinite(one).any() or np.isfinite(two).any():
            mid = lambda w: float(np.median(w[np.isfinite(w)])) if np.isfinite(w).any() else np.nan      # noqa: E731
            both = on.sum() * 2 > len(on)
            got.append((mid(one[on] if both else one), mid(two[on] if both else two), both, float(np.median(np.diff(m["g"])))))
    if not got:
        return None
    a = np.array([g[:2] for g in got], float)
    with np.errstate(all="ignore"):
        one, two = (float(np.nanmean(c)) if np.isfinite(c).any() else np.nan for c in a.T)
    return one, two, any(g[2] for g in got), got[0][3]


def choose(groups, kind):
    """自動選磁場：最多組分得出兩種的那個（一樣多 → 兩種差得最開的）；都沒有兩種 → Ic 最大的地方。"""
    parts = [m for g in groups for q in g if q is not None for m in AV.members(q)]
    ref = max(parts, key=lambda m: len(m["B"]))["B"]
    n, gap, top = np.zeros(len(ref)), np.zeros(len(ref)), np.zeros(len(ref))
    for m in parts:
        o = np.argsort(m["B"], kind="stable")
        one, two, on = _kinds(m, kind)
        j = np.abs(np.asarray(m["B"], float)[o][:, None] - ref[None, :]).argmin(axis=0)
        good = on & np.isfinite(one) & np.isfinite(two)
        calm = np.convolve(good[o], np.ones(3), "same") >= 2                  # 前後也有
        n += calm[j]
        with np.errstate(invalid="ignore", divide="ignore"):
            gap += np.where(calm, np.nan_to_num((two - one)[o] / two[o]), 0.0)[j]
        top += np.nan_to_num(np.where(np.isfinite(two), two, one)[o] / (np.nanmax(np.where(np.isfinite(two), two, one)) if np.isfinite(two).any() or np.isfinite(one).any() else 1.0))[j]
    return float(ref[int(np.argmax(n + 1e-3 * gap))]) if n.max() >= 2 else float(ref[int(np.argmax(np.convolve(top, np.ones(5), "same")))])


def panel(ax, groups, xs, names, kind, text, fs, ss, bn, bu, unit, col, table):
    """→ (幾行字, CSV)。table：把 [[…]] 排成字的函式。"""
    mine = to_float(text)
    B = mine * ss if mine is not None else choose(groups, kind)
    B_ = f"{B / ss:.3g}".replace("-", "−")
    got = {(i, s): read(g[k], B, kind) if g[k] is not None else None for i, g in enumerate(groups) for k, s in ((0, 1), (1, -1))}
    pair = any(w is not None and w[2] for w in got.values())
    head, say, rows = ["", *(f"{n}{t}" for s, n in ((1, "Ic⁺"), (-1, "|Ic⁻|")) if any(got[i, s] for i in range(len(groups))) for t in (("第一個", "第二個") if pair else ("",)))], [], []
    for s, n in ((1, "Ic⁺"), (-1, "|Ic⁻|")):
        at = [i for i in range(len(groups)) if got[i, s] is not None]
        if not at:
            continue
        x = np.array([xs[i] for i in at], float)
        one, two = (np.array([got[i, s][k] for i in at], float) / fs for k in (0, 1))
        if pair:
            ax.plot(x, two, "s--", color=col[s], ms=5, lw=1.1, mfc="none", label=f"第二個 {n}（主要跳上去的）")
        ax.plot(x, one, "o-", color=col[s], ms=5, lw=1.3, label=f"第一個 {n}（最先跳的）" if pair else n)
    ax.set_ylim(bottom=0)
    ax.set_xlabel("T (K)")
    ax.set_ylabel(f"Ic ({unit})" if unit else "Ic")
    ax.set_title(f"固定 {bn} = {B_} {bu} 的 Ic 對溫度", fontsize=9)
    if ax.get_legend_handles_labels()[0]:
        ax.legend(fontsize=7)
    num = lambda v: f"{v / fs:.4g}" if np.isfinite(v) else "—"      # noqa: E731
    grid = [head]
    for i, name in enumerate(names):
        row, line = [name], [xs[i]]
        for s in (1, -1):
            if not any(got[k, s] for k in range(len(groups))):
                continue
            w = got[i, s]
            row += (["—"] * (2 if pair else 1) if w is None else [num(w[0]), num(w[1]) if w[2] else "合在一起"] if pair else [num(w[0])])
            line += [np.nan, np.nan, ""] if w is None else [w[0] / fs, w[1] / fs, "yes" if w[2] else ""]
        grid.append(row)
        rows.append(line)
    say = [f"固定 {bn} = {B_} {bu}{'' if mine is not None else '（自動選的）'}的 Ic（{unit}；前後三個磁場的中位數）："] + ["  " + t for t in table(grid)]
    if pair:
        say += _trend(groups, got, xs, names)
    else:
        say.append("  這個磁場每個溫度都只有一種 Ic（主要跳上去之前沒有先跳的小台階）")
    un = unit.replace("μ", "u")
    return say, (["T (K)"] + [h for s, c in ((1, "Ic+"), (-1, "|Ic-|")) if any(got[i, s] for i in range(len(groups))) for h in (f"{c} first ({un})", f"{c} second ({un})", f"{c} two kinds")], rows)


def _trend(groups, got, xs, names):
    """兩種 Ic 的比例怎麼跟著溫度變 → 一、兩行：量到的事實，後面才說像什麼。"""
    r = {}
    for (i, _s), w in got.items():
        if w is not None and w[2] and np.isfinite(w[0]) and np.isfinite(w[1]) and w[1] > 0:
            r.setdefault(i, []).append((w[0] / w[1], w[3] / w[1]))
    at = sorted(r, key=lambda i: xs[i])
    if len(at) < 2:
        return ["  只有一個溫度分得出兩種，看不出怎麼跟著溫度變"]
    y, e = (np.array([np.mean([q[k] for q in r[i]]) for i in at]) for k in (0, 1))
    out = [f"  第一個是第二個的 {100 * y[0]:.0f} %（{names[at[0]]}）→ {100 * y[-1]:.0f} %（{names[at[-1]]}）"]
    gone = [names[i] for i in range(len(xs)) if xs[i] > xs[at[-1]] and any(got[i, s] is not None for s in (1, -1))]
    if gone:
        out[0] += f"；{'、'.join(gone)} 分不出兩種"
    step = y[-1] - y[0]
    if abs(step) <= max(3 * float(np.hypot(e[0], e[-1])), 0.08):
        out.append("  比例差不多不變：兩個一起變小，像同一種超導的不同地方（推測）")
    elif step < 0:
        out.append("  第一個掉得比較快：它的 Tc 比較低、或接面比較弱（例如接面和電極自己）（推測）。再量高一點的溫度，看哪一個先到 0")
    else:
        out.append("  第二個掉得比較快，兩個越來越近：高溫會合成一條（推測）")
    return out
