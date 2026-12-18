"""Landau fan（v2.81.0，改進清單第 8 項）：R_xx 色圖（閘極 × 磁場），照「⚡ 閘極換算」的載子濃度畫
填充因子 ν 的線 B = n·h/(ν·e)；量子霍爾的谷應該落在線上，可以檢查閘極換算（介電層厚度、V₀）對不對。"""
from __future__ import annotations

import numpy as np

from ..core import gatecal as GC
from ..core import physics as PH
from ..core.registry import P, Result, analysis
from ._common import CMAPS, RANGES, add_map, color_limits

NAME = "Landau fan（R_xx：閘極 × 磁場，標 ν）"
NU_SETS = ["石墨烯（±2, ±6, ±10, ±14, ±18）", "整數（1–8）", "不標"]


def _nus(choice):
    if choice == NU_SETS[0]:
        return [2, 6, 10, 14, 18]
    if choice == NU_SETS[1]:
        return list(range(1, 9))
    return []


def _requires(info):
    u = dict(getattr(info, "units", {}) or {})
    sp = list(getattr(info, "setpoints", []) or [])
    return len(sp) >= 2 and any(u.get(n) == "T" for n in sp[:2]) and any(u.get(n) == "V" for n in sp[:2])


@analysis("2D", NAME, group="閘極", icon="⋔", order=230, multi=False, requires=_requires, params=[
    P("nu", "標填充因子 ν 的線", NU_SETS[0], NU_SETS, tip="B = n·h/(ν·e)：n 用「▾ 工具 → ⚡ 閘極換算」的設定（介電層、V₀）"),
    P("logz", "R 取 log", True, tip="量子霍爾的谷很深，log 比較看得出來"),
    P("cmap", "色盤", "viridis", CMAPS),
    P("range", "色階範圍", RANGES[0], RANGES),
], help="一筆 閘極 × 磁場 的 2D（R_xx）：色圖上畫填充因子 ν 的線。谷落在線上 = 閘極換算對；"
        "整組線歪掉 → 改「⚡ 閘極換算」的介電層厚度；整組平移 → 改 V₀。")
def landau_fan(fig, items, p):
    it = items[0]
    m = it.map2d()
    sl, fa = m.slow, m.fast
    if sl.unit == "V" and fa.unit == "T":
        G, B, Z, gname = sl.values, fa.values, m.z.values, sl.name
    elif sl.unit == "T" and fa.unit == "V":
        G, B, Z, gname = fa.values.T, sl.values.T, m.z.values.T, fa.name
    else:
        ax = fig.add_subplot(111)
        ax.text(0.5, 0.5, "要一個軸是閘極（V）、一個軸是磁場（T）", ha="center", va="center", transform=ax.transAxes)
        return Result(text="這筆不是 閘極 × 磁場 的 2D")
    G, B, Z = (np.asarray(a, float) for a in (G, B, Z))
    Zp = np.log10(np.abs(Z) + 1e-30) if p["logz"] else Z
    ax = fig.add_subplot(111)
    zl = ("log₁₀|" + m.z.sym + "|") if p["logz"] else f"{m.z.sym} ({m.z.unit})"
    add_map(fig, ax, G, B, Zp, p["cmap"], color_limits(Zp, p["range"]), zl)
    cal = GC.get(gname)
    gv = np.unique(G[np.isfinite(G)])
    n = GC.density(gv, cal)
    b0, b1 = np.nanmin(B), np.nanmax(B)
    drawn = 0
    for nu in _nus(p["nu"]):
        for sgn in (1, -1):
            Bn = n * PH.H / (sgn * nu * PH.E)
            ok = (Bn <= b1) & (Bn >= b0) & (np.abs(Bn) > 1e-3 * max(abs(b0), abs(b1)))
            if ok.sum() >= 2:
                ax.plot(gv[ok], Bn[ok], color="w", lw=0.8, ls="--", alpha=0.9, gid="nohover")
                k = int(np.flatnonzero(ok)[-1])
                ax.text(gv[k], Bn[k], f"{sgn * nu}", color="w", fontsize=7, gid="nohover")
                drawn += 1
    ax.set_xlim(np.nanmin(G), np.nanmax(G))
    ax.set_ylim(b0, b1)
    ax.set_xlabel(f"{gname} (V)")
    ax.set_ylabel("B (T)")
    src = "預設值（還沒在 ⚡ 閘極換算設定）" if cal.get("default") else "⚡ 閘極換算的設定"
    txt = (f"run {it.run_id}：ν 的線用 {src}：{cal.get('material', '')} ε_r = {cal.get('eps_r')}、"
           f"d = {cal.get('d_nm')} nm、V₀ = {cal.get('V0', 0)} V；C = {GC.capacitance(cal) * 1e-4 / PH.E:.4g} cm⁻²/V")
    return Result(text=txt + ("" if drawn else "\n（磁場範圍裡沒有 ν 的線：閘極換算可能還沒設定）"),
                  cards=[("C/e", f"{GC.capacitance(cal) * 1e-4 / PH.E:.4g} cm⁻²/V"), ("ν 線", f"{drawn} 條")],
                  hint="白色虛線 = 填充因子 ν；谷沒落在線上 → 改「▾ 工具 → ⚡ 閘極換算」")
