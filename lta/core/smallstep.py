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
CLEAR = 8.0              # 這麼清楚的（雜訊的八倍）：旁邊三個磁場裡有兩個在差不多的電流也有就算（兩種狀態輪流出現的磁場，v2.209.0）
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


def lines(W, noise, top=None, start=0, most=MOST, sure=None):
    """W[磁場, 電流]：扣掉串聯電阻的 V（往外掃、翻成正的）。top：每一列主要跳變在第幾格（那之後不看；沒有 = 很大的數）。start：從第幾格開始。
    sure：哪幾列的 top 是真的描到的那一點（v2.209.0）：它之前的都算「之前」，先跳的那一步有主要那一跳的三成以上也看得到；其他列只看到第一個大的跳變。
    → [dict(at = 每個磁場跳之前的最後一格（−1 = 沒有）, h = 跳多高, s = 雜訊的幾倍)…]，由小到大。
    電流點很密的先合起來看（雜訊小、也比較快），再回到原本的點上找是哪一格跳的。"""
    W = np.asarray(W, float)
    f = max(1, int(round(W.shape[1] / 300))) if W.ndim == 2 else 1
    if f == 1:
        return _lines(W, noise, top, start, most, sure)
    top = np.full(len(W), W.shape[1]) if top is None else np.asarray(top, int)
    out, R = _lines(RD.bins(W, f), noise / np.sqrt(f), top // f, -(-start // f), most, sure), rises(W)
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


WIDTHS = {SIDE: (0.89, 4.5), WIDE: (0.66, 3.9), 25: (0.55, 3.4)}      # 單獨一條 I–V：左右各幾點 → (純雜訊這樣看是多少, 幾倍以上先列出來)。要好幾個溫度排成一條線、或正負兩邊都在差不多的地方才算


def _split_at(v, a, b):
    """v[a:b] 裡在哪一格跳上去最合（前後同一個斜率、差一個高度）：看的是整段，不是哪一格最陡（雜訊大的時候會差很多）→ 跳之前的最後一點。"""
    y = _calm(v[None, a:b])[0]
    n = len(y)
    x = np.linspace(-1, 1, n)
    Q, _r = np.linalg.qr(np.stack([np.ones(n), x], axis=1))
    j = np.arange(2, n - 2)
    s = (np.arange(n)[None, :] > j[:, None]).astype(float)                   # 每一種切法的台階
    s -= (s @ Q) @ Q.T
    y = y - Q @ (Q.T @ y)
    p = s @ y
    return a + int(j[int(np.argmax(np.where(p > 0, p ** 2 / np.maximum((s ** 2).sum(axis=1), 1e-12), 0.0)))])


def single(x, v):
    """一條往外掃的 V（|x| 由小到大、翻成正的）→ [(跳之前的最後一點 |x|, 雜訊的幾倍, 跳多高)…]，由內往外：主要跳上去之前的小台階（v2.206.0，使用者 2026-12-30「1-13」第 8 項）。
    一格就換一個高度、之後不回來的才算：慢慢抬起來的，左右看都還是一樣大，不列。單獨一條分不出是不是放大器跳了一下，不能只靠它。"""
    x, v = np.asarray(x, float), np.asarray(v, float)
    m = len(x)
    if m < 40:
        return []
    noise = RD.noise_of(v[None])
    if not noise > 0:
        noise = 1e-6 * float(np.ptp(v))                                      # 沒有雜訊的（解析度很粗、或編的）
    if not noise > 0:
        return []
    first, _high = biggest(rises(v[None]), noise)
    top, hits = int(min(first[0] + 1, m)), []
    for w, (plain, need) in WIDTHS.items():
        if m < 6 * w:
            continue
        r, j = rises(v[None], w)[0], np.arange(m)
        see = (j >= w - 1) & (j < top - w - 2) & (j < m - w)
        if see.sum() < 12:
            continue
        s = np.where(see, r / max(plain * noise, 0.8 * 1.4826 * float(np.median(np.abs(r[see])))), 0.0)
        for k in np.flatnonzero((s >= need) & (s >= RD._wide_max(s[None], w)[0])):
            far = [s[q] for q in (k - w - 2, k + w + 2) if 0 <= q < m and see[q]]
            if len(far) and max(far) < max(0.5 * s[k], 2.0) and (len(far) == 2 or s[k] > 2 * need):
                hits.append((int(k), float(s[k]), float(r[k]), w))
    out = []
    for k, sig, h, w in sorted(hits, key=lambda q: -q[1]):                   # 幾種寬度看到的是同一個：留最清楚的，位置照 5 點的看
        if any(abs(k - q[0]) <= max(w, q[3]) for q in out):
            continue
        out.append((_split_at(v, max(k - w + 1, 0), min(k + w + 1, m)), sig, h, w))
    return sorted((float(x[i]), sig, h) for i, sig, h, _w in out)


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


def _lines(W, noise, top=None, start=0, most=MOST, sure=None):
    n, m = W.shape
    if n < FEW or m < 4 * SIDE or not noise > 0:
        return []
    top = np.full(n, m) if top is None else np.asarray(top, int)
    R = rises(W)
    first, _high = biggest(np.where(np.arange(m) >= start, R, 0.0), noise)
    firm = np.zeros(n, bool) if sure is None else np.asarray(sure, bool)
    top = np.where(top > m, m, np.where(firm, np.minimum(top, m), np.minimum(top, np.where(first < m, first + 1, m))))     # 「小」= 比這一列最大的跳變小很多，而且在它之前；top > m：主要那一跳沒掃到，整列都是「之前」（v2.206.0）
    got = _views(W, noise, top, start)
    if not got:
        return []
    j, own = np.arange(m), got[0][0] / got[0][1]
    S, D = (_peaks(np.max([np.where(see, sign * Rw / size, 0.0) for Rw, size, see in got], axis=0)) for sign in (1, -1))      # 往上跳的、往下跳的（後面這種只有雜訊）
    tol, cells, out = max(4, int(round(0.05 * m))), int(np.any([see for _R, _s, see in got], axis=0).sum()), []
    for _ in range(most):
        hit = S >= SURE
        same, there = neighbours(hit, tol)
        good = hit & (same >= np.where(S >= CLEAR, 2, np.maximum(2, 0.5 * there)))
        path = RD.best_path(np.where(good, np.log1p(S), 0.0), need=0.8, gap=0.5)
        path = _runs(path, good) if (_runs(path, good) >= 0).sum() >= FEW else _weak(path, good, S, D, cells, tol)
        if (path >= 0).sum() < FEW:
            break
        path = _more(path, S, D, cells, tol)
        path, gone = _absent(_fill(path, S, tol), S, tol)
        i = np.flatnonzero(path >= 0)
        for r in i:                                                                  # 位置照 5 點的看：12 點的峰比較寬
            a = max(path[r] - SIDE, 0)
            b = a + int(np.argmax(own[r, a:path[r] + SIDE + 1]))
            if b != path[r] and own[r, b] > 2.0 and own[r, b] > 1.15 * own[r, path[r]]:
                S[r, b], S[r, path[r]], path[r] = S[r, path[r]], 0.0, b
        h, s = np.full(n, np.nan), np.full(n, np.nan)
        h[i], s[i] = R[i, path[i]], S[i, path[i]]
        out.append(dict(at=path, h=h, s=s, gone=gone))
        S[(np.abs(j - path[:, None]) <= SIDE) & (path >= 0)[:, None]] = 0.0          # 這一條拿掉，再找下一條
    return sorted(out, key=lambda q: float(np.median(q["at"][q["at"] >= 0])))


def _runs(path, good, few=FEW):
    """中間空太多（連續三個以上磁場沒有）就斷開；每一段至少 few 個磁場、七成以上看得到。"""
    out, i = np.full(len(path), -1, int), np.flatnonzero(path >= 0)
    if not len(i):
        return out
    for seg in np.split(i, np.flatnonzero(np.diff(i) > 3) + 1):
        if len(seg) >= few and len(seg) >= 0.7 * (seg[-1] - seg[0] + 1):
            out[seg] = path[seg]
    return out


def _weak(path, good, S, down, cells, tol):
    """沒有一段連著五個磁場都夠清楚（整條都只有雜訊的四、五倍）：從三、四個磁場的那幾段各自往外接，接得到十個以上、一半以上看得到的才算（v2.211.0；以前整張當成沒有小台階）→ path；沒有 → 全部 −1。"""
    seeds, out = _runs(path, good, 3), np.full(len(path), -1, int)
    i = np.flatnonzero(seeds >= 0)
    for seg in np.split(i, np.flatnonzero(np.diff(i) > 3) + 1) if len(i) else ():
        one = np.full(len(path), -1, int)
        one[seg] = seeds[seg]
        one = _more(one, S, down, cells, tol)
        k = np.flatnonzero(one >= 0)
        if len(k) >= max(2 * FEW, 0.5 * (k[-1] - k[0] + 1)) and len(k) > (out >= 0).sum() and _both_ways(k, one, S, down, tol) < 0.4:
            out = one
    return out


def _more(path, S, down, cells, tol, where=1.4, hide=1.6, near=5.0, far=14.0, gap=10.0, plus=4.0):
    """描到的線再往外接：一個一個磁場看剛好在門檻上下、一整段連起來看卻很清楚的（v2.211.0）→ path。

    旁邊描到的磁場是雜訊的 u 倍，這裡要是也有同樣的小台階，看到 S 倍的機會比什麼都沒有大 exp(u·S − u²/2) 倍（雜訊偶爾也會這麼大：最多算到這張圖往下跳的這麼大的有多少見）；
    離隔壁磁場越遠扣越多、中間有磁場沒看到也扣一點，整段加起來比「線到這裡就沒了」好才接。只接已經描到的線，不另外開一條。往下跳的（只有雜訊）用一樣的規則也接得上那麼多 → 那一段看不出來，不接。"""
    i, off, n = np.flatnonzero(path >= 0), np.flatnonzero(path < 0), len(path)
    holes = [r for r in np.split(off, np.flatnonzero(np.diff(off) > 1) + 1) if len(r) > (1 if len(r) and (r[0] == 0 or r[-1] == n - 1) else NEAR)]
    if not holes:
        return path
    size, k = S[i, path[i]], np.arange(n)
    u = np.minimum([np.median(size[np.argsort(np.abs(i - q), kind="stable")[:2 * NEAR + 1]]) for q in k], CLEAR)

    bad = np.sort(down[down > 0])

    def reach(A):
        rare = -np.log(np.minimum(tol * (len(bad) - np.searchsorted(bad, A) + 1) / max(cells, 1), 1.0))
        s = np.maximum(np.minimum(u[:, None] * A - (u ** 2 / 2 + where)[:, None], rare), -hide)
        s[i] = -99.0
        s[i, path[i]] = 99.0
        got = RD.best_path(s, step=near / tol, jump=far, need=0.0, gap=gap)
        for r in np.split(k, np.flatnonzero(np.diff(got >= 0)) + 1):        # 沒有接在描到的線上的：不算
            if not (path[r] >= 0).any():
                got[r] = -1
        more = np.where(got >= 0, s[k, got] + hide, 0.0)                     # 每個磁場比「沒看到」好多少
        return np.where(more > 0, got, -1), more
    (new, up), (_no, no) = reach(S), reach(down)
    out = path.copy()
    for r in holes:
        on = r[new[r] >= 0]
        if up[r].sum() > no[r].sum() + plus and (len(on) <= NEAR or _both_ways(on, new, S, down, tol) < 0.5):
            out[r] = new[r]
    return out


def _both_ways(k, path, S, down, tol):
    """第 k 幾個磁場，線旁邊往下跳的也差不多大的佔幾成。真的小台階旁邊只有小的（平均一成六）；一半以上都一樣大 = 那裡的雜訊本來就大（例如已經有電阻了），不是小台階。"""
    return float(np.mean(RD._wide_max(down, tol // 2)[k, path[k]] >= 0.7 * S[k, path[k]])) if len(k) else 0.0


def _absent(path, S, tol, weak=2.6, like=0.3):
    """夾在線中間、旁邊的磁場都跳得很清楚（CLEAR 以上），自己在差不多的電流卻什麼都沒有的磁場：真的沒有先跳那一步，不是太弱沒看到（v2.209.0）→ (path 拿掉這幾列, 哪幾列)。"""
    i, gone = np.flatnonzero(path >= 0), np.zeros(len(path), bool)
    size = S[i, path[i]]
    for k in range(i[0], i[-1] + 1):
        near = i[np.argsort(np.abs(i - k), kind="stable")[:2 * NEAR + 1]]
        usual = float(np.median(size[np.searchsorted(i, near[near != k])]))
        if usual < CLEAR:
            continue
        want = path[k] if path[k] >= 0 else int(round(np.interp(k, i, path[i])))
        gone[k] = S[k, max(want - tol // 2, 0):want + tol // 2 + 1].max() < max(weak, like * usual)
    return np.where(gone, -1, path), gone


def _fill(path, S, tol, weak=2.6, like=0.3):
    """線中間（和頭尾各一個磁場）沒過門檻的：附近還是有一個比較小的峰（旁邊幾個磁場的三成以上）→ 補上。
    連著四個以上磁場沒有的那一段：要四成以上都有比較小的峰才補（只有雜訊的，十個磁場也會有一個；兩頭各有一段、中間沒有小台階的圖，以前中間會補成雜訊，v2.209.0）。"""
    out, i, got = path.copy(), np.flatnonzero(path >= 0), {}
    size = S[i, path[i]]
    for k in range(max(i[0] - 1, 0), min(i[-1] + 2, len(path))):
        if path[k] >= 0:
            continue
        want = int(round(np.interp(k, i, path[i])))
        a, b = max(want - tol // 2, 0), min(want + tol // 2 + 1, S.shape[1])
        j = a + int(np.argmax(S[k, a:b]))
        if S[k, j] >= max(weak, like * float(np.median(size[np.argsort(np.abs(i - k), kind="stable")[:2 * NEAR]]))):
            got[k] = j
    for k, j in got.items():
        left, right = k - i[i < k][-1] if i[0] < k else 1, i[i > k][0] - k if i[-1] > k else 1
        if min(left, right) == 1 or left + right <= 4 or np.mean([m in got for m in range(k - left + 1, k + right)]) >= 0.4:
            out[k] = j
    return out


# ---------------------------------------------------------------- 第一步是一格跳上去，還是慢慢抬起來（v2.206.0，使用者 2026-12-30「1-13」第 10 項）
def shape(g, W, first, main, noise):
    """W[磁場, 電流]（扣掉串聯電阻的 V）；first、main：每個磁場先跳的那一步、主要那一跳的電流（A；沒有 = NaN）。每個磁場各擬合兩種：
      跳：離開零電壓的時候一格就跳 h，之後一條直線（斜率 r）；　慢慢：沒有跳，從某個電流開始一條直線往上（起點可以自己找）。
    → dict(h, dh = 跳多高 ± V, r, dr = 之後的 dV/dI ± Ω, more = 「慢慢」比「跳」每個磁場平均多差多少（雜訊變異數的倍數）, cells = 從一成五到八成五花幾格, n = 用了幾個磁場, cell = 一格電流)；看得到的磁場不到五個 → None。
    只說量到的樣子：放大器的時間常數、電流一格太大，都會讓跳看起來變慢或變快。"""
    g, W = np.asarray(g, float), np.asarray(W, float)
    cell, m, got, line = float(np.median(np.diff(g))), len(g), [], []
    for row, a, b in zip(W, np.asarray(first, float), np.asarray(main, float)):
        if not np.isfinite(a):
            continue
        i, end = int(np.argmin(np.abs(g - a))), int(np.argmin(np.abs(g - b))) - 2 if np.isfinite(b) else m
        lo, hi = max(i - 25, 0), min(end, i + 41, m)
        if i - lo < 8 or hi - i < 9 or not np.isfinite(row[lo:hi]).all():
            continue
        x, y = g[lo:hi], row[lo:hi]

        def left(j, jump):
            up = (np.arange(lo, hi) > j).astype(float)
            A = np.stack([np.ones(len(x)), *([up] if jump else []), up * (x - g[j])], axis=1)
            c = np.linalg.lstsq(A, y, rcond=None)[0]
            r = y - A @ c
            return float(r @ r), c
        one = min((left(j, True) + (j,) for j in range(max(i - 2, lo + 3), min(i + 3, hi - 4))), key=lambda q: q[0], default=None)
        two = min((left(j, False) + (j,) for j in range(max(i - 12, lo + 3), min(i + 7, hi - 4))), key=lambda q: q[0], default=None)
        if one is None or two is None:
            continue
        got.append((one[1][1], one[1][2], (two[0] - one[0]) / noise ** 2))
        k = np.arange(-6, 9) + one[2]
        if k[0] >= lo and k[-1] < hi and one[1][1] > 0:
            line.append((row[k] - one[1][0]) / one[1][1] - np.where(k > one[2], one[1][2] * (g[k] - g[one[2]]) / one[1][1], 0.0))
    if len(got) < FEW:
        return None
    h, r, more = np.array(got).T
    n, mid = len(h), lambda v: float(np.median(v))      # noqa: E731
    err = lambda v: 1.2533 * 1.4826 * float(np.median(np.abs(v - np.median(v)))) / np.sqrt(n)      # noqa: E731
    cells = np.nan
    rough = 1.2533 * noise / np.sqrt(max(len(line), 1)) / max(abs(mid(h)), 1e-300)
    if len(line) >= FEW and rough < 0.07:                                    # 平均完還是太吵的看不出寬度
        y, low = np.median(np.array(line), axis=0), max(0.15, 3 * rough)      # 對齊之後取中位數：每個磁場自己的雜訊消掉
        a, b = np.flatnonzero(y > low), np.flatnonzero(y < 1 - low)
        cells = float(max(b[-1] + 1 - a[0], 0) + 1) if len(a) and len(b) else np.nan
    return dict(h=mid(h), dh=err(h), r=mid(r), dr=err(r), more=float(np.mean(more)), cells=cells, n=n, cell=cell)


def shape_words(q, fs, unit):
    """shape() → 一句話。"""
    if q is None:
        return ""
    from .physics import fmt_pm
    uV = lambda v, e: fmt_pm(v * 1e6, e * 1e6, "μV")      # noqa: E731
    slope = f"之後每 1 {unit} 再加 {uV(q['r'] * fs, q['dr'] * fs)}（dV/dI = {fmt_pm(*((q['r'], q['dr'], 'Ω') if abs(q['r']) >= 0.1 else (q['r'] * 1e3, q['dr'] * 1e3, 'mΩ')))}）" if q["r"] > 3 * q["dr"] else "之後到主要那一跳之前差不多是平的"
    if q["more"] > 6 and q["h"] > 4 * q["dh"]:
        how = "是突然跳上去的（花了幾格看不清楚）" if not np.isfinite(q["cells"]) else f"是一格（{q['cell'] / fs:.2g} {unit}）就跳上去" if q["cells"] <= 2 else f"花了 {q['cells']:.0f} 格（{q['cells'] * q['cell'] / fs:.2g} {unit}）跳上去"
        return f"第一步{how}：高 {uV(q['h'], q['dh'])}，{slope}（{q['n']} 個磁場）"
    if q["more"] < 2:
        return f"第一步看起來是慢慢抬起來的，沒有一格跳上去：每 1 {unit} 加 {uV(q['r'] * fs, q['dr'] * fs)}（{q['n']} 個磁場）"
    return f"第一步是一格跳上去還是慢慢抬起來，這個雜訊分不出來（{q['n']} 個磁場）"
