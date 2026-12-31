"""📅 月曆（v2.216.0，使用者 2026-12-31：「量測數據我希望可以用日期區分 你想想怎麼做比較美觀」）。

以前 📅 是一串日期的選單（最多二十天）。現在是一個月一張：有量的日子有顏色，那天量越多顏色越深；滑鼠移上去下面寫幾筆、幾點到幾點。
點一天 = 清單只看那天（再點一下拿掉），按住拖過去 = 一段日子；下面照舊有「最近一天／3 天／7 天（有量的）」。點旁邊、按 Esc 關掉。
只用鍵盤也可以：方向鍵走一天、一週，PgUp／PgDn 一個月，Enter 選（再按一次拿掉），Shift＋方向鍵拉一段再按 Enter。
筆數算的是現在這一類（1D／2D、磁場／閘極），和清單一樣。
"""
from __future__ import annotations

import calendar as _cal
import datetime as _dt
import time
import tkinter as tk

from . import theme as T
from .colors import contrast, legible
from .dayrail import WEEK, long_words, span_of
from .widgets import Pill, one_line, paint_now, tip_box
from ..core.quiet import swallowed as _swallowed

CELL = 34                                                 # 一格多大（100 % 時的像素）
DEEP = (0.15, 0.30, 0.50, 0.78)                           # 量得少 → 量得多：主色混多少
DEEP_DARK = (0.26, 0.40, 0.56, 0.80)                      # 深色版面：淡的要多混一點才看得到


def weeks(y, m):
    """這個月的格子：六列 × 七欄（星期一開始），不是這個月的 = None。"""
    c = _cal.Calendar(0)
    got = [[d if d.month == m else None for d in w] for w in c.monthdatescalendar(y, m)]
    return got + [[None] * 7 for _ in range(6 - len(got))]


def level(n, most):
    """一天 n 筆、最多的那天 most 筆 → 第幾級顏色（0 = 沒有量，1～4）。"""
    return 0 if n <= 0 else min(4, 1 + int(3.999 * (n - 1) / max(most - 1, 1))) if most > 1 else 4


def shade(lv, main):
    """第幾級（0～4）→ (底色, 日期的顏色)。黑字、白字挑比較清楚的，還不夠就再靠過去：以前只看底色亮不亮，中間幾級在很多配色只有 2：1。"""
    if not lv:
        return T.CARD, legible(T.FAINT, T.CARD, 3.0)
    fill = T.mix_color(T.CARD, main, (DEEP_DARK if T.DARK else DEEP)[lv - 1])
    return fill, legible(max((T.TEXT, T.CARD), key=lambda c: contrast(c, fill)), fill)


def picked(flt, days):
    """現在的篩選包含哪幾天（days：有量的日子，新的在前面）。"""
    if not flt:
        return set()
    kind, val = flt
    if kind == "day":
        return {val}
    if kind == "days":
        return set(days[:int(val)])
    return {d for d in days if val[0] <= d <= val[1]} if kind == "span" else set()


class Calendar:
    def __init__(self, app, at=None):
        self.app, self.at = app, at
        self.count = dict(app.run_days())
        self.days = sorted(self.count, reverse=True)
        self.all_days = [d for d, _n in app._all_days()]
        newest = sorted(picked(app._date_filter, self.all_days), reverse=True)[:1] or self.days[:1] or self.all_days[:1] or [_dt.date.today().isoformat()]
        self.y, self.m = int(newest[0][:4]), int(newest[0][5:7])
        self.down = self.over = self.key = None              # key：方向鍵走到哪一天
        self.cells, self.hot = {}, None
        w = self.win = tk.Toplevel(app.root)
        w.withdraw()
        w.wm_overrideredirect(True)
        box = tk.Frame(tip_box(w), bg=T.CARD, padx=T.px(12), pady=T.px(10))
        box.pack()
        head = tk.Frame(box, bg=T.CARD)
        head.pack(fill="x")
        self.prev = self._arrow(head, "‹", -1)
        self.prev.pack(side="left")
        self.next = self._arrow(head, "›", 1)
        self.next.pack(side="right")
        self.title = tk.Label(head, text="", bg=T.CARD, fg=T.TEXT, font=T.font(11, "bold"))
        self.title.pack(side="left", fill="x", expand=True)
        c = self.c = T.px(CELL)
        self.cv = tk.Canvas(box, width=7 * c, height=6 * c + T.px(22), bg=T.CARD, highlightthickness=0, bd=0, cursor="hand2")
        self.cv.pack(pady=(T.px(6), T.px(4)))
        self.info = tk.Label(box, text="", bg=T.CARD, fg=T.MUTED, font=T.font(9), anchor="w", width=1)
        self.info.pack(fill="x")
        one_line(self.info)
        self.row = tk.Frame(box, bg=T.CARD)
        self.row.pack(fill="x", pady=(T.px(8), 0))
        for ev, fn in (("<ButtonPress-1>", lambda e: self.press(self._at(e))), ("<B1-Motion>", lambda e: self.drag(self._at(e))), ("<ButtonRelease-1>", lambda e: self.release()),
                       ("<Motion>", lambda e: self.hover(self._at(e))), ("<Leave>", lambda e: self.hover(None)),
                       ("<MouseWheel>", lambda e: self.step(-1 if e.delta > 0 else 1)), ("<Button-4>", lambda e: self.step(-1)), ("<Button-5>", lambda e: self.step(1))):
            self.cv.bind(ev, fn)
        for name, day, month in (("Left", -1, 0), ("Right", 1, 0), ("Up", -7, 0), ("Down", 7, 0), ("Prior", 0, -1), ("Next", 0, 1)):
            w.bind(f"<{name}>", lambda e, a=(day, month): self.move(*a))
            w.bind(f"<Shift-{name}>", lambda e, a=(day, month): self.move(*a, grow=True))
        for name in ("Return", "KP_Enter", "space"):
            w.bind(f"<{name}>", lambda e: self.enter())
        w.bind("<Escape>", lambda e: self.close(back=True))
        w.bind("<FocusOut>", lambda e: self._left())
        self.draw()

    def _arrow(self, parent, text, step):
        b = tk.Label(parent, text=text, bg=T.CARD, fg=T.TEXT, font=T.font(14, "bold"), padx=T.px(10), cursor="hand2")
        b.bind("<Button-1>", lambda e: self.step(step))
        return b

    # ---------------- 位置、開關 ----------------
    def show(self):
        w, b = self.win, self.at
        w.update_idletasks()
        W, H, sw, sh = w.winfo_reqwidth(), w.winfo_reqheight(), w.winfo_screenwidth(), w.winfo_screenheight()
        x, y = (b.winfo_rootx(), b.winfo_rooty() + b.winfo_height() + T.px(4)) if b is not None else (sw // 3, sh // 4)
        w.wm_geometry(f"+{max(min(x, sw - W - 8), 0)}+{max(min(y, sh - H - 40), 0)}")
        w.deiconify()
        paint_now(w)
        try:
            w.focus_force()
        except tk.TclError:
            _swallowed()
        return self

    def _left(self):
        """焦點跑到別的視窗 → 關掉（自己裡面換焦點不算）。"""
        def look():
            try:
                f = self.win.focus_get() if self.alive() else None
                if self.alive() and (f is None or f.winfo_toplevel() is not self.win):
                    self.app._calendar_left = time.monotonic()
                    self.close()
            except (tk.TclError, KeyError):
                self.close()
        try:
            self.win.after(60, look)
        except tk.TclError:
            _swallowed()

    def alive(self):
        try:
            return bool(self.win.winfo_exists())
        except tk.TclError:
            return False

    def close(self, back=False):
        """back：按 Esc 關的 → 焦點回到 📅，接著按 Tab 不用從頭。"""
        if getattr(self.app, "_calendar", None) is self:
            self.app._calendar = None
        try:
            if back and self.at is not None:
                self.at.focus_force()
            self.win.destroy()
        except tk.TclError:
            _swallowed()

    # ---------------- 換月份 ----------------
    def months(self):
        """有量的第一個月、最後一個月：只在這中間翻。"""
        got = self.all_days or self.days
        now = (self.y, self.m)
        return (min([now] + [(int(d[:4]), int(d[5:7])) for d in got[-1:]]), max([now] + [(int(d[:4]), int(d[5:7])) for d in got[:1]]))

    def step(self, k):
        lo, hi = self.months()
        t = self.y * 12 + self.m - 1 + k
        now = (t // 12, t % 12 + 1)
        if lo <= now <= hi:
            self.y, self.m = now
            self.draw()
        return "break"

    # ---------------- 畫 ----------------
    def draw(self):
        cv, c, acc = self.cv, self.c, T.ACCENTS[self.app.category]
        cv.delete("all")
        self.cells = {}
        self.title.configure(text=f"{self.y} 年 {self.m} 月")
        lo, hi = self.months()
        self.prev.configure(fg=T.TEXT if (self.y, self.m) > lo else T.BORDER)
        self.next.configure(fg=T.TEXT if (self.y, self.m) < hi else T.BORDER)
        top = T.px(22)
        for k, s in enumerate(WEEK):
            cv.create_text((k + 0.5) * c, top / 2, text=s, font=T.font(8), fill=T.MUTED)
        most, on, today = max(self.count.values(), default=1), self.chosen(), _dt.date.today()
        for r, wk in enumerate(weeks(self.y, self.m)):
            for k, d in enumerate(wk):
                if d is None:
                    continue
                key, x, y, g = d.isoformat(), k * c, top + r * c, T.px(2)
                n = self.count.get(key, 0)
                fill, ink = shade(level(n, most), acc["main"])
                self._tile(x + g, y + g, x + c - g, y + c - g, fill, acc["main"] if key in on else fill)
                cv.create_text(x + c / 2, y + c / 2, text=str(d.day), font=T.font(10, "bold" if n else "normal"), fill=ink)
                if d == today:                                       # 今天：底下一條短線
                    cv.create_line(x + c * 0.36, y + c * 0.78, x + c * 0.64, y + c * 0.78, width=T.px(2), fill=ink if n else T.MUTED, capstyle="round")
                if key == self.key:                                  # 方向鍵走到這裡
                    cv.create_rectangle(x + 1, y + 1, x + c - 2, y + c - 2, outline=T.TEXT, width=max(T.px(1.5), 1))
                self.cells[key] = (x, y)
        self._pills(acc)
        self.hover(self.hot, again=True)

    def _tile(self, x0, y0, x1, y1, fill, line):
        r = T.px(6)
        p = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
        self.cv.create_polygon(*p, smooth=True, fill=fill, outline=line, width=T.px(2) if line != fill else 1)

    def _pills(self, acc):
        for w in self.row.winfo_children():
            w.destroy()
        self.pills = {}
        for text, flt in (("全部", None), ("最近一天", ("days", 1)), ("3 天", ("days", 3)), ("7 天", ("days", 7))):
            on = self.app._date_filter == flt
            p = Pill(self.row, text=text, bg=acc["main"] if on else T.SUBTLE, fg=acc.get("on", "#ffffff") if on else T.TEXT, font=T.font(9), padx=T.px(9), pady=T.px(3), cursor="hand2")
            p.pack(side="left", padx=(0, T.px(5)))
            p.bind("<Button-1>", lambda e, f=flt: self.put(f))
            self.pills[text] = p

    def chosen(self):
        """要框起來的日子：正在拖的那一段；不然是現在篩選的。"""
        if self.down and self.over:
            a, b = sorted((self.down, self.over))
            return {d for d in self.cells or self.count if a <= d <= b}
        return picked(self.app._date_filter, self.all_days)

    # ---------------- 滑鼠 ----------------
    def _at(self, e):
        return next((d for d, (x, y) in self.cells.items() if x <= e.x < x + self.c and y <= e.y < y + self.c), None)

    def text_of(self, day):
        """下面那一行：12 月 31 日 週四　12 筆　09:12–13:40。"""
        n = self.count.get(day, 0)
        if not n:
            other = dict(self.app._all_days()).get(day, 0)
            return long_words(day) + ("　這一類沒有量" + (f"（別類 {other} 筆）" if other else "") if other else "　沒有量")
        t = span_of([r for r in self.app._bucket_runs() if str(r.start or "")[:10] == day])
        return f"{long_words(day)}　{n} 筆" + (f"　{t}" if t else "")

    def hover(self, day, again=False):
        if day == self.hot and not again:
            return
        self.hot = day
        n, d = sum(self.count.values()), len(self.count)
        one_line(self.info, self.text_of(day) if day else f"共 {d} 天、{n} 筆。點一天，或拖一段").configure(fg=T.TEXT if day and self.count.get(day) else T.MUTED)

    def press(self, day):
        self.down = self.over = day

    def drag(self, day):
        if self.down and day and day != self.over:
            self.over = day
            self.draw()
            self._say_range()

    def _say_range(self):
        self.hover(None)
        a, b = sorted((self.down, self.over))
        one_line(self.info, f"{long_words(a)} 到 {long_words(b)}　{sum(n for d, n in self.count.items() if a <= d <= b)} 筆").configure(fg=T.TEXT)

    def release(self):
        a, b, self.down, self.over = self.down, self.over, None, None
        if not a:
            return None
        if a == b:
            if not self.count.get(a):                                # 沒有量的那天：不動清單
                return self.draw()
            return self.put(None if self.app._date_filter == ("day", a) else ("day", a))
        return self.put(("span", tuple(sorted((a, b)))))

    # ---------------- 鍵盤 ----------------
    def move(self, day=0, month=0, grow=False):
        """方向鍵。第一次按先停在現在看的那天（沒有就是這個月最近有量的那天）；之後走一天、一週、一個月，只在有量的月份裡。grow（Shift）：拉一段。"""
        here = f"{self.y:04d}-{self.m:02d}"
        old = self.key
        if old is None or old[:7] != here:                           # 剛打開、用滑鼠翻到別的月份
            on = [d for d in self.days if d[:7] == here]
            old, now = None, ([d for d in on if d in self.chosen()] or on or [here + "-01"])[0]
        else:
            lo, hi = self.months()
            d = _dt.date.fromisoformat(old)
            t = d.year * 12 + d.month - 1 + month
            if month and lo <= (t // 12, t % 12 + 1) <= hi:
                d = d.replace(year=t // 12, month=t % 12 + 1, day=min(d.day, _cal.monthrange(t // 12, t % 12 + 1)[1]))
            d = min(max(d + _dt.timedelta(days=day), _dt.date(*lo, 1)), _dt.date(*hi, _cal.monthrange(*hi)[1]))
            now = d.isoformat()
        self.key = now
        self.down, self.over = (self.down or old or now, now) if grow else (None, None)
        self.y, self.m = int(now[:4]), int(now[5:7])
        self.draw()
        self._say_range() if grow and self.down != now else self.hover(now, again=True)
        return "break"

    def enter(self):
        """Enter、空白鍵：只看走到的那天（再按一次拿掉）；有拉一段就是那一段。"""
        if self.key is None:
            return self.move()
        self.down, self.over = self.down or self.key, self.over or self.key
        self.release()
        return "break"

    def put(self, flt):
        """換篩選：清單馬上跟著變，月曆留著（可以一天一天點著看）。"""
        self.app.set_date_filter(flt)
        if self.alive():
            self.draw()
        return flt


def open_calendar(app):
    """按 📅：打開；已經開著 → 關掉。"""
    c = getattr(app, "_calendar", None)
    if c is not None and c.alive():
        c.close()
        return None
    if time.monotonic() - getattr(app, "_calendar_left", -9.0) < 0.4:      # 按 📅 想關掉：按下去的時候焦點先離開、已經關了，不要又打開
        app._calendar_left = -9.0
        return None
    if not getattr(app, "_calendar_bound", False):
        app._calendar_bound = True

        def outside(e):
            c = getattr(app, "_calendar", None)
            if c is not None and getattr(e, "widget", None) is not app._date_btn:      # 點主視窗別的地方：關掉（按 📅 自己會關）
                c.close()
        app.root.bind("<Button-1>", outside, add="+")
    app._calendar = Calendar(app, app._date_btn).show()
    return app._calendar
