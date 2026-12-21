"""量測控制台的「1D 量測」「2D 量測」分頁（v2.89.0 1D、v2.92.0 2D＋配方＋排隊）。

- 表單在左邊（可以捲動，小視窗也放得下），即時曲線（1D）或即時色圖（2D）在右邊。
- 改了任何欄位 0.5 秒後在背景問引擎「這樣要量多久、寫到哪」（plan），不會卡畫面；有問題直接寫在下面。
- 開始量測前：大幅改變（例如閘極一次超過 5 V）要確認；真實儀器另外提醒「notebook 不要同時連儀器」。
- **配方**（v2.92.0）：常用的設定（範本、範圍、點數、讀值…，不含說明和資料夾）存成名字，下拉選一下就套用；存在量測的使用者資料夾 recipes.json。
- **排隊**（v2.92.0）：「＋ 加到排隊」一次排好幾個；「固定」填好幾個值（例如閘極 0, 5, 10）就一個值排一個。
  「▶ 開始排隊」後一個做完自動接下一個；按「停止這次」或出錯就暫停（排的東西留著）。排隊在引擎裡，1D、2D 分頁看到的是同一串。
- 表單內容記在 sweep_form.json（1D、2D、模擬、真實各記各的），下次打開還在。
"""
from __future__ import annotations

import json
import os
import threading
import time
import tkinter as tk
from tkinter import filedialog, ttk

from . import paths as P
from . import sweep as SW

FORM_FILE = "sweep_form.json"
RECIPE_FILE = "recipes.json"
AFTER = {"zero": "歸零", "start": "回起點", "stay": "留著"}
REDRAW_S = 0.3
NO_FIX = "（不設）"
RECIPE_KEYS = ("template", "start", "stop", "points", "delay", "twoway", "read", "after", "sweep", "fixed_out", "fixed_value",
               "slow", "slow_start", "slow_stop", "slow_points")


def _num(s):
    """1u、2e-6、5m、1 nA、−2 都可以（同分析頁的數字欄，lta/core/numparse.py）。"""
    from ..core import numparse as N
    v = N.parse(str(s))
    if v is None:
        raise ValueError(s)
    return float(v)


def _nums(text):
    """「0, 5, 10」→ [0, 5, 10]（固定值可以一次填好幾個 → 排隊）。空白 → []。"""
    parts = [p for p in str(text or "").replace("，", ",").replace("、", ",").split(",") if p.strip()]
    return [_num(p) for p in parts]


# ---------------------------------------------------------------- 配方（v2.92.0）
def load_recipes():
    try:
        with open(P.path(RECIPE_FILE), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_recipe(name, form, dim):
    name = str(name or "").strip()
    if not name:
        raise ValueError("配方要有名字")
    allr = load_recipes()
    allr[name] = dict({k: form[k] for k in RECIPE_KEYS if k in form}, dim=int(dim))
    with open(P.path(RECIPE_FILE), "w", encoding="utf-8") as f:
        json.dump(allr, f, ensure_ascii=False, indent=1)
    return allr[name]


def delete_recipe(name):
    allr = load_recipes()
    if allr.pop(name, None) is None:
        return False
    with open(P.path(RECIPE_FILE), "w", encoding="utf-8") as f:
        json.dump(allr, f, ensure_ascii=False, indent=1)
    return True


class SweepPanel:
    def __init__(self, master, console, dim=1):
        self.con = console
        self.dim = 2 if dim == 2 else 1
        self.T = SW.TEMPLATES2D if self.dim == 2 else SW.TEMPLATES
        self.frame = ttk.Frame(master)
        self.frame.columnconfigure(0, weight=0, minsize=320)
        self.frame.columnconfigure(1, weight=1)
        self.frame.rowconfigure(0, weight=1)
        self.outputs, self.readings = {}, {}
        self.read_vars = {}
        self._plan_job = None
        self._plan_seq = 0
        self.plan = None
        self.result = None
        self.xs, self.ss, self.ys, self.meta = [], [], {}, {}
        self._last_draw = 0.0
        self._draw_job = None
        self._queue_shown = None
        self.form = self._load_form()
        self._build()

    # ---------------- 表單 ----------------
    def _build(self):
        from ..gui.widgets import ScrollFrame
        sf = ScrollFrame(self.frame)
        sf.grid(row=0, column=0, sticky="nsew", padx=(6, 4), pady=4)
        self.scroll = sf
        f = sf.body
        f.columnconfigure(1, weight=1)
        f.columnconfigure(3, weight=1)
        row = 0

        def lab(text, r, c=0):
            ttk.Label(f, text=text).grid(row=r, column=c, sticky="w", padx=(0, 4), pady=2)

        lab("配方", row)
        rf = ttk.Frame(f)
        rf.grid(row=row, column=1, columnspan=3, sticky="ew", pady=2)
        rf.columnconfigure(0, weight=1)
        self.recipe = ttk.Combobox(rf, state="readonly")
        self.recipe.grid(row=0, column=0, sticky="ew")
        self.recipe.bind("<<ComboboxSelected>>", lambda e: self.apply_recipe(self.recipe.get()))
        ttk.Button(rf, text="存", width=4, command=self.ask_save_recipe).grid(row=0, column=1, padx=(4, 0))
        ttk.Button(rf, text="刪", width=4, command=self.remove_recipe).grid(row=0, column=2, padx=(4, 0))
        row += 1
        lab("範本", row)
        self.tpl = ttk.Combobox(f, state="readonly", values=[t["title"] for t in self.T.values()])
        self.tpl.grid(row=row, column=1, columnspan=3, sticky="ew", pady=2)
        row += 1
        self.ent = {}
        if self.dim == 2:
            lab("慢軸", row)
            self.slow = ttk.Combobox(f, state="readonly", width=8)
            self.slow.grid(row=row, column=1, sticky="ew", pady=2)
            lab("點數", row, 2)
            e = ttk.Entry(f, width=9)
            e.grid(row=row, column=3, sticky="ew", pady=2)
            self.ent["slow_points"] = e
            row += 1
            for k, t, c in (("slow_start", "慢軸起點", 0), ("slow_stop", "終點", 2)):
                lab(t, row, c)
                e = ttk.Entry(f, width=9)
                e.grid(row=row, column=c + 1, sticky="ew", pady=2)
                self.ent[k] = e
            row += 1
        else:
            self.slow = None
        lab("快軸" if self.dim == 2 else "掃描", row)
        self.swp = ttk.Combobox(f, state="readonly", width=8)
        self.swp.grid(row=row, column=1, sticky="ew", pady=2)
        lab("量完", row, 2)
        self.after = ttk.Combobox(f, state="readonly", width=6, values=list(AFTER.values()))
        self.after.grid(row=row, column=3, sticky="ew", pady=2)
        row += 1
        for (k1, t1), (k2, t2) in ((("start", "起點"), ("stop", "終點")), (("points", "點數"), ("delay", "每點等 s"))):
            for k, t, c in ((k1, t1, 0), (k2, t2, 2)):
                lab(t, row, c)
                e = ttk.Entry(f, width=9)
                e.grid(row=row, column=c + 1, sticky="ew", pady=2)
                self.ent[k] = e
            row += 1
        self.twoway = tk.BooleanVar(value=False)
        if self.dim == 1:
            ttk.Checkbutton(f, text="來回（起點 → 終點 → 起點）", variable=self.twoway,
                            command=self._changed).grid(row=row, column=0, columnspan=4, sticky="w", pady=2)
            row += 1
        lab("記錄", row)
        self.reads_box = ttk.Frame(f)
        self.reads_box.grid(row=row, column=1, columnspan=3, sticky="ew", pady=2)
        row += 1
        lab("固定", row)
        self.fix_out = ttk.Combobox(f, state="readonly", width=8)
        self.fix_out.grid(row=row, column=1, sticky="ew", pady=2)
        lab("值", row, 2)
        self.fix_val = ttk.Entry(f, width=9)
        self.fix_val.grid(row=row, column=3, sticky="ew", pady=2)
        row += 1
        ttk.Label(f, text="值可以填好幾個（0, 5, 10）：一個值排一個量測", foreground="#777777").grid(
            row=row, column=0, columnspan=4, sticky="w")
        row += 1
        lab("說明", row)
        self.ent["label"] = ttk.Entry(f)
        self.ent["label"].grid(row=row, column=1, columnspan=3, sticky="ew", pady=2)
        row += 1
        lab("樣品資料夾", row)
        self.ent["folder"] = ttk.Entry(f)
        self.ent["folder"].grid(row=row, column=1, columnspan=2, sticky="ew", pady=2)
        ttk.Button(f, text="選…", width=4, command=self.pick_folder).grid(row=row, column=3, sticky="e", pady=2)
        row += 1
        self.new_db = tk.BooleanVar(value=False)
        ttk.Checkbutton(f, text="開新的 .db（不勾：接著用資料夾裡最新的，同 notebook）", variable=self.new_db,
                        command=self._changed).grid(row=row, column=0, columnspan=4, sticky="w", pady=2)
        row += 1
        self.plan_lab = ttk.Label(f, text="", justify="left", foreground="#555555")
        self.plan_lab.grid(row=row, column=0, columnspan=4, sticky="ew", pady=(4, 2))
        row += 1
        bf = ttk.Frame(f)
        bf.grid(row=row, column=0, columnspan=4, sticky="ew", pady=2)
        self.btn_go = ttk.Button(bf, text="▶ 開始量測", command=self.start)
        self.btn_go.pack(side="left")
        self.btn_add = ttk.Button(bf, text="＋ 加到排隊", command=self.add_to_queue)
        self.btn_add.pack(side="left", padx=(6, 0))
        self.btn_halt = ttk.Button(bf, text="■ 停止這次", command=self.con.do_abort)
        self.btn_halt.pack(side="left", padx=(6, 0))
        row += 1
        self.prog = ttk.Progressbar(f, mode="determinate", maximum=100)
        self.prog.grid(row=row, column=0, columnspan=4, sticky="ew", pady=(4, 0))
        row += 1
        self.prog_lab = ttk.Label(f, text="", justify="left")
        self.prog_lab.grid(row=row, column=0, columnspan=4, sticky="ew")
        row += 1
        self.btn_open = ttk.Button(f, text=self.con.L("📈 在分析頁打開") if hasattr(self.con, "L") else "📈 在分析頁打開",
                                   command=self.open_result)
        self.btn_open.grid(row=row, column=0, columnspan=4, sticky="w", pady=(4, 2))
        self.btn_open.state(["disabled"])
        row += 1
        qf = ttk.LabelFrame(f, text="排隊（一個做完自動接下一個）", padding=4)
        qf.grid(row=row, column=0, columnspan=4, sticky="ew", pady=(6, 2))
        qf.columnconfigure(0, weight=1)
        self.qlist = tk.Listbox(qf, height=4, activestyle="none", exportselection=False)
        self.qlist.grid(row=0, column=0, columnspan=3, sticky="ew")
        self.btn_qrun = ttk.Button(qf, text="▶ 開始排隊", command=self.toggle_queue)
        self.btn_qrun.grid(row=1, column=0, sticky="w", pady=(4, 0))
        ttk.Button(qf, text="移除", command=self.remove_queued).grid(row=1, column=1, sticky="e", pady=(4, 0), padx=(4, 0))
        ttk.Button(qf, text="清空", command=lambda: self.con._call("unqueue")).grid(row=1, column=2, sticky="e",
                                                                                 pady=(4, 0), padx=(4, 0))
        self.q_lab = ttk.Label(qf, text="", foreground="#555555")
        self.q_lab.grid(row=2, column=0, columnspan=3, sticky="w")

        def rewrap(e):                                   # 寬度差不到 8 px 不重排（拖曳視窗時少很多次重排）
            w = max(e.width - 10, 150)
            if abs(w - getattr(self, "_wrap_w", 0)) >= 8:
                self._wrap_w = w
                for lab_ in (self.plan_lab, self.prog_lab):
                    lab_.configure(wraplength=w)
        f.bind("<Configure>", rewrap, add="+")

        right = ttk.Frame(self.frame)
        right.grid(row=0, column=1, sticky="nsew", padx=(4, 6), pady=4)
        right.columnconfigure(1, weight=1)
        right.rowconfigure(1, weight=1)
        ttk.Label(right, text="即時色圖" if self.dim == 2 else "即時曲線").grid(row=0, column=0, sticky="w")
        self.ysel = ttk.Combobox(right, state="readonly", width=10)
        self.ysel.grid(row=0, column=1, sticky="w", padx=(6, 0))
        self.ysel.bind("<<ComboboxSelected>>", lambda e: self.redraw(force=True))
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
        self.fig = Figure(figsize=(4, 4.4 if self.dim == 2 else 3), dpi=90, layout="constrained")
        if self.dim == 2:                    # v2.92.1：色圖下面一張「最後一條」的切線（量的時候看每條 IV 的形狀）
            gs = self.fig.add_gridspec(2, 1, height_ratios=[3, 1.6])
            self.ax = self.fig.add_subplot(gs[0])
            self.ax_cut = self.fig.add_subplot(gs[1])
            self.cut_prev, = self.ax_cut.plot([], [], "-", lw=1, color="#9e9e9e", label="上一條")
            self.cut_line, = self.ax_cut.plot([], [], ".-", ms=3, lw=1, color="#1565c0", label="現在這條")
        else:
            self.ax = self.fig.add_subplot(111)
            self.ax_cut = None
        self.line, = self.ax.plot([], [], ".-", ms=3, lw=1)
        self.img = None
        self.cbar = None
        self.ax.set_xlabel("（還沒有資料）")
        self.canvas = FigureCanvasTkAgg(self.fig, master=right)
        cw = self.canvas.get_tk_widget()
        cw.grid(row=1, column=0, columnspan=2, sticky="nsew")
        # 拖曳視窗時圖不要每一次都重畫（一次要幾十 ms）：停下來 0.15 秒後才照新的大小畫一次
        self._resize_job = None
        self._resize_ev = None

        def later(ev):
            self._resize_ev = ev
            if self._resize_job is None:
                self._resize_job = cw.after(150, self._resize_now)
        cw.bind("<Configure>", later)

        self.tpl.bind("<<ComboboxSelected>>", lambda e: self._template_changed())
        for w in (self.swp, self.after, self.fix_out) + ((self.slow,) if self.slow else ()):
            w.bind("<<ComboboxSelected>>", lambda e: (self._sync_choices(), self._changed()))
        for e in list(self.ent.values()) + [self.fix_val]:
            e.bind("<KeyRelease>", lambda ev: self._changed(), add="+")
            e.bind("<FocusOut>", lambda ev: self._changed(), add="+")
        self._fill_form(self.form)
        self._refresh_recipes()

    def _template_key(self):
        t = self.tpl.get()
        for k, d in self.T.items():
            if d["title"] == t:
                return k
        return next(iter(self.T))

    def _fill_form(self, fm):
        self.tpl.set(self.T.get(fm.get("template"), next(iter(self.T.values())))["title"])
        for k, e in self.ent.items():
            if k in fm:
                e.delete(0, "end")
                e.insert(0, str(fm.get(k, "")))
        self.twoway.set(bool(fm.get("twoway")))
        self.after.set(AFTER.get(fm.get("after") or self._default_after(), "歸零"))
        self.fix_val.delete(0, "end")
        self.fix_val.insert(0, str(fm.get("fixed_value", "")))

    def _default_after(self):
        tpl = self._template_key()
        if self.dim == 1:
            return SW.TEMPLATES[tpl]["after"]
        return "zero" if "current" in SW.TEMPLATES2D[tpl]["fast"] else "stay"

    def _load_form(self):
        if self.dim == 2:
            d = {"template": "IV_B", "slow_start": "-5m", "slow_stop": "5m", "slow_points": 21, "start": "-1u", "stop": "1u",
                 "points": 101, "delay": 0.02, "label": "", "folder": ""}
        else:
            d = {"template": "IV", "start": "-1u", "stop": "1u", "points": 101, "delay": 0.05, "twoway": False, "label": "",
                 "folder": ""}
        try:
            with open(P.path(FORM_FILE), encoding="utf-8") as f:
                got = json.load(f)
            if isinstance(got, dict):
                d.update(got.get(self._form_key()) or {})
        except (OSError, ValueError):
            pass
        if not d.get("folder") and self.con.mode == "sim":
            d["folder"] = os.path.join(P.user_dir(), "模擬資料", "模擬樣品")
        return d

    def _form_key(self):
        return self.con.mode + ("_2d" if self.dim == 2 else "")

    def form_dict(self):
        fm = {k: e.get().strip() for k, e in self.ent.items()}
        fm.update(template=self._template_key(), twoway=self.twoway.get(), sweep=self.swp.get(),
                  after={v: k for k, v in AFTER.items()}.get(self.after.get(), ""), fixed_out=self.fix_out.get(),
                  fixed_value=self.fix_val.get().strip(), read=[k for k, v in self.read_vars.items() if v.get()])
        if self.slow is not None:
            fm["slow"] = self.slow.get()
        return fm

    def save_form(self):
        try:
            with open(P.path(FORM_FILE), encoding="utf-8") as f:
                allf = json.load(f)
            if not isinstance(allf, dict):
                allf = {}
        except (OSError, ValueError):
            allf = {}
        allf[self._form_key()] = self.form_dict()
        try:
            with open(P.path(FORM_FILE), "w", encoding="utf-8") as f:
                json.dump(allf, f, ensure_ascii=False, indent=1)
        except OSError:
            pass

    # ---------------- 配方 ----------------
    def _refresh_recipes(self):
        names = [n for n, r in sorted(load_recipes().items()) if int(r.get("dim", 1)) == self.dim]
        self.recipe["values"] = names
        if self.recipe.get() not in names:
            self.recipe.set("")
        return names

    def apply_recipe(self, name):
        r = load_recipes().get(name)
        if not r:
            return False
        fm = dict(self.form_dict(), **{k: v for k, v in r.items() if k in RECIPE_KEYS})
        self.form = fm
        self._fill_form(fm)
        self._sync_choices(force=True)
        for k, v in self.read_vars.items():
            v.set(k in (r.get("read") or []))
        if r.get("slow") and self.slow is not None and r["slow"] in self.slow["values"]:
            self.slow.set(r["slow"])
            self._sync_choices()
        if r.get("sweep") in self.swp["values"]:
            self.swp.set(r["sweep"])
        if r.get("fixed_out") in self.fix_out["values"]:
            self.fix_out.set(r["fixed_out"])
        self.recipe.set(name)
        self.con.say(f"套用配方「{name}」")
        self._changed()
        return True

    def ask_save_recipe(self, name=None):
        if name is None:
            from tkinter import simpledialog
            name = simpledialog.askstring("存成配方", "配方的名字（例如「IV ±1 μA 201 點」）：", parent=self.frame,
                                          initialvalue=self.recipe.get() or "")
        if not name:
            return None
        try:
            got = save_recipe(name, self.form_dict(), self.dim)
        except (ValueError, OSError) as e:
            self.con.say(f"✗ 存不了配方：{e}")
            return None
        self._refresh_recipes()
        self.recipe.set(name.strip())
        self.con.say(f"✓ 存成配方「{name.strip()}」（不含說明和資料夾）")
        return got

    def remove_recipe(self):
        name = self.recipe.get()
        if name and delete_recipe(name):
            self._refresh_recipes()
            self.con.say(f"已刪掉配方「{name}」")
            return True
        return False

    # ---------------- 選項 ----------------
    def _template_changed(self):
        self.after.set(AFTER[self._default_after()])
        self._sync_choices(force=True)
        self._changed()

    def _sync_choices(self, force=False):
        """引擎的輸出、讀值（從狀態來）→ 掃描（快軸）、慢軸、固定、記錄的選項。"""
        tpl = self._template_key()
        fake = {"outputs": self.outputs, "readings": self.readings}
        if self.dim == 2:
            slows = SW.axis_choices(fake, tpl, "slow")
            fasts = SW.axis_choices(fake, tpl, "fast")
            if list(self.slow["values"]) != slows or force:
                self.slow["values"] = slows
                if self.slow.get() not in slows:
                    want = self.form.get("slow")
                    self.slow.set(want if want in slows else (slows[0] if slows else ""))
            fasts = [n for n in fasts if n != self.slow.get()] or fasts
        else:
            fasts = SW.sweepable(fake, tpl)
        if list(self.swp["values"]) != fasts or force:
            self.swp["values"] = fasts
            if self.swp.get() not in fasts:
                want = self.form.get("sweep") if self.form.get("template") == tpl else None
                self.swp.set(want if want in fasts else (fasts[0] if fasts else ""))
        busy = {self.swp.get()} | ({self.slow.get()} if self.slow is not None else set())
        fix = [NO_FIX] + [n for n in self.outputs if n not in busy]
        if list(self.fix_out["values"]) != fix or force:
            self.fix_out["values"] = fix
            if self.fix_out.get() not in fix:
                want = self.form.get("fixed_out")
                self.fix_out.set(want if want in fix else NO_FIX)
        if set(self.read_vars) != set(self.readings) or force:
            for w in self.reads_box.winfo_children():
                w.destroy()
            keep = {k: v.get() for k, v in self.read_vars.items()}
            fresh = force or not keep
            if self.dim == 1:
                default = set(SW.default_reads(fake, tpl))
            else:
                want = SW.TEMPLATES2D[tpl]["read_unit"]
                default = {n for n, r in self.readings.items() if r.get("unit") == want or (want is None and r.get("unit") in ("V", "A"))}
            if not self.read_vars and self.form.get("read") and self.form.get("template") == tpl:
                default = set(self.form["read"])                    # 第一次：上次記住的
            self.read_vars = {}
            for k in self.readings:
                v = tk.BooleanVar(value=(k in default) if fresh else keep.get(k, False))
                self.read_vars[k] = v
                ttk.Checkbutton(self.reads_box, text=f"{k}（{self.readings[k].get('unit', '')}）", variable=v,
                                command=self._changed).pack(side="left", padx=(0, 6))

    def fixed_values(self):
        fo = self.fix_out.get()
        if not fo or fo == NO_FIX:
            return None, []
        try:
            vals = _nums(self.fix_val.get())
        except ValueError:
            raise ValueError(f"固定的 {fo} 值不是數字：{self.fix_val.get()}")
        if not vals:
            raise ValueError(f"固定的 {fo} 要填值（或選「{NO_FIX}」）")
        return fo, vals

    def spec(self):
        """表單 → spec（數字可以寫 1u、2e-6、5m）。固定值有好幾個時用第一個（排隊用 specs()）。格式錯誤丟 ValueError。"""
        out = {"template": self._template_key(), "sweep": self.swp.get(),
               "twoway": self.twoway.get() if self.dim == 1 else False,
               "after": {v: k for k, v in AFTER.items()}.get(self.after.get(), ""),
               "read": [k for k, v in self.read_vars.items() if v.get()],
               "label": self.ent["label"].get().strip(), "folder": self.ent["folder"].get().strip(),
               "new_db": self.new_db.get()}
        nums = [("start", "起點"), ("stop", "終點"), ("delay", "每點等")]
        ints = [("points", "點數")]
        if self.dim == 2:
            out["slow"] = self.slow.get()
            nums += [("slow_start", "慢軸起點"), ("slow_stop", "慢軸終點")]
            ints += [("slow_points", "慢軸點數")]
        for k, t in nums:
            try:
                out[k] = _num(self.ent[k].get())
            except ValueError:
                raise ValueError(f"「{t}」不是數字：{self.ent[k].get()}")
        for k, t in ints:
            try:
                out[k] = int(float(self.ent[k].get()))
            except ValueError:
                raise ValueError(f"「{t}」要是整數：{self.ent[k].get()}")
        fo, vals = self.fixed_values()
        if fo:
            out["fixed"] = {fo: vals[0]}
        return out

    def specs(self):
        """排隊用：固定值有幾個就幾個 spec。"""
        sp = self.spec()
        _fo, vals = self.fixed_values()
        return SW.expand_fixed(sp, vals)

    def pick_folder(self):
        d = filedialog.askdirectory(parent=self.frame, title="選樣品資料夾（.db 放這裡，同 notebook 的資料夾）",
                                    initialdir=self.ent["folder"].get() or None)
        if d:
            self.ent["folder"].delete(0, "end")
            self.ent["folder"].insert(0, os.path.normpath(d))
            self._changed()

    # ---------------- 預估（背景問引擎）----------------
    def _changed(self):
        if self._plan_job is not None:
            try:
                self.frame.after_cancel(self._plan_job)
            except tk.TclError:
                pass
        self._plan_job = self.frame.after(500, self.request_plan)

    def request_plan(self):
        self._plan_job = None
        try:
            spec = self.spec()
            n_more = max(len(self.fixed_values()[1]) - 1, 0)
        except ValueError as e:
            self.show_plan(self._plan_seq, False, str(e))
            return
        cl = self.con.client
        if not cl:
            return
        self._plan_seq += 1
        seq = self._plan_seq
        dim = self.dim

        def work():
            try:
                r = cl.call("plan", spec=spec, confirm=True)
                pl = dict(r.get("plan"), more=n_more) if r.get("ok") else r.get("error")
                self.con.q.put(("plan", (seq, bool(r.get("ok")), pl, dim)))
            except Exception as e:                        # 連不到引擎：寫出來就好
                self.con.q.put(("plan", (seq, False, f"連不到量測引擎：{e}", dim)))
        threading.Thread(target=work, daemon=True).start()

    def show_plan(self, seq, ok, payload):
        if seq != self._plan_seq:                      # 舊的回答（後來又改了）不顯示
            return
        if ok:
            self.plan = payload
            more = payload.get("more") or 0
            shape = payload.get("shape")
            pts = f"{shape[0]} × {shape[1]} = {payload['points']}" if shape else str(payload["points"])
            self.plan_lab.configure(foreground="#2e7d32", text=(
                f"共 {pts} 點，大約 {SW.fmt_seconds(payload['seconds'])}"
                + (f"（固定值還有 {more} 個：按「開始量測」會全部排隊依序量）" if more else "") + "；\n"
                f"寫進 {os.path.basename(payload['db']) or '（還沒選資料夾）'}，run 名稱「{payload['name']}…」"))
        else:
            self.plan = None
            self.plan_lab.configure(foreground="#c62828", text="✗ " + str(payload))

    # ---------------- 開始、排隊 ----------------
    def _send(self, cmd, spec, what):
        """送一個量測給引擎（大幅改變先問）。回傳引擎的回答或 None。"""
        r = self.con._call(cmd, spec=spec)
        if r and not r.get("ok") and r.get("need_confirm"):
            if self.con.ask("確認大幅改變", r["error"] + f"\n\n確定要{what}嗎？（一樣會走斜坡）"):
                r = self.con._call(cmd, spec=spec, confirm=True)
            else:
                self.con.say("已取消")
                return None
        if r and not r.get("ok"):
            self.con.say("✗ " + r.get("error", "不能開始"))
            self.show_plan(self._plan_seq, False, r.get("error", "不能開始"))
            return None
        return r

    def start(self):
        try:
            specs = self.specs()
        except ValueError as e:
            self.con.say(f"✗ {e}")
            self.show_plan(self._plan_seq, False, str(e))
            return None
        if not self.con.before_real_action("開始量測"):
            return None
        if len(specs) > 1:                              # 固定值好幾個：全部排隊、馬上開始
            if not self.add_to_queue(specs=specs):
                return None
            r = self.con._call("queue_start")
            if r and not r.get("ok"):
                self.con.say("✗ " + r.get("error", "排隊開始不了"))
                return None
            self.save_form()
            return r
        r = self._send("sweep", specs[0], "開始")
        if r is None:
            return None
        self.save_form()
        self.result = None
        self.btn_open.state(["disabled"])
        return r

    def add_to_queue(self, specs=None):
        try:
            specs = specs or self.specs()
        except ValueError as e:
            self.con.say(f"✗ {e}")
            self.show_plan(self._plan_seq, False, str(e))
            return 0
        n = 0
        for sp in specs:
            if self._send("enqueue", sp, "排進去") is None:
                break
            n += 1
        if n:
            self.save_form()
            self.con.say(f"＋ 排了 {n} 個量測")
        return n

    def toggle_queue(self):
        st = self.con.status or {}
        if st.get("queue_on"):
            return self.con._call("queue_pause")
        if not self.con.before_real_action("開始排隊"):
            return None
        r = self.con._call("queue_start")
        if r and not r.get("ok"):
            self.con.say("✗ " + r.get("error", "排隊開始不了"))
        return r

    def remove_queued(self):
        sel = self.qlist.curselection()
        q = (self.con.status or {}).get("queue") or []
        if not sel or sel[0] >= len(q):
            return None
        return self.con._call("unqueue", id=q[sel[0]]["id"])

    # ---------------- 狀態、資料 ----------------
    def apply_status(self, st):
        outs, rds = st.get("outputs") or {}, st.get("readings") or {}
        new_o = {n: {"kind": d.get("kind"), "unit": d.get("unit", "")} for n, d in outs.items()}
        new_r = {n: {"unit": d.get("unit", "")} for n, d in rds.items()}
        if new_o != self.outputs or new_r != self.readings:
            first = not self.outputs
            self.outputs, self.readings = new_o, new_r
            self._sync_choices(force=first)
            if first:
                self._changed()
        measuring = st.get("state") == "measuring"
        busy = st.get("state") in ("ramping", "measuring", "stopping")
        self.btn_go.state(["disabled"] if busy else ["!disabled"])
        self.btn_halt.state(["!disabled"] if measuring else ["disabled"])
        job = st.get("job") or {}
        mine = int(self.meta.get("dim") or 1) == self.dim
        res = st.get("result")
        if measuring and job.get("steps") and mine:
            done, n = job.get("done", 0), max(job["steps"], 1)
            self.prog["value"] = 100.0 * done / n
            left = max(0.0, job.get("seconds", 0) - (time.time() - job.get("t0", time.time())))
            txt = f"量測中：第 {done} / {n} 點，還要約 {SW.fmt_seconds(left)}"
        else:
            self.prog["value"] = 100 if res and not res.get("aborted") and int(res.get("dim", 1)) == self.dim else 0
            txt = ""
        if res and not measuring and int(res.get("dim", 1)) == self.dim:
            self.result = res
            ok = res.get("run_id") is not None
            txt = (("⚠ 停在第 %d 點" % res.get("points", 0)) if res.get("aborted") else f"✓ 量完 {res.get('points', 0)} 點") \
                + (f"：run {res['run_id']}（{os.path.basename(res.get('db') or '')}）" if ok else "") \
                + (f"\n{res['error']}" if res.get("error") else "")
            self.btn_open.state(["!disabled"] if ok else ["disabled"])
        if self.prog_lab.cget("text") != txt:
            self.prog_lab.configure(text=txt)
        q = st.get("queue") or []
        shown = (tuple((x["id"], x["name"]) for x in q), bool(st.get("queue_on")))
        if shown != self._queue_shown:
            self._queue_shown = shown
            keep = self.qlist.curselection()
            self.qlist.delete(0, "end")
            for k, x in enumerate(q, start=1):
                self.qlist.insert("end", f"{k}. {'2D ' if x.get('dim') == 2 else ''}{x['name']}"
                                         f"（{x['points']} 點，約 {SW.fmt_seconds(x['seconds'])}）")
            if keep and keep[0] < len(q):
                self.qlist.selection_set(keep[0])
            total = sum(x["seconds"] for x in q)
            self.q_lab.configure(text=(f"{len(q)} 個，全部大約 {SW.fmt_seconds(total)}" if q else "排隊是空的")
                                 + ("　· 排隊進行中" if st.get("queue_on") else ""))
            self.btn_qrun.configure(text="⏸ 暫停排隊" if st.get("queue_on") else "▶ 開始排隊")

    def add_data(self, d):
        if not d or int(d.get("dim", 1)) != self.dim:
            return
        key = (d.get("db"), d.get("name"), d.get("run_id"), d.get("template"))
        if d.get("since", 0) == 0 or key != self.meta.get("key"):
            self.xs, self.ss, self.ys = [], [], {k: [] for k in d.get("ys") or {}}
            self.meta = {"key": key, "run_id": d.get("run_id"), "xname": d.get("xname"), "xunit": d.get("xunit"),
                         "yunits": d.get("yunits") or {},
                         "name": d.get("name"), "dim": d.get("dim", 1), "shape": d.get("shape"),
                         "slow_values": d.get("slow_values"), "sname": d.get("sname"), "sunit": d.get("sunit")}
            self._cut_leg = False
            names = list(d.get("ys") or {})
            self.ysel["values"] = names
            if self.ysel.get() not in names:
                self.ysel.set(names[0] if names else "")
        self.xs += d.get("x") or []
        self.ss += d.get("s") or []
        for k, v in (d.get("ys") or {}).items():
            self.ys.setdefault(k, []).extend(v)
        self.redraw()

    def grid(self, yk=None):
        """2D：目前收到的點排成 (慢軸點數, 快軸點數)，還沒量到的是 NaN。"""
        import numpy as np
        shape = self.meta.get("shape") or [1, max(len(self.xs), 1)]
        ns, nf = int(shape[0]), int(shape[1])
        z = np.full(ns * nf, np.nan)
        ys = self.ys.get(yk or self.ysel.get()) or []
        n = min(len(ys), ns * nf)
        z[:n] = ys[:n]
        return z.reshape(ns, nf)

    def redraw(self, force=False):
        now = time.time()
        if not force and now - self._last_draw < REDRAW_S:            # 太常重畫會卡：最多每 0.3 秒一次
            if self._draw_job is None:
                self._draw_job = self.frame.after(int(REDRAW_S * 1000), self._late_draw)
            return
        self._last_draw = now
        yk = self.ysel.get()
        m = self.meta
        yu = (m.get("yunits") or {}).get(yk, "")
        if self.dim == 2:
            self._draw_map(yk, yu)
        else:
            ys = self.ys.get(yk) or []
            n = min(len(self.xs), len(ys))
            self.line.set_data(self.xs[:n], ys[:n])
            self.ax.set_ylabel(f"{yk} ({yu})" if yk else "")
            self.ax.relim()
            self.ax.autoscale_view()
        self.ax.set_xlabel(f"{m.get('xname', '')} ({m.get('xunit', '')})")
        self.ax.set_title(self.title(), fontsize=9)
        self.canvas.draw_idle()

    def title(self):
        """「run 12 · 名稱」（v2.92.1，使用者：每一筆量測的數據標題都要標第幾個 run）。"""
        m = self.meta
        name = m.get("name") or ""
        rid = m.get("run_id")
        return (f"run {rid} · {name}" if name else f"run {rid}") if rid is not None else name

    def last_line(self, yk=None):
        """2D：正在量的那一條（和上一條）：(慢軸的值, 第幾條, xs, ys, 上一條 xs, 上一條 ys)；還沒有點 → None。"""
        shape = self.meta.get("shape")
        ys = self.ys.get(yk or self.ysel.get()) or []
        if not shape or not ys:
            return None
        nf = int(shape[1])
        n = min(len(ys), len(self.xs))
        j = (n - 1) // nf
        a = j * nf
        sv = (self.meta.get("slow_values") or [None] * int(shape[0]))[j] if j < int(shape[0]) else None
        prev = (self.xs[a - nf:a], ys[a - nf:a]) if j else ([], [])
        return sv, j, self.xs[a:n], ys[a:n], prev[0], prev[1]

    def _draw_map(self, yk, yu):
        import numpy as np
        m = self.meta
        z = self.grid(yk)
        sv = m.get("slow_values") or [0, 1]
        xs = list(self.xs[: z.shape[1]]) or [0, 1]
        x0, x1 = (xs[0], xs[-1]) if len(xs) > 1 else (xs[0] - 0.5, xs[0] + 0.5)
        s0, s1 = (sv[0], sv[-1]) if len(sv) > 1 else (sv[0] - 0.5, sv[0] + 0.5)
        fin = z[np.isfinite(z)]
        vmin, vmax = (float(fin.min()), float(fin.max())) if fin.size else (0.0, 1.0)
        if vmin == vmax:
            vmin, vmax = vmin - 1e-12, vmax + 1e-12
        if self.img is None or self.img.get_array().shape != z.shape:
            self.ax.clear()
            self.img = self.ax.imshow(z, origin="lower", aspect="auto", extent=(x0, x1, s0, s1), interpolation="nearest",
                                      cmap="viridis", vmin=vmin, vmax=vmax)
            if self.cbar is None:
                self.cbar = self.fig.colorbar(self.img, ax=self.ax)
            else:
                self.cbar.update_normal(self.img)
        else:
            self.img.set_data(z)
            self.img.set_extent((x0, x1, s0, s1))
            self.img.set_clim(vmin, vmax)
        if self.cbar is not None:
            self.cbar.set_label(f"{yk} ({yu})" if yk else "")
        self.ax.set_ylabel(f"{m.get('sname') or ''} ({m.get('sunit') or ''})")
        last = self.last_line(yk)
        ac = self.ax_cut
        if ac is not None:
            if last is None:
                self.cut_line.set_data([], [])
                self.cut_prev.set_data([], [])
                ac.set_title("最後一條（還沒有資料）", fontsize=8)
            else:
                sv_, j, cx, cy, px, py = last
                self.cut_line.set_data(cx, cy)
                self.cut_prev.set_data(px, py)
                ns = int((m.get("shape") or [0])[0])
                svt = f"{m.get('sname') or ''} = {sv_:.4g} {m.get('sunit') or ''}" if sv_ is not None else ""
                ac.set_title(f"最後一條：{svt}（第 {j + 1} / {ns} 條，{len(cx)} 點）", fontsize=8)
                if px and not getattr(self, "_cut_leg", False):
                    ac.legend(fontsize=7, loc="best")
                    self._cut_leg = True
            ac.set_xlabel(f"{m.get('xname', '')} ({m.get('xunit', '')})", fontsize=8)
            ac.set_ylabel(f"{yk} ({yu})" if yk else "", fontsize=8)
            ac.tick_params(labelsize=7)
            ac.relim()
            ac.autoscale_view()

    def _resize_now(self):
        self._resize_job = None
        ev = self._resize_ev
        if ev is not None:
            try:
                self.canvas.resize(ev)
            except tk.TclError:
                pass

    def _late_draw(self):
        self._draw_job = None
        self.redraw(force=True)

    def open_result(self):
        res = self.result or {}
        if not res.get("db") or res.get("run_id") is None:
            self.con.say("還沒有量完的 run")
            return False
        return self.con.open_in_analysis(res["db"], res["run_id"])
