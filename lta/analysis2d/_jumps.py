"""Ic 對磁場的跳點：一格就換一個高度、而且之後就停在新的高度（不是單獨一個突出的點，也不是很陡的坡）（v2.187.0，使用者 2026-12-28）。

ΔI = I⁺ − I⁻ 是兩張分開量的圖相減：I⁺ 在一個磁場跳、I⁻ 在另一個磁場跳，中間那段 ΔI 就整塊高（低）一截。
那一截是樣品的還是剛好跳的位置不一樣，看跳點正負對不對稱：
  · 時間反轉要求 I⁺(B₀ + b) = |I⁻|(B₀ − b)。I⁺ 在 b 變大 → |I⁻| 要在對面變小、差不多大。
  · 對得上：兩張分開量的都在同樣的地方跳，不是隨機的。對不上：比較像磁通隨機跳動，那一截不能當成物理。
  · 跳點多的時候隨便一個中心也會碰巧對到幾個：把中心移到別的地方再對，看碰巧對到這麼多的機會有多大。
"""
from __future__ import annotations

from math import comb

import numpy as np

SIDE = 5                 # 跳的兩邊各看幾點
LEAST = 0.06             # 至少是最大值的幾成
SURE = 0.05              # 碰巧對到這麼多的機會，小於這個才說對稱


def find(B, y, step=0.0):
    """→ [(磁場, 大小的變化)…]，照磁場排。y = Ic 的大小（A，描不到 = NaN）；step = 一格電流。"""
    ok = np.isfinite(y)
    b, v = np.asarray(B, float)[ok], np.asarray(y, float)[ok]
    o = np.argsort(b, kind="stable")
    b, v = b[o], v[o]
    n = len(v)
    if n < 2 * SIDE + 2:
        return []
    sway = 1.4826 * float(np.median(np.abs(np.diff(v, 2)))) / np.sqrt(6)        # 點和點之間的跳動（彎曲、坡度不算）
    need = max(LEAST * float(np.max(v)), 4.0 * float(step), 7.0 * sway)
    out_, in_ = v[1:-1] - v[:-2], v[1:-1] - v[2:]
    lone = 1 + np.flatnonzero((out_ * in_ > 0) & (np.minimum(np.abs(out_), np.abs(in_)) > 0.5 * need))      # 單獨突出的一點不是跳
    v = v.copy()
    v[lone] = (v[lone - 1] + v[lone + 1]) / 2
    dv, x = np.diff(v), _places(b)                                            # x：磁場換成「第幾格」；間距不一樣的，疏的地方一格算好幾格（v2.208.0：以前坡上變疏的地方會說成跳點）
    r = np.diff(x)
    pad = np.pad(dv / r, SIDE, mode="edge")
    slope = np.median(np.stack([pad[k:k + len(dv)] for k in range(2 * SIDE + 1)]), axis=0)      # 每一格附近本來的坡度：跳在很陡的坡上也要看得到（v2.189.0，以前會漏）
    two = np.append(v[2:] - v[:-2] - slope[:-1] * (x[2:] - x[:-2]), dv[-1] - 2 * slope[-1])
    got = []
    for j in np.flatnonzero(np.maximum(np.abs(dv - slope * r), np.abs(two)) > 0.6 * need):      # 只看差得夠多的地方，其他的不用算
        for gap in (1, 2):                                                  # 中間卡到一點的也算
            lo, hi = v[j - SIDE + 1:j + 1], v[j + gap:j + gap + SIDE]
            if j < SIDE - 1 or len(hi) < SIDE:
                continue
            xl, xh, far = x[j - SIDE + 1:j + 1], x[j + gap:j + gap + SIDE], float(x[j + gap] - x[j])
            near = np.concatenate([np.diff(lo) / np.diff(xl), np.diff(hi) / np.diff(xh)])
            s = float(np.median(near))                                       # 兩邊本來的坡度
            mid = (x[j] + x[j + gap]) / 2
            left, right = lo - s * (xl - mid), hi - s * (xh - mid)
            d = float(np.median(right) - np.median(left))
            rough = max(float(np.median(np.abs(left - np.median(left)))), float(np.median(np.abs(right - np.median(right)))), 0.25 * float(step))
            one = float(v[j + gap] - v[j]) - s * far                         # 扣掉坡度之後，這一格真的跳多少
            if abs(d) > need and abs(one) > 8.5 * sway and abs(d) > 5.0 * rough and one * d > 0 and abs(one) > 0.6 * abs(d) and abs(one) > 4.0 * far * float(np.sort(np.abs(near - s))[-3]):      # 最後一條：比旁邊每一格偏離坡度的都大很多，陡坡的頭尾不算
                got.append((float(b[j] + b[j + gap]) / 2, d, int(j)))
                break
    keep = []
    for q in sorted(got, key=lambda q: -abs(q[1])):                          # 同一次跳會在旁邊幾格都看到：留最大的
        if all(abs(q[2] - r[2]) > SIDE - 1 for r in keep):
            keep.append(q)
    return sorted((x, d) for x, d, _j in keep)


def _places(b):
    """磁場 → 第幾格（一格 = 中間的間距）；間距都差不多的就是 0、1、2…。"""
    gap = float(np.median(np.diff(b)))
    if not gap > 0:
        return np.arange(len(b), dtype=float)
    r = np.diff(b) / gap
    return np.arange(len(b), dtype=float) if r.max() < 1.3 and r.min() > 0.7 else np.concatenate([[0.0], np.cumsum(np.maximum(r, 1e-3))])


def _pairs(up, down, c, tol):
    """I⁺ 的跳點和 |I⁻| 的跳點，以 c 反過來一個對一個：位置差 tol 以內、一個變大一個變小 → [(I⁺ 的, I⁻ 的)…]。"""
    all_ = sorted((abs(b[0] - (2 * c - a[0])), i, j) for i, a in enumerate(up) for j, b in enumerate(down) if a[1] * b[1] < 0 and abs(b[0] - (2 * c - a[0])) <= tol)
    ui, uj, out = set(), set(), []
    for _d, i, j in all_:
        if i not in ui and j not in uj:
            ui.add(i)
            uj.add(j)
            out.append((up[i], down[j]))
    return out


def mirrored(up, down, c, lo, hi, dB):
    """跳點正負對不對稱 → dict(kind = "same" 對得上／"apart" 對不上／"?" 太少看不出來, pairs, n = 對面有量到的有幾個, luck = 碰巧的機會)。"""
    if not np.isfinite(c):
        return dict(kind="?", pairs=[], n=0, luck=np.nan)
    tol = max(2.5 * dB, 0.03 * (hi - lo))
    seen = lambda q, x: sum(1 for a in q if lo <= 2 * x - a[0] <= hi)      # noqa: E731  對面沒量到的不算
    half = 6                                                                 # 中心是疊出來的，會差一點：左右 tol 以內最合的算（v2.189.0）；別的地方也給一樣的餘地再比碰巧的機會
    xs = c + tol / half * np.arange(-(m := int(0.25 * (hi - lo) / tol * half) + half), m + 1)
    hits = np.array([len(_pairs(up, down, x, tol)) for x in xs])
    rates = 2 * hits / np.maximum([seen(up, x) + seen(down, x) for x in xs], 1)
    here = max(range(m - half, m + half + 1), key=lambda k: (hits[k], rates[k], -abs(k - m)))
    c = float(xs[here])
    pairs, n, rate = _pairs(up, down, c, tol), seen(up, c) + seen(down, c), float(rates[here])
    by_luck = [rates[k - half:k + half + 1].max() for k in range(half, len(xs) - half) if abs(k - m) > 3 * half]
    luck = float(np.mean(np.array(by_luck) >= rate)) if by_luck else 1.0
    kind = "same" if len(pairs) >= 3 and rate >= 0.7 and luck <= SURE else "apart" if n >= 6 and rate < 0.35 else "?"
    return dict(kind=kind, pairs=pairs, n=n, luck=luck)


def blocks(up, down, lo, hi):
    """ΔI 整塊高（低）一截的地方：一頭是 I⁺ 跳、另一頭是 I⁻ 跳回來、大小差不到兩倍 → [(從, 到, 高多少, 左邊是誰, 右邊是誰)…]，大的先。"""
    q = sorted([(x, d, "I⁺") for x, d in up] + [(x, d, "I⁻") for x, d in down])
    out = []
    for (a, da, wa), (b, db, wb) in zip(q, q[1:]):
        if wa != wb and da * db < 0 and 0.5 <= abs(da / db) <= 2.0 and b - a <= 0.2 * (hi - lo):
            out.append((a, b, float(np.sign(da)) * (abs(da) + abs(db)) / 2, wa, wb))
    return sorted(out, key=lambda t: -abs(t[2]))


# ---------------------------------------------------------------- 重掃的同一段（v2.188.0）
def _same(a, b, move, near, times=2.5):
    """同一邊電流、量兩次的跳點，b 整組扣掉 move 之後一個對一個：變大對變大、大小差不到 times 倍、位置差 near 以內。"""
    q = sorted((abs(y[0] - move - x[0]), i, j) for i, x in enumerate(a) for j, y in enumerate(b)
               if x[1] * y[1] > 0 and 1.0 / times <= abs(x[1] / y[1]) <= times and abs(y[0] - move - x[0]) <= near)
    ui, uj, out = set(), set(), []
    for _d, i, j in q:
        if i not in ui and j not in uj:
            ui.add(i)
            uj.add(j)
            out.append((a[i], b[j]))
    return sorted(out)


def _luck(k, n, m, near, span):
    """跳點位置隨便亂放，n 個裡碰巧有 k 個以上在另一張 m 個的附近（方向也要對）的機會。"""
    p = 1.0 - (1.0 - min(near / max(span, 1e-30), 1.0)) ** m                  # 左右各 near、方向一半一半
    return float(sum(comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(max(k, 0), n + 1)))


SPIKE = 0.2              # 單獨突出：至少差到最大值的幾成


def off_line(y):
    """每一點離旁邊（左右各三點的中位數，自己不算）多遠；描不到 = 0。"""
    y = np.asarray(y, float)
    pad = np.concatenate([np.full(3, np.nan), y, np.full(3, np.nan)])
    w = np.delete(np.lib.stride_tricks.sliding_window_view(pad, 7), 3, axis=1) if len(y) else np.empty((0, 6))
    w = np.sort(w, axis=1)                                                   # NaN 排在最後面：前面 m 個的中位數
    m = np.isfinite(w).sum(axis=1)
    row = np.arange(len(w))
    near = np.where(m >= 2, (w[row, np.maximum(m - 1, 0) // 2] + w[row, np.minimum(m // 2, 5)]) / 2, np.nan) if len(w) else np.empty(0)
    return np.nan_to_num(np.abs(y - near))


def spikes(y, step=0.0):
    """單獨突出的點（v2.193.0，使用者 2026-12-29）：只有一、兩個磁場掉下去（衝上去），前後都在原來的高度。
    → [(第幾點, 旁邊的高度)…]。換高度之後就停在那裡的是跳點（`find`），不算；要很明顯才列：差到最大值兩成、旁邊高度的四成、電流四格、平常跳動的十倍。"""
    k = np.flatnonzero(np.isfinite(y))
    v = np.asarray(y, float)[k]
    n = len(v)
    if n < 2 * SIDE + 2:
        return []
    sway = 1.4826 * float(np.median(np.abs(np.diff(v, 2)))) / np.sqrt(6)
    need, got, i = max(SPIKE * float(np.max(v)), 4.0 * float(step), 10.0 * sway), [], 1
    far = off_line(v) > 0.8 * need                                           # 只看離旁邊夠遠的，其他的不用一點一點算
    while i < n - 1:
        if not far[i]:
            i += 1
            continue
        hit = 0
        for wide in (1, 2):
            if i + wide >= n:
                break
            left, right = v[max(i - 3, 0):i], v[i + wide:i + wide + 3]
            a, b = float(np.median(left)), float(np.median(right))
            base, mid = (a + b) / 2, v[i:i + wide]
            off = mid - base
            if (off > 0).all() != (off < 0).all() and np.abs(off).min() > max(need, 0.4 * abs(base)) and abs(a - b) < 0.35 * np.abs(off).min():
                got += [(int(k[j]), base) for j in range(i, i + wide)]
                hit = wide
                break
        i += hit or 1
    return got


TURN = 10                # 看前後幾個磁場有沒有一樣高的


def in_turns(y, found, step=0.0):
    """spikes() 找到的點，哪幾個是「兩種高度輪流出現」的（v2.209.0）：前後 TURN 個磁場裡，還有三個以上也是這個高度（差一成以內）→ (真的單獨突出的, 輪流的)，都是 [(第幾點, 旁邊的高度)…]。
    兩種狀態換來換去的那幾個磁場，每一點都是真的，不能叫人刪掉。隨機提早跳、描錯的高度每次不一樣，不會湊到三個。"""
    y, one, turn = np.asarray(y, float), [], []
    for j, base in found:
        lo = max(j - TURN, 0)
        near = np.delete(y[lo:j + TURN + 1], j - lo)
        same = int((np.abs(near - y[j]) <= max(4.0 * float(step), 0.1 * abs(y[j]))).sum())
        (turn if same >= 3 and y[j] > 0 else one).append((j, base))
    return one, turn


def again(a, b, lo, hi, dB, moved=None):
    """同一段磁場量兩次，跳點有沒有跳在同樣的地方。lo ~ hi = 兩張都看得到跳點的範圍；moved = 整條線移了多少（算得出來的話）。
    → dict(kind, pairs, n = (第一張幾個, 第二張幾個), by = 整組移多少, near)：
      "stay" 同樣的磁場／"with" 和整條線一起移（磁場零點的磁滯）／"shift" 跳點自己整組移／"apart" 對不上（每次不一樣）／"?" 太少。"""
    a, b = [q for q in a if lo <= q[0] <= hi], [q for q in b if lo <= q[0] <= hi]
    span, near = hi - lo, max(2.5 * dB, 0.01 * (hi - lo))
    n, m = len(a), len(b)
    out = dict(kind="?", pairs=[], n=(n, m), by=0.0, near=near)
    if not n or not m or not span > 0:
        return out
    few, more = min(n, m), max(n, m)

    def tried(move, free=0):
        q = _same(a, b, move, near)
        return q, len(q) / few, _luck(len(q) - free, few, more, near, span)
    ways = [("stay", 0.0, *tried(0.0))]
    if moved is not None and np.isfinite(moved) and abs(moved) > near:
        ways.append(("with", float(moved), *tried(float(moved))))
    good = [w for w in ways if w[3] >= 0.6 and w[4] <= SURE]
    maybe = []
    if not good and few >= 3:                                                # 自己找整組移多少：一個跳點用來定移多少，不算數
        reach = 0.15 * span
        free = [("shift", y[0] - x[0], *tried(y[0] - x[0], 1)) for x in a for y in b if x[1] * y[1] > 0 and near < abs(y[0] - x[0]) <= reach]
        maybe = [w for w in free if len(w[2]) >= 3 and w[3] >= 0.75]
        good = [w for w in maybe if w[4] <= SURE / 5]                          # 試了很多個移法：要更嚴
    if good:
        kind, by, pairs, _r, _l = max(good, key=lambda w: (len(w[2]), -abs(w[1])))
        gone = [y[0] - x[0] for x, y in pairs]
        return dict(out, kind=kind, pairs=pairs, by=0.0 if kind == "stay" else float(np.median(gone)))
    best = max(ways, key=lambda w: len(w[2]))
    return dict(out, pairs=best[2], kind="apart" if few >= 3 and best[3] < 0.35 and not maybe else "?")      # 像是整組移、但不夠確定：不能說是亂跳


def follow(sets, near):
    """好幾個溫度的跳點接起來（v2.189.0）：sets = [(溫度, 跳點)…] 照溫度排 → [[(溫度, 磁場, 大小)…]…]；和前一個溫度比，方向一樣、大小差不到 5 倍（溫度差很多時會縮小很多）、磁場差 near 以內才接。中間少一個溫度就斷開。"""
    chains, ends = [], {}
    for t, js in sets:
        now = {}
        last = [(c[-1][1], c[-1][2]) for c in ends.values()]
        keys = list(ends)
        linked = {id(y): keys[last.index(x)] for x, y in _same(last, js, 0.0, near, times=5.0)}
        for y in js:
            k = linked.get(id(y))
            if k is None or k in now:
                k = len(chains)
                chains.append([])
            chains[k].append((t, *y))
            now[k] = chains[k]
        ends = now
    return chains
