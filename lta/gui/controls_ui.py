"""二極體效應的對照實驗檢查表（v2.213.0，使用者 2026-12-31「1-10」）：清單裡看得到的自動打勾、寫是哪幾筆，其他的自己勾。

有哪幾項、怎麼認在 analysis2d/_controls.py（不讀數據）。自己勾的存在這台電腦的 jde_controls.json（每個樣品一份，用最早那一筆的 GUID 認），
不寫進文字結果、不放進設定檔、AI 連線也看不到；要放進論文的補充資料用「複製清單」。
"""
from __future__ import annotations

import json
import os
import tkinter as tk
from tkinter import ttk

from ..analysis2d import _controls as K
from ..core import devices as DV
from ..core.paths import user_dir
from . import theme as T
from .widgets import Pill, ScrollFrame, Tooltip

FILE = "jde_controls.json"


def _path():
    return os.path.join(user_dir(), FILE)


def load():
    try:
        with open(_path(), encoding="utf-8") as f:
            d = json.load(f)
        return {str(k): [str(x) for x in v] for k, v in d.items() if isinstance(v, list)}
    except (OSError, ValueError, AttributeError):
        return {}


def save(book):
    tmp = _path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({k: v for k, v in book.items() if v}, f, ensure_ascii=False)
    os.replace(tmp, _path())


def sample_of(app, infos):
    """選起來的是哪個樣品 → (認它用的字, 給人看的名字)。"""
    devs, _loose = DV.split([(r.run_id, r.exp_name) for r in app.all_runs])
    ids = {i.run_id for i in infos}
    d = next((d for d in devs if ids & set(d.runs)), None)
    first = d.first if d else min(ids)
    info = next((r for r in app.all_runs if r.run_id == first), infos[0])
    return str(getattr(info, "guid", "") or f"{os.path.basename(str(getattr(info, 'db_path', '') or ''))}#{first}"), f"接點 {DV.pins_text(d.pins)}" if d else f"run {first}"


def as_text(who, got, done):
    """整張清單 → 純文字（貼到筆記、論文的補充資料）。"""
    out = [f"二極體效應的對照實驗（{who}）"]
    for key, what, why, _how in K.ITEMS:
        out.append(f"[{'x' if key in got or key in done else ' '}] {what}（排除：{why}）" + (f"：{got[key]}" if key in got else ""))
    return "\n".join(out)


def long(s):
    """秒 → 「45 分」「1.5 小時」：只是估的，寫到半小時就夠。"""
    m = s / 60
    return f"{max(round(m), 1)} 分" if m < 90 else f"{round(m / 30) / 2:g} 小時"


def _lines(app, infos):
    """選的圖一張有幾條 I–V（已經讀進來的才知道）。"""
    ids = {i.run_id for i in infos}
    for it in getattr(app, "last_items", None) or []:
        try:
            if it.run_id in ids and it.info.is_2d:
                return int(it.map2d().slow.values.shape[0])
        except (AttributeError, ValueError, KeyError, IndexError):
            continue
    return 0


class ControlsDialog(tk.Toplevel):
    def __init__(self, app, infos):
        super().__init__(app.root)
        self.app, self.acc = app, T.ACCENTS[app.category]
        self.key, self.who = sample_of(app, infos)
        self.book = load()
        self.got, self.done = K.seen(infos, app.all_runs), set(self.book.get(self.key, ()))
        self.cost = K.need(infos, app.all_runs, self.got, lines=_lines(app, infos))      # 還缺的大約要量多久（v2.218.0）
        self.title("二極體效應的對照實驗")
        self.configure(bg=T.CARD, padx=T.px(14), pady=T.px(12))
        try:
            self.transient(app.root)
        except tk.TclError:
            pass
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry(f"{min(T.px(640), int(sw * 0.92))}x{min(T.px(640), int(sh * 0.86))}")
        self.minsize(T.px(360), T.px(280))
        bar = tk.Frame(self, bg=T.CARD)                                       # 按鈕先放最下面：視窗矮時不會被擠掉
        bar.pack(side="bottom", fill="x", pady=(T.px(10), 0))
        ttk.Button(bar, text="關閉", style="Small.TButton", command=self.destroy).pack(side="right")
        b = ttk.Button(bar, text="複製清單", style="Small.TButton", command=self.copy)
        b.pack(side="right", padx=T.px(6))
        Tooltip(b, "整張清單變成文字：貼到筆記、或論文的補充資料")
        self.note = tk.Label(bar, text="自己勾的只存在這台電腦", bg=T.CARD, fg=T.NOTE, font=T.font(9), anchor="w")
        self.note.pack(side="left")
        top = tk.Frame(self, bg=T.CARD)
        top.pack(fill="x")
        self.head = tk.Label(top, bg=T.CARD, fg=T.TEXT, font=T.font(12, "bold"), anchor="w")
        self.head.pack(side="left")
        tk.Label(top, text=self.who, bg=T.CARD, fg=T.MUTED, font=T.font(9), anchor="w").pack(side="left", padx=T.px(10))
        self.bar = tk.Canvas(self, height=T.px(5), bg=T.CARD, highlightthickness=0, bd=0)      # 做了幾項：細的一條
        self.bar.pack(fill="x", pady=(T.px(6), T.px(8)))
        self.total = tk.Label(self, bg=T.CARD, fg=T.MUTED, font=T.font(9), anchor="w", justify="left")
        if self.cost:
            self.total.pack(fill="x", pady=(0, T.px(6)))
            self.total.bind("<Configure>", lambda e: self.total.configure(wraplength=max(e.width - T.px(4), T.px(160))))
        self.bar.bind("<Configure>", lambda e: self._count())
        sf = ScrollFrame(self, bg=T.CARD)                                     # 放不下就捲
        sf.pack(fill="both", expand=True)
        self.rows = {}
        for n, item in enumerate(K.ITEMS):
            self._row(sf.body, n, *item)
        self._count()
        self.bind("<Escape>", lambda e: self.destroy())

    def _row(self, parent, n, key, what, why, how):
        auto = key in self.got
        if n:
            tk.Frame(parent, bg=T.BORDER, height=1).pack(fill="x")
        row = tk.Frame(parent, bg=T.CARD, padx=T.px(6), pady=T.px(7), cursor="" if auto else "hand2")
        row.pack(fill="x")
        mark = tk.Label(row, bg=T.CARD, font=T.font(12, "bold"), width=2)
        mark.pack(side="left", anchor="n")
        box = tk.Frame(row, bg=T.CARD)
        box.pack(side="left", fill="x", expand=True)
        line = tk.Frame(box, bg=T.CARD)
        line.pack(fill="x")
        name = tk.Label(line, text=what, bg=T.CARD, fg=T.TEXT, font=T.font(10, "bold"), anchor="w", justify="left")
        name.pack(side="left")
        tag = Pill(line, text=self.got[key] if auto else "自己勾", bg=T.CHIP, fg=self.acc["text"] if auto else T.MUTED, font=T.font(8), padx=T.px(7), pady=T.px(1))
        tag.pack(side="right", padx=(T.px(6), 0))
        cost = "" if auto or key not in self.cost else f"\n大約要 {long(self.cost[key][0])}（{self.cost[key][1]}）"
        text = tk.Label(box, text=f"排除：{why}\n{how}{cost}", bg=T.CARD, fg=T.MUTED, font=T.font(9), anchor="w", justify="left")
        text.pack(fill="x", pady=(T.px(2), 0))
        text.bind("<Configure>", lambda e: text.configure(wraplength=max(e.width - T.px(4), T.px(160))))
        self.rows[key] = (mark, tag, auto)
        if auto:
            Tooltip(tag, "從清單的描述、磁場和電流的範圍看出來的")
        else:
            for w in (row, mark, box, line, name, tag, text):                 # 點整列都可以
                w.bind("<Button-1>", lambda e, k=key: self.toggle(k))

    def toggle(self, key):
        if key in self.got:
            return
        self.done ^= {key}
        self.book[self.key] = [k for k, *_rest in K.ITEMS if k in self.done]
        try:
            save(self.book)
        except OSError as e:
            self.note.configure(text=f"存不了：{e}", fg=T.WARNING)
        self._count()

    def _count(self):
        have = [k for k, *_rest in K.ITEMS if k in self.got or k in self.done]
        for key, (mark, tag, auto) in self.rows.items():
            on = key in have
            mark.configure(text="✓" if on else "○", fg=self.acc["main"] if on else T.FAINT)
            if not auto:
                tag.configure(text="做過了" if on else "自己勾")
        self.head.configure(text=f"做了 {len(have)}／{len(K.ITEMS)} 項")
        left = [self.cost[k][0] for k in self.cost if k not in have]
        self.total.configure(text=f"還缺的大約再量 {long(sum(left))}（照選的這幾張量了多久估的；升降溫、換接線、等磁場沒有算）" if left else "還缺的不用再掃圖")
        w, h = max(self.bar.winfo_width(), 1), T.px(5)
        self.bar.delete("all")
        self.bar.create_rectangle(0, 0, w, h, fill=T.CHIP, width=0)
        self.bar.create_rectangle(0, 0, int(w * len(have) / len(K.ITEMS)), h, fill=self.acc["main"], width=0)

    def copy(self):
        self.clipboard_clear()
        self.clipboard_append(as_text(self.who, self.got, self.done))
        self.note.configure(text="複製好了", fg=T.MUTED)


def open_dialog(app):
    """JDE 頁圖上方的「對照實驗」。"""
    infos = app._selected_infos()
    if not infos:
        app.status("先選幾張 2D 磁場圖", "info")
        return None
    old = getattr(app, "_controls_dlg", None)
    try:
        if old is not None and old.winfo_exists():
            old.destroy()
    except tk.TclError:
        pass
    app._controls_dlg = ControlsDialog(app, infos)
    return app._controls_dlg
