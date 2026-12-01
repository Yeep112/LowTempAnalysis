"""「🧪 資料處理」視窗：可疊的處理步驟（平滑 → 背景相減 → 微分 → log …）。

每一步可以開關、↑↓ 調順序、刪除；改了馬上重畫。設定存在每個資料庫，Ctrl+Z 可以復原。"""
import copy
import tkinter as tk
from tkinter import ttk

from ..core import pipeline as PL
from . import theme as T
from .widgets import Tooltip, scroll_dialog


class PipelineDialog:
    def __init__(self, app):
        self.app = app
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
        pre["menu"] = m2
        pre.pack(side="left", padx=(6, 0))
        ttk.Button(bot, text="全部清除", style="Small.TButton",
                   command=lambda: self._set(steps=[], on=False)).pack(side="left", padx=(6, 0))
        ttk.Button(bot, text="關閉", style="Small.TButton", command=self.close).pack(side="right")
        steps = PL.active_steps(pipe)
        txt = ("目前：" + PL.describe(steps)) if steps else "目前：不處理（使用原始資料）"
        tk.Label(self.body, text=txt, bg=T.CARD, fg=acc["text"] if steps else T.FAINT, font=T.font(9, "bold"),
                 anchor="w", justify="left", wraplength=T.px(600)).pack(fill="x", pady=(4, 12), **pad)
        if n != self._n:                                 # 步驟數變了 → 視窗重新包住內容（不超過螢幕，超過就捲動）
            self._n = n
            self.sf.fit(min_w=T.px(640))

    def _row(self, parent, i, n, st, acc, master_on):
        name, params, tip = PL.STEPS[st["key"]]
        on = bool(st["on"])
        bg = acc["soft"] if on and master_on else T.SUBTLE
        fr = tk.Frame(parent, bg=bg, highlightthickness=1, highlightbackground=T.BORDER, padx=8, pady=5)
        fr.pack(fill="x", pady=2)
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
        if params:
            pr = tk.Frame(fr, bg=bg)
            pr.pack(fill="x", padx=(24, 0), pady=(2, 0))
            for key, label, _default, choices, ptip in params:
                tk.Label(pr, text=label, bg=bg, fg=T.MUTED, font=T.font(9)).pack(side="left", padx=(0, 4))
                v = tk.StringVar(value=str(st.get(key, "")))
                if choices:
                    w = ttk.Combobox(pr, textvariable=v, values=choices, state="readonly",
                                     width=max(len(c) for c in choices) + 1)
                    w.bind("<<ComboboxSelected>>", lambda e, k=key, v=v: self._edit(i, **{k: v.get()}))
                else:
                    w = ttk.Entry(pr, textvariable=v, width=8)
                    for ev in ("<Return>", "<FocusOut>"):
                        w.bind(ev, lambda e, k=key, v=v: self._edit(i, **{k: v.get()}))
                w.pack(side="left", padx=(0, 12))
                if ptip:
                    Tooltip(w, ptip)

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
