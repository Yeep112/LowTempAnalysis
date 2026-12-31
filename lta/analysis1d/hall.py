"""霍爾量測（v2.81.0，使用者 2026-12-18 的改進清單第 8 項）：R_xy 對 B 的斜率 → 載子濃度 n、搭配 R_xx 算遷移率 μ，
標量子霍爾平台 ν（h/νe²）。SdH（R_xx 對 1/B 的 FFT → n）放在「FFT 頻譜」的「橫軸換成 1/B」。"""
from __future__ import annotations

import numpy as np

from ..core import evidence as EV
from ..core import fitreport as FR
from ..core import gapless as GL
from ..core import stylekey as SK
from ..core import physics as PH
from ..core.measurement import is_field, si_scale
from ..core.registry import P, Result, analysis
from ..core.linefit import said
from ._common import curves_of, axis_scale, empty_page, fit_range, set_aside, shade_range, SPAN_HINT

NAME = "霍爾 R_xy：載子濃度 n、遷移率 μ、量子霍爾 ν"
NU_LINES = ["不標", "石墨烯（±2, ±6, ±10, ±14）", "整數（1, 2, 3, 4, 6, 8）"]
NU_SETS = {NU_LINES[1]: (2, 6, 10, 14), NU_LINES[2]: (1, 2, 3, 4, 6, 8)}


def _runs(text):
    out = set()
    for t in str(text or "").replace("，", ",").split(","):
        t = t.strip()
        if t.isdigit():
            out.add(int(t))
    return out


NO_I = "量的是電壓、不知道電流：畫的是 V_xy，算不出載子濃度 n。在「偏壓電流」填（例如 1e-8）、實驗名稱寫 I=1e-8，或（用 lock-in 量的）資料處理加「lock-in → dV/dI」"


def _resistance(it, c, current):
    """量測值 → (數值, 說明, 是不是電阻)：本來就是 Ω（lock-in 換成 dV/dI 之後）直接用；量的是電壓就除以偏壓電流
    （填的優先；沒填就讀實驗名稱裡的 I=1e-7，v2.129.0）。不知道電流 → 還是 V：軸寫 V_xy、不算 n
    （v2.165.0：以前當成 Ω 算，n 差一個電流的倍數，圖上還寫 R_xy (Ω)）。"""
    y = np.asarray(c.y.values, float)
    if c.y.unit in ("Ω", "Ohm", "ohm"):
        return y, "", True
    if c.y.unit == "V":
        if current:
            return y / current, "", True
        from ..analysis2d.dualgate import _bias_current
        I = _bias_current(getattr(getattr(it, "info", None), "exp_name", ""))
        if I:
            return y / I, f"量的是電壓：除以實驗名稱裡的電流 I = {I:g} A（不對的話在「偏壓電流」填）", True
        return y, NO_I, False
    return y, f"量測值的單位是 {c.y.unit or '（沒有）'}，不是電阻也不是電壓：沒辦法算載子濃度", False


def antisym(B, R):
    """R_xy 反對稱化：[R(B) − R(−B)]/2（只留 |B| 兩邊都有量到的範圍）；回傳 (B, R_a)。"""
    B, R = np.asarray(B, float), np.asarray(R, float)
    ok = np.isfinite(B) & np.isfinite(R)
    B, R = B[ok], R[ok]
    if B.size < 6 or B.min() >= 0 or B.max() <= 0:
        return B, R
    o = np.argsort(B)
    ub, inv = np.unique(B[o], return_inverse=True)
    ur = np.bincount(inv, weights=R[o]) / np.bincount(inv)
    m = min(-ub[0], ub[-1])
    Bs = ub[(ub >= -m) & (ub <= m)]
    return Bs, 0.5 * (np.interp(Bs, ub, ur) - np.interp(-Bs, ub, ur))


def even_slope(B, R, lo=-np.inf, hi=np.inf):
    """混進來的 R_xx（偶函數的部分 [R(B)+R(−B)]/2）隨磁場變多快：磁場零點差 δ 時，反對稱化會剩下 −δ·dR_s/dB，斜率跟著偏 −2aδ
    （R_s ≈ c + a·B²）。回傳 2a（Ω/T²）；只量一邊 → 0。"""
    B, R = np.asarray(B, float), np.asarray(R, float)
    Bs, Ra = antisym(B, R)
    if Bs.size < 6 or Bs.min() >= 0:
        return 0.0
    ok = np.isfinite(B) & np.isfinite(R)
    ub, inv = np.unique(B[ok], return_inverse=True)
    ur = np.bincount(inv, weights=R[ok]) / np.bincount(inv)
    Re = np.interp(Bs, ub, ur) - Ra
    m = (Bs >= lo) & (Bs <= hi)
    if m.sum() < 6:
        return 0.0
    return 2.0 * float(np.polyfit(Bs[m], Re[m], 2)[0])


def slope_err(B, R, lo=-np.inf, hi=np.inf):
    """反對稱化之後直線擬合的斜率誤差（v2.136.0）：把斜率寫成「每一個原始點 × 權重」的和，誤差照原始點傳遞。
    不等距的磁場、來回掃都對（以前假設等距，不等距時低估約 3 成）。殘差前後有相關（漂移、平滑過）→ 再乘上放大倍數。
    回傳 (誤差, 獨立的點數, 放大倍數)。"""
    B, R = np.asarray(B, float), np.asarray(R, float)
    ok = np.isfinite(B) & np.isfinite(R)
    B, R = B[ok], R[ok]
    ub, inv, cnt = np.unique(B, return_inverse=True, return_counts=True)
    ur = np.bincount(inv, weights=R) / cnt
    Bs, Ra = antisym(B, R)
    m = (Bs >= lo) & (Bs <= hi)
    x, y = Bs[m], Ra[m]
    n = x.size
    sxx = float(((x - x.mean()) ** 2).sum()) if n else 0.0
    if n < 4 or sxx <= 0:
        return float("nan"), n, 1.0
    a, b = np.polyfit(x, y, 1)
    resid = y - a * x - b
    w = (x - x.mean()) / sxx

    def spread(pos, weight, out):
        """pos 落在 ub 的哪兩點之間：權重照內插分給那兩點。"""
        k = np.clip(np.searchsorted(ub, pos) - 1, 0, ub.size - 2)
        f = np.clip((pos - ub[k]) / (ub[k + 1] - ub[k]), 0, 1)
        np.add.at(out, k, weight * (1 - f))
        np.add.at(out, k + 1, weight * f)
        return f
    c = np.zeros(ub.size)
    spread(x, 0.5 * w, c)
    f = spread(-x, -0.5 * w, c)
    # 一個原始點的 σ²：從殘差反推（R_a 是兩點相減除以 2、鏡像那點還是內插的，變異數是 σ²/4·(1 + (1−f)² + f²)）；
    # 來回掃、同一個磁場量了好幾次：平均之後雜訊已經變小，直接用平均後的
    amp = float(np.mean(0.25 * (1 + (1 - f) ** 2 + f ** 2)))
    s2 = float(resid @ resid) / max(n - 2, 1) / amp
    half = resid[x > 0] if (x > 0).sum() >= 10 else resid
    from ..core.fitreport import corr_factor
    corr = corr_factor(half)                              # 正負兩邊是同一份，只看一邊
    corr = corr if corr >= 1.5 else 1.0
    return float(np.sqrt(s2 * (c ** 2).sum())) * corr, int((np.abs(c) > 0).sum()), corr


def bent(B, R, slope, dslope, lo=-np.inf, hi=np.inf):
    """整段擬合的斜率和低磁場三分之一的差很多 = R_xy 不是一條直線（v2.207.0）→ (低磁場的斜率, ±, 到幾 T)；是直線、或點不夠看 → None。"""
    B, R = np.asarray(B, float), np.asarray(R, float)
    m = (B >= lo) & (B <= hi) & np.isfinite(B) & np.isfinite(R)
    top = float(np.max(np.abs(B[m]))) / 3 if m.any() else 0.0
    q = m & (np.abs(B) <= top)
    if not top or q.sum() < 12 or np.ptp(B[q]) < top:
        return None
    f = PH.linfit(B[q], R[q])
    if f is None or not np.isfinite(f["da"]):
        return None
    from ..core.fitreport import corr_factor
    x = B[q] - B[q].mean()
    noise = PH.point_noise(f["resid"][np.argsort(B[q])] if len(f["resid"]) == q.sum() else f["resid"])      # 一點一點的雜訊：低磁場自己就彎的（反常霍爾），殘差大是因為彎，不能拿來當誤差
    d = 1.5 * max(noise, 1e-9 * float(np.ptp(R[q]))) / float(np.sqrt((x ** 2).sum())) * max(corr_factor(f["resid"]), 1.0)      # 反對稱化過的點兩邊是同一份：放大一點；慢慢飄的再放大
    return (f["a"], d, top) if abs(f["a"] - slope) > max(0.1 * abs(slope), 7 * float(np.hypot(d, dslope))) else None


@analysis("1D", NAME, group="霍爾 × 量子振盪", icon="⊥", order=300, fits=True, trim=True, params=[
    P("lo", "擬合範圍下限（X 軸顯示單位，空白 = 全部）", "", tip="低磁場的直線部分；量子霍爾平台出現以前"),
    P("hi", "擬合範圍上限（X 軸顯示單位，空白 = 全部）", ""),
    P("antisym", "反對稱化 R_xy（去掉混進來的 R_xx）", True,
      tip="R_xy(B) 和 R_xy(−B) 相減除以 2：接點沒對齊混進來的 R_xx（偶函數）會消掉；要正負磁場都有量"),
    P("current", "偏壓電流（A；量的是電壓時用，空白 = 讀名稱裡的 I=…）", "",
      tip="例如 1e-8。用 lock-in 量、左邊資料處理有「lock-in → dV/dI」的話留空白"),
    P("rxx_runs", "哪幾筆是 R_xx（run，逗號；算遷移率用）", "",
      tip="一起選的 R_xx 那幾筆：取 B ≈ 0 的電阻 × W/L 當 ρ□，μ = 1/(e·n·ρ□)"),
    P("wl", "樣品寬 / 長 W/L（ρ□ = R_xx·W/L）", 1.0, tip="Hall bar 的通道寬除以兩個電壓接點的距離"),
    P("nu", "標量子霍爾平台 ν（R = h/νe²）", NU_LINES[0], NU_LINES,
      tip="在 R_xy = ±h/νe² 畫虛線：平台對在線上 = 量子霍爾；石墨烯是 ±2、±6、±10…"),
], help="選霍爾的那幾筆（R_xy 對磁場）：低磁場的斜率 R_H → n = 1/(e·R_H)，正 = 電洞、負 = 電子；"
        "一起選 R_xx 的那一筆並填 W/L 就算遷移率 μ。SdH 振盪：「FFT 頻譜」勾「橫軸換成 1/B」。")
def hall(fig, items, p):
    curves = curves_of(items)
    wrong = [(it, c) for it, c in zip(items, curves) if not is_field(c.x.name, c.x.unit)]      # v2.205.0：I–V 以前也算，1 kΩ 的電阻寫成 dV_xy/dB = 1000 V/T
    skipped = [f"run {it.run_id}：橫軸是 {c.x.name or '（沒有名稱）'}（{c.x.unit or '沒有單位'}），不是磁場，沒有算" for it, c in wrong]
    if len(wrong) == len(items):
        empty_page(fig, "橫軸不是磁場，這一頁不適用", "霍爾要 R_xy 對磁場的資料；I–V 的電阻看「電阻 R（直線擬合）」")
        return Result(text="\n".join(["橫軸不是磁場，這一頁不適用：霍爾要 R_xy 對磁場的資料"] + skipped))
    if wrong:
        items, curves = zip(*[(it, c) for it, c in zip(items, curves) if is_field(c.x.name, c.x.unit)])
    sx, xl = axis_scale([c.x for c in curves])
    lo, hi = fit_range(p, sx)
    rxx_ids = _runs(p.get("rxx_runs"))
    try:
        current = float(p["current"]) if str(p.get("current", "")).strip() else 0.0
    except (TypeError, ValueError):
        current = 0.0
    ax = fig.add_subplot(111)
    lines, cards, rows, notes, fits, drawn = [], [], [], skipped, [], None
    rho, drho, doubt = [], [], {}
    for it, c in zip(items, curves):
        if it.run_id not in rxx_ids:
            continue
        R, note, is_r = _resistance(it, c, current)
        B = np.asarray(c.x.values, float)
        ok = np.isfinite(B) & np.isfinite(R)
        if ok.sum() < 2 or not is_r:
            if note:
                notes.append(note)
            continue
        k = np.argsort(np.abs(B[ok]))[:max(3, ok.sum() // 50)]
        r0 = float(np.median(R[ok][k]))
        rho.append(r0 * float(p["wl"]))
        s0 = PH.point_noise(R[ok][np.argsort(B[ok])])                      # B ≈ 0 只有幾個點，用整條的雜訊；中位數的誤差 ≈ 1.25·σ/√n
        drho.append(1.2533 * s0 / np.sqrt(k.size) * float(p["wl"]))
        lines.append(f"run {it.run_id}（R_xx）：B ≈ 0 的 R = {r0:.5g} Ω → ρ□ = {r0 * float(p['wl']):.5g} Ω/□")
        if note:
            notes.append(note)
    rho_sq = float(np.mean(rho)) if rho else None
    d_rho = 0.0                                          # 好幾筆 R_xx：取「各自的誤差」和「彼此差多少」比較大的
    if rho:
        d_rho = float(np.sqrt(np.sum(np.square(drho)))) / len(rho)
        if len(rho) > 1:
            d_rho = max(d_rho, float(np.std(rho, ddof=1)) / np.sqrt(len(rho)))
    fit_main = None
    todo = [(it, c) + _resistance(it, c, current) for it, c in zip(items, curves) if it.run_id not in rxx_ids]
    known = all(q[4] for q in todo)                       # 有一筆不知道電流 → 全部畫電壓（單位才一樣）
    if not known:
        todo = [(it, c, np.asarray(c.y.values, float), "" if ok_ and c.y.unit == "V" else note, ok_) for it, c, _y, note, ok_ in todo]
    unit = "Ω" if known else (todo[0][1].y.unit if todo else "")
    for it, c, *_r in [q for q in todo if not known and q[1].y.unit != unit]:
        notes.append(f"run {it.run_id} 的單位是 {c.y.unit or '（沒有）'}，和前面的 {unit or '（沒有）'} 不一樣，沒有畫在一起")
    todo = [q for q in todo if known or q[1].y.unit == unit]
    q_ = "R_xy" if known else "V_xy" if unit == "V" else "量測值"
    sy, uy = si_scale(np.concatenate([q[2] for q in todo]) if todo else [1.0], unit)
    for it, c, R, note, _k in todo:
        if note:
            notes.append(note)
        B = np.asarray(c.x.values, float)
        R, n_hop = set_aside(ax, B, R, sx, sy, it.label)
        if n_hop:
            lines.append(f"run {it.run_id}：{said(n_hop)}")
        Bp, Rp = (antisym(B, R) if p["antisym"] else (B, R))
        if p["antisym"] and Bp.size == B[np.isfinite(B)].size and (np.nanmin(B) >= 0 or np.nanmax(B) <= 0):
            notes.append(f"run {it.run_id} 只量了一邊的磁場：沒辦法反對稱化，混進來的 R_xx 會直接算進斜率（n 可能差十幾 %）；要準就正負磁場都量")
        raw, = ax.plot(B / sx, R / sy, ".", ms=2, color=it.color, alpha=0.35, gid="nohover", label="_nolegend_")
        if p["antisym"]:                                       # 沒有反對稱化的話，線就是這些點
            SK.note(raw, "淡的點：反對稱化之前", it.label)
        ax.plot(*GL.join(Bp / sx, Rp / sy, gone=~np.isfinite(Rp), small=False), "-", color=it.color, lw=1.2, label=it.label + ("（反對稱化）" if p["antisym"] else ""))
        m = (Bp >= lo) & (Bp <= hi)
        f = PH.linfit(Bp[m], Rp[m])
        if f is None:
            lines.append(f"run {it.run_id}：範圍內的點不夠擬合")
            continue
        RH, dRH, n_pt = f["a"], f["da"], f["n"]
        corr, fit_notes = 1.0, []
        if p["antisym"] and Bp.size and Bp.min() < 0 < Bp.max():     # v2.136.0：照原始點傳遞（不等距、來回掃都對）
            dRH, n_pt, corr = slope_err(B, R, lo, hi)
            if corr > 1:
                fit_notes.append(f"相鄰的點殘差很像（漂移、平滑過，或範圍裡已經不是直線）：± 誤差已經放大 {corr:.1f} 倍")
            off = abs(even_slope(B, R, lo, hi)) * 0.01 / abs(RH) if RH else 0.0      # 磁場零點差 10 mT 的影響
            if off > 0.01 and abs(RH) > 3 * dRH:
                notes.append(f"run {it.run_id}：混進來的 R_xx 隨磁場變很多，反對稱化要 B = 0 準才消得乾淨 —— 磁鐵零點每差 10 mT，n 會差約 {off * 100:.2g} %"
                             "（來回掃一起選可以抵掉大部分）")
        xx = np.array([Bp[m].min(), Bp[m].max()])
        ax.plot(xx / sx, (RH * xx + f["b"]) / sy, "--", color=it.color, lw=1, gid="nohover")
        if fit_main is None:
            fit_main = (f, it)
            drawn = (Bp / sx, Rp / sy)
        if not known:                                    # 不知道電流：只有斜率
            rep = FR.make("直線擬合（不知道電流，算不出 n）", [FR.par(f"d{q_}/dB", RH, dRH, f"{unit or '?'}/T")], k=2, r2=f["r2"], n=n_pt,
                          rmse=float(np.sqrt(np.mean(f["resid"] ** 2))), rmse_unit=unit, notes=fit_notes, run=it.run_id, label=it.label)
            fits.append(rep)
            lines.append(FR.line(rep, low_r2=abs(RH) > 3 * dRH))
            continue
        if not abs(RH) > 3 * dRH:                         # v2.205.0：斜率和 0 分不開 → 沒有霍爾訊號，n、載子種類都說不出來（以前寫「電洞、n = (7 ± 8)×10¹⁶」）
            least = 1.0 / (PH.E * (abs(RH) + 2 * dRH)) * 1e-4 if np.isfinite(dRH) and abs(RH) + 2 * dRH > 0 else np.nan
            rep = FR.make("霍爾直線擬合", [FR.par("R_H", RH, dRH, "Ω/T")], k=2, r2=f["r2"], n=n_pt,
                          rmse=float(np.sqrt(np.mean(f["resid"] ** 2))), rmse_unit="Ω", notes=fit_notes, run=it.run_id, label=it.label)
            fits.append(rep)
            lines.append(FR.line(rep, low_r2=False) + "　斜率和 0 分不開：看不出載子濃度和種類"
                         + (f"（真的是霍爾的話，n 至少 {least:.2g} cm⁻²）" if np.isfinite(least) else ""))
            rows.append([it.run_id, it.T, RH, dRH, np.nan, np.nan, np.nan, np.nan])
            if not cards:
                cards += [("n、載子", EV.NONE), ("R_H", PH.fmt_pm(RH, dRH, "Ω/T"))]
            continue
        n = PH.hall_density(RH)
        dn = abs(n) * dRH / abs(RH) if RH else float("nan")
        kind = "電洞" if n > 0 else "電子"
        mu = PH.mobility(n, rho_sq) if rho_sq else float("nan")
        dmu = mu * float(np.hypot(dRH / RH, d_rho / rho_sq)) if np.isfinite(mu) and RH else float("nan")   # μ = R_H / ρ□
        rep = FR.make("霍爾直線擬合", [
            FR.par("R_H", RH, dRH, "Ω/T"), FR.par("n", abs(n) * 1e-4, dn * 1e-4, "cm⁻²"),
            FR.par("μ", mu * 1e4, dmu * 1e4, "cm²/Vs") if np.isfinite(mu) else None],
            k=2, r2=f["r2"], n=n_pt, rmse=float(np.sqrt(np.mean(f["resid"] ** 2))), rmse_unit="Ω", resid=f["resid"] if corr == 1 else None, notes=fit_notes,
            run=it.run_id, label=it.label)
        fits.append(rep)
        lines.append(FR.line(rep, low_r2=abs(RH) > 3 * dRH) + f"　載子：{kind}" + ("" if cards else "（照 R_H 的正負號：V+、V− 或磁場的正負接反就會相反）"))
        low = bent(Bp, Rp, RH, dRH / corr, lo, hi)          # 整段的誤差不用放大過的：不是直線的時候，放大的就是這件事
        if low is not None:                                # v2.207.0
            n3 = PH.hall_density(low[0])
            say = (f"R_xy 不是一條直線：|B| < {low[2]:.2g} T 的斜率是 {low[0]:.4g} Ω/T" + (f"（n = {PH.sci(abs(n3) * 1e-4)} cm⁻²）" if np.isfinite(n3) else "") + f"、整段是 {RH:.4g} Ω/T，整段的 n 不能用。"
                   f"量子霍爾平台要看低磁場（擬合範圍填 {-low[2] / sx:.3g} ~ {low[2] / sx:.3g}）；兩種載子、反常霍爾要看高磁場那一段的斜率").replace("-", "−")
            notes.append(f"run {it.run_id}：{say}")
            if not cards:
                doubt = {k_: f"run {it.run_id}：{say}" for k_ in ("n", "μ", "R_H")}
        rows.append([it.run_id, it.T, RH, dRH, n, dn, mu, dmu])
        if not cards:
            cards += [("n", PH.fmt_pm(abs(n) * 1e-4, dn * 1e-4, "cm⁻²")), ("載子", kind)]
            if np.isfinite(mu):
                cards.append(("μ", PH.fmt_pm(mu * 1e4, dmu * 1e4, "cm²/Vs")))
            cards.append(("R_H", PH.fmt_pm(RH, dRH, "Ω/T")))
    nus = NU_SETS.get(p["nu"])
    if nus and known:
        y0, y1 = ax.get_ylim()
        for nu in nus:
            for sgn in (1, -1):
                Rq = sgn * PH.plateau_R(nu) / sy
                if min(y0, y1) <= Rq <= max(y0, y1):
                    ax.axhline(Rq, color="0.55", ls=":", lw=0.8, gid="nohover")
                    ax.text(ax.get_xlim()[1], Rq, f" ν={sgn * nu}", fontsize=7, color="0.4", va="center", gid="nohover")
        ax.set_ylim(y0, y1)
    if fit_main is not None:
        f, it = fit_main
        PH.residual_inset(ax, f["x"], f["resid"], sx, sy, data=drawn, skip=("左上",))      # 圖例在左上
    shade_range(ax, lo, hi, sx)
    ax.set_xlabel(xl)
    ax.set_ylabel(f"{q_} ({uy})" if uy else q_)
    SK.add(ax)
    ax.legend(fontsize=7, loc="upper left")
    if not todo:
        lines.append("沒有霍爾的資料：選 R_xy 對磁場的 run（R_xx 的寫在「哪幾筆是 R_xx」）")
    if rxx_ids and not rho:
        notes.append("「哪幾筆是 R_xx」寫的 run 沒有一起選：先在清單一起選")
    text = "\n".join(lines + ([""] + ["⚠ " + n_ for n_ in dict.fromkeys(notes)] if notes else []))
    return Result(text=text, cards=cards, doubt={k_: v for k_, v in doubt.items() if any(c_[0] == k_ for c_ in cards)}, fits=fits, export={"hall": (
        ["run_id", "T (K)", "R_H (Ohm/T)", "dR_H", "n (m^-2)", "dn", "mu (m^2/Vs)", "dmu"], rows)},
        span={"ax": ax, "lo": "lo", "hi": "hi", "label": "擬合範圍"},
        hint="虛線 = 低磁場的直線擬合，角落的小圖是殘差；" + SPAN_HINT)
