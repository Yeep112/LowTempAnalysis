"""「拼圖」視窗（v2.195.0 是論文圖板裡的「拼成一張」；v2.197.0 獨立成一個功能，使用者 2026-12-29「我是指這個要單獨做」「自由度需要比較高」）。

從最上面的「◫ 拼圖」打開。左邊看到的就是存出來的樣子，直接用滑鼠拖、拉（sheet_mouse.py）；右邊改整張多大、怎麼排、每一格、標註、字型、圖說。
「改這張…」打開論文圖視窗改那一格（paper_ui.PaperWindow，sheet=自己）。
改了就自動記進圖板（paper/<名字>.sheet.json），關視窗時一起更新 PNG、PDF。怎麼排在 papersheet.py。
"""
from __future__ import annotations

import copy
import json
import os
import time
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, simpledialog, ttk

from ..core.quiet import swallowed as _swallowed
from . import paper_batch as PB, paper_ui as PU, paperfig as PF, papermarks as PM, papersheet as PS, style as ST, theme as T, workbar
from .sheet_mouse import Mouse
from .widgets import Flow, Tooltip

TOOLS = (("text", "文字", "在圖上點一下就能打字；Ic、dV/dI 會自動變斜體、下標"), ("arrow", "箭頭", "從尾巴拖到要指的地方"), ("line", "線", "拖一條線；按住 Shift 走直的"), ("box", "方框", "拖一個框，例如圈出放大的地方"),
         ("oval", "圓", "拖一個圓"), ("num", "編號", "一個一個點：1、2、3…（標接點）；按 Esc 結束"), ("bar", "比例尺", "在照片上沿著你知道長度的東西拖一段，填幾 μm，比例尺就自己算好長度；同一張照片之後點一下就放"))
ALIGN = (("left", "靠左"), ("center", "左右置中"), ("right", "靠右"), ("top", "靠上"), ("middle", "上下置中"), ("bottom", "靠下"), ("width", "一樣寬"), ("height", "一樣高"), ("spread_x", "左右等距"), ("spread_y", "上下等距"))
MODES = (("grid", "照格子排", "一格一格自動排好，框會對齊；拖一格到另一格上面 = 換位置"), ("free", "自由擺", "每一格都能拖位置、拉大小，靠近別格會自動對齊；也可以疊在別格上面當小圖"))


class SheetWindow(Mouse, PU.Editor):
    DEFAULT = PS.SHEET

    def __init__(self, app, name, sheet, folder=None, at=None):
        from . import library_ui as LU
        self.name, self.folder = name, folder or LU.paper_dir(app)
        self.kids, self.sheet, self.child, self.cards = {}, PS.Sheet(), None, []
        self._loading, self._saved, self._stale = False, None, False
        self._photos = {c["image"] for c in sheet["cells"] if c["image"]}
        super().__init__(app, f"拼圖：{name}", (("page", "版面", self._page), ("cells", "每一格", self._cells_tab), ("marks", "標註", self._marks_tab), ("style", "字和框", self._style_tab), ("words", "圖說", self._words_tab)), size=(1240, 800), side=440)
        self._mouse()
        self.cv.bind("<Configure>", lambda e: self.cv.coords("empty", e.width // 2, e.height // 2), add="+")
        self.spec = PS.sheet_of(sheet)
        if at:
            self.win.geometry(at)
        self._cells()
        self._mark_list()
        self._mode_on()
        self._fill()
        self.win.after(30, self.load)

    # -------- 上面、下面
    def _top(self):
        top = self.bar = Flow(self.win, T.CARD, gap=T.px(10), pady=T.px(3))
        top.pack(side="top", fill="x", padx=T.px(10), pady=(T.px(6), T.px(2)))
        g = top.group()
        self.name_btn = ttk.Menubutton(g, text=self.name + " ▾", style="Small.TButton", width=0)
        self.name_menu = tk.Menu(self.name_btn, tearoff=0, postcommand=self._names)
        self.name_btn.configure(menu=self.name_menu)
        self.name_btn.pack(side="left")
        Tooltip(self.name_btn, "這張拼圖的名字。按下去：換別張、開新的一張、改名、複製、刪掉")
        g = top.group()
        self.add_btn = ttk.Menubutton(g, text="＋ 放圖進來 ▾", style="SmallAccent.TButton", width=0)
        self.add_menu = tk.Menu(self.add_btn, tearoff=0, postcommand=self._choices)
        self.add_btn.configure(menu=self.add_menu)
        self.add_btn.pack(side="left")
        Tooltip(self.add_btn, "現在畫面上這張圖、論文圖板上的圖、照片。同一張可以放兩次（例如各放一張子圖）")
        g, self.tool_btns = top.group(), {}
        for key, text, tip in TOOLS:
            b = self.tool_btns[key] = ttk.Button(g, text=text, style="Small.TButton", width=0, command=lambda k=key: self.use_tool(k))
            b.pack(side="left", padx=(0, T.px(3)))
            Tooltip(b, tip)
        g = top.group()
        tk.Label(g, text="整張的樣式", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(side="left")
        self.style_var = tk.StringVar(self.win, value="")
        cb = self.style_cb = ttk.Combobox(g, textvariable=self.style_var, state="readonly", width=14, values=PU.style_names(self.app))
        cb.pack(side="left", padx=(T.px(4), 0))
        cb.bind("<<ComboboxSelected>>", lambda e: self.use_style(self.style_var.get()))
        Tooltip(cb, "論文圖視窗存的樣式：字型、大小、框線、刻度一次換過來")

    def _bottom(self):
        bar = tk.Frame(self.win, bg=T.CARD)
        bar.pack(side="bottom", fill="x", padx=T.px(10), pady=T.px(8))
        for text, tip, fn, style in (("⬇ 存圖…", "PDF、SVG 是向量，字還是字；PNG、TIFF 照「字和框」最下面的解析度（Ctrl+S）。圖板上的那一份關視窗時會自己更新，不用另外存", lambda: self.save(), "Accent.TButton"),
                                     ("⧉ 複製", "複製成圖片，貼到 PowerPoint、Word", self.copy, "Small.TButton"),
                                     ("加入簡報籃", PU.BASKET_TIP, self.to_basket, "Small.TButton")):
            b = ttk.Button(bar, text=text, style=style, width=0, command=fn)
            b.pack(side="right", padx=(T.px(5), 0))
            Tooltip(b, tip)
        b = ttk.Button(bar, text="↺ 復原", style="Small.TButton", width=0, command=self.undo)
        b.pack(side="left", padx=(0, T.px(5)))
        Tooltip(b, "回到上一步（Ctrl+Z；Ctrl+Y 重做）。拿掉的格子、標註也回得來")
        self._zoom_say(bar)
        self.apart_btn = ttk.Button(bar, text="挪開", style="Small.TButton", width=0, command=self.pull_apart)      # 疊到的時候才出現（v2.199.0）
        Tooltip(self.apart_btn, "疊到的格子分開、裡面的小圖和自己加的字移到旁邊空的地方，搬得越少越好；沒有疊到的不動。不喜歡按 ↺ 復原")

    # -------- 換一張、開新的、改名
    def _names(self):
        m = self.name_menu
        m.delete(0, "end")
        for e in PS.sheets(self.folder)[:25]:
            m.add_command(label=("✓ " if e["name"] == self.name else "　") + e["name"] + (f"（{len(e['parts'])} 格）"), command=lambda n=e["name"]: self.go(n))
        m.add_separator()
        for text, fn in (("＋ 新的拼圖", self.new), ("改名…", self.rename), ("複製成另一張…", self.clone), ("刪掉這張拼圖…", self.delete)):
            m.add_command(label=text, command=fn)

    def go(self, name):
        """換成另一張拼圖（視窗留在原本的地方）。"""
        if name == self.name:
            return self
        sheet = PS.read(os.path.join(self.folder, name + PS.SHEET_EXT))
        return open_sheet(self.app, name, sheet, folder=self.folder) if sheet else None

    def new(self):
        return blank(self.app, self.folder)

    def _ask_name(self, title, text, name):
        from ..core.common import safe_name
        if name is None:
            name = simpledialog.askstring(title, text, initialvalue=self.name, parent=self.win)
        name = safe_name((name or "").strip())
        if not name or name == self.name:
            return None
        if taken(self.folder, name):
            self.app.status(f"圖板上已經有「{name}」了：換一個名字", "warn")
            return None
        return name

    def rename(self, name=None):
        name = self._ask_name("改名", "這張拼圖叫什麼（例如 Fig2）：", name)
        if not name:
            return None
        old, self.name = self.name, name
        try:
            for ext in (PS.SHEET_EXT, ".png", ".pdf"):
                p = os.path.join(self.folder, old + ext)
                if os.path.isfile(p):
                    os.replace(p, os.path.join(self.folder, name + ext))
        except OSError as e:
            self.name = old
            return workbar._fail(self.app, "改名", e)
        self.name_btn.configure(text=name + " ▾")
        self.win.title(f"拼圖：{name}")
        PU.refresh_board(self.app)
        return name

    def clone(self, name=None):
        name = self._ask_name("複製成另一張", "新的那張叫什麼（例如投影片用的）：", name)
        if not name:
            return None
        PS.write(self.folder, name, self.spec)
        return self.go(name)

    def delete(self):
        if not messagebox.askyesno("刪掉這張拼圖", f"刪掉「{self.name}」？\n拼圖的設定、PNG、PDF 會刪掉；裡面用到的每張圖都還在論文圖板上。", parent=self.win):
            return False
        self._stale, self.spec["cells"], self.spec["marks"] = False, [], []
        self._saved = json.dumps(self.spec, sort_keys=True)
        for ext in (PS.SHEET_EXT, ".png", ".pdf"):
            try:
                os.remove(os.path.join(self.folder, self.name + ext))
            except OSError:
                pass
        self.app.status(f"已刪掉拼圖「{self.name}」", "ok")
        self.close()
        return True

    # -------- 版面
    def _page(self, b):
        f = tk.Frame(b, bg=T.CARD)
        f.pack(fill="x", padx=T.px(10), pady=(T.px(8), 0))
        self.tiles = {}
        for mode, name, tip in MODES:
            t = tk.Frame(f, bg=T.CARD, highlightthickness=1, highlightbackground=T.BORDER, cursor="hand2")
            t.pack(side="left", padx=(0, T.px(8)))
            c = tk.Canvas(t, width=T.px(74), height=T.px(44), bg=T.CARD, highlightthickness=0)
            c.pack(padx=T.px(10), pady=(T.px(6), 0))
            u = T.px(1)
            for n, (x, y, w, h) in enumerate(((2, 2, 33, 18), (39, 2, 33, 18), (2, 24, 33, 18), (39, 24, 33, 18)) if mode == "grid" else ((2, 2, 24, 20), (30, 2, 42, 40), (2, 26, 24, 16), (50, 7, 17, 13))):
                c.create_rectangle(x * u, y * u, (x + w) * u, (y + h) * u, outline=T.TEXT, fill=T.CHIP if n % 2 else T.CARD, width=max(u, 1))
            lab = tk.Label(t, text=name, bg=T.CARD, fg=T.TEXT, font=T.font(10))
            lab.pack(padx=T.px(10), pady=(0, T.px(5)))
            for w_ in (t, c, lab):
                w_.bind("<Button-1>", lambda e, m=mode: self.set_mode(m))
            Tooltip(t, tip)
            self.tiles[mode] = t
        self._head(b, "整張")
        f = self._row(b)
        self._lab(f, "期刊的欄寬")
        v = tk.StringVar(self.win)
        cb = ttk.Combobox(f, textvariable=v, state="readonly", width=26, values=[n for n, _w in PF.WIDTHS])
        cb.pack(side="left")
        self.fields.append(lambda: v.set(next((n for n, w in PF.WIDTHS if abs(w - self.spec["w"]) < 1e-6), "")))
        cb.bind("<<ComboboxSelected>>", lambda e: (self._set(("w",), dict(PF.WIDTHS)[cb.get()]), self._fill()))
        Tooltip(cb, "選了就把整張寬換成那個期刊的欄寬。實際規定以投稿說明為準")
        self.page_size = self._row(b, self.num("寬", ("w",), "cm", "雙欄多半 17.8–18.3 cm，單欄 8.6–8.9 cm"))
        self.high = self.page_size.group()
        self.num("高", ("h",), "cm", "空白 = 剛好包住", auto=True)(self.high)
        self.parts = {m: tk.Frame(b, bg=T.CARD) for m, _n, _t in MODES}
        g = self.parts["grid"]
        self._head(g, "格子")
        self._row(g, self.num("分", ("cols",), "欄", "左右並排幾格（1–6）；寬的圖可以在「每一格」設定佔兩欄", width=4),
                  lambda f: self._plain(f, "每欄寬的比例", ("widths",), 9, "例如 2:1 = 左邊那欄是右邊的兩倍寬；空白 = 一樣寬"))
        self._row(g, lambda f: self._plain(f, "每一列的高", ("heights",), 12, "cm，用逗號分開，例如 5, 5, 3；只寫一個 = 每列一樣；空白 = 自動"))
        self._row(g, self.num("左右間隔", ("gap_x",), "cm", width=5), self.num("上下間隔", ("gap_y",), "cm", width=5))
        self._row(g, self.check("框對齊", ("align",), "同一欄的框左右對齊、同一列的上下對齊（刻度數字比較寬的那張決定要留多少）"))
        g = self.parts["free"]
        self._head(g, "擺的時候")
        self._row(g, self.check("靠近別格、整張的邊時自動對齊", ("snap",), "拖的時候按住 Alt：這一次不要對齊。按住 Shift：只走直的或橫的"))
        self._head(g, "選好幾格一起排", "按住 Shift 點，或在空白處拖一個框。第一個點的不動，其他的照它；對的是座標軸的框，不是外面的字")
        for part in (ALIGN[:3], ALIGN[3:6], ALIGN[6:]):
            fl = Flow(g, T.CARD, gap=T.px(4), pady=T.px(2))
            fl.pack(fill="x", padx=T.px(10), pady=T.px(1))
            for how, text in part:
                q = ttk.Button(fl.group(), text=text, style="Small.TButton", width=0, command=lambda h=how: self.arrange(h))
                q.pack(side="left")
        fl = Flow(g, T.CARD, gap=T.px(4), pady=T.px(2))
        fl.pack(fill="x", padx=T.px(10), pady=(T.px(6), 0))
        q = ttk.Button(fl.group(), text="全部放大到撐滿整張寬", style="Small.TButton", width=0, command=lambda: self.arrange("fill"))
        q.pack(side="left")
        Tooltip(q, "換了整張的寬之後按一下：框和間隔一起放大（縮小），字的大小不變")
        self.hint = tk.Label(b, text="", bg=T.CARD, fg=T.MUTED, font=T.font(9), justify="left", anchor="w")
        self.hint.bind("<Configure>", lambda e: self.hint.configure(wraplength=max(e.width - 4, 80)))
        self.hint.pack(fill="x", padx=T.px(10), pady=(T.px(10), T.px(6)))

    def set_mode(self, mode):
        """照格子排 ↔ 自由擺。換成自由擺：框留在現在的位置、一樣大，從那裡開始拖。"""
        if mode == self.spec["mode"] or self._loading:
            return False
        if mode == "free" and self.spec["cells"] and not self._ready():
            return False
        self._step()
        if mode == "free":
            PS.loosen(self.spec, self.sheet)
        else:
            self.spec["mode"] = "grid"
        self.app.gui_settings["sheet_mode"] = mode
        ST.save_settings(self.app.gui_settings)
        self._mode_on()
        self._changed_list()
        return True

    def _mode_on(self):
        for m, t in self.tiles.items():
            on = m == self.spec["mode"]
            t.configure(highlightbackground=T.ACCENTS["2D"]["main"] if on else T.BORDER, highlightthickness=T.px(2) if on else 1)
            self.parts[m].pack(fill="x", before=self.hint) if on else self.parts[m].pack_forget()
        for w in self.high.winfo_children():
            w.pack(side="left") if self.free() else w.pack_forget()
        self.page_size.reflow()
        self.hint.configure(text="圖上：拖 = 搬，拉框的邊角 = 改大小，方向鍵一次 0.5 mm（Shift = 5 mm），點兩下 = 改這張，右鍵 = 其他（拿到最前面、複製…）。上下兩格的框貼在一起、X 軸又一樣：上面那格自動不寫 X。" if self.free()
                            else "圖上：拖一格到另一格上面 = 換位置，點兩下 = 改這張，右鍵 = 其他。想自己決定位置和大小 → 上面換成「自由擺」。")

    # -------- 每一格
    def _cells_tab(self, b):
        self._head(b, "每一格", "照格子排：從左到右、從上到下；(a)(b)(c) 照這個順序編")
        self.list = tk.Frame(b, bg=T.CARD)
        self.list.pack(fill="x", padx=T.px(10))

    def _cells(self):
        """一格一張小卡。"""
        for w in self.list.winfo_children():
            w.destroy()
        self.fields = [f for f in self.fields if not getattr(f, "_each", False)]
        start, self.cards = len(self.fields), []
        n, free = len(self.spec["cells"]), self.free()
        if not n:
            tk.Label(self.list, text="還沒有圖：上面按「＋ 放圖進來」", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(anchor="w")
        for k, c in enumerate(self.spec["cells"]):
            f = tk.Frame(self.list, bg=T.CARD, highlightthickness=1, highlightbackground=T.BORDER)
            f.pack(fill="x", pady=T.px(3))
            top = tk.Frame(f, bg=T.CARD)
            top.pack(fill="x", padx=T.px(6), pady=(T.px(4), 0))
            for text, tip, fn, ok in (("✕", "從這張拼圖拿掉（圖板上的那張還在）", lambda i=k: self.drop(i), True), ("↓", "編號往後一個", lambda i=k: self.move(i, 1), k < n - 1), ("↑", "編號往前一個", lambda i=k: self.move(i, -1), k > 0)):
                b = ttk.Button(top, text=text, style="Small.TButton", width=2, command=fn, state="normal" if ok else "disabled")
                b.pack(side="right", padx=(T.px(3), 0))
                Tooltip(b, tip)
            tag = tk.Label(top, text="", bg=T.CARD, fg=T.TEXT, font=T.font(10, "bold"), anchor="w")
            tag.pack(side="left")
            name = tk.Label(top, text=PS.title_of(c), bg=T.CARD, fg=T.TEXT, font=T.font(10), anchor="w")
            name.pack(side="left", fill="x", expand=True, padx=T.px(5))
            for w in (f, top, tag, name):
                w.bind("<Button-1>", lambda e, i=k: self.pick(i))
            at, more = ("cells", k), []
            if free:
                tip = "框（座標軸那個框，照片就是照片）離整張左邊、上面多遠，多寬、多高"
                self._row(f, *[self.num(t, (*at, "box", j), "", tip, width=5) for j, t in enumerate(("左", "上"))],
                          *[self.num(t, (*at, "box", j), "cm" if j == (2 if c["image"] else 3) else "", tip, width=5) for j, t in ((2, "寬"), (3, "高")) if j == 2 or not c["image"]])
            else:
                more += [self.num("佔", (*at, "cs"), "欄", "這一格左右佔幾欄", width=3), self.num("", (*at, "rs"), "列", "這一格上下佔幾列", width=3)]
                if not c["image"]:
                    more += [self.num("框的高 ÷ 寬", (*at, "aspect"), "", "空白 = 填滿這一格；1 = 正方形", width=5, auto=True)]
            more += [self.check("編號", (*at, "letter"), "不勾：這一格沒有 (a)(b)(c)，後面的接著編（例如放在別格裡面的小圖）")]
            if free:
                more += [self.check("墊白底", (*at, "back"), "疊在別格上面的時候，連外面的刻度數字一起墊白色，才看得清楚")]
            self._row(f, *more)
            if c["image"]:
                tip = "從那一邊裁掉幾 %"
                self._row(f, *[self.num(("裁掉 " if j == 0 else "") + side, (*at, "crop", j), "%" if j == 3 else "", tip, width=4) for j, side in enumerate("左上右下")])
                self._row(f, self.num("倍率：1 像素 =", (*at, "um"), "μm", "放比例尺的時候量的；空白 = 還沒量", width=8, auto=True))
            else:
                self._row(f, lambda g, i=k: self._edit_btn(g, i))
            self.cards.append((f, tag))
        for fn in self.fields[start:]:
            fn._each = True
        self._mark_card()

    def _edit_btn(self, g, k):
        b = ttk.Button(g, text="改這張…", style="Small.TButton", width=0, command=lambda: self.edit(k))
        b.pack(side="left", padx=(0, T.px(5)))
        Tooltip(b, "軸的名稱和範圍、每條線、圖例、色圖…只改這張拼圖裡的，圖板上原本那張不變（在圖上點兩下也可以）")
        b = ttk.Button(g, text="換成現在這張圖", style="Small.TButton", width=0, command=lambda: self.add_now(k))
        b.pack(side="left", padx=(0, T.px(5)))
        Tooltip(b, "這一格的位置、大小留著，內容換成主畫面現在這張圖")
        if self.spec["cells"][k]["spec"]:
            b = ttk.Button(g, text="跟圖板一樣", style="Small.TButton", width=0, command=lambda: self.follow(k))
            b.pack(side="left")
            Tooltip(b, "不要在這裡另外改的，回到圖板上那張的樣子")

    # -------- 標註
    def _marks_tab(self, b):
        self._head(b, "標註", "文字、箭頭、比例尺…：上面那排選一個，在圖上點或拖。放在哪一格上面，就跟著那一格走")
        self.mark_rows = tk.Frame(b, bg=T.CARD)
        self.mark_rows.pack(fill="x", padx=T.px(10))
        self.mark_box = tk.Frame(b, bg=T.CARD)
        self.mark_box.pack(fill="x", pady=(T.px(8), 0))

    def _mark_list(self):
        """一個標註一列，點了就選到；下面改選到的那個。"""
        for w in self.mark_rows.winfo_children():
            w.destroy()
        on = {i for w, i in self.sel if w == "mark"}
        if not self.spec["marks"]:
            tk.Label(self.mark_rows, text="還沒有：上面那排「文字、箭頭…」選一個，在圖上點或拖。", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(anchor="w")
        for m in self.spec["marks"]:
            bg = T.CHIP if m["id"] in on else T.CARD
            f = tk.Frame(self.mark_rows, bg=bg, cursor="hand2")
            f.pack(fill="x", pady=T.px(1))
            k = self.index(m["on"]) if m["on"] else None
            lab = tk.Label(f, text=PM.name_of(m), bg=bg, fg=T.TEXT, font=T.font(10), anchor="w")
            lab.pack(side="left", padx=T.px(6), pady=T.px(2))
            at = tk.Label(f, text=f"跟著 {PS.title_of(self.spec['cells'][k])}" if k is not None else "整張", bg=bg, fg=T.MUTED, font=T.font(9))
            at.pack(side="right", padx=T.px(6))
            for w in (f, lab, at):
                w.bind("<Button-1>", lambda e, i=m["id"]: self.select(("mark", i)))
        self._mark_edit()

    def _mark_edit(self):
        """選到的那個標註可以改什麼。"""
        self._bar_words = None
        for w in self.mark_box.winfo_children():
            w.destroy()
        self.fields = [f for f in self.fields if not getattr(f, "_mine", False)]
        got = [i for w, i in self.sel if w == "mark"]
        if len(got) != 1:
            return
        k = next(k for k, m in enumerate(self.spec["marks"]) if m["id"] == got[0])
        m, at, start, b = self.spec["marks"][k], ("marks", k), len(self.fields), self.mark_box
        kind = m["kind"]
        self._head(b, f"選到的{PM.KINDS[kind]}")
        if kind in ("text", "num"):
            f = tk.Frame(b, bg=T.CARD)
            f.pack(fill="x", padx=T.px(10), pady=T.px(3))
            self._lab(f, "字")
            t = tk.Text(f, width=28, height=2 if kind == "text" else 1, font=T.font(10), relief="flat", highlightthickness=1, highlightbackground=T.BORDER, bg=T.CARD, fg=T.TEXT, insertbackground=T.TEXT, wrap="none")
            t.pack(side="left", fill="x", expand=True)
            Tooltip(t, "Ic、dV/dI、B⊥ 會自動變斜體、下標；也可以自己寫 $…$ 數學式。Enter 換行")
            t._typed = lambda: None if self._busy else self._set((*at, "text"), t.get("1.0", "end-1c"))
            t.bind("<KeyRelease>", lambda e: t._typed())

            def fill():
                s = self._get((*at, "text")) or ""
                if t.get("1.0", "end-1c") != s:
                    t.delete("1.0", "end")
                    t.insert("1.0", s)
            self.fields.append(fill)
            self.words = t
        if kind == "bar":
            f = tk.Frame(b, bg=T.CARD)
            f.pack(fill="x", padx=T.px(10), pady=T.px(3))
            self.num("長", (*at, "um"), "μm", "比例尺代表多長；圖上的長度照照片的倍率算", width=8)(f)
            self.text("字", (*at, "text"), lambda: PM.length(self._get((*at, "um")) or 10.0), "空白 = 自動寫長度", width=12)(f)
            self._bar_words = self.fields[-1]                     # 改了長度，自動寫的字跟著
        if kind in ("text", "num", "bar"):
            self._row(b, self.num("大小", (*at, "size"), "pt", "空白 = 和軸名稱一樣", width=5, auto=True), self.check("粗體", (*at, "bold")), *([self.num("轉", (*at, "turn"), "度", "逆時針；負的 = 順時針", width=5)] if kind == "text" else []))
        if kind not in ("text", "num"):
            self._row(b, self.num("線粗", (*at, "lw"), "pt", "空白 = 自動", width=5, auto=True), *([self.check("虛線", (*at, "dash"))] if kind != "bar" else []), *([self.check("兩頭都有箭頭", (*at, "both"))] if kind == "arrow" else []))
        f = self._row(b)
        self._lab(f, "顏色")
        for name, val in (("自動", ""), ("黑", "black"), ("白", "white"), ("紅", "#d62728"), ("藍", "#1f5fae")):
            q = tk.Label(f, text=name, bg=val or T.CARD, fg="white" if val not in ("", "white") else "black" if val else T.TEXT, font=T.font(9), padx=T.px(8), pady=T.px(2), cursor="hand2", highlightthickness=1, highlightbackground=T.BORDER)
            q.pack(side="left", padx=(0, T.px(3)))
            q.bind("<Button-1>", lambda e, v=val: self._set((*at, "color"), v))
        q = ttk.Button(f, text="其他…", style="Small.TButton", width=0, command=lambda: self._mark_colour(k))
        q.pack(side="left")
        if kind in ("box", "oval"):
            self._row(b, self.choice("裡面", (*at, "fill"), [("透明", ""), ("白色", "white"), ("淡灰", "#eeeeee"), ("淡黃", "#fff3bf")], "塗滿會蓋住下面的東西", width=6))
        fl = Flow(b, T.CARD, gap=T.px(4), pady=T.px(2))
        fl.pack(fill="x", padx=T.px(10), pady=(T.px(6), T.px(8)))
        for text, fn in (("複製一份", self.double), ("拿掉", self.remove)):
            ttk.Button(fl.group(), text=text, style="Small.TButton", width=0, command=fn).pack(side="left")
        for fn in self.fields[start:]:
            fn._mine = True
        self._busy = True
        try:
            for fn in self.fields[start:]:
                fn()
        finally:
            self._busy = False

    def _mark_colour(self, k):
        got = colorchooser.askcolor(color=self.spec["marks"][k]["color"] or "black", title="標註的顏色", parent=self.win)
        if got and got[1]:
            self._set(("marks", k, "color"), got[1])

    def _marks_changed(self):
        self._mark_list()
        self._later(1)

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
            self._mark_list()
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
        m = self.add_menu
        m.delete(0, "end")
        m.add_command(label="現在畫面上這張圖", command=self.add_now)
        m.add_command(label="照片…（光學影像、示意圖）", command=self.add_photo)
        m.add_separator()
        got = board(self.folder)
        for e in got[:40]:
            m.add_command(label=f"{e['name']}　{e['analysis']}", command=lambda n=e["name"]: self.add(name=n))
        if not got:
            m.add_command(label="（論文圖板上還沒有圖）", state="disabled")

    def _new_cell(self, name="", image="", kid=None):
        if len(self.spec["cells"]) >= PS.MOST:
            self.app.status(f"一張最多拼 {PS.MOST} 格", "warn")
            return False
        self._step()
        self.spec["cells"].append({"name": name, "image": image})
        self.spec = PS.sheet_of(self.spec)
        cid = self.spec["cells"][-1]["id"]
        self.sel = [("cell", cid)]
        if kid is None:
            return self.load({cid})
        self.kids[cid] = kid
        self._changed_list()
        return True

    def add(self, name="", image=""):
        return self._new_cell(name, image)

    def add_now(self, k=None):
        """主畫面現在這張圖直接放進來（同時存進論文圖板，之後才能重新匯出）。k = 換掉第幾格的內容，位置、大小留著。"""
        from . import library_ui as LU
        app = self.app
        if app.result is None or not getattr(app, "last_items", None) or self._loading:
            app.status("主畫面還沒有圖：先畫好一張，再放進拼圖" if not self._loading else "還在讀圖，等一下再按", "warn")
            return False
        if k is None and len(self.spec["cells"]) >= PS.MOST:
            return self._new_cell()
        try:
            name = free_name(self.folder)
            spec = PU.recall(app)
            kid = PU.redraw(app, spec["keep"])                    # 畫面上放大看的範圍也照著
            spec["view"] = dict(kid.view)
            LU.save_paper_figure(app, name, spec, folder=self.folder, paper=kid)
        except Exception as e:
            return workbar._fail(app, "放進拼圖", e)
        kid.base = PF.spec_of(spec)
        app.status(f"已放進拼圖；同時存進論文圖板，名字是 {name}", "ok")
        PU.refresh_board(app)
        if k is None:
            return self._new_cell(name, kid=kid)
        self._step()
        c = self.spec["cells"][k]
        if self.child is not None and self.child.cid == c["id"]:
            self.child.win.destroy()
        c["name"], c["spec"] = name, None
        self.kids[c["id"]] = kid
        self._changed_list()
        return True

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
        self.sel = [("cell", self.spec["cells"][k]["id"])]
        return self.remove()

    def move(self, k, by):
        cells = self.spec["cells"]
        if not 0 <= k + by < len(cells):
            return False
        self._step()
        cells[k], cells[k + by] = cells[k + by], cells[k]
        self.sel = [("cell", cells[k + by]["id"])]
        self._changed_list()
        return True

    def follow(self, k):
        self._step()
        c = self.spec["cells"][k]
        if self.child is not None and self.child.cid == c["id"]:      # 正在改的就是這一格：關掉，不要又把改過的蓋回來
            self.child.win.destroy()
        c["spec"], c["aspect"] = None, 0.0
        self.kids.pop(c["id"], None)                              # 放哪幾張子圖可能不一樣：重讀
        return self.load({c["id"]})

    def _changed_list(self):
        self._still()
        self._cells()
        self._mark_list()
        self._fill()
        self._later(1)

    def _moved(self):
        """只有位置、大小變了。"""
        self._fill()
        self._later(1)

    # -------- 圖說
    def _words_tab(self, b):
        self._head(b, "圖說的草稿", "照圖上真的有的寫：軸、溫度、磁場、比例尺、軸有沒有打斷、自己拿掉過幾點。不寫物理結論")
        f = self._row(b)
        v = tk.StringVar(self.win)
        for text, val in (("英文", "en"), ("中文", "zh")):
            tk.Radiobutton(f, text=text, value=val, variable=v, bg=T.CARD, fg=T.TEXT, selectcolor=T.CARD, activebackground=T.CARD, font=T.font(9), bd=0, highlightthickness=0, command=lambda: self.write_words(v.get())).pack(side="left")
        self.fields.append(lambda: v.set(self.spec["caption_lang"]))
        f = tk.Frame(b, bg=T.CARD)
        f.pack(fill="x", padx=T.px(10), pady=T.px(4))
        t = self.caption = tk.Text(f, width=30, height=16, font=T.font(10), relief="flat", highlightthickness=1, highlightbackground=T.BORDER, bg=T.CARD, fg=T.TEXT, insertbackground=T.TEXT, wrap="word", padx=T.px(6), pady=T.px(6), spacing2=T.px(2))
        sb = ttk.Scrollbar(f, orient="vertical", command=t.yview)
        t.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        t.pack(side="left", fill="x", expand=True)
        t.tag_configure("todo", background=T.GOLD, foreground="black")
        t.bind("<KeyRelease>", lambda e: self._typed_words())
        self.todo = self._lab(self._row(b), "")
        fl = Flow(b, T.CARD, gap=T.px(4), pady=T.px(2))
        fl.pack(fill="x", padx=T.px(10), pady=(T.px(2), T.px(8)))
        for text, fn, tip in (("照現在的圖重新寫", self.write_words, "自己改過的會換掉（Ctrl+Z 回得來）"), ("⧉ 複製", self.copy_words, "複製圖說的文字，貼進 Word、LaTeX")):
            q = ttk.Button(fl.group(), text=text, style="Small.TButton", width=0, command=fn)
            q.pack(side="left")
            Tooltip(q, tip)
        self.nb.bind("<<NotebookTabChanged>>", lambda e: self._show_words() if self.nb.select() == str(self.tabs["words"]) else None, add="+")

    def draft_words(self, lang=None):
        """照現在的圖寫一份。"""
        from . import papercaption as PC
        parts = []
        for k, c in enumerate(self.spec["cells"][:len(self.sheet.specs)] if self.sheet.page is not None else ()):
            parts.append((self.sheet.tags(k), self.sheet.kids[k], self.sheet.specs[k], [m for m in self.spec["marks"] if m["on"] == c["id"]]))
        return PC.draft(parts, lang or self.spec["caption_lang"])

    def _show_words(self):
        """自己改過的 → 那一份；沒有 → 照現在的圖寫的。"""
        from . import papercaption as PC
        if self.nb.select() != str(self.tabs["words"]):          # 沒在看就不用寫
            return
        s = self.spec["caption"] or self.draft_words()
        t = self.caption
        if t.get("1.0", "end-1c") != s:
            t.delete("1.0", "end")
            t.insert("1.0", s)
        self._mark_todo(PC.blanks(s))

    def _mark_todo(self, n):
        t = self.caption
        t.tag_remove("todo", "1.0", "end")
        at = "1.0"
        while True:
            a = t.search("〔", at, "end")
            b = t.search("〕", a, "end") if a else ""
            if not a or not b:
                break
            at = f"{b}+1c"
            t.tag_add("todo", a, at)
        self.todo.configure(text=f"還有 {n} 個〔…〕要你自己補（軟體不知道的）" if n else "" if not t.get("1.0", "end-1c") else "✓ 沒有要補的了")

    def _typed_words(self):
        from . import papercaption as PC
        s = self.caption.get("1.0", "end-1c")
        if s != (self.spec["caption"] or self.draft_words()):
            self._mark()
            self.spec["caption"] = s
            self._keep()
        self._mark_todo(PC.blanks(s))

    def write_words(self, lang=None):
        self._step()
        self.spec["caption"], self.spec["caption_lang"] = "", lang or self.spec["caption_lang"]
        self._show_words()
        self._keep()
        return self.caption.get("1.0", "end-1c")

    def copy_words(self):
        s = self.spec["caption"] or self.draft_words()
        self.win.clipboard_clear()
        self.win.clipboard_append(s)
        self.app.status("已複製圖說", "ok")
        return s

    # -------- 選到了：右邊跟著
    def _picked_new(self):
        self._mark_card()
        self._mark_list()
        if not self.sel:
            return
        what, i = self.sel[0]
        page, now = self.tabs["cells" if what == "cell" else "marks"], self.nb.select()
        if len(self.cells_on()) > 1 and self.free():
            page = self.tabs["page"]                              # 選了好幾格：對齊的按鈕在「版面」
        elif now == str(self.tabs["style"]) or what == "cell" and self.free() and now == str(self.tabs["page"]):
            page = None                                           # 正在排、正在改字型：不要一直跳走
        if page is None:
            return
        self.nb.select(page)
        if page is self.tabs["page"]:
            return
        if what == "cell" and self.index(i) < len(self.cards):
            self.win.update_idletasks()
            f = self.cards[self.index(i)][0]
            page.canvas.yview_moveto(max(f.winfo_rooty() - page.body.winfo_rooty() - T.px(60), 0) / max(page.body.winfo_height(), 1))

    def _mark_card(self):
        on = set(self.cells_on())
        for k, (f, _t) in enumerate(self.cards):
            f.configure(highlightbackground=T.ACCENTS["2D"]["main"] if k in on else T.BORDER)

    # -------- 改其中一張
    def edit(self, k):
        c = self.spec["cells"][k]
        if self.at_cell != k:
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
            self._empty()
            return False
        try:
            self.sheet.kids = [self.kids[c["id"]] for c in cells]
            self.sheet.apply(self.spec)
            dpi = self._dpi(self.spec["w"] / 2.54, self.sheet.H / 2.54)
            self._put(self.sheet.preview(dpi), dpi)
        except Exception as e:
            _swallowed()
            self.say.configure(text=f"這個設定畫不出來：{e}", fg=T.ACCENTS["1D"]["dark"])
            return False
        for k, (_f, tag) in enumerate(self.cards):
            tag.configure(text=self.sheet.letters(k) or "－")
        self._numbers()
        if self._bar_words:
            self._busy = True
            self._bar_words()
            self._busy = False
        self._show_words()
        self._outline()
        self._verdict(self.sheet.size_cm(), self.sheet.problems())
        self._apart_btn(bool(self.sheet.tangled) and (self.free() or any(c[0] == "mark" for c in self.sheet.tangled)))
        self._keep()
        if self.child is not None:
            self.child.sync()
        self.took = time.time() - t
        return True

    def _apart_btn(self, on):
        if on and not self.apart_btn.winfo_manager():
            self.apart_btn.pack(side="left", padx=(T.px(8), 0), before=self.say)
        elif not on and self.apart_btn.winfo_manager():
            self.apart_btn.pack_forget()

    def pull_apart(self):
        """一鍵挪開疊到的（v2.199.0）。"""
        from . import paperapart as PA
        if not self._ready() or not self.sheet.tangled:
            return False
        was = {c["id"]: list(c["box"] or ()) for c in self.spec["cells"]}
        spots = {m["id"]: (m["on"], m["x"], m["y"]) for m in self.spec["marks"]}
        new = PA.untangle(self.sheet, self.spec)
        left = [c[3] for c in self.sheet._clash()]
        n = sum(list(c["box"] or ()) != was[c["id"]] for c in new["cells"]) + sum((m["on"], m["x"], m["y"]) != spots[m["id"]] for m in new["marks"])
        self._step()
        self.spec = new
        self._changed_list()
        self.app.status((f"挪開了 {n} 個" if n else "沒有地方可以挪") + (f"；還疊到：{'；'.join(left[:2])}。拉大整張或縮小那一格" if left else "（↺ 復原可以回到原本的位置）"), "warn" if left else "ok")
        return not left

    def _numbers(self):
        """自由擺：排的時候改到的位置（剛加進來的、照片的高）寫回右邊的格子。正在打字的那一格不動。"""
        if not self.free():
            return
        try:
            now = self.win.focus_get()
        except (KeyError, tk.TclError):                           # 焦點在下拉選單裡
            now = None
        if not (isinstance(now, ttk.Entry) and now.winfo_toplevel() is self.win):
            self._busy = True
            try:
                for fn in self.fields:
                    if getattr(fn, "_each", False):
                        fn()
            finally:
                self._busy = False

    def _empty(self):
        """還沒有圖：左邊直接放三個按鈕。"""
        cv = self.cv
        cv.delete("all")
        self._img = None
        x, y = max(cv.winfo_width(), 200) // 2, max(cv.winfo_height(), 160) // 2
        cv.configure(scrollregion=(0, 0, 2 * x, 2 * y))
        f = tk.Frame(cv, bg=T.SUBTLE)
        tk.Label(f, text="把圖放進來，拼成一張 (a)(b)(c)", bg=T.SUBTLE, fg=T.TEXT, font=T.font(12, "bold")).pack(pady=(0, T.px(10)))
        for text, fn, style in (("現在畫面上這張圖", self.add_now, "Accent.TButton"), ("論文圖板上的圖 ▾", lambda: self.add_menu.tk_popup(f.winfo_rootx(), f.winfo_rooty() + f.winfo_height()), "Small.TButton"), ("照片…", self.add_photo, "Small.TButton")):
            ttk.Button(f, text=text, style=style, command=fn).pack(fill="x", pady=T.px(3))
        cv.create_window(x, y, window=f, anchor="center", tags="empty")
        self.say.configure(text="主畫面換一張圖，再按一次「現在畫面上這張圖」，就一格一格加進來", fg=T.MUTED)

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
        self._mode_on()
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

    def _slide(self):
        return dict(title=self.name, write=self._write, width_cm=self.sheet.size_cm()[0], about=False)      # 好幾張拼的：沒有「這張圖的結果」

    def save(self, path=None):
        if not self._ready():
            return None
        if path is None:
            path = filedialog.asksaveasfilename(parent=self.win, title="存拼圖", initialdir=self.app._fig_dir(), initialfile=self.name + ".pdf", defaultextension=".pdf", filetypes=PU.TYPES)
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
def open_sheet(app, name, sheet, folder=None):
    w, at = app.__dict__.get("_sheet_win"), None
    if w is not None and w.alive():
        if w.name == name and (folder is None or folder == w.folder):
            w.win.lift()
            return w
        at = w.win.geometry()
        w.close()
    app._sheet_win = SheetWindow(app, name, sheet, folder=folder, at=at)
    return app._sheet_win


def home(app):
    """最上面的「◫ 拼圖」：開著就拿到前面；不然打開上次改的那張；都沒有 → 開一張空的。"""
    from . import library_ui as LU
    w = app.__dict__.get("_sheet_win")
    if w is not None and w.alive():
        w.win.deiconify()
        w.win.lift()
        return w
    folder = LU.paper_dir(app)
    if not folder:
        app.status("先開一個資料庫，再拼圖", "info")
        return None
    have = [e for e in PS.sheets(folder) if PS.read(e["sheet"])]
    if have:
        e = max(have, key=lambda e: e["t"])
        return open_sheet(app, e["name"], PS.read(e["sheet"]), folder=folder)
    return blank(app, folder)


def blank(app, folder):
    """空的一張（放了東西才會存成檔案）。"""
    n = 1
    while taken(folder, f"拼圖{n}"):
        n += 1
    return open_sheet(app, f"拼圖{n}", _fresh(app, ()), folder=folder)


def _fresh(app, names):
    n = len(names)
    st = PF.spec_of(app.gui_settings.get("paper_style"))
    return PS.sheet_of({"cols": 1 if n == 1 else 3 if n in (3, 6) else 2, "mode": app.gui_settings.get("sheet_mode") or "grid", "style": {k: st[k] for k in PS.COMMON}, "cells": [{"name": x} for x in names]})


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
    return open_sheet(app, name, _fresh(app, names), folder=folder)


def free_name(folder):
    from ..core.library import next_name
    return next_name(folder)


def taken(folder, name):
    from ..core.library import RESULT_EXT
    return any(os.path.exists(os.path.join(folder, name + x)) for x in (PS.SHEET_EXT, RESULT_EXT, ".png", ".pdf"))
