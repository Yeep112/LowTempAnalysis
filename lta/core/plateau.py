"""超導平台在哪裡、停在多少（v2.140.0，使用者 2026-12-24「DC 的 drift 造成整條線平移…讓中間平掉的地方對齊」）。

量電壓時放大器、電表的零點會慢慢漂：每一條 IV 整條往上或往下移一點。超導區間的電壓本來是 0，所以平台停在多少 = 那一條的 DC 偏移。
從電流 0（掃描範圍沒有 0 就最靠近的那一點）往兩邊走，走到離開平台為止，取中間那一段的中位數：
不受往上跳的位置、兩端頂到上限、左右不對稱影響（「減平均」會：跳的位置隨溫度變，平均就跟著變）。
沒有超導平台的資料（正常態直線）→ 走到的範圍很短、左右對稱，結果就是電流 0 附近的值。
"""
from __future__ import annotations

import numpy as np

TOL_NOISE = 6.0           # 離開平台：差超過 6 倍雜訊
TOL_SPAN = 0.002          # 或整個範圍的 0.2 %
MIN_FRAC = 0.05           # 平台至少要佔掃描範圍的 5 % 才算「有平台」


def find(x, y):
    """→ dict(level 平台的高度, lo, hi 平台從哪裡到哪裡, n 幾點, ok 是不是真的有平台)；點太少 → None。"""
    x, y = np.asarray(x, float).ravel(), np.asarray(y, float).ravel()
    m = np.isfinite(x) & np.isfinite(y)
    if m.sum() < 5:
        return None
    noise = 1.4826 * float(np.median(np.abs(np.diff(y[m]) - np.median(np.diff(y[m]))))) / np.sqrt(2)
    x, y = x[m], y[m]
    o = np.argsort(x, kind="stable")
    x, y = x[o], y[o]
    span, width = float(np.ptp(y)), float(np.ptp(x))
    if width <= 0:
        return dict(level=float(np.median(y)), lo=float(x[0]), hi=float(x[-1]), n=int(y.size), ok=False)
    i0 = int(np.argmin(np.abs(x)))
    k = max(2, y.size // 100)
    level = float(np.median(y[max(0, i0 - k):i0 + k + 1]))
    tol = max(TOL_NOISE * noise, TOL_SPAN * span)
    a = b = i0
    for _ in range(4):
        out = np.abs(y - level) > tol
        out = out & (np.convolve(out, np.ones(3), "same") >= 2)          # 單獨一個跳點不算離開
        left, right = np.flatnonzero(out[:i0 + 1]), np.flatnonzero(out[i0:])
        a = int(left[-1]) + 1 if left.size else 0
        b = i0 + int(right[0]) - 1 if right.size else y.size - 1
        if b < a:
            a = b = i0
        new = float(np.median(y[a:b + 1]))
        if abs(new - level) <= 0.01 * tol:
            break
        level = new
    wide = float(x[b] - x[a])
    seg_x, seg_y = x[a:b + 1], y[a:b + 1]
    ok = wide >= MIN_FRAC * width and seg_x.size >= 5
    if ok and span > 0:                                     # 真的平：平台裡的斜率比整條的小很多
        s = abs(np.polyfit(seg_x, seg_y, 1)[0])
        ok = s * width < 0.2 * span
    if not ok:                                              # 沒有平台：只用電流 0 附近左右對稱的幾點
        level = float(np.median(y[max(0, i0 - k):i0 + k + 1]))
    return dict(level=level, lo=float(x[a]), hi=float(x[b]), n=int(b - a + 1), ok=bool(ok))


def level(x, y):
    got = find(x, y)
    return np.nan if got is None else got["level"]
