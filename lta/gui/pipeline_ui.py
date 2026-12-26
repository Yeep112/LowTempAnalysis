"""「🧪 資料處理」視窗：可疊的處理步驟（平滑 → 背景相減 → 微分 → log …）。

每一步可以開關、↑↓ 調順序、刪除；改了馬上重畫。設定存在每個資料庫，Ctrl+Z 可以復原。"""
import copy
import tkinter as tk
from dataclasses import replace
from tkinter import ttk

import numpy as np

from ..core import pipeline as PL
from . import theme as T
from .widgets import Tooltip, scroll_dialog, round_box


class PipelineDialog:
    def __init__(self, app):
        self.app = app
        self.detail_buttons = {}
        old = getattr(app, "_pipe_dlg", None)
        try:
            if old is not None and old.win.winfo_exists():
                old.win.deiconify()
                old.win.lift()
                old.win.focus_force()
                self.win = None
                return
        except tk.TclError:
            pass
        app._pipe_dlg = self
        win = tk.Toplevel(app.root)
        self.win = win
        win.title("🧪 資料處理（套用到所有分析）")
        win.configure(bg=T.CARD)
        try:
            win.transient(app.root)
        except tk.TclError:
            pass
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda e: self.close())
        win.bind("<Control-z>", lambda e: app.undo(e))
        win.bind("<Control-y>", lambda e: app.redo(e))
        self.sf = scroll_dialog(win)
        self.body = self.sf.body
        self._n = None
        self.refresh()

    def close(self):
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        self.app._pipe_dlg = None

    # ------------------------------------------------------------------ 畫面
    def refresh(self):
        if self.win is None:
            return
        try:
            if not self.win.winfo_exists():
                return
        except tk.TclError:
            return
        for w in self.body.winfo_children():
            w.destroy()
        app = self.app
        pipe = PL.normalize(app._pipeline)
        acc = T.ACCENTS.get(app.category, T.ACCENTS["1D"])
        pad = dict(padx=14)
        top = tk.Frame(self.body, bg=T.CARD)
        top.pack(fill="x", pady=(12, 4), **pad)
        self.on_var = tk.BooleanVar(value=pipe["on"])
        ttk.Checkbutton(top, text="啟用資料處理", variable=self.on_var,
                        command=lambda: self._set(on=bool(self.on_var.get()))).pack(side="left")
        tk.Label(top, text="套用到", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(side="left", padx=(14, 4))
        self.scope_var = tk.StringVar(value=pipe["scope"])
        cb = ttk.Combobox(top, textvariable=self.scope_var, values=PL.SCOPES, state="readonly", width=8)
        cb.pack(side="left")
        cb.bind("<<ComboboxSelected>>", lambda e: self._set(scope=self.scope_var.get()))
        tk.Label(self.body, text="由上往下依序處理每一筆資料（1D：量到的值對掃描軸；2D：每一條掃描各自處理），"
                                 "處理後的資料會用在所有分析功能（Ic、電阻、微分、色圖、疊圖…）。"
                                 "每一步可以先關掉不用刪；↑ ↓ 調順序；Ctrl+Z 復原。啟用時圖的標題旁邊會出現 🧪 提醒。",
                 bg=T.CARD, fg=T.MUTED, font=T.font(9), justify="left", anchor="w",
                 wraplength=T.px(600)).pack(fill="x", pady=(0, 8), **pad)

        lst = tk.Frame(self.body, bg=T.CARD)
        lst.pack(fill="x", **pad)
        if not pipe["steps"]:
            tk.Label(lst, text="還沒有步驟：按下面的「＋ 加一步」或選一個範本。", bg=T.CARD, fg=T.FAINT,
                     font=T.font(9)).pack(anchor="w", pady=6)
        n = len(pipe["steps"])
        self.detail_buttons = {}
        for i, st in enumerate(pipe["steps"]):
            self._row(lst, i, n, st, acc, pipe["on"])

        bot = tk.Frame(self.body, bg=T.CARD)
        bot.pack(fill="x", pady=(10, 4), **pad)
        add = ttk.Menubutton(bot, text="＋ 加一步")
        m = tk.Menu(add, tearoff=False)
        for key in PL.ORDER:
            m.add_command(label=f"{PL.STEPS[key][0]}　— {PL.STEPS[key][2][:28]}",
                          command=lambda k=key: self._add(k))
        add["menu"] = m
        add.pack(side="left")
        pre = ttk.Menubutton(bot, text="▤ 範本")
        m2 = tk.Menu(pre, tearoff=False)
        for name, keys in PL.PRESETS.items():
            m2.add_command(label=name, command=lambda ks=keys: self._preset(ks))
        mine = self._templates()
        if mine:
            m2.add_separator()
            for name in sorted(mine):
                m2.add_command(label=f"★ {name}", command=lambda n=name: self._use_template(n))
        m2.add_separator()
        m2.add_command(label="💾 把目前的步驟存成範本…", command=self._save_template)
        if mine:
            dm = tk.Menu(m2, tearoff=False)
            for name in sorted(mine):
                dm.add_command(label=name, command=lambda n=name: self._delete_template(n))
            m2.add_cascade(label="刪除我的範本", menu=dm)
        m2.add_separator()
        m2.add_command(label="⇩ 匯出成檔案（給別的電腦 / 同學）…", command=self._export)
        m2.add_command(label="⇧ 從檔案匯入…", command=self._import)
        m2.add_command(label="⧉ 用另一個資料庫的設定…", command=self._from_other_db)
        pre["menu"] = m2
        pre.pack(side="left", padx=(6, 0))
        Tooltip(pre, "內建範本、你存的範本（★，所有資料庫都能用）、匯出 / 匯入成 .json 檔、或直接沿用另一個資料庫的設定")
        ttk.Button(bot, text="全部清除", style="Small.TButton",
                   command=lambda: self._set(steps=[], on=False)).pack(side="left", padx=(6, 0))
        ttk.Button(bot, text="關閉", style="Small.TButton", command=self.close).pack(side="right")
        steps = PL.active_steps(pipe)
        txt = ("目前：" + PL.describe(steps)) if steps else "目前：不處理（使用原始資料）"
        tk.Label(self.body, text=txt, bg=T.CARD, fg=acc["text"] if steps else T.FAINT, font=T.font(9, "bold"),
                 anchor="w", justify="left", wraplength=T.px(600)).pack(fill="x", pady=(4, 12), **pad)
        # v2.101.0（建議 25）：處理前後的小圖；v2.102.0：可以選預覽哪一筆，還沒讀進來的在背景讀
        infos = app._selected_infos() if app.db else []
        if len(infos) > 1:
            pr = tk.Frame(self.body, bg=T.CARD)
            pr.pack(fill="x", **pad)
            tk.Label(pr, text="預覽哪一筆", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(side="left")
            names = [f"run {i.run_id}" for i in infos[:40]]
            names.append(self.MULTI)                                 # v2.107.0：前 3 筆處理後疊在一起（v2.108.0：2D 疊各自中間那一條）
            cur = getattr(self, "prev_run", None)
            self.prev_var = tk.StringVar(value=self.MULTI if (getattr(self, "prev_multi", False) and self.MULTI in names)
                                         else f"run {cur}" if cur in [i.run_id for i in infos[:40]] else names[0])
            cbp = ttk.Combobox(pr, textvariable=self.prev_var, values=names, state="readonly", width=16)
            cbp.pack(side="left", padx=(6, 0))
            cbp.bind("<<ComboboxSelected>>", lambda e: self._pick_preview(self.prev_var.get()))
        self.prev_lab = tk.Label(self.body, bg=T.CARD, fg=T.FAINT, font=T.font(9), anchor="w", justify="left")
        self.prev_lab.pack(fill="x", pady=(0, 12), **pad)
        self._schedule_preview()
        if n != self._n:                                 # 步驟數變了 → 視窗重新包住內容（不超過螢幕，超過就捲動）
            self._n = n
            self.sf.fit(min_w=T.px(640))

    MULTI = "前 3 筆疊在一起"

    def _pick_preview(self, name):
        if name == self.MULTI:
            self.prev_multi = True
            self._schedule_preview()
        else:
            self.prev_multi = False
            self.set_preview_run(int(name.split()[-1]))

    @staticmethod
    def shown(x, y):
        """預覽的一條線：換成和正式的圖一樣的符號、單位（以前寫 appl_current (A)、0.0003；v2.165.0）→ (x 數字, y 數字, x 名稱, y 名稱)。x、y 是 Axis。"""
        from ..core import measurement as M
        sx, ux = M.si_scale(x.values, x.unit, name=x.name)
        sy, uy = M.si_scale(y.values, y.unit, name=y.name, per=sx)
        return x.values / sx, y.values / sy, f"{x.sym} ({ux})" if ux else x.sym, f"{y.sym} ({uy})" if uy else y.sym

    def multi_data(self, n=3):
        """「前 3 筆疊在一起」：選取的前 n 筆 1D 各自處理後的曲線 → ([(x, y, 名稱)], (x 標籤, y 標籤))；
        還沒讀進來的在背景讀（回 None 和說明）。"""
        from ..core.registry import Item
        from ..core import measurement as M
        app = self.app
        infos = list(app._selected_infos() if app.db else [])[:n]
        if not infos:
            return None, "在資料清單選幾筆資料。"
        steps = PL.active_steps(PL.normalize(app._pipeline), app.category)
        raw = []
        for info in infos:
            ds = app.cache.get(info.run_id)
            if ds is None:
                self._load_bg(info.run_id)
                return None, f"讀取 run {info.run_id} 中…（讀好就畫）"
            if getattr(info, "is_2d", False):                        # 2D：中間那一條掃描
                m = Item(ds, "", "#2563eb", steps=steps).map2d()
                r = m.z.values.shape[0] // 2
                raw.append((replace(m.fast, values=m.fast.values[r]), replace(m.z, values=m.z.values[r]), info.run_id))
                continue
            c = Item(ds, "", "#2563eb", steps=steps).curve()
            raw.append((c.x, c.y, info.run_id))
        x0, y0 = (replace(raw[0][k], values=np.concatenate([np.ravel(q[k].values) for q in raw])) for k in (0, 1))      # 好幾條共用一個單位
        _x, _y, xl, yl = self.shown(x0, y0)
        sx = M.si_scale(x0.values, x0.unit, name=x0.name)[0]
        sy = M.si_scale(y0.values, y0.unit, name=y0.name, per=sx)[0]
        return ([(x.values / sx, y.values / sy, f"run {rid}") for x, y, rid in raw], (xl, yl)), ""

    def step_times(self, ds, steps, is_2d):
        """每個步驟各花多久（毫秒）：[(名稱, ms)]。1D 逐步累加著量；2D 只量整筆（回一項「整筆」）。只在預覽時量一次。"""
        import time
        from ..core.registry import Item
        out = []
        if not steps:
            return out
        if is_2d:
            t = time.perf_counter()
            Item(ds, "", "C0", steps=steps).map2d()
            return [("整筆", (time.perf_counter() - t) * 1e3)]
        prev = 0.0
        for k in range(1, len(steps) + 1):
            t = time.perf_counter()
            Item(ds, "", "C0", steps=steps[:k]).curve()
            dt = (time.perf_counter() - t) * 1e3
            out.append((PL.STEPS[steps[k - 1]["key"]][0], max(dt - prev, 0.0)))
            prev = dt
        return out

    @staticmethod
    def times_text(times):
        if not times:
            return ""
        return "　花的時間：" + "、".join(f"{n} {ms:.0f} ms" if ms >= 1 else f"{n} <1 ms" for n, ms in times)

    def _schedule_preview(self):
        job = getattr(self, "_prev_job", None)
        if job:
            try:
                self.win.after_cancel(job)
            except tk.TclError:
                pass
        self._prev_job = self.win.after(200, self.draw_preview)

    def preview_data(self):
        """(處理前 (x, y), 處理後 (x, y), x 標籤, (y 標籤前, 後), 說明)；沒有可以預覽的 → None 和原因。"""
        from ..core.registry import Item
        app = self.app
        if not app.db:
            return None, "開了資料庫、選一筆資料，這裡會畫處理前後的比較。"
        infos = app._selected_infos()
        if not infos:
            return None, "在資料清單選一筆，這裡會畫處理前後的比較。"
        want = getattr(self, "prev_run", None)
        info = next((i for i in infos if i.run_id == want), infos[0])
        ds = app.cache.get(info.run_id)
        if ds is None:
            self._load_bg(info.run_id)
            return None, f"讀取 run {info.run_id} 中…（讀好就畫處理前後）"
        steps = PL.active_steps(PL.normalize(app._pipeline), app.category)
        it0 = Item(ds, "", "#9ca3af", steps=[])
        it1 = Item(ds, "", "#2563eb", steps=steps)
        what = f"run {info.run_id}"
        if getattr(info, "is_2d", False):
            m0, m1 = it0.map2d(), it1.map2d()
            r0, r1 = m0.z.values.shape[0] // 2, m1.z.values.shape[0] // 2
            was, now = (((replace(m.fast, values=m.fast.values[r]), replace(m.z, values=m.z.values[r]))) for m, r in ((m0, r0), (m1, r1)))
            what += " 中間那一條（2D 每一條各自處理）"
        else:
            c0, c1 = it0.curve(), it1.curve()
            was, now = (c0.x, c0.y), (c1.x, c1.y)
        (x0, y0, xl, yl0), (x1, y1, _xl, yl1) = self.shown(*was), self.shown(*now)
        return ((x0, y0), (x1, y1), xl, (yl0, yl1), what), ""

    def set_preview_run(self, rid):
        self.prev_run = int(rid)
        self._schedule_preview()

    def _load_bg(self, rid):
        """還沒讀進來的 run 在背景讀（不卡畫面），讀好放進快取再畫預覽。"""
        if getattr(self, "_loading", None) == rid:
            return
        self._loading = rid
        db = self.app.db

        def done(ds, err):
            self._loading = None
            if err is None and ds is not None and self.app.db is db:
                self.app.cache[rid] = ds
                self._schedule_preview()
            elif err is not None:
                try:
                    self.prev_lab.configure(text=f"run {rid} 讀不到：{err}", image="")
                except tk.TclError:
                    pass
        self.app._bg(lambda: db.load(rid), done)

    def draw_preview(self):
        self._prev_job = None
        lab = getattr(self, "prev_lab", None)
        try:
            if lab is None or not lab.winfo_exists():
                return
        except tk.TclError:
            return
        try:
            if getattr(self, "prev_multi", False):
                md, why = self.multi_data()
                if md is None:
                    lab.configure(image="", text=why)
                    lab._img = None
                    return
                from . import minipreview as MP
                curves, labs = md
                png = MP.mini_plot_png(None, T.DARK, T.px(560), T.px(220), curves=curves, labels=labs)
                img = MP.photo_png(lab, png)
                lab.configure(image=img, text=f"處理後疊在一起（{'、'.join(c[2] for c in curves)}）", compound="bottom")
                lab._img = img
                self.previews = getattr(self, "previews", 0) + 1
                if self.previews == 1:
                    self.sf.fit(min_w=T.px(640))
                return
            data, why = self.preview_data()
            if data is None:
                lab.configure(image="", text=why)
                lab._img = None
                return
            from . import minipreview as MP
            before, after, xl, yls, what = data
            acc = T.ACCENTS.get(self.app.category, T.ACCENTS["1D"])
            png = MP.before_after_png(before, after, xl, yls, acc["main"], T.DARK, T.px(560), T.px(220))
            img = MP.photo_png(lab, png)
            tt = ""
            try:                                                # v2.107.0：每個步驟花多久（看得出哪一步慢）
                app = self.app
                infos = app._selected_infos()
                want = getattr(self, "prev_run", None)
                info = next((i for i in infos if i.run_id == want), infos[0])
                steps = PL.active_steps(PL.normalize(app._pipeline), app.category)
                self.last_times = self.step_times(app.cache.get(info.run_id), steps, getattr(info, "is_2d", False))
                tt = self.times_text(self.last_times)
            except Exception:
                self.last_times = []
            lab.configure(image=img, text=f"處理前後（{what}）{tt}", compound="bottom", wraplength=T.px(600))
            lab._img = img
            self.previews = getattr(self, "previews", 0) + 1
            if self.previews == 1:                              # 第一次有圖：視窗長高包住它（不超過螢幕，超過就捲動）
                self.sf.fit(min_w=T.px(640))
        except Exception as e:                                  # 預覽畫不出來不影響處理本身
            lab.configure(image="", text=f"（預覽畫不出來：{type(e).__name__}）")
            lab._img = None

    def _row(self, parent, i, n, st, acc, master_on):
        name, params, tip = PL.STEPS[st["key"]]
        on = bool(st["on"])
        bg = acc["soft"] if on and master_on else T.SUBTLE
        fr = tk.Frame(parent, bg=bg, highlightthickness=1, highlightbackground=T.BORDER, padx=8, pady=5)
        fr.pack(fill="x", pady=2)
        round_box(fr, back=T.CARD, line=T.BORDER)
        head = tk.Frame(fr, bg=bg)
        head.pack(fill="x")
        var = tk.BooleanVar(value=on)
        tk.Checkbutton(head, variable=var, bg=bg, activebackground=bg, selectcolor=T.FIELD, bd=0,
                       highlightthickness=0, command=lambda: self._edit(i, on=bool(var.get()))).pack(side="left")
        lab = tk.Label(head, text=f"{i + 1}. {name}", bg=bg, fg=T.TEXT if on else T.FAINT, font=T.font(10, "bold"))
        lab.pack(side="left", padx=(2, 8))
        Tooltip(lab, tip)
        for txt, cmd, ok in (("✕", lambda: self._remove(i), True), ("↓", lambda: self._move(i, 1), i < n - 1),
                             ("↑", lambda: self._move(i, -1), i > 0)):
            b = ttk.Button(head, text=txt, width=3, style="Small.TButton", command=cmd)
            b.pack(side="right", padx=(2, 0))
            if not ok:
                b.state(["disabled"])
        detail = PL.DETAIL.get(st["key"])
        if detail:                                       # v2.68.0：原本是左邊的功能卡片 → 「↗ 詳細」打開完整的功能
            db = ttk.Button(head, text="↗ 詳細", style="Small.TButton",
                            command=lambda d=detail: self._open_detail(d))
            db.pack(side="right", padx=(2, 6))
            Tooltip(db, f"打開完整的「{detail}」：上下對照、每筆各自設定、在圖上拖曳調整")
            self.detail_buttons[st["key"]] = db
        if params:
            from .widgets import Flow                    # 參數多時自動換行（不會被切掉）
            pr = Flow(fr, bg=bg, gap=T.px(12), pady=T.px(2))
            pr.pack(fill="x", padx=(24, 0), pady=(2, 0))
            for key, label, _default, choices, ptip in params:
                cell = pr.group()
                tk.Label(cell, text=label, bg=bg, fg=T.MUTED, font=T.font(9)).pack(side="left", padx=(0, 4))
                v = tk.StringVar(value=str(st.get(key, "")))
                if choices:
                    w = ttk.Combobox(cell, textvariable=v, values=choices, state="readonly",
                                     width=max(len(c) for c in choices) + 1)
                    w.bind("<<ComboboxSelected>>", lambda e, k=key, v=v: self._edit(i, **{k: v.get()}))
                else:
                    w = ttk.Entry(cell, textvariable=v, width=10 if key == "edges" else 8)
                    for ev in ("<Return>", "<FocusOut>"):
                        w.bind(ev, lambda e, k=key, v=v: self._edit(i, **{k: v.get()}))
                w.pack(side="left")
                if ptip:
                    Tooltip(w, ptip)

    def _open_detail(self, name):
        """「↗ 詳細」：切到完整的功能（背景相減的上下對照、線性化的逐筆 edge）。"""
        from .guide import goto_feature
        return goto_feature(self.app, name)

    # ------------------------------------------------------------------ 修改
    def _pipe(self):
        return copy.deepcopy(PL.normalize(self.app._pipeline))

    def _commit(self, pipe):
        self.app.set_pipeline(pipe)

    def _set(self, **kw):
        p = self._pipe()
        p.update(kw)
        self._commit(p)

    def _edit(self, i, **kw):
        p = self._pipe()
        if 0 <= i < len(p["steps"]):
            if all(str(p["steps"][i].get(k)) == str(v) for k, v in kw.items()):
                return
            p["steps"][i].update(kw)
            self._commit(p)

    def _add(self, key):
        p = self._pipe()
        p["steps"].append(PL.new_step(key))
        p["on"] = True
        self._commit(p)

    def _preset(self, keys):
        p = self._pipe()
        p["steps"] = [PL.new_step(k) for k in keys]
        p["on"] = True
        self._commit(p)

    def _remove(self, i):
        p = self._pipe()
        if 0 <= i < len(p["steps"]):
            p["steps"].pop(i)
            self._commit(p)

    def _move(self, i, d):
        p = self._pipe()
        j = i + d
        if 0 <= i < len(p["steps"]) and 0 <= j < len(p["steps"]):
            p["steps"][i], p["steps"][j] = p["steps"][j], p["steps"][i]
            self._commit(p)

    # ------------------------------------------------------------------ 我的範本 · 匯出 / 匯入
    def _templates(self):
        t = self.app.gui_settings.get("pipe_templates")
        return t if isinstance(t, dict) else {}

    def _store_templates(self, t):
        from . import style as ST
        self.app.gui_settings["pipe_templates"] = t
        ST.save_settings(self.app.gui_settings)

    def _save_template(self):
        from tkinter import simpledialog
        p = self._pipe()
        if not p["steps"]:
            self.app.status("目前沒有步驟可以存成範本", "warn")
            return
        name = simpledialog.askstring("存成範本", "範本名稱（例如：去背景 + dV/dI）：", parent=self.win,
                                      initialvalue=PL.describe(p["steps"])[:30])
        if not name or not name.strip():
            return
        t = dict(self._templates())
        t[name.strip()] = {"steps": p["steps"], "scope": p["scope"]}
        self._store_templates(t)
        self.app.status(f"已存成範本「{name.strip()}」（▤ 範本 → ★，每個資料庫都能用）", "ok")
        self.refresh()

    def _use_template(self, name):
        t = self._templates().get(name)
        if not t:
            return
        p = self._pipe()
        p["steps"] = [dict(s) for s in t.get("steps", [])]
        p["scope"] = t.get("scope", p["scope"])
        p["on"] = True
        self._commit(p)
        self.app.status(f"已套用範本「{name}」（Ctrl+Z 可以復原）", "ok")

    def _delete_template(self, name):
        t = dict(self._templates())
        t.pop(name, None)
        self._store_templates(t)
        self.refresh()

    def _export(self):
        import json
        from tkinter import filedialog
        p = self._pipe()
        if not p["steps"]:
            self.app.status("目前沒有步驟可以匯出", "warn")
            return
        path = filedialog.asksaveasfilename(parent=self.win, title="匯出資料處理設定", defaultextension=".json",
                                            initialfile="資料處理.json", filetypes=[("JSON", "*.json")])
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"lta_pipeline": 1, "steps": p["steps"], "scope": p["scope"]}, f, ensure_ascii=False, indent=1)
            self.app.status(f"已匯出：{path}", "ok")
        except OSError as e:
            self.app.status(f"匯出失敗：{e}", "error")

    def _import(self):
        import json
        from tkinter import filedialog
        path = filedialog.askopenfilename(parent=self.win, title="匯入資料處理設定", filetypes=[("JSON", "*.json")])
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            self._apply_loaded(data, f"檔案 {path}")
        except (OSError, ValueError) as e:
            self.app.status(f"匯入失敗：{e}", "error")

    def _apply_loaded(self, data, source):
        new = PL.normalize({"steps": data.get("steps"), "scope": data.get("scope"), "on": True})
        if not new["steps"]:
            self.app.status(f"{source} 裡沒有可用的步驟", "warn")
            return
        self._commit(new)
        self.app.status(f"已套用 {source} 的資料處理：{PL.describe(new['steps'])}（Ctrl+Z 可以復原）", "ok")

    def _from_other_db(self):
        """沿用另一個資料庫的設定：讀樣品資料夾裡的 per_run_settings.json。"""
        import json
        import os
        from tkinter import filedialog
        app = self.app
        start = os.path.dirname(app.db.folder) if app.db else None
        path = filedialog.askopenfilename(parent=self.win, title="選另一個資料庫（.db）", initialdir=start,
                                          filetypes=[("QCoDeS 資料庫", "*.db")])
        if not path:
            return
        name = os.path.basename(path)
        cfg = os.path.join(os.path.dirname(path), "01 Figure", "gui", "per_run_settings.json")
        try:
            with open(cfg, encoding="utf-8") as f:
                data = (json.load(f).get(name) or {}).get("__pipeline__") or {}
        except (OSError, ValueError):
            data = {}
        if not data.get("steps"):
            app.status(f"{name} 沒有設定資料處理", "warn")
            return
        self._apply_loaded(data, name)
