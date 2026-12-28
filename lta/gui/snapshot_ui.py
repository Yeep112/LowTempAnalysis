"""ⓘ 量測時的儀器設定（像 plottr 的 Show Info）：一筆 run 的 snapshot 看成樹狀清單、可以搜尋；選兩筆時比較差在哪。

資料：core/snapshot.py。開啟：run 清單右鍵「ⓘ 量測時的儀器設定…」、每張圖右上角的「ⓘ」、Ctrl+K 搜「儀器設定」。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from . import icons as IC, theme as T
from .widgets import Tooltip
from ..core import snapshot as SNP


class SnapshotWindow:
    """一筆：路徑 / 值；兩筆：路徑 / run A / run B，可以「只看不一樣的」。"""

    def __init__(self, app, run_ids):
        self.app = app
        self.ids = [int(r) for r in list(run_ids)[:2]]
        old = getattr(app, "_snap_win", None)
        try:
            if old is not None and old.win.winfo_exists():
                old.win.destroy()
        except (tk.TclError, AttributeError):
            pass
        app._snap_win = self
        self.rows = {}
        self.snaps = {}
        for r in self.ids:
            try:
                self.snaps[r] = SNP.flatten(SNP.read(app.db, r) or {})
            except Exception as e:                       # 讀不到（檔案被鎖住等）：視窗照開、寫原因
                self.snaps[r] = []
                self.err = str(e)
        self.two = len(self.ids) == 2
        win = self.win = tk.Toplevel(app.root)
        win.title(("比較儀器設定：run " + " ↔ run ".join(map(str, self.ids))) if self.two
                  else f"量測時的儀器設定：run {self.ids[0]}")
        win.configure(bg=T.CARD)
        win.bind("<Escape>", lambda e: win.destroy())
        top = tk.Frame(win, bg=T.CARD, padx=T.px(10), pady=T.px(8))
        top.pack(fill="x")
        what = (f"run {self.ids[0]} 和 run {self.ids[1]} 量測時的儀器設定" if self.two
                else f"run {self.ids[0]} 量測時的儀器設定")
        tk.Label(top, text=what + "（qcodes 存的 snapshot）", bg=T.CARD, fg=T.TEXT, font=T.font(10, "bold"),
                 anchor="w").pack(fill="x")
        bar = tk.Frame(top, bg=T.CARD)
        bar.pack(fill="x", pady=(6, 0))
        IC.lead(tk.Label(bar, bg=T.CARD, fg=T.MUTED), "search", "⌕").pack(side="left")
        self.q = tk.StringVar()
        self.entry = ttk.Entry(bar, textvariable=self.q, width=28)
        self.entry.pack(side="left", padx=(4, 8))
        Tooltip(self.entry, "打儀器或參數的名字、數值（例如 lockin、frequency、Hz）；空白 = 全部")
        self.q.trace_add("write", lambda *a: self.fill())
        self.only = tk.BooleanVar(value=self.two)
        if self.two:
            self.only_cb = ttk.Checkbutton(bar, text="只看不一樣的", variable=self.only, command=self.fill)
            self.only_cb.pack(side="left")
        for txt, cmd, tip in (("⧉ 複製", self.copy, "把目前看到的（搜尋、只看不一樣的之後）複製成文字"),
                              ("全部收起", lambda: self._open_all(False), "每個儀器都收起來，只看儀器名稱"),
                              ("全部展開", lambda: self._open_all(True), "每個儀器都展開，看到全部的參數")):
            b = ttk.Button(bar, text=txt, style="Small.TButton", command=cmd)
            b.pack(side="right", padx=(4, 0))
            Tooltip(b, tip)
        bar2 = tk.Frame(top, bg=T.CARD)
        bar2.pack(fill="x", pady=(6, 0))
        self.fig_btn = ttk.Button(bar2, text="📌 加到圖上", style="Small.TButton", command=self.toggle_fig)
        self.fig_btn.pack(side="left")
        Tooltip(self.fig_btn, "選好的參數（可以按 Ctrl 選好幾個）寫在圖的標題下面一行，例如「frequency = 17.77 Hz、volt = −20 V」；"
                              "已經在圖上的再按一次拿掉。依資料庫記住；點兩下參數也可以")
        self.col_btn = ttk.Button(bar2, text="▦ 當清單的一欄", style="Small.TButton", command=self.toggle_col)
        self.col_btn.pack(side="left", padx=(6, 0))
        Tooltip(self.col_btn, "選好的參數變成 run 清單的一欄：點欄名排序，搜尋框打「名稱=-20..-10」「名稱>5」篩選；"
                              "再按一次拿掉。依資料庫記住")
        body = tk.Frame(win, bg=T.CARD, padx=T.px(10))
        body.pack(fill="both", expand=True)
        cols = ("a", "b") if self.two else ("a",)
        self.tree = ttk.Treeview(body, columns=cols, show="tree headings", height=18)
        self.tree.heading("#0", text="儀器 › 參數")
        self.tree.column("#0", width=T.px(260), stretch=True)
        for c, r in zip(cols, self.ids):
            self.tree.heading(c, text=f"run {r}" if self.two else "值")
            self.tree.column(c, width=T.px(170), stretch=True)
        self.tree.tag_configure("diff", foreground=T.ACCENTS[app.category]["text"], font=T.font(9, "bold"))
        self.tree.tag_configure("onfig", background=T.ACCENTS[app.category]["soft"])
        self.tree.bind("<Double-1>", lambda e: self.toggle_fig())
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._update_btns(), add="+")
        ys = ttk.Scrollbar(body, orient="vertical", command=self.tree.yview)
        xs = ttk.Scrollbar(body, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        self.note = tk.Label(win, text="", bg=T.CARD, fg=T.MUTED, font=T.font(8), anchor="w", justify="left",
                             wraplength=T.px(560), padx=T.px(10), pady=T.px(6))
        self.note.pack(fill="x")
        self.fill()
        try:
            sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
            w, h = min(T.px(700 if self.two else 560), int(sw * 0.9)), min(T.px(560), int(sh * 0.85))
            win.geometry(f"{w}x{h}+{max((sw - w) // 2, 0)}+{max((sh - h) // 4, 0)}")
            win.minsize(T.px(360), T.px(260))
        except tk.TclError:
            pass
        self.entry.focus_set()

    # ---------------------------------------------------------------- 內容
    def visible(self):
        """目前要顯示的列：[(路徑, 值 A[, 值 B])]（搜尋、只看不一樣的之後）。"""
        if self.two:
            a, b = (self.snaps[r] for r in self.ids)
            if self.only.get():
                rows = SNP.diff(a, b)
            else:
                da, db_ = dict(a), dict(b)
                keys = [p for p, _v in a] + [p for p, _v in b if p not in da]
                rows = [(p, da.get(p, "—"), db_.get(p, "—")) for p in keys]
        else:
            rows = list(self.snaps[self.ids[0]])
        q = self.q.get().strip().lower()
        if q:
            rows = [r for r in rows if q in " ".join(r[0]).lower() or any(q in str(v).lower() for v in r[1:])]
        return rows

    def fill(self):
        t = self.tree
        t.delete(*t.get_children())
        self.rows = {}
        rows = self.visible()
        q = bool(self.q.get().strip())
        fig_paths = set(self.app.snap_fig_paths())
        col = self.app.snap_col()
        nodes = {}
        for r in rows:
            path = r[0]
            parent = ""
            for i in range(len(path) - 1):
                key = path[:i + 1]
                if key not in nodes:
                    nodes[key] = t.insert(parent, "end", text=path[i], open=q or len(rows) <= 60 or i == 0)
                parent = nodes[key]
            diff = self.two and r[1] != r[2]
            onfig = path in fig_paths
            mark = ("📌 " if onfig else "") + ("▦ " if path == col else "")
            iid = t.insert(parent, "end", text=mark + path[-1], values=tuple(r[1:]),
                           tags=(("diff",) if diff else ()) + (("onfig",) if onfig else ()))
            self.rows[iid] = r
        n_all = len(self.snaps[self.ids[0]]) if not self.two else len({p for r in self.ids for p, _v in self.snaps[r]})
        if not any(self.snaps.values()):
            msg = ("這" + ("兩筆" if self.two else "筆") + "資料沒有存儀器設定（qcodes 的 snapshot 是空的："
                   "量測程式有用 Station、把儀器加進 Station 才會存）")
            if getattr(self, "err", ""):
                msg = f"讀不到儀器設定：{self.err}"
        elif self.two:
            nd = len(SNP.diff(*(self.snaps[r] for r in self.ids)))
            msg = f"共 {n_all} 項，{nd} 項不一樣（粗體）" + (f"；顯示 {len(rows)} 項" if q else "")
        else:
            msg = f"共 {n_all} 項" + (f"；符合「{self.q.get().strip()}」的 {len(rows)} 項" if q else "") + \
                "　·　在 run 清單選兩筆、按右鍵可以比較差在哪"
        self.note.configure(text=msg)
        self.app._snap_rows = rows                       # 測試、AI 用
        self._update_btns()

    # ---------------------------------------------------------------- 加到圖上、清單的一欄
    def selected_paths(self):
        return [self.rows[i][0] for i in self.tree.selection() if i in self.rows]

    def _update_btns(self):
        sel = self.selected_paths()
        try:
            on = bool(sel) and all(p in set(self.app.snap_fig_paths()) for p in sel)
            self.fig_btn.configure(text="📌 從圖上拿掉" if on else "📌 加到圖上",
                                   state="normal" if sel else "disabled")
            col = self.app.snap_col()
            self.col_btn.configure(text="▦ 拿掉清單的這一欄" if sel and sel[0] == col else "▦ 當清單的一欄",
                                   state="normal" if len(sel) == 1 or col else "disabled")
        except (tk.TclError, AttributeError):
            pass

    def toggle_fig(self, paths=None):
        """選好的參數加到圖上（標題下面一行）；全部都已經在圖上就拿掉。"""
        paths = list(paths) if paths else self.selected_paths()
        if not paths:
            self.app.status("先在清單裡選參數（Ctrl 可以選好幾個）", "warn")
            return
        on = not all(p in set(self.app.snap_fig_paths()) for p in paths)
        for p in paths:
            self.app.set_snap_on_fig(p, on, replot=False)
        if self.app.result is not None and self.app.tree.selection():
            self.app.plot()
        self.fill()

    def toggle_col(self, path=None):
        """選好的參數當 run 清單的一欄；已經是那一欄（或沒選）就拿掉。"""
        sel = [path] if path else self.selected_paths()
        cur = self.app.snap_col()
        if (sel and sel[0] == cur) or (not sel and cur):
            self.app.set_snap_col(None)
        elif sel:
            self.app.set_snap_col(sel[0])
        self.fill()

    def _open_all(self, on):
        def walk(iid):
            for c in self.tree.get_children(iid):
                self.tree.item(c, open=on)
                walk(c)
        walk("")

    def copy(self):
        text = SNP.text_of(self.visible(), self.two, tuple(f"run {r}" for r in self.ids))
        if not text:
            self.app.status("沒有東西可以複製", "warn")
            return ""
        try:
            self.app.root.clipboard_clear()
            self.app.root.clipboard_append(text)
        except tk.TclError:
            pass
        self.app.status(f"已複製 {text.count(chr(10)) + 1} 行儀器設定", "ok")
        return text
