"""接面的大小（v2.205.0）：切換電流密度 J_c、R_N·A；從回復電流算阻尼 β_c 和電容 C。只用 numpy。

β_c = 2π·I_c·R_N²·C/Φ₀（RCSJ 模型）。欠阻尼（β_c > 1）的接面，電流退回來要小到 I_r 才回到零電壓，I_r/I_c 只由 β_c 決定。
常用的近似 I_r/I_c = 4/(π√β_c) 只有 β_c 很大才準（β_c = 3 時會多算 19 %、1.5 時多算 43 %），所以用查表：
i = sin φ + φ̇/√β_c + φ̈ 直接積分（四階 Runge–Kutta），二分找還能一直轉的最小電流；零溫、沒有發熱。"""
from __future__ import annotations

import numpy as np

from .linefit import calm

PHI0 = 2.067833848e-15          # Wb
RETRAP = [(0.8, 0.9945), (0.9, 0.9813), (1.0, 0.9643), (1.2, 0.9264), (1.5, 0.8701), (2, 0.7899), (2.5, 0.7261), (3, 0.6748), (4, 0.5974), (5, 0.5413), (6, 0.4984),
          (8, 0.4363), (10, 0.3927), (12, 0.3600), (16, 0.3134), (20, 0.2812), (25, 0.2521), (35, 0.2137), (50, 0.1792), (70, 0.1517), (100, 0.1270), (140, 0.1074), (200, 0.0899)]
SAME = 0.97                     # 回來的電流有去的這麼大：看不出遲滯（β_c 大約 1 以下）
HEAT = "通常偏大：電流退回來時樣品還是熱的，也會晚一點才回到零電壓，看起來就像電容比較大（反過來，I_c 被熱擾動提早跳掉時會偏小）。"
PLATE = 100.0                   # fF/μm²：平行板（ε_r = 7）只有 0.6 nm 厚才這麼大；比這個還大就不是電容，是發熱


def area_param(**kw):
    """「接面重疊的面積」：填一次，用得到的頁面都一起算（shared）；跟著樣品資料夾記。"""
    from .registry import P
    return P("jj_area", "接面重疊的面積（μm²，空白 = 不算）", "", **dict(dict(
        shared=True, tip="上下兩片超導重疊的面積（光學照片或 AFM 量的）。填一次，過剩電流、描出隨磁場變的 Ic、上下掃比較這三頁都會用：J_c = I_c ÷ 面積（A/cm²）、R_N·A（Ω·μm²）、每 μm² 的電容"), **kw))


def area_of(p):
    """參數裡填的面積（μm²）；空白、不是數字、不是正的 → None。"""
    try:
        a = float(str(p.get("jj_area") or "").strip())
    except ValueError:
        return None
    return a if np.isfinite(a) and a > 0 else None


def number(x):
    """1234 → "1230"、4.9e5 → "4.9×10⁵"。"""
    if not np.isfinite(x):
        return "—"
    if x == 0 or 1e-2 <= abs(x) < 1e5:
        return f"{float(f'{x:.3g}'):g}"
    a, b = f"{x:.2e}".split("e")
    return f"{float(a):g}×10" + str(int(b)).translate(str.maketrans("-0123456789", "⁻⁰¹²³⁴⁵⁶⁷⁸⁹"))


def density(Ic, area):
    """I_c（A）÷ 面積（μm²）→ A/cm²。"""
    return Ic / (area * 1e-8)


def size_words(area, Ic=None, RN=None):
    """→ ["J_c = 4900 A/cm²", "R_N·A = 140 Ω·μm²"]；沒有填面積 → []。"""
    if not area:
        return []
    return ([f"J_c = {number(density(Ic, area))} A/cm²"] if Ic and np.isfinite(Ic) else []) + ([f"R_N·A = {number(RN * area)} Ω·μm²"] if RN and np.isfinite(RN) else [])


def beta_c(ratio):
    """I_r/I_c → β_c（查表、中間對 ln β_c 內插）；沒有遲滯 → nan。"""
    if not 0 < ratio < SAME:
        return float("nan")
    b, r = np.array(RETRAP, float).T
    if ratio < r[-1]:
        return float((4 / (np.pi * ratio)) ** 2 * b[-1] / (4 / (np.pi * r[-1])) ** 2)
    return float(np.exp(np.interp(-ratio, -r, np.log(b))))


def capacitance(beta, Ic, RN):
    """β_c → C（F）。"""
    return beta * PHI0 / (2 * np.pi * Ic * RN ** 2)


def normal_R(I, V, part=0.7):
    """電流最大那三成 → R_N（Ω；正、負兩邊各擬合，取平均）；點不夠 → nan。
    用 V² 對 I² 的斜率 = R_N²：過阻尼 V = R_N·√(I² − I_c²)、欠阻尼 V = R_N·I 都對。直接用 V 對 I 的斜率，只掃到 I_c 兩倍的過阻尼接面會多算兩成六。"""
    I, V = np.asarray(I, float), np.asarray(V, float)
    good = np.isfinite(I) & np.isfinite(V)
    k = np.flatnonzero(good)
    good[k[~calm(I[k], V[k])]] = False                                       # 單獨跳開的點不算（v2.206.0）
    out = []
    for s in (1, -1):
        x = s * I
        on = good & (x > part * np.nanmax(np.abs(I)))
        if on.sum() >= 6 and np.ptp(I[on]) > 0:
            a, b = float(np.max(np.abs(I[on]))), float(np.max(np.abs(V[on]))) or 1.0
            out.append(float(np.sqrt(max(np.polyfit((I[on] / a) ** 2, (V[on] / b) ** 2, 1)[0], 0.0))) * b / a)
    return float(np.mean(out)) if out else float("nan")


def switches(I, V, legs):
    """同一筆 I–V（照量的順序）和它的每一段 [(從, 到, …)…] → (R_N, {1: {"ic", "ir"}, −1: {…}})：
    往外掃離開零電壓的電流 = 切換 I_c；往回掃回到零電壓的電流 = 回復 I_r。標在跳的那兩點中間；看不到 = nan。"""
    I, V = np.asarray(I, float), np.asarray(V, float)
    RN = normal_R(I, V)
    got = {s: {"ic": [], "ir": []} for s in (1, -1)}
    if not RN > 0:
        return RN, {s: {"ic": np.nan, "ir": np.nan} for s in got}
    d2 = np.diff(V[np.isfinite(V)], 2)
    noise = 1.4826 * float(np.median(np.abs(d2))) / np.sqrt(6) if len(d2) else 0.0
    for a, b, *_way in legs:
        for s in (1, -1):
            x, v = s * I[a:b], s * V[a:b]
            m = np.isfinite(x) & np.isfinite(v) & (x > 0)
            x, v = x[m], v[m]
            if len(x) < 8:
                continue
            out = x[-1] > x[0]
            if not out:
                x, v = x[::-1], v[::-1]                                     # 一律由小到大看
            mid = np.median([np.r_[v[0], v[:-1]], v, np.r_[v[1:], v[-1]]], axis=0)       # 三點取中間：跳的位置不變，雜訊小三分之一
            on = mid > np.maximum(0.1 * RN * x, 4 * noise)
            if not on[-3:].all() or on[:3].all():                            # 一直是零電壓、或從 0 就有電阻
                continue
            k = int(np.flatnonzero(~on)[-1])                                 # 最後一個還在零電壓的點
            got[s]["ic" if out else "ir"].append(0.5 * (x[k] + x[k + 1]))
    return RN, {s: {k: float(np.median(v)) if v else np.nan for k, v in q.items()} for s, q in got.items()}


def damping(I, V, legs, area=None):
    """→ dict(RN, ic, ir, ratio, beta, C, c_area, sides) 或 None（沒有同時量到切換和回復、不是超導）。
    c_area = 每 μm² 幾 fF。正、負都有就平均；只有從 −I 掃到 +I 一段的，拿一邊的回復、另一邊的切換（當成正負一樣大）。"""
    RN, q = switches(I, V, legs)
    ic, ir = (np.array([q[s][k] for s in (1, -1)], float) for k in ("ic", "ir"))
    if not (np.isfinite(ic).any() and np.isfinite(ir).any()) or not RN > 0:
        return None
    a, b = float(np.nanmean(ic)), float(np.nanmean(ir))
    both = np.isfinite(ic) & np.isfinite(ir)
    ratio = float(np.mean(ir[both] / ic[both])) if both.any() else b / a
    beta = beta_c(ratio)
    C = capacitance(beta, a, RN) if np.isfinite(beta) else float("nan")
    return dict(RN=RN, ic=a, ir=b, ratio=ratio, beta=beta, C=C, c_area=C * 1e15 / area if area else float("nan"), sides=q, mixed=not both.any())


def damping_words(q, cur):
    """damping() 的結果 → 幾行字。cur(電流) → 字。"""
    head = f"切換 I_c = {cur(q['ic'])}、回復 I_r = {cur(q['ir'])}（I_r ÷ I_c = {q['ratio']:.2f}" + ("，正、負各一段：當成兩邊一樣大" if q["mixed"] else "") + f"），R_N = {q['RN']:.3g} Ω"
    if not np.isfinite(q["beta"]):
        most = capacitance(1.0, q["ic"], q["RN"])
        return [head, f"  回來和去的一樣大：過阻尼（β_c 大約 1 以下），電容比 {number(most * 1e15)} fF 小"]
    out = [head, f"  阻尼 β_c ≈ {number(q['beta'])}（RCSJ 模型查表）→ 電容 C ≈ {number(q['C'] * 1e15)} fF" + (f"，每 μm² {number(q['c_area'])} fF" if np.isfinite(q["c_area"]) else "")]
    if np.isfinite(q["c_area"]) and q["c_area"] > PLATE:
        out.append(f"  ⚠ 每 μm² 超過 {PLATE:g} fF：平行板（ε_r = 7）要薄到 0.6 nm 以下才有這麼大，所以不是電容，是發熱讓它晚一點才回到零電壓")
    else:
        out.append("  " + HEAT + ("" if np.isfinite(q["c_area"]) else "填了接面面積就能和平行板（ε_r = 7、厚 5 nm 大約 12 fF/μm²）比"))
    return out
