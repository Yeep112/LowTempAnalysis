"""「掃場 2D 的 notebook…」小視窗（v2.225.0）：填溫度、接點、電流、磁場 → 存成一格的 .ipynb，或複製那一格（measure/scan2d_nb）。

選著一筆磁場的 2D 就照它先填好（換溫度只要改溫度那一格）。這裡不碰儀器、不執行；真的儀器是他在量測電腦的 notebook 跑。
"""
from __future__ import annotations

import os
import tkinter as tk
from tkinter import filedialog, ttk

from ..measure import scan2d_nb as NB
from . import theme as T
from .jde_ui import physics_row
from .widgets import ScrollFrame, Tooltip, fit_scroll_dialog

HOW = ("+I、−I 每個磁場輪流掃，I_c 和上面每一個 peak 附近自動量細；走幾趟自己決定。存好之後：在量測電腦先跑你平常的初始化，"
       "再跑這一格——DO = 0 只檢查、估時間，沒問題再改成 1。")
ROWS = (("T", "溫度 (K)", "現在的溫度，寫進名稱；換溫度只改這個"), ("pins", "接點", "寫進名稱，例如 I+_1, V+_2, V-_3, I-_4"),
        ("top", "電流最大 (μA)", "每一條掃到多少：這個樣品能承受的。先填好的是選的那一筆掃到的最大電流，換樣品要自己改"),
        ("field", "磁場：從、到、一格 (mT)", "例如 -15, 15, 0.25；反過來掃就把前兩個對調"),
        ("called", "notebook 裡的名稱", "電流源、電壓表、磁場在你初始化之後的變數名稱，用逗號分開"),
        ("note", "要多寫的", "例如 TG_-20V；空白 = 不寫"))


def start(app):
    """照選的那一筆磁場 2D 先填（沒有選、不是磁場的 2D → 空白）→ dict。"""
    got = {"T": "", "pins": "", "top": "", "field": "-15, 15, 0.25", "called": NB.USUAL, "note": ""}
    info = next((i for i in app._selected_infos() if i.is_2d and i.field_axis), None) if app.db is not None else None
    if info is None:
        return got
    got.update(T=f"{info.T_K:g}" if info.T_K else "", pins=str(info.contacts or ""))
    for name, r in (info.ranges or {}).items():
        lo, hi = float(r[0]), float(r[1])
        if name == info.field_axis and hi > lo:
            got["field"] = f"{1e3 * lo:.4g}, {1e3 * hi:.4g}, 0.25"
        elif "current" in name.lower():
            got["top"] = f"{1e6 * max(abs(lo), abs(hi)):.4g}"
    return got


def read(got):
    """欄位的字 → NB.cell 的參數；填錯 → ValueError（說哪一格）。"""
    from ..core.numparse import parse
    field = [x.strip() for x in str(got["field"]).replace("，", ",").split(",") if x.strip()]
    if len(field) != 3:
        raise ValueError("磁場要三個數字，用逗號分開：從、到、一格")
    top = str(got["top"]).strip()
    return dict(contacts=got["pins"].strip(), T=parse(got["T"], "溫度") if got["T"].strip() else None, top=1e-6 * parse(top, "電流最大") if top else None,
                field=[parse(x, "磁場") for x in field], called=got["called"], note=got["note"].strip())


def open_window(app):
    """→ 視窗（自我測試用：.lta_vars、.lta_make）。"""
    win = tk.Toplevel(app.root)
    win.title("掃場 2D 的 notebook")
    win.configure(bg=T.CARD)
    win.transient(app.root)
    pad = T.px(14)
    bar = tk.Frame(win, bg=T.CARD)
    bar.pack(side="bottom", fill="x", padx=pad, pady=(T.px(6), pad))
    sf = ScrollFrame(win, bg=T.CARD)
    sf.pack(fill="both", expand=True)
    body = sf.body
    tk.Label(body, text=HOW, bg=T.CARD, fg=T.NOTE, font=T.font(9), justify="left", anchor="w", wraplength=T.px(520)).pack(fill="x", padx=pad, pady=(pad, T.px(6)))
    win.lta_physics = physics_row(body, ("掃場 2D 的 notebook",), pad)
    grid = tk.Frame(body, bg=T.CARD)
    grid.pack(fill="x", padx=pad)
    grid.columnconfigure(1, weight=1)
    first, win.lta_vars = start(app), {}
    for k, (key, label, tip) in enumerate(ROWS):
        tk.Label(grid, text=label, bg=T.CARD, fg=T.TEXT, font=T.font(9)).grid(row=k, column=0, sticky="w", padx=(0, T.px(10)), pady=T.px(3))
        v = win.lta_vars[key] = tk.StringVar(win, value=first[key])
        e = ttk.Entry(grid, textvariable=v, width=42)
        e.grid(row=k, column=1, sticky="ew", pady=T.px(3))
        Tooltip(e, tip)
        v.trace_add("write", lambda *_a: look())
    said = tk.Label(body, bg=T.CARD, fg=T.NOTE, font=T.font(9), justify="left", anchor="w", wraplength=T.px(520))
    said.pack(fill="x", padx=pad, pady=(T.px(8), T.px(4)))

    def look():
        """填的對不對、大約多久、還缺什麼 → NB 的參數；填錯 → None。"""
        try:
            kw = read({k: v.get() for k, v in win.lta_vars.items()})
            NB.settings(**kw)
        except ValueError as e:
            said.configure(text=f"✗ {e}", fg=T.TEXT)
            return None
        h = NB.hours(kw["field"])
        miss = [t for t, x in (("溫度", kw["T"]), ("電流最大", kw["top"])) if not x]
        said.configure(fg=T.NOTE, text=f"一趟大約 {h:.1f} 小時，走 2～5 趟（一點以 0.3 秒估；notebook 會先量你的儀器多快再寫一次）"
                       + (f"\n還沒填：{'、'.join(miss)}。可以先存，跑之前在 notebook 最上面填，沒填不會動儀器" if miss else ""))
        return kw

    def copy():
        kw = look()
        if kw is not None:
            app.copy_text(NB.cell(**kw), f"掃場 2D 的那一格（{NB.version()}）：貼到 notebook 的一格裡，先跑初始化再跑它")
        return kw is not None

    def save(path=None):
        kw = look()
        if kw is None:
            return None
        path = path or filedialog.asksaveasfilename(parent=win, title="掃場 2D 的 notebook 存在哪", defaultextension=".ipynb", filetypes=[("Jupyter notebook", "*.ipynb")],
                                                    initialfile=f"掃場2D_{NB.version()}.ipynb")
        if not path:
            return None
        try:
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(NB.build(**kw))
        except OSError as e:
            said.configure(text=f"✗ 存不了：{e}", fg=T.TEXT)
            return None
        said.configure(text=f"✓ 存好了：{os.path.basename(path)}（{NB.version()}）。先跑初始化，DO = 0 檢查，再改成 1", fg=T.TEXT)
        return path
    win.lta_make, win.lta_copy, win.lta_said = save, copy, said
    ttk.Button(bar, style="Ghost.TButton", text="關閉", command=win.destroy).pack(side="right")
    b = ttk.Button(bar, style="Accent.TButton", text="存成 notebook…", command=save)
    b.pack(side="right", padx=(0, T.px(8)))
    Tooltip(b, "存一份 .ipynb，裡面只有一格，不用別的檔案；換樣品、換溫度改最上面那幾行")
    b2 = ttk.Button(bar, style="Ghost.TButton", text="複製這一格", command=copy)
    b2.pack(side="right", padx=(0, T.px(8)))
    Tooltip(b2, "整格複製，貼到你現在的 notebook")
    win.bind("<Escape>", lambda e: win.destroy())
    look()

    def place(w, h):
        return app.root.winfo_rootx() + (app.root.winfo_width() - w) // 2, app.root.winfo_rooty() + (app.root.winfo_height() - h) // 3
    fit_scroll_dialog(win, sf, bottom=bar, place=place)
    return win
