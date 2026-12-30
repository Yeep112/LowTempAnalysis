"""電流零點偏了多少（v2.206.0，使用者 2026-12-30「1-13」第 2 項）。

電流源設 0 的時候，樣品裡不一定真的是 0（儀器的零點、漏電流）。真的電流 = 設定的 + δ，所以量到的 I⁺ 少 δ、|I⁻| 多 δ：
I⁺ + I⁻ 每個磁場都多了 −2δ，看起來就像「零磁場也有的二極體效應」。編的一對（δ = 15 μA，最大 Ic 的 5 %）：真的 −236 μA 寫成 +262 μA。

怎麼從資料看出 δ：兩邊都已經回到正常態的那一段，V 對「真的電流」是奇函數 → W⁺(g) = f(g + δ)、|W⁻|(g) = f(g − δ)，兩條曲線左右差 2δ。
每個磁場的電壓零點用超導那一段（零電壓）扣掉，所以放大器的零點不會混進來。一起擬合另外幾件會混在一起的事：
  κ   Ic 本來就不一樣大（真的二極體效應）時，RSJ 的接面在 Ic 上面不遠的地方電壓也差一點：−κ·f'·(P² − N²)/2g，會跟著磁場變
      （P = Ic⁺ + δ、N = |Ic⁻| − δ 是真的 Ic；一格就跳到正常態的 κ = 0，RSJ 的 κ = 1）
  α、β 正常態的電壓還跟著 Ic 變（過剩電流、跳起來多高和 Ic 有關）：−α·f'·(P − N) − β·f'·(P² − N²)/2Ī，也只在兩邊的 Ic 不一樣大的磁場才有
  ε   兩張的放大倍率、溫度差一點：差跟著電壓變大，零點的不會
只用 numpy。誤差：把磁場切成幾段，每次拿掉一段重算（block jackknife）。
"""
from __future__ import annotations

import numpy as np

SURE = 3.0               # 要超過誤差的幾倍才說零點偏了
BLOCKS = 8
FLOOR = 0.05             # 誤差至少這麼多格電流


def _plateau(W, g, upto):
    """每一條的零點：Ic 一半以下那一段的中位數（至少 4 點）。"""
    out = np.full(len(W), np.nan)
    for r in range(len(W)):
        k = np.flatnonzero((g <= upto[r]) & np.isfinite(W[r]))
        k = k if len(k) >= 4 else np.flatnonzero(np.isfinite(W[r]))[:4]
        if len(k):
            out[r] = float(np.median(W[r][k]))
    return out


def _local(x, y, w=17):
    """左右各幾點的二次曲線 → (那一點的值, 斜率)；兩端用最邊上那一段的。RSJ 的曲線剛過 Ic 的地方很彎，整段用一條多項式會不準。"""
    w = min(w, len(x) - (len(x) + 1) % 2)
    h = w // 2
    t = np.arange(-h, h + 1) * float(np.median(np.diff(x)))
    A = np.linalg.pinv(np.vander(t, 3, increasing=True))
    c = np.lib.stride_tricks.sliding_window_view(y, w) @ A.T                # 每一個窗的 常數、斜率、二次
    k = np.clip(np.arange(len(x)) - h, 0, len(c) - 1)
    d = x - x[k + h]
    return c[k, 0] + c[k, 1] * d + c[k, 2] * d ** 2, c[k, 1] + 2 * c[k, 2] * d


def _grams(g, Wa, Wb, Ia, Ib, avoid, margin):
    """每個磁場：X 的欄 = 2f'、κ 的兩欄、α 的一欄、β 的兩欄、F（兩邊平均的電壓）、D = W⁺ − |W⁻|；只用兩邊都回到正常態的電流。
    真的 Ic 是 P = Ia + δ、N = Ib − δ，所以 P² − N² = (Ia² − Ib²) + 2δ(Ia + Ib)：拆成不含 δ 的和要乘 δ 的兩欄（_solve 再合起來）。
    → (XᵀX[磁場, 8, 8], X 的和[磁場, 8], 幾點[磁場], 第幾個磁場, D 一點的雜訊²)。"""
    out, tot, num, ids, rough = [], [], [], [], []
    d2 = np.abs(np.diff(Wa - Wb, 2, axis=1))
    d2 = d2[np.isfinite(d2)]
    s = 1.4826 * float(np.median(d2)) / np.sqrt(6) if d2.size else 0.0
    k = max(3, len(g) // 40)
    last = np.array([np.median(y[np.isfinite(y)][-k:]) for y in 0.5 * (Wa + Wb) if np.isfinite(y).sum() > k])
    rise = float(np.median(last)) / len(g) if len(last) else 0.0              # 一格電流大約多幾 V
    w = int(np.clip((60.0 * s / rise) ** (2 / 3), 17, 61)) // 2 * 2 + 1 if rise > 0 else 17      # 雜訊大的多看幾點：斜率準到 3 % 左右
    both = 0.5 * (Ia + Ib)
    mid = float(np.nanmedian(both)) if np.isfinite(both).any() else 1.0
    for j in range(len(Wa)):
        top = max(Ia[j], Ib[j])
        if not np.isfinite(Ia[j] + Ib[j]):
            continue
        use = np.isfinite(Wa[j]) & np.isfinite(Wb[j]) & (g > top + max(margin, 0.12 * top))
        for a, b in avoid:
            use &= (g < a - margin) | (g > b + margin)
        k, M, S, n = np.flatnonzero(use), np.zeros((8, 8)), np.zeros(8), 0
        for seg in np.split(k, np.flatnonzero(np.diff(k) > 1) + 1) if len(k) else ():
            if len(seg) < 6:
                continue
            x = g[seg]
            F, slope = _local(x, 0.5 * (Wa[j][seg] + Wb[j][seg]), w)
            sq, add = Ia[j] ** 2 - Ib[j] ** 2, Ia[j] + Ib[j]
            X = np.stack([2 * slope, -slope * sq / (2 * x), -slope * add / x, -slope * (Ia[j] - Ib[j]), -slope * sq / (2 * mid), -slope * add / mid, F, Wa[j][seg] - Wb[j][seg]], axis=1)
            M, S, n = M + X.T @ X, S + X.sum(axis=0), n + len(seg)
            rough.append(1.4826 * float(np.median(np.abs(np.diff(X[:, 7], 2)))) / np.sqrt(6))
        if M[0, 0] > 0:
            for q, v in ((out, M), (tot, S), (num, n), (ids, j)):
                q.append(v)
    return np.array(out), np.array(tot), np.array(num, float), np.array(ids, int), max(float(np.median(rough)) ** 2, 1e-300) if rough else 0.0


def _least(A, b, pull):
    """解 A x = b；pull：把 κ、α、β 輕輕往 0 拉。資料分得出來的時候沒有影響；正負一樣大的樣品這幾欄和 δ 分不開，就當作 0。"""
    A = A + np.diag(pull)
    s = np.sqrt(np.diag(A))
    s = np.where(s > 0, s, 1.0)
    return np.linalg.lstsq(A / np.outer(s, s), b / s, rcond=1e-10)[0] / s


def _rows(o):
    """δ、κ、α、β、ε 各是哪幾欄合起來的（真的 Ic 要先知道 δ = o）。"""
    P = np.zeros((5, 7))
    P[0, 0] = P[1, 1] = P[2, 3] = P[3, 4] = P[4, 6] = 1.0
    P[1, 2], P[2, 0], P[3, 5] = o, -o, o
    return P


def _solve(M, on):
    """合起來的 8 × 8（已經除以雜訊²）→ [δ, κ, α, β, ε]。on：κ、α、β、ε 哪幾個放進去。δ 自己要對得上（算 κ、α、β 那幾欄的時候用的就是它）。"""
    k0 = [0] + [i for i, w in enumerate(on, 1) if w]
    pull = np.array([0.0, 1.0, 1.0, 1.0, 0.0])

    def at(o):
        P = _rows(o)
        A, b, c = P @ M[:7, :7] @ P.T, P @ M[:7, 7], np.zeros(5)
        c[k0] = _least(A[np.ix_(k0, k0)], b[k0], pull[k0])
        if not 0.0 <= c[1] <= 1.0:                                          # κ 只可能是 0～1：超出去就停在邊上
            c[1], k = min(max(c[1], 0.0), 1.0), [i for i in k0 if i != 1]
            c[k] = _least(A[np.ix_(k, k)], b[k] - c[1] * A[k, 1], pull[k])
        return c
    x0, c = 0.0, at(0.0)
    f0 = x1 = float(c[0])
    for _ in range(12):                                                      # 幾乎是直線：兩、三次就到
        c = at(x1)
        f1 = float(c[0]) - x1
        if abs(f1) < 1e-5 * (abs(x1) + abs(f0) + 1e-300) or f1 == f0:
            break
        x0, x1, f0 = x1, x1 - f1 * (x1 - x0) / (f1 - f0), f1
    return np.concatenate([[x1], at(x1)[1:]])


MODELS = tuple((*m, e) for e in (0, 1) for m in ((0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0), (0, 1, 1), (1, 1, 1)))      # κ、α、β、ε


def _twins(r, Ia, Ib, at, step, cuts):
    """配對：r[磁場] = 只看那一個磁場算出來的零點 = 真的 δ + 跟著 Ic 變的那些（Ic⁺、|Ic⁻| 對調就變號）。零點是 o 的時候，找 Ic⁺、|Ic⁻| 剛好對調的兩個磁場，
    平均起來就只剩 δ；算出來的 est(o) 和 o 一樣的地方才是答案（跳上去之後的電壓只看「比 Ic 大多少」的樣品，est 會跟著 o 走，所以要找對得上的）。
    → (零點, 誤差)；配不起來、或跟著 o 走分不出來 → None。"""
    n, far = len(r), max(8 * step, 0.06 * float(np.max(Ia + Ib)))
    o = at + np.linspace(-far, far, 41)
    P, N = Ia + o[:, None], Ib - o[:, None]                                  # [試的 o, 磁場]
    d = np.abs(P[:, :, None] - N[:, None, :]) + np.abs(N[:, :, None] - P[:, None, :])
    lim = np.maximum(3 * step, 0.02 * (Ia + Ib))

    def meet(use):
        q = d[:, use][:, :, use]
        k = q.argmin(axis=2)
        ok = np.take_along_axis(q, k[:, :, None], 2)[:, :, 0] < lim[use]
        some = ok.sum(axis=1)
        go = np.flatnonzero(some >= max(6, 0.3 * len(use), 0.6 * some.max()))    # 配得到的磁場夠多的 o 才算
        if len(go) < 3:
            return np.nan
        y = np.array([np.median(0.5 * (r[use][ok[i]] + r[use][k[i][ok[i]]])) for i in go]) - o[go]
        near = np.abs(y).argmin()
        go, y = go[max(near - 3, 0):near + 4], y[max(near - 3, 0):near + 4]
        b, a = np.polyfit(o[go] - at, y, 1) if len(go) >= 3 else (0.0, 0.0)
        x = at - a / b if b < -0.15 else np.nan
        return x if o[go[0]] - step <= x <= o[go[-1]] + step else np.nan
    x = meet(np.arange(n))
    got = np.array([meet(np.setdiff1d(np.arange(n), cut)) for cut in cuts]) if np.isfinite(x) else np.array([np.nan])
    if not np.isfinite(got).all():
        return None
    return x, float(np.sqrt((len(cuts) - 1) / len(cuts) * ((got - got.mean()) ** 2).sum()))


def _once(g, Wa, Wb, Ia, Ib, avoid, step):
    """→ (δ, 誤差, 用到哪幾個磁場) 或 None。電壓怎麼跟著 Ic 變有好幾種說法，都擬合：簡單的一樣合就用簡單的，一樣合的幾種差多少算進誤差。
    再用「配對」對一次：Ic⁺、|Ic⁻| 剛好對調的兩個磁場（磁場反過來的那一邊）加起來，凡是跟著 Ic 變的都抵消，不用管是哪一種說法。兩種算法差多少也算進誤差
    （零磁場也有二極體效應的樣品配不準，兩種會不一樣 → 誤差變大，寧可說看不出來）。"""
    M, S, n, ids, var = _grams(g, Wa, Wb, Ia, Ib, avoid, 3 * step)
    if len(ids) < 6 or not M[:, 0, 0].sum() > 0:
        return None
    keep, tau = np.arange(len(ids)), 0.0

    def each(tau):                                                           # 每一條自己的零點也有誤差（tau²）：同一條的點不是各自獨立的
        w = tau / (var + n * tau)
        return (M - w[:, None, None] * np.einsum("ji,jk->jik", S, S)) / var
    for _ in range(3):
        c = _solve(each(tau)[keep].sum(axis=0), (1, 1, 1, 1))
        r = (S[:, 7] - S[:, :7] @ (c @ _rows(c[0]))) / n                     # 每個磁場平均還差多少（V）
        s = 1.4826 * float(np.median(np.abs(r[keep] - np.median(r[keep])))) + 1e-300
        tau = max(s ** 2 - var / float(np.median(n)), 0.0)
        new = np.flatnonzero(np.abs(r - np.median(r[keep])) <= 5 * s)
        if len(new) < 6 or np.array_equal(new, keep):
            break
        keep = new
    G = each(tau)
    Gs, fits = G[keep].sum(axis=0), []
    for on in MODELS:
        c = _solve(Gs, on)
        v = c @ _rows(c[0])
        fits.append((float(Gs[7, 7] - 2 * v @ Gs[:7, 7] + v @ Gs[:7, :7] @ v) + 4 * sum(on), on, float(c[0])))      # 多一個參數要多合 4（約兩倍誤差）才值得
    best = min(fits)
    near = [q[2] for q in fits if q[0] <= best[0] + 6]                       # 差不多一樣合的
    cuts = np.array_split(keep, min(BLOCKS, len(keep) // 2))
    got = np.array([_solve(G[np.setdiff1d(keep, cut)].sum(axis=0), best[1])[0] for cut in cuts])
    err = float(np.sqrt((len(cuts) - 1) / len(cuts) * ((got - got.mean()) ** 2).sum()))
    err = float(np.hypot(err, max(abs(x - best[2]) for x in near)))
    c = _solve(Gs, best[1])
    v = c @ _rows(c[0]) - np.eye(7)[0] * c[0]                                # 只剩跟著 Ic 變的那幾項：換算成電流有多大，說法不會完全對，算 3 % 進誤差
    v[6] = 0.0
    err = float(np.hypot(err, 0.03 * np.sqrt(np.mean(((M[keep, 0, :7] @ v) / M[keep, 0, 0]) ** 2))))
    two = _twins(M[keep, 0, 7] / M[keep, 0, 0], Ia[ids[keep]], Ib[ids[keep]], best[2], step, np.array_split(np.arange(len(keep)), len(cuts)))
    if two is None:
        return best[2], err, ids[keep]
    gap = two[0] - best[2]                                                   # 兩種算法取中間（配對的誤差大就少看一點），差多少算進誤差
    both = err ** 2 + two[1] ** 2
    return best[2] + gap * (min(0.5, err ** 2 / both) if both > 0 else 0.5), float(np.hypot(err, 0.5 * gap)), ids[keep]      # both = 0：一點雜訊都沒有的編的資料


def move(g, W, by):
    """每一條往右移 by（A）：換成真的電流。"""
    return np.array([np.interp(g, g + by, w, left=np.nan, right=np.nan) for w in W])


def estimate(g, Va, Vb, Ia, Ib, avoid=(), Rs=0.0):
    """g：電流格點（A，由小到大）；Va、Vb[磁場, 電流]：同一個磁場的 I⁺、I⁻ 那一條（I⁻ 的已經翻成正的）；Ia、Ib：每個磁場的 Ic⁺、|Ic⁻|；
    avoid：不隨磁場動的轉變 [(從, 到)…]；Rs：串聯的電阻（兩邊同一條線路，用同一個）。
    → dict(off = 真的電流比設定的多多少 A, err, n = 用了幾個磁場, lo、hi = 用到的電流, sure = 超過三倍誤差)；看不出來 → None。"""
    g, Ia, Ib = np.asarray(g, float), np.asarray(Ia, float), np.asarray(Ib, float)
    if len(g) < 24 or len(Va) < 6:
        return None
    step = float(np.median(np.diff(g)))
    half = 0.5 * np.fmin(Ia, Ib)
    Wa, Wb = (np.asarray(V, float) - Rs * g for V in (Va, Vb))
    Wa, Wb = Wa - _plateau(Wa, g, half)[:, None], Wb - _plateau(Wb, g, half)[:, None]
    got = _once(g, Wa, Wb, Ia, Ib, avoid, step)
    if got is None:
        return None
    off, err, use = got
    o0, f0, slope = 0.0, off, -1.0
    for _ in range(5):                                                       # 差很多的時候一次算不準（曲線是彎的）：照算出來的移回去，看還差多少，再往對得上的地方走
        if abs(off) < 0.3 * step:
            break
        more = _once(g, move(g, Wa, off), move(g, Wb, -off), Ia + off, Ib - off, avoid, step)
        if more is None:
            break
        if off != o0:
            slope = float(np.clip((more[0] - f0) / (off - o0), -1.5, -0.3))
        o0, f0 = off, more[0]
        off, err, use = off - more[0] / slope, more[1] / min(-slope, 1.0), more[2]
        if abs(off - o0) < 0.1 * step:
            break
    err = max(err, FLOOR * step)
    good = np.isfinite(Wa).any(axis=0) & np.isfinite(Wb).any(axis=0)
    return dict(off=off, err=err, n=len(use), lo=float(np.min(np.fmax(Ia, Ib)[use])), hi=float(g[good][-1]), sure=abs(off) > SURE * err)
