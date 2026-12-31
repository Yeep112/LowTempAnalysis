"""二極體效應（I⁺ + I⁻）跟著 Ic 怎麼變（v2.213.0，使用者 2026-12-31「1-10」）：不對稱 ∝ (Ic)^p，每個溫度一點。

  p = 2        電流自己的磁場（電流分布不均勻）：Ic 小一半，它造成的磁場小一半，Ic(B) 的斜率也小一半 → 不對稱剩四分之一
  p = 1        整條跟著 Ic 一起縮放
  p ≈ 1.4～1.6  沒有反轉中心的薄膜的理論：不對稱 ∝ (Tc − T)²、平均 ∝ (Tc − T)^1.5，接近 Tc 是 4/3（Daido、Ikeda、Yanase，Phys. Rev. Lett. 128, 037001 (2022)）；
               範圍是用薄膜臨界電流的整條式子（Bardeen）在 0.05～0.95 Tc 算的
為什麼不直接給 (Tc − T) 的次方：試過。真的照薄膜理論編的資料，Tc 一起擬合量到的是 1.2 和 1.6，不是 1.5 和 2（離 Tc 遠的時候式子不一樣、擬合的 Tc 會偏低），拿來和理論比會認錯。
p 不用知道 Tc：編的 5 個溫度、誤差 3 %，最冷的 0.35 K 到 0.65 Tc 也分得出 1、1.5、2。理論是薄膜的，不是接面：只拿來比較。只用 numpy。
"""
from __future__ import annotations

import numpy as np

LEAST = 4                # 至少幾個不同的溫度
SURE = 0.35              # ± 比這個大就只說還分不出來
KINDS = ((1.0, 1.0, "整條跟著 Ic 一起縮放（p = 1）"), (1.33, 1.6, "沒有反轉中心的薄膜理論（p ≈ 1.4 ~ 1.6）"), (2.0, 2.0, "電流自己的磁場、電流分布不均勻（p = 2）"))


def slope(x, y, ex, ey):
    """ln y = a + p·ln x，兩邊都有誤差 → (p, ±)。± 看點離直線多遠（比誤差估的大就用大的）；點不夠、x 幾乎沒變 → None。"""
    x, y, ex, ey = (np.asarray(v, float) for v in (x, y, ex, ey))
    ok = np.isfinite(x) & np.isfinite(y) & (x > 0) & (y > 0)
    if ok.sum() < 3 or np.log(x[ok].max() / x[ok].min()) < 0.2:
        return None
    u, v, su, sv = np.log(x[ok]), np.log(y[ok]), np.maximum(ex[ok] / x[ok], 0.005), np.maximum(ey[ok] / y[ok], 0.005)
    p = 1.0
    for _ in range(30):
        w = 1 / (sv ** 2 + (p * su) ** 2)
        um, vm = np.average(u, weights=w), np.average(v, weights=w)
        q = float(np.sum(w * (u - um) * (v - vm)) / np.sum(w * (u - um) ** 2))
        if abs(q - p) < 1e-6:
            break
        p = q
    chi = float(np.sum(w * (v - vm - p * (u - um)) ** 2)) / max(len(u) - 2, 1)
    return p, float(np.sqrt(max(chi, 1.0) / np.sum(w * (u - um) ** 2)))


def fits(p, e):
    """差在兩倍誤差以內的是哪幾種。"""
    return [say for lo, hi, say in KINDS if lo - 2 * e <= p <= hi + 2 * e]
