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
NO_RHYTHM = "看不到干涉的週期：Ic 的起伏在峰的兩邊不一樣（只有一邊有、或每個磁場隨機跳），不給 ΔB 和有效面積"


def field_period(B, Z, volt=True):
    """磁場 × 電流的色圖 → 振盪週期（v2.133.0）：每個磁場把整條 |V|（或 dV/dI）平均成一個「超導強弱」（和 Ic 同方向），再用
    osc_period 的 ln 方法。以前每個電流各自沿磁場做 FFT 再平均，最高的是中央 lobe 的寬度，不是 ΔB（差 2–10 倍）。
    V：∫|V|dI 少掉的面積 ∝ Ic² → 開根號；dV/dI：低於正常電阻（最外側 10 %）的面積 ∝ Ic。
    回傳 (強弱, osc_period 的結果或 None, 是不是因為峰的兩邊不一樣才不給的)。"""
    from .ic_edges import osc_period
    Z = np.abs(np.asarray(Z, float))
    ok = np.isfinite(Z).sum(axis=1) > 0.5 * Z.shape[1]
    if not volt:                                             # 轉折的尖峰會抵掉少掉的面積 → 高過正常電阻的削平
        Z = np.minimum(Z, np.nanmedian(np.concatenate([Z[:, :max(Z.shape[1] // 10, 1)], Z[:, -max(Z.shape[1] // 10, 1):]], axis=1)))
    m = np.full(Z.shape[0], np.nan)
    m[ok] = np.nanmean(Z[ok], axis=1)
    if ok.sum() < 12:
        return m, None, False
    a = np.nanpercentile(m, 98) - m                          # 最不超導的那幾列當 0
    s = np.clip(a, 0, None)
    if volt:                                                 # 開根號會把 Ic 小的那幾個磁場的跳動放大很多，看起來像一個一個的谷：先墊高到三倍的跳動（v2.210.0）
        d2, few = np.abs(np.diff(m, 2)), a[1:-1] < 0.35 * np.nanmax(a)
        z = d2[few & np.isfinite(d2)] if (few & np.isfinite(d2)).sum() >= 8 else d2[np.isfinite(d2)]
        up = 3 * 1.4826 * float(np.median(z)) / np.sqrt(6) if z.size else 0.0
        s = np.sqrt(s + up) - np.sqrt(up)
    b = np.nanmean(np.asarray(B, float), axis=1)
    q = osc_period(b, s, ic=s)
    if q is not None:
        q["sides"] = both_sides(b, s, q["dB"])
        if any(x is not None and x < SAME for x in q["sides"]):
            return s, None, True
    return s, q, False


SAME = 4.5               # 同一個週期在峰的兩邊都要看得到（白雜訊的功率平均是 1；編的真的干涉 164 張、284 邊，最低 5.6）


def both_sides(b, s, dB):
    """這個週期在最高的地方兩邊各有多明顯 → [左, 右]（那一邊掃不到一個半週期 = None）。只有一邊有的不是干涉：兩種狀態輪流、那一段剛好晃得比較厲害（v2.210.0）。"""
    from .ic_edges import envelope
    ok = np.isfinite(b) & np.isfinite(s)
    b, s = b[ok], s[ok]
    o = np.argsort(b, kind="stable")
    b, s = b[o], s[o]
    looks = [y - envelope(b, y, min(np.ptp(b) / 3, 2 * dB)) for y in (np.log(s / np.max(s) + 0.05), s / np.max(s))]      # 側峰看 log 的清楚；很大的圓頂上面一點點起伏，不取 log 的清楚
    at, step, out = b[int(np.argmax(np.convolve(s, np.ones(3) / 3, "same")))], float(np.median(np.diff(b))), []
    for on in (b < at, b > at):
        if on.sum() < 6 or np.ptp(b[on]) < 1.5 * dB or not step > 0:
            out.append(None)
            continue
        x = b[on]
        u, f = 2 * (x - x[0]) / np.ptp(x) - 1, np.linspace(0.5 / dB, max(0.48 / step, 1.0 / dB), 300)
        near, turn, best = np.abs(f - 1 / dB) <= 0.75 / np.ptp(x), np.exp(-2j * np.pi * np.outer(f, x)), 0.0
        for e in looks:
            z = (e[on] - np.polyval(np.polyfit(u, e[on], 2), u)) * np.hanning(len(x) + 2)[1:-1]      # 先扣掉慢慢變的：圓頂兩邊的坡比起伏大很多
            p = np.abs(turn @ z) ** 2 / (float((z * z).sum()) + 1e-300)
            best = max(best, float(p[near].max()) if near.any() else 0.0)
        out.append(best)
    return out


def _traced(m, run):
    """描得到八成以上磁場的那一邊 → (磁場, Ic)；沒有 → None。"""
    from .ic_trace import item_parts
    got = []
    for q in item_parts(m, {}, 1.0, run):
        y = np.where(np.isfinite(q["v"]), q["v"], q["d"])
        on = np.isfinite(y)
        if on.mean() >= 0.8 and np.nanmax(y) > 0:
            got.append((float(on.mean()), q["B"][on], y[on]))
    return max(got, key=lambda q: q[0])[1:] if got else None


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
        from ..core import fraun
        from .ic_edges import check_period, no_period
        s_, q, odd = field_period(m.slow.values, Z, volt=not is_slope(m))
        b_ = np.nanmean(np.asarray(m.slow.values, float), axis=1)
        if q is not None and (None in q["sides"] or np.ptp(b_) < 3 * q["dB"]):      # 只看得到一邊、或範圍裡不到三個週期：和描出來的 Ic 對一下，那裡沒有干涉就不給（v2.210.0）
            line = _traced(m, getattr(it, "run_id", None))
            if line is not None and not fraun.seen(*line):
                q, (b_, s_) = None, line
        if q is None:                                        # v2.205.0：只有一個中央峰 → 沒有週期（以前給 5.1 mT、0.40 μm²）
            none = no_period(b_ / sx, s_, unit=xu) or (NO_RHYTHM if odd else "")
        else:
            other, said, why = check_period(b_ / sx, s_, dict(q, dB=q["dB"] / sx), xu)      # 和「照整個圖案擬合」對一下
            if said and why:                                 # 兩種做法對不上、擬合自己也說不準：照頻譜的，標 ⚠
                said = f"照整個圖案擬合是 {other:.4g} {xu}，和頻譜的對不上"
            elif said:
                q["dB"] = other * sx
            q["said"], q["why"] = said, why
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
        if unsure(q) or q["why"]:
            doubt["週期 ΔB"] = doubt["面積 Φ₀/ΔB"] = q["why"] or "頻譜有好幾個差不多高的峰，不確定是哪一個"
        text = (f"週期 ΔB = {per:.4g} ± {dper:.2g} {xu}，有效面積 Φ₀/ΔB = {area:.4g} μm²" + (f"（⚠ {q['why']}）" if q["why"] else unsure(q)) + (f"\n{q['said']}" if q["said"] else "")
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
