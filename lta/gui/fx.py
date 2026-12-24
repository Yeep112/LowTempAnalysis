"""外觀效果（v2.115.0，使用者 2026-12-23：「有點陽春，加一點美感：回饋性按鈕、漸層色、動態島」）。

只用 Tk 內建的東西（PhotoImage、bind_class、ttk 的狀態），不裝套件、不開背景執行緒：
- `gradient()`：橫向漸層的小圖（一列顏色鋪滿，一次 put；有快取）。
- `GradButton`：漸層底的主要按鈕（「▶ 繪圖」）：滑過變亮、按下變深、放開閃一下。
- `GradLine`：一條漸層細線（標題列下面）。
- `install_feedback()`：所有 ttk 按鈕放開後多亮 0.1 秒（很快的點擊也看得到「有按到」）。
- `hover()`：tk 的可點標籤（小標籤、清單列）滑過換底色、按下變深。

⚙ 設定 →「外觀」的「外觀效果」關掉（gui_settings["fx"] = False）→ `ON = False`：全部回到原本的樣子
（量測電腦、舊電腦可以關）。動態島在 island.py。
"""
from __future__ import annotations

import tkinter as tk

from . import theme as T

ON = True                 # 外觀效果總開關（app 啟動、改設定時設）
FLASH_MS = 110            # 按鈕放開後多亮多久
CACHE_MAX = 48
_CORNERS: dict = {}
_CACHE: dict = {}
_ORDER: list = []
MAKES = [0]               # 真的重畫了幾張漸層（自我測試：同樣大小不重畫）


def set_on(on):
    global ON
    ON = bool(on)
    return ON


def _rgb(c):
    c = str(c or "").strip()
    if c.startswith("#") and len(c) == 7:
        try:
            return int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16)
        except ValueError:
            pass
    if c.startswith("#") and len(c) == 4:
        try:
            return tuple(int(ch * 2, 16) for ch in c[1:4])
        except ValueError:
            pass
    return 0, 0, 0


def ramp(c1, c2, n):
    """c1 → c2 平均分成 n 個顏色（'#rrggbb'）。"""
    n = max(int(n), 1)
    a, b = _rgb(c1), _rgb(c2)
    d = max(n - 1, 1)
    return ["#%02x%02x%02x" % tuple(int(round(a[i] + (b[i] - a[i]) * k / d)) for i in range(3)) for k in range(n)]


def corner_cuts(radius):
    """圓角：每一列（從上往下第 0、1、…列）左右各要挖掉幾個像素。"""
    r = max(int(radius), 0)
    out = []
    for y in range(r):
        dy = r - y - 0.5
        out.append(max(r - int(round((r * r - dy * dy) ** 0.5)), 0))
    return out


def pair(accent="1D", ratio=0.6):
    """這個主色的漸層兩端：主色 → 往另一個主色靠（1D 藍 → 紫，2D 紫 → 藍）。"""
    a = T.ACCENTS.get(accent) or next(iter(T.ACCENTS.values()))
    other = next((v for k, v in T.ACCENTS.items() if k != accent), a)
    return a["main"], T.mix_color(a["main"], other["main"], ratio)


def gradient(master, w, h, c1, c2, radius=0):
    """橫向漸層圖（w × h，左 c1 → 右 c2）；radius > 0 時四個角挖成透明（底下的顏色透出來 = 圓角）。有快取。"""
    w, h = max(int(w), 1), max(int(h), 1)
    radius = max(min(int(radius), h // 2, w // 2), 0)
    key = (str(master), w, h, c1, c2, radius)
    img = _CACHE.get(key)
    if img is not None:
        return img
    img = tk.PhotoImage(master=master, width=w, height=h)
    img.put("{" + " ".join(ramp(c1, c2, w)) + "}", to=(0, 0, w, h))
    for y, cut in enumerate(corner_cuts(radius)):
        for x in range(cut):
            for xx, yy in ((x, y), (w - 1 - x, y), (x, h - 1 - y), (w - 1 - x, h - 1 - y)):
                img.transparency_set(xx, yy, True)
    MAKES[0] += 1
    _CACHE[key] = img
    _ORDER.append(key)
    while len(_ORDER) > CACHE_MAX:
        _CACHE.pop(_ORDER.pop(0), None)
    return img


def corner(master, radius, outside, border, inside, where="nw"):
    """卡片圓角用的小圖（radius × radius）：弧線外面 = 卡片後面的底色、弧線 = 邊框色、裡面 = 卡片的顏色。
    where："nw" / "ne" / "sw" / "se"（哪一個角）。有快取。"""
    r = max(int(radius), 2)
    key = (getattr(master, "tk", None), r, outside, border, inside, where)       # v2.141.0：同一個視窗程式共用（種類有限，不和漸層搶快取）
    img = _CORNERS.get(key)
    if img is not None:
        return img
    rows = []
    for y in range(r):
        row = []
        for x in range(r):
            d = ((r - x - 0.5) ** 2 + (r - y - 0.5) ** 2) ** 0.5       # 到圓心（右下角那一點）的距離
            a, b = min(max(r - d + 0.5, 0), 1), min(max(r - 1 - d + 0.5, 0), 1)      # v2.141.0：弧線有反鋸齒，不是一格一格的
            c = inside if b >= 1 else T.mix_color(border, inside, b) if b > 0 else border
            row.append(c if a >= 1 else outside if a <= 0 else T.mix_color(outside, c, a))
        rows.append(row)
    if "e" in where:
        rows = [list(reversed(row)) for row in rows]
    if "s" in where:
        rows = list(reversed(rows))
    img = tk.PhotoImage(master=master, width=r, height=r)
    img.put(" ".join("{" + " ".join(row) + "}" for row in rows))
    MAKES[0] += 1
    _CORNERS[key] = img
    return img


def draw_empty_art(cv, w, h, accent="1D"):
    """空白畫面的小示意圖（畫在 Canvas 上）：一張色圖、一條切線、一條曲線 —— 開了資料庫之後會看到的東西。"""
    a = T.ACCENTS.get(accent) or next(iter(T.ACCENTS.values()))
    c1, c2 = pair(accent)
    cv.delete("all")
    pad = max(int(h * 0.08), 4)
    mw = int(w * 0.46)
    cols = ramp(T.mix_color(c1, T.CARD, 0.82), c2, 9)
    n = 9
    cw_, ch_ = (mw - pad) / n, (h - 2 * pad) / n
    for i in range(n):                                    # 色圖：中間亮的菱形（像干涉圖案）
        for j in range(n):
            k = max(0, 8 - int(abs(i - 4) * 1.6 + abs(j - 4) * 1.6))
            cv.create_rectangle(pad + i * cw_, pad + j * ch_, pad + (i + 1) * cw_ + 1, pad + (j + 1) * ch_ + 1,
                                fill=cols[k], outline="")
    xc = pad + 4.5 * cw_
    cv.create_line(xc, pad, xc, h - pad, fill=a["main"], width=2)          # 切線
    x0, x1 = mw + pad * 2, w - pad
    cv.create_line(x0, h - pad, x1, h - pad, fill=T.BORDER)                # 右邊：一條 IV 曲線
    cv.create_line(x0, pad, x0, h - pad, fill=T.BORDER)
    pts = []
    for t in range(41):
        u = t / 40.0 * 2 - 1
        v = 0.0 if abs(u) < 0.35 else (abs(u) - 0.35) / 0.65 * (1 if u > 0 else -1)
        pts += [x0 + (u + 1) / 2 * (x1 - x0), (h / 2) - v * (h / 2 - pad * 1.5)]
    cv.create_line(*pts, fill=a["main"], width=2, smooth=True)
    return cv


def clear_cache():
    _CACHE.clear()
    del _ORDER[:]


def shades(c1, c2):
    """一顆漸層按鈕的三種樣子：平常、滑過（亮一點）、按下（深一點）。"""
    return {"normal": (c1, c2),
            "hover": (T.mix_color(c1, "#ffffff", 0.14), T.mix_color(c2, "#ffffff", 0.14)),
            "down": (T.mix_color(c1, "#000000", 0.16), T.mix_color(c2, "#000000", 0.16))}


class GradButton(tk.Frame):
    """漸層底、圓角的主要按鈕。外觀效果關掉時是單色（主色）。可以 Tab 到、空白鍵 / Enter 觸發；`invoke()` 和 ttk 按鈕一樣。"""

    def __init__(self, parent, text, command=None, accent="1D", bg=None, radius=8, padx=16, pady=9, weight="bold", gold=False):
        self.gold = gold
        self._font = T.font(10, weight)
        import tkinter.font as tkfont
        f = tkfont.Font(font=self._font)
        super().__init__(parent, bg=bg or T.CARD, width=f.measure(text) + 2 * T.px(padx),
                         height=f.metrics("linespace") + 2 * T.px(pady), takefocus=1, highlightthickness=0)
        self.pack_propagate(False)
        self.command = command
        self.accent = accent
        self.radius = T.px(radius)
        self.state_ = "normal"
        self._inside = False
        self._flash = None
        self._img = None
        self.lab = tk.Label(self, text=text, bd=0, padx=0, pady=0, highlightthickness=0, compound="center",
                            font=self._font, cursor="hand2", bg=bg or T.CARD)
        self.lab.place(x=0, y=0, relwidth=1, relheight=1)
        for w in (self, self.lab):
            w.bind("<Enter>", self._enter)
            w.bind("<Leave>", self._leave)
            w.bind("<ButtonPress-1>", self._press)
            w.bind("<ButtonRelease-1>", self._release)
        self.bind("<Configure>", lambda e: self.paint())
        self.bind("<KeyRelease-space>", lambda e: self.invoke())
        self.bind("<Return>", lambda e: self.invoke())
        self.bind("<FocusIn>", lambda e: self.paint())
        self.bind("<FocusOut>", lambda e: self.paint())
        self.paint()

    # ttk 按鈕的常用介面
    def invoke(self):
        if self.command is not None:
            return self.command()
        return None

    def cget(self, key):
        if key in ("text", "font"):
            return self.lab.cget(key)
        return super().cget(key)

    def set_accent(self, accent):
        if accent != self.accent:
            self.accent = accent
            self.paint()

    def colors(self):
        a = T.ACCENTS.get(self.accent) or next(iter(T.ACCENTS.values()))
        if not ON:
            return {"normal": (a["main"], a["main"]), "hover": (a["dark"], a["dark"]), "down": (a["dark"], a["dark"])}
        if self.gold:                                    # v2.141.0：主要動作是鍍金的（整個畫面只有這一個）
            return shades(T.mix_color(T.GOLD, "#ffffff", 0.10), T.mix_color(T.GOLD, T.GOLD_DARK, 0.45))
        return shades(*pair(self.accent))

    def paint(self):
        try:
            w, h = self.winfo_width(), self.winfo_height()
            if w <= 1 or h <= 1:
                w = int(self.winfo_pixels(str(super().cget("width"))))
                h = int(self.winfo_pixels(str(super().cget("height"))))
            a = T.ACCENTS.get(self.accent) or next(iter(T.ACCENTS.values()))
            c1, c2 = self.colors()[self.state_]
            self._img = gradient(self, w, h, c1, c2, self.radius)
            self.lab.configure(image=self._img, fg=T.GOLD_INK if self.gold and ON else a.get("on", "#ffffff"), bg=super().cget("bg"))
        except tk.TclError:
            pass

    def _set(self, state):
        if state != self.state_:
            self.state_ = state
            self.paint()

    def _enter(self, _e=None):
        self._inside = True
        if self._flash is None:
            self._set("hover")

    def _leave(self, _e=None):
        self._inside = False
        if self._flash is None:
            self._set("normal")

    def _press(self, _e=None):
        self._inside = True
        self._set("down")
        try:
            self.focus_set()
        except tk.TclError:
            pass

    def _release(self, e=None):
        inside = self._inside
        if e is not None:
            try:
                x, y = e.x_root - self.winfo_rootx(), e.y_root - self.winfo_rooty()
                inside = 0 <= x < self.winfo_width() and 0 <= y < self.winfo_height()
            except tk.TclError:
                pass
        if not inside:
            self._set("normal")
            return
        if ON:                                           # 放開後多亮一下：很快的點擊也看得到「有按到」
            self._set("down")
            self._cancel_flash()
            try:
                self._flash = self.after(FLASH_MS, self._flash_done)
            except tk.TclError:
                self._flash = None
        else:
            self._set("hover")
        self.invoke()

    def _cancel_flash(self):
        if self._flash is not None:
            try:
                self.after_cancel(self._flash)
            except tk.TclError:
                pass
            self._flash = None

    def _flash_done(self):
        self._flash = None
        try:
            if self.winfo_exists():
                self._set("hover" if self._inside else "normal")
        except tk.TclError:
            pass


class GradLine(tk.Label):
    """一條漸層細線（跟著寬度重畫）。外觀效果關掉時是單色的線。"""

    def __init__(self, parent, c1, c2, height=3, off_color=None):
        super().__init__(parent, bd=0, padx=0, pady=0, highlightthickness=0, bg=off_color or c1)
        self.c1, self.c2, self.h = c1, c2, max(int(height), 1)
        self.off_color = off_color or c1
        self._img = None
        self._gw = 0
        self.configure(height=1)
        self.bind("<Configure>", self._resize)
        self.paint(1)

    def set_colors(self, c1, c2):
        if (c1, c2) != (self.c1, self.c2):
            self.c1, self.c2 = c1, c2
            self.paint(self._gw or 1)

    def _resize(self, e):
        if e.width != self._gw:
            self.paint(e.width)

    def paint(self, w):
        self._gw = max(int(w), 1)
        try:
            if ON:
                # 寬度用 8 的倍數：拉視窗時不會每一個像素都重畫一張
                wq = ((self._gw + 7) // 8) * 8
                self._img = gradient(self, wq, self.h, self.c1, self.c2)
            else:
                self._img = gradient(self, 8, self.h, self.off_color, self.off_color)
            self.configure(image=self._img, anchor="w")
        except tk.TclError:
            pass


# ---------------------------------------------------------------------------
# 回饋：ttk 按鈕、tk 的可點標籤
# ---------------------------------------------------------------------------
BUTTON_CLASSES = ("TButton",)


def _flash_pressed(event):
    """ttk 按鈕放開後再維持「按下」的樣子一下（ttk 自己的指令已經跑完）。"""
    if not ON:
        return
    w = event.widget
    try:
        if not w.winfo_exists() or w.instate(["disabled"]):
            return
        w.state(["pressed"])

        def back(w=w):
            try:
                if w.winfo_exists():
                    w.state(["!pressed"])
            except tk.TclError:
                pass
        w.after(FLASH_MS, back)
    except (tk.TclError, AttributeError):
        pass


def install_feedback(root):
    """所有 ttk 按鈕：放開後多亮 0.1 秒。接在 ttk 自己的動作後面（add="+"），不改按鈕原本的行為。"""
    if getattr(root, "_lta_fx_feedback", False):
        return False
    for cls in BUTTON_CLASSES:
        root.bind_class(cls, "<ButtonRelease-1>", _flash_pressed, add="+")
    root._lta_fx_feedback = True
    return True


def hover(widget, normal=None, over=None, down=None, also=(), active=None):
    """tk 的可點元件（Label / Frame）：滑過換底色、按下變深、放開回到滑過的顏色。
    normal / over / down 可以是顏色或回傳顏色的函式（主題、選取狀態會變）；active() 回傳 True 時不動（正在選的那個自己上色）。
    also：一起換底色的子元件。外觀效果關掉時只有原本的樣子。"""
    def val(v, default):
        v = v() if callable(v) else v
        return v or default

    def paint(color):
        for w in (widget,) + tuple(also):
            try:
                w.configure(bg=color)
            except tk.TclError:
                pass

    def skip():
        try:
            return (not ON) or bool(active and active())
        except Exception:
            return True

    def enter(_e=None):
        if not skip():
            paint(val(over, T.HOVER))

    def leave(_e=None):
        if not skip():
            paint(val(normal, T.CHIP))

    def press(_e=None):
        if not skip():
            paint(val(down, T.mix_color(val(over, T.HOVER), T.TEXT, 0.10)))

    def release(_e=None):
        if not skip():
            try:
                widget.after(FLASH_MS, lambda: (not skip()) and paint(val(over if _inside(widget) else normal,
                                                                         T.HOVER if _inside(widget) else T.CHIP)))
            except tk.TclError:
                pass

    for w in (widget,) + tuple(also):
        w.bind("<Enter>", enter, add="+")
        w.bind("<Leave>", leave, add="+")
        w.bind("<ButtonPress-1>", press, add="+")
        w.bind("<ButtonRelease-1>", release, add="+")
    return widget


def _inside(widget):
    try:
        x, y = widget.winfo_pointerxy()
        x0, y0 = widget.winfo_rootx(), widget.winfo_rooty()
        return x0 <= x < x0 + widget.winfo_width() and y0 <= y < y0 + widget.winfo_height()
    except tk.TclError:
        return False
