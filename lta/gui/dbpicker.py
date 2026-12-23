"""可以搜尋的資料庫選單（v2.85.0，第二份清單「可搜尋資料庫選單」）。

點上方的「資料庫」下拉選單：彈出一個小視窗，打字篩選（名稱、資料夾，空白分開 = 都要有），⭐ 常用的排最上面，
其他照最後修改時間；↑↓ 選、Enter 開、Esc 關；點 ☆ 那一欄加 / 取消常用。資料庫很多（幾百個）也找得到。"""
from __future__ import annotations
from ..core.quiet import swallowed as _swallowed

import os
import time

import tkinter as tk
from tkinter import ttk

from . import theme as T
from .widgets import Tooltip

MAX_FAVS = 30


def favs(app):
    return [p for p in (app.gui_settings.get("db_favs") or []) if isinstance(p, str)]


def toggle_fav(app, path, on=None):
    f = favs(app)
    has = path in f
    on = (not has) if on is None else bool(on)
    f = [p for p in f if p != path]
    if on:
        f.insert(0, path)
    app.gui_settings["db_favs"] = f[:MAX_FAVS]
    try:
        app._save_gui()
    except Exception:
        _swallowed()
    return on


def entries(app, text=""):
    """[(標籤, 路徑, 修改時間, 常用)]：⭐ 常用的在前，其他新的在前；text 篩選名稱和資料夾。"""
    fv = favs(app)
    words = [w for w in str(text or "").lower().split() if w]
    out = []
    for lab, p in (getattr(app, "_db_paths", None) or {}).items():
        hay = (lab + " " + os.path.dirname(p)).lower()
        if words and not all(w in hay for w in words):
            continue
        try:
            mt = os.path.getmtime(p)
        except OSError:
            mt = 0.0
        out.append((lab, p, mt, p in fv))
    out.sort(key=lambda e: (not e[3], fv.index(e[1]) if e[3] else 0, -e[2]))
    return out


class DbPicker:
    def __init__(self, app, anchor=None):
        self.app = app
        anchor = anchor or app.db_combo
        win = self.win = tk.Toplevel(app.root)
        win.title("選資料庫")
        win.configure(bg=T.CARD, highlightthickness=1, highlightbackground=T.BORDER)
        try:
            win.transient(app.root)
            x, y = anchor.winfo_rootx(), anchor.winfo_rooty() + anchor.winfo_height()
            w = max(int(anchor.winfo_width()), T.px(560))
            win.geometry(f"{w}x{T.px(360)}+{x}+{y}")
        except tk.TclError:
            pass
        top = tk.Frame(win, bg=T.CARD)
        top.pack(fill="x", padx=T.px(8), pady=(T.px(8), T.px(4)))
        tk.Label(top, text="⌕", bg=T.CARD, fg=T.MUTED, font=T.font(10)).pack(side="left")
        self.q = tk.StringVar()
        self.entry = ttk.Entry(top, textvariable=self.q)
        self.entry.pack(side="left", fill="x", expand=True, padx=(4, 0))
        Tooltip(self.entry, "打名稱或資料夾的幾個字（空白分開 = 都要有）；↑↓ 選、Enter 開、Esc 關")
        b = ttk.Button(top, text="📂 其他檔案…", style="Small.TButton", command=self._browse)
        b.pack(side="left", padx=(6, 0))
        Tooltip(b, "不在清單上的 .db（別的資料夾、隨身碟）")
        self.tree = ttk.Treeview(win, columns=("fav", "name", "folder", "t"), show="headings", height=10,
                                 selectmode="browse")
        for c, h, wd, anc in (("fav", "", 30, "center"), ("name", "資料庫", 260, "w"), ("folder", "資料夾", 160, "w"),
                              ("t", "最後修改", 110, "w")):
            self.tree.heading(c, text=h)
            self.tree.column(c, width=T.px(wd), anchor=anc, stretch=c in ("name", "folder"))
        self.tree.pack(fill="both", expand=True, padx=T.px(8), pady=(0, T.px(8)))
        self.tree.bind("<Double-1>", lambda e: self.open_sel())
        self.tree.bind("<Button-1>", self._click, add="+")
        self.tree.bind("<Return>", lambda e: self.open_sel())
        for w in (self.entry, self.tree, win):
            w.bind("<Escape>", lambda e: self.close())
        self.entry.bind("<Down>", lambda e: (self._move(1), "break")[1])
        self.entry.bind("<Up>", lambda e: (self._move(-1), "break")[1])
        self.entry.bind("<Return>", lambda e: self.open_sel())
        self.q.trace_add("write", lambda *a: self.fill())
        self.fill()
        try:
            self.entry.focus_set()
        except tk.TclError:
            pass

    def fill(self):
        self.tree.delete(*self.tree.get_children())
        self.items = entries(self.app, self.q.get())
        cur = getattr(getattr(self.app, "db", None), "path", None)
        for k, (lab, p, mt, fav) in enumerate(self.items):
            t = time.strftime("%Y-%m-%d %H:%M", time.localtime(mt)) if mt else ""
            self.tree.insert("", "end", iid=str(k), values=("★" if fav else "☆", ("▶ " if p == cur else "") + lab,
                                                            os.path.basename(os.path.dirname(p)), t))
        if self.items:
            self.tree.selection_set("0")
            self.tree.see("0")

    def _move(self, d):
        s = self.tree.selection()
        n = len(self.items)
        if not n:
            return
        k = (int(s[0]) + d) % n if s else 0
        self.tree.selection_set(str(k))
        self.tree.see(str(k))

    def _click(self, e):
        if self.tree.identify_column(e.x) != "#1":
            return None
        row = self.tree.identify_row(e.y)
        if row:
            self.toggle(int(row))
            return "break"
        return None

    def toggle(self, k):
        lab, p, _mt, _fav = self.items[k]
        on = toggle_fav(self.app, p)
        self.app.status(("⭐ 加到常用：" if on else "已從常用拿掉：") + lab, "ok")
        self.fill()
        return on

    def selected(self):
        s = self.tree.selection()
        return self.items[int(s[0])] if s and self.items else None

    def open_sel(self):
        e = self.selected()
        if not e:
            return "break"
        self.close()
        self.app.db_var.set(e[0])
        self.app.open_db(e[1])
        return "break"

    def _browse(self):
        self.close()
        self.app._browse_db()

    def close(self):
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        return "break"


def open_picker(app, anchor=None):
    old = getattr(app, "_db_picker", None)
    try:
        if old is not None and old.win.winfo_exists():
            old.close()
    except tk.TclError:
        pass
    app._db_picker = DbPicker(app, anchor)
    return app._db_picker
