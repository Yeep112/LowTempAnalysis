"""範例資料庫多出來的資料（v2.129.0）：霍爾、降溫曲線、Landau fan、lock-in。全部是程式算出來的假資料。

以前範例資料只有 IV、磁場 / 閘極色圖、FET、TLM：第一次用的人點「霍爾」「T_c」「Landau fan」「lock-in」沒有東西可以試，
說明卡也沒有示意圖。selftest.make_db 的資料不動（很多測試照它的 run 編號），這裡只接在後面。"""
from __future__ import annotations

import numpy as np

CONTACTS = "I+_1, V+_2, V-_3, I-_4"
E, H = 1.602176634e-19, 6.62607015e-34
CG = 6.7e14                       # 每伏的載子濃度 (m⁻²/V)：故意比「⚡ 閘極換算」的預設值（280 nm，7.7e14）小，試得出「從谷的位置找 C」


def add_all(add, rng):
    """add(種類, 名稱, 欄位, 欄位名稱, 資料) → run 編號（selftest.make_db 裡的那個）。回傳 {種類: [run]}。"""
    out = {}
    I0 = 1e-7
    B = np.linspace(-1, 1, 201)
    spec = [("y_field", "T", []), ("meas_voltage_K2", "V", ["y_field"])]
    cols = ["y_field", "meas_voltage_K2"]
    out["hall"] = []
    for vg in (10, 20, 30):                          # R_xy = B/(ne)，混進一點 R_xx（偶函數，反對稱化會消掉）
        n = CG * vg
        R = B / (n * E) + 15 * B ** 2 + rng.normal(0, 1.5, B.size)
        out["hall"].append(add("Rxy vs By", f"Rxy_vs_By_{CONTACTS}, I={I0:g}, BG_26={vg}V, T_1.6K", spec, cols, np.column_stack([B, R * I0])))
    out["rxx"] = [add("Rxx vs By", f"Rxx_vs_By_{CONTACTS}, I={I0:g}, BG_26=20V, T_1.6K", spec, cols,
                      np.column_stack([B, (180 + 40 * B ** 2 + rng.normal(0, 1.0, B.size)) * I0]))]
    # 降溫再升溫：T_c 4.00 K，升降溫差 40 mK（降溫太快的遲滯）；溫度計解析度 5 mK → 有重複的溫度
    T = np.linspace(6.0, 3.0, 400)

    def R_T(t, tc):
        return 100 * (1 + 0.02 * (t - 4)) / (1 + np.exp(-np.clip((t - tc) / 0.04, -500, 500)))
    R = np.r_[R_T(T, 3.98), R_T(T[::-1], 4.02)] + rng.normal(0, 0.3, 800)
    out["cool"] = [add("R vs T", f"R_vs_T_{CONTACTS}, cooldown",
                       [("temperature", "K", []), ("meas_resistance", "Ω", ["temperature"])],
                       ["temperature", "meas_resistance"], np.column_stack([np.round(np.r_[T, T[::-1]] / 0.005) * 0.005, R]))]
    # Landau fan：R_xx 在 ν = ±2、±6、±10… 有谷
    rows = []
    for vg in np.linspace(-40, 40, 81):
        for b in np.linspace(0.2, 9, 60):
            nu = CG * vg * H / (E * b)
            osc = np.exp(-6.0 / b) * np.cos(np.pi * (nu - 2) / 2) if abs(nu) > 1 else 0.0
            rows.append((vg, b, (300 + 2500 / (1 + (vg / 2.5) ** 2)) * max(1 - 0.9 * osc, 0.05) * I0 * (1 + rng.normal(0, 0.01))))
    out["fan"] = [add("Rxx BG vs By", f"Rxx_BG vs By_{CONTACTS}, I={I0:g}, BG_26, T_1.6K",
                      [("appl_BG", "V", []), ("y_field", "T", []), ("meas_voltage_K2", "V", ["appl_BG", "y_field"])],
                      ["appl_BG", "y_field", "meas_voltage_K2"], rows)]
    # lock-in：直流 V、交流振幅、相位（I_ac = 1 nA 寫在名稱裡）；超導隙裡 dV/dI 小、邊緣有峰
    I = np.linspace(-1e-6, 1e-6, 401)
    iac = 1e-9
    out["lockin"] = []
    for t, ic in ((0.1, 4.5e-7), (0.6, 3.0e-7)):
        s = 2.5e-8
        g = 0.5 * (1 + np.tanh((np.abs(I) - ic) / s))
        dv = 200 * g + 260 * np.exp(-((np.abs(I) - ic) / (1.6 * s)) ** 2) + 2
        V = np.concatenate([[0.0], np.cumsum(0.5 * (dv[1:] + dv[:-1]) * np.diff(I))])
        V -= np.interp(0.0, I, V)
        out["lockin"].append(add("IV", f"IV_{CONTACTS}, lockin_{iac:g}, T_{t}K",
                                 [("appl_current", "A", []), ("meas_voltage_K2", "V", ["appl_current"]),
                                  ("meas_voltage_Lockin1", "V", ["appl_current"]), ("meas_phase_Lockin1", "deg", ["appl_current"])],
                                 ["appl_current", "meas_voltage_K2", "meas_voltage_Lockin1", "meas_phase_Lockin1"],
                                 np.column_stack([I, V + rng.normal(0, 1e-7, I.size), dv * iac * (1 + rng.normal(0, 0.01, I.size)),
                                                  1.5 + rng.normal(0, 0.4, I.size)])))
    # v2.134.0：起始頁那幾張圖用的（名稱裡有 demo）：像真的接面 —— RSJ 的 I–V、Fraunhofer 圖案、Ambegaokar–Baratoff 的溫度
    def rsj(i, ic, rn, s):
        """電阻分流接面：|I| > Ic 時 V = R_N √(I² − Ic²)、裡面是 0；s = 雜訊讓轉變變圓的寬度（電流，A；和高斯摺積）。"""
        d = i[1] - i[0]
        n = int(np.ceil(4 * s / d))
        x = np.arange(-n, n + 1) * d
        k = np.exp(-0.5 * (x / s) ** 2)
        wide = np.concatenate([i[0] + x[:n], i, i[-1] + x[n + 1:]])
        v = np.sign(wide) * rn * np.sqrt(np.maximum(wide ** 2 - ic ** 2, 0.0))
        return np.convolve(v, k / k.sum(), mode="valid")
    I = np.linspace(-2e-6, 2e-6, 401)
    out["show_iv"] = []
    for t in (0.05, 0.4, 0.8, 1.2, 1.5, 1.8, 2.1):
        ic = 1.35e-6 * np.sqrt(max(np.cos(np.pi / 2 * (t / 2.2) ** 2), 0)) * np.tanh(1.74 * np.sqrt(max(2.2 / t - 1, 0)))
        out["show_iv"].append(add("IV", f"IV_{CONTACTS}, demo, T_{t}K", [("appl_current", "A", []), ("meas_voltage_K2", "V", ["appl_current"])],
                                  ["appl_current", "meas_voltage_K2"],
                                  np.column_stack([I, rsj(I, ic, 180.0, (3 + 2.5 * t) * 1e-8) + rng.normal(0, 5e-8, I.size)])))
    B, I = np.linspace(-7e-3, 7e-3, 141), np.linspace(-1.6e-6, 1.6e-6, 161)
    rows = []
    for b in B:                                      # 週期 2 mT、中心 +0.3 mT
        ic = 1.3e-6 * np.hypot(np.sinc((b - 0.3e-3) / 2e-3), 0.02)
        rows.append(np.column_stack([np.full(I.size, b), I, rsj(I, ic, 180.0, 4e-8) + rng.normal(0, 6e-7, I.size)]))
    out["show_map"] = [add("IV vs By", f"IV_vs_By_{CONTACTS}, demo, T_0.05K",
                           [("y_field", "T", []), ("appl_current", "A", []), ("meas_voltage_K2", "V", ["y_field", "appl_current"])],
                           ["y_field", "appl_current", "meas_voltage_K2"], np.concatenate(rows))]
    # ±I 輪流切換（v2.199.0）：I⁺ = 0.9 μA、|I⁻| = 0.5 μA 的接面灌 ±0.7 μA：只有負的那一邊有電壓
    seg = np.repeat(np.tile([1.0, -1.0], 8), 12)
    V = np.where(seg < 0, -180.0 * np.sqrt(0.7 ** 2 - 0.5 ** 2) * 1e-6, 0.0) + rng.normal(0, 1e-6, seg.size)
    out["switch"] = [add("IV switch", f"IV_switch_{CONTACTS}, demo, T_0.05K, By_1mT",
                         [("count", "", []), ("appl_current", "A", ["count"]), ("meas_voltage_K2", "V", ["count"])],
                         ["count", "appl_current", "meas_voltage_K2"], np.column_stack([np.arange(seg.size, dtype=float), seg * 7e-7, V]))]
    # 同一個接面的 IV（v2.223.0）：0 → ±I 往外掃、往回走各一筆，正、負磁場各一組（大的那一邊對調）；往回走到 0.35 μA 才變回超導
    out["jde"], x = [], np.linspace(0, 1.3e-6, 131)
    for b in (1, -1):
        for s in (1, -1):
            ic = 0.9e-6 if s == b else 0.5e-6
            for i, hot, tail in ((x, x > ic, f"I_0_I{'+' if s > 0 else '-'}"), (x[::-1], x[::-1] > 0.35e-6, f"I_I{'+' if s > 0 else '-'}_0")):
                v = s * 180.0 * np.sqrt(np.maximum(i ** 2 - 0.3e-6 ** 2, 0)) * hot + rng.normal(0, 1e-6, i.size)
                out["jde"].append(add("IV", f"IV_{CONTACTS}, demo, T_0.05K, By_{b}mT, {tail}", [("appl_current", "A", []), ("meas_voltage_K2", "V", ["appl_current"])],
                                      ["appl_current", "meas_voltage_K2"], np.column_stack([s * i, v])))
    # 同一個接面：沿著磁場走，每個磁場 +I、−I 輪流量的 Ic（v2.224.0，方波 notebook 的 DO = 8）；±1 mT 差最多，和上面那幾筆對得起來
    B = np.linspace(-3, 3, 31)
    odd = 0.2e-6 * B * np.exp(0.5 * (1 - B * B))
    out["scan"] = [add("Ic_B", f"Ic_B_{CONTACTS}, demo, T_0.05K", [("y_field", "T", []), ("Ic_plus", "A", ["y_field"]), ("Ic_minus", "A", ["y_field"])], ["y_field", "Ic_plus", "Ic_minus"],
                       np.column_stack([1e-3 * B, 0.7e-6 + odd + rng.normal(0, 5e-9, 31), 0.7e-6 - odd + rng.normal(0, 5e-9, 31)]))]
    return out
