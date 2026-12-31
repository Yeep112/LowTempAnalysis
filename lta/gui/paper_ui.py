"""「論文圖」視窗（v2.194.0，使用者 2026-12-29）：左邊看到的就是存出來的樣子，右邊每一樣都能改。

圖怎麼打扮在 paperfig.py；這裡只管視窗、把現在的分析在背景另外畫一張（redraw）、存檔、記住設定。
  · 樣式（字型、大小、框線…）跟著人走：gui_settings["paper_style"]（現在用的）、["paper_styles"]（自己取名字存的）。
  · 只屬於這一張的（放哪幾張子圖、範圍、每條線）記在這台電腦的 paper_figs.json，不進設定包、不進錯誤記錄；存圖時寫進結果檔的 paper 欄位。
"""
from __future__ import annotations

import json
import os
import time
import tkinter as tk
from tkinter import colorchooser, filedialog, simpledialog, ttk

import numpy as np

from ..core import paths as P, tmpfiles as TMP
from ..core.quiet import swallowed as _swallowed
from . import darkfig as DF, paperfig as PF, style as ST, theme as T, workbar
from .widgets import Flow, ScrollFrame, Tooltip

MOST = 60                                                       # 記幾張圖的設定
TYPES = [("PDF（向量，投稿用）", "*.pdf"), ("PNG", "*.png"), ("SVG（向量，Illustrator 可以改）", "*.svg"), ("TIFF", "*.tif")]


# ---------------------------------------------------------------- 背景另外畫一張、記設定
def redraw(app, keep=None, view=None):
    """現在這張圖另外畫一張（畫面上改過的名稱、藏起來的線、範圍都照舊）→ paperfig.Paper。
    view：存檔時記的「畫面上放大看的範圍」（重新匯出、拼圖用）；沒給 = 照現在的畫面。"""
    from . import kinkmark, panels as PN, postproc
    fig = workbar.offscreen(app, again=True)
    a, items = app.current[app.category], list(app.last_items)
    fig._lta_speaking = True                                     # 圖上的字由 paperfig 換英文，不要在畫的時候再換一次
    was, home = app.fig, getattr(app, "_home_limits", None)
    app.fig = fig
    try:
        postproc.apply(app, a, items, app.result, fig=fig)
        kinkmark.apply(app, a, items, app.result, fig=fig, drags=False)
        app._apply_labels(a, items)
    except Exception:
        _swallowed()
    finally:
        app.fig = was
        app._home_limits = home
    seen, news = {}, app._label_axes(fig)
    for k, (one, new) in enumerate(zip(app._label_axes(was), news)):      # 畫面上放大看的範圍也照著
        if one.get_visible() and getattr(one, "name", "") != "3d" and one.get_xscale() == new.get_xscale() and one.get_yscale() == new.get_yscale():
            now = (one.get_xlim(), one.get_ylim())
            if view is None:
                new.set_xlim(now[0])
                new.set_ylim(now[1])
                if home and one in home and now != tuple(map(tuple, home[one])):      # 自己放大的才記（單位、資料變了，自動的範圍要重算）
                    seen[str(k)] = [float(x) for x in (*now[0], *now[1])]
    for k, v in (view or {}).items():
        if int(k) < len(news) and getattr(news[int(k)], "name", "") != "3d":
            news[int(k)].set_xlim(v[:2])
            news[int(k)].set_ylim(v[2:])
    if T.DARK:
        fig._lta_paper_light = DF.light_export(fig, force=True)
        fig._lta_paper_light.__enter__()
    if keep is None:
        keep = [k for k, g in enumerate(PN.groups(was)) if g["main"].get_visible()]
    paper = PF.Paper(fig, keep)
    default = next((q.default for q in getattr(a, "params", ()) if q.key == "cmap"), None)
    paper.own_cmap = default is None or any(m.get_cmap().name != default for m in paper.maps())
    paper.view = dict(view) if view else seen
    from . import papercaption as PC
    paper.facts = PC.facts(app)
    return paper


def key_of(app):
    a = app.current[app.category]
    runs = sorted(int(it.run_id) for it in (getattr(app, "last_items", None) or []))
    db = os.path.basename(app.db.path) if getattr(app, "db", None) else ""
    return f"{db}|{a.name}|{','.join(map(str, runs))}"


def _file():
    return os.path.join(P.user_dir(), "paper_figs.json")


def _load_figs():
    try:
        with open(_file(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _new_cmap(gui):
    """v2.197.0：以前的「照畫面上的」是預設值，不是自己選的 → 換成新的預設「自動」。只做一次，之後自己選的不動。"""
    if gui.get("paper_cmap_v2197"):
        return
    gui["paper_cmap_v2197"] = True
    for st in [gui.get("paper_style"), *(gui.get("paper_styles") or {}).values()]:
        if isinstance(st, dict) and st.get("cmap") == "":
            st["cmap"] = "auto"


def recall(app):
    """這張圖上次的設定 ＋ 現在用的樣式。"""
    _new_cmap(app.gui_settings)
    got = _load_figs().get(key_of(app))
    base = dict(app.gui_settings.get("paper_style") or {})
    return PF.spec_of({**base, **(got if isinstance(got, dict) else {})})


def remember(app, spec, key=None):
    """樣式記在設定裡；這一張的（和它的形狀、大小）記在 paper_figs.json。"""
    app.gui_settings["paper_style"] = PF.style_only(spec)
    ST.save_settings(app.gui_settings)
    figs = _load_figs()
    key = key or key_of(app)
    figs.pop(key, None)
    figs[key] = {**{k: spec[k] for k in PF.FIGURE}, **{k: spec[k] for k in ("w", "h", "aspect", "arrange", "join", "ratios", "letter_start")}}
    while len(figs) > MOST:
        figs.pop(next(iter(figs)))
    try:
        with open(_file() + ".tmp", "w", encoding="utf-8") as f:
            json.dump(figs, f, ensure_ascii=False, indent=0)
        os.replace(_file() + ".tmp", _file())
    except OSError:
        _swallowed()


SIZE = ("w", "h", "aspect", "arrange", "ratios", "letter_start")      # 換樣式不動這張的形狀


def style_names(app):
    return ["期刊（預設）"] + sorted(app.gui_settings.get("paper_styles") or {})


def style_named(app, name):
    """樣式的內容；沒有這個名字 → None。"""
    got = (app.gui_settings.get("paper_styles") or {}).get(name)
    return got if isinstance(got, dict) else {} if name == "期刊（預設）" else None


def restyled(spec, style):
    """換成這組樣式：形狀、只屬於這張的（範圍、每條線、名稱…）不動。"""
    return PF.spec_of({**(style or {}), **{k: spec[k] for k in (*PF.FIGURE, *SIZE)}})


def refresh_board(app):
    """論文圖板開著：重新列。"""
    w = getattr(app, "_library_win", None)
    try:
        if w is not None and w.win.winfo_exists():
            w.refresh()
    except tk.TclError:
        _swallowed()


def save_as(app, paths, spec, paper=None):
    """照 spec 把現在這張圖存成檔案（論文圖板、測試用）。回傳說明。"""
    spec = PF.spec_of(spec)
    paper = paper or redraw(app, spec["keep"], spec["view"])
    paper.apply(spec)
    spec["view"] = dict(getattr(paper, "view", None) or {})
    how = ""
    for p in paths:
        how = paper.save(p)
        app.__dict__.setdefault("_paper_saved", {})[os.path.basename(p)] = spec
    return how


def slide_now(app, spec, key, path, keep):
    """簡報籃的一頁照同一組論文圖樣式換成現在的圖：存成 path，圖上的線交給 keep → 那一項的標題和資料。
    key：那一頁原本是哪一張圖（key_of）。換成另一張圖時，只屬於原本那張的（軸的名稱和範圍、每條線）不能帶過去；放大看的範圍照現在的畫面。"""
    from . import basket_ui as BK
    from ..core import htmlfig as HF
    mine = spec if key == key_of(app) else _load_figs().get(key_of(app))
    spec = PF.spec_of({**PF.style_only(PF.spec_of(spec)), **{k: v for k, v in (mine if isinstance(mine, dict) else {}).items() if k in PF.FIGURE and k != "view"}})
    paper = redraw(app, spec["keep"])
    paper.apply(spec)
    paper.save(path, BK.dpi_for(paper.size_cm()[0]))
    data = None
    try:
        with PF.paper_rc(paper.spec):
            data = keep(HF.figure_spec(paper.fig))
    except Exception:                                       # 讀不出來：HTML 裡只有圖片
        _swallowed()
    return dict(title=app.current[app.category].title(app.probe), named=True, data=data, paper=json.loads(json.dumps(spec)), paper_key=key_of(app))


def spec_for(app, files):
    """這幾個檔是論文圖存的 → 當時的設定（寫進結果檔）；不是 → None。"""
    got = getattr(app, "_paper_saved", None) or {}
    return next((got[os.path.basename(str(v))] for v in (files or {}).values() if os.path.basename(str(v)) in got), None)


def spec_in(path):
    """結果檔裡記的論文圖設定；沒有 → None。"""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f).get("paper")
        return PF.spec_of(d) if isinstance(d, dict) else None
    except (OSError, ValueError, AttributeError):
        return None


def open_window(app, spec=None):
    """「輸出 → 論文圖…」。已經開著就拿到前面。"""
    if not workbar._ready(app):
        return None
    w = getattr(app, "_paper_win", None)
    if w is None or not w.alive():
        w = app._paper_win = PaperWindow(app)
    w.win.deiconify()
    w.win.lift()
    w.load(spec)
    return w


def changed(app):
    """主畫面換了一張圖：視窗開著就跟著換。"""
    w = getattr(app, "_paper_win", None)
    if w is not None and w.alive() and not getattr(app, "_paper_hold", False):      # 論文圖板正在一張一張畫：不要跟著換
        w.follow()


BASKET_TIP = "這張圖現在的樣子放進簡報籃，和別的圖一起輸出成 PowerPoint、PDF 或 HTML 簡報"


def _num(text):
    try:
        v = float(str(text).replace("−", "-").strip())
        return v if v == v and abs(v) != float("inf") else None
    except ValueError:
        return None


# ---------------------------------------------------------------- 視窗
class Editor:
    """左邊看到的就是存出來的樣子、右邊一格一格改、可以復原：「論文圖」和「拼圖」（sheet_ui）共用的部分。
    自己要有：spec（設定）、_after_set()、_restore(文字)、_draw()、save()、_ready()、_write(檔案, dpi)。"""
    DEFAULT = PF.STYLE                                            # 必填的格子清空 → 回到這個

    def __init__(self, app, title, tabs, size=(1110, 760), side=430):
        self.app, self.spec = app, {}
        self._job = self._img = None
        self._busy, self._undo, self._redo, self._last = False, [], [], 0.0
        self.took = 0.0
        self.fields = []                                          # 換一份設定時全部重填
        win = self.win = tk.Toplevel(app.root)
        win.title(title)
        win.configure(bg=T.CARD)
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Destroy>", lambda e: self._gone() if e.widget is win else None, add="+")
        for seq, fn in (("<Control-z>", self.undo), ("<Control-y>", self.redo), ("<Control-s>", lambda: self.save())):
            win.bind(seq, lambda e, f=fn: (f(), "break")[1])
        self._bottom()
        self._top()
        mid = tk.PanedWindow(win, orient="horizontal", bg=T.BORDER, sashwidth=T.px(5), bd=0)
        mid.pack(fill="both", expand=True)
        left = tk.Frame(mid, bg=T.SUBTLE)
        self.cv = tk.Canvas(left, bg=T.SUBTLE, highlightthickness=0, width=T.px(560), height=T.px(480), cursor="hand2")
        self.sx, self.sy = ttk.Scrollbar(left, orient="horizontal", command=self.cv.xview), ttk.Scrollbar(left, orient="vertical", command=self.cv.yview)
        self.cv.configure(xscrollcommand=self.sx.set, yscrollcommand=self.sy.set)
        left.rowconfigure(0, weight=1)
        left.columnconfigure(0, weight=1)
        self.cv.grid(row=0, column=0, sticky="nsew")
        self.cv.bind("<Configure>", lambda e: self._later(120) if self.zoom.get() == "剛好放得下" and self._img is not None else None)
        self.cv.bind("<Button-1>", self._click)
        right = tk.Frame(mid, bg=T.CARD)
        self.nb = ttk.Notebook(right)
        self.nb.pack(fill="both", expand=True, padx=T.px(4), pady=T.px(4))
        self.tabs = {}
        for key, name, build in tabs:
            sf = ScrollFrame(self.nb, bg=T.CARD)
            self.nb.add(sf, text=name)
            self.tabs[key] = sf
            build(sf.body)
        mid.add(left, stretch="always", minsize=T.px(260))
        mid.add(right, stretch="never", minsize=T.px(330), width=T.px(side))
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        w, h = min(T.px(size[0]), int(sw * 0.92)), min(T.px(size[1]), int(sh * 0.86))
        win.minsize(min(T.px(640), w), min(T.px(420), h))
        win.geometry(f"{w}x{h}+{max((sw - w) // 2, 0)}+{max((sh - h) // 3, 0)}")

    def _gone(self):
        """視窗沒了：排好的重畫不要再跑。"""
        if self._job is not None:
            try:
                self.win.after_cancel(self._job)
            except tk.TclError:
                _swallowed()
            self._job = None

    def _zoom_say(self, bar):
        """下面那一排：預覽多大、這張有沒有問題。"""
        self.zoom = tk.StringVar(self.win, value="剛好放得下")
        z = ttk.Combobox(bar, textvariable=self.zoom, state="readonly", width=10, values=["剛好放得下", "真實大小", "放大 2 倍"])
        z.pack(side="left")
        z.bind("<<ComboboxSelected>>", lambda e: self._later(10))
        Tooltip(z, "只影響這裡看到的，不影響存出來的大小")
        self.say = tk.Label(bar, text="", bg=T.CARD, fg=T.MUTED, font=T.font(9), anchor="w", justify="left")
        self.say.pack(side="left", fill="x", expand=True, padx=T.px(8))
        self.say.bind("<Configure>", lambda e: self.say.configure(wraplength=max(e.width - 8, 80)))

    # -------- 一個一個欄位
    def alive(self):
        try:
            return bool(self.win.winfo_exists())
        except tk.TclError:
            return False

    def _get(self, path):
        d = self.spec
        for k in [k() if callable(k) else k for k in path]:
            d = (d[k] if k < len(d) else None) if isinstance(d, list) else (d or {}).get(k)
        return d

    def _set(self, path, value):
        """value None = 回到自動（拿掉）。"""
        path = [k() if callable(k) else k for k in path]
        if self._get(path) == value:
            return
        self._mark()
        d = self.spec
        for k in path[:-1]:
            d = d[k] if isinstance(d, list) else d.setdefault(k, {})
        if isinstance(d, list):
            d[path[-1]] = value or 0.0
        elif value is None and len(path) > 1:
            d.pop(path[-1], None)
        else:
            d[path[-1]] = value if value is not None else self.DEFAULT.get(path[-1])
        self._after_set()

    def _mark(self):
        """復原用：連續打字算同一步。"""
        now = time.time()
        if now - self._last > 0.9 or not self._undo:
            self._undo = self._undo[-49:] + [json.dumps(self.spec)]
            self._redo = []
        self._last = now

    def _row(self, body, *cells):
        """一列：放不下的自己換到下一行（視窗窄、字大都不會被切掉）。"""
        if not cells:
            f = tk.Frame(body, bg=T.CARD)
            f.pack(fill="x", padx=T.px(10), pady=T.px(3))
            return f
        fl = Flow(body, T.CARD, gap=T.px(4), pady=T.px(2))
        fl.pack(fill="x", padx=T.px(10), pady=T.px(1))
        for c in cells:
            c(fl.group())
        return fl

    def _head(self, body, text, tip=None):
        lab = tk.Label(body, text=text, bg=T.CARD, fg=T.TEXT, font=T.font(10, "bold"), anchor="w")
        lab.pack(fill="x", padx=T.px(10), pady=(T.px(10), T.px(2)))
        if tip:
            Tooltip(lab, tip)
        return lab

    def _lab(self, f, text, tip=None, fg=None):
        lab = tk.Label(f, text=text, bg=T.CARD, fg=fg or T.MUTED, font=T.font(9))
        lab.pack(side="left", padx=(0, T.px(4)))
        if tip:
            Tooltip(lab, tip)
        return lab

    def num(self, label, path, unit="", tip="", width=6, auto=False):
        """數字欄；auto：空白 = 自動。"""
        def build(f):
            self._lab(f, label, tip)
            v = tk.StringVar(self.win)
            e = ttk.Entry(f, textvariable=v, width=width)
            e.pack(side="left")
            if unit:
                self._lab(f, unit)
            tk.Frame(f, bg=T.CARD, width=T.px(8)).pack(side="left")
            if tip:
                Tooltip(e, tip)

            def fill():
                x = self._get(path)
                v.set("" if x is None or (auto and not x and (len(path) == 1 or path[0] in ("cells", "marks"))) else f"{round(x, 2) if 'box' in path else x:g}")

            def typed(*_a):
                if self._busy:
                    return
                s = v.get().strip()
                x = _num(s)
                if s and x is None:
                    return
                self._set(path, (0.0 if auto and len(path) == 1 else None) if not s else x)
            v.trace_add("write", typed)
            self.fields.append(fill)
            e._path = path
            return e
        return build

    def text(self, label, path, auto, tip="", width=22):
        """文字欄：先寫自動的，改了才算自己的；清空 = 回到自動。auto() 給自動的字。"""
        def build(f):
            self._lab(f, label, tip)
            v = tk.StringVar(self.win)
            e = ttk.Entry(f, textvariable=v, width=width)
            e.pack(side="left", fill="x", expand=True)
            if tip:
                Tooltip(e, tip)

            def fill():
                x = self._get(path)
                v.set(auto() if x is None or x == "" and path[0] == "marks" else x)

            def typed(*_a):
                if not self._busy:
                    s = v.get()
                    self._set(path, None if not s.strip() or s == auto() else s)
            v.trace_add("write", typed)
            self.fields.append(fill)
            e._path = path
            return e
        return build

    def choice(self, label, path, options, tip="", width=12, custom=False):
        """下拉：options = [(顯示, 值)]；custom：可以自己打。"""
        names = [n for n, _v in options]

        def build(f):
            self._lab(f, label, tip)
            v = tk.StringVar(self.win)
            cb = ttk.Combobox(f, textvariable=v, state="normal" if custom else "readonly", width=width, values=names)
            cb.pack(side="left", padx=(0, T.px(8)))
            if tip:
                Tooltip(cb, tip)

            def fill():
                x = self._get(path)
                x = PF.STYLE.get(path[-1], "") if x is None and len(path) == 1 else ("" if x is None else x)
                v.set(next((n for n, val in options if val == x), str(x)))

            def picked(_e=None):
                if not self._busy:
                    s = v.get()
                    x = next((val for n, val in options if n == s), s)
                    self._set(path, x if x != "" or len(path) == 1 else None)
            cb.bind("<<ComboboxSelected>>", picked)
            if custom:
                cb.bind("<Return>", picked)
                cb.bind("<FocusOut>", picked)
            self.fields.append(fill)
            cb._path = path
            return cb
        return build

    def check(self, label, path, tip="", flip=False):
        def build(f):
            v = tk.BooleanVar(self.win)
            c = ttk.Checkbutton(f, text=label, variable=v, command=lambda: self._set(path, (not v.get()) if flip else bool(v.get())))
            c.pack(side="left", padx=(0, T.px(10)))
            if tip:
                Tooltip(c, tip)
            self.fields.append(lambda: v.set(bool(self._get(path)) != flip))
            return c
        return build

    def _plain(self, f, label, path, width, tip):
        self._lab(f, label, tip)
        v = tk.StringVar(self.win)
        e = ttk.Entry(f, textvariable=v, width=width)
        e.pack(side="left", padx=(0, T.px(8)))
        Tooltip(e, tip)
        self.fields.append(lambda: v.set(self._get(path) or ""))
        v.trace_add("write", lambda *_a: None if self._busy else self._set(path, v.get().strip()))
        return e

    # -------- 預覽
    def _later(self, ms=None):
        if self._job is not None:
            self.win.after_cancel(self._job)
        self._job = self.win.after(ms if ms is not None else (220 if self.took < 0.5 else 450), self._draw)

    def _dpi(self, w, h):
        z = self.zoom.get()
        one = float(self.win.winfo_fpixels("1i"))
        if z == "真實大小":
            return one
        if z == "放大 2 倍":
            return 2 * one
        cw, ch = max(self.cv.winfo_width(), 200) - T.px(28), max(self.cv.winfo_height(), 160) - T.px(28)
        return min(max(min(cw / w, ch / h), 30), 3.2 * one)

    def _show(self, fig, spec):
        """把這張圖畫到左邊。"""
        w, h = fig.get_size_inches()
        was, dpi = fig.dpi, self._dpi(w, h)
        fig.set_dpi(dpi)
        try:
            with PF.paper_rc(spec):
                fig.set_facecolor("white")
                fig.canvas.draw()
                buf = np.array(fig.canvas.buffer_rgba())
        finally:
            fig.set_dpi(was)
        self._put(buf, dpi)

    def _put(self, buf, dpi):
        """影像（高 × 寬 × 3 或 4）放到左邊中間。"""
        ph, pw = buf.shape[:2]
        self._img = tk.PhotoImage(master=self.win, data=_ppm(buf), format="PPM")
        self.scale = dpi
        cw, ch = max(self.cv.winfo_width(), 1), max(self.cv.winfo_height(), 1)
        x, y = max((cw - pw) // 2, T.px(10)), max((ch - ph) // 2, T.px(10))
        self.at = (x, y)
        self.cv.delete("all")
        self.cv.create_rectangle(x - 1, y - 1, x + pw, y + ph, outline=T.BORDER)
        self.cv.create_image(x, y, image=self._img, anchor="nw")
        big = pw + 2 * x > cw + 1 or ph + 2 * y > ch + 1
        self.cv.configure(scrollregion=(0, 0, max(pw + 2 * x, cw), max(ph + 2 * y, ch)) if big else (0, 0, cw, ch))
        for bar, on, kw in ((self.sx, pw + 2 * x > cw + 1, dict(row=1, column=0, sticky="we")), (self.sy, ph + 2 * y > ch + 1, dict(row=0, column=1, sticky="ns"))):
            bar.grid(**kw) if on else bar.grid_remove()

    def _verdict(self, size, bad):
        self.say.configure(text=f"{size[0]:.1f} × {size[1]:.1f} cm　" + ("⚠ " + "；".join(bad) if bad else "✓ 沒有字被切掉或疊在一起"), fg=T.ACCENTS["1D"]["dark"] if bad else T.MUTED)

    def _where(self, e):
        """點在圖的哪裡（0–1，左下是原點）；還沒畫 → None。"""
        if self._img is None or not getattr(self, "at", None):
            return None
        return (self.cv.canvasx(e.x) - self.at[0]) / self._img.width(), 1 - (self.cv.canvasy(e.y) - self.at[1]) / self._img.height()

    def copy(self):
        if not self._ready():
            return False
        from . import clipboard
        tmp = TMP.mkdtemp(prefix="lta_clip_")
        try:
            png = os.path.join(tmp, "paper.png")
            self._write(png, 600)
            ok, msg = clipboard.copy_image(png)
        except Exception as e:
            TMP.remove(tmp)
            return workbar._fail(self.app, "複製", e)
        self.app.root.after(60000, lambda: TMP.remove(tmp))
        self.app.status(msg + ("：論文圖 → 到 PowerPoint / Word 按 Ctrl+V" if ok else ""), "ok" if ok else "error")
        return ok

    def to_basket(self):
        """加進簡報籃（v2.202.0）：和這裡看到的一樣；一頁的標題、備註到簡報籃裡改。"""
        if not self._ready():
            return None
        from . import basket_ui as BK
        try:
            e = BK.add_drawn(self.app, **self._slide())
        except Exception as err:
            return workbar._fail(self.app, "加進簡報籃", err) or None
        self.say.configure(text=f"✓ 已加進簡報籃（現在 {len(BK.load())} 張）：主畫面 ⬆ 輸出 → 「🧺 簡報籃」輸出 PowerPoint、PDF、HTML", fg=T.MUTED)
        return e

    # -------- 復原
    def undo(self):
        if not self._undo:
            return False
        self._redo.append(json.dumps(self.spec))
        return self._restore(self._undo.pop())

    def redo(self):
        if not self._redo:
            return False
        self._undo.append(json.dumps(self.spec))
        return self._restore(self._redo.pop())



class PaperWindow(Editor):
    """sheet、cid：「拼圖」裡的「改這張…」——改的是那一格，大小由拼圖決定，字型這些整張一起改。"""

    def __init__(self, app, sheet=None, cid=None):
        self.paper, self.key = None, None
        self.sheet, self.cid, self._told = sheet, cid, None
        super().__init__(app, "論文圖" if sheet is None else f"{sheet.name}：改 {next(c['name'] for c in sheet.spec['cells'] if c['id'] == cid)}", (("page", "版面", self._page), ("axes", "字和軸", self._axes_tab), ("lines", "線和點", self._lines_tab), ("legend", "圖例、色圖", self._legend_tab)))
        self.spec = PF.spec_of()
        Tooltip(self.cv, "點圖上的線、軸、圖例：右邊跳到可以改它的地方")
        if sheet is not None:
            self.win.transient(sheet.win)
            self.spec = sheet.part(cid)
            self._told = json.dumps(self.spec, sort_keys=True)
            self._rebuild()

    def sync(self):
        """拼圖那邊改了（換樣式、大小、復原）：這裡跟著。"""
        if self.paper is not self.sheet.kids.get(self.cid):
            return self.close() if self.cid not in {c["id"] for c in self.sheet.spec["cells"]} else self._rebuild(new=True)
        new = self.sheet.part(self.cid)
        text = json.dumps(new, sort_keys=True)
        if text != self._told and self._job is None:
            self.spec, self._told = new, text
            self._fill()
            self._later(10)

    def _gone(self):
        super()._gone()
        if self.sheet is not None and self.sheet.child is self:
            self.sheet.child = None
        if self.app.__dict__.get("_paper_win") is self:
            self.app._paper_win = None

    def close(self):
        if self.sheet is not None:
            if self._job is not None and self.alive():            # 剛打的字還沒畫：先畫好再關
                self.win.after_cancel(self._job)
                self._draw()
        elif self.paper is not None:
            remember(self.app, self.spec, self.key)
        self.win.destroy()

    # -------- 上面：形狀、樣式；下面：檢查、存檔
    def _top(self):
        top = tk.Frame(self.win, bg=T.CARD)
        top.pack(side="top", fill="x", padx=T.px(10), pady=(T.px(8), T.px(4)))
        self.tiles = {}
        if self.sheet is not None:
            tk.Label(top, text="只改拼圖裡的這一格，圖板上原本那張不變。大小由拼圖決定；字型、字的大小、框線是整張共用的，在這裡改了整張一起變。", bg=T.CARD, fg=T.MUTED, font=T.font(9),
                     wraplength=T.px(900), justify="left").pack(anchor="w")
            return
        for name, change in PF.SHAPES:
            f = tk.Frame(top, bg=T.CARD, highlightthickness=1, highlightbackground=T.BORDER, cursor="hand2")
            f.pack(side="left", padx=(0, T.px(5)))
            c = tk.Canvas(f, width=T.px(44), height=T.px(34), bg=T.CARD, highlightthickness=0)
            c.pack(padx=T.px(6), pady=(T.px(4), 0))
            a = change["aspect"] or 0.72
            w = min(T.px(38), T.px(28) / a)
            h = w * a
            x, y = (T.px(44) - w) / 2, (T.px(34) - h) / 2
            c.create_rectangle(x, y, x + w, y + h, outline=T.TEXT, width=max(T.px(1), 1), dash=() if change["aspect"] else (3, 2))
            c.create_line(x + w * 0.1, y + h * 0.85, x + w * 0.4, y + h * 0.7, x + w * 0.55, y + h * 0.25, x + w * 0.9, y + h * 0.15, fill=T.ACCENTS["2D"]["main"], width=max(T.px(1), 1), smooth=True)
            lab = tk.Label(f, text=name.split("（")[0], bg=T.CARD, fg=T.TEXT, font=T.font(9))
            lab.pack(padx=T.px(6), pady=(0, T.px(3)))
            for w_ in (f, c, lab):
                w_.bind("<Button-1>", lambda e, n=name: self.shape(n))
            Tooltip(f, name + "：" + ("框填滿指定的寬和高" if not change["aspect"] else f"框的高是寬的 {change['aspect']:g} 倍；整張 {change['w']:g} cm 寬"))
            self.tiles[name] = f
        box = tk.Frame(top, bg=T.CARD)
        box.pack(side="right")
        tk.Label(box, text="樣式", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(side="left")
        self.style_var = tk.StringVar(self.win, value="")
        self.style_cb = ttk.Combobox(box, textvariable=self.style_var, state="readonly", width=14)
        self.style_cb.pack(side="left", padx=T.px(4))
        self.style_cb.bind("<<ComboboxSelected>>", lambda e: self.use_style(self.style_var.get()))
        Tooltip(self.style_cb, "整組的字型、大小、框線、刻度、顏色。改好可以存成自己的樣式，論文裡每張圖都用同一組")
        b = ttk.Button(box, text="存成我的…", style="Small.TButton", width=0, command=self.keep_style)
        b.pack(side="left")
        Tooltip(b, "把現在的字型、大小、框線、刻度、顏色取個名字存起來，下一張圖直接選")
        self._styles()

    def _bottom(self):
        bar = tk.Frame(self.win, bg=T.CARD)
        bar.pack(side="bottom", fill="x", padx=T.px(10), pady=T.px(8))
        if self.sheet is not None:
            b = ttk.Button(bar, text="✓ 改好了", style="Accent.TButton", width=0, command=self.close)
            b.pack(side="right", padx=(T.px(5), 0))
            Tooltip(b, "關掉這個視窗；改的東西已經在拼圖裡了")
        for text, tip, fn, style in () if self.sheet is not None else (("⬇ 存圖…", "PDF、SVG 是向量（投稿、Illustrator）；PNG、TIFF 照右邊「版面」設定的解析度。大小就是公分數，放進論文不用再縮放（Ctrl+S）", lambda: self.save(), "Accent.TButton"),
                                     ("⧉ 複製", "複製成圖片，貼到 PowerPoint、Word", self.copy, "Small.TButton"),
                                     ("加入簡報籃", BASKET_TIP, self.to_basket, "Small.TButton"),
                                     ("⧉ 圖說", "複製圖說的草稿：照圖上真的有的寫（軸、溫度、磁場、軸有沒有打斷、自己拿掉過幾點），〔…〕是要你自己補的", self.copy_words, "Small.TButton"),
                                     ("加到論文圖板…", "取名字（例如 Fig2a）存進 01 Figure\\paper；設定一起記著，之後可以全部重新匯出、整批換樣式（成果庫 → 論文圖板），或拼成 (a)(b)(c)（最上面的「◫ 拼圖」）", self.to_board, "Small.TButton")):
            b = ttk.Button(bar, text=text, style=style, width=0, command=fn)
            b.pack(side="right", padx=(T.px(5), 0))
            Tooltip(b, tip)
        b = ttk.Button(bar, text="↺ 復原", style="Small.TButton", width=0, command=self.undo)
        b.pack(side="left")
        Tooltip(b, "回到上一步（Ctrl+Z；Ctrl+Y 重做）")
        if self.sheet is None:
            b = ttk.Button(bar, text="全部回到預設", style="Small.TButton", width=0, command=self.reset)
            b.pack(side="left", padx=(T.px(5), 0))
            Tooltip(b, "這張圖的設定全部清掉，回到一開始的期刊樣式（可以復原）")
        tk.Frame(bar, bg=T.CARD, width=T.px(5)).pack(side="left")
        self._zoom_say(bar)

    # -------- 版面
    def _page(self, b):
        if self.sheet is None or self.sheet.spec["mode"] == "grid":      # 自由擺：框的大小在拼圖上直接拉
            self._head(b, "大小" if self.sheet is None else "形狀")
            if self.sheet is None:
                self._size(b)
            self._row(b, self.num("框的高 ÷ 寬", ("aspect",), "", "1 = 正方形、0.3 = 長條、1.7 = 直的；空白 = 填滿指定的寬和高", auto=True))
        self._head(b, "放哪幾張、怎麼排")
        self.pick = tk.Frame(b, bg=T.CARD)
        self.pick.pack(fill="x", padx=T.px(10))
        self._row(b, self.choice("排法", ("arrange",), PF.ARRANGE, width=8), self.num("間隔", ("gap",), "cm", "兩張圖之間空多少（字的位置會自動留）"))
        self._row(b, self.check("上下貼在一起，共用 X 軸", ("join",), "X 軸名稱和範圍都一樣的才會貼在一起，只有最下面那張寫 X 軸"))
        self._row(b, self._ratio)
        if self.sheet is not None:
            return
        self._head(b, "(a)(b)(c)")
        self._row(b, self.choice("寫法", ("letters",), [(x, x) for x in PF.LETTERS], width=6), self.choice("放在", ("letter_at",), [("框裡面左上", "in"), ("框外面左上", "out")], width=11))
        self._row(b, self._start, self.num("字", ("letter",), "pt", width=5), self.check("粗體", ("letter_bold",)))
        self._head(b, "存檔")
        self._row(b, self.num("解析度", ("dpi",), "dpi", "PNG、TIFF 用；線條圖一般要 600 以上。PDF、SVG 是向量，不受影響"), self.check("透明背景", ("transparent",)))

    def _size(self, b):
        self._row(b, self.num("整張寬", ("w",), "cm", "單欄多半 8.6–8.9 cm，雙欄 17.8–18.3 cm"),
                  self.num("整張高", ("h",), "cm", "空白 = 照框的形狀自動算", auto=True))
        f = self._row(b)
        self._lab(f, "期刊的欄寬")
        v = tk.StringVar(self.win)
        cb = ttk.Combobox(f, textvariable=v, state="readonly", width=26, values=[n for n, _w in PF.WIDTHS])
        cb.pack(side="left")
        self.fields.append(lambda: v.set(next((n for n, w in PF.WIDTHS if abs(w - self.spec["w"]) < 1e-6), "")))
        cb.bind("<<ComboboxSelected>>", lambda e: (self._set(("w",), dict(PF.WIDTHS)[cb.get()]), self._fill()))
        Tooltip(cb, "選了就把整張寬換成那個期刊的欄寬。實際規定以投稿說明為準")

    def _ratio(self, f):
        return self._plain(f, "高度比例", ("ratios",), 9, "上下排的時候每張多高，例如 2:1:1；空白 = 一樣高")

    def _start(self, f):
        return self._plain(f, "從", ("letter_start",), 3, "從哪個字母開始：這張是論文的 (c)，就填 c")

    def _panels(self):
        """勾要放哪幾張。"""
        for w in self.pick.winfo_children():
            w.destroy()
        names, keep = self.paper.names, set(self.paper.keep)
        self.pick_vars = []
        if len(names) < 2:
            return
        for k, n in enumerate(names):
            v = tk.BooleanVar(self.win, value=k in keep)
            c = ttk.Checkbutton(self.pick, text=f"{k + 1}. {n}", variable=v, command=self._picked)
            c.pack(anchor="w")
            self.pick_vars.append(v)

    def _picked(self):
        on = [k for k, v in enumerate(self.pick_vars) if v.get()]
        if not on:
            self.app.status("至少要放一張圖", "warn")
            self.pick_vars[self.paper.keep[0]].set(True)
            return
        self._mark()
        self.spec["keep"] = on
        self._rebuild()

    # -------- 字和軸
    def _axes_tab(self, b):
        self._head(b, "字")
        have = PF.fonts()
        self._row(b, self.choice("字型", ("font",), [(f, f) for f in have], "這台電腦有的常用期刊字型", width=17))
        self._row(b, self.num("軸名稱", ("label",), "pt", width=5), self.num("刻度數字", ("tick",), "pt", width=5), self.num("圖例", ("legend",), "pt", width=5))
        self._row(b, self.check("物理量用斜體", ("italic",), "I、V、T 斜體，單位和 c、n 這類下標正體（物理期刊的慣例）"), self.check("軸名稱粗體", ("bold",)))
        f = self._row(b)
        self._lab(f, "圖上的字")
        v = tk.StringVar(self.win)
        for text, val in (("英文", "en"), ("中文", "zh")):
            r = tk.Radiobutton(f, text=text, value=val, variable=v, bg=T.CARD, fg=T.TEXT, selectcolor=T.CARD, activebackground=T.CARD, font=T.font(9), bd=0, highlightthickness=0,
                               command=lambda: self._set(("lang",), v.get()))
            r.pack(side="left")
        self.fields.append(lambda: v.set(self.spec["lang"]))
        self._head(b, "框線和刻度")
        self._row(b, self.choice("框", ("frame",), [("四邊", "box"), ("左和下", "open")], width=7), self.num("框線", ("frame_lw",), "pt", width=5))
        self._row(b, self.choice("刻度朝", ("tick_dir",), [("裡面", "in"), ("外面", "out"), ("兩邊", "inout")], width=6), self.num("長", ("tick_len",), "pt", width=4), self.num("粗", ("tick_w",), "pt", width=4))
        self._row(b, self.check("上面、右邊也有刻度", ("mirror",)), self.num("小刻度分", ("minor",), "格", "大刻度中間分幾格；1 = 不要小刻度", width=4))
        self._row(b, self.check("格線", ("grid",)), self.check("X 軸貼齊資料", ("tight",), "左右不留空白"))
        self.axes_head = self._head(b, "軸的名稱和範圍", "名稱照打就好：Ic (μA)、dV/dI (Ω)、B⊥ (mT) 會自動變成斜體和下標。也可以自己寫 $…$ 數學式")
        f = self.which_row = self._row(b)
        self._lab(f, "哪一張")
        self.which = ttk.Combobox(f, state="readonly", width=24)
        self.which.pack(side="left")
        self.which.bind("<<ComboboxSelected>>", lambda e: self._fill())
        me = self._panel_key
        auto = lambda k: (lambda: self._auto_name(k))                             # noqa: E731
        self.axis_fields = {}
        for ax, name in (("x", "X"), ("y", "Y")):
            f = tk.Frame(b, bg=T.CARD)
            f.pack(fill="x", padx=T.px(10), pady=(T.px(6), T.px(2)))
            self.axis_fields[ax + "label"] = self.text(f"{name} 名稱", ("axes", me, ax + "label"), auto(ax + "label"))(f)
            self._row(b, self.num("從", ("axes", me, ax + "min"), width=8, auto=True, tip="空白 = 自動"), self.num("到", ("axes", me, ax + "max"), width=8, auto=True, tip="空白 = 自動"),
                      self.num("刻度每", ("axes", me, ax + "step"), width=7, auto=True, tip="空白 = 自動"))
            tip = f"{name} 軸中間有一大段沒有東西時：把那一段縮成一條縫，兩邊畫斷開的記號。兩格都填才會打斷；清空就回來。圖說要寫軸有打斷"
            self._row(b, self.num("打斷 從", ("axes", me, ax + "break0"), width=8, auto=True, tip=tip), self.num("到", ("axes", me, ax + "break1"), width=8, auto=True, tip=tip))
        self.more = {}
        for key, name in (("y2label", "右軸名稱"), ("clabel", "色條名稱")):
            f = tk.Frame(b, bg=T.CARD)
            f.pack(fill="x", padx=T.px(10), pady=T.px(3))
            self.axis_fields[key] = self.text(name, ("axes", me, key), auto(key))(f)
            self.more[key] = f
        f = tk.Frame(b, bg=T.CARD)
        f.pack(fill="x", padx=T.px(10), pady=T.px(3))
        self.num("色條刻度每", ("axes", me, "cstep"), width=7, auto=True, tip="空白 = 自動")(f)
        self.more["cstep"] = f

    def _panel_key(self):
        """現在在改哪一張（原本的編號，字串）。"""
        if self.paper is None:
            return "0"
        k = max(self.which.current(), 0)
        return str(self.paper.keep[min(k, len(self.paper.keep) - 1)])

    def _panel(self):
        return self.paper.groups[self.paper.keep.index(int(self._panel_key()))]

    def _auto_name(self, key):
        """沒有自己改的時候，圖上會寫什麼（一般文字）。"""
        if self.paper is None:
            return ""
        from ..core import figtext as FT, mathsafe as MS
        from ..core.measurement import plain
        from . import panels as PN
        g = self._panel()
        art = {"xlabel": g["main"].xaxis, "ylabel": g["main"].yaxis}.get(key)
        if key == "y2label":
            art = next((a.yaxis for a in g["axes"] if a is not g["main"] and getattr(a, "_colorbar_info", None) is None), None)
        elif key == "clabel":
            cax = PN._cax(g)
            art = cax.yaxis if cax is not None else None
        if art is None:
            return ""
        was = self.paper._was.get((id(art.label), "text"))
        s = was[2] if was else art.label.get_text()
        if key == "xlabel":
            s = self.paper.labels.get(id(g["main"])) or s
        s = getattr(art.label, "lta_orig", s) if MS.needs_glyph_fix() else s
        return plain(MS.as_signs(FT.english(s) if self.spec["lang"] == "en" else s)).replace("$", "")

    # -------- 線
    def _lines_tab(self, b):
        self._head(b, "全部的線")
        self._row(b, self.choice("顏色", ("palette",), [(n, k) for k, (n, _c) in PF.PALETTES.items()], width=24))
        self._row(b, self.num("線粗", ("lw",), "pt", width=5), self.choice("點", ("marker",), PF.MARKERS, width=11), self.num("點大小", ("ms",), "pt", "空白 = 自動", width=5, auto=True))
        self._head(b, "一條一條改", "顏色：點色塊。名字：圖例上寫的字。其他欄空白 = 跟著上面")
        self.each = tk.Frame(b, bg=T.CARD)
        self.each.pack(fill="x", padx=T.px(10))
        self._head(b, "其他")
        self._row(b, self.check("參考線、灰底", ("refs",), "零線、虛線、標出範圍的底色。論文裡留著的話，圖說要寫是什麼意思"), self.check("圖裡面的說明字", ("notes",), "分析寫在圖上的中文說明"))
        self._row(b, self.choice("單獨的記號", ("marks",), [("自動", "auto"), ("都放", "all"), ("都不要", "none")], "轉折點、讀值這類單獨的點。自動 = 只藏起讀值的記號", width=7),
                  self.check("裡面的小圖", ("insets",), "例如擬合的殘差"))
        self._row(b, self.check("小標題", ("titles",), "論文多半不放標題，寫在圖說裡"))

    def _curves(self):
        """一條線一列。"""
        for w in self.each.winfo_children():
            w.destroy()
        self.fields = [f for f in self.fields if not getattr(f, "_each", False)]
        self.rows = {}
        found = self.paper.curves()
        start = len(self.fields)
        for name, _was in found[:40]:
            f = tk.Frame(self.each, bg=T.CARD)
            f.pack(fill="x", pady=T.px(2))
            top, low = tk.Frame(f, bg=T.CARD), tk.Frame(f, bg=T.CARD)
            top.pack(fill="x")
            low.pack(fill="x", padx=(T.px(26), 0), pady=(T.px(1), T.px(4)))
            sw = tk.Label(top, text="", bg="#888888", width=3, cursor="hand2", relief="flat", highlightthickness=1, highlightbackground=T.BORDER)
            sw.pack(side="left", padx=(0, T.px(6)))
            sw.bind("<Button-1>", lambda e, n=name: self._colour(n))
            Tooltip(sw, "點一下換這條線的顏色；右鍵 = 回到自動")
            sw.bind("<Button-3>", lambda e, n=name: self._set(("curves", n, "color"), None))
            e = self.text("", ("curves", name, "label"), lambda n=name: self.paper.auto_names.get(n, n), "圖例上寫的字", width=20)(top)
            self.check("放", ("curves", name, "hide"), "不勾 = 這條線不放", flip=True)(top)
            self.num("粗", ("curves", name, "lw"), width=4, auto=True, tip="空白 = 跟著上面")(low)
            self.choice("線", ("curves", name, "ls"), PF.DASHES, width=7)(low)
            self.choice("點", ("curves", name, "marker"), PF.MARKERS[:-1], width=9)(low)
            self.rows[name] = (sw, e)
        if len(found) > 40:
            tk.Label(self.each, text=f"還有 {len(found) - 40} 條沒有列出來（用上面的設定一起改）", bg=T.CARD, fg=T.NOTE, font=T.font(9)).pack(anchor="w")
        for fn in self.fields[start:]:
            fn._each = True

    def _colour(self, name):
        now = self.rows[name][0].cget("bg")
        got = colorchooser.askcolor(color=now, title=f"「{name}」的顏色", parent=self.win)
        if got and got[1]:
            self._set(("curves", name, "color"), got[1])

    # -------- 圖例、色圖
    def _legend_tab(self, b):
        self._head(b, "圖例")
        self._row(b, self.check("放圖例", ("show_legend",)), self.check("外框", ("legend_frame",)))
        self._row(b, self.choice("位置", ("legend_at",), PF.PLACES, "自動：找不會蓋到線的角落；都放不下就把 Y 軸上面留一點空", width=14), self.num("分", ("legend_col",), "欄", "空白 = 自動", width=4, auto=True))
        self._row(b, self.check("每張圖都放", ("legend_each",), "不勾：幾張圖的線一樣時只寫一次"), self.check("寫 run 編號、擬合數字", ("runs",), "論文的讀者用不到，預設拿掉"))
        self.maps = tk.Frame(b, bg=T.CARD)
        self.maps.pack(fill="x")
        self._head(self.maps, "色圖")
        self._row(self.maps, self.choice("顏色", ("cmap",), [("自動", "auto"), ("照畫面上的", "")] + [(c, c) for c in PF.CMAPS if c], "自動：有正有負的用紅藍、白色是 0（你在畫面上選過顏色的照舊）。RdBu_r、coolwarm、seismic：兩邊顏色，白色自動放在 0", width=12), self.num("色條寬", ("cbar_w",), "cm", width=5))
        self._row(self.maps, self.choice("色條放在", ("cbar_at",), PF.BARS, width=9))
        self._row(self.maps, self.num("範圍 從", ("clim", "all", "lo"), width=8, auto=True, tip="空白 = 自動"), self.num("到", ("clim", "all", "hi"), width=8, auto=True, tip="空白 = 自動"))

    # -------- 樣式
    def _styles(self):
        self.style_cb.configure(values=style_names(self.app))

    def _style_name(self):
        """上面那格寫現在是哪一組；自己改過、和存的都不一樣 → 「改過的」。"""
        if self.sheet is not None:
            return ""
        size = SIZE
        now = {k: v for k, v in PF.style_only(self.spec).items() if k not in size}
        for name, got in [("期刊（預設）", {})] + sorted((self.app.gui_settings.get("paper_styles") or {}).items()):
            if {k: v for k, v in PF.style_only(PF.spec_of(got)).items() if k not in size} == now:
                self.style_var.set(name)
                return name
        self.style_var.set("改過的")
        return ""

    def use_style(self, name):
        got = style_named(self.app, name)
        if got is None:
            return False
        self._mark()
        self.spec = restyled(self.spec, got)
        self._fill()
        self._later(10)
        self.app.status(f"論文圖：套用「{name}」", "ok")
        return True

    def keep_style(self, name=None):
        if name is None:
            name = simpledialog.askstring("存成我的樣式", "樣式的名字（例如：PRL、學位論文）；同名會蓋過去：", parent=self.win)
        name = (name or "").strip()
        if not name or name == "期刊（預設）":
            return False
        self.app.gui_settings.setdefault("paper_styles", {})[name] = PF.style_only(self.spec)
        ST.save_settings(self.app.gui_settings)
        self._styles()
        self.style_var.set(name)
        self.app.status(f"論文圖：存成樣式「{name}」，下一張圖可以直接選", "ok")
        return True

    def shape(self, name):
        change = dict(PF.SHAPES)[name]
        self._mark()
        self.spec.update(change)
        self._fill()
        self._later(10)

    def _after_set(self):
        self._shapes_on()
        self._style_name()
        self._later()

    def _shapes_on(self):
        if not self.tiles:
            return
        a = self.spec["aspect"]
        for name, change in PF.SHAPES:
            on = abs(change["aspect"] - a) < 1e-9 and (not a or abs(change["w"] - self.spec["w"]) < 1.0 or change["w"] == 8.6 and self.spec["w"] < 10)
            self.tiles[name].configure(highlightbackground=T.ACCENTS[self.app.category]["main"] if on else T.BORDER, highlightthickness=T.px(2) if on else 1)

    # -------- 畫
    def load(self, spec=None):
        """換成主畫面現在這張圖。"""
        self.key = key_of(self.app)
        new = not spec and self.key not in _load_figs()
        self.spec = PF.spec_of(spec) if spec else {**recall(self.app), "view": {}}
        if new:                                                   # 第一次開這張：子圖多的時候每張扁一點，整張才不會太高
            from . import panels as PN
            n = sum(bool(g["main"].get_visible()) for g in PN.groups(self.app.fig))
            self.spec["aspect"] = 0.55 if n > 2 else 0.7 if n == 2 else self.spec["aspect"] or 1.0
            self.spec["letter_start"], self.spec["ratios"] = "a", ""
        self._undo, self._redo = [], []
        a = self.app.current[self.app.category]
        self.win.title(f"論文圖：{a.name}")
        self._rebuild()

    def follow(self):
        if key_of(self.app) != self.key:
            if self.paper is not None:
                remember(self.app, self.spec, self.key)
            self.load()
        else:
            self._rebuild()                                       # 同一張，但參數、處理可能改了

    def _rebuild(self, new=False):
        """要重新畫一張（換圖、換子圖）。"""
        self.say.configure(text="畫圖中…", fg=T.MUTED)
        kid = self.sheet.kids.get(self.cid) if self.sheet is not None else None
        if self.sheet is not None and not new and (kid is None or self.spec["keep"] is not None and list(self.spec["keep"]) != list(kid.keep)):
            if self._job is not None:                             # 剛改了別的、排好要重畫的：那張舊的要換掉了，不要再畫
                self.win.after_cancel(self._job)
                self._job = None
            self.paper = None
            return self.sheet.again(self.cid, self.spec, lambda: self._rebuild(new=True) if self.alive() else None)      # 換子圖：拼圖那邊重讀這一格，讀好再回來
        try:
            self.win.update_idletasks()
            self.paper = kid if self.sheet is not None else redraw(self.app, self.spec["keep"], self.spec["view"] or None)
        except Exception as e:
            _swallowed()
            self.paper = None
            self.cv.delete("all")
            self.say.configure(text=f"這張圖畫不出來：{e}", fg=T.ACCENTS["1D"]["dark"])
            return False
        names = self.paper.names
        now = self.which.current()
        self.which.configure(values=[f"{k + 1}. {names[k]}" for k in self.paper.keep])
        self.which.current(now if 0 <= now < len(self.paper.keep) else 0)
        self._auto_names()
        self._panels()
        self._curves()
        self._fill()
        self._draw()
        return True

    def _auto_names(self):
        self.paper.auto_names = {k: _signs(v) for k, v in self.paper.short_names({**self.spec, "curves": {}, "italic": False}).items()}

    def _fill(self):
        """設定 → 每一個欄位。"""
        from . import panels as PN
        self._style_name()
        self._busy = True
        try:
            for fn in self.fields:
                fn()
        finally:
            self._busy = False
        self._shapes_on()
        if self.paper is not None:
            g = self._panel()
            twin = any(a is not g["main"] and getattr(a, "_colorbar_info", None) is None for a in g["axes"])
            bar = PN._cax(g) is not None
            many = len(self.paper.keep) > 1
            if many != bool(self.which_row.winfo_manager()):
                self.which_row.pack(fill="x", padx=T.px(10), pady=T.px(3), after=self.axes_head) if many else self.which_row.pack_forget()
            for key, on in (("y2label", twin), ("clabel", bar), ("cstep", bar)):
                self.more[key].pack(fill="x", padx=T.px(10), pady=T.px(3)) if on else self.more[key].pack_forget()
            self.maps.pack(fill="x") if self.paper.maps() else self.maps.pack_forget()

    def _draw(self):
        """照現在的設定重畫預覽。"""
        self._job = None
        if self.paper is None or not self.alive():
            return False
        t = time.time()
        try:
            self.paper.apply(self.spec)
            self._show(self.paper.fig, self.spec)
            if self.sheet is not None:
                text = json.dumps(self.spec, sort_keys=True)
                if text != self._told:
                    self._told = text
                    self.sheet.edited(self.cid, self.spec)
        except Exception as e:
            _swallowed()
            self.say.configure(text=f"這個設定畫不出來：{e}", fg=T.ACCENTS["1D"]["dark"])
            return False
        for name, (sw, _e) in self.rows.items():
            c = self.paper.colour_of(name)
            if c:
                sw.configure(bg=c)
        self._verdict(self.paper.size_cm(), self.paper.problems())
        self.took = time.time() - t
        return True

    def _click(self, e):
        """點圖上的東西 → 跳到可以改它的地方。回傳跳到哪一頁。"""
        at = self._where(e)
        if self.paper is None or at is None:
            return None
        hit = self.paper.hit(*at)
        if hit is None:
            return None
        kind, k, name = hit
        if kind == "curve" and name in self.rows:
            self._go("lines", self.rows[name][1])
            return "lines"
        if kind == "legend":
            self.nb.select(self.tabs["legend"])
            return "legend"
        if kind in self.axis_fields:
            self.which.current(k)
            self._fill()
            self._go("axes", self.axis_fields[kind])
            return "axes"
        return None

    def _go(self, tab, widget):
        sf = self.tabs[tab]
        self.nb.select(sf)
        self.win.update_idletasks()
        total = max(sf.body.winfo_height(), 1)
        y = widget.winfo_rooty() - sf.body.winfo_rooty()
        sf.canvas.yview_moveto(max(y - T.px(60), 0) / total)
        widget.focus_set()
        widget.icursor("end")

    # -------- 復原、預設
    def _restore(self, text):
        old = self.spec["keep"]
        self.spec = PF.spec_of(json.loads(text))
        self._last = 0.0
        if self.spec["keep"] != old:
            return self._rebuild()
        self._fill()
        self._later(10)
        return True

    def reset(self):
        self._undo.append(json.dumps(self.spec))
        self._redo = []
        return self._restore(json.dumps({"keep": self.spec["keep"]}))

    # -------- 存
    def _ready(self):
        if self._job is not None:                                 # 剛改完還沒重畫：先畫好再存
            self.win.after_cancel(self._job)
            self._draw()
        return self.paper is not None

    def save(self, path=None):
        if not self._ready():
            return None
        asked = path is None
        if asked:
            path = filedialog.asksaveasfilename(parent=self.win, title="存論文圖", initialdir=self.app._fig_dir(), initialfile=self.app._default_name() + "_論文.pdf",
                                                defaultextension=".pdf", filetypes=TYPES)
        if not path:
            return None
        try:
            how = save_as(self.app, [path], self.spec, self.paper)
        except Exception as e:
            return workbar._fail(self.app, "存論文圖", e) or None
        remember(self.app, self.spec, self.key)
        self.app._bump_today("saves")
        self.app.status(f"已存論文圖（{how}）：{path}", "ok")
        self.say.configure(text=f"✓ 已存（{how}）：{os.path.basename(path)}", fg=T.MUTED)
        if asked:
            self.app.offer_result_file({"figure": path})
        return path

    def _write(self, path, dpi=None):
        return self.paper.save(path, min(int(self.spec["dpi"]), dpi or 1200))

    def _slide(self):
        from ..core import htmlfig as HF

        def read():
            with PF.paper_rc(self.paper.spec):
                return HF.figure_spec(self.paper.fig)
        return dict(title=self.app.current[self.app.category].title(self.app.probe), write=self.paper.save, width_cm=self.paper.size_cm()[0], read=read,
                    paper=(json.loads(json.dumps(self.spec)), key_of(self.app)))

    def copy_words(self):
        """圖說的草稿放進剪貼簿。"""
        if not self._ready():
            return ""
        from . import papercaption as PC
        n = len(self.paper.groups)
        tags = [self.paper._letter_text(k, self.spec) for k in range(n)] if self.paper._want_letters(self.spec) else []
        s = PC.draft([(tags, self.paper, self.spec, [])], self.spec["lang"])
        self.win.clipboard_clear()
        self.win.clipboard_append(s)
        self.say.configure(text=f"✓ 已複製圖說：{s[:60]}…", fg=T.MUTED)
        return s

    def to_board(self, name=None):
        if not self._ready():
            return None
        from . import library_ui as LU
        remember(self.app, self.spec, self.key)
        p = LU.add_to_paper(self.app, name, spec=PF.spec_of({**self.spec, "view": self.paper.view}), parent=self.win)
        if p:
            self.say.configure(text=f"✓ 已加到論文圖板：{os.path.splitext(os.path.basename(p))[0]}。要和別張拼成 (a)(b)(c)：最上面的「◫ 拼圖」", fg=T.MUTED)
        return p


def _ppm(buf):
    return b"P6 %d %d 255\n" % (buf.shape[1], buf.shape[0]) + np.ascontiguousarray(buf[:, :, :3]).tobytes()


def _signs(text):
    from ..core import mathsafe as MS
    from ..core.measurement import plain
    return plain(MS.as_signs(text)).replace("$", "")
