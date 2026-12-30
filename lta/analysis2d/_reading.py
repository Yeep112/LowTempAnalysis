"""Ic 讀在哪裡、準到哪裡（v2.191.0，使用者 2026-12-28）。

描線標的是「剛開始跳起來的那一點」（使用者的定義）= 還在零電壓的最後一點，真正的在它和下一點之間，所以平均少半格電流，I⁺ − I⁻ 少一格。
慢慢抬起來的不一樣：電壓要超過雜訊好幾倍才看得到，雜訊越大標得越晚。兩種都可以算回來：
  · 下一點就跳很高 → 兩點的中間，± 半格；
  · 慢慢抬起來 → 用抬起來的那一小段往回推到零電壓：V² 對 I² 是直線（RSJ）、V 對 I 是直線，哪一種合就用哪一種，兩種都合就把差別算進誤差。
編的樣品（電流一格 5 μA、雜訊 1～20 μV，一格跳上去／RSJ／直線抬起來）：校正前偏 −2.6～+17 μA，校正後 1.5 μA 以內，± 蓋得住八成以上。
雜訊比「一格電流的電壓變化」大好幾倍時推不準，± 會很大。
被溫度弄圓的（還沒到 Ic 就先有電壓）是另一回事：要看「扣掉熱擾動」，這裡不管。

切換電流每次掃本來就會差一點（熱擾動讓它提早跳，早多少是隨機的），這個比「讀在哪一格」大的時候，只寫讀數的誤差會小太多：編的樣品隨機跳一格，
真值只有不到四成落在 ± 裡。所以 ± 取「讀數」和「點和點之間的跳動（`scatter`）」比較大的那個（v2.192.0）：1 倍約七成、2 倍約九成五。
"""
from __future__ import annotations

import numpy as np

def minus(a, b):
    """a − b；差不到兩個數字的十億分之一 = 完全一樣，寫 0（v2.205.0：以前正負完全一樣的樣品會寫「差 −2.03×10⁻¹⁴ μA、−0 %」）。"""
    a, b = np.asarray(a, float), np.asarray(b, float)
    with np.errstate(invalid="ignore"):
        return np.where(np.abs(a - b) <= 1e-9 * (np.abs(a) + np.abs(b)), 0.0, a - b)


def signed(v, how=".3g"):
    """有正負號的數字；0 就是 0（不寫 +0、−0）。"""
    return "0" if float(f"{v:{how}}") == 0 else f"{v:+{how}}"


def pct(v, dec=0):
    """有正負號的百分比；四捨五入之後是 0 就寫 0，算不出來的（兩邊都是 0）寫 —。"""
    return "—" if v != v else f"{signed(round(float(v), dec), f'.{dec}f')} %"


HIGH = 25.0        # 下一點就比雜訊高這麼多倍 = 一格就跳上去
BACK = 12          # 往回推最多幾格


def scatter(y):
    """一條描線點和點之間的跳動（二次差分的中位數；線本身的彎曲、少數幾個跳點不算）。"""
    y = y[np.isfinite(y)]
    return float(1.4826 * np.median(np.abs(np.diff(y, 2))) / np.sqrt(6)) if len(y) > 5 else 0.0


def wobble(y, step, breaks=()):
    """每次切換的電流隨機差多少（標準差）→ (σ, σ 的誤差, 看得出來嗎)（A；v2.199.0）。
    用旁邊三點的二次差分：線本身的彎曲抵消掉；電流一格一格讀的那一份（格子 ÷ √12）扣掉；breaks = 跳點在第幾個磁場之後（磁通跳動，不是切換的隨機）：跨過它的不算。
    編的線量過：σ 是 0.4～3 格都準（差 0.03 格以內）；比半格小的可能混了沒找到的小跳點，只說「小於」。"""
    y = np.asarray(y, float)
    d = np.diff(y, 2) / np.sqrt(6)
    for k in breaks:                                                         # 第 k、k+1 點之間跳：用到這兩點的三個一組都拿掉
        d[max(k - 1, 0):k + 1] = np.nan
    d = d[np.isfinite(d)]
    if len(d) < 12 or not step > 0:
        return np.nan, np.nan, False
    top = 4.0 * max(1.4826 * float(np.median(np.abs(d))), 0.5 * step)        # 單獨描錯的一點：不要讓它決定
    s = float(np.sqrt(max(np.mean(np.clip(d, -top, top) ** 2) - step ** 2 / 12, 0.0)))
    return s, s / np.sqrt(len(d)), s >= 0.5 * step


def ohmic(V, noise, at, g):
    """哪幾條從 I = 0 就是一條直線、而且夠陡 = 那個磁場沒有超導，Ic 是 0（v2.207.0）。V：扣掉串聯電阻的；at：標在第幾格（−1 = 沒有）。
    以前寫的是「雜訊蓋住的那一點電流」（編的，8 個磁場真的沒有超導，寫 16～28 μA），找磁場中心、看不對稱都會被拉偏。
    直線要從零電壓出發、每一點都在雜訊裡；真的有一小段零電壓的（跳上去、RSJ）在標的那一點之前會差好幾倍雜訊，不會算進來。"""
    n, m = V.shape
    out, at = np.zeros(n, bool), np.asarray(at)
    rows = np.flatnonzero((at >= 0) & (at < 0.25 * m)) if noise > 0 and m >= 24 else []
    if not len(rows):
        return out
    with np.errstate(all="ignore"):
        flat = [float(np.nanmedian(V[r, :max(3, int(0.6 * at[r]))])) for r in np.flatnonzero(at >= 0.25 * m)]
    got = []
    for r in rows:
        k = np.flatnonzero(np.isfinite(V[r, :min(m, max(3 * int(at[r]) + 3, 16))]))
        if len(k) < 12:
            continue
        w = max(1, m // 60)
        j = min(m - 1 - w, 3 * int(k[-1]))                                 # 再往外看三倍遠：還在同一條直線上（更外面 bulk、引線自己的轉變不算）
        end = V[r, max(j - w, 0):j + w + 1]
        x, y = g[k], V[r, k]
        dx = x - x.mean()
        s = float((dx * y).sum() / (dx ** 2).sum())
        a = float(y.mean() - s * x.mean())
        q = V[r, :min(m, max(int(k[-1]) + 1, 48))]
        q = q[np.isfinite(q)]
        own = max(noise, 0.9 * 1.4826 * float(np.median(np.abs(np.diff(q, 2)))) / np.sqrt(6))      # 正常態的雜訊常常比零電壓那一段大：照這一條自己的（多看幾格才估得準，所以打九折）
        chi = float(((y - a - s * x) ** 2).sum()) / (len(k) - 2) / own ** 2
        ea = own * float(np.sqrt(1 / len(k) + x.mean() ** 2 / (dx ** 2).sum()))
        if chi < 1.3 + 2 * np.sqrt(2 / len(k)) and abs(s) * g[j] > 0.5 * abs(float(np.nanmedian(end)) - a) and abs(s) * x[-1] > 6 * own:
            got.append((r, a, ea))
    zero = float(np.median(flat)) if len(flat) >= 3 else float(np.median([a for _r, a, _e in got])) if got else 0.0
    for r, a, ea in got:
        out[r] = abs(a - zero) < 3 * ea + 0.5 * noise
    sure = out.copy()
    for r in np.flatnonzero(~sure & (at >= 0)):                               # 夾在中間、標的地方也一樣小的那一條：雜訊剛好大一點沒過，同一件事
        near = [j for j in range(max(r - 2, 0), min(r + 3, n)) if sure[j]]
        out[r] = bool(near) and near[0] < r < near[-1] and at[r] <= 1.3 * at[near].max() + 1
    return out


def _line(x, y, w):
    """加權直線 → (斜率, y = 0 的 x, 每個自由度的 χ²)。"""
    W = w ** 2
    a, b = np.sum(W * x) / W.sum(), np.sum(W * y) / W.sum()
    dx = x - a
    s = float(np.sum(W * dx * (y - b)) / max(np.sum(W * dx ** 2), 1e-300))
    return s, (a - b / s if s > 0 else np.nan), float(np.sum((w * (y - b - s * dx)) ** 2)) / max(len(x) - 2, 1)


def _start(x, y, top, noise, most=150):
    """x、y：標的那一點和它之前；top：後面馬上看到多高 → 最早可能從哪裡開始慢慢上去（A）：從那裡一條直線爬到 top，和量到的還合得來（兩倍標準差以內）。
    之前都還是 0（一格跳上去的小台階）→ 就是標的那一點（v2.211.0；以前先跳幾 μV 的會寫成 ± 十幾 μA）。"""
    ok = np.isfinite(y)
    x, y = x[ok], y[ok]
    f = max(1, len(x) // most)                                                # 點很密的先合起來看
    if f > 1:
        k = len(x) % f
        x, y, noise = x[k:].reshape(-1, f).mean(axis=1), y[k:].reshape(-1, f).mean(axis=1), noise / np.sqrt(f)
    if len(x) < 4:
        return float(x[-1]) if len(x) else np.nan
    r = x[:-1]
    left = y - top * np.clip((x - r[:, None]) / (x[-1] - r)[:, None], 0.0, 1.0)
    chi = np.r_[((left - left.mean(axis=1, keepdims=True)) ** 2).sum(axis=1), ((y - y.mean()) ** 2).sum()] / noise ** 2      # 最後一個 = 一格跳上去
    return float(np.r_[r, x[-1]][np.flatnonzero(chi <= chi.min() + 4.0)[0]])


def center(V, noise, at, g):
    """V：扣掉串聯電阻的每一條；at：每一條標在第幾格（−1 = 沒有）；g：電流格點 → (要加多少, ± 多少)（A；沒有標的 = NaN）。"""
    n, m = V.shape
    shift, err = np.full(n, np.nan), np.full(n, np.nan)
    if m < 8:
        return shift, err
    n0, step = max(3, min(int(0.03 * m), 12)), float(np.median(np.diff(g)))
    for i in np.flatnonzero(np.asarray(at) >= 0):
        q = int(at[i])
        half = 0.5 * float(g[q + 1] - g[q]) if q + 1 < m else 0.5 * step
        shift[i], err[i] = half, half
        if q < 2 or q + 5 >= m or not noise > 0:
            continue
        base = V[i, :max(n0, int(0.6 * q))]
        base = base[np.isfinite(base)]
        zero = base.mean() if len(base) else 0.0
        u = V[i, q + 1:min(q + 16, m)] - zero
        x, ok = g[q + 1:min(q + 16, m)], np.isfinite(u)
        if ok.sum() < 4 or not ok[0]:
            continue
        sign = 1.0 if np.median(u[ok][:5]) >= 0 else -1.0
        u = u * sign
        if u[0] > HIGH * noise:
            continue
        big = np.flatnonzero(u > HIGH * noise)
        e = max(int(big[0]) + 1 if len(big) else 14, 4)
        x, u = x[:e][ok[:e]], u[:e][ok[:e]]
        if len(x) < 4:
            continue
        sa, ra, ca = _line(x ** 2, u ** 2 - noise ** 2, 1.0 / np.maximum(2.0 * np.abs(u) * noise, 2.0 * noise ** 2))
        sb, rb, cb = _line(x, u, np.full(len(x), 1.0 / noise))
        x0 = g[max(q - BACK, 0):q + 1]                                       # 推回去的線在標的那一點之前就該有電壓：和量到的比，對不上 = 其實是一格跳上去的
        u0, got = sign * (V[i, max(q - BACK, 0):q + 1] - zero), []
        for r, c, d, before in ((float(np.sqrt(ra)) if sa > 0 and ra > 0 else np.nan, ca, noise * max(float(np.median(u)), noise) / max(sa * np.sqrt(max(ra, 0.0)), 1e-300) if ra > 0 else np.inf,
                                 lambda r: np.sqrt(np.maximum(sa * (x0 ** 2 - r ** 2), 0.0))),
                                (float(rb) if sb > 0 else np.nan, cb, noise / max(sb, 1e-300), lambda r: np.maximum(sb * (x0 - r), 0.0))):
            if np.isfinite(r) and r > g[q] - BACK * step:
                want = before(r)
                if float(np.nansum((u0 - want) ** 2 - u0 ** 2)) <= 6.0 * noise ** 2:
                    got.append((c, min(r, float(g[q + 1])), d))
        if not got:
            if float(np.nanmedian(u[:2])) <= 6.0 * noise:                    # 這裡的電壓只有雜訊的幾倍（v2.208.0；以前一律寫 ± 半格）：電阻太小、雜訊太大的，可能更早就開始慢慢上去了
                back = float(g[q]) - _start(g[:q + 1], sign * V[i, :q + 1], float(np.nanmedian(u[:3])), noise)
                if back > 2.0 * half:
                    shift[i], err[i] = -0.5 * back, 0.5 * back + half
            continue
        c, r, d = min(got)
        near = [w[1] for w in got if w[0] < 2.5 * max(c, 1.0)]
        shift[i] = r - g[q]
        err[i] = float(np.sqrt(half ** 2 + (0.5 * (max(near) - min(near))) ** 2 + min(d, 2.0 * BACK * half) ** 2))
    return shift, err
