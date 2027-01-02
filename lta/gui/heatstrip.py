"""JDE「每一趟」那一頁下面：量的時候樣品的溫度（v2.230.0，使用者 2027-01-02 在對話裡同意兩次）。

**冷凍機 log 是使用者的隱私，這裡照他同意的範圍做，而且盡量做成拿不到，不是只答應不給：**
- 平常不讀。使用者自己按「＋ 量的時候幾 K」才讀，只在這一次打開軟體有效（不記到設定；不是參數，AI 連線、存下來的流程都打不開它）。
- 只讀 CH9（樣品 holder），只讀畫在圖上那幾筆量的時間。
- 畫在**另外一塊畫布**上，不在分析的圖裡：存圖、存數據、CSV、PPT、HTML、歷史圖、縮圖、Telegram、AI 讀到的圖和文字都沒有這一塊。
  要拍整個視窗給 AI 的時候先收起來（hidden）。
- 不另外存檔、不寫進文字結果和 log。
別的功能要用，要另外問使用者（自我測試 check_heat_private_v2230 會擋）。"""
from __future__ import annotations

import tkinter as tk
from contextlib import contextmanager

import numpy as np

from ..core import fridgelog as FL
from . import theme as T
from .widgets import Tooltip

TALL, SHARE = 180, 0.38       # 這一塊多高（100 % 的螢幕）；矮的視窗最多佔圖的這麼多


def ready(app):
    """現在這張圖有沒有「每一趟」可以對 → [(標題, [(run 們, 一筆一筆的 (info, 磁場))…])]。"""
    from ..analysis2d import diode as D
    a = (getattr(app, "current", None) or {}).get(getattr(app, "category", ""))
    return (getattr(app.fig, "_lta_passes", None) or []) if a is not None and a.name == D.NAME and app.result is not None and app.fig is not None else []


def is_on(app):
    return bool(app.__dict__.get("_heat_on"))


def toggle(app):
    app._heat_on = not is_on(app)
    refresh(app)
    from . import pairbar
    pairbar.refresh(app)
    app.status("下面多一排量的時候的溫度（CH9）：只畫在畫面上，存圖、匯出、AI 都沒有" if is_on(app) else "溫度收起來了", "ok")


def _root(app):
    log = app.warm_log()
    return log.root if log is not None else None


def trace(root, parts):
    """一趟（可能分成好幾筆量）→ (磁場, 溫度)，照量的順序。磁場照時間平均分配：每個磁場花的時間差不多。"""
    bs, ts = [], []
    for info, B in parts:
        w = FL.run_window(info)
        if w is None or len(B) < 2:
            continue
        t, v = FL.series(root, w[0], w[1], FL.SAMPLE)
        ok = np.isfinite(v) & (v > 0)
        if ok.any():
            bs.append(np.interp(t[ok], np.linspace(w[0], w[1], len(B)), np.asarray(B, float)))
            ts.append(v[ok])
    return (np.concatenate(bs), np.concatenate(ts)) if bs else (np.array([]), np.array([]))


def _build(app):
    from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
    from matplotlib.figure import Figure
    box = tk.Frame(app._panel_host.master, bg=T.CARD, height=T.px(TALL))
    box.pack_propagate(False)
    fig = Figure(figsize=(6, 1.8), layout="constrained")
    cv = FigureCanvasTkAgg(fig, master=box)
    cv.get_tk_widget().pack(fill="both", expand=True)
    Tooltip(cv.get_tk_widget(), "量的時候樣品的溫度（冷凍機 log 的 CH9），一條一趟，橫軸照量的時間換成磁場。\n只畫在這裡：存圖、匯出、AI 都拿不到。按左邊「✓ 量的時候幾 K」收起來")
    app._heat_box = dict(box=box, fig=fig, canvas=cv, sig=None)
    return app._heat_box


def _draw(app, h, groups, root):
    from matplotlib import colormaps
    fig = h["fig"]
    fig.clear()
    dark = T.PLOT_DARK["bg"] if T.DARK else None
    fig.set_facecolor(dark or "white")
    ink = T.PLOT_DARK.get("fg", "#e5e5e5") if dark else "0.15"
    axes = fig.subplots(1, len(groups), squeeze=False)[0]
    for k, (ax, (title, xlab, ss, passes)) in enumerate(zip(axes, groups)):
        got = [(name, *trace(root, parts)) for name, parts in passes]
        seen = [(n, b, v) for n, b, v in got if v.size]
        ax.set_facecolor(dark or "white")
        ax.tick_params(labelsize=8, colors=ink)
        for s in ax.spines.values():
            s.set_color(ink)
        if not seen:
            ax.set_xticks([])
            ax.set_yticks([])
            ax.text(0.5, 0.5, "冷凍機 log 沒有這段時間的 CH9", transform=ax.transAxes, ha="center", va="center", fontsize=9, color=ink)
            ax.set_title(title, fontsize=9, loc="left", color=ink)
            continue
        small = max(float(np.nanmax(v)) for _n, _b, v in seen) < 1.0
        u = 1e3 if small else 1.0
        cm = colormaps["viridis"]
        for j, (n, b, v) in enumerate(seen):
            ax.plot(b / ss, v * u, "-", lw=1.2, color=cm(0.15 + 0.7 * j / max(len(seen) - 1, 1)), label=n)
        lost = len(got) - len(seen)
        ax.set_title(f"{title.split(' (')[0]} 量的時候" + (f"（{lost} 趟沒有 log）" if lost else ""), fontsize=9, loc="left", color=ink)
        ax.set_xlabel(xlab, fontsize=9, color=ink)
        ax.set_ylabel(f"T ({'mK' if small else 'K'})", fontsize=9, color=ink)
        ax.ticklabel_format(axis="y", useOffset=False)
        if k == 0 and fig.get_size_inches()[0] * fig.dpi / len(groups) < T.px(330):      # 窄的：標題上面放不下，放在框裡
            ax.legend(fontsize=7, loc="best", labelcolor=ink, frameon=False, handlelength=1.0, labelspacing=0.2)
        elif k == 0:
            ax.legend(fontsize=7.5, loc="lower right", bbox_to_anchor=(1.0, 1.0), borderaxespad=0.1, frameon=False, labelcolor=ink, ncol=5, columnspacing=0.9, handlelength=1.3)      # 放在框的上面：不蓋住線
    h["canvas"].draw()


def refresh(app):
    """畫完圖、換頁、按「＋ 量的時候幾 K」之後：該在就在，不該在就收起來。"""
    h, groups = app.__dict__.get("_heat_box"), ready(app)
    if not (is_on(app) and groups):
        if h is not None:
            h["box"].pack_forget()
            h["fig"].clear()                                                 # 收起來就不留著
            h["sig"] = None
        return
    h = h or _build(app)
    root = _root(app)
    sig = (root, T.DARK, tuple((t, tuple(n for n, _p in ps)) for t, _u, _s, ps in groups), id(app.fig._lta_passes))
    if not h["box"].winfo_manager():
        h["box"].configure(height=int(min(T.px(TALL), max(SHARE * app._panel_host.winfo_height(), T.px(95)))))
        h["box"].pack(side="bottom", fill="x", before=app._panel_host)
    if sig == h["sig"]:
        return
    h["sig"] = sig
    _draw(app, h, groups, root) if root else _say(h, "找不到冷凍機 log 的資料夾：「▾ 工具」→「🌡 冷凍機 log」選一次就好")


def _say(h, text):
    h["fig"].clear()
    h["fig"].text(0.5, 0.5, text, ha="center", va="center", fontsize=9.5)
    h["canvas"].draw()


@contextmanager
def hidden(app):
    """拍整個視窗給 AI 之前先收起來。"""
    h = app.__dict__.get("_heat_box")
    out = h is not None and bool(h["box"].winfo_manager())
    if out:
        h["box"].pack_forget()
        app.root.update_idletasks()
    try:
        yield
    finally:
        if out:
            h["box"].pack(side="bottom", fill="x", before=app._panel_host)
