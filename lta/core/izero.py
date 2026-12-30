"""電流零點偏了多少（v2.206.0，使用者 2026-12-30「1-13」第 2 項）。

電流源設 0 的時候，樣品裡不一定真的是 0（儀器的零點、漏電流）。真的電流 = 設定的 + δ，所以量到的 I⁺ 少 δ、|I⁻| 多 δ：
I⁺ + I⁻ 每個磁場都多了 −2δ，看起來就像「零磁場也有的二極體效應」。編的一對（δ = 15 μA，最大 Ic 的 5 %）：真的 −236 μA 寫成 +262 μA。

怎麼從資料看出 δ：兩邊都已經回到正常態之後，電壓只看「真的電流」和「那一條真的 Ic」：V = F(I, Ic)，正、負一樣。
所以從 I⁺ 那張拿一條、I⁻ 那張拿一條，只要真的 Ic 一樣大（是不是同一個磁場沒關係），兩條 V 就要疊在一起。
零點偏 δ 的時候，I⁺ 那張的電流和 Ic 都要加 δ、I⁻ 那張都要減 δ → 試每一個 δ，看哪一個讓「Ic 一樣大的兩條」疊得最合。
  不用假設 V 怎麼跟著 Ic 變：RSJ 的彎、過剩電流、跳多高、發熱都不用管
  不用假設正、負對稱：真的有二極體效應的、量的時候 Ic 慢慢飄的都可以
正負差還可能混著別的，一起擬合：
  ε   兩張的放大倍率、溫度差一點 → 差跟著電壓變大
  β   正、負都往同一邊的電壓（電流大的時候樣品兩頭不一樣熱 → 熱電，∝ I²）。佔 1 % 就會像零點偏了最大 Ic 的 1.5 %。
      掃到兩倍 Ic 以上才分得開；分不開的當作它在 0 附近（±PRIOR），扣一部分、剩下的算進誤差
每一條的電壓零點用超導那一段（零電壓）扣掉，所以放大器的零點不會混進來。
看不出來的（不給數字）：沒有掃到回到正常態；電壓只看「比 Ic 大多少」的樣品（怎麼移都一樣合）；Ic 完全不隨磁場變。
誤差：把磁場切成八段，每次拿掉一段重算（block jackknife）。只用 numpy。

踩過的：第一版把每個磁場的正負差一起擬合四種「V 怎麼跟著 Ic 變」的說法；Ic 慢慢晃 5 % 的編的樣品八次有四次說零點偏了 +5 ~ +19 μA（真的 0）。
"""
from __future__ import annotations

import numpy as np

SURE = 3.0               # 要超過誤差的幾倍才說零點偏了
BLOCKS = 8
FLOOR = 0.15             # 誤差至少這麼多格電流（內插、Ic 只準到一格）
GRID = 0.07              # Ic 只準到一格：V 跟著 Ic 變得越多、零點看得越不清楚的，差越多（÷ 看得出來多少的平方；量出來的）
PARTS = 8                # 正常態那一段切成幾小段（每一段取平均）
PRIOR = 0.02             # 不變號的電壓（熱電、加熱不對稱）大概多大：掃到最大電流時正、負差電壓的幾成；資料自己看不出來的時候才用
TRY = 41                 # 第一輪試幾個零點
EDGE = 1.0               # 另一張最近的那一條差不到一格電流：只有一邊有也可以（Ic 幾乎不隨磁場變的樣品靠這個）
LEAST = 0.35             # 零點每差 1，兩條的差至少要變這麼多才看得出來（V 只看 I 的 = 2、RSJ 掃到 1.5 倍 Ic = 0.4；只看「比 Ic 大多少」的怎麼移都一樣合，雜訊會湊出 0.3）


def _plateau(W, g, upto):
    """每一條的零點：Ic 一半以下那一段的中位數（至少 4 點）。"""
    out = np.full(len(W), np.nan)
    for r in range(len(W)):
        k = np.flatnonzero((g <= upto[r]) & np.isfinite(W[r]))
        k = k if len(k) >= 4 else np.flatnonzero(np.isfinite(W[r]))[:4]
        if len(k):
            out[r] = float(np.median(W[r][k]))
    return out


def move(g, W, by):
    """每一條往右移 by（A）：換成真的電流。"""
    return np.array([np.interp(g, g + by, w, left=np.nan, right=np.nan) for w in W])


def _pieces(g, W, Ic, avoid, step):
    """兩張一起切：正常態（比 Ic 大一成二以上）的那一段切成幾小段 → ([(每一條每一段的平均 V, 斜率, 能不能用)、另一張的], 每一段的 I² × R ÷ 最大電流 = β 是 1 的時候多出來的電壓)；太短 → None。
    斜率：Ic 差不多大的十幾條取中位數（一條自己的太吵；RSJ 的剛過 Ic 很陡，要照 Ic 分）。"""
    low = [1.12 * i + 3 * step for i in Ic]
    if not any(np.isfinite(x).any() for x in low):
        return None
    m, i0 = len(g), int(np.searchsorted(g, min(float(np.nanmin(x)) for x in low if np.isfinite(x).any())))
    if m - i0 < 12:
        return None
    e = np.linspace(i0, m, max(2, min(PARTS, (m - i0) // 6)) + 1).round().astype(int)
    at = np.array([(g[lo:hi] ** 2).mean() for lo, hi in zip(e[:-1], e[1:])]) / g[-1]
    got = [[[], []], [[], []]]
    for lo, hi in zip(e[:-1], e[1:]):
        x = g[lo:hi]
        for q in (0, 1):
            clean = not any(x[0] < b + 3 * step and x[-1] > a - 3 * step for a, b in avoid[q])
            Y = W[q][:, lo:hi]
            ok = np.isfinite(Y).all(axis=1) & (x[0] >= np.where(np.isfinite(low[q]), low[q], np.inf)) & clean
            Y, t = np.where(ok[:, None], Y, 0.0), x - x.mean()
            got[q][0].append(np.where(ok, Y.mean(axis=1), np.nan))
            got[q][1].append(np.where(ok, Y @ t / (t @ t), np.nan))
    (Va, Sa), (Vb, Sb) = ((np.array(v).T, np.array(s).T) for v, s in got)
    c, S = np.concatenate(Ic), np.concatenate([Sa, Sb])
    for r in range(S.shape[1]):
        k = np.flatnonzero(np.isfinite(S[:, r]))
        if len(k) < 6:
            S[:, r] = np.nan
            continue
        o, w = k[np.argsort(c[k], kind="stable")], min(15, len(k) // 2 * 2 - 1)
        S[o, r] = np.median(np.lib.stride_tricks.sliding_window_view(np.pad(S[o, r], w // 2, mode="edge"), w), axis=1)
    out = []
    for V, s in ((Va, S[:len(Va)]), (Vb, S[len(Va):])):
        ok = np.isfinite(V) & (s > 0)
        out.append((np.where(ok, V, 0.0), np.where(ok, s, 0.0), ok))
    flat = np.concatenate([s[ok] for _v, s, ok in out])
    return out, at * float(np.median(flat)) if len(flat) else at


def _against(one, two, square, Ia, Ib, sign, O, step, mine, cuts):
    """one 的每一條，和 two 裡「真的 Ic 一樣大」的比（兩邊都要有靠近的，照 Ic 內插）→ e[塊, 第幾個 o, 條] = 差多少（換成電流）、
    x、y = 倍率差 ε、不變號的電壓 β 各會讓它差多少（× ε、× β）、sums = 同一條裡 x、y、e 一起變的 [xx, xy, yy, xe, ye]（合起來估 ε、β）。
    塊 0 = 全部，其他 = 拿掉那一段磁場（mine、cuts：one、two 的哪幾條）。"""
    (X, sX, okX), (Y, sY, okY) = one, two
    n, nb = len(X), len(cuts) + 1
    fx, fy = np.isfinite(Ia), np.isfinite(Ib)
    ca, cb, okY = np.where(fx, Ia, 0.0), np.where(fy, Ib, 0.0), okY & fy[:, None]
    okX = okX & fx[:, None]
    e_, x_, y_ = (np.full((nb, len(O), n), np.nan) for _k in range(3))
    sums = np.zeros((5, nb, len(O)))
    with np.errstate(all="ignore"):
        rel, rel2 = np.where(okX, X / sX, 0.0), np.where(okX, square[None, :] / sX, 0.0)
        for t, o in enumerate(O):
            d = (cb - sign * o)[None, :] - (ca + sign * o)[:, None]
            far = np.where(fy[None, :], np.abs(d), np.inf)
            near = far.min(axis=1)
            gap = np.maximum(np.where(d <= 0, far, np.inf).min(axis=1), np.where(d >= 0, far, np.inf).min(axis=1))      # 兩邊最近的都要有：只往外推的不算
            gap = np.where(near <= EDGE * step, np.minimum(gap, 2.5 * step), gap)                                         # 差不到一格的一邊有就可以
            fine = gap < np.maximum(6 * step, 0.08 * ca)
            h = np.where(fine, np.maximum(2.0 * step, 0.8 * gap), 1.0)[:, None]
            K = np.exp(-0.5 * (d / h) ** 2) * ((far < 2.5 * h) & fine[:, None])
            v = np.where(okY, Y + sign * o * sY, 0.0)                        # two 移到真的電流
            Q, both = okY.astype(float), np.concatenate([okY.astype(float), v], axis=1)
            w, part = Q.shape[1], np.empty((max(len(cuts), 1), 5, n, Q.shape[1]))
            for i, k in enumerate(cuts or [np.arange(len(Y))]):
                Kk, dk = K[:, k], d[:, k]
                a, b = Kk @ both[k], (Kk * dk) @ both[k]
                part[i] = a[:, :w], b[:, :w], (Kk * dk ** 2) @ Q[k], a[:, w:], b[:, w:]
            tot = part.sum(axis=0)
            S0, S1, S2, T0, T1 = np.moveaxis(np.concatenate([tot[None], tot[None] - part]) if cuts else tot[None], 1, 0)
            det = S0 * S2 - S1 ** 2
            est = np.where(det > 0.02 * S0 ** 2 * h[None] ** 2, (S2 * T0 - S1 * T1) / det, T0 / S0)
            ok = okX[None] & (S0 > 0.3)
            for i, k in enumerate(mine):
                ok[i + 1, k] = False
            e = np.where(ok, sign * (X - sign * o * sX - est) / sX, 0.0)
            x, y, many = np.where(ok, rel, 0.0), np.where(ok, rel2, 0.0), ok.sum(axis=2)
            em, xm, ym = (q.sum(axis=2) / many for q in (e, x, y))
            de, dx, dy = (np.where(ok, q - m_[:, :, None], 0.0) for q, m_ in ((e, em), (x, xm), (y, ym)))
            e_[:, t], x_[:, t], y_[:, t] = em, xm, ym
            sums[:, :, t] = [(p * q).sum(axis=(1, 2)) for p, q in ((dx, dx), (dx, dy), (dy, dy), (dx, de), (dy, de))]
    return e_, x_, y_, sums


def _best(E, O):
    """E[第幾個 o, 條]：差多少（剛好對的時候每一條都是 0）→ (零點, 從殘差算的誤差, 用了幾條, 看得出來多少)；找不到 → None。
    每一條對 o 幾乎是直線：斜率大的 = 看得出零點的，自動比較重；離得很遠的那幾條減輕。"""
    some = np.isfinite(E).sum(axis=1)
    if some.max() < 8:
        return None
    with np.errstate(all="ignore"):
        mid = np.where(some >= max(8, 0.3 * some.max()), [np.median(np.abs(y[np.isfinite(y)])) if n else np.inf for y, n in zip(E, some)], np.inf)
    at = int(np.argmin(mid))
    for _ in range(3):
        k = np.arange(max(at - 3, 0), min(at + 4, len(O)))
        k = k if len(k) >= 5 else np.arange(max(min(at - 3, len(O) - 5), 0), len(O))[:5]
        Y = E[k][:, np.isfinite(E[k]).all(axis=0)]
        if Y.shape[1] < 8:
            return None
        t = O[k] - O[k].mean()
        b, a, w, x = t @ Y / (t @ t), Y.mean(axis=0), np.ones(Y.shape[1]), 0.0
        for _i in range(15):
            x = -float((w * a * b).sum() / max((w * b ** 2).sum(), 1e-300))
            r = np.abs(a + b * x)
            s = 1.4826 * float(np.median(r)) + 1e-300
            w = 1 / (1 + (r / (2 * s)) ** 2)
        new = int(np.argmin(np.abs(O - O[k].mean() - x)))
        if new == at or abs(new - at) == 1:
            break
        at = new
    return float(O[k].mean() + x), float(s / np.sqrt(max((w * b ** 2).sum(), 1e-300))), Y.shape[1], -float(np.median(b))


def _seen(E, O):
    """零點每差 1，一條的差變多少（每一條的斜率，取中位數）：0 = 怎麼移都一樣合，看不出來。"""
    ok = np.isfinite(E)
    k = ok.sum(axis=0) >= 5
    if k.sum() < 8:
        return 0.0
    E, ok = np.where(ok, E, 0.0)[:, k], ok[:, k]
    n = ok.sum(axis=0)
    t = np.where(ok, O[:, None] - (ok * O[:, None]).sum(axis=0) / n, 0.0)
    return -float(np.median((t * E).sum(axis=0) / (t ** 2).sum(axis=0)))


def _scan(g, W, Ic, avoid, step, O, cuts):
    """→ (不管 β 的 [每一塊的 _best], 一起擬合 β 的, [每一塊在正中間那個零點的 β], 不管 β 的話 β = PRIOR 會讓零點差多少)；切不出正常態那一段 → None。
    塊 0 = 全部，其他 = 拿掉那一段磁場。"""
    got, square = _pieces(g, W, Ic, avoid, step) or (None, None)
    if got is None:
        return None
    (ea, xa, ya, sa), (eb, xb, yb, sb) = (_against(got[i], got[1 - i], square, Ic[i], Ic[1 - i], s, O, step, [c[i] for c in cuts], [c[1 - i] for c in cuts]) for i, s in ((0, 1), (1, -1)))
    xx, xy, yy, xe, ye = sa + sb
    e, x, y = (np.concatenate(q, axis=2) for q in ((ea, eb), (xa, xb), (ya, yb)))
    if _seen(e[0], O) < LEAST:                                         # 倍率還沒有扣之前就看不出來：後面的數字是倍率那一項湊出來的（干涉圖案的谷很尖，描線跨過去的那一兩條撐著的；v2.207.0）
        return None
    with np.errstate(all="ignore"):
        det = xx * yy - xy ** 2
        fit = det > 1e-4 * xx * yy
        only, beta = np.where(xx > 0, xe / xx, 0.0)[:, :, None], np.where(fit, (xx * ye - xy * xe) / det, np.nan)[:, :, None]
        eps = np.where(fit, (yy * xe - xy * ye) / det, np.nan)[:, :, None]
        tilt = e[0] - only[0] * x[0] - PRIOR * (y[0] - np.where(xx > 0, xy / xx, 0.0)[0][:, None] * x[0])
    plain, tilt = [_best(q, O) for q in e - only * x], _best(tilt, O)
    return plain, [_best(q, O) for q in e - eps * x - beta * y], beta[:, len(O) // 2, 0], abs(tilt[0] - plain[0][0]) if tilt and plain[0] else np.nan


def _jack(v):
    """拿掉一段磁場重算的那幾個值 → 誤差（block jackknife）；太多段算不出來 → None：靠那幾段撐著的，不能信。"""
    v = np.array([np.nan if q is None else q for q in v], float)
    v = v[np.isfinite(v)]
    return None if len(v) < 4 else float(np.sqrt((len(v) - 1) / len(v) * ((v - v.mean()) ** 2).sum()))


def _mix(got):
    """_scan 的結果 → (零點, 誤差, 用了幾條, 看得出來多少)；不能信 → None。
    β（正、負都往同一邊的電壓，例如熱電）和零點都會讓正負差多一塊：掃得寬才分得開。分得開就照擬合的扣；分不開就當作 β 在 0 附近（±PRIOR），扣一部分、剩下的算進誤差。"""
    plain, full, beta, tilt = got
    if plain[0] is None or sum(q is not None for q in plain[1:]) < max(4, len(plain) - 3):
        return None
    off, err, n, see = plain[0]
    rand = max(_jack([q and q[0] for q in plain[1:]]) or 0.0, err)
    b, sb = beta[0], _jack(beta[1:]) if np.isfinite(beta[1:]).sum() >= 4 else None
    if not np.isfinite(tilt):
        return None
    if full[0] is None or not np.isfinite(b) or sb is None:
        return off, float(np.hypot(rand, tilt)), n, see
    sb = 3 * sb                                                              # 內插、格子的誤差讓 β 的散布是 jackknife 的三倍左右（編的五種接面量的）
    more = full[0][0] - off                                                  # 一起擬合 β 之後零點差多少
    clear = abs(b) > 3 * sb
    left = sb if clear else PRIOR * sb / np.hypot(PRIOR, sb)                 # β 還剩多少不知道
    rand = max(rand, _jack([q and q[0] for q in full[1:]]) or 0.0) if clear else rand
    return off + more * (1.0 if clear else PRIOR ** 2 / (PRIOR ** 2 + sb ** 2)), float(np.hypot(rand, tilt * left / PRIOR)), n, see


def estimate(g, Va, Vb, Ia, Ib, avoid=(), Rs=0.0, Ba=None, Bb=None):
    """g：電流格點（A，由小到大）；Va、Vb[條, 電流]：I⁺、I⁻ 那一張（I⁻ 的已經翻成正的；幾條、哪些磁場不用一樣）；Ia、Ib：每一條的 Ic⁺、|Ic⁻|；
    avoid：不隨磁場動的轉變 [(從, 到)…]，或 [(從, 到, 哪一張 1／−1)…]；Rs：串聯的電阻（兩邊同一條線路，用同一個）；Ba、Bb：每一條的磁場（切段算誤差用，沒有給 = 照順序）。
    → dict(off = 真的電流比設定的多多少 A, err, n = 用了幾條, lo、hi = 用到的電流, sure = 超過三倍誤差)；看不出來 → None。"""
    g, Ia, Ib = np.asarray(g, float), np.asarray(Ia, float), np.asarray(Ib, float)
    if len(g) < 24 or min(len(Va), len(Vb)) < 6 or not (np.isfinite(Ia).sum() >= 4 and np.isfinite(Ib).sum() >= 4):
        return None
    step, W = float(np.median(np.diff(g))), []
    for V, I in ((Va, Ia), (Vb, Ib)):
        y = np.asarray(V, float) - Rs * g
        W.append(y - _plateau(y, g, 0.5 * np.where(np.isfinite(I), I, np.nanmin(I)))[:, None])
    Ba, Bb = (np.arange(len(v), dtype=float) if b is None else np.asarray(b, float) for b, v in ((Ba, Va), (Bb, Vb)))
    edge = np.quantile(np.concatenate([Ba, Bb]), np.linspace(0, 1, min(BLOCKS, max(4, min(len(Va), len(Vb)) // 3)) + 1))
    cuts = [tuple(np.flatnonzero((b >= lo) & ((b < hi) | (hi == edge[-1]))) for b in (Ba, Bb)) for lo, hi in zip(edge[:-1], edge[1:])]
    far = max(8 * step, 0.08 * float(np.nanmax(np.concatenate([Ia, Ib]))))

    def go(off, O, cuts):
        """移掉 off 之後還差多少。"""
        band = [[(x[0] + s * off, x[1] + s * off) for x in avoid if len(x) < 3 or x[2] == s] for s in (1, -1)]
        return _scan(g, [move(g, W[0], off), move(g, W[1], -off)] if off else W, [Ia + off, Ib - off], band, step, O, cuts)
    off = 0.0
    for _ in range(4):                                                       # 先找大概在哪裡（差很多的往那邊移了再找）
        got = go(off, np.linspace(-far, far, TRY), [])
        if not got or got[0][0] is None:
            return None
        off += got[0][0][0]
        if abs(got[0][0][0]) < 0.8 * far:
            break
    for _ in range(4):                                                       # 移過去再算一次：曲線是彎的，離得近才準；順便算誤差
        got = go(off, np.linspace(-1.5, 1.5, 7) * max(step, far / 20), cuts)
        new = _mix(got) if got else None
        if new is None:
            return None
        off += new[0]
        if abs(new[0]) < 0.3 * step:
            break
    if new[3] < LEAST:
        return None
    err = max(float(np.hypot(new[1], GRID * step / new[3] ** 2)), FLOOR * step, 0.03 * abs(off))
    good = np.isfinite(W[0]).any(axis=0) & np.isfinite(W[1]).any(axis=0)
    return dict(off=off, err=err, n=new[2], lo=float(min(np.nanmin(Ia), np.nanmin(Ib))), hi=float(g[good][-1]), sure=abs(off) > SURE * err)
