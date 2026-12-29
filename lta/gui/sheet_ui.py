"""「拼成一張」視窗（v2.195.0，使用者 2026-12-29）：論文圖板上的圖、照片排成一張 (a)(b)(c)。

左邊看到的就是存出來的樣子；右邊改整張多寬、幾欄、每一格的順序和大小、整張共用的字型。
「改這張…」打開論文圖視窗改那一格（paper_ui.PaperWindow，sheet=自己）。
改了就自動記進圖板（paper/<名字>.sheet.json），關視窗時一起更新 PNG、PDF。怎麼排在 papersheet.py。
"""
from __future__ import annotations

import copy
import json
import os
import time
import tkinter as tk
from tkinter import filedialog, simpledialog, ttk

from ..core.quiet import swallowed as _swallowed
from . import paper_batch as PB, paper_ui as PU, paperfig as PF, papersheet as PS, theme as T, workbar
from .widgets import Tooltip


class SheetWindow(PU.Editor):
    DEFAULT = PS.SHEET

    def __init__(self, app, name, sheet):
        from . import library_ui as LU
        self.name, self.folder = name, LU.paper_dir(app)
        self.kids, self.sheet, self.child, self.at_cell, self.cards = {}, PS.Sheet(), None, None, []
        self._loading, self._saved, self._stale = False, None, False
        self._photos = {c["image"] for c in sheet["cells"] if c["image"]}
        super().__init__(app, f"拼成一張：{name}", (("page", "版面", self._page), ("style", "字和框", self._style_tab)))
        self.spec = PS.sheet_of(sheet)
        Tooltip(self.cv, "點一格：右邊跳到那一格；點兩下：改那一張")
        self.cv.bind("<Double-Button-1>", self._double)
        self._cells()
        self._fill()
        self.win.after(30, self.load)

    # -------- 上面、下面
    def _top(self):
        top = tk.Frame(self.win, bg=T.CARD)
        top.pack(side="top", fill="x", padx=T.px(10), pady=(T.px(8), T.px(4)))
        self.add_btn = ttk.Menubutton(top, text="＋ 圖板上的圖", style="Small.TButton", width=0)
        self.add_menu = tk.Menu(self.add_btn, tearoff=0, postcommand=self._choices)
        self.add_btn.configure(menu=self.add_menu)
        self.add_btn.pack(side="left")
        Tooltip(self.add_btn, "論文圖板上的圖，選一張加到最後面；同一張可以放兩次（例如各放一張子圖）")
        b = ttk.Button(top, text="＋ 照片…", style="Small.TButton", width=0, command=self.add_photo)
        b.pack(side="left", padx=T.px(5))
        Tooltip(b, "光學影像、示意圖（PNG、JPG、TIFF）。複製一份進 01 Figure\\paper，只有影像：手機寫在照片裡的位置、時間都不帶過去")
        box = tk.Frame(top, bg=T.CARD)
        box.pack(side="right")
        tk.Label(box, text="整張換成樣式", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(side="left")
        self.style_var = tk.StringVar(self.win, value="")
        cb = self.style_cb = ttk.Combobox(box, textvariable=self.style_var, state="readonly", width=14, values=PU.style_names(self.app))
        cb.pack(side="left", padx=(T.px(4), 0))
        cb.bind("<<ComboboxSelected>>", lambda e: self.use_style(self.style_var.get()))
        Tooltip(cb, "論文圖視窗存的樣式：字型、大小、框線、刻度一次換過來")

    def _bottom(self):
        bar = tk.Frame(self.win, bg=T.CARD)
        bar.pack(side="bottom", fill="x", padx=T.px(10), pady=T.px(8))
        for text, tip, fn, style in (("⬇ 存圖…", "PDF、SVG 是向量，字還是字；PNG、TIFF 照「字和框」最下面的解析度（Ctrl+S）。圖板上的那一份關視窗時會自己更新，不用另外存", lambda: self.save(), "Accent.TButton"),
                                     ("⧉ 複製", "複製成圖片，貼到 PowerPoint、Word", self.copy, "Small.TButton")):
            b = ttk.Button(bar, text=text, style=style, width=0, command=fn)
            b.pack(side="right", padx=(T.px(5), 0))
            Tooltip(b, tip)
        b = ttk.Button(bar, text="↺ 復原", style="Small.TButton", width=0, command=self.undo)
        b.pack(side="left", padx=(0, T.px(5)))
        Tooltip(b, "回到上一步（Ctrl+Z；Ctrl+Y 重做）。拿掉的格子也回得來")
        self._zoom_say(bar)

    # -------- 版面
    def _page(self, b):
        self._head(b, "整張")
        f = self._row(b)
        self._lab(f, "期刊的欄寬")
        v = tk.StringVar(self.win)
        cb = ttk.Combobox(f, textvariable=v, state="readonly", width=26, values=[n for n, _w in PF.WIDTHS])
        cb.pack(side="left")
        self.fields.append(lambda: v.set(next((n for n, w in PF.WIDTHS if abs(w - self.spec["w"]) < 1e-6), "")))
        cb.bind("<<ComboboxSelected>>", lambda e: (self._set(("w",), dict(PF.WIDTHS)[cb.get()]), self._fill()))
        Tooltip(cb, "選了就把整張寬換成那個期刊的欄寬。實際規定以投稿說明為準")
        self._row(b, self.num("寬", ("w",), "cm", "雙欄多半 17.8–18.3 cm，單欄 8.6–8.9 cm"), self.num("分", ("cols",), "欄", "左右並排幾格（1–6）；寬的圖可以在下面設定佔兩欄", width=4))
        self._row(b, lambda f: self._plain(f, "每一列的高", ("heights",), 12, "cm，用逗號分開，例如 5, 5, 3；只寫一個 = 每列一樣；空白 = 自動"))
        self._row(b, self.num("左右間隔", ("gap_x",), "cm", width=5), self.num("上下間隔", ("gap_y",), "cm", width=5))
        self._row(b, self.check("框對齊", ("align",), "同一欄的框左右對齊、同一列的上下對齊（刻度數字比較寬的那張決定要留多少）"))
        self._head(b, "每一格", "照順序從左到右、從上到下放；(a)(b)(c) 自動編")
        self.list = tk.Frame(b, bg=T.CARD)
        self.list.pack(fill="x", padx=T.px(10))

    def _cells(self):
        """一格一張小卡。"""
        for w in self.list.winfo_children():
            w.destroy()
        self.fields = [f for f in self.fields if not getattr(f, "_each", False)]
        start, self.cards = len(self.fields), []
        n = len(self.spec["cells"])
        for k, c in enumerate(self.spec["cells"]):
            f = tk.Frame(self.list, bg=T.CARD, highlightthickness=1, highlightbackground=T.BORDER)
            f.pack(fill="x", pady=T.px(3))
            top = tk.Frame(f, bg=T.CARD)
            top.pack(fill="x", padx=T.px(6), pady=(T.px(4), 0))
            for text, tip, fn, ok in (("✕", "從這張拼圖拿掉（圖板上的那張還在）", lambda i=k: self.drop(i), True), ("↓", "往後一格", lambda i=k: self.move(i, 1), k < n - 1), ("↑", "往前一格", lambda i=k: self.move(i, -1), k > 0)):
                b = ttk.Button(top, text=text, style="Small.TButton", width=2, command=fn, state="normal" if ok else "disabled")
                b.pack(side="right", padx=(T.px(3), 0))
                Tooltip(b, tip)
            tag = tk.Label(top, text="", bg=T.CARD, fg=T.TEXT, font=T.font(10, "bold"), anchor="w")
            tag.pack(side="left")
            name = tk.Label(top, text=PS.title_of(c), bg=T.CARD, fg=T.TEXT, font=T.font(10), anchor="w")
            name.pack(side="left", fill="x", expand=True, padx=T.px(5))
            for w in (f, top, tag, name):
                w.bind("<Button-1>", lambda e, i=k: self.pick(i))
            size = (self.num("佔", ("cells", k, "cs"), "欄", "這一格左右佔幾欄", width=3), self.num("", ("cells", k, "rs"), "列", "這一格上下佔幾列", width=3))
            if c["image"]:
                tip = "從那一邊裁掉幾 %"
                self._row(f, *size)
                self._row(f, *[self.num(("裁掉 " if j == 0 else "") + side, ("cells", k, "crop", j), "%" if j == 3 else "", tip, width=4) for j, side in enumerate("左上右下")])
            else:
                self._row(f, *size, self.num("框的高 ÷ 寬", ("cells", k, "aspect"), "", "空白 = 填滿這一格；1 = 正方形", width=5, auto=True), lambda g, i=k: self._edit_btn(g, i))
            self.cards.append((f, tag))
        for fn in self.fields[start:]:
            fn._each = True
        self._mark_card()

    def _edit_btn(self, g, k):
        b = ttk.Button(g, text="改這張…", style="Small.TButton", width=0, command=lambda: self.edit(k))
        b.pack(side="left", padx=(0, T.px(5)))
        Tooltip(b, "軸的名稱和範圍、每條線、圖例、色圖…只改這張拼圖裡的，圖板上原本那張不變")
        if self.spec["cells"][k]["spec"]:
            b = ttk.Button(g, text="跟圖板一樣", style="Small.TButton", width=0, command=lambda: self.follow(k))
            b.pack(side="left")
            Tooltip(b, "不要在這裡另外改的，回到圖板上那張的樣子")

    # -------- 整張共用的字和框
    def _style_tab(self, b):
        at = lambda k: ("style", k)                                                 # noqa: E731
        self._row(b, self.check("每一格用同一組字型、大小、框線", ("one_style",), "不勾：每一格照圖板上那張自己的（編號、解析度還是整張一樣）"))
        self._row(b, self.check("同一個溫度（磁場）每一格同一個顏色", ("one_colour",), "圖例寫 1.6 K 的線在 (b) 和 (c) 用同一個顏色。自己另外改過顏色的線不動"))
        self._head(b, "(a)(b)(c)")
        self._row(b, self.choice("寫法", at("letters"), [(x, x) for x in PF.LETTERS], width=6), self.choice("放在", at("letter_at"), [("框裡面左上", "in"), ("框外面左上", "out")], width=11))
        self._row(b, self.num("字", at("letter"), "pt", width=5), self.check("粗體", at("letter_bold")))
        self._head(b, "字")
        self._row(b, self.choice("字型", at("font"), [(f, f) for f in PF.fonts()], "這台電腦有的常用期刊字型", width=17))
        self._row(b, self.num("軸名稱", at("label"), "pt", width=5), self.num("刻度數字", at("tick"), "pt", width=5), self.num("圖例", at("legend"), "pt", width=5))
        self._row(b, self.check("物理量用斜體", at("italic")), self.check("軸名稱粗體", at("bold")), self.choice("圖上的字", at("lang"), [("英文", "en"), ("中文", "zh")], width=5))
        self._head(b, "框線、刻度、線")
        self._row(b, self.choice("框", at("frame"), [("四邊", "box"), ("左和下", "open")], width=7), self.num("框線", at("frame_lw"), "pt", width=5), self.num("線粗", at("lw"), "pt", width=5))
        self._row(b, self.choice("刻度朝", at("tick_dir"), [("裡面", "in"), ("外面", "out"), ("兩邊", "inout")], width=6), self.num("長", at("tick_len"), "pt", width=4), self.num("粗", at("tick_w"), "pt", width=4))
        self._row(b, self.check("上面、右邊也有刻度", at("mirror")), self.num("小刻度分", at("minor"), "格", "大刻度中間分幾格；1 = 不要小刻度", width=4), self.check("格線", at("grid")))
        self._row(b, self.check("圖例外框", at("legend_frame")), self.check("寫 run 編號、擬合數字", at("runs"), "論文的讀者用不到，預設拿掉"))
        self._head(b, "存檔")
        self._row(b, self.num("解析度", at("dpi"), "dpi", "PNG、TIFF 用；線條圖一般要 600 以上"), self.check("透明背景", at("transparent")))

    def use_style(self, name):
        got = PU.style_named(self.app, name)
        if got is None:
            return False
        self._mark()
        st = PF.spec_of(got)
        self.spec["style"] = {k: st[k] for k in PS.COMMON}
        self._fill()
        self._later(10)
        return True

    # -------- 讀每一格
    def load(self, ids=None, then=None):
        """要用的圖一張一張打開畫好（主畫面會跟著換，最後回到原本那張）。ids：只重讀這幾格。"""
        if not self.alive():
            return False
        cells = [(c["id"], c) for c in self.spec["cells"] if (ids is None or c["id"] in ids)]
        need = PB.parts(self.app, self.folder, cells, self.kids)
        entries = PB.entries_of(self.folder, need)

        def each(e):
            for key, c in need[e["name"]]:
                self.kids[key] = PB.kid_of(self.app, e, c)

        def done(_ok, bad):
            self._loading = False
            if not self.alive():
                return
            for n in bad:
                for key, _c in need[n]:
                    self.kids.setdefault(key, PS.Blank(n))
            self._cells()
            self._fill()
            self._draw()
            if then:
                then()
        if not entries:
            done([], [])
            return True
        self._loading = True
        self.say.configure(text=f"把 {len(entries)} 張圖讀進來…（主畫面會換過去，讀完自己換回來）", fg=T.MUTED)
        self.win.update_idletasks()
        if PB.walk(self.app, entries, each, done, say="讀進拼圖") is None:
            self._loading = False
            self.say.configure(text="上一批還在畫，等一下再試", fg=T.ACCENTS["1D"]["dark"])
            self.win.after(1500, lambda: self.load(ids, then))
            return False
        return True

    def again(self, cid, spec, then):
        """「改這張…」換了要放哪幾張子圖：這一格重新畫。"""
        next(c for c in self.spec["cells"] if c["id"] == cid)["spec"] = PF.spec_of(spec)
        self.kids.pop(cid, None)
        return self.load({cid}, then)

    # -------- 加、拿掉、換順序
    def _choices(self):
        from ..core.library import board
        self.add_menu.delete(0, "end")
        got = board(self.folder)
        for e in got[:40]:
            self.add_menu.add_command(label=f"{e['name']}　{e['analysis']}", command=lambda n=e["name"]: self.add(name=n))
        if not got:
            self.add_menu.add_command(label="圖板上還沒有圖", state="disabled")

    def add(self, name="", image=""):
        if len(self.spec["cells"]) >= PS.MOST:
            self.app.status(f"一張最多拼 {PS.MOST} 格", "warn")
            return False
        self._mark()
        self._last = 0.0
        self.spec["cells"].append({"name": name, "image": image})
        self.spec = PS.sheet_of(self.spec)
        return self.load({self.spec["cells"][-1]["id"]})

    def add_photo(self, path=None):
        if path is None:
            path = filedialog.askopenfilename(parent=self.win, title="選照片（光學影像、示意圖）", filetypes=[("圖片", " ".join("*" + x for x in PS.PICTURES))])
        if not path:
            return False
        try:
            name = PS.bring(path, self.folder)
            self._photos.add(name)
            return self.add(image=name)
        except Exception as e:                                    # 不是圖片、壞掉、放不進去
            return workbar._fail(self.app, "加照片", e)

    def drop(self, k):
        self._mark()
        self._last = 0.0
        if self.child is not None and self.child.cid == self.spec["cells"][k]["id"]:
            self.child.close()
        del self.spec["cells"][k]                                 # 畫好的留著：復原馬上回來
        self._changed_list()

    def move(self, k, by):
        cells = self.spec["cells"]
        if not 0 <= k + by < len(cells):
            return False
        self._mark()
        self._last = 0.0
        cells[k], cells[k + by] = cells[k + by], cells[k]
        self.at_cell = k + by
        self._changed_list()
        return True

    def follow(self, k):
        self._mark()
        self._last = 0.0
        c = self.spec["cells"][k]
        if self.child is not None and self.child.cid == c["id"]:      # 正在改的就是這一格：關掉，不要又把改過的蓋回來
            self.child.win.destroy()
        c["spec"], c["aspect"] = None, 0.0
        self.kids.pop(c["id"], None)                              # 放哪幾張子圖可能不一樣：重讀
        return self.load({c["id"]})

    def _changed_list(self):
        self._cells()
        self._fill()
        self._later(10)

    # -------- 點
    def pick(self, k):
        self.at_cell = k
        self._mark_card()
        self._outline()

    def _mark_card(self):
        for k, (f, _t) in enumerate(self.cards):
            f.configure(highlightbackground=T.ACCENTS["2D"]["main"] if k == self.at_cell else T.BORDER)

    def _outline(self):
        self.cv.delete("pick")
        k = self.at_cell
        if k is None or self._img is None or k >= len(getattr(self.sheet, "rects", ())):
            return
        x, y, w, h = self.sheet.rects[k]
        s = self.scale / 2.54
        x0, y1 = self.at[0] + x * s, self.at[1] + (self.sheet.H - y) * s
        self.cv.create_rectangle(x0, y1 - h * s, x0 + w * s, y1, outline=T.ACCENTS["2D"]["main"], width=max(T.px(1), 1), dash=(4, 3), tags="pick")

    def _click(self, e):
        at = self._where(e)
        hit = self.sheet.hit(*at) if at and self.sheet.page is not None else None
        if hit is None:
            return None
        self.pick(hit[0])
        sf = self.tabs["page"]
        self.nb.select(sf)
        self.win.update_idletasks()
        f = self.cards[hit[0]][0]
        sf.canvas.yview_moveto(max(f.winfo_rooty() - sf.body.winfo_rooty() - T.px(60), 0) / max(sf.body.winfo_height(), 1))
        return hit

    def _double(self, e):
        hit = self._click(e)
        return self.edit(hit[0]) if hit else None

    # -------- 改其中一張
    def edit(self, k):
        c = self.spec["cells"][k]
        self.pick(k)
        if c["image"] or not isinstance(self.kids.get(c["id"]), PF.Paper) or self._loading:
            return None
        if self.child is not None:
            self.child.close()
        self._ready()
        self.child = PU.PaperWindow(self.app, sheet=self, cid=c["id"])
        return self.child

    def part(self, cid):
        """這一格現在實際用的設定（大小、整張共用的都算進去）。"""
        k = next(k for k, c in enumerate(self.spec["cells"]) if c["id"] == cid)
        return copy.deepcopy(self.sheet.specs[k])

    def edited(self, cid, spec):
        """「改這張…」改了東西。字型、框線這些是整張共用的 → 整張一起改。"""
        c = next((c for c in self.spec["cells"] if c["id"] == cid), None)
        if c is None or cid not in self.kids:                     # 拿掉了、正在重讀這一格
            return
        self._mark()
        fresh = c["spec"] is None
        for k in PS.COMMON if self.spec["one_style"] else PS.WHOLE:
            self.spec["style"][k] = spec[k]
        c["spec"], c["aspect"] = PF.spec_of(spec), float(spec["aspect"] or 0)
        PS.forget(self.kids[cid])
        if fresh:
            self._cells()                                         # 多出「跟圖板一樣」
        self._fill()
        self._later()

    # -------- 畫、記
    def _after_set(self):
        self._later()

    def _fill(self):
        self._busy = True
        try:
            for fn in self.fields:
                fn()
        finally:
            self._busy = False
        now = self.spec["style"]
        self.style_var.set(next((n for n in PU.style_names(self.app) if all(PF.spec_of(PU.style_named(self.app, n))[k] == now[k] for k in PS.COMMON)), "自己改的"))

    def _draw(self):
        self._job = None
        if self._loading or not self.alive():
            return False
        t = time.time()
        self.spec = PS.sheet_of(self.spec)
        cells = self.spec["cells"]
        lost = {c["id"] for c in cells if c["id"] not in self.kids}
        if lost:                                                  # 復原回來的、還沒讀的
            return self.load(lost)
        if not cells:
            self.cv.delete("all")
            self._img = None
            self.say.configure(text="上面按「＋ 圖板上的圖」或「＋ 照片…」加第一格", fg=T.MUTED)
            return False
        try:
            self.sheet.kids = [self.kids[c["id"]] for c in cells]
            self.sheet.apply(self.spec)
            self._show(self.sheet.page, PF.spec_of(self.spec["style"]))
        except Exception as e:
            _swallowed()
            self.say.configure(text=f"這個設定畫不出來：{e}", fg=T.ACCENTS["1D"]["dark"])
            return False
        for k, (_f, tag) in enumerate(self.cards):
            tag.configure(text=self.sheet.letters(k))
        self._outline()
        self._verdict(self.sheet.size_cm(), self.sheet.problems())
        self._keep()
        if self.child is not None:
            self.child.sync()
        self.took = time.time() - t
        return True

    def _keep(self):
        """設定自動記進圖板（PNG、PDF 等關視窗再一起更新）。"""
        now = json.dumps(self.spec, sort_keys=True)
        if now == self._saved:
            return
        try:
            os.makedirs(self.folder, exist_ok=True)
            PS.write(self.folder, self.name, self.spec)
            self._saved, self._stale = now, True
        except OSError as e:
            self.app.status(f"拼圖的設定沒有記成功：{e}", "error")

    def _restore(self, text):
        self.spec = PS.sheet_of(json.loads(text))
        self._last = 0.0
        for c in self.spec["cells"]:                              # 復原到別的子圖：那一格要重畫
            kid = self.kids.get(c["id"])
            want = (c["spec"] or getattr(kid, "base", None) or {}).get("keep")
            if isinstance(kid, PF.Paper) and want is not None and list(want) != list(kid.keep):
                self.kids.pop(c["id"])
        self._changed_list()
        return True

    # -------- 存
    def _ready(self):
        if self._job is not None:
            self.win.after_cancel(self._job)
            self._draw()
        return self.sheet.page is not None and bool(self.spec["cells"]) and not self._loading

    def _write(self, path, dpi=None):
        return self.sheet.save(path, dpi)

    def save(self, path=None):
        if not self._ready():
            return None
        if path is None:
            path = filedialog.asksaveasfilename(parent=self.win, title="存拼好的圖", initialdir=self.app._fig_dir(), initialfile=self.name + ".pdf", defaultextension=".pdf", filetypes=PU.TYPES)
        if not path:
            return None
        try:
            how = self._write(path)
        except Exception as e:
            return workbar._fail(self.app, "存拼圖", e) or None
        self.app.status(f"已存拼圖（{how}）：{path}", "ok")
        self.say.configure(text=f"✓ 已存（{how}）：{os.path.basename(path)}", fg=T.MUTED)
        return path

    def to_board(self):
        """圖板上的 PNG、PDF 更新成現在的樣子。"""
        if not self._stale or not self._ready():
            return False
        try:
            self._export()
            self.app.status(f"論文圖板上的「{self.name}」已更新（PNG ＋ PDF）", "ok")
            return True
        except Exception as e:
            return workbar._fail(self.app, "更新圖板", e)

    def _export(self):
        self._stale = False
        for ext in (".png", ".pdf"):
            self._write(os.path.join(self.folder, self.name + ext))

    def _gone(self):
        super()._gone()
        if self._stale and not self._loading and self.sheet.page is not None and self.spec["cells"]:      # 直接關軟體：圖板上的也要是最新的
            try:
                self._export()
            except Exception:
                _swallowed()
        PS.tidy(self.folder, self._photos)
        if self.app.__dict__.get("_sheet_win") is self:
            self.app._sheet_win = None

    def close(self):
        if self.child is not None:
            self.child.close()
        self.to_board()
        self._stale = False
        self.win.destroy()
        PU.refresh_board(self.app)


# ---------------------------------------------------------------- 打開
def open_sheet(app, name, sheet):
    w = app.__dict__.get("_sheet_win")
    if w is not None and w.alive():
        if w.name == name:
            w.win.lift()
            return w
        w.close()
    app._sheet_win = SheetWindow(app, name, sheet)
    return app._sheet_win


def new_sheet(app, names=(), name=None, parent=None):
    """圖板上選的這幾張拼成一張新的。"""
    from ..core.common import safe_name
    from ..core.library import next_name
    from . import library_ui as LU
    folder = LU.paper_dir(app)
    if not folder:
        app.status("先開一個資料庫", "info")
        return None
    if name is None:
        name = simpledialog.askstring("拼成一張", "拼好的這張叫什麼名字（例如 Fig2）：", initialvalue=next_name(folder), parent=parent or app.root)
    name = safe_name((name or "").strip())
    if not name:
        return None
    if taken(folder, name):
        app.status(f"圖板上已經有「{name}」了：換一個名字", "warn")
        return None
    n = len(names)
    st = PF.spec_of(app.gui_settings.get("paper_style"))
    return open_sheet(app, name, PS.sheet_of({"cols": 1 if n == 1 else 3 if n in (3, 6) else 2, "style": {k: st[k] for k in PS.COMMON}, "cells": [{"name": x} for x in names]}))


def taken(folder, name):
    from ..core.library import RESULT_EXT
    return any(os.path.exists(os.path.join(folder, name + x)) for x in (PS.SHEET_EXT, RESULT_EXT, ".png", ".pdf"))
