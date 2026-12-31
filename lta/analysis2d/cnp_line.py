"""雙閘極（V_b × V_t）色圖上的電荷中性線（電阻最大的那條脊線）：找出原點（截距）與斜率。

  每一個 V_b 沿著 V_t 找電阻最大的位置（拋物線內插到格點之間），用穩健的直線擬合（去掉離群點）：
      V_t = a·V_b + b
  · 原點（截距）：V_b = 0 時 V_t0 = b（只用頂部閘極時的中性點）；V_t = 0 時 V_b0 = −b/a（只用底部閘極時的中性點）
  · 斜率：電荷中性線上 C_b·ΔV_b + C_t·ΔV_t = 0 → a = −C_b / C_t
    → 底部介電層已知（例如 SiO₂ 280 nm）時，可以反推頂部介電層的電容與厚度 d_t = ε₀ε_r,t / C_t（hBN 用轉移的、厚度不固定時很好用）
  脊線太陡（例如 |a| 很大）時自動改成沿著 V_b 找、再換回 V_t = a·V_b + b。
"""
from ..core.quiet import swallowed as _swallowed
import numpy as np

from ..core import gatecal as G
from ..core.measurement import plain, si_scale
from ..core.registry import P, Result, analysis
from ._common import cmap_param, RANGES, add_map, color_limits, to_float
from .dualgate import ZS, _both_gates, dual_data

FINDS = ["最大（電阻峰 = 電荷中性點）", "最小（電導 / 電流的谷）"]


def _grid(Vb, Vt, Z):
    """(N_slow, N_fast) 的三個陣列 → (vb 1D, vt 1D, Zg[i_b, i_t])，兩軸都由小到大。"""
    Vb, Vt, Z = (np.asarray(a, float) for a in (Vb, Vt, Z))
    if np.nanstd(Vb[:, 0]) >= np.nanstd(Vb[0, :]):       # V_b 是慢軸
        vb, vt, Zg = np.nanmean(Vb, axis=1), np.nanmean(Vt, axis=0), Z
    else:
        vb, vt, Zg = np.nanmean(Vb, axis=0), np.nanmean(Vt, axis=1), Z.T
    ob, ot = np.argsort(vb), np.argsort(vt)
    return vb[ob], vt[ot], Zg[ob][:, ot]


def _smooth_rows(Zg, w):
    w = int(w or 0)
    if w < 3 or Zg.shape[1] < w + 2:
        return Zg
    from scipy.signal import savgol_filter
    w += (w % 2 == 0)
    out = Zg.copy()
    for k in range(len(out)):
        row = out[k]
        ok = np.isfinite(row)
        if ok.sum() > w + 2:
            r = row.copy()
            r[~ok] = np.interp(np.flatnonzero(~ok), np.flatnonzero(ok), row[ok]) if (~ok).any() else r[~ok]
            out[k] = savgol_filter(r, w, 2)
            out[k][~ok] = np.nan
    return out


def _peaks(x, y, Zg, find_max=True, smooth=0, edge=2):
    """每一個 x（列）沿著 y 找極值 → (x, y_peak, 高度, 顯著程度)，峰在邊緣的去掉。"""
    S = _smooth_rows(Zg, smooth)
    sgn = 1.0 if find_max else -1.0
    A = sgn * S
    n = A.shape[1]
    out = []
    for k in range(A.shape[0]):
        row = A[k]
        if np.isfinite(row).sum() < 5:
            continue
        j = int(np.nanargmax(row))
        if j < edge or j > n - 1 - edge:
            continue
        yy = y[j]
        if 0 < j < n - 1 and np.isfinite(row[j - 1:j + 2]).all():      # 拋物線內插到格點之間
            c = np.polyfit(y[j - 1:j + 2] - y[j], row[j - 1:j + 2], 2)
            if c[0] < 0:
                yy = y[j] - c[1] / (2 * c[0])
                yy = float(np.clip(yy, y[j - 1], y[j + 1]))
        med = np.nanmedian(row)
        mad = 1.4826 * np.nanmedian(np.abs(row - med)) or np.nanstd(row) or 1.0
        out.append((x[k], yy, sgn * row[j], (row[j] - med) / mad))
    return np.array(out, float).reshape(-1, 4)


def _robust_line(x, y, w=None, n_iter=6, clip=3.0):
    """加權直線擬合，反覆去掉離群點（3 倍 MAD）。回傳 (a, b, da, db, used)。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    w = np.ones_like(x) if w is None else np.clip(np.asarray(w, float), 0.1, None)
    used = np.isfinite(x) & np.isfinite(y)
    a = b = np.nan
    cov = None
    for _ in range(n_iter):
        if used.sum() < 3:
            break
        try:
            (a, b), cov = np.polyfit(x[used], y[used], 1, w=np.sqrt(w[used]), cov="unscaled") \
                if used.sum() > 3 else (np.polyfit(x[used], y[used], 1, w=np.sqrt(w[used])), None)
        except (np.linalg.LinAlgError, ValueError):
            break
        r = y - (a * x + b)
        s = 1.4826 * np.median(np.abs(r[used] - np.median(r[used])))
        if not s > 0:
            break
        new = np.isfinite(r) & (np.abs(r) <= max(clip * s, 1e-9 * float(np.ptp(y[used]))))   # 剛好在一條線上：不要因為捨入誤差全部當離群
        if (new == used).all():
            break
        used = new
    da = db = np.nan
    if cov is not None and used.sum() > 3:
        r = y[used] - (a * x[used] + b)
        dof = max(used.sum() - 2, 1)
        chi = float(np.sum(w[used] * r ** 2) / dof)
        da, db = (float(np.sqrt(max(cov[i, i] * chi, 0))) for i in (0, 1))
    return float(a), float(b), da, db, used


def ridge_fit(Vb, Vt, Z, find_max=True, smooth=5, edge=2, lo=None, hi=None):
    """電荷中性線 V_t = a·V_b + b。回傳 dict(a, b, da, db, x, y, h, used, along, d0)；找不到 → None。
    lo / hi：只用 V_b 在這個範圍的點。d0：沿著脊線高度最低的位置（雙層石墨烯這類 D 會打開能隙的材料 ≈ D = 0），沒有 → None。"""
    vb, vt, Zg = _grid(Vb, Vt, Z)
    strong = 5.0                                                     # 峰要比那一條的雜訊（MAD）大這麼多倍才算
    pk_t = _peaks(vb, vt, Zg, find_max, smooth, edge)                # 每個 V_b 沿 V_t 找
    pk_b = _peaks(vt, vb, Zg.T, find_max, smooth, edge)              # 每個 V_t 沿 V_b 找
    pk_t = pk_t[pk_t[:, 3] >= strong] if len(pk_t) else pk_t
    pk_b = pk_b[pk_b[:, 3] >= strong][:, [1, 0, 2, 3]] if len(pk_b) else pk_b
    a0 = np.nan
    if len(pk_t) >= 3 and len(pk_t) >= len(pk_b):
        a0 = _robust_line(pk_t[:, 0], pk_t[:, 1])[0]
    elif len(pk_b) >= 3:
        a1 = _robust_line(pk_b[:, 1], pk_b[:, 0])[0]
        a0 = 1.0 / a1 if a1 else np.inf
    steep = not np.isfinite(a0) or abs(a0) * (np.ptp(vb) / max(np.ptp(vt), 1e-12)) > 1.0
    if steep and len(pk_b) >= 3:                                     # 脊線很陡：用每個 V_t 沿 V_b 找的點
        pk, along = pk_b, "b"
    else:
        pk, along = pk_t, "t"
    if len(pk) < 3:
        return None
    keep = np.ones(len(pk), bool)
    if lo is not None:
        keep &= pk[:, 0] >= lo
    if hi is not None:
        keep &= pk[:, 0] <= hi
    pk = pk[keep]
    if len(pk) < 3:
        return None
    if along == "t":
        a, b, da, db, used = _robust_line(pk[:, 0], pk[:, 1], pk[:, 3])
    else:                                                            # V_b = a'·V_t + b' → 換回 V_t = a·V_b + b
        a1, b1, da1, db1, used = _robust_line(pk[:, 1], pk[:, 0], pk[:, 3])
        if not a1:
            return None
        a, b = 1.0 / a1, -b1 / a1
        da = abs(da1 / a1 ** 2) if np.isfinite(da1) else np.nan
        db = abs(b) * np.hypot(db1 / b1 if b1 else 0, da1 / a1) if np.isfinite(db1) and np.isfinite(da1) else np.nan
    if not np.isfinite(a):
        return None
    d0 = None
    h = pk[:, 2]
    if used.sum() >= 9:                                              # 脊線高度最低處（D = 0 的候選）
        xs, hs = pk[used, 0], h[used]
        o = np.argsort(xs)
        xs, hs = xs[o], hs[o]
        k = max(3, len(hs) // 12) | 1
        hm = np.convolve(np.pad(hs, (k // 2, k // 2), mode="edge"), np.ones(k) / k, mode="valid")
        j = int(np.argmin(hm) if find_max else np.argmax(hm))
        edge_n = max(2, len(hm) // 10)
        depth = (np.max(hm) - np.min(hm)) / (np.median(np.abs(hm)) or 1.0)
        if edge_n <= j < len(hm) - edge_n and depth > 0.08:
            d0 = (float(xs[j]), float(a * xs[j] + b))
    return dict(a=a, b=b, da=da, db=db, x=pk[:, 0], y=pk[:, 1], h=h, w=pk[:, 3], used=used, along=along, d0=d0,
                vb=vb, vt=vt)


MODELS = ["直線", "二次曲線（彎曲）", "分段直線（兩段）"]
D0_METHODS = ["自動（R(D) 對稱 → 脊線最低 → 截距中點）", "R(D) 對稱", "脊線電阻最低", "兩截距中點"]


def _smooth_curve(x, h):
    o = np.argsort(x)
    x, h = np.asarray(x, float)[o], np.asarray(h, float)[o]
    k = max(3, len(h) // 15) | 1
    hm = np.convolve(np.pad(h, (k // 2, k // 2), mode="edge"), np.ones(k) / k, mode="valid")
    return x, hm


def symmetric_center(x, h, min_frac=0.25, n=160):
    """沿著中性線的高度 h(x)：找最對稱的中心 x0（比較 h(x0 + δ) 和 h(x0 − δ)，兩邊至少各有 min_frac 的範圍）。
    回傳 dict(x0, asym, var, ok)：asym = 不對稱的 RMS / 高度的標準差（越小越對稱），var = 高度變化 /中位數；
    高度幾乎是平的（單層石墨烯）或單調（沒有對稱中心）→ ok = False。點太少 → None。"""
    if len(x) < 6:
        return None
    if len(x) >= 12:
        xs, hm = _smooth_curve(x, h)
    else:                                                      # 點少（例如 R vs Vg 每筆一點）：不平滑
        o = np.argsort(x)
        xs, hm = np.asarray(x, float)[o], np.asarray(h, float)[o]
    span = xs[-1] - xs[0]
    if not span > 0:
        return None
    sd = float(np.std(hm)) or 1e-300
    best = None
    for x0 in np.linspace(xs[0] + min_frac * span, xs[-1] - min_frac * span, n):
        L = min(x0 - xs[0], xs[-1] - x0)
        d = np.linspace(0, L, 50)[1:]
        hp = np.interp(x0 + d, xs, hm)
        hn = np.interp(x0 - d, xs, hm)
        c = float(np.sqrt(np.mean((hp - hn) ** 2)))
        if best is None or c < best[1]:
            best = (float(x0), c)
    var = float((np.max(hm) - np.min(hm)) / (np.median(np.abs(hm)) or 1.0))
    asym = best[1] / sd
    return dict(x0=best[0], asym=asym, var=var, ok=bool(var > 0.06 and asym < 0.45))


def _robust_poly(x, y, w, deg, used, n_iter=6, clip=3.0):
    used = used.copy()
    c = None
    for _ in range(n_iter):
        if used.sum() <= deg + 2:
            break
        c = np.polyfit(x[used], y[used], deg, w=np.sqrt(w[used]))
        r = y - np.polyval(c, x)
        s_ = 1.4826 * np.median(np.abs(r[used] - np.median(r[used])))
        if not s_ > 0:
            break
        new = np.isfinite(r) & (np.abs(r) <= clip * s_)
        if (new == used).all():
            break
        used = new
    return c, used


def _hinge(x, y, w, used, n_cand=60):
    """兩段直線（連續）：y = c0 + c1·x + c2·max(0, x − x_b)，掃描轉折點 x_b 找最小殘差。"""
    xs = x[used]
    best = None
    for xb in np.quantile(xs, np.linspace(0.15, 0.85, n_cand)):
        A = np.column_stack([np.ones_like(x), x, np.maximum(0, x - xb)])
        ww = np.sqrt(w[used])
        c, *_ = np.linalg.lstsq(A[used] * ww[:, None], y[used] * ww, rcond=None)
        sse = float(np.sum(w[used] * (A[used] @ c - y[used]) ** 2))
        if best is None or sse < best[0]:
            best = (sse, float(xb), c)
    return best


def fit_model(f, kind):
    """中性線的形狀：直線、二次曲線、兩段直線。回傳 dict(kind, fn, dfn, used, text, xb, coef)。"""
    x, y = np.asarray(f["x"], float), np.asarray(f["y"], float)
    w = np.clip(np.asarray(f.get("w", np.ones_like(x)), float), 0.1, None)
    used = np.isfinite(x) & np.isfinite(y)                     # 彎曲時直線擬合會把兩端當離群：從全部重新開始
    if used.sum() > 20:                                        # 但先去掉離直線非常遠的雜點（峰找錯）
        r = y - (f["a"] * x + f["b"])
        s0 = 1.4826 * np.median(np.abs(r[f["used"]] - np.median(r[f["used"]])))
        if s0 > 0:
            used &= np.abs(r) <= max(25 * s0, 0.25 * np.ptp(y[used]))
    a, b = f["a"], f["b"]
    if kind == MODELS[1] and used.sum() >= 6:
        c, used = _robust_poly(x, y, w, 2, used)
        if c is not None:
            return dict(kind=kind, fn=lambda v, c=c: np.polyval(c, v), dfn=lambda v, c=c: 2 * c[0] * np.asarray(v) + c[1],
                        used=used, xb=None, coef=c,
                        text=f"V_t = {c[0]:.4g}·V_b² {c[1]:+.4g}·V_b {c[2]:+.4g} V（局部斜率 = {2 * c[0]:.4g}·V_b {c[1]:+.4g}）")
    if kind == MODELS[2] and used.sum() >= 8:
        best = _hinge(x, y, w, used)
        if best is not None:
            for _ in range(3):                                     # 用兩段的殘差再去掉離群點
                _sse, xb, c = best
                r = y - (c[0] + c[1] * x + c[2] * np.maximum(0, x - xb))
                s_ = 1.4826 * np.median(np.abs(r[used] - np.median(r[used])))
                new = np.isfinite(r) & (np.abs(r) <= 3 * s_) if s_ > 0 else used
                if (new == used).all():
                    break
                used = new
                best = _hinge(x, y, w, used)
            _sse, xb, c = best
            fn = (lambda v, c=c, xb=xb: c[0] + c[1] * np.asarray(v, float) + c[2] * np.maximum(0, np.asarray(v, float) - xb))
            dfn = (lambda v, c=c, xb=xb: c[1] + c[2] * (np.asarray(v, float) > xb))
            return dict(kind=kind, fn=fn, dfn=dfn, used=used, xb=xb, coef=c,
                        text=f"兩段直線：V_b < {xb:+.4g} V 斜率 {c[1]:.4g}、V_b > {xb:+.4g} V 斜率 {c[1] + c[2]:.4g}"
                             f"（轉折點 V_b = {xb:+.4g} V、V_t = {c[0] + c[1] * xb:+.4g} V）")
    return dict(kind=MODELS[0], fn=lambda v: a * np.asarray(v, float) + b, dfn=lambda v: a + 0 * np.asarray(v, float),
                used=f["used"], xb=None, coef=(a, b), text=f"V_t = {a:.5g}·V_b {b:+.5g} V")


def model_roots(mdl, xr):
    """中性線和 V_t = 0 的交點（V_b0）：資料範圍內最近中間的那個；沒有 → 直線外插。"""
    xs = np.linspace(xr[0] - 0.5 * (xr[1] - xr[0]), xr[1] + 0.5 * (xr[1] - xr[0]), 4001)
    ys = mdl["fn"](xs)
    idx = np.flatnonzero(np.sign(ys[:-1]) * np.sign(ys[1:]) <= 0)
    if not len(idx):
        return np.nan
    cands = [xs[i] - ys[i] * (xs[i + 1] - xs[i]) / (ys[i + 1] - ys[i]) if ys[i + 1] != ys[i] else xs[i] for i in idx]
    mid = 0.5 * (xr[0] + xr[1])
    return float(min(cands, key=lambda v: abs(v - mid)))


def local_slopes(x, y, k=None):
    """脊線上的點直接算局部斜率（每 k 點做一次直線擬合，視窗之間有重疊）。
    回傳 (x 中心, 斜率, 斜率的標準誤)；標準誤 = √(殘差變異 / Σ(x − x̄)²)。"""
    o = np.argsort(x)
    x, y = np.asarray(x, float)[o], np.asarray(y, float)[o]
    k = int(k or max(5, len(x) // 10))
    if len(x) < k + 2:
        return np.array([]), np.array([]), np.array([])
    cx, sl, se = [], [], []
    for i in range(0, len(x) - k + 1, max(1, k // 3)):
        xx, yy = x[i:i + k], y[i:i + k]
        sxx = float(np.sum((xx - xx.mean()) ** 2))
        if sxx > 0:
            c = np.polyfit(xx, yy, 1)
            r = yy - np.polyval(c, xx)
            cx.append(float(np.mean(xx)))
            sl.append(float(c[0]))
            se.append(float(np.sqrt(np.sum(r ** 2) / max(k - 2, 1) / sxx)))
    return np.array(cx), np.array(sl), np.array(se)


def curvature_test(f, mdl):
    """彎曲是真的還是雜訊：同一批點比較直線和模型的殘差（F 檢定）。回傳 dict(F, p, n, extra) 或 None（直線、點太少）。"""
    if mdl["kind"] == MODELS[0]:
        return None
    x, y = np.asarray(f["x"], float), np.asarray(f["y"], float)
    w = np.clip(np.asarray(f.get("w", np.ones_like(x)), float), 0.1, None)
    u = mdl["used"] & np.isfinite(x) & np.isfinite(y)
    extra = 1 if mdl["kind"] == MODELS[1] else 2                 # 二次：多 1 個參數；兩段：斜率差 + 轉折點
    n = int(u.sum())
    if n < 3 + extra + 2:
        return None
    c = np.polyfit(x[u], y[u], 1, w=np.sqrt(w[u]))
    sse1 = float(np.sum(w[u] * (y[u] - np.polyval(c, x[u])) ** 2))
    sse2 = float(np.sum(w[u] * (y[u] - mdl["fn"](x[u])) ** 2))
    dof = n - 2 - extra
    if not (sse2 > 0 and dof > 0):
        return None
    F = max((sse1 - sse2) / extra / (sse2 / dof), 0.0)
    try:
        from scipy.stats import f as fdist
        pval = float(fdist.sf(F, extra, dof))
    except Exception:
        pval = float("nan")
    return dict(F=F, p=pval, n=n, extra=extra)


def thickness_from_slope(a, cal_b, eps_t):
    """a = −C_b/C_t → (C_t [F/m²], d_t [nm])；a 不是負的 → (nan, nan)。"""
    if not (np.isfinite(a) and a < 0):
        return np.nan, np.nan
    Ct = G.capacitance(cal_b) / (-a)
    return Ct, G.EPS0 * float(eps_t) / Ct * 1e9


@analysis("2D", "雙閘極：電荷中性線的原點與斜率", group="閘極", icon="↘", order=225, multi=True,
          conditions=("dualgate",), requires=_both_gates, params=[
    P("find", "找", FINDS[0], FINDS, tip="施加電流量電壓（4 點）時電荷中性點是電阻最大；施加電壓量電流（2 點）時是電流最小"),
    P("z", "顏色", ZS[1], ZS, tip="定電流量電壓時（名稱裡有 I=4e-8），除以電流就是電阻；找脊線的位置不受影響"),
    P("smooth", "找峰前沿著掃描平滑（點數，0 = 不平滑）", 5, raw=0, tag="平滑 {v}", tip="雜訊大、脊線上的點亂跳時加大（5–15）"),
    P("edge", "峰太靠近掃描邊緣就不用（點數）", 2, tip="脊線跑出掃描範圍的那幾條會把峰卡在邊緣"),
    P("lo", "只用 V_b ≥（V，空白 = 全部）", "", tip="Shift + 拖曳色圖也可以選範圍"),
    P("hi", "只用 V_b ≤（V，空白 = 全部）", ""),
    P("model", "中性線的形狀", MODELS[0], MODELS,
      tip="直線 = 電容不變（一般情況）；二次曲線、分段直線：脊線彎曲時（量子電容、層間耦合、閘極漏電…），"
          "右邊會多畫「局部斜率 vs V_b」。厚度反推一律用整體的直線斜率，局部斜率看變化"),
    P("d0_method", "D = 0 點怎麼找（自動時）", D0_METHODS[0], D0_METHODS,
      tip="R(D) 對稱：沿著中性線的電阻對 D 應該左右對稱，找最對稱的中心；脊線電阻最低：雙層石墨烯這類 D 會打開能隙的材料；"
          "兩截距中點：假設沒有內建的位移場。自動 = 依序試，前一種不可靠（高度太平或不對稱）就用下一種"),
    P("d0_vb", "D = 0 點的 V_b（V；空白 = 自動）", "",
      tip="在色圖上拖曳綠色星號（只能沿著中性線移動）也會改這裡；例如用霍爾或其他量測判斷 D = 0 的位置。"
          "有填就不用上面的自動方法"),
    P("slope_panel", "形狀不是直線時，右邊畫「局部斜率 vs V_b」", True,
      active=lambda p: p.get("model", MODELS[0]) != MODELS[0], needs="中性線的形狀選二次曲線或分段直線",
      tip="黑線 = 模型的斜率、點 = 脊線上每幾點直接擬合的斜率；斜率 = −C_b/C_t，變化代表有效電容在變"),
    P("nd", "右下畫 n–D 預覽（拖曳星號時跟著動）", True,
      tip="用斜率反推的 C_t 和星號當 D = 0 點換算的 n–D 色圖；n = 0 線一定對準脊線，拖曳星號只會上下平移 D"),
    P("aux_cross", "畫 V_b = 0、V_t = 0 的十字線", False, aux=True, shared=True, tip="黑色十字：看電荷中性線離原點（0, 0）多遠"),
    P("height", "右邊畫「脊線高度 vs V_b」（找 D = 0：雙層石墨烯這類的電阻最低處）", True,
      tip="沿著電荷中性線的電阻：位移場會打開能隙的材料（雙層石墨烯等），電阻最低的地方大約是 D = 0"),
    P("range", "色階範圍", RANGES[0], RANGES),
    P("vmin", "手動下限", 0.0, active=lambda p: p.get("range") == RANGES[2], needs="色階範圍選「手動」"),
    P("vmax", "手動上限", 1.0, active=lambda p: p.get("range") == RANGES[2], needs="色階範圍選「手動」"),
    cmap_param("magma"),
], help="V_b × V_t 色圖上電阻最大的那條線（電荷中性線）：自動找每一點、穩健直線擬合，給出原點（截距）與斜率；"
        "斜率 = −C_b/C_t，可以反推頂部介電層（例如 hBN）的厚度，一鍵填進「⚡ 閘極換算」。"
        "選好幾筆（例如 BG 分段掃的）會自動合併成一張圖再找。")
def cnp_line(fig, items, p):
    mode = p.get("z", ZS[1])
    dd = dual_data(items, mode)
    Vb_ax, Vt_ax, Z, zname, zunit, notes = dd["Vb_ax"], dd["Vt_ax"], dd["Z"], dd["zname"], dd["zunit"], dd["notes"]
    tag = dd["label"]
    cal_b, cal_t = G.get(Vb_ax.name), G.get(Vt_ax.name)
    if mode == ZS[2]:
        with np.errstate(divide="ignore", invalid="ignore"):
            Zc = np.log10(np.where(np.abs(Z) > 0, np.abs(Z), np.nan))
        zlabel = f"log₁₀|{plain(zname)}| [{zunit}]"
    else:
        pz, uz = si_scale(Z, zunit)
        Zc = Z / pz
        zlabel = f"{zname} ({uz})"
    find_max = p.get("find", FINDS[0]) == FINDS[0]
    lo, hi = to_float(p.get("lo")), to_float(p.get("hi"))
    X, Y = Vb_ax.values, Vt_ax.values
    f = ridge_fit(X, Y, Z, find_max, int(p.get("smooth") or 0), int(p.get("edge") or 0), lo, hi)
    kind = p.get("model", MODELS[0])
    dead = idle_gate(f) if f is not None else ""
    right = []
    if p.get("height", True) and not dead:
        right.append("h")
    if f is not None and kind != MODELS[0] and p.get("slope_panel", True) and not dead:
        right.append("s")
    if f is not None and p.get("nd", True) and not dead:
        right.append("n")
    axr = {}
    if right:
        gs = fig.add_gridspec(len(right), 2, width_ratios=[1.5, 1])
        ax = fig.add_subplot(gs[:, 0])
        for k_, key in enumerate(right):
            axr[key] = fig.add_subplot(gs[k_, 1])
    else:
        ax = fig.add_subplot(111)
    axh, axs, axn = axr.get("h"), axr.get("s"), axr.get("n")
    vl = color_limits(Zc, p["range"], p["vmin"], p["vmax"])
    add_map(fig, ax, X, Y, Zc, p["cmap"], vl, zlabel)
    lb, lt = G.gate_labels(Vb_ax, Vt_ax)
    ax.set_xlabel(f"{lb} (V)")
    ax.set_ylabel(f"{lt} (V)")
    xr = (np.nanmin(X), np.nanmax(X))
    yr = (np.nanmin(Y), np.nanmax(Y))
    if p.get("aux_cross", False):
        ax.axvline(0, color="black", lw=1.6, gid="nohover")
        ax.axhline(0, color="black", lw=1.6, gid="nohover")
    span = dict(ax=ax, lo="lo", hi="hi", label="擬合用的 V_b 範圍")
    if f is None:
        ax.set_title(f"{tag}：找不到脊線", fontsize=9)
        return Result(text="\n".join(["找不到電荷中性線：每一條掃描的峰都在邊緣或點太少（試試「找」改成最小、或把平滑加大）"]
                                     + notes), span=span)
    if dead:
        ax.set_xlim(*xr)
        ax.set_ylim(*yr)
        return _one_gate(ax, f, dead, (Vb_ax.name, Vt_ax.name), (lb, lt), tag, notes, span, find_max)
    a, b = f["a"], f["b"]
    mdl = fit_model(f, kind)
    fn, dfn = mdl["fn"], mdl["dfn"]
    u = mdl["used"]
    ax.plot(f["x"][u], f["y"][u], ".", color="white", ms=3, label="脊線上的點", gid="nohover")
    if (~u).any():
        ax.plot(f["x"][~u], f["y"][~u], "x", color="0.6", ms=4, label="離群（沒用）", gid="nohover")
    xx = np.linspace(*xr, 300)
    yy = fn(xx)
    inside = (yy >= yr[0]) & (yy <= yr[1])
    lab_fit = f"V_t = {a:.4g}·V_b {b:+.4g} V" if mdl["kind"] == MODELS[0] else f"{mdl['kind'].split('（')[0]}擬合"
    ax.plot(xx[inside], yy[inside], "-", color="yellow", lw=2.2, label=lab_fit)
    if mdl["kind"] != MODELS[0]:
        ya = a * xx + b
        ins = (ya >= yr[0]) & (ya <= yr[1])
        ax.plot(xx[ins], ya[ins], ":", color="yellow", lw=1.0, gid="nohover", label="直線（比較用）")
    if mdl.get("xb") is not None:
        ax.plot([mdl["xb"]], [float(fn(mdl["xb"]))], "D", color="orange", mec="k", ms=6, gid="nohover", label="轉折點")
    b = float(fn(0.0))                                       # 原點：模型在 V_b = 0、V_t = 0 的位置
    vb0 = model_roots(mdl, xr) if mdl["kind"] != MODELS[0] else (-f["b"] / a if a else np.nan)
    ax.plot([0], [b], "o", color="cyan", mec="k", ms=7, gid="nohover")
    if np.isfinite(vb0) and xr[0] <= vb0 <= xr[1]:
        ax.plot([vb0], [0], "o", color="cyan", mec="k", ms=7, gid="nohover")
    # D = 0 點：填的（或拖曳的）→ 選的方法（自動 = R(D) 對稱 → 脊線最低 → 兩截距中點）
    d0_user = to_float(p.get("d0_vb"))
    meth = p.get("d0_method", D0_METHODS[0])
    sym = symmetric_center(f["x"][u], f["h"][u]) if u.sum() >= 12 else None
    mid = (vb0 / 2, b / 2) if np.isfinite(vb0) else (0.0, b)
    if d0_user is not None:
        xd, d0_src = d0_user, "手動（拖曳星號或填的）"
    elif meth == D0_METHODS[1] and sym is not None:
        xd, d0_src = sym["x0"], "R(D) 對稱"
    elif meth == D0_METHODS[2] and f["d0"] is not None:
        xd, d0_src = f["d0"][0], "脊線高度最低"
    elif meth == D0_METHODS[3]:
        xd, d0_src = mid[0], "兩截距中點"
    elif meth == D0_METHODS[0] and sym is not None and sym["ok"]:
        xd, d0_src = sym["x0"], "R(D) 對稱"
    elif meth == D0_METHODS[0] and f["d0"] is not None:
        xd, d0_src = f["d0"][0], "脊線高度最低"
    else:
        xd, d0_src = mid[0], "兩截距中點" + ("" if meth in (D0_METHODS[0], D0_METHODS[3]) else "（選的方法找不到）")
    yd = float(fn(xd))                                       # D = 0 點一定在中性線上
    star, = ax.plot([xd], [yd], "*", color="lime", mec="k", ms=14, gid="nohover", label="D = 0（可以拖曳）")
    if lo is not None or hi is not None:
        ax.axvspan(lo if lo is not None else xr[0], hi if hi is not None else xr[1], color="#3b82f6", alpha=0.08,
                   lw=0, gid="nohover", zorder=0)
    ax.set_xlim(*xr)
    ax.set_ylim(*yr)
    ax.legend(fontsize=7, loc="lower left", framealpha=0.75)        # 中性線通常從左上到右下：左下角比較空
    ax.set_title(f"{tag}：電荷中性線", fontsize=9)
    if axh is not None:
        o = np.argsort(f["x"][u])
        hs, hu = si_scale(f["h"][u], zunit if mode != ZS[2] else "")
        axh.plot(f["x"][u][o], f["h"][u][o] / hs, "o-", ms=3, lw=1, label="脊線高度")
        if d0_src.startswith("R(D)") and sym is not None:                 # 以 D = 0 為中心鏡射：對稱就重疊
            xs_, hm_ = _smooth_curve(f["x"][u], f["h"][u])
            xm_ = 2 * xd - xs_
            ok_ = (xm_ >= xs_[0]) & (xm_ <= xs_[-1])                       # 只畫資料範圍內，不撐大座標
            axh.plot(xm_[ok_], hm_[ok_] / hs, "--", color="0.45", lw=1, gid="nohover", label="以 D = 0 鏡射")
            axh.legend(fontsize=7)
        dline = axh.axvline(xd, color="green", ls="--", lw=1, gid="nohover")
        axh.set_xlabel(f"{lb} (V)")
        axh.set_ylabel(f"脊線高度 {plain(zname)} ({hu})" if hu else "脊線高度")
        axh.set_title("沿著電荷中性線的高度", fontsize=8 if len(right) > 2 else 9)
    else:
        dline = None
    if axs is not None:
        cx, sl, se = local_slopes(f["x"][u], f["y"][u])
        if len(cx):
            axs.errorbar(cx, sl, yerr=se, fmt="o", ms=3, color="C0", ecolor="C0", elinewidth=0.8, capsize=2,
                         label="脊線上的點（局部擬合 ± 1σ）")
        xs2 = np.linspace(np.nanmin(f["x"][u]), np.nanmax(f["x"][u]), 300)
        axs.plot(xs2, dfn(xs2), "-", color="0.15", lw=1.4, label=f"{mdl['kind'].split('（')[0]}模型")
        axs.axhline(a, color="0.6", ls=":", lw=1, gid="nohover", label=f"整體直線 {a:.4g}")
        axs.set_xlabel(f"{lb} (V)")
        axs.set_ylabel("局部斜率 dV_t/dV_b")
        axs.set_title("局部斜率（= −C_b/C_t）", fontsize=8 if len(right) > 2 else 9)
        axs.legend(fontsize=7)
    Ct, dt = thickness_from_slope(a, cal_b, cal_t["eps_r"])
    Cb = G.capacitance(cal_b)
    exp_a = -Cb / G.capacitance(cal_t)
    cal_t_eff = dict(cal_t, d_nm=dt) if np.isfinite(dt) else cal_t
    Ct_eff = G.capacitance(cal_t_eff)
    mesh = None
    if axn is not None:
        n, D = G.dual(X, Y, cal_b, cal_t_eff, (xd, yd))
        mesh = add_map(fig, axn, n / 1e16, D / 1e9, Zc, p["cmap"], vl, zlabel)
        axn.axhline(0, color="white", lw=0.8, ls="--", gid="nohover")
        axn.axvline(0, color="cyan", lw=0.8, ls="--", gid="nohover")
        axn.set_xlabel("$n$ ($10^{12}$ cm$^{-2}$)")
        axn.set_ylabel("$D$ (V/nm)")
        axn.set_title("n–D 預覽（C_t 用斜率、D = 0 = 星號）", fontsize=8 if len(right) > 2 else 9)
    lines = [f"{tag}：電荷中性線（{'電阻最大' if find_max else '最小'}）每個 "
             f"{'V_b 沿 V_t' if f['along'] == 't' else 'V_t 沿 V_b'} 找，{int(u.sum())} 點擬合（{int((~u).sum())} 點離群）",
             f"　整體直線 V_t = a·V_b + b：a = {a:.5g}" + (f" ± {f['da']:.2g}" if np.isfinite(f["da"]) else "")
             + f"，b = {f['b']:+.5g}" + (f" ± {f['db']:.2g}" if np.isfinite(f["db"]) else "") + " V"]
    ct = curvature_test(f, mdl)
    if mdl["kind"] != MODELS[0]:
        sl_all = dfn(np.linspace(np.nanmin(f["x"][u]), np.nanmax(f["x"][u]), 200))
        lines += [f"　{mdl['kind']}：{mdl['text']}",
                  f"　局部斜率 {np.nanmin(sl_all):.4g} ~ {np.nanmax(sl_all):.4g}（V_b = 0 時 {float(dfn(0.0)):.4g}、"
                  f"D = 0 點 {float(dfn(xd)):.4g}）→ C_t/C_b = −1/斜率 在 {-1 / np.nanmin(sl_all):.4g} ~ "
                  f"{-1 / np.nanmax(sl_all):.4g} 之間變化" if np.nanmax(sl_all) < 0 else
                  f"　局部斜率 {np.nanmin(sl_all):.4g} ~ {np.nanmax(sl_all):.4g}（有正有負：中性線轉彎了）"]
        if ct is not None:
            verdict = ("彎曲是真的（p < 0.01）" if ct["p"] < 0.01 else "可能有彎曲（0.01 ≤ p < 0.05）" if ct["p"] < 0.05
                       else "和直線分不出來，彎曲可能只是雜訊（p ≥ 0.05）") if np.isfinite(ct["p"]) else ""
            lines.append(f"　彎曲檢定（同一批 {ct['n']} 點，直線 vs {mdl['kind'].split('（')[0]}，F 檢定）：F = {ct['F']:.3g}、"
                         f"p = {ct['p']:.2g} → {verdict}"
                         + ("（轉折點是挑最好的，p 值偏樂觀，p 接近 0.01 時保守看）" if ct["extra"] == 2 else "")
                         + "；局部斜率的誤差棒 = 每段擬合的 ±1σ（相鄰段有重疊、不完全獨立）")
    lines += [
             f"原點（截距，{'模型' if mdl['kind'] != MODELS[0] else '直線'}）：V_b = 0 → V_t0 = {b:+.4g} V（只用頂部閘極時的中性點）；"
             f"V_t = 0 → V_b0 = {'−b/a = ' if mdl['kind'] == MODELS[0] else ''}{vb0:+.4g} V（只用底部閘極時的中性點）",
             "斜率的意義：中性線上 C_b·ΔV_b + C_t·ΔV_t = 0 → a = −C_b / C_t"]
    lines += ["　底部介電層：" + t.strip() for t in G.formula_lines(Vb_ax.name, cal_b)[:2]]
    if np.isfinite(dt):
        lines += [f"　→ C_t = C_b / (−a) = {Cb:.4g} / {-a:.4g} = {Ct:.4g} F/m²（{Ct * 1e5:.4g} nF/cm²），C_t/C_b = {Ct / Cb:.4g}",
                  f"　→ 頂部介電層（{cal_t.get('material') or '自訂'}，ε_r = {cal_t['eps_r']:g}）厚度 d_t = ε₀ε_r / C_t "
                  f"= 8.854×10⁻¹² × {cal_t['eps_r']:g} / {Ct:.4g} = {dt:.4g} nm"]
    else:
        lines.append("　斜率不是負的：兩個閘極的極性設定可能相反，沒辦法反推厚度")
    lines.append(f"目前「⚡ 閘極換算」的頂部 {Vt_ax.name}：{G.short(Vt_ax.name, cal_t)}、d = {cal_t['d_nm']:g} nm "
                 f"→ 預期斜率 −C_b/C_t = {exp_a:.4g}（量到的 {a:.4g}，差 {100 * (a / exp_a - 1):+.1f}%）")
    if d0_src == "R(D) 對稱" and sym is not None:
        lines.append(f"D = 0 點（R(D) 對稱）：沿著中性線的電阻以 V_b = {xd:+.4g} V 為中心最對稱"
                     f"（不對稱程度 {sym['asym']:.2f}、高度變化 {100 * sym['var']:.0f}%；右上灰色虛線 = 鏡射後的曲線）"
                     + ("" if sym["ok"] else "　⚠ 對稱性不明顯，結果僅供參考"))
    elif d0_src == "脊線高度最低":
        lines.append(f"D = 0 點：脊線高度最低在 V_b = {xd:+.4g} V、V_t = {yd:+.4g} V（雙層石墨烯這類位移場會打開能隙的材料，"
                     "電阻最低的地方就是 D = 0）")
    elif d0_src.startswith("兩截距中點"):
        lines.append(f"D = 0 點（假設沒有內建的位移場，C_b·V_b = C_t·V_t）：中性線上兩個截距的中點 "
                     f"V_b = V_b0/2 = {xd:+.4g} V、V_t = {yd:+.4g} V" + (d0_src[5:] or ""))
    else:
        lines.append(f"D = 0 點（手動）：V_b = {xd:+.4g} V、中性線上的 V_t = {yd:+.4g} V（拖曳星號或改「D = 0 點的 V_b」）")
    lines.append("「n–D 自動校正」會：頂部厚度用斜率反推的值（C_t/C_b 對上）、各閘極的 V₀ = 截距（單閘極用）、"
                 "雙閘極 n–D 的中性點 = D = 0 點 → n–D 色圖的 n = 0 線就正好落在這條脊線上")
    lines += notes
    cards = [("斜率", f"{a:.4g}"), ("V_t0", f"{b:+.4g} V"), ("V_b0", f"{vb0:+.4g} V")]
    if np.isfinite(dt):
        cards.append((f"{cal_t.get('material') or '頂部'} 厚度", f"{dt:.4g} nm"))
    cards.append(("D = 0", f"({xd:+.3g}, {yd:+.3g}) V"))
    actions = []
    src = f"{tag} 中性線擬合（D = 0：{d0_src}）"
    top_kw = {"d_nm": round(dt, 2)} if np.isfinite(dt) else {}
    actions.append(("n–D 自動校正",
                    lambda app, nb=Vb_ax.name, nt=Vt_ax.name, kw=top_kw, v1=round(vb0, 4), v2=round(b, 4),
                    d=(round(xd, 4), round(yd, 4)), s=src:
                    app.calibrate_gates({nb: {"V0": v1}, nt: dict(kw, V0=v2)}, dual=(nb, nt, d[0], d[1], s), src=s)))
    if np.isfinite(dt):
        actions.append((f"只改厚度 {dt:.3g} nm",
                        lambda app, n=Vt_ax.name, d=round(dt, 2), s=f"{tag} 中性線斜率反推":
                        app.calibrate_gates({n: {"d_nm": d}}, src=s)))
    on_click = _drag_d0(ax, star, fn, xr, Cb, Ct_eff, (xd, yd), mesh, axn, dline, Vb_ax.name, Vt_ax.name, tag)
    rows = [[x, y, h, int(k)] for x, y, h, k in zip(f["x"], f["y"], f["h"], u)]
    export_x = {}
    if mdl["kind"] != MODELS[0]:
        cx, sl, se = local_slopes(f["x"][u], f["y"][u])
        export_x["cnp_local_slope"] = ([f"{Vb_ax.name} (V)", "local slope", "slope SE", "model slope"],
                                       [[c_, s_, e_, float(dfn(c_))] for c_, s_, e_ in zip(cx, sl, se)])
    return Result(text="\n".join(lines), cards=cards, span=span, actions=actions, on_click=on_click,
                  hint="拖曳綠色星號：沿著中性線移動 D = 0 點（右下 n–D 預覽跟著動）· Shift + 拖曳色圖：只用那一段 V_b 擬合",
                  export={"cnp_ridge": ([f"{Vb_ax.name} (V)", f"{Vt_ax.name} (V)", f"height ({zunit})", "used"], rows),
                          "cnp_line_fit": (["model", "slope", "d_slope", "Vt0 (V)", "Vb0 (V)", "Ct/Cb", "d_top (nm)",
                                            "D0_Vb (V)", "D0_Vt (V)", "D0_method"],
                                           [[mdl["kind"], a, f["da"], b, vb0, Ct / Cb if np.isfinite(Ct) else np.nan, dt,
                                             xd, yd, d0_src]]), **export_x})


def idle_gate(f):
    """中性線有沒有真的跟著兩支閘極走（v2.205.0）→ "t"（不隨頂部閘極動）、"b"（不隨底部閘極動）、""（兩支都有作用）。
    以前頂部閘極完全沒有作用時照樣擬合：斜率 23320、V_t0 = −70260 V、D = 0 在 −35100 V。
    看中性點在另一支閘極掃完整段時移了多少：不到一格半、或和 0 分不開（3σ）→ 沒有動。"""
    x, y, u = f["x"][f["used"]], f["y"][f["used"]], abs(f["a"])
    step = lambda v: float(np.median(np.abs(np.diff(np.unique(v))))) if np.unique(v).size > 1 else 0.0      # noqa: E731
    loose = np.isfinite(f["da"]) and f["da"] > u / 3                      # 斜率（或 1/斜率）和 0 分不開
    if f["along"] == "b":                                                 # 每個 V_t 找 V_b：V_b 移了多少 = V_t 範圍 / |a|
        return "t" if loose or np.ptp(y) / max(u, 1e-300) < 1.5 * step(f["vb"]) else ""
    return "b" if loose or np.ptp(x) * u < 1.5 * step(f["vt"]) else ""


def _one_gate(ax, f, side, names, labels, tag, notes, span, find_max):
    """只有一支閘極有作用：畫中性點的位置，不算斜率、厚度、D = 0（都沒有意義）。"""
    u = f["used"]
    at = float(np.median((f["x"] if side == "t" else f["y"])[u]))
    dead, live = (names[1], names[0]) if side == "t" else (names[0], names[1])
    moved = np.ptp(f["y"][u]) / max(abs(f["a"]), 1e-300) if side == "t" else np.ptp(f["x"][u]) * abs(f["a"])
    swept = f["y"][u] if side == "t" else f["x"][u]
    ax.plot(f["x"][u], f["y"][u], ".", color="white", ms=3, label="脊線上的點", gid="nohover")
    (ax.axvline if side == "t" else ax.axhline)(at, color="yellow", lw=2.2, label="中性點", gid="nohover")
    ax.legend(fontsize=7, loc="lower left", framealpha=0.75)
    ax.set_title(f"{tag}：中性點不隨 {labels[1] if side == 't' else labels[0]} 動", fontsize=9)
    lines = [f"{tag}：{dead} 從 {np.min(swept):.4g} 掃到 {np.max(swept):.4g} V，{'電阻最大' if find_max else '最小'}的地方只移了 {moved:.2g} V，和沒有動分不開",
             f"→ {dead} 沒有作用：接點沒有接到、漏電，或中間有一層導體把它擋住。斜率、厚度、D = 0 都算不出來，不給",
             f"有作用的只有 {live}：中性點在 {at:+.4g} V"] + notes
    export = {"cnp_ridge": ([f"{names[0]} (V)", f"{names[1]} (V)", "height", "used"], [[a, b, h, int(k)] for a, b, h, k in zip(f["x"], f["y"], f["h"], u)])}
    return Result(text="\n".join(lines), cards=[("中性線", "只有一支閘極有作用"), (f"中性點 {live}", f"{at:+.4g} V")], span=span, export=export)


def _drag_d0(ax, star, fn, xr, Cb, Ct, start, mesh, axn, dline, name_b, name_t, tag):
    """拖曳綠色星號：只能沿著中性線（擬合的模型 V_t = fn(V_b)）移動；右下 n–D 預覽跟著平移（直線時 n 不變、只有 D 平移）。
    放開 → 存成參數「D = 0 點的 V_b」（Ctrl+Z 可以復原）；閘極換算已經有這一對閘極的雙閘極中性點時一起更新。"""
    from matplotlib.transforms import Affine2D
    state = {"drag": False, "x": start[0]}
    base_tf = mesh.get_transform() if mesh is not None else None
    grid0 = getattr(mesh, "lta_grid", None) if mesh is not None else None

    def shift_of(x):
        dx = x - start[0]
        dy = float(fn(x)) - start[1]
        return ((Cb * dx + Ct * dy) / G.E / 1e16,                 # 新的 n = 舊的 n − shift_n（直線時是 0）
                (Cb * dx - Ct * dy) / (2 * G.EPS0) / 1e9)         # 新的 D = 舊的 D − shift_D

    def move(x, canvas):
        x = float(np.clip(x, *xr))
        state["x"] = x
        star.set_data([x], [float(fn(x))])
        if dline is not None:
            dline.set_xdata([x, x])
        if mesh is not None:
            sn, sd = shift_of(x)
            mesh.set_transform(Affine2D().translate(-sn, -sd) + base_tf)
            if grid0 is not None:
                g = list(grid0)
                g[0] = np.asarray(grid0[0]) - sn
                g[1] = np.asarray(grid0[1]) - sd
                mesh.lta_grid = tuple(g)
        canvas.draw_idle()

    def on_mouse(event):
        name = event.name
        if name == "button_press_event" and event.button == 1 and event.inaxes is ax:
            px, py = ax.transData.transform((state["x"], float(fn(state["x"]))))
            if np.hypot(px - event.x, py - event.y) <= 12:
                state["drag"] = True
            return
        if name == "motion_notify_event" and state["drag"] and event.inaxes is ax and event.xdata is not None:
            move(event.xdata, event.canvas)
            return
        if name == "button_release_event" and state["drag"]:
            state["drag"] = False
            x = state["x"]
            app = getattr(on_mouse, "app", None)
            if app is not None:
                d = (G.GATE_CAL.get("__dual__") or {})
                if d.get("b") == name_b and d.get("t") == name_t:          # 已經校正過：雙閘極中性點一起移過去
                    try:
                        app.calibrate_gates({}, dual=(name_b, name_t, round(x, 4), round(float(fn(x)), 4),
                                                      f"{tag} 拖曳 D = 0 點"), replot=False,
                                            src=f"{tag} 拖曳 D = 0 點")
                    except Exception:
                        _swallowed()
            req = getattr(on_mouse, "request_params", None)
            if req is not None:
                req({"d0_vb": f"{x:.4g}"}, f"D = 0 點移到 V_b = {x:.4g} V、V_t = {float(fn(x)):.4g} V（Ctrl+Z 復原）")

    on_mouse.full_events = True
    on_mouse.request_params = None
    on_mouse.app = None
    return on_mouse
