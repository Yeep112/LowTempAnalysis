"""🗂 成果庫與📄 論文圖板（v2.84.0，改進清單第 19、31 項＋第二批「樣品成果庫」）。

- 成果庫：把這個資料庫資料夾裡 01 Figure 底下存過的圖、CSV、互動 HTML、結果檔、分析筆記列在一起，
  可以打字篩選、只看某一種；選一個結果檔按「↺ 重畫」回到當時的圖；「產生 index.html」做一頁縮圖總覽（瀏覽器打開、傳給老師）。
- 論文圖板：01 Figure\\paper\\ 裡每張圖有一個名字（Fig2a…），存 PNG ＋ PDF ＋ 結果檔；
  改了樣式、資料重新處理後按「↻ 全部重新匯出」：照每張的結果檔一張一張重畫、照同樣的名字蓋過去。

只讀檔名、大小、時間（不開圖），資料夾很大也很快；最多列 MAX_ITEMS 個。"""
from __future__ import annotations

import json
import os
import time

import tkinter as tk
from tkinter import ttk, messagebox, simpledialog

from . import theme as T
from .widgets import Tooltip, empty_note

from ..core.library import (KINDS, RESULT_EXT, MAX_ITEMS, SKIP_DIRS, kind_of, scan, filt,  # noqa: F401
                           write_index, board, next_name)


def fig_root(app):
    return os.path.join(app.db.folder, "01 Figure") if getattr(app, "db", None) else None


def paper_dir(app):
    r = fig_root(app)
    return os.path.join(r, "paper") if r else None


def save_paper_figure(app, name, spec=None):
    """存成 paper/<name>.png、.pdf、.mtres.json（同名就蓋過去：重新匯出用）。回傳 png 路徑。
    spec：「論文圖」視窗的設定（v2.194.0）→ 照那個樣子存；沒有 → 和以前一樣照畫面。"""
    from ..core.common import safe_name
    folder = paper_dir(app)
    os.makedirs(folder, exist_ok=True)
    name = safe_name(name) or "Fig"
    png, pdf = os.path.join(folder, name + ".png"), os.path.join(folder, name + ".pdf")
    if spec:
        from . import paper_ui as PU
        PU.save_as(app, [png, pdf], spec)
    else:
        for p in (png, pdf):
            app.__dict__.get("_paper_saved", {}).pop(os.path.basename(p), None)      # 同名、這次不是論文圖視窗存的
            app._save_with(None, path=p)
    data = app._result_data({"png": png, "pdf": pdf})
    res = os.path.join(folder, name + RESULT_EXT)
    with open(res + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
    os.replace(res + ".tmp", res)
    return png


def add_to_paper(app, name=None, spec=None, parent=None):
    if app.result is None or not getattr(app, "db", None):
        app.status("先畫出一張圖，再加到論文圖板", "warn")
        return None
    folder = paper_dir(app)
    if name is None:
        name = simpledialog.askstring("📄 加到論文圖板", "這張圖的名字（例如 Fig2a；同名會蓋過去）：",
                                      initialvalue=next_name(folder), parent=parent or app.root)
        if not name:
            return None
    try:
        p = save_paper_figure(app, name.strip(), spec)
    except Exception as e:
        app.status(f"論文圖板沒有存成功：{e}", "error")
        return None
    app.status(f"📄 已加到論文圖板：{os.path.basename(p)}（成果庫 →「論文圖板」可以全部重新匯出）", "ok")
    w = getattr(app, "_library_win", None)
    try:
        if w is not None and w.win.winfo_exists():
            w.refresh()
    except tk.TclError:
        pass
    return p


def reexport(app, entries, done=None):
    """照每張的結果檔一張一張重畫、同名存回去。done(ok 數, 失敗清單)。回傳 (ok, fail) 的即時清單。"""
    todo, ok, fail = list(entries), [], []

    def nxt():
        if not todo:
            app.status(f"↻ 論文圖板重新匯出完成：{len(ok)} 張" + (f"，{len(fail)} 張沒成功（{'、'.join(fail)}）" if fail else ""),
                       "ok" if not fail else "warn")
            if done:
                done(len(ok), fail)
            return
        e = todo.pop(0)
        app.status(f"↻ 重新匯出 {e['name']}（還有 {len(todo)} 張）…", "busy")

        def save():
            try:
                from . import paper_ui as PU
                save_paper_figure(app, e["name"], PU.spec_in(e["result"]))
                ok.append(e["name"])
            except Exception:
                fail.append(e["name"])
            app.root.after(1, nxt)
        app._after_plot_once = save
        try:
            info = app.open_result_file(e["result"])
        except Exception:
            info = {"problem": "打不開"}
        if not info or info.get("problem"):
            app._after_plot_once = None
            fail.append(e["name"])
            app.root.after(1, nxt)
    nxt()
    return ok, fail


# ---------------------------------------------------------------- 視窗
class LibraryWindow:
    def __init__(self, app, tab=None):
        self.app = app
        win = self.win = tk.Toplevel(app.root)
        win.title("🗂 成果庫")
        win.configure(bg=T.CARD)
        win.geometry(f"{T.px(760)}x{T.px(540)}")
        try:
            win.transient(app.root)
        except tk.TclError:
            pass
        pad = T.px(10)
        self.nb = ttk.Notebook(win)
        self.nb.pack(fill="both", expand=True, padx=pad, pady=(pad, 0))
        # 成果
        f1 = tk.Frame(self.nb, bg=T.CARD)
        self.nb.add(f1, text="存過的成果")
        top = tk.Frame(f1, bg=T.CARD)
        top.pack(fill="x", pady=(6, 4))
        tk.Label(top, text="找：", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(side="left")
        self.q = tk.StringVar()
        e = ttk.Entry(top, textvariable=self.q, width=28)
        e.pack(side="left")
        Tooltip(e, "檔名、資料夾裡有這些字的（空白分開 = 都要有），例如：run153 2025-03")
        self.kind = tk.StringVar(value="全部")
        cb = ttk.Combobox(top, textvariable=self.kind, state="readonly", width=10,
                          values=("全部", "圖", "CSV", "互動 HTML", "結果檔", "筆記"))
        cb.pack(side="left", padx=(6, 0))
        self.count = tk.Label(top, text="", bg=T.CARD, fg=T.FAINT, font=T.font(9))
        self.count.pack(side="left", padx=8)
        self.tree = ttk.Treeview(f1, columns=("kind", "t", "folder"), show="tree headings", height=14)
        self.tree.heading("#0", text="檔名")
        self.tree.column("#0", width=T.px(330))
        for c, h, w in (("kind", "種類", 80), ("t", "時間", 120), ("folder", "資料夾", 170)):
            self.tree.heading(c, text=h)
            self.tree.column(c, width=T.px(w))
        bar = tk.Frame(f1, bg=T.CARD)
        bar.pack(side="bottom", fill="x", pady=6)             # 先放按鈕，清單用剩下的高度（以前按鈕被擠到視窗外面，只露出上半截）
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<Double-1>", lambda ev: self.open_sel())
        for text, cmd, tip in (("開啟", self.open_sel, "用預設的程式開（圖、CSV、HTML、筆記）"),
                               ("↺ 從結果檔重畫", self.redraw_sel, "選一個結果檔：回到當時的資料庫、run、參數，重畫那張圖"),
                               ("📂 打開資料夾", self.open_folder, "打開 01 Figure"),
                               ("🌐 產生 index.html", self.make_index, "一頁縮圖總覽（照日期），用瀏覽器打開、整個資料夾傳給別人也看得到")):
            b = ttk.Button(bar, text=text, style="Small.TButton", command=cmd)
            b.pack(side="left", padx=(0, 6))
            Tooltip(b, tip)
        # 論文圖板
        f2 = tk.Frame(self.nb, bg=T.CARD)
        self.nb.add(f2, text="📄 論文圖板")
        tk.Label(f2, text="每張圖有名字（Fig2a…），存 PNG ＋ PDF ＋ 結果檔在 01 Figure\\paper。"
                          "改了樣式或資料處理後按「↻ 全部重新匯出」，同名蓋過去。",
                 bg=T.CARD, fg=T.MUTED, font=T.font(9), wraplength=T.px(700), justify="left").pack(anchor="w", pady=(6, 4))
        self.btree = ttk.Treeview(f2, columns=("an", "runs", "t"), show="tree headings", height=12)
        self.btree.heading("#0", text="名字")
        self.btree.column("#0", width=T.px(140))
        for c, h, w in (("an", "分析", 220), ("runs", "run", 170), ("t", "上次匯出", 130)):
            self.btree.heading(c, text=h)
            self.btree.column(c, width=T.px(w))
        bar2 = tk.Frame(f2, bg=T.CARD)
        bar2.pack(side="bottom", fill="x", pady=6)
        self.btree.pack(fill="both", expand=True)
        self.btree.bind("<Double-1>", lambda ev: self.board_redraw())
        for text, cmd, tip in (("＋ 把目前的圖加進來", lambda: app.add_to_paper(), "取一個名字（Fig1、Fig2a…）存進論文圖板"),
                               ("↺ 打開這張", self.board_redraw, "回到這張圖當時的資料、參數"),
                               ("↻ 全部重新匯出", self.board_reexport, "照每張的結果檔一張一張重畫、同名存回去（PNG ＋ PDF）"),
                               ("移除", self.board_remove, "從圖板拿掉（刪掉這張的 PNG、PDF、結果檔）")):
            b = ttk.Button(bar2, text=text, style="Small.TButton", command=cmd)
            b.pack(side="left", padx=(0, 6))
            Tooltip(b, tip)
        ttk.Button(win, text="關閉", style="Small.TButton", command=win.destroy).pack(side="right", padx=pad, pady=pad)
        self.q.trace_add("write", lambda *a: self._fill())
        cb.bind("<<ComboboxSelected>>", lambda ev: self._fill())
        self.refresh()
        if tab == "paper":
            self.nb.select(1)

    def refresh(self):
        self.items = scan(fig_root(self.app))
        self._fill()
        self._fill_board()

    def _fill(self):
        self.tree.delete(*self.tree.get_children())
        shown = filt(self.items, self.q.get(), self.kind.get())
        for k, e in enumerate(shown[:800]):
            self.tree.insert("", "end", iid=str(k), text=e["name"],
                             values=(e["kind"], time.strftime("%m-%d %H:%M", time.localtime(e["t"])), e["folder"]))
        self._shown = shown
        empty_note(self.tree, "沒有符合的" if self.items else "還沒有存過的成果：主畫面按「⇩ 存圖」或「⇩ CSV」，存在 01 Figure 裡的都會列在這裡")
        self.count.config(text=f"{len(shown)} / {len(self.items)} 個" + ("（只列前 800 個）" if len(shown) > 800 else ""))

    def _fill_board(self):
        self.btree.delete(*self.btree.get_children())
        self.board = board(paper_dir(self.app))
        for k, e in enumerate(self.board):
            runs = ", ".join(str(r) for r in e["runs"][:6]) + ("…" if len(e["runs"]) > 6 else "")
            self.btree.insert("", "end", iid=str(k), text=e["name"],
                              values=(e["analysis"], runs, time.strftime("%m-%d %H:%M", time.localtime(e["t"]))))
        empty_note(self.btree, "還沒有圖：主畫面調好一張圖，按「＋ 把目前的圖加進來」，取一個名字（Fig1、Fig2a…）")

    def _sel(self):
        s = self.tree.selection()
        return self._shown[int(s[0])] if s else None

    def open_sel(self):
        e = self._sel()
        if e:
            self.app._open_path(e["path"])

    def redraw_sel(self):
        e = self._sel()
        if not e or e["kind"] != "結果檔":
            self.app.status("選一個「結果檔」才能重畫（存圖時一起存的 .mtres.json）", "info")
            return
        self.app.open_result_file(e["path"])

    def open_folder(self):
        r = fig_root(self.app)
        if r:
            self.app._open_path(r)

    def make_index(self):
        r = fig_root(self.app)
        if not r:
            return None
        p = write_index(r, filt(self.items, self.q.get(), self.kind.get()),
                        title=f"成果庫：{self.app.current_sample() or os.path.basename(self.app.db.folder)}")
        self.app.status(f"🌐 已產生 {p}", "ok")
        self.app._open_path(p)
        return p

    def _bsel(self):
        s = self.btree.selection()
        return [self.board[int(i)] for i in s]

    def board_redraw(self):
        s = self._bsel()
        if s:
            self.app.open_result_file(s[0]["result"])

    def board_reexport(self):
        ents = self._bsel() or list(self.board)
        if not ents:
            self.app.status("論文圖板還是空的：⬆ 輸出 → 放進別的地方 → 「📄 加到論文圖板」", "info")
            return None
        return reexport(self.app, ents, done=lambda n, fail: self._fill_board())

    def board_remove(self):
        s = self._bsel()
        if not s or not messagebox.askyesno("論文圖板", f"從圖板移除 {'、'.join(e['name'] for e in s)}？\n（刪掉這幾張的 PNG、PDF、結果檔）",
                                           parent=self.win):
            return
        for e in s:
            for p in (e["png"], e["pdf"], e["result"]):
                try:
                    os.remove(p)
                except OSError:
                    pass
        self._fill_board()


def open_window(app, tab=None):
    if not getattr(app, "db", None):
        app.status("先開一個資料庫：成果庫列的是那個資料夾裡 01 Figure 存過的東西", "info")
        return None
    w = getattr(app, "_library_win", None)
    try:
        if w is not None and w.win.winfo_exists():
            w.refresh()
            w.win.lift()
            if tab == "paper":
                w.nb.select(1)
            return w
    except tk.TclError:
        pass
    app._library_win = LibraryWindow(app, tab=tab)
    return app._library_win
