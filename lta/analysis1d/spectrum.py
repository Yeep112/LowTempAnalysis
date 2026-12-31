"""FFT 頻譜、數值直方圖（v2.77.0，使用者 2026-12-18，學 arbok-inspector 內建的 FFT / histogram）。

FFT：曲線先排好、內插成等間距、減掉背景（直線 / 平均 / 平滑背景）、加 Hann 窗 → 振幅對頻率（1 / X 的單位），
     最高的峰換成週期（例如 Fraunhofer 的 ΔB、振盪的週期、雜訊的頻率）。
直方圖：量測值、減掉平滑之後的殘差（= 雜訊）或相鄰點的差的分布；寫出雜訊 σ（用 MAD，跳點不會把 σ 撐大）、
       有幾個跳點（跳出去又回來的，可以用 ⌫ 修 noise 拿掉）、超過 5σ 的有幾點。"""
from __future__ import annotations

import math

import numpy as np

from ..core import evidence as EV
from ..core.edgesmooth import _smooth
from ..core.measurement import si_scale, si_text
from ..core.leftout import said
from ..core.registry import P, Result, analysis
from ._common import curves_of, axis_scale

FFT_NAME = "FFT 頻譜（找週期、雜訊頻率）"
HIST_NAME = "直方圖（數值分布、雜訊 σ、跳點）"
DETRENDS = ["減直線", "減平均", "減平滑背景", "不減"]
WINDOWS = ["Hann", "不加"]
HIST_WHAT = ["減掉平滑後的殘差（雜訊）", "量測值", "相鄰點的差"]
MAX_N = 1 << 16
FIRST = 8                # 從頻譜的第幾格開始找最高的峰（補零 4 倍：前 8 格 = 不到 2 個週期，是整段的趨勢）


def uniform(x, y):
    """排好、同一個 x 取平均、內插成等間距：回傳 (x, y, dx)；點太少 → None。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    if x.size < 8:
        return None
    ux, inv = np.unique(x, return_inverse=True)
    if ux.size < 8:
        return None
    uy = np.bincount(inv, weights=y) / np.bincount(inv)
    n = int(min(max(ux.size, 8), MAX_N))
    xs = np.linspace(ux[0], ux[-1], n)
    return xs, np.interp(xs, ux, uy), float(xs[1] - xs[0])


def smooth(y, w):
    w = int(max(3, w)) | 1
    if y.size < w + 2:
        return np.full_like(y, np.nanmean(y))
    k = np.ones(w) / w
    pad = w // 2
    # v2.205.0：頭尾照那一段的直線接出去。以前接一段平的，斜的曲線（電阻）頭尾各有 10 點差很多，直方圖寫成「20 個跳點」（真的 0 個）
    i = np.arange(w)
    head, tail = np.polyfit(i, y[:w], 1), np.polyfit(i, y[-w:], 1)
    yp = np.r_[np.polyval(head, np.arange(-pad, 0)), y, np.polyval(tail, np.arange(w, w + pad))]
    return np.convolve(yp, k, mode="valid")


def spikes(y, w=9):
    """跳出去、一兩點之內又回來的 → [(第一點, 最後一點)…]（v2.205.0）。和附近 w 點的中位數（先扣掉那一段的斜率）比：台階、轉折附近的中位數會跟著走，不會算進來。"""
    y = np.asarray(y, float)
    if y.size < 2 * w:
        return []
    h = w // 2
    p = np.r_[2 * y[0] - y[h:0:-1], y, 2 * y[-1] - y[-2:-h - 2:-1]]
    W = np.lib.stride_tricks.sliding_window_view(p, w)
    s = np.median(np.diff(W, axis=1), axis=1)
    q = y - np.median(W - s[:, None] * np.arange(-h, h + 1), axis=1)
    sig = max(noise_sigma(q), 1e-12 * float(np.ptp(y)))
    far = np.flatnonzero(np.abs(q) > 6 * sig)
    if not far.size:
        return []
    runs = np.split(far, np.flatnonzero(np.diff(far) > 1) + 1)
    # 前後兩點接得起來（跳出去又回來）才算
    ok = lambda a, b: a > 0 and b < y.size - 1 and abs((y[b + 1] - y[a - 1]) - (b - a + 2) * s[a - 1]) < 0.5 * min(abs(q[a]), abs(q[b]))      # noqa: E731
    return [(int(r[0]), int(r[-1])) for r in runs if r.size <= 2 and ok(r[0], r[-1])]


def leftover(y, w):
    """量測值減掉平滑 = 雜訊 → (每一點的雜訊, 跳點 [(第一點, 最後一點)…])。用跳變留著的平滑（core/edgesmooth，v2.205.0）：
    以前用移動平均，超導 IV 的轉折、台階也算成雜訊——真的 2 nV 寫成 256 nV。平滑會吃掉一點雜訊，照剩下的比例放大回來；沒有平滑到的點不算。"""
    y = np.asarray(y, float)
    out = spikes(y)
    if y.size < 9:
        return y - np.mean(y), out
    z0 = y.copy()
    for a, b in out:
        z0[a:b + 1] = np.interp(np.arange(a, b + 1), [a - 1, b + 1], [y[a - 1], y[b + 1]])
    z, v, _parts = _smooth(z0[None, :], max(int(w), 5) | 1, True)
    keep = v[0] < 0.9
    for a, b in out:
        keep[a:b + 1] = True
    return ((y - z[0]) / np.sqrt(np.maximum(1 - v[0], 0.1)))[keep], out


def detrend(x, y, how, w=51):
    if how == "減直線":
        return y - np.polyval(np.polyfit(x, y, 1), x)
    if how == "減平均":
        return y - np.mean(y)
    if how == "減平滑背景":
        return y - smooth(y, max(w, y.size // 10))
    return y


def spectrum(x, y, how="減直線", window="Hann"):
    """(頻率 [1/x 的 SI 單位], 振幅 [y 的單位], 最高峰的頻率)；點太少 → None。"""
    u = uniform(x, y)
    if u is None:
        return None
    xs, ys, dx = u
    ys = detrend(xs, ys, how)
    w = np.hanning(ys.size) if window == "Hann" else np.ones(ys.size)
    npad = int(min(4 * ys.size, MAX_N * 4))                   # v2.81.0：補零 4 倍 + 拋物線內插，峰的位置準很多
    F = np.fft.rfft(ys * w, n=npad)
    f = np.fft.rfftfreq(npad, dx)
    amp = 2 * np.abs(F) / max(w.sum(), 1e-30)
    peak = None
    if amp.size > 10:
        k0 = FIRST                                             # 直流和整段的趨勢（補零後 = 前 2 格 × 4）
        k = k0 + int(np.argmax(amp[k0:]))
        peak = float(f[k])
        if 0 < k < amp.size - 1:
            a, b_, c = np.log(amp[k - 1:k + 2] + 1e-300)
            den = a - 2 * b_ + c
            if den < 0:
                peak = float(f[k] + 0.5 * (a - c) / den * (f[1] - f[0]))
    return f, amp, peak


def noise_sigma(r):
    """雜訊的 σ（用 MAD 估：少數跳點不會把 σ 撐大）。"""
    r = np.asarray(r, float)
    r = r[np.isfinite(r)]
    if r.size == 0:
        return float("nan")
    return float(1.4826 * np.median(np.abs(r - np.median(r))))


def _inv_b(c, bmin):
    """SdH：橫軸換成 1/B（只用 |B| ≥ bmin；正負磁場一起用 |B|）。"""
    from dataclasses import replace
    B = np.asarray(c.x.values, float)
    y = np.asarray(c.y.values, float)
    m = np.isfinite(B) & np.isfinite(y) & (np.abs(B) >= max(bmin, 1e-6))
    return replace(c, x=replace(c.x, name="1/B", unit="1/T", values=1.0 / np.abs(B[m])), y=replace(c.y, values=y[m]))


def _unit_of(label):
    """「I (μA)」→ "μA"。"""
    return label.rsplit("(", 1)[-1].rstrip(")") if "(" in label else ""


@analysis("1D", FFT_NAME, group="看圖", icon="∿", order=36, params=[
    P("detrend", "先減掉", DETRENDS[0], DETRENDS,
      tip="減直線（預設）：斜的背景不會變成很大的低頻；減平滑背景：只留快的振盪（看週期很小的那種）"),
    P("window", "窗函數", WINDOWS[0], WINDOWS, tip="Hann：邊緣不連續造成的假頻率比較小（一般都用這個）"),
    P("ylog", "振幅取 log", True, tip="雜訊頻率、很小的峰比較看得出來"),
    P("show_curve", "上面畫原本的曲線", True, tip="上面原本的曲線（減掉背景後的），下面頻譜"),
    P("inv_b", "橫軸換成 1/B（SdH 振盪 → 載子濃度）", False, section="SdH 振盪（橫軸是磁場時）",
      tip="R_xx 對 1/B 是週期性的：FFT 的頻率 B_F（T）→ n = g·e·B_F/h；只有橫軸是磁場（T）時有用"),
    P("bmin", "1/B 只用 |B| ≥（T）", 1.0, section="SdH 振盪（橫軸是磁場時）",
      tip="低磁場沒有振盪、1/B 很大會把頻譜弄亂；從看得到振盪的磁場開始"),
    P("degen", "簡併度 g", "4（石墨烯：自旋 × 能谷）", ["4（石墨烯：自旋 × 能谷）", "2（一般 2DEG：自旋）", "1"],
      section="SdH 振盪（橫軸是磁場時）", tip="每個 Landau 能階的簡併：石墨烯 4（自旋 × 能谷）、GaAs 等一般 2DEG 是 2（自旋）"),
], help="曲線的 FFT：振幅對頻率（1 / X 的單位），最高的峰換成週期（例如 SQUID 的振盪、雜訊頻率；Ic(B) 的 Fraunhofer 圖案用 2D 的「描出 Ic 邊界」，那裡會去掉中央 lobe 的影響）。"
        "橫軸是磁場時：週期 ΔB 換成 SQUID / 接面的有效面積 A = Φ₀/ΔB；勾「橫軸換成 1/B」做 SdH 振盪 → 載子濃度。")
def fft_spectrum(fig, items, p):
    curves = curves_of(items)
    sdh = bool(p.get("inv_b")) and curves[0].x.unit == "T"
    if sdh:
        curves = [_inv_b(c, float(p.get("bmin", 1.0))) for c in curves]
    sx, xl = axis_scale([c.x for c in curves], "無" if sdh else "自動")
    sy, yl = axis_scale([c.y for c in curves])
    xu = _unit_of(xl) or curves[0].x.unit
    field = curves[0].x.unit == "T" and not sdh
    ax_c = fig.add_subplot(211) if p["show_curve"] else None
    ax = fig.add_subplot(212) if ax_c is not None else fig.add_subplot(111)
    lines, rows, cards, amps, left, doubt = [], [], [], [], [], {}
    for it, c in zip(items, curves):
        sp = spectrum(c.x.values, c.y.values, p["detrend"], p["window"])
        if sp is None:
            lines.append(f"{it.label}：點太少，沒辦法做 FFT")
            continue
        f, amp, peak = sp
        fs = f * sx                                            # 1 / (顯示的 X 單位)
        amps.append((ax.plot(fs[1:], amp[1:], color=it.color, label=it.label, lw=1.1)[0], amp[1:]))
        if ax_c is not None:
            u = uniform(c.x.values, c.y.values)
            if u is not None:
                left.append((ax_c.plot(u[0] / sx, detrend(u[0], u[1], p["detrend"]), color=it.color, lw=1, label=it.label)[0]))
        if peak:
            per = 1.0 / peak / sx
            xf = np.asarray(c.x.values, float)
            span = float(np.nanmax(xf) - np.nanmin(xf))        # 頻率解析度 1/L：週期的 ± 取一半
            seen, why = EV.tone(amp, int(np.argmin(np.abs(f - peak))), FIRST, span * peak)
            if seen == "no":                                   # v2.205.0：純雜訊也有一根最高的，以前照樣給週期（11.4 nA）
                lines.append(f"{it.label}：看不到週期（{why}）")
                rows.append([it.run_id, np.nan, np.nan])
                if len(cards) < 3:
                    cards.append(("週期" if len(items) == 1 else f"週期（{it.label}）", EV.NONE))
                continue
            ax.axvline(peak * sx, color=it.color, ls=":", lw=1)
            lines.append(f"{it.label}：最高的峰 f = {peak * sx:.4g} ± {0.5 / span * sx:.2g} /{xu}　週期 = {per:.4g} {xu}"
                         f"（這段有 {span * peak:.3g} 個週期{'，⚠ 太少，數字只能參考' if span * peak < 3 else ''}）")
            n_cards = len(cards)
            if sdh:                                    # 1/B 的頻率就是 B_F（T）
                from ..core import physics as PH
                g = int(str(p.get("degen", "4"))[0])
                n = PH.sdh_density(peak, g)
                lines[-1] += f"　→ B_F = {peak:.4g} T，n = {n * 1e-4:.4g} cm⁻²（g = {g}）"
                if len(cards) < 3:
                    cards.append(("n（SdH）" if len(items) == 1 else f"n（{it.label}）", f"{n * 1e-4:.4g} cm⁻²"))
                if len(items) == 1:
                    cards.append(("B_F", f"{peak:.4g} T"))
            elif field:                                 # 週期 ΔB → 有效面積 A = Φ₀/ΔB
                from ..core import physics as PH
                A = PH.PHI0 * peak * 1e12
                lines[-1] += f"　→ 有效面積 A = Φ₀/ΔB = {A:.4g} μm²"
                if len(cards) < 3:
                    cards.append(("週期 ΔB" if len(items) == 1 else f"ΔB（{it.label}）", f"{per:.4g} {xu}"))
                if len(items) == 1:
                    cards.append(("面積 Φ₀/ΔB", f"{A:.4g} μm²"))
            elif len(cards) < 3:
                cards.append((f"週期（{it.label}）" if len(items) > 1 else "週期", f"{per:.4g} {xu}"))
            rows.append([it.run_id, peak, 1 / peak])
            if span * peak < 3:                                # 太少：卡片也要標（以前只寫在文字裡）
                doubt.update({k_: f"這一段只有 {span * peak:.2g} 個週期：可能只是慢慢的起伏，不是振盪" for k_, _v in cards[n_cards:]})
    ax.set_xlabel(f"頻率 (1/{xu})" if xu else "頻率")
    sa, ua = si_scale(np.concatenate([a for _l, a in amps]) if amps else [1.0], curves[0].y.unit)      # 振幅常常比原本的訊號小很多：自己挑單位
    for ln, a in amps:
        ln.set_ydata(a / sa)
    ax.relim()
    ax.autoscale_view()
    ax.set_ylabel(f"振幅 ({ua})" if ua else "振幅")
    if p["ylog"]:
        ax.set_yscale("log")
    if ax_c is not None:
        ax_c.set_xlabel(xl)
        sc, uc = si_scale(np.concatenate([ln.get_ydata() for ln in left]) if left else [1.0], curves[0].y.unit)
        for ln in left:
            ln.set_ydata(ln.get_ydata() / sc)
        ax_c.relim()
        ax_c.autoscale_view()
        ax_c.set_ylabel(curves[0].y.sym + (f" ({uc})" if uc else "") + ("（減掉背景）" if p["detrend"] != "不減" else ""))
        ax_c.set_title("原本的曲線", fontsize=9)
    if len(items) > 1:
        ax.legend(fontsize=8)
    return Result(text="\n".join(lines), cards=cards, doubt=doubt,
                  export={"fft_peaks": (["run_id", "peak_freq (1/SI)", "period (SI)"], rows)},
                  hint="虛線 = 最高的峰；週期 = 1 / 頻率。最左邊很大的是背景的趨勢：「先減掉」換成減平滑背景試試")


@analysis("1D", HIST_NAME, group="看圖", icon="▥", order=37, params=[
    P("what", "看什麼", HIST_WHAT[0], HIST_WHAT,
      tip="殘差（預設）= 量測值減掉平滑後的曲線 = 雜訊；量測值 = 數值本身的分布；相鄰點的差 = 跳點最明顯"),
    P("smooth", "平滑點數（殘差用）", 21, active=lambda p: "殘差" in str(p.get("what")), needs="看什麼選殘差"),
    P("bins", "分幾格", 60, tip="直方圖分成幾格：點多時可以分細一點"),
    P("ylog", "次數取 log", False, tip="少數的跳點（尾巴）比較看得出來"),
    P("shapiro_f", "微波頻率 f（GHz；標 Shapiro 台階 V = n·hf/2e，0 = 不標）", 0.0, section="Shapiro 台階（有加微波時）",
      tip="看什麼選「量測值」、量的是電壓：照微波頻率在 n·hf/2e 畫線，台階的電壓會在直方圖上變成尖峰"),
], help="數值的直方圖：雜訊 σ（MAD 估計，跳點不會撐大）、有幾個跳點（跳出去又回來的，用 ⌫ 修 noise 拿掉）。"
        "有加微波時填頻率：照 n·hf/2e 標 Shapiro 台階（台階在直方圖上是尖峰）。")
def histogram(fig, items, p):
    curves = curves_of(items)
    what, vals, jumps, reach, few = p["what"], [], [], 0.0, []
    for it, c in zip(items, curves):
        y = np.asarray(c.y.values, float)
        y = y[np.isfinite(y)]
        if y.size >= 5:
            r, at = leftover(y, int(p["smooth"])) if "殘差" in what else (np.diff(y) if "差" in what else y, None)
            if r.size >= 5:
                vals.append((it, r))
                jumps.append(None if at is None else len(at))
                continue
        few.append((it.run_id, "點太少（不到 5 點）"))
    if "量測值" not in what:                                  # v2.205.0：台階、轉折的地方差幾百個 σ，一格就比雜訊寬 → 只畫 ±12σ，外面的算在最邊上那一格
        for _i, v in vals:
            s_, far = noise_sigma(v), float(np.max(np.abs(v - np.median(v))))
            reach = max(reach, 12 * s_ if s_ > 0 and far > 40 * s_ else far)
    clip = lambda v: np.clip(v, np.median(v) - reach, np.median(v) + reach) if reach > 0 else v      # noqa: E731
    sy, yu = si_scale(np.concatenate([clip(v) for _i, v in vals]) if vals else [1.0], curves[0].y.unit)      # 殘差、相鄰點的差比訊號小很多：照要畫的數字挑單位（v2.165.0）
    yl = f"{curves[0].y.sym} ({yu})" if yu else curves[0].y.sym
    ax = fig.add_subplot(111)
    lines, cards, rows = [], [], []
    for (it, v), n_spike in zip(vals, jumps):
        sig = noise_sigma(v)
        med = float(np.median(v))
        out = int(np.sum(np.abs(v - med) > 5 * sig)) if sig > 0 else 0
        n_bins, v_ = max(int(p["bins"]), 5), clip(v)
        ax.hist(v_ / sy, bins=n_bins, histtype="step", color=it.color, label=it.label, lw=1.3)
        if sig > 0 and "量測值" not in what:
            xs = np.linspace(med - 5 * sig, med + 5 * sig, 200)
            width = (np.nanmax(v_) - np.nanmin(v_)) / n_bins or 1.0
            up, lo = (xs - med + width / 2) / (sig * 2 ** 0.5), (xs - med - width / 2) / (sig * 2 ** 0.5)
            g = 0.5 * v.size * np.array([math.erf(a) - math.erf(b) for a, b in zip(up, lo)])       # 每一格預期幾次：不會超過總點數（σ 比一格小很多時以前會畫到 1e15；v2.165.0）
            ax.plot(xs / sy, g, ls="--", color=it.color, lw=0.9)
        s_txt = si_text(sig, curves[0].y.unit, 4)                # σ 自己挑單位：比最大的殘差小很多時以前寫成 0.000223 μV
        wide = int(np.sum(v_ != v))
        if n_spike is None:
            lines.append(f"{it.label}：σ = {s_txt}（MAD）　超過 5σ：{out} 點" + ("（可能是跳點）" if out else ""))
        else:                                                 # 跳出去又回來的才是跳點；往上跳了沒有回來的是台階（超導 → 正常態），不要當雜訊拿掉
            lines.append(f"{it.label}：σ = {s_txt}（MAD）　跳出去又回來的（跳點）：{n_spike} 個　超過 5σ：{out} 點"
                         + ("，多出來的是台階或轉折，不是跳點" if out > 2 * n_spike + 5 else ""))
        if wide:
            lines.append(f"　橫軸只畫 ±12σ：{wide} 點在外面（最遠 {si_text(float(np.max(np.abs(v - med))), curves[0].y.unit, 3)}），算在最邊上那一格")
        if len(cards) < 2:
            cards.append(("雜訊 σ" if len(items) == 1 else f"σ（{it.label}）", s_txt))
        if len(items) == 1:
            cards.append(("超過 5σ", f"{out} 點") if n_spike is None else ("跳點", f"{n_spike} 個"))
        rows.append([it.run_id, sig, out])
    f_ghz = float(p.get("shapiro_f") or 0)
    if f_ghz > 0 and curves and curves[0].y.unit == "V":
        from ..core import physics as PH
        step = PH.shapiro_V(1, f_ghz * 1e9)
        x0, x1 = ax.get_xlim()
        nmax = int(max(abs(x0), abs(x1)) * sy / step) if step > 0 else 0
        if nmax > 60:
            lines.append(f"Shapiro：台階 hf/2e = {step * 1e6:.4g} μV，太密了（{nmax} 條）不畫")
        else:
            for n_ in range(-nmax, nmax + 1):
                ax.axvline(n_ * step / sy, color="#7c3aed", ls=":", lw=0.8, gid="nohover")
            lines.append(f"Shapiro：f = {f_ghz:g} GHz → 台階間距 hf/2e = {step * 1e6:.4g} μV（紫色虛線 = n·hf/2e）")
            cards.append(("hf/2e", f"{step * 1e6:.4g} μV"))
    ax.set_xlabel(("殘差 " if "殘差" in p["what"] else ("相鄰點的差 " if "差" in p["what"] else "")) + yl)
    ax.set_ylabel("次數")
    if p["ylog"]:
        ax.set_yscale("log")
    if len(items) > 1:
        ax.legend(fontsize=8)
    return Result(text="\n".join(said(few) + lines), cards=cards,
                  export={"noise": (["run_id", "sigma (SI)", "n_over_5sigma"], rows)},
                  hint="虛線 = 照 σ 畫的常態分布；尾巴超出很多 = 有跳點（⌫ 修 noise → 右鍵「自動找跳點」）")
