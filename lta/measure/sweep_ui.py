"""量測控制台的「1D 量測」分頁（v2.89.0，第 2 階段）：範本（IV、VI、閘極掃描）、即時曲線、量完在分析頁打開。

- 表單在左邊（可以捲動，小視窗也放得下），即時曲線在右邊。
- 改了任何欄位 0.5 秒後在背景問引擎「這樣要量多久、寫到哪」（plan），不會卡畫面；有問題直接寫在下面。
- 開始量測前：大幅改變（例如閘極一次超過 5 V）要確認；真實儀器另外提醒「notebook 不要同時連儀器」。
- 表單內容記在量測的使用者資料夾（sweep_form.json），下次打開還在。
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
AFTER = {"zero": "歸零", "start": "回起點", "stay": "留著"}
REDRAW_S = 0.3


def _num(s):
    """1u、2e-6、5m、1 nA、−2 都可以（同分析頁的數字欄，lta/core/numparse.py）。"""
    from ..core import numparse as N
    v = N.parse(str(s))
    if v is None:
        raise ValueError(s)
    return float(v)


class SweepPanel:
    def __init__(self, master, console):
        self.con = console
        self.frame = ttk.Frame(master)
        self.frame.columnconfigure(0, weight=0, minsize=300)
        self.frame.columnconfigure(1, weight=1)
        self.frame.rowconfigure(0, weight=1)
        self.outputs, self.readings = {}, {}
        self.read_vars = {}
        self._plan_job = None
        self._plan_seq = 0
        self.plan = None
        self.result = None
        self.xs, self.ys, self.meta = [], {}, {}
        self._last_draw = 0.0
        self._draw_job = None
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

        lab("範本", row)
        self.tpl = ttk.Combobox(f, state="readonly", values=[t["title"] for t in SW.TEMPLATES.values()])
        self.tpl.grid(row=row, column=1, columnspan=3, sticky="ew", pady=2)
        row += 1
        lab("掃描", row)
        self.swp = ttk.Combobox(f, state="readonly", width=8)
        self.swp.grid(row=row, column=1, sticky="ew", pady=2)
        lab("量完", row, 2)
        self.after = ttk.Combobox(f, state="readonly", width=6, values=list(AFTER.values()))
        self.after.grid(row=row, column=3, sticky="ew", pady=2)
        row += 1
        self.ent = {}
        for (k1, t1), (k2, t2) in ((("start", "起點"), ("stop", "終點")), (("points", "點數"), ("delay", "每點等 s"))):
            for k, t, c in ((k1, t1, 0), (k2, t2, 2)):
                lab(t, row, c)
                e = ttk.Entry(f, width=9)
                e.grid(row=row, column=c + 1, sticky="ew", pady=2)
                self.ent[k] = e
            row += 1
        self.twoway = tk.BooleanVar(value=False)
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
        self.btn_halt = ttk.Button(bf, text="■ 停止這次", command=self.con.do_abort)
        self.btn_halt.pack(side="left", padx=(6, 0))
        row += 1
        self.prog = ttk.Progressbar(f, mode="determinate", maximum=100)
        self.prog.grid(row=row, column=0, columnspan=4, sticky="ew", pady=(4, 0))
        row += 1
        self.prog_lab = ttk.Label(f, text="", justify="left")
        self.prog_lab.grid(row=row, column=0, columnspan=4, sticky="ew")
        row += 1
        self.btn_open = ttk.Button(f, text="📈 在分析頁打開", command=self.open_result)
        self.btn_open.grid(row=row, column=0, columnspan=4, sticky="w", pady=(4, 2))
        self.btn_open.state(["disabled"])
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
        ttk.Label(right, text="即時曲線").grid(row=0, column=0, sticky="w")
        self.ysel = ttk.Combobox(right, state="readonly", width=10)
        self.ysel.grid(row=0, column=1, sticky="w", padx=(6, 0))
        self.ysel.bind("<<ComboboxSelected>>", lambda e: self.redraw(force=True))
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
        self.fig = Figure(figsize=(4, 3), dpi=90, layout="constrained")
        self.ax = self.fig.add_subplot(111)
        self.line, = self.ax.plot([], [], ".-", ms=3, lw=1)
        self.ax.set_xlabel("（還沒有資料）")
        self.canvas = FigureCanvasTkAgg(self.fig, master=right)
        cw = self.canvas.get_tk_widget()
        cw.grid(row=1, column=0, columnspan=2, sticky="nsew")
        # v2.91.0：拖曳視窗時圖不要每一次都重畫（一次要幾十 ms）：停下來 0.15 秒後才照新的大小畫一次
        self._resize_job = None
        self._resize_ev = None

        def later(ev):
            self._resize_ev = ev
            if self._resize_job is None:
                self._resize_job = cw.after(150, self._resize_now)
        cw.bind("<Configure>", later)

        self.tpl.bind("<<ComboboxSelected>>", lambda e: self._template_changed())
        for w in (self.swp, self.after, self.fix_out):
            w.bind("<<ComboboxSelected>>", lambda e: self._changed())
        for e in list(self.ent.values()) + [self.fix_val]:
            e.bind("<KeyRelease>", lambda ev: self._changed(), add="+")
            e.bind("<FocusOut>", lambda ev: self._changed(), add="+")
        self._fill_form()

    def _template_key(self):
        t = self.tpl.get()
        for k, d in SW.TEMPLATES.items():
            if d["title"] == t:
                return k
        return "IV"

    def _fill_form(self):
        fm = self.form
        self.tpl.set(SW.TEMPLATES.get(fm.get("template"), SW.TEMPLATES["IV"])["title"])
        for k in ("start", "stop", "points", "delay", "label", "folder"):
            self.ent[k].delete(0, "end")
            self.ent[k].insert(0, str(fm.get(k, "")))
        self.twoway.set(bool(fm.get("twoway")))
        self.after.set(AFTER.get(fm.get("after") or SW.TEMPLATES[self._template_key()]["after"], "歸零"))
        self.fix_val.delete(0, "end")
        self.fix_val.insert(0, str(fm.get("fixed_value", "")))

    def _load_form(self):
        d = {"template": "IV", "start": "-1u", "stop": "1u", "points": 101, "delay": 0.05, "twoway": False, "label": "",
             "folder": ""}
        try:
            with open(P.path(FORM_FILE), encoding="utf-8") as f:
                got = json.load(f)
            if isinstance(got, dict):
                d.update(got.get(self.con.mode) or {})
        except (OSError, ValueError):
            pass
        if not d.get("folder") and self.con.mode == "sim":
            d["folder"] = os.path.join(P.user_dir(), "模擬資料", "模擬樣品")
        return d

    def save_form(self):
        try:
            with open(P.path(FORM_FILE), encoding="utf-8") as f:
                allf = json.load(f)
            if not isinstance(allf, dict):
                allf = {}
        except (OSError, ValueError):
            allf = {}
        fm = {k: self.ent[k].get().strip() for k in ("start", "stop", "points", "delay", "label", "folder")}
        fm.update(template=self._template_key(), twoway=self.twoway.get(), sweep=self.swp.get(),
                  after={v: k for k, v in AFTER.items()}.get(self.after.get(), ""), fixed_out=self.fix_out.get(),
                  fixed_value=self.fix_val.get().strip(), read=[k for k, v in self.read_vars.items() if v.get()])
        allf[self.con.mode] = fm
        try:
            with open(P.path(FORM_FILE), "w", encoding="utf-8") as f:
                json.dump(allf, f, ensure_ascii=False, indent=1)
        except OSError:
            pass

    def _template_changed(self):
        tpl = self._template_key()
        self.after.set(AFTER[SW.TEMPLATES[tpl]["after"]])
        self._sync_choices(force=True)
        self._changed()

    def _sync_choices(self, force=False):
        """引擎的輸出、讀值（從狀態來）→ 掃描、固定、記錄的選項。"""
        tpl = self._template_key()
        fake = {"outputs": self.outputs, "readings": self.readings}
        names = SW.sweepable(fake, tpl)
        if list(self.swp["values"]) != names or force:
            self.swp["values"] = names
            want = self.form.get("sweep") if self.form.get("template") == tpl else None
            if self.swp.get() not in names:
                self.swp.set(want if want in names else (names[0] if names else ""))
        fix = ["（不設）"] + [n for n in self.outputs if n != self.swp.get()]
        if list(self.fix_out["values"]) != fix or force:
            self.fix_out["values"] = fix
            if self.fix_out.get() not in fix:
                want = self.form.get("fixed_out")
                self.fix_out.set(want if want in fix else "（不設）")
        if set(self.read_vars) != set(self.readings) or force:
            for w in self.reads_box.winfo_children():
                w.destroy()
            keep = {k: v.get() for k, v in self.read_vars.items()}
            fresh = force or not keep
            default = set(SW.default_reads(fake, tpl))
            if not self.read_vars and self.form.get("read") and self.form.get("template") == tpl:
                default = set(self.form["read"])                    # 第一次：上次記住的
            self.read_vars = {}
            for k in self.readings:
                v = tk.BooleanVar(value=(k in default) if fresh else keep.get(k, False))
                self.read_vars[k] = v
                ttk.Checkbutton(self.reads_box, text=f"{k}（{self.readings[k].get('unit', '')}）", variable=v,
                                command=self._changed).pack(side="left", padx=(0, 6))

    def spec(self):
        """表單 → spec（數字可以寫 1u、2e-6、5m）。格式錯誤丟 ValueError（說明哪一格）。"""
        out = {"template": self._template_key(), "sweep": self.swp.get(), "twoway": self.twoway.get(),
               "after": {v: k for k, v in AFTER.items()}.get(self.after.get(), ""),
               "read": [k for k, v in self.read_vars.items() if v.get()],
               "label": self.ent["label"].get().strip(), "folder": self.ent["folder"].get().strip(),
               "new_db": self.new_db.get()}
        for k, t in (("start", "起點"), ("stop", "終點"), ("delay", "每點等")):
            try:
                out[k] = _num(self.ent[k].get())
            except ValueError:
                raise ValueError(f"「{t}」不是數字：{self.ent[k].get()}")
        try:
            out["points"] = int(float(self.ent["points"].get()))
        except ValueError:
            raise ValueError(f"「點數」要是整數：{self.ent['points'].get()}")
        fo = self.fix_out.get()
        if fo and fo != "（不設）":
            try:
                out["fixed"] = {fo: _num(self.fix_val.get())}
            except ValueError:
                raise ValueError(f"固定的 {fo} 值不是數字：{self.fix_val.get()}")
        return out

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
        except ValueError as e:
            self.show_plan(self._plan_seq, False, str(e))
            return
        cl = self.con.client
        if not cl:
            return
        self._plan_seq += 1
        seq = self._plan_seq

        def work():
            try:
                r = cl.call("plan", spec=spec, confirm=True)
                self.con.q.put(("plan", (seq, bool(r.get("ok")), r.get("plan") if r.get("ok") else r.get("error"))))
            except Exception as e:                        # 連不到引擎：寫出來就好
                self.con.q.put(("plan", (seq, False, f"連不到量測引擎：{e}")))
        threading.Thread(target=work, daemon=True).start()

    def show_plan(self, seq, ok, payload):
        if seq != self._plan_seq:                      # 舊的回答（後來又改了）不顯示
            return
        if ok:
            self.plan = payload
            self.plan_lab.configure(foreground="#2e7d32", text=(
                f"共 {payload['points']} 點，大約 {SW.fmt_seconds(payload['seconds'])}；\n"
                f"寫進 {os.path.basename(payload['db']) or '（還沒選資料夾）'}，run 名稱「{payload['name']}…」"))
        else:
            self.plan = None
            self.plan_lab.configure(foreground="#c62828", text="✗ " + str(payload))

    # ---------------- 開始、狀態、資料 ----------------
    def start(self):
        try:
            spec = self.spec()
        except ValueError as e:
            self.con.say(f"✗ {e}")
            self.show_plan(self._plan_seq, False, str(e))
            return None
        if not self.con.before_real_action("開始量測"):
            return None
        r = self.con._call("sweep", spec=spec)
        if r and not r.get("ok") and r.get("need_confirm"):
            if self.con.ask("確認大幅改變", r["error"] + "\n\n確定要開始嗎？（一樣會走斜坡）"):
                r = self.con._call("sweep", spec=spec, confirm=True)
            else:
                self.con.say("已取消")
                return None
        if r and not r.get("ok"):
            self.con.say("✗ " + r.get("error", "不能開始"))
            self.show_plan(self._plan_seq, False, r.get("error", "不能開始"))
            return None
        self.save_form()
        self.result = None
        self.btn_open.state(["disabled"])
        return r

    def apply_status(self, st):
        outs, rds = st.get("outputs") or {}, st.get("readings") or {}
        if outs != self.outputs or rds != self.readings:
            first = not self.outputs
            self.outputs = {n: {"kind": d.get("kind"), "unit": d.get("unit", "")} for n, d in outs.items()}
            self.readings = {n: {"unit": d.get("unit", "")} for n, d in rds.items()}
            self._sync_choices(force=first)
            if first:
                self._changed()
        measuring = st.get("state") == "measuring"
        self.btn_go.state(["disabled"] if st.get("state") in ("ramping", "measuring", "stopping") else ["!disabled"])
        self.btn_halt.state(["!disabled"] if measuring else ["disabled"])
        job = st.get("job") or {}
        if measuring and job.get("steps"):
            done, n = job.get("done", 0), max(job["steps"], 1)
            self.prog["value"] = 100.0 * done / n
            left = max(0.0, job.get("seconds", 0) - (time.time() - job.get("t0", time.time())))
            txt = f"量測中：第 {done} / {n} 點，還要約 {SW.fmt_seconds(left)}"
        else:
            self.prog["value"] = 100 if st.get("result") and not st["result"].get("aborted") else 0
            txt = ""
        res = st.get("result")
        if res and not measuring:
            self.result = res
            ok = res.get("run_id") is not None
            txt = (("⚠ 停在第 %d 點" % res.get("points", 0)) if res.get("aborted") else f"✓ 量完 {res.get('points', 0)} 點") \
                + (f"：run {res['run_id']}（{os.path.basename(res.get('db') or '')}）" if ok else "") \
                + (f"\n{res['error']}" if res.get("error") else "")
            self.btn_open.state(["!disabled"] if ok else ["disabled"])
        if self.prog_lab.cget("text") != txt:
            self.prog_lab.configure(text=txt)

    def add_data(self, d):
        if not d:
            return
        key = (d.get("db"), d.get("name"), d.get("run_id"), d.get("template"))
        if d.get("since", 0) == 0 or key != self.meta.get("key"):
            self.xs, self.ys = [], {k: [] for k in d.get("ys") or {}}
            self.meta = {"key": key, "xname": d.get("xname"), "xunit": d.get("xunit"), "yunits": d.get("yunits") or {},
                         "name": d.get("name")}
            names = list(d.get("ys") or {})
            self.ysel["values"] = names
            if self.ysel.get() not in names:
                self.ysel.set(names[0] if names else "")
        self.xs += d.get("x") or []
        for k, v in (d.get("ys") or {}).items():
            self.ys.setdefault(k, []).extend(v)
        self.redraw()

    def redraw(self, force=False):
        now = time.time()
        if not force and now - self._last_draw < REDRAW_S:            # 太常重畫會卡：最多每 0.3 秒一次
            if self._draw_job is None:
                self._draw_job = self.frame.after(int(REDRAW_S * 1000), self._late_draw)
            return
        self._last_draw = now
        yk = self.ysel.get()
        ys = self.ys.get(yk) or []
        n = min(len(self.xs), len(ys))
        self.line.set_data(self.xs[:n], ys[:n])
        m = self.meta
        self.ax.set_xlabel(f"{m.get('xname', '')} ({m.get('xunit', '')})")
        self.ax.set_ylabel(f"{yk} ({(m.get('yunits') or {}).get(yk, '')})" if yk else "")
        self.ax.set_title(m.get("name") or "", fontsize=9)
        self.ax.relim()
        self.ax.autoscale_view()
        self.canvas.draw_idle()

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
