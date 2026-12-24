"""💬 白話列（v2.137.0）：圖的標題下面一行，不用符號說這張圖在看什麼；點一下打開小視窗：圖上怎麼看、結果卡的符號是什麼意思。

簡單模式預設開、完整模式預設關（「畫面 ▾」或「? 說明」可以開關，會記住）。內容在 lta/plain.py，不連網。
另外是「還沒開資料」時蓋在中間欄的說明（cover）：以前第一次打開就看到一整排不能用的參數。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from . import theme as T
from .widgets import Tooltip, one_line, Pill, round_box
from ..core.quiet import swallowed as _swallowed


def is_on(app):
    v = (getattr(app, "gui_settings", None) or {}).get("plain_on")
    return app.ui_simple() if v is None else bool(v)


def toggle(app, on=None):
    from . import style as ST
    on = (not is_on(app)) if on is None else bool(on)
    app.gui_settings["plain_on"] = on
    ST.save_settings(app.gui_settings)
    if on and getattr(app, "_work_open", None):              # 「處理」「輸出」佔著同一個位置：先收起來，不然打開了看不到
        from . import workbar
        app._work_open.clear()
        workbar.show(app)
    app._relayout_head()
    if not on:
        close(app)
    app.status("白話說明：圖的標題下面那一行，點它看更多" if on else "白話說明收起來了（「畫面 ▾」可以再打開）", "info")
    return on


def _name(app):
    a = app.current.get(app.category)
    return a.name if a is not None else ""


def build(app, parent):
    """建立那一行（先不放；_relayout_head 決定要不要顯示）。"""
    bar = tk.Frame(parent, bg=T.SUBTLE, cursor="hand2", padx=T.px(8), pady=T.px(3))
    more = tk.Label(bar, text="看懂這張圖 ▾", bg=T.SUBTLE, font=T.font(9, "bold"), cursor="hand2")
    more.pack(side="right", padx=(T.px(8), 0))
    lab = tk.Label(bar, text="", bg=T.SUBTLE, fg=T.TEXT, font=T.font(10), anchor="w", width=1, cursor="hand2")
    lab.pack(side="left", fill="x", expand=True)
    for w in (bar, more, lab):                               # 整列都可以點，再點一次收起
        w.bind("<Button-1>", lambda e: show(app))
    Tooltip(lab, lambda: getattr(app, "_plain_text", ""))
    app._plain_bar, app._plain_lab, app._plain_more = bar, lab, more
    app._plain_win = None
    return bar


def refresh(app):
    """換了功能 / 畫好了：更新那一行的字。回傳要不要顯示（關著、還沒有圖、外掛沒有寫 → 不顯示）。"""
    from .. import plain as P
    f = P.feature(_name(app))
    if not f or not is_on(app) or app.db is None or getattr(app, "_open_card", None) is not None:
        return False
    app._plain_text = f[0]
    acc = T.ACCENTS[app.category]
    for w in (app._plain_bar, app._plain_lab, app._plain_more):
        w.configure(bg=acc["soft"])
    round_box(app._plain_bar)
    app._plain_more.configure(fg=acc["text"])
    one_line(app._plain_lab, f[0])
    if app._plain_win is not None:
        _fill(app)
    return True


def close(app):
    win, app._plain_win = getattr(app, "_plain_win", None), None
    if win is not None:
        try:
            win.destroy()
        except tk.TclError:
            _swallowed()
    try:
        app._plain_more.configure(text="看懂這張圖 ▾")
    except (tk.TclError, AttributeError):
        _swallowed()


def _fill(app):
    from .. import plain as P
    win = app._plain_win
    f = P.feature(_name(app))
    try:
        for w in win.winfo_children():
            w.destroy()
    except tk.TclError:
        app._plain_win = None
        return
    if not f:
        close(app)
        return
    acc = T.ACCENTS[app.category]
    box = tk.Frame(win, bg=T.CARD, padx=T.px(16), pady=T.px(12), highlightthickness=1, highlightbackground=acc["main"])
    box.pack(fill="both", expand=True)
    wrap = T.px(560)

    def lab(text, size=10, bold=False, fg=None, pady=0):
        w = tk.Label(box, text=text, bg=T.CARD, fg=fg or T.TEXT, font=T.font(size, "bold") if bold else T.font(size),
                     anchor="w", justify="left", wraplength=wrap)
        w.pack(anchor="w", fill="x", pady=pady)
        return w
    lab(f[0], 12, True)
    lab("圖上怎麼看", 9, True, acc["text"], (T.px(10), T.px(2)))
    for t in f[1]:
        lab("•  " + t, pady=(T.px(1), 0))
    terms = P.terms(getattr(app.result, "cards", None) if app.result is not None else None)
    if terms:
        lab("這次量到的數字", 9, True, acc["text"], (T.px(10), T.px(2)))
        for name, val, why in terms[:6]:
            row = tk.Frame(box, bg=T.CARD)
            row.pack(fill="x", pady=(T.px(2), 0))
            Pill(row, radius=6, text=f"{name}  {val}", bg=acc["soft"], fg=acc["text"], font=T.font(10, "bold"), padx=T.px(6), pady=T.px(1)).pack(anchor="w")
            tk.Label(row, text=why, bg=T.CARD, fg=T.MUTED, font=T.font(9), anchor="w", justify="left", wraplength=wrap).pack(anchor="w", padx=(T.px(6), 0))
    bar = tk.Frame(box, bg=T.CARD)
    bar.pack(fill="x", pady=(T.px(12), 0))
    ttk.Button(bar, text="知道了", style="Accent.TButton", command=lambda: close(app)).pack(side="right")
    ttk.Button(bar, text="以後不用顯示", style="Small.TButton", command=lambda: toggle(app, False)).pack(side="left")


def show(app):
    """打開 / 收起「看懂這張圖」（放在那一行的正下方；不擋住操作，Esc 或再點一次收起）。"""
    if getattr(app, "_plain_win", None) is not None:
        close(app)
        return None
    from .. import plain as P
    if P.feature(_name(app)) is None:
        app.status("這個功能還沒有白話說明", "info")
        return None
    win = tk.Toplevel(app.root)
    win.withdraw()
    win.title("看懂這張圖")
    win.configure(bg=T.CARD)
    try:
        win.transient(app.root)
        win.resizable(False, False)
    except tk.TclError:
        _swallowed()
    app._plain_win = win
    win.protocol("WM_DELETE_WINDOW", lambda: close(app))
    win.bind("<Escape>", lambda e: close(app))
    _fill(app)
    try:
        app._plain_more.configure(text="收起 ▴")
        ref = app._plain_bar if app._plain_bar.winfo_ismapped() else app.plot_title
        win.update_idletasks()
        x = min(ref.winfo_rootx(), app.root.winfo_screenwidth() - win.winfo_reqwidth() - T.px(20))
        y = min(ref.winfo_rooty() + ref.winfo_height() + T.px(4), app.root.winfo_screenheight() - win.winfo_reqheight() - T.px(60))
        win.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        win.deiconify()
        win.focus_set()
    except (tk.TclError, TypeError):
        _swallowed()
    return win


# ---------------------------------------------------------------- 還沒開資料：中間欄先蓋起來
def cover(app, on):
    """還沒開資料庫時，中間欄（資料清單、參數）蓋上一張說明：開了資料這裡會有什麼。開了就拿掉。"""
    old = getattr(app, "_mid_cover", None)
    if not on:
        if old is not None:
            app._mid_cover = None
            try:
                old.destroy()
            except tk.TclError:
                _swallowed()
        return None
    if old is not None:
        return old
    acc = T.ACCENTS["1D"]
    fr = tk.Frame(app._mid_paned.master, bg=T.CARD)
    fr.place(x=0, y=0, relwidth=1, relheight=1)
    fr.lift()
    app._mid_cover = fr
    box = tk.Frame(fr, bg=T.CARD, padx=T.px(20))
    box.place(relx=0.5, rely=0.45, anchor="center", relwidth=1)
    for k, (n, title, text) in enumerate((("1", "開一個檔案", "右邊按「開啟資料庫」，或點一張範例圖"),
                                          ("2", "在這裡挑一筆", "每次量測一列：幾度、磁場多大、什麼時候量的"),
                                          ("3", "圖馬上出來", "下面可以調整，右邊存圖；看不懂就按「看懂這張圖」"))):
        row = tk.Frame(box, bg=T.CARD)
        row.pack(fill="x", pady=T.px(9))
        Pill(row, text=n, bg=acc["soft"], fg=acc["text"], font=T.num(16, "bold"), padx=T.px(15), pady=T.px(8), radius=10).pack(side="left", anchor="n")
        col = tk.Frame(row, bg=T.CARD)
        col.pack(side="left", fill="x", expand=True, padx=(T.px(12), 0))
        tk.Label(col, text=title, bg=T.CARD, fg=T.TEXT, font=T.font(12, "bold"), anchor="w").pack(fill="x")
        lab = tk.Label(col, text=text, bg=T.CARD, fg=T.MUTED, font=T.font(9), anchor="w", justify="left", wraplength=T.px(300))
        lab.pack(fill="x")
    return fr
