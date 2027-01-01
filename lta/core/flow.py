"""功能之間的「下一步」（v2.67.0，使用者 2026-12-16「整理一下」）：做完一個分析，常接著做的下一個。
只放名稱（不 import 分析模組）；介面在圖上方的一鍵列加「下一步 → …」，按了就切到那個功能（同一筆資料）。"""
from __future__ import annotations

NEXT = {
    # 1D
    "曲線（IV / VI）": ["微分 dV/dI · dI/dV"],
    "微分 dV/dI · dI/dV": ["微分 dV/dI 對 V", "轉折點追蹤 + I vs T（log dV/dI 台階）", "峰的半高寬 FWHM 對 T"],
    "轉折點追蹤 + I vs T（log dV/dI 台階）": ["Ic vs T 擬合（power law / AB / SNS）"],
    "IV 轉折點 + Ic vs T（二次微分）": ["Ic vs T 擬合（power law / AB / SNS）"],
    "正負對折比較（Ic⁺、|Ic⁻| 差多少）": ["重複量 I⁺、I⁻（I⁺ + I⁻ 是不是 0）"],
    "±I 輪流切換（整流、超導二極體開關）": ["超導二極體的 IV（I_c±、I_r±、效率）"],
    "I_c± 對磁場（每個磁場正、負輪流量）": ["±I 輪流切換（整流、超導二極體開關）", "超導二極體的 IV（I_c±、I_r±、效率）"],
    "超導二極體的 IV（I_c±、I_r±、效率）": ["±I 輪流切換（整流、超導二極體開關）"],
    # 2D：看圖 → 切線
    "色圖（量測值）+ 點擊切線": ["指定位置的 IV / dV/dI 疊圖", "切換電流 Ic vs B（磁場）"],
    "色圖（微分 dZ/dF）+ 點擊切線": ["指定位置的 IV / dV/dI 疊圖", "切換電流 Ic vs B（磁場）"],
    # 找 Ic → 比較 → 算物理量（使用者：Ic vs B → J(x) → 描出 Ic 邊界 → 多筆疊圖）
    "切換電流 Ic vs B（磁場）": ["超電流分布 J(x)（Dynes–Fulton）", "描出 Ic 邊界（I>0 / I<0 干涉圖案）"],
    "超電流分布 J(x)（Dynes–Fulton）": ["描出 Ic 邊界（I>0 / I<0 干涉圖案）"],
    "描出 Ic 邊界（I>0 / I<0 干涉圖案）": ["多筆 Ic(B) 疊圖（干涉圖案比較）"],
    "描出隨磁場變的 Ic（正負疊在一起）": ["二極體效應 JDE（I⁺、I⁻、ΔI 對磁場）", "接面和 bulk 的轉變（接面有沒有超出 bulk）", "正負對折 2D（Ic⁺、|Ic⁻| 對磁場）"],
    "接面和 bulk 的轉變（接面有沒有超出 bulk）": ["切換電流 Ic vs B（磁場）"],
    # 閘極
    "Ic vs Vg（切換電流）": ["R vs Vg（電阻）"],
    "雙閘極色圖（V_b × V_t → 載子濃度 n、位移場 D）": ["雙閘極：電荷中性線的原點與斜率"],
}


def next_steps(name, available=None, limit=3):
    """name 的下一步（available：目前清單上有的功能名稱；None = 不過濾）。"""
    out = [n for n in NEXT.get(name, []) if available is None or n in available]
    return out[:limit]


def short(name):
    s = str(name)
    k = s.find("（")
    return s[:k].strip() if k > 0 else s


# v2.68.0：相近的功能在左邊清單合成一張卡片，卡片上選一種（使用者 2026-12-16「合併功能」）。
# 底下還是原本的功能（名字、設定、結果檔、批次、AI 連線都照舊），所以舊的設定、結果檔一定對得上。
MERGES = [
    ("IV 曲線", "∿", [("曲線（IV / VI）", "曲線"), ("微分 dV/dI · dI/dV", "dV/dI 對 I"), ("曲線 + 微分 上下對照", "上下對照"), ("曲線 + 微分 疊圖", "疊圖"),
                       ("曲線 + 二次微分 疊圖", "二次微分 疊圖")]),
    ("lock-in", "〰", [("lock-in 三張（V–I、dV/dI、相位）", "三張"),
                    ("lock-in dV/dI 再對 I 微分（d²V/dI²）", "再微分 d²V/dI²")]),      # v2.75.0
    ("dV/dI 對 V（MAR）", "⫶", [("微分 dV/dI 對 V", "dV/dI 對 V"), ("dV/dI 對 V + I–V 上下對照", "上下對照"),
                             ("dV/dI 對 V + I–V 疊圖", "疊圖")]),
    ("色圖 + 點擊切線", "▦", [("色圖（量測值）+ 點擊切線", "量測值"), ("色圖（微分 dZ/dF）+ 點擊切線", "微分"),
                         ("閘極微分 dZ/dV_g（色圖 + 切線）", "閘極微分"), ("3D 瀑布圖（每條掃描一條線）", "3D 瀑布")]),
    ("找轉折點 + Ic vs T", "◈", [("轉折點追蹤 + I vs T（log dV/dI 台階）", "dV/dI 疊圖 + I vs T"),
                             ("IV 轉折點 + Ic vs T（二次微分）", "IV + Ic vs T")]),
]


# v2.135.0：左欄收成圖示時，圖示下面的短名稱（最多 4 個中文字寬）和圖示。用卡片名稱的開頭找；沒列到的用功能名稱前 4 個字。
# 以前只有圖示：三個功能都是 ⇅、三個是波浪，不滑過去看不出是什麼。
RAIL = {
    "1D": [("IV 曲線", "∿", "IV 曲線"), ("lock-in", "〰", "lock-in"), ("FFT", "ƒ", "FFT"), ("直方圖", "▥", "直方圖"), ("上下掃", "⇄", "上下掃"), ("正負對折", "⇋", "正負對折"),
           ("背景相減", "⊖", "扣背景"), ("線性化", "╱", "線性化"), ("dV/dI 對 V", "⫶", "MAR"), ("找轉折點", "◈", "轉折點"),
           ("Ic vs T", "↘", "Ic(T)"), ("接面和 bulk", "⊓", "bulk"), ("重複量", "⊳", "重複量"), ("±I 輪流切換", "⎍", "整流"), ("超導二極體的 IV", "⟲", "JDE IV"), ("I_c± 對磁場", "⋈", "Ic±(B)"), ("峰的半高寬", "∩", "半高寬"), ("電阻 R", "Ω", "電阻"), ("過剩電流", "⊿", "I_exc"), ("降溫曲線", "↧", "T_c"),
           ("轉移曲線", "⌐", "FET"), ("TLM", "≣", "TLM"), ("霍爾", "⊥", "霍爾")],
    "2D": [("色圖 + ", "▦", "色圖"), ("FFT", "ƒ", "FFT"), ("指定位置的 IV", "≋", "切線疊圖"), ("跨 run", "⇶", "跨 run"),
           ("指定位置切線", "◈", "切線轉折"), ("切換電流 Ic vs B", "↯", "Ic(B)"), ("描出隨磁場變", "⌁", "描 Ic"), ("接面和 bulk", "⊓", "bulk"), ("二極體效應", "⊳", "JDE"), ("正負對折", "⇋", "正負對折"), ("描出 Ic", "⌇", "描邊界"), ("多筆 Ic", "≡", "多筆 Ic"),
           ("超電流分布", "∫", "J(x)"), ("磁場方向", "⊥∥", "方向比較"), ("Ic vs Vg", "⇡", "Ic(Vg)"), ("R vs Vg", "Ω", "R(Vg)"),
           ("雙閘極色圖", "◫", "雙閘極"), ("雙閘極：", "↘", "中性線"), ("Landau", "⋔", "Landau")],
}


def rail_label(category, title, icon=""):
    """左欄收成圖示時：(圖示, 短名稱)。"""
    for head, glyph, lab in RAIL.get(category, []):
        if str(title).startswith(head):
            return glyph, lab
    return icon or "•", short(title)[:4]


def merge_map():
    """功能名稱 → (卡片名稱, 圖示, [(成員名稱, 選項名稱)…])。"""
    out = {}
    for title, icon, members in MERGES:
        for name, _lab in members:
            out[name] = (title, icon, members)
    return out


def merge_of(name):
    """這個功能在哪一張合起來的卡片、選哪一種：(卡片名稱, 選項名稱)；沒有合 → None。"""
    m = merge_map().get(name)
    if m is None:
        return None
    return m[0], dict(m[2])[name]
