"""⚡ 電場（閘極電壓）的 2D 分析：慢軸 = 閘極電壓（V_bottom / V_top），快軸 = 電流 → 量電壓。

  Ic vs Vg（切換電流）   每個閘極電壓找 dV/dI 峰值（或電壓門檻）的位置 → Ic+、Ic− 對 Vg
  R vs Vg（電阻）        零偏壓電阻 R₀、高偏壓電阻 R_N 對 Vg（場效應）

色圖（量測值、微分 dV/dI）與「指定位置的 IV / dV/dI 疊圖」是共用功能（color_map.py、overlay.py）。
閘極是底部或頂部（V_bottom / V_top）由介面的「⚡ 閘極設定」決定，這裡的軸標籤會自動跟著變。
"""
import numpy as np

from ..core.measurement import plain, si_scale
from ..core.registry import P, Result, analysis
from ..core import evenout as EO
from ..core import hues as HU
from ..core import evidence as EV
from ..core import gapless as GL
from ..core import fitreport as FR
from ..core.physics import fmt_pm
from ._common import (cmap_param, RANGES, X0_PARAM_LABEL, add_map, color_limits, derivative_view, load_view, log_after, smooth_rows,
                      switching_current, diode_axis, current_step, gate_x_params, gate_arrays, convert_view, gate_cards,
                      subtract_background, bg_sub_param, bg_on, resolve_threshold, auto_threshold_text, ic_doubt)

GROUP = "閘極"
COND = ("gate",)
METHODS = ["dV/dI 峰值", "電壓門檻"]


# ---------------------------------------------------------------------------
# 計算核心（SI 單位）
# ---------------------------------------------------------------------------
def ic_from_peaks(Fm, D, min_I=0.0, prominence=3.0):
    """每一列在 I > min_I 與 I < −min_I 各找 dV/dI 最大的位置。
    峰值要大於該列 |dV/dI| 中位數 × prominence 才算（否則 NaN，例如完全沒有超導的區域）。
    回傳 (Ic+, Ic−（負值）, 峰值+, 峰值−)"""
    n = D.shape[0]
    out = np.full((4, n), np.nan)
    for k in range(n):
        f, d = Fm[k], D[k]
        ok = np.isfinite(f) & np.isfinite(d)
        if ok.sum() < 3:
            continue
        base = np.nanmedian(np.abs(d[ok]))
        for j, side in enumerate((f > min_I, f < -min_I)):
            m = ok & side
            if not m.any():
                continue
            idx = np.flatnonzero(m)[np.argmax(d[m])]
            if base > 0 and d[idx] < prominence * base:
                continue
            out[j, k] = f[idx]
            out[2 + j, k] = d[idx]
    return out[0], out[1], out[2], out[3]


def ic_from_threshold(I, V, thr_V, bg=False):
    """bg=True：每一列（每個方向）先扣掉低電流的背景 V = R·I 再用門檻（和 Ic vs B 頁同一個判斷）。"""
    if bg:
        Icp = np.array([switching_current(I[k], subtract_background(I[k], V[k]), thr_V) for k in range(len(I))])
        Icn = -np.array([switching_current(-I[k], subtract_background(-I[k], -V[k]), thr_V) for k in range(len(I))])
        return Icp, Icn
    Icp = np.array([switching_current(I[k], V[k], thr_V) for k in range(len(I))])
    Icn = -np.array([switching_current(-I[k], -V[k], thr_V) for k in range(len(I))])
    return Icp, Icn


def linear_slope(I_row, V_row, mask):
    ok = mask & np.isfinite(I_row) & np.isfinite(V_row)
    if ok.sum() < 3 or np.ptp(I_row[ok]) == 0:
        return np.nan
    return float(np.polyfit(I_row[ok], V_row[ok], 1)[0])


def resistance_vs_slow(I, V, r0_pct=5.0, rn_pct=80.0):
    """每一列：R₀ = |I| ≤ r0_pct% × max|I| 的線性斜率；R_N = |I| ≥ rn_pct% × max|I| 兩側的斜率（平均）。"""
    R0, RN = np.full(len(I), np.nan), np.full(len(I), np.nan)
    for k in range(len(I)):
        Ik, Vk = I[k], V[k]
        imax = np.nanmax(np.abs(Ik)) if np.isfinite(Ik).any() else np.nan
        if not np.isfinite(imax) or imax == 0:
            continue
        m0 = np.abs(Ik) <= r0_pct / 100 * imax * (1 + 1e-9)
        if (m0 & np.isfinite(Vk)).sum() < 3:                # 點太稀：改用最靠近零偏壓的 3 點
            d = np.where(np.isfinite(Ik) & np.isfinite(Vk), np.abs(Ik), np.inf)
            m0 = np.zeros(len(Ik), bool)
            m0[np.argsort(d)[:3]] = True
        R0[k] = linear_slope(Ik, Vk, m0)
        hi = [linear_slope(Ik, Vk, Ik >= rn_pct / 100 * imax), linear_slope(Ik, Vk, Ik <= -rn_pct / 100 * imax)]
        hi = [h for h in hi if np.isfinite(h)]
        RN[k] = float(np.mean(hi)) if hi else np.nan
    return R0, RN


def _pm(v, dv):
    """「+3.30 ± 0.12 V」；沒有誤差就只寫數字。"""
    t = fmt_pm(v, dv, "V")
    return t if t.startswith(("-", "−")) else "+" + t


def cnp_peak(Vg, R0):
    """中性點的位置和峰值電阻：峰頂（高於基線 + 70% 峰高的那一段，至少 5 點）做二次擬合，回傳 (V, R_峰)；
    比單點的最大值穩（雜訊不會被挑成峰值）。找不到 → None。"""
    Vg, R0 = np.asarray(Vg, float), np.asarray(R0, float)
    ok = np.isfinite(Vg) & np.isfinite(R0)
    if ok.sum() < 5:
        return None
    o = np.argsort(Vg[ok])
    x, y = Vg[ok][o], R0[ok][o]
    k = int(np.argmax(y))
    if k == 0 or k == len(y) - 1:
        return None
    base = float(np.median(y))
    thr = base + 0.7 * (y[k] - base)
    lo_, hi_ = k, k
    while lo_ > 0 and y[lo_ - 1] >= thr:
        lo_ -= 1
    while hi_ < len(y) - 1 and y[hi_ + 1] >= thr:
        hi_ += 1
    while hi_ - lo_ + 1 < 5 and (lo_ > 0 or hi_ < len(y) - 1):
        lo_, hi_ = max(lo_ - 1, 0), min(hi_ + 1, len(y) - 1)
    xs, ys = x[lo_:hi_ + 1], y[lo_:hi_ + 1]
    c = np.polyfit(xs - x[k], ys, 2)
    if c[0] < 0:
        xv = -c[1] / (2 * c[0])
        if xs[0] - x[k] <= xv <= xs[-1] - x[k]:
            return float(x[k] + xv), float(np.polyval(c, xv))
    return float(x[k]), float(y[k])


def neutrality_fit(Vg, R0, frac=0.5):
    """中性點 → (V₀, ± 誤差)；峰在邊緣、資料不夠、或只是雜訊（core/evidence.bump）→ None。

    v2.132.0：用整個峰（高過「最低 + 一半高度」的那一段）擬合，不再只看最大的那一點和左右鄰點——峰寬而有雜訊時，
    最大的那一點是雜訊挑的（合成資料：雜訊 2 %、寬的峰，V₀ 每次差 0.8 V；現在 0.2 V）。
    R ∝ 1/√(n₀² + n²) 時 1/R² 是 V 的二次函數，所以擬合 1/R²；多一個三次項給電子、電洞遷移率不同（左右不對稱）的峰。
    誤差 = 擬合的誤差，加上「有沒有三次項」差的一半（不對稱時中性點本身就定不準）。"""
    Vg, R0 = np.asarray(Vg, float), np.asarray(R0, float)
    ok = np.isfinite(Vg) & np.isfinite(R0)
    x, y = Vg[ok], R0[ok]
    o = np.argsort(x, kind="stable")
    x, y = x[o], y[o]
    n = x.size
    if not EV.bump(x, y)[0]:                              # v2.205.0：閘極沒有作用時，雜訊最高的那一點以前也當成中性點（+21.5 V）
        return None
    old = charge_neutrality(x, y)                         # 點太少、R 有負值：照以前的拋物線內插（沒有誤差）
    if n < 9 or (y <= 0).any():
        return None if old is None else (old, np.nan)
    w = max(3, n // 40) | 1
    pad = np.pad(y, w // 2, mode="edge")
    ys = np.median(np.lib.stride_tricks.sliding_window_view(pad, w), axis=1)      # 只用來找峰在哪一段
    k = int(np.argmax(ys))
    thr = ys.min() + frac * (ys[k] - ys.min())
    a = b = k
    while a > 0 and ys[a - 1] >= thr:
        a -= 1
    while b < n - 1 and ys[b + 1] >= thr:
        b += 1
    if k < 2 or k > n - 3:                                # 峰在掃描範圍的邊緣（或外面）：剩一邊，擬合沒有意義
        return None if old is None or k in (0, n - 1) else (old, np.nan)
    if b - a + 1 < 6:                                     # 峰很尖：至少用 7 點
        a, b = max(min(a, k - 3), 0), min(max(b, k + 3), n - 1)
    u, r = x[a:b + 1] - x[k], y[a:b + 1] / ys[k]
    if np.ptp(u) == 0 or u.size < 6:
        return None if old is None else (old, np.nan)
    s = float(np.max(np.abs(u)))
    u = u / s
    got = []
    for deg in (3, 2):
        try:
            p, cov = np.polyfit(u, r ** -2, deg, w=r ** 2, cov=True)      # 雜訊和 R 成正比 → 1/R² 的相對誤差一樣
        except (np.linalg.LinAlgError, ValueError):
            continue
        d1, d2 = np.polyder(p), np.polyder(p, 2)
        rt = np.roots(d1)
        rt = [float(q.real) for q in rt if abs(q.imag) < 1e-9 and u[0] <= q.real <= u[-1] and np.polyval(d2, q.real) > 0]
        if not rt:
            continue
        u0 = min(rt, key=abs)
        g = np.array([j * u0 ** (j - 1) if j else 0.0 for j in range(deg, -1, -1)]) / np.polyval(d2, u0)
        got.append((u0, float(np.sqrt(max(g @ cov @ g, 0.0)))))
    if not got:
        return None if old is None else (old, np.nan)
    u0, e = got[0]
    if len(got) == 2:
        e = float(np.hypot(e, 0.5 * (got[0][0] - got[1][0])))
    return float(x[k] + s * u0), s * e


def charge_neutrality(Vg, R0):
    """R₀ 最大處的閘極電壓（最大點與兩側鄰點做拋物線內插）；峰在邊緣或資料不夠 → None。點很少時用；一般用 neutrality_fit。"""
    Vg, R0 = np.asarray(Vg, float), np.asarray(R0, float)
    ok = np.isfinite(Vg) & np.isfinite(R0)
    if ok.sum() < 5:
        return None
    o = np.argsort(Vg[ok])
    x, y = Vg[ok][o], R0[ok][o]
    k = int(np.argmax(y))
    if k == 0 or k == len(y) - 1:
        return None
    x3, y3 = x[k - 1:k + 2], y[k - 1:k + 2]
    a, b, _c = np.polyfit(x3 - x[k], y3, 2)
    if a >= 0:
        return float(x[k])
    return float(x[k] - b / (2 * a))


def _gate_text(v):
    """(符號, 單位)，例如 ("V_bottom", "V")，給文字說明用。"""
    lab = plain(v.s_label)
    if "(" in lab:
        return lab[:lab.rfind("(")].strip(), lab[lab.rfind("(") + 1:].rstrip(")")
    return lab, ""


def _ohm(x):
    s, u = si_scale([x], "Ω")
    return f"{x / s:.4g} {u}"


# ---------------------------------------------------------------------------
# Ic vs Vg
# ---------------------------------------------------------------------------
@analysis("2D", "Ic vs Vg（切換電流）", group=GROUP, icon="↯", order=200, multi=False,
          needs_sc="Ic", modes=("current_bias",), conditions=COND, family="switching", params=[
    P("method", "找 Ic 的方法", METHODS[0], METHODS,
      tip="dV/dI 峰值：每個 Vg 在正、負電流各找 dV/dI 最大處（色圖上那兩條亮線）；電壓門檻：|V − V(0)| 第一次超過門檻"),
    P("min_I", "忽略 |I| 小於（圖上電流的單位，例如 nA）", 0.0, tip="I≈0 附近雜訊大時可以排除"),
    P("prominence", "峰值至少是該條 dV/dI 中位數的幾倍", 3.0, tip="沒有明顯峰值的 Vg（沒有超導）就不畫"),
    P("thr_uV", "電壓門檻 |V − V(0)|（μV，方法 = 電壓門檻；0 = 自動）", 0.0),
    P("smooth", "微分前平滑（點數，0 = 不平滑）", 0, raw=0, tag="平滑 {v}", tip="這一頁拿微分找切換電流，會影響數字：不跟其他頁一起換"),
    P("edge_skip", "去掉每條掃描頭尾的點數", 2, tip="掃描端點常有很大的假 dV/dI"),
    P("negative", "也找負向 Ic−", True),
    P("average", "另外畫 (Ic+ + |Ic−|) / 2", False, hideable=True),
    P("diode", "右軸畫 ΔIc = Ic+ − |Ic−|（二極體效應）", True, hideable=True, active=lambda p: p.get("negative"),
      needs="勾「也找負向 Ic−」", tip="非互易的超導（超導二極體）：正、負方向的切換電流不一樣大"),
    P("icrn", "右圖改畫 Ic·R_N（μV）", False, hideable=True,
      tip="每個 Vg 的 R_N（|I| 大於最大電流 rn_pct% 那段的斜率）乘上 Ic：約瑟夫森接面的特徵電壓，"
          "和 Δ/e 比較看接面品質（v2.85.0）。電流要掃到正常態（遠大於 Ic）R_N 才準"),
    P("rn_pct", "R_N 用 |I| 大於最大電流的幾 %", 80.0, active=lambda p: p.get("icrn"), needs="勾「右圖改畫 Ic·R_N」",
      tip="80 = 只用最外面 20% 的電流算斜率（正常態）；電流掃得不夠遠時調大"),
    P("left", "左圖", "dV/dI 色圖", ["dV/dI 色圖", "量測值色圖"]),
    cmap_param("magma"),
    P("x0", X0_PARAM_LABEL, "", raw="", tag="X − {v}", tip="例如電荷中性點；填 2.5 → X 軸變成 V − 2.5 V"),
    *gate_x_params(),
    bg_sub_param(active=lambda p: p.get("method") == METHODS[1], needs="找 Ic 的方法選「電壓門檻」"),
], help="左：色圖與每個 Vg 找到的 Ic（點）；右：Ic+、|Ic−| 對閘極電壓（也可以換成載子濃度 n、化學勢 μ），"
        "或 Ic·R_N（特徵電壓）。")
def ic_vs_gate(fig, items, p):
    it = items[0]
    v0 = load_view(it, manual=p.get("x0"))
    S_d, F_d, D_disp, dlabel, d_scale = derivative_view(v0, p["smooth"], p["edge_skip"])
    S_d, F_d, _sl, _fl, _gn = gate_arrays(v0, S_d, F_d, p.get("gate_x"), bool(p.get("gate_other")), it.info.exp_name)
    v = convert_view(v0, p, it.info.exp_name)
    m = v.m
    I, V = m.fast.values, m.z.values
    S = v.s_axis
    min_I = float(p["min_I"]) * v.f_scale
    auto_thr = None
    if p["method"] == METHODS[0]:
        Fm = F_d * v.f_scale                                   # SI
        Icp, Icn, _, _ = ic_from_peaks(Fm, D_disp * d_scale, min_I, float(p["prominence"]))
    else:
        thr_V, V_t, auto_thr = resolve_threshold(p["thr_uV"], I, smooth_rows(V, p["smooth"]), scale=1e-6, bg=bg_on(p), default=2e-5)
        Icp, Icn = ic_from_threshold(I, V_t, thr_V, bg_on(p))
        if min_I > 0:
            Icp[Icp < min_I] = np.nan
            Icn[Icn > -min_I] = np.nan
    if not p["negative"]:
        Icn = np.full(len(S), np.nan)
    gs = fig.add_gridspec(1, 2, width_ratios=[1.25, 1])
    ax = fig.add_subplot(gs[0])
    ax2 = fig.add_subplot(gs[1])
    bare = EO.shown(v0)                                                        # 每個閘極的電流點不一樣多的（v2.218.0）：色圖畫沒有加雜訊的
    if bare is not v0:
        D_disp, v = derivative_view(bare, p["smooth"], p["edge_skip"])[2], EO.shown(v)
    if p["left"] == "dV/dI 色圖":
        Zs, zl, under = log_after(D_disp, dlabel) if p.get("_log") else (D_disp, dlabel, None)   # v2.160.0：只影響顏色
        add_map(fig, ax, S_d, F_d, Zs, p["cmap"], color_limits(Zs, RANGES[0]), zl, under=under)
    else:
        Zs, zl, under = log_after(v.Z, v.z_label, signed=True) if p.get("_log") else (v.Z, v.z_label, None)
        add_map(fig, ax, v.S, v.F, Zs, p["cmap"], color_limits(Zs, RANGES[0]), zl, under=under)
    ax.plot(S, Icp / v.f_scale, ".", color="cyan", ms=4, label="Ic+")
    if p["negative"]:
        ax.plot(S, Icn / v.f_scale, ".", color="lime", ms=4, label="Ic−")
    ax.legend(fontsize=8, loc="upper right")
    ax.set_xlabel(v.s_label)
    ax.set_ylabel(v.f_label)
    ax.set_title(f"run {it.run_id}")
    o = np.argsort(S)
    unit = v.f_label[v.f_label.find("(") + 1:-1] if "(" in v.f_label else ""
    icrn = bool(p.get("icrn"))
    RN = icrn_p = icrn_n = None
    extra = []
    if icrn:                                                    # v2.85.0：Ic·R_N（μV）
        _R0, RN = resistance_vs_slow(I, V, 5.0, float(p.get("rn_pct", 80.0)))
        icrn_p, icrn_n = Icp * RN * 1e6, -Icn * RN * 1e6
        ax2.plot(*GL.join(S[o], icrn_p[o]), "o-", ms=3, color=HU.PLUS, label="Ic+·R_N")
        if p["negative"]:
            ax2.plot(*GL.join(S[o], icrn_n[o]), "s-", ms=3, color=HU.MINUS, label="|Ic−|·R_N")
        ax2.set_ylabel("Ic·R_N (μV)")
        imax = float(np.nanmax(np.abs(I))) if np.isfinite(I).any() else np.nan
        icmax = float(np.nanmax(np.abs(np.concatenate([Icp, Icn])))) if np.isfinite(np.concatenate([Icp, Icn])).any() else np.nan
        if np.isfinite(imax) and np.isfinite(icmax) and imax < 2 * icmax:
            extra.append(f"⚠ 電流只掃到 Ic 的 {imax / icmax:.1f} 倍：R_N 可能還沒到正常態（偏小 / 偏大），Ic·R_N 只能參考")
    else:
        ax2.plot(*GL.join(S[o], Icp[o] / v.f_scale), "o-", ms=3, color=HU.PLUS, label="Ic+")
        if p["negative"]:
            ax2.plot(*GL.join(S[o], -Icn[o] / v.f_scale), "s-", ms=3, color=HU.MINUS, label="|Ic−|")
        if p["average"] and p["negative"]:
            avg = np.nanmean(np.vstack([Icp, -Icn]), axis=0)
            ax2.plot(*GL.join(S[o], avg[o] / v.f_scale), "-", color="0.3", lw=2, label="平均")
        ax2.set_ylabel(f"Ic ({unit})" if unit else "Ic")
    ax2.set_xlabel(v.s_label)
    actions = []
    doubt = ic_doubt(I, Icp, -Icn)
    if p["method"] == METHODS[1] and not icrn:               # v2.152.0：門檻設太高（和 Ic vs B 同一個檢查）
        from ._common import threshold_check, hollow_points
        note, act, hrows = threshold_check(I, V_t, Icp, -Icn, thr_V * 1e6, 0, bool(p["negative"]), None, bg_on(p),
                                   key="thr_uV", unit="μV", scale=1e-6)
        if auto_thr and act:                                 # 自動的門檻已經照雜訊、電壓定好了
            note, act, hrows = "", None, []
        doubt = ic_doubt(I, Icp, -Icn, note=note, rows=hrows)
        if note:
            extra.append(note + ("（右圖空心的點）；不想管門檻可以把方法改成「dV/dI 峰值」" if act else "（右圖空心的點）"))
            if act:
                actions.append(act)
            cols = [ln_.get_color() for ln_ in ax2.get_lines()[:2]]
            hollow_points(ax2, S, [Icp / v.f_scale, (-Icn / v.f_scale) if p["negative"] else None], hrows, cols + [HU.MINUS])
    ax2.legend(fontsize=8)
    ax2.set_ylim(bottom=0)
    if not icrn and p["negative"] and p.get("diode", True):
        extra = extra + diode_axis(ax2, S, Icp, -Icn, v.f_scale, unit, current_step(v.m.fast.values), v.s_label)

    g, gu = _gate_text(v)
    lines = [f"run {it.run_id}  {it.info.mode_short}：{len(S)} 個閘極電壓，{g} = {S.min():.4g} ~ {S.max():.4g} {gu}",
             f"方法：{p['method']}" + (f"，{auto_threshold_text(auto_thr)}" if auto_thr else "") + ("（已扣背景 V − R·I）" if p["method"] == METHODS[1] and bg_on(p) else "")] \
        + ([v.note] if v.note else [])
    for name, arr in (("Ic+", Icp), ("|Ic−|", -Icn)):
        if np.isfinite(arr).any():
            kmax, kmin = int(np.nanargmax(arr)), int(np.nanargmin(arr))
            lines.append(f"{name}：最大 {arr[kmax] / v.f_scale:.4g} {unit}（{g} = {S[kmax]:+.4g} {gu}）；"
                         f"最小 {arr[kmin] / v.f_scale:.4g} {unit}（{g} = {S[kmin]:+.4g} {gu}）")
    n_nan = int(np.sum(~np.isfinite(Icp)))
    if n_nan:
        lines.append(f"有 {n_nan} 個 Vg 找不到 Ic+（沒有明顯峰值 / 沒有超過門檻）")
    lines += extra
    head = [plain(v.s_label), f"Ic+ ({unit})", f"|Ic-| ({unit})"]
    if icrn:
        rows = [[s, a / v.f_scale, -b / v.f_scale, r, x, y] for s, a, b, r, x, y
                in zip(S[o], Icp[o], Icn[o], RN[o], icrn_p[o], icrn_n[o])]
        head += ["RN (Ohm)", "Ic+*RN (uV)", "|Ic-|*RN (uV)"]
        if np.isfinite(icrn_p).any():
            k = int(np.nanargmax(icrn_p))
            lines.append(f"Ic·R_N：最大 {icrn_p[k]:.4g} μV（{g} = {S[k]:+.4g} {gu}，R_N = {RN[k]:.4g} Ω）；"
                         f"中位數 {np.nanmedian(icrn_p):.4g} μV")
    else:
        rows = [[s, a / v.f_scale, -b / v.f_scale] for s, a, b in zip(S[o], Icp[o], Icn[o])]
    cards = []
    for name, arr in (("Ic+ 最大", Icp), ("|Ic−| 最大", -Icn)):
        if np.isfinite(arr).any():
            cards.append((name, f"{np.nanmax(arr) / v.f_scale:.4g} {unit}"))
    if icrn and np.isfinite(icrn_p).any():
        cards.append(("Ic·R_N 最大", f"{np.nanmax(icrn_p):.4g} μV"))
        if doubt:
            doubt["Ic·R_N 最大"] = "用的 Ic 不可信：" + next(iter(doubt.values()))
    return Result(text="\n".join(lines), doubt=doubt, cards=cards + gate_cards(v0, p),
                  export={"Ic_vs_Vg": (head, rows)}, actions=actions)


# ---------------------------------------------------------------------------
# R vs Vg
# ---------------------------------------------------------------------------
def _other_gate_value(it, p):
    """這一筆另一個閘極的固定電壓：逐筆設定表填的 → 名稱裡的（例如 BG=20V）。回傳 (參數名稱或 None, 值 V 或 None, 來源)。"""
    from ..core.registry import item_value
    from ._common import _other_gate, to_float
    swept = it.map2d().slow.name
    hit = _other_gate(it.map2d(), swept, it.info.exp_name)
    raw = to_float(item_value(p, "other_v", it, None))
    if raw is not None:
        return (hit[0] if hit else None), raw, "逐筆設定表"
    if hit:
        return hit[0], hit[1], "名稱"
    return None, None, ""


def _other_defaults(items, p):
    out = {}
    for it in items:
        try:
            _n, v, src = _other_gate_value(it, {})
        except Exception:
            v = None
        out[it.run_id] = {"other_v": f"{v:g}" if v is not None else ""}
    return out


def _pair_names(swept, other):
    """(底部閘極名稱, 頂部閘極名稱)：另一個閘極名稱不知道時，從「⚡ 閘極換算」找另一側的閘極，沒有 → appl_BG / appl_TG。"""
    from ..core import gatecal as G
    side = G._side(swept)
    if other is None:
        want = "top" if side == "bottom" else "bottom"
        cand = [n for n in G.GATE_CAL if not n.startswith("__") and G._side(n) == want and n != swept]
        other = cand[0] if cand else ("appl_TG" if want == "top" else "appl_BG")
    return (swept, other) if side == "bottom" else (other, swept)


def _r0_of(it, p):
    """一筆 R vs Vg：(view v0, 換算後的 view, R0, RN)。"""
    v0 = load_view(it, manual=p.get("x0"))
    v = convert_view(v0, p, it.info.exp_name)
    m = v.m
    if m.mode == "voltage_bias":
        G0, GN = resistance_vs_slow(m.fast.values, m.z.values, float(p["r0_pct"]), float(p["rn_pct"]))
        with np.errstate(divide="ignore", invalid="ignore"):
            return v0, v, 1 / G0, 1 / GN
    R0, RN = resistance_vs_slow(m.fast.values, m.z.values, float(p["r0_pct"]), float(p["rn_pct"]))
    return v0, v, R0, RN


def resistance_multi(fig, items, p):
    """好幾筆 R vs Vg（每筆另一個閘極固定在不同電壓）：中性點 V₀ 對另一個閘極 → 電荷中性線的斜率與截距（不用雙閘極掃描）。"""
    from ..core import gatecal as G
    from .cnp_line import _robust_line, thickness_from_slope
    conduct = p["quantity"].startswith("電導")
    from .cnp_line import symmetric_center
    show_r = bool(p.get("r_sym", True)) and len(items) >= 3
    if show_r:
        gs = fig.add_gridspec(2, 2, width_ratios=[1.3, 1])
        ax, ax2, ax3 = fig.add_subplot(gs[:, 0]), fig.add_subplot(gs[0, 1]), fig.add_subplot(gs[1, 1])
    else:
        gs = fig.add_gridspec(1, 2, width_ratios=[1.3, 1])
        ax, ax2, ax3 = fig.add_subplot(gs[0]), fig.add_subplot(gs[1]), None
    pts, lines, rows, swept_names, notes, fits = [], [], [], set(), [], []
    vals = []
    for k, it in enumerate(items):
        v0, v, R0, RN = _r0_of(it, p)
        vals.append((it, v0, v, R0))
        swept_names.add(v0.m.slow.name)
    sc, u = si_scale(np.concatenate([np.ravel(r[np.isfinite(r)]) for *_x, r in vals] or [np.array([1.0])]),
                     "S" if conduct else "Ω")
    sym = "G" if conduct else "R"
    for k, (it, v0, v, R0) in enumerate(vals):
        other_name, ov, osrc = _other_gate_value(it, p)
        swept_i = v0.m.slow.name
        if other_name is None:                             # 名稱裡讀不到是哪個閘極（例如逐筆設定表填的）：用另一側的閘極
            nb_i, nt_i = _pair_names(swept_i, None)
            other_name = nt_i if nb_i == swept_i else nb_i
        o_tail = other_name.split("_")[-1] if "_" in other_name else other_name
        S = v.s_axis
        o = np.argsort(S)
        with np.errstate(divide="ignore", invalid="ignore"):
            Y = 1 / R0 if conduct else R0
        lab = f"run {it.run_id}" + (f"：{o_tail} = {ov:+g} V" if ov is not None else "：另一閘極 ?")
        ln, = ax.plot(S[o], Y[o] / sc, "o-", ms=2.5, lw=1, label=lab, color=getattr(it, "color", None))
        Vraw = v0.s_axis * v0.s_scale + v0.origin
        nf = neutrality_fit(Vraw, R0)
        cnp, dcnp = nf if nf is not None else (None, np.nan)
        if nf is not None:
            fits.append(FR.make("中性點", [FR.par("V₀", cnp, dcnp, "V", offset=True)], r2=np.nan, run=it.run_id))
        pk = cnp_peak(Vraw, R0)
        rmax = pk[1] if pk is not None else (float(np.nanmax(R0)) if np.isfinite(R0).any() else np.nan)
        if cnp is not None:
            j = int(np.nanargmin(np.abs(Vraw - cnp)))
            ax.plot([S[j]], [Y[j] / sc], "*", ms=10, color=ln.get_color(), mec="k", gid="nohover")
        rows.append([it.run_id, ov if ov is not None else np.nan, cnp if cnp is not None else np.nan, rmax, dcnp])
        txt = (f"run {it.run_id}：{v0.m.slow.name} 掃描、中性點 V₀ = {_pm(cnp, dcnp)}" if cnp is not None
               else f"run {it.run_id}：找不到中性點（{EV.bump(Vraw, R0)[1] or 'R₀ 最大在邊緣'}）")
        txt += (f"，峰值 R_CNP {_ohm(rmax)}" if np.isfinite(rmax) else "")
        txt += (f"；另一閘極 {other_name} = {ov:+g} V（{osrc}）" if ov is not None
                else "；另一閘極電壓：名稱裡沒有（在下面逐筆設定表填）")
        lines.append(txt)
        if cnp is not None and ov is not None:
            pts.append((v0.m.slow.name, other_name, ov, cnp, it.run_id, rmax))
    ax.set_xlabel(vals[0][2].s_label)
    ax.set_ylabel(f"{sym}₀ ({u})")
    ax.set_yscale(p["yscale"])
    ax.legend(fontsize=7)
    ax.set_title(f"{len(items)} 筆 R vs Vg（★ = 中性點）", fontsize=9)
    head = [f"{len(items)} 筆 R vs Vg：每筆找中性點 V₀（R₀ 的峰），對另一個閘極的固定電壓畫出來 → 電荷中性線"]
    cards, actions = [("筆數", f"{len(items)}" if len(pts) == len(items) else f"{len(pts)}/{len(items)} 可用")], []
    export = {"cnp_vs_other_gate": (["run", "other gate (V)", "CNP V0 (V)", "R_CNP peak (Ohm)", "d_V0 (V)"], rows)}
    if len(swept_names) > 1:
        notes.append("⚠ 選的 run 掃的閘極不一樣（" + "、".join(sorted(swept_names)) + "）：只用和第一筆相同的")
    swept = vals[0][1].m.slow.name
    pts = [q for q in pts if q[0] == swept]
    oname = next((q[1] for q in pts if q[1]), None)
    nb, nt = _pair_names(swept, oname)
    swept_bottom = swept == nb
    lb, lt = (f"V$_\\mathrm{{{n_.split('_')[-1]}}}$" for n_ in (nb, nt))
    if len(pts) >= 2:
        xb = np.array([q[3] if swept_bottom else q[2] for q in pts])      # V_b
        yt = np.array([q[2] if swept_bottom else q[3] for q in pts])      # V_t
        if swept_bottom:                                                 # 量到的是 V_b（中性點）：V_b = a'·V_t + b'
            a1, b1, da1, db1, used = _robust_line(yt, xb)
            a, b = (1 / a1, -b1 / a1) if a1 else (np.nan, np.nan)
            da = abs(da1 / a1 ** 2) if a1 and np.isfinite(da1) else np.nan
        else:
            a, b, da, db, used = _robust_line(xb, yt)
        if len(pts) == 2:
            used = np.ones(2, bool)
        ax2.plot(xb[used], yt[used], "o", ms=7, color="C3", mec="k", label="每筆的中性點")
        if (~used).any():
            ax2.plot(xb[~used], yt[~used], "x", ms=8, color="0.5", label="離群（沒用）")
        for q, x_, y_ in zip(pts, xb, yt):
            ax2.annotate(f"{q[4]}", (x_, y_), textcoords="offset points", xytext=(4, 4), fontsize=7)
        if np.isfinite(a):
            xs = np.linspace(min(xb.min(), 0, -b / a if a else 0), max(xb.max(), 0, -b / a if a else 0), 50)
            pad = 0.08 * (np.ptp(xs) or 1)
            xs = np.linspace(xs[0] - pad, xs[-1] + pad, 50)
            ax2.plot(xs, a * xs + b, "-", color="C0", lw=1.5, label=f"V_t = {a:.4g}·V_b {b:+.4g} V")
            ax2.plot([0], [b], "o", color="cyan", mec="k", ms=6)
            ax2.plot([-b / a], [0], "o", color="cyan", mec="k", ms=6)
        ax2.axhline(0, color="k", lw=0.8)
        ax2.axvline(0, color="k", lw=0.8)
        ax2.set_xlabel(f"{lb} (V)")
        ax2.set_ylabel(f"{lt} (V)")
        ax2.set_title("中性點：等於雙閘極圖上的電荷中性線", fontsize=9)
        ax2.legend(fontsize=7)
        if np.isfinite(a):
            cal_b, cal_t = G.get(nb), G.get(nt)
            Ct, dt = thickness_from_slope(a, cal_b, cal_t["eps_r"])
            Cb = G.capacitance(cal_b)
            vb0 = -b / a if a else np.nan
            head += [f"中性線 V_t = a·V_b + b：a = {a:.5g}" + (f" ± {da:.2g}" if np.isfinite(da) else "")
                     + f"，b = {b:+.5g} V（{int(used.sum())} 點" + ("，兩點只能剛好連線、沒有誤差" if len(pts) == 2 else "")
                     + "）",
                     f"原點：V_b = 0 → V_t0 = {b:+.4g} V；V_t = 0 → V_b0 = {vb0:+.4g} V",
                     "斜率的意義：中性線上 C_b·ΔV_b + C_t·ΔV_t = 0 → a = −C_b / C_t"]
            if np.isfinite(dt):
                head.append(f"→ C_t = C_b/(−a) = {Cb:.4g}/{-a:.4g} = {Ct:.4g} F/m²，頂部介電層（{cal_t.get('material') or '自訂'}，"
                            f"ε_r = {cal_t['eps_r']:g}）厚度 d_t = ε₀ε_r/C_t = {dt:.4g} nm")
            else:
                head.append("斜率不是負的：兩個閘極的極性設定可能相反（或另一閘極電壓填反了），沒辦法反推厚度")
            if len(pts) >= 4:
                o = np.argsort(xb)
                with np.errstate(divide="ignore", invalid="ignore"):
                    segs = np.diff(yt[o]) / np.diff(xb[o])
                head.append("相鄰兩點的斜率（看中性線有沒有彎）：" + "、".join(f"{s_:.3g}" for s_ in segs if np.isfinite(s_)))
            cards += [("斜率", f"{a:.4g}"), ("V_t0", f"{b:+.4g} V"), ("V_b0", f"{vb0:+.4g} V")]
            if np.isfinite(dt):
                cards.append((f"{cal_t.get('material') or '頂部'} 厚度", f"{dt:.4g} nm"))
            # D = 0：每筆的峰值電阻 R_CNP 是中性線上不同位置（不同 D）的電阻 → 沿著中性線應該左右對稱
            rc = np.array([q[5] for q in pts], float)
            ok_r = used & np.isfinite(rc)
            d0 = None
            sym_ = symmetric_center(xb[ok_r], rc[ok_r]) if ok_r.sum() >= 6 else None
            if sym_ is not None and sym_["ok"]:
                d0 = (sym_["x0"], a * sym_["x0"] + b)
            Ct_ = Ct if np.isfinite(Ct) else G.capacitance(cal_t)
            if ax3 is not None:
                if ok_r.sum() >= 1:
                    o3 = np.argsort(xb[ok_r])
                    rs, ru = si_scale(rc[ok_r], "Ω")
                    ax3.plot(xb[ok_r][o3], rc[ok_r][o3] / rs, "o-", ms=5, color="C3", mec="k", label="每筆的 R_CNP")
                    for q, x_, r_ in zip(pts, xb, rc):
                        if np.isfinite(r_):
                            ax3.annotate(f"{q[4]}", (x_, r_ / rs), textcoords="offset points", xytext=(3, 3), fontsize=7)
                    if sym_ is not None:
                        xm = 2 * sym_["x0"] - xb[ok_r][o3]
                        inr = (xm >= xb[ok_r].min()) & (xm <= xb[ok_r].max())
                        ax3.plot(xm[inr], rc[ok_r][o3][inr] / rs, "--", color="0.45", lw=1, label="以 D = 0 鏡射")
                        ax3.axvline(sym_["x0"], color="green" if sym_["ok"] else "0.6", ls="--", lw=1.2,
                                    label=f"D = 0（V_b = {sym_['x0']:+.3g} V）" + ("" if sym_["ok"] else "（不可靠）"))
                    ax3.set_ylabel(f"R_CNP ({ru})")
                    ax3.legend(fontsize=7)
                ax3.set_xlabel(f"{lb} (V)")
                ax3.set_title("沿著中性線：中性點的峰值電阻（不同 D）", fontsize=9)
            if sym_ is not None:
                Ds = (Cb * (xb[ok_r] - sym_["x0"]) - Ct_ * (yt[ok_r] - (a * sym_["x0"] + b))) / (2 * G.EPS0) / 1e9
                head.append(f"D = 0（R_CNP 左右對稱）：以 V_b = {sym_['x0']:+.4g} V、V_t = {a * sym_['x0'] + b:+.4g} V 為中心最對稱"
                            f"（不對稱程度 {sym_['asym']:.2f}、高度變化 {100 * sym_['var']:.0f}%）；這幾筆涵蓋 "
                            f"D = {np.min(Ds):+.3g} ~ {np.max(Ds):+.3g} V/nm"
                            + ("" if sym_["ok"] else "　⚠ 對稱性不明顯（太平或單調），不採用"))
            elif ok_r.sum() >= 3:
                head.append(f"D = 0：要 ≥ 6 筆有中性點的 run 才用 R_CNP 對稱判斷（目前 {int(ok_r.sum())} 筆）；"
                            "右下的 R_CNP 可以先看趨勢")
            if d0 is not None:
                cards.append(("D = 0", f"({d0[0]:+.3g}, {d0[1]:+.3g}) V"))
                ax2.plot([d0[0]], [d0[1]], "*", color="lime", mec="k", ms=13, label="D = 0（R_CNP 對稱）")
                ax2.legend(fontsize=7)
            rids = ",".join(str(q[4]) for q in pts)
            src = f"R vs Vg 多筆中性點 run {rids}" + ("（D = 0：R_CNP 對稱）" if d0 is not None else "")
            kw = {"d_nm": round(dt, 2)} if np.isfinite(dt) else {}
            dual = (nb, nt, round(d0[0], 4), round(d0[1], 4), src) if d0 is not None else None
            actions.append(("校正 V₀、厚度、D=0" if d0 is not None else "校正 V₀、厚度",
                            lambda app, nb=nb, nt=nt, kw=kw, v1=round(vb0, 4), v2=round(b, 4), s=src, du=dual:
                            app.calibrate_gates({nb: {"V0": v1}, nt: dict(kw, V0=v2)}, dual=du, src=s)))
            if np.isfinite(dt):
                actions.append((f"只改厚度 {dt:.3g}",
                                lambda app, n=nt, d=round(dt, 2), s=src: app.calibrate_gates({n: {"d_nm": d}}, src=s)))
            export["cnp_line_from_runs"] = (["slope", "d_slope", "Vt0 (V)", "Vb0 (V)", "d_top (nm)", "D0_Vb (V)", "D0_Vt (V)"],
                                            [[a, da, b, vb0, dt, d0[0] if d0 else np.nan, d0[1] if d0 else np.nan]])
    else:
        ax2.text(0.5, 0.5, "要 ≥ 2 筆有中性點、\n也知道另一閘極電壓\n（名稱裡的 BG=20V，或在逐筆設定表填）",
                 ha="center", va="center", transform=ax2.transAxes, fontsize=9, color="0.4")
        ax2.set_axis_off()
        if ax3 is not None:
            ax3.set_axis_off()
        head.append("還不能畫中性線：要 ≥ 2 筆同時有中性點和另一閘極的固定電壓")
    return Result(text="\n".join(head + lines + notes), cards=cards, actions=actions, export=export, fits=fits,
                  hint="另一個閘極的電壓：名稱裡有 BG=20V、TG=-3V 這種就自動讀；沒有的話在參數區下面的逐筆設定表填")


@analysis("2D", "R vs Vg（電阻）", group=GROUP, icon="Ω", order=210, multi=True, trim=True, item_defaults=_other_defaults,
          modes=("current_bias", "voltage_bias"), conditions=COND, family="resistance", params=[
    P("r0_pct", "R₀ 擬合範圍：|偏壓| ≤ 最大偏壓的 (%)", 5.0,
      tip="零偏壓附近的線性斜率（施加電流 → |I|；施加電壓 V_ds → |V|）"),
    P("rn_pct", "R_N 擬合範圍：|偏壓| ≥ 最大偏壓的 (%)", 80.0, tip="高偏壓（正負兩側平均）的斜率"),
    P("quantity", "顯示", "電阻 R", ["電阻 R", "電導 G = 1/R"]),
    P("yscale", "Y 軸", "linear", ["linear", "log"]),
    P("ratio", "另外畫 R₀ / R_N", True),
    P("x0", X0_PARAM_LABEL, "", raw="", tag="X − {v}"),
    *gate_x_params(),
    P("r_sym", "多筆：右下畫中性點電阻 R_CNP（≥ 6 筆時用左右對稱找 D = 0）", True,
      tip="每筆的中性點峰值電阻就是中性線上不同位置（不同位移場 D）的電阻；沿著中性線應該以 D = 0 左右對稱。"
          "≥ 6 筆而且有明顯的對稱形狀才採用，校正時一起填雙閘極中性點"),
    P("other_v", "另一個閘極的固定電壓（V，這一筆）", "", per_item=True, fill=True,
      tip="選好幾筆時用：每筆的另一個閘極固定在不同電壓 → 中性點 V₀ 對它畫出來就是電荷中性線（斜率 → 頂部厚度）。"
          "空白 = 從名稱讀（例如 BG=20V、TG_10=-3V）"),
], help="每個閘極電壓的零偏壓電阻 R₀ 與高偏壓電阻 R_N（場效應），自動找電荷中性點（R₀ 最大）。施加電流（I→V）或施加電壓（V_ds→I，"
        "2 點 FET 的 Vds × Vg map）都可以：施加電壓時 R = 1 /（dI/dV 的斜率）。"
        "選好幾筆（另一個閘極固定在不同電壓）→ 中性點對另一閘極畫出電荷中性線，不用雙閘極掃描也能得到斜率與頂部厚度。")
def resistance_vs_gate(fig, items, p):
    if len(items) > 1:
        return resistance_multi(fig, items, p)
    it = items[0]
    v0 = load_view(it, manual=p.get("x0"))
    v = convert_view(v0, p, it.info.exp_name)
    m = v.m
    S = v.s_axis
    vb = m.mode == "voltage_bias"
    if vb:                                      # 施加電壓：先擬合 dI/dV（G），R = 1/G
        G0, GN = resistance_vs_slow(m.fast.values, m.z.values, float(p["r0_pct"]), float(p["rn_pct"]))
        with np.errstate(divide="ignore", invalid="ignore"):
            R0, RN = 1 / G0, 1 / GN
    else:
        R0, RN = resistance_vs_slow(m.fast.values, m.z.values, float(p["r0_pct"]), float(p["rn_pct"]))
    bias = "V" if vb else "I"
    o = np.argsort(S)
    conduct = p["quantity"].startswith("電導")
    with np.errstate(divide="ignore", invalid="ignore"):
        Y0, YN = (1 / R0, 1 / RN) if conduct else (R0, RN)
    unit0 = "S" if conduct else "Ω"
    sc, u = si_scale(np.concatenate([Y0[np.isfinite(Y0)], YN[np.isfinite(YN)]]) if np.isfinite(Y0).any() else [1],
                     unit0)
    sym = "G" if conduct else "R"
    if p["ratio"]:
        gs = fig.add_gridspec(1, 2, width_ratios=[1.3, 1])
        ax, ax2 = fig.add_subplot(gs[0]), fig.add_subplot(gs[1])
    else:
        ax, ax2 = fig.add_subplot(), None
    ax.plot(S[o], Y0[o] / sc, "o-", ms=3, label=f"{sym}₀（|{bias}| ≤ {p['r0_pct']:g}%）")
    ax.plot(S[o], YN[o] / sc, "s-", ms=3, label=f"{sym}_N（|{bias}| ≥ {p['rn_pct']:g}%）")
    ax.set_xlabel(v.s_label)
    ax.set_ylabel(f"{sym} ({u})")
    ax.set_yscale(p["yscale"])
    ax.legend(fontsize=8)
    ax.set_title(f"run {it.run_id}")
    if ax2 is not None:
        with np.errstate(divide="ignore", invalid="ignore"):
            ratio = R0 / RN
        ax2.plot(S[o], ratio[o], "o-", ms=3, color="C2")
        ax2.axhline(1, color="0.6", lw=1, ls="--")
        ax2.set_xlabel(v.s_label)
        ax2.set_ylabel("R₀ / R_N")
    g, gu = _gate_text(v)
    lines = [f"run {it.run_id}：{len(S)} 個閘極電壓（{'施加電壓 V→I：R = 1/斜率(dI/dV)' if vb else '施加電流 I→V'}）"]
    if np.isfinite(R0).any():
        kmax, kmin = int(np.nanargmax(R0)), int(np.nanargmin(R0))
        lines.append(f"R₀：最大 {_ohm(R0[kmax])}（{g} = {S[kmax]:+.4g} {gu}）；"
                     f"最小 {_ohm(R0[kmin])}（{g} = {S[kmin]:+.4g} {gu}）")
    if np.isfinite(RN).any():
        lines.append(f"R_N：{_ohm(np.nanmin(RN))} ~ {_ohm(np.nanmax(RN))}")
    nf = neutrality_fit(v0.s_axis * v0.s_scale + v0.origin, R0)
    cnp, dcnp = nf if nf is not None else (None, np.nan)
    if cnp is not None:
        lines.append(f"電荷中性點（R₀ 的峰，整個峰擬合）：{plain(v0.m.slow.sym)} = {_pm(cnp, dcnp)}"
                     f" → 可以填到「工具 → ⚡ 閘極換算」的 V₀（{v0.m.slow.name}）")
    elif np.isfinite(R0).sum() >= 5:
        lines.append(f"電荷中性點：找不到（{EV.bump(v0.s_axis, R0)[1] or 'R₀ 最大的地方在掃描範圍的邊上'}）")
    if v.note:
        lines.append(v.note)
    rows = [[s, a, b] for s, a, b in zip(S[o], R0[o], RN[o])]
    cards = []
    if np.isfinite(R0).any():
        cards.append(("R₀", f"{_ohm(np.nanmin(R0))} ~ {_ohm(np.nanmax(R0))}"))
    if np.isfinite(RN).any():
        cards.append(("R_N", f"{_ohm(np.nanmedian(RN))}（中位數）"))
    if cnp is not None:
        cards.append(("中性點 V₀", _pm(cnp, dcnp)))
    cards += gate_cards(v0, p)
    actions = []
    if cnp is not None:
        gname = v0.m.slow.name
        actions.append((f"V₀ 填中性點 {cnp:+.4g} V（{gname}）",
                        lambda app, n=gname, val=round(cnp, 4), rid=it.run_id:
                        app.calibrate_gates({n: {"V0": val}}, src=f"R vs Vg 中性點 run {rid}")))
    fits = [FR.make("中性點", [FR.par("V₀", cnp, dcnp, "V", offset=True)], r2=np.nan, run=it.run_id)] if cnp is not None else []
    return Result(text="\n".join(lines), cards=cards, actions=actions, fits=fits,
                  export={"R_vs_Vg": ([plain(v.s_label), "R0 (Ohm)", "RN (Ohm)"], rows)})
