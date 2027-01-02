"""資料清單照日期分段（v2.216.0，使用者 2026-12-31：「量測數據我希望可以用日期區分 你想想怎麼做比較美觀」）。

清單左邊一條窄的日期欄，像行事曆的議程：同一天的 run 是一塊，上面寫日期、星期、幾筆；兩天中間一條細線。捲到一天的中間，日期停在看得到的最上面那一列（不會不知道現在是哪一天）。
在真的介面上比過三種：清單裡插標題列（每一天少一列、捲過去就看不到是哪一天，選取、上下鍵、右鍵也都要避開它）、時間軸、這一種。
點一塊 = 只看那一天，再點一下回到全部；右鍵有「選這一天的全部」。照溫度排序時同一天會分開，連著的才接成一塊。
只有一天的資料庫不出現（寬度留給清單）；不想要的：清單的 ⊞ 選單關掉。
輕量：一個 Canvas，捲動、換選取的時候重畫看得到的那幾塊（十塊以內）。
"""
from __future__ import annotations

import datetime as _dt
import tkinter as tk
from bisect import bisect_right

from . import theme as T
from .colors import legible
from .widgets import Tooltip
from ..core.quiet import swallowed as _swallowed

WIDE, GAP = 48, 4                                         # 多寬、和清單隔多少（100 % 時的像素）
WEEK = "一二三四五六日"


def day_of(r):
    """這一筆是哪一天："2026-12-31"；沒有時間 → ""。"""
    return str(getattr(r, "start", "") or "")[:10]


def blocks(days):
    """days：每一列是哪一天（照清單的順序）→ [(哪一天, 從第幾列, 到第幾列（不含）)]：連著的同一天接成一塊。"""
    out = []
    for k, d in enumerate(days):
        if out and out[-1][0] == d:
            out[-1][2] = k + 1
        else:
            out.append([d, k, k + 1])
    return [tuple(b) for b in out]


def words(day, count, today=None, years=False):
    """一塊寫的三行：（12/31、週四、12 筆）；今天、昨天寫字，日期放第二行；跨年的清單第二行寫年。"""
    try:
        d = _dt.date.fromisoformat(day)
    except ValueError:
        return "—", "沒有時間", f"{count} 筆"
    today = today or _dt.date.today()
    short, gap = f"{d.month}/{d.day}", (today - d).days
    if gap in (0, 1):
        return ("今天" if gap == 0 else "昨天"), short, f"{count} 筆"
    return short, str(d.year) if years else f"週{WEEK[d.weekday()]}", f"{count} 筆"


def long_words(day):
    """「12 月 31 日 週四」（今年以外的加年）。"""
    try:
        d = _dt.date.fromisoformat(day)
    except ValueError:
        return "沒有時間的"
    return ("" if d.year == _dt.date.today().year else f"{d.year} 年 ") + f"{d.month} 月 {d.day} 日 週{WEEK[d.weekday()]}"


def short_filter(flt):
    """📅 按鈕上的字：「12/31」「12/29–30」「11/28–12/3」「7 天」；全部 → ""。"""
    if not flt:
        return ""
    if flt[0] == "days":
        return f"{flt[1]} 天"
    a, z = (flt[1], flt[1]) if flt[0] == "day" else flt[1]
    md = lambda s: f"{int(s[5:7])}/{int(s[8:10])}"      # noqa: E731
    return md(a) if a == z else f"{md(a)}–{int(z[8:10])}" if a[:7] == z[:7] else f"{md(a)}–{md(z)}"


def when(r):
    """「今天 14:10」「12/30 14:10」；沒有時間 → ""。"""
    s = str(getattr(r, "start", "") or "")
    if len(s) < 16:
        return ""
    return f"{words(s[:10], 0)[0]} {s[11:16]}"


def span_of(runs):
    """這幾筆從幾點量到幾點：「09:12–13:40」；跨過半夜的寫「22:10–隔天 03:05」；沒有時間 → ""。"""
    got = sorted(str(r.start) for r in runs if len(str(getattr(r, "start", "") or "")) >= 16)
    if not got:
        return ""
    a, z = got[0], got[-1]
    try:
        last = next(r for r in runs if str(r.start) == z)
        end = _dt.datetime.fromisoformat(z[:19]) + _dt.timedelta(seconds=float(getattr(last, "duration_s", 0) or 0))
        b = end.strftime("%H:%M") if end.date().isoformat() == z[:10] else f"隔天 {end:%H:%M}"
    except (ValueError, TypeError, OverflowError, StopIteration):
        b = z[11:16]
    return a[11:16] if b == a[11:16] else f"{a[11:16]}–{b}"


def tint(only, picked):
    """一塊的顏色：(底色, 日期, 小字)。只看這幾天的時候深一點；整塊主色太重，會搶走圖。字在每一種配色都要看得清楚（4.5：1）。"""
    acc = T.ACCENTS[only or picked or "1D"]
    fill = T.mix_color(T.CARD, acc["main"], 0.24) if only else acc["soft"] if picked else T.SUBTLE
    return fill, legible(acc["text"] if only or picked else T.TEXT, fill), legible(T.MUTED, fill)


def first_row(tr, rows):
    """看得到的第一列 → (第幾列, 位置)。捲軸的比例只當作起點：有的 Tk 把總列數多算一列，捲到後面會差一列。"""
    n = len(rows)
    at = min(int(tr.yview()[0] * n), n - 1)
    for k in (*range(at, min(at + 3, n)), *range(at - 1, max(at - 3, -1), -1)):
        box = tr.bbox(rows[k]) if k >= 0 else ""
        if box:
            while k and tr.bbox(rows[k - 1]):
                k, box = k - 1, tr.bbox(rows[k - 1])
            return k, box
    return -1, ""


class Rail:
    """app._day_rail。fill()：清單重填了；paint()：捲動、換選取。"""

    def __init__(self, app, parent, tree):
        self.app, self.tree = app, tree
        self.days, self.blocks, self.starts, self.lines, self.seen = [], [], [], [], []
        self.cv = tk.Canvas(parent, width=T.px(WIDE), bg=T.CARD, highlightthickness=0, bd=0, cursor="hand2")
        self.cv.bind("<Button-1>", self._click)
        for b in ("<Button-2>", "<Button-3>"):
            self.cv.bind(b, self._menu)
        for ev, d in (("<MouseWheel>", None), ("<Button-4>", 120), ("<Button-5>", -120)):
            self.cv.bind(ev, lambda e, d=d: self._wheel(d if d is not None else getattr(e, "delta", 0)))
        self.cv.bind("<Motion>", self._move, add="+")
        self.tip = Tooltip(self.cv, self._tip_text)
        self._over = None

    # ---------------- 內容 ----------------
    def wanted(self):
        """要不要出現：開著，而且這個資料庫量了兩天以上。"""
        a = self.app
        if a.db is None or not a.gui_settings.get("day_rail", True):
            return False
        first = None
        for r in a.all_runs:
            d = day_of(r)
            if d and first is not None and d != first:
                return True
            first = first or d
        return False

    def fill(self):
        """清單重填、換資料庫、開關。回傳有沒有出現。"""
        try:
            on = self.wanted()
            if on != bool(self.cv.winfo_manager()):
                self.cv.grid(row=0, column=0, sticky="ns", padx=(0, T.px(GAP))) if on else self.cv.grid_forget()
            if on:
                self._room()
            info = {str(r.run_id): day_of(r) for r in self.app.all_runs} if on else {}
            self.days = [info.get(i, "") for i in self.tree.get_children()] if on else []
            self.blocks = blocks(self.days)
            self.starts = [b[1] for b in self.blocks]
            self.paint()
            return on
        except (tk.TclError, AttributeError):
            _swallowed()
            return False

    def _room(self, back=False):
        """第一次出現：中間那一欄加寬同樣的寬度，清單原本看得到的欄位不會被擠掉（圖照樣要有設定的那一半以上，不夠寬的視窗不加）。back：關掉時還回去。"""
        a, extra = self.app, T.px(WIDE + GAP)
        if bool(a.gui_settings.get("day_wide")) != back or getattr(a, "_focus", None):
            return False
        try:
            W, at = int(a.root.winfo_width()), a._main_paned.get_sash(1)
            need = W * (a.PLOT_BIG_FRAC if a.big_plot() else a.PLOT_MIN_FRAC)
            if not at or W < 400 or (not back and W - at - extra < need):
                return False
            at += -extra if back else extra
            a._main_paned.set_sash(1, at)
            a.gui_settings.pop("day_wide", None) if back else a.gui_settings.update(day_wide=True)
            a.gui_settings["mid_w"] = round((at - (a._main_paned.get_sash(0) or 0)) / max(T.PX, 0.1))      # 下次打開照這個寬度
            return True
        except (tk.TclError, TypeError, ValueError):
            _swallowed()
            return False

    def runs_of(self, day):
        """現在這一類裡，那一天量的（不管清單有沒有篩選）。"""
        return [r for r in self.app._bucket_runs() if day_of(r) == day]

    # ---------------- 畫 ----------------
    def paint(self, *_a):
        cv, tr = self.cv, self.tree
        try:
            cv.delete("all")
            self.seen = []
            rows, n = (), len(self.days)
            if n and cv.winfo_manager():
                rows = tr.get_children()
            first, box = first_row(tr, rows) if n and len(rows) == n else (-1, "")
            if not box:                                    # 還沒排好、空的清單
                self._rule([])
                return 0
            y0, h, W, H = box[1], box[3], T.px(WIDE), cv.winfo_height()
            cv.create_text(W / 2, y0 / 2, text="日期", font=T.font(9, "bold"), fill=T.MUTED)
            cat = self.app.category
            today, years = _dt.date.today(), len({d[:4] for d in self.days if d}) > 1
            picked = {day_of(r) for r in self.app._selected_infos()} if self.app.db else set()
            only = (self.app._date_filter or ("",))[0] in ("day", "span")
            rules, k = [], bisect_right(self.starts, first) - 1
            while k < len(self.blocks):
                day, a, b = self.blocks[k]
                top, end = y0 + (a - first) * h, y0 + (b - first) * h
                if top >= H - 1:                           # 只露出 1 個像素的列看不到，日期也不畫（v2.230.0）
                    break
                self._block(words(day, b - a, today, years), max(top, y0), min(end, H), top < y0, end > H, h, W, tint(cat if only else "", cat if day in picked else ""))
                self.seen.append((max(top, y0), min(end, H), day, a, b))
                if top > y0 + 1:
                    rules.append(top)
                k += 1
            self._rule(rules)
            return len(self.seen)
        except (tk.TclError, ValueError, IndexError, KeyError):
            _swallowed()
            return 0

    def _block(self, text, top, end, cut_top, cut_end, h, W, colors):
        cv, g, r = self.cv, T.px(1), T.px(6)
        fill, ink, soft = colors
        x1, y0, y1 = W - 1, top + (0 if cut_top else g), end - (0 if cut_end else g)
        ra, rb = 0 if cut_top else r, 0 if cut_end else r            # 上面、下面還有的那一邊不收圓角：看得出是接著的
        pts = [ra, y0, x1 - ra, y0, x1, y0, x1, y0 + ra, x1, y1 - rb, x1, y1, x1 - rb, y1, rb, y1, 0, y1, 0, y1 - rb, 0, y0 + ra, 0, y0]
        cv.create_polygon(*pts, smooth=True, fill=fill, outline="") if ra or rb else cv.create_rectangle(0, y0, x1 + 1, y1, fill=fill, outline="")
        if ra != rb:                                                 # 平滑會把直角也磨圓：補回去
            y = y0 if not ra else y1 - r
            cv.create_rectangle(0, y, x1 + 1, y + r, fill=fill, outline="")
        room, line = end - top, T.px(15)
        cv.create_text(W / 2, top + min(h, room) / 2, text=text[0], font=T.font(10, "bold"), fill=ink)
        for k, t in enumerate(text[1:], 1):
            if room >= h / 2 + (k + 0.55) * line:
                cv.create_text(W / 2, top + h / 2 + k * line, text=t, font=T.font(8), fill=soft)

    def _rule(self, ys):
        """兩天中間的細線：畫在清單上，一條線用一個一像素高的框；不夠才建，多的收起來。"""
        color, tall = T.mix_color(T.CARD, T.MUTED, 0.55), max(1, T.px(1))
        while len(self.lines) < len(ys):
            self.lines.append(tk.Frame(self.tree, bd=0, highlightthickness=0))
        for f, y in zip(self.lines, ys):
            f.configure(bg=color)
            f.place(x=0, y=int(y), relwidth=1.0, height=tall)
        for f in self.lines[len(ys):]:
            f.place_forget()

    # ---------------- 滑鼠 ----------------
    def at(self, y):
        """這個高度是哪一塊：(哪一天, 從第幾列, 到第幾列)；不在上面 → None。"""
        return next(((d, a, b) for t, e, d, a, b in self.seen if t <= y < e), None)

    def _tip_text(self):
        got = self.at(self.cv.winfo_pointery() - self.cv.winfo_rooty())
        if not got:
            return "每一塊是同一天量的。點一塊：只看那一天"
        day, a, b = got
        runs, only = self.runs_of(day), self.app._date_filter == ("day", day)
        t = span_of(runs)
        return (f"{long_words(day)}：{b - a} 筆" + (f"（這一類共 {len(runs)} 筆）" if len(runs) != b - a else "") + (f"，{t}" if t else "")
                + ("\n點一下：回到全部日期" if only else "\n點一下：只看這一天；右鍵：選這一天的全部"))

    def _move(self, e):
        got = self.at(e.y)
        if got != self._over:                                        # 移到另一天：提示重新算
            self._over = got
            self.tip._hide()

    def _wheel(self, delta):
        if delta:
            self.tree.yview_scroll((-1 if delta > 0 else 1) * 3, "units")
        return "break"

    def _click(self, e):
        got = self.at(e.y)
        if got and got[0]:
            self.only(got[0])
        return "break"

    def only(self, day):
        """只看這一天；已經是 → 回到全部，清單停在那一天。"""
        a = self.app
        off = a._date_filter == ("day", day)
        a.set_date_filter(None if off else ("day", day))
        if off:
            k = next((s for d, s, _e in self.blocks if d == day), None)
            if k is not None:
                a.tree.yview_moveto(k / max(len(self.days), 1))
        a.status("回到全部日期" if off else f"清單只看 {long_words(day)}（再點一下日期回到全部）", "ok")
        return a._date_filter

    def pick(self, day):
        """選這一天的全部（清單現在列出來的）。"""
        ids = [i for i, d in zip(self.tree.get_children(), self.days) if d == day]
        self.tree.selection_set(ids)
        self.app.status(f"選了 {long_words(day)} 的 {len(ids)} 筆", "ok")
        return ids

    def menu(self, day):
        """右鍵選單（只建，不跳出來：自我測試用這個）。"""
        m, on = tk.Menu(self.cv, tearoff=0), self.app._date_filter == ("day", day)
        m.add_command(label="回到全部日期" if on else f"只看 {long_words(day)}", command=lambda: self.only(day))
        m.add_command(label=f"選這一天的全部（{sum(d == day for d in self.days)} 筆）", command=lambda: self.pick(day))
        m.add_separator()
        m.add_command(label="月曆…", command=self.app.date_menu)
        m.add_command(label="不要這一欄（⊞ 可以再打開）", command=lambda: self.app.set_day_rail(False))
        return m

    def _menu(self, e):
        got = self.at(e.y)
        if not got:
            return "break"
        m = self.menu(got[0])
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            try:
                m.grab_release()
            except tk.TclError:
                _swallowed()
        return "break"
