"""TLM（傳輸線法）：好幾對不同間距的接點，各自擬合電阻 R，再畫 R 對間距 L：

    R(L) = 2·R_c + R_sheet · L / W

截距 → 2R_c（接觸電阻），斜率 × W → R_sheet（片電阻，Ω/□），x 截距 = −2·L_T（傳輸長度）。
間距來自 .db 旁邊的接線表（接線表.csv）、參數裡打的接線表，或逐筆設定表的「間距」。
"""
import os

import numpy as np

from ..core import contacts as CT
from ..core import fitreport as FR
from ..core import linefit as LF
from ..core.measurement import si_scale
from ..core.registry import P, Result, analysis, item_value
from ._common import curves_of, axis_scale, empty_page, fit_range, shade_range, SPAN_HINT


def _ohm(x, unit="Ω"):
    s, u = si_scale([x], unit)
    return f"{x / s:.4g} {u}"


def _table_for(items, p):
    """合併 CSV 接線表與參數裡打的接線表（參數優先）。回傳 (表, 說明)。"""
    table, src = {}, []
    if p.get("use_file", True):
        paths = {CT.find_table(getattr(it.info, "db_path", "")) for it in items} - {None}
        for path in sorted(paths):
            table.update(CT.read_table(path))
            src.append(os.path.basename(path))
    inline = CT.parse_inline(p.get("table", ""))
    if inline:
        table.update(inline)
        src.append("參數裡的接線表")
    return table, "、".join(src)


def _length_of(it, p, table):
    """(間距 μm, 寬度 μm 或 None, 來源)。逐筆設定 > 接線表。"""
    L = item_value(p, "L_um", it, None)
    if L not in (None, "") and float(L) > 0:
        return float(L), None, "逐筆設定"
    hit = CT.lookup(table, CT.pads_of(it.info.exp_name))
    if hit:
        return hit[0], hit[1], "接線表"
    return None, None, ""


def _item_defaults(items, p):
    try:
        table, _ = _table_for(items, p)
    except Exception:
        table = {}
    out = {}
    for it in items:
        hit = CT.lookup(table, CT.pads_of(it.info.exp_name))
        out[it.run_id] = {"L_um": hit[0] if hit else 0.0}
    return out


def fit_R(x, y, mode, lo=-np.inf, hi=np.inf):
    m = np.isfinite(x) & np.isfinite(y) & (x >= lo) & (x <= hi)
    if m.sum() < 2:
        return np.nan, m, (np.nan, np.nan)
    k = np.flatnonzero(np.isfinite(x) & np.isfinite(y))
    ok = m.copy()
    ok[k[~LF.calm(x[k], y[k])]] = False             # 單獨跳開的點不算（v2.206.0）
    slope, icpt = np.polyfit(x[ok], y[ok], 1)
    return (1.0 / slope if mode == "voltage_bias" else slope), m, (slope, icpt)


def tlm_fit(L_um, R, W_um):
    """R·W = 2R_c·W + R_sheet·L。回傳 dict（R_c 以 W 平均值換算），含 ± 誤差（最小平方法的共變異矩陣）。"""
    L, R, W = (np.asarray(a, float) for a in (L_um, R, W_um))
    y = R * W                                      # Ω·μm
    A = np.column_stack([np.ones_like(L), L])
    coef, res, *_ = np.linalg.lstsq(A, y, rcond=None)
    a, rsh = float(coef[0]), float(coef[1])
    pred = A @ coef
    resid = y - pred
    ss = float(np.sum((y - y.mean()) ** 2))
    r2 = 1 - float(np.sum(resid ** 2)) / ss if ss > 0 else np.nan
    n = len(L)
    cov = None
    if n > 2:
        s2 = float(np.sum(resid ** 2)) / (n - 2)
        try:
            cov = s2 * np.linalg.inv(A.T @ A)
        except np.linalg.LinAlgError:
            cov = None
    w = float(np.mean(W))
    rc = a / 2 / w
    lt = a / 2 / rsh if rsh else np.nan            # μm
    rho_c = rc * w * lt * 1e-8 if np.isfinite(lt) else np.nan   # Ω·cm²（μm² → cm²）
    d_a = d_rsh = d_lt = np.nan
    if cov is not None:
        d_a, d_rsh = float(np.sqrt(cov[0, 0])), float(np.sqrt(cov[1, 1]))
        if np.isfinite(lt) and a and rsh:
            rel = (d_a / a) ** 2 + (d_rsh / rsh) ** 2 - 2 * cov[0, 1] / (a * rsh)
            d_lt = abs(lt) * float(np.sqrt(max(rel, 0.0)))
    return dict(rcw=a / 2, rc=rc, rsh=rsh, lt=lt, rho_c=rho_c, r2=r2, W=w, n=n,
                d_rcw=d_a / 2, d_rc=d_a / 2 / w, d_rsh=d_rsh, d_lt=d_lt, resid=resid)


R_SOURCES = ["IV 直線擬合（每筆一個 R）", "轉移曲線（每個 Vg 的 R = Vds / I）"]
FIT_ON = ["每一筆", "每個間距取中位數（多顆元件）"]
LT_NOTE = ("L_T 是從擬合直線的 x 截距推得，對截距的誤差非常敏感；新興元件（例如 2D 材料）的 L_T "
           "不建議只用簡單的 TLM 資料報告（參考 Cheng et al.,《How to Report and Benchmark Emerging FETs》）")


def _groups(pts):
    """依間距分組：{L: [R, …]}（同一個間距有好幾顆元件時用）。"""
    g = {}
    for L, R, W, it in pts:
        g.setdefault(round(L, 9), []).append((R, W, it))
    return g


@analysis("1D", "TLM 接觸電阻（R 對間距 L）", group="元件（2 點）", icon="≣", order=210, fits=True, trim=True,
          modes=("current_bias", "voltage_bias"), item_defaults=_item_defaults, params=[
    P("W_um", "通道寬度 W (μm)", 2.0, tip="接線表沒寫寬度時用這個；寬度不同的接點會用 R·W 一起擬合"),
    P("table", "接線表（pad-pad: 間距 μm，逗號分開；空白 = 用 .db 旁邊的接線表.csv）", "",
      tip="例如 37-38: 2, 38-13: 4, 13-11: 6；也可以寫寬度：37-38: 2 / 3（間距 2 μm、寬 3 μm）"),
    P("use_file", "讀 .db 旁邊的接線表.csv（pad_a, pad_b, length_um, width_um）", True),
    P("r_source", "R 的來源", R_SOURCES[0], R_SOURCES,
      tip="轉移曲線（掃 Vg 量 I）：每個 Vg 都做一次 TLM，畫 R_c(Vg)、R_sheet(Vg)；Vds 從實驗名稱讀（例如 V_1.2V）或填下面"),
    P("vds", "Vds (V)（轉移曲線用；空白 = 從實驗名稱讀）", "", tip="R = Vds / I；實驗名稱寫 V_1.2V、Vds=0.5V 會自動讀",
      active=lambda p: p.get("r_source") == R_SOURCES[1],
      needs="R 的來源選「轉移曲線」"),
    P("vg_at", "TLM 圖用哪個 Vg（V；空白 = 最大 |Vg|）", "", tip="右邊的 R 對 L 圖用這個 Vg（左圖的虛線）",
      active=lambda p: p.get("r_source") == R_SOURCES[1],
      needs="R 的來源選「轉移曲線」"),
    P("fit_on", "擬合用", FIT_ON[0], FIT_ON,
      tip="同一個間距量了好幾顆元件時，可以每個間距取中位數再擬合（誤差棒 = 最小 ~ 最大）"),
    P("lo", "R 擬合範圍下限（X 軸顯示單位，空白 = 全部）", "", active=lambda p: p.get("r_source") != R_SOURCES[1],
      needs="R 的來源選「IV 直線擬合」"),
    P("hi", "R 擬合範圍上限（X 軸顯示單位，空白 = 全部）", "", active=lambda p: p.get("r_source") != R_SOURCES[1],
      needs="R 的來源選「IV 直線擬合」"),
    P("L_um", "間距 L（μm，這一筆；0 = 用接線表）", 0.0, per_item=True,
      tip="接線表找不到這一筆的 pad 時，在逐筆設定表直接填間距"),
], help="每筆擬合 R，再畫 R 對間距 L：截距 = 2R_c、斜率 × W = 片電阻、x 截距 = −2L_T（附 ± 誤差與殘差圖）。"
        "間距用接線表（.db 旁邊的接線表.csv 或參數裡打）對應實驗名稱裡的 pad（例如 VI_I_37, V_38），也可以逐筆填。"
        "轉移曲線（掃 Vg）可以每個 Vg 各做一次 TLM，看接觸電阻怎麼隨閘極變。")
def tlm(fig, items, p):
    if p.get("r_source") == R_SOURCES[1]:
        return _tlm_gate(fig, items, p)
    curves = curves_of(items)
    sx, xl = axis_scale([c.x for c in curves])
    sy, yl = axis_scale([c.y for c in curves])
    lo, hi = fit_range(p, sx)
    table, src = _table_for(items, p)
    W0 = float(p["W_um"])
    if W0 <= 0:
        raise ValueError("通道寬度 W 要大於 0")
    gs = fig.add_gridspec(2, 2, width_ratios=[1, 1.2], height_ratios=[3, 1])
    ax_c = fig.add_subplot(gs[:, 0])
    ax_t = fig.add_subplot(gs[0, 1])
    ax_res = fig.add_subplot(gs[1, 1], sharex=ax_t)
    pts, lines, missing, rows = [], [], [], []
    for it, c in zip(items, curves):
        x, y = c.x.values, c.y.values
        R, m, (slope, icpt) = fit_R(x, y, c.mode, lo, hi)
        out = ~m & np.isfinite(x) & np.isfinite(y)
        if out.any():
            ax_c.plot(x[out] / sx, y[out] / sy, ".", ms=2, color=it.color, alpha=0.25, gid="nohover")
        ax_c.plot(x[m] / sx, y[m] / sy, ".", ms=3, color=it.color, label=it.label)
        if np.isfinite(R):
            xx = np.array([x[m].min(), x[m].max()])
            ax_c.plot(xx / sx, (slope * xx + icpt) / sy, "-", color=it.color, lw=1, gid="nohover")
        L, W, how = _length_of(it, p, table)
        pads = CT.pads_of(it.info.exp_name)
        ptxt = "-".join(pads) if pads else "?"
        if L is None or not np.isfinite(R):
            missing.append(f"run {it.run_id}（pad {ptxt}）" + ("" if np.isfinite(R) else "：範圍內點數不足"))
            continue
        W = W or W0
        pts.append((L, R, W, it))
        rows.append([it.run_id, ptxt, L, W, R])
        lines.append(f"run {it.run_id:>4}  pad {ptxt:<7} L = {L:g} μm  W = {W:g} μm  R = {_ohm(R)}（{how}）")
    shade_range(ax_c, lo, hi, sx)
    ax_c.set_xlabel(xl)
    ax_c.set_ylabel(yl)
    ax_c.set_title("每筆的直線擬合", fontsize=9)
    head = [f"接線表：{src or '（沒有）'}"]
    if missing:
        head.append("找不到間距、沒算進去：" + "、".join(missing))
    span = dict(ax=ax_c, lo="lo", hi="hi", label="R 擬合範圍")
    if len({round(L, 9) for L, *_ in pts}) < 2:
        for ax in (ax_t, ax_res):
            ax.set_axis_off()
        ax_t.text(0.5, 0.5, "至少要 2 個不同間距才能做 TLM\n（接線表或逐筆設定表填間距）",
                  ha="center", va="center", transform=ax_t.transAxes, color="0.4")
        return Result(text="\n".join(head + lines),
                      hint="TLM 需要間距：在 .db 旁放 接線表.csv，或在參數「接線表」打 37-38: 2, 38-13: 4",
                      export={"tlm_runs": (["run_id", "pads", "L_um", "W_um", "R_ohm"], rows)}, span=span)
    f, extra = _draw_tlm(ax_t, ax_res, pts, p)
    res = _fit_lines(f) + extra
    return Result(text="\n".join(head + res + [""] + lines), hint=SPAN_HINT, span=span, cards=_cards(f), doubt=_doubt(f), fits=[_rep(f)],
                  export={"tlm_runs": (["run_id", "pads", "L_um", "W_um", "R_ohm"], rows),
                          "tlm_fit": (["Rc_ohm", "dRc_ohm", "RcW_ohm_um", "Rsheet_ohm_sq", "dRsheet", "LT_um", "dLT_um",
                                       "rho_c_ohm_cm2", "R2"],
                                      [[f["rc"], f["d_rc"], f["rcw"], f["rsh"], f["d_rsh"], f["lt"], f["d_lt"],
                                        f["rho_c"], f["r2"]]])})


def _fit_points(pts, p):
    """擬合用的點：每一筆，或每個間距取中位數。回傳 (L, R, W, 誤差棒下, 誤差棒上)。"""
    if p.get("fit_on") == FIT_ON[1]:
        g = _groups(pts)
        Ls = sorted(g)
        med = [float(np.median([r for r, _, _ in g[L]])) for L in Ls]
        lo = [med[k] - min(r for r, _, _ in g[L]) for k, L in enumerate(Ls)]
        hi = [max(r for r, _, _ in g[L]) - med[k] for k, L in enumerate(Ls)]
        Ws = [float(np.median([w for _, w, _ in g[L]])) for L in Ls]
        return (np.array(Ls, float), np.array(med, float), np.array(Ws, float), np.array(lo), np.array(hi))
    L, R, W = (np.array([q[k] for q in pts], float) for k in range(3))
    return L, R, W, None, None


def _draw_tlm(ax_t, ax_res, pts, p, title="TLM：R 對間距"):
    L, R, W, elo, ehi = _fit_points(pts, p)
    f = tlm_fit(L, R, W)
    same_w = np.allclose(W, W[0])
    div = W[0] if same_w else 1.0
    ylab = "R (Ω)" if same_w else "R·W (Ω·μm)"
    for Lk, Rk, Wk, it in pts:                       # 每一筆（取中位數時畫小一點）
        ax_t.plot(Lk, Rk * (1 if same_w else Wk), "o", color=it.color, ms=4 if elo is not None else 7,
                  mec="k", mew=0.5, alpha=0.6 if elo is not None else 1.0)
    if elo is not None:
        yv = R * (1 if same_w else W)
        ax_t.errorbar(L, yv, yerr=[elo * (1 if same_w else W), ehi * (1 if same_w else W)], fmt="D", color="k",
                      ms=6, capsize=3, label="中位數（誤差棒 = 最小 ~ 最大）", zorder=5)
    xmin = min(-2 * f["lt"], 0) if np.isfinite(f["lt"]) and f["lt"] > 0 else 0
    xx = np.linspace(xmin, L.max() * 1.05, 50)
    ax_t.plot(xx, (2 * f["rcw"] + f["rsh"] * xx) / div, "-", color="C3", lw=1.2, gid="nohover",
              label=f"擬合（R² = {f['r2']:.4f}）")
    ax_t.axvline(0, color="0.6", lw=0.8, gid="nohover")
    ax_t.axhline(0, color="0.6", lw=0.8, gid="nohover")
    ax_t.errorbar(0, 2 * f["rcw"] / div, yerr=2 * f["d_rcw"] / div if np.isfinite(f["d_rcw"]) else None,
                  fmt="s", color="C3", ms=6, capsize=3, label="截距 = 2R_c" + ("" if same_w else "·W"))
    if np.isfinite(f["lt"]) and f["lt"] > 0:
        ax_t.errorbar(-2 * f["lt"], 0, xerr=2 * f["d_lt"] if np.isfinite(f["d_lt"]) else None, fmt="v", color="C3",
                      ms=7, capsize=3, label="−2L_T（誤差大，見文字結果）")
    ax_t.set_ylabel(ylab)
    ax_t.set_title(title, fontsize=9)
    ax_t.legend(fontsize=7, loc="upper left")
    ax_t.tick_params(labelbottom=False)
    resid = (R * W - (2 * f["rcw"] + f["rsh"] * L)) / div
    ax_res.axhline(0, color="0.6", lw=0.8, gid="nohover")
    ax_res.plot(L, resid, "o", color="C3", ms=4)
    ax_res.set_ylabel("殘差 " + ylab[ylab.index("("):], fontsize=8)
    ax_res.set_xlabel("間距 L (μm)")
    extra = []
    if f["n"] <= 3:
        extra.append(f"只有 {f['n']} 個點：誤差估計不可靠，建議至少 4–5 個不同間距")
    return f, extra


def _doubt(f, suffix=""):
    """直線擬合不起來 → R_c、R_sheet 都不能信（v2.163.0）。"""
    if not np.isfinite(f["r2"]) or f["r2"] >= 0.5:
        return {}
    return {c[0]: f"R 對 L 不是一條直線（R² = {f['r2']:.2g}）" for c in _cards(f, suffix)}


def _cards(f, suffix=""):
    out = [("R_c" + (f" {suffix}" if suffix else ""), _ohm(f["rc"])), ("R_sheet", _ohm(f["rsh"], "Ω") + "/□")]
    if np.isfinite(f["lt"]) and f["lt"] > 0:
        out.append(("L_T", f"{f['lt']:.3g} μm"))
    return out


def _rep(f, run=None, name="TLM 直線擬合"):
    """TLM 擬合 → 統一格式。直線只有 2 個自由參數（截距、斜率），R_c、L_T、ρ_c 都是換算出來的。"""
    def two(v, d, unit="Ω", tail=""):
        return _ohm(v, unit) + (f" ± {_ohm(d, unit)}" if np.isfinite(d) else "") + tail
    ps = [FR.par("R_c", f["rc"], f["d_rc"], "Ω", text=two(f["rc"], f["d_rc"])
                 + f"（W = {f['W']:g} μm；R_c·W = {f['rcw'] / 1000:.4g} Ω·mm）"),
          FR.par("R_sheet", f["rsh"], f["d_rsh"], "Ω/□", text=two(f["rsh"], f["d_rsh"], tail="/□")),
          FR.par("L_T", f["lt"], f["d_lt"], "μm")]
    if np.isfinite(f["rho_c"]):
        ps.append(FR.par("ρ_c", f["rho_c"], None, "Ω·cm²"))
    return FR.make(name, ps, k=2, r2=f["r2"], n=f["n"], rmse=float(np.sqrt(np.mean(f["resid"] ** 2))),
                   rmse_unit="Ω·μm", run=run)


def _fit_lines(f):
    res = FR.lines(_rep(f)) + [f"　⚠ {LT_NOTE}"]
    if f["rcw"] < 0:
        res.append("注意：截距是負的（接觸電阻 < 0），通常是間距表寫錯、接點品質差異大或點太少")
    return res


def _tlm_gate(fig, items, p):
    """轉移曲線：每個 Vg 的 R = Vds / I，各做一次 TLM → R_c(Vg)、R_sheet(Vg)。"""
    from .fet import vds_from_name
    curves = curves_of(items)
    table, src = _table_for(items, p)
    W0 = float(p["W_um"])
    if W0 <= 0:
        raise ValueError("通道寬度 W 要大於 0")
    devs, missing = [], []
    for it, c in zip(items, curves):
        vds = float(p["vds"]) if str(p.get("vds", "")).strip() else vds_from_name(it.info.exp_name)
        L, W, how = _length_of(it, p, table)
        if not vds or L is None:
            missing.append(f"run {it.run_id}" + ("（讀不到 Vds）" if not vds else "（沒有間距）"))
            continue
        x, y = c.x.values, c.y.values
        ok = np.isfinite(x) & np.isfinite(y) & (np.abs(y) > 0)
        order = np.argsort(x[ok])
        devs.append((it, L, W or W0, x[ok][order], vds / y[ok][order]))
    if len({round(d[1], 9) for d in devs}) < 2:
        empty_page(fig, "至少要 2 個不同間距、而且讀得到 Vds 才能做 TLM", "間距可以寫在接線表，或在下面的逐筆設定表填「間距」")
        return Result(text="\n".join([f"接線表：{src or '（沒有）'}"] + (["沒算進去：" + "、".join(missing)] if missing else [])))
    lo = max(d[3][0] for d in devs)
    hi = min(d[3][-1] for d in devs)
    if not hi > lo:
        raise ValueError("各筆轉移曲線的 Vg 範圍沒有重疊")
    grid = np.linspace(lo, hi, 60)
    rc, rsh, drc, drsh = [], [], [], []
    for vg in grid:
        pts = [(L, float(np.interp(vg, xs, rs)), W, it) for it, L, W, xs, rs in devs]
        Lf, Rf, Wf, _, _ = _fit_points(pts, p)
        f = tlm_fit(Lf, Rf, Wf)
        rc.append(f["rc"]); rsh.append(f["rsh"]); drc.append(f["d_rc"]); drsh.append(f["d_rsh"])
    rc, rsh, drc, drsh = (np.array(v, float) for v in (rc, rsh, drc, drsh))
    vg_at = float(p["vg_at"]) if str(p.get("vg_at", "")).strip() else (grid[np.argmax(np.abs(grid))])
    vg_at = float(np.clip(vg_at, lo, hi))
    gs = fig.add_gridspec(2, 2, height_ratios=[3, 1])
    ax_rc = fig.add_subplot(gs[0, 0])
    ax_sh = fig.add_subplot(gs[1, 0], sharex=ax_rc)
    ax_t = fig.add_subplot(gs[0, 1])
    ax_res = fig.add_subplot(gs[1, 1], sharex=ax_t)
    sR, uR = si_scale(np.abs(rc[np.isfinite(rc)]) if np.isfinite(rc).any() else [1.0], "Ω")
    ax_rc.plot(grid, rc / sR, "-", color="C3", lw=1.4, label="R_c")
    if np.isfinite(drc).any():
        ax_rc.fill_between(grid, (rc - drc) / sR, (rc + drc) / sR, color="C3", alpha=0.15, lw=0, gid="nohover")
    ax_rc.axvline(vg_at, color="0.5", ls=":", lw=1, gid="nohover")
    ax_rc.set_ylabel(f"R_c ({uR})")
    ax_rc.set_title("接觸電阻、片電阻 vs Vg（陰影 = ± 1σ）", fontsize=9)
    ax_rc.tick_params(labelbottom=False)
    sS, uS = si_scale(np.abs(rsh[np.isfinite(rsh)]) if np.isfinite(rsh).any() else [1.0], "Ω")
    ax_sh.plot(grid, rsh / sS, "-", color="C0", lw=1.2)
    ax_sh.set_ylabel(f"R_sh ({uS}/□)", fontsize=8)
    ax_sh.set_xlabel(f"{curves[0].x.sym} ({curves[0].x.unit})")
    pts = [(L, float(np.interp(vg_at, xs, rs)), W, it) for it, L, W, xs, rs in devs]
    f, extra = _draw_tlm(ax_t, ax_res, pts, p, title=f"TLM @ Vg = {vg_at:.3g} V")
    lines = [f"接線表：{src or '（沒有）'}"] + (["沒算進去：" + "、".join(missing)] if missing else [])
    lines += [f"Vg 範圍（各筆重疊的部分）：{lo:.4g} ~ {hi:.4g}，{len(grid)} 點", f"── Vg = {vg_at:.4g} V 的 TLM ──"]
    lines += _fit_lines(f) + extra
    rows = [[v, a, b, c_, d] for v, a, b, c_, d in zip(grid, rc, drc, rsh, drsh)]
    return Result(text="\n".join(lines), cards=_cards(f, f"@ {vg_at:.3g} V"), doubt=_doubt(f, f"@ {vg_at:.3g} V"),
                  fits=[_rep(f, name=f"TLM 直線擬合 @ Vg = {vg_at:.4g} V")],
                  export={"tlm_vs_vg": (["Vg_V", "Rc_ohm", "dRc_ohm", "Rsheet_ohm_sq", "dRsheet"], rows)})
