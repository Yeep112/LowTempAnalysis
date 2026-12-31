"""動態島（v2.115.0，使用者 2026-12-23）：圖區上方中間一顆浮動的膠囊。

平常縮成一小條；讀資料、畫圖、存圖、量測進行中時展開，寫現在在做什麼（「讀取資料 3/7」「✓ 已存圖」「● 量測中 45%」），
做完自己縮回去。狀態列照舊（完整的文字在那裡），這裡只是眼睛不用移到最下面。

輕量：一個 tk.Canvas、沒有背景執行緒；展開 / 縮回是 5 格的小動畫（自我測試時不動畫，直接到位）。
⚙ 設定 →「外觀效果」關掉就不顯示。
"""
from __future__ import annotations
from ..core.quiet import swallowed as _swallowed

import os
import tkinter as tk

from . import theme as T
from . import fx
from .widgets import paint_now, text_width

IDLE_W, IDLE_H = 54, 6          # 平常：一小條
OPEN_H = 26                     # 展開的高度
MAX_CHARS = 44                  # 放不下的字變「…」（完整的在狀態列）
SHOW_MS = {"ok": 2600, "warn": 3600, "error": 4500, "info": 2200}
FRAMES, FRAME_MS = 5, 16
DOT = {"ok": "#34d399", "warn": "#fbbf24", "error": "#f87171", "busy": "#fbbf24", "info": "#93c5fd", "live": "#f87171"}


def clip(text, n=MAX_CHARS):
    """一行、最多 n 個字（多的變「…」）。"""
    s = " ".join(str(text or "").split())
    return s if len(s) <= n else s[: max(n - 1, 1)] + "…"


def busy_text(k, n, text):
    s = clip(text, MAX_CHARS - 8)
    return f"{s}　{k}/{n}" if n else s


def colors():
    """膠囊的底色、字色、進度條底：跟主題反過來（淺色主題是深色膠囊，深色主題是淺色膠囊）。"""
    return T.mix_color(T.TEXT, T.CARD, 0.06), T.CARD, T.mix_color(T.CARD, T.TEXT, 0.45)


def idle_color():
    """縮著的時候：淡一點，不搶眼。"""
    return T.mix_color(T.TEXT, T.CARD, 0.72)


class Island:
    """app.island。show(文字, kind) 顯示一下就縮回去；busy(k, n, 文字) 顯示進度直到 busy(None)；
    live(文字, 比例) 一直顯示（量測中）直到 live(None)。"""

    def __init__(self, parent, bg=None, animate=None):
        self.parent = parent
        self.bg = bg or T.CARD
        self.animate = (not os.environ.get("LTA_SELFTEST")) if animate is None else bool(animate)
        self.cv = tk.Canvas(parent, width=T.px(IDLE_W), height=T.px(IDLE_H), bg=self.bg, highlightthickness=0, bd=0)
        self.w = self.w_to = T.px(IDLE_W)
        self.h = self.h_to = T.px(IDLE_H)
        self.text = ""                  # 現在寫的字（"" = 縮著）
        self.kind = "info"
        self.frac = None                # 進度 0–1（None = 沒有進度條）
        self._busy = None               # (text, frac)
        self._live = None               # (text, frac)
        self._msg = None                # (text, kind)：短暫的訊息
        self._hide_job = None
        self._anim_job = None
        self.shown = False
        self.log = []                   # 最近顯示過的（自我測試、除錯用）
        self.cv.bind("<Button-1>", self._click)
        self.on_click = None
        self.free = None                # 函式 → ([(左, 右, 上), …], 都放不下時蓋在哪一塊上 (左, 右, 上, 標題的右邊))：展開時可以用的位置（v2.166.0：標題右邊、小字那一列的右邊，不蓋住標題）
        self._at = (0.5, 0, None)
        self._w_min = 0                 # 蓋在右上角小標籤上面時，至少和它們一樣寬（不要露出半截）
        self._move_job = None
        self._later_job = None
        parent.bind("<Configure>", self._parent_moved, add="+")
        self.draw()

    # ---------------- 顯示 / 隱藏 ----------------
    def place(self):
        if not fx.ON:
            self.hide()
            return
        try:
            self._at = (0.5, 0, None)
            self.cv.place(in_=self.parent, relx=0.5, x=0, y=T.px(2), anchor="n")
            tk.Misc.tkraise(self.cv)                     # （Canvas.lift 是畫布裡的圖形用的，這裡要抬整個元件）
            self.shown = True
        except tk.TclError:
            pass

    def hide(self):
        try:
            self.cv.place_forget()
        except tk.TclError:
            pass
        self.shown = False

    def retheme(self, bg=None):
        self.bg = bg or T.CARD
        try:
            self.cv.configure(bg=self.bg)
        except tk.TclError:
            pass
        self.draw()

    # ---------------- 三種內容 ----------------
    def show(self, text, kind="ok", ms=None):
        """短暫的訊息（✓ 已存圖…）：顯示幾秒後回到進度 / 量測中 / 縮起來。"""
        if not text:
            return
        kind = kind if kind in SHOW_MS else "info"
        self._msg = (clip(text), kind)
        self.log.append((kind, self._msg[0]))
        del self.log[:-30]
        self._cancel_hide()
        try:
            self._hide_job = self.cv.after(int(ms or SHOW_MS[kind]), self._msg_done)
        except tk.TclError:
            self._hide_job = None
        self._refresh()

    def _msg_done(self):
        self._cancel_hide()                              # 提早收起來的話，原本的倒數也要停：不然會把下一則訊息關掉（v2.166.0）
        self._msg = None
        self._refresh()

    def busy(self, k=None, n=None, text=""):
        """進度（讀資料、畫圖）：busy(3, 7, "讀取資料")；busy(None) = 做完。"""
        if k is None:
            self._busy = None
        else:
            self._busy = (busy_text(k, n, text), (float(k) / n) if n else None)
        self._refresh()

    def live(self, text=None, frac=None):
        """一直顯示的狀態（量測中）：live("量測中 run 12", 0.45)；live(None) = 結束。"""
        self._live = None if not text else (clip(text), None if frac is None else max(0.0, min(float(frac), 1.0)))
        self._refresh()

    def state(self):
        """現在顯示的是哪一種："msg" / "busy" / "live" / "idle"。"""
        return "msg" if self._msg else "busy" if self._busy else "live" if self._live else "idle"

    # ---------------- 畫 ----------------
    def _recheck(self):
        self._later_job = None
        if self.text and self.shown:
            self._refresh(again=True)

    def _refresh(self, again=False):
        if self._msg:
            self.text, self.kind, self.frac = self._msg[0], self._msg[1], None
        elif self._busy:
            self.text, self.kind, self.frac = self._busy[0], "busy", self._busy[1]
        elif self._live:
            self.text, self.kind, self.frac = self._live[0], "live", self._live[1]
        else:
            self.text, self.kind, self.frac = "", "info", None
        self._fit_free()
        if self.text and self.shown and not again and self._later_job is None and self.free is not None:
            try:                                         # 剛好在重排標題列的時候出現（換功能、換大小）：量到的是排到一半的位置 → 0.25 秒後再看一次（v2.166.0）
                self._later_job = self.cv.after(250, self._recheck)
            except tk.TclError:
                self._later_job = None
        self.w_to, self.h_to = self.size_for(self.text)
        self.w_to = max(self.w_to, self._w_min)
        open_ = bool(self.text) and self.h >= T.px(OPEN_H) - 2      # 已經展開著，只是換字（3/8 → 4/8）：直接換。以前每換一次字就重跑一次展開的動畫，中間沒有字，算的時候一直閃（v2.216.0）
        if not self.animate or not self.shown or open_:
            self._cancel_anim()
            self.w, self.h = self.w_to, self.h_to
            self.draw()
        elif self._anim_job is None:
            self._step(FRAMES)
        # 動畫正在跑：下一格會用新的目標大小

    MIN_FREE = 150                                      # 空位比這個窄就不擠了，照舊放正中間

    def _fit_free(self):
        """展開時放在標題右邊的空位；標題太長就放它下面小字那一列的右邊；都放不下（窄視窗）就蓋在右上角的小標籤上，標題照樣看得到。
        字太長照空位剪短（完整的在狀態列）。縮回去時回到正中間。"""
        self._w_min = 0
        if not self.shown:
            return
        at = 0.5, 0, None
        try:
            rooms, cover = self.free() if self.text and self.free is not None else ((), None)
            rooms = [r for r in rooms if r[1] - r[0] >= T.px(self.MIN_FREE)]
            if rooms or cover:
                font = T.font(9, "bold")
                need = text_width(font, self.text) + T.px(46)
                if rooms:
                    x0, x1, y = next((r for r in rooms if r[1] - r[0] >= need), None) or max(rooms, key=lambda r: r[1] - r[0])
                else:
                    x0, x1, y, edge = cover
                    self._w_min = int(x1 - x0)
                    x0 = min(x0, max(edge, x1 - max(0.5 * self.parent.winfo_width(), T.px(self.MIN_FREE))))        # 字長一點：往左最多到標題的右邊
                if need > x1 - x0:
                    from ..core.textfit import fit_text
                    self.text = fit_text(self.text, x1 - x0 - T.px(46), lambda t: text_width(font, t))
                if len(self.text.strip("… ✓⚠✗")) < 3:                    # 圖那一欄拉到非常窄：只剩「…」沒有意義，也會蓋住標題 → 不展開（狀態列照樣有完整的）
                    self.text, self._w_min = "", 0
                else:
                    w = max(text_width(font, self.text) + T.px(46), self._w_min)
                    mid = self.parent.winfo_width() / 2.0 if rooms else x1 - w / 2.0
                    at = 0, int(min(max(mid, x0 + w / 2.0), x1 - w / 2.0)), int(y)
            if at != self._at:
                self._at = at
                self.cv.place_configure(relx=at[0], x=at[1], y=T.px(2) if at[2] is None else at[2])
        except (tk.TclError, TypeError, ValueError):
            _swallowed()

    def settle(self):
        """動畫直接走到底、馬上畫出來（v2.172.0）：接下來主執行緒要忙，不然會停在展開到一半、還沒有字的樣子。"""
        if self._anim_job is None and (self.w, self.h) == (self.w_to, self.h_to):
            return
        self._cancel_anim()
        self.w, self.h = self.w_to, self.h_to
        self.draw()
        paint_now(self.cv)

    def _parent_moved(self, _e=None):
        """右欄變寬變窄（離開專注模式、拖分隔線）：展開著的話重新找空位。"""
        if self.text and self.shown and self._move_job is None:
            try:
                self._move_job = self.cv.after(30, self._moved)
            except tk.TclError:
                self._move_job = None

    def _moved(self):
        self._move_job = None
        if self.text:
            self._refresh()

    def size_for(self, text):
        if not text:
            return T.px(IDLE_W), T.px(IDLE_H)
        try:
            tw = text_width(T.font(9, "bold"), text)
        except tk.TclError:
            tw = 8 * len(text)
        return tw + T.px(46), T.px(OPEN_H)

    def _step(self, left):
        self._anim_job = None
        if left <= 1:
            self.w, self.h = self.w_to, self.h_to
        else:                                           # 每一格走剩下的一半多一點：先快後慢
            self.w += int(round((self.w_to - self.w) * 0.45))
            self.h += int(round((self.h_to - self.h) * 0.45))
        self.draw(full=(left <= 1))
        if left > 1:
            try:
                self._anim_job = self.cv.after(FRAME_MS, lambda: self._step(left - 1))
            except tk.TclError:
                self._anim_job = None

    def draw(self, full=True):
        cv = self.cv
        try:
            w, h = max(int(self.w), 2), max(int(self.h), 2)
            cv.configure(width=w, height=h)
            cv.delete("all")
            pill, fg, track = colors()
            r = h / 2.0
            cv.create_line(r, r, max(w - r, r + 0.5), r, width=h, capstyle="round",
                           fill=pill if (self.text or self.w_to > T.px(IDLE_W)) else idle_color())
            if not self.text or not full or h < T.px(OPEN_H) - 2:
                return
            dot = DOT.get(self.kind, DOT["info"])
            d = T.px(4)
            cx = T.px(14)
            cv.create_oval(cx - d, r - d, cx + d, r + d, fill=dot, outline="")
            cv.create_text(cx + d + T.px(7), r - (T.px(2) if self.frac is not None else 0), text=self.text, anchor="w", fill=fg,
                           font=T.font(9, "bold"))
            if self.frac is not None:                   # 進度：膠囊底部一條細線
                x0, x1, y = T.px(14), w - T.px(14), h - T.px(4)
                cv.create_line(x0, y, x1, y, width=2, fill=track, capstyle="round")
                cv.create_line(x0, y, x0 + (x1 - x0) * self.frac, y, width=2, fill=dot, capstyle="round")
        except tk.TclError:
            pass

    # ---------------- 其他 ----------------
    def _click(self, _e=None):
        if self.on_click is not None:
            try:
                self.on_click()
            except Exception:
                _swallowed()

    def _cancel_hide(self):
        if self._hide_job is not None:
            try:
                self.cv.after_cancel(self._hide_job)
            except tk.TclError:
                pass
            self._hide_job = None

    def _cancel_anim(self):
        if self._anim_job is not None:
            try:
                self.cv.after_cancel(self._anim_job)
            except tk.TclError:
                pass
            self._anim_job = None

    def stop(self):
        self._cancel_hide()
        self._cancel_anim()
        for name in ("_move_job", "_later_job"):
            job = getattr(self, name)
            if job is not None:
                try:
                    self.cv.after_cancel(job)
                except tk.TclError:
                    pass
                setattr(self, name, None)
