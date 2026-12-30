"""色圖的 FFT、直方圖（v2.77.0，使用者 2026-12-18）：Fraunhofer 的週期（沿磁場 FFT，每一條掃描平均）、整張圖的數值分布。"""
from __future__ import annotations

import numpy as np

from ..core import evidence as EV
from ..core.registry import P, Result, analysis
from ..core.measurement import si_scale
from ..analysis1d.spectrum import spectrum, noise_sigma, _unit_of
from ._common import is_slope

NAME = "FFT／直方圖（色圖：找週期、數值分布）"
WHAT = ["沿慢軸 FFT（例如磁場：Fraunhofer 週期）", "沿快軸 FFT", "數值直方圖"]
DETRENDS = ["減直線", "減平均", "減平滑背景", "不減"]


def field_period(B, Z, volt=True):
    """磁場 × 電流的色圖 → 振盪週期（v2.133.0）：每個磁場把整條 |V|（或 dV/dI）平均成一個「超導強弱」（和 Ic 同方向），再用
    osc_period 的 ln 方法。以前每個電流各自沿磁場做 FFT 再平均，最高的是中央 lobe 的寬度，不是 ΔB（差 2–10 倍）。
    V：∫|V|dI 少掉的面積 ∝ Ic² → 開根號；dV/dI：低於正常電阻（最外側 10 %）的面積 ∝ Ic。回傳 (強弱, osc_period 的結果或 None)。"""
    from .ic_edges import osc_period
    Z = np.abs(np.asarray(Z, float))
    ok = np.isfinite(Z).sum(axis=1) > 0.5 * Z.shape[1]
    if not volt:                                             # 轉折的尖峰會抵掉少掉的面積 → 高過正常電阻的削平
        Z = np.minimum(Z, np.nanmedian(np.concatenate([Z[:, :max(Z.shape[1] // 10, 1)], Z[:, -max(Z.shape[1] // 10, 1):]], axis=1)))
    m = np.full(Z.shape[0], np.nan)
    m[ok] = np.nanmean(Z[ok], axis=1)
    if ok.sum() < 12:
        return m, None
    a = np.nanpercentile(m, 98) - m                          # 最不超導的那幾列當 0
    s = np.sqrt(np.clip(a, 0, None)) if volt else np.clip(a, 0, None)
    return s, osc_period(np.nanmean(np.asarray(B, float), axis=1), s, ic=s)


@analysis("2D", NAME, group="看圖", icon="∿", order=29, multi=False, params=[
    P("what", "看什麼", WHAT[0], WHAT,
      tip="沿慢軸：每一個快軸的值（例如每個電流）各自沿慢軸（例如磁場）做 FFT，再平均；磁場 × 電流的圖另外用整條 I–V 算 Fraunhofer 的週期 ΔB；"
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
    amps, f_ref, doubt = [], None, {}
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
    sa, ua = si_scale(A[1:], m.z.unit)                       # 振幅常常比原本的訊號小很多：自己挑單位（v2.165.0）
    ax.plot(fs[1:], A[1:] / sa, color="C0", lw=1.2, label="每條的頻譜平均")
    lo = min(8, max(A.size - 2, 0))                          # 補零 4 倍：前 8 格 = 不到 2 個週期（整段的趨勢），不能當週期
    k = lo + int(np.argmax(A[lo:])) if A.size > lo + 2 else None
    mode = str(getattr(it.info, "mode", "") or "")
    q, none = None, ""
    if along_slow and axis_obj.unit == "T" and mode == "current_bias":
        s_, q = field_period(m.slow.values, Z, volt=not is_slope(m))
        if q is None:                                        # v2.205.0：只有一個中央峰 → 沒有週期（以前給 5.1 mT、0.40 μm²）
            from .ic_edges import no_period
            none = no_period(np.nanmean(np.asarray(m.slow.values, float), axis=1) / sx, s_, unit=xu)
    cards = []
    text = f"沿{'慢' if along_slow else '快'}軸做 FFT、{len(amps)} 條平均"
    if q is not None:
        from ..core.physics import PHI0
        from .ic_edges import unsure
        per, dper = q["dB"] / sx, q["d_dB"] / sx
        ax.axvline(1 / per, color="C3", ls=":", lw=1.4, label=f"ΔB = {per:.4g} {xu}")
        ax.legend(fontsize=8)
        area = PHI0 / q["dB"] * 1e12
        cards += [("週期 ΔB", f"{per:.4g} ± {dper:.2g} {xu}"), ("面積 Φ₀/ΔB", f"{area:.4g} μm²")]
        if unsure(q):
            doubt["週期 ΔB"] = doubt["面積 Φ₀/ΔB"] = "頻譜有好幾個差不多高的峰，不確定是哪一個"
        text = (f"週期 ΔB = {per:.4g} ± {dper:.2g} {xu}，有效面積 Φ₀/ΔB = {area:.4g} μm²" + unsure(q)
                + f"\n（每個磁場的整條 I–V 平均成超導的強弱再找週期，不受中央 lobe 影響）\n藍線 = {text}，最高的地方常常是中央 lobe 的寬度，不是 ΔB")
    elif none:
        cards.append(("干涉", EV.NONE))
        text += f"\n{none}"
    elif k is not None and f_ref[k] > 0:
        per = 1.0 / f_ref[k] / sx
        span = float(np.nanmax(axis_obj.values) - np.nanmin(axis_obj.values))
        seen, why = EV.tone(A, k, lo, span * f_ref[k], lines=len(amps))
        if seen == "no":
            cards.append(("週期", EV.NONE))
            text += f"；看不到週期（{why}）"
        else:
            ax.axvline(fs[k], color="C3", ls=":", lw=1)
            cards.append(("週期", f"{per:.4g} {xu}"))
            text += f"；最高的峰 {fs[k]:.4g} /{xu}，週期 {per:.4g} {xu}" + (f"　⚠ {why}" if why else "")
            if why:
                doubt["週期"] = why
    ax.set_xlabel(f"頻率 (1/{xu})" if xu else "頻率")
    ax.set_ylabel(f"平均振幅 ({ua})" if ua else "平均振幅")
    if p["ylog"]:
        ax.set_yscale("log")
    return Result(text=text, cards=cards, doubt=doubt, hint="虛線 = 週期；Fraunhofer：週期 ΔB = Φ₀ / 有效面積")
