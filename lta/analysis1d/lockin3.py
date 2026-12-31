"""lock-in 量測一次看三張：直流 V–I、dV/dI（lock-in 讀數 ÷ 交流激發）、相位（v2.70.0，使用者 2026-12-17）。

同一筆 run 通常有三個量測值：meas_voltage_K2（直流電壓）、meas_voltage_Lockin1（lock-in 的振幅）、meas_voltage_Lockin1_P（相位）。
交流激發照 core/pipeline.lockin_amp 的順序自動找：這一筆手動填的 → 量測時的儀器設定（appl_current_AC）→ 實驗名稱的
Iac=… / lockin_1e-9 → 資料庫檔名的 lockin_1e-9 → 1 nA（並提醒）。
橫軸可以換成直流電壓：每一點的 dV/dI（lock-in）對到同一點量到的直流 V（看 MAR、能隙用，不用積分）。
這個功能直接讀原始的三個通道（不經過「🧪 資料處理」）。
"""
from __future__ import annotations

import re
from dataclasses import replace

import numpy as np

from ..core import gapless as GL
from ..core import pipeline as PL
from ..core.measurement import is_lockin_name, si_scale
from ..core.registry import LOCKIN_AMP, P, Result, analysis, item_value
from .derivative import MAR_PARAMS, _mar_setup, _mar_marks
from ._common import contrast_color, add_erasable, SPIKE_X, mark_removed
from .curve import ITEM_OFFSET
from ..core import spikes as SP

NAME = "lock-in 三張（V–I、dV/dI、相位）"
PANELS = ["三張都畫", "V–I + dV/dI", "dV/dI + 相位", "只畫 dV/dI"]
XAXES = ["I（施加的電流）", "V（直流電壓：dV/dI 對 V）"]


channels = PL.lockin_channels          # (直流電壓, lock-in 振幅, 相位)：放在 core/pipeline（清單的「〰?」也用）


def _requires(info):
    return not getattr(info, "is_2d", False) and channels(info.measured, info.units)[1] is not None


def _col(ds, name, despike=True):
    """(施加的電流, 這個量測值)：量測值分開存（tables）時用它自己的那幾列。
    despike：「⌫ 修 noise」移除的點換成 NaN（v2.72.0；原始資料不動）。"""
    x = ds.setpoints[0]
    tbl = (getattr(ds, "tables", None) or {}).get(name) or ds.data
    v = np.asarray(tbl[name], float)
    if despike:
        v = SP.apply(v, getattr(ds, "run_id", -1), name)
    return np.asarray(tbl[x], float), v


def _pos(v):
    try:
        v = float(str(v).strip())
        return v if v > 0 and np.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def amp_of(it, p=None):
    """這一筆的交流激發振幅和來源：這個功能的逐筆表填的 → 這裡填的「全部改成」→「〰 每筆的激發振幅」→ 自動
    （儀器設定 appl_current_AC → 名稱 → 檔名）。只改分析用的數字，原始資料、檔名都不動。"""
    p = p or {}
    v = _pos(item_value(p, "iac_run", it, ""))
    if v:
        return v, "這一筆在表格改的"
    v = _pos(p.get("iac_all"))
    if v:
        return v, "這裡填的（全部）"
    return PL.lockin_amp({}, getattr(it.info, "exp_name", ""), LOCKIN_AMP.get(it.run_id), PL.auto_ac(it.info))


def parse_spikes(text):
    """「81:120, 81:121, 82:7」→ {81: {120, 121}, 82: {7}}（移除的跳點：run:第幾個點）。"""
    out = {}
    for t in str(text or "").replace("，", ",").split(","):
        t = t.strip()
        if ":" not in t:
            continue
        a, b = t.split(":", 1)
        try:
            out.setdefault(int(a), set()).add(int(b))
        except ValueError:
            continue
    return out


def find_spikes(y, k=6.0, w=7):
    """自動找跳點（放在 core/spikes.find，所有功能共用）。"""
    return SP.find(y, k, w)


def numeric_dvdi(I, V, window=11):
    """直流 V–I 的數值微分 dV/dI（內插到等間距、Savitzky–Golay 一次微分；去程回程合在一起照電流排）：回傳 (I, dV/dI)。"""
    from scipy.signal import savgol_filter
    from ..core.common import clean_sort
    I, V = np.asarray(I, float), np.asarray(V, float)
    ok = np.isfinite(I) & np.isfinite(V)
    if ok.sum() < 7:
        return np.array([]), np.array([])
    xs, ys = clean_sort(I[ok], V[ok], True)
    if len(xs) < 7 or xs[-1] <= xs[0]:
        return np.array([]), np.array([])
    g = np.linspace(xs[0], xs[-1], len(xs))
    vg = np.interp(g, xs, ys)
    w = max(5, int(window or 11))
    w += 1 - w % 2
    w = min(w, len(g) - (1 - len(g) % 2))
    return g, savgol_filter(vg, w, 2, deriv=1, delta=g[1] - g[0])


def bad_phase(ph, tol):
    """相位偏離中位數超過 tol 度的點（True = 那裡的 dV/dI 不可信）；tol ≤ 0 → 全部 False。"""
    ph = np.asarray(ph, float)
    if tol is None or tol <= 0 or not np.isfinite(ph).any():
        return np.zeros(len(ph), bool)
    dev = np.abs((ph - np.nanmedian(ph) + 180.0) % 360.0 - 180.0)    # 跨過 ±180° 也算對
    return ~(dev <= tol)


def _spans(x, mask):
    """mask 連續為 True 的 x 區段 [(lo, hi)]（照 x 排序後）。"""
    o = np.argsort(x)
    xs, ms = np.asarray(x)[o], np.asarray(mask)[o]
    out, start = [], None
    for k, m in enumerate(ms):
        if m and start is None:
            start = k
        if (not m or k == len(ms) - 1) and start is not None:
            end = k if m else k - 1
            out.append((xs[start], xs[end]))
            start = None
    return out


def dc_at(ds, dc, I):
    """直流電壓在電流 I 的值（直流和 lock-in 同一列存的就直接用；不然照電流內插）。"""
    Id, Vd = _col(ds, dc)
    if len(Id) == len(I) and np.allclose(Id, I, equal_nan=True):
        return Vd
    ok = np.isfinite(Id) & np.isfinite(Vd)
    o = np.argsort(Id[ok])
    return np.interp(I, Id[ok][o], Vd[ok][o], left=np.nan, right=np.nan)


@analysis("1D", NAME, group="看圖", icon="〰", order=35, modes=("current_bias",), requires=_requires, params=[
    P("panels", "畫哪幾張", PANELS[0], PANELS, tip="上下排、共用橫軸：直流 V–I、dV/dI（lock-in ÷ 交流激發）、相位"),
    P("lk_x", "橫軸", XAXES[0], XAXES,
      tip="V = 每一點的 dV/dI 對到同一點量到的直流電壓（K2）：看 MAR、能隙用；超導段會擠在 V = 0"),
    P("offset", "疊圖平移（dV/dI 那張，Y 軸單位/條）", 0.0,
      tip="好幾筆時 dV/dI 每一條往上移多少（照 dV/dI 那張 Y 軸的單位，例如 kΩ）；和圖上方「通用設定」的「疊圖平移、⇕ 自動、✎ 逐條」同一個"),
    ITEM_OFFSET,
    P("iac_all", "I_ac 全部改成（A，空白 = 自動）", "",
      tip="dV/dI = lock-in 讀數 ÷ I_ac。檔名寫錯時在這裡改（只改分析用的數字，原始資料和檔名都不動）；"
          "只改某一筆：逐筆設定表的「I_ac（這一筆）」"),
    P("iac_run", "I_ac（這一筆，A）", "", per_item=True, tip="只改這一筆的交流激發；空白 = 照上面的順序自動找"),
    P("aux_formula", "圖上寫 dV/dI 怎麼算（÷ 多少 I_ac）", False, aux=True, shared=True,
      tip="dV/dI 那張的左上角寫「dV/dI = V_lock-in ÷ I_ac（… A）」（文字結果一定有寫）"),
    P("lk_spikes", "（v2.71 的）移除的跳點 run:第幾點", "",
      tip="v2.71.0 早期在這裡記的跳點（還是會拿掉）。現在改成圖上方的「⌫ 修 noise」：記在那一筆資料上，所有功能都一起拿掉；"
          "按結果下面的「搬到共用的跳點」就搬過去"),
    P("phase_lim", "相位只畫 ±（度，0 = 全部）", 0.0,
      tip="正常態很遠的地方相位會亂跳（±180°），只看中間時填例如 30"),
    P("aux_k2", "和 K2 的數值微分疊在一起比（虛線）", False, aux=True, shared=True,
      tip="dV/dI 那張多一條虛線：直流 V–I（K2）的數值微分。兩條應該重疊；整條差一個倍數 = I_ac 抓錯。"
          "不畫時比例一樣會算（結果卡「lock-in ÷ 數值微分」、文字結果）"),
    P("cmp_win", "數值微分平滑（點）", 11,
      tip="Savitzky–Golay 的點數，越大越平滑"),
    P("aux_phase", "相位亂跳的地方標灰色", False, aux=True, shared=True,
      tip="相位偏離中位數太多的那幾段，在 dV/dI 上蓋灰色：那裡 lock-in 沒鎖好，dV/dI 不可信（文字結果一定會寫有幾點）"),
    P("phase_tol", "相位偏離超過（度）算亂跳", 20.0, tip="相位偏離中位數超過幾度算亂跳（文字結果、灰色都照這個）"),
    *[replace(q, active=(lambda p: p.get("lk_x") == XAXES[1]), needs="「橫軸」選 V")
      for q in MAR_PARAMS if q.key != "xnorm"],
], help="lock-in 量測一次看三張：直流 V–I、dV/dI = lock-in 讀數 ÷ 交流激發（自動找 appl_current_AC、名稱或檔名的 lockin_1e-9）、"
        "相位；橫軸可以換成直流電壓（dV/dI 對 V）。")
def lockin3(fig, items, p):
    show = {PANELS[0]: ("dc", "ac", "ph"), PANELS[1]: ("dc", "ac"), PANELS[2]: ("ac", "ph"),
            PANELS[3]: ("ac",)}.get(p.get("panels"), ("dc", "ac", "ph"))
    by_v = p.get("lk_x") == XAXES[1]
    rows, lines, warn, bad_amp = [], [], [], []
    spikes = parse_spikes(p.get("lk_spikes"))
    data = []
    for it in items:
        ds = it.ds
        dc, ac, ph = channels(ds.dependents, ds.units)
        if ac is None:
            lines.append(f"run {it.run_id:>4}  沒有 lock-in 通道，略過")
            continue
        I, Vac = _col(ds, ac, despike=False)
        amp, src = amp_of(it, p)
        if src == PL.LOCKIN_SRC_NONE:
            warn.append(it.run_id)
        Vdc = dc_at(ds, dc, I) if dc else None
        Iph, Ph = _col(ds, ph) if ph else (None, None)
        R_raw = Vac / amp
        gone = sorted(i for i in (set(spikes.get(it.run_id, ())) | SP.removed(it.run_id, ac)) if 0 <= i < len(R_raw))
        R = R_raw.copy()
        R[gone] = np.nan                                # 移除的跳點：只在分析裡拿掉（原始資料不動）
        data.append(dict(it=it, I=I, R=R, R_raw=R_raw, gone=gone, Vdc=Vdc, Iph=Iph, Ph=Ph, amp=amp, src=src, dc=dc,
                         ph=ph, ac=ac))
    if not data:
        raise ValueError("選的資料沒有 lock-in 通道（名稱有 Lockin 的量測值）")
    if by_v and any(d["Vdc"] is None for d in data):
        raise ValueError("要用直流電壓當橫軸，這筆要有直流電壓的通道（例如 meas_voltage_K2）；橫軸改回「I」")
    show = tuple(k for k in show if k != "dc" or any(d["Vdc"] is not None for d in data))
    show = tuple(k for k in show if k != "ph" or any(d["Ph"] is not None for d in data)) or ("ac",)
    axes = fig.subplots(len(show), 1, sharex=True, squeeze=False)[:, 0]
    ax = dict(zip(show, axes))
    xs_all = np.concatenate([(d["Vdc"] if by_v else d["I"]) for d in data])
    sx, ux = si_scale(xs_all[np.isfinite(xs_all)], "V" if by_v else "A")
    sR, uR = si_scale(np.concatenate([d["R"] for d in data]), "Ω")
    off_step = float(p.get("offset") or 0.0)            # v2.72.2：和通用設定的「疊圖平移」同一個（Y 軸單位）
    n_cmp = 0
    cmp_on = bool(p.get("aux_k2", False))                # v2.73.0：虛線是輔助（預設不畫）；比例一樣會算
    tol = float(p.get("phase_tol") or 0.0)
    mar, guide, mar_lines = None, {}, []
    if by_v and "ac" in show and (p.get("aux_mar") or p.get("aux_dips")):
        mar = _mar_setup([d["it"] for d in data], [(d["Vdc"], d["R"]) for d in data], dict(p, xnorm=""))
    n_jump = 0
    for k, d in enumerate(data):
        it = d["it"]
        x = (d["Vdc"] if by_v else d["I"]) / sx
        off = float(item_value(p, "item_offset", it, k * off_step) or 0.0)
        if "ac" in ax:
            ax["ac"].plot(*GL.curve(it.run_id, x, d["R"] / sR + off), color=it.color, lw=1.1, label=it.label)   # 原始的照畫
            yR = d["R_raw"] / sR + off
            add_erasable(ax["ac"], it.run_id, d["ac"], x, yR, np.arange(len(yR)))     # 「⌫ 修 noise」點得到每一點
            if d["gone"]:                                    # 移除的跳點：紅 ×（橡皮擦再點一下放回）
                mark_removed(ax["ac"], x[d["gone"]], yR[d["gone"]])
            if d["Vdc"] is not None:                        # ① K2 的數值微分：比例一定算；虛線開了才畫
                gI, gR = numeric_dvdi(d["I"], d["Vdc"], p.get("cmp_win", 11))
                if len(gI):
                    gx = (np.interp(gI, *_sorted(d["I"], d["Vdc"])) if by_v else gI) / sx
                    if cmp_on:
                        ax["ac"].plot(gx, gR / sR + off, ls="--", lw=0.9, color=contrast_color(it.color) if len(data) == 1
                                      else it.color, alpha=0.9, gid="nohover",
                                      label=f"_{it.label}：K2 數值微分")
                        n_cmp += 1
                    far = np.abs(gI) > 0.7 * np.nanmax(np.abs(gI))
                    lk = np.interp(gI[far], *_sorted(d["I"], d["R"]))
                    ratio = np.nanmedian(lk / gR[far]) if far.any() else np.nan
                    d["ratio"] = ratio
            if tol > 0 and d["Ph"] is not None:              # ② 相位亂跳：文字一定寫；灰色開了才蓋
                bad = bad_phase(d["Ph"], tol)
                if p.get("aux_phase", False):
                    xb = (dc_at(it.ds, d["dc"], d["Iph"]) if by_v else d["Iph"]) / sx
                    for lo, hi in _spans(xb, bad):
                        ax["ac"].axvspan(lo, hi, color="0.5", alpha=0.18, lw=0, gid="nohover", zorder=0)
                d["n_bad"] = int(bad.sum())
            if mar is not None:                              # ③ MAR（橫軸是直流 V）
                _mar_marks(ax["ac"], it, d["Vdc"], d["R"] / sR + off, sx, mar, guide, mar_lines, mar["rows"])
        if "dc" in ax and d["Vdc"] is not None:
            sV, _uV = si_scale(np.concatenate([q["Vdc"] for q in data if q["Vdc"] is not None]), "V")
            ax["dc"].plot(*GL.curve(it.run_id, x, d["Vdc"] / sV), color=it.color, lw=1.1, label=it.label)
            Id_, Vd_ = _col(it.ds, d["dc"], despike=False)
            if len(Id_) == len(d["I"]) and np.allclose(Id_, d["I"], equal_nan=True):   # 直流和 lock-in 同一列：直流也能擦
                add_erasable(ax["dc"], it.run_id, d["dc"], x, Vd_ / sV, np.arange(len(Vd_)))
                g_ = sorted(i for i in SP.removed(it.run_id, d["dc"]) if 0 <= i < len(Vd_))
                if g_:
                    mark_removed(ax["dc"], x[g_], Vd_[g_] / sV)
        if "ph" in ax and d["Ph"] is not None:
            xp = (dc_at(it.ds, d["dc"], d["Iph"]) if by_v else d["Iph"]) / sx
            ax["ph"].plot(xp, d["Ph"], color=it.color, lw=0.9, label=it.label)
        R = d["R"]
        far = np.abs(d["I"]) > 0.7 * np.nanmax(np.abs(d["I"]))
        near = np.abs(d["I"]) < 0.05 * np.nanmax(np.abs(d["I"]))
        lines.append(f"run {it.run_id:>4}  {it.label:<14} I_ac = {d['amp']:.3g} A（{d['src']}）"
                     f"　dV/dI：零偏壓附近 {np.nanmedian(R[near]) if near.any() else np.nan:.4g} Ω、"
                     f"兩側 {np.nanmedian(R[far]) if far.any() else np.nan:.4g} Ω")
        lines.append(f"            dV/dI = {d['ac']} ÷ I_ac = V_lock-in ÷ {d['amp']:.4g} A"
                     + (f"；移除了 {len(d['gone'])} 個跳點" if d["gone"] else ""))
        rt = d.get("ratio")
        if rt is not None and np.isfinite(rt):
            ok_r = 0.9 <= rt <= 1.1
            lines.append(f"            lock-in ÷ K2 數值微分（兩側）= {rt:.3g}"
                         + ("（一致，I_ac 抓得對）" if ok_r else f"（不一致：I_ac 可能是 {d['amp'] * rt:.3g} A，"
                                                         "在「〰 每筆的激發振幅」填）"))
            if not ok_r:
                bad_amp.append((it.run_id, d["amp"] * rt))
        if d.get("n_bad"):
            lines.append(f"            相位偏離中位數超過 {tol:g}° 的點：{d['n_bad']} 個（那幾段的 dV/dI 不可信；「＋ 相位亂跳的地方標灰色」看在哪）")
        rows += [[it.run_id, it.T, a, b, c] for a, b, c in
                 zip(d["I"], d["Vdc"] if d["Vdc"] is not None else np.full(len(R), np.nan), R)]
    if mar is not None:
        if mar["show"]:
            for (_n, _sg), pts in guide.items():
                if len(pts) >= 2:
                    xs_, ys_ = zip(*pts)
                    ax["ac"].plot(xs_, ys_, ":", color="0.35", lw=0.9, gid="nohover", zorder=15)
        lines += [""] + mar["head"] + mar_lines
    xl = (f"V ({ux})（直流）" if by_v else f"I ({ux})")
    if "dc" in ax:
        sV, uV = si_scale(np.concatenate([q["Vdc"] for q in data if q["Vdc"] is not None]), "V")
        ax["dc"].set_ylabel(f"V_DC ({uV})")
    if "ac" in ax:
        ax["ac"].set_ylabel("dV/dI" + (" + shift" if off_step else "") + f" ({uR})")
    if "ph" in ax:
        ax["ph"].set_ylabel("相位 (°)")
        lim = float(p.get("phase_lim") or 0.0)
        if lim > 0:
            ax["ph"].set_ylim(-lim, lim)
    axes[-1].set_xlabel(xl)
    leg_ax = ax.get("ac", axes[0])
    if "ac" in ax:
        ax["ac"]._lta_offset_ax = True                   # 「⇕ 自動」「✎ 逐條」平移照這張算
    if len(data) > 1 or n_cmp:                           # 圖例：每筆一條實線 + 一條說明「虛線是什麼」
        from matplotlib.lines import Line2D
        hs = [l_ for l_ in leg_ax.get_lines() if not str(l_.get_label()).startswith("_")]
        if n_cmp:
            hs.append(Line2D([], [], ls="--", lw=0.9, color="0.35",
                             label="虛線 = 直流 K2 的 V–I 數值微分\n（核對 I_ac：和實線重疊 = I_ac 對）"))
        leg_ax.legend(handles=hs, fontsize=8, loc="upper left", bbox_to_anchor=(1.01, 1), borderaxespad=0)
    hint = ""
    if bad_amp:
        hint = (f"run {bad_amp[0][0]} 的 lock-in 和 K2 數值微分差了一個倍數：I_ac 可能是 {bad_amp[0][1]:.3g} A"
                "（「〰 每筆的激發振幅」填，或檔名寫 lockin_…）")
    if warn:
        hint = (f"run {', '.join(map(str, warn[:4]))} 找不到交流激發（先用 1 nA）：資料庫檔名或實驗名稱加 lockin_1e-9，"
                "或「〰 每筆的激發振幅」填")
    head = ["怎麼算：dV/dI = lock-in 量到的電壓振幅 ÷ 交流激發電流 I_ac（單位 V ÷ A = Ω）。",
            "dV/dI 那張：實線 = lock-in 的 dV/dI；虛線 = 直流 K2 的 V–I 自己做數值微分（核對用：兩條重疊 = I_ac 對；"
            "整條差一個倍數 = I_ac 抓錯，下面寫比例和建議的 I_ac）。",
            "I_ac 依序找：這一筆在表格改的 → 參數「I_ac 全部改成」→「〰 每筆的激發振幅」→ 量測時的儀器設定（appl_current_AC）"
            "→ 實驗名稱的 Iac= / lockin_ → 資料庫檔名的 lockin_ → 1 nA。改這裡只影響分析，原始資料、檔名都不動。", ""]
    if "ac" in ax and p.get("aux_formula", False):
        d0_ = data[0]
        ax["ac"].text(0.01, 0.98, f"dV/dI = V_lock-in ÷ I_ac（{d0_['amp']:.3g} A）" + ("…" if len(data) > 1 else ""),
                      transform=ax["ac"].transAxes, ha="left", va="top", fontsize=8, color="0.35", gid="nohover")
    cards = [("I_ac", f"{data[0]['amp']:.3g} A")]
    rt0 = data[0].get("ratio")
    if rt0 is not None and np.isfinite(rt0):
        cards.append(("lock-in ÷ 數值微分", f"{rt0:.3g}"))
    if mar is not None and mar["d0"] > 0:
        cards.append(("Δ(0)", f"{mar['d0'] * 1e3:.4g} meV" + ("（自動）" if mar["auto"] else "")))
    export = {"lockin": (["run_id", "T_K", "I (A)", "V_DC (V)", "dV/dI (Ω)"], rows)}
    if mar is not None and mar["rows"]:
        export["mar_dips"] = (["run_id", "T_K", "Δ(T) (meV)", "谷的 V (mV)", "n ≈ 2Δ/eV"], mar["rows"])
    rid0 = data[0]["it"].run_id
    actions = [(f"✎ 改 run {rid0} 的 I_ac（現在 {data[0]['amp']:.3g} A）…",
                lambda app, r_=rid0, a_=data[0]["amp"]: edit_iac(app, r_, a_))]
    actions.append(("⌫ 自動找跳點（選的每一筆）…", lambda app: app.open_spike_finder()))
    ac0 = {d["it"].run_id: d["ac"] for d in data}
    legacy = {r: sorted(v) for r, v in spikes.items() if v and r in ac0}
    if legacy:
        actions.append((f"⇢ 把這裡記的 {sum(map(len, legacy.values()))} 個跳點搬到共用的（所有功能都拿掉）",
                        lambda app, lg=legacy, a_=ac0: _migrate(app, lg, a_)))
    if n_jump:
        lines.append(f"橫軸是直流 V：電壓跳過去的地方（{n_jump} 處）線斷開，中間沒有量到的點")
    if "ac" in ax:
        hint = (hint + "；" if hint else "") + "跳點：圖上方開「⌫ 修 noise」，點一下或框選選點（紅圈），按 Enter 拿掉（Ctrl+Z 復原）、Esc 取消（原始資料不動）"
    return Result(text="\n".join(head + lines), hint=hint, cards=cards, export=export, actions=actions)


def edit_iac(app, rid, amp):
    """✎ 改這一筆的 I_ac（逐筆設定，只改分析用的數字）。"""
    from tkinter import simpledialog
    v = simpledialog.askstring("改 I_ac", f"run {rid} 的交流激發 I_ac（A，例如 1e-9；空白 = 自動）\n現在：{amp:.4g} A\n"
                               "只改分析用的數字，原始資料和檔名都不動。", initialvalue=f"{amp:g}", parent=app.root)
    if v is None:
        return False
    v = v.strip()
    if v and _pos(v) is None:
        app.status(f"I_ac 要是正的數字（例如 1e-9），收到「{v}」", "warn")
        return False
    app.set_item_value("iac_run", rid, v)
    app._schedule_plot(60)
    app.status(f"run {rid} 的 I_ac " + (f"改成 {v} A" if v else "回到自動") + "（Ctrl+Z 復原）", "ok")
    return True


def _migrate(app, legacy, ac_of):
    """v2.71.0 記在參數 lk_spikes 的跳點 → 共用的（core/spikes.py，記在那一筆資料上），參數清空。"""
    groups = {(int(r), ac_of.get(int(r)) or ""): sorted(v) for r, v in legacy.items() if ac_of.get(int(r))}
    app.toggle_spikes(groups, on=True, msg_prefix="搬到共用的跳點：")
    app.set_params({"lk_spikes": ""}, "（v2.71 的）跳點參數清空")
    return sum(len(v) for v in groups.values())


def _sorted(x, y):
    """照 x 排好、去掉 NaN 的 (x, y)（給 np.interp）。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    ok = np.isfinite(x) & np.isfinite(y)
    o = np.argsort(x[ok])
    return x[ok][o], y[ok][o]
