"""功能之間的「下一步」（v2.67.0，使用者 2026-12-16「整理一下」）：做完一個分析，常接著做的下一個。
只放名稱（不 import 分析模組）；介面在圖上方的一鍵列加「下一步 → …」，按了就切到那個功能（同一筆資料）。"""
from __future__ import annotations

NEXT = {
    # 1D
    "曲線（IV / VI）": ["微分 dV/dI · dI/dV"],
    "微分 dV/dI · dI/dV": ["轉折點追蹤 + I vs T（log dV/dI 台階）"],
    "轉折點追蹤 + I vs T（log dV/dI 台階）": ["Ic vs T 擬合（power law / AB / SNS）"],
    "IV 轉折點 + Ic vs T（二次微分）": ["Ic vs T 擬合（power law / AB / SNS）"],
    # 2D：看資料 → 切線
    "色圖（量測值）+ 點擊切線": ["指定位置的 IV / dV/dI 疊圖", "切換電流 Ic vs B（磁場）"],
    "色圖（微分 dZ/dF）+ 點擊切線": ["指定位置的 IV / dV/dI 疊圖", "切換電流 Ic vs B（磁場）"],
    # 超導 × 磁場（使用者：Ic vs B → J(x) → 描出 Ic 邊界 → 多筆疊圖）
    "切換電流 Ic vs B（磁場）": ["超電流分布 J(x)（Dynes–Fulton）", "描出 Ic 邊界（I>0 / I<0 干涉圖案）"],
    "超電流分布 J(x)（Dynes–Fulton）": ["描出 Ic 邊界（I>0 / I<0 干涉圖案）"],
    "描出 Ic 邊界（I>0 / I<0 干涉圖案）": ["多筆 Ic(B) 疊圖（干涉圖案比較）"],
    # 閘極
    "Ic vs Vg（切換電流）": ["R vs Vg（電阻）"],
    "雙閘極色圖（V_b × V_t → 載子濃度 n、位移場 D）": ["雙閘極：電荷中性線的原點與斜率"],
}


def next_steps(name, available=None, limit=2):
    """name 的下一步（available：目前清單上有的功能名稱；None = 不過濾）。"""
    out = [n for n in NEXT.get(name, []) if available is None or n in available]
    return out[:limit]


def short(name):
    s = str(name)
    k = s.find("（")
    return s[:k].strip() if k > 0 else s
