"""Ic(T) 擬合（Ic_T_analysis.ipynb / NbSe2_WSe2_NbSe2_Ic_Fitting_Summary 的流程）。

    Stage 1  Generalized power law，自由 Tc, p, q
    Stage 2  固定 bulk Tc（預設 7.2 K），p = 1 或 2
    Stage 3  所有曲線共用 Tc 的 global power-law fit（p = 1 或 2）
    Stage 4  JJ 物理模型：AB / KO / GL / KL（接面、薄膜）與 diffusive / clean SNS（鄰近效應）

介面（analysis1d/ic_vs_T.py）、批次分析與 Jupyter 共用。單位：T (K)、Ic (mA；其他單位也可以，參數跟著同一個單位）。
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np
from .brief import brief
from .lazy import curve_fit


# ===========================================================================
# 物理模型（T >= Tc 時回傳 0）
# ===========================================================================
def _below(T, Tc):
    T = np.atleast_1d(np.asarray(T, dtype=float))
    return T, np.zeros_like(T), T < Tc


def gl_depairing(T, Ic0, Tc):
    """(1) Ginzburg–Landau depairing：Ic0 [1-(T/Tc)^2]^(3/2)"""
    T, out, m = _below(T, Tc)
    out[m] = Ic0 * (1 - (T[m] / Tc) ** 2) ** 1.5
    return out


def kl_dirty(T, Ic0, Tc, alpha):
    """(2) Kupriyanov–Lukichev dirty limit：GL × [1+α(T/Tc)^2]^(-1/2)"""
    T, out, m = _below(T, Tc)
    t2 = (T[m] / Tc) ** 2
    out[m] = Ic0 * (1 - t2) ** 1.5 / np.sqrt(1 + alpha * t2)
    return out


def power_law(T, Ic0, Tc, p, q):
    """(3) Generalized power law：Ic0 [1-(T/Tc)^p]^q"""
    T, out, m = _below(T, Tc)
    out[m] = Ic0 * (1 - (T[m] / Tc) ** p) ** q
    return out


def ab_tunneling(T, Ic0, Tc):
    """(4) Ambegaokar–Baratoff：Ic0 [Δ(T)/Δ0] tanh(Δ(T)/2kT)，Δ0 = 1.764 kTc"""
    T, out, m = _below(T, Tc)
    gap = np.tanh(1.74 * np.sqrt(Tc / T[m] - 1.0))
    out[m] = Ic0 * gap * np.tanh(1.764 * Tc / (2.0 * T[m]) * gap)
    return out


def ko_short(T, Ic0, Tc):
    """(5) Kulik–Omelyanchuk（近 Tc）：Ic0 [1-(T/Tc)^2]"""
    T, out, m = _below(T, Tc)
    out[m] = Ic0 * (1 - (T[m] / Tc) ** 2)
    return out


def sns_diffusive(T, A, Tc, T0):
    """(6) Diffusive SNS：A (1-T/Tc) √T exp(-√(T/T0))"""
    T, out, m = _below(T, Tc)
    out[m] = A * (1 - T[m] / Tc) * np.sqrt(T[m]) * np.exp(-np.sqrt(T[m] / T0))
    return out


def sns_clean(T, A, Tc, T0):
    """(7) Clean (ballistic) SNS：A (1-T/Tc) T exp(-T/T0)"""
    T, out, m = _below(T, Tc)
    out[m] = A * (1 - T[m] / Tc) * T[m] * np.exp(-T[m] / T0)
    return out


# ---- 完整的 KO（v2.169.0）：上面的 (5) 是近 Tc 的簡化式，要和 AB 比形狀就得用整條 ----
def bcs_gap(t):
    """Δ(T)/Δ(0)，t = T/Tc（和 ab_tunneling 同一個近似式）。"""
    t = np.clip(np.asarray(t, float), 1e-9, 1.0)
    return np.tanh(1.74 * np.sqrt(1.0 / t - 1.0))


@lru_cache(maxsize=1)
def _ko_curves():
    """(t, KO-1, KO-2)：Ic(T)/Ic(0)。每個溫度把電流–相位關係對相位取最大；只算一次（約 0.05 秒）。
    KO-1（短、擴散；Kulik–Omelyanchuk 1975）：I(φ) ∝ T Σ_{ω>0} (Δ cos(φ/2)/δ) arctan(Δ sin(φ/2)/δ)，δ² = Δ² cos²(φ/2) + ω²，ω = πkT(2n+1)
    KO-2（短、彈道；1977）：I(φ) ∝ Δ sin(φ/2) tanh(Δ cos(φ/2)/2kT)"""
    ts = np.r_[0.0, 0.01, np.linspace(0.02, 0.98, 49), 0.99, 0.995, 1.0]
    phi = np.pi - np.r_[0.0, np.geomspace(1e-4, np.pi, 300)]                  # KO-2 低溫的最大值貼著 φ = π：那裡切密一點
    s, c = np.sin(phi / 2), np.abs(np.cos(phi / 2))
    k1, k2 = [1.0], [1.0]
    for t in ts[1:-1]:
        d = 1.764 * float(bcs_gap(t))                                          # Δ / kTc
        k2.append(float(np.max(d * s * np.tanh(d * c / (2 * t)))) / 1.764)
        n = int(np.ceil(12 * d / (np.pi * t))) + 8                             # 夠高的頻率之後每項 ∝ 1/ω²：剩下的用積分補
        w = (np.pi * t * (2 * np.arange(n) + 1))[:, None]
        e = np.sqrt((d * c) ** 2 + w ** 2)
        got = 4 * np.pi * t * ((d * c / e * np.arctan(d * s / e)).sum(axis=0) + d * d * s * c / (np.pi * t) ** 2 / (4 * n))
        k1.append(float(np.max(got)) / (JJ_ICRN["KO-1"] * 1.764))              # T = 0：max √(1−s²)·artanh(s) = 0.662743（Ic·R_N = 2.08 Δ/e）
    return ts, np.array(k1 + [0.0]), np.array(k2 + [0.0])


def ko1_diffusive(T, Ic0, Tc):
    """KO-1（短接面、擴散）：Ic(0) 和 Tc。"""
    ts, k1, _k2 = _ko_curves()
    return Ic0 * np.interp(np.atleast_1d(np.asarray(T, float)) / Tc, ts, k1)


def ko2_ballistic(T, Ic0, Tc):
    """KO-2（短接面、彈道、完全透明）：Ic(0) 和 Tc。"""
    ts, _k1, k2 = _ko_curves()
    return Ic0 * np.interp(np.atleast_1d(np.asarray(T, float)) / Tc, ts, k2)


# ---- 像哪一種接面（v2.169.0）：正、負一起擬合，Tc 共用 ----
JJ = {"AB": "穿隧", "KO-1": "短、擴散", "KO-2": "短、彈道", "SNS": "長、擴散"}
JJ_SAME = 6.0                 # ΔAICc 在這以內 = 一樣合。編的資料（隨機誤差 1～3 %、4～12 個溫度）：對的那一種被說成不合，平均 1 %、最多 12 %（只有一邊、只量到 0.7 Tc）
JJ_ICRN = {"AB": np.pi / 2, "KO-1": np.pi * 0.662743, "KO-2": np.pi}          # T = 0 的 Ic·R_N（× Δ/e）：形狀分不出來時看大小


def jj_curve(model, T, Tc, T0=None):
    """大小沒有定（乘上一個數字才是 Ic）的形狀；T、Tc、T0 可以廣播。T ≥ Tc = 0。"""
    T, Tc = np.asarray(T, float), np.asarray(Tc, float)
    t = T / Tc
    x = np.clip(t, 1e-9, 1.0)
    if model == "AB":
        g = bcs_gap(x)
        y = g * np.tanh(1.764 * g / (2 * x))
    elif model == "SNS":
        y = (1 - x) * np.sqrt(T) * np.exp(-np.sqrt(T / T0))
    else:
        ts, k1, k2 = _ko_curves()
        y = np.interp(x, ts, k1 if model == "KO-1" else k2)
    return np.where(t < 1, y, 0.0)


def _amplitudes(model, sides, Tc, T0=None):
    """每一組 (Tc, T0)：大小是線性的，直接算最合的 → (每一邊的大小, 誤差平方和)。"""
    amp, rss = [], 0.0
    for T, y in sides:
        f = jj_curve(model, T[None, :], Tc[:, None], None if T0 is None else T0[:, None])
        d = (f * f).sum(axis=1)
        a = np.where(d > 0, (f * y).sum(axis=1) / np.where(d > 0, d, 1.0), 0.0)
        amp.append(a)
        rss = rss + ((y - a[:, None] * f) ** 2).sum(axis=1)
    return amp, rss


def _profile(model, sides, x):
    """Tc 固定在 x（一串）時最小的誤差平方和、那時候的 T0（SNS 才有）。"""
    if model != "SNS":
        return _amplitudes(model, sides, x)[1], None
    first = min(T.min() for T, _y in sides)                                    # 式子只在接面比 ξ_N 長時成立（√(T/T0) ≥ 1）：T0 不超過最低的溫度
    z, row = np.tile(np.geomspace(1e-3 * first, first, 40), (len(x), 1)), np.arange(len(x))
    for _ in range(4):
        r = _amplitudes(model, sides, np.repeat(x, z.shape[1]), z.ravel())[1].reshape(z.shape)
        q = r.argmin(axis=1)
        out = r[row, q], z[row, q]
        a, b = z[row, np.maximum(q - 1, 0)], z[row, np.minimum(q + 1, z.shape[1] - 1)]
        z = a[:, None] * (b / a)[:, None] ** np.linspace(0, 1, 15)
    return out


def jj_fit(model, sides, most=20.0):
    """一種接面擬合一次：sides = [(T, Ic), …]（同一個接面的正、負方向：Tc、T0 一樣，大小各自）。
    → dict(Tc, lo, hi = Tc 可能的範圍（95 %；hi 找不到 = inf）, T0（SNS）, amp = 每一邊的係數, rss, n, k)。
    大小直接算、只在 Tc（SNS 再加 T0）上找：不會停在半路，也不用 scipy。"""
    sides = [(np.asarray(T, float), np.asarray(y, float)) for T, y in sides]
    low = max(T.max() for T, _y in sides) * (1 + 1e-6)                         # Tc 至少比最後一個還有 Ic 的溫度高
    top = max(most, 2 * low)
    x = grid = low * (1 + np.r_[0.0, np.geomspace(1e-4, top / low - 1, 120)])
    r, z = _profile(model, sides, x)
    first = r
    for _ in range(3):
        q = int(np.argmin(r))
        x = np.linspace(x[max(q - 1, 0)], x[min(q + 1, len(x) - 1)], 21)
        r, z = _profile(model, sides, x)
    q = int(np.argmin(r))
    rss, Tc, T0 = float(r[q]), float(x[q]), None if z is None else float(z[q])
    n, k = sum(len(T) for T, _y in sides), len(sides) + (2 if model == "SNS" else 1)
    nu = max(n - k, 1)
    lim = rss * (1 + (1.96 + 2.4 / nu + 3.0 / nu ** 2) ** 2 / nu) + 1e-30      # 誤差平方和還差不多的 Tc 都算可能（t 分布的近似，自由度 3 以上差不到 3 %）
    ends = []
    for out in (grid[grid < Tc][::-1], grid[grid > Tc]):                       # 往兩邊找第一個超過門檻的，再對半切
        bad = next((v for v in out if first[int(np.searchsorted(grid, v))] > lim), None)
        if bad is None:
            ends.append(None)
            continue
        a = Tc
        for _ in range(24):
            mid = 0.5 * (a + bad)
            a, bad = (mid, bad) if _profile(model, sides, np.array([mid]))[0][0] <= lim else (a, mid)
        ends.append(float(a))
    amp = [float(a[0]) for a in _amplitudes(model, sides, np.array([Tc]), None if T0 is None else np.array([T0]))[0]]
    return dict(model=model, Tc=Tc, lo=low if ends[0] is None else ends[0], hi=float("inf") if ends[1] is None else ends[1], T0=T0, amp=amp, rss=rss, n=n, k=k)


def jj_value(fit, side, T):
    """擬合出來的 Ic(T)；side：第幾邊。"""
    return fit["amp"][side] * jj_curve(fit["model"], np.asarray(T, float), fit["Tc"], fit["T0"])


def jj_zero(fit, side):
    """Ic(0)。SNS 的式子在 T → 0 不成立（會變成 0）→ None。"""
    return None if fit["model"] == "SNS" else fit["amp"][side]


def jj_compare(sides, step=0.0, models=tuple(JJ)):
    """像哪一種接面：每一種都擬合，照「差多少、用了幾個參數」（AICc）排。step：電流的一格（差得比它的 0.29 倍還小就不算差）。
    → list（最合的在前面），每個是 jj_fit 的結果再加 rms（佔最大 Ic 的幾分之幾）、d（ΔAICc）、same（和最合的分不出來）。
    點數不夠比那一種（自由度剩不到 3）就不列；一種都不能比 → 空的。"""
    top = max(float(np.max(y)) for _T, y in sides)
    out = []
    for m in models:
        n, K = sum(len(T) for T, _y in sides), len(sides) + (2 if m == "SNS" else 1) + 1
        if n - K - 1 < 3:
            continue
        f = jj_fit(m, sides)
        rss = max(f["rss"], n * (0.29 * step) ** 2, 1e-12 * n * top ** 2)
        f.update(rms=float(np.sqrt(f["rss"] / n)) / top, aicc=n * np.log(rss / n) + 2 * K + 2 * K * (K + 1) / (n - K - 1))
        out.append(f)
    out.sort(key=lambda f: f["aicc"])
    for f in out:
        f["d"] = float(f["aicc"] - out[0]["aicc"])
        f["same"] = f["d"] <= JJ_SAME
    return out


# ---- 大小：Ic·R_N（v2.170.0）。形狀分不出來時看這個：每一種在 T = 0 都有上限（JJ_ICRN × Δ/e），超過就不是那一種 ----
K_MEV = 0.0861733                 # k_B（meV/K）
JJ_OVER = (1.3, 1.15)             # 超過上限幾倍才說「不是」：Δ 是由 Tc 換算的（強耦合時 Δ/kTc 可以比 1.764 大到約 1.3 倍）、Δ 是自己填的（只剩 R_N 的誤差）


def _weighted_median(x, w):
    o = np.argsort(x)
    c = np.cumsum(w[o])
    return float(x[o][int(np.searchsorted(c, 0.5 * c[-1]))])


def _row_slopes(g, V, use):
    """每一列只看 use 的那幾點，擬合直線 → (斜率, 份量)；不到 6 點的列不算。"""
    n = use.sum(axis=1)
    x, y = np.where(use, g[None, :], 0.0), np.where(use, V, 0.0)
    m = np.maximum(n, 1)
    dx = np.where(use, g[None, :] - (x.sum(axis=1) / m)[:, None], 0.0)
    sxx = (dx * dx).sum(axis=1)
    ok = (n >= 6) & (sxx > 0)
    return ((dx * y).sum(axis=1) / np.where(ok, sxx, 1.0))[ok], sxx[ok]


def normal_resistance(g, V, Ic, stop=np.inf, Rs=0.0, lock=False):
    """從一張 IV 對磁場的圖找接面的正常態電阻：電流是那個磁場的 Ic 好幾倍的地方，V 對 I 是直線，斜率就是 R_N（Ic 被磁場壓小的那幾條最好用）。
    g 電流格點、V[磁場, 電流]（lock = 量到的本身就是 dV/dI）、Ic 每個磁場一個（NaN = 不知道）；stop：到這個電流為止（再上去是引線、接點自己的轉變）；
    Rs：線路串聯的電阻。用直線擬合不用逐點微分：電壓解析度粗的時候逐點微分只有幾個值。
    → dict(R, far = 用了 Ic 的幾倍以上, drift = 後半段比前半段大幾成, top = 用到多大的電流, n) 或 None（沒有夠大的電流）。"""
    g, V, Ic = np.asarray(g, float), np.asarray(V, float), np.asarray(Ic, float)
    ok = np.isfinite(Ic) & (Ic > 0)
    for far in (4.0, 3.0, 2.5):
        use = ok[:, None] & (g[None, :] >= far * np.where(ok, Ic, np.inf)[:, None]) & (g[None, :] <= stop) & np.isfinite(V)
        if (use.sum(axis=1) >= 6).sum() >= 3 and use.sum() >= 40:
            break
    else:
        return None

    def slope(u):
        if lock:
            return float(np.median(V[u])) if u.sum() >= 12 else None
        r, w = _row_slopes(g, V, u)
        return _weighted_median(r, w) if len(r) else None
    R = slope(use)
    first = np.where(use.any(axis=1), use.argmax(axis=1), 0)                      # 前半段、後半段的斜率要一樣，才是真的到了正常態
    half = (first + use.sum(axis=1) // 2)[:, None] > np.arange(len(g))[None, :]
    a, b = slope(use & half), slope(use & ~half)
    R = R - (0.0 if lock else Rs)
    if not R > 0:
        return None
    return dict(R=R, far=far, drift=(b - a) / R if a is not None and b is not None else 0.0, top=float(g[use.any(axis=0)].max()), n=int(use.sum()))


FILM_MODELS = ["AB (Tc bracketed)", "AB (free Tc)", "KO (Tc bracketed)",
               "GL depairing (Tc bracketed)", "KL dirty limit (Tc bracketed)"]
SNS_MODELS = ["Diffusive SNS (free Tc)", "Diffusive SNS (shared Tc)",
              "Diffusive SNS (bulk Tc)", "Clean SNS (free Tc)"]


# ===========================================================================
# 資料
# ===========================================================================
def prepare_curve(T, Ic):
    """只用 Ic > 0 的點擬合；Ic = 0 的點只用來決定 Tc 上限。
    Tc 範圍：[最後一個 Ic>0 的溫度, 第一個 Ic=0 的溫度]。沒有非零點回傳 None。"""
    T, Ic = np.asarray(T, float), np.asarray(Ic, float)
    ok = np.isfinite(Ic) & np.isfinite(T)
    T, Ic = T[ok], Ic[ok]
    order = np.argsort(T, kind="stable")
    T, Ic = T[order], Ic[order]
    nonzero = Ic > 0
    if not nonzero.any():
        return None
    Tc_lo = T[nonzero].max()
    zeros_above = T[(~nonzero) & (T > Tc_lo)]
    Tc_hi = zeros_above.min() if zeros_above.size else np.inf
    return dict(T=T, Ic=Ic, T_fit=T[nonzero], y_fit=Ic[nonzero], Tc_lo=float(Tc_lo), Tc_hi=float(Tc_hi))


def ic_table(Ts, positions, curve_defs, missing_zero=True, zero_from=None, exclude_T=(), extra_zero_T=(), gaps=None, unsure=None):
    """轉折位置 → Ic（notebook Cell 3 的規則）。

    Ts          溫度 (K) array
    positions   {線名稱: 位置 array（mA，NaN = 沒找到）}
    curve_defs  [(曲線名稱, 正側線, 負側線), ...]   Ic = 正側 − 負側；只掃了一邊：另一邊寫 None → Ic = 那一邊的大小（v2.179.0）
    missing_zero 找不到的位置視為 0
    zero_from   {曲線名稱: T}：T 以上這條曲線的兩個位置強制為 0
    exclude_T   這些溫度整列不使用（NaN）
    extra_zero_T 額外加入的溫度，所有位置 = 0（已知 Ic = 0，用來限制 Tc 上限）
    gaps        給一個 dict → 只看到一邊、或更高溫還看得到的溫度不補 0、那個溫度的 Ic 留空（v2.177.0：補 0 的話 Ic 只剩一半），
                並寫進去 {曲線名稱: [溫度…]}；None = notebook 原本的規則（每一個找不到的都補 0）
    unsure      {曲線名稱: 每個溫度是不是「雜訊太大、看不出還有沒有」}：這些溫度不補 0、留空（v2.179.0，見 icgone）；
                補 0 的規則、強制為 0 的溫度都套用之後真的留空的那幾個會寫回去 {曲線名稱: [溫度…]}
    回傳 (Ts, positions, Ic)；Ic = {曲線名稱: array}
    """
    Ts = np.asarray(Ts, float)
    pos = {n: np.array(v, float) for n, v in positions.items()}
    blank = {}
    for name, plus, minus in curve_defs if gaps is not None else ():
        if (plus is None or plus in pos) and (minus is None or minus in pos):
            a, b = np.isfinite(pos[plus or minus]), np.isfinite(pos[minus or plus])
            last = Ts[a | b].max() if (a | b).any() else -np.inf
            free = Ts < (zero_from or {}).get(name, np.inf) - 1e-9
            blank[name] = ((a != b) | (~a & ~b & (Ts < last - 1e-9))) & free
            if blank[name].any():
                gaps[name] = [float(t) for t in Ts[blank[name]]]
            if missing_zero and unsure and name in unsure:
                dark = np.asarray(unsure[name], bool) & ~a & ~b & free & ~blank[name]
                unsure[name] = [float(t) for t in Ts[dark]]
                blank[name] = blank[name] | dark
    extra = [t for t in extra_zero_T if not np.any(np.isclose(Ts, t))]
    if extra:
        Ts = np.r_[Ts, extra]
        pos = {n: np.r_[v, np.zeros(len(extra))] for n, v in pos.items()}
    order = np.argsort(Ts, kind="stable")
    Ts = Ts[order]
    pos = {n: v[order] for n, v in pos.items()}
    blank = {n: np.r_[v, np.zeros(len(extra), bool)][order] for n, v in blank.items()}
    for name, plus, minus in curve_defs:
        for n in (plus, minus):
            if n not in pos and not (n is None and (plus or minus)):
                raise ValueError(f"Ic「{name}」用到的線「{n}」不存在（現有：{', '.join(pos)}）")
    if missing_zero:
        for v in pos.values():
            v[~np.isfinite(v)] = 0.0
    for name, T0 in (zero_from or {}).items():
        d = next((c for c in curve_defs if c[0] == name), None)
        if d is None:
            raise ValueError(f"強制 Ic = 0 的曲線「{name}」不在 Ic 定義裡")
        m = Ts >= T0 - 1e-9
        for n in filter(None, d[1:]):
            pos[n][m] = 0.0
    ex = np.zeros(len(Ts), bool)
    for t in exclude_T:
        ex |= np.isclose(Ts, t)
    for v in pos.values():
        v[ex] = np.nan
    Ic = {}
    for name, plus, minus in curve_defs:
        a, b = pos.get(plus, 0.0 * Ts), pos.get(minus, 0.0 * Ts)
        out = np.full(len(Ts), np.nan)
        ok = np.isfinite(a) & np.isfinite(b)
        out[ok] = a[ok] - b[ok]
        if name in blank:
            out[blank[name]] = np.nan
            for n in filter(None, (plus, minus)):            # 補上去的 0 拿掉，量到的那一邊留著
                pos[n][blank[name] & (pos[n] == 0)] = np.nan
        Ic[name] = out
    return Ts, pos, Ic


# ===========================================================================
# 擬合
# ===========================================================================
def r_squared(y, f):
    ss = np.sum((y - np.mean(y)) ** 2)
    return float(1 - np.sum((y - f) ** 2) / ss) if ss > 0 else np.nan


class IcFitter:
    def __init__(self, curves, tc_bracket=True, T_bulk=7.2, t0_max=100.0):
        self.curves = {k: v for k, v in curves.items() if v is not None}
        self.tc_bracket = tc_bracket
        self.T_bulk = float(T_bulk)
        self.t0_max = float(t0_max)
        self.results = {}           # (stage, curve, label) -> res
        self.notes = []
        self.sided = {}             # 只掃了一邊電流的曲線 {名稱: 1／−1}：圖例、Y 軸要寫（v2.179.0）

    # ---- 工具 ----
    def tc_bounds(self, name, free_hi=20.0):
        c = self.curves[name]
        if self.tc_bracket and np.isfinite(c["Tc_hi"]):
            return c["Tc_lo"], c["Tc_hi"]
        return c["Tc_lo"], free_hi

    def fit(self, stage, name, label, func, free, fixed=None):
        """free: {參數: (初始值, 下限, 上限)}；fixed: {參數: 值}
        Ic0、A 的初始值和上下限以「這條曲線最大的 Ic」為單位（v2.131.0）：以前是固定的 mA 數字，
        Ic 只有 0.1 μA 的樣品從離答案幾萬倍的地方開始找，SNS 停在半路（A 差 100 倍、R² 是負的）又沒有提醒。"""
        c = self.curves[name]
        s = float(np.max(c["y_fit"])) or 1.0
        fixed = dict(fixed or {})
        names = list(free)
        p0 = [free[n][0] for n in names]
        lo = [free[n][1] for n in names]
        hi = [free[n][2] for n in names]
        p0 = [min(max(v, l + 1e-9 * max(1, abs(l))), h - 1e-9 * max(1, abs(h))) for v, l, h in zip(p0, lo, hi)]

        def f(T, *vals):
            return func(T, **dict(zip(names, vals)), **fixed)             # 線性的係數（Ic0、A）除過 s，所以這裡就是 Ic / s

        try:
            popt, pcov = curve_fit(f, c["T_fit"], c["y_fit"] / s, p0=p0, bounds=(lo, hi), maxfev=100000)
        except (RuntimeError, ValueError) as err:
            self.notes.append(f"[{stage}] Ic {name} {label}：擬合失敗（{err}）")
            return None
        perr = np.sqrt(np.clip(np.diag(pcov), 0, None))
        at_bound = []
        for i, n in enumerate(names):
            near_lo = abs(popt[i] - lo[i]) <= 1e-4 * max(abs(lo[i]), 1e-2)
            near_hi = abs(hi[i] - popt[i]) <= 1e-4 * max(abs(hi[i]), 1e-2)
            if near_lo or near_hi:
                at_bound.append(n)
                perr[i] = np.nan
        for i, n in enumerate(names):
            if n in ("Ic0", "A"):
                popt[i], perr[i] = popt[i] * s, perr[i] * s
        fitted = f(c["T_fit"], *popt)
        res = dict(stage=stage, curve=name, label=label, func=func,
                   params={**dict(zip(names, popt)), **fixed},
                   errors={**dict(zip(names, perr)), **{n: 0.0 for n in fixed}},
                   fixed=set(fixed), R2=r_squared(c["y_fit"], fitted),
                   RMSE=float(np.sqrt(np.mean((c["y_fit"] - fitted) ** 2))), at_bound=at_bound, free=dict(free))
        self.results[(stage, name, label)] = res
        return res

    SPREAD = 9.0                # 「也說得過去」的模型：χ²/ν 在最好的那個的幾倍以內

    def close(self, name):
        """Tc 是擬合出來的模型裡，和最好的差不多一樣說得過去的（χ²/ν 在最好的 SPREAD 倍以內；高過實際歸零溫度的不算，v2.204.0）。"""
        c = self.curves[name]
        n, yy = len(c["T_fit"]), float(np.sum((c["y_fit"] - np.mean(c["y_fit"])) ** 2))
        size = lambda r: (r["RMSE"] ** 2 * n + 1e-4 * yy) / max(n - sum(k not in r["fixed"] for k in r["params"]), 1)      # noqa: E731
        near = [r for r in self.results.values() if r["curve"] == name and "Tc" in r["params"] and "Tc" not in r["fixed"]
                and n >= sum(k not in r["fixed"] for k in r["params"]) and not r["label"].startswith("Shared")]
        near = [r for r in near if not np.isfinite(c["Tc_hi"]) or r["params"]["Tc"] <= 1.01 * c["Tc_hi"]] or near
        best = min((size(r) for r in near), default=0.0)
        return [r for r in near if size(r) <= self.SPREAD * best]

    def tc_error(self, name, res):
        """這個 Tc 的 ± 該寫多少（v2.180.0）→ dict(err, fit, model, n_models, lo, hi) K；算不出來 → None。

        曲線擬合自己給的 ± 假設「模型就是對的」，寫得太小：820 條已知答案的 Ic(T)，真的 Tc 只有 47% 在 ±1 倍、66% 在 ±2 倍以內。
        這裡再加上：① 換一個也說得過去的模型，Tc 差多少；② Tc 貼在「第一個 Ic = 0 的溫度」上時，放開之後跑到哪裡；
        ③ 只有三、四個溫度時，夾住的那一段寬度的 0.2 倍。加完是 72%、89%（同一批曲線）；v2.205.0 起結果卡改挑 Tc 最準的模型，420 條是 80%、95%。只有 ② 要多擬合一次（約 5 ms）。"""
        key = (name, res["label"])
        box = self.__dict__.setdefault("_tc_err", {})
        if key in box:
            return box[key]
        c, tc = self.curves[name], float(res["params"]["Tc"])
        n = len(c["T_fit"])
        seen = [float(r["params"]["Tc"]) for r in self.close(name)] or [tc]
        fit, off = res["errors"].get("Tc", np.nan), 0.0
        fit = float(fit) if np.isfinite(fit) else 0.0
        if "Tc" in res["at_bound"] and res.get("free"):
            free = dict(res["free"], Tc=(tc, c["Tc_lo"], max(20.0, 3 * tc)))
            keep = list(self.notes)
            r = self.fit("_", name, res["label"], res["func"], free, {k: res["params"][k] for k in res["fixed"]})
            self.results.pop(("_", name, res["label"]), None)
            self.notes = keep
            if r is not None:
                off = abs(r["params"]["Tc"] - tc)
                seen.append(float(r["params"]["Tc"]))
        few = 0.2 * (c["Tc_hi"] - c["Tc_lo"] if np.isfinite(c["Tc_hi"]) else 0.1 * c["Tc_lo"]) if n <= 4 else 0.0
        model = float(np.sqrt(np.mean((np.array(seen + [tc]) - tc) ** 2) + off ** 2 + few ** 2))
        err = float(np.hypot(fit, model))
        box[key] = dict(err=err, fit=fit, model=model, n_models=len(seen), lo=min(seen + [tc]), hi=max(seen + [tc])) if err > 0 else None
        return box[key]

    def _tc0(self, lo, hi):
        return 0.5 * (lo + min(hi, lo + 1))

    # ---- 各階段 ----
    def stage1(self):
        for name, c in self.curves.items():
            lo, hi = self.tc_bounds(name)
            self.fit("Stage 1", name, "Power law (free Tc, p, q)", power_law,
                     free=dict(Ic0=(1.0, 0, 50), Tc=(self._tc0(lo, hi), lo, hi),
                               p=(2.0, 0.1, 20), q=(1.0, 0.01, 20)))

    def stage2(self):
        for name, c in self.curves.items():
            if c["Tc_lo"] >= self.T_bulk:
                self.notes.append(f"[Stage 2] Ic {name}：最後一個非零點 {c['Tc_lo']:g} K ≥ bulk Tc，略過")
                continue
            for p in (1, 2):
                self.fit("Stage 2", name, f"Power law (bulk Tc, p={p})", power_law,
                         free=dict(Ic0=(2.0, 0, 1e3), q=(2.0, 0.01, 100)),
                         fixed=dict(Tc=self.T_bulk, p=p))

    def stage3(self, p_fixed):
        names = list(self.curves)
        if len(names) < 2:
            self.notes.append("[Stage 3] 只有一條曲線，略過共用 Tc 擬合")
            return []
        cs = [self.curves[n] for n in names]
        xs = [c["T_fit"] for c in cs]
        ys = [c["y_fit"] for c in cs]
        s = float(max(y.max() for y in ys)) or 1.0       # 全部除以同一個數字：每條曲線的權重不變

        def f(_, Tc, *vals):
            return np.concatenate([power_law(x, vals[2 * k], Tc, p_fixed, vals[2 * k + 1])
                                   for k, x in enumerate(xs)])

        top = max(cs, key=lambda c: c["Tc_lo"])
        tc_lo = top["Tc_lo"]
        tc_hi = top["Tc_hi"] if (self.tc_bracket and np.isfinite(top["Tc_hi"])) else 20.0
        p0 = [0.5 * (tc_lo + tc_hi)]
        lo, hi = [tc_lo], [tc_hi]
        for k, y in enumerate(ys):
            p0 += [y.max() / s, 0.5 if k == 0 else 1.0]
            lo += [0, 0.01]
            hi += [50, 20]
        label = f"Shared Tc power law (p={p_fixed})"
        try:
            popt, pcov = curve_fit(f, None, np.concatenate(ys) / s, p0=p0, bounds=(lo, hi), maxfev=100000)
        except (RuntimeError, ValueError) as err:
            self.notes.append(f"[Stage 3] {label}：擬合失敗（{err}）")
            return []
        perr = np.sqrt(np.clip(np.diag(pcov), 0, None))
        Tc = popt[0]
        tc_at_bound = min(Tc - tc_lo, tc_hi - Tc) <= 1e-4 * tc_hi
        out = []
        for k, (name, x, y) in enumerate(zip(names, xs, ys)):
            I0, q = popt[1 + 2 * k] * s, popt[2 + 2 * k]
            fitted = power_law(x, I0, Tc, p_fixed, q)
            res = dict(stage="Stage 3", curve=name, label=label, func=power_law,
                       params=dict(Ic0=I0, Tc=Tc, p=p_fixed, q=q),
                       errors=dict(Ic0=perr[1 + 2 * k] * s, Tc=np.nan if tc_at_bound else perr[0], p=0.0,
                                   q=perr[2 + 2 * k]),
                       fixed={"p"}, R2=r_squared(y, fitted), RMSE=float(np.sqrt(np.mean((y - fitted) ** 2))),
                       at_bound=["Tc"] if tc_at_bound else [])
            self.results[("Stage 3", name, label)] = res
            out.append(res)
        return out

    def shared_tc(self, spec):
        """'Stage 3 (p=2)'、'Stage 3 (p=1)' 或數字。"""
        s = str(spec).strip()
        try:
            return float(s), f"{float(s):g} K（手動）"
        except ValueError:
            pass
        p = "1" if "p=1" in s.replace(" ", "") else "2"
        for (stage, _, label), res in self.results.items():
            if stage == "Stage 3" and label.endswith(f"(p={p})"):
                return res["params"]["Tc"], f"Stage 3 (p={p})"
        return None, None

    def stage4(self, sns_curves=("inner",), shared_spec="Stage 3 (p=2)"):
        shared, src = self.shared_tc(shared_spec)
        if shared is None:
            self.notes.append(f"[Stage 4] 找不到共用 Tc（{shared_spec}），略過「shared Tc」擬合")
        self.shared = (shared, src)
        tmax = self.t0_max
        for name, c in self.curves.items():
            lo, hi = self.tc_bounds(name)
            tc0 = self._tc0(lo, hi)
            if name in sns_curves:
                self.fit("Stage 4", name, "Diffusive SNS (free Tc)", sns_diffusive,
                         free=dict(A=(20, 0, 1e6), Tc=(tc0, lo, hi), T0=(0.3, 1e-3, tmax)))
                if shared is not None:
                    if shared <= c["Tc_lo"]:
                        self.notes.append(f"[Stage 4] Ic {name}：共用 Tc {shared:.3g} K ≤ 最後一個非零點，略過")
                    else:
                        self.fit("Stage 4", name, "Diffusive SNS (shared Tc)", sns_diffusive,
                                 free=dict(A=(50, 0, 1e7), T0=(0.3, 1e-3, tmax)), fixed=dict(Tc=shared))
                if self.T_bulk > c["Tc_lo"]:
                    self.fit("Stage 4", name, "Diffusive SNS (bulk Tc)", sns_diffusive,
                             free=dict(A=(100, 0, 1e8), T0=(0.1, 1e-4, tmax)), fixed=dict(Tc=self.T_bulk))
                self.fit("Stage 4", name, "Clean SNS (free Tc)", sns_clean,
                         free=dict(A=(5, 0, 1e6), Tc=(tc0, lo, hi), T0=(1.0, 1e-3, tmax)))
            else:
                self.fit("Stage 4", name, "AB (Tc bracketed)", ab_tunneling,
                         free=dict(Ic0=(1.0, 0, 50), Tc=(tc0, lo, hi)))
                ab = self.fit("Stage 4", name, "AB (free Tc)", ab_tunneling,
                              free=dict(Ic0=(1.0, 0, 50), Tc=(lo + 0.1, lo, 20)))
                self.fit("Stage 4", name, "KO (Tc bracketed)", ko_short,
                         free=dict(Ic0=(1.0, 0, 50), Tc=(tc0, lo, hi)))
                self.fit("Stage 4", name, "GL depairing (Tc bracketed)", gl_depairing,
                         free=dict(Ic0=(1.0, 0, 50), Tc=(tc0, lo, hi)))
                self.fit("Stage 4", name, "KL dirty limit (Tc bracketed)", kl_dirty,
                         free=dict(Ic0=(1.0, 0, 50), Tc=(tc0, lo, hi), alpha=(0.2, 0, 1)))
                if ab and np.isfinite(c["Tc_hi"]) and ab["params"]["Tc"] > c["Tc_hi"]:
                    self.notes.append(brief(f"⚠ Ic {name}：AB 自由擬合的 Tc = {ab['params']['Tc']:.2f} K，"
                                            f"高於實際歸零的 {c['Tc_hi']:.2f} K → AB 形狀與資料不符", f"Ic {name} 和 AB 的形狀不合"))

    def run_all(self, sns_curves=("inner",), shared_spec="Stage 3 (p=2)", progress=None):
        steps = [("Stage 1：自由 power law", self.stage1), ("Stage 2：bulk Tc", self.stage2),
                 ("Stage 3：共用 Tc（p=1）", lambda: self.stage3(1)), ("Stage 3：共用 Tc（p=2）", lambda: self.stage3(2)),
                 ("Stage 4：JJ 模型", lambda: self.stage4(sns_curves, shared_spec))]
        for k, (label, fn) in enumerate(steps):
            if progress:
                progress(k, len(steps), f"Ic 擬合 {label}")
            fn()
        for res in self.results.values():
            if res["at_bound"]:
                self.notes.append(brief(f"⚠ [{res['stage']}] Ic {res['curve']} {res['label']}："
                                        f"{', '.join(res['at_bound'])} 貼在擬合邊界，資料無法約束此參數，數值不宜直接解讀",
                                        f"[{res['stage']}] Ic {res['curve']}：{', '.join(res['at_bound'])} 貼在擬合邊界"))
        return self

    # ---- 查詢 ----
    def stage_results(self, stage, labels=None):
        return [r for (s, _, l), r in self.results.items() if s == stage and (labels is None or l in labels)]

    def find(self, curve, label):
        """標籤比對不分大小寫、忽略空白。"""
        key = "".join(label.lower().split())
        for (_, c, l), r in self.results.items():
            if c == curve and "".join(l.lower().split()) == key:
                return r
        return None

    def labels(self, curve):
        return [l for (_, c, l) in self.results if c == curve]

    def summary(self):
        rows = []
        for r in self.results.values():
            rows.append(dict(stage=r["stage"], curve=r["curve"], model=r["label"], R2=r["R2"],
                             RMSE=r["RMSE"], params=fmt_params(r), at_bound=", ".join(r["at_bound"])))
        order = {n: k for k, n in enumerate(self.curves)}
        rows.sort(key=lambda d: (order.get(d["curve"], 99), -(d["R2"] if np.isfinite(d["R2"]) else -9)))
        return rows


def fmt_params(res, k=1.0):
    """參數的文字；k：Ic0、A 要乘多少（顯示成 μA、nA 時用）。"""
    parts = []
    for n, v in res["params"].items():
        w = k if n in ("Ic0", "A") else 1.0
        v = v * w
        if n in res["fixed"]:
            parts.append(f"{n}={v:.4g} (fixed)")
        elif n in res["at_bound"]:
            parts.append(f"{n}={v:.4g} (貼邊界!)")
        else:
            parts.append(f"{n}={v:.4g}±{res['errors'][n] * w:.2g}")
    return ", ".join(parts)
