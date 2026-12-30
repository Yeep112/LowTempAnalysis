"""主要跳變之前的小跳變（v2.205.0，使用者 2026-12-30：「這邊有那種很小的 peak 其實也是需要被判讀到的 Ic」、
「要能分辨不是跳點，是訊號，主要根據他的周圍都有同樣訊號」）。

一張 0 → I 的 2D，每個磁場一條 V(I)。主要的跳變（幾 mV）之前，有時候會先跳上去一點點（幾 μV，不到主要的 1 %）：dV/dI 上是一個很小的峰。
單看一條分不出是訊號還是跳點，要看隔壁的磁場：

  1. 每一格：右邊幾點的平均比左邊高多少（扣掉那附近共同的斜率），是雜訊的幾倍。慢慢抬起來的沒有；一個點跳出去又回來的先用三點中位數拿掉。
  2. 前後三個磁場，一半以上在差不多的電流也往上跳 → 訊號；只有自己那一條有 → 跳點。
  3. 連成一條線，至少五個磁場、中間不能缺太多。
只用 numpy。
"""
from __future__ import annotations

import numpy as np

from . import ridge as RD

SIDE = 5                 # 左右各看幾點
WIDE = 12                # 雜訊大的圖再多看幾點（左右各 12 點平均，雜訊少三分之一）；離主要的跳變近的地方只能用 5 點的
PLAIN = {SIDE: 0.85, WIDE: 0.62}      # 純雜訊（標準差 1）這樣看是多少：編的雜訊量的
SURE = 4.0               # 至少是雜訊的幾倍（3 倍的話，電流點多的圖光靠雜訊就排得出線）
NEAR = 3                 # 看前後幾個磁場
FEW = 5                  # 至少幾個磁場才算一條線
MOST = 2                 # 最多找幾條


def _calm(W, k=1):
    """左右各 k 點的中位數：跳出去又回來的一兩點拿掉。"""
    pad = np.pad(W, ((0, 0), (k, k)), mode="edge")
    return np.median(np.stack([pad[:, j:j + W.shape[1]] for j in range(2 * k + 1)]), axis=0)


def _weights(w):
    """2w 點：常數＋斜率＋右半邊高多少 → 「高多少」是哪幾點的加權和。"""
    x = np.arange(2 * w) - (w - 0.5)
    return np.linalg.pinv(np.stack([np.ones(2 * w), x, (x > 0).astype(float)], axis=1))[2]


def rises(W, w=SIDE):
    """每一列、每一格 j：V 從第 j 點到第 j+1 點往上跳多少（和 V 同單位；兩端看不到的 = 0）。"""
    W = np.asarray(W, float)
    n, m = W.shape
    out = np.zeros((n, m))
    if m < 2 * w + 2:
        return out
    ok = np.isfinite(W)
    z = _calm(np.where(ok, W, 0.0), 1 if w <= SIDE else 2)
    h = _weights(w)
    win = np.lib.stride_tricks.sliding_window_view(z, 2 * w, axis=1)
    full = np.lib.stride_tricks.sliding_window_view(ok, 2 * w, axis=1).all(axis=2)
    out[:, w - 1:w - 1 + win.shape[1]] = np.where(full, win @ h, 0.0)
    return out


def _peaks(S, span=2):
    """比左右 span 格都高的才留。"""
    return np.where(S >= RD._wide_max(S, span), S, 0.0)


def neighbours(hit, tol):
    """hit[磁場, 電流]：這一格有沒有往上跳。→ (前後 NEAR 個磁場裡，幾個在差不多的電流（± tol 格）也有, 前後總共看得到幾個磁場)。"""
    n = len(hit)
    near = RD._wide_max(hit.astype(float), tol) > 0
    c = np.concatenate([np.zeros((1, hit.shape[1])), np.cumsum(near, axis=0)])
    lo, hi = np.maximum(np.arange(n) - NEAR, 0), np.minimum(np.arange(n) + NEAR + 1, n)
    return c[hi] - c[lo] - near, (hi - lo - 1)[:, None]


def lines(W, noise, top=None, start=0, most=MOST):
    """W[磁場, 電流]：扣掉串聯電阻的 V（往外掃、翻成正的）。top：每一列主要跳變在第幾格（那之後不看；沒有 = 很大的數）。start：從第幾格開始。
    → [dict(at = 每個磁場跳之前的最後一格（−1 = 沒有）, h = 跳多高, s = 雜訊的幾倍)…]，由小到大。
    電流點很密的先合起來看（雜訊小、也比較快），再回到原本的點上找是哪一格跳的。"""
    W = np.asarray(W, float)
    f = max(1, int(round(W.shape[1] / 300))) if W.ndim == 2 else 1
    if f == 1:
        return _lines(W, noise, top, start, most)
    top = np.full(len(W), W.shape[1]) if top is None else np.asarray(top, int)
    out, R = _lines(RD.bins(W, f), noise / np.sqrt(f), top // f, -(-start // f), most), rises(W)
    for q in out:
        for i in np.flatnonzero(q["at"] >= 0):
            a = max((q["at"][i] - 1) * f, 0)
            q["at"][i] = a + int(np.argmax(R[i, a:(q["at"][i] + 3) * f]))
            q["h"][i] = R[i, q["at"][i]]
    return out


def biggest(R, noise, share=0.3):
    """每一列：第一個大的跳變（這一列最大的那個的三成以上）在第幾格、最大的跳多高；整列都沒有像樣的跳變 → 格數（= 沒有）。"""
    high = R.max(axis=1)
    return np.where(high > 6 * noise, np.argmax(R >= share * high[:, None], axis=1), R.shape[1]), high


def tallest(R, noise):
    """每一列第一個大的跳變：跳之前的最後一格（−1 = 沒有）。"""
    m, (first, _h) = R.shape[1], biggest(R, noise)
    out = np.full(len(R), -1, int)
    for i in np.flatnonzero(first < m):
        out[i] = first[i] + int(np.argmax(R[i, first[i]:first[i] + SIDE + 1]))
    return out


def _own_noise(W, top, start=0):
    """每個磁場自己的雜訊（主要跳變之前那一段；點太少 = 0）：有幾個磁場特別吵的時候，不能照整張圖的算。"""
    m = W.shape[1]
    d2 = np.abs(W[:, 2:] - 2 * W[:, 1:-1] + W[:, :-2])
    k = np.arange(1, m - 1)
    see = (k > start) & (k < np.asarray(top)[:, None] - 1) & np.isfinite(d2)
    n = see.sum(axis=1)
    mid = np.sort(np.where(see, d2, np.inf), axis=1)[np.arange(len(W)), np.maximum(n - 1, 0) // 2]
    return np.where(n < 8, 0.0, 1.4826 * np.where(np.isfinite(mid), mid, 0.0) / np.sqrt(6))


def _views(W, noise, top, start=0):
    """左右各看 5 點、12 點 → [(每一格往上跳多少, 這樣看的雜訊（每個磁場一個）, 看得到的格子)…]。雜訊用看得到的格子算：零點在飄也算進去。"""
    m, out = W.shape[1], []
    j, own = np.arange(m), _own_noise(W, top, start)
    for w in (SIDE, WIDE) if m >= 8 * WIDE else (SIDE,):
        R = rises(W, w)
        see = (j >= start + w - 1) & (j < (np.asarray(top) - w - 2)[:, None]) & (j < m - w)      # 離主要的跳變太近：分不開（中位數也會碰到）
        if see.sum() >= 20:
            size = max(float(1.4826 * np.median(np.abs(R[see]))), 0.55 * noise * (SIDE / w) ** 0.5)
            out.append((R, np.maximum(size, PLAIN[w] * own)[:, None], see))
    return out


def least(W, noise, top, start=0):
    """這張圖最小看得到跳多高的小台階（和 V 同單位）；看不到主要跳變之前 → inf。"""
    return min((SURE * float(np.median(size)) for _R, size, _see in _views(np.asarray(W, float), noise, top, start)), default=np.inf)


def _lines(W, noise, top=None, start=0, most=MOST):
    n, m = W.shape
    if n < FEW or m < 4 * SIDE or not noise > 0:
        return []
    top = np.full(n, m) if top is None else np.asarray(top, int)
    R = rises(W)
    first, _high = biggest(np.where(np.arange(m) >= start, R, 0.0), noise)
    top = np.minimum(top, np.where(first < m, first + 1, m))                          # 「小」= 比這一列最大的跳變小很多，而且在它之前
    got = _views(W, noise, top, start)
    if not got:
        return []
    j, own = np.arange(m), got[0][0] / got[0][1]
    S = _peaks(np.max([np.where(see, Rw / size, 0.0) for Rw, size, see in got], axis=0))
    tol, out = max(4, int(round(0.05 * m))), []
    for _ in range(most):
        hit = S >= SURE
        same, there = neighbours(hit, tol)
        good = hit & (same >= np.maximum(2, 0.5 * there))
        path = RD.best_path(np.where(good, np.log1p(S), 0.0), need=0.8, gap=0.5)
        path = _runs(path, good)
        if (path >= 0).sum() < FEW:
            break
        path = _fill(path, S, tol)
        i = np.flatnonzero(path >= 0)
        for r in i:                                                                  # 位置照 5 點的看：12 點的峰比較寬
            a = max(path[r] - SIDE, 0)
            b = a + int(np.argmax(own[r, a:path[r] + SIDE + 1]))
            if b != path[r] and own[r, b] > 2.0 and own[r, b] > 1.15 * own[r, path[r]]:
                S[r, b], S[r, path[r]], path[r] = S[r, path[r]], 0.0, b
        h, s = np.full(n, np.nan), np.full(n, np.nan)
        h[i], s[i] = R[i, path[i]], S[i, path[i]]
        out.append(dict(at=path, h=h, s=s))
        S[(np.abs(j - path[:, None]) <= SIDE) & (path >= 0)[:, None]] = 0.0          # 這一條拿掉，再找下一條
    return sorted(out, key=lambda q: float(np.median(q["at"][q["at"] >= 0])))


def _runs(path, good):
    """中間空太多（連續三個以上磁場沒有）就斷開；每一段至少 FEW 個磁場、七成以上看得到。"""
    out, i = np.full(len(path), -1, int), np.flatnonzero(path >= 0)
    if not len(i):
        return out
    for seg in np.split(i, np.flatnonzero(np.diff(i) > 3) + 1):
        if len(seg) >= FEW and len(seg) >= 0.7 * (seg[-1] - seg[0] + 1):
            out[seg] = path[seg]
    return out


def _fill(path, S, tol, weak=2.6):
    """線中間（和頭尾各一個磁場）沒過門檻的：附近還是有一個比較小的峰 → 補上。"""
    out, i = path.copy(), np.flatnonzero(path >= 0)
    for k in range(max(i[0] - 1, 0), min(i[-1] + 2, len(path))):
        if out[k] >= 0:
            continue
        want = int(round(np.interp(k, i, path[i])))
        a, b = max(want - tol // 2, 0), min(want + tol // 2 + 1, S.shape[1])
        j = a + int(np.argmax(S[k, a:b]))
        if S[k, j] >= weak:
            out[k] = j
    return out
