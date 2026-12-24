"""看圖之前先提醒的事（v2.140.0）：不是樣品造成的平台、減平均造成的假位移。只看、只說，不改資料。"""
from __future__ import annotations

import numpy as np

FLAT = 0.003          # 平台：y 和最大（最小）值差不到整個範圍的 0.3 %
WIDTH = 0.08          # 平台至少要佔那一側的 8 %


def _flat_side(x, y):
    """x > 0 那一側的盡頭：|y| 停在最大值不動 → (從哪個 x 開始, 停在哪個 y)；沒有 → None。"""
    m = x > 0
    if m.sum() < 20:
        return None
    x, y = x[m], y[m]
    s = 1.0 if np.nanmean(y[x > 0.9 * x.max()]) >= 0 else -1.0
    v = s * y
    top, span = float(v.max()), float(np.ptp(v))
    if top <= 0 or span <= 0:
        return None
    near = v >= top - FLAT * span
    if near.sum() < 8 or x[near].max() < 0.98 * x.max():
        return None
    lo, hi = float(np.percentile(x[near], 2)), float(x.max())
    w = hi - lo
    if w < WIDTH * hi or near[(x >= lo)].mean() < 0.9:
        return None
    before = (x < lo) & (x >= lo - w)
    if before.sum() < 5 or np.ptp(v[before]) < 10 * FLAT * span:       # 平台前面本來就平 → 不是突然頂到
        return None
    return lo, s * top


def flat_ends(x, y):
    """電流很大之後電壓停住不動：(負側從哪裡, 正側從哪裡, 停在多少)；沒有 → None。電源的電壓上限（compliance）或電表量程的樣子。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    if x.size < 40:
        return None
    p, n = _flat_side(x, y), _flat_side(-x, y)
    if p is None and n is None:
        return None
    return (None if n is None else -n[0], None if p is None else p[0], max(abs(q[1]) for q in (p, n) if q is not None))


def mean_shift(curves):
    """好幾條 IV 一起「減平均」：每條往上跳的位置、掃的範圍不一樣 → 平均不一樣 → 本來都是 0 的超導平台被推開。
    curves = [(x, y 原始)]；回傳 (減平均之後平台之間最多差多少, 原本差多少)；沒有變差（或沒有平台可以比）→ None。"""
    from .plateau import find
    before, after, span = [], [], 0.0
    for x, y in curves:
        x, y = np.asarray(x, float), np.asarray(y, float)
        g = find(x, y)
        ok = np.isfinite(x) & np.isfinite(y)
        if g is None or not g["ok"]:
            continue
        before.append(g["level"])
        after.append(g["level"] - float(y[ok].mean()))
        span = max(span, float(np.ptp(y[ok])))
    if len(after) < 2:
        return None
    a, b = max(after) - min(after), max(before) - min(before)
    return (a, b) if a > b + 0.005 * span else None
