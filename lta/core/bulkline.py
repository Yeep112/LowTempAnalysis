"""接面的轉變、bulk 的轉變分開（v2.181.0，使用者 2026-12-28）。

一張 0 → I 的磁場掃描：接面的切換電流會隨磁場動；引線（bulk）自己的轉變幾乎不隨磁場動，常常有好幾條。
低溫時接面可以比 bulk 還高：那幾個磁場裡，電流過了 bulk 那條線還是零電壓，bulk 的線看不到（等接面一有電阻，兩個一起轉變）。
所以「六成的磁場都有這條線」要改成：**已經有電壓的磁場裡**六成以上都有，才不會因為圓頂很寬就認不出 bulk、
也不會把圓頂超出 bulk 的那一段當成碰到橫線而丟掉。

只用 numpy。電流一律是 A、由 0 往外（翻成正的）。
"""
from __future__ import annotations

import numpy as np

from . import ridge as RD

MOST = 4                 # 最多幾條 bulk
COARSE = 3               # 寬的轉變：幾格合成一格再看一次


def plateau(W, start=0):
    """|V − 每一列自己的零點|（零點 = 最前面幾點的中位數）。"""
    n0 = max(3, min(int(0.03 * W.shape[1]), 12))
    with np.errstate(all="ignore"):
        up = np.abs(W - np.nanmedian(W[:, start:start + n0], axis=1)[:, None])
    return np.where(np.isfinite(up), up, 0.0)


def live(up, noise, k=6.0):
    """每一列、每一格：從這裡往前看，已經確定有電壓了（連續三點超過 k × 雜訊的那一格以後）。"""
    hit = np.lib.stride_tricks.sliding_window_view(np.pad(up > k * noise, ((0, 0), (0, 2)), mode="edge"), 3, axis=1).all(axis=2)
    return np.maximum.accumulate(hit, axis=1)


def seen(up, noise, g, ga):
    """每一列、每一格（ga）：接面已經有電壓，而且離它自己的邊界夠遠（那裡的亮線不會是接面的）。"""
    step = float(np.median(np.diff(ga)))
    away = (_wide(len(ga)) + 3) * step                                     # bands() 會看左右 wide 格
    return live(up, noise)[:, np.clip(np.searchsorted(g, ga - away), 0, len(g) - 1)] & (ga > away)


def bands(score, on, share=0.6, high=2.0):
    """哪些電流是「不隨磁場動」的線：那裡已經有電壓的磁場（on）裡，六成以上在附近有明顯的峰。每一格 True / False（連同左右一格）。
    on 要扣掉剛離開零電壓的那幾格：接面自己的邊界不算。至少要有 5 個、一成的磁場可以看。"""
    n, m = score.shape
    out = np.zeros(m, bool)
    if n < 5 or m < 5:
        return out
    hit = (RD._wide_max(score, _wide(m)) >= high) & on
    many = on.sum(axis=0)
    out = (many >= max(5, int(np.ceil(0.1 * n)))) & (hit.sum(axis=0) >= share * np.maximum(many, 1))
    pad = np.pad(out, 1)
    return pad[:-2] | pad[1:-1] | pad[2:]


def own_tail(up, noise, g, a, b, k=6.0):
    """電流 a ~ b 那條「大部分磁場都一樣」的線，是接面自己停在那裡（側峰不會掉到 0），不是 bulk → True。
    分法：bulk 的線在「更小的電流就已經有電壓」的磁場也看得到；接面自己的，電流更小的時候每個磁場都還是零電壓，
    而且有些磁場（圓頂）過了那條線還是零電壓。全部的磁場都停在那裡 = 分不出來，照舊當成不隨磁場動的線。"""
    step = float(np.median(np.diff(g)))
    below, over = np.searchsorted(g, [a - 3 * step, b + 3 * step])
    if not noise > 0 or below < 3 or over >= len(g) - 3:
        return False
    on = live(up, noise, k)
    need = max(5, int(np.ceil(0.1 * len(up))))
    return int(on[:, below].sum()) < need and int((~on[:, over]).sum()) >= need


def _wide(m):
    return max(2, int(np.ceil(0.015 * m)))


def _around(up, g, ga, lo, hi):
    """電流 lo ~ hi 那條線的前面、後面（避開線自己的寬度）每個磁場的電壓 → (前, 後, 前面是第幾格)。"""
    m = len(ga)
    far = (_wide(m) + 3) * float(np.median(np.diff(ga)))
    a, b = (int(np.clip(np.searchsorted(g, x), 0, len(g) - 1)) for x in (lo - far, hi + far))
    return np.median(up[:, max(a - 2, 0):a + 1], axis=1), up[:, b], a


def first_rows(up, g, ga, lo, hi, small=0.2):
    """哪幾個磁場，電流 lo ~ hi 那條線就是第一次真的跳上去（跳之前的電壓不到跳完的兩成）。"""
    v, w, a = _around(up, g, ga, lo, hi)
    return (v < small * w) & (w > 0) if a >= 3 else np.zeros(len(up), bool)


def creeps(up, noise, rows, at, k=6.0):
    """這幾個磁場（rows）在第 at 格之前的電壓是「跳之前先慢慢抬起來一點點」，不是電阻很小的接面已經跳上去了 → True（v2.208.0；怎麼分：ridge.bend）。"""
    got = [x for x in (RD.bend(up[r, :at], noise, k) for r in np.flatnonzero(rows)) if x is not None]
    return float(np.median(got)) < 0.5 if len(got) >= 3 else True


def own_jump(W, up, noise, g, k=6.0):
    """每個磁場自己那一條 IV 就看得出「真的一下子跳上去」的地方，兩種圖要直接用它（v2.224.0）：
      creep：靠近 T_c，還沒跳之前電壓就先慢慢長出來（不是跳）。那個起點會隨磁場動，以前被當成 Ic（或先跳的第一個 Ic），真的那一跳反而被當成不隨磁場動的引線，線就上下換來換去；
      cut：跳上去再多量幾點就停的掃法（notebook 的 FAST、DO = 8）。上面什麼都沒有，Ic 又不太隨磁場變的話，以前整條當成引線、空著。
    → dict(rows = 哪幾個磁場用這個, at = 在哪裡跳（跳之前的最後一點）, start = 從多少電流開始慢慢長（沒有 = NaN）, pre = 跳之前多少電壓, kind)；不是這兩種 → None。

    怎麼確定那一跳是接面自己的、不是 bulk：大部分的磁場在它後面還有更大的一跳，或量到那裡就停了；而且跳之前的電壓很小、往回延伸不會經過原點
    （接面已經跳上去的是 V ≈ R_N·I，往回延伸會經過原點）。中間有一格就跳上去的小台階的磁場不動（那是真的先跳一步）。"""
    n, m = up.shape
    if not noise > 0 or n < 5 or m < 24:
        return None
    step, r, j = float(np.median(np.diff(g))), np.arange(n), np.arange(m)
    seen = np.isfinite(W)
    last = np.where(seen.any(axis=1), m - 1 - np.argmax(seen[:, ::-1], axis=1), 0)
    up = np.where(j > last[:, None], up[r, last][:, None], up)               # 後面沒有量的：停在最後一點，不是掉回 0
    two = np.zeros_like(up)
    two[:, :-2] = up[:, 2:] - up[:, :-2]                                     # 兩格裡面跳多少
    after = np.median(np.stack([np.pad(up, ((0, 0), (0, 5)), mode="edge")[:, x:x + m] for x in (2, 3, 4)]), axis=0)
    d1 = np.abs(np.diff(up, axis=1))
    calm, then = (np.median(np.lib.stride_tricks.sliding_window_view(np.pad(d1, ((0, 0), pad), mode="edge"), 8, axis=1)[:, :m], axis=2) for pad in ((8, 1), (0, 11)))      # 前面 8 格、後面 8 格，一格變多少
    then = np.pad(then[:, 3:], ((0, 0), (0, 3)), mode="edge")[:, :m]          # 跳完之後的那一段才算
    hit = (two > 0.5 * after) & (after > 2.2 * np.maximum(up, 0)) & (two > np.maximum(15 * noise, 6 * calm)) & (two > 4 * then) & (j >= 4)      # 後面也一樣陡的是斜率變了，不是跳
    at = np.where(hit.any(axis=1), np.argmax(hit, axis=1), -1)
    near = np.minimum(at + 1, m - 1)                                         # 跳的那一格可能在兩格的後半：移到跳之前的最後一點
    at = np.where((at >= 0) & (up[r, near] - up[r, np.maximum(at, 0)] < 0.3 * two[r, np.maximum(at, 0)]), near, at)
    has = at >= 0
    if has.sum() < 0.7 * n:
        return None
    i = np.flatnonzero(has)
    x = g[at[i]]
    h = np.maximum(two[i, np.maximum(at[i] - 1, 0)], two[i, at[i]])
    far = j > at[i][:, None] + 4
    bigger = np.where(far & (g > 1.15 * x[:, None]), two[i], 0.0).max(axis=1) > h
    stop = g[last[i]] < np.maximum(1.35 * x, x + 10 * step)
    cut = np.zeros(n, bool)
    cut[i] = stop & (last[i] < m - 1)                                        # 後面還有格子可是沒有量：自己停下來的
    above = np.zeros(n, bool)
    above[i] = bigger | stop
    if np.median(np.abs(np.diff(x))) > max(4 * step, 0.08 * float(np.median(x))):
        return None
    on = live(up, noise, k)
    start = np.where(on.any(axis=1), np.argmax(on, axis=1), m)
    early = has & (start < at - 3) & (g[np.minimum(start, m - 1)] < 0.94 * g[np.maximum(at, 0)])
    at_, pre = np.maximum(at, 0), np.array([float(np.median(up[q, max(at[q] - 2, 0):max(at[q], 0) + 1])) for q in r])
    jump = np.array([float(np.median(up[q, min(at[q] + 2, m - 1):at[q] + 5])) if has[q] else np.nan for q in r])
    slope = np.array([np.polyfit(g[max(at[q] - 6, 0):at[q] + 1], up[q, max(at[q] - 6, 0):at[q] + 1], 1)[0] if early[q] else np.nan for q in r])
    rows, bump = has.copy(), np.zeros(n, bool)
    for q in np.flatnonzero(early):                                          # 中間真的有一格跳上去的小台階：真的先跳一步，這個磁場照平常的
        d = np.abs(np.diff(W[q, :at[q] + 1]))
        if not np.isfinite(d).all() or len(d) < 13:
            continue
        side = np.median(np.lib.stride_tricks.sliding_window_view(np.pad(d, 7, mode="edge"), 5), axis=1)      # 前面 5 格、後面 5 格（隔一格）平常一格變多少
        calm_ = np.maximum(side[:len(d)], side[9:9 + len(d)])
        step_ = 1 + np.flatnonzero((d - calm_ > np.maximum(10 * noise, 3 * calm_))[1:-2])      # 斜率變了（後面也一樣陡）不是跳
        bump[q] = len(step_) > 0
        rows[q] = not any(np.median(up[q, x + 2:x + 5]) > 2.8 * np.median(up[q, max(x - 2, 0):x + 1]) + 12 * noise for x in step_)      # 慢慢長到一半多了一小格、沒有比原本的大多少：還是看真的那一跳（v2.225.0；和掃場 notebook 同一個標準）
    sure = early & ~bump if (early & ~bump).sum() >= max(4, 0.25 * n) else early      # 中間多一小格的磁場，形狀看不準：看其他的
    with np.errstate(all="ignore"):
        enough = 0.35 if np.percentile(x, 5) < 0.7 * np.median(x) else 0.15      # 有的磁場小很多：少數幾個「先有電壓」的多半是 Ic 比較小、已經跳上去的
        wide = [min(max(at[q] - 6, 0), int(np.searchsorted(g, 0.75 * g[at_[q]]))) for q in r]      # 長得很慢的：看長一點，不然斜率都是雜訊
        long_ = np.array([np.polyfit(g[wide[q]:at[q] + 1], up[q, wide[q]:at[q] + 1], 1)[0] if early[q] else np.nan for q in r])
        bent = np.fmin(pre / np.maximum(slope * g[at_], 1e-15), pre / np.maximum(long_ * 0.875 * g[at_], 1e-15)) if above.mean() < 0.6 else pre / np.maximum(slope * g[at_], 1e-15)      # 1 = 照 V = R·I 直直上去的（接面早就跳了）；越小 = 越彎（V 大約是 I 的 1／bent 次方）
        low = np.array([float(np.median(up[q, max(start[q] - 1, 0):start[q] + 2])) if early[q] else np.nan for q in r])
        half = np.array([float(np.median(up[q, max((start[q] + at[q]) // 2 - 1, 0):(start[q] + at[q]) // 2 + 2])) if early[q] else np.nan for q in r])
        hollow = np.nanmedian(((half - low) / np.maximum(pre - low, 1e-15))[sure]) <= 0.45 if early.any() else False      # 電流走到一半，電壓長不到一半：越來越快（慢慢長）；接面照 RSJ 跳上去的是先快後慢（一半以上）
        slow = early.sum() >= max(4, enough * n) and np.nanmedian((pre / jump)[sure]) <= 0.4 and np.nanmedian(bent[sure]) <= (0.6 if hollow else 0.45)
        slow = slow and (above[early].mean() >= 0.8 or early.sum() >= 0.5 * n and hollow and np.nanpercentile(bent[sure], 80) <= 0.65 and np.nanpercentile((pre / jump)[sure], 80) <= 0.4)      # 上面沒有更大的一跳（電流沒掃那麼遠）：每個磁場都彎得很清楚才算（v2.225.0）
    moves = np.mean(np.abs(x - np.median(x)) > max(0.05 * float(np.median(x)), 2.5 * step)) >= 0.08      # 有一段磁場會動：接面自己的；整條都不動的可能是引線，照舊空著
    only = not slow and moves and cut.mean() < 0.7 and has.sum() >= 0.9 * n and early.sum() < 0.1 * n      # 每個磁場都是從零電壓一下子跳上去：那就是 Ic，不隨磁場變也是（v2.225.0；以前當成引線、空著）。平常的找法空著的才用
    if above.mean() < 0.6 and not slow and not only:
        return None
    if early.sum() >= max(4, 0.15 * n) and not slow or not slow and not only and cut.mean() < 0.7:      # 跳之前已經有電阻、又不像慢慢長出來的：接面可能早就跳了，照平常的找法
        return None
    if rows.sum() < 0.6 * n:
        return None
    return dict(rows=rows, at=np.where(rows, g[at_], np.nan), start=np.where(rows & early, g[np.minimum(start, m - 1)], np.nan), pre=np.where(rows & early, pre, np.nan), kind="creep" if slow else "only" if only else "cut")


def own_top(score, up, noise, g, ga, lo, hi, high=2.0, share=0.35):
    """電流 lo ~ hi 那條「大部分磁場都一樣」的線，是接面自己的 Ic 停在那裡（圓頂的頂很平、磁場只掃到一邊），不是 bulk → True（v2.208.0）。
    分法：bulk 的線在「更小的電流就已經整個跳上去」的磁場也看得到（第二次轉變）；接面自己的，Ic 比較小的磁場到了那個電流什麼都沒有。
    跳上去之前先慢慢抬起來的一點點電壓不算跳上去（不到別的磁場的三成）。
    以前只看「六成的磁場都在那裡」：磁場從 −4 掃到 +6（中心在 0）就會把平的那一邊整段當成 bulk 拿掉，I⁺ + I⁻ 寫 +216，真的是 −251 μA，一個字都沒有提。
    幾乎沒有 Ic 比較小的磁場 → 分不出來，回傳 None。"""
    n, w = len(score), _wide(len(ga))
    v, after, below = _around(up, g, ga, lo, hi)
    if not noise > 0 or n < 5 or below < 3:
        return False
    sure = v > 6.0 * noise
    top = float(np.percentile(v[sure], 90)) if sure.any() else 0.0
    on = sure & (v > 0.3 * top)
    if on.sum() < max(4, int(np.ceil(0.08 * n))) or top < 0.2 * float(np.median(after)):
        return None
    hit = (score[:, max(int(np.searchsorted(ga, lo)) - w, 0):int(np.searchsorted(ga, hi, side="right")) + w] >= high).any(axis=1)
    return bool(hit[on].mean() < share)


def second(score, up, noise, g, ga, k=6.0, high=2.0):
    """有些磁場會先跳一小步，那幾個磁場裡第二次跳的地方，接不接得上隔壁磁場第一次跳的地方 → (每個磁場第一次有電壓的電流, 接得上的那條線在哪裡（沒有 = NaN）, 隔壁的磁場通常差多少)（v2.209.0）。
    從「第一次有電壓的電流」突然差很多的兩個隔壁磁場開始：電流小的那一個，在另一個跳的地方也有一個峰，就順著那個峰一個磁場一個磁場走下去。"""
    n, step = len(up), float(np.median(np.diff(ga)))
    on = live(up, noise, k)
    x = np.where(on.any(axis=1), g[np.argmax(on, axis=1)], np.nan)
    line, move = np.full(n, np.nan), np.abs(np.diff(x))
    if np.isfinite(move).sum() < 5:
        return x, line, step
    usual = max(float(np.nanmedian(move)), step)
    with np.errstate(invalid="ignore"):
        leap = move > np.maximum(0.1 * np.fmax(x[1:], x[:-1]), 3 * usual)
    for i in np.flatnonzero(leap):
        r, way = (i, -1) if x[i] < x[i + 1] else (i + 1, 1)
        calm = [move[j] for j in (np.arange(1, 6) * way + i) if 0 <= j < n - 1 and np.isfinite(move[j])]
        if move[i] < 3 * max(float(np.median(calm)) if calm else 0.0, step):      # 小的那一邊本來就一路動得這麼快：是慢慢靠近，不是突然換過去
            continue
        trail, h = [], r - way                                               # 另一邊（第一次跳就在這條線上）的幾個磁場：那裡怎麼動，這裡就接著怎麼動
        while 0 <= h < n and len(trail) < 7 and np.isfinite(x[h]) and (not trail or abs(x[h] - trail[0]) <= max(0.1 * trail[0], 3 * usual)):
            trail.insert(0, float(x[h]))
            h -= way
        tol, miss = max(4 * step, 3 * usual, 1.5 * float(np.median(np.abs(np.diff(trail)))) if len(trail) > 2 else 0.0), 0
        while 0 <= r < n and miss < 4 and x[r] < trail[-1] - max(4 * step, 1.5 * usual, 0.1 * trail[-1]):      # 走到第一次跳就在這條線上的磁場為止
            go = float(np.median(np.diff(trail[-6:]))) * (1 + miss) if len(trail) > 3 else 0.0
            far = np.minimum(np.abs(ga - trail[-1]), np.abs(ga - trail[-1] - go)) / (tol * (1 + 0.5 * miss))
            j = np.flatnonzero((far <= 1) & (score[r] >= high) & (ga > x[r] + 3 * step))
            if len(j):
                trail.append(float(ga[j[int(np.argmax(score[r, j] - far[j]))]]))
                line[r], miss = trail[-1], 0
            else:
                miss += 1
            r += way
    return x, line, usual


def own_step(two, lo, hi, step, wide=8):
    """電流 lo ~ hi 那條「大部分磁場都一樣」的線，是接面自己那條線比較平的一段，只是有幾個磁場在它之前還會先跳一小步，不是 bulk → True（v2.209.0）。two：second() 的結果。
    分法：bulk 的線，接面的 Ic 要慢慢靠近、穿過去才會到它的上面；先跳一小步的，是從很小的地方一下子跳到這條線的延長上，而且整條線（兩種磁場接起來）會隨磁場動。
    以前這種圖中間整段空著、或描到引線那條：編的 89 張有 30 張。"""
    x, line, usual = two
    on, near = np.isfinite(line), wide * step
    with np.errstate(invalid="ignore"):
        early = (x < lo - near) & ~on                                        # 到這條線之前就有電壓、又接不上的磁場
        whole = np.where(on, line, np.where(early, np.nan, x))
        inside = (whole >= lo - near) & (whole <= hi + near)

    def moves(y, cut=5):
        y = np.median(np.lib.stride_tricks.sliding_window_view(np.pad(y, 2, mode="edge"), 5), axis=1)
        return np.ptp(np.percentile(y, (cut, 100 - cut))) > max(6 * step, 4 * usual, 0.08 * float(np.median(y)))
    if on.sum() >= max(3, early.sum()):
        return bool(inside.sum() >= 3 and moves(whole[np.isfinite(whole)]))
    return bool(early.sum() + on.sum() <= 2 and inside.sum() >= 0.6 * len(x) and moves(whole[inside], 15))      # 每個磁場第一次跳就在這裡附近，沒有別條線可以比：這一段自己就會動的，是接面的 Ic（變化不大、電流又掃得很遠的圖）；自己不動、只有圓頂那裡比較高的，是 bulk


def groups(band):
    """[True, True, False…] → [(從, 到)…]（含頭含尾）。"""
    e = np.flatnonzero(np.diff(np.concatenate([[0], np.asarray(band, int), [0]])))
    return [(int(a), int(b) - 1) for a, b in zip(e[::2], e[1::2])]


def views(A, ga, up, noise, g):
    """同一張圖看兩次 → [(分數, 電流格點, 哪裡可以看)…]：原本的格子；每三格合成一格（轉變慢慢來的，峰有好幾格寬，一格一格看會被當成雜訊）。"""
    out = []
    for c in (1, COARSE):
        B, x = (A, ga) if c == 1 else (RD.bins(A, c), RD.bins(ga, c))
        if len(x) >= 12:
            out.append((RD.peaks_score(B), x, seen(up, noise, g, x)))
    return out


def where(looks, ga):
    """views() → ga 每一格是不是在橫線的範圍裡。合起來看的那一次只補原本的格子沒找到的（它的範圍比較寬）。"""
    out = np.zeros(len(ga), bool)
    for score, x, on in looks:
        half, had = 0.5 * float(np.median(np.diff(x))), out.copy()
        for a, b in groups(bands(score, on)):
            one = (ga >= x[a] - half) & (ga <= x[b] + half)
            if not (one & had).any():
                out |= one
    return out


def _trace(score, on, band, need):
    n, m = score.shape
    wide, out = _wide(m), []
    for a, b in groups(band):
        lo, hi = max(a - wide, 0), min(b + wide + 1, m)
        s = np.where(on, score, 0.0)[:, lo:hi].copy()
        ok = on[:, lo:hi].any(axis=1)
        while len(out) < MOST and ok.sum() >= 5:
            path = RD.best_path(s, step=0.8, jump=8.0)      # 橫線幾乎不動：不要跳到隔壁那條
            got = path >= 0
            if got.sum() < max(5, need * ok.sum()) or float(np.mean(s[got, path[got]])) < 2.2:
                break
            out.append(np.where(got, path + lo, -1))
            for i in np.flatnonzero(got):
                s[i, max(path[i] - 2, 0):path[i] + 3] = 0.0
    return out


def lines(looks, A, ga, need=0.5):
    """橫線一條一條描出來（每一條可以慢慢飄、可以靠得很近）→ [每個磁場的電流（NaN = 這個磁場看不到）…]，由小到大。
    先看原本的格子；合起來看才看得到的（寬的）再補上去，和已經有的重疊的不要。"""
    out = []
    for score, x, on in looks:
        step = float(np.median(np.diff(x)))
        for q in _trace(score, on, bands(score, on), need):
            y = np.where(q >= 0, x[np.maximum(q, 0)], np.nan)
            if step > 1.5 * float(np.median(np.diff(ga))):                  # 合起來看的：回到原本的格子找峰的中間
                y = _middle(y, A, ga, step)
            if all(_apart(y, w) > max(1.5 * step, 0.02 * float(np.nanmedian(w))) for w in out):
                out.append(y)
    return tidy(untangle(sorted(out, key=lambda y: float(np.nanmedian(y)))[:MOST]), float(np.median(np.diff(ga))))


def untangle(out):
    """兩條靠得近的線，一條一條描的時候會中途換到另一條去（左半描到下面、右半描到上面）：每個磁場都照大小重新排，線不會交叉。
    有幾條看不到的磁場：每一個值給高度最接近的那一條。"""
    if len(out) < 2:
        return out
    P = np.sort(np.array(out), axis=0)                                       # NaN 排最後
    full = np.isfinite(P).all(axis=0)
    if full.sum() < 5:
        return out
    level = np.median(P[:, full], axis=1)
    done = np.where(full, P, np.nan)
    for i in np.flatnonzero(~full & np.isfinite(P[0])):
        for v in P[np.isfinite(P[:, i]), i]:
            k = int(np.argmin(np.where(np.isfinite(done[:, i]), np.inf, np.abs(level - v))))
            done[k, i] = v
    return list(done)


def tidy(out, step, win=7):
    """自己這條看不到的磁場（被接面蓋住了）會去抓隔壁那條、或抓到雜訊：和前後幾個磁場的中位數差太多的不要。
    差多少算太多：離最近的另一條的四成；只有一條、或離得很遠 → 電流的 4 %。至少三格。"""
    level = [float(np.nanmedian(y)) for y in out]
    done = []
    for k, y in enumerate(out):
        i = np.flatnonzero(np.isfinite(y))
        near = min((abs(level[k] - w) for m, w in enumerate(level) if m != k), default=np.inf)
        far = max(3.0 * step, min(0.4 * near, 0.04 * level[k]))
        pad = np.pad(y[i], win, mode="reflect") if len(i) > win else None
        mid = np.median(np.lib.stride_tricks.sliding_window_view(pad, 2 * win + 1), axis=1) if pad is not None else np.full(len(i), level[k])
        mid = np.where(np.abs(mid - level[k]) > max(far, min(0.6 * near, 0.08 * level[k])), level[k], mid)      # 一整段都抓到隔壁那條
        z = np.full(len(y), np.nan)
        ok = np.abs(y[i] - mid) <= far
        z[i[ok]] = y[i[ok]]
        done.append(z)
    return [z for z in done if np.isfinite(z).sum() >= 3]


def _apart(a, b):
    d = np.abs(a - b)
    return float(np.nanmedian(d)) if np.isfinite(d).any() else abs(float(np.nanmedian(a) - np.nanmedian(b)))


def _middle(y, A, ga, wide):
    """寬的峰：左右 wide 裡，三點平均最高的地方。"""
    z = np.pad(np.where(np.isfinite(A), A, 0.0), ((0, 0), (1, 1)), mode="edge")
    z = (z[:, :-2] + z[:, 1:-1] + z[:, 2:]) / 3
    out = np.array(y)
    for i in np.flatnonzero(np.isfinite(y)):
        j = np.flatnonzero(np.abs(ga - y[i]) <= wide)
        out[i] = ga[j[int(np.argmax(z[i, j]))]]
    return out


def quiet(up, noise, at, k=6.0):
    """電流到第 at 格（bulk 那條線前面）為止還是零電壓的磁場 = 接面比 bulk 高的那些。
    和「已經有電壓的磁場」比：不到它們的兩成也算（跳之前常常先有一點點慢慢抬起來的電壓）。"""
    v = np.median(up[:, max(at - 3, 0):max(at, 1)], axis=1)
    sure = v > k * noise
    return v <= max(k * noise, 0.2 * float(np.median(v[sure]))) if sure.any() else np.ones(len(v), bool)


def width(B, y):
    """圓頂 → (一個側峰大約多寬 ΔB, 最大值, 最大值在第幾個, 半高往左到第幾個, 往右到第幾個)。照均勻接面算：半高寬 = 1.207 ΔB。
    半高有一邊在掃描範圍外 → 用另一邊的兩倍；兩邊都沒有 → ΔB = NaN。"""
    ok = np.flatnonzero(np.isfinite(y))
    if len(ok) < 8:
        return np.nan, np.nan, -1, -1, -1
    v, b = np.asarray(y, float)[ok], np.asarray(B, float)[ok]
    top = float(np.median(np.sort(v)[-3:]))
    k = int(np.argmax(v))
    lo, hi = np.flatnonzero(v[:k] < 0.5 * top), np.flatnonzero(v[k:] < 0.5 * top)
    a, c = (int(lo[-1]) if len(lo) else -1), (k + int(hi[0]) if len(hi) else -1)
    mid = b[k] if a < 0 or c < 0 else 0.5 * (b[a] + b[c])
    full = b[c] - b[a] if a >= 0 and c >= 0 else 2 * (b[c] - mid) if c >= 0 else 2 * (mid - b[a]) if a >= 0 else np.nan
    return float(full) / 1.207, top, int(ok[k]), int(ok[a]) if a >= 0 else -1, int(ok[c]) if c >= 0 else -1


def flat(v, top, step):
    """這一段是不是真的平：中間沒有掉下去（均勻接面的側峰之間會到 0）、沒有一直變大或變小、起伏不到三成五。"""
    m = float(np.median(v))
    if m < max(3.0 * step, 0.05 * top):
        return False
    p5, p10, p90 = np.percentile(v, [5, 10, 90])
    x = np.arange(len(v)) - 0.5 * (len(v) - 1)
    trend = abs(float((x * v).sum() / (x * x).sum())) * (len(v) - 1)
    return bool(p5 >= 0.6 * m and p90 - p10 <= max(0.35 * m, 3.0 * step) and trend <= max(0.3 * m, 2.0 * step))


def tails(B, y, step):
    """接面 Ic(B) 的外側有沒有停在一個值、不再隨磁場掉下去（v2.182.0）→ [dict(way = −1 左 / +1 右, lo, hi, level, low、high = 大部分在哪之間, lobes = 幾個側峰寬, sure = 0 太窄／1 可能／2 不是側峰, far = 要掃到哪裡才分得出來)…]。
    從圓頂半高的地方往外看：最長的、一直平到掃描邊上的那一段。不平的（還在變小、有掉到 0）不列。
    不到一個側峰的寬度：可能剛好是一個側峰的頂，不下結論。一到兩個：電流分布很歪也會把側峰中間補起來（編的 198 張很歪的，79 張有一個寬度以上看起來是平的），只說可能。
    兩個以上：109 張很歪的只有 5 張會這麼平。"""
    dB, top, k, left, right = width(B, y)
    out = []
    if not np.isfinite(dB) or dB <= 0:
        return out
    n = len(B)
    for way, start in ((-1, left), (1, right)):
        if start < 0:
            continue
        i = np.arange(start, -1, -1) if way < 0 else np.arange(start, n)
        good = np.isfinite(y[i])
        if good.sum() < 8 or good.mean() < 0.8:
            continue
        i = i[good]
        v = np.asarray(y, float)[i]
        for a in range(0, len(v) - 7, max(1, len(v) // 80)):
            if flat(v[a:], top, step):
                b0, b1 = float(B[i[a]]), float(B[i[-1]])
                lobes = abs(b1 - b0) / dB
                if lobes >= 0.4:
                    low, high = (float(q) for q in np.percentile(v[a:], [10, 90]))
                    out.append(dict(way=way, lo=min(b0, b1), hi=max(b0, b1), level=float(np.median(v[a:])), low=low, high=high, lobes=float(lobes), share=float(np.median(v[a:])) / top,
                                    sure=2 if lobes >= 2.0 else 1 if lobes >= 1.0 else 0, far=b0 + way * 2.05 * dB, dB=float(dB)))
                break
    return out
