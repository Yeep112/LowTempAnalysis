"""自訂元件：卡片、可捲動區塊、1D/2D 切換鈕、功能卡片清單。"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from . import theme as T


def card(parent, pad=12):
    """白色卡片（細邊框）。回傳外框與內容框。"""
    outer = tk.Frame(parent, bg=T.CARD, highlightthickness=1, highlightbackground=T.BORDER,
                     highlightcolor=T.BORDER, bd=0)
    inner = tk.Frame(outer, bg=T.CARD)
    inner.pack(fill="both", expand=True, padx=pad, pady=pad)
    return outer, inner


def section_title(parent, text, icon=None, color=None):
    row = tk.Frame(parent, bg=T.CARD)
    if icon:
        tk.Label(row, text=icon, bg=T.CARD, fg=color or T.MUTED, font=T.font(12, "bold")).pack(side="left", padx=(0, 6))
    lab = tk.Label(row, text=text, bg=T.CARD, fg=T.TEXT, font=T.font(11, "bold"))
    lab.pack(side="left")
    return row, lab


class Chip(tk.Label):
    """小標籤，例如「13 筆」「I→V」。"""

    def __init__(self, parent, text="", fg=None, bg=None, **kw):
        super().__init__(parent, text=text, fg=fg or T.MUTED, bg=bg or T.CHIP, font=T.font(9, "bold"), padx=8, pady=2, **kw)

    def set(self, text, fg=None, bg=None):
        self.configure(text=text)
        if fg:
            self.configure(fg=fg)
        if bg:
            self.configure(bg=bg)


class ScrollFrame(tk.Frame):
    """可上下捲動的區塊；內容放在 self.body。"""

    def __init__(self, parent, bg=None, **kw):
        bg = bg or T.CARD
        super().__init__(parent, bg=bg, **kw)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.sb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.body = tk.Frame(self.canvas, bg=bg)
        self._win = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.canvas.configure(yscrollcommand=self.sb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.sb.pack(side="right", fill="y")
        self.body.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._win, width=e.width))
        for w in (self.canvas, self.body):
            w.bind("<Enter>", self._bind_wheel)
            w.bind("<Leave>", self._unbind_wheel)

    def _bind_wheel(self, _=None):
        self.canvas.bind_all("<MouseWheel>", self._on_wheel)
        self.canvas.bind_all("<Button-4>", lambda e: self.canvas.yview_scroll(-2, "units"))
        self.canvas.bind_all("<Button-5>", lambda e: self.canvas.yview_scroll(2, "units"))

    def _unbind_wheel(self, _=None):
        for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.canvas.unbind_all(ev)

    def _on_wheel(self, e):
        top, bottom = self.canvas.yview()
        if top <= 0 and bottom >= 1:
            return
        self.canvas.yview_scroll(int(-e.delta / 120) * 2, "units")

    def to_top(self):
        self.canvas.yview_moveto(0)


class Segmented(tk.Frame):
    """大型切換鈕（1D / 2D）。"""

    def __init__(self, parent, options, command):
        super().__init__(parent, bg=T.CHIP, padx=3, pady=3)
        self.command = command
        self.buttons = []
        self.active = 0
        for i, (key, title, sub) in enumerate(options):
            b = tk.Frame(self, bg=T.CHIP, cursor="hand2", padx=10, pady=7)
            t = tk.Label(b, text=title, bg=T.CHIP, fg=T.MUTED, font=T.font(11, "bold"), cursor="hand2")
            s = tk.Label(b, text=sub, bg=T.CHIP, fg=T.FAINT, font=T.font(8), cursor="hand2")
            t.pack(anchor="w")
            s.pack(anchor="w")
            b.grid(row=0, column=i, sticky="nsew", padx=1)
            self.columnconfigure(i, weight=1, uniform="seg")
            for w in (b, t, s):
                w.bind("<Button-1>", lambda e, i=i: self.select(i))
            self.buttons.append((key, b, t, s))
            t._full, t._short = title, f"{key} 分析"
        self._compact = None
        self.bind("<Configure>", self._fit)
        self.paint()

    def _fit(self, event):
        """太窄時改成短標題、藏起副標，不會被切掉。"""
        compact = event.width < T.px(290)
        if compact == self._compact:
            return
        self._compact = compact
        for key, b, t, s in self.buttons:
            t.configure(text=t._short if compact else t._full)
            if compact:
                s.pack_forget()
            else:
                s.pack(anchor="w")

    def select(self, i, notify=True):
        if i == self.active and notify:
            return
        self.active = i
        self.paint()
        if notify:
            self.command(self.buttons[i][0])

    def paint(self):
        for i, (key, b, t, s) in enumerate(self.buttons):
            if i == self.active:
                a = T.ACCENTS[key]
                for w in (b, t, s):
                    w.configure(bg=a["main"])
                on = a.get("on", "#ffffff")
                t.configure(fg=on)
                s.configure(fg=T.mix_color(on, a["main"], 0.25))
            else:
                for w in (b, t, s):
                    w.configure(bg=T.CHIP)
                t.configure(fg=T.MUTED)
                s.configure(fg=T.FAINT)


class ChoiceBar(tk.Frame):
    """一組可點選的選項（標題 + 副標）。量測方式（4 點 / 2 點）用橫排，圖的種類（1D / 2D 磁場 / 2D 電場）用直排。
    options: [(key, 標題, 副標, 顏色 "1D"/"2D")]"""

    def __init__(self, parent, options, command, vertical=False):
        super().__init__(parent, bg=T.CARD)
        self.command = command
        self.vertical = vertical
        self.items = {}
        self.order = []
        self.active = options[0][0]
        for i, (key, title, sub, accent) in enumerate(options):
            b = tk.Frame(self, bg=T.CHIP, cursor="hand2", padx=T.px(9), pady=T.px(5))
            t = tk.Label(b, text=title, bg=T.CHIP, fg=T.MUTED, font=T.font(10, "bold"), cursor="hand2", anchor="w")
            sl = tk.Label(b, text=sub, bg=T.CHIP, fg=T.FAINT, font=T.font(8), cursor="hand2", anchor="w",
                          justify="left")
            t.pack(anchor="w", fill="x")
            sl.pack(anchor="w", fill="x")
            for w in (b, t, sl):
                w.bind("<Button-1>", lambda e, k=key: self.select(k))
            self.items[key] = dict(frame=b, title=t, sub=sl, accent=accent, visible=True, dim=False)
            self.order.append(key)
        self._layout()
        self.paint()

    def _layout(self):
        n = 0
        for key in self.order:
            it = self.items[key]
            it["frame"].grid_forget()
            if not it["visible"]:
                continue
            if self.vertical:
                it["frame"].grid(row=n, column=0, sticky="ew", pady=(0, T.px(3)))
            else:
                it["frame"].grid(row=0, column=n, sticky="nsew", padx=(0, T.px(3)))
                self.columnconfigure(n, weight=1, uniform="choice")
            n += 1
        if self.vertical:
            self.columnconfigure(0, weight=1)

    def select(self, key, notify=True):
        if key not in self.items:
            return
        changed = key != self.active
        self.active = key
        self.paint()
        if notify and changed:
            self.command(key)

    def set_sub(self, key, text, dim=False):
        it = self.items.get(key)
        if it:
            it["sub"].configure(text=text)
            it["dim"] = dim
            self.paint()

    def set_visible(self, key, visible):
        it = self.items.get(key)
        if it and it["visible"] != bool(visible):
            it["visible"] = bool(visible)
            self._layout()

    def set_wrap(self, width):
        for it in self.items.values():
            it["sub"].configure(wraplength=max(width, 80))

    def paint(self):
        for key, it in self.items.items():
            ws = (it["frame"], it["title"], it["sub"])
            if key == self.active:
                a = T.ACCENTS.get(it["accent"], next(iter(T.ACCENTS.values())))
                on = a.get("on", "#ffffff")
                for w in ws:
                    w.configure(bg=a["main"])
                it["title"].configure(fg=on)
                it["sub"].configure(fg=T.mix_color(on, a["main"], 0.25))
            else:
                for w in ws:
                    w.configure(bg=T.CHIP)
                it["title"].configure(fg=T.BORDER if it["dim"] else T.MUTED)
                it["sub"].configure(fg=T.BORDER if it["dim"] else T.FAINT)


class ChipBar(tk.Frame):
    """一排可點選的小標籤（外加條件：全部 / 磁場 / 電場 / 無外加），每個可顯示筆數。"""

    def __init__(self, parent, options, command, accent="1D"):
        super().__init__(parent, bg=T.CARD)
        self.command = command
        self.accent = accent
        self.active = options[0][0]
        self.items = {}
        self.counts = {}
        for i, (key, text, tip) in enumerate(options):
            lab = tk.Label(self, text=text, bg=T.CHIP, fg=T.MUTED, font=T.font(9, "bold"), padx=T.px(7),
                           pady=T.px(3), cursor="hand2")
            lab.grid(row=0, column=i, sticky="ew", padx=(0, T.px(3)))
            self.columnconfigure(i, weight=1)
            lab.bind("<Button-1>", lambda e, k=key: self.select(k))
            lab.bind("<Enter>", lambda e, k=key: self._hover(k, True))
            lab.bind("<Leave>", lambda e, k=key: self._hover(k, False))
            self.items[key] = dict(label=lab, text=text, tip=tip, enabled=True)
        self.paint()

    def _hover(self, key, inside):
        it = self.items[key]
        if key != self.active and it["enabled"]:
            it["label"].configure(bg=T.HOVER if inside else T.CHIP)

    def select(self, key, notify=True):
        if key not in self.items:
            return
        changed = key != self.active
        self.active = key
        self.paint()
        if notify and changed:
            self.command(key)

    def set_counts(self, counts):
        """counts: key -> 筆數（None = 不顯示數字）。0 筆的分類變淡，但還是可以點。"""
        self.counts = dict(counts)
        self.paint()

    def set_accent(self, accent):
        self.accent = accent
        self.paint()

    def paint(self):
        acc = T.ACCENTS.get(self.accent, next(iter(T.ACCENTS.values())))
        for key, it in self.items.items():
            n = self.counts.get(key)
            text = it["text"] + (f" {n}" if n is not None else "")
            on = key == self.active
            it["enabled"] = n is None or n > 0 or on
            it["label"].configure(text=text, bg=acc["main"] if on else T.CHIP,
                                  fg=acc.get("on", "#ffffff") if on else (T.MUTED if it["enabled"] else T.BORDER))


class FeatureList(tk.Frame):
    """依分組列出分析功能的卡片清單。"""

    def __init__(self, parent, on_select):
        super().__init__(parent, bg=T.CARD)
        self.on_select = on_select
        self.cards = {}
        self.selected = None
        self.accent = "1D"
        self._wrap_labels = []
        self._wrap = T.px(210)
        self.bind("<Configure>", self._rewrap)

    def _rewrap(self, event=None):
        """文字寬度跟著欄寬走（欄變窄也不會被切掉）。"""
        w = max((event.width if event is not None else self.winfo_width()) - T.px(70), 120)
        if abs(w - self._wrap) < 6:
            return
        self._wrap = w
        for lab in self._wrap_labels:
            try:
                lab.configure(wraplength=w)
            except tk.TclError:
                pass

    def set_items(self, analyses, accent, selected_name):
        for w in self.winfo_children():
            w.destroy()
        self.cards = {}
        self._wrap_labels = []
        self.accent = accent
        group = None
        for a in analyses:
            if a.group != group:
                group = a.group
                tk.Label(self, text=group, bg=T.CARD, fg=T.FAINT, font=T.font(9, "bold"),
                         anchor="w").pack(fill="x", pady=(10, 3), padx=2)
            self.cards[a.name] = self._make_card(a)
        self.select(selected_name, notify=False)

    def _make_card(self, a):
        acc = T.ACCENTS[self.accent]
        fr = tk.Frame(self, bg=T.CARD, cursor="hand2")
        fr.pack(fill="x", pady=2)
        bar = tk.Frame(fr, bg=T.CARD, width=4)
        bar.pack(side="left", fill="y")
        icon = tk.Label(fr, text=a.icon, bg=T.CARD, fg=acc["main"], font=T.font(15, "bold"),
                        width=2, cursor="hand2")
        icon.pack(side="left", padx=(6, 4), pady=6)
        txt = tk.Frame(fr, bg=T.CARD, cursor="hand2")
        txt.pack(side="left", fill="x", expand=True, pady=6, padx=(0, 6))
        title = tk.Label(txt, text=a.name, bg=T.CARD, fg=T.TEXT, font=T.font(10, "bold"),
                         anchor="w", justify="left", wraplength=self._wrap, cursor="hand2")
        title.pack(fill="x")
        desc_text = (a.help.split("。")[0] if a.help else "")
        if a.modes is not None:
            desc_text = f"[{a.modes_text}] " + desc_text
        desc = tk.Label(txt, text=desc_text, bg=T.CARD, fg=T.MUTED, font=T.font(8),
                        anchor="w", justify="left", wraplength=self._wrap, cursor="hand2")
        desc.pack(fill="x")
        self._wrap_labels += [title, desc]
        widgets = (fr, txt, icon, title, desc)
        for w in widgets:
            w.bind("<Button-1>", lambda e, n=a.name: self.select(n))
            w.bind("<Enter>", lambda e, n=a.name: self._hover(n, True))
            w.bind("<Leave>", lambda e, n=a.name: self._hover(n, False))
        return dict(frame=fr, bar=bar, icon=icon, title=title, desc=desc, txt=txt, enabled=True)

    def _paint(self, name, bg):
        c = self.cards[name]
        for k in ("frame", "icon", "title", "desc", "txt"):
            c[k].configure(bg=bg)

    def _hover(self, name, inside):
        if name == self.selected or name not in self.cards:
            return
        self._paint(name, T.HOVER if inside else T.CARD)

    def select(self, name, notify=True):
        acc = T.ACCENTS[self.accent]
        for n, c in self.cards.items():
            on = n == name
            self._paint(n, acc["soft"] if on else T.CARD)
            c["bar"].configure(bg=acc["main"] if on else T.CARD)
            c["title"].configure(fg=acc["text"] if on else (T.TEXT if c["enabled"] else T.FAINT))
        self.selected = name
        if notify:
            self.on_select(name)

    def set_enabled(self, enabled: dict):
        """依目前選取的資料，把不支援的功能變淡。enabled: 名稱 -> bool"""
        acc = T.ACCENTS[self.accent]
        for n, c in self.cards.items():
            ok = enabled.get(n, True)
            c["enabled"] = ok
            c["icon"].configure(fg=acc["main"] if ok else T.BORDER)
            if n != self.selected:
                c["title"].configure(fg=T.TEXT if ok else T.FAINT)
            c["desc"].configure(fg=T.MUTED if ok else T.BORDER)


class Paned(tk.PanedWindow):
    """可拖曳的分隔區塊。拖曳時只顯示一條線，放開才重新排版 → 不會卡頓（ttk.Panedwindow 會一直重畫）。"""

    def __init__(self, parent, orient="horizontal"):
        super().__init__(parent, orient=orient, opaqueresize=False, sashwidth=T.px(8), sashrelief="flat",
                         bg=T.BG, bd=0, showhandle=False, sashpad=0)
        self._horizontal = orient == "horizontal"

    def add_pane(self, child, stretch=True, size=None, minsize=120):
        kw = {"stretch": "always" if stretch else "never", "minsize": minsize}
        if size:
            kw["width" if self._horizontal else "height"] = size
        self.add(child, **kw)

    def get_sash(self, i):
        try:
            x, y = self.sash_coord(i)
            return int(x if self._horizontal else y)
        except (tk.TclError, TypeError, ValueError):
            return None

    def set_sash(self, i, pos):
        try:
            x, y = self.sash_coord(i)
            if self._horizontal:
                self.sash_place(i, int(pos), y)
            else:
                self.sash_place(i, x, int(pos))
        except (tk.TclError, TypeError, ValueError):
            pass


class Tooltip:
    """滑鼠停在元件上 0.6 秒顯示說明。"""

    def __init__(self, widget, text, wrap=480):
        self.widget, self.text, self.wrap = widget, text, wrap
        self.win = None
        self.job = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, event=None):
        self._cancel()
        self.job = self.widget.after(600, self._show)

    def _cancel(self):
        if self.job is not None:
            try:
                self.widget.after_cancel(self.job)
            except Exception:
                pass
            self.job = None

    def _show(self):
        self.job = None
        if self.win is not None:
            return
        try:
            x = self.widget.winfo_rootx() + 12
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
            self.win = tk.Toplevel(self.widget)
            self.win.wm_overrideredirect(True)
            self.win.wm_geometry(f"+{x}+{y}")
            tk.Label(self.win, text=self.text, bg=T.CARD, fg=T.TEXT, font=T.font(9), justify="left",
                     wraplength=T.px(self.wrap), relief="solid", borderwidth=1, padx=8, pady=5).pack()
        except Exception:
            self.win = None

    def _hide(self, event=None):
        self._cancel()
        if self.win is not None:
            try:
                self.win.destroy()
            except Exception:
                pass
            self.win = None



class Flow(tk.Frame):
    """會自動換行的一列：放不下時，後面的群組換到下一行（不會被切掉）。
    用法：g = flow.group(); 在 g 裡 pack 標籤與元件。right=True 的群組靠右（同一行放得下時）。"""

    def __init__(self, parent, bg, gap=None, pady=None, **kw):
        super().__init__(parent, bg=bg, **kw)
        self.bg = bg
        self.gap = T.px(10) if gap is None else gap
        self.vpad = T.px(3) if pady is None else pady
        self.groups = []
        self._last = None
        self.bind("<Configure>", lambda e: self.reflow())

    def group(self, right=False):
        g = tk.Frame(self, bg=self.bg)
        self.groups.append((g, right))
        self.after_idle(self.reflow)
        return g

    def reflow(self, event=None):
        try:
            width = int(self.winfo_width())
        except (tk.TclError, TypeError, ValueError):
            return
        if width <= 1:
            width = int(self.winfo_reqwidth() or 600) if isinstance(self.winfo_reqwidth(), int) else 600
        sizes = []
        for g, right in self.groups:
            try:
                sizes.append((int(g.winfo_reqwidth()), int(g.winfo_reqheight())))
            except (tk.TclError, TypeError, ValueError):
                sizes.append((100, 24))
        key = (width, tuple(sizes))
        if key == self._last:
            return
        self._last = key
        rows, row, x = [], [], self.gap // 2
        for (g, right), (w, h) in zip(self.groups, sizes):
            if row and x + w > width - self.gap // 2:
                rows.append(row)
                row, x = [], self.gap // 2
            row.append((g, right, w, h, x))
            x += w + self.gap
        if row:
            rows.append(row)
        y = self.vpad
        for row in rows:
            rh = max(h for _, _, _, h, _ in row)
            right_items = [it for it in row if it[1]]
            rx = width - self.gap // 2
            for g, right, w, h, x in reversed(right_items):
                rx -= w
                if rx < x:
                    rx = x
                g.place(x=rx, y=y + (rh - h) // 2)
                rx -= self.gap
            for g, right, w, h, x in row:
                if not right:
                    g.place(x=x, y=y + (rh - h) // 2)
            y += rh + self.vpad
        try:
            if int(self.cget("height") or 0) != y:
                self.configure(height=y)
        except (tk.TclError, TypeError, ValueError):
            pass
