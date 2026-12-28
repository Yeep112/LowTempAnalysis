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
