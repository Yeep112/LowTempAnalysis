"""微分：I→V 為 dV/dI（Ω），V→I 為 dI/dV（S）；也可以畫倒數（例如 V→I 的 dV/dI）。"""
import numpy as np

from ..core.registry import P, Result, analysis, item_value
from ..core.measurement import si_scale, derivative_unit
from ._common import (LAYOUTS, METHODS, PREFIXES, SWEEP_MODES, SWEEP_TIP, D_ORDERS, D_ORDER_TIP, curves_of,
                      axis_scale, make_axes, finish, compute_derivative, derivative_label, deriv_unit, sweep_legs,
                      _join, plot_sweep, noise_estimate, pre_order, base_of, clean_sort)
from ..core.measurement import si_scale as _si

from .curve import ITEM_OFFSET, _offset_defaults  # noqa: E402  逐筆平移（與曲線相同）

DIRECTIONS = ["dY/dX（4 點 I→V 為 dV/dI、2 點 V→I 為 dI/dV、轉移曲線為 dI/dV_g）", "dX/dY（倒數）"]
_OLD_DIRECTIONS = {"dY/dX（I→V 為 dV/dI、V→I 為 dI/dV）": DIRECTIONS[0]}   # 舊版記住的值

# 給其他分析共用的參數
DERIV_PARAMS = [
    P("method", "微分方法", METHODS[0], METHODS),
    P("window", "平滑點數（SG）", 11, active=lambda p: "Savitzky" in str(p.get("method")),
      needs="微分方法選 Savitzky-Golay"),
    P("order", "多項式階數（SG）", 3, active=lambda p: "Savitzky" in str(p.get("method")),
      needs="微分方法選 Savitzky-Golay"),
    P("merge", "同一掃描值取平均", True),
    P("direction", "微分方向", DIRECTIONS[0], DIRECTIONS, renamed=_OLD_DIRECTIONS),
    P("d_order", "微分次數", D_ORDERS[0], D_ORDERS, tip=D_ORDER_TIP),
    P("ylog", "Y 軸用 log10", False),
    P("sweep", "去程 / 回程", SWEEP_MODES[0], SWEEP_MODES, tip=SWEEP_TIP),
]


def _order(p):
    return 2 if p.get("d_order") == D_ORDERS[1] else 1


def _inverse(p):
    return _OLD_DIRECTIONS.get(p["direction"], p["direction"]) == DIRECTIONS[1]


def _deriv(x, y, p, inverse, k=0):
    if k and not inverse:                       # lock-in 量到的 dV/dI：要一次微分 → 直接用；二次 → 只再微分一次
        need = _order(p) - k
        if need <= 0:
            return clean_sort(x, y, p["merge"])
        return compute_derivative(x, y, p["method"], p["window"], p["order"], p["merge"])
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


def derivative_legs(curves, p):
    """每條曲線的 (去程 x, 去程 d, 回程 x, 回程 d)：每一段分開微分（不把去程、回程平均在一起）。"""
    inverse = _inverse(p)
    mode = p.get("sweep", SWEEP_MODES[3])
    out = []
    for c in curves:
        x, y = c.x.values, c.y.values
        k = pre_order(c.y)
        if mode == SWEEP_MODES[3] or mode not in SWEEP_MODES:
            out.append((*_deriv(x, y, p, inverse, k), np.array([]), np.array([])))
            continue
        fwd, back = [], []
        for a, b, f in sweep_legs(x):
            if b - a < 3 or (f and mode == SWEEP_MODES[2]) or (not f and mode == SWEEP_MODES[1]):
                continue
            seg = _deriv(x[a:b], y[a:b], p, inverse, k)
            if len(seg[0]):
                (fwd if f else back).append(seg)
        out.append((*_join(fwd), *_join(back)))
    return out


def _no_leg(p):
    mode = p.get("sweep", SWEEP_MODES[3])
    if mode == SWEEP_MODES[2]:
        raise ValueError("選的資料沒有回程（只往一個方向掃）：「去程 / 回程」改選「兩者」或「只看去程」")
    if mode == SWEEP_MODES[1]:
        raise ValueError("選的資料沒有去程可以畫：「去程 / 回程」改選「兩者」")
    raise ValueError("資料點太少，沒辦法微分")


def derivatives(curves, p):
    """回傳 [(x SI, d SI)]（去程、回程接在一起，中間用 NaN 斷開）、軸標籤、縮放用的除數"""
    legs = derivative_legs(curves, p)
    out = [_join([(fx, fd)] + ([(bx, bd)] if len(bx) else [])) if len(fx) else (bx, bd)
           for fx, fd, bx, bd in legs]
    inverse = _inverse(p)
    n = _order(p)
    c0 = curves[0]
    num, den = (c0.x, c0.y) if inverse else (c0.y, c0.x)
    unit = deriv_unit(num.unit if inverse else base_of(num)[1], den.unit, n)
    if p["ylog"]:
        return out, derivative_label(c0, inverse, log=True, order=n), (None if n == 1 else "abs")
    parts = [d for _, d in out if len(d)]
    if not parts:
        _no_leg(p)
    allv = np.concatenate(parts)
    sd, u = si_scale(allv, unit)
    return out, derivative_label(c0, inverse, unit_text=u, order=n), sd


def transform(d, sd):
    """log 模式 sd=None：取 log10（負值與 0 去掉）"""
    if sd is None:
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.log10(np.where(d > 0, d, np.nan))
    if sd == "abs":                      # 二次微分有正負號：log 取絕對值
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.log10(np.where(np.abs(d) > 0, np.abs(d), np.nan))
    return d / sd


@analysis("1D", "微分 dV/dI · dI/dV", group="看資料", icon="∂", order=20, item_defaults=_offset_defaults, params=[
    P("xpre", "X 軸單位前綴", "自動", PREFIXES),
    P("layout", "排列", LAYOUTS[0], LAYOUTS),
    *DERIV_PARAMS,
    P("offset", "疊圖平移（Y 軸單位/條）", 0.0),
    ITEM_OFFSET,
], help="4 點（給 I 量 V）= dV/dI、2 點（給 V 量 I）= dI/dV、轉移曲線 = dI/dV_g；可以選二次微分。"
        "相鄰點差分 = notebook 做法；Savitzky-Golay = 先平滑再微分，雜訊較小。",
   titles={"4": "微分 dV/dI · d²V/dI²", "2": "微分 dI/dV · dI/dV_g（含二次微分）"})
def derivative(fig, items, p):
    curves = curves_of(items)
    sx, xl = axis_scale([c.x for c in curves], p["xpre"])
    ders, yl, sd = derivatives(curves, p)
    legs = derivative_legs(curves, p)
    overlay = p["layout"] == LAYOUTS[0]
    axes, used = make_axes(fig, len(items), p["layout"])
    rows, lines = [], []
    for k, (it, (x, d), (fx, fd, bx, bd), ax) in enumerate(zip(items, ders, legs, axes)):
        if ax is None or not len(x):
            continue
        off = item_value(p, "item_offset", it, k * p["offset"]) if overlay else 0.0
        plot_sweep(ax, fx / sx, transform(fd, sd) + off, bx / sx, transform(bd, sd) + off, it.color, it.label, lw=1.2)
        if not overlay:
            ax.set_title(it.label, fontsize=9)
        rows += [[it.run_id, it.T, a, b] for a, b in zip(x, d) if np.isfinite(a)]
        center = np.abs(x) <= 0.05 * np.nanmax(np.abs(x))
        zero = np.nanmedian(d[center]) if center.any() else np.nan
        k_max = int(np.nanargmax(d)) if np.isfinite(d).any() else 0
        lines.append(f"run {it.run_id:>4}  {it.label:<14} 零偏壓附近 {zero:.5g}   "
                     f"最大 {d[k_max]:.5g} @ {x[k_max] / sx:+.4g}   （SI 單位）")
    finish(used, xl, yl, overlay, len(items))
    nl = noise_lines(items, curves, p)
    lines += [""] + nl
    cards = []
    for ln in nl[1:2]:
        if "σ =" in ln:
            cards.append(("雜訊 σ", ln.split("σ =")[1].split("　")[0].strip()))
        if "SG/σ =" in ln:
            cards.append(("SG/σ", ln.split("SG/σ =")[1].split("　")[0].strip()))
    return Result(text="\n".join(lines), cards=cards, export={"derivative": (
        ["run_id", "T_K", "x (SI)", "derivative (SI)"], rows)})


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
