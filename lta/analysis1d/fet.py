"""轉移曲線（FET）：掃閘極電壓、量電流（Vg→I）。

每一筆（來回掃描時去程、回程分開）算：
  Vth   線性區（電流 20–80%）直線外插到 I = 0，或最大跨導處的切線外插（ELR）
  gm    最大跨導 d|I|/dVg
  on/off  最大 |I| ÷ 最小 |I|
  SS    次臨界擺幅 = 1 / max |d log10|I| / dVg|（mV/dec），只看雜訊底以上、半開以下的區域
  μ     場效遷移率 = gm · L / (W · Ci · |Vds|)，Ci = ε0 εr / t_ox（填了 L、W 才算）
  ΔVth  正反掃的 Vth 差（遲滯）
"""
from ..core import gapless as GL
from ..core import stylekey as SK
from ..core.quiet import swallowed as _swallowed
import re

import numpy as np
from ..core.lazy import savgol_filter

from ..core.registry import P, Result, analysis
from ..core.measurement import si_scale, plain
from ..core.physics import fmt_pm, linfit, sci
from ..core import evidence as EV
from ..core import fitreport as FR
from ..core.limits import amount
from ..core.linefit import said
from ._common import curves_of, sweep_legs, add_sweep_key, set_aside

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


def _local_noise(y, k, half=15):
    """第 k 點附近的雜訊 σ（大電流的地方雜訊通常比較大，不能用整條的）。"""
    from ..core.physics import point_noise
    s = point_noise(y[max(k - half, 0):k + half + 1])
    return s if np.isfinite(s) else 0.0


def off_current(ia, n_win=5):
    """關閉電流：|I| 每 n_win 點取中位數，再取最小的。直接取最小值會挑到雜訊剛好碰到 0 的那一點，
    on/off 高估 10–1000 倍（v2.131.0 修正）。"""
    ia = np.asarray(ia, float)
    if ia.size < 3 * n_win:
        n_win = 3
    if ia.size <= n_win:
        return float(np.median(ia)) if ia.size else np.nan
    win = np.lib.stride_tricks.sliding_window_view(ia, n_win)
    return float(np.min(np.median(win, axis=1)))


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
               ss=np.nan, vg_ss=np.nan, n=len(vg), d_vth=np.nan, d_gm=np.nan, d_ss=np.nan, n_sub=0)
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
        if method != VTH_METHODS[0]:
            # v2.131.0：跨導在雜訊裡「最大」的那一點是雜訊挑出來的（gm 高估 25–75 %、Vth 跑掉好幾伏特）→
            # 從那一點往兩邊，gm 和最大值在雜訊範圍內分不出來的都算同一段，整段擬合一條切線
            step = float(np.median(np.abs(dv))) or 1.0
            even = dv.size and np.allclose(dv, dv.mean(), rtol=0.05, atol=1e-12) and dv.mean() > 0
            while True:
                sg = _local_noise(ia, k) * np.sqrt(12.0 / max(w ** 3 - w, 1)) / step     # SG 微分的雜訊
                if smooth or not even or sg < 0.02 * abs(gm[k]) or w * 1.5 > len(vg) / 3:
                    break                                    # 自動平滑：跨導的雜訊還超過 2 % 就再加寬（最多 1/3 的點）
                w = int(w * 1.5) | 1
                ism = _smooth(ia, w)
                gm = savgol_filter(ia, w, 2, deriv=1, delta=float(dv.mean()))
                k = int(np.nanargmax(np.abs(gm)))
            near = np.abs(gm) >= 0.97 * abs(gm[k]) - 5.0 * sg
            a = b = k
            while a > 0 and near[a - 1]:
                a -= 1
            while b < len(vg) - 1 and near[b + 1]:
                b += 1
            a, b = min(a, max(k - w // 2, 0)), max(b, min(k + w // 2, len(vg) - 1))
            f = linfit(vg[a:b + 1], ia[a:b + 1])
            if f is not None and f["a"] * gm[k] > 0:
                _line(out, f)
    if method == VTH_METHODS[0]:
        # 線性區：電流在 I_on 的 20–80% 之間、而且在開的那一側，直線擬合 → 斜率 = gm、x 截距 = Vth（雜訊大也穩）
        i_on = float(np.max(ism))
        band = (ism >= 0.2 * i_on) & (ism <= 0.8 * i_on)
        sel = band & ((vg >= np.min(vg[band])) if gm[k] > 0 else (vg <= np.max(vg[band]))) if band.any() else band
        if sel.sum() >= 5:
            f = linfit(vg[sel], ia[sel])
            if f is not None and f["a"] != 0:
                _line(out, f)
    k = int(np.argmin(np.abs(vg - out["vg_gm"]))) if np.isfinite(out["vg_gm"]) else k
    pos = ia[ia > 0]
    if pos.size:
        out["i_on"] = float(np.max(ia))
        out["i_off"] = float(max(off_current(ia, max(5, len(ia) // 16)), 1e-18))
        out["on_off"] = out["i_on"] / out["i_off"]
        floor = out["i_off"]                              # v2.207.0：以前用最小的一成電流；只掃到一半（沒有關到底）時會跳過最陡的那一段，SS 大兩成多
        logi = _smooth(np.log10(np.clip(ia, 1e-18, None)), min(w, 7))     # 在 log 上平滑（指數段不會失真）
        sel = (ia > 3 * floor) & (ia < 0.5 * out["i_on"])
        if np.isfinite(out["vth"]):                     # 次臨界區在 Vth 之前（n 型：Vg < Vth；p 型：Vg > Vth）
            sel &= (vg <= out["vth"]) if out["gm"] > 0 else (vg >= out["vth"])
        out["n_sub"] = int(sel.sum())
        w = max(min(int(ss_window), int(sel.sum())), 3)     # 次臨界區點很少時縮小視窗（至少 3 點）
        logi_raw = np.log10(np.clip(ia, 1e-18, None))
        best = 0.0
        for a in range(0, len(vg) - w + 1):
            b = a + w
            if not sel[a:b].all() or np.ptp(vg[a:b]) == 0:
                continue
            while b < len(vg) and sel[b] and abs(logi[b - 1] - logi[a]) < 1.0:      # v2.131.0：至少跨一個數量級
                b += 1                                       # （只取 5 點時會挑到雜訊剛好最陡的地方，SS 偏小）
            if abs(logi[b - 1] - logi[a]) < 0.5:             # v2.207.0：連半個數量級都不到的不算（雜訊剛好連著幾點比較高，以前會給出差幾十倍的 SS）
                continue
            f = linfit(vg[a:b], logi_raw[a:b])              # decade / V
            if f is not None and abs(f["a"]) > best:
                best = abs(f["a"])
                out["vg_ss"] = float(np.mean(vg[a:b]))
                out["d_ss"] = 2000.0 * f["da"] / best ** 2         # ×2：挑最陡的那段本身也有不確定（合成資料重複算過）
        if best > 0:
            out["ss"] = 1000.0 / best                             # mV / decade
    return out


def gating(vg, i, m):
    """閘極有沒有把電流開關（v2.205.0）→ (電流變了幾成, 沒有開關的原因, Vth 不能信的原因)；沒問題 = 空白。
    以前閘極完全沒有作用時照樣外插：只掃 ±60 V，Vth 寫 −471 V。"""
    vg, ia = np.asarray(vg, float), np.abs(np.asarray(i, float))
    ok = np.isfinite(vg) & np.isfinite(ia)
    vg, ia = vg[ok], ia[ok]
    if len(vg) < 5 or not np.max(ia) > 0:
        return np.nan, "", ""
    w = min(max(7, len(vg) // 20) | 1, len(vg) - (0 if len(vg) % 2 else 1))
    s = _smooth(ia[np.argsort(vg)], w)
    part, lo, hi = float((np.max(s) - np.min(s)) / np.max(s)), float(np.min(vg)), float(np.max(vg))
    if part < 0.1:
        return part, f"閘極從 {lo:g} 掃到 {hi:g} V，電流只變了 {100 * part:.2g} %，看不出開關", ""
    out = max(lo - m["vth"], m["vth"] - hi) if np.isfinite(m["vth"]) else 0.0
    return part, "", (f"外插到掃描範圍外面 {out:.3g} V：這個範圍裡沒有關掉，Vth 只能參考" if out > hi - lo else "")


def bounds(vg, i, m, hold=None):
    """這一段的 on/off、Vth、SS 被什麼限制（v2.207.0）→ dict(low = on/off 至少多少（真的更大；量得到 = None）, why = 結果卡標 ⚠ 的原因, who = 哪幾張卡, lines = 沒有 ⚠ 的說明)。
    以前量程滿了、只掃到一半、電流零點沒有扣都照樣給數字：差 5 % 的零點，on/off 從 18000 變成 21，一個字都沒有提。vg 由小到大，i 有正負號。"""
    ok = np.isfinite(vg) & np.isfinite(i)
    vg, i = np.asarray(vg, float)[ok], np.asarray(i, float)[ok]
    n, out = len(vg), dict(low=None, why="", who=(), lines=[])
    k = max(5, n // 16)
    if m["idle"] or n < 3 * k or not m["i_on"] > 0:
        return out
    y = i * np.sign(i[np.argmax(np.abs(i))])                                   # 開的時候算正的
    M = np.median(np.lib.stride_tricks.sliding_window_view(y, k), axis=1)
    j, top = int(np.argmin(M)), float(m["i_on"])
    y0, sig = float(M[j]), _local_noise(y, j + k // 2, max(15, k))
    e0, end = 1.25 * sig / np.sqrt(k), 0.1 * n
    flat = np.flatnonzero(M < y0 + max(0.05 * abs(y0), 4 * e0))              # 真的不動的那一段（石墨烯電流最小的地方是慢慢彎的，不算）
    wide = float(np.ptp(vg[flat[0]:flat[-1] + k])) / float(np.ptp(vg)) if len(flat) else 0.0
    edge = 0 if j <= end else len(M) - 1 if j >= len(M) - 1 - end else None
    volt = lambda v: f"{v:.3g}".replace("-", "−")      # noqa: E731
    cards = ("on/off", "SS", "Vth", "μ")
    if hold is not None:
        out.update(low=top / max(y0, 3 * e0, 1e-18), why=f"電流到 {amount(top, 'A')} 就停住不動（量程滿了）：真正的 I_on 更大", who=("on/off",))
    if y0 < -max(4 * e0, 1e-4 * top):                                       # 關掉的時候是反方向的
        off = fet_metrics(vg, y - y0)
        out.update(low=None, who=cards, why=f"關掉的時候電流是反方向的 {amount(y0, 'A')}：電流零點沒有扣（或閘極漏電）。扣掉的話 Vth = {off['vth']:.4g} V、on/off 至少 {sci(top / max(3 * e0, 1e-18))}")
    elif max(6 * sig, 1e-4 * top) < y0 < 0.2 * top and wide >= 0.15:                    # 關掉之後停在一個值
        off = fet_metrics(vg, y - y0)
        said = f"關掉之後電流停在 {amount(y0, 'A')}、不隨閘極變：電流零點沒有扣，或不受閘極控制的漏電"
        out["low"] = top / y0
        if y0 > 1e-3 * top:
            out.update(who=cards, why=f"{said}。扣掉的話 Vth = {off['vth']:.4g} V、on/off 至少 {sci(top / max(3 * e0, 1e-18))}")
        else:
            out["lines"].append(said + "，on/off 是下限")
    elif y0 <= 6 * sig:
        out["low"] = out["low"] or top / max(max(y0, 0.0) + 3 * e0, 1e-18)
        out["lines"].append("關掉的電流和雜訊差不多：on/off 是下限")
    elif n >= 8 * k and edge is not None and M[k if edge == 0 else -1 - k] > 1.2 * M[edge]:  # 還在往下掉
        out.update(low=top / y0, who=("on/off",), why=f"閘極掃到 {volt(vg[0] if edge == 0 else vg[-1])} V 電流還在變小（還沒關到底）：真正的 on/off 更大")
    last = 0 if np.argmax(M) <= end else len(M) - 1 if np.argmax(M) >= len(M) - 1 - end else None
    if last is not None and not out["why"] and n >= 8 * k:
        a, b = float(M[last]), float(M[k if last == 0 else -1 - k])
        if a > 2.5 * b > 0 and a - b > 6 * _local_noise(y, last + k // 2, max(15, k)) / np.sqrt(k):
            out.update(low=top / max(y0, 3 * e0, 1e-18), who=cards, why=f"閘極掃到 {volt(vg[0] if last == 0 else vg[-1])} V 電流還在很快變大（最後 {abs(vg[k] - vg[0]):.2g} V 變 {a / b:.2g} 倍，還沒真的打開）：Vth、on/off、遷移率都只看到一部分")
    return out


def zero_of(vg, i):
    """關掉的時候電流停在哪裡（有正負號，A）→ (值, ±)；沒有停住、或和 0 分不出來 → None（v2.213.0，使用者 2026-12-31「1-10」）。
    去程、回程差得比雜訊多的不算零點（零點不會隨掃的方向變）。"""
    got = []
    for a, b, _fwd in sweep_legs(np.asarray(vg, float)):
        x, y = np.asarray(vg, float)[a:b], np.asarray(i, float)[a:b]
        o = np.argsort(x, kind="stable")
        x, y = x[o], y[o]
        n = len(y)
        k = max(5, n // 16)
        if n < 3 * k or not np.isfinite(y).all() or not np.ptp(x) > 0:
            return None
        way, top = np.sign(y[np.argmax(np.abs(y))]), float(np.max(np.abs(y)))
        M = np.median(np.lib.stride_tricks.sliding_window_view(way * y, k), axis=1)
        j = int(np.argmin(M))
        y0, e = float(M[j]), 1.25 * _local_noise(y, j + k // 2, max(15, k)) / np.sqrt(k)
        flat = np.flatnonzero(M < y0 + max(0.05 * abs(y0), 4 * e))
        one = (x >= x[flat[0]]) & (x <= x[min(flat[-1] + k - 1, n - 1)])
        if np.ptp(x[one]) < 0.15 * np.ptp(x) or abs(y0) > 0.2 * top:
            return None
        got.append((float(np.median(y[one])), e))
    v, e = np.array(got, float).reshape(-1, 2).T
    if not len(v) or np.ptp(v) > 6 * float(e.max()) + 0.1 * float(np.abs(v).max()):
        return None
    return (float(v.mean()), float(e.max())) if abs(v.mean()) > 4 * float(e.max()) else None


def _line(out, f):
    """線性區的直線 I = a·Vg + b → gm、Vth 和誤差（Vth = −b/a；a、b 的誤差是相關的）。"""
    a, b = f["a"], f["b"]
    mid = float(np.mean(f["x"]))
    vth = -b / a
    var = (f["db"] ** 2 + vth ** 2 * f["da"] ** 2 + 2 * vth * f["dab"]) / a ** 2
    out.update(gm=float(a), vg_gm=mid, i_gm=float(a * mid + b), vth=float(vth), d_gm=float(f["da"]),
               d_vth=float(np.sqrt(max(var, 0.0))))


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


@analysis("1D", "轉移曲線 FET（Vth、on/off、SS、遷移率）", group="元件（2 點）", icon="⊿", order=200, fits=True,
          modes=("transfer",), trim=True, params=[
    P("view", "顯示", SCALES[0], SCALES),
    P("vds", "Vds (V)（空白 = 從實驗名稱讀，例如 V_1.2V）", "",
      tip="算遷移率要用；實驗名稱裡有「V_1.2V」「Vds=0.5V」之類的寫法會自動讀"),
    P("L_um", "通道長度 L (μm)（0 = 不算遷移率）", 0.0),
    P("W_um", "通道寬度 W (μm)", 0.0),
    P("tox_nm", "介電層厚度 t_ox (nm)", 285.0, tip="常見：SiO₂ 285 nm 或 300 nm；hBN 填實際厚度"),
    P("eps_r", "介電常數 εr", 3.9, tip="SiO₂ 3.9、hBN 約 3–4、HfO₂ 約 20、Al₂O₃ 約 9"),
    P("smooth", "跨導平滑點數（0 = 自動）", 0, tip="算跨導 gm 的 Savitzky–Golay 視窗；0 = 自動（約 5% 的點）；雜訊大時加大"),
    P("ss_window", "SS 擬合點數", 5, tip="次臨界擺幅：log|I| 對 Vg 的直線擬合，取最陡的那段；每段至少這麼多點，而且至少跨一個數量級"),
    P("vth_method", "Vth 的算法", VTH_METHODS[0], VTH_METHODS,
      tip="線性區直線外插：電流在最大值 20–80% 的區段直線擬合（雜訊大也穩）；最大跨導切線：gm 最大那一段的切線（ELR）"),
    P("tangent", "畫出外插的直線（Vth）", True),
    P("i_zero", "扣掉電流零點（關掉時停住的電流）", False, raw=False, tag="扣電流零點",
      tip="電錶、前置放大器沒有歸零：關掉之後電流還停在一個不隨閘極變的值。勾起來每一筆扣掉自己那個值，Vth、on/off、SS 都用扣過的算。"
          "不受閘極控制的漏電長得一樣：把樣品的線拔掉再量一次電流，量到一樣的值才是零點"),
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
    cards_src, fits, no_ss, idle, held, notes, zeros = [], [], [], [], [], [], {}
    for it, c in zip(items, curves):
        vg_all, i_all = c.x.values, c.y.values
        got0 = zero_of(vg_all, i_all)                                          # 電流零點（v2.213.0）：看得出來就給按鈕，勾了才扣
        if got0:
            zeros[it.run_id] = got0
            i_all = i_all - got0[0] if p.get("i_zero") else i_all
        vds = float(p["vds"]) if str(p["vds"]).strip() else vds_from_name(getattr(it.info, "exp_name", ""))
        legs = sweep_legs(vg_all)
        res_legs = []
        for k, (a, b, fwd) in enumerate(legs):
            vg, i = vg_all[a:b], i_all[a:b]
            o = np.argsort(vg)
            vg, i = vg[o], i[o]
            size, n_hop = set_aside(ax_lin, vg, np.abs(i), 1.0, si, it.label)
            i = size * np.sign(i)
            if n_hop:
                notes.append((it.run_id, said(n_hop)))
            m = fet_metrics(vg, i, p["smooth"], p["ss_window"], p.get("vth_method", VTH_METHODS[0]))
            m["part"], m["idle"], m["far"] = gating(vg, i, m)
            lim = bounds(vg, i, m, getattr(it, "hold", None))
            if m["idle"]:                                     # 沒有開關：Vth、SS、遷移率都沒有意義（漏電也會有一點斜率）
                m.update({k_: np.nan for k_ in ("vth", "d_vth", "gm", "d_gm", "ss", "vg_ss", "d_ss")})
            mu = mobility(m["gm"], p["L_um"], p["W_um"], p["tox_nm"], p["eps_r"], vds) if vds else np.nan
            ls = "-" if fwd else "--"
            lab = it.label if k == 0 else f"_{it.label}"
            for ax in (ax_lin, ax_log):
                if ax is None:
                    continue
                y = np.abs(i) / (si if ax is ax_lin else 1.0)
                if ax is ax_log:
                    y = np.where(y > 0, y, np.nan)
                ln, = ax.plot(*GL.join(vg, y, gone=~np.isfinite(size), small=False), ls, color=it.color, lw=1.3, label=lab)      # 跳開、不算的點：線接到下一點（v2.216.0）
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
            if not m["idle"]:
                fits.append(FR.make("FET" + (f"（{direction}）" if len(legs) > 1 else ""), [
                    FR.par("Vth", m["vth"], m["d_vth"], "V", offset=True), FR.par("gm", abs(m["gm"]) * 1e6, m["d_gm"] * 1e6, "μS"),
                    FR.par("SS", m["ss"], m["d_ss"], "mV/dec") if np.isfinite(m["ss"]) else None,
                    FR.par("μ", mu, mu * m["d_gm"] / abs(m["gm"]) if m["gm"] else np.nan, "cm²/Vs") if np.isfinite(mu) else None],
                    r2=np.nan, n=m["n"], run=it.run_id, label=str(it.label)))
            if m["idle"]:
                idle.append(f"run {it.run_id}（{direction}）：{m['idle']}")
            elif not np.isfinite(m["ss"]):
                no_ss.append(f"run {it.run_id}（{direction}，{m['n_sub']} 點）")
            if not cards_src:
                cards_src.append((m, mu, lim))
            if lim["why"] and getattr(it, "hold", None) is None:      # 停住不動的，上面已經有一行
                held.append(f"⚠ run {it.run_id}（{direction}）{lim['why']}")
            notes += [(it.run_id, t) for t in lim["lines"]]
            lines.append(f"{it.run_id:>5} {direction:<4} {m['vth']:>9.4g} {m['gm']:>11.3e} {('> ' if lim['low'] else '') + sci(lim['low'] or m['on_off']):>10} "
                         f"{m['ss']:>12.4g} " + (f"{mu:>11.4g}" if np.isfinite(mu) else f"{'—':>11}"))      # 沒填通道尺寸：不寫 nan（v2.218.0）
            rows.append([it.run_id, it.T, direction, vds, m["vth"], m["gm"], m["i_on"], m["i_off"], m["on_off"],
                         m["ss"], mu, m["d_vth"], m["d_gm"], m["d_ss"]])
        f = [m for fwd, m in res_legs if fwd]
        bk = [m for fwd, m in res_legs if not fwd]
        if f and bk and np.isfinite(f[0]["vth"]) and np.isfinite(bk[0]["vth"]):
            dv_, e_ = bk[0]["vth"] - f[0]["vth"], float(np.hypot(f[0]["d_vth"], bk[0]["d_vth"]))
            lines.append(f"{'':>5} 遲滯 ΔVth = 回程 − 去程 = {fmt_pm(dv_, e_, 'V')}"
                         + ("（在誤差裡，看不出遲滯）" if np.isfinite(e_) and abs(dv_) < 2 * e_ else ""))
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
    keyed = bool(SK.add(main)) or keyed
    if len(items) > 1 or keyed:
        main.legend(fontsize=8)
    lines.append("")
    lines += [f"run {q['run']} {q['name']}：" + "，".join(FR.par_text(x) for x in q["params"] if np.isfinite(x["value"])) for q in fits[:12]]
    lines = held[:6] + ([""] if held else []) + lines
    lines += ["⚠ " + t + "：不給 Vth、SS" for t in idle[:6]]
    same = {}
    for r_, t in notes:
        same.setdefault(t, []).append(r_)
    lines += [f"run {'、'.join(map(str, dict.fromkeys(ids)))}：{t}" for t, ids in same.items()]
    span = {}
    for it, c in zip(items, curves):
        v = c.x.values[np.isfinite(c.x.values)]
        span.setdefault((float(f"{v.min():.2g}"), float(f"{v.max():.2g}")), []).append(it.run_id) if v.size else None
    if len(span) > 1:                                         # on/off、I_on 是「這個範圍裡」的：範圍不一樣不能比（v2.207.0）
        lines.insert(0, "⚠ 閘極掃的範圍不一樣（" + "；".join(f"run {'、'.join(map(str, r[:4]))}：{a:g} ~ {b:g} V".replace("-", "−") for (a, b), r in list(span.items())[:4]) + "）：on/off、I_on 不能直接比")
    if no_ss:
        lines.append("⚠ SS 算不出來：次臨界區（雜訊底到半開之間）不到 3 點 → " + "、".join(no_ss[:6]) + "。閘極電壓步距要更細")
    lines.append(("Vth：電流 20–80% 線性區直線外插（▼）" if p["vth_method"] == VTH_METHODS[0]
                  else "Vth：最大跨導處的切線外插（▼）") + "；SS：○ 處最陡的次臨界斜率；"
                 "μ = gm·L / (W·Ci·|Vds|)，Ci = ε0·εr / t_ox")
    lines.append("I_off = |I| 每一小段取中位數後最小的（不是單一最小點）；± 只含量測雜訊，不含接觸電阻、尺寸、介電常數的誤差")
    cards, doubt, actions = [], {}, []
    if p.get("i_zero"):
        lines.insert(0, ("⚠ 已經扣掉電流零點：" + "、".join(f"run {r} {amount(v, 'A')}" for r, (v, _e) in list(zeros.items())[:6]) + (" …" if len(zeros) > 6 else "")
                         + "。不受閘極控制的漏電也會一起扣掉，圖上看不出是哪一種") if zeros else "沒有扣電流零點：關掉的時候沒有停在一個值")
        actions.append(("不扣電流零點", lambda app: app.set_params({"i_zero": False}, "電流零點沒有扣了（Ctrl+Z 復原）")))
    elif any(abs(v) > 1e-3 * float(np.nanmax(np.abs(c.y.values))) for it, c in zip(items, curves) if it.run_id in zeros for v in (zeros[it.run_id][0],)):
        actions.append(("扣掉電流零點" + (" " + amount(next(iter(zeros.values()))[0], "A") if len(zeros) == 1 else ""), lambda app: app.set_params({"i_zero": True}, "每一筆扣掉關掉時停住的電流（Ctrl+Z 復原；參數「扣掉電流零點」可以關）")))
    if cards_src:
        m0, mu0, lim0 = cards_src[0]
        if m0["idle"]:
            cards += [("Vth", EV.NONE), ("電流變了", f"{100 * m0['part']:.2g} %")]
        elif np.isfinite(m0["vth"]):
            cards.append(("Vth", f"{m0['vth']:.4g} V"))
            if m0["far"]:
                doubt["Vth"] = m0["far"]
                lines.append("⚠ Vth " + m0["far"])
        if np.isfinite(m0["on_off"]) and not m0["idle"]:
            cards.append(("on/off", ("> " if lim0["low"] else "") + sci(lim0["low"] or m0["on_off"])))
        if np.isfinite(m0["ss"]):
            cards.append(("SS", f"{m0['ss']:.4g} mV/dec"))
        if np.isfinite(mu0):
            cards.append(("μ", f"{mu0:.4g} cm²/Vs"))
        doubt.update({c_[0]: lim0["why"] for c_ in cards if lim0["why"] and c_[0] in lim0["who"]})
    return Result(text="\n".join(lines), cards=cards, doubt=doubt, fits=fits, actions=actions, export={"fet": (
        ["run_id", "T_K", "direction", "Vds_V", "Vth_V", "gm_S", "I_on_A", "I_off_A", "on_off", "SS_mV_per_dec",
         "mobility_cm2_per_Vs", "d_Vth_V", "d_gm_S", "d_SS"], rows)})
