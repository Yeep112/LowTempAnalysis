"""「✂ 切線」選單：一次產生一組切線、複製 / 貼上切線位置（可以貼到別的 run、別的功能）、斜率清單。

做法參考 InSpectra Gadget（起點、終點、間距一次產生一系列切線，套用色盤上色；切線在圖之間複製貼上）
與 colorview2d（點兩點量斜率 y = m·x + t，加註解存成清單）。"""
from __future__ import annotations
from ..core.quiet import swallowed as _swallowed

import csv
import tkinter as tk
from tkinter import filedialog, simpledialog, ttk

import numpy as np

from . import theme as T
from .widgets import ScrollFrame, Tooltip, fit_scroll_dialog

CMAPS = ["（輪流：tab10）", "viridis", "plasma", "coolwarm", "turbo", "cividis"]


def _oc(app):
    return getattr(getattr(app, "result", None), "on_click", None)


def cut_menu(app, widget):
    oc = _oc(app)
    m = tk.Menu(app.root, tearoff=0)
    has = oc is not None and hasattr(oc, "set_cuts")
    st = "normal" if has else "disabled"
    k = app.cut_panel_index() if hasattr(app, "cut_panel_index") else None
    if k is not None:                                     # v2.102.0：收起 / 顯示切線圖
        shown = k not in app._hidden_panels()
        m.add_command(label="▭ 收起下面的切線圖（色圖放大）" if shown else "▤ 顯示切線圖",
                      command=lambda: app.toggle_cut_panel())
        m.add_separator()
    m.add_command(label="⫼ 一次產生一組切線（起點、終點、間距）…", command=lambda: series_dialog(app), state=st)
    m.add_command(label="🎨 切線依位置用色盤上色…", command=lambda: recolor_menu(app, widget), state=st)
    m.add_separator()
    n = len(oc.get_cuts()) if has else 0
    m.add_command(label=f"⧉ 複製切線位置（{n} 條）", command=lambda: copy_cuts(app), state="normal" if n else "disabled")
    clip = getattr(app, "_cut_clip", None)
    m.add_command(label=f"📋 貼上切線位置（{len(clip)} 條）" if clip else "📋 貼上切線位置（還沒複製）",
                  command=lambda: paste_cuts(app), state="normal" if clip else "disabled")
    m.add_separator()
    ns = len(oc.get_slopes()) if has and hasattr(oc, "get_slopes") else 0
    m.add_command(label=f"📐 斜率清單（{ns} 條；Ctrl + 拖曳畫斜線）…", command=lambda: SlopeDialog(app),
                  state="normal" if has and hasattr(oc, "get_slopes") else "disabled")
    if not has:
        m.add_separator()
        m.add_command(label="（目前的圖沒有切線：畫 2D 色圖 + 點擊切線的功能）", state="disabled")
    try:
        m.tk_popup(widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height())
    finally:
        try:
            m.grab_release()
        except Exception:
            _swallowed()


def _apply_cuts(app, xs):
    oc = _oc(app)
    oc.set_cuts(xs)
    if getattr(oc, "changed", None):
        oc.changed(list(oc.get_cuts()))
    app._relayout_next()
    app.canvas.draw_idle()


def series_dialog(app):
    oc = _oc(app)
    if oc is None or not hasattr(oc, "set_cuts"):
        return
    ax = getattr(oc, "drag_ax", None)
    lo, hi = sorted(ax.get_xlim()) if ax is not None else (0.0, 1.0)
    win = tk.Toplevel(app.root)
    win.title("⫼ 一次產生一組切線")
    win.configure(bg=T.CARD)
    win.transient(app.root)
    pad = T.px(12)
    # 按鈕固定在最下面；其他放在可以捲動的區塊（150% 縮放、768 高的螢幕也放得下，視窗可以拖大拖小）
    b = tk.Frame(win, bg=T.CARD)
    b.pack(side="bottom", fill="x", padx=pad, pady=(6, pad))
    sf = ScrollFrame(win, bg=T.CARD)
    sf.pack(fill="both", expand=True)
    body = sf.body
    xl = (getattr(oc, "axis_labels", ("慢軸",))[0])
    tk.Label(body, text=f"位置用色圖橫軸的單位：{xl}", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(anchor="w", padx=pad,
                                                                                         pady=(pad, 4))
    grid = tk.Frame(body, bg=T.CARD)
    grid.pack(anchor="w", padx=pad)
    span = hi - lo
    vars_ = {}
    for r, (key, lab, val) in enumerate((("start", "起點", lo + 0.1 * span), ("stop", "終點", hi - 0.1 * span),
                                         ("step", "間距", span / 8))):
        tk.Label(grid, text=lab, bg=T.CARD, fg=T.TEXT).grid(row=r, column=0, sticky="w", pady=2)
        v = tk.StringVar(value=f"{val:.4g}")
        ttk.Entry(grid, textvariable=v, width=12).grid(row=r, column=1, padx=6, pady=2)
        vars_[key] = v
    keep = tk.BooleanVar(value=False)
    ttk.Checkbutton(body, text="保留原本的切線（加在後面）", variable=keep).pack(anchor="w", padx=pad, pady=(6, 0))
    cmv = tk.StringVar(value=CMAPS[1])
    row = tk.Frame(body, bg=T.CARD)
    row.pack(fill="x", padx=pad, pady=4)
    tk.Label(row, text="顏色", bg=T.CARD, fg=T.TEXT).pack(side="left")
    ttk.Combobox(row, textvariable=cmv, values=CMAPS, state="readonly", width=16).pack(side="left", padx=6)
    msg = tk.Label(body, text="", bg=T.CARD, fg=T.ERROR, font=T.font(9), justify="left", wraplength=T.px(320))
    msg.pack(anchor="w", padx=pad)

    def ok():
        try:
            a, b, st = (float(vars_[k].get()) for k in ("start", "stop", "step"))
        except ValueError:
            msg.configure(text="起點、終點、間距要填數字")
            return
        if st == 0:
            msg.configure(text="間距不能是 0")
            return
        st = abs(st) if b >= a else -abs(st)
        xs = list(np.arange(a, b + st * 0.5, st))
        if len(xs) > 60:
            msg.configure(text=f"會產生 {len(xs)} 條，太多了（最多 60 條）：把間距改大")
            return
        if keep.get():
            xs = list(oc.get_cuts()) + xs
        _apply_cuts(app, xs)
        cm = cmv.get()
        if hasattr(oc, "recolor"):
            oc.recolor(None if cm == CMAPS[0] else cm)
        app.canvas.draw_idle()
        app.status(f"已產生 {len(xs)} 條切線（右鍵在切線上可以刪除單一條；Ctrl+Z 不會復原切線）", "ok")
        win.destroy()

    ttk.Button(b, text="產生", style="Accent.TButton", command=ok).pack(side="right")
    ttk.Button(b, style="Ghost.TButton", text="取消", command=win.destroy).pack(side="right", padx=6)
    win.bind("<Return>", lambda e: ok())
    win.bind("<Escape>", lambda e: win.destroy())
    win.lta_scroll = sf

    def place(w, h):                             # 主視窗中間
        return (app.root.winfo_rootx() + (app.root.winfo_width() - w) // 2,
                app.root.winfo_rooty() + (app.root.winfo_height() - h) // 3)
    fit_scroll_dialog(win, sf, bottom=b, place=place)
    return win


def recolor_menu(app, widget):
    oc = _oc(app)
    if oc is None or not hasattr(oc, "recolor"):
        return
    m = tk.Menu(app.root, tearoff=0)
    for name in CMAPS:
        m.add_command(label=name, command=lambda n=name: (oc.recolor(None if n == CMAPS[0] else n),
                                                         app.canvas.draw_idle()))
    try:
        m.tk_popup(widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height())
    finally:
        try:
            m.grab_release()
        except Exception:
            _swallowed()


def copy_cuts(app):
    oc = _oc(app)
    if oc is None or not hasattr(oc, "get_cuts"):
        return
    xs = [float(x) for x in oc.get_cuts()]
    app._cut_clip = xs
    text = ", ".join(f"{x:.6g}" for x in xs)
    try:
        app.root.clipboard_clear()
        app.root.clipboard_append(text)
    except tk.TclError:
        pass
    app.status(f"已複製 {len(xs)} 條切線的位置：{text}（到別的 run / 功能按「✂ 切線 → 貼上」）", "ok")


def paste_cuts(app):
    """貼上：色圖 + 切線 → 換成這些切線；「指定位置的疊圖」「切線 + 轉折點」→ 填進位置參數；「跨 run 比較」→ 第一個位置。"""
    xs = list(getattr(app, "_cut_clip", None) or [])
    if not xs:
        return
    oc = _oc(app)
    if oc is not None and hasattr(oc, "set_cuts"):
        _apply_cuts(app, xs)
        app.status(f"已貼上 {len(xs)} 條切線", "ok")
        return
    a = app.current.get(app.category)
    keys = {q.key for q in (a.params if a else [])}
    text = ", ".join(f"{x:.6g}" for x in xs)
    for key in ("positions", "fields"):
        if key in keys:
            app.set_params({key: text}, f"切線位置貼到「{a.title(app.probe)}」：{text}")
            return
    if "pos" in keys:
        app.set_params({"pos": f"{xs[0]:.6g}"}, f"比較位置設為 {xs[0]:.6g}（只用第一條）")
        return
    app.status("目前的功能沒有切線或位置參數可以貼", "warn")


class SlopeDialog:
    """斜率清單：每條斜線的 m（斜率）、t（截距）、兩端點和註解；可以存 CSV、複製。"""

    def __init__(self, app):
        self.app = app
        old = getattr(app, "_slope_dlg", None)
        try:
            if old is not None and old.win.winfo_exists():
                old.refresh()
                old.win.lift()
                return
        except tk.TclError:
            pass
        app._slope_dlg = self
        self.win = win = tk.Toplevel(app.root)
        win.title("📐 斜率清單（Ctrl + 拖曳在色圖上畫斜線）")
        win.configure(bg=T.CARD)
        win.transient(app.root)
        win.protocol("WM_DELETE_WINDOW", self.close)
        pad = T.px(10)
        tk.Label(win, text="在色圖上 Ctrl + 拖曳畫一條線 → 量斜率 y = m·x + t（右邊同時畫沿線的值）。"
                           "在斜線上按右鍵刪除；點兩下「註解」那格可以寫說明。",
                 bg=T.CARD, fg=T.MUTED, font=T.font(9), justify="left", wraplength=T.px(560)).pack(anchor="w", padx=pad,
                                                                                           pady=(pad, 4))
        cols = ("k", "m", "t", "p0", "p1", "note")
        heads = ("#", "斜率 m", "截距 t", "起點", "終點", "註解")
        self.tree = ttk.Treeview(win, columns=cols, show="headings", height=8)
        for c, h, w in zip(cols, heads, (30, 120, 110, 120, 120, 180)):
            self.tree.heading(c, text=h)
            self.tree.column(c, width=T.px(w), anchor="w" if c == "note" else "e")
        self.tree.pack(fill="both", expand=True, padx=pad)
        self.tree.bind("<Double-1>", self._edit_note)
        bar = tk.Frame(win, bg=T.CARD)
        bar.pack(fill="x", padx=pad, pady=pad)
        for text, cmd in (("刪除選取的", self._delete), ("⧉ 複製表格", self._copy), ("💾 存成 CSV…", self._save)):
            ttk.Button(bar, text=text, style="Small.TButton", command=cmd).pack(side="left", padx=(0, 4))
        ttk.Button(bar, text="關閉", style="Small.TButton", command=self.close).pack(side="right")
        self.refresh()

    def _slopes(self):
        oc = _oc(self.app)
        return oc.get_slopes() if oc is not None and hasattr(oc, "get_slopes") else []

    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        for k, sl in enumerate(self._slopes()):
            self.tree.insert("", "end", iid=str(k), values=(
                k + 1, f"{sl['m']:.5g} {sl.get('unit', '')}", f"{sl['t']:.5g}", f"({sl['x0']:.4g}, {sl['y0']:.4g})",
                f"({sl['x1']:.4g}, {sl['y1']:.4g})", sl.get("note", "")))

    def _edit_note(self, e):
        row = self.tree.identify_row(e.y)
        if not row:
            return
        k = int(row)
        sl = self._slopes()[k]
        note = simpledialog.askstring("註解", f"斜線 #{k + 1}（m = {sl['m']:.4g}）的註解：", parent=self.win,
                                      initialvalue=sl.get("note", ""))
        if note is not None:
            _oc(self.app).set_slope_note(k, note)
            self.refresh()

    def _delete(self):
        oc = _oc(self.app)
        for row in sorted((int(r) for r in self.tree.selection()), reverse=True):
            oc.remove_slope(row)
        self.app._relayout_next()
        self.app.canvas.draw_idle()
        self.refresh()

    def _rows(self):
        out = [["#", "m", "unit", "t", "x0", "y0", "x1", "y1", "note"]]
        for k, sl in enumerate(self._slopes()):
            out.append([k + 1, sl["m"], sl.get("unit", ""), sl["t"], sl["x0"], sl["y0"], sl["x1"], sl["y1"],
                        sl.get("note", "")])
        return out

    def _copy(self):
        text = "\n".join("\t".join(str(v) for v in r) for r in self._rows())
        self.app.root.clipboard_clear()
        self.app.root.clipboard_append(text)
        self.app.status("已複製斜率表（可以直接貼到 Excel）", "ok")

    def _save(self):
        path = filedialog.asksaveasfilename(parent=self.win, defaultextension=".csv", initialfile="斜率清單.csv",
                                            filetypes=[("CSV", "*.csv")])
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            csv.writer(f).writerows(self._rows())
        self.app.status(f"已存：{path}", "ok")

    def close(self):
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        self.app._slope_dlg = None
