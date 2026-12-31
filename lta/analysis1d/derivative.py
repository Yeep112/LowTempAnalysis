"""微分：I→V 為 dV/dI（Ω），V→I 為 dI/dV（S）；也可以畫倒數（例如 V→I 的 dV/dI）。"""
import numpy as np

from ..core import fitreport as FR
from ..core import gapless as GL
from ..core.common import word_ink
from ..core.physics import fmt_pm
from ..core.registry import P, Result, analysis, item_value
from ..core.measurement import deriv_times, si_scale, si_text
from ._common import (LAYOUTS, METHODS, PREFIXES, SWEEP_MODES, SWEEP_TIP, D_ORDERS, D_ORDER_TIP, curves_of,
                      axis_scale, make_axes, finish, contrast_color, TWIN_PARAMS, TWIN_MULTI, twin_axes, align_zero, robust_ylim, style_twin, compute_derivative, derivative_label, derivative_name, sweep_legs,
                      _join, plot_sweep, noise_estimate, pre_order, base_of, clean_sort, erasable_on_line,
                      want_smooth, smooth_window, smooth_ylim, plot_smooth_over,
                      break_jumps, JUMP_NOTE, place_twin, side_param_1d, show_side)
from ..core.measurement import si_scale as _si

from .curve import ITEM_OFFSET, _offset_defaults  # noqa: E402  逐筆平移（與曲線相同）

DIRECTIONS = ["dY/dX（4 點 I→V 為 dV/dI、2 點 V→I 為 dI/dV、轉移曲線為 dI/dV_g）", "dX/dY（倒數）"]
_OLD_DIRECTIONS = {"dY/dX（I→V 為 dV/dI、V→I 為 dI/dV）": DIRECTIONS[0]}   # 舊版記住的值

# 給其他分析共用的參數。方法、點數、階數每一頁一起換（v2.206.0，使用者 2026-12-30「1-13」第 12 項：以前九頁各記各的，同一筆資料換一頁曲線就不一樣）；
# 半高寬（平滑會讓峰變寬）、lock-in 的二次微分（預設就要平滑）自己記
SAME = "微分"
DERIV_PARAMS = [
    P("method", "微分方法", METHODS[0], METHODS, raw=METHODS[0], tag="SG 平滑微分", shared=SAME,
      tip="看微分的每一頁共用（改這裡，其他頁跟著改）。半高寬那一頁自己記：平滑會讓峰變寬"),
    P("window", "平滑點數（SG）", 11, active=lambda p: "Savitzky" in str(p.get("method")), shared=SAME,
      needs="微分方法選 Savitzky-Golay"),
    P("order", "多項式階數（SG）", 3, active=lambda p: "Savitzky" in str(p.get("method")), shared=SAME,
      needs="微分方法選 Savitzky-Golay"),
    P("merge", "同一掃描值取平均", True),
    P("direction", "微分方向", DIRECTIONS[0], DIRECTIONS, renamed=_OLD_DIRECTIONS),
    P("d_order", "微分次數", D_ORDERS[0], D_ORDERS, tip=D_ORDER_TIP),
    P("ylog", "Y 軸用 log10", False),
    P("sweep", "去程 / 回程", SWEEP_MODES[0], SWEEP_MODES, tip=SWEEP_TIP),
]


NAME = "微分 dV/dI · dI/dV"                 # dV/dI 對 I（內部名稱不變，設定、結果檔照舊）
NAME_V = "微分 dV/dI 對 V"                   # v2.68.0：dV/dI 對 V（MAR 隨溫度；自己一張卡片、自己的參數）


def _order(p):
    return 2 if p.get("d_order") == D_ORDERS[1] else 1


def _inverse(p):
    return _OLD_DIRECTIONS.get(p["direction"], p["direction"]) == DIRECTIONS[1]


def _done(axis, inverse):
    """這條曲線已經微分過幾次（這幾次不用再做）：lock-in 的 dV/dI；要倒數時，資料處理微分過的也算（1 ÷ (dV/dI)，不是再微分一次才取倒數）。"""
    return max(pre_order(axis), int(getattr(axis, "times", 0) or 0)) if inverse else pre_order(axis)


def _deriv(x, y, p, inverse, k=0):
    if k and not inverse:                       # lock-in 量到的 dV/dI：要一次微分 → 直接用；二次 → 只再微分一次
        need = _order(p) - k
        if need <= 0:
            return clean_sort(x, y, p["merge"])
        return compute_derivative(x, y, p["method"], p["window"], p["order"], p["merge"])
    if k:                                       # 倒數，而且手上的就是 dV/dI
        x1, d = clean_sort(x, y, p["merge"])
    else:
        x1, d = compute_derivative(x, y, p["method"], p["window"], p["order"], p["merge"])
    if _order(p) == 2 and len(x1) >= 3:
        x2, dd = compute_derivative(x1, d, p["method"], p["window"], p["order"], False)
        if inverse:                     # d²X/dY² = −y″ / y′³（在 x 上算，避免 y 不單調）
            yp = np.interp(x2, x1, d)
            with np.errstate(divide="ignore", invalid="ignore"):
                dd = -dd / yp ** 3
        dd[~np.isfinite(dd)] = np.nan
        return x2, dd
    if inverse:
        with np.errstate(divide="ignore", invalid="ignore"):
            d = 1.0 / d
        d[~np.isfinite(d)] = np.nan
    return x1, d


def other_axis(x, y, xd, k=0):
    """微分結果的每一點（掃描的量 xd）對到的量到的量：一般資料用同一段的 y(x) 內插；
    lock-in（y 已經是 dV/dI，k ≥ 1）沒有直流的 V：dV/dI 對 x 積分（x = 0 的地方 = 0；沒掃過 0 就從第一點開始）。"""
    xs, ys = clean_sort(x, y, True)
    xd = np.asarray(xd, float)
    if len(xs) < 2:
        return np.full_like(xd, np.nan)
    if k:
        dx = np.diff(xs)
        v = np.concatenate([[0.0], np.cumsum(0.5 * (ys[1:] + ys[:-1]) * dx)])
        if xs[0] <= 0 <= xs[-1]:
            v = v - np.interp(0.0, xs, v)
        ys = v
    out = np.interp(xd, xs, ys, left=np.nan, right=np.nan)
    out[~np.isfinite(xd)] = np.nan
    return out


def dc_of(it, c):
    """lock-in 的 dV/dI（k ≥ 1）：同一筆有直流電壓通道（例如 meas_voltage_K2）、而且點和這條曲線對得上 → 那個直流 V；不然 None（用積分）。"""
    if not pre_order(c.y):
        return None
    try:
        from .lockin3 import channels, dc_at
        ds = it.ds
        dc = channels(ds.dependents, ds.units)[0]
        if dc is None:
            return None
        v = dc_at(ds, dc, np.asarray(c.x.values, float))
        return v if len(v) == len(c.x.values) and np.isfinite(v).sum() >= 3 else None
    except Exception:
        return None


def derivative_legs(curves, p, with_other=False, dcs=None, split_jumps=False):
    """每條曲線的 (去程 x, 去程 d, 回程 x, 回程 d)：每一段分開微分（不把去程、回程平均在一起）。
    with_other=True：再多兩個 (去程的量到的量, 回程的量到的量)（橫軸換成 V 用）。"""
    inverse = _inverse(p)
    mode = p.get("sweep", SWEEP_MODES[3])
    out = []
    for ci, c in enumerate(curves):
        x, y = c.x.values, c.y.values
        k = _done(c.y, inverse)
        dc = dcs[ci] if dcs else None

        def oth(a_, b_, xd_):
            if dc is not None:                           # lock-in：每一點對到同一點的直流電壓（不用積分）
                return other_axis(x[a_:b_], dc[a_:b_], xd_, 0)
            return other_axis(x[a_:b_], y[a_:b_], xd_, k)
        if mode == SWEEP_MODES[3] or mode not in SWEEP_MODES:
            xd, d = _deriv(x, y, p, inverse, k)
            row = (xd, d, np.array([]), np.array([]))
            out.append(row + ((oth(0, len(x), xd), np.array([])) if with_other else ()))
            continue
        fwd, back, fo, bo = [], [], [], []
        for a0, b0, f in sweep_legs(x):
            if b0 - a0 < 3 or (f and mode == SWEEP_MODES[2]) or (not f and mode == SWEEP_MODES[1]):
                continue
            cuts = [a0, b0]
            if with_other and split_jumps:               # 平滑的微分：V 跳過去的地方分開算（平滑不會跨過跳躍變成假的寬峰）
                ref = dc[a0:b0] if dc is not None else (None if k else y[a0:b0])
                if ref is not None:
                    from ._common import jump_gaps
                    cuts = [a0] + [a0 + int(g) + 1 for g in jump_gaps(ref)] + [b0]
            for a, b in zip(cuts[:-1], cuts[1:]):
                if b - a < 3:
                    continue
                seg = _deriv(x[a:b], y[a:b], p, inverse, k)
                if len(seg[0]):
                    (fwd if f else back).append(seg)
                    if with_other:
                        (fo if f else bo).append((oth(a, b, seg[0]), seg[1]))
        row = (*_join(fwd), *_join(back))
        out.append(row + ((_join(fo)[0], _join(bo)[0]) if with_other else ()))
    return out


def measured_axis(c):
    """橫軸換成量到的量時的軸（lock-in 的 dV/dI → 原本的 V）：(符號, 單位)。"""
    return base_of(c.y)


def _no_leg(p):
    mode = p.get("sweep", SWEEP_MODES[3])
    if mode == SWEEP_MODES[2]:
        raise ValueError("選的資料沒有回程（只往一個方向掃）：「去程 / 回程」改選「兩者」或「只看去程」")
    if mode == SWEEP_MODES[1]:
        raise ValueError("選的資料沒有去程可以畫：「去程 / 回程」改選「兩者」")
    raise ValueError("資料點太少，沒辦法微分")


def d_unit(curves, p):
    """這張圖的微分是什麼單位（SI，還沒挑前綴）：dV/dI → Ω、dI/dV → S、二次 → Ω/A。文字結果用（v2.156.0：不再寫「SI」）。"""
    return derivative_name(curves[0], _inverse(p), _order(p))[1]


def derivatives(curves, p):
    """回傳 [(x SI, d SI)]（去程、回程接在一起，中間用 NaN 斷開）、軸標籤、縮放用的除數"""
    legs = derivative_legs(curves, p)
    out = [_join([(fx, fd)] + ([(bx, bd)] if len(bx) else [])) if len(fx) else (bx, bd)
           for fx, fd, bx, bd in legs]
    inverse = _inverse(p)
    n = _order(p)
    c0 = curves[0]
    name, unit = derivative_name(c0, inverse, n)
    if p["ylog"]:
        return out, derivative_label(c0, inverse, log=True, order=n), (None if deriv_times(name) <= 1 else "abs")
    parts = [d for _, d in out if len(d)]
    if not parts:
        _no_leg(p)
    allv = np.concatenate(parts)
    sd, u = si_scale(allv, unit, per=axis_scale([c.x for c in curves], p.get("xpre", "自動"))[0])
    return out, derivative_label(c0, inverse, unit_text=u, order=n), sd


NORM_SECTION = "正規化、隨溫度"
NORM_PARAMS = [
    P("norm_rn", "dV/dI ÷ R_N（自動用兩側）", False, section=NORM_SECTION,
      tip="每一條除以自己兩側（|掃描量| 大的地方）的值：不同溫度、不同樣品的高低可以直接比（Y 軸變成 dV/dI / R_N）；"
          "dI/dV 就是 ÷ G_N。只對一次微分"),
    P("rn_frac", "R_N 用掃描範圍的外面多少（0.5–0.95）", 0.7, section=NORM_SECTION,
      active=lambda p: bool(p.get("norm_rn")) or bool(p.get("vs_T")), needs="勾「÷ R_N」或「隨溫度」",
      tip="0.7 = |掃描量| 超過最大值 70 % 的那兩段取中位數當 R_N"),
    P("vs_T", "右邊加「隨溫度」小圖（Ic、R_N、MAR）", False, section=NORM_SECTION, aux=True, shared=True,
      tip="選了好幾個溫度時，右邊三張小圖：Ic(T)、R_N(T)、MAR 谷的位置 V_n(T) 和 BCS 擬合（Δ(0)、T_c）；"
          "排列要選「疊圖」，dV/dI 對 V 的上下對照 / 疊圖不畫"),
]


def r_n_of(x, d, frac=0.7):
    """兩側的值（R_N）：|x| ≥ frac × 最大的 |x| 那兩段的中位數；拿不到 → NaN。"""
    x, d = np.asarray(x, float), np.asarray(d, float)
    ok = np.isfinite(x) & np.isfinite(d)
    if ok.sum() < 5:
        return np.nan
    frac = min(max(float(frac or 0.7), 0.3), 0.98)
    far = ok & (np.abs(x) >= frac * np.nanmax(np.abs(x[ok])))
    return float(np.nanmedian(d[far])) if far.sum() >= 3 else np.nan


def ic_of(I, V, frac=0.03):
    """切換電流（粗估）：從 I = 0 往兩邊，|V| 第一次超過 frac × 最大 |V| 的電流，兩邊的平均；沒有超導段 → NaN。"""
    I, V = np.asarray(I, float), np.asarray(V, float)
    ok = np.isfinite(I) & np.isfinite(V)
    if ok.sum() < 7:
        return np.nan
    I, V = I[ok], V[ok]
    thr = frac * np.nanmax(np.abs(V))
    out = []
    for sg in (1, -1):
        side = sg * I > 0
        if not side.any():
            continue
        o = np.argsort(sg * I[side])
        Is, Vs = (sg * I[side])[o], np.abs(V[side])[o]
        k = np.flatnonzero(Vs > thr)
        if len(k) and k[0] > 0:
            out.append(Is[k[0] - 1])
    return float(np.mean(out)) if out else np.nan


def fit_bcs(rows, n_max=4):
    """MAR 谷 → BCS：V_n(T) = 2Δ(T)/n，Δ(T) = Δ0·tanh(1.74·√(T_c/T − 1))。rows = [run, T, Δ(T) meV, V mV, n≈]。
    只用 n 接近整數（±0.25）的谷。回傳 dict(d0 meV, tc K, d_d0, d_tc, n, y, pred, at_bound) 或 None。"""
    from scipy.optimize import curve_fit
    pts = [(float(T), abs(float(v)), int(round(n))) for _r, T, _d, v, n in rows
           if T is not None and np.isfinite(n) and 1 <= round(n) <= n_max and abs(n - round(n)) < 0.25 and T > 0]
    if len(pts) < 3 or len({t for t, _v, _n in pts}) < 2:
        return None
    T, V, N = (np.array(c, float) for c in zip(*pts))

    def model(_x, d0, tc):
        return np.array([2 * d0 * np.tanh(1.74 * np.sqrt(max(tc / t - 1.0, 0.0))) / n for t, n in zip(T, N)])
    d0_0 = float(np.nanmax(V * N) / 2)
    try:
        (d0, tc), cov = curve_fit(model, T, V, p0=(d0_0, max(T) * 1.5),
                                   bounds=([0, max(T) * 1.0001], [10 * d0_0 + 1e-9, 100 * max(T)]), maxfev=4000)
    except Exception:
        return None
    err = np.sqrt(np.clip(np.diag(cov), 0, np.inf)) if np.all(np.isfinite(cov)) else np.full(2, np.nan)
    return dict(d0=float(d0), tc=float(tc), d_d0=float(err[0]), d_tc=float(err[1]), n=len(pts), y=V, pred=model(T, d0, tc),
                at_bound=bool(tc <= max(T) * 1.001 or tc >= 99.9 * max(T)))


def _vs_T_panels(axs, items, curves, ders, p, mar, lines, export, rn_used=None, fits=None):
    """右邊三張小圖：Ic(T)、R_N(T)、MAR V_n(T) + BCS。"""
    frac = p.get("rn_frac", 0.7)
    rows = []
    for it, c, (x, d) in zip(items, curves, ders):
        if it.T is None:
            continue
        I, Y = np.asarray(c.x.values, float), np.asarray(c.y.values, float)
        k = pre_order(c.y)
        V = other_axis(I, Y, I, k) if k else Y
        rn = (rn_used or {}).get(it.run_id)              # ÷ R_N 時 ders 已經除過：用除之前的
        rows.append((it.T, ic_of(I, V), rn if rn is not None else r_n_of(x, d, frac), it.run_id, it.color))
    if len(rows) < 2:
        for a in axs:
            a.axis("off")
        lines.append("隨溫度：要選兩個以上（有溫度的）才畫")
        return
    rows.sort()
    T = np.array([r[0] for r in rows])
    tu, ts = ("mK", 1e3) if T.max() < 1 else ("K", 1.0)
    Ic = np.array([r[1] for r in rows])
    RN = np.array([r[2] for r in rows])
    sI, uI = si_scale(Ic[np.isfinite(Ic)] if np.isfinite(Ic).any() else np.array([1e-6]), "A")
    a1, a2, a3 = axs
    a1.plot(T * ts, Ic / sI, "o-", ms=4, color="0.25", lw=1)
    for t_, v_, col in zip(T, Ic, [r[4] for r in rows]):
        a1.plot([t_ * ts], [v_ / sI], "o", ms=5, color=col, gid="nohover")
    a1.set_ylabel(f"I_c ({uI})", fontsize=8)
    a2.plot(T * ts, RN, "s-", ms=4, color="0.25", lw=1)
    a2.set_ylabel("R_N（兩側）", fontsize=8)
    for a in (a1, a2, a3):
        a.tick_params(labelsize=7)
        a.set_xlabel(f"T ({tu})", fontsize=8)
    lines += ["", "隨溫度（右邊小圖）："] + [f"  T = {t * ts:.4g} {tu}　Ic ≈ {ic / sI:.4g} {uI}　R_N ≈ {rn:.5g}"
                                       for t, ic, rn, *_r in rows]
    export["vs_T"] = (["T_K", "Ic_A", "R_N", "run_id"], [[t, ic, rn, rid] for t, ic, rn, rid, _c in rows])
    if mar is None or not mar.get("rows"):
        a3.text(0.5, 0.5, "MAR：dV/dI 對 V\n開「＋ 標 MAR」才有", transform=a3.transAxes, ha="center", va="center", fontsize=8, color=word_ink("0.5", a3))
        a3.set_xticks([])
        a3.set_yticks([])
        return
    good = [r for r in mar["rows"] if r[1] is not None and np.isfinite(r[4]) and abs(r[4] - round(r[4])) < 0.25
            and 1 <= round(r[4]) <= mar["n_max"]]
    for n in sorted({int(round(r[4])) for r in good}):
        pts = [(r[1], abs(r[3])) for r in good if int(round(r[4])) == n]
        a3.plot([q[0] * ts for q in pts], [q[1] for q in pts], "o", ms=4, label=f"n={n}", color=f"C{n - 1}")
    fit = fit_bcs(mar["rows"], mar["n_max"])
    if fit:
        d0, tc, m = fit["d0"], fit["tc"], fit["n"]
        tt = np.linspace(0, tc * 0.999, 120)
        for n in sorted({int(round(r[4])) for r in good}):
            vv = [2 * d0 * np.tanh(1.74 * np.sqrt(max(tc / t - 1.0, 0.0))) / n if t > 0 else 2 * d0 / n for t in tt]
            a3.plot(tt * ts, vv, "-", lw=0.9, color=f"C{n - 1}", alpha=0.7, gid="nohover")
        rep = FR.make("MAR 谷 + BCS 擬合", [
            FR.par("Δ(0)", d0, fit["d_d0"], "meV"), FR.par("T_c", tc * ts, fit["d_tc"] * ts, tu, bound=fit["at_bound"])],
            y=fit["y"], pred=fit["pred"], k=2, rmse_unit="mV")
        lines += FR.lines(rep)
        lines.append(f"　2Δ(0)/k_BT_c = {2 * d0 * 1e-3 / (8.617e-5 * tc):.3g}（BCS 是 3.53）")
        if fits is not None:
            fits.append(rep)
        export["bcs_fit"] = (["Δ0_meV", "Tc_K", "points", "dΔ0_meV", "dTc_K"], [[d0, tc, m, fit["d_d0"], fit["d_tc"]]])
    a3.set_ylabel("V_n (mV)", fontsize=8)
    if good:
        a3.legend(fontsize=6, loc="best")


def transform(d, sd):
    """log 模式 sd=None：取 log10（負值與 0 去掉）"""
    if sd is None:
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.log10(np.where(d > 0, d, np.nan))
    if sd == "abs":                      # 二次微分有正負號：log 取絕對值
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.log10(np.where(np.abs(d) > 0, np.abs(d), np.nan))
    return d / sd


PARAMS = [
    P("xpre", "X 軸單位前綴", "自動", PREFIXES),
    P("layout", "排列", LAYOUTS[0], LAYOUTS),
    *DERIV_PARAMS,
    *NORM_PARAMS,
    P("offset", "疊圖平移（Y 軸單位/條）", 0.0),
    ITEM_OFFSET,
]


@analysis("1D", NAME, group="看圖", icon="∂", order=20, item_defaults=_offset_defaults, params=[
    P("xpre", "X 軸單位前綴", "自動", PREFIXES),
    P("layout", "排列", LAYOUTS[0], LAYOUTS),
    *DERIV_PARAMS,
    *NORM_PARAMS,
    P("offset", "疊圖平移（Y 軸單位/條）", 0.0),
    side_param_1d(),
    ITEM_OFFSET,
], help="4 點（給 I 量 V）= dV/dI、2 點（給 V 量 I）= dI/dV、轉移曲線 = dI/dV_g；可以選二次微分。"
        "相鄰點差分 = notebook 做法；Savitzky-Golay = 先平滑再微分，雜訊較小。",
   titles={"4": "微分 dV/dI 對 I · d²V/dI²", "2": "微分 dI/dV 對 V · dI/dV_g（含二次微分）"})
def derivative(fig, items, p):
    """dV/dI 對 I（橫軸 = 掃描的量）。"""
    return _plot(fig, items, p, by_v=False)


MAR = "MAR（多重 Andreev 反射）"
XNORMS = ["V", "eV / Δ(T)（MAR 對齊在 ±2/n）"]
IV_WITH = ["不畫", "上下對照", "疊圖"]
NAME_V_UD = "dV/dI 對 V + I–V 上下對照"       # v2.70.0：和 I–V 一起看（同一張卡片的選項）
NAME_V_OV = "dV/dI 對 V + I–V 疊圖"
MAR_PARAMS = [
    P("aux_mar", "標 MAR 位置 ±2Δ(T)/ne（虛線連起每個溫度）", False, section=MAR, aux=True, shared=True,
      tip="每一筆照自己的溫度算 Δ(T)，在 V = ±2Δ(T)/ne（n = 1, 2, 3…）標記號，同一個 n 用虛線把不同溫度連起來（像論文裡的圖）"),
    P("delta", "Δ(0) (meV；空白 = 自動)", "", section=MAR,
      tip="超導能隙。空白 = 自動：最低溫那一筆最外面的明顯的谷當 2Δ/e（n = 1）；不準就自己填"),
    P("tc", "T_c (K；0 = Δ 不隨溫度變)", 0.0, section=MAR,
      tip="填了就用 BCS 近似 Δ(T) = Δ(0)·tanh(1.74·√(T_c/T − 1))，溫度越高記號越往中間；T ≥ T_c 的那筆不標"),
    P("n_max", "標到第幾階 n", 4, section=MAR, tip="標 n = 1 … 這個數的 ±2Δ/ne（n = 1 是 2Δ/e，n 越大越靠近 0）"),
    P("xnorm", "橫軸", XNORMS[0], XNORMS, section=MAR,
      tip="eV/Δ(T)：每一筆除以自己溫度的 Δ，MAR 的谷在每個溫度都對齊在 ±2、±1、±2/3…（看是不是 MAR）"),
    P("aux_dips", "找 dV/dI 的谷 ▼（列出位置和 n ≈ 2Δ/eV）", False, section=MAR, aux=True, shared=True,
      tip="每一筆自動找 dV/dI 的谷（▼），文字結果列出位置和 n ≈ 2Δ(T)/eV：n 接近整數就是 MAR；表格可以匯出（mar_dips）"),
    P("dip_prom", "谷要多明顯（× 雜訊）", 4.0, section=MAR, active=lambda p: bool(p.get("aux_dips")),
      needs="勾「找 dV/dI 的谷」", tip="越大只留越明顯的谷；雜訊多的資料調大"),
]


def delta_T(d0, tc, T):
    """Δ(T)（和 d0 同單位）：tc ≤ 0 或不知道溫度 → 不變；BCS 近似 Δ0·tanh(1.74·√(Tc/T − 1))；T ≥ Tc → 0。"""
    if not d0 or tc is None or tc <= 0 or T is None or not np.isfinite(T):
        return float(d0 or 0.0)
    if T >= tc:
        return 0.0
    if T <= 0:
        return float(d0)
    return float(d0 * np.tanh(1.74 * np.sqrt(tc / T - 1.0)))


def find_dips(x, d, prom=4.0):
    """dV/dI 的谷（MAR 是 dV/dI 的谷、dI/dV 的峰）：回傳谷的 x（排序好；中間 0 附近幾點不算）。
    先內插到等間距、輕輕平滑（約 1/150 的點），明顯程度 = prom × 雜訊（原始和平滑的差估的），而且至少是全範圍的 2%。"""
    from scipy.signal import find_peaks, savgol_filter
    x, d = np.asarray(x, float), np.asarray(d, float)
    ok = np.isfinite(x) & np.isfinite(d)
    if ok.sum() < 15:
        return np.array([])
    xs, ds = clean_sort(x[ok], d[ok], True)
    if len(xs) < 15 or xs[-1] <= xs[0]:
        return np.array([])
    g = np.linspace(xs[0], xs[-1], len(xs))
    dg = np.interp(g, xs, ds)
    w = max(5, len(g) // 150)
    w += 1 - w % 2
    sm = savgol_filter(dg, w, 2) if len(g) > w + 2 else dg
    resid = dg - sm
    noise = 1.4826 * np.median(np.abs(resid - np.median(resid)))
    span = np.nanpercentile(sm, 98) - np.nanpercentile(sm, 2)
    need = max(prom * noise, 0.02 * span)
    idx, _pr = find_peaks(-sm, prominence=need, distance=max(3, w))
    near0 = 3 * (g[1] - g[0])
    return g[idx][np.abs(g[idx]) > near0]


def auto_delta(x, d, prom=4.0):
    """自動 Δ（V）：最外面的明顯的谷當 2Δ/e（兩邊都有就平均）；找不到 → 0。"""
    dips = find_dips(x, d, prom)
    pos, neg = dips[dips > 0], dips[dips < 0]
    vals = ([pos.max()] if len(pos) else []) + ([-neg.min()] if len(neg) else [])
    return float(np.mean(vals)) / 2 if vals else 0.0


@analysis("1D", NAME_V, group="超導 × 溫度", icon="⫶", order=100, item_defaults=_offset_defaults,
          modes=("current_bias", "voltage_bias"), params=PARAMS + MAR_PARAMS,
          help="橫軸是量到的電壓：每一點的 dV/dI 對到同一點量到的 V，超導段會擠在 V = 0，能隙、MAR 這類照電壓出現的結構比較好看；"
               "多個溫度一起選：標 MAR 位置 ±2Δ(T)/ne、虛線連起每個溫度、找 dV/dI 的谷、橫軸可以除以 Δ(T)；"
               "2 點（給 V 量 I）就是 dI/dV 對 I。和「dV/dI 對 I」是分開的功能（參數各自記）。lock-in 的 dV/dI 沒有直流電壓時，"
               "V 用 dV/dI 對 I 積分（I = 0 的地方 V = 0）。",
          titles={"4": "dV/dI 對 V（MAR 隨溫度）", "2": "dI/dV 對 I"})
def derivative_vs_v(fig, items, p):
    """dV/dI 對 V（橫軸 = 量到的量）。"""
    return _plot(fig, items, p, by_v=True)


@analysis("1D", NAME_V_UD, group="超導 × 溫度", icon="⫶", order=100.3, item_defaults=_offset_defaults, store=NAME_V,
          modes=("current_bias", "voltage_bias"), params=PARAMS + MAR_PARAMS,
          help="上 I–V、下 dV/dI，橫軸都是量到的 V（X 軸連動）：dV/dI 的谷、MAR 記號對到 I–V 的哪裡。和「dV/dI 對 V」共用參數。",
          titles={"4": "dV/dI 對 V + I–V 上下對照", "2": "dI/dV 對 I + V–I 上下對照"})
def derivative_vs_v_ud(fig, items, p):
    return _plot(fig, items, p, by_v=True, iv_mode=IV_WITH[1])


@analysis("1D", NAME_V_OV, group="超導 × 溫度", icon="⫶", order=100.6, item_defaults=_offset_defaults, store=NAME_V,
          modes=("current_bias", "voltage_bias"), params=PARAMS + TWIN_PARAMS + MAR_PARAMS,
          help="dV/dI（實線，左邊的 Y 軸）和 I–V（虛線，右邊的 Y 軸）疊在同一張，橫軸是量到的 V。和「dV/dI 對 V」共用參數。",
          titles={"4": "dV/dI 對 V + I–V 疊圖", "2": "dI/dV 對 I + V–I 疊圖"})
def derivative_vs_v_ov(fig, items, p):
    return _plot(fig, items, p, by_v=True, iv_mode=IV_WITH[2])


def _plot(fig, items, p, by_v, iv_mode=None):
    curves = curves_of(items)
    notes = []
    if _inverse(p) and any(_done(c.y, True) >= 2 for c in curves):         # v2.165.0：d²V/dI² 沒有「倒數」可以取
        p = dict(p, direction=DIRECTIONS[0])
        notes.append("「微分方向」的倒數（dX/dY）沒有取：資料已經微分兩次，倒數只對 dV/dI 有意義")
    first = deriv_times(derivative_name(curves[0], _inverse(p), _order(p))[0]) == 1      # 畫的真的是 dV/dI（或 dI/dV），不是二次微分
    if not first and (p.get("norm_rn") or p.get("vs_T")):
        notes.append("÷ R_N、「隨溫度」小圖沒有畫：那些只對 dV/dI 有意義，現在畫的是二次以上的微分")
        p = dict(p, norm_rn=False, vs_T=False)
    sx, xl = axis_scale([c.x for c in curves], p["xpre"])
    ders, yl, sd = derivatives(curves, p)
    du = d_unit(curves, p)
    dcs = [dc_of(it, c) for it, c in zip(items, curves)] if by_v else None
    legs = derivative_legs(curves, p, with_other=by_v, dcs=dcs)
    if by_v:                                            # v2.68.0：dV/dI 對 V（橫軸換成量到的量）
        legs = [(fo, fd, bo, bd) for _fx, fd, _bx, bd, fo, bo in legs]
        ders = [(_join([(fo, fd)] + ([(bo, bd)] if len(bo) else [])) if len(fo) else (bo, bd)) for fo, fd, bo, bd in legs]
        vals = [v for v, _d in ders if len(v)]
        if not vals or not np.isfinite(np.concatenate(vals)).any():
            raise ValueError("算不出每一點的電壓：資料點太少或量到的都是 NaN；橫軸改回「掃描的量」")
        sym, unit = measured_axis(curves[0])
        sx, u = si_scale(np.concatenate(vals), unit, p["xpre"])
        xl = f"{sym} ({u})" if u else sym
    rn_used = {}
    if p.get("norm_rn") and _order(p) == 1 and sd not in (None, "abs"):   # v2.72.0：÷ R_N（兩側）
        new_d, new_l = [], []
        for it, (x, d), leg in zip(items, ders, legs):
            rn = r_n_of(x, d, p.get("rn_frac", 0.7))
            if not np.isfinite(rn) or rn == 0:
                new_d.append((x, d))
                new_l.append(leg)
                continue
            rn_used[it.run_id] = rn
            new_d.append((x, d / rn))
            new_l.append((leg[0], leg[1] / rn, leg[2], leg[3] / rn) + tuple(leg[4:]))
        ders, legs = new_d, new_l
        if rn_used:
            sym = yl.split(" (")[0]
            yl = f"{sym} / {'G_N' if _inverse(p) else 'R_N'}"
            sd = 1.0
    overlay = p["layout"] == LAYOUTS[0]
    iv_mode = (iv_mode or IV_WITH[0]) if by_v else IV_WITH[0]
    side = bool(p.get("vs_T")) and overlay and iv_mode == IV_WITH[0] and sum(it.T is not None for it in items) >= 2
    smooth = iv_mode == IV_WITH[2] and want_smooth(p, ders)   # v2.73.0：使用者選了才平滑
    sm_legs, w_sm = None, 0
    if smooth:
        w_sm = smooth_window(np.median([len(c.x.values) for c in curves]) / max(1, len(sweep_legs(curves[0].x.values))))
        sl = derivative_legs(curves, dict(p, method=METHODS[1], window=w_sm, order=min(int(p.get("order", 3)), 3)),
                             with_other=by_v, dcs=dcs, split_jumps=True)
        if by_v:
            sl = [(fo, fd, bo, bd) for _fx, fd, _bx, bd, fo, bo in sl]
        sm_legs = []
        for it, lg in zip(items, sl):
            rn = rn_used.get(it.run_id)
            sm_legs.append((lg[0], lg[1] / rn, lg[2], lg[3] / rn) if rn else lg[:4])
    if iv_mode != IV_WITH[0] and not overlay:             # 和 I–V 一起看：一定畫在同一組座標軸（排列「分開」不適用）
        overlay = True
    ax_iv = None
    if iv_mode == IV_WITH[1]:                           # 上 I–V、下 dV/dI（X 軸連動）
        ax_iv, ax_d = fig.subplots(2, 1, sharex=True, gridspec_kw=dict(height_ratios=[1, 1.4]))
        axes, used = [ax_d] * len(items), [ax_d]
    elif iv_mode == IV_WITH[2]:                         # 疊在同一張：右 Y 軸是 I（好幾筆可以每筆一張小圖）
        per_run = p.get("tw_multi", TWIN_MULTI[0]) == TWIN_MULTI[0] and len(items) > 1
        pairs, used_pairs = twin_axes(fig, len(items), per_run)
        axes = [q[0] if q else None for q in pairs]
        used = [q[0] for q in used_pairs]
        ax_iv = [q[1] if q else None for q in pairs]
    elif side:                                          # 右邊三張「隨溫度」小圖
        gs = fig.add_gridspec(3, 2, width_ratios=[3.2, 1.25], wspace=0.38, hspace=0.55)
        ax_m = fig.add_subplot(gs[:, 0])
        side_axes = [fig.add_subplot(gs[i, 1]) for i in range(3)]
        axes, used = [ax_m] * len(items), [ax_m]
    else:
        axes, used = make_axes(fig, len(items), p["layout"])
    rows, lines = [], []
    iv_scale = {}
    mar = _mar_setup(items, ders, p) if by_v else None
    if mar and mar["norm"]:
        xl = "eV / Δ(T)"
    guide = {}                                          # (n, ±) → [(x, y)]：同一階的 MAR 虛線連起每個溫度
    n_jump = 0
    for k, (it, (x, d), (fx, fd, bx, bd), ax) in enumerate(zip(items, ders, legs, axes)):
        if ax is None or not len(x):
            continue
        off = item_value(p, "item_offset", it, k * p["offset"]) if overlay and len(set(map(id, axes))) == 1 else 0.0
        sxi = sx
        if mar:
            dT = mar["delta"].get(it.run_id, 0.0)
            if mar["norm"]:
                if dT <= 0:
                    lines.append(f"run {it.run_id:>4}  {it.label:<14} T ≥ T_c（Δ = 0）：橫軸除以 Δ 畫不出來，略過")
                    continue
                sxi = dT
        pfx, pfd, pbx, pbd = fx, fd, bx, bd               # v2.73.0：原始的微分照畫（跳躍那一點的大 dV/dI 也留著，使用者 17:12）
        raw_ln = plot_sweep(ax, pfx / sxi, transform(pfd, sd) + off, pbx / sxi, transform(pbd, sd) + off, it.color, it.label,
                            lw=1.2)
        if smooth:
            sfx, sfd, sbx, sbd = sm_legs[k]
            if by_v:
                sfx, sfd, _n = break_jumps(sfx, sfd)
                sbx, sbd, _n = break_jumps(sbx, sbd)
            plot_smooth_over(ax, raw_ln, sfx / sxi, transform(sfd, sd) + off, sbx / sxi, transform(sbd, sd) + off,
                             it.color, it.label, w_sm, it.label)
            fx, fd, bx, bd = sfx, sfd, sbx, sbd
        if by_v:                                         # 橡皮擦：原始的第 i 點在圖上的 x
            xr = dcs[k] if dcs and dcs[k] is not None else (None if pre_order(curves[k].y) else curves[k].y.values)
        else:
            xr = curves[k].x.values
        erasable_on_line(ax, it, curves[k], xr, fx / sxi, transform(fd, sd) + off, bx / sxi, transform(bd, sd) + off,
                         sx=sxi, sweep=p.get("sweep", SWEEP_MODES[3]))
        iv_scale[it.run_id] = sxi
        if mar:
            _mar_marks(ax, it, x, transform(d, sd) + off, sxi, mar, guide, lines, rows_out=mar["rows"])
        if not overlay:
            ax.set_title(it.label, fontsize=9)
        rows += [[it.run_id, it.T, a, b] for a, b in zip(x, d) if np.isfinite(a)]
        center = np.abs(x) <= 0.05 * np.nanmax(np.abs(x)) if np.isfinite(x).any() else np.zeros(len(x), bool)
        zero = np.nanmedian(d[center]) if center.any() else np.nan
        k_max = int(np.nanargmax(d)) if np.isfinite(d).any() else 0
        if not mar:
            du_ = "" if it.run_id in rn_used else du         # ÷ R_N 之後沒有單位
            lines.append(f"run {it.run_id:>4}  {it.label:<14} 零偏壓附近 {si_text(zero, du_)}   "
                         f"最大 {si_text(d[k_max], du_)} @ {x[k_max] / sx:+.4g} {xl.split('(')[-1].rstrip(')') if '(' in xl else ''}".rstrip())
    if mar and mar["show"] and overlay and used and len(set(map(id, used))) == 1:
        for (n, sg), pts in guide.items():               # 同一階：虛線把每個溫度的記號連起來
            if len(pts) >= 2:
                xs_, ys_ = zip(*pts)
                used[0].plot(xs_, ys_, ":", color="0.35", lw=0.9, gid="nohover", zorder=15)
        if mar["norm"]:
            for n in range(1, mar["n_max"] + 1):
                for sg in (1, -1):
                    used[0].axvline(sg * 2.0 / n, color="0.6", ls=":", lw=0.8, gid="nohover")
    per_ax = isinstance(ax_iv, list)
    if ax_iv is not None:
        if per_ax:                                       # 疊圖：每一組左右軸畫自己的那幾筆 I–V
            groups = {}
            for k, (it, c) in enumerate(zip(items, curves)):
                if ax_iv[k] is not None:
                    groups.setdefault(id(ax_iv[k]), (ax_iv[k], []))[1].append(k)
            for axr, ks in groups.values():
                n_jump += _plot_iv(axr, [items[k] for k in ks], [curves[k] for k in ks], iv_scale, True,
                         [dcs[k] for k in ks] if dcs else None, single=len(items) == 1 or len(ks) == 1)
        else:
            n_jump += _plot_iv(ax_iv, items, curves, iv_scale, iv_mode == IV_WITH[2], dcs)
        if iv_mode == IV_WITH[1]:
            ax_iv.tick_params(labelbottom=False)
    multi_ax = len(set(map(id, used))) > 1
    finish(used, xl, yl, overlay and not multi_ax, len(items) if not multi_ax else 1)
    if per_ax:
        for axl in used:
            axr = next(r_ for l_, r_ in zip(axes, ax_iv) if l_ is axl)
            axr.set_zorder(axl.get_zorder() + 1)          # I–V 那一層在上面、背景透明
            axr.patch.set_visible(False)
            for ln in axl.get_lines():
                if ln.get_gid() != "nohover" and not getattr(ln, "lta_smooth", False) \
                        and not getattr(ln, "lta_raw_of_smooth", False):
                    ln.set_alpha(0.75)
                    ln.set_linewidth(0.9)
            st_ = smooth_ylim(axl, p)                     # 平滑的那條完整看得到
            if st_ is None and p.get("tw_clip", False):
                robust_ylim(axl)
            place_twin(axl, axr, p)                        # v2.73.0：預設 I–V 放下面、微分放上面
            ll, lr = [l_ for l_ in axl.get_lines() if l_.get_gid() != "nohover"], axr.get_lines()
            if ll and lr and (multi_ax or len(items) == 1):
                style_twin(axl, axr, ll[0].get_color(), lr[0].get_color())
            if multi_ax and axl.get_lines():
                axl.set_title(axl.get_lines()[0].get_label(), fontsize=9)
                if axl is not used[-1] and axl is not used[-2 if len(used) > 1 and len(used) % 2 == 0 and
                                                          len(used) > 3 else -1]:
                    axl.set_xlabel("")                   # 只有最下面一列寫橫軸名稱（不會蓋到下一張的標題）
        if used and used[0].get_legend() is not None:
            used[0].get_legend().set_bbox_to_anchor((1.12, 1))   # 右邊有 I 的 Y 軸：圖例再往右一點
    nl = noise_lines(items, curves, p)
    if by_v:
        lk = any(pre_order(c.y) for c in curves)
        has_dc = bool(dcs) and any(v is not None for v in dcs)
        lines.insert(0, f"橫軸：量到的 {measured_axis(curves[0])[0]}（每一點的 dV/dI 對到同一點的電壓）"
                        + ("；lock-in：V 用同一筆的直流電壓通道" if lk and has_dc else
                           ("；lock-in 沒有直流電壓，用 dV/dI 對 I 積分（I = 0 時 V = 0）" if lk else "")))
    lines += [""] + nl
    if notes:
        lines = notes + [""] + lines
    cards = []
    fits = []
    export = {"derivative": (["run_id", "T_K", ("V (SI)" if by_v else "x (SI)"), "derivative (SI)"], rows)}
    if mar:
        lines[:0] = mar["head"]
        if mar["d0"] > 0:
            cards.append(("Δ(0)", f"{mar['d0'] * 1e3:.4g} meV" + ("（自動）" if mar["auto"] else "")))
        if mar["rows"]:
            export["mar_dips"] = (["run_id", "T_K", "Δ(T) (meV)", "谷的 V (mV)", "n ≈ 2Δ/eV"], mar["rows"])
    if rn_used:
        lines += ["", f"÷ {'G_N' if _inverse(p) else 'R_N'}（兩側 |掃描量| ≥ {float(p.get('rn_frac', 0.7)):.0%} 的中位數）："] + \
                 [f"  run {r_}：{si_text(v_, 'S' if _inverse(p) else 'Ω')}" for r_, v_ in rn_used.items()]
    if side:
        _vs_T_panels(side_axes, items, curves, ders, p, mar, lines, export, rn_used, fits)
        if used and used[0].get_legend() is not None:        # 右邊有小圖：圖例放進主圖裡
            used[0].legend(fontsize=7, loc="best")
        if "bcs_fit" in export:
            d0_, tc_, _m, dd0_, dtc_ = export["bcs_fit"][1][0]
            k_ = 1e3 if tc_ < 1 else 1.0
            cards.append(("BCS Δ(0)", fmt_pm(d0_, dd0_, "meV")))
            cards.append(("BCS T_c", fmt_pm(tc_ * k_, dtc_ * k_, "mK" if tc_ < 1 else "K")))
    for ln in nl[1:2]:
        if "σ =" in ln:
            cards.append(("雜訊 σ", ln.split("σ =")[1].split("　")[0].strip()))
        if "SG/σ =" in ln:
            cards.append(("SG/σ", ln.split("SG/σ =")[1].split("　")[0].strip()))
    hint = ""
    if n_jump:
        lines += ["", f"電壓跳過去的地方（{n_jump} 處）：線斷開；" + JUMP_NOTE]
        hint = JUMP_NOTE
    if smooth:
        lines += ["", f"粗線 = Savitzky-Golay 平滑 {w_sm} 點的微分（一格就跳上去的照樣一格寬，和雜訊差不多高的窄峰會變矮；參數「微分要不要平滑」可以改）"]
        hint = f"粗線 = 平滑 {w_sm} 點的微分" + ("；" + hint if hint else "")
    acts = []
    if not by_v:                                        # 對 V 的那幾張要看正負兩邊的 MAR：不自動收
        side_text, acts = show_side(used, items, curves, p)
        if side_text:
            lines = [side_text] + lines
    return Result(text="\n".join(lines), cards=cards, export=export, hint=hint, fits=fits, actions=acts)


def _plot_iv(ax, items, curves, scales, twin, dcs=None, single=None):
    """I–V 曲線畫在 ax（橫軸是量到的 V，和 dV/dI 對 V 同一個縮放；縱軸是 I）。
    twin（疊在同一張的右軸）：虛線、細一點；只有一筆時用橘色（dV/dI 是那一筆的顏色）。lock-in 沒有直流 V：V 用積分。"""
    Is = [c.x.values for c in curves]
    n_jumps = 0
    sI, lI = axis_scale([c.x for c in curves])
    single = len(items) == 1 if single is None else single
    for ci, (it, c) in enumerate(zip(items, curves)):
        sxi = scales.get(it.run_id)
        if sxi is None:
            continue
        x, y = np.asarray(c.x.values, float), np.asarray(c.y.values, float)
        k = pre_order(c.y)
        dc = dcs[ci] if dcs else None
        v = dc if dc is not None else (other_axis(x, y, x, k) if k else y)
        col = contrast_color(it.color) if (twin and single) else it.color
        vv, xx, nj = break_jumps(v, x)                   # V 跳過去的地方斷開（中間沒有量到的點，不畫成平的一段）
        ln, = ax.plot(*GL.curve(it.run_id, vv / sxi, xx / sI), ls="-", lw=1.8 if twin else 1.2, color=col, zorder=5,
                      label=f"{it.label}（I，右軸）" if twin else it.label)
        ln.lta_owner_label = it.label
        n_jumps += nj                                    # v2.73.0：不畫點線（點線也是水平的一段，看起來像平坦；使用者 17:12）
    ax.set_ylabel(lI + ("（粗線）" if twin else ""))
    if twin:
        ax.axhline(0, color="0.75", lw=0.6, gid="nohover", zorder=0)
    del Is
    return n_jumps


def _f(v, default=None):
    try:
        v = float(str(v).strip())
        return v if np.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def _mar_setup(items, ders, p):
    """MAR 的設定：Δ(0)（V；空白 = 自動，最低溫那筆最外面的谷 = 2Δ/e）、每一筆的 Δ(T)、要不要標、橫軸要不要除以 Δ。"""
    if not any(k in p for k in ("aux_mar", "delta", "xnorm", "aux_dips")):
        return None
    if not (p.get("aux_mar") or p.get("aux_dips") or (p.get("xnorm") not in (None, "", XNORMS[0]))):
        return None                                      # v2.73.0：MAR 的輔助都沒開 → 不找 Δ、不標（只看原始的 dV/dI 對 V）
    prom = _f(p.get("dip_prom"), 4.0) or 4.0
    tc = _f(p.get("tc"), 0.0) or 0.0
    d0_meV = _f(p.get("delta"))
    auto = d0_meV is None or d0_meV <= 0
    head = []
    if auto:
        known = [(it.T if it.T is not None else np.inf, k) for k, it in enumerate(items)]
        k0 = min(known)[1] if known else 0
        x0, dd0 = ders[k0] if ders else (np.array([]), np.array([]))
        d0 = auto_delta(x0, dd0, prom)
        if d0 > 0 and tc > 0 and items[k0].T is not None and items[k0].T < tc:      # 最低溫不是 0 K：換回 Δ(0)
            ratio = delta_T(1.0, tc, items[k0].T)
            d0 = d0 / ratio if ratio > 0 else d0
        head.append(f"Δ(0) 自動 = {d0 * 1e3:.4g} meV（run {items[k0].run_id} 最外面的谷當 2Δ/e；不準就在「{MAR}」填）"
                    if d0 > 0 else f"Δ(0)：自動找不到明顯的谷，在「{MAR}」那一區自己填 Δ(0)")
    else:
        d0 = d0_meV * 1e-3
        head.append(f"Δ(0) = {d0_meV:g} meV" + (f"，T_c = {tc:g} K（BCS 近似 Δ(T)）" if tc > 0 else "（不隨溫度變）"))
    delta = {it.run_id: delta_T(d0, tc, it.T) for it in items}
    norm = p.get("xnorm") == XNORMS[1] and d0 > 0
    if p.get("xnorm") == XNORMS[1] and d0 <= 0:
        head.append("橫軸要除以 Δ(T)：先有 Δ(0)（自動找不到時自己填）")
    head.append("")
    return dict(d0=d0, auto=auto, tc=tc, delta=delta, norm=norm, show=bool(p.get("aux_mar", False)) and d0 > 0,
                n_max=max(1, min(int(_f(p.get("n_max"), 4) or 4), 12)), dips=bool(p.get("aux_dips", False)), prom=prom,
                head=head, rows=[])


def _mar_marks(ax, it, x, y, sxi, mar, guide, lines, rows_out):
    """一筆：在 ±2Δ(T)/ne 標記號（記進 guide 讓不同溫度連虛線）、找 dV/dI 的谷、文字結果列出 n ≈ 2Δ/eV。"""
    dT = mar["delta"].get(it.run_id, 0.0)
    ok = np.isfinite(x) & np.isfinite(y)
    if not ok.any():
        return
    xs, ys = clean_sort(x[ok], y[ok], True)
    if mar["show"] and dT > 0:
        for n in range(1, mar["n_max"] + 1):
            for sg in (1, -1):
                v = sg * 2 * dT / n
                if not (xs[0] <= v <= xs[-1]):
                    continue
                yv = float(np.interp(v, xs, ys))
                ax.plot([v / sxi], [yv], marker="|", ms=9, mew=1.4, color="0.25", ls="none", gid="nohover", zorder=16)
                guide.setdefault((n, sg), []).append((v / sxi, yv))
    if not mar["dips"]:
        return
    raw = find_dips(xs, ys, mar["prom"])
    T = f"{it.T * 1e3:.4g} mK" if it.T is not None and it.T < 1 else (f"{it.T:.4g} K" if it.T is not None else "?")
    if not len(raw):
        lines.append(f"run {it.run_id:>4}  {T:>9}  Δ(T) = {dT * 1e3:.4g} meV  谷：找不到明顯的（「谷要多明顯」調小）")
        return
    parts = []
    for v in raw[np.argsort(-np.abs(raw))][:8]:
        n_est = 2 * dT / abs(v) if dT > 0 else np.nan
        parts.append(f"{v * 1e3:+.4g} mV" + (f"（n≈{n_est:.2f}）" if np.isfinite(n_est) else ""))
        rows_out.append([it.run_id, it.T, dT * 1e3, v * 1e3, n_est])
    ax.plot(raw / sxi, np.interp(raw, xs, ys), "v", ms=4, color=it.color, mec="black", mew=0.4, ls="none",
            gid="nohover", zorder=17)
    lines.append(f"run {it.run_id:>4}  {T:>9}  Δ(T) = {dT * 1e3:.4g} meV  谷：" + "、".join(parts))


def noise_lines(items, curves, p):
    """文字結果：每筆的雜訊估計，以及 Savitzky-Golay 平滑掉的量（判斷平滑點數有沒有過頭）。"""
    sg = "Savitzky" in str(p.get("method"))
    out = ["雜訊估計（σ = 逐點雜訊，二次差分；" + ("SG = 平滑去掉的 RMS；SG/σ 遠大於 1 → 平滑點數過頭，連訊號都抹掉）"
                                               if sg else "改用 Savitzky-Golay 時會一併列出平滑去掉多少）")]
    worst = 0.0
    for it, c in zip(items, curves):
        sigma, rms = noise_estimate(c.x.values, c.y.values, p["method"], p["window"], p["order"], p["merge"])
        if not np.isfinite(sigma):
            continue
        s, u = _si([sigma] + ([rms] if rms else []), c.y.unit)
        txt = f"  run {it.run_id:>4}  σ = {sigma / s:.3g} {u}"
        if rms is not None and sigma > 0:
            r = rms / sigma
            worst = max(worst, r)
            flag = "　← 可能過頭" if r > 1.6 else ("　（適中）" if r > 0.6 else "　（平滑很輕）")
            txt += f"　SG = {rms / s:.3g} {u}　SG/σ = {r:.2f}{flag}"
        out.append(txt)
    if worst > 1.6:
        out.append(f"→ 平滑點數 {int(p['window'])} 可能太大：試著改小（例如 {max(5, int(p['window']) // 2) | 1}）")
    return out
