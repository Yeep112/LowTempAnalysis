"""一張圖有兩種 Ic（v2.205.0，使用者 2026-12-30 在圖上畫了紅線、藍線：「所以這邊會有兩種 IC」）：

  第一個 = 電流加上去，最先離開零電阻的地方。有時候是很小的一步（幾 μV，dV/dI 上一個很小的峰）；沒有小台階的磁場，就是主要那一跳。
  第二個 = 主要跳上去的地方。前面先有小台階的磁場才分得出第二個，其他磁場兩個合在一起、只有一條。

「這邊有那種很小的 peak 其實也是需要被判讀到的 Ic」、「要能分辨不是跳點，是訊號，主要根據他的周圍都有同樣訊號」：怎麼找在 core/smallstep.py，
描線（ic_trace._find）的時候一起找；這裡是兩條怎麼分、怎麼畫、怎麼說。

「第二個 Ic 如果不會變化，就不用畫出來」（使用者 2026-12-31，v2.208.0）：主要那一跳停在固定的電流、不隨磁場動的（多半是引線自己的轉變），
圖上不畫、不給「改用第二個」的按鈕，文字寫一行它在哪裡；自己把參數「用哪一個 Ic」選成第二個的照樣畫。"""
from __future__ import annotations

import numpy as np

from ..core import smallstep as SS

NAME = {1: "第一個 Ic（最先跳的）", 2: "第二個 Ic（主要跳上去的）"}
SHORT = {1: "第一個 Ic", 2: "第二個 Ic"}
TINY = 0.03              # 描到的那一點跳得不到最大那個的百分之三 = 它自己就是先跳的小台階
STILL = 0.2              # 第二個 Ic 對磁場變化不到兩成 = 不隨磁場變
KEYS = ("v", "d")
BLUE = "#3b82f6"


# ---------------------------------------------------------------- 兩條怎麼分
def which(p):
    """參數「用哪一個 Ic」→ 1、2；0 = 不分，只要描到的那一條（給「接面和 bulk」、找磁場移了多少用）。"""
    from .ic_trace import USE
    use = p.get("tr_use", USE[0])
    return 0 if use in ("", USE[2]) else 2 if use == USE[1] else 1


GAP = lambda n: max(8, n // 10)      # noqa: E731    中間最多缺幾個磁場還算同一條小台階


def zone(low, main, step, gone=None):
    """小台階那條 low（沒看到 = NaN）→ 哪幾個磁場真的有小台階。夾在中間、只缺幾個磁場的：主要那一跳還在它上面，就是有、只是太弱沒看到。
    gone：旁邊都跳得很清楚、自己卻什麼都沒有的磁場（SS._absent）：真的沒有，不算（v2.209.0）。"""
    on = np.isfinite(low)
    out, i, n = on.copy(), np.flatnonzero(on), len(low)
    if not len(i):
        return out
    gap = GAP(n)
    for a, b in zip(i[:-1], i[1:]):
        if 1 < b - a <= gap + 1:
            x = np.arange(a + 1, b)
            out[x] = ~(main[x] <= np.interp(x, [a, b], [low[a], low[b]]) + 3 * step)
    for x, near in ((np.arange(0, i[0]), low[i[0]]), (np.arange(i[-1] + 1, n), low[i[-1]])):      # 整張圖最邊上缺一兩個的也一樣
        if 0 < len(x) <= 3:
            out[x] = ~(main[x] <= near + 3 * step)
    return out if gone is None else out & ~(gone & ~on)


def _first(rows, main, step, gone=None):
    """好幾條小台階：每個磁場用最先跳的那一條；那一條在這個磁場沒看到 → 空著（不拿後面那一條來補，線才不會上下亂跳）。"""
    n = len(main)
    at = []
    for y in rows:
        i = np.flatnonzero(np.isfinite(y))
        at.append(np.where(zone(y, main, step, gone), np.interp(np.arange(n), i, y[i]) if len(i) else np.inf, np.inf))
    k, two = np.argmin(at, axis=0), np.isfinite(np.min(at, axis=0))
    low = np.where(two, np.array(rows)[k, np.arange(n)], np.nan)
    return two | zone(low, main, step, gone), low                          # 兩條接在一起、中間缺幾個磁場的也算


def _steady(on, few=SS.FEW):
    """單獨一兩個磁場的不算：前後三個磁場一半以上也是、連續（中間最多缺兩個）至少 few 個才留。"""
    on = np.asarray(on, bool)
    c = np.convolve(on, np.ones(2 * SS.NEAR + 1))[SS.NEAR:SS.NEAR + len(on)]      # 不用 "same"：磁場比這一段還少（剛開始量）的時候長度會不對（v2.224.0：以前才三個磁場就出錯）
    keep = on & (c >= SS.NEAR + 1)
    i, out = np.flatnonzero(keep), np.zeros(len(on), bool)
    for g in np.split(i, np.flatnonzero(np.diff(i) > SS.NEAR) + 1) if len(i) else ():
        if len(g) >= few:
            out[g] = True
    return out


def _near(r, on, side=5):
    """r 在每個磁場前後 side 個（on 的才算）的中位數：一個磁場一個磁場看會在門檻附近跳來跳去。"""
    n, out = len(r), np.full(len(r), np.nan)
    i = np.flatnonzero(on & np.isfinite(r))
    for j in i:
        out[j] = np.median(r[i[(i >= j - side) & (i <= j + side)]])
    return out if n else r


def kinds(t, step, use):
    """一邊的描線 t → 要改、要加的欄位：v、d、mid、err、early（換成選的那一種 Ic），two（哪幾個磁場分得出兩種），other_v、other_d（另一種，只有那幾個磁場），
    swap（這一點不在原本描的那條上：手動移過、排除的點分開記，換成另一種 Ic 時不會跟著動）。
    原本描的那條在某些磁場可能本來就是先跳的那一步（主要那一跳不隨磁場動、當成橫線不描的時候），所以一個磁場一個磁場看：描到的那一點照舊，前面還有小台階的才換。"""
    v, d, n = np.asarray(t["v"], float), np.asarray(t["d"], float), len(t["v"])
    nan, huge = np.full(n, np.nan), t["huge"]
    out = dict(use=use, two=np.zeros(n, bool), swap=np.zeros(n, bool), other_v=nan, other_d=nan.copy())
    if not use or not np.isfinite(huge).any():
        return out
    with np.errstate(invalid="ignore", divide="ignore"):
        after = huge > v + 3 * step                                          # 描到的那一點之後還有最大的那一跳
        tiny = after & (_near(t["up_v"] / t["up_top"], after) < TINY)       # 而且描到的這一步小得多：它就是先跳的小台階
        line = tiny.sum() >= 0.6 * max(after.sum(), 1) and float(np.median(t["up_v"][tiny])) > SS.SURE * SS.PLAIN[SS.SIDE] * t["noise"]      # 描到的整條都是小台階（最大的那一跳不隨磁場動）。
        same = [np.zeros(n, bool)] * len(t["small"])
        if line:                                                             # 有幾個磁場描到後面那一步去了：其他磁場描到的就是這條小台階，要接在一起看（v2.209.0）
            same = [tiny & (np.abs(q["v"] - v) <= 3 * step) for q in t["small"]]
        rows = [np.where(on, v, np.where(np.isfinite(q["v"]) & ~(q["v"] >= v - 3 * step), q["v"], np.nan)) for q, on in zip(t["small"], same)]      # 另外找到的：要在描到的那一點之前，差不多的地方 = 同一條
        gone = np.any([q["gone"] for q in t["small"]], axis=0) if t["small"] else np.zeros(n, bool)
    rows = [y for y in rows + ([np.where(_steady(tiny), v, np.nan)] if line else []) if np.isfinite(y).sum() >= SS.FEW]      # 接面和 bulk 串聯的樣品，接面只有 Ic 很小的那幾個磁場跳得小：照舊，那一條就是接面
    if not rows:
        return out
    main_v = np.where(tiny, huge, v)
    main = np.where(np.isfinite(main_v), np.fmin(main_v, np.where(tiny, np.inf, np.where(np.isfinite(d), d, np.inf))), np.where(np.isfinite(d), d, huge))
    two, low = _first(rows, main, step, gone)
    two &= np.isfinite(low) | ~after                                         # 沒看到小台階、可是描到的那一點不在主要那一跳上：那一點就是第一個，不要空掉
    by = lambda w: np.convolve(two, np.ones(2 * w + 1), "same")[:n] > 0 if 2 * w + 1 <= n else np.full(n, two.any())      # noqa: E731
    for _turn in range(n):                                                   # 旁邊的磁場都分得出兩種、描到的那一點也在主要那一跳之前：也算（跳得很小的，隔遠一點也算：中間可能有幾個太弱沒看到）
        more = after & ~two & (by(SS.NEAR) | tiny & by(GAP(n)))
        if not two.any() or not more.any():
            break
        two, low, main_v = two | more, np.where(more, v, low), np.where(more, huge, main_v)
    if not two.any():
        return out
    two |= zone(low, main_v, step, gone) & ~after                            # 夾在中間、太弱沒看到的
    bare = zone(low, main_v, step) & ~two & ~after
    if bare.any() and _stops(levels(np.where(two | bare, main_v, np.nan)), v[~(two | bare)]):      # 旁邊都先跳一小步、只有自己真的沒有，主要那一跳又停在固定的電流（引線自己的）：那不是接面的 Ic，空著（v2.212.0）。不然線會單獨衝上去，ΔI 最大、磁場中心都被那一點帶走
        two |= bare
    half, close = np.full(n, 0.5 * step), lambda y: np.abs(d - y) <= 4 * step      # noqa: E731
    with np.errstate(invalid="ignore"):
        low_d, main_d = np.where(close(low), d, low + half), np.where(close(main_v), d, np.where(np.isfinite(main_v), main_v + half, d))
    if use == 1:
        a_v, a_d, b_v, b_d = np.where(two, low, v), np.where(two, low_d, d), main_v, main_d
    else:
        a_v, a_d, b_v, b_d = np.where(two, main_v, v), np.where(two, main_d, d), low, low_d
    moved = ~((a_v == v) | np.isnan(a_v) & np.isnan(v))
    seen = moved & np.isfinite(a_v)
    out.update(two=two, swap=moved, v=a_v, d=a_d, other_v=np.where(two, b_v, np.nan), other_d=np.where(two, b_d, np.nan),
               mid=np.where(seen, half, t["mid"]), err=np.where(seen, half, t["err"]), early=np.where(two, np.nan, t["early"]))
    return out


def has(q):
    """這一邊有沒有兩種 Ic。"""
    return bool(np.any(q.get("two", False)))


def levels(y):
    """一條線是不是停在一兩個固定的電流（不隨磁場變）→ [(多少, 幾個磁場)…]，由小到大；會隨磁場變、或零零散散看不出來 → []。
    有兩條橫線的（不同磁場停在不同條）分開看，每一條自己變不到兩成才算。"""
    y = np.sort(np.asarray(y, float)[np.isfinite(y)])
    if len(y) < SS.FEW:
        return []
    got = [w for w in np.split(y, np.flatnonzero(np.diff(y) > 0.12 * y[:-1]) + 1) if len(w) >= max(3, 0.08 * len(y))]
    wide = [float(np.ptp(np.percentile(w, (5, 95))) / np.median(w)) for w in got]
    if not got or len(got) > 3 or sum(map(len, got)) < 0.8 * len(y) or max(wide) > STILL:
        return []
    return [(float(np.median(w)), len(w)) for w in got]


def fixed(q):
    """第二個 Ic 不隨磁場變 → levels()；會變、沒有第二個 → []。"""
    if not has(q):
        return []
    v, d = (q["v"], q["d"]) if q["use"] == 2 else (q["other_v"], q["other_d"])
    return levels(np.where(q["two"], np.where(np.isfinite(v), v, d), np.nan))


def shown(q):
    """另一種 Ic 要不要畫：有兩種，而且第二個真的會隨磁場變（或你選的就是第二個：第一個畫成細的）。"""
    return has(q) and (q["use"] == 2 or not fixed(q))


def _stops(at, rest):
    """第二個 Ic 停在 at（levels()）；rest = 沒有小台階的磁場，零電壓撐到多大。比那條線高很多（三成五以上）→ False：是接面自己的圓頂加上兩邊平的，不是引線（v2.212.0）。"""
    rest = rest[np.isfinite(rest)]
    return bool(at) and not (len(rest) and np.percentile(rest, 95) > 1.35 * at[-1][0])


def lead(q):
    """第二個不隨磁場變、第一個變很多 → 比較像引線自己的（推測）；第一個也沒什麼變、或是接面自己圓頂兩邊平的那一段 → 不猜。"""
    y = np.where(np.isfinite(q["v"]), q["v"], np.where(q["two"], np.nan, q["d"]))
    if not _stops(fixed(q), y[~np.asarray(q["two"], bool)]):
        return ""
    one = other(q, y, "v") if q["use"] == 2 else y
    one = one[np.isfinite(one)]
    return "（比較像引線（bulk）自己的轉變，推測）" if len(one) >= SS.FEW and np.ptp(np.percentile(one, (5, 95))) > 2.5 * STILL * np.median(one) else ""


def bands(q, step):
    """不隨磁場動的橫線 [(從, 到)…]：第二個 Ic 停在固定的電流、第一個會變的（像引線自己的），那裡也是一條（v2.212.0）。
    這樣和文字寫的一致：「接面和 bulk」列得出來，接面的 R_N 不會拿它上面的（引線也有電阻了）去算。"""
    had = [tuple(w) for w in q["bands"]]
    if lead(q):
        had += [(at - step, at + step) for at, _n in fixed(q) if not any(a - 3 * step <= at <= b + 3 * step for a, b in had)]
    return sorted(had)


def told(q, a, b):
    """電流 a ~ b 那條橫線，就是 words() 已經寫了「停在多少、沒有畫」的第二個 Ic。"""
    return has(q) and not shown(q) and any(a <= at <= b for at, _n in fixed(q))


def other(q, y, key):
    """換成另一種 Ic 的整條線：分得出兩種的磁場用另一種，其他磁場和 y（現在用的這一種）一樣。"""
    return np.where(q["two"], q["other_" + key], y) if has(q) else np.asarray(y, float)


def real_jumps(q, found):
    """跳點 [(磁場, …)…] 拿掉「第一個 Ic 從小台階接到主要那一跳」的那一格：那裡的高低差是換了一種，不是磁通跳動。"""
    if not has(q) or q["use"] != 1:
        return found
    o = np.argsort(q["B"], kind="stable")
    B, two = np.asarray(q["B"], float)[o], np.asarray(q["two"], bool)[o]
    k = np.flatnonzero(two[1:] != two[:-1])
    cell = float(np.median(np.abs(np.diff(B)))) if len(B) > 1 else 0.0
    edge = (B[k] + B[k + 1]) / 2
    return [w for w in found if not np.any(np.abs(edge - w[0]) <= 1.6 * cell)]


def table(parts, ss, fs, bu, unit):
    """CSV：每一筆、每個磁場的兩種 Ic（合在一起的磁場兩欄一樣；沒看到 = 空白）。沒有兩種的 → None。"""
    unit, num = unit.replace("μ", "u"), lambda v: float(v) if np.isfinite(v) else ""      # noqa: E731
    rows = []
    for q in parts:
        if not has(q):
            continue
        y = np.where(np.isfinite(q["v"]), q["v"], np.where(q["two"], np.nan, q["d"]))
        z = other(q, y, "v")
        one, two = (z, y) if q["use"] == 2 else (y, z)
        rows += [[q["run"], "I+" if q["side"] > 0 else "I-", q["B"][j] / ss, num(q["side"] * one[j] / fs), num(q["side"] * two[j] / fs), "yes" if q["two"][j] else ""] for j in np.argsort(q["B"], kind="stable")]
    return (["run", "side", f"B ({bu})", f"Ic first ({unit})", f"Ic second ({unit})", "two kinds"], rows) if rows else None


# ---------------------------------------------------------------- 按鈕
def _switch(k):
    def go(app):
        from .ic_trace import USE
        app.set_params({"tr_use": USE[k - 1]})
        app.status(f"改用{NAME[k]}來算（Ctrl+Z 復原；參數「用哪一個 Ic」也可以換）", "ok")
    return go


def buttons(parts, p):
    """→ [(按鈕, 動作)…]：有兩種 Ic 的時候，換成另一種來算（第二個不隨磁場變的不給）。"""
    if not any(shown(q) for q in parts):
        return []
    k = 1 if which(p) == 2 else 2
    return [(f"改用{SHORT[k]} 來算", _switch(k))]


# ---------------------------------------------------------------- 畫
def draw(ax, q, sx, sy, sign=1, color="0.4", label="", main=False):
    """沒有用到的那一種 Ic：細的點線（不能點）。main = 畫在色圖上：第二個用藍的，和描出來的那條分得開。第二個不隨磁場變的不畫。"""
    if not shown(q):
        return []
    k = 1 if q["use"] == 2 else 2
    y = np.where(np.isfinite(q["other_d"]), q["other_d"], q["other_v"]) if main else np.where(np.isfinite(q["other_v"]), q["other_v"], q["other_d"])
    look = dict(color=BLUE if k == 2 else "#fde047", lw=1.7, ls="-", marker="") if main else dict(color=color, lw=0.9, ls=(0, (1, 1.3)), marker="o", ms=2.2, mfc="none", mew=0.6)
    ln, = ax.plot(q["B"] / sx, sign * y / sy, gid="nohover", label=f"{NAME[k]}{label}" if label is not None else "_nolegend_", **look)
    return [ln]


def tell(ax, lines, swapped=False):
    """色圖上兩條線旁邊寫是第幾個 Ic（只有一種的時候不寫）。lines：on_map 的 [(磁場, 電流, 第幾個)…]。"""
    from matplotlib.patheffects import withStroke
    for x, y, k in lines:
        seconds = [w[1] for w in lines if w[2] == 2 and w[0] is x]
        on = np.isfinite(y) & (np.any([np.isfinite(w) for w in seconds], axis=0) if seconds else False)
        i = np.flatnonzero(on)
        if not len(i):
            continue
        j = i[np.argsort(x[i])][len(i) // 2]
        away = 1 if (k == 2) == (y[j] >= 0) else -1                         # 第二個寫在外側、第一個寫在內側，不要蓋到對方
        at, off = ((y[j], x[j]), (6 * away, 0)) if swapped else ((x[j], y[j]), (0, 6 * away))
        ax.annotate(SHORT[k], at, xytext=off, textcoords="offset points", ha="center" if not swapped else "left" if away > 0 else "right", va="center" if swapped else "bottom" if away > 0 else "top",
                    fontsize=8.5, color="white", path_effects=[withStroke(linewidth=1.8, foreground="0.15")], gid="nohover")


def first_d(q):
    """分得出兩種的磁場，第一個 Ic 在 dV/dI 上的位置；其他磁場 = NaN。"""
    n = len(q["B"])
    return np.where(q["two"], q["other_d"] if q["use"] == 2 else q["d"], np.nan) if has(q) else np.full(n, np.nan)


def spans(B, on, gap=2):
    """連在一起的那幾段磁場 → [(從, 到)…]（中間只缺一兩個磁場的算同一段）。"""
    o = np.argsort(B, kind="stable")
    i = np.flatnonzero(np.asarray(on, bool)[o])
    return [(float(B[o][g[0]]), float(B[o][g[-1]])) for g in np.split(i, np.flatnonzero(np.diff(i) > gap + 1) + 1)] if len(i) else []


# ---------------------------------------------------------------- 說
def _height(q):
    """小台階通常跳多高（V）。"""
    h = [s["h"][np.isfinite(s["h"])] for s in q["small"]] + [np.asarray(q["up_v"])[q["two"] & (np.asarray(q["up_v"]) < TINY * np.asarray(q["up_top"]))]]
    return float(np.nanmedian(np.concatenate(h))) if sum(map(len, h)) else np.nan


def _size(q, h=None):
    """小台階有多高（h：量得比較準的，shape_of）、是主要那一跳的幾 %。"""
    v, big = h or _height(q), float(np.nanmedian(np.asarray(q["up_top"])[q["two"]]))
    return (f"{v * 1e6:.2g} μV" if v < 1e-3 else f"{v * 1e3:.2g} mV") + (f"，主要那一跳的 {100 * v / big:.2g} %" if big > 0 else "")


def _n(x):
    return f"{x:.3g}".replace("-", "−")


def _like_bulk(parts):
    """第二個 Ic 幾乎不隨磁場變、第一個變很多 → 一行：比較像 bulk 和接面（推測），完整的比較在哪一頁。"""
    got = []
    for q in parts:
        if shown(q):
            y = np.where(np.isfinite(q["v"]), q["v"], np.where(q["two"], np.nan, q["d"]))
            z = other(q, y, "v")
            one, two = (z, y) if q["use"] == 2 else (y, z)
            wide = [float(np.ptp(np.percentile(w, (5, 95))) / np.median(w)) if len(w) >= SS.FEW else np.nan for w in (one[np.isfinite(one)], two[q["two"] & np.isfinite(two)])]
            got.append(wide)
    a, b = np.nanmedian(np.array(got), axis=0) if got else (np.nan, np.nan)
    if not (b < 0.2 and a > 2.5 * b):
        return []
    return [f"  第二個對磁場只變 {100 * b:.0f} %，第一個變 {100 * a:.0f} %：比較像第二個是超導本身（bulk）的、第一個是接面的（推測）。兩個一起比：「接面和 bulk」那一頁"]


def shape_of(q):
    """第一步是一格跳上去，還是慢慢抬起來 → SS.shape 的結果（算過的直接拿）。"""
    from ._common import _cached, _fingerprint
    from .ic_trace import _FOUND
    if q.get("lock") or not has(q):
        return None
    y = np.where(np.isfinite(q["v"]), q["v"], np.nan)
    z = other(q, y, "v")
    one, two = (z, y) if q["use"] == 2 else (y, z)
    by = q.get("i0", 0.0)                                                    # 扣掉電流零點的移回去：和量的時候的電流格子對
    one, two, g = np.where(q["two"], one - by, np.nan), np.where(q["two"], two - by, np.nan), q["g"] - by
    return _cached(("shape", _fingerprint(g, q["B"], q["V"]), _fingerprint(np.nan_to_num(one), np.nan_to_num(two))), lambda: (SS.shape(g, q["V"] - q["Rs"] * g, one, two, q["noise"]),), _FOUND, 300)[0]


def words(parts, fs, unit, ss, bu, brief=False):
    """文字結果：哪幾筆有兩種 Ic、在哪一段磁場、各是多少，現在用哪一個。"""
    out = []
    for q in parts:
        if not has(q):
            continue
        two = q["two"]
        lines = {q["use"] or 1: q["v"], 1 if q["use"] == 2 else 2: q["other_v"]}
        rng = {k: f"{_n(np.nanmin(y[two]) / fs)} ~ {_n(np.nanmax(y[two]) / fs)}" for k, y in lines.items() if np.isfinite(y[two]).any()}
        where = spans(q["B"], two)
        at = "、".join(f"{_n(a / ss)} ~ {_n(b / ss)}" if b > a else _n(a / ss) for a, b in where[:3]) + (" …" if len(where) > 3 else "")
        blank, form = int((two & ~np.isfinite(lines[1])).sum()), shape_of(q) if not brief and len(parts) <= 4 else None
        if not shown(q):                                                     # 第二個不隨磁場變：一行說它在哪裡，沒有畫（v2.208.0）
            out.append(f"run {q['run']}（{'I⁺' if q['side'] > 0 else 'I⁻'}）{at} {bu} 先跳一小步（{_size(q, form['h'] if form and form['h'] > 4 * form['dh'] else None)}），Ic 用這裡的 {rng.get(1, '—')} {unit}；"
                       f"之後主要那一跳停在 {'、'.join(_n(x / fs) for x, _k in fixed(q))} {unit}、不隨磁場變{lead(q)}，沒有畫"
                       + (f"；有 {blank} 個磁場沒看到這一小步（太弱，或那一次沒有先跳），空著" if blank else ""))
            out += [f"  {t}" for t in [SS.shape_words(form, fs, unit)] if t]
            continue
        out.append(f"run {q['run']}（{'I⁺' if q['side'] > 0 else 'I⁻'}）有兩種 Ic：{at} {bu} 會先跳一小步（{_size(q, form['h'] if form and form['h'] > 4 * form['dh'] else None)}）再整個跳上去。"
                   + "、".join(f"{SHORT[k]} {rng[k]} {unit}" for k in (1, 2) if k in rng) + ("" if two.all() else "；其他磁場兩個合在一起，只有一條")
                   + (f"；有 {blank} 個磁場沒看到這一小步（太弱，或那一次沒有先跳），第一個空著" if blank else ""))
        out += [f"  {t}" for t in [SS.shape_words(form, fs, unit)] if t]
    if out:
        out += _like_bulk(parts)
    if out and not brief and not any(shown(q) for q in parts):
        out.append("  要看主要那一跳：參數「用哪一個 Ic」選「第二個」；和接面一起比：「接面和 bulk」那一頁。小台階：前後三個磁場、一半以上在差不多的電流也有才算，只有自己有的是跳點")
    elif out and not brief:
        k = 2 if next(q for q in parts if has(q))["use"] == 2 else 1
        out.append(f"  現在用{NAME[k]}來算，另一個是細點線；換：圖上方「改用{SHORT[3 - k]} 來算」。小台階：前後三個磁場、一半以上在差不多的電流也有才算，只有自己有的是跳點")
    return out


def note(m, p, run=None, page=0):
    """其他要找 Ic 的頁面（Ic vs B、J(x)、多筆疊圖、正負對折 2D、描出 Ic 邊界）：這張有兩種 Ic → [一行：這裡是哪一種、怎麼換]；沒有 → []。
    page：這一頁固定畫哪一種（描邊 = 2）；0 = 照參數「用哪一個 Ic」。"""
    from ._common import fmt_current
    from .ic_trace import item_parts
    if m.mode != "current_bias" or m.fast.unit != "A" or m.slow.unit != "T":
        return []
    parts = [q for q in item_parts(m, {} if page else p, 1.0, run) if has(q)]
    if not parts:
        return []
    k = page or (2 if parts[0]["use"] == 2 else 1)
    if all(fixed(q) for q in parts):                                         # 主要那一跳不隨磁場變（v2.208.0）
        at, n = "、".join(dict.fromkeys(fmt_current(x) for q in parts for x, _k in fixed(q))), sum(int(q["two"].sum()) for q in parts)
        return [f"{n} 個磁場會先跳一小步（{_size(parts[0])}），這裡用的是第一個 Ic（這一步）；之後主要那一跳停在 {at}、不隨磁場變{lead(parts[0])}，沒有拿來用" if k == 1 else
                f"有兩種 Ic：{n} 個磁場會先跳一小步（{_size(parts[0])}）。這裡用的是第二個 Ic（主要那一跳），停在 {at}、不隨磁場變{lead(parts[0])}；會隨磁場變的是先跳的那一步："
                + ("「描出隨磁場變的 Ic」" if page else "參數「用哪一個 Ic」選第一個")]
    how = "最先跳的那一種看「描出隨磁場變的 Ic」" if page else f"換成{SHORT[3 - k]}：參數「用哪一個 Ic」"
    return [f"有兩種 Ic：{sum(int(q['two'].sum()) for q in parts)} 個磁場會先跳一小步（{_size(parts[0])}）再整個跳上去。這裡用的是{NAME[k]}，{how}"]


def behind_lockin(items, p):
    """選的通道是 lock-in、同一筆也有直流電壓（v2.219.0）：直流看得到先跳的那一小步，lock-in 看不到的 → dict(ids, n 幾個磁場, size, channel)；其他 → None。
    lock-in 量的是 dV/dI，幾 μV 的一小步只剩很小的一個峰、埋在雜訊裡 → 每個磁場的 Ic 都變成主要那一跳：編的一對，I⁺ + I⁻ 最大真的 −38.7，寫 −14.1 μA，一個字都沒有提。"""
    import copy
    from ..core.beside import Joined, ids_of, members
    from .ic_trace import item_parts
    if which(p) != 1:
        return None

    def dc(it):
        if isinstance(it, Joined):
            return it.each(dc)
        new = copy.copy(it)
        if "_it" in it.__dict__:                                              # 只留往外掃的那一半、補過點的那幾種
            new.__dict__.update(_it=dc(it._it), **{k: {} for k in ("_made",) if k in it.__dict__})
        else:
            new.volt, new._proc = True, {}                                    # registry.Item.measured：同一筆的直流通道
        return new
    ids, n, size, channel = [], 0, "", ""
    for it in items:
        first = members(it)[0]
        name = first._dc_of(first._chosen()) if hasattr(first, "_dc_of") and not getattr(first, "volt", False) else None
        if not name:
            continue
        m = it.map2d()
        if m.mode != "current_bias" or m.fast.unit != "A" or m.slow.unit != "T" or any(has(q) for q in item_parts(m, p, 1.0, it.run_id)):
            continue
        same = [q for q in item_parts(dc(it).map2d(), p, 1.0, it.run_id) if has(q)]
        if same:
            ids += ids_of(it)
            n, size, channel = n + sum(int(q["two"].sum()) for q in same), size or _size(same[0]), name
    return dict(ids=ids, n=n, size=size, channel=channel) if ids else None


def lockin_words(got):
    """→ (一行 ⚠, 圖上方的按鈕)。"""
    from ..core.brief import brief
    who = f"run {'、'.join(map(str, got['ids'][:6]))}{' …' if len(got['ids']) > 6 else ''}"
    line = brief(f"⚠ 現在看的是 lock-in：{who} 有 {got['n']} 個磁場會先跳一小步（{got['size']}），{got['channel']} 的電壓看得到、lock-in 看不到，這裡的 Ic 都是之後主要那一跳。要看第一個 Ic：按圖上方「改用 {got['channel']} 的電壓」",
                 "lock-in 看不到先跳的那一小步")
    return line, (f"改用 {got['channel']} 的電壓", lambda app: app.set_channel(got["channel"]))


def _least(q):
    """這一張最小看得到多高的小台階（V）。"""
    main = np.fmin(q["v"], q["d"])
    end = np.where(np.isfinite(main), np.searchsorted(q["g"], np.where(np.isfinite(main), main, 0.0)), len(q["g"]))
    return SS.least(q["V"] - q["Rs"] * q["g"], q["noise"], end)


def uneven(a, b):
    """一對的 I⁺、I⁻：一邊有小台階，另一邊雜訊太大、這麼小的看不到 → 一行警告（第一個 Ic 一邊是小台階、一邊是主要那一跳，ΔI 會是假的）；沒問題 → ""。
    磁場、電流一起反過來要一樣，所以另一邊的小台階應該在反過來的磁場。"""
    if a is None or b is None or has(a) == has(b):
        return ""
    s, t = (a, b) if has(a) else (b, a)
    if s.get("use") != 1 or t.get("lock") or not t.get("noise", 0) > 0:
        return ""
    B = -s["B"][s["two"]]
    if np.mean((B >= t["B"].min()) & (B <= t["B"].max())) < 0.5:            # 另一張沒掃到那一段：不能說看不到
        return ""
    h, least = _height(s), _least(t)
    if not h < 1.2 * least:
        return ""
    say = lambda q: f"run {q['run']}（{'I⁺' if q['side'] > 0 else 'I⁻'}）"      # noqa: E731
    return (f"⚠ {say(s)}看得到先跳的小台階（{h * 1e6:.2g} μV），{say(t)}的雜訊比較大，{least * 1e6:.2g} μV 以下的看不到："
            f"有小台階的那段磁場，兩邊用的可能不是同一種 Ic。要比就按「改用{SHORT[2]} 來算」")


ENOUGH = 0.6             # 看得到的下限要小到台階高的六成，才描得到八成五以上的磁場（編的雜訊、台階高各試一輪量的）


def _times(least, h):
    """這張看得到的下限（V）、台階多高（V）→ 雜訊要平均幾次（雜訊 ∝ 1/√N）。"""
    return int(np.ceil((least / (ENOUGH * h)) ** 2 - 1e-9))


def average_plan(parts, fs, unit, ss, bu, most=3):
    """第一個 Ic 看不到的地方 → 量測建議（v2.206.0，使用者 2026-12-30「1-13」第 9 項）：哪段磁場、電流掃到哪裡、每一點要平均幾次。
    只有別的地方（反過來的磁場、旁邊的溫度、同一張其他磁場）看得到，才知道那裡該有、有多高；看得到的下限已經夠小的 = 真的沒有，不叫人再量。"""
    from ._common import near_T
    seen, out = [q for q in parts if has(q) and _height(q) > 0], []
    for q in parts:
        if q.get("lock") or not q.get("noise", 0) > 0 or not len(q["B"]):
            continue
        two = np.asarray(q["two"], bool)
        if has(q):
            one = other(q, q["v"], "v") if q["use"] == 2 else np.asarray(q["v"], float)
            on, ref, B, first = two & ~np.isfinite(one), q, q["B"], one
            o = np.argsort(B, kind="stable")
            e = np.flatnonzero(np.diff(np.r_[0, on[o].astype(int), 0]))
            if on.sum() < max(FEW_FIELDS, 0.3 * two.sum()) and max(e[1::2] - e[::2], default=0) < FEW_FIELDS:      # 零星幾個磁場沒看到：旁邊的都有，不用補
                continue
        else:
            pool = [s for s in seen if s["side"] != q["side"] and near_T(s["it"].T, q["it"].T, 0.03)] or [s for s in seen if s["side"] == q["side"] and s["it"].T is not None and q["it"].T is not None]
            if not pool:
                continue
            ref = min(pool, key=lambda s: abs((s["it"].T or 0) - (q["it"].T or 0)))
            turn = -1 if ref["side"] != q["side"] else 1                     # 電流、磁場一起反過來
            B, first = turn * np.asarray(ref["B"], float), other(ref, ref["v"], "v") if ref["use"] == 2 else np.asarray(ref["v"], float)
            on = np.asarray(ref["two"], bool) & (B >= q["B"].min()) & (B <= q["B"].max())
            if on.sum() < FEW_FIELDS:
                continue
        h, least = _height(ref), _least(q)
        n = max(_times(least, h), 2 if has(q) else 1)
        if n < 2 or not np.isfinite(first[np.asarray(ref["two"], bool)]).any():
            continue
        zone_, top = [z for z in spans(B, on) if z[1] > z[0]] or spans(B, on), 1.12 * float(np.nanmax(first[np.asarray(ref["two"], bool)]))
        at = "、".join(f"{_n(a / ss)} ~ {_n(b / ss)}" for a, b in zone_[:2]) + (" …" if len(zone_) > 2 else "")
        cost = float(getattr(q["it"].info, "duration_s", 0) or 0) * on.sum() / len(ref["B"]) * min(top / q["g"][-1], 1.0) * n / 60
        why = "太弱沒看到" if has(q) else f"看不到（run {ref['run']} 看得到，{h * 1e6:.2g} μV 高）"
        out.append((n, f"第一個 Ic 在 run {q['run']}（{'I⁺' if q['side'] > 0 else 'I⁻'}）的 {at} {bu} {why}：這張 {least * 1e6:.2g} μV 以下的台階看不到。那一段磁場補掃，電流從 0 掃到 {_n(top / fs)} {unit} 就好（不用到主要那一跳），"
                    f"每一點多量 {n} 倍的時間（NPLC 或 lock-in 的時間常數 × {n}）" + (f"，大約 {cost:.0f} 分鐘" if cost >= 1 else "")
                    + (f"；或同樣的掃描量 {n} 張，一起選起來按「把重掃的平均起來」" if n <= 6 else "")
                    + ("。要平均三十次以上，不划算：先把雜訊降下來（接地、濾波、換小一點的電壓量程）" if n > 30 else "")))
    return [t for _n_, t in sorted(out)[:most]]


FEW_FIELDS = 6


def on_map(it, v):
    """「看圖」那兩頁的「＋ 加畫：Ic 的線」：第一個、第二個 Ic → ([(磁場, 電流, 第幾個)…]（畫面上的單位）, {第幾條掃描: [(電流, 字)…]}, 幾行字)。
    描法和「描出隨磁場變的 Ic」的預設一樣；不是給電流量電壓的磁場掃描 → ([], {}, [])。"""
    from ..core.evenout import grained
    from ..core.registry import sharp
    from .ic_trace import item_parts
    m = grained(sharp(it)).map2d()                                         # 只細量 Ic 附近的：補的點不要被當成先跳的小台階（和描線那一頁一樣；v2.224.0）
    if m.mode != "current_bias" or m.fast.unit != "A" or m.slow.unit != "T":
        return [], {}, []
    fs, unit = v.f_scale or 1.0, v.f_label.partition(" (")[2].rstrip(")")
    ss, bu = v.s_scale or 1.0, v.s_label.partition(" (")[2].rstrip(")")
    S, lines, tags = np.nanmedian(np.asarray(v.S, float), axis=1), [], {}
    parts = [dict(q, run=it.run_id) for q in item_parts(m, {}, 1.0, it.run_id)]
    for q in parts:
        x = S[q["idx"]]                                                    # 同一邊的兩條用同一份磁場（tell 靠它認是不是同一對）
        for k, y in ((1, np.where(np.isfinite(q["v"]), q["v"], q["d"])), (2, q["other_v"])):
            y = q["side"] * y / fs
            if not np.isfinite(y).any() or k == 2 and not shown(q):
                continue
            lines.append((x, y, k))
            for j in np.flatnonzero(np.isfinite(y)):
                name = "Ic" if not q["two"][j] or not shown(q) else SHORT[k]
                tags.setdefault(int(q["idx"][j]), []).append((float(y[j]), f"{name} {y[j]:.4g} {unit}".replace("-", "−")))
    more, say = others(m, lines, fs, unit)
    for y, nth in more:
        lines.append((S, y, 3 + nth))                                      # 正、負兩邊的第幾個用同一個顏色
        for j in np.flatnonzero(np.isfinite(y)):
            tags.setdefault(int(j), []).append((float(y[j]), f"{y[j]:.4g} {unit}".replace("-", "−")))
    return lines, tags, say + (words(parts, fs, unit, ss, bu, brief=True) or ["Ic 的線：只有一種 Ic（主要跳上去之前沒有看到先跳的小台階）"])


def others(m, lines, fs, unit):
    """Ic 以外的每一個 peak（v2.224.0，`core/peaks`）→ ([(每一條掃描的電流, 這一邊的第幾個)…]（畫面上的單位）, 幾行字：一共幾個、各在哪裡、隨磁場動多少)。"""
    from ..core import peaks as PK
    from .ic_trace import is_slope
    out, say = [], []
    for side, found in PK.of_map(m, slope=is_slope(m)).items():
        mine = [(x, y, k) for x, y, k in lines if np.nanmedian(np.sign(y)) == side]
        names = []                                                           # [哪一條 Ic（不是 = ""）, 最小, 最大, 一格多寬, 看得到的磁場幾成]
        for t in found:
            at, name = side * t["at"] / fs, ""
            for x, y, k in mine:                                            # 和描出來的 Ic 是同一條：不重畫
                y = at_rows(m, x, y)
                both = np.isfinite(y) & np.isfinite(at)
                if both.sum() >= 3 and np.nanmedian(np.abs(y - at)[both]) < max(0.04 * np.nanmedian(np.abs(at)), 1.6 * np.nanmedian(t["wide"]) / fs):
                    name = SHORT[k] if len(mine) > 1 else "Ic"
            lo, hi, one, seen = np.nanmin(np.abs(at)), np.nanmax(np.abs(at)), np.nanmedian(t["wide"]) / fs, np.isfinite(at).mean()
            same = next((n for n in names if name and n[0] == name), None)
            if same is not None:                                             # 干涉紋：Ic 變很小的磁場斷開，一瓣一瓣的還是同一條
                same[1:] = [min(same[1], lo), max(same[2], hi), max(same[3], one), same[4] + seen]
                continue
            if not name:
                out.append((at, len([n for n in names if not n[0]])))
            names.append([name, lo, hi, one, seen])
        if not names:
            continue
        names.sort(key=lambda n: n[1] + n[2])
        move = [hi - lo > max(2.2 * one, 0.03 * 0.5 * (lo + hi)) for _n, lo, hi, one, _s in names]
        which = ("" if move[0] else "幾乎不") + "隨磁場動" if len(move) == 1 else "都隨磁場動" if all(move) else "都幾乎不隨磁場動" if not any(move) else f"隨磁場動的是第 {'、'.join(str(k + 1) for k, q in enumerate(move) if q)} 個"
        sign = "" if side > 0 else "−"
        some = f"有 {len(names)} 個" if any(n[0] for n in names) or not mine else f"除了 Ic，還有 {len(names)} 個"
        say.append(f"{'I > 0' if side > 0 else 'I < 0'} {some} peak：" + "、".join(
            (f"{sign}{lo:.3g} ~ {sign}{hi:.3g}" if f"{lo:.3g}" != f"{hi:.3g}" else f"{sign}{lo:.3g}") + (f"（{'，'.join(x for x in (name, f'{100 * seen:.0f} % 的磁場看得到' if seen < 0.9 and not name else '') if x)}）" if name or seen < 0.9 else "")
            for name, lo, hi, _one, seen in names) + f" {unit}；{which}")
    return out, say


def at_rows(m, x, y):
    """一條線 (磁場, 電流) → 每一條掃描的電流；那條沒有 → NaN。"""
    with np.errstate(all="ignore"):
        B = np.nanmedian(np.asarray(m.slow.values, float), axis=1)
    out = np.full(len(B), np.nan)
    if len(x) == len(B):
        return np.asarray(y, float)
    scale = np.nanmax(np.abs(x)) / max(np.nanmax(np.abs(B)), 1e-300)
    u = 10.0 ** np.round(np.log10(scale)) if np.isfinite(scale) and scale > 0 else 1.0      # 畫面上的單位（mT）
    for a, b in zip(x, y):
        j = int(np.nanargmin(np.abs(B * u - a)))
        out[j] = b
    return out
