"""跳變留著的平滑（v2.203.0，使用者 2026-12-29 的影片：平滑按下去「好像沒有很有幫助」）。

一般的平滑（Savitzky–Golay、移動平均）把超導跳到正常態的那一步抹成視窗那麼寬：微分後的亮線變粗變淡、位置變糊，
色階又被抹寬的亮線撐大，弱的結構整個變黑。這裡先找出跳變在哪裡，跳變兩邊各自平滑、不跨過去：雜訊變小，跳變還是一格寬。

怎麼做（每一條各自算）：
1. 雜訊 σ：二次差分的中位數，分段算；先用寬鬆的門檻找出大的跳變，跳變兩邊各自算（正常態的雜訊常比超導那一段大很多，混在一起會把雜訊當成跳變）。
2. 找跳變：一步跳很大（和附近的斜率差超過 5 倍雜訊）；或左邊幾點、右邊幾點各配一條直線，在中間對不上超過 4.5 倍誤差、
   而且那一步自己就佔了大半（轉彎沒有這種一步 → 不切；切了反而多一根假的尖峰）。
3. 每一段各自平滑。視窗裡有窄的峰、折角時，大視窗的結果會和小視窗差超過雜訊 → 那幾點自己換小的視窗（峰不會被壓扁）。
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np

STEP, SMALL = 5.0, 4.5             # 幾倍雜訊、幾倍誤差才算跳變
SHARE = 0.4                        # 小的跳：那一步自己至少要佔兩邊差的幾成
WORSE = 4.0                        # 大視窗和小視窗差超過幾倍誤差 → 用小的
LEAST = 5                          # 一段至少幾點才平滑
ONE = 0.8         # 微分：五格裡上去的有八成在同一格才算一格的跳變
SIDE = 40                          # 估雜訊用幾點


@lru_cache(maxsize=256)
def _hat(n, deg):
    """n 個等間距的點配 deg 次多項式：擬合值 = 這個矩陣 @ 資料。"""
    A = np.vander(np.linspace(-1.0, 1.0, n), deg + 1)
    return A @ np.linalg.pinv(A)


@lru_cache(maxsize=256)
def _hat_slope(n, deg):
    """n 個等間距的點配 deg 次多項式：每兩點正中間的斜率（一格）= 這個矩陣（n − 1 列）@ 資料。"""
    t = np.linspace(-1.0, 1.0, n)
    mid = 0.5 * (t[1:] + t[:-1])
    dA = np.stack([(deg - k) * mid ** max(deg - k - 1, 0) if k < deg else 0 * mid for k in range(deg + 1)], axis=1)
    return dA @ np.linalg.pinv(np.vander(t, deg + 1)) * 2.0 / (n - 1)


@lru_cache(maxsize=64)
def _ahead(m):
    """m 個點的直線外插到下一個半格的權重（左邊那幾點用；右邊的反過來）。"""
    A = np.vander(np.arange(m, dtype=float), 2)
    return np.array([m - 0.5, 1.0]) @ np.linalg.pinv(A)


def noise(Y, block=SIDE):
    """每一點附近的雜訊大小 σ（每條自己算、分段的中位數）。很多點一模一樣的（電表最小的一階比雜訊大）：至少是一階的三成。"""
    Y = np.atleast_2d(np.asarray(Y, float))
    n = Y.shape[1]
    d2 = np.abs(Y[:, :-2] - 2 * Y[:, 1:-1] + Y[:, 2:]) / np.sqrt(6.0)
    k = max(d2.shape[1] // block, 1)
    edge = np.linspace(0, d2.shape[1], k + 1).astype(int)
    med = 1.4826 * np.stack([np.median(d2[:, a:b], axis=1) for a, b in zip(edge[:-1], edge[1:])], axis=1)
    mid = 0.5 * (edge[:-1] + edge[1:]) + 1
    sig = np.stack([np.interp(np.arange(n), mid, r) for r in med])
    least = np.array([_grain(r) for r in np.abs(np.diff(Y, axis=1))])
    return np.maximum(sig, least[:, None])


def _grain(r):
    """一格一格的差 r（≥ 0）→ 雜訊的下限：電表一階一階的（很多 0、其他都是同一個數的整數倍）→ 三成階；不是 → 只留計算的捨入。"""
    top = r.max()
    move = r[r > 1e-10 * top]
    if move.size < 3 or move.size > 0.9 * r.size:
        return 1e-10 * top
    q = np.percentile(move, 5)
    return 0.3 * q if np.mean(np.abs(move / q - np.round(move / q)) < 0.02) > 0.9 else 1e-10 * top


def _look(Y):
    """(每一格的步, 附近的斜率, 每一點的雜訊)：雜訊在大的跳變兩邊各自算。"""
    from numpy.lib.stride_tricks import sliding_window_view as win
    n = Y.shape[1]
    dy = np.diff(Y, axis=1)
    near = np.median(win(np.pad(dy, ((0, 0), (4, 4)), mode="edge"), 9, axis=1), axis=2)        # 附近的斜率（一格）
    sig = noise(Y)
    if n < 2 * SIDE:
        return dy, near, sig
    wide = win(np.pad(sig, ((0, 0), (SIDE, SIDE)), mode="edge"), 2 * SIDE + 1, axis=1).max(axis=2)            # 寬鬆：附近最大的雜訊
    big = np.abs(dy - near) > STEP * np.sqrt(2.0) * np.maximum(np.maximum(wide[:, :-1], wide[:, 1:]), 1e-300)
    for k in np.flatnonzero(big.any(axis=1)):
        at = np.concatenate([[0], np.flatnonzero(big[k]) + 1, [n]])
        grain = _grain(np.abs(dy[k]))
        for a, b in zip(at[:-1], at[1:]):
            if b - a >= SIDE // 2:                                       # 太短的那一段算不準：照原本估的
                sig[k, a:b] = np.maximum(noise(Y[k, a:b][None, :])[0], grain)
    return dy, near, sig


def breaks(Y, w, look=None):
    """跳變在哪裡：布林 (條數, 點數 − 1)；第 i 個 True = 第 i 和 i + 1 點之間有跳變。"""
    from numpy.lib.stride_tricks import sliding_window_view as win
    Y = np.atleast_2d(np.asarray(Y, float))
    n = Y.shape[1]
    if n < 9:
        return np.zeros((Y.shape[0], max(n - 1, 0)), bool)
    dy, near, sig = look or _look(Y)
    sig = np.maximum(sig[:, :-1], sig[:, 1:])
    out = np.abs(dy - near) > STEP * np.sqrt(2.0) * np.maximum(sig, 1e-300)
    m = int(np.clip(w // 2 + 1, 4, 8))
    if n > 2 * m:
        a = _ahead(m)
        V = win(Y, m, axis=1)
        L, R = V @ a, V @ a[::-1]                                        # L[j]：用第 j…j+m−1 點往右外插；R[j]：往左
        D = np.zeros_like(dy)
        gap = R[:, m:] - L[:, :-m]
        mid = slice(m - 1, n - m)
        D[:, mid] = np.abs(gap) / (np.sqrt(2.0 * np.sum(a * a)) * np.maximum(sig[:, mid], 1e-300))
        D[:, mid][(dy - near)[:, mid] * np.sign(gap) < SHARE * np.abs(gap)] = 0.0
        top = win(np.pad(D, ((0, 0), (m - 1, m - 1))), 2 * m - 1, axis=1).max(axis=2)
        # 一步的大跳附近，直線一定對不上：那是同一個跳變，不要再切
        close = win(np.pad(out, ((0, 0), (m, m))), 2 * m + 1, axis=1).any(axis=2)
        out |= (D > SMALL) & (D >= top) & ~close
    return out


def despike(Y):
    """單點的尖刺（跳出去、下一點就回來）→ 用兩邊的點連起來（v2.204.0，建議 7）。只給量電壓、電流的原始資料用：
    dV/dI 上一格寬的峰可能就是 Ic。往上跳了沒有回來的（超導 → 正常態）不動。"""
    Y = np.atleast_2d(np.asarray(Y, float)).copy()
    n = Y.shape[1]
    if n < 9:
        return Y
    dy, near, sig = _look(Y)
    for span in (1, 2):                                                  # 一點、兩點連在一起的
        L, R = Y[:, :n - span - 1], Y[:, span + 1:]
        s = np.maximum(sig[:, :n - span - 1], sig[:, span + 1:])
        flat = np.abs(R - L - (span + 1) * near[:, :n - span - 1]) <= STEP * np.sqrt(2.0) * s      # 前後兩點接得起來
        off = [Y[:, 1 + k:n - span + k] - (L + (R - L) * (k + 1) / (span + 1)) for k in range(span)]
        far = np.min(np.abs(off), axis=0) > np.maximum(1.5 * STEP * s, 3 * np.abs(R - L))
        for r, c in zip(*np.nonzero(flat & far & (np.sign(off[0]) == np.sign(off[-1])))):
            Y[r, c + 1:c + 1 + span] = L[r, c] + (R[r, c] - L[r, c]) * np.arange(1, span + 1) / (span + 1)
    return Y


def _slope(y, size, deg):
    """一段等間距的資料：每兩點中間，用附近 size 點（偶數）配一條 deg 次曲線 → (那裡的斜率, 變異 ÷ σ²)，都是 len(y) − 1 個。"""
    m, h = len(y) - 1, size // 2 - 1                                     # 視窗裡正中間的是第 h 個空格
    H = _hat_slope(size, min(deg, 2 if size < 9 else deg, size - 1))
    v = (H ** 2).sum(axis=1)
    out, var = np.empty(m), np.full(m, v[h])
    out[:h], out[m - h:] = H[:h] @ y[:size], H[size - 1 - h:] @ y[m + 1 - size:]
    var[:h], var[m - h:] = v[:h], v[size - 1 - h:]
    out[h:m - h] = np.convolve(y, H[h][::-1], "valid")
    return out, var


def plain_slopes(y, w, deg=2):
    """整條用同一個視窗的斜率（跳變也抹寬）：`slopes` 最多會把峰抹多寬，用這個算。"""
    y = np.asarray(y, float)
    size = min(int(w) + 1 + (int(w) % 2 == 0), len(y) - len(y) % 2)
    return _slope(y, size, deg)[0] if size >= 4 else np.diff(y)


def slopes(y, w, deg=2):
    """等間距的一條 → 每兩點中間的斜率（一格；len(y) − 1 個，和相鄰點差分放在同樣的位置）：平滑 w 點再微分，
    和 Savitzky–Golay 直接微分一樣安靜；跳變照樣一格寬，比視窗窄、又明顯比雜訊大的峰用小的視窗。"""
    y = np.asarray(y, float)
    n = len(y)
    out = np.diff(y)
    if n < LEAST or w < 3:
        return out
    from .lazy import median_filter
    w = min(int(w) + (int(w) % 2 == 0), n - (n % 2 == 0))
    sig = _look(y[None, :])[2][0] if n >= 9 else noise(y[None, :])[0]
    sig = np.maximum(sig, median_filter(sig, size=min(8 * SIDE, n) | 1, mode="nearest"))      # 一小段估的雜訊會剛好偏小：和附近比，取大的
    z, var, parts = (a[0] for a in _smooth(y[None, :], w, True))
    cut = parts[1:-1]
    sig2 = np.maximum(sig[cut], sig[cut - 1])
    far, near = np.minimum(cut + 2, n - 1), np.maximum(cut - 3, 0)
    whole = np.abs(y[far] - y[near] - (far - near) * np.median(out))      # 附近五格一共上去多少：大部分在同一格才是跳變；分幾格上去的是比較窄的峰
    back = np.abs(np.where(cut + 1 < n, y[np.minimum(cut + 1, n - 1)] - y[cut - 1], np.inf)) < 0.5 * np.abs(out[cut - 1])
    back |= np.abs(np.where(cut >= 2, y[cut] - y[np.maximum(cut - 2, 0)], np.inf)) < 0.5 * np.abs(out[cut - 1])       # 跳出去又回來（一點寬的峰）
    cut = cut[(np.abs(z[cut] - z[cut - 1]) > STEP * np.sqrt(var[cut] + var[cut - 1]) * sig2)      # 雜訊剛好大一點的地方不算跳：微分會變成尖刺
              & ((np.abs(out[cut - 1]) > ONE * whole - 2 * sig2) | back)]
    z = _smooth(y[None, :], w, parts=[np.concatenate([[0], cut, [n]])])[0]
    ends = np.concatenate([[0], cut, [n]])
    for a, b in zip(ends[:-1], ends[1:]):
        g, m = y[a:b], b - a - 1
        if m < 3:
            continue                                                     # 太短：照相鄰兩點的差
        d = out[a:b - 1].copy()
        small, keep, sg = [(d.copy(), np.full(m, 2.0))], np.ones(m, bool), np.maximum(sig[a:b - 1], sig[a + 1:b])
        for size in sorted({4, 6, max((w // 2 | 1) + 1, 6), w + 1}):      # 大的視窗算出來的斜率和小的合（差在雜訊裡）就用大的
            size = min(size, m + 1 - (m % 2 == 0))
            if size < 4:
                break
            s, v = _slope(g, size, deg)
            for s0, v0 in small:
                keep &= np.abs(s - s0) <= STEP * sg * np.sqrt(v0) + 1e-9 * np.abs(s0)
            d = np.where(keep, s, d)
            small.append((s, v))
        out[a:b - 1] = d
    out[cut - 1] = z[cut] - z[cut - 1]                                   # 跳多高：兩邊平滑過的相減
    return out


def keep_edges(Y, w, spikes=False):
    """每一條（最後一軸）平滑 w 點，跳變照原本。有缺的點（NaN）的那一條：只算有值的點。spikes：先把單點的尖刺拿掉（見 despike）。"""
    Y0 = np.asarray(Y, float)
    Z = np.atleast_2d(Y0).copy()
    go = (lambda a: _smooth(despike(a), w)) if spikes else (lambda a: _smooth(a, w))
    w = int(w or 0)
    w += (w % 2 == 0)
    ok = np.isfinite(Z)
    full = ok.all(axis=1)
    if w >= 3 and full.any():
        Z[full] = go(Z[full])
    if w >= 3:
        for k in np.flatnonzero(~full & (ok.sum(axis=1) >= LEAST)):
            Z[k, ok[k]] = go(Z[k, ok[k]][None, :])[0]
    return Z.reshape(Y0.shape)


def _smooth(Y, w, more=False, parts=None):
    """→ 平滑過的；more：連每一點還剩多少雜訊（變異 ÷ σ²）、切成哪幾段一起。parts：自己給切在哪裡。"""
    n = Y.shape[1]
    if n < LEAST:
        return Y.copy()
    w = min(w, n - (n % 2 == 0))
    look = _look(Y) if n >= 9 else (None, None, noise(Y))
    if parts is None:
        parts = [np.concatenate([[0], np.flatnonzero(c) + 1, [n]]) for c in breaks(Y, w, look)]
    sig = look[2]
    sizes = sorted({min(LEAST, w), max(w // 2 | 1, min(LEAST, w)), w})
    out, small = Y, [(Y, 1.0)]
    keep, left = np.ones(Y.shape, bool), np.ones(Y.shape)
    for size in sizes:                                                   # 從原始的、小的視窗開始，和每一個小的都合才換大的
        Z, v = _fit(Y, size, parts)
        for Z0, v0 in small:
            keep &= np.abs(Z - Z0) <= (STEP if Z0 is Y else WORSE) * sig * np.sqrt(np.maximum(v0 - v, 0.0)) + 1e-12 * np.abs(Z0)
        out, left = np.where(keep, Z, out), np.where(keep, v, left)
        small.append((Z, v))
    return (out, left, parts) if more else out


def _fit(Y, w, parts):
    """每一段各自用 w 點的二次曲線平滑。回傳 (結果, 每一點的變異 ÷ σ²)。段比 w 短：整段配一條；不到 5 點：照原本。"""
    from numpy.lib.stride_tricks import sliding_window_view as win
    n = Y.shape[1]
    h, deg = w // 2, min(2, w - 1)
    H = _hat(w, deg)
    d = np.diag(H)
    out, var = Y.copy(), np.full(Y.shape, d[h])
    out[:, h:n - h] = win(Y, w, axis=1) @ H[h]                           # 整條先平滑，跳變附近的下面重算
    for k, at in enumerate(parts):
        y = Y[k]
        for a, b in zip(at[:-1], at[1:]):
            size = b - a
            if size < LEAST:
                out[k, a:b], var[k, a:b] = y[a:b], 1.0
            elif size <= w:
                G = _hat(size, deg)
                out[k, a:b], var[k, a:b] = G @ y[a:b], np.diag(G)
            else:
                out[k, a:a + h], var[k, a:a + h] = H[:h] @ y[a:a + w], d[:h]
                out[k, b - h:b], var[k, b - h:b] = H[h + 1:] @ y[b - w:b], d[h + 1:]
    return out, var
