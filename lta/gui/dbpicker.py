"""開啟舊檔（v2.135.0，使用者 2026-12-24「整合成一個開啟舊檔的功能」；前身是 v2.85.0 可以搜尋的資料庫選單）。

上面的「▤ 開啟舊檔」按鈕（Ctrl+O）和「資料庫」那一格都開這個視窗。一張清單分三段：
- 最近開過：最多 10 個，寫什麼時候開的、在電腦的哪個資料夾；檔案搬走了也列出來（灰字「找不到」），查得到以前在哪裡
- ⭐ 常用
- 資料夾裡的其他資料庫（設定的資料夾掃到的），新的在前
打字篩選（名稱、位置，空白分開 = 都要有）；↑↓ 選、Enter 或點兩下打開、Esc 關；點 ☆ 加 / 取消常用；右鍵打開資料夾、複製位置。"""
from __future__ import annotations
from ..core.quiet import swallowed as _swallowed

import os
import time

import tkinter as tk
from tkinter import ttk

from . import theme as T
from .widgets import Tooltip, one_line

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


RECENT, FAV, OTHER = "recent", "fav", "other"
HEADS = {RECENT: "最近開過", FAV: "⭐ 常用", OTHER: "其他資料庫"}
MODES = [("db", "資料庫"), ("nb", "量過的 notebook")]


def nb_entries(app, text=""):
    """量過的 notebook：欄位和 entries 一樣；時間 = 最後修改（上次量測）。"""
    words = [w for w in str(text or "").lower().split() if w]
    return [(os.path.basename(p), p, t or 0.0, False, RECENT, ok) for p, ok, t in app.recent_nbs()
            if not words or all(w in p.lower() for w in words)]


def _when(t):
    """「今天 09:30」「昨天 21:05」「12-20 14:00」「2025-11-03」。"""
    if not t:
        return ""
    a, now = time.localtime(t), time.localtime()
    hm = time.strftime("%H:%M", a)
    if a[:3] == now[:3]:
        return "今天 " + hm
    if a[:3] == time.localtime(time.time() - 86400)[:3]:
        return "昨天 " + hm
    return time.strftime("%m-%d ", a) + hm if a[0] == now[0] else time.strftime("%Y-%m-%d", a)


def _mtime(p):
    try:
        return os.path.getmtime(p)
    except OSError:
        return 0.0


def entries(app, text=""):
    """[(標籤, 路徑, 時間, 常用, 哪一段, 檔案還在)]：最近開過（時間 = 上次打開）→ ⭐ 常用 → 其他（時間 = 最後修改，新的在前）。
    同一個檔只出現一次；text 篩選名稱和完整位置。"""
    fv = favs(app)
    words = [w for w in str(text or "").lower().split() if w]
    names = {p: lab for lab, p in (getattr(app, "_db_paths", None) or {}).items()}
    out, seen = [], set()

    def add(p, t, kind, ok=True):
        key = os.path.normcase(os.path.normpath(p))
        if key in seen:
            return
        seen.add(key)
        lab = names.get(p) or os.path.basename(p)
        if words and not all(w in (lab + " " + p).lower() for w in words):
            return
        out.append((lab, p, t or 0.0, p in fv, kind, ok))
    for p, ok, t in app.recent_info():
        add(p, t, RECENT, ok)
    for p in fv:
        add(p, _mtime(p), FAV, os.path.isfile(p))
    for p in sorted(names, key=lambda q: -_mtime(q)):
        add(p, _mtime(p), OTHER)
    return out


class DbPicker:
    def __init__(self, app, anchor=None, mode="db"):
        self.app, self.mode = app, "nb" if mode == "nb" else "db"
        win = self.win = tk.Toplevel(app.root)
        win.title("開啟舊檔")
        win.configure(bg=T.CARD, highlightthickness=1, highlightbackground=T.BORDER)
        try:
            win.transient(app.root)
            r = app.root
            w, h = min(T.px(860), r.winfo_width() - T.px(40)), min(T.px(540), r.winfo_height() - T.px(80))
            x = r.winfo_rootx() + max((r.winfo_width() - w) // 2, 0)
            win.geometry(f"{w}x{h}+{x}+{r.winfo_rooty() + T.px(60)}")
            win.minsize(T.px(480), T.px(260))
        except tk.TclError:
            pass
        pad = T.px(10)
        tabs = tk.Frame(win, bg=T.CARD)                     # 兩頁：資料庫、量過的 notebook（填滿 = 現在這一頁）
        tabs.pack(fill="x", padx=pad, pady=(pad, 0))
        self.tab_btns = {}
        for key, text in MODES:
            tb = tk.Label(tabs, text=text, font=T.font(10, "bold"), cursor="hand2", padx=T.px(14), pady=T.px(4))
            tb.pack(side="left", padx=(0, T.px(6)))
            tb.bind("<Button-1>", lambda e, k=key: self.set_mode(k))
            self.tab_btns[key] = tb
        Tooltip(self.tab_btns["nb"], "量測用的 notebook：打開資料庫時，會記住放在同一個資料夾的量測 notebook（最多 10 個）；只記位置，不改、不執行")
        top = tk.Frame(win, bg=T.CARD)
        top.pack(fill="x", padx=pad, pady=(T.px(8), T.px(6)))
        tk.Label(top, text="⌕", bg=T.CARD, fg=T.MUTED, font=T.font(10)).pack(side="left")
        self.q = tk.StringVar()
        self.entry = ttk.Entry(top, textvariable=self.q)
        self.entry.pack(side="left", fill="x", expand=True, padx=(4, 0))
        Tooltip(self.entry, "打名稱或資料夾的幾個字（空白分開 = 都要有）；↑↓ 選、Enter 開、Esc 關")
        b = ttk.Button(top, text="📂 選別的檔案…", style="Small.TButton", command=self._browse)
        b.pack(side="left", padx=(8, 0))
        Tooltip(b, "不在清單上的 .db（別的資料夾、隨身碟）；開過一次之後就會出現在「最近開過」")
        # 下面：選到的那個完整的位置、按鈕（先 pack，視窗小的時候清單讓位，按鈕不會被切掉）
        bot = tk.Frame(win, bg=T.CARD)
        bot.pack(side="bottom", fill="x", padx=pad, pady=(T.px(6), pad))
        self.open_btn = ttk.Button(bot, text="打開", style="Accent.TButton", command=self.open_sel)
        self.open_btn.pack(side="right")
        self.dir_btn = ttk.Button(bot, text="打開所在的資料夾", style="Small.TButton", command=self._open_dir)
        self.dir_btn.pack(side="right", padx=(0, T.px(8)))
        Tooltip(self.dir_btn, "在檔案總管打開這個檔案所在的資料夾")
        self.data_btn = ttk.Button(bot, text="看它量的資料", style="Small.TButton", command=self._open_data)      # notebook 那一頁才有
        Tooltip(self.data_btn, "打開這個 notebook 量的資料庫（資料夾裡最新的 .db）")
        self.path_lab = tk.Label(bot, text="", bg=T.CARD, fg=T.MUTED, font=T.font(9), anchor="w", width=1)
        self.path_lab.pack(side="left", fill="x", expand=True, padx=(0, T.px(8)))
        one_line(self.path_lab)
        body = tk.Frame(win, bg=T.CARD)
        body.pack(fill="both", expand=True, padx=pad)
        self.tree = ttk.Treeview(body, columns=("fav", "name", "folder", "t"), show="headings", height=8, selectmode="browse")
        sb = ttk.Scrollbar(body, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        for c, h_, wd, anc in (("fav", "", 34, "center"), ("name", "資料庫", 260, "w"), ("folder", "在電腦的哪裡", 380, "w"),
                               ("t", "上次打開 / 修改", 120, "w")):
            self.tree.heading(c, text=h_)
            self.tree.column(c, width=T.px(wd), anchor=anc, stretch=c in ("name", "folder"))
        sb.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.tag_configure("head", foreground=T.ACCENTS[app.category]["text"], font=T.font(9, "bold"), background=T.SUBTLE)
        self.tree.tag_configure("gone", foreground=T.FAINT)
        self.tree.bind("<Double-1>", self._double)
        self.tree.bind("<Button-1>", self._click, add="+")
        self.tree.bind("<Button-3>", self._menu)
        self.tree.bind("<Return>", lambda e: self.open_sel())
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._show_path())
        for w_ in (self.entry, self.tree, win):
            w_.bind("<Escape>", lambda e: self.close())
        self.entry.bind("<Down>", lambda e: (self._move(1), "break")[1])
        self.entry.bind("<Up>", lambda e: (self._move(-1), "break")[1])
        self.entry.bind("<Return>", lambda e: self.open_sel())
        self.q.trace_add("write", lambda *a: self.fill())
        self.items = []
        self.set_mode(self.mode)
        try:
            self.entry.focus_set()
        except tk.TclError:
            pass

    def set_mode(self, mode):
        self.mode = mode
        a = T.ACCENTS[self.app.category]
        for k, b in self.tab_btns.items():
            b.configure(bg=a["main"] if k == mode else T.SUBTLE, fg=a.get("on", "white") if k == mode else T.MUTED)
        nb = mode == "nb"
        self.tree.heading("name", text="notebook" if nb else "資料庫")
        self.tree.heading("t", text="上次量測" if nb else "上次打開 / 修改")
        self.open_btn.configure(text="打開 notebook" if nb else "打開")
        self.data_btn.pack_forget()
        if nb:
            self.data_btn.pack(side="right", padx=(0, T.px(8)), after=self.open_btn)
        self.fill()

    def fill(self):
        self.tree.delete(*self.tree.get_children())
        nb = self.mode == "nb"
        self.items = nb_entries(self.app, self.q.get()) if nb else entries(self.app, self.q.get())
        cur = getattr(getattr(self.app, "db", None), "path", None)
        kind = None
        for k, (lab, p, t, fav, kd, ok) in enumerate(self.items):
            if kd != kind:                                 # 每一段上面一列標題（選不到）
                kind = kd
                n = sum(e[4] == kd for e in self.items)
                self.tree.insert("", "end", iid=f"h_{kd}", values=("", f"{'最近量過' if nb else HEADS[kd]}（{n}）", "", ""), tags=("head",))
            self.tree.insert("", "end", iid=str(k), tags=() if ok else ("gone",),
                             values=("" if nb else "★" if fav else "☆", ("▶ " if p == cur else "") + lab, os.path.dirname(p), _when(t) if ok else "找不到檔案"))
        first = next((k for k, e in enumerate(self.items) if e[5] and e[1] != cur), 0 if self.items else None)      # 現在開著的不用再開：先選下一個
        if not self.items:                                 # 空的：說一聲，不要只留一片白
            tip = ("找不到符合的" if self.q.get().strip() else "還沒有：打開資料庫時會自動記住同一個資料夾的量測 notebook，或按右上角「選別的檔案…」" if nb
                   else "還沒有開過資料庫：按右上角「選別的檔案…」")
            self.tree.insert("", "end", iid="h_empty", values=("", tip, "", ""), tags=("gone",))
        if first is not None:
            self.tree.selection_set(str(first))
            self.tree.see(str(first))
        if self.tree.get_children():
            self.tree.yview_moveto(0)
        self._show_path()

    def _show_path(self):
        e = self.selected()
        one_line(self.path_lab, "" if e is None else (e[1] if e[5] else f"找不到（搬走、改名，或硬碟沒接上）：{e[1]}"))
        for b, on in ((self.open_btn, bool(e and e[5])), (self.data_btn, bool(e and e[5])), (self.dir_btn, bool(e and os.path.isdir(os.path.dirname(e[1]))))):
            try:
                b.state(["!disabled"] if on else ["disabled"])
            except tk.TclError:
                _swallowed()

    def _move(self, d):
        s = self.tree.selection()
        n = len(self.items)
        if not n:
            return
        k = (int(s[0]) + d) % n if s and s[0].isdigit() else 0
        self.tree.selection_set(str(k))
        self.tree.see(str(k))

    def _click(self, e):
        row = self.tree.identify_row(e.y)
        if row.startswith("h_"):
            return "break"
        if self.tree.identify_column(e.x) == "#1" and row and self.mode == "db":
            self.toggle(int(row))
            return "break"
        return None

    def _double(self, e):
        return self.open_sel() if self.tree.identify_row(e.y).isdigit() else None

    def _menu(self, e):
        row = self.tree.identify_row(e.y)
        if row.isdigit():
            self.tree.selection_set(row)
            menu = self.app.nb_menu if self.mode == "nb" else self.app.recent_menu
            menu(self.items[int(row)][1], e.x_root, e.y_root, after=self.fill, opened=self.close)
        return "break"

    def toggle(self, k):
        lab, p = self.items[k][:2]
        on = toggle_fav(self.app, p)
        self.app.status(("⭐ 加到常用：" if on else "已從常用拿掉：") + lab, "ok")
        self.fill()
        return on

    def selected(self):
        s = self.tree.selection()
        return self.items[int(s[0])] if s and s[0].isdigit() and int(s[0]) < len(self.items) else None

    def open_sel(self):
        e = self.selected()
        if not e:
            return "break"
        if not os.path.isfile(e[1]):
            self.fill()
            return "break"
        self.close()
        if self.mode == "nb":
            self.app.open_notebook(e[1])
            return "break"
        if e[0] in (getattr(self.app, "_db_paths", None) or {}):
            self.app.db_var.set(e[0])
        self.app.open_db(e[1])
        return "break"

    def _open_dir(self):
        e = self.selected()
        if e:
            self.app.open_folder(os.path.dirname(e[1]))

    def _open_data(self):
        e = self.selected()
        if e:
            self.close()
            self.app.open_nb_data(e[1])

    def _browse(self):
        if self.mode == "nb":
            from tkinter import filedialog
            p = filedialog.askopenfilename(parent=self.win, title="選量測 notebook", filetypes=[("Jupyter notebook", "*.ipynb"), ("all", "*.*")])
            if p:
                self.app.remember_nbs([os.path.normpath(p)])
                self.fill()
            return
        self.close()
        self.app._browse_db()

    def close(self):
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        return "break"


def open_picker(app, anchor=None, mode="db"):
    old = getattr(app, "_db_picker", None)
    try:
        if old is not None and old.win.winfo_exists():
            old.close()
    except tk.TclError:
        pass
    app._db_picker = DbPicker(app, anchor, mode)
    return app._db_picker
