"""電阻：在指定範圍內直線擬合。I→V 擬合 V = R·I + V0；V→I 擬合 I = G·V + I0，R = 1/G。"""
import numpy as np

from ..core import fitreport as FR
from ..core import linefit as LF
from ..core.stylekey import ASIDE
from ..core.measurement import si_scale
from ..core.physics import fmt_pm
from ..core.registry import P, Result, analysis
from ._common import curves_of, axis_scale, fit_range, shade_range, SPAN_HINT

RT_FITS = ["不擬合", "直線 R = R₀ + α·T"]


@analysis("1D", "電阻 R（直線擬合）vs T", group="超導 × 溫度", icon="Ω", order=108, fits=True, trim=True,
          modes=("current_bias", "voltage_bias"), params=[
    P("lo", "擬合範圍下限（X 軸顯示單位，空白=全部）", ""),
    P("hi", "擬合範圍上限（X 軸顯示單位，空白=全部）", ""),
    P("rt_fit", "R vs T 擬合", RT_FITS[0], RT_FITS, tip="直線：R = R₀ + α·T，列出 α（dR/dT）與 TCR = α/R₀，附 ± 誤差與 95% 信賴區間"),
    P("exclude_runs", "R vs T 排除的 run（在右邊圖上點一下點就會加進來）", "",
      tip="例如 105, 112：不參加 R vs T 擬合（畫成空心）；再點一次放回，Ctrl+Z 也可以"),
], help="範圍用 X 軸顯示的單位（例如 μA 或 mV）；左邊的圖 Shift + 拖曳可以直接選範圍。右邊 R vs T 點一下點可以排除。")
def resistance(fig, items, p):
    curves = curves_of(items)
    sx, xl = axis_scale([c.x for c in curves])
    sy, yl = axis_scale([c.y for c in curves])
    lo, hi = fit_range(p, sx)
    gs = fig.add_gridspec(1, 2, width_ratios=[1.3, 1])
    ax_c = fig.add_subplot(gs[0])
    ax_r = fig.add_subplot(gs[1])
    pts, lines, rows, fits, bent, hops = [], [], [], [], False, False
    for it, c in zip(items, curves):
        x, y = c.x.values, c.y.values
        m = np.isfinite(x) & np.isfinite(y) & (x >= lo) & (x <= hi)
        if m.sum() < 2:
            lines.append(f"run {it.run_id}: 範圍內點數不足")
            continue
        hop, all_ = np.zeros(len(x), bool), np.flatnonzero(np.isfinite(x) & np.isfinite(y))      # 單獨跳開的點不拿來擬合（v2.206.0）：空心灰點
        hop[all_[~LF.calm(x[all_], y[all_])]] = True
        hop &= m
        m &= ~hop
        coef, cov = _polyfit_cov(x[m], y[m])
        slope, icpt = coef
        R = 1.0 / slope if c.mode == "voltage_bias" else slope
        dR = (np.sqrt(cov[0, 0]) / slope ** 2 if c.mode == "voltage_bias" else np.sqrt(cov[0, 0])) \
            if cov is not None else np.nan
        out = ~m & ~hop & np.isfinite(x) & np.isfinite(y)
        if hop.any():
            ax_c.plot(x[hop] / sx, y[hop] / sy, "o", ms=4, mfc="none", mec="0.6", mew=0.8, gid="nohover")
            hops = True
        if out.any():                                   # 範圍外的點淡淡地畫（拖曳選範圍時看得到全部）
            ax_c.plot(x[out] / sx, y[out] / sy, ".", ms=2, color=it.color, alpha=0.25, gid="nohover")
        ax_c.plot(x[m] / sx, y[m] / sy, ".", ms=3, color=it.color, label=it.label)
        xx = np.array([x[m].min(), x[m].max()])
        ax_c.plot(xx / sx, (slope * xx + icpt) / sy, "-", color=it.color, lw=1, gid="nohover")
        if not getattr(ax_c, "_lta_resid", False) and len(items) <= 3:    # v2.81.0：擬合的殘差（第一筆）
            from ..core.physics import residual_inset
            residual_inset(ax_c, x[m], y[m] - (slope * x[m] + icpt), sx, sy, color=it.color,
                           data=(np.concatenate([np.asarray(q.x.values, float) for q in curves]) / sx,
                                 np.concatenate([np.asarray(q.y.values, float) for q in curves]) / sy))
            ax_c._lta_resid = True
        pts.append((it.T if it.T is not None else it.run_id, R, it.color, dR))
        rows.append([it.run_id, it.T, R, dR])
        rep = FR.make("直線擬合", [FR.par("R", R, dR, "Ω")], y=y[m], pred=slope * x[m] + icpt, k=2,
                      rmse_unit=yl[yl.rfind("(") + 1:-1] if yl.endswith(")") else "", rmse_scale=sy,
                      run=it.run_id, label=it.label)
        fits.append(rep)
        bent = bent or (rep["r2"] < 0.98 and np.isfinite(dR) and abs(R) > 3 * dR)
        lines.append(FR.line(rep, low_r2=np.isfinite(dR) and abs(R) > 3 * dR))    # R ≈ 0（超導態）時 R² 低是正常的
        if hop.any():
            lines.append("　　" + LF.said(int(hop.sum())) + "（圖上空心灰點）")
    excl = {t.strip() for t in str(p.get("exclude_runs", "")).split(",") if t.strip()}
    rid_of = {}
    for it in items:
        rid_of[(it.T if it.T is not None else it.run_id)] = it.run_id
    pick_pts, rt_rep = [], None
    sr, ur = si_scale([v for q in pts for v in (q[1], q[3])] or [1.0], "Ω")       # v2.165.0：幾十萬 Ω 寫成 kΩ、MΩ
    if pts:
        pts.sort(key=lambda t: t[0])
        keep = [q for q in pts if str(rid_of.get(q[0])) not in excl]
        ax_r.plot([q[0] for q in keep], [q[1] / sr for q in keep], "-", color="0.7", gid="nohover")
        for a, b, col, db in pts:
            out_ = str(rid_of.get(a)) in excl
            ax_r.errorbar(a, b / sr, yerr=db / sr if np.isfinite(db) else None, fmt="o", color=col, ms=6, capsize=2,
                          mfc="white" if out_ else col, mew=1.4 if out_ else 1.0)
            pick_pts.append((a, b / sr, rid_of.get(a), ax_r))
        if excl:
            lines.append("R vs T 排除：run " + ", ".join(sorted(excl, key=lambda t: (len(t), t))) + "（空心）")
        if p.get("rt_fit") == RT_FITS[1] and len(keep) >= 3:
            rt_lines, rt_rep = _rt_line(ax_r, np.array([q[0] for q in keep], float), np.array([q[1] for q in keep], float), sr)
            lines += [""] + rt_lines
            fits.append(rt_rep)
    actions = []
    if not str(p.get("lo", "")).strip() and not str(p.get("hi", "")).strip() and bent:
        top = max(float(np.nanmax(np.abs(c.x.values))) for c in curves)          # v2.137.0：整段不是直線（有超導轉變）→ 給按鈕只看中間
        lim = float(f"{0.1 * top / sx:.2g}")
        actions.append((f"只用中間 ±{lim:g}（小電流的電阻）", lambda app, v=lim: app.set_params(
            {"lo": f"{-v:g}", "hi": f"{v:g}"}, f"電阻：只用中間 ±{v:g} 擬合（Ctrl+Z 復原）")))
        lines.append("（整段不是一條直線：這個 R 是超導和正常態混在一起的平均。要小電流的電阻 → 圖上方「只用中間」）")
    if hops:                                                  # 這一張沒有圖例：寫在角落（v2.216.0）
        ax_c.annotate(ASIDE, (1, 0), xycoords="axes fraction", xytext=(-4, 4), textcoords="offset points", ha="right", va="bottom", fontsize=7, color="0.4", gid="nohover")
    shade_range(ax_c, lo, hi, sx)
    ax_c.set_xlabel(xl)
    ax_c.set_ylabel(yl)
    ax_r.set_xlabel("T (K)" if all(it.T is not None for it in items) else "run")
    ax_r.set_ylabel(f"R ({ur})")
    cards, doubt = [], {}
    if bent:                                          # v2.205.0：文字有寫、卡片以前沒標——像二極體的 I–V 寫 R = (2.39 ± 0.03)×10⁴ Ω
        doubt["R"] = "整段不是一條直線：這個 R 只是平均，± 也不能信（只看中間小電流的那一段會比較準）"
    if len(rows) == 1:
        cards.append(("R", fmt_pm(rows[0][2], rows[0][3], "Ω")))
    elif rows:
        rs = [r[2] for r in rows if np.isfinite(r[2])]
        if rs:
            cards.append(("R", f"{min(rs):.4g} ~ {max(rs):.4g} Ω"))
    if rt_rep is not None:
        cards.append(("TCR", FR.par_text(rt_rep["params"][2]).split("= ", 1)[1]))
    return Result(text="\n".join(lines), cards=cards, doubt=doubt, fits=fits, actions=actions, export={"resistance": (["run_id", "T_K", "R_ohm", "dR_ohm"], rows)},
                  hint=SPAN_HINT + " · 右邊 R vs T：點一下點排除 / 放回",
                  span=dict(ax=ax_c, lo="lo", hi="hi", label="擬合範圍"),
                  pick=dict(ax=ax_r, key="exclude_runs", points=pick_pts, label=" run"))


def _rt_line(ax, T, R, sr=1.0):
    """R = R₀ + α·T，± 1σ 與 95% 信賴區間（t 分布）、χ²。回傳 (文字, rep)。sr：圖上的 R 除以多少（kΩ → 1000）。"""
    (alpha, r0), cov = np.polyfit(T, R, 1, cov=True) if len(T) > 3 else (np.polyfit(T, R, 1), None)
    tt = np.linspace(T.min(), T.max(), 50)
    ax.plot(tt, (r0 + alpha * tt) / sr, "--", color="C3", lw=1.2, gid="nohover", label="R = R₀ + α·T")
    ax.legend(fontsize=7, loc="best")
    resid = R - (r0 + alpha * T)
    dof = max(len(T) - 2, 1)
    ssr = float(np.sum(resid ** 2))
    da = d0 = dtcr = np.nan
    tcr = alpha / r0 if r0 else np.nan
    if cov is not None:
        da, d0 = float(np.sqrt(cov[0, 0])), float(np.sqrt(cov[1, 1]))
        if r0 and alpha:                              # α、R₀ 相關：用共變異矩陣傳遞
            dtcr = abs(tcr) * float(np.sqrt(max((da / alpha) ** 2 + (d0 / r0) ** 2 - 2 * cov[0, 1] / (alpha * r0), 0.0)))
    rep = FR.make("R vs T 直線擬合", [FR.par("R₀", r0, d0, "Ω"), FR.par("α（dR/dT）", alpha, da, "Ω/K"),
                                   FR.par("TCR（α/R₀）", tcr, dtcr, "1/K")], y=R, pred=r0 + alpha * T, k=2, rmse_unit="Ω")
    out = FR.lines(rep, low_r2=np.isfinite(da) and abs(alpha) > 3 * da)
    if cov is not None:
        try:
            from scipy.stats import t as _t
            tq = float(_t.ppf(0.975, dof))
        except Exception:
            tq = 1.96
        out.append(f"　α 的 95% 信賴區間：{alpha - tq * da:.4g} ~ {alpha + tq * da:.4g} Ω/K")
    out.append(f"　χ² = {ssr:.3g} Ω²，χ²/ν = {ssr / dof:.3g} Ω²（ν = {dof}）")
    return out, rep


def _polyfit_cov(x, y):
    """直線擬合 + 參數的共變異矩陣（點太少時 cov = None）。"""
    if len(x) > 3:
        try:
            return np.polyfit(x, y, 1, cov=True)
        except (ValueError, np.linalg.LinAlgError):
            pass
    return np.polyfit(x, y, 1), None
