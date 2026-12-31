"""lock-in 的 dV/dI 再對 I 微分一次（d²V/dI²；v2.75.0，使用者 2026-12-17 18:30）。

「想看某些特定的跳點是否真實存在」：dV/dI 上很小的台階、彎折，再微分一次會變成尖峰；可以取 log₁₀|d²V/dI²| 讓小的也看得出來。
真的結構：每個溫度都在差不多的 I、形狀一樣；雜訊的跳點：只有一筆、正負一對。
上面是 lock-in 的 dV/dI（= lock-in 讀數 ÷ I_ac，和「lock-in 三張」同一個算法、同一個 I_ac），下面是它對 I 的微分，X 軸連動縮放。
去程 / 回程分開微分（不會把兩段平均在一起）；「⌫ 修 noise」拿掉的點兩張都沒有。
"""
from __future__ import annotations

import numpy as np

from ..core import gapless as GL
from ..core.measurement import si_scale
from ..core.registry import P, Result, analysis, item_value
from ._common import (METHODS, SWEEP_MODES, SWEEP_TIP, add_erasable, compute_derivative, mark_removed, plot_sweep,
                      sweep_legs, _join)
from .curve import ITEM_OFFSET
from . import lockin3 as L3
from ..core import spikes as SP

NAME = "lock-in dV/dI 再對 I 微分（d²V/dI²）"
YS = ["d²V/dI²", "log₁₀|d²V/dI²|"]


def d2_legs(I, R, mode, method, window, order):
    """每一段（去程 / 回程）分開對 I 微分：回傳 (去程 x, 去程 d, 回程 x, 回程 d)。"""
    fwd, back = [], []
    for a, b, f in sweep_legs(I):
        if b - a < 4 or (f and mode == SWEEP_MODES[2]) or (not f and mode == SWEEP_MODES[1]):
            continue
        x, d = compute_derivative(I[a:b], R[a:b], method, window, order, True)
        if len(x):
            (fwd if f else back).append((x, d))
    if mode == SWEEP_MODES[3]:
        x, d = compute_derivative(I, R, method, window, order, True)
        return x, d, np.array([]), np.array([])
    return (*_join(fwd), *_join(back))


def auto_window(I):
    """SG 的點數：每一段（去程 / 回程）點數的 1 %，至少 11、單數。"""
    n = max(len(I) / max(1, len(sweep_legs(I))), 1)
    w = max(11, int(n // 100))
    return w + (w % 2 == 0)


def _logabs(d):
    d = np.abs(np.asarray(d, float))
    with np.errstate(divide="ignore", invalid="ignore"):
        out = np.log10(d)
    out[~np.isfinite(out)] = np.nan
    return out


def _step(arrs):
    """好幾筆時下面那張自動等距：每條的 2–98 % 範圍的中位數 × 1.15。"""
    spans = []
    for a in arrs:
        a = np.asarray(a, float)
        a = a[np.isfinite(a)]
        if a.size > 10:
            lo, hi = np.percentile(a, [2, 98])
            spans.append(hi - lo)
    return 1.15 * float(np.median(spans)) if spans else 0.0


@analysis("1D", NAME, group="看圖", icon="〰", order=35.5, modes=("current_bias",), requires=L3._requires, params=[
    P("d2_y", "下面那張畫", YS[0], YS,
      tip="log₁₀|d²V/dI²|：取絕對值再取 log，很小的台階、彎折也看得出來（正負號看不到）"),
    P("method", "微分方法", METHODS[1], METHODS, raw=METHODS[0], tag="SG 平滑微分",
      tip="Savitzky-Golay（預設）：先平滑再微分，二次微分的雜訊才不會蓋掉結構；相鄰點差分 = 最原始"),
    P("window", "平滑點數（SG，0 = 自動）", 0, active=lambda p: "Savitzky" in str(p.get("method")),
      needs="微分方法選 Savitzky-Golay",
      tip="0 = 自動（每一段點數的 1 %，至少 11）：點很密時二次微分的雜訊才不會蓋掉結構；越大越平滑，但很窄的跳點會被抹寬、變矮"),
    P("order", "多項式階數（SG）", 3, active=lambda p: "Savitzky" in str(p.get("method")), needs="微分方法選 Savitzky-Golay"),
    P("sweep", "去程 / 回程", SWEEP_MODES[0], SWEEP_MODES, tip=SWEEP_TIP),
    P("show_top", "上面同時畫 lock-in 的 dV/dI", True, tip="上下對照、X 軸連動：上面的台階 / 彎折對到下面的尖峰"),
    P("offset", "疊圖平移（d²V/dI² 那張，Y 軸單位/條；log 時是幾個數量級）", 0.0,
      tip="好幾筆時 d²V/dI²（下面那張）每一條往上移多少；不是 0 時上面的 dV/dI 也自動等距疊開。"
          "和圖上方「通用設定」的「疊圖平移、⇕ 自動、✎ 逐條」同一個"),
    ITEM_OFFSET,
    P("iac_all", "I_ac 全部改成（A，空白 = 自動）", "",
      tip="和「lock-in 三張」一樣：dV/dI = lock-in 讀數 ÷ I_ac；只改分析用的數字"),
    P("iac_run", "I_ac（這一筆，A）", "", per_item=True, tip="只改這一筆的交流激發；空白 = 照順序自動找"),
], help="lock-in 量的 dV/dI 再對 I 微分一次（d²V/dI²），可以取 log₁₀|…|：看 dV/dI 上的小台階、彎折、跳點是不是真的"
        "（每個溫度都在同一個 I、形狀一樣 = 真的；只有一筆、正負一對 = 雜訊）。")
def lockin_d2(fig, items, p):
    mode = p.get("sweep", SWEEP_MODES[0])
    use_log = p.get("d2_y") == YS[1]
    data = []
    lines = []
    for it in items:
        ds = it.ds
        _dc, ac, _ph = L3.channels(ds.dependents, ds.units)
        if ac is None:
            lines.append(f"run {it.run_id:>4}  沒有 lock-in 通道，略過")
            continue
        I, Vac_raw = L3._col(ds, ac, despike=False)
        amp, src = L3.amp_of(it, p)
        R_raw = Vac_raw / amp
        gone = sorted(i for i in SP.removed(it.run_id, ac) if 0 <= i < len(R_raw))
        R = R_raw.copy()
        R[gone] = np.nan                                  # 「⌫ 修 noise」拿掉的點：兩張都沒有（微分會跳過 NaN）
        w = int(p.get("window", 0) or 0)
        if w <= 0:
            w = auto_window(I)
        d2 = d2_legs(I, R, mode, p.get("method", METHODS[1]), w, int(p.get("order", 3)))
        data.append(dict(it=it, I=I, R=R, R_raw=R_raw, gone=gone, ac=ac, amp=amp, src=src, d2=d2, w=w))
    if not data:
        raise ValueError("選的資料沒有 lock-in 通道（名稱有 Lockin 的量測值）")
    top = bool(p.get("show_top", True))
    if top:
        ax_t, ax_b = fig.subplots(2, 1, sharex=True, gridspec_kw=dict(height_ratios=[1, 1.25]))
    else:
        ax_t, ax_b = None, fig.add_subplot(111)
    sx, ux = si_scale(np.concatenate([d["I"] for d in data]), "A")
    sR, uR = si_scale(np.concatenate([d["R"] for d in data]), "Ω")
    s2 = sR / sx                                           # d²V/dI² 的單位 = dV/dI 的單位 ÷ I 的單位（例如 kΩ/nA）
    u2 = f"{uR}/{ux}"
    off_step = float(p.get("offset") or 0.0)                  # v2.75.0（使用者 18:56）：通用設定的平移 = 下面 d²V/dI² 那張
    shown = [(_logabs(d["d2"][1] / s2), _logabs(d["d2"][3] / s2)) if use_log else (d["d2"][1] / s2, d["d2"][3] / s2)
             for d in data]
    step_t = _step([d["R"] / sR for d in data]) if (off_step and len(data) > 1) else 0.0      # 上面跟著自動等距
    rows = []
    for k, (d, (fy, by)) in enumerate(zip(data, shown)):
        it = d["it"]
        x = d["I"] / sx
        o2 = float(item_value(p, "item_offset", it, k * off_step) or 0.0)
        off = k * step_t
        if ax_t is not None:
            ax_t.plot(*GL.curve(it.run_id, x, d["R"] / sR + off), color=it.color, lw=1.0, label=it.label)
            yR = d["R_raw"] / sR + off
            add_erasable(ax_t, it.run_id, d["ac"], x, yR, np.arange(len(yR)))
            if d["gone"]:
                mark_removed(ax_t, x[d["gone"]], yR[d["gone"]])
        fx, _fd, bx, _bd = d["d2"]
        plot_sweep(ax_b, fx / sx, fy + o2, bx / sx, by + o2, it.color, it.label, lw=1.0)
        fin = np.concatenate([fy, by])
        fin = fin[np.isfinite(fin)]
        lines.append(f"run {it.run_id:>4}  {it.label:<14} I_ac = {d['amp']:.3g} A（{d['src']}）"
                     + (f"　移除了 {len(d['gone'])} 個點" if d["gone"] else "")
                     + (f"　{YS[1] if use_log else 'd²V/dI²'}：{np.min(fin):.3g} ~ {np.max(fin):.3g}" if fin.size else ""))
        for xx, yy in ((fx, _fd), (bx, _bd)):
            rows += [[it.run_id, it.T, a_, b_] for a_, b_ in zip(xx, yy) if np.isfinite(a_)]
    if ax_t is not None:
        ax_t.set_ylabel("dV/dI" + (" + shift" if step_t else "") + f" ({uR})")
        ax_t.tick_params(labelbottom=False)
    ax_b.set_ylabel(f"log₁₀|d²V/dI² [{u2}]|" + (" + shift" if off_step else "") if use_log else "d²V/dI²" + (" + shift" if off_step else "") + f" ({u2})")
    ax_b.set_xlabel(f"I ({ux})")
    if not use_log:
        ax_b.axhline(0, color="0.75", lw=0.6, gid="nohover", zorder=0)
    leg_ax = ax_t if ax_t is not None else ax_b
    if len(data) > 1:
        leg_ax.legend(fontsize=8, loc="upper left", bbox_to_anchor=(1.01, 1), borderaxespad=0)
    ax_b._lta_offset_ax = True                        # 「⇕ 自動」「✎ 逐條」平移照 d²V/dI² 那張算
    meth = p.get("method", METHODS[1])
    head = ["上面：lock-in 的 dV/dI = lock-in 讀數 ÷ I_ac（和「lock-in 三張」一樣）；下面：dV/dI 再對 I 微分一次"
            + ("，取 log₁₀|…|（正負號看不到，小的結構比較明顯）" if use_log else "") + "。",
            f"微分方法：{meth}" + (f"（{data[0]['w']} 點{'（自動）' if not int(p.get('window', 0) or 0) else ''}、"
                                   f"{int(p.get('order', 3))} 階）" if "Savitzky" in str(meth) else "")
            + "；去程 / 回程分開微分。",
            "怎麼看：真的結構每個溫度都在差不多的 I、形狀一樣；只有一筆、正負一對的尖峰多半是雜訊（用「⌫ 修 noise」拿掉後再看一次）。", ""]
    export = {"d2VdI2": (["run_id", "T_K", "I (A)", "d²V/dI² (Ω/A)"], rows)}
    hint = ("下面那張的尖峰 = 上面 dV/dI 的台階、彎折；每個溫度都在同一個 I = 真的。"
            "很小的看不出來：「下面那張畫」選 log₁₀|d²V/dI²|")
    return Result(text="\n".join(head + lines), hint=hint, export=export,
                  cards=[("I_ac", f"{data[0]['amp']:.3g} A")])
