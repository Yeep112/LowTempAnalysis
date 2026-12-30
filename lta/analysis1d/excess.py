"""過剩電流 I_exc、I_c·R_N（v2.81.0，使用者 18:40 的清單：「和 MAR 分析最相關，從同一批 I–V 得到接面透明度」）。

高偏壓（|V| > 幾個 Δ/e）兩側各擬合一條直線 V = R_N·(I − I₀)：I₀ 就是外插到 V = 0 的電流，
I_exc = (I₀⁺ − I₀⁻)/2；e·I_exc·R_N/Δ 照 OTBK（SNS）或 BTK（NS）換成介面的 Z 和透明度 D = 1/(1+Z²)。
過阻尼的接面在 Ic 幾倍以內本來就是彎的（V = R_N·√(I² − I_c²)），用一條直線擬合 R_N 會太大、還多出假的 I_exc：兩種一起擬合（core/linefit.py，v2.206.0）。
I_c = |V| 還沒超過門檻的最大電流（正負兩邊平均）；I_c·R_N 和 πΔ/2e（Ambegaokar–Baratoff）比較。
"""
from __future__ import annotations

import numpy as np

from ..core import fitreport as FR
from ..core import junction as JN
from ..core import linefit as LF
from ..core import physics as PH
from ..core.measurement import si_scale
from ..core.registry import P, Result, analysis

NAME = "過剩電流 I_exc、I_c·R_N（接面透明度）"
JUNCTIONS = ["SNS（OTBK，兩個介面）", "NS（BTK，一個介面）"]


def quiet_thr(I, V, thr):
    """雜訊比門檻的四成還大：門檻放大到 5 倍雜訊（不然零電壓那一段的雜訊就超過門檻，I_c 會變小；v2.206.0）→ 用的門檻（V）。"""
    v = np.asarray(V, float)[np.argsort(np.asarray(I, float), kind="stable")]
    d = np.diff(v[np.isfinite(v)], 2)
    s = 1.4826 * float(np.median(np.abs(d))) / np.sqrt(6) if len(d) else 0.0
    return 5 * s if s > 0.4 * thr else thr


def ic_of(I, V, thr):
    """|V| < thr 的最大 |I|（正負各一個）；回傳 (Ic⁺, Ic⁻)，找不到 → nan。"""
    I, V = np.asarray(I, float), np.asarray(V, float)
    ok = np.isfinite(I) & np.isfinite(V)
    I, V = I[ok], V[ok]
    out = []
    for s in (1, -1):
        x = s * I
        o = np.argsort(x[x > 0], kind="stable")
        x, on = x[x > 0][o], (np.abs(V[x > 0]) < thr)[o]
        k = np.flatnonzero(on)
        while len(k) and on[max(k[-1] - 4, 0):k[-1] + 1].mean() < 0.5:       # 前後都已經有電壓、單獨一點剛好掉到 0（跳點）：不是超導（v2.206.0）
            k = k[:-1]
        out.append(float(x[k[-1]]) if len(k) and k[-1] < len(x) - 1 else float("nan"))      # 掃到底都還沒有電壓的那一邊不算（v2.206.0：0 → +I 的，以前把 −10⁻²⁰ A 當成另一邊的 I_c，平均少一半）
    return tuple(out)


def excess(I, V, vmin, Ic=float("nan")):
    """高偏壓兩側 → dict(RN, dRN, Iexc, dIexc, sides = [(哪一邊, R, I₀, |I|, |V|, 擬合的 |V|)…]，和 linefit.high_bias 的其他結果)；有一邊點不夠 → 只用另一邊；都不夠 → None。"""
    I, V = np.asarray(I, float), np.asarray(V, float)
    ok = np.isfinite(I) & np.isfinite(V)
    I, V = I[ok], V[ok]
    calm = LF.calm(I, V)
    I, V = I[calm], V[calm]
    two = [(s, I[m], V[m]) for s, m in ((1, (V > vmin) & (I > 0)), (-1, (V < -vmin) & (I < 0))) if m.sum() >= 4 and np.ptp(I[m]) > 0]
    f = LF.high_bias([(i, v) for _s, i, v in two], Ic)
    if f is None:
        return None
    return dict(f, out=int((~calm).sum()), RN=f["R"], dRN=f["dR"], Iexc=f["Ix"], dIexc=f["dIx"], sides=[(s, *e, *q) for (s, _i, _v), e, q in zip(two, f["each"], f["fits"])])


_DONE = {}                                                               # 一筆的結果：換參數、重畫不用重算（v2.206.0）


def one(I, V, vmin, ic_v):
    """一筆 → (當成有電壓的門檻, I_c⁺, |I_c⁻|, 平均 I_c, excess() 的結果)。"""
    from ..analysis2d._common import _cached, _fingerprint

    def make():
        thr = quiet_thr(I, V, ic_v)
        icp, icn = ic_of(I, V, thr)
        Ic = float(np.nanmean([icp, icn])) if np.isfinite([icp, icn]).any() else float("nan")
        cell = float(np.median(np.diff(np.unique(I[np.isfinite(I)])))) if np.isfinite(I).sum() > 2 else 0.0
        return thr, icp, icn, Ic, excess(I, V, vmin, np.nanmax([icp, icn]) + 1.5 * cell if np.isfinite(Ic) else Ic)
    return _cached((_fingerprint(I, V), vmin, ic_v), make, _DONE, 300)


def _levels(p):
    """→ (Δ（J）, 高偏壓的下限 V)。"""
    delta = float(p["delta"]) * 1e-3 * PH.E if float(p["delta"]) > 0 else PH.bcs_gap(float(p["tc"]))
    return delta, float(p["vmin"]) * 1e-3 if float(p["vmin"]) > 0 else 4 * delta / PH.E


def _warm(items, p, progress=None):
    """背景先算好每一筆（選很多個溫度時畫圖不用等）。"""
    vmin = _levels(p)[1]
    for k, it in enumerate(items):
        if progress:
            progress(k, len(items), f"擬合 run {it.run_id}")
        I, V = (np.asarray(q, float) for q in it.iv())
        if np.isfinite(V).any() and np.nanmax(np.abs(V)) > vmin:
            one(I, V, vmin, float(p["ic_v"]) * 1e-6)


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


@analysis("1D", NAME, group="超導 × 溫度", icon="⊿", order=109, fits=True, modes=("current_bias",), needs_sc="I_exc、Ic", compute=_warm, params=[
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
    delta, vmin = _levels(p)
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
        thr, icp, icn, Ic, ex = one(I, V, vmin, float(p["ic_v"]) * 1e-6)
        if ex is None:
            lines.append(f"run {it.run_id}：高偏壓的點不夠")
            continue
        RN, Iexc = ex["RN"], ex["Iexc"]
        for s, R_, I0, i_, _v, _fit in ex["sides"]:
            ii = np.linspace(I0, i_.max(), 30)
            ax.plot(s * ii / sx, s * R_ * (ii - I0) / sy, "--", color=it.color, lw=0.9, gid="nohover")
            ax.plot([s * I0 / sx], [0], "x", color=it.color, ms=6, gid="nohover")
        ratio = PH.E * Iexc * RN / delta
        most = PH.excess_ratio(0, sns)                      # 完全透明（Z = 0）時的上限：超過就不是這個模型能解釋的（v2.175.0）
        over = ratio > 1.05 * most
        zero = ex["bend"] and abs(Iexc) < 2 * ex["dIexc"] or ex["unsure"] and ex["span"][0] < 2 * ex["dIexc"]      # 和 0 分不開（v2.206.0）：不給透明度
        Z, D = (float("nan"), float("nan")) if over or zero else PH.z_from_excess(ratio, sns)      # v2.204.0：超過上限不給 Z、D（以前還是寫 D = 1.00）
        sI, uI = si_scale([abs(v) for v in (Iexc, Ic) if np.isfinite(v)], "A")              # v2.204.0：以前一律 nA，0.6 mA 寫成 6.07×10⁵ nA
        icrn = Ic * RN
        ab = np.pi * delta / (2 * PH.E)
        rep = FR.make("過剩電流（高偏壓直線）" if not ex["bend"] else "過剩電流（高偏壓，加上 RSJ 的彎）", [
            FR.par("R_N", RN, ex["dRN"], "Ω"), FR.par("I_exc", Iexc / sI, ex["dIexc"] / sI, uI)],
            y=np.concatenate([q[4] for q in ex["sides"]]), pred=np.concatenate([q[5] for q in ex["sides"]]),
            k=2 * len(ex["sides"]) + bool(ex["bend"]), rmse_unit="μV", rmse_scale=1e-6, run=it.run_id, label=it.label)
        fits.append(rep)
        lines.append(FR.line(rep))
        lines.append((f"　　eI_excR_N/Δ = {ratio:.3g} → " + (f"超過理論上限 {most:.3g}，算不出透明度　" if over else f"Z = {Z:.3g}、透明度 D = {D:.2f}　") if not zero else "　　過剩電流和 0 分不開，算不出透明度　") +
                     f"I_c = {Ic / sI:.4g} {uI}　I_cR_N = {icrn * 1e6:.4g} μV（{icrn / ab:.2f} × πΔ/2e）")
        far = ex["top"] / Ic if np.isfinite(Ic) and Ic > 0 else np.nan
        lo_, hi_ = (v / sI for v in ex["span"])
        if ex["bend"]:                                       # 直線不合：過阻尼接面本來就是彎的
            lines.append(f"　　高偏壓那一段不是直線，是過阻尼接面本來的彎（V = R_N·√(I² − {ex['kappa']:.2g}·I_c²)）：照它擬合。只用直線的話 R_N、I_exc 都會太大")
        elif ex["unsure"]:
            lines.append(f"　　⚠ 只掃到 I_c 的 {far:.2g} 倍，分不出是過剩電流還是過阻尼接面本來的彎：I_exc 在 {lo_:.3g} ~ {hi_:.3g} {uI} 都說得過去。掃到 I_c 的 5 倍以上，或同一點多平均幾次")
        if ex["out"]:
            lines.append("　　" + LF.said(ex["out"]))
        if thr > float(p["ic_v"]) * 1e-6:
            lines.append(f"　　雜訊比 I_c 的門檻 {float(p['ic_v']):g} μV 大：這一筆改用 {thr * 1e6:.3g} μV（雜訊的 5 倍）找 I_c")
        size = JN.size_words(area, Ic, RN)
        if size:
            lines.append("　　" + "　".join(size) + f"（面積 {area:g} μm²）")
        rows.append([it.run_id, it.T, RN, Iexc, ratio, None if over or zero else Z, None if over or zero else D, Ic, icrn] + ([JN.density(Ic, area), RN * area] if size else []))
        if it.T is not None:
            ts.append((it.T, Iexc, Ic, it.color))
        if not cards:
            small = f"看不出來（± {ex['dIexc'] / sI:.2g} {uI}）" if zero and not ex["unsure"] else ""      # 過阻尼、沒有過剩電流：不要寫一個和 0 分不開的數字
            cards = [("I_exc", small or PH.fmt_pm(Iexc / sI, ex["dIexc"] / sI, uI)), ("R_N", PH.fmt_pm(RN, ex["dRN"], "Ω")), ("I_cR_N", f"{icrn * 1e6:.4g} μV")] + (
                [] if zero else [("eI_excR_N/Δ", f"{ratio:.3g}")]) + ([] if over or zero else [("Z", f"{Z:.3g}"), ("透明度 D", f"{D:.2f}")]) + [tuple(t.split(" = ", 1)) for t in size]
            if ex["unsure"]:
                doubt = {k: f"只掃到 I_c 的 {far:.2g} 倍，分不出是過剩電流還是過阻尼接面本來的彎（I_exc 在 {lo_:.3g} ~ {hi_:.3g} {uI} 都說得過去）" for k in ("I_exc", *(["R_N", "I_cR_N"] if ex["dRN"] > 0.03 * RN else []))}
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
