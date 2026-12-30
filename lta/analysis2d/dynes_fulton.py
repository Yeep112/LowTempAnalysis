"""Fraunhofer → 超電流分布 J(x)（Dynes–Fulton）。

接在「切換電流 Ic vs B」之後：先從 V(B, I) 找每個磁場的 Ic，再把 Ic(B) 當成 J(x) 的傅立葉轉換的大小反推 J(x)：
    Ic(β) = | ∫ J(x) e^{iβx} dx |，β = 2π Φ/Φ₀ = 2π (B − B₀)/ΔB，x 以接面寬度 W 為單位（−½ … ½）。

兩種方法：
  標準 Dynes–Fulton：假設 J(x) 對稱（實數、偶函數）→ 傅立葉轉換是實數，每過一個最小值換一次正負號，
                     帶號的 Ic(β) 做反傅立葉轉換就是 J(x)。
  最小相位（Hilbert）：由 ln|Ic| 的 Hilbert 轉換求相位（倒頻譜法），可以得到不對稱的 J(x)；
                     但只決定到 x ↔ −x 的鏡像，位置以質心為 0。

兩種方法的共同前提（介面上一併提醒）：正弦的電流–相位關係、短接面（磁場均勻穿透、自場可忽略）、
相位沿 x 線性（均勻的有效磁穿透長度）、Ic 的最小值接近 0。不成立時會出現負的 J(x)、接面外有大量電流等不合物理的結果。
"""
import numpy as np

from ..core.registry import P, Result, analysis, sharp
from ..core import fraun
from ..core.brief import brief
from . import _izero as I0
from ._common import (IC_SECTION, fraunhofer_fit, auto_slope, cmap_param, RANGES, IC_METHODS, IC_EDGE_M, IC_TRACE_M, add_map, color_limits, switching_current, to_float,
                      ic_find_params, ic_rows, bg_on, is_slope_method, pre_order, origin_note, resolve_threshold, auto_threshold_text, IC_THERMAL,
                      thermal_rows, thermal_text)

BRANCHES = ["Ic+", "|Ic−|", "平均 (Ic+ + |Ic−|)/2"]
METHODS = ["標準 Dynes–Fulton（假設 J(x) 對稱）", "最小相位（Hilbert，可以不對稱）"]
PADS = ["4", "8", "16", "32"]

LIMITS = ("Dynes–Fulton 的前提：① 正弦的電流–相位關係（sinusoidal CPR）；② 短接面：W 比 Josephson 穿透深度小、"
          "磁場均勻穿透、自場可忽略；③ 相位沿接面線性（有效磁穿透長度均勻，沒有磁通渦旋被困住）；"
          "④ Ic(B) 的最小值接近 0。標準方法另外假設 J(x) 對稱（只用 Ic(B) 的對稱部分）。"
          "週期 ΔB = Φ₀ /（W × 有效磁穿透長度）決定 x 的刻度：均勻的接面用和「切換電流」同一套的擬合；不均勻的照整個圖案推。"
          "「電流中間多、兩邊少」和「比較窄的均勻接面」的圖案幾乎一樣，分不出來（ΔB 可能差到三成）；知道接面幾何時請手動填 ΔB。"
          "已有論文指出，這些前提不成立的接面（例如非正弦 CPR、相位非線性、不均勻的穿透長度）用這個標準方法會得到"
          "負的 J(x)、接面外有電流等不合物理的結果；最小相位法也只決定到左右鏡像。請把結果當作定性參考，並和其他量測交叉比對。")
HINT = "⚠ 反推 J(x) 的前提：正弦 CPR、短接面、相位線性、Ic 最小值≈0；出現負的 J 或接面外有電流 = 前提不成立（詳見文字結果）"


def _ic_branches(m, thr):
    I, V = m.fast.values, m.z.values
    n = len(I)
    icp = np.array([switching_current(I[k], V[k], thr) for k in range(n)])
    icn = np.array([switching_current(-I[k], -V[k], thr) for k in range(n)])
    return icp, icn


def _ic_shared(it, m, p, note=None):
    """v2.67.0：和「切換電流 Ic vs B」同一套「切換電流怎麼找」（門檻 / 斜率 / 描邊、扣背景）。回傳 (Ic+, |Ic−|) SI（照設定的電流：零點由呼叫的那一頁扣）。"""
    method, p = p.get("ic_method", IC_METHODS[0]), I0.without(p)
    if method == IC_EDGE_M:
        from .ic_edges import extract
        ex = extract(it, p, shift=False)
        return np.asarray(ex["p"], float), np.abs(np.asarray(ex["n"], float))
    if method == IC_TRACE_M:                                         # v2.167.0：和「描出隨磁場變的 Ic」同一套（兩張拼起來的不看手動改過的點：編號是原本那張的）
        from .switch_compare import traced, traced_map
        got, why = traced(it, p) if m is it.map2d() else traced_map(m, p)
        if note is not None:
            note.append("⚠ " + why if got is None else "切換電流：描出隨磁場變的那條（不理一直不動的橫線）")
        if got is not None:
            return got
        method = IC_METHODS[0]
    zo = 1 if pre_order(m) == 1 else 0
    bg = bg_on(p) and not is_slope_method(method) and not zo
    I_, V_, thr = m.fast.values, m.z.values, 5e-4
    if not zo and not is_slope_method(method):                       # v2.163.0：門檻 0 = 自動
        thr, V_, auto_thr = resolve_threshold(p.get("thr"), I_, V_, bg=bg)
        if auto_thr and note is not None:
            note.append("切換電流：電壓門檻 " + auto_threshold_text(auto_thr))
    sm, win = int(p.get("ic_smooth") or 0), int(p.get("ic_win") or 5)
    a, b = ic_rows(I_, V_, method, thr, sm, True, win, zo, bg)
    if not zo and not is_slope_method(method) and not np.isfinite(a).any() and not np.isfinite(b).any():
        found = auto_slope(m.fast.values, m.z.values, True, sm, win)     # 門檻比整張圖的電壓都大（v2.134.0）
        if found is not None:
            if note is not None:
                note.append(f"⚠ 門檻 {thr * 1e3:g} mV 比整張圖的電壓都大 → 這次自動改用「斜率變化最大」（參數沒有改）")
            return found
    if not zo and method == IC_THERMAL:                              # v2.164.0
        fit = thermal_rows(method, m.fast.values, m.z.values, a, True)
        if note is not None:
            note.append(thermal_text(fit, getattr(it, "T", None)))
        if fit and fit["ok"]:
            return fit["p"], fit["n"]
    return a, b


def _minima(b, ic, dB):
    """在 b = ±dB, ±2dB … 附近找實際的最小值位置（±35% 範圍內），回傳 (正側, 負側) 的位置。"""
    out = {1: [], -1: []}
    if not np.isfinite(dB) or dB <= 0:
        return out
    for side in (1, -1):
        n = 1
        while n < 200:
            t = side * n * dB
            if (side > 0 and t > np.nanmax(b) + 0.35 * dB) or (side < 0 and t < np.nanmin(b) - 0.35 * dB):
                break
            win = np.abs(b - t) <= 0.35 * dB
            win &= np.isfinite(ic)
            out[side].append(float(b[win][np.argmin(ic[win])]) if win.any() else t)
            n += 1
    return out


def auto_period(b, ic):
    """從中央主峰兩側的第一個最小值（主峰寬 2ΔB）與旁邊各峰的間距（ΔB）估週期。"""
    from scipy.signal import find_peaks
    ok = np.isfinite(ic)
    b, ic = b[ok], ic[ok]
    if b.size < 7:
        return np.nan
    o = np.argsort(b)
    b, ic = b[o], ic[o]
    k = 3 if b.size > 30 else 1
    sm = np.convolve(np.pad(ic, (k, k), mode="edge"), np.ones(2 * k + 1) / (2 * k + 1), mode="valid")
    idx, _ = find_peaks(-sm, prominence=0.04 * np.nanmax(sm))
    mins = b[idx]
    right, left = mins[mins > 0], mins[mins < 0]
    cands = []
    if right.size and left.size:
        cands.append((right[0] - left[-1]) / 2)
    elif right.size:
        cands.append(right[0])
    elif left.size:
        cands.append(-left[-1])
    for side in (right, left[::-1]):
        if side.size > 1:
            cands += list(np.abs(np.diff(side)))
    cands = [c for c in cands if c > 0]
    return float(np.median(cands)) if cands else np.nan


def _flips(b, ic, sign):
    """正負號在哪裡換（b 由小到大）：換號的兩點裡 Ic 比較小的那一點 → {1: 正側由近到遠, −1: 負側}。"""
    o = np.argsort(b)
    b, ic, sign = b[o], ic[o], sign[o]
    k = np.flatnonzero(sign[1:] * sign[:-1] < 0)
    at = [float(b[j] if ic[j] <= ic[j + 1] else b[j + 1]) for j in k]
    return {1: sorted(v for v in at if v > 0), -1: sorted((v for v in at if v < 0), reverse=True)}


def _grid(beta, ic, pad):
    """不等間距的 Ic(β) → 對稱的均勻格點（只用對稱部分），補零到 pad 倍。回傳 (β 格點, Ic 偶部分, 補零後長度)。"""
    ok = np.isfinite(beta) & np.isfinite(ic)
    beta, ic = beta[ok], ic[ok]
    o = np.argsort(beta)
    beta, ic = beta[o], ic[o]
    bmax = min(np.max(beta), -np.min(beta)) if np.min(beta) < 0 < np.max(beta) else np.max(np.abs(beta))
    step = np.median(np.diff(beta)) if beta.size > 1 else 0.1
    step = max(float(step), 1e-6)
    n = int(np.ceil(bmax / step))
    g = np.arange(-n, n + 1) * step
    fwd = np.interp(g, beta, ic, left=np.nan, right=np.nan)
    bwd = np.interp(-g, beta, ic, left=np.nan, right=np.nan)
    even = np.where(np.isfinite(fwd) & np.isfinite(bwd), (fwd + bwd) / 2,
                    np.where(np.isfinite(fwd), fwd, bwd))
    even = np.nan_to_num(even, nan=0.0)
    total = 1 << int(np.ceil(np.log2(max(len(g) * pad, 64))))
    return g, even, total, step


def _to_x(spec_centered, total, step):
    """置中的頻譜（長度 len(g)）→ 補零 → J(x)。x 以 W 為單位。"""
    full = np.zeros(total, complex)
    n = len(spec_centered)
    s = total // 2 - n // 2
    full[s:s + n] = spec_centered
    J = np.fft.fftshift(np.fft.ifft(np.fft.ifftshift(full))) * total * step / (2 * np.pi)
    x = (np.arange(total) - total // 2) * 2 * np.pi / (total * step)
    return x, J


def dynes_fulton_standard(g, signed, total, step):
    x, J = _to_x(signed, total, step)
    return x, J.real


def dynes_fulton_minphase(g, amp, total, step):
    """倒頻譜法求最小相位：ln|F| → 倒頻譜 → 只留「因果」的一半 → exp → 有相位的頻譜。"""
    floor = 1e-3 * max(np.max(amp), 1e-30)
    full = np.full(total, floor)
    n = len(amp)
    s = total // 2 - n // 2
    full[s:s + n] = np.maximum(amp, floor)
    logA = np.log(np.fft.ifftshift(full))                  # FFT 的順序（β = 0 在第 0 個）
    c = np.fft.ifft(logA).real
    fold = np.zeros(total)
    fold[0] = c[0]
    fold[1:total // 2] = 2 * c[1:total // 2]
    fold[total // 2] = c[total // 2]
    F = np.exp(np.fft.fft(fold))                            # |F| = 原本的大小，相位 = 最小相位
    J = np.fft.fftshift(np.fft.ifft(F)) * total * step / (2 * np.pi)
    x = (np.arange(total) - total // 2) * 2 * np.pi / (total * step)
    J = J.real
    w = np.abs(J)
    cx = float(np.sum(x * w) / np.sum(w)) if np.sum(w) > 0 else 0.0
    return x - cx, J


def back_calc(x, J, beta, half=0.5):
    """只用接面內（|x| ≤ ½ W）的 J(x) 算回 Ic(β)：和量到的比較，越接近代表越自洽。"""
    keep = np.abs(x) <= half
    if not keep.any():
        return np.full_like(beta, np.nan)
    xs, js = x[keep], J[keep]
    dx = float(np.median(np.diff(xs))) if xs.size > 1 else 1.0
    return np.abs(np.exp(1j * np.outer(beta, xs)) @ js) * dx


HOWS = ["照整個圖案擬合（和「切換電流」同一套）", "最小值的間距（v2.178.0 以前）"]


def _old_how(saved, whole):
    """以前存的結果檔沒有這個參數 → 照以前的，數字才對得上。"""
    return HOWS[1] if whole else None


def _edge_params():
    from .ic_edges import edge_params
    from .switching import _trace_params
    return edge_params(active=lambda p: p.get("ic_method") == IC_EDGE_M, needs="切換電流選「描邊」") + _trace_params()


def _warm(items, p, progress):
    """描線先在背景算好（v2.205.0；大張的圖 0.3～0.9 秒，畫面不會停住）。"""
    if p.get("ic_method") == IC_TRACE_M:
        from .ic_trace import _warm as warm
        warm(items, dict(p, tr_iv=False), progress)


@analysis("2D", "超電流分布 J(x)（Dynes–Fulton）", group="算物理量（週期、電流分布）", icon="∫", order=141, multi=False,
          needs_sc="Ic、J(x)", modes=("current_bias",), conditions=("field",), compute=_warm, params=[
    *ic_find_params(IC_TRACE_M, thr_old=("df_thr",)),      # v2.204.0：預設描線（編的資料：小的 Ic 用門檻會偏大三到九成）
    *_edge_params(),
    I0.param(IC_SECTION),
    P("df_branch", "用哪一支 Ic", BRANCHES[2], BRANCHES,
      tip="平均可以減少遲滯、雜訊的影響；兩支差很多時代表有自場或不對稱，DF 的結果要小心"),
    P("df_x0", "中心 B₀（慢軸單位，例如 mT；空白 = 自動）", "",
      tip="Fraunhofer 主峰的中心；有殘留磁場時主峰不在 0。自動 = 擬合出來的中心"),
    P("df_period", "週期 ΔB（慢軸單位；空白 = 自動）", "",
      tip="均勻接面相鄰兩個最小值的距離（主峰寬 2ΔB）。ΔB = Φ₀ /（W × 有效磁穿透長度），決定 x 軸的刻度；知道接面幾何時自己填最準"),
    P("df_how", "ΔB 自動怎麼找", HOWS[0], HOWS, missing=_old_how,
      tip="照整個圖案擬合：均勻的接面和「切換電流 Ic vs B」同一套擬合；電流不均勻時每一個可能的寬度都試，看哪一個最合；看不準的會標 ⚠。"
          "最小值的間距：以前的找法，磁場點不夠密時常常找不到；以前存的結果檔會自動用這個"),
    P("df_W", "接面寬度 W (μm；空白 = x 以 W 為單位)", "",
      tip="只用來把 x 換成 μm、把 J 換成 μA/μm；不影響形狀"),
    P("df_method", "方法", METHODS[0], METHODS,
      tip="標準法假設 J(x) 對稱（最常用）；最小相位法可以得到不對稱的分布，但分不出左右（鏡像）"),
    P("df_pad", "補零倍數（越大 x 越細）", PADS[1], PADS, tip="只是讓 J(x) 的曲線比較平滑，不會增加真正的解析度"),
    P("df_map", "左邊加畫色圖與切換點", False, tip="檢查切換點有沒有落在超導邊界（門檻是否合適）"),
    cmap_param("magma", active=lambda p: p.get("df_map"), needs="要先勾「左邊加畫色圖與切換點」"),
], help="從 Fraunhofer 圖案 Ic(B) 反推電流在接面裡怎麼分布 J(x)。結果有前提（正弦 CPR、短接面、相位線性），"
        "文字結果會列出自洽程度與警告。")
def dynes_fulton(fig, items, p):
    it = items[0]
    m = it.map2d()
    from ..core.measurement import si_scale
    ps, us = si_scale(m.slow.values, m.slow.unit)
    if "df_thr" in p and "thr" not in p:                    # 舊的呼叫方式（selftest、外部程式）
        p = dict(p, thr=p["df_thr"])
    auto_note = []
    icp, icn = _ic_shared(it, m, p, auto_note)
    if p.get("ic_method") not in (IC_TRACE_M, IC_EDGE_M):
        from .switch_compare import strays
        auto_note += [t for t in [strays(m, (icp, icn))] if t]
    else:
        from ._small import note as two_kinds
        from .ic_trace import dead_of
        auto_note += two_kinds(sharp(it).map2d(), p, it.run_id, shown=0 if p.get("ic_method") == IC_TRACE_M else 2)
        auto_note += dead_of([it], p, ps, us) if p.get("ic_method") == IC_TRACE_M else []      # 沒有零電壓的磁場（v2.207.0）
    br, fs0, set_p, set_n = p["df_branch"], I0.unit_of(m), icp, icn                  # set_：設定的電流（色圖的軸）
    run = getattr(it, "run_id", 0)
    icp, icn = I0.real(p, fs0, run, icp, icn)                                        # 扣掉電流零點（v2.207.0）
    acts = []
    if I0.filled(p, fs0, [run]) or br != BRANCHES[2]:                                # 正負平均的，零點自己抵銷
        zero, fu0 = I0.of_items([it], p), si_scale(m.fast.values, m.fast.unit, name=m.fast.name)[1]
        said0, _why0 = I0.brief(zero, p, fs0, fu0, [run], float(np.nanmax([np.nanmax(np.nan_to_num(v_)) for v_ in (icp, icn)])))
        auto_note, acts = said0 + auto_note, I0.buttons(zero, p, fs0, fu0, [run])
    if br == BRANCHES[0]:
        ic = icp
    elif br == BRANCHES[1]:
        ic = icn
    else:
        ic = np.where(np.isfinite(icp) & np.isfinite(icn), (icp + icn) / 2, np.where(np.isfinite(icp), icp, icn))
    B = m.slow.values[:, 0]
    ok = np.isfinite(ic) & np.isfinite(B)
    if ok.sum() < 9:
        raise ValueError("找到的切換電流太少（少於 9 個磁場）：調整切換門檻，或確認這是 Fraunhofer 量測")
    x0, per = to_float(p.get("df_x0")), to_float(p.get("df_period"))
    old, doubt, odd, sign, lone = p.get("df_how", HOWS[0]) == HOWS[1], "", "", np.ones(B.size), False
    f = None if old else fraunhofer_fit(B[ok] / ps, ic[ok])
    q = None if f is None else fraun.spread(B[ok] / ps, ic[ok], f["dB"], f["B0"] if x0 is None else x0, dB=per or None, fixed=x0 is not None)
    if x0 is not None:
        B0, how0 = x0 * ps, "手動"
    elif q is not None:
        B0, how0 = q["B0"] * ps, "擬合"
    else:
        Bk = B[ok]
        top = ic[ok] >= np.nanmax(ic[ok]) * 0.98
        B0, how0 = float(np.mean(Bk[top])), "Ic 最大處"
    b = (B - B0) / ps                                        # 顯示單位（例如 mT）
    if q is not None:                                        # v2.179.0：中心、週期、正負號都照整個圖案
        dB, sign[ok] = q["dB"], q["sign"]
        how_dB = {"given": "手動", "even": "擬合", "free": "擬合，電流不均勻"}[q["how"]]
        mins = _flips(b[ok], ic[ok], q["sign"])
        doubt = (f["why"] if q["how"] == "even" else "") or fraun.width_doubt(q, f["dB"], us)
        lone = f["lone"] and not per                         # v2.205.0：看不到側峰：x 的刻度沒有根據
        if lone:
            doubt = ("Ic 有小小的起伏，但整條的形狀不是干涉圖案" if fraun.seen(B[ok] / ps, ic[ok]) else "只有一個中央峰，Ic 掉下去之後沒有再升起來：看不出是不是干涉") \
                + "。這張 J(x) 只是把中央峰的形狀換算過去，不能當成真的電流分布"
        elif q["how"] == "free":
            odd = f"電流不均勻{fraun.where(q)}：當成均勻接面（「切換電流」那一頁的 |sinc| 擬合）會得到 ΔB = {f['dB']:.4g} {us}，照整個圖案推是 {dB:.4g} {us}"
    else:
        dB, how_dB = per if per else auto_period(b[ok], ic[ok]), "手動" if per else "自動"
        if not np.isfinite(dB) or dB <= 0:
            raise ValueError("找不到週期 ΔB：最小值不明顯 → 請手動填「週期 ΔB」（相鄰兩個最小值的距離）")
        mins = _minima(b, np.where(ok, ic, np.nan), dB)
        k = np.zeros(b.size, int)                            # 每一點在第幾個側峰 → 正負號（標準 DF）
        for side in (1, -1):
            for mpos in mins[side]:
                k += ((b * side) >= (mpos * side)).astype(int)
        sign = np.where(k % 2 == 0, 1.0, -1.0)
    beta = 2 * np.pi * b / dB
    signed = sign * ic
    pad = int(p.get("df_pad") or 8)
    std = p["df_method"] == METHODS[0]
    g, even_abs, total, step = _grid(beta[ok], ic[ok], pad)
    if std:
        _, even_signed, _, _ = _grid(beta[ok], signed[ok], pad)
        x, J = dynes_fulton_standard(g, even_signed, total, step)
    else:
        x, J = dynes_fulton_minphase(g, even_abs, total, step)
    rec = back_calc(x, J, beta[ok])
    W = to_float(p.get("df_W"))
    xs = x * W if W else x
    Js = J / W if W else J                                   # A / μm 或 A / W
    x_label = "x (μm)" if W else "x / W"
    j_unit = "μA/μm" if W else "μA / W"

    # ---- 自洽與警告
    meas = ic[ok]
    rms = float(np.sqrt(np.nanmean((rec - meas) ** 2)) / np.nanmax(meas)) if meas.size else np.nan
    inside = np.abs(x) <= 0.5
    near = np.abs(x) <= 1.0                                  # 只看接面兩倍寬以內（更遠是有限頻寬造成的漣漪）
    tot = float(np.sum(np.abs(J[near])))
    outside = float(np.sum(np.abs(J[near & ~inside])) / tot) if tot > 0 else np.nan
    jin = J[inside]
    neg = max(0.0, float(-np.min(jin) / np.max(np.abs(jin)))) if jin.size and np.max(np.abs(jin)) > 0 else 0.0
    first = [mins[s][0] for s in (1, -1) if mins[s]]
    depth = []
    for mpos in first:
        j = int(np.nanargmin(np.abs(np.where(ok, b, np.nan) - mpos)))
        depth.append(ic[j] / np.nanmax(meas))
    depth = float(np.max(depth)) if depth else np.nan
    low = [float(ic[int(np.nanargmin(np.abs(np.where(ok, b, np.nan) - v)))] / np.nanmax(meas)) for v in mins[1] + mins[-1]] if odd else []
    if low and not doubt and min(low) > 0.12:                # 每一個谷都不夠深（只有幾個不夠深，是磁場點剛好沒有落在谷底）
        doubt = f"每一個谷都沒有降到 0（最深的還有最大值的 {min(low):.0%}）：電流左右不對稱時，圖案裡看不出準確的寬度"
    sym_pts = [(bb, cc) for bb, cc in zip(b[ok], meas) if abs(bb) <= 3 * dB]
    asym = np.nan
    if len(sym_pts) > 6:
        bb, cc = np.array(sym_pts).T
        o = np.argsort(bb)
        mirror = np.interp(-bb, bb[o], cc[o], left=np.nan, right=np.nan)
        asym = float(np.nanmean(np.abs(cc - mirror)) / np.nanmax(cc))
    warns, one = [], not (np.isfinite(icp).sum() >= 8 and np.isfinite(icn).sum() >= 8)
    used = ("Ic+（這一張只掃了正電流）" if np.isfinite(icp).sum() >= np.isfinite(icn).sum() else "|Ic−|（這一張只掃了負電流）") if one and br == BRANCHES[2] else br
    off = ""
    if one and x0 is None and (lone or np.isfinite(asym) and asym > 0.05):      # v2.205.0：真的 −0.30 mT，單獨一張找的對稱中心是 −3.8、+3.2
        off = "只有一種電流、圖案左右不對稱：二極體效應會把中心拉偏。正、負兩張一起選「描出隨磁場變的 Ic」看中心，再填到「中心 B₀」"
        warns.append(off)
    if np.isfinite(depth) and depth > 0.15:
        warns.append(f"第一個最小值只降到最大值的 {depth:.0%}（理想是 0）：J(x) 可能不對稱、CPR 不是正弦，"
                     "或量到的不是單一接面的 Fraunhofer → J(x) 不唯一")
    if neg > 0.1:
        warns.append(f"J(x) 在接面內出現負值（最負處是最大值的 {neg:.0%}）：不合物理 → 前提不成立"
                     "（相位非線性、ΔB 不對、或某個側峰的正負號指派錯誤）")
    if np.isfinite(outside) and outside > 0.2:
        warns.append(f"有 {outside:.0%} 的電流落在接面外（|x| > W/2）：ΔB 可能不對，或接面不是短接面")
    if np.isfinite(asym) and asym > 0.1:
        warns.append(f"Ic(B) 左右不對稱（平均差 {asym:.0%}）：可能有自場 / 自感、被困住的磁通或非正弦 CPR；"
                     "實數的 J(x) 只能解釋對稱的 |Ic(B)|，所以只用了對稱部分")
    if br == BRANCHES[2] and np.isfinite(icp).any() and np.isfinite(icn).any():
        d = np.nanmean(np.abs(icp - icn)) / np.nanmax(meas)
        if d > 0.1:
            warns.append(f"Ic+ 和 |Ic−| 平均差 {d:.0%}：有遲滯或自場，可以分別用 Ic+ / |Ic−| 算看看差多少")

    # ---- 畫圖
    o = np.argsort(b[ok])
    bo, mo, so, ro = b[ok][o], meas[o], signed[ok][o], rec[o]
    if p.get("df_map"):
        gs = fig.add_gridspec(1, 3, width_ratios=[1.1, 1.1, 1])
        axm = fig.add_subplot(gs[0])
        pf, uf = si_scale(m.fast.values, m.fast.unit)
        pz, uz = si_scale(m.z.values, m.z.unit)
        Z = m.z.values / pz
        add_map(fig, axm, (m.slow.values - B0) / ps, m.fast.values / pf, Z, p["cmap"],
                color_limits(Z, RANGES[0]), f"{m.z.sym} ({uz})")
        axm.plot(b, set_p / pf, ".", color="cyan", ms=3, label="Ic+")
        axm.plot(b, -set_n / pf, ".", color="lime", ms=3, label="Ic−")
        axm.legend(fontsize=8, loc="lower right")
        axm.set_xlabel(f"{m.slow.sym} − B₀ ({us})")
        axm.set_ylabel(f"{m.fast.sym} ({uf})")
        ax1, ax2 = fig.add_subplot(gs[1]), fig.add_subplot(gs[2])
    else:
        gs = fig.add_gridspec(1, 2, width_ratios=[1.15, 1])
        ax1, ax2 = fig.add_subplot(gs[0]), fig.add_subplot(gs[1])
    ax1.plot(bo, mo / 1e-6, "o", ms=3, color="#374151", label=f"量到的 {br.split(' ')[0]}")
    if std:
        ax1.plot(bo, so / 1e-6, "-", lw=1.2, color="#2563eb", label="帶號（DF）")
    ax1.plot(bo, ro / 1e-6, "--", lw=1.2, color="#dc2626", label="由 J(x) 反算（只用接面內）")
    for side in (1, -1):
        for mpos in mins[side]:
            ax1.axvline(mpos, color="#9ca3af", lw=0.6, ls=":")
    ax1.axhline(0, color="#9ca3af", lw=0.6)
    ax1.set_xlabel(f"{m.slow.sym} − B₀ ({us})")
    ax1.set_ylabel("Ic (μA)")
    ax1.legend(fontsize=8)
    ax1.set_title("沒有看到干涉（側峰）" if lone else f"ΔB = {dB:.4g} {us}（{how_dB}{'，不可信' if doubt else ''}）", fontsize=10)
    lim = 1.0
    view = np.abs(x) <= lim
    ax2.axvspan(-0.5 * (W or 1), 0.5 * (W or 1), color="#fde68a", alpha=0.35, lw=0, label="接面（|x| ≤ W/2）")
    ax2.plot(xs[view], Js[view] / 1e-6, "-", lw=1.5, color="#7c3aed", label="J(x)")
    ax2.axhline(0, color="#9ca3af", lw=0.6)
    ax2.set_xlabel(x_label)
    ax2.set_ylabel(f"J ({j_unit})")
    ax2.set_title("標準 DF（對稱）" if std else "最小相位（左右可能鏡像）", fontsize=10)
    ax2.legend(fontsize=8)

    lines = [t for t in (origin_note(m.slow.sym, B0 / ps, us),) if t] + auto_note
    lines += [f"B₀ = {B0 / ps:+.5g} {us}（{how0}{'，⚠ 可能被拉偏' if off else ''}）　ΔB = {dB:.5g} {us}（{how_dB}）　用 {used}，"
             f"{int(ok.sum())} 個磁場；最小值位置：" +
             ", ".join(f"{v:+.4g}" for v in sorted(mins[-1] + mins[1])[:12]),
             *([brief(f"⚠ {doubt}", "只有一個中央峰：看不出是不是干涉") if lone and doubt.startswith("只有一個中央峰") else f"⚠ {doubt}" if lone else f"⚠ 這個 ΔB 不可信（x 的刻度跟著它）：{doubt}"] if doubt else []),
             *([odd] if odd else []),
             f"方法：{p['df_method']}；x 以 {'μm（W = ' + format(W, 'g') + ' μm）' if W else 'W 為單位'}",
             f"自洽：由接面內的 J(x) 反算 Ic(B)，和量到的差 RMS = {rms:.1%}（相對最大 Ic）；"
             f"接面外（W/2 < |x| < W）的電流比例 {outside:.1%}；" +
             (f"J 最負處是最大值的 −{neg:.0%}" if neg > 0.005 else "接面內 J 沒有負值"),
             f"第一個最小值深度 Ic_min / Ic_max = {depth:.1%}" if np.isfinite(depth) else "",
             ""]
    if warns:
        lines.append("⚠ 警告：")
        lines += [f"  • {w}" for w in warns]
        lines.append("")
    lines.append("限制：" + LIMITS)
    rows_ic = [[bb, mm / 1e-6, ss / 1e-6, rr / 1e-6] for bb, mm, ss, rr in zip(bo, mo, so, ro)]
    rows_j = [[xx, jj / 1e-6] for xx, jj in zip(xs[view], Js[view])]
    hint = HINT + (f"　· 這筆有 {len(warns)} 個警告" if warns else "")
    return Result(text="\n".join(l for l in lines if l is not None),
                  export={"Ic_B": ([f"B - B0 ({us})", "Ic (uA)", "Ic signed (uA)", "Ic from J (uA)"], rows_ic),
                          "J_x": ([x_label, f"J ({j_unit})"], rows_j)},
                  hint=hint, actions=acts, doubt={**({"干涉" if lone else "ΔB": doubt} if doubt else {}), **({"B₀": off} if off else {})}, cards=[("干涉", "沒有看到") if lone else ("ΔB", f"{dB:.4g} {us}"), ("B₀", "單獨一張看不出來" if off and lone else f"{B0 / ps:+.4g} {us}"),
                                    ("自洽 RMS", f"{rms:.1%}")])
