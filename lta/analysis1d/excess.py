"""過剩電流 I_exc、I_c·R_N（v2.81.0，使用者 18:40 的清單：「和 MAR 分析最相關，從同一批 I–V 得到接面透明度」）。

高偏壓（|V| > 幾個 Δ/e）兩側各擬合一條直線 V = R_N·(I − I₀)：I₀ 就是外插到 V = 0 的電流，
I_exc = (I₀⁺ − I₀⁻)/2；e·I_exc·R_N/Δ 照 OTBK（SNS）或 BTK（NS）換成介面的 Z 和透明度 D = 1/(1+Z²)。
I_c = |V| 還沒超過門檻的最大電流（正負兩邊平均）；I_c·R_N 和 πΔ/2e（Ambegaokar–Baratoff）比較。
"""
from __future__ import annotations

import numpy as np

from ..core import fitreport as FR
from ..core import junction as JN
from ..core import physics as PH
from ..core.measurement import si_scale
from ..core.registry import P, Result, analysis

NAME = "過剩電流 I_exc、I_c·R_N（接面透明度）"
JUNCTIONS = ["SNS（OTBK，兩個介面）", "NS（BTK，一個介面）"]


def ic_of(I, V, thr):
    """|V| < thr 的最大 |I|（正負各一個）；回傳 (Ic⁺, Ic⁻)，找不到 → nan。"""
    I, V = np.asarray(I, float), np.asarray(V, float)
    ok = np.isfinite(I) & np.isfinite(V)
    I, V = I[ok], V[ok]
    sc = np.abs(V) < thr
    pos = I[(I > 0) & sc]
    neg = I[(I < 0) & sc]
    return (float(pos.max()) if pos.size else float("nan")), (float(-neg.min()) if neg.size else float("nan"))


def excess(I, V, vmin):
    """高偏壓兩側的直線 → dict(RN, I0p, I0n, Iexc, fit_p, fit_n)；有一邊點不夠 → 只用另一邊。"""
    I, V = np.asarray(I, float), np.asarray(V, float)
    ok = np.isfinite(I) & np.isfinite(V)
    I, V = I[ok], V[ok]
    out = {}
    for side, m in (("p", V > vmin), ("n", V < -vmin)):
        f = PH.linfit(I[m], V[m]) if m.sum() >= 4 else None     # V = R_N·I + b → I₀ = −b/R_N
        out["fit_" + side] = f
        out["I0" + side] = (-f["b"] / f["a"]) if f and f["a"] else float("nan")
    fs = [f for f in (out["fit_p"], out["fit_n"]) if f]
    if not fs:
        return None
    out["RN"] = float(np.mean([f["a"] for f in fs]))
    out["dRN"] = float(np.sqrt(sum(f["da"] ** 2 for f in fs))) / len(fs)       # 兩側獨立擬合的平均
    vals = [v for v in (out["I0p"], -out["I0n"]) if np.isfinite(v)]
    out["Iexc"] = float(np.mean(vals)) if vals else float("nan")
    errs = []                                      # I₀ = −b/a：∂I₀ 用 a、b 的共變異（兩個高度相關，不能當成獨立的）
    for f in fs:
        if f["a"]:
            a, b = f["a"], f["b"]
            errs.append(max((f["db"] / a) ** 2 + (b * f["da"] / a ** 2) ** 2 - 2 * b * f["dab"] / a ** 3, 0.0))
    out["dIexc"] = float(np.sqrt(sum(errs))) / len(errs) if errs else float("nan")
    return out


def integral_doubt(it):
    """只有 lock-in 的 dV/dI、V 是積分來的（v2.179.0）：峰很窄的時候積分差多少（V）。不是積分來的 → 0。
    相鄰兩點差很多的地方，中間長什麼樣子不知道：梯形積分最多差（差 × 一格 ÷ 2）。"""
    if getattr(it, "volt_how", "") != "int":
        return 0.0
    import copy
    raw = copy.copy(it)
    raw.set_steps(list(it.steps))                            # 不積分的那一份：dV/dI
    c = raw.curve()
    x, y = np.asarray(c.x.values, float), np.asarray(c.y.values, float)
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    if len(x) < 12:
        return 0.0
    gap, step = np.abs(np.diff(y)), np.abs(np.diff(x))
    big = gap > 10 * np.median(gap)
    side = x[1:] > 0
    return float(max((0.5 * gap * step)[big & m].sum() for m in (side, ~side)))


@analysis("1D", NAME, group="超導 × 溫度", icon="⊿", order=109, fits=True, modes=("current_bias",), needs_sc="I_exc、Ic", params=[
    P("vmin", "高偏壓擬合：|V| 下限（mV；0 = 自動 = 4Δ/e）", 0.0,
      tip="這個電壓以上當成正常態（直線）；要在 MAR 結構外面（|V| > 2Δ/e，最好 3–5Δ/e）"),
    P("delta", "Δ（meV；0 = 用 T_c 算 1.764·k_B·T_c）", 0.0, tip="例如 Al 約 0.18 meV、Nb 約 1.4 meV"),
    P("tc", "T_c（K；Δ 填 0 時用）", 1.2, tip="超導電極的 T_c：Δ = 1.764·k_B·T_c（BCS）；Δ 有填就不用"),
    P("junction", "接面", JUNCTIONS[0], JUNCTIONS,
      tip="SNS（例如石墨烯接兩個超導電極）：OTBK，Z = 0 時 e·I_exc·R_N/Δ = 8/3；NS：BTK，Z = 0 時 4/3"),
    P("ic_v", "I_c 判斷：|V| 超過（μV）", 5.0, tip="|V| 還沒超過這個值的最大電流 = I_c（正負兩邊平均）"),
    JN.area_param(),
], help="從 I–V 的高偏壓直線外插到 V = 0 得到過剩電流 I_exc，換成介面透明度；也算 I_c·R_N。"
        "選很多個溫度一起畫：右邊是 I_exc、I_c 對溫度。")
def excess_current(fig, items, p):
    delta = float(p["delta"]) * 1e-3 * PH.E if float(p["delta"]) > 0 else PH.bcs_gap(float(p["tc"]))   # J
    vmin = float(p["vmin"]) * 1e-3 if float(p["vmin"]) > 0 else 4 * delta / PH.E
    sns = p["junction"] == JUNCTIONS[0]
    multi = len(items) > 1
    ax = fig.add_subplot(121 if multi else 111)
    ax_t = fig.add_subplot(122) if multi else None
    lines, cards, rows, ts, fits, doubt = [], [], [], [], [], {}
    area = JN.area_of(p)
    data = [(it, *(np.asarray(q, float) for q in it.iv())) for it in items]
    sx, ux = si_scale(np.concatenate([q[1] for q in data]), "A")
    sy, uy = si_scale(np.concatenate([q[2] for q in data]), "V")
    for it, I, V in data:
        ax.plot(I / sx, V / sy, ".", ms=1.5, color=it.color, label=it.label)
        if np.nanmax(np.abs(V)) <= vmin:
            lines.append(f"run {it.run_id}：|V| 沒有超過 {vmin * 1e3:.3g} mV，沒有正常態可以擬合（「|V| 下限」填小一點）")
            continue
        ex = excess(I, V, vmin)
        if ex is None:
            lines.append(f"run {it.run_id}：高偏壓的點不夠")
            continue
        RN, Iexc = ex["RN"], ex["Iexc"]
        for side in ("p", "n"):
            f, I0 = ex["fit_" + side], ex["I0" + side]
            if f is None:
                continue
            ii = np.linspace(I0, f["x"].max() if side == "p" else f["x"].min(), 30)
            ax.plot(ii / sx, (f["a"] * ii + f["b"]) / sy, "--", color=it.color, lw=0.9, gid="nohover")
            ax.plot([I0 / sx], [0], "x", color=it.color, ms=6, gid="nohover")
        icp, icn = ic_of(I, V, float(p["ic_v"]) * 1e-6)
        Ic = float(np.nanmean([icp, icn])) if np.isfinite([icp, icn]).any() else float("nan")
        ratio = PH.E * Iexc * RN / delta
        most = PH.excess_ratio(0, sns)                      # 完全透明（Z = 0）時的上限：超過就不是這個模型能解釋的（v2.175.0）
        over = ratio > 1.05 * most
        Z, D = (float("nan"), float("nan")) if over else PH.z_from_excess(ratio, sns)      # v2.204.0：超過上限不給 Z、D（以前還是寫 D = 1.00）
        sI, uI = si_scale([abs(v) for v in (Iexc, Ic) if np.isfinite(v)], "A")              # v2.204.0：以前一律 nA，0.6 mA 寫成 6.07×10⁵ nA
        icrn = Ic * RN
        ab = np.pi * delta / (2 * PH.E)
        used = [f for f in (ex["fit_p"], ex["fit_n"]) if f]
        rep = FR.make("過剩電流（高偏壓直線）", [
            FR.par("R_N", RN, ex["dRN"], "Ω"), FR.par("I_exc", Iexc / sI, ex["dIexc"] / sI, uI)],
            y=np.concatenate([f["y"] for f in used]), pred=np.concatenate([f["y"] - f["resid"] for f in used]),
            k=2 * len(used), rmse_unit="μV", rmse_scale=1e-6, run=it.run_id, label=it.label)
        fits.append(rep)
        lines.append(FR.line(rep))
        lines.append(f"　　eI_excR_N/Δ = {ratio:.3g} → " + (f"超過理論上限 {most:.3g}，算不出透明度　" if over else f"Z = {Z:.3g}、透明度 D = {D:.2f}　") +
                     f"I_c = {Ic / sI:.4g} {uI}　I_cR_N = {icrn * 1e6:.4g} μV（{icrn / ab:.2f} × πΔ/2e）")
        size = JN.size_words(area, Ic, RN)
        if size:
            lines.append("　　" + "　".join(size) + f"（面積 {area:g} μm²）")
        rows.append([it.run_id, it.T, RN, Iexc, ratio, None if over else Z, None if over else D, Ic, icrn] + ([JN.density(Ic, area), RN * area] if size else []))
        if it.T is not None:
            ts.append((it.T, Iexc, Ic, it.color))
        if not cards:
            cards = [("I_exc", PH.fmt_pm(Iexc / sI, ex["dIexc"] / sI, uI)), ("R_N", PH.fmt_pm(RN, ex["dRN"], "Ω")), ("I_cR_N", f"{icrn * 1e6:.4g} μV"),
                     ("eI_excR_N/Δ", f"{ratio:.3g}")] + ([] if over else [("Z", f"{Z:.3g}"), ("透明度 D", f"{D:.2f}")]) + [tuple(t.split(" = ", 1)) for t in size]
            if over:
                doubt = {k: f"eI_excR_N/Δ = {ratio:.3g} 超過理論上限 {most:.3g}：高偏壓那一段還不是正常態（發熱、後面還有台階），或 Δ 填小了" for k in ("I_exc", "eI_excR_N/Δ", "Z", "透明度 D")}
    if cards and not doubt:                                 # 第一筆（結果卡寫的那一筆）
        first = next(it for it, _I, _V in data if it.run_id == rows[0][0])
        off = integral_doubt(first)
        from ..analysis2d._common import fmt_current
        if off > 0.1 * abs(rows[0][3]) * rows[0][2]:
            say = (f"沒有直流電壓，V 是 dV/dI 對 I 積分來的：Ic 那裡的峰只有一兩個電流點寬，積分可能差到 {off * 1e6:.3g} μV，"
                   f"I_exc 就會差到 {fmt_current(off / rows[0][2])}。要準的話同時記直流電壓，或 Ic 附近的點掃密一點")
            doubt = {k: say for k in ("I_exc", "eI_excR_N/Δ", "Z", "透明度 D")}
    ax.axhline(0, color="0.7", lw=0.6)
    ax.axvline(0, color="0.7", lw=0.6)
    for sgn in (1, -1):
        ax.axhline(sgn * vmin / sy, color="#3b82f6", ls=":", lw=0.8, gid="nohover")
    ax.set_xlabel(f"I ({ux})")
    ax.set_ylabel(f"V ({uy})")
    ax.set_title("虛線 = 高偏壓直線，× = 外插到 V = 0（I₀）", fontsize=8)
    if len(items) <= 8:
        ax.legend(fontsize=7, loc="upper left")
    if ax_t is not None and ts:
        ts.sort()
        st, ut = si_scale([v for t in ts for v in t[1:3]], "A")
        ax_t.plot([t[0] for t in ts], [t[1] / st for t in ts], "o-", color="#2563eb", label="I_exc")
        ax_t.plot([t[0] for t in ts], [t[2] / st for t in ts], "s--", color="#f59e0b", label="I_c")
        ax_t.set_xlabel("T (K)")
        ax_t.set_ylabel(f"I ({ut})")
        ax_t.legend(fontsize=8)
    if ax_t is not None and not rows:                       # v2.137.0：一筆都擬合不了 → 不留一張空的 0–1 圖
        ax_t.set_axis_off()
        ax_t.text(0.5, 0.5, f"電壓都沒有超過 {vmin * 1e3:.3g} mV\n要更大的電流才看得到正常態", transform=ax_t.transAxes,
                  ha="center", va="center", fontsize=10, color="0.45", gid="nohover")
    lines.append("")
    src = "填的" if float(p["delta"]) > 0 else "1.764·k_B·T_c，T_c = " + f"{float(p['tc']):g} K"
    lines.append(f"Δ = {delta / PH.E * 1e3:.4g} meV（{src}）　"
                 f"擬合 |V| > {vmin * 1e3:.3g} mV　{'OTBK（SNS）' if sns else 'BTK（NS）'}，"
                 f"Z = 0 時 eI_excR_N/Δ = {PH.excess_ratio(0, sns):.3g}")
    lines += ["⚠ " + next(iter(doubt.values()))] if doubt else []
    return Result(text="\n".join(lines), cards=cards, doubt=doubt, fits=fits, export={"excess": (
        ["run_id", "T (K)", "R_N (Ohm)", "I_exc (A)", "eIexcRN/Delta", "Z", "D", "Ic (A)", "IcRN (V)"] + (["Jc (A/cm2)", "RN*A (Ohm um2)"] if area else []), rows)},
        hint="藍色虛線 = 擬合的電壓下限（要在 MAR 結構外面）；I_exc 是負的 = 有 deficit current（介面很差或還沒到正常態）")
