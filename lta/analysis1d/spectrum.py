"""FFT 頻譜、數值直方圖（v2.77.0，使用者 2026-12-18，學 arbok-inspector 內建的 FFT / histogram）。

FFT：曲線先排好、內插成等間距、減掉背景（直線 / 平均 / 平滑背景）、加 Hann 窗 → 振幅對頻率（1 / X 的單位），
     最高的峰換成週期（例如 Fraunhofer 的 ΔB、振盪的週期、雜訊的頻率）。
直方圖：量測值、減掉平滑之後的殘差（= 雜訊）或相鄰點的差的分布；寫出雜訊 σ（用 MAD，跳點不會把 σ 撐大）、
       超過 5σ 的有幾點（可能是跳點，可以用 ⌫ 橡皮擦拿掉）。"""
from __future__ import annotations

import numpy as np

from ..core.registry import P, Result, analysis
from ._common import curves_of, axis_scale

FFT_NAME = "FFT 頻譜（找週期、雜訊頻率）"
HIST_NAME = "直方圖（數值分布、雜訊 σ、跳點）"
DETRENDS = ["減直線", "減平均", "減平滑背景", "不減"]
WINDOWS = ["Hann", "不加"]
HIST_WHAT = ["減掉平滑後的殘差（雜訊）", "量測值", "相鄰點的差"]
MAX_N = 1 << 16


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
    yp = np.r_[np.full(pad, y[0]), y, np.full(pad, y[-1])]
    return np.convolve(yp, k, mode="valid")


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
    F = np.fft.rfft(ys * w)
    f = np.fft.rfftfreq(ys.size, dx)
    amp = 2 * np.abs(F) / max(w.sum(), 1e-30)
    peak = None
    if amp.size > 4:
        k = 2 + int(np.argmax(amp[2:]))                        # 0、1 是直流和整段的趨勢
        peak = float(f[k])
    return f, amp, peak


def noise_sigma(r):
    """雜訊的 σ（用 MAD 估：少數跳點不會把 σ 撐大）。"""
    r = np.asarray(r, float)
    r = r[np.isfinite(r)]
    if r.size == 0:
        return float("nan")
    return float(1.4826 * np.median(np.abs(r - np.median(r))))


def _unit_of(label):
    """「I (μA)」→ "μA"。"""
    return label.rsplit("(", 1)[-1].rstrip(")") if "(" in label else ""


@analysis("1D", FFT_NAME, group="看資料", icon="∿", order=36, params=[
    P("detrend", "先減掉", DETRENDS[0], DETRENDS,
      tip="減直線（預設）：斜的背景不會變成很大的低頻；減平滑背景：只留快的振盪（看週期很小的那種）"),
    P("window", "窗函數", WINDOWS[0], WINDOWS, tip="Hann：邊緣不連續造成的假頻率比較小（一般都用這個）"),
    P("ylog", "振幅取 log", True, tip="雜訊頻率、很小的峰比較看得出來"),
    P("show_curve", "上面畫原本的曲線", True, tip="上面原本的曲線（減掉背景後的），下面頻譜"),
], help="曲線的 FFT：振幅對頻率（1 / X 的單位），最高的峰換成週期（例如 Fraunhofer 的 ΔB、振盪的週期、雜訊頻率）。")
def fft_spectrum(fig, items, p):
    curves = curves_of(items)
    sx, xl = axis_scale([c.x for c in curves])
    sy, yl = axis_scale([c.y for c in curves])
    xu = _unit_of(xl) or curves[0].x.unit
    ax_c = fig.add_subplot(211) if p["show_curve"] else None
    ax = fig.add_subplot(212) if ax_c is not None else fig.add_subplot(111)
    lines, rows, cards = [], [], []
    for it, c in zip(items, curves):
        sp = spectrum(c.x.values, c.y.values, p["detrend"], p["window"])
        if sp is None:
            lines.append(f"{it.label}：點太少，沒辦法做 FFT")
            continue
        f, amp, peak = sp
        fs = f * sx                                            # 1 / (顯示的 X 單位)
        ax.plot(fs[1:], amp[1:] / sy, color=it.color, label=it.label, lw=1.1)
        if ax_c is not None:
            u = uniform(c.x.values, c.y.values)
            if u is not None:
                ax_c.plot(u[0] / sx, detrend(u[0], u[1], p["detrend"]) / sy, color=it.color, lw=1, label=it.label)
        if peak:
            ax.axvline(peak * sx, color=it.color, ls=":", lw=1)
            per = 1.0 / peak / sx
            lines.append(f"{it.label}：最高的峰 f = {peak * sx:.4g} /{xu}　週期 = {per:.4g} {xu}")
            if len(cards) < 3:
                cards.append((f"週期（{it.label}）" if len(items) > 1 else "週期", f"{per:.4g} {xu}"))
            rows.append([it.run_id, peak, 1 / peak])
    ax.set_xlabel(f"頻率 (1/{xu})" if xu else "頻率")
    ax.set_ylabel(f"振幅 ({_unit_of(yl)})" if _unit_of(yl) else "振幅")
    if p["ylog"]:
        ax.set_yscale("log")
    if ax_c is not None:
        ax_c.set_xlabel(xl)
        ax_c.set_ylabel(yl + ("（減掉背景）" if p["detrend"] != "不減" else ""))
        ax_c.set_title("原本的曲線", fontsize=9)
    if len(items) > 1:
        ax.legend(fontsize=8)
    return Result(text="\n".join(lines), cards=cards,
                  export={"fft_peaks": (["run_id", "peak_freq (1/SI)", "period (SI)"], rows)},
                  hint="虛線 = 最高的峰；週期 = 1 / 頻率。最左邊很大的是背景的趨勢：「先減掉」換成減平滑背景試試")


@analysis("1D", HIST_NAME, group="看資料", icon="▥", order=37, params=[
    P("what", "看什麼", HIST_WHAT[0], HIST_WHAT,
      tip="殘差（預設）= 量測值減掉平滑後的曲線 = 雜訊；量測值 = 數值本身的分布；相鄰點的差 = 跳點最明顯"),
    P("smooth", "平滑點數（殘差用）", 21, active=lambda p: "殘差" in str(p.get("what")), needs="看什麼選殘差"),
    P("bins", "分幾格", 60, tip="直方圖分成幾格：點多時可以分細一點"),
    P("ylog", "次數取 log", False, tip="少數的跳點（尾巴）比較看得出來"),
], help="數值的直方圖：雜訊 σ（MAD 估計，跳點不會撐大）、超過 5σ 的點有幾個（可能是跳點，用 ⌫ 橡皮擦拿掉）。")
def histogram(fig, items, p):
    curves = curves_of(items)
    sy, yl = axis_scale([c.y for c in curves])
    yu = _unit_of(yl)
    ax = fig.add_subplot(111)
    lines, cards, rows = [], [], []
    for it, c in zip(items, curves):
        y = np.asarray(c.y.values, float)
        y = y[np.isfinite(y)]
        if y.size < 5:
            continue
        what = p["what"]
        if "殘差" in what:
            v = y - smooth(y, int(p["smooth"]))
        elif "差" in what:
            v = np.diff(y)
        else:
            v = y
        sig = noise_sigma(v)
        med = float(np.median(v))
        out = int(np.sum(np.abs(v - med) > 5 * sig)) if sig > 0 else 0
        ax.hist(v / sy, bins=max(int(p["bins"]), 5), histtype="step", color=it.color, label=it.label, lw=1.3)
        if sig > 0 and "量測值" not in what:
            xs = np.linspace(med - 5 * sig, med + 5 * sig, 200)
            n_bins = max(int(p["bins"]), 5)
            width = (np.nanmax(v) - np.nanmin(v)) / n_bins or 1.0
            g = v.size * width / (sig * np.sqrt(2 * np.pi)) * np.exp(-0.5 * ((xs - med) / sig) ** 2)
            ax.plot(xs / sy, g, ls="--", color=it.color, lw=0.9)
        lines.append(f"{it.label}：σ = {sig / sy:.4g} {yu}（MAD）　超過 5σ：{out} 點" + ("（可能是跳點）" if out else ""))
        if len(cards) < 2:
            cards.append(("雜訊 σ" if len(items) == 1 else f"σ（{it.label}）", f"{sig / sy:.4g} {yu}"))
        if len(items) == 1:
            cards.append(("超過 5σ", f"{out} 點"))
        rows.append([it.run_id, sig, out])
    ax.set_xlabel(("殘差 " if "殘差" in p["what"] else ("相鄰點的差 " if "差" in p["what"] else "")) + yl)
    ax.set_ylabel("次數")
    if p["ylog"]:
        ax.set_yscale("log")
    if len(items) > 1:
        ax.legend(fontsize=8)
    return Result(text="\n".join(lines), cards=cards,
                  export={"noise": (["run_id", "sigma (SI)", "n_over_5sigma"], rows)},
                  hint="虛線 = 照 σ 畫的常態分布；尾巴超出很多 = 有跳點（⌫ 橡皮擦 → 右鍵「自動找跳點」）")
