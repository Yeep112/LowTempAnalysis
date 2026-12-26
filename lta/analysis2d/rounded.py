"""圓的轉折：RSJ ＋ 溫度（熱擾動）的模型擬合（v2.164.0）。

溫度讓 I–V 的轉折變圓：還沒到 Ic 就先有一點電壓。電壓門檻找到的是「剛離開零電壓」的電流，會比沒有熱擾動時的 Ic 小
（圓得越厲害差越多）。這裡把整張圖一起擬合 V = R·(Ic·v(I/Ic, Ic/It)) + Rs·I + V₀：
  · R（正常態電阻）、Rs（串聯電阻）、V₀、It（熱擾動的電流大小，∝ 溫度）整張圖共用，每一列只有自己的 Ic；
  · v 是過阻尼 RSJ 加白雜訊的解（Ambegaokar–Halperin 1969、Ivanchenko–Zil'berman 1969），用傅立葉係數的連分數算，是精確解。
γ = ħIc/(e·k_B·T) = Ic/It。擬合對不上資料時（跳躍式、遲滯、不是熱擾動造成的圓）回傳 ok=False，不硬給數字。
"""
from __future__ import annotations

import numpy as np

HBAR, KB, E = 1.054571817e-34, 1.380649e-23, 1.602176634e-19
I_MAX, NI = 8.0, 801                                   # 表的範圍（I/Ic）；超過就用 √(i²−1)
MISFIT = 0.004                                         # 扣掉雜訊後還差正常態電壓的這麼多 = 模型對不上
_T = {}


def ah_voltage(i, gamma):
    """v = V/(Ic·R)：i = I/Ic、gamma = ħIc/(e·k_B·T)（可以是陣列，會 broadcast）。"""
    i, g = np.broadcast_arrays(np.asarray(i, float), np.asarray(gamma, float))
    d = 2.0 / g
    n = int(min(1500, 40 + 12 * np.sqrt(float(np.max(g))) + 3 * float(np.max(g)) ** 0.75))
    s = np.zeros(i.shape, complex)
    for k in range(n, 0, -1):
        s = 1.0 / (2.0 * (d * k - 1j * i) + s)
    return i - s.imag


def _table():
    if not _T:
        g = np.geomspace(0.3, 1000, 60)
        _T["lg"] = np.log(g)
        _T["v"] = ah_voltage(np.linspace(0, I_MAX, NI)[None, :], g[:, None])
    return _T["lg"], _T["v"]


def model(a, c, It):
    """a：(P,) |I|；c：(K,) Ic → (K, P) 的 Ic·v（A）。"""
    lg, tb = _table()
    i = a[None] / c[:, None]
    q = np.clip((np.log(np.maximum(c / It, 1e-9)) - lg[0]) / (lg[1] - lg[0]), 0, len(lg) - 1.000001)
    k = q.astype(int)
    f = (q - k)[:, None]
    z = np.minimum(i, I_MAX - 1e-9) * (NI - 1) / I_MAX
    j = z.astype(int)
    w = z - j
    k = k[:, None]
    v = (tb[k, j] * (1 - w) + tb[k, j + 1] * w) * (1 - f) + (tb[k + 1, j] * (1 - w) + tb[k + 1, j + 1] * w) * f
    return np.where(i >= I_MAX, np.sqrt(np.maximum(i * i - 1, 0)), v) * c[:, None]


def _best_c(a, u, It, R, coarse, last=None):
    """一列的 Ic：u = 扣掉 Rs、V₀ 之後的電壓。coarse = (一排 Ic, 它們的 model)（同樣的電流共用）；last：上一輪的 Ic（只在附近找）。
    回傳 (殘差平方和, Ic)。"""
    best = (np.inf, last)
    if last is None:
        cs, m = coarse
        r = ((u - R * m) ** 2).sum(1)
        q = int(np.argmin(r))
        best = (float(r[q]), float(cs[q]))
    ratio = float(coarse[0][1] / coarse[0][0])
    for st in _STEPS[0 if last is None else 1:]:
        cs = best[1] * ratio ** st
        r = ((u - R * model(a, cs, It)) ** 2).sum(1)
        q = int(np.argmin(r))
        if r[q] < best[0]:
            best = (float(r[q]), float(cs[q]))
    return best


_STEPS = [np.linspace(-1, 1, 9) / 4 ** k for k in range(3)]


def _sides(I, V, negative):
    """每一列、每個方向：(列, 正負, |I|, V)；每邊最多約 120 點（點太多時等距挑）。"""
    out, same = [], {}
    for k in range(len(I)):
        for sg in ((1, -1) if negative else (1,)):
            m = np.isfinite(I[k]) & np.isfinite(V[k]) & (sg * I[k] >= 0)
            if m.sum() < 12:
                continue
            o = np.flatnonzero(m)
            o = o[np.argsort(np.abs(I[k][o]))][::max(1, len(o) // 120)]
            a = np.abs(I[k][o])
            out.append((k, sg, same.setdefault(a.tobytes(), a), V[k][o]))      # 一樣的電流用同一個陣列（粗找只算一次）
    return out


def _linear(rows, cs, It):
    """R、Rs、V₀（整張圖共用）：線性最小平方；Rs < 0 沒有意義 → 當作 0。"""
    x = [model(a, np.array([c]), It)[0] for (_k, _s, a, _u), c in zip(rows, cs)]
    sg = np.concatenate([np.full(len(r[2]), r[1], float) for r in rows])
    A = np.stack([np.concatenate(x) * sg, np.concatenate([r[2] for r in rows]) * sg, np.ones(len(sg))], 1)
    y = np.concatenate([r[3] for r in rows])
    sc = np.abs(A).max(0)
    sc[sc == 0] = 1
    p = np.linalg.lstsq(A / sc, y, rcond=None)[0] / sc
    if p[1] < 0:
        B = A[:, [0, 2]] / sc[[0, 2]]
        q = np.linalg.lstsq(B, y, rcond=None)[0] / sc[[0, 2]]
        p = np.array([q[0], 0.0, q[1]])
    return p, float(((y - A @ p) ** 2).sum())


def fit_rows(I, V, ic0, noise, negative=True):
    """I, V：(N_slow, N_fast) SI。ic0：電壓門檻找到的 Ic（起點）。
    回傳 dict(p, n, It, R, Rs, V0, gamma, misfit, ok)；資料不夠時回傳 None。"""
    I, V = np.asarray(I, float), np.asarray(V, float)
    rows = _sides(I, V, negative)
    ic0 = np.asarray(ic0, float)
    if len(rows) < 1 or not np.isfinite(ic0).any():
        return None
    top = float(np.nanmax(np.abs(I)))
    vn = float(np.median([np.abs(u[a >= 0.8 * top]).mean() for _k, _s, a, u in rows if (a >= 0.8 * top).any()] or [np.nan]))
    if not (top > 0 and np.isfinite(vn) and vn > 0):
        return None
    some = [rows[j] for j in np.unique(np.linspace(0, len(rows) - 1, min(16, len(rows))).astype(int))]
    hi = [np.polyfit(a[a >= 0.8 * top], s * u[a >= 0.8 * top], 1)[0] for _k, s, a, u in some if (a >= 0.8 * top).sum() >= 3]
    if not hi:
        return None
    R0, big = float(np.median(hi)), float(np.nanmax(np.abs(ic0)))

    def go(use, It, start, n=3):
        """固定 It：Ic（每列）和 R、Rs、V₀（共用）輪流更新。"""
        grid = np.geomspace(top / 300, 0.98 * top, 32)
        coarse = {id(a): (grid, model(a, grid, It)) for _k, _s, a, _u in use}
        lin, cs = start, [None] * len(use)
        for _ in range(n):
            cs = [_best_c(a, s * (u - lin[2]) - lin[1] * a, It, lin[0], coarse[id(a)], c)[1] for (_k, s, a, u), c in zip(use, cs)]
            lin, sse = _linear(use, cs, It)
            if lin[0] <= 0:
                return None
        return sse, lin, cs

    best = None
    for It in big / np.geomspace(1, 600, 12):
        for rs in (0.0, 0.3 * R0):                       # 兩個起點：沒有 / 有串聯電阻
            g = go(some, It, np.array([R0 - rs, rs, 0.0]))
            if g and (best is None or g[0] < best[0]):
                best = (g[0], It, g[1])
    if best is None:
        return None
    for st in (1.35, 1.35, 1.16, 1.08, 1.04):
        for It in (best[1] / st, best[1] * st):
            g = go(some, It, best[2], 4)
            if g and g[0] < best[0]:
                best = (g[0], It, g[1])
    g = go(rows, best[1], best[2], 4)
    if g is None:
        return None
    _sse, lin, cs = g
    p, m = np.full(len(I), np.nan), np.full(len(I), np.nan)
    ex = []
    for (k, s, a, u), c in zip(rows, cs):
        (p if s > 0 else m)[k] = c
        r2 = float(np.mean((s * (u - lin[2]) - lin[1] * a - lin[0] * model(a, np.array([c]), best[1])[0]) ** 2))
        ex.append(np.sqrt(max(r2 - float(noise or 0) ** 2, 0.0)) / vn)
    mis = float(np.median(ex))
    top_ic = float(np.nanmax(cs))
    return dict(p=p, n=m, It=float(best[1]), R=float(lin[0]), Rs=float(lin[1]), V0=float(lin[2]), gamma=top_ic / best[1],
                misfit=mis, ok=bool(mis <= MISFIT and top_ic < 0.9 * top), T=HBAR * best[1] / (E * KB))


def curve(fit, k, x):
    """第 k 列在電流 x（A，有正負）的擬合曲線（V，含串聯電阻和 V₀）。"""
    x = np.asarray(x, float)
    out = np.full(x.shape, np.nan)
    for c, m, sg in ((fit["p"][k], x >= 0, 1.0), (fit["n"][k], x < 0, -1.0)):
        if np.isfinite(c) and m.any():
            out[m] = sg * fit["R"] * model(np.abs(x[m]), np.array([c]), fit["It"])[0] + fit["Rs"] * x[m] + fit["V0"]
    return out
