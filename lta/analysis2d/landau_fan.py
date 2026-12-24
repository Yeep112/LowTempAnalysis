"""Landau fan（v2.81.0，改進清單第 8 項）：R_xx 色圖（閘極 × 磁場），照「⚡ 閘極換算」的載子濃度畫
填充因子 ν 的線 B = n·h/(ν·e)；量子霍爾的谷應該落在線上，可以檢查閘極換算（介電層厚度、V₀）對不對。"""
from __future__ import annotations

import numpy as np

from ..core import gatecal as GC
from ..core import physics as PH
from ..core.registry import P, Result, analysis
from ..analysis1d._common import empty_page
from ._common import CMAPS, RANGES, add_map, color_limits

NAME = "Landau fan（R_xx：閘極 × 磁場，標 ν）"
NU_SETS = ["石墨烯（±2, ±6, ±10, ±14, ±18）", "整數（1–8）", "不標"]


def _nus(choice):
    if choice == NU_SETS[0]:
        return [2, 6, 10, 14, 18]
    if choice == NU_SETS[1]:
        return list(range(1, 9))
    return []


def _fan_map(G, B, Z):
    """→ (閘極, 磁場, log|R| 減掉沿閘極的平滑背景)；每個磁場的中位數歸零，Dirac 峰不會被當成振盪。要規則的格子；不行 → None。"""
    v, b = np.nanmedian(G, axis=1), np.nanmedian(B, axis=0)
    ov, ob = np.argsort(v), np.argsort(np.abs(b))
    v, b, Z = v[ov], b[ob], np.asarray(Z, float)[ov][:, ob]
    keep = np.isfinite(v)
    use = np.isfinite(b) & (np.abs(b) >= 0.25 * np.nanmax(np.abs(b)))        # 磁場太小看不到振盪
    v, b, Z = v[keep], b[use], Z[keep][:, use]
    if v.size < 15 or b.size < 8 or np.min(np.diff(v)) <= 0 or np.isfinite(Z).mean() < 0.9:
        return None
    vg = np.linspace(v[0], v[-1], v.size)
    L = np.log(np.abs(Z) + 1e-30)
    L = np.array([np.interp(vg, v[np.isfinite(c)], c[np.isfinite(c)]) if np.isfinite(c).sum() > 3 else np.zeros(vg.size) for c in L.T]).T
    w = max(3, vg.size // 12) | 1
    pad = np.pad(L, ((w // 2, w // 2), (0, 0)), mode="edge")
    c = np.cumsum(np.vstack([np.zeros((1, b.size)), pad]), axis=0)
    D = L - (c[w:] - c[:-w]) / w
    lo, hi = np.percentile(D, [2, 98])
    return vg, b, np.clip(D, lo, hi)


def _fan_score(vg, b, D, nus, c, v0):
    """ν 線（V = V₀ + ν·e·B/(h·C/e…)）上的 R 平均比旁邊低多少（愈大愈好）。c = C/e（m⁻²/V）。"""
    dv = vg[1] - vg[0]
    x = (v0 + nus[:, None] * PH.E * b[None] / (PH.H * c) - vg[0]) / dv
    ok = (x >= 0) & (x < vg.size - 1)
    if ok.sum() < 0.15 * x.size:
        return 0.0
    i = np.floor(np.where(ok, x, 0)).astype(int)
    f = np.where(ok, x - i, 0.0)
    j = np.broadcast_to(np.arange(b.size), x.shape)
    val = np.where(ok, D[i, j] * (1 - f) + D[np.minimum(i + 1, vg.size - 1), j] * f, 0.0)
    return float(-val.sum() / ok.sum() * np.sqrt(ok.mean()))


def fan_fit(G, B, Z, nus, c0, v00=0.0):
    """從谷的位置找 C/e 和 V₀（v2.136.0）：在設定值的 0.5–1.5 倍、V₀ ± 掃描範圍的 1/4 裡找，讓 ν 的線都落在谷上。
    G、B、Z：（閘極 × 磁場）。回傳 dict(c, dc, V0, dV0, sure, why) 或 None（格子不規則、點太少）。
    sure = 答案只有一個：沒有振盪、ν 的種類選錯時，別的 C 也差不多好（第二好 / 最好 ≥ 0.7）或跑到範圍邊上 → False。"""
    from scipy.optimize import minimize
    m = _fan_map(G, B, Z)
    if m is None or not nus:
        return None
    vg, b, D = m
    nn = np.array([s * n for n in nus for s in (1, -1)], float)
    dv, span = vg[1] - vg[0], vg[-1] - vg[0]
    cs = c0 * np.exp(np.linspace(np.log(0.5), np.log(1.5), 141))
    vs = v00 + np.linspace(-span / 4, span / 4, 81)
    S = np.array([[_fan_score(vg, b, D, nn, c, v) for v in vs] for c in cs])
    a, q = np.unravel_index(int(S.argmax()), S.shape)
    if not S[a, q] > 0:
        return None
    second = float(S[np.abs(np.log(cs / cs[a])) > 0.15].max()) / float(S[a, q])

    def refine(D_, b_, t0):
        r = minimize(lambda t: -_fan_score(vg, b_, D_, nn, c0 * np.exp(t[0]), v00 + t[1] * dv), t0, method="Nelder-Mead",
                     options=dict(initial_simplex=[t0, [t0[0] + 0.01, t0[1]], [t0[0], t0[1] + 0.5]], maxiter=300, xatol=1e-5, fatol=1e-7))
        return np.asarray(r.x, float)
    best = refine(D, b, [float(np.log(cs[a] / c0)), float((vs[q] - v00) / dv)])
    K = min(6, b.size // 4)                                # 誤差：每次拿掉連續的一段磁場重算（jackknife）
    part = np.array([refine(np.delete(D, sl, axis=1), np.delete(b, sl), list(best)) for sl in np.array_split(np.arange(b.size), K)]) if K >= 3 else None
    err = np.sqrt((K - 1) / K * ((part - part.mean(axis=0)) ** 2).sum(axis=0)) if part is not None else np.array([np.nan, np.nan])
    c = float(c0 * np.exp(best[0]))
    why = ""
    if not 0.52 < c / c0 < 1.47:
        why = "找到的值在搜尋範圍（設定值的 0.5–1.5 倍）的邊上"
    elif second > 0.7:
        why = "好幾個不同的 C 差不多一樣好（看不清楚振盪，或 ν 的種類不對）"
    return dict(c=c, dc=float(c * err[0]), V0=float(v00 + best[1] * dv), dV0=float(err[1] * dv), sure=not why, why=why, second=second)


def _requires(info):
    u = dict(getattr(info, "units", {}) or {})
    sp = list(getattr(info, "setpoints", []) or [])
    return len(sp) >= 2 and any(u.get(n) == "T" for n in sp[:2]) and any(u.get(n) == "V" for n in sp[:2])


@analysis("2D", NAME, group="閘極", icon="⋔", order=230, multi=False, requires=_requires, params=[
    P("nu", "標填充因子 ν 的線", NU_SETS[0], NU_SETS, tip="B = n·h/(ν·e)：n 用「▾ 工具 → ⚡ 閘極換算」的設定（介電層、V₀）"),
    P("fit", "從谷的位置找 C 和 V₀", False, active=lambda p: p.get("nu") != NU_SETS[2], needs="標 ν 的線（石墨烯或整數）",
      tip="不用自己對線：找一組電容 C 和中性點 V₀，讓 ν 的線都落在 R_xx 的谷上，再換算成介電層厚度。"
          "ν 的種類要選對（石墨烯 ±2、±6、±10…）"),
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
        empty_page(fig, "這筆不是 閘極 × 磁場 的色圖", "要選一個軸是閘極（V）、另一個軸是磁場（T）的 2D 資料")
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
    fit, fit_lines, cards2, actions = None, [], [], []
    qc = bool(GC.opts().get("qc"))
    if p.get("fit") and _nus(p["nu"]):
        c_set = GC.capacitance(cal) / PH.E
        fit = fan_fit(G, B, Z, _nus(p["nu"]), c_set, float(cal.get("V0") or 0.0))
        if fit is None:
            fit_lines.append("⚠ 從谷的位置找 C：閘極或磁場的點太少、格子不規則，沒辦法找")
        elif not fit["sure"]:
            fit_lines.append(f"⚠ 從谷的位置找不到唯一的答案：{fit['why']}。換一組 ν、或看 R 取 log 之後看不看得到斜的谷")
        else:
            d_new = float(cal["d_nm"]) * c_set / fit["c"]
            fit_lines.append(f"從谷的位置：C/e = {PH.fmt_pm(fit['c'] * 1e-4, fit['dc'] * 1e-4, 'cm⁻²/V')}（設定的 {fit['c'] / c_set:.3f} 倍），"
                             f"V₀ = {PH.fmt_pm(fit['V0'], fit['dV0'], 'V')}")
            fit_lines.append(f"　→ ε_r = {cal['eps_r']:g} 時，介電層厚度 d = {d_new:.4g} nm（設定是 {cal['d_nm']:g} nm）"
                             + ("；「⚡ 閘極換算」開著量子電容，這裡找的是有效的 C（含量子電容）" if qc else ""))
            cards2 = [("C/e（谷）", PH.fmt_pm(fit["c"] * 1e-4, fit["dc"] * 1e-4, "cm⁻²/V")), ("V₀（谷）", PH.fmt_pm(fit["V0"], fit["dV0"], "V"))]
            for nu in _nus(p["nu"]):
                for sgn in (1, -1):
                    bb = np.array([b0 if abs(b0) > 1e-9 else 0.0, b1])
                    vv = fit["V0"] + sgn * nu * PH.E * bb / (PH.H * fit["c"])
                    ax.plot(vv, bb, color="#facc15", lw=1.1, alpha=0.95, gid="nohover")
            if not qc:
                actions.append(("填進閘極換算", lambda app, g=gname, d=d_new, v0_=fit["V0"]: app.update_gatecal(g, d_nm=round(d, 2), V0=round(v0_, 3))))
    elif _nus(p["nu"]):
        actions.append(("從谷的位置找 C 和 V₀", lambda app: app.set_params({"fit": True}, "Landau fan：從谷的位置找 C 和 V₀（Ctrl+Z 復原）")))
    ax.set_xlim(np.nanmin(G), np.nanmax(G))
    ax.set_ylim(b0, b1)
    ax.set_xlabel(f"{gname} (V)")
    ax.set_ylabel("B (T)")
    src = "預設值（還沒在 ⚡ 閘極換算設定）" if cal.get("default") else "⚡ 閘極換算的設定"
    txt = (f"run {it.run_id}：ν 的線用 {src}：{cal.get('material', '')} ε_r = {cal.get('eps_r')}、"
           f"d = {cal.get('d_nm')} nm、V₀ = {cal.get('V0', 0)} V；C = {GC.capacitance(cal) * 1e-4 / PH.E:.4g} cm⁻²/V")
    if fit_lines:
        txt = "\n".join(fit_lines) + "\n" + txt + ("\n黃色實線 = 從谷找到的；白色虛線 = 閘極換算的設定" if fit and fit["sure"] else "")
    return Result(text=txt + ("" if drawn else "\n（磁場範圍裡沒有 ν 的線：閘極換算可能還沒設定）"), actions=actions,
                  cards=cards2 + [("C/e（設定）" if cards2 else "C/e", f"{GC.capacitance(cal) * 1e-4 / PH.E:.4g} cm⁻²/V"), ("ν 線", f"{drawn} 條")],
                  hint="白色虛線 = 填充因子 ν；谷沒落在線上 → 改「▾ 工具 → ⚡ 閘極換算」")
