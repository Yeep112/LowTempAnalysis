"""雙閘極（V_b × V_t）色圖上的電荷中性線（電阻最大的那條脊線）：找出原點（截距）與斜率。

  每一個 V_b 沿著 V_t 找電阻最大的位置（拋物線內插到格點之間），用穩健的直線擬合（去掉離群點）：
      V_t = a·V_b + b
  · 原點（截距）：V_b = 0 時 V_t0 = b（只用頂部閘極時的中性點）；V_t = 0 時 V_b0 = −b/a（只用底部閘極時的中性點）
  · 斜率：電荷中性線上 C_b·ΔV_b + C_t·ΔV_t = 0 → a = −C_b / C_t
    → 底部介電層已知（例如 SiO₂ 280 nm）時，可以反推頂部介電層的電容與厚度 d_t = ε₀ε_r,t / C_t（hBN 用轉移的、厚度不固定時很好用）
  脊線太陡（例如 |a| 很大）時自動改成沿著 V_b 找、再換回 V_t = a·V_b + b。
"""
import numpy as np

from ..core import gatecal as G
from ..core.measurement import plain, si_scale
from ..core.registry import P, Result, analysis
from ._common import CMAPS, RANGES, add_map, color_limits, to_float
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
        new = np.isfinite(r) & (np.abs(r) <= clip * s)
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
    return dict(a=a, b=b, da=da, db=db, x=pk[:, 0], y=pk[:, 1], h=h, used=used, along=along, d0=d0,
                vb=vb, vt=vt)


def thickness_from_slope(a, cal_b, eps_t):
    """a = −C_b/C_t → (C_t [F/m²], d_t [nm])；a 不是負的 → (nan, nan)。"""
    if not (np.isfinite(a) and a < 0):
        return np.nan, np.nan
    Ct = G.capacitance(cal_b) / (-a)
    return Ct, G.EPS0 * float(eps_t) / Ct * 1e9


@analysis("2D", "雙閘極：電荷中性線的原點與斜率", group="進階 · 電場", icon="↘", order=225, multi=True,
          conditions=("dualgate",), requires=_both_gates, params=[
    P("find", "找", FINDS[0], FINDS, tip="施加電流量電壓（4 點）時電荷中性點是電阻最大；施加電壓量電流（2 點）時是電流最小"),
    P("z", "顏色", ZS[1], ZS, tip="定電流量電壓時（名稱裡有 I=4e-8），除以電流就是電阻；找脊線的位置不受影響"),
    P("smooth", "找峰前沿著掃描平滑（點數，0 = 不平滑）", 5, tip="雜訊大、脊線上的點亂跳時加大（5–15）"),
    P("edge", "峰太靠近掃描邊緣就不用（點數）", 2, tip="脊線跑出掃描範圍的那幾條會把峰卡在邊緣"),
    P("lo", "只用 V_b ≥（V，空白 = 全部）", "", tip="Shift + 拖曳色圖也可以選範圍"),
    P("hi", "只用 V_b ≤（V，空白 = 全部）", ""),
    P("d0_vb", "D = 0 點的 V_b（V；空白 = 自動）", "",
      tip="在色圖上拖曳綠色星號（只能沿著中性線移動）也會改這裡；例如用霍爾或其他量測判斷 D = 0 的位置。"
          "空白 = 自動：脊線電阻最低處（雙層石墨烯這類），沒有的話用兩個截距的中點"),
    P("nd", "右下畫 n–D 預覽（拖曳星號時跟著動）", True,
      tip="用斜率反推的 C_t 和星號當 D = 0 點換算的 n–D 色圖；n = 0 線一定對準脊線，拖曳星號只會上下平移 D"),
    P("cross", "畫 V_b = 0、V_t = 0 的十字線", True, tip="黑色十字：看電荷中性線離原點（0, 0）多遠"),
    P("height", "右邊畫「脊線高度 vs V_b」（找 D = 0：雙層石墨烯這類的電阻最低處）", True,
      tip="沿著電荷中性線的電阻：位移場會打開能隙的材料（雙層石墨烯等），電阻最低的地方大約是 D = 0"),
    P("range", "色階範圍", RANGES[0], RANGES),
    P("vmin", "手動下限", 0.0, active=lambda p: p.get("range") == RANGES[2], needs="色階範圍選「手動」"),
    P("vmax", "手動上限", 1.0, active=lambda p: p.get("range") == RANGES[2], needs="色階範圍選「手動」"),
    P("cmap", "色盤", "magma", CMAPS),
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
    show_h = bool(p.get("height", True))
    show_nd = bool(p.get("nd", True)) and f is not None
    axh = axn = None
    if show_h and show_nd:
        gs = fig.add_gridspec(2, 2, width_ratios=[1.5, 1])
        ax = fig.add_subplot(gs[:, 0])
        axh = fig.add_subplot(gs[0, 1])
        axn = fig.add_subplot(gs[1, 1])
    elif show_h or show_nd:
        gs = fig.add_gridspec(1, 2, width_ratios=[1.5, 1])
        ax = fig.add_subplot(gs[0])
        if show_h:
            axh = fig.add_subplot(gs[1])
        else:
            axn = fig.add_subplot(gs[1])
    else:
        ax = fig.add_subplot(111)
    vl = color_limits(Zc, p["range"], p["vmin"], p["vmax"])
    add_map(fig, ax, X, Y, Zc, p["cmap"], vl, zlabel)
    lb, lt = G.gate_labels(Vb_ax, Vt_ax)
    ax.set_xlabel(f"{lb} (V)")
    ax.set_ylabel(f"{lt} (V)")
    xr = (np.nanmin(X), np.nanmax(X))
    yr = (np.nanmin(Y), np.nanmax(Y))
    if p.get("cross", True):
        ax.axvline(0, color="black", lw=1.6, gid="nohover")
        ax.axhline(0, color="black", lw=1.6, gid="nohover")
    span = dict(ax=ax, lo="lo", hi="hi", label="擬合用的 V_b 範圍")
    if f is None:
        ax.set_title(f"{tag}：找不到脊線", fontsize=9)
        return Result(text="\n".join(["找不到電荷中性線：每一條掃描的峰都在邊緣或點太少（試試「找」改成最小、或把平滑加大）"]
                                     + notes), span=span)
    a, b = f["a"], f["b"]
    u = f["used"]
    ax.plot(f["x"][u], f["y"][u], ".", color="white", ms=3, label="脊線上的點", gid="nohover")
    if (~u).any():
        ax.plot(f["x"][~u], f["y"][~u], "x", color="0.6", ms=4, label="離群（沒用）", gid="nohover")
    xx = np.linspace(*xr, 200)
    yy = a * xx + b
    inside = (yy >= yr[0]) & (yy <= yr[1])
    ax.plot(xx[inside], yy[inside], "-", color="yellow", lw=2.2, label=f"V_t = {a:.4g}·V_b {b:+.4g} V")
    vb0 = -b / a if a else np.nan
    ax.plot([0], [b], "o", color="cyan", mec="k", ms=7, gid="nohover")
    if np.isfinite(vb0) and xr[0] <= vb0 <= xr[1]:
        ax.plot([vb0], [0], "o", color="cyan", mec="k", ms=7, gid="nohover")
    # D = 0 點：填的（或拖曳的）→ 脊線最低 → 兩截距中點
    d0_user = to_float(p.get("d0_vb"))
    if d0_user is not None:
        xd, yd, d0_src = d0_user, a * d0_user + b, "手動（拖曳星號或填的）"
    elif f["d0"] is not None:
        (xd, yd), d0_src = f["d0"], "脊線高度最低"
    else:
        xd, yd = (-b / (2 * a), b / 2) if a else (0.0, b)
        d0_src = "兩截距中點"
    star, = ax.plot([xd], [yd], "*", color="lime", mec="k", ms=14, gid="nohover", label=f"D = 0（{d0_src}，可以拖曳）")
    if lo is not None or hi is not None:
        ax.axvspan(lo if lo is not None else xr[0], hi if hi is not None else xr[1], color="#3b82f6", alpha=0.08,
                   lw=0, gid="nohover", zorder=0)
    ax.set_xlim(*xr)
    ax.set_ylim(*yr)
    ax.legend(fontsize=7, loc="upper right")
    ax.set_title(f"{tag}：電荷中性線", fontsize=9)
    if axh is not None:
        o = np.argsort(f["x"][u])
        hs, hu = si_scale(f["h"][u], zunit if mode != ZS[2] else "")
        axh.plot(f["x"][u][o], f["h"][u][o] / hs, "o-", ms=3, lw=1)
        dline = axh.axvline(xd, color="green", ls="--", lw=1, gid="nohover")
        axh.set_xlabel(f"{lb} (V)")
        axh.set_ylabel(f"脊線高度 {plain(zname)} ({hu})" if hu else "脊線高度")
        axh.set_title("沿著電荷中性線的高度", fontsize=9)
    else:
        dline = None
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
        axn.set_title("n–D 預覽（C_t 用斜率、D = 0 = 星號）", fontsize=9)
    lines = [f"{tag}：電荷中性線（{'電阻最大' if find_max else '最小'}）每個 "
             f"{'V_b 沿 V_t' if f['along'] == 't' else 'V_t 沿 V_b'} 找，{int(u.sum())} 點擬合（{int((~u).sum())} 點離群）",
             f"　V_t = a·V_b + b：a = {a:.5g}" + (f" ± {f['da']:.2g}" if np.isfinite(f["da"]) else "")
             + f"，b = {b:+.5g}" + (f" ± {f['db']:.2g}" if np.isfinite(f["db"]) else "") + " V",
             f"原點（截距）：V_b = 0 → V_t0 = {b:+.4g} V（只用頂部閘極時的中性點）；"
             f"V_t = 0 → V_b0 = −b/a = {vb0:+.4g} V（只用底部閘極時的中性點）",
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
    if d0_src == "脊線高度最低":
        lines.append(f"D = 0 點：脊線高度最低在 V_b = {xd:+.4g} V、V_t = {yd:+.4g} V（雙層石墨烯這類位移場會打開能隙的材料，"
                     "電阻最低的地方就是 D = 0）")
    elif d0_src == "兩截距中點":
        lines.append(f"D = 0 點（假設沒有內建的位移場，C_b·V_b = C_t·V_t）：中性線上兩個截距的中點 "
                     f"V_b = −b/(2a) = {xd:+.4g} V、V_t = b/2 = {yd:+.4g} V")
    else:
        lines.append(f"D = 0 點（手動）：V_b = {xd:+.4g} V、V_t = a·V_b + b = {yd:+.4g} V（拖曳星號或改「D = 0 點的 V_b」）")
    lines.append("「n–D 自動校正」會：頂部厚度用斜率反推的值（C_t/C_b 對上）、各閘極的 V₀ = 截距（單閘極用）、"
                 "雙閘極 n–D 的中性點 = D = 0 點 → n–D 色圖的 n = 0 線就正好落在這條脊線上")
    lines += notes
    cards = [("斜率", f"{a:.4g}"), ("V_t0", f"{b:+.4g} V"), ("V_b0", f"{vb0:+.4g} V")]
    if np.isfinite(dt):
        cards += [("C_t/C_b", f"{Ct / Cb:.4g}"), (f"{cal_t.get('material') or '頂部'} 厚度", f"{dt:.4g} nm")]
    cards.append(("D = 0", f"({xd:+.3g}, {yd:+.3g}) V"))
    actions = []
    src = f"{tag} 中性線擬合（D = 0：{d0_src}）"
    top_kw = {"d_nm": round(dt, 2)} if np.isfinite(dt) else {}
    actions.append(("n–D 自動校正" + (f"（頂部 {dt:.3g} nm）" if np.isfinite(dt) else "（V₀）"),
                    lambda app, nb=Vb_ax.name, nt=Vt_ax.name, kw=top_kw, v1=round(vb0, 4), v2=round(b, 4),
                    d=(round(xd, 4), round(yd, 4)), s=src:
                    app.calibrate_gates({nb: {"V0": v1}, nt: dict(kw, V0=v2)}, dual=(nb, nt, d[0], d[1], s), src=s)))
    if np.isfinite(dt):
        actions.append((f"只改頂部厚度 {dt:.3g} nm",
                        lambda app, n=Vt_ax.name, d=round(dt, 2), s=f"{tag} 中性線斜率反推":
                        app.calibrate_gates({n: {"d_nm": d}}, src=s)))
    on_click = _drag_d0(ax, star, a, b, xr, Cb, Ct_eff, (xd, yd), mesh, axn, dline, Vb_ax.name, Vt_ax.name, tag)
    rows = [[x, y, h, int(k)] for x, y, h, k in zip(f["x"], f["y"], f["h"], u)]
    return Result(text="\n".join(lines), cards=cards, span=span, actions=actions, on_click=on_click,
                  hint="拖曳綠色星號：沿著中性線移動 D = 0 點（右下 n–D 預覽跟著動）· Shift + 拖曳色圖：只用那一段 V_b 擬合",
                  export={"cnp_ridge": ([f"{Vb_ax.name} (V)", f"{Vt_ax.name} (V)", f"height ({zunit})", "used"], rows),
                          "cnp_line_fit": (["slope", "d_slope", "Vt0 (V)", "d_Vt0", "Vb0 (V)", "Ct/Cb", "d_top (nm)",
                                            "D0_Vb (V)", "D0_Vt (V)"],
                                           [[a, f["da"], b, f["db"], vb0, Ct / Cb if np.isfinite(Ct) else np.nan, dt,
                                             xd, yd]])})


def _drag_d0(ax, star, a, b, xr, Cb, Ct, start, mesh, axn, dline, name_b, name_t, tag):
    """拖曳綠色星號：只能沿著中性線 V_t = a·V_b + b 移動；右下 n–D 預覽跟著上下平移（n 不變、D 平移）。
    放開 → 存成參數「D = 0 點的 V_b」（Ctrl+Z 可以復原）；閘極換算已經有這一對閘極的雙閘極中性點時一起更新。"""
    from matplotlib.transforms import Affine2D
    state = {"drag": False, "x": start[0]}
    base_tf = mesh.get_transform() if mesh is not None else None
    grid0 = getattr(mesh, "lta_grid", None) if mesh is not None else None

    def shift_of(x):
        dx = x - start[0]
        dy = a * dx
        return (Cb * dx - Ct * dy) / (2 * G.EPS0) / 1e9        # 新的 D = 舊的 D − shift

    def move(x, canvas):
        x = float(np.clip(x, *xr))
        state["x"] = x
        star.set_data([x], [a * x + b])
        if dline is not None:
            dline.set_xdata([x, x])
        if mesh is not None:
            sh = shift_of(x)
            mesh.set_transform(Affine2D().translate(0, -sh) + base_tf)
            if grid0 is not None:
                g = list(grid0)
                g[1] = np.asarray(grid0[1]) - sh
                mesh.lta_grid = tuple(g)
        canvas.draw_idle()

    def on_mouse(event):
        name = event.name
        if name == "button_press_event" and event.button == 1 and event.inaxes is ax:
            px, py = ax.transData.transform((state["x"], a * state["x"] + b))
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
                        app.calibrate_gates({}, dual=(name_b, name_t, round(x, 4), round(a * x + b, 4),
                                                      f"{tag} 拖曳 D = 0 點"), replot=False,
                                            src=f"{tag} 拖曳 D = 0 點")
                    except Exception:
                        pass
            req = getattr(on_mouse, "request_params", None)
            if req is not None:
                req({"d0_vb": f"{x:.4g}"}, f"D = 0 點移到 V_b = {x:.4g} V、V_t = {a * x + b:.4g} V（Ctrl+Z 復原）")

    on_mouse.full_events = True
    on_mouse.request_params = None
    on_mouse.app = None
    return on_mouse
