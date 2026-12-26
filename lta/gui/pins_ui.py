"""📌 釘選比較：把目前的圖釘起來，改參數之後和「目前的圖」並排看（A/B），不用存圖再開。

釘選的圖只放在記憶體（關掉軟體就沒了）；要留下來用「存圖」或「📝 筆記（附圖）」。"""
from ..core.quiet import swallowed as _swallowed
import base64
import io
import time
import tkinter as tk
from tkinter import ttk

from . import theme as T
from .widgets import Tooltip

MAX_PINS = 8
THUMB_W = 420           # 100% 大小時縮圖最大寬度（px）
THUMB_H = 290           # 最大高度（標題、說明另外放在下面，整張卡片才看得完）


def snapshot(app, width_px=None):
    """目前的圖 → PNG（寬度約 width_px）。"""
    fig = app.fig
    w_in, h_in = fig.get_size_inches()
    width_px = width_px or T.px(THUMB_W)
    dpi = max(25.0, min(150.0, width_px / max(w_in, 0.5), T.px(THUMB_H) / max(h_in, 0.5)))
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=dpi, facecolor=fig.get_facecolor())
    return buf.getvalue()


def caption(app):
    """標題 + run + 改過的參數（和預設不同的）。"""
    a = app.current.get(app.category)
    if a is None:
        return "", ""
    items = getattr(app, "last_items", None) or []
    ids = [it.run_id for it in items]
    runs = (f"run {ids[0]}" if len(ids) == 1 else f"run {min(ids)}–{max(ids)}（{len(ids)} 筆）") if ids else ""
    saved = app.saved_params.get(a.store_key, {})
    diffs = []
    for q in a.global_params:
        if q.key in saved and str(saved[q.key]) != str(q.default):
            v = saved[q.key]
            v = "✓" if v is True else ("✗" if v is False else str(v))
            label = app._re_short.sub("", q.label).strip() or q.key
            diffs.append(f"{label[:14]} = {v[:16]}")
    return f"{a.title(app.probe)}　{runs}", "；".join(diffs[:6]) or "（全部預設）"


def pin(app):
    if app.result is None or not app.fig.axes:
        app.status("目前沒有圖可以釘選：先畫一張圖", "warn")
        return None
    try:
        png = snapshot(app)
    except Exception as e:
        app.status(f"釘選失敗：{e}", "error")
        return None
    title, sub = caption(app)
    pins = app.__dict__.setdefault("_pins", [])
    pins.append(dict(png=png, title=title, sub=sub, t=time.time()))
    del pins[:-MAX_PINS]
    PinsWindow(app)
    app.status(f"📌 已釘選（{len(pins)} 張）：改參數後在「📌 比較」視窗和目前的圖並排看", "ok")
    return pins[-1]


class PinsWindow:
    def __init__(self, app):
        self.app = app
        old = getattr(app, "_pins_win", None)
        try:
            if old is not None and old.win.winfo_exists():
                old.refresh()
                old.win.lift()
                return
        except tk.TclError:
            pass
        app._pins_win = self
        self.win = win = tk.Toplevel(app.root)
        win.title("📌 比較（釘選的圖 · 目前的圖）")
        win.configure(bg=T.CARD)
        try:
            win.transient(app.root)
        except tk.TclError:
            pass
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda e: self.close())
        top = tk.Frame(win, bg=T.CARD)
        top.pack(fill="x", padx=T.px(10), pady=(T.px(8), 4))
        tk.Label(top, text="右邊「目前的圖」會跟著你改參數更新；左邊是釘選的圖。點縮圖可以放大看。",
                 bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(side="left")
        ttk.Button(top, text="📌 再釘一張", style="Small.TButton", command=lambda: pin(app)).pack(side="right")
        ttk.Button(top, text="全部清除", style="Small.TButton", command=self.clear).pack(side="right", padx=4)
        outer = tk.Frame(win, bg=T.CARD)
        outer.pack(fill="both", expand=True, padx=T.px(10), pady=(0, T.px(10)))
        self.cv = tk.Canvas(outer, bg=T.CARD, highlightthickness=0, height=T.px(THUMB_H + 110))
        sb = ttk.Scrollbar(outer, orient="horizontal", command=self.cv.xview)
        self.cv.configure(xscrollcommand=sb.set)
        self.cv.pack(fill="both", expand=True)
        sb.pack(fill="x")
        self.row = tk.Frame(self.cv, bg=T.CARD)
        self.cv.create_window(0, 0, window=self.row, anchor="nw")
        self.row.bind("<Configure>", lambda e: self.cv.configure(scrollregion=self.cv.bbox("all")))
        self._imgs = []
        self._auto_w = None
        self.refresh()

    def _fit(self):
        """視窗照圖的張數開（最多三張寬，再多用捲的）；你自己拉過大小就不再動（v2.166.0：以前一律三張寬，兩張時右邊空一大塊）。"""
        try:
            win, n = self.win, len(self.row.winfo_children())
            if self._auto_w is not None and abs(win.winfo_width() - self._auto_w) > 4:
                return
            sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
            w = min(int(sw * 0.9), T.px(THUMB_W + 26) * min(max(n, 2), 3) + T.px(20))
            place = f"+{T.px(30)}+{T.px(60)}" if self._auto_w is None else ""
            win.geometry(f"{w}x{min(int(sh * 0.8), T.px(THUMB_H + 150))}{place}")
            self._auto_w = w
        except (tk.TclError, TypeError, ValueError):
            _swallowed()

    def _card(self, parent, png, title, sub, k=None, live=False):
        acc = T.ACCENTS.get(self.app.category, T.ACCENTS["1D"])
        card = tk.Frame(parent, bg=acc["soft"] if live else T.SUBTLE, padx=6, pady=6,
                        highlightthickness=2 if live else 1, highlightbackground=acc["main"] if live else T.BORDER)
        card.pack(side="left", padx=(0, T.px(8)), anchor="n")
        head = tk.Frame(card, bg=card.cget("bg"))
        head.pack(fill="x")
        tk.Label(head, text=("● 目前的圖" if live else f"📌 {k + 1}"), bg=card.cget("bg"),
                 fg=acc["text"], font=T.font(9, "bold")).pack(side="left")
        if not live:
            x = tk.Label(head, text="✕", bg=card.cget("bg"), fg=T.MUTED, cursor="hand2")
            x.pack(side="right")
            x.bind("<Button-1>", lambda e, i=k: self.remove(i))
        try:
            img = tk.PhotoImage(master=self.win, data=base64.b64encode(png).decode("ascii"))
        except tk.TclError:
            img = None
        if img is not None:
            self._imgs.append(img)
            lab = tk.Label(card, image=img, bg=T.CARD, bd=0, highlightthickness=1, highlightbackground=T.BORDER, cursor="hand2")
            lab.pack(pady=(4, 2))
            lab.bind("<Button-1>", lambda e, p=png, t=title: self.zoom(p, t))
        tk.Label(card, text=title, bg=card.cget("bg"), fg=T.TEXT, font=T.font(9, "bold"), anchor="w",
                 justify="left", wraplength=T.px(THUMB_W)).pack(fill="x")
        s = tk.Label(card, text=sub, bg=card.cget("bg"), fg=T.MUTED, font=T.font(8), anchor="w", justify="left",
                     wraplength=T.px(THUMB_W))
        s.pack(fill="x")
        Tooltip(s, sub)

    def refresh(self):
        for w in self.row.winfo_children():
            w.destroy()
        self._imgs = []
        for k, p in enumerate(getattr(self.app, "_pins", [])):
            self._card(self.row, p["png"], p["title"], p["sub"], k)
        try:
            if self.app.result is not None and self.app.fig.axes:
                title, sub = caption(self.app)
                self._card(self.row, snapshot(self.app), title, sub, live=True)
        except Exception:
            _swallowed()
        self._fit()
        try:
            self.win.after_idle(lambda: self.cv.xview_moveto(1.0))   # 目前的圖在最右邊：捲過去
        except tk.TclError:
            pass

    def remove(self, k):
        pins = getattr(self.app, "_pins", [])
        if 0 <= k < len(pins):
            pins.pop(k)
        self.refresh()

    def clear(self):
        self.app._pins = []
        self.refresh()

    def zoom(self, png, title):
        w = tk.Toplevel(self.win)
        w.title(title)
        w.configure(bg="white")
        w.bind("<Escape>", lambda e: w.destroy())
        try:
            from PIL import Image, ImageTk
            im = Image.open(io.BytesIO(png))
            sw, sh = w.winfo_screenwidth() * 0.8, w.winfo_screenheight() * 0.8
            k = min(sw / im.width, sh / im.height, 2.5)
            im = im.resize((int(im.width * k), int(im.height * k)))
            img = ImageTk.PhotoImage(im, master=w)
        except Exception:
            img = tk.PhotoImage(master=w, data=base64.b64encode(png).decode("ascii"))
        lab = tk.Label(w, image=img, bg="white")
        lab.image = img
        lab.pack()
        lab.bind("<Button-1>", lambda e: w.destroy())

    def close(self):
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        self.app._pins_win = None
