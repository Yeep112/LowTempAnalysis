"""✎ 改標籤（v2.180.0，使用者 2026-12-28）：描述打錯、軟體讀錯溫度／磁場／閘極／接點時，在 run 清單直接改。

清單雙擊「T (K)」那一格、選好按 F2、或右鍵「改標籤」。可以一次改很多筆（只改填的那幾樣）。
改的是軟體讀到的那一份描述（core/relabel），資料庫（.db）不動；Ctrl+Z 復原，也可以一鍵回到資料庫寫的。"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from ..core import relabel as R
from . import theme as T
from .widgets import Tooltip, scroll_dialog


def change(app, mapping, record=True):
    """{run: 新的描述（None = 回到資料庫寫的）} → 清單、圖例、標題、排序、擬合全部跟著變。回傳真的改了的 {run: (以前, 現在)}。"""
    if not app.db or not mapping:
        return {}
    try:
        done = app.db.relabel(mapping)
    except OSError as e:
        app.status(f"標籤沒有改成：{R.path_for(app.db.path)} 寫不進去（{e.strerror or e}）", "error")
        return {}
    if not done:
        return {}
    if record:
        app._push_history([("__relabel__", "", rid, old, new) for rid, (old, new) in done.items()])
    for rid in done:                                   # 重新整理過之後，讀進來的資料可能還拿著舊的那一份
        ds = app.cache.get(rid)
        if ds is not None:
            ds.info = app.db.info(rid)
    app._fill_tree()
    app._refresh_item_table()
    app._show_desc()
    rid, (old, new) = next(iter(done.items()))
    say = f"run {rid}：{R.differs(new, old)}" + (f"，共改 {len(done)} 筆" if len(done) > 1 else "")
    gone = [r for r in done if not app.tree.exists(str(r))]
    if gone:
        say += f"；run {'、'.join(map(str, gone[:3]))} 現在不在這一頁（接點或搜尋條件不一樣了）"
    app.status(say + "（資料庫沒動；Ctrl+Z 復原）", "ok")
    if set(done) & ({int(i) for i in app.tree.selection()} | set(app._plotted_ids())):
        app._schedule_plot(30)
    return done


def describe(c):
    return f"run {c[2]}：{R.differs(c[4], c[3])}"


def restore_ids(app, ids):
    """這幾筆裡改過標籤的。"""
    out = []
    for rid in ids:
        try:
            if app.db.info(int(rid)).raw_name:
                out.append(int(rid))
        except KeyError:
            continue
    return out


class Dialog:
    """一筆：四樣（溫度、磁場、閘極、接點）和整段描述互相跟著變。好幾筆：只改填的那幾樣，另外可以「找…換成…」。"""

    def __init__(self, app, ids, focus="T"):
        self.app, self.infos = app, [app.db.info(int(r)) for r in ids]
        self.one = len(self.infos) == 1
        self.now = [R.read(i.exp_name) for i in self.infos]
        self.base = self.infos[0].exp_name if self.one else ""
        self.start = {k: self.now[0][k] if len({n[k] for n in self.now}) == 1 else "" for k in R.FIELDS}
        self.mixed = {k for k in R.FIELDS if len({n[k] for n in self.now}) > 1}
        self._busy = False
        self.vars, self.entries, self.result = {}, {}, None
        win = self.win = tk.Toplevel(app.root)
        who = f"run {self.infos[0].run_id}" if self.one else f"{len(self.infos)} 筆"
        win.title(f"改標籤：{who}")
        win.configure(bg=T.CARD)
        try:
            win.transient(app.root)
        except tk.TclError:
            pass
        sf = scroll_dialog(win)
        f = tk.Frame(sf.body, bg=T.CARD)
        f.pack(fill="both", expand=True, padx=T.px(16), pady=(T.px(12), T.px(4)))
        f.columnconfigure(1, weight=1)
        tk.Label(f, text=f"改標籤　{who}", bg=T.CARD, fg=T.TEXT, font=T.font(12, "bold"), anchor="w").grid(
            row=0, column=0, columnspan=3, sticky="w")
        tk.Label(f, text="改的是軟體讀到的標籤：排序、圖例、標題、擬合都跟著變。原始的 .db 不會動，隨時可以改回來。",
                 bg=T.CARD, fg=T.MUTED, font=T.font(9), anchor="w", justify="left", wraplength=T.px(520)).grid(
            row=1, column=0, columnspan=3, sticky="w", pady=(T.px(2), T.px(8)))
        raw = R.read(self.infos[0].raw_name or self.infos[0].exp_name) if self.one else {}
        for k, key in enumerate(R.FIELDS):
            var = self.vars[key] = tk.StringVar(win, value=self.start[key])
            hint = "每一筆不一樣；填了就全部改成這個" if key in self.mixed else R.HINTS[key]
            if self.one and self.infos[0].raw_name and key in R.changed(self.infos[0].exp_name, self.infos[0].raw_name):
                hint = "資料庫寫的：" + (raw[key] or "沒寫")
            self._row(f, 2 + k, key, R.NAMES[key], var, hint, 26)
        r = 2 + len(R.FIELDS)
        if self.one:
            tk.Frame(f, bg=T.BORDER, height=1).grid(row=r, column=0, columnspan=3, sticky="we", pady=T.px(8))
            var = self.vars["desc"] = tk.StringVar(win, value=self.base)
            self._row(f, r + 1, "desc", R.NAMES["desc"], var, None, 58)
        else:
            tk.Frame(f, bg=T.BORDER, height=1).grid(row=r, column=0, columnspan=3, sticky="we", pady=T.px(8))
            tk.Label(f, text="描述裡的字", bg=T.CARD, fg=T.TEXT, font=T.font(10)).grid(row=r + 1, column=0, sticky="w", padx=(0, T.px(10)))
            box = tk.Frame(f, bg=T.CARD)
            box.grid(row=r + 1, column=1, columnspan=2, sticky="w")
            for key, text in (("find", ""), ("to", "換成")):
                if text:
                    tk.Label(box, text=text, bg=T.CARD, fg=T.MUTED, font=T.font(10)).pack(side="left", padx=T.px(6))
                var = self.vars[key] = tk.StringVar(win)
                e = self.entries[key] = ttk.Entry(box, textvariable=var, width=20)
                e.pack(side="left")
        self.say = tk.Label(f, text="", bg=T.CARD, fg=T.MUTED, font=T.font(9), anchor="nw", justify="left", height=2, wraplength=T.px(560))
        self.say.grid(row=r + 2, column=0, columnspan=3, sticky="we", pady=(T.px(10), 0))
        bar = sf.bar(padx=T.px(16), pady=(T.px(8), T.px(12)))
        self.ok = ttk.Button(bar, text="套用", style="Accent.TButton", command=self.apply)
        self.ok.pack(side="right")
        ttk.Button(bar, text="取消", style="Ghost.TButton", command=win.destroy).pack(side="right", padx=(0, T.px(6)))
        back = restore_ids(app, [i.run_id for i in self.infos])
        if back:
            b = ttk.Button(bar, text="回到資料庫寫的" + ("" if self.one else f"（{len(back)} 筆）"), style="Ghost.TButton", command=lambda: self.reset(back))
            b.pack(side="left")
            Tooltip(b, "拿掉改過的標籤，用資料庫裡原本的描述")
        for key, var in self.vars.items():
            var.trace_add("write", lambda *_a, k=key: self._typed(k))
        win.bind("<Return>", lambda e: self.apply())
        win.bind("<Escape>", lambda e: win.destroy())
        self.plan = {}
        self._preview()
        sf.fit()
        e = self.entries.get(focus) or self.entries["T"]
        e.focus_set()
        e.icursor("end")
        app._label_win = self

    def _row(self, f, row, key, name, var, hint, width):
        tk.Label(f, text=name, bg=T.CARD, fg=T.TEXT, font=T.font(10), anchor="w").grid(
            row=row, column=0, sticky="w", padx=(0, T.px(10)), pady=T.px(3))
        e = self.entries[key] = ttk.Entry(f, textvariable=var, width=width)
        e.grid(row=row, column=1, columnspan=1 if hint else 2, sticky="we", pady=T.px(3))
        if hint:
            tk.Label(f, text=hint, bg=T.CARD, fg=T.MUTED, font=T.font(9), anchor="w").grid(row=row, column=2, sticky="w", padx=(T.px(8), 0))

    # ---------------------------------------------------------------- 打字的時候
    def _typed(self, key):
        if self._busy:
            return
        self._busy = True
        try:
            if key == "desc":                            # 直接改整段：四樣照新的描述重讀
                self.base = self.vars["desc"].get()
                self.start = R.read(self.base)
                for k in R.FIELDS:
                    self.vars[k].set(self.start[k])
            elif self.one:
                try:
                    self.vars["desc"].set(R.write(self.base, self._filled()))
                except R.Wrong:
                    pass                                 # 還沒打完：下面那一行會說哪裡看不懂
        finally:
            self._busy = False
        self._preview()

    def _filled(self):
        """改過的那幾樣（和一開始不一樣的）。"""
        return {k: self.vars[k].get().strip() for k in R.FIELDS if self.vars[k].get().strip() != self.start[k]}

    def _wanted(self):
        """{run: 新的描述}，只有真的會變的；看不懂 → Wrong。"""
        fill, out = self._filled(), {}
        for i in self.infos:
            new = R.write(self.base if self.one else i.exp_name, fill)
            if not self.one and self.vars["find"].get():
                new = new.replace(self.vars["find"].get(), self.vars["to"].get())
            if new.strip() != i.exp_name:
                out[i.run_id] = new.strip()
        return out

    def _preview(self):
        try:
            self.plan, wrong = self._wanted(), ""
        except R.Wrong as e:
            self.plan, wrong = {}, str(e)
        by = {i.run_id: i.exp_name for i in self.infos}
        each = {r: R.differs(n, by[r]) for r, n in self.plan.items()}
        if len(set(each.values())) == 1:                 # 每一筆改的都一樣：寫一次就好
            head = next(iter(each.values()))
        else:
            head = "；".join(f"run {r} {t}" for r, t in list(each.items())[:2]) + ("…" if len(each) > 2 else "")
        text = wrong or ("還沒有改任何一樣" if not self.plan else ("會改：" if self.one else f"會改 {len(self.plan)} 筆：") + head)
        self.say.configure(text=text, fg=T.ERROR if wrong else T.TEXT if self.plan else T.MUTED)
        self.ok.state(["!disabled"] if self.plan else ["disabled"])

    def apply(self):
        self._preview()
        if not self.plan:
            return None
        done = change(self.app, self.plan)
        if done:                                         # 存不了：視窗留著，填的不會不見
            self.result = done
            self.win.destroy()
        return done

    def reset(self, ids):
        done = change(self.app, {r: None for r in ids})
        if done:
            self.result = done
            self.win.destroy()
        return done


def dialog(app, ids=None, focus="T"):
    ids = [int(i) for i in (ids if ids is not None else app.tree.selection())]
    if not app.db or not ids:
        app.status("先在清單選 run，再按 F2 或右鍵「改標籤」", "warn")
        return None
    return Dialog(app, ids, focus)
