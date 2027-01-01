"""清單左邊的括號：哪幾筆是同一次量測（v2.224.0，使用者 2027-01-01「可以在資料那邊想辦法標註一下哪些是同時做的一筆量測的嗎 另外有時量測也會隔日」）。

一次量測的幾筆（+I、−I、好幾趟）用一個括號框起來，旁邊的數字是第幾趟；認法在 core/rounds（不讀資料）。
點括號 = 整組一起選（被篩選藏起來的也找出來），再點一下只留那一趟；右鍵有選單。隔日的照樣框在一起（日期那一欄照日曆日分），滑鼠移上去寫從哪天幾點到哪天幾點。
照溫度排序、篩選之後同一次的分開了：連著的才畫成一段，那一段不是頭尾的不收口（看得出還有別的）。
輕量：一個窄的 Canvas，只畫看得到的那幾列；沒有這種資料的檔案不出現。
"""
from __future__ import annotations

import datetime as _dt
import tkinter as tk

from . import theme as T
from .colors import legible
from .dayrail import first_row
from .widgets import Tooltip
from ..core import rounds as RD
from ..core.quiet import swallowed as _swallowed

WIDE = 24


def at_time(sec, other=None):
    """「1/2 03:05」；和 other 同一天的只寫幾點。"""
    d = _dt.datetime.fromtimestamp(sec)
    same = other is not None and _dt.datetime.fromtimestamp(other).date() == d.date()
    return f"{d:%H:%M}" if same else f"{d.month}/{d.day} {d:%H:%M}"


def span(s):
    """從什麼時候量到什麼時候：「1/1 22:10 → 1/2 03:05（跨過半夜）」。"""
    if s.end != s.end:
        return f"{at_time(s.start)} 開始（還在量，或是中斷了）"
    over = _dt.datetime.fromtimestamp(s.start).date() != _dt.datetime.fromtimestamp(s.end).date()
    return f"{at_time(s.start)} → {at_time(s.end, s.start)}" + ("（跨過半夜）" if over else "")


def runs_text(ids):
    """「12、13」；連續三筆以上「12–19」。"""
    ids = sorted(ids)
    return f"{ids[0]}–{ids[-1]}" if len(ids) > 2 and ids[-1] - ids[0] == len(ids) - 1 else "、".join(map(str, ids))


class Rail:
    """app._set_rail。fill()：清單重填了、範圍讀完了；paint()：捲動、換選取。"""

    def __init__(self, app, parent, tree):
        self.app, self.tree = app, tree
        self.sets, self.segs, self.seen, self._over = {}, [], [], None
        self.cv = tk.Canvas(parent, width=T.px(WIDE), bg=T.CARD, highlightthickness=0, bd=0, cursor="hand2")
        self.cv.bind("<Button-1>", self._click)
        for b in ("<Button-2>", "<Button-3>"):
            self.cv.bind(b, self._menu)
        for ev, d in (("<MouseWheel>", None), ("<Button-4>", 120), ("<Button-5>", -120)):
            self.cv.bind(ev, lambda e, d=d: self._wheel(d if d is not None else getattr(e, "delta", 0)))
        self.cv.bind("<Motion>", self._move, add="+")
        self.tip = Tooltip(self.cv, self._tip_text)

    # ---------------- 內容 ----------------
    def fill(self):
        """清單重填、換資料庫、開關。回傳有沒有出現。"""
        try:
            a = self.app
            self.sets = RD.find(a.all_runs) if a.db is not None and a.gui_settings.get("set_rail", True) else {}
            rows, segs = [int(i) for i in self.tree.get_children()] if self.sets else [], []
            for k, run in enumerate(rows):
                s = self.sets.get(run)
                if s is None:
                    continue
                if segs and segs[-1][0] is s and segs[-1][2] == k:
                    segs[-1][2] = k + 1
                else:
                    segs.append([s, k, k + 1])
            self.rows, self.segs = rows, segs
            if bool(segs) != bool(self.cv.winfo_manager()):
                self.cv.grid(row=0, column=1, sticky="ns", padx=(0, T.px(1))) if segs else self.cv.grid_forget()
            self.paint()
            return bool(segs)
        except (tk.TclError, AttributeError, ValueError):
            _swallowed()
            return False

    def paint(self, *_a):
        cv, tr = self.cv, self.tree
        try:
            cv.delete("all")
            self.seen = []
            if not self.segs or not cv.winfo_manager():
                return 0
            items = tr.get_children()
            first, box = first_row(tr, items) if len(items) == len(self.rows) else (-1, "")
            if not box:
                return 0
            y0, h, H = box[1], box[3], cv.winfo_height()
            picked = {int(i) for i in tr.selection()}
            acc = T.ACCENTS[self.app.category]
            if any(len(s.passes) > 1 for s, _a, _b in self.segs):
                cv.create_text(T.px(8), y0 / 2, text="趟", font=T.font(9, "bold"), fill=T.MUTED)
            for s, a, b in self.segs:
                top, end = y0 + (a - first) * h, y0 + (b - first) * h
                if end <= y0 or top >= H:
                    continue
                self._bracket(s, a, b, y0, first, h, H, picked, acc)
                self.seen.append((max(top, y0), min(end, H), s))
            return len(self.seen)
        except (tk.TclError, ValueError, IndexError, KeyError):
            _swallowed()
            return 0

    def _bracket(self, s, a, b, y0, first, h, H, picked, acc):
        cv, ids, here = self.cv, s.ids, self.rows[a:b]
        on = set(ids) <= picked
        color = acc["main"] if on else T.mix_color(T.CARD, T.MUTED, 0.75)
        ink = legible(acc["text"] if on else T.MUTED, T.CARD)
        w, x, x1, gap = max(1, T.px(2 if on else 1)), T.px(WIDE - 7), T.px(WIDE - 1), T.px(3)
        y = lambda k: y0 + (k - first) * h      # noqa: E731
        whole = len(here) == len(ids)
        top, end = y(a) + gap, y(b) - gap
        line = lambda *p, **q: cv.create_line(*p, fill=color, width=w, **q)      # noqa: E731
        line(x, max(top, y0), x, min(end, H), **({} if whole else {"dash": (T.px(4), T.px(3))}))      # 有幾筆不在旁邊（排序、篩選）：虛線
        if top >= y0 and here[0] in (ids[0], ids[-1]):
            line(x, top, x1, top)
        if end <= H and here[-1] in (ids[0], ids[-1]):
            line(x, end, x1, end)
        if len(s.passes) < 2:
            return
        k = a
        while k < b:
            n = s.nth(self.rows[k])
            e = k + 1
            while e < b and s.nth(self.rows[e]) == n:
                e += 1
            if k > a and y(k) > y0:
                line(x, y(k), x1 - T.px(2), y(k))                     # 下一趟從這裡開始
            t, u = max(y(k), y0), min(y(e), H)
            if u - t > T.px(9):
                cv.create_text(T.px(8), (t + u) / 2, text=str(n), font=T.font(9, "bold" if on else "normal"), fill=ink)
            k = e

    # ---------------- 滑鼠 ----------------
    def at(self, y):
        """這個高度是哪一次、哪一筆：(Set, run)；不在括號上 → None。"""
        s = next((s for t, e, s in self.seen if t <= y < e), None)
        if s is None:
            return None
        run = self.tree.identify_row(int(y))
        return (s, int(run)) if run else None

    def words(self, s, run):
        """滑鼠移上去寫的。"""
        n, ids = s.nth(run), s.ids
        r = next((r for r in self.app.all_runs if r.run_id == run), None)
        temp = f"　{r.T_K:.4g} K" if r is not None and r.T_K is not None else ""
        many = len(s.passes) > 1
        hid = len(ids) - len(set(ids) & set(self.rows))
        picked = {int(i) for i in self.tree.selection()}
        return ("同一次量測：" + (f"{len(s.passes)} 趟、" if many else "") + f"{len(ids)} 筆（run {runs_text(ids)}）{temp}\n{span(s)}"
                + (f"\n這一列是第 {n} 趟：run {runs_text(s.passes[n - 1])}" if many and n else "")
                + (f"\n現在的篩選只看得到其中 {len(ids) - hid} 筆" if hid else "")
                + ("\n點一下：只留這一趟" if many and set(ids) <= picked else f"\n點一下：{len(ids)} 筆一起選") + "；右鍵：更多")

    def _tip_text(self):
        got = self.at(self.cv.winfo_pointery() - self.cv.winfo_rooty())
        return self.words(*got) if got else "括號框起來的是同一次量測（+I、−I、好幾趟），數字是第幾趟"

    def _move(self, e):
        got = self.at(e.y)
        if got != self._over:
            self._over = got
            self.tip._hide()

    def _wheel(self, delta):
        if delta:
            self.tree.yview_scroll((-1 if delta > 0 else 1) * 3, "units")
        return "break"

    def pick(self, s, nth=0):
        """整組一起選；nth：只選第幾趟。藏起來的先回到全部。"""
        ids = list(s.passes[nth - 1] if nth else s.ids)
        try:
            self.app.select_run_ids(ids)
        except (KeyError, ValueError) as e:
            self.app.status(str(e), "warn")
            return []
        self.app.status(f"選了同一次量測的第 {nth} 趟（{len(ids)} 筆）" if nth else f"選了同一次量測的 {len(ids)} 筆" + (f"（{len(s.passes)} 趟）" if len(s.passes) > 1 else ""), "ok")
        return ids

    def toggle(self, s, run):
        """點一下：整組；已經是整組 → 只留那一趟。"""
        whole = set(s.ids) <= {int(i) for i in self.tree.selection()}
        return self.pick(s, s.nth(run) if whole and len(s.passes) > 1 else 0)

    def _click(self, e):
        got = self.at(e.y)
        if got:
            self.toggle(*got)
        return "break"

    def menu(self, s, run):
        """右鍵選單（只建，不跳出來：自我測試用這個）。"""
        m = tk.Menu(self.cv, tearoff=0)
        m.add_command(label=f"這一次的 {len(s.ids)} 筆一起選", command=lambda: self.pick(s))
        if len(s.passes) > 1:
            n = s.nth(run)
            m.add_command(label=f"只選第 {n} 趟（run {runs_text(s.passes[n - 1])}）", command=lambda: self.pick(s, n))
        m.add_separator()
        m.add_command(label="不要這一欄（⊞ 可以再打開）", command=lambda: self.app.set_set_rail(False))
        return m

    def _menu(self, e):
        got = self.at(e.y)
        if not got:
            return "break"
        m = self.menu(*got)
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            try:
                m.grab_release()
            except tk.TclError:
                _swallowed()
        return "break"
