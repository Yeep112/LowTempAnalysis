"""色圖的 FFT、直方圖（v2.77.0，使用者 2026-12-18）：Fraunhofer 的週期（沿磁場 FFT，每一條掃描平均）、整張圖的數值分布。"""
from __future__ import annotations

import numpy as np

from ..core.registry import P, Result, analysis
from ..core.measurement import si_scale
from ..analysis1d.spectrum import spectrum, noise_sigma, _unit_of

NAME = "FFT／直方圖（色圖：找週期、數值分布）"
WHAT = ["沿慢軸 FFT（例如磁場：Fraunhofer 週期）", "沿快軸 FFT", "數值直方圖"]
DETRENDS = ["減直線", "減平均", "減平滑背景", "不減"]


@analysis("2D", NAME, group="看資料", icon="∿", order=29, multi=False, params=[
    P("what", "看什麼", WHAT[0], WHAT,
      tip="沿慢軸：每一個快軸的值（例如每個電流）各自沿慢軸（例如磁場）做 FFT，再平均 → Fraunhofer 的週期 ΔB；"
          "數值直方圖：整張圖的值的分布"),
    P("detrend", "先減掉", DETRENDS[0], DETRENDS, active=lambda p: "FFT" in str(p.get("what")), needs="看什麼選 FFT",
      tip="減直線（預設）：斜的背景不會變成很大的低頻；減平滑背景：只留快的振盪"),
    P("ylog", "取 log", True),
    P("bins", "分幾格", 80, active=lambda p: "直方圖" in str(p.get("what")), needs="看什麼選直方圖",
      tip="直方圖分成幾格：點多時可以分細一點"),
], help="色圖沿某一個軸的 FFT（每一條平均；找 Fraunhofer 的週期 ΔB）或整張圖的數值直方圖。")
def map_spectrum(fig, items, p):
    it = items[0]
    m = it.map2d()
    ax = fig.add_subplot(111)
    Z = np.asarray(m.z.values, float)
    zscale, _zu = si_scale(m.z.values, m.z.unit, name=m.z.name)
    zl = f"{m.z.sym} ({_zu})" if _zu else m.z.sym
    if "直方圖" in p["what"]:
        v = Z[np.isfinite(Z)]
        ax.hist(v / zscale, bins=max(int(p["bins"]), 5), histtype="stepfilled", alpha=0.6, color="C0")
        ax.set_xlabel(zl)
        ax.set_ylabel("次數")
        if p["ylog"]:
            ax.set_yscale("log")
        sig = noise_sigma(np.diff(Z, axis=1).ravel()) / np.sqrt(2) if Z.shape[1] > 2 else float("nan")
        zu = _unit_of(zl)
        return Result(text=f"{v.size} 點；中位數 {np.median(v) / zscale:.4g} {zu}；相鄰點估的雜訊 σ ≈ {sig / zscale:.4g} {zu}",
                      cards=[("中位數", f"{np.median(v) / zscale:.4g} {zu}"), ("雜訊 σ", f"{sig / zscale:.4g} {zu}")])
    along_slow = "慢軸" in p["what"]
    axis_obj = m.slow if along_slow else m.fast
    sx, _xu = si_scale(axis_obj.values, axis_obj.unit, name=axis_obj.name)
    xl = f"{axis_obj.sym} ({_xu})" if _xu else axis_obj.sym
    xu = _unit_of(xl) or axis_obj.unit
    amps, f_ref = [], None
    n_lines = Z.shape[1] if along_slow else Z.shape[0]
    for k in range(n_lines):
        x = (m.slow.values[:, k] if along_slow else m.fast.values[k, :])
        y = (Z[:, k] if along_slow else Z[k, :])
        sp = spectrum(x, y, p["detrend"])
        if sp is None:
            continue
        f, amp, _pk = sp
        if f_ref is None:
            f_ref = f
        if f.size == f_ref.size:
            amps.append(amp)
    if not amps:
        raise ValueError("點太少，沒辦法做 FFT")
    A = np.mean(amps, axis=0)
    fs = f_ref * sx
    ax.plot(fs[1:], A[1:] / zscale, color="C0", lw=1.2)
    k = 2 + int(np.argmax(A[2:])) if A.size > 4 else None
    cards = []
    text = f"沿{'慢' if along_slow else '快'}軸做 FFT、{len(amps)} 條平均"
    if k is not None and f_ref[k] > 0:
        ax.axvline(fs[k], color="C3", ls=":", lw=1)
        per = 1.0 / f_ref[k] / sx
        cards.append(("週期", f"{per:.4g} {xu}"))
        text += f"；最高的峰 {fs[k]:.4g} /{xu}，週期 {per:.4g} {xu}"
    ax.set_xlabel(f"頻率 (1/{xu})" if xu else "頻率")
    ax.set_ylabel(f"平均振幅 ({_unit_of(zl)})" if _unit_of(zl) else "平均振幅")
    if p["ylog"]:
        ax.set_yscale("log")
    return Result(text=text, cards=cards, hint="虛線 = 最高的峰；Fraunhofer：週期 ΔB = Φ₀ / 有效面積")
