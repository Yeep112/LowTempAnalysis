"""設定視窗的「真的圖」預覽（v2.101.0，建議 24）。

用 matplotlib 的 Agg 畫一張小圖（幾條 IV 曲線＋圖例），顏色用設定裡的數據顏色、深色主題用深色圖區，
轉成 PNG 給 tk.PhotoImage 顯示。只用合成的曲線，不讀使用者的資料。
"""
from __future__ import annotations

import base64
import io


def mini_plot_png(cycle, dark=False, width_px=300, height_px=170, n=None, curves=None, labels=("I (μA)", "V (mV)")):
    """回傳 PNG bytes：n 條（預設 = 顏色數，最多 8）合成的 IV 曲線。
    curves = [(x, y, 名稱)…]（v2.102.0：畫面上選的那幾筆真的資料）→ 用真的曲線，labels = (x 軸, y 軸)。"""
    import numpy as np
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from . import theme as T
    colors = list(cycle or T.PLOT_CYCLE)
    n = max(1, min(int(n or len(colors)), 8))
    dpi = 100
    fig = Figure(figsize=(width_px / dpi, height_px / dpi), dpi=dpi)
    FigureCanvasAgg(fig)
    pd = T.PLOT_DARK
    bg = pd["bg"] if dark else "white"
    fig.set_facecolor(bg)
    ax = fig.add_subplot(111)
    ax.set_facecolor(bg)
    if curves:
        for i, (cx, cy, name) in enumerate(list(curves)[:8]):
            cx, cy = np.asarray(cx, float), np.asarray(cy, float)
            step = max(1, cx.size // 400)                       # 預覽不用每一點都畫
            ax.plot(cx[::step], cy[::step], color=colors[i % len(colors)], lw=1.2, label=str(name)[:14])
        n = min(len(curves), 8)
    else:
        x = np.linspace(-1, 1, 121)
        for i in range(n):
            gap = 0.25 + 0.08 * i
            y = np.where(np.abs(x) < gap, 0.15 * x, np.sign(x) * (np.abs(x) - gap) * 2.2 + 0.15 * np.sign(x) * gap)
            ax.plot(x, y + 0.02 * i, color=colors[i % len(colors)], lw=1.3, label=f"{1.6 + 0.4 * i:.1f} K")
    edge, tick, label = (pd["edge"], pd["tick"], pd["label"]) if dark else ("#a3acb9", "#4b5563", "#374151")
    for sp in ax.spines.values():
        sp.set_color(edge)
    ax.tick_params(colors=tick, labelsize=7, direction="in")
    ax.grid(True, color=pd["grid"] if dark else "#e8ecf2", lw=0.6)
    ax.set_xlabel(labels[0], color=label, fontsize=8)
    ax.set_ylabel(labels[1], color=label, fontsize=8)
    leg = ax.legend(fontsize=6, frameon=False, loc="upper left", ncol=2 if n > 4 else 1)
    for t in leg.get_texts():
        t.set_color(pd["title"] if dark else "#1f2937")
    fig.subplots_adjust(left=0.17, right=0.97, top=0.95, bottom=0.24)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=dpi, facecolor=bg)
    return buf.getvalue()


def photo(master, cycle, dark=False, width_px=300, height_px=170, curves=None, labels=("I (μA)", "V (mV)")):
    """tk.PhotoImage（呼叫的人要留著參照，不然圖會消失）。"""
    import tkinter as tk
    data = base64.b64encode(mini_plot_png(cycle, dark, width_px, height_px, curves=curves, labels=labels)).decode("ascii")
    return tk.PhotoImage(master=master, data=data)


def before_after_png(before, after, xlabel="", ylabels=("", ""), color="#2563eb", dark=False,
                     width_px=560, height_px=230):
    """資料處理的前後比較（v2.101.0，建議 25）：before / after 都是 (x, y)；上下兩張，左邊「處理前」灰線、右邊「處理後」。"""
    import numpy as np
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from . import theme as T
    pd = T.PLOT_DARK
    bg = pd["bg"] if dark else "white"
    edge, tick, label = (pd["edge"], pd["tick"], pd["label"]) if dark else ("#a3acb9", "#4b5563", "#374151")
    dpi = 100
    fig = Figure(figsize=(width_px / dpi, height_px / dpi), dpi=dpi)
    FigureCanvasAgg(fig)
    fig.set_facecolor(bg)
    axs = fig.subplots(1, 2)
    for ax, (x, y), name, c, yl in ((axs[0], before, "處理前", "#9ca3af", ylabels[0]),
                                    (axs[1], after, "處理後", color, ylabels[1])):
        ax.set_facecolor(bg)
        x, y = np.asarray(x, float), np.asarray(y, float)
        ok = np.isfinite(x) & np.isfinite(y)
        if ok.any():
            ax.plot(x[ok], y[ok], color=c, lw=1.2)
        else:
            ax.text(0.5, 0.5, "沒有資料", ha="center", va="center", transform=ax.transAxes, color=tick, fontsize=8)
        for sp in ax.spines.values():
            sp.set_color(edge)
        ax.tick_params(colors=tick, labelsize=7, direction="in")
        ax.grid(True, color=pd["grid"] if dark else "#e8ecf2", lw=0.6)
        ax.set_title(name, fontsize=8, color=label)
        ax.set_xlabel(xlabel, fontsize=7, color=label)
        ax.set_ylabel(yl, fontsize=7, color=label)
    fig.subplots_adjust(left=0.1, right=0.98, top=0.88, bottom=0.2, wspace=0.35)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=dpi, facecolor=bg)
    return buf.getvalue()


def photo_png(master, png):
    import tkinter as tk
    return tk.PhotoImage(master=master, data=base64.b64encode(png).decode("ascii"))


def app_curves(app, limit=8):
    """畫面上選的 1D 資料（只用已經讀進來的，不另外讀檔）→ ([(x, y, 名稱)…], (x 軸, y 軸))；沒有 → (None, 預設軸名)。"""
    try:
        import numpy as np
        from ..core.registry import Item
        from ..core import measurement as M
        if not app.db or app.category != "1D":
            return None, ("I (μA)", "V (mV)")
        from ..core.runfilter import labels
        got, infos = [], app._selected_infos()[:limit]
        named = labels(infos)
        for info in infos:
            ds = app.cache.get(info.run_id)
            if ds is not None:
                got.append((Item(ds, "", "#000", steps=[]).curve(), app._label(info, named)))
        if not got:
            return None, ("I (μA)", "V (mV)")
        c0 = got[0][0]                                        # 全部共用一個單位（以前每條各自換，疊在一起會差 1000 倍；v2.165.0）
        (sx, ux), (sy, uy) = (M.si_scale(np.concatenate([np.ravel(getattr(c, k).values) for c, _l in got]), getattr(c0, k).unit) for k in "xy")
        out = [(c.x.values / sx, c.y.values / sy, lab) for c, lab in got]
        labs = tuple(f"{a.sym} ({u})" if u else a.sym for a, u in ((c0.x, ux), (c0.y, uy)))
        return out, labs
    except Exception:
        return None, ("I (μA)", "V (mV)")
