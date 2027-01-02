"""好幾個溫度的 JDE：一個溫度一列（v2.224.0，使用者 2027-01-01「以後不可避免會有數個溫度數據 會越來越複雜 你可能要思考一下 怎麼安排比較合適 因為要判斷JDE還是需要這些圖」）。

疊在一起的話四個溫度就有八條線；而且判斷 JDE 要看的是 I⁺ 和 |I⁻| 差多少，ΔI = I⁺ − I⁻ 是兩個加起來的寬度，正負對調也不變。所以：
  · 每一列左邊：I⁺、|I⁻| 疊在一起，中間塗色 = 哪一邊大、大多少；右邊：η，灰色裡面 = 和 0 分不出來；標題寫溫度和一句結論。
  · 最下面：固定兩個磁場的 η 對溫度（JDE 到幾 K 不見）、ΔI 最大對溫度。磁場固定：每個溫度各挑最大的話，沒有二極體效應的溫度也會挑到雜訊最大的那一點。
  · 最多列 ROWS 個，其他的看色圖（不對稱 × 溫度）；要列哪幾個可以自己填。
"""
from __future__ import annotations

import numpy as np

from ..analysis1d._common import dot
from ..core import gapless as GL, hues as HU
from . import ic_trace as T

WAYS = ["自動（三個以上，一列一個溫度）", "一列一個溫度", "全部疊在一起"]
ROWS = 6                  # 一次最多列幾個
GAP = 0.16
AUTO = 3                  # 幾個以上自動改成一列一個
SHORT = {"none": "看不出差", "field": "有，磁場換邊就反號", "both": "有，還有一部分不反號", "mix": "有差，分不出是不是磁場造成的", "?": "有差，中心兩邊不夠對稱", "slow": "混了遲滯，分不出來"}


def wanted(way, n):
    """這樣選的話是不是一列一個。way = 參數的字，n = 幾組。"""
    return n > 1 and (way == WAYS[1] or way != WAYS[2] and n >= AUTO)


def choose(xs, ok, typed, most=ROWS):
    """要列出來的是哪幾組 → [編號…]（照 xs 的順序）。typed = 使用者填的溫度；空白：不超過 most 個就全部，太多就平均挑（頭尾一定有）。"""
    from ._common import to_float
    want = [v for v in (to_float(t) for t in str(typed or "").replace("，", ",").replace("、", ",").split(",")) if v is not None]
    if want:
        got = sorted({min(ok, key=lambda i: abs(float(xs[i]) - v)) for v in want})
        return got[:12]
    if len(ok) <= most:
        return list(ok)
    return [ok[int(round(k))] for k in np.linspace(0, len(ok) - 1, most)]


def spots(got, ok, good):
    """總結那張固定讀哪兩個磁場 → (中心小的那一邊, 大的那一邊)（資料的單位）；看不出來 → None。
    挑「有二極體效應」的裡面 η 最大的那一組，中心兩邊各自差最多的地方（前後五個磁場平均過，單獨一點不算）。都沒有就用全部的。"""
    best = None
    for i in good or ok:
        q = got[i]
        B, e = q["B"], np.where(np.isfinite(q["ec"]), q["ec"], np.nan)
        c = q["c"] if np.isfinite(q["c"]) else 0.0
        o = np.argsort(B)
        b, y = B[o], e[o]
        wide = np.where(np.isfinite(q["w"][o]), q["w"][o], 0.0)
        y = np.where(wide > 0.2 * np.nanmax(q["w"]), y, np.nan)
        if np.isfinite(y).sum() < 8:
            continue
        pad = np.pad(y, 2, constant_values=np.nan)
        five = np.lib.stride_tricks.sliding_window_view(pad, 5)
        n = np.isfinite(five).sum(axis=1)
        m = np.where(n >= 4, np.nansum(five, axis=1) / np.maximum(n, 1), np.nan)
        lo, hi = np.where(b < c, m, np.nan), np.where(b > c, m, np.nan)
        if not (np.isfinite(lo).any() and np.isfinite(hi).any()):
            continue
        k = [(j, h) for s in (1, -1) for j, h in [(int(np.nanargmax(s * lo)), int(np.nanargmax(-s * hi)))]]      # 兩邊要反過來的
        j, h = max(k, key=lambda w: min(abs(lo[w[0]]), abs(hi[w[1]])))
        size = min(abs(lo[j]), abs(hi[h]))
        if best is None or size > best[0]:
            best = (size, float(b[j]), float(b[h]))
    return None if best is None else best[1:]


def read(q, b):
    """磁場 b 附近五個磁場的 η（校正後）平均 → (η, ±)；那裡沒有量 → (nan, nan)。"""
    step = float(np.median(np.abs(np.diff(np.sort(q["B"]))))) if len(q["B"]) > 1 else 0.0
    k = np.flatnonzero(np.isfinite(q["ec"]) & np.isfinite(q["ee"]))
    k = k[np.argsort(np.abs(q["B"][k] - b), kind="stable")[:5]]
    if len(k) < 2 or np.abs(q["B"][k] - b).max() > 4.1 * step:
        return np.nan, np.nan
    return float(np.mean(q["ec"][k])), float(max(np.sqrt(np.sum(q["ee"][k] ** 2)) / len(k), np.std(q["ec"][k], ddof=1) / np.sqrt(len(k))))


def draw(fig, gs, show, got, pairs, names, say, by, dots, clickable, shade, arrows, ss, fs, unit, xlab, holes, roomy=True):
    """每一列：左 I⁺、|I⁻|，右 η。→ [(左, 右)…]。dots、clickable：點得到的點（刪點用，diode 給）；say = {編號: 一句結論}。"""
    from .diode import side_line
    axes, peak = [], []
    for r, i in enumerate(show):
        sub = gs[r].subgridspec(1, 2, width_ratios=[1.75, 1.0], wspace=GAP)
        left = fig.add_subplot(sub[0], sharex=axes[0][0] if axes else None)
        right = fig.add_subplot(sub[1], sharex=axes[0][0] if axes else None)
        axes.append((left, right))
        q, (a, b) = got[i], pairs[i]
        o = np.argsort(q["B"])
        x, p, n = q["B"][o] / ss, q["p"][o] / fs, q["n"][o] / fs
        both = np.isfinite(p + n)
        for on, col in ((p > n, HU.PLUS), (p < n, HU.MINUS)):
            left.fill_between(x[both], p[both], n[both], where=on[both], color=col, alpha=0.15, lw=0, interpolate=True, gid="nohover", label="_nolegend_")
        for w, sign, mk, lab in ((a, 1, "o", "I⁺"), (b, -1, "s", "|I⁻|")):
            y = side_line(w, by)
            ln, = left.plot(*GL.join(w["B"] / ss, y / fs, **T.torn(w)), "-", color=T.COL[sign], lw=1.3, label=lab)
            dots(w, sign, left, ln, f"{names[i]} {'I⁺' if sign > 0 else 'I⁻'}", y)
            arrows(left, w, sign)
        left.set_ylim(0, 1.18 * float(np.nanmax(np.r_[p[both], n[both]])) if both.any() else None)
        left.set_ylabel(f"Ic ({unit})" if unit else "Ic")
        left.set_title(f"{names[i]}{'　' if roomy else chr(10)}{say[i]}", fontsize=9.5, loc="left")      # 窄視窗：兩行，不要蓋到右邊那張
        right.axhline(0, color="0.6", lw=0.9, gid="nohover")
        wide = q["w"] > 0.2 * np.nanmax(q["w"])
        eta = np.where(wide, 100 * q["eta"], np.nan)                         # 兩邊都快到 0 的磁場，差一格就 100 %：不畫
        ln, = right.plot(*GL.join(q["B"] / ss, eta, **holes[i]), "-", color=HU.ODD, lw=1.2, label="η")
        clickable(right, ln, i, eta)
        shade(right, q)
        peak.append(float(np.nanpercentile(np.abs(eta), 98)) if np.isfinite(eta).any() else 0.0)
        right.set_ylabel("η (%)")
        if np.isfinite(q["c"]):
            for one in (left, right):
                one.axvline(q["c"] / ss, color="0.55", lw=0.8, ls=":", zorder=0, gid="nohover")
        if r == 0:
            left.legend(fontsize=7.5, ncol=2, loc="upper right")
            right.set_title("η：灰色 = 分不出來" if roomy else "η", fontsize=9.5, loc="left")
    top = min(1.25 * max(max(peak), 2.0), 105.0)
    for left, right in axes:
        right.set_ylim(-top, top)                                            # 每個溫度同一把尺：變小看得出來
        left.set_xlabel(xlab)
        right.set_xlabel(xlab)
    return axes


def summary(fig, cell, xs, got, ok, at, ss, fs, unit, bu, ways=None):
    """最下面：η（固定兩個磁場）對溫度、ΔI 最大對溫度 → (左, 右, [(T, η, ±, η, ±)…])。"""
    from .diode import widest
    sub = cell.subgridspec(1, 2, width_ratios=[1.75, 1.0], wspace=GAP)
    left, right = fig.add_subplot(sub[0]), fig.add_subplot(sub[1])
    t = np.array([float(xs[i]) for i in ok])
    rows = []
    left.axhline(0, color="0.6", lw=0.9, gid="nohover")
    say = lambda b: f"{float(f'{b / ss:.3g}'):g}".replace("-", "−")      # noqa: E731
    way = np.array([(ways or {}).get(i, 0) for i in ok])                     # 往上掃、往下掃都有：各連各的，不要在同一個溫度上下來回（v2.229.0）
    two = len(set(way)) > 1
    for k, (b, mk, face) in enumerate(zip(at, "os", (HU.ODD, "white"))):
        y = np.array([read(got[i], b) for i in ok])
        rows.append(y)
        for w in sorted(set(way), reverse=True):
            on = np.isfinite(y[:, 0]) & (way == w)
            left.errorbar(t[on], 100 * y[on, 0], yerr=200 * y[on, 1], fmt=mk + ("-" if not k else "--"), color=HU.BACK if two and w < 0 else HU.ODD, mfc=face, ms=5, lw=1.2, elinewidth=1.0, capsize=3,
                          label=f"{say(b)} {bu}" + ({1: " ↑", -1: " ↓"}.get(int(w), "") if two else ""))
    left.set_ylabel("η (%)")
    left.set_title("η 對溫度（碰到 0 = 看不出來）" if fig.get_figwidth() * fig.dpi / dot(fig) > 560 else "η 對溫度", fontsize=9.5, loc="left")      # 誤差線畫兩倍誤差，文字結果有寫
    left.legend(fontsize=7.5)
    w = np.array([widest(got[i]) for i in ok]) / fs
    for v in sorted(set(way), reverse=True):
        on = way == v
        right.errorbar(t[on], w[on, 1], yerr=w[on, 2], fmt="o-" if v >= 0 or not two else "o--", color=HU.DELTA, mfc=HU.DELTA if v >= 0 or not two else "white", ms=5, lw=1.2, elinewidth=1.0, capsize=3, label={1: "↑", -1: "↓"}.get(int(v), "_nolegend_") if two else "_nolegend_")
    if two:
        right.legend(fontsize=7.5)
    right.set_ylim(0, 1.2 * float(np.nanmax(w[:, 1] + w[:, 2])))
    right.set_ylabel(f"ΔI 最大 ({unit})" if unit else "ΔI 最大")
    right.set_title("ΔI 最大對溫度", fontsize=9.5, loc="left")
    for one in (left, right):
        one.set_xlabel("T (K)")
        one.set_xlim(0 if t.min() < 0.35 * t.max() else t.min() - 0.1 * np.ptp(t), t.max() + 0.06 * (t.max() - min(t.min(), 0)))
    return left, right, rows


def words(xs, got, ok, at, rows, good, ss, bu):
    """總結寫成字：固定磁場的 η 隨溫度怎麼變、到幾 K 還看得到。"""
    say = lambda b: f"{float(f'{b / ss:.3g}'):g}".replace("-", "−")      # noqa: E731
    sure = [i for k, i in enumerate(ok) if all(np.isfinite(y[k, 0]) and abs(y[k, 0]) > 2 * y[k, 1] for y in rows) and rows[0][k, 0] * rows[1][k, 0] < 0]
    out = [f"η 對溫度（固定讀 {say(at[0])}、{say(at[1])} {bu}，前後五個磁場平均，圖上的誤差線是兩倍誤差）：" + "；".join(
        f"{float(xs[i]):g} K {100 * rows[0][k, 0]:+.0f}、{100 * rows[1][k, 0]:+.0f} %".replace("-", "−") for k, i in enumerate(ok) if np.isfinite(rows[0][k, 0] + rows[1][k, 0]))]
    if sure:
        last, above = max(float(xs[i]) for i in sure), sorted(float(xs[i]) for i in ok if i not in sure and float(xs[i]) > max(float(xs[j]) for j in sure))
        out.append(f"  兩邊反號、都超過兩倍誤差的最高溫度：{last:g} K" + (f"；{above[0]:g} K 就看不出來了（Ic 變小、跳動不變，差會先被蓋掉，不一定真的是 0）" if above else "；再高的溫度還沒量，到哪裡消失還不知道"))
    else:
        out.append("  沒有一個溫度是兩邊反號、又都超過兩倍誤差的：還不能說有二極體效應")
    return out
