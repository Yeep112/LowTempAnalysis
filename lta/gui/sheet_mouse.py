"""拼圖視窗的滑鼠和鍵盤（v2.197.0，使用者 2026-12-29「這個的自由度需要比較高」）：選、拖、拉大小、吸附、放標註。

拖的時候只移動畫面上的影子（Tk 的圖，不重畫），放開才算一次 → 圖再多也跟得上手。
  · 照格子排：拖一格到另一格上面 = 換位置。
  · 自由擺：拖位置、拉框的邊角；靠近別格的邊、中線、整張的邊會吸過去（按住 Alt 不吸）；按住 Shift 只走直的橫的／比例不變。
  · 標註兩種排法都能拖；放在哪一格上面就跟著哪一格。
用在 sheet_ui.SheetWindow；要有 spec、sheet（papersheet.Sheet）、cv、at、scale、kids。
"""
from __future__ import annotations

import copy
import io
import math
import sys
import tkinter as tk
from tkinter import messagebox, simpledialog

from . import papermarks as PM, papersheet as PS, papersnap as SN, theme as T

SHIFT, CTRL = 0x0001, 0x0004
ALT = 0x20000 if sys.platform.startswith("win") else 0x0010 if sys.platform == "darwin" else 0x0008      # Windows 的 0x8 是 Num Lock：不能拿來當 Alt
CURSOR = {"n": "sb_v_double_arrow", "s": "sb_v_double_arrow", "e": "sb_h_double_arrow", "w": "sb_h_double_arrow"}
STEP = 0.05                                                    # 方向鍵一次走多少（cm）；按住 Shift = 0.5


def _blue():
    return T.ACCENTS["2D"]["main"]


class Mouse:
    """混進 SheetWindow。sel = 選到的 [("cell"｜"mark", 編號)]，第一個是主角（對齊時不動的那個）。"""

    def _mouse(self):
        self.sel, self.tool, self.drag, self._typing, self._ghosts = [], None, None, None, []
        cv = self.cv
        cv.configure(cursor="arrow", takefocus=1)
        for seq, fn in (("<B1-Motion>", self._motion), ("<ButtonRelease-1>", self._release), ("<Double-Button-1>", self._double), ("<Button-3>", self._menu), ("<Button-2>", self._menu), ("<Motion>", self._hover)):
            cv.bind(seq, fn)
        for key, dx, dy in (("Left", -1, 0), ("Right", 1, 0), ("Up", 0, -1), ("Down", 0, 1)):
            cv.bind(f"<{key}>", lambda e, a=dx, b=dy: self.nudge(a * STEP, b * STEP))
            cv.bind(f"<Shift-{key}>", lambda e, a=dx, b=dy: self.nudge(a * 0.5, b * 0.5))
        for seq, fn in (("<Delete>", self.remove), ("<BackSpace>", self.remove), ("<Escape>", self.escape), ("<Control-d>", self.double), ("<Control-a>", self.select_all)):
            cv.bind(seq, lambda e, f=fn: (f(), "break")[1])
        for seq in ("<MouseWheel>", "<Shift-MouseWheel>", "<Button-4>", "<Button-5>"):
            cv.bind(seq, self._wheel)

    def _wheel(self, e):
        by = -1 if (getattr(e, "num", 0) == 4 or getattr(e, "delta", 0) > 0) else 1
        (self.cv.xview_scroll if e.state & SHIFT else self.cv.yview_scroll)(by, "units")

    # -------- 公分 ↔ 畫面
    def _cm(self, e):
        k = 2.54 / self.scale
        return (self.cv.canvasx(e.x) - self.at[0]) * k, (self.cv.canvasy(e.y) - self.at[1]) * k

    def _px(self, X, Y):
        k = self.scale / 2.54
        return self.at[0] + X * k, self.at[1] + Y * k

    def _live(self):
        return self._img is not None and self.sheet.page is not None and bool(self.spec["cells"] or self.spec["marks"]) and not self._loading and len(self.sheet.frames) == len(self.spec["cells"])

    # -------- 選
    def index(self, cid):
        return next((k for k, c in enumerate(self.spec["cells"]) if c["id"] == cid), None)

    def mark(self, mid):
        return next((m for m in self.spec["marks"] if m["id"] == mid), None)

    def cells_on(self):
        """選到的格（第幾格），照選的先後。"""
        return [k for what, i in self.sel if what == "cell" for k in [self.index(i)] if k is not None]

    @property
    def at_cell(self):
        got = self.cells_on()
        return got[0] if got else None

    def _still(self):
        """拿掉已經不在的。"""
        self.sel = [(w, i) for w, i in self.sel if (self.index(i) is not None if w == "cell" else self.mark(i) is not None)]

    def select(self, *items):
        self.sel = list(dict.fromkeys(items))
        self._picked_new()
        self._outline()

    def pick(self, k):
        self.select(("cell", self.spec["cells"][k]["id"]))

    def select_all(self):
        self.select(*[("cell", c["id"]) for c in self.spec["cells"]], *[("mark", m["id"]) for m in self.spec["marks"]])

    def escape(self):
        if self.tool:
            self.use_tool(None)
        elif self.drag:
            self._stop()
        else:
            self.select()

    def free(self):
        return self.spec["mode"] == "free"

    # -------- 選到的外框、拉的點
    def _box_of(self, item):
        what, i = item
        if what == "cell":
            k = self.index(i)
            return None if k is None or k >= len(self.sheet.frames) else list(self.sheet.frames[k])
        b = self.sheet.mark_boxes.get(i)
        return list(b) if b else None

    def _handles(self):
        """只選一個的時候可以拉的點：[(哪一邊, X, Y)]（cm）。"""
        if len(self.sel) != 1 or self.tool:
            return []
        what, i = self.sel[0]
        if what == "mark":
            m = self.mark(i)
            if m["kind"] in ("arrow", "line"):
                return [(f"p{n}", *p) for n, p in enumerate(PM.points(m, self.sheet.spots))]
            if m["kind"] not in ("box", "oval"):
                return []
        elif not self.free():
            return []
        b = self._box_of(self.sel[0])
        if b is None:
            return []
        x, y, w, h = b
        return [(s, x + w * {"w": 0, "e": 1}.get(s[-1], 0.5), y + h * {"n": 0, "s": 1}.get(s[0], 0.5)) for s in ("nw", "n", "ne", "e", "se", "s", "sw", "w")]

    def _outline(self):
        cv = self.cv
        cv.delete("pick")
        if self._img is None or not self._live():
            return
        lw = max(T.px(1), 1)
        for n, item in enumerate(self.sel):
            b = self._box_of(item)
            if b is None:
                continue
            if item[0] == "cell":                                 # 淡的 = 連字一起；實的 = 框
                x, y, w, h = self.sheet.rects[self.index(item[1])]
                cv.create_rectangle(*self._px(x, self.sheet.H - y - h), *self._px(x + w, self.sheet.H - y), outline=_blue(), width=lw, dash=(2, 4), tags="pick")
            m = self.mark(item[1]) if item[0] == "mark" else None
            if m is None or m["kind"] not in ("arrow", "line"):
                cv.create_rectangle(*self._px(b[0], b[1]), *self._px(b[0] + b[2], b[1] + b[3]), outline=_blue(), width=lw * (2 if n == 0 and len(self.sel) > 1 else 1), dash=() if item[0] == "cell" else (3, 2), tags="pick")
        r = max(T.px(4), 4)
        for _s, X, Y in self._handles():
            x, y = self._px(X, Y)
            cv.create_rectangle(x - r, y - r, x + r, y + r, fill="white", outline=_blue(), width=lw, tags="pick")

    def _handle_at(self, e):
        r = max(T.px(7), 6)
        x, y = self.cv.canvasx(e.x), self.cv.canvasy(e.y)
        for s, X, Y in self._handles():
            a, b = self._px(X, Y)
            if abs(a - x) <= r and abs(b - y) <= r:
                return s
        return None

    def _under(self, X, Y):
        """滑鼠底下是什麼：標註在上面，再來是最上面那一格。"""
        near = 5 * 2.54 / self.scale
        mid = self.sheet.hit_mark(X, Y, max(near, 0.03))
        if mid is not None:
            return "mark", mid
        for k in reversed(self.sheet.order):
            x, y, w, h = self.sheet.rects[k]
            top = self.sheet.H - y - h
            if x <= X <= x + w and top <= Y <= top + h:
                return "cell", self.spec["cells"][k]["id"]
        return None

    def _hover(self, e):
        if self.drag or not self._live():
            return
        s = self._handle_at(e)
        got = None if s or self.tool else self._under(*self._cm(e))
        self.cv.configure(cursor="crosshair" if self.tool else CURSOR.get(s, "sizing") if s else "fleur" if got and (got[0] == "mark" or self.free()) else "hand2" if got else "arrow")

    # -------- 按下、拖、放開
    def _click(self, e):
        """按下去：選到什麼。回傳 (第幾格, 那一格裡點到什麼)；不是格子 → None。"""
        self.cv.focus_set()
        self.done_typing()
        if not self._live():
            return None
        X, Y = self._cm(e)
        base = dict(x=X, y=Y, X=X, Y=Y, on=False)
        if self.tool:
            self.drag = dict(base, kind="new")
            return None
        side = self._handle_at(e)
        if side:
            b = self._box_of(self.sel[0])
            self.drag = dict(base, kind="end" if side[0] == "p" else "size", side=side, box=b, new=b)
            return None
        got, more = self._under(X, Y), bool(e.state & (SHIFT | CTRL))
        if got is None:
            self.drag = dict(base, kind="band", keep=list(self.sel) if more else [])
            if not more:
                self.select()
            return None
        had = got in self.sel                                     # 選了好幾個再拖其中一個：一起拖；沒有拖就放開 → 只選這一個（按住 Shift → 這一個不選了）
        if not had:
            self.sel = self.sel + [got] if more else [got]
        self._picked_new()
        self._outline()
        self.drag = dict(base, kind="move" if self.free() or got[0] == "mark" else "swap", tap=(got, more) if had and (more or len(self.sel) > 1) else None, item=got)
        if got[0] == "mark":
            return None
        k = self.index(got[1])
        at = self._where(e)
        return k, (self.sheet.hit(*at) or (k, None))[1]

    def _motion(self, e):
        d = self.drag
        if not d or not self._live():
            return
        X, Y = self._cm(e)
        if not d["on"]:
            if max(abs(X - d["x"]), abs(Y - d["y"])) * self.scale / 2.54 < 4:
                return
            d["on"] = True
            if d["kind"] in ("move", "swap"):
                self._ghost(d)
        d["X"], d["Y"] = X, Y
        getattr(self, "_do_" + d["kind"])(d, int(e.state))

    def _release(self, e):
        d = self.drag
        self._stop()
        if not d or not self._live():
            return False
        if not d["on"]:
            if d["kind"] == "new":
                return self._new_mark(d["x"], d["y"], d["x"], d["y"])
            if d.get("tap"):
                got, more = d["tap"]
                self.select(*([q for q in self.sel if q != got] if more else [got]))
            return False
        return bool(getattr(self, "_end_" + d["kind"])(d))

    def _stop(self):
        self.drag, self._ghosts = None, []
        self.cv.delete("ghost")
        self.cv.delete("guide")

    def _guides(self, xs, ys):
        self.cv.delete("guide")
        w, h = self.sheet.size_cm()
        for x in xs:
            self.cv.create_line(*self._px(x, -0.3), *self._px(x, h + 0.3), fill=T.GOLD, width=max(T.px(1), 1), dash=(4, 3), tags="guide")
        for y in ys:
            self.cv.create_line(*self._px(-0.3, y), *self._px(w + 0.3, y), fill=T.GOLD, width=max(T.px(1), 1), dash=(4, 3), tags="guide")

    # 影子
    def _ghost(self, d):
        """拖的時候跟著走的影子。"""
        from PIL import Image
        self._ghosts = []
        for item in (self.sel if d["kind"] == "move" else [d["item"]])[:8]:
            if item[0] == "cell":
                k = self.index(item[1])
                x, y = self.sheet.corner(k, self.scale)
                pix = self.sheet._pixels(k, self.scale).copy()
                pix[..., 3] = (pix[..., 3] * 0.6).astype(pix.dtype)
                f = io.BytesIO()
                Image.fromarray(pix).save(f, "PNG", compress_level=1)
                img = tk.PhotoImage(master=self.win, data=f.getvalue())
                self._ghosts.append(img)
                self.cv.create_image(self.at[0] + x, self.at[1] + y, image=img, anchor="nw", tags="ghost")
            b = self._box_of(item)
            if b:
                self.cv.create_rectangle(*self._px(b[0], b[1]), *self._px(b[0] + b[2], b[1] + b[3]), outline=_blue(), width=max(T.px(1), 1), tags="ghost")
        d["was"] = (0.0, 0.0)

    def _shift_ghost(self, d, dx, dy):
        k = self.scale / 2.54
        self.cv.move("ghost", (dx - d["was"][0]) * k, (dy - d["was"][1]) * k)
        d["was"] = (dx, dy)

    # 搬
    def _moving(self):
        """這次會跟著走的：選到的格、選到而且不是跟著那些格的標註。"""
        ks = self.cells_on() if self.free() else []
        ids = {self.spec["cells"][k]["id"] for k in ks}
        return ks, [m for w, i in self.sel if w == "mark" for m in [self.mark(i)] if m["on"] not in ids]

    def _do_move(self, d, state):
        dx, dy = d["X"] - d["x"], d["Y"] - d["y"]
        if state & SHIFT:
            dx, dy = (dx, 0.0) if abs(dx) >= abs(dy) else (0.0, dy)
        dx, dy, xs, ys = self.snapped(dx, dy, state)
        d["go"] = (dx, dy)
        self._shift_ghost(d, dx, dy)
        self._guides(xs, ys)

    def snapped(self, dx, dy, state=0):
        """選到的東西移這麼多 → 吸附、不跑出整張之後實際移多少，和吸到哪幾條線。"""
        ks, ms = self._moving()
        W, H = self.sheet.size_cm()
        fr = [self.sheet.frames[k] for k in ks] + [self.sheet.mark_boxes[m["id"]] for m in ms]
        if not fr:
            return 0.0, 0.0, [], []
        out = [(r[0], H - r[1] - r[3], r[2], r[3]) for r in (self.sheet.rects[k] for k in ks)] + [self.sheet.mark_boxes[m["id"]] for m in ms]
        go, seen = [dx, dy], ([], [])
        tol = 6 * 2.54 / self.scale if self.spec["snap"] and not state & ALT else 0.0
        rest = [f for k, f in enumerate(self.sheet.frames) if k not in ks]
        for ax, full in ((0, W), (1, H)):
            lo, hi = min(o[ax] for o in out), max(o[ax] + o[ax + 2] for o in out)
            if tol and go[ax]:
                a, b = min(f[ax] for f in fr), max(f[ax] + f[ax + 2] for f in fr)
                box = [a, a, b - a, b - a]
                mine = [(v + go[ax], kind) for v, kind in SN.lines(box, 0)] + [(lo + go[ax], "page"), (hi + go[ax], "page")]
                theirs = [q for f in rest for q in SN.lines(f, ax)] + [(0.0, "page"), (full, "page"), (full / 2, "mid")]
                by, hit = SN.snap(mine, theirs, tol)
                go[ax] += by
                seen[ax].extend(hit)
            # 不跑出整張（自動高的往下可以，整張會跟著長）
            top = full if ax == 0 or self.spec["h"] or not self.free() else 1e9
            if hi - lo <= top:
                fixed = min(max(go[ax], -lo), top - hi) if lo >= -1e-6 and hi <= top + 1e-6 else go[ax]
                if abs(fixed - go[ax]) > 1e-9:
                    go[ax] = fixed
                    seen[ax].clear()
        return go[0], go[1], *seen

    def _end_move(self, d):
        self._last = 0.0
        ok = self.shift(*d.get("go", (0.0, 0.0)))
        self._last = 0.0
        return ok

    def shift(self, dx, dy):
        """選到的東西搬這麼多（cm）。"""
        ks, ms = self._moving()
        if not (ks or ms) or not (dx or dy):
            return False
        self._mark()
        pts = {m["id"]: PM.points(m, self.sheet.spots) for m in ms}
        for k in ks:
            b = self.spec["cells"][k]["box"]
            b[0], b[1] = round(b[0] + dx, 3), round(b[1] + dy, 3)
        ids = [self.spec["cells"][k]["id"] for k in self.sheet.order]
        for m in ms:
            PM.put(m, [(x + dx, y + dy) for x, y in pts[m["id"]]], self.sheet.spots, ids)
        self._moved()
        return True

    def nudge(self, dx, dy):
        if not self._live() or not self.sel:
            return "break"
        _k, ms = self._moving()
        if not _k and not ms:
            self.app.status("照格子排的時候位置是排好的：要自己擺，右邊「版面」換成「自由擺」", "info")
            return "break"
        self.shift(dx, dy)
        return "break"

    # 換位置（照格子排）
    def _do_swap(self, d, _state):
        self._shift_ghost(d, d["X"] - d["x"], d["Y"] - d["y"])
        got = self._under(d["X"], d["Y"])
        d["to"] = self.index(got[1]) if got and got[0] == "cell" and got != d["item"] else None
        self.cv.delete("guide")
        if d["to"] is not None:
            x, y, w, h = self.sheet.rects[d["to"]]
            self.cv.create_rectangle(*self._px(x, self.sheet.H - y - h), *self._px(x + w, self.sheet.H - y), outline=T.GOLD, width=max(T.px(2), 2), tags="guide")

    def _end_swap(self, d):
        a, b = self.index(d["item"][1]), d.get("to")
        if b is None:
            return False
        self._step()
        cells = self.spec["cells"]
        cells[a], cells[b] = cells[b], cells[a]
        self._changed_list()
        return True

    # 拉大小
    def _do_size(self, d, state):
        dx, dy = d["X"] - d["x"], d["Y"] - d["y"]
        side, b = d["side"], d["box"]
        item = self.sel[0]
        kid = self.kids.get(item[1]) if item[0] == "cell" else None
        ratio = b[3] / max(b[2], 1e-6) if isinstance(kid, PS.Picture) or state & SHIFT else None
        seen = ([], [])
        if self.spec["snap"] and not state & ALT and item[0] == "cell":
            tol, go = 6 * 2.54 / self.scale, [dx, dy]
            rest = [f for k, f in enumerate(self.sheet.frames) if k != self.index(item[1])]
            for ax, (near, far) in enumerate((("w", "e"), ("n", "s"))):
                if near not in side and far not in side:
                    continue
                v = b[ax] + (b[ax + 2] if far in side else 0.0) + go[ax]
                same = [((b[ax] + f[ax + 2]) if far in side else (b[ax] + b[ax + 2] - f[ax + 2]), "edge") for f in rest]      # 和別格一樣寬（高）
                by, hit = SN.snap([(v, "edge")], [q for f in rest for q in SN.lines(f, ax) if q[1] == "edge"] + same, tol)
                go[ax] += by
                seen[ax].extend(hit)
            dx, dy = go
        d["new"] = SN.resized(b, side, dx, dy, ratio) if item[0] == "cell" else self._mark_size(b, side, dx, dy, state)
        x, y, w, h = d["new"]
        self.cv.delete("ghost")
        self.cv.create_rectangle(*self._px(x, y), *self._px(x + w, y + h), outline=_blue(), width=max(T.px(2), 1), tags="ghost")
        self.cv.create_text(*self._px(x + w / 2, y + h / 2), text=f"{w:.2f} × {h:.2f} cm", fill=_blue(), font=T.font(10, "bold"), tags="ghost")
        self._guides(*seen)

    @staticmethod
    def _mark_size(b, side, dx, dy, state):
        x0, y0, x1, y1 = b[0], b[1], b[0] + b[2], b[1] + b[3]
        x0, x1 = x0 + (dx if "w" in side else 0), x1 + (dx if "e" in side else 0)
        y0, y1 = y0 + (dy if "n" in side else 0), y1 + (dy if "s" in side else 0)
        w, h = max(abs(x1 - x0), 0.05), max(abs(y1 - y0), 0.05)
        if state & SHIFT:
            w = h = max(w, h)
        return [min(x0, x1), min(y0, y1), w, h]

    def _end_size(self, d):
        what, i = self.sel[0]
        x, y, w, h = d["new"]
        self._step()
        if what == "cell":
            self.spec["cells"][self.index(i)]["box"] = [round(v, 3) for v in (x, y, w, h)]
        else:
            PM.put(self.mark(i), [(x, y), (x + w, y + h)], self.sheet.spots, [self.spec["cells"][k]["id"] for k in self.sheet.order])
        self._moved()
        return True

    # 箭頭、線的一頭
    def _do_end(self, d, state):
        m = self.mark(self.sel[0][1])
        n, pts = int(d["side"][1]), PM.points(m, self.sheet.spots)
        X, Y = self._straight(pts[1 - n], (d["X"], d["Y"]), state)
        pts[n] = (X, Y)
        d["pts"] = pts
        self._rubber("line", *pts[0], *pts[1])

    def _end_end(self, d):
        self._step()
        PM.put(self.mark(self.sel[0][1]), d["pts"], self.sheet.spots, [self.spec["cells"][k]["id"] for k in self.sheet.order])
        self._moved()
        return True

    @staticmethod
    def _straight(a, b, state):
        """按住 Shift：線只走 0、45、90 度。"""
        if not state & SHIFT:
            return b
        dx, dy = b[0] - a[0], b[1] - a[1]
        r, t = math.hypot(dx, dy), round(math.atan2(dy, dx) / (math.pi / 4)) * math.pi / 4
        return a[0] + r * math.cos(t), a[1] + r * math.sin(t)

    # 框起來選
    def _do_band(self, d, _state):
        self._rubber("box", d["x"], d["y"], d["X"], d["Y"], dash=(3, 3))

    def _end_band(self, d):
        x0, x1, y0, y1 = min(d["x"], d["X"]), max(d["x"], d["X"]), min(d["y"], d["Y"]), max(d["y"], d["Y"])
        inside = lambda b: b and x0 <= b[0] and b[0] + b[2] <= x1 and y0 <= b[1] and b[1] + b[3] <= y1      # noqa: E731
        got = [q for q in [("cell", c["id"]) for c in self.spec["cells"]] + [("mark", m["id"]) for m in self.spec["marks"]] if inside(self._box_of(q))]
        self.select(*d["keep"], *got)
        return bool(got)

    def _rubber(self, kind, x0, y0, x1, y1, dash=()):
        self.cv.delete("ghost")
        kw = dict(fill=_blue()) if kind in ("arrow", "line", "bar") else dict(outline=_blue())
        make = {"arrow": self.cv.create_line, "line": self.cv.create_line, "bar": self.cv.create_line, "oval": self.cv.create_oval}.get(kind, self.cv.create_rectangle)
        make(*self._px(x0, y0), *self._px(x1, y1), width=max(T.px(2), 1), dash=dash, tags="ghost", **kw)

    # -------- 放標註
    def use_tool(self, name):
        """上面那排：再按一次 = 不要了。"""
        self.done_typing()
        self.tool = None if name == self.tool else name
        for k, b in self.tool_btns.items():
            b.configure(style="SmallAccent.TButton" if k == self.tool else "Small.TButton")
        self.cv.configure(cursor="crosshair" if self.tool else "arrow")
        self._outline()
        say = {"text": "在圖上點一下，直接打字", "num": "照順序一個一個點：1、2、3…；按 Esc 結束", "arrow": "從尾巴拖到要指的地方", "line": "拖一條線（按住 Shift 走直的）",
               "box": "拖一個框", "oval": "拖一個圓（按住 Shift 是正圓）", "bar": "在照片上，沿著你知道長度的東西拖一條線（量過倍率的照片：點一下就放）"}.get(self.tool)
        if say:
            self.say.configure(text=say, fg=T.MUTED)
        return self.tool

    def _do_new(self, d, state):
        if self.tool in ("text", "num"):
            return
        d["X"], d["Y"] = self._new_to(d, state)
        self._rubber(self.tool, d["x"], d["y"], d["X"], d["Y"])

    def _new_to(self, d, state):
        a, b = (d["x"], d["y"]), (d["X"], d["Y"])
        if self.tool in ("arrow", "line", "bar"):
            return self._straight(a, b, state)
        if state & SHIFT:
            n = max(abs(b[0] - a[0]), abs(b[1] - a[1]))
            return a[0] + (n if b[0] >= a[0] else -n), a[1] + (n if b[1] >= a[1] else -n)
        return b

    def _end_new(self, d):
        return self._new_mark(d["x"], d["y"], d["X"], d["Y"])

    def _new_mark(self, x0, y0, x1, y1):
        kind = self.tool
        if kind is None:
            return False
        long = max(abs(x1 - x0), abs(y1 - y0)) > 0.1
        if kind == "bar":
            return self._new_bar(x0, y0, x1, y1)
        if kind == "text":
            self.use_tool(None)
            return self.type_at(None, x0, y0)
        if kind != "num" and not long:
            return False
        m = {**PM.MARK, "kind": kind}
        if kind == "num":
            have = [int(q["text"]) for q in self.spec["marks"] if q["kind"] == "num" and q["text"].isdigit()]
            m.update(text=str(max(have, default=0) + 1), bold=True)
        self._add_mark(m, [(x0, y0), (x1, y1)] if kind in PM.TWO else [(x0, y0)])
        if kind != "num":
            self.use_tool(None)
        return True

    def _step(self):
        """這個動作自己算一步（復原用），不和前後的併在一起。"""
        self._last = 0.0
        self._mark()
        self._last = 0.0

    def _add_mark(self, m, pts, on=None, step=True):
        if len(self.spec["marks"]) >= PM.MOST:
            self.app.status(f"一張最多 {PM.MOST} 個標註", "warn")
            return None
        if step:
            self._step()
        m["id"] = max([q["id"] for q in self.spec["marks"]] + [0]) + 1
        if on is None:
            PM.put(m, pts, self.sheet.spots, [self.spec["cells"][k]["id"] for k in self.sheet.order])
        else:
            m["on"] = on
            m["x"], m["y"] = PM.from_page(on, *pts[0], self.sheet.spots)
        self.spec["marks"].append(m)
        self.sel = [("mark", m["id"])]
        self._marks_changed()
        return m["id"]

    def _new_bar(self, x0, y0, x1, y1):
        """比例尺：照片還沒量過倍率 → 拖的那一段問幾 μm；量過了 → 點哪裡放哪裡。"""
        got = PM.under(x0, y0, self.sheet.spots, [self.spec["cells"][k]["id"] for k in self.sheet.order])
        k = self.index(got) if got else None
        kid = self.kids.get(got) if got else None
        if not isinstance(kid, PS.Picture):
            self.say.configure(text="比例尺要放在照片上", fg=T.ACCENTS["1D"]["dark"])
            return False
        f, c = self.sheet.frames[k], self.spec["cells"][k]
        n = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5 / f[2] * kid.pixels.shape[1]      # 拖了幾個像素
        if n > 3 and (not c["um"] or messagebox.askyesno("比例尺", "這張照片量過倍率了。用剛剛拖的這一段重新量嗎？", parent=self.win)):
            um = simpledialog.askfloat("比例尺", "剛剛拖的這一段是幾 μm？", parent=self.win, minvalue=1e-4, maxvalue=1e6)
            if not um:
                return False
            self._step()
            c["um"] = um / n
            self._same_scale(k)
            x0, y0 = f[0] + 0.05 * f[2], f[1] + 0.93 * f[3]
            new = False                                          # 量倍率、放比例尺算同一步
        elif c["um"]:
            new = True
        else:
            self.say.configure(text="先量倍率：沿著照片裡你知道長度的東西（例如原本的比例尺）拖一條線", fg=T.ACCENTS["1D"]["dark"])
            return False
        wide = c["um"] * kid.pixels.shape[1]
        self._add_mark({**PM.MARK, "kind": "bar", "um": PM.nice(wide)}, [(x0, y0)], on=c["id"], step=new)
        self.use_tool(None)
        return True

    def _same_scale(self, k):
        """別的照片一樣大、也還沒量 → 問要不要用同一個倍率。"""
        me = self.kids[self.spec["cells"][k]["id"]].whole.shape
        rest = [c for c in self.spec["cells"] if c["image"] and not c["um"] and getattr(self.kids.get(c["id"]), "whole", None) is not None and self.kids[c["id"]].whole.shape == me]
        if rest and messagebox.askyesno("比例尺", f"還有 {len(rest)} 張一樣大小的照片沒有量：也是同一個倍率（同一顆物鏡）拍的嗎？", parent=self.win):
            for c in rest:
                c["um"] = self.spec["cells"][k]["um"]

    # -------- 直接在圖上打字
    def type_at(self, mid, X=None, Y=None):
        """mid = 改這個；None = 在 (X, Y) 放新的。Enter 好了、Esc 不要。"""
        self.done_typing()
        m = self.mark(mid) if mid is not None else None
        if m is not None:
            b = self.sheet.mark_boxes[mid]
            X, Y = b[0], b[1]
        var = tk.StringVar(self.win, value=m["text"] if m else "")
        e = tk.Entry(self.cv, textvariable=var, width=max(len(var.get()) + 4, 14), font=T.font(11), relief="flat", bg="white", fg="black", insertbackground="black", highlightthickness=max(T.px(1), 1), highlightbackground=_blue(), highlightcolor=_blue())
        w = self.cv.create_window(*self._px(X, Y), window=e, anchor="nw", tags="typing")
        self._typing = (mid, X, Y, var, e, w)
        e.bind("<Return>", lambda _e: (self.done_typing(), "break")[1])
        e.bind("<Escape>", lambda _e: (self.done_typing(False), "break")[1])
        e.bind("<FocusOut>", lambda _e: self.done_typing())
        e.focus_set()
        e.icursor("end")
        return True

    def done_typing(self, keep=True):
        if self._typing is None:
            return False
        mid, X, Y, var, e, w = self._typing
        self._typing = None
        s = var.get().strip()
        try:
            self.cv.delete(w)
            e.destroy()
        except tk.TclError:
            return False                                         # 視窗正在關
        if not keep or not s:
            return False
        if mid is None:
            return self._add_mark({**PM.MARK, "text": s}, [(X, Y)]) is not None
        m = self.mark(mid)
        if m is None or m["text"] == s:
            return False
        self._step()
        m["text"] = s
        self._marks_changed()
        return True

    # -------- 點兩下、右鍵、刪掉、複製
    def _double(self, e):
        self._stop()
        if not self._live() or self.tool:
            return None
        got = self._under(*self._cm(e))
        if got is None:
            return None
        self.select(got)
        if got[0] == "cell":
            return self.edit(self.index(got[1]))
        m = self.mark(got[1])
        return self.type_at(got[1]) if m["kind"] in ("text", "num") else None

    def _menu(self, e):
        if not self._live():
            return None
        self.done_typing()
        got = self._under(*self._cm(e))
        if got and got not in self.sel:
            self.select(got)
        m = tk.Menu(self.win, tearoff=0)
        for text, fn in self.menu_items():
            m.add_command(label=text, command=fn) if text else m.add_separator()
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()
        return m

    def menu_items(self):
        """右鍵：選到的東西可以做什麼。"""
        ks, many = self.cells_on(), len(self.sel) > 1
        if not self.sel:
            return [("＋ 現在畫面上這張圖", self.add_now), ("＋ 照片…", self.add_photo), ("全選（Ctrl+A）", self.select_all)]
        out = []
        if len(ks) == 1 and not many:
            k, c = ks[0], self.spec["cells"][ks[0]]
            if c["image"]:
                out += [("比例尺（在照片上拖一段知道長度的）", lambda: self.use_tool("bar"))]
            else:
                out += [("改這張…（點兩下）", lambda: self.edit(k)), ("換成現在畫面上這張圖", lambda: self.add_now(k))]
        if ks and self.free():
            out += [("拿到最前面", lambda: self.stack(1)), ("放到最後面", lambda: self.stack(-1))]
            if not many and not self.spec["cells"][ks[0]]["image"]:
                out += [("框變成正方形", self.square)]
        return out + [("複製一份（Ctrl+D）", self.double), ("", None), ("拿掉（Delete）", self.remove)]

    def stack(self, way):
        ks = self.cells_on()
        z = [c["z"] for c in self.spec["cells"]]
        self._step()
        for k in ks:
            self.spec["cells"][k]["z"] = max(z) + 1 if way > 0 else min(z) - 1
        low = min(c["z"] for c in self.spec["cells"])
        for c in self.spec["cells"]:                              # 一直按也不會越來越大
            c["z"] -= low
        self._moved()

    def square(self):
        self._step()
        for k in self.cells_on():
            b = self.spec["cells"][k]["box"]
            b[3] = b[2]
        self._moved()

    def remove(self):
        """拿掉選到的（圖板上的圖還在）。"""
        if not self.sel or self._typing:
            return False
        self._step()
        ids, gone = {i for w, i in self.sel if w == "cell"}, {i for w, i in self.sel if w == "mark"}
        if self.child is not None and self.child.cid in ids:
            self.child.close()
        self.spec["cells"] = [c for c in self.spec["cells"] if c["id"] not in ids]      # 畫好的留著：復原馬上回來
        self.spec["marks"] = [m for m in self.spec["marks"] if m["id"] not in gone and m["on"] not in ids]
        self.sel = []
        self._changed_list()
        return True

    def double(self):
        """選到的再放一份，往右下移一點。"""
        if not self.sel or not self._live():
            return False
        self._step()
        new, made = [], {}
        for w, i in self.sel:
            if w == "cell" and len(self.spec["cells"]) < PS.MOST:
                k = self.index(i)
                c = copy.deepcopy(self.spec["cells"][k])
                c["id"] = made[i] = max(q["id"] for q in self.spec["cells"]) + 1
                if c["box"]:
                    c["box"][0], c["box"][1] = c["box"][0] + 0.5, c["box"][1] + 0.5
                self.spec["cells"].append(c)
                new.append(("cell", c["id"]))
        for m in list(self.spec["marks"]):
            if (m["on"] in made or ("mark", m["id"]) in self.sel) and len(self.spec["marks"]) < PM.MOST:
                q = {**m, "id": max(x["id"] for x in self.spec["marks"]) + 1}
                if m["on"] in made:
                    q["on"] = made[m["on"]]
                else:
                    pts = PM.points(m, self.sheet.spots)
                    PM.put(q, [(x + 0.3, y + 0.3) for x, y in pts], self.sheet.spots, [self.spec["cells"][k]["id"] for k in self.sheet.order])
                    new.append(("mark", q["id"]))
                self.spec["marks"].append(q)
        self.sel = new
        self._changed_list()
        return bool(new)

    def arrange(self, how):
        """對齊、等距、一樣大、撐滿寬（自由擺）。"""
        cells = self.spec["cells"]
        if how == "fill":
            ks = list(range(len(cells)))
            H = self.sheet.H
            new = SN.fill([c["box"] for c in cells], [(r[0], H - r[1] - r[3], r[2], r[3]) for r in self.sheet.rects], self.spec["w"])
        else:
            ks = self.cells_on()
            if len(ks) < (3 if how.startswith("spread") else 2):
                self.app.status("先選三格以上（按住 Shift 點，或拖一個框）" if how.startswith("spread") else "先選兩格以上（按住 Shift 點，或拖一個框）：第一個點的不動，其他的照它", "info")
                return False
            new = SN.align([cells[k]["box"] for k in ks], how)
        self._step()
        for k, b in zip(ks, new):
            cells[k]["box"] = [round(v, 3) for v in b]
        self._moved()
        return True
