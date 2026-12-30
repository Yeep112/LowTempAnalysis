"""單獨跳開的點不拿來擬合；從高電流那一段分開「過剩電流」和「RSJ 本來就有的彎」（v2.206.0，使用者 2026-12-30「1-13」第 5、6 項）。

calm：單獨跳開的一兩點（放大器換檔、雜訊尖峰）不拿來擬合直線。編的 I–V 裡 2 % 的點是跳點：最小平方的 I_exc 差 40 %，拿掉以後差 0.4 %。
只看前後幾點，不管整條長什麼樣子：台階、轉變、彎的曲線都不會被拿掉；沒有跳點的時候和最小平方一模一樣。

high_bias：V = R·√(I² − κ·I_c²) − R·I_x。κ = 1：過阻尼接面（RSJ）本來的彎；κ = 0：一跳上去就在直線上；I_x：過剩電流。
直接用一條直線擬合過阻尼接面，只掃到 3 倍 I_c 時 80 Ω 會寫成 96.5，還多出一個假的過剩電流 I_c²/I。兩種一起擬合，資料分得出來就用合的那一種，
分不出來就照直線、把差多少算進誤差。只用 numpy。
"""
from __future__ import annotations

import numpy as np

FAR = 7.0                # 離前後幾點連起來的線幾倍雜訊才算跳點
SHARE = 0.15             # 超過這麼多點都離得很遠：不是跳點，是別的形狀


def _runs(bad):
    """連續的 True → [(從, 到)…]（到不含）。"""
    d = np.diff(np.r_[0, bad.astype(int), 0])
    return list(zip(np.flatnonzero(d > 0), np.flatnonzero(d < 0)))


def _off(u, v):
    """每一點離「前後各一、二、三點連起來」多遠（三條取中間：旁邊也有一點跳開沒關係；直的、慢慢彎的都是 0）。兩頭各三點用最邊上九點的直線。u 由小到大。"""
    n = len(u)
    p = np.full((3, n), np.nan)
    for h in (1, 2, 3):
        i = np.arange(h, n - h)
        du = u[i + h] - u[i - h]
        f = np.where(du > 0, (u[i] - u[i - h]) / np.where(du > 0, du, 1.0), 0.5)
        p[h - 1, i] = v[i - h] + f * (v[i + h] - v[i - h])
    d = np.zeros(n)
    d[3:n - 3] = v[3:n - 3] - np.median(p[:, 3:n - 3], axis=0)
    for k, mine in ((np.arange(9), np.arange(3)), (np.arange(n - 9, n), np.arange(n - 3, n))):
        i, j = np.triu_indices(9, 1)
        du = u[k][j] - u[k][i]
        a = float(np.median((v[k][j] - v[k][i])[du > 0] / du[du > 0])) if (du > 0).any() else 0.0
        d[mine] = v[mine] - a * u[mine] - np.median(v[k] - a * u[k])
    return d


def calm(x, y, far=FAR):
    """→ [n] True = 拿來擬合的點。整條曲線都給（不要先切範圍：超導那一段的跳點電壓很大，切了之後看起來像正常態）。x、y 不能有 NaN。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    n = len(x)
    keep = np.ones(n, bool)
    if n < 15 or not np.ptp(x) > 0:
        return keep
    o = np.argsort(x, kind="stable")
    u, v, most = x[o], y[o], min(3, max(1, n // 40))
    d = _off(u, v)
    s = max(1.4826 * float(np.median(np.abs(d))), 1e-4 * float(np.ptp(np.percentile(v, [2, 98]))))
    bad, out = np.zeros(n, bool), np.abs(d) > far * s
    usual = 3.0 * float(np.percentile(np.abs(np.diff(v)), 90))                # 平常隔壁兩點就會差這麼多（一格一格的、很陡的）
    for i, j in _runs(out):                                                  # 真的跳開的是哪幾點：旁邊的可能只是被帶歪，一點、兩點、三點連著的都照前後看一次
        for a, b in ((a, a + w) for w in range(1, most + 1) for a in range(i, j - w + 1)):
            left, right = ([k for k in ks if not bad[k]] for ks in (range(max(a - 3, 0), a), range(b, min(b + 3, n))))
            if bad[a:b].any():
                continue
            if not left or not right:
                two = left or right                                          # 最頭、最尾：只算單獨一點
                gap = 0.0
                if b - a == 1 and len(two) == 3 and np.ptp(u[two]) > 0:      # 照旁邊三點的斜率接過來也差很多才算（最後一點隔得遠、曲線又彎的不是）
                    gap = min(abs(v[a] - np.median(v[two])), abs(v[a] - np.polyval(np.polyfit(u[two], v[two], 1), u[a])))
                bad[a:b] = gap > max(far * s, usual) and np.ptp(v[two]) < 0.3 * gap
                continue
            lo, hi = float(np.median(v[left])), float(np.median(v[right]))
            mid = v[a:b] - 0.5 * (lo + hi)                                   # 前後差不多高、只有中間這一兩點跳開才算（台階是前後不一樣高）
            bad[a:b] = np.abs(mid).min() > max(far * s, 1.5 * abs(hi - lo)) and (np.sign(mid) == np.sign(mid[0])).all()
    if bad.sum() > SHARE * n:
        return keep
    keep[o[bad]] = False
    return keep


def said(n):
    """拿掉幾點 → 一句話（沒有 → ""）。"""
    return f"{n} 個單獨跳開的點沒有拿來擬合" if n else ""


KAPPA = tuple(float(k) for k in np.linspace(0.0, 1.0, 21))


def high_bias(sides, Ic):
    """sides：[(I, V)…]，每一邊回到正常態的那一段（正、負分開，不用翻；跳點先用 calm 拿掉）；Ic：切換電流的上限（A，已經有電壓的第一點；nan = 不知道 → 只用直線）。
    → dict(R, dR, Ix, dIx, kappa, bend = 直線不合、用了 RSJ 的彎, unsure = 直線和 RSJ 的彎分不出來, span = I_x 可能的範圍, n,
            each = 每一邊的 (R, I_x), fits = 每一邊的 (|I|, |V|, 擬合的 |V|), top = 最大的電流) 或 None。"""
    use = []
    for I, V in sides:
        I, V = np.abs(np.asarray(I, float)), np.asarray(V, float)
        ok = np.isfinite(I) & np.isfinite(V)
        I, V = I[ok], V[ok] * (1.0 if np.nansum(V[ok]) >= 0 else -1.0)
        if len(I) >= 4 and np.ptp(I) > 0:
            use.append((I, V))
    if not use:
        return None
    n = sum(len(I) for I, _V in use)

    def fit(kappa):
        """每一邊自己的 R、I_x（正、負的零點可能差一點），κ 一起。"""
        rss, got = 0.0, []
        for I, V in use:
            u = np.sqrt(np.maximum(I ** 2 - kappa * Ic ** 2, 0.0)) if kappa else I
            c, s = float(u.mean()), float(np.ptp(u)) or 1.0
            A = np.stack([(u - c) / s, np.ones(len(u))], axis=1)
            q = np.linalg.lstsq(A, V, rcond=None)[0]
            r = V - A @ q
            rss += float(r @ r)
            R = q[0] / s
            got.append((R, c - q[1] / R if R > 0 else np.nan, A, s, c, q, r))
        return rss, got
    ks = KAPPA if np.isfinite(Ic) and Ic > 0 and min(I.min() for I, _V in use) > Ic else (0.0,)
    all_ = {k: fit(k) for k in ks}
    best = min(all_, key=lambda k: all_[k][0])
    for wide in (0.05, 0.005, 0.0005) if len(ks) > 1 else ():                 # 在最合的附近一層一層找細一點
        for k in np.linspace(max(best - wide, 0.0), min(best + wide, 1.0), 11):
            all_.setdefault(float(k), None)
            all_[float(k)] = all_[float(k)] or fit(float(k))
        best = min(all_, key=lambda k: all_[k][0])
    ks = tuple(sorted(all_))
    s2 = max(all_[best][0] / max(n - 2 * len(use) - (len(ks) > 1), 1), 1e-300)
    near = [k for k in ks if all_[k][0] <= all_[best][0] + 6 * s2]           # 差不多一樣合的
    kappa = 0.0 if 0.0 in near else best                                     # 直線就夠合 → 照直線（和以前一樣）
    mean = lambda k: (float(np.mean([g[0] for g in all_[k][1]])), float(np.mean([g[1] for g in all_[k][1]])))      # noqa: E731
    R, Ix = mean(kappa)
    var_R = var_x = 0.0
    for _R, _x, A, s, c, q, r in all_[kappa][1]:                             # 每一邊自己的誤差：I₀ = c − b·s/a
        cov = float(r @ r) / max(len(r) - 2, 1) * np.linalg.pinv(A.T @ A)
        a, b = q[0] / s, q[1]
        var_R += cov[0, 0] / s ** 2
        var_x += max(cov[1, 1] / a ** 2 + b ** 2 * cov[0, 0] / s ** 2 / a ** 4 - 2 * b * cov[0, 1] / s / a ** 3, 0.0)
    m = len(use)
    other = [mean(k) for k in near]
    dR = float(np.hypot(np.sqrt(var_R) / m, max(abs(q[0] - R) for q in other)))
    dIx = float(np.hypot(np.sqrt(var_x) / m, max(abs(q[1] - Ix) for q in other)))
    return dict(R=R, dR=dR, Ix=Ix, dIx=dIx, kappa=kappa, bend=kappa > 0, unsure=0.0 in near and any(k > 0.5 for k in near), n=n,
                span=(min(q[1] for q in other), max(q[1] for q in other)), each=[(g[0], g[1]) for g in all_[kappa][1]],
                fits=[(I, V, V - g[6]) for (I, V), g in zip(use, all_[kappa][1])], top=float(max(I.max() for I, _V in use)))
