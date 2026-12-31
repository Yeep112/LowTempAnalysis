"""可以捲的地方，邊緣看得出「還有東西」（v2.216.0，使用者 2026-12-31 傳來的介面技巧：Edge fade、Sticky header）。

以前捲動區的邊直接把字切一半；沒有捲軸的地方（左邊那一排功能圖示）看不出下面還有。
  · Edges：那一邊還有東西 → 靠邊一條淡淡的陰影（8 px，最邊上深 12 %，往裡面淡到沒有），捲到底就不見。點它一下捲一頁。
  · StickyHead：文字結果的表捲下去之後，表頭留在最上面（十個溫度、十三欄，捲一下就不知道哪一欄是什麼）。
陰影和「字一格一格淡掉」兩種並排看過：後者在 100 % 的螢幕上像雜訊，所以用陰影。
輕量：只在「那一邊還有沒有東西」變的時候動一次，捲動途中不做事；一條陰影是八條線，不用圖。
"""
from __future__ import annotations

import tkinter as tk

from . import theme as T

HIGH = 8                                                  # 陰影多寬（100 % 時的像素）
DEEP = 0.12                                               # 最邊上多深（深色版面用黑色、深一點才看得到）
EPS = 0.002                                               # 差不到千分之二（一千像素高的內容差 2 px）當作捲到底了
SIDES = ("top", "bottom", "left", "right")


def tones(bg, n, dark=None):
    """從裡面到最邊上的 n 個顏色：先慢後快（平方），看起來才像光線被擋住，不是一條灰的。"""
    dark = T.DARK if dark is None else dark
    ink, deep = ("#000000", 0.42) if dark else (T.TEXT, DEEP)
    return [T.mix_color(bg, ink, deep * ((k + 1) / n) ** 2) for k in range(n)]


class Edges:
    """host：會捲的元件（Canvas、Text、Listbox）；陰影放在它裡面、蓋在內容上。bg：底色（可以給函式）。"""

    def __init__(self, host, bg=None):
        self.host, self._bg, self.on, self.strip, self.gap = host, bg, {}, {}, 0
        self.pad = tuple(int(host.winfo_pixels(host.cget(k))) for k in ("padx", "pady")) if isinstance(host, tk.Text) else (0, 0)      # 文字框裡 place 從內距裡面算起：往外推回邊上

    def _color(self):
        c = self._bg() if callable(self._bg) else self._bg
        return "#%02x%02x%02x" % tuple(v >> 8 for v in self.host.winfo_rgb(c or self.host.cget("bg")))      # 「white」這種名字也可以

    def y(self, first, last):
        a, b = float(first), float(last)
        self._set("top", a > EPS and b - a < 1)
        self._set("bottom", b < 1 - EPS)

    def x(self, first, last):
        a, b = float(first), float(last)
        self._set("left", a > EPS and b - a < 1)
        self._set("right", b < 1 - EPS)

    def _set(self, side, on):
        if self.on.get(side, False) == on:
            return
        self.on[side] = on
        try:
            if not on:
                self.strip[side].place_forget()
                return
            cv = self.strip.get(side) or self._make(side)
            self._place(side, cv)
        except (tk.TclError, KeyError):
            pass

    def _place(self, side, cv):
        n, (px, py) = cv._lta_n, self.pad
        cv.configure(**({"height": n} if side in ("top", "bottom") else {"width": n}))
        cv.place(**{"top": dict(x=-px, y=self.gap - py, relwidth=1.0, width=2 * px), "bottom": dict(x=-px, rely=1.0, y=py - n, relwidth=1.0, width=2 * px),
                    "left": dict(x=-px, y=-py, relheight=1.0, height=2 * py), "right": dict(relx=1.0, x=px - n, y=-py, relheight=1.0, height=2 * py)}[side])

    def _make(self, side):
        bg, n = self._color(), max(T.px(HIGH), 4)
        flat = side in ("top", "bottom")
        cv = self.strip[side] = tk.Canvas(self.host, bg=bg, highlightthickness=0, bd=0, cursor="arrow", **({"height": n} if flat else {"width": n}))
        cv._lta_n = n
        cv._lta_edge = side
        for k, c in enumerate(tones(bg, n)):
            at = k if side in ("bottom", "right") else n - 1 - k
            cv.create_line(*((0, at, 9999, at) if flat else (at, 0, at, 9999)), fill=c)
        for ev, d in (("<MouseWheel>", None), ("<Button-4>", 120), ("<Button-5>", -120)):
            cv.bind(ev, lambda e, d=d: self._wheel(d if d is not None else getattr(e, "delta", 0)))
        cv.bind("<Button-1>", lambda e: self._page(side))
        return cv

    def _wheel(self, delta):
        """滑鼠剛好停在那一條上也要能捲。"""
        if delta:
            self.host.yview_scroll((-1 if delta > 0 else 1) * 2, "units")
        return "break"

    def _page(self, side):
        view = self.host.yview_scroll if side in ("top", "bottom") else self.host.xview_scroll
        view(-1 if side in ("top", "left") else 1, "pages")
        return "break"

    def push(self, gap):
        """最上面多了留著的表頭：上面那一條往下移。"""
        if gap != self.gap:
            self.gap = gap
            if self.on.get("top"):
                self._place("top", self.strip["top"])


def attach(host, yset=None, xset=None, bg=None, sticky=False):
    """接上捲動：host 的 yscrollcommand / xscrollcommand 由這裡設定（捲軸照舊跟著動）。回傳 Edges。"""
    e = host._lta_edges = Edges(host, bg)
    head = host._lta_sticky = StickyHead(host) if sticky else None

    def y(a, b):
        if yset is not None:
            yset(a, b)
        e.y(a, b)
        if head is not None:
            head.soon()

    def x(a, b):
        if xset is not None:
            xset(a, b)
        e.x(a, b)
        if head is not None:
            head.soon()
    host.configure(yscrollcommand=y)
    if xset is not None:
        host.configure(xscrollcommand=x)
    return e


class StickyHead:
    """文字框裡的表（textdress 標的 dhead、drow）：表頭捲出去、下面還有兩列以上 → 表頭留在最上面。"""

    def __init__(self, t):
        self.t, self.clip, self.inner, self.now, self._job = t, None, None, None, None

    def soon(self):
        if self._job is None:
            try:
                self._job = self.t.after_idle(self.refresh)
            except tk.TclError:
                self._job = None

    def wanted(self):
        """要留著的表頭是第幾行；不用 → None。"""
        t = self.t
        top = t.index("@0,0 linestart")
        names = t.tag_names(top)
        if "dhead" in names:                               # 表頭自己在最上面，可是被切掉一截
            d = t.dlineinfo(top)
            row = top if d is not None and d[1] < 0 else None
            return None if row is None else int(row.split(".")[0])
        if "drow" not in names:
            return None
        head, body = t.tag_prevrange("dhead", top), t.tag_prevrange("drow", f"{top} +1c")
        if not head or not body or t.compare(head[1], "!=", body[0]) or t.compare(f"{top} +2 lines", ">", body[1]):
            return None                                    # 沒有表頭的清單；只剩最後一列（留著表頭反而蓋住它）
        n = t.count(head[0], f"{head[0]} lineend", "displaylines")
        n = n[0] if isinstance(n, tuple) else n or 0
        return None if n else int(str(head[0]).split(".")[0])      # 表頭自己就換行了（窄的視窗）：不留

    def refresh(self):
        self._job = None
        t = self.t
        try:
            k = self.wanted()
            if k is None:
                if self.now is not None:
                    self.now = None
                    self.clip.place_forget()
                    self._push(0)
                return None
            text = t.get(f"{k}.0", f"{k}.end")
            tabs = next((t.tag_cget(n, "tabs") for n in t.tag_names(f"{k}.0") if n.startswith("tabs")), "")
            d = t.dlineinfo("@0,0")
            sig = (k, text, str(tabs), d[0] if d else 0)
            if sig == self.now:
                return k
            self._show(text, tabs, d[0] if d else 0)
            self.now = sig
            return k
        except (tk.TclError, TypeError, IndexError):
            return None

    def _show(self, text, tabs, x):
        t = self.t
        if self.clip is None:
            bg = str(t.tag_cget("dhead", "background")) or T.TEXT_BG
            self.clip = tk.Frame(t, bg=bg, cursor="arrow")
            self.inner = tk.Text(self.clip, height=1, width=1, wrap="none", bd=0, highlightthickness=0, padx=0, pady=0, bg=bg, fg=str(t.tag_cget("dhead", "foreground")) or T.MUTED,
                                 font=t.cget("font"), cursor="arrow", takefocus=0, spacing1=t.tag_cget("dhead", "spacing1") or 0, spacing3=t.tag_cget("dhead", "spacing3") or 0)
            line = tk.Frame(self.clip, bg=T.BORDER, height=1)
            line.place(x=0, rely=1.0, y=-1, relwidth=1.0, height=1)
            self.inner.bindtags((str(self.inner), "all"))      # 只是給人看的：不能選、不能打字
            for w in (self.clip, self.inner):
                for ev, dd in (("<MouseWheel>", None), ("<Button-4>", 120), ("<Button-5>", -120)):
                    w.bind(ev, lambda e, dd=dd: t._lta_edges._wheel(dd if dd is not None else getattr(e, "delta", 0)))
        i = self.inner
        i.configure(state="normal", tabs=tabs or "")
        if i.get("1.0", "end-1c") != text:
            i.delete("1.0", "end")
            i.insert("1.0", text)
        i.configure(state="disabled")
        import tkinter.font as tkfont
        h = tkfont.Font(root=t, font=t.cget("font")).metrics("linespace") + int(i.winfo_pixels(i.cget("spacing1"))) + int(i.winfo_pixels(i.cget("spacing3")))
        px, py = t._lta_edges.pad
        rim = int(t.winfo_pixels(t.cget("highlightthickness"))) + int(t.winfo_pixels(t.cget("bd")))
        self.clip.place(x=-px, y=-py, relwidth=1.0, width=2 * px, height=h + 1)
        i.place(x=x - rim, y=0, width=max(t.winfo_screenwidth(), 2000) + abs(int(x)), height=h)
        self.clip.lift()
        self._push(h + 1)

    def _push(self, gap):
        e = getattr(self.t, "_lta_edges", None)
        if e is not None:
            e.push(gap)
