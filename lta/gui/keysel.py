"""資料清單用鍵盤多選（v2.216.0，使用者 2026-12-31：「shift 或 Ctrl 加上鍵盤的上下鍵可以選取資料」）。

- Shift＋↑／↓：從現在這一筆一路選過去，往回按就少選。Shift＋PgUp／PgDn 一次十筆，Shift＋Home／End 選到頭、選到尾。
- Ctrl＋↑／↓：已經選的都留著，再加上一筆、下一筆。
- 空白鍵：現在這一筆拿掉、再按一次加回來（中間有不要的就這樣跳過）。

用到的時候，「現在這一筆」外面有一個細框：拿掉之後才知道停在哪裡。已經選好的別筆一律留著，不會因為按 Shift 就不見。
以前這裡寫「Shift＋↑／↓ 維持原本的延伸選取」，其實 Tk 的清單只有滑鼠的 Shift＋點，鍵盤按了只是換一筆。
不用 Ctrl＋空白鍵：微軟注音拿它切換輸入法，按鍵到不了軟體。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from . import theme as T
from .pickbar import MAX_PICK
from ..core.quiet import swallowed as _swallowed

SHIFT, CTRL = 0x1, 0x4               # event.state


class RunTree(ttk.Treeview):
    """資料清單。捲到某一列時整列都要看得到：有的 Tk 只露出一小截就當作看得到，一直按 ↓ 時現在這一筆會被切掉一半（v2.216.0）。"""

    def see(self, item):
        super().see(item)
        self.after_idle(self._whole, item)             # 剛捲過去的列，畫好之後才知道位置

    def _whole(self, item):
        try:
            at = self.bbox(item) if self.exists(item) else ""
            if at and at[1] + at[3] > self.winfo_height() and self.winfo_height() > 3 * at[3]:
                self.yview_scroll(1, "units")
        except tk.TclError:                            # 視窗關掉了
            _swallowed()


def between(rows, pos, a, b):
    """a、b 兩筆中間的每一筆（頭尾都算）。"""
    i, j = sorted((pos[a], pos[b]))
    return frozenset(rows[i:j + 1])


class KeySelect:
    """app._key_sel。step()：Shift／Ctrl＋方向鍵；toggle()：空白鍵；place()：細框跟著清單捲動。"""

    def __init__(self, app, tree):
        self.app, self.tree = app, tree
        self.cur = self.anchor = ""                    # 現在這一筆、這一段從哪一筆開始
        self.base = frozenset()                        # 這一段以外、本來就選著的
        self.mine = None                               # 上次按完是選哪幾筆：現在不一樣 = 中間用滑鼠、搜尋改過
        self._click = ("", False, None)                # 最後點的那一筆、有沒有按 Shift、點完選了哪幾筆
        self._box, self.on = [], False
        for key, d in (("Up", -1), ("Down", 1), ("Prior", -10), ("Next", 10), ("Home", -10 ** 6), ("End", 10 ** 6)):
            tree.bind(f"<Shift-{key}>", lambda e, d=d: self.step(d))
        for key, d in (("Up", -1), ("Down", 1)):
            for mod in ("Control", "Control-Shift"):
                tree.bind(f"<{mod}-{key}>", lambda e, d=d: self.step(d, keep=True))
        tree.bind("<space>", lambda e: self.toggle())
        tree.bind("<ButtonRelease-1>", self._clicked, add="+")
        tree.bind("<Button-1>", lambda e: self.hide(), add="+")
        tree.bind("<FocusOut>", lambda e: self.hide(), add="+")
        tree.bind("<Configure>", lambda e: self._resized(), add="+")

    # ---------------- 從哪一筆開始 ----------------
    def _clicked(self, event):
        try:
            self._click = (self.tree.identify_row(event.y), bool(event.state & SHIFT), frozenset(self.tree.selection()))
        except (tk.TclError, AttributeError, TypeError):
            _swallowed()

    def _begin(self, rows, pos, sel, step):
        """第一次按、或中間改過選取：現在這一筆 = 剛才點的那一筆；沒有點過 = 選的裡面往那個方向最邊上的。"""
        row, shift, then = self._click
        first = self.tree.focus()
        if row in pos and then == sel:
            self.cur = row
        elif sel:
            self.cur = (max if step > 0 else min)(sel, key=pos.get)
        else:
            self.cur = ""
        self.anchor = first if shift and self.cur == row and first in sel else self.cur
        self.base = sel - between(rows, pos, self.anchor, self.cur) if self.cur else frozenset()

    def _now(self, step):
        rows = list(self.tree.get_children())
        pos = {iid: k for k, iid in enumerate(rows)}
        sel = frozenset(i for i in self.tree.selection() if i in pos)
        if sel != self.mine or self.cur not in pos or self.anchor not in pos:
            self._begin(rows, pos, sel, step)
        return rows, pos, sel

    # ---------------- 按鍵 ----------------
    def step(self, step, keep=False):
        """step：往上（負）往下（正）幾筆。keep（Ctrl）：往回按也不會少。"""
        rows, pos, sel = self._now(step)
        if not rows:
            return "break"
        if not self.cur:                               # 一筆都沒有選：先選一筆（上次停的那一筆，不然是第一筆）
            f = self.tree.focus()
            self.cur = self.anchor = f if f in pos else rows[0] if step > 0 else rows[-1]
            self.base = frozenset()
            return self._put(rows, {self.cur})
        way, old = (1 if step > 0 else -1), pos[self.cur]
        k = min(max(old + step, 0), len(rows) - 1)
        if k == old:
            self.app.status("已經是最後一筆" if way > 0 else "已經是第一筆", "warn")
            self.place(True)
            return "break"
        if keep:
            want = sel | between(rows, pos, rows[old + way], rows[k])
            if len(want) > max(MAX_PICK, len(sel)):
                return self._full()
            self.cur = self.anchor = rows[k]
            self.base = want - {self.cur}
            return self._put(rows, want)
        if self.cur not in sel:                        # 剛用空白鍵拿掉的：從下一筆開始，不要又把它選回來
            self.anchor = rows[old + way]
        a, room = pos[self.anchor], max(MAX_PICK - len(self.base), 1)
        far = min(max(k, a - room + 1), a + room - 1)
        if far == old:
            return self._full()
        self.cur = rows[far]
        self._put(rows, self.base | between(rows, pos, self.anchor, self.cur))
        return self._full() if far != k else "break"

    def toggle(self):
        rows, pos, sel = self._now(1)
        if not rows:
            return "break"
        if not self.cur:
            return self.step(1)
        name = f"run {self.cur}"
        if sel == {self.cur}:                          # 最後一筆不拿掉：圖會整張不見，多半是按錯
            self.app.status(f"只剩 {name} 這一筆；要全部不選，按清單下面的「清除」", "info")
            self.place(True)
            return "break"
        want = sel ^ {self.cur}
        if len(want) > max(MAX_PICK, len(sel)):
            return self._full()
        self.anchor, self.base = self.cur, want - {self.cur}
        self._put(rows, want)
        self.app.status(f"{name} 加進來了" if self.cur in want else f"{name} 拿掉了；再按一次空白鍵加回來", "info")
        return "break"

    def from_anywhere(self, event, step):
        """焦點在圖上時按 Shift／Ctrl＋↑↓：和在清單裡按一樣。沒有按 Shift、Ctrl → None（照舊換一筆）。"""
        state = event.state if isinstance(getattr(event, "state", None), int) else 0
        return self.step(step, keep=bool(state & CTRL)) if state & (SHIFT | CTRL) else None

    def hint(self):
        """Ctrl＋K 找到這一項：把游標放到清單、框出現在這一筆、狀態列寫怎麼按。"""
        rows, pos, sel = self._now(1)
        self.tree.focus_set()
        self.mine = sel                                # 還沒有改選取：框的是剛才點的（或最下面的）那一筆
        self.place(bool(self.cur))
        self.app.status("在清單裡：Shift＋↑／↓ 連著選、Ctrl＋↑／↓ 再加一筆、空白鍵拿掉現在這一筆" if rows else "先開一個資料庫", "info")

    def _full(self):
        self.app.status(f"一次最多選 {MAX_PICK} 筆：再多疊起來看不出東西，也會很慢", "warn")
        self.place(True)
        return "break"

    def _put(self, rows, want):
        self.mine = frozenset(want)
        self.app._nav_fast = True                      # 按住不放：停下來才畫
        self.tree.selection_set([r for r in rows if r in self.mine])
        self.tree.focus(self.anchor)                   # 滑鼠的 Shift＋點也從同一筆開始
        self.tree.see(self.cur)
        self.place(True)
        return "break"

    # ---------------- 現在這一筆的細框 ----------------
    def seen(self):
        """選取變了（app._on_select）：不是這裡改的就收起來。"""
        if self.on and frozenset(self.tree.selection()) != self.mine:
            self.hide()

    def hide(self):
        self.on = False
        for f in self._box:
            f.place_forget()

    def _resized(self):
        """清單變矮了（換了功能、多了一列提示）：現在這一筆還是要看得到。"""
        if self.on and self.tree.exists(self.cur):
            self.tree.see(self.cur)
        self.place()

    def place(self, show=False):
        """框在現在這一筆外面。捲到看不見、清單重填之後不在了 → 先不畫。回傳有沒有畫。"""
        self.on = self.on or show
        if not self.on:
            return False
        try:
            at = self.tree.bbox(self.cur) if self.tree.exists(self.cur) else ""
            if not at:
                for f in self._box:
                    f.place_forget()
                return False
            if not self._box:
                self._box = [tk.Frame(self.tree, bd=0, highlightthickness=0) for _ in range(4)]
            y, h, w, t = at[1], at[3], self.tree.winfo_width(), max(T.px(1.5), 1)
            for f, (x_, y_, w_, h_) in zip(self._box, ((0, y, w, t), (0, y + h - t, w, t), (0, y, t, h), (w - t, y, t, h))):
                f.configure(bg=T.ACCENTS[self.app.category]["main"])
                f.place(x=x_, y=y_, width=w_, height=h_)
            return True
        except (tk.TclError, KeyError):
            _swallowed()
            return False
