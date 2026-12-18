"""🗂 歷史圖（v2.77.0，使用者 2026-12-18，學 LabOne 的 History list）：每次畫好的圖自動記一筆，
可以改名、⭐ 留著（不會被擠掉）、勾選好幾筆疊在同一張圖上比較（例如三種平滑程度一起看）、↺ 回到那一步的設定。

只記在記憶體（每個資料庫各自一串，最多 MAX 筆；⭐ 的不會被擠掉）；要留下來用「存圖」或「📝 筆記」。
記的是畫好的線（每條最多 MAX_PTS 點）和設定，不另外存圖檔：記一筆只要幾毫秒，不拖慢畫圖。"""
from __future__ import annotations

import time
import tkinter as tk
from tkinter import ttk

import numpy as np

from . import theme as T
from .widgets import Tooltip

MAX = 40
MAX_PTS = 4000
STYLES = ["-", "--", ":", "-."]


def _thin(a):
    a = np.asarray(a)
    if a.ndim != 1 or len(a) <= MAX_PTS:
        return np.array(a, dtype=float, copy=True) if a.ndim == 1 else np.array([], float)
    idx = np.linspace(0, len(a) - 1, MAX_PTS).astype(int)
    return np.asarray(a[idx], dtype=float)


def capture(fig):
    """圖 → 每張子圖的線（x、y、名稱、顏色）、軸名稱、log；色圖只記「有色圖」。"""
    from .. import api
    out = []
    for ax in api.main_axes(fig):
        if getattr(ax, "name", "") == "3d":
            out.append({"lines": [], "map": True, "xlabel": "", "ylabel": "", "title": ""})
            continue
        lines = []
        for ln in ax.get_lines():
            if not ln.get_visible():
                continue
            x, y = _thin(ln.get_xdata()), _thin(ln.get_ydata())
            if len(x) < 2 or len(x) != len(y):
                continue
            lab = str(ln.get_label() or "")
            lines.append({"x": x, "y": y, "label": "" if lab.startswith("_") else lab,
                          "color": ln.get_color(), "lw": float(ln.get_linewidth() or 1.2)})
        out.append({"lines": lines, "map": bool(ax.collections or ax.images) and not lines,
                    "xlabel": ax.get_xlabel(), "ylabel": ax.get_ylabel(), "title": ax.get_title(),
                    "xscale": ax.get_xscale(), "yscale": ax.get_yscale()})
    return out


def _entries(app):
    hist = getattr(app, "_fig_history", None)
    if hist is None:
        hist = app._fig_history = {}
    key = getattr(getattr(app, "db", None), "path", "") or ""
    return hist.setdefault(key, [])


def entries(app):
    return list(_entries(app))


def record(app, a, items, params, res):
    """畫好一張圖（不是畫到一半的部分結果）→ 記一筆。回傳那一筆（記不了 → None）。"""
    try:
        from ..core.codegen import changed_params
        from ..core.registry import defaults_for
        from ..core import pipeline as PL
        lst = _entries(app)
        ids = [it.run_id for it in items]
        full = {k: v for k, v in (params or {}).items() if not str(k).startswith("_")}
        try:
            changed = changed_params(full, defaults_for(a, items))
        except Exception:
            changed = {}
        steps = PL.active_steps(getattr(app, "_pipeline", None), app.category)
        sig = (a.name, tuple(ids), repr(sorted(changed.items(), key=str)), repr(steps))
        if lst and lst[-1].get("sig") == sig:               # 同一張圖重畫（換視窗大小、量測中更新）→ 更新那一筆就好
            e = lst[-1]
            e["axes"] = capture(app.fig)
            e["t"] = time.time()
            return e
        n = (max((x["id"] for x in lst), default=0) + 1)
        runs = f"run {ids[0]}" if len(ids) == 1 else f"run {min(ids)}–{max(ids)}（{len(ids)} 筆）"
        diff = "；".join(f"{k}={v}" for k, v in list(changed.items())[:4] if not isinstance(v, dict))
        e = dict(id=n, t=time.time(), analysis=a.name, title=a.title(getattr(app, "probe", None)),
                 category=app.category, runs=ids, runs_text=runs, params=full, changed=changed, steps=steps,
                 steps_text=PL.describe(steps) if steps else "", sig=sig,
                 name=f"#{n} {a.title(getattr(app, 'probe', None))}" + (f"（{diff}）" if diff else ""),
                 star=False, on=False, axes=capture(app.fig),
                 cards=[(str(c[0]), str(c[1])) for c in (getattr(res, "cards", None) or []) if len(c) >= 2][:6])
        lst.append(e)
        while len(lst) > MAX:                               # 擠掉最舊、沒有 ⭐ 的
            old = next((x for x in lst if not x.get("star")), None)
            if old is None:
                break
            lst.remove(old)
        win = getattr(app, "_history_win", None)
        if win is not None:
            try:
                if win.win.winfo_exists():
                    win.refresh()
            except tk.TclError:
                pass
        return e
    except Exception as ex:
        app._history_err = f"{type(ex).__name__}: {ex}"           # 記不了不影響畫圖；測試看得到原因
        return None


def overlay(fig, chosen, axis=0):
    """chosen 那幾筆的第 axis 張子圖疊在一起：每一筆一種線型（實線、虛線…），圖例寫是哪一筆。回傳畫了幾條線。"""
    fig.clear()
    ax = fig.add_subplot(111)
    n = 0
    xl = yl = ""
    scales = None
    for k, e in enumerate(chosen):
        axes = e.get("axes") or []
        if axis >= len(axes):
            continue
        info = axes[axis]
        xl = xl or info.get("xlabel", "")
        yl = yl or info.get("ylabel", "")
        scales = scales or (info.get("xscale", "linear"), info.get("yscale", "linear"))
        ls = STYLES[k % len(STYLES)]
        for j, ln in enumerate(info.get("lines") or []):
            lab = e["name"] if j == 0 else "_" + e["name"]
            if len(info["lines"]) > 1 and ln.get("label"):
                lab = f"{e['name']}：{ln['label']}"
            ax.plot(ln["x"], ln["y"], ls, color=ln.get("color"), lw=ln.get("lw", 1.2), label=lab,
                    alpha=1.0 if k == 0 else 0.85)
            n += 1
    ax.set_xlabel(xl)
    ax.set_ylabel(yl)
    if scales:
        try:
            ax.set_xscale(scales[0])
            ax.set_yscale(scales[1])
        except ValueError:
            pass
    if n:
        ax.legend(fontsize=8, frameon=False)
    else:
        ax.text(0.5, 0.5, "勾選的幾筆在這張子圖沒有曲線（色圖不能疊：用 ↺ 回到那一步看）",
                ha="center", va="center", transform=ax.transAxes, fontsize=9, color="#6b7280", wrap=True)
    ax.grid(True, alpha=0.4)
    return n


def restore(app, e):
    """↺ 回到這一步：換回那個功能、選回那幾筆 run、參數改回那時候的（Ctrl+Z 可以復原）。"""
    from . import guide as G
    if e.get("category") != app.category or app.current.get(app.category).name != e["analysis"]:
        G.goto_feature(app, e["analysis"])
    try:
        app.select_run_ids(e["runs"])
    except Exception as ex:
        app.status(f"選不回那幾筆：{ex}", "warn")
    vals = {k: v for k, v in (e.get("params") or {}).items() if not isinstance(v, dict)}
    if vals:
        app.set_params(vals, f"↺ 回到歷史圖「{e['name']}」的設定（Ctrl+Z 復原）")
    return True


class HistoryWindow:
    def __init__(self, app):
        self.app = app
        old = getattr(app, "_history_win", None)
        try:
            if old is not None and old.win.winfo_exists():
                old.win.lift()
                old.refresh()
                self.__dict__ = old.__dict__
                return
        except tk.TclError:
            pass
        app._history_win = self
        acc = T.ACCENTS[app.category]
        self.win = win = tk.Toplevel(app.root)
        win.title("🗂 歷史圖：勾選幾筆疊在一起比較")
        win.configure(bg=T.CARD)
        try:
            win.transient(app.root)
        except tk.TclError:
            pass
        tk.Label(win, text="每次畫好的圖自動記一筆。勾選（點 ☐）幾筆 → 右邊疊在一起；點兩下改名；⭐ 留著不會被擠掉；"
                           "↺ 回到那一步的設定。", bg=T.CARD, fg=acc["text"], font=T.font(9), anchor="w",
                 justify="left", wraplength=T.px(760)).pack(fill="x", padx=10, pady=(8, 4))
        bar = tk.Frame(win, bg=T.CARD)
        bar.pack(side="bottom", fill="x", padx=10, pady=(4, 8))
        body = tk.PanedWindow(win, orient="horizontal", bg=T.CARD, sashwidth=6, bd=0)
        body.pack(fill="both", expand=True, padx=10)
        left = tk.Frame(body, bg=T.CARD)
        right = tk.Frame(body, bg=T.CARD)
        body.add(left, minsize=T.px(260), width=T.px(360))
        body.add(right, minsize=T.px(300))
        cols = ("on", "name", "time")
        self.tree = ttk.Treeview(left, columns=cols, show="headings", selectmode="browse", height=14)
        for c, txt, w in (("on", "比", 34), ("name", "名稱（點兩下改）", 230), ("time", "時間", 60)):
            self.tree.heading(c, text=txt)
            self.tree.column(c, width=T.px(w), stretch=(c == "name"), anchor="center" if c != "name" else "w")
        sb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.bind("<Button-1>", self._click, add="+")
        self.tree.bind("<Double-Button-1>", self._rename)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.draw())
        top = tk.Frame(right, bg=T.CARD)
        top.pack(fill="x")
        tk.Label(top, text="子圖", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(side="left")
        self.axis_var = tk.StringVar(value="1")
        self.axis_box = ttk.Combobox(top, textvariable=self.axis_var, state="readonly", width=4, values=["1"])
        self.axis_box.pack(side="left", padx=(4, 8))
        self.axis_box.bind("<<ComboboxSelected>>", lambda e: self.draw())
        Tooltip(self.axis_box, "有好幾張子圖時要疊哪一張（例如曲線 + 微分的第 2 張是微分）")
        self.info = tk.Label(top, text="", bg=T.CARD, fg=T.MUTED, font=T.font(8), anchor="w", justify="left", width=1)
        self.info.pack(side="left", fill="x", expand=True)
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
        self.fig = Figure(figsize=(5.2, 3.8), layout="constrained")
        self.canvas = FigureCanvasTkAgg(self.fig, master=right)
        self.canvas.get_tk_widget().pack(fill="both", expand=True)
        for text, fn, tip in (("↺ 回到這一步", self._restore, "換回那個功能、那幾筆 run、那時候的參數（Ctrl+Z 可以復原）"),
                              ("⭐ 留著", self._star, "⭐ 的不會被新的擠掉（最多記 %d 筆）" % MAX),
                              ("✕ 刪掉", self._delete, "刪掉選的那一筆"),
                              ("☐ 全部不勾", self._clear, "取消所有勾選")):
            b = ttk.Button(bar, text=text, style="Small.TButton", command=fn)
            b.pack(side="left", padx=(0, 6))
            Tooltip(b, tip)
        ttk.Button(bar, text="關閉", style="Small.TButton", command=self.close).pack(side="right")
        win.bind("<Escape>", lambda e: self.close())
        win.protocol("WM_DELETE_WINDOW", self.close)
        try:
            win.geometry(f"{T.px(860)}x{T.px(470)}")
        except tk.TclError:
            pass
        self.refresh()

    # ---- 清單
    def refresh(self):
        lst = _entries(self.app)
        sel = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        for e in reversed(lst):                              # 最新的在最上面
            self.tree.insert("", "end", iid=str(e["id"]),
                             values=("☑" if e.get("on") else "☐", ("⭐ " if e.get("star") else "") + e["name"],
                                     time.strftime("%H:%M", time.localtime(e["t"]))))
        keep = [i for i in sel if self.tree.exists(i)]
        if keep:
            self.tree.selection_set(keep)
        elif lst:
            self.tree.selection_set(str(lst[-1]["id"]))
        self.draw()

    def entry(self, iid):
        return next((e for e in _entries(self.app) if str(e["id"]) == str(iid)), None)

    def selected(self):
        sel = self.tree.selection()
        return self.entry(sel[0]) if sel else None

    def chosen(self):
        """要疊的：勾選的（照時間順序）；都沒勾 → 選的那一筆。"""
        on = [e for e in _entries(self.app) if e.get("on")]
        if on:
            return on
        e = self.selected()
        return [e] if e else []

    def toggle(self, iid):
        e = self.entry(iid)
        if e is not None:
            e["on"] = not e.get("on")
            self.tree.set(iid, "on", "☑" if e["on"] else "☐")
            self.draw()

    def _click(self, ev):
        try:
            if self.tree.identify_region(ev.x, ev.y) == "cell" and self.tree.identify_column(ev.x) == "#1":
                row = self.tree.identify_row(ev.y)
                if row:
                    self.toggle(row)
                    return "break"
        except tk.TclError:
            pass
        return None

    def rename(self, iid, name):
        e = self.entry(iid)
        if e is not None and str(name).strip():
            e["name"] = str(name).strip()[:80]
            self.refresh()

    def _rename(self, ev):
        row = self.tree.identify_row(ev.y)
        e = self.entry(row) if row else None
        if e is None:
            return
        from tkinter import simpledialog
        name = simpledialog.askstring("改名", "這一筆的名稱（例如「平滑 21 點」）：", initialvalue=e["name"], parent=self.win)
        if name:
            self.rename(row, name)

    def _restore(self):
        e = self.selected()
        if e is not None:
            restore(self.app, e)

    def _star(self):
        e = self.selected()
        if e is not None:
            e["star"] = not e.get("star")
            self.refresh()

    def _delete(self):
        e = self.selected()
        if e is not None:
            _entries(self.app).remove(e)
            self.refresh()

    def _clear(self):
        for e in _entries(self.app):
            e["on"] = False
        self.refresh()

    # ---- 右邊的圖
    def draw(self):
        ch = self.chosen()
        n_ax = max((len(e.get("axes") or []) for e in ch), default=1) or 1
        vals = [str(k + 1) for k in range(n_ax)]
        try:
            self.axis_box.configure(values=vals)
            if self.axis_var.get() not in vals:
                self.axis_var.set("1")
            k = int(self.axis_var.get()) - 1
        except (tk.TclError, ValueError):
            k = 0
        n = overlay(self.fig, ch, k)
        e = self.selected()
        txt = ""
        if e is not None:
            txt = f"{e['title']}　{e['runs_text']}"
            if e.get("changed"):
                txt += "　改過：" + "；".join(f"{k_}={v}" for k_, v in list(e["changed"].items())[:5]
                                              if not isinstance(v, dict))
            if e.get("steps_text"):
                txt += "　處理：" + e["steps_text"]
            if e.get("cards"):
                txt += "　" + "　".join(f"{a}：{b}" for a, b in e["cards"][:3])
        try:
            ww = self.info.winfo_width()
            self.info.configure(text=txt, wraplength=max(ww if isinstance(ww, int) else 0, T.px(200)))
            self.canvas.draw_idle()
        except tk.TclError:
            pass
        self.n_lines = n
        return n

    def close(self):
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        if getattr(self.app, "_history_win", None) is self:
            self.app._history_win = None
