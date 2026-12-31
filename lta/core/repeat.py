"""同一個條件重複量很多次的 I⁺、I⁻：平均、誤差、正負真的不一樣大嗎（v2.182.0，使用者 2026-12-28）。

不對稱 A = I⁺ + I⁻（I⁻ 保留負號；文獻寫 Ic⁺ − |Ic⁻|）。切換電流每次量本來就會跳，所以看平均、看誤差：
  · 誤差 = 標準差 ÷ √次數。隔壁幾次會一起偏（慢慢飄、磁通跳來跳去）的話，有效的次數比較少，照相鄰的相關性放大。
  · 每次都跳不到一個電流點：再量幾次也不會更準，加上電流點自己的誤差。
  · 次數少的時候用 t 分布：95 % 範圍、「確定不是 0」的門檻（99.7 %，次數多的時候 = 3 倍誤差）都比較寬。
只用 numpy。
"""
from __future__ import annotations

import numpy as np

_DF = np.array([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 15, 20, 30, 60, 1e9])
_T95 = np.array([12.71, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228, 2.179, 2.131, 2.086, 2.042, 2.000, 1.960])
_T997 = np.array([235.8, 19.21, 9.219, 6.620, 5.507, 4.904, 4.530, 4.277, 4.094, 3.957, 3.764, 3.586, 3.422, 3.270, 3.130, 3.000])
LEAST = 4                # 至少幾對才下結論


def student(n, sure=False):
    """n 次（可以不是整數：真正獨立的次數）的 t：95 %（sure=True：99.7 %）。"""
    return float(np.interp(-1.0 / max(n - 1, 1), -1.0 / _DF, _T997 if sure else _T95))


def pair(plus, minus):
    """正、負各量的先後（數字，越小越早）→ [(第幾個正的, 第幾個負的)…]：每一個正的配離它最近、還沒配過的負的；配不到的不要。"""
    free, out = list(range(len(minus))), []
    for i in np.argsort(plus, kind="stable"):
        if not free:
            break
        j = min(free, key=lambda k: (abs(minus[k] - plus[i]), minus[k]))
        free.remove(j)
        out.append((int(i), int(j)))
    return sorted(out, key=lambda ij: plus[ij[0]] + minus[ij[1]])


def alternating(plus, minus):
    """正、負有沒有輪流量：全部的正量完才量負 → False（慢慢飄會變成假的不對稱）。"""
    if min(len(plus), len(minus)) < 3:
        return True
    order = np.argsort(np.concatenate([plus, minus]), kind="stable")
    s = np.concatenate([np.ones(len(plus)), -np.ones(len(minus))])[order]
    return int((np.diff(s) != 0).sum()) >= 3


def summary(y, step=0.0):
    """很多次的值 → dict(n, mean, sd, err = 平均的誤差, half = 95 % 範圍的一半, sure = 確定不是 0（99.7 %）, maybe = 95 % 範圍沒有蓋到 0、但還不到確定, times = 平均是誤差的幾倍, lag = 相鄰的相關性, wander = 隔壁幾次會一起偏（誤差已經放大）, drift = 從頭到尾變多少（看得出在變才給，不然 0）)。"""
    y = np.asarray(y, float)
    y = y[np.isfinite(y)]
    n = len(y)
    if n < 2:
        return dict(n=n, mean=float(y.mean()) if n else np.nan, sd=np.nan, err=np.nan, half=np.nan, sure=False, maybe=False, times=0.0, lag=0.0, wander=False, drift=0.0)
    mean, sd, lag, drift, free, wander = float(y.mean()), float(y.std(ddof=1)), 0.0, 0.0, float(n), False
    err = sd / np.sqrt(n)
    if n >= 8 and sd > 0:
        d = y - mean
        lag = float((d[1:] * d[:-1]).sum() / (d * d).sum())
        lag = min(lag + (1 + 4 * lag) / n, 0.9)                             # 次數少的時候算出來的相關性會偏小，補回來
        if lag > 1.0 / np.sqrt(n):
            free = max(n * (1 - lag) / (1 + lag), 5.0)                      # 真正獨立的次數；8、10 次算出來的相關性本身就很不準，最多減到 5 次（不然誤差會放大到十幾倍，8 對全部在同一邊也說看不出來）
            err = sd / np.sqrt(free)
            wander = True
    if n >= 6 and sd > 0:
        x = np.arange(n) - 0.5 * (n - 1)
        k = float((x * y).sum() / (x * x).sum())
        rest = y - mean - k * x
        ek = float(np.sqrt((rest ** 2).sum() / (n - 2) / (x * x).sum()))
        if abs(k) > 4.5 * ek and abs(k) * (n - 1) > 2.0 * float(rest.std(ddof=2)):
            drift = k * (n - 1)
    if sd < step:                                                           # 每次都落在同一兩個電流點：平均不會更準
        err = float(np.hypot(err, step / np.sqrt(12)))
    times = abs(mean) / err if err > 0 else (np.inf if mean else 0.0)
    half = student(max(free, 2.0)) * err
    sure = bool(n >= LEAST and times > student(max(free, 2.0), True))
    return dict(n=n, mean=mean, sd=sd, err=err, half=half, sure=sure, maybe=bool(n >= LEAST and not sure and abs(mean) > half), times=float(times), lag=lag, wander=wander, drift=drift)


def far_off(y, k=8.0):
    """離其他的很遠的那幾次（可能找錯地方）→ 第幾個。"""
    y = np.asarray(y, float)
    if len(y) < 8:
        return []
    m = np.median(y)
    s = 1.4826 * float(np.median(np.abs(y - m)))
    return [int(i) for i in np.flatnonzero(np.abs(y - m) > k * s)] if s > 0 else []


def enough(sd, target):
    """要分得出 target 這麼大的差，大約要量幾對（3 倍誤差）。"""
    return int(np.ceil((3.0 * sd / target) ** 2)) if target > 0 and np.isfinite(sd) else 0


def together(stats):
    """同一個條件、好幾次降溫的 summary() → "same" 每次都確定不是 0 而且同一邊、"flip" 有兩次確定而且相反、"some" 有的看得出來有的看不出來、"none" 都看不出來、"" 只有一次。"""
    if len(stats) < 2:
        return ""
    sign = [np.sign(s["mean"]) for s in stats if s["sure"]]
    if not sign:
        return "none"
    if len(set(sign)) > 1:
        return "flip"
    return "same" if len(sign) == len(stats) else "some"


def line_fit(x, y, err):
    """A 對磁場的直線（照誤差加權）→ dict(slope, zero = 在哪裡變成 0, zero_err) 或 None（少於三個磁場、斜率分不出來）。"""
    x, y, err = (np.asarray(v, float) for v in (x, y, err))
    ok = np.isfinite(x) & np.isfinite(y) & np.isfinite(err) & (err > 0)
    x, y, err = x[ok], y[ok], err[ok]
    if len(np.unique(x)) < 3:
        return None
    w = 1.0 / err ** 2
    xm, ym = (w * x).sum() / w.sum(), (w * y).sum() / w.sum()
    sxx = (w * (x - xm) ** 2).sum()
    k = float((w * (x - xm) * (y - ym)).sum() / sxx)
    more = max(1.0, float(np.sqrt((w * (y - ym - k * (x - xm)) ** 2).sum() / max(len(x) - 2, 1))))      # 點散得比誤差大：誤差跟著放大
    ek = more / np.sqrt(sxx)
    if abs(k) < 3 * ek:
        return None
    zero = xm - ym / k
    return dict(slope=k, slope_err=float(ek), zero=float(zero), zero_err=float(np.hypot(more / np.sqrt(w.sum()), (zero - xm) * ek) / abs(k)))
