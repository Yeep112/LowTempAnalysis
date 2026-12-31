"""背景相減：用多項式（或很寬的平滑）當背景，扣掉之後看殘差（例如閘極掃描裡的振盪、小台階）。

notebook 的做法是 10 次多項式擬合原始資料、再相減；這裡可以選階數、範圍，也可以改用寬平滑。
"""
import numpy as np
from ..core.lazy import savgol_filter

from ..core import gapless as GL
from ..core.measurement import si_scale
from ..core.registry import P, Result, analysis, item_value
from ._common import curves_of, axis_scale, PREFIXES, shade_range, SPAN_HINT
from ..core import stacking

METHODS = ["多項式擬合", "寬平滑（Savitzky–Golay）"]
VIEWS = ["資料 + 背景 / 殘差 上下兩張", "只看殘差"]


def background_of(x, y, method, deg, window, lo=None, hi=None):
    """回傳和 x 一樣長的背景（範圍外用同一條多項式外插；寬平滑則整條都算）。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    ok = np.isfinite(x) & np.isfinite(y)
    if lo is not None:
        ok &= x >= lo
    if hi is not None:
        ok &= x <= hi
    if ok.sum() < 3:
        raise ValueError("範圍內的點太少，沒辦法算背景")
    if method == METHODS[1]:
        o = np.argsort(x)
        w = int(window) if int(window) > 3 else max(len(x) // 5, 5)
        w = w if w % 2 else w + 1
        w = min(w, len(x) - (0 if len(x) % 2 else 1))
        bg = np.empty_like(y)
        bg[o] = savgol_filter(np.where(np.isfinite(y[o]), y[o], np.nanmean(y)), w, 2)
        return bg
    deg = int(max(0, min(int(deg), ok.sum() - 1)))
    xm, xs = float(np.mean(x[ok])), float(np.std(x[ok]) or 1.0)          # 先標準化，高次多項式才不會數值不穩
    coef = np.polyfit((x[ok] - xm) / xs, y[ok], deg)
    return np.polyval(coef, (x - xm) / xs)


@analysis("1D", "背景相減（多項式 / 平滑）", group="前處理", icon="⊖", order=40, params=[
    P("bg_method", "背景", METHODS[0], METHODS),
    P("deg", "多項式階數", 10, tip="notebook 用 10；階數太高會把想看的結構也擬合掉，太低則背景扣不乾淨",
      active=lambda p: p.get("bg_method") == METHODS[0], needs="背景選「多項式擬合」"),
    P("bg_window", "寬平滑點數（0 = 自動，約 1/5 的點）", 0,
      active=lambda p: p.get("bg_method") == METHODS[1], needs="背景選「寬平滑」"),
    P("lo", "擬合範圍下限（X 軸顯示單位，空白 = 全部）", ""),
    P("hi", "擬合範圍上限（X 軸顯示單位，空白 = 全部）", ""),
    P("view", "顯示", VIEWS[0], VIEWS),
    P("xpre", "X 軸單位前綴", PREFIXES[0], PREFIXES),
    P("ypre", "Y 軸單位前綴", PREFIXES[0], PREFIXES),
    P("offset", "殘差疊圖平移（Y 軸單位/條）", 0.0),
    P("stack_auto", "疊圖平移是 0 時自動等距（剛好不重疊）", True),
    P("curve_offsets", "逐條平移（逗號分開；空白 = 等距；可以用通用設定的「✎ 逐條」編輯）", ""),
], help="用多項式或寬平滑當背景，扣掉後看殘差（例如閘極掃描的振盪）；取代 notebook 的 poly_fit + data_substraction。")
def background_subtract(fig, items, p):
    curves = curves_of(items)
    sx, xl = axis_scale([c.x for c in curves], p["xpre"])
    sy, yl = axis_scale([c.y for c in curves], p["ypre"])
    lo = float(p["lo"]) * sx if str(p["lo"]).strip() else None
    hi = float(p["hi"]) * sx if str(p["hi"]).strip() else None
    two = p["view"] == VIEWS[0]
    if two:
        ax_d, ax_r = fig.subplots(2, 1, sharex=True)
    else:
        ax_d, ax_r = None, fig.add_subplot(111)
    res_list, lines, rows = [], [], []
    for it, c in zip(items, curves):
        x, y = c.x.values, c.y.values
        bg = background_of(x, y, p["bg_method"], p["deg"], p["bg_window"], lo, hi)
        r = y - bg
        res_list.append((it, x, r))
        rows += [[it.run_id, it.T, a, b, cc, d] for a, b, cc, d in zip(x, y, bg, r) if np.isfinite(a)]
        if ax_d is not None:
            ax_d.plot(*GL.curve(it.run_id, x / sx, y / sy), color=it.color, lw=1.2, label=it.label)
            ax_d.plot(x / sx, bg / sy, "--", color=it.color, lw=1, gid="nohover", label=f"_{it.label} 背景")
    sr, u = si_scale(np.concatenate([r for _, _, r in res_list]) if res_list else [1.0], curves[0].y.unit) \
        if str(p["ypre"]) == PREFIXES[0] else (sy, yl[yl.rfind("(") + 1:-1] if yl.endswith(")") else "")      # 殘差常常比原本的訊號小很多：自己挑單位（v2.165.0）
    for it, _x, r in res_list:
        lines.append(f"run {it.run_id:>4}  {it.label:<14} 殘差 RMS = {float(np.sqrt(np.nanmean(r ** 2))) / sr:.4g} {u}")
    offs, step = stacking.stack([r / sr for _, _, r in res_list], 0.0, p["offset"], p.get("curve_offsets", ""),
                                p.get("stack_auto", False) and len(res_list) > 1)
    for (it, x, r), off in zip(res_list, offs):
        ax_r.plot(*GL.curve(it.run_id, x / sx, r / sr + off), color=it.color, lw=1.2, label=it.label)
    for ax in (ax_d, ax_r):
        if ax is not None and (lo is not None or hi is not None):
            shade_range(ax, lo if lo is not None else -np.inf, hi if hi is not None else np.inf, sx)
    if ax_d is not None:
        ax_d.set_ylabel(yl)
        ax_d.set_title("實線 = 資料、虛線 = 背景", fontsize=9)          # 用哪種背景看參數區：寫在標題裡窄視窗會被切掉
    ax_r.set_ylabel(f"{curves[0].y.sym} − 背景" + (" + shift" if any(offs) else "") + (f" ({u})" if u else ""))
    ax_r.set_xlabel(xl)
    if len(items) > 1:
        ax_r.legend(fontsize=8, loc="upper left", bbox_to_anchor=(1.01, 1), borderaxespad=0)
    hint = (f"殘差自動等距：每條 {step:g}；通用設定的「疊圖平移」或「✎ 逐條」可以調"
            if p.get("stack_auto") and not p["offset"] and step and len(items) > 1 else "")
    hint = SPAN_HINT.replace("左邊的圖", "上面的圖" if ax_d is not None else "圖") + ("　· " + hint if hint else "")
    return Result(text="\n".join(lines), hint=hint,
                  span=dict(ax=ax_d if ax_d is not None else ax_r, lo="lo", hi="hi", label="背景擬合範圍"),
                  curves=dict(key="curve_offsets", labels=[it.label for it, _, _ in res_list],
                              colors=[it.color for it, _, _ in res_list], offsets=offs,
                              step=step if not p["offset"] else p["offset"], base=0.0,
                              raws=[r / sy for _, _, r in res_list]),
                  export={"background": (["run_id", "T_K", "x", "y", "background", "residual"], rows)})
