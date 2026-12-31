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
from ..core.quiet import swallowed as _swallowed
from .widgets import Flow, Tooltip, empty_note

from ..core.library import (KINDS, RESULT_EXT, MAX_ITEMS, SKIP_DIRS, kind_of, scan, filt,  # noqa: F401
                           write_index, board, next_name)


def fig_root(app):
    return os.path.join(app.db.folder, "01 Figure") if getattr(app, "db", None) else None


def paper_dir(app):
    r = fig_root(app)
    return os.path.join(r, "paper") if r else None


def save_paper_figure(app, name, spec=None, folder=None, paper=None):
    """存成 paper/<name>.png、.pdf、.mtres.json（同名就蓋過去：重新匯出用）。回傳 png 路徑。
    spec：「論文圖」視窗的設定（v2.194.0）→ 照那個樣子存；沒有 → 和以前一樣照畫面。
    folder：拼圖放在別的資料庫的圖板（v2.197.0）；paper：已經照 spec 畫好的那一張，不用再畫。"""
    from ..core.common import safe_name
    folder = folder or paper_dir(app)
    os.makedirs(folder, exist_ok=True)
    name = safe_name(name) or "Fig"
    png, pdf = os.path.join(folder, name + ".png"), os.path.join(folder, name + ".pdf")
    if spec:
        from . import paper_ui as PU
        PU.save_as(app, [png, pdf], spec, paper)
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
    from ..core.common import safe_name
    from .papersheet import SHEET_EXT
    if os.path.isfile(os.path.join(folder, (safe_name(name.strip()) or "Fig") + SHEET_EXT)):
        app.status(f"圖板上「{name.strip()}」是拼好的一張，換一個名字才不會蓋掉它", "warn")
        return None
    try:
        p = save_paper_figure(app, name.strip(), spec)
    except Exception as e:
        app.status(f"論文圖板沒有存成功：{e}", "error")
        return None
    app.status(f"📄 已加到論文圖板：{os.path.basename(p)}（成果庫 →「論文圖板」可以全部重新匯出）", "ok")
    from .paper_ui import refresh_board
    refresh_board(app)
    return p


def reexport(app, entries, done=None, sheets=(), style=None, convert=False, now=False):
    """照每張的結果檔一張一張重畫、同名存回去；拼成一張的也重排。做完畫面回到原本那張。
    style：換成這組樣式（論文圖視窗的，不動每張的形狀、範圍、線）；convert：以前照螢幕樣子存的也換成論文圖。
    now：資料處理用現在的（不勾 = 每張用它當時的）。done(ok 數, 失敗清單)。回傳 (ok, fail) 的即時清單；上一批還沒做完 → None。"""
    from . import paper_batch as PB, paper_ui as PU, paperfig as PF, papersheet as PS
    folder, kids = paper_dir(app), {}
    sheets = [(e, PS.read(e["sheet"])) for e in sheets]
    if style is not None:
        st = PF.spec_of(style)
        for _e, sh in sheets:
            if sh:
                sh["style"] = {k: st[k] for k in PS.COMMON}
                for c in sh["cells"]:
                    c["spec"] = PU.restyled(c["spec"], style) if c["spec"] else None
    need = {}
    for k, (_e, sh) in enumerate(sheets):
        for name, cells in PB.parts(app, folder, [((k, c["id"]), c) for c in (sh["cells"] if sh else [])], kids).items():
            need.setdefault(name, []).extend(cells)
    mine = {e["name"] for e in entries}
    todo = list(entries) + PB.entries_of(folder, [n for n in need if n not in mine])

    def each(e):
        if e["name"] in mine:
            spec = PU.spec_in(e["result"])
            if style is not None:
                spec = PU.restyled(spec, style) if spec else PF.spec_of(style) if convert else None
            save_paper_figure(app, e["name"], spec)
        for key, c in need.get(e["name"], ()):
            kids[key] = PB.kid_of(app, e, c)

    def end(ok, fail):
        for k, (e, sh) in enumerate(sheets):
            try:
                got = [kids.get((k, c["id"])) for c in sh["cells"]]
                if not got or any(g is None or isinstance(g, PS.Blank) for g in got):
                    raise ValueError("少了幾格")
                one = PS.Sheet(got).apply(sh)
                PS.write(folder, e["name"], sh)
                for p in (e["png"], e["pdf"]):
                    one.save(p)
                ok.append(e["name"])
            except Exception:                                     # 圖板上少了幾格、檔案壞了：原本存的不動
                fail.append(e["name"])
        if sheets:
            app.status(f"↻ 論文圖板重新匯出完成：{len(ok)} 張" + (f"，{len(fail)} 張沒成功（{'、'.join(fail)}）" if fail else ""), "ok" if not fail else "warn")
        if done:
            done(len(ok), fail)
    if not todo:
        ok, fail = [], []
        end(ok, fail)
        return ok, fail
    return PB.walk(app, todo, each, end, now=now)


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
                          "選幾張按「拼成一張」就排成 (a)(b)(c)。改了資料處理按「↻ 全部重新匯出」，同名蓋過去；沒有選 = 全部。",
                 bg=T.CARD, fg=T.MUTED, font=T.font(9), wraplength=T.px(700), justify="left").pack(anchor="w", pady=(6, 4))
        self.btree = ttk.Treeview(f2, columns=("an", "runs", "t"), show="tree headings", height=12)
        self.btree.heading("#0", text="名字")
        self.btree.column("#0", width=T.px(140))
        for c, h, w in (("an", "分析", 220), ("runs", "run", 170), ("t", "上次匯出", 130)):
            self.btree.heading(c, text=h)
            self.btree.column(c, width=T.px(w))
        bar2 = Flow(f2, T.CARD, gap=T.px(6), pady=T.px(2))        # 視窗窄、字大：換到下一行，不會被切掉
        bar2.pack(side="bottom", fill="x", pady=6)
        self.btree.pack(fill="both", expand=True)
        self.btree.bind("<Double-1>", lambda ev: self.board_redraw())
        for text, cmd, tip in (("＋ 把目前的圖加進來", lambda: app.add_to_paper(), "取一個名字（Fig1、Fig2a…）存進論文圖板"),
                               ("↺ 打開這張", self.board_redraw, "回到這張圖當時的資料、參數；拼好的一張 → 打開來改"),
                               ("拼成一張…", self.board_join, "選兩張以上（按住 Ctrl 點），排成 (a)(b)(c)：框自動對齊、字型一樣，存出來還是向量。也可以放照片"),
                               ("↻ 全部重新匯出", self.board_reexport, "照每張的結果檔一張一張重畫、同名存回去（PNG ＋ PDF），拼好的也重排；做完畫面回到現在這張。有選就只做選的"),
                               ("全部換樣式…", self.board_restyle, "整批換成論文圖視窗存的樣式（字型、大小、框線、刻度…），再重新匯出；每張的形狀、範圍、線的名字不動。有選就只做選的"),
                               ("全部加進簡報籃", self.board_basket, "圖板上存好的圖（選了幾張就只有那幾張）一次放進 🧺 簡報籃，一張一頁；"
                                                                   "放過的那幾頁換成新的圖，標題、備註不變。HTML 簡報裡是圖片，要能縮放看數值的從論文圖視窗加"),
                               ("移除", self.board_remove, "從圖板拿掉（刪掉這張的 PNG、PDF、結果檔）")):
            b = ttk.Button(bar2.group(), text=text, style="Small.TButton", command=cmd)
            b.pack(side="left")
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
        from .papersheet import sheets
        self.sheets = sheets(paper_dir(self.app))
        for k, e in enumerate(self.sheets):
            self.btree.insert("", "end", iid=f"s{k}", text=e["name"], values=("拼圖：" + "、".join(e["parts"]), "", time.strftime("%m-%d %H:%M", time.localtime(e["t"]))))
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
        """選的：(一張一張的, 拼好的)。"""
        s = self.btree.selection()
        return [self.board[int(i)] for i in s if i[0] != "s"], [self.sheets[int(i[1:])] for i in s if i[0] == "s"]

    def board_redraw(self):
        one, many = self._bsel()
        if many:
            from .papersheet import read
            from .sheet_ui import open_sheet
            return open_sheet(self.app, many[0]["name"], read(many[0]["sheet"]))
        if one:
            return self.app.open_result_file(one[0]["result"])
        return None

    def board_join(self, name=None):
        one, _many = self._bsel()
        if not one:
            self.app.status("先在圖板上選要拼的圖（按住 Ctrl 可以選好幾張），再按「拼成一張…」", "info")
            return None
        from .sheet_ui import new_sheet
        return new_sheet(self.app, [e["name"] for e in one], name=name, parent=self.win)

    def _which(self):
        one, many = self._bsel()
        if not one and not many:
            one, many = list(self.board), list(self.sheets)
        if not one and not many:
            self.app.status("論文圖板還是空的：⬆ 輸出 → 放進別的地方 → 「📄 加到論文圖板」", "info")
        return one, many

    def board_basket(self):
        """圖板 → 簡報籃（v2.204.0，建議 9）。"""
        one, many = self._which()
        if not one and not many:
            return None
        from . import basket_ui as BK
        try:
            new, fresh, left = got = BK.add_board(self.app, one, many)
        except OSError as e:
            self.app.status(f"沒有加進簡報籃：{e}", "error")
            return None
        said = "、".join(t for t in (f"加了 {new} 頁" if new else "", f"{fresh} 頁換成新的圖（標題、備註不變）" if fresh else "") if t) or "沒有找到存好的圖檔：先按「↻ 全部重新匯出」"
        self.app.status(f"🧺 簡報籃：{said}" + (f"；籃子最多 {BK.MAX_ITEMS} 頁，還有 {left} 張放不下" if left else ""), "warn" if left or not (new or fresh) else "ok")
        return got

    def _go(self, one, many, **kw):
        """重新匯出；每張存的時候的資料處理和現在不一樣 → 先問用哪個。"""
        from . import paper_batch as PB
        names = PB.differs(self.app, one)
        if names:
            a = messagebox.askyesnocancel("論文圖板", f"{'、'.join(names[:8])}{'…' if len(names) > 8 else ''} 存的時候用的資料處理，和現在上面設定的不一樣。\n\n"
                                                  "照每張當時的處理嗎？\n　是：每張用自己當時的\n　否：全部用現在的（結果檔也會記成現在的）", parent=self.win)
            if a is None:
                return None
            kw["now"] = not a
        got = reexport(self.app, one, done=lambda n, fail: self._again(), sheets=many, **kw)
        if got is None:
            self.app.status("上一批還在畫，等一下再按", "warn")
        return got

    def _again(self):
        try:
            if self.win.winfo_exists():
                self._fill_board()
        except tk.TclError:
            _swallowed()

    def board_reexport(self):
        one, many = self._which()
        return self._go(one, many) if one or many else None

    def board_restyle(self):
        """選一組樣式 → 全部（或選的）換過去再匯出。"""
        one, many = self._which()
        if not one and not many:
            return None
        from . import paper_ui as PU
        old = [e["name"] for e in one if PU.spec_in(e["result"]) is None]
        win = tk.Toplevel(self.win)
        win.title("全部換樣式")
        win.configure(bg=T.CARD)
        win.transient(self.win)
        tk.Label(win, text=f"{len(one) + len(many)} 張換成：", bg=T.CARD, fg=T.TEXT, font=T.font(10)).pack(anchor="w", padx=T.px(14), pady=(T.px(12), T.px(4)))
        v = tk.StringVar(win, value=PU.style_names(self.app)[-1])
        cb = ttk.Combobox(win, textvariable=v, state="readonly", width=24, values=PU.style_names(self.app))
        cb.pack(anchor="w", padx=T.px(14))
        tk.Label(win, text="字型、字的大小、框線、刻度、顏色換過去；每張的形狀、範圍、線的名字和自己改的顏色不動。\n自己的樣式：論文圖視窗右上角「存成我的…」。", bg=T.CARD, fg=T.MUTED, font=T.font(9),
                 wraplength=T.px(420), justify="left").pack(anchor="w", padx=T.px(14), pady=T.px(6))
        both = tk.BooleanVar(win, value=True)
        if old:
            c = ttk.Checkbutton(win, text=f"照螢幕樣子存的 {len(old)} 張也換成論文圖", variable=both)
            c.pack(anchor="w", padx=T.px(14))
            Tooltip(c, "以前加進圖板、沒有用論文圖視窗排過的：" + "、".join(old[:12]) + "。不勾 = 照原本的樣子重新匯出")
        bar = tk.Frame(win, bg=T.CARD)
        bar.pack(fill="x", padx=T.px(14), pady=T.px(12))

        def go():
            style = PU.style_named(self.app, v.get())
            win.destroy()
            return self._go(one, many, style=style, convert=bool(both.get()))
        win.go, win.style, win.both = go, v, both
        ttk.Button(bar, text="換", style="Accent.TButton", width=8, command=go).pack(side="right")
        ttk.Button(bar, text="取消", style="Small.TButton", width=0, command=win.destroy).pack(side="right", padx=T.px(6))
        return win

    def board_remove(self):
        one, many = self._bsel()
        used = sorted({m["name"] for m in self.sheets if m not in many for e in one if e["name"] in m["parts"]})
        if not one and not many or not messagebox.askyesno("論文圖板", f"從圖板移除 {'、'.join(e['name'] for e in one + many)}？\n（刪掉這幾張的 PNG、PDF、結果檔）"
                                                           + (f"\n\n拼好的 {'、'.join(used)} 還在用它：移除之後那一格會變成空的。" if used else ""), parent=self.win):
            return
        from . import papersheet as PS
        photos = {c["image"] for e in many for c in (PS.read(e["sheet"]) or {"cells": []})["cells"] if c["image"]}
        for e in one + many:
            for p in (e["png"], e["pdf"], e.get("result") or e.get("sheet")):
                try:
                    os.remove(p)
                except OSError:
                    pass
        PS.tidy(paper_dir(self.app), photos)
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
