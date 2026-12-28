"""零磁場也有的二極體效應：往上、往下掃的正負共四張，照時間反轉直接比（v2.189.0，使用者 2026-12-28）。

時間反轉要把電流、磁場、「磁場是怎麼掃過來的」一起反過來：往上掃的 I⁺ 在 b，要和往下掃的 |I⁻| 在 −b 一樣大（往下掃的 I⁺ 和往上掃的 |I⁻| 也是）。
  · 只有兩張都往上掃的時候：磁滯讓兩邊走不同的狀態，要自己找一個中心疊起來——找中心的時候會把一部分真的差吃掉，狀態不同又會多出假的差。
  · 四張都有就不用找中心：磁鐵的剩磁也跟著反號，讀值的 0 就是中心。對不上的只剩：外面固定的磁場（整張圖移一點就對得上）、
    卡在樣品裡沒有跟著反過來的磁通、和真的不隨磁場反號的二極體效應。前一種這裡分得出來，後兩種要零磁場重新降溫再量一次才分得出來。
"""
from __future__ import annotations

import numpy as np

PARTS = 8                # 磁場切幾段看方向是不是一致


def _on(Ba, a, Bb, b, c):
    """|I⁻| 以 c 反過來放到 I⁺ 的磁場上 → (差 a(B) − b(2c − B), 和)；沒量到、描不到的 = NaN。"""
    from .diode import differ
    o = np.argsort(Bb)
    other = differ(2 * c - Ba, a, np.asarray(Bb, float)[o], np.asarray(b, float)[o])
    return a - other, a + other


def _joint(first, second, c):
    x, y = _on(*first, c), _on(*second, c)
    return np.concatenate([x[0], y[0]]), np.concatenate([x[1], y[1]])


def _mid(v):
    """去掉最大、最小各一成之後的平均（電流一格一格的，中位數會卡在整格）。"""
    v = np.sort(v[np.isfinite(v)])
    k = len(v) // 10
    return float(np.mean(v[k:len(v) - k])) if len(v) else np.nan


def _steady(v):
    """每一段的值 → (平均, 平均的誤差, 有幾成同一個方向)。"""
    v = v[np.isfinite(v)]
    if len(v) < 4:
        return np.nan, np.nan, 0.0
    m = float(np.mean(v))
    return m, float(np.std(v, ddof=1) / np.sqrt(len(v))), float(np.mean(np.sign(v) == np.sign(m)))


def compare(first, second, step, floor):
    """first = (B, 往上掃的 I⁺, B, 往下掃的 |I⁻|)、second = (B, 往下掃的 I⁺, B, 往上掃的 |I⁻|)，都是 A、T。
    → dict(kind, mean, err = 不反號的部分（I⁺ 比 |I⁻| 大多少，整段磁場平均）和誤差, part = 佔兩邊和的幾成, at0 = 在零磁場附近的, c = 整張移多少最合, moved, gap0、gap = 移之前、之後差多少（中位數）, D = 兩條差, big = 最大的 Ic)。
      "none" 四張都對得上／"shift" 移一點就對得上：外面固定的磁場／"real" 有固定方向的差／"messy" 對不上，但沒有固定方向／None 重疊的磁場太少。"""
    span = float(min(np.ptp(first[0]), np.ptp(first[2]), np.ptp(second[0]), np.ptp(second[2])))
    D0, _s = _joint(first, second, 0.0)
    if np.isfinite(D0).sum() < 4 * PARTS:
        return None
    big = float(np.nanmax(np.concatenate([first[1], first[3], second[1], second[3]])))
    size = lambda d: float(np.nanmedian(np.abs(d)))      # noqa: E731

    def loose(c):
        """移到 c 之後還差多少；容許 I⁺、I⁻ 差一個固定的比例，不然真的差會被「移」吃掉一部分。"""
        d, s_ = _joint(first, second, c)
        return size(d - _mid(d / np.where(s_ > 0.2 * big, s_, np.nan)) * s_)
    cs = np.linspace(-0.1 * span, 0.1 * span, 81)
    k = int(np.argmin([loose(c) for c in cs]))
    fine = np.linspace(cs[max(k - 1, 0)], cs[min(k + 1, 80)], 21)
    c = float(fine[int(np.argmin([loose(x) for x in fine]))])
    grid = float(np.median(np.abs(np.diff(first[0]))))
    moved = abs(c) > max(1.5 * grid, 0.004 * span) and loose(0.0) > 1.5 * max(loose(c), 0.5 * floor, 0.25 * step)
    c = c if moved else 0.0
    D, both = _joint(first, second, c)
    n1, v, w = len(first[0]), [], []
    for B, at in ((first[0], slice(0, n1)), (second[0], slice(n1, None))):
        d, s_ = D[at], np.where(both[at] > 0.2 * big, both[at], np.nan)        # Ic 快到 0 的那幾點，差一格就是好幾成：算比例時不看
        for part in np.array_split(np.argsort(B), PARTS // 2):
            if np.isfinite(d[part]).sum() >= 4:
                v.append(_mid(d[part]))
                w.append(_mid(d[part] / s_[part]))
    mean, err, same = _steady(np.array(v))
    part, perr, psame = _steady(np.array(w))
    near = np.abs(np.concatenate([first[0], second[0]]) - c) <= 0.05 * span
    at0 = _mid(D[near]) if np.isfinite(D[near]).sum() >= 3 else np.nan
    sure = np.isfinite(mean) and mean * part > 0 and abs(mean) > max(0.01 * big, 0.5 * step) and ((abs(mean) > 3.0 * err and same >= 0.85) or (abs(part) > 3.0 * perr and psame >= 0.85))
    fits = size(D) <= max(3.0 * floor, step, 0.02 * big)
    return dict(kind="real" if sure else "messy" if not fits else "shift" if moved else "none", mean=mean, err=float(max(err, 0.15 * step)) if np.isfinite(err) else np.nan, part=part,
                at0=at0, c=c, moved=moved, gap0=size(D0), gap=size(D), D=(D[:n1], D[n1:]), big=big)
