"""轉移曲線（FET）：掃閘極電壓、量電流（Vg→I）。

每一筆（來回掃描時去程、回程分開）算：
  Vth   線性區（電流 20–80%）直線外插到 I = 0，或最大跨導處的切線外插（ELR）
  gm    最大跨導 d|I|/dVg
  on/off  最大 |I| ÷ 最小 |I|
  SS    次臨界擺幅 = 1 / max |d log10|I| / dVg|（mV/dec），只看雜訊底以上、半開以下的區域
  μ     場效遷移率 = gm · L / (W · Ci · |Vds|)，Ci = ε0 εr / t_ox（填了 L、W 才算）
  ΔVth  正反掃的 Vth 差（遲滯）
"""
from ..core.quiet import swallowed as _swallowed
import re

import numpy as np
from ..core.lazy import savgol_filter

from ..core.registry import P, Result, analysis
from ..core.measurement import si_scale, plain
from ._common import curves_of, sweep_legs, add_sweep_key

EPS0 = 8.8541878128e-12
_RE_VDS = re.compile(r"(?<![A-Za-z])V(?:ds|sd|_?ds|_?sd)?[_= ]?\s*(-?\d+(?:\.\d+)?)\s*(m?V)(?![A-Za-z])", re.I)


def vds_from_name(name):
    """從實驗名稱讀 Vds，例如「V_1.2V」「Vds=0.5V」「V_-800mV」。讀不到回傳 None。"""
    for m in _RE_VDS.finditer(name or ""):
        v = float(m.group(1)) * (1e-3 if m.group(2).lower() == "mv" else 1.0)
        if v != 0:
            return v
    return None


def _smooth(y, window):
    w = int(window)
    if w >= 5 and len(y) > w:
        w = w if w % 2 else w + 1
        return savgol_filter(y, w, 2)
    return y


VTH_METHODS = ["線性區直線外插（20–80% I_on）", "最大跨導切線（ELR）"]


def fet_metrics(vg, i, smooth=7, ss_window=5, method=VTH_METHODS[0]):
    """一段單向掃描（vg 已經由小到大排好）的 FET 參數。回傳 dict。"""
    vg = np.asarray(vg, float)
    ia = np.abs(np.asarray(i, float))
    ok = np.isfinite(vg) & np.isfinite(ia)
    vg, ia = vg[ok], ia[ok]
    if vg.size > 1 and (np.diff(vg) == 0).any():          # v2.128.0：同一個閘極電壓有好幾點 → 平均（不然 gm 是無限大）
        cut = np.flatnonzero(np.r_[True, np.diff(vg) != 0])
        num = np.diff(np.r_[cut, vg.size])
        vg, ia = vg[cut], np.add.reduceat(ia, cut) / num
    out = dict(vth=np.nan, gm=np.nan, vg_gm=np.nan, i_gm=np.nan, i_on=np.nan, i_off=np.nan, on_off=np.nan,
               ss=np.nan, vg_ss=np.nan, n=len(vg))
    if len(vg) < 5:
        return out
    w = int(smooth) if int(smooth or 0) > 0 else max(7, len(vg) // 20)   # 0 = 自動：約 5% 的點
    w = min(w if w % 2 else w + 1, len(vg) - (0 if len(vg) % 2 else 1))
    ism = _smooth(ia, w)
    dv = np.diff(vg)
    if w >= 5 and dv.size and np.allclose(dv, dv.mean(), rtol=0.05, atol=1e-12) and dv.mean() > 0:
        gm = savgol_filter(ia, w, 2, deriv=1, delta=float(dv.mean()))    # 等間距：直接用 SG 微分（雜訊小）
    else:
        gm = np.gradient(ism, vg)
    k = int(np.nanargmax(np.abs(gm)))
    out.update(gm=float(gm[k]), vg_gm=float(vg[k]), i_gm=float(ism[k]))
    if gm[k] != 0:
        out["vth"] = float(vg[k] - ism[k] / gm[k])
    if method == VTH_METHODS[0]:
        # 線性區：電流在 I_on 的 20–80% 之間、而且在開的那一側，直線擬合 → 斜率 = gm、x 截距 = Vth（雜訊大也穩）
        i_on = float(np.max(ism))
        band = (ism >= 0.2 * i_on) & (ism <= 0.8 * i_on)
        sel = band & ((vg >= np.min(vg[band])) if gm[k] > 0 else (vg <= np.max(vg[band]))) if band.any() else band
        if sel.sum() >= 5:
            slope, icpt = np.polyfit(vg[sel], ia[sel], 1)
            if slope != 0:
                mid = float(np.mean(vg[sel]))
                out.update(gm=float(slope), vg_gm=mid, i_gm=float(slope * mid + icpt), vth=float(-icpt / slope))
    k = int(np.argmin(np.abs(vg - out["vg_gm"]))) if np.isfinite(out["vg_gm"]) else k
    pos = ia[ia > 0]
    if pos.size:
        out["i_on"] = float(np.max(ia))
        out["i_off"] = float(max(np.min(pos), 1e-18))
        out["on_off"] = out["i_on"] / out["i_off"]
        floor = float(np.percentile(pos, 10))
        logi = _smooth(np.log10(np.clip(ia, 1e-18, None)), min(w, 7))     # 在 log 上平滑（指數段不會失真）
        sel = (ia > 3 * floor) & (ia < 0.5 * out["i_on"])
        if np.isfinite(out["vth"]):                     # 次臨界區在 Vth 之前（n 型：Vg < Vth；p 型：Vg > Vth）
            sel &= (vg <= out["vth"]) if out["gm"] > 0 else (vg >= out["vth"])
        w = max(min(int(ss_window), int(sel.sum())), 3)     # 次臨界區點很少時縮小視窗（至少 3 點）
        best = 0.0
        for a in range(0, len(vg) - w + 1):
            seg = slice(a, a + w)
            if not sel[seg].all() or np.ptp(vg[seg]) == 0:
                continue
            slope = np.polyfit(vg[seg], logi[seg], 1)[0]          # decade / V
            if abs(slope) > best:
                best = abs(slope)
                out["vg_ss"] = float(np.mean(vg[seg]))
        if best > 0:
            out["ss"] = 1000.0 / best                             # mV / decade
    return out


def mobility(gm, L_um, W_um, tox_nm, eps_r, vds):
    """場效遷移率 (cm²/V·s)；缺任何一個數字就回傳 nan。"""
    try:
        L, W, t, er, v = float(L_um), float(W_um), float(tox_nm), float(eps_r), float(vds)
    except (TypeError, ValueError):
        return np.nan
    if min(L, W, t, er) <= 0 or v == 0 or not np.isfinite(gm):
        return np.nan
    ci = EPS0 * er / (t * 1e-9)                                     # F/m²
    return abs(gm) * (L * 1e-6) / ((W * 1e-6) * ci * abs(v)) * 1e4


SCALES = ["線性 + log |I| 兩張", "只看線性", "只看 log |I|"]


@analysis("1D", "轉移曲線 FET（Vth、on/off、SS、遷移率）", group="元件（2 點）", icon="⊿", order=200,
          modes=("transfer",), params=[
    P("view", "顯示", SCALES[0], SCALES),
    P("vds", "Vds (V)（空白 = 從實驗名稱讀，例如 V_1.2V）", "",
      tip="算遷移率要用；實驗名稱裡有「V_1.2V」「Vds=0.5V」之類的寫法會自動讀"),
    P("L_um", "通道長度 L (μm)（0 = 不算遷移率）", 0.0),
    P("W_um", "通道寬度 W (μm)", 0.0),
    P("tox_nm", "介電層厚度 t_ox (nm)", 285.0, tip="常見：SiO₂ 285 nm 或 300 nm；hBN 填實際厚度"),
    P("eps_r", "介電常數 εr", 3.9, tip="SiO₂ 3.9、hBN 約 3–4、HfO₂ 約 20、Al₂O₃ 約 9"),
    P("smooth", "跨導平滑點數（0 = 自動）", 0, tip="算跨導 gm 的 Savitzky–Golay 視窗；0 = 自動（約 5% 的點）；雜訊大時加大"),
    P("ss_window", "SS 擬合點數", 5, tip="次臨界擺幅：每次取幾個點做 log|I| 對 Vg 的直線擬合，取最陡的那段"),
    P("vth_method", "Vth 的算法", VTH_METHODS[0], VTH_METHODS,
      tip="線性區直線外插：電流在最大值 20–80% 的區段直線擬合（雜訊大也穩）；最大跨導切線：gm 最大處的切線（ELR）"),
    P("tangent", "畫出外插的直線（Vth）", True),
], help="掃閘極、量電流的資料（Vg→I）：自動算臨界電壓、跨導、on/off、次臨界擺幅；"
        "填通道尺寸可算遷移率；來回掃描時去程、回程分開算遲滯 ΔVth。")
def transfer_curve(fig, items, p):
    curves = curves_of(items)
    view = p["view"]
    panels = {"線性": view != SCALES[2], "log": view != SCALES[1]}
    n_ax = sum(panels.values())
    axs = fig.subplots(1, n_ax, squeeze=False)[0]
    ax_lin = axs[0] if panels["線性"] else None
    ax_log = axs[-1] if panels["log"] else None
    allI = np.concatenate([np.abs(c.y.values[np.isfinite(c.y.values)]) for c in curves])
    si, ui = si_scale(allI, "A")
    lines, rows = [], []
    head = f"{'run':>5} {'方向':<4} {'Vth (V)':>9} {'gm (S)':>11} {'on/off':>10} {'SS (mV/dec)':>12} {'μ (cm²/Vs)':>11}"
    lines.append(head)
    cards_src = []
    for it, c in zip(items, curves):
        vg_all, i_all = c.x.values, c.y.values
        vds = float(p["vds"]) if str(p["vds"]).strip() else vds_from_name(getattr(it.info, "exp_name", ""))
        legs = sweep_legs(vg_all)
        res_legs = []
        for k, (a, b, fwd) in enumerate(legs):
            vg, i = vg_all[a:b], i_all[a:b]
            o = np.argsort(vg)
            vg, i = vg[o], i[o]
            m = fet_metrics(vg, i, p["smooth"], p["ss_window"], p.get("vth_method", VTH_METHODS[0]))
            mu = mobility(m["gm"], p["L_um"], p["W_um"], p["tox_nm"], p["eps_r"], vds) if vds else np.nan
            ls = "-" if fwd else "--"
            lab = it.label if k == 0 else f"_{it.label}"
            for ax in (ax_lin, ax_log):
                if ax is None:
                    continue
                y = np.abs(i) / (si if ax is ax_lin else 1.0)
                if ax is ax_log:
                    y = np.where(y > 0, y, np.nan)
                ln, = ax.plot(vg, y, ls, color=it.color, lw=1.3, label=lab)
                ln.lta_owner_label, ln.lta_back = it.label, not fwd
            if ax_lin is not None and p["tangent"] and np.isfinite(m["vth"]):
                xx = np.array([m["vth"], m["vg_gm"] + 0.3 * (m["vg_gm"] - m["vth"])])
                yy = m["gm"] * (xx - m["vth"]) / si
                ax_lin.plot(xx, yy, ":", color=it.color, lw=1, gid="nohover")
                ax_lin.plot([m["vth"]], [0], "v", color=it.color, ms=6, gid="nohover")
            if ax_log is not None and np.isfinite(m["vg_ss"]):
                j = int(np.argmin(np.abs(vg - m["vg_ss"])))
                ax_log.plot([vg[j]], [abs(i[j])], "o", mfc="none", mec=it.color, ms=7, gid="nohover")
            direction = "去程" if fwd else "回程"
            if len(legs) == 1:
                direction = "單向"
            res_legs.append((fwd, m))
            if not cards_src:
                cards_src.append((m, mu))
            lines.append(f"{it.run_id:>5} {direction:<4} {m['vth']:>9.4g} {m['gm']:>11.3e} {m['on_off']:>10.3g} "
                         f"{m['ss']:>12.4g} {mu:>11.4g}")
            rows.append([it.run_id, it.T, direction, vds, m["vth"], m["gm"], m["i_on"], m["i_off"], m["on_off"],
                         m["ss"], mu])
        f = [m["vth"] for fwd, m in res_legs if fwd]
        bk = [m["vth"] for fwd, m in res_legs if not fwd]
        if f and bk and np.isfinite(f[0]) and np.isfinite(bk[0]):
            lines.append(f"{'':>5} 遲滯 ΔVth = 回程 − 去程 = {bk[0] - f[0]:+.4g} V")
        if not vds and float(p["L_um"] or 0) > 0:
            lines.append(f"{'':>5} （run {it.run_id} 讀不到 Vds：在參數填 Vds 才能算遷移率）")
    xl = f"{plain(curves[0].x.sym) if hasattr(curves[0].x, 'sym') else 'Vg'} (V)"
    try:
        from ..core.measurement import symbol
        xl = f"{symbol(curves[0].x.name, 'V')} (V)"
    except Exception:
        _swallowed()
    if ax_lin is not None:
        ax_lin.set_xlabel(xl)
        ax_lin.set_ylabel(f"|I| ({ui})")
        ax_lin.set_ylim(bottom=0)
    if ax_log is not None:
        ax_log.set_yscale("log")
        ax_log.set_xlabel(xl)
        ax_log.set_ylabel("|I| (A)")
    main = ax_lin if ax_lin is not None else ax_log
    keyed = add_sweep_key(main)
    if len(items) > 1 or keyed:
        main.legend(fontsize=8)
    lines.append("")
    lines.append(("Vth：電流 20–80% 線性區直線外插（▼）" if p["vth_method"] == VTH_METHODS[0]
                  else "Vth：最大跨導處的切線外插（▼）") + "；SS：○ 處最陡的次臨界斜率；"
                 "μ = gm·L / (W·Ci·|Vds|)，Ci = ε0·εr / t_ox")
    cards = []
    if cards_src:
        m0, mu0 = cards_src[0]
        if np.isfinite(m0["vth"]):
            cards.append(("Vth", f"{m0['vth']:.4g} V"))
        if np.isfinite(m0["on_off"]):
            cards.append(("on/off", f"{m0['on_off']:.3g}"))
        if np.isfinite(m0["ss"]):
            cards.append(("SS", f"{m0['ss']:.4g} mV/dec"))
        if np.isfinite(mu0):
            cards.append(("μ", f"{mu0:.4g} cm²/Vs"))
    return Result(text="\n".join(lines), cards=cards, export={"fet": (
        ["run_id", "T_K", "direction", "Vds_V", "Vth_V", "gm_S", "I_on_A", "I_off_A", "on_off", "SS_mV_per_dec",
         "mobility_cm2_per_Vs"], rows)})
