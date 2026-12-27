"""📊 分析範本＋總表＋報告的視窗（v2.77.0）。數字解析、CSV、報告在 core/summary.py。

範本存在介面設定 gui_settings["templates"] = {名稱: {analysis, category, params, pipeline, channel}}（每個資料庫都能用）。
算的時候一筆一筆在主執行緒畫（每畫完一筆讓介面喘口氣，不會卡住），用的是介面現在的單位、holder、跳點等設定。"""
from __future__ import annotations

import io
import os
import time
import tkinter as tk
from tkinter import ttk

from . import theme as T
from .widgets import Tooltip
from ..core import summary as S

THUMB_DPI = 70
AUTO_S = 5.0             # 「新資料進來就算」每幾秒看一次


def templates(app):
    t = app.gui_settings.get("templates")
    return dict(t) if isinstance(t, dict) else {}


def save_template(app, name, a=None):
    """目前的功能 ＋ 改過的參數 ＋ 資料處理 ＋ 量測通道 → 範本（同名蓋掉）。回傳那個範本。"""
    from ..core.codegen import changed_params
    from ..core.registry import defaults_for
    from ..core import pipeline as PL
    from . import style as ST
    a = a or app.current.get(app.category)
    name = str(name or "").strip()
    if a is None or not name:
        return None
    try:
        params = {k: v for k, v in app._params().items() if not isinstance(v, dict)}
    except Exception:
        params = {}
    items = list(getattr(app, "last_items", None) or [])
    try:
        defaults = defaults_for(a, items)
    except Exception:
        defaults = {}
    tpl = dict(analysis=a.name, category=a.category, params=changed_params(params, defaults),
               pipeline=PL.active_steps(getattr(app, "_pipeline", None), a.category),
               channel=str((getattr(app, "_view", None) or {}).get("channel") or ""), t=time.time())
    allt = templates(app)
    allt[name] = tpl
    app.gui_settings["templates"] = allt
    ST.save_settings(app.gui_settings)
    return tpl


def delete_template(app, name):
    from . import style as ST
    allt = templates(app)
    if allt.pop(name, None) is not None:
        app.gui_settings["templates"] = allt
        ST.save_settings(app.gui_settings)
        return True
    return False


def prepare_one(app, rid):
    """在主執行緒先拿好會碰到 Tk 變數的東西（標籤、holder），背景執行緒只做計算（v2.85.0）。"""
    info = app.db.info(int(rid))
    return {"info": info, "label": app._label(info), "holder": app.holder_for(int(rid))}


def run_one(app, tpl, rid, thumb=True, pre=None):
    """範本套到一筆 run：{"run", "T", "desc", "cards", "png", "error", "n"}。
    pre：prepare_one 的結果（背景執行緒呼叫時一定要給，Tk 變數只能在主執行緒讀）。"""
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from ..core.registry import Item, defaults_for
    from ..core import measurement as M
    from ..core import registry as RG
    from ..core import logorder as LOGO
    from .. import api
    pre = pre or prepare_one(app, rid)
    info = pre["info"]
    row = dict(run=int(rid), T=info.T_K, desc=info.exp_name, cards={}, png=None, error="", n=info.n_points)
    try:
        a = api.find_analysis(tpl["analysis"])
        if not a.accepts(info):
            row["error"] = "這個功能不適用這一筆"
            return row
        steps = [st for st in (tpl.get("pipeline") or []) if st.get("on", True)]
        it = Item(app._get_ds(int(rid)), pre["label"], "C0", steps=steps)
        p = defaults_for(a, [it])
        p.update({k: v for k, v in RG.migrate_store(a.store_key, tpl.get("params") or {}).items() if k in p or not str(k).startswith("_")})
        p, _kind = LOGO.apply(a, [it], p)                  # v2.160.0：log₁₀ 永遠最後取
        keep = list(RG.PREFERRED_MEASURED)
        if tpl.get("channel"):
            RG.PREFERRED_MEASURED[:] = [tpl["channel"]]
        try:
            if a.compute is not None:
                p["_data"] = a.compute([it], dict(p), lambda *x: None)
            fig = Figure(figsize=(6.4, 4.4), layout="constrained", facecolor="white")
            FigureCanvasAgg(fig)
            with M.holder_as(pre["holder"]):
                res = a.func(fig, [it], p)
        finally:
            RG.PREFERRED_MEASURED[:] = keep
        cards = list(getattr(res, "cards", None) or []) + list(getattr(res, "file_cards", None) or [])
        for c in cards:
            if len(c) >= 2 and str(c[0]) not in row["cards"]:
                row["cards"][str(c[0])] = str(c[1])
        row["doubt"] = {str(k): str(v) for k, v in (getattr(res, "doubt", None) or {}).items()}      # v2.163.0：不可信的
        if thumb:
            if getattr(res, "title", ""):
                fig.suptitle(res.title, fontsize=9)
            buf = io.BytesIO()
            from .darkfig import light_export
            with light_export(fig):                          # 深色介面時報告也是白底深字（v2.166.0；以前是白底亮字，看不到）
                fig.savefig(buf, format="png", dpi=THUMB_DPI)
            row["png"] = buf.getvalue()
    except Exception as e:
        row["error"] = f"{type(e).__name__}: {e}"[:160]
    return row


def summary_png(rows, col, xkey="T"):
    """結果對溫度（或 run）的圖 → PNG。"""
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from ..core.measurement import si_scale
    vals = S.column_values(rows, col)
    fig = Figure(figsize=(6.4, 4.0), layout="constrained", facecolor="white")
    FigureCanvasAgg(fig)
    ax = fig.add_subplot(111)
    pts = [((T if xkey == "T" else r), v, u) for r, T, v, u in vals if (T is not None or xkey != "T")]
    if pts:
        import numpy as np
        pts.sort()
        x = np.array([p[0] for p in pts], float)
        y = np.array([p[1] for p in pts], float)
        unit = pts[0][2]
        try:
            scale, shown = si_scale(y, unit) if unit else (1.0, unit)
        except Exception:
            scale, shown = 1.0, unit
        ax.plot(x, y / scale, "o-", ms=4)
        ax.set_ylabel(f"{col} ({shown})" if shown else col)
    ax.set_xlabel("T (K)" if xkey == "T" else "run")
    ax.grid(True, alpha=0.4)
    buf = io.BytesIO()
    from .darkfig import light_export
    with light_export(fig):
        fig.savefig(buf, format="png", dpi=100)
    return buf.getvalue(), fig


class SummaryWindow:
    def __init__(self, app, runs=None):
        self.app = app
        old = getattr(app, "_summary_win", None)
        try:
            if old is not None and old.win.winfo_exists():
                old.win.destroy()
        except tk.TclError:
            pass
        app._summary_win = self
        self.rows = []
        self._job = None
        self._auto_job = None
        self.running = False
        sel = [int(i) for i in app.tree.selection()] if runs is None else [int(r) for r in runs]
        self.base = sel
        acc = T.ACCENTS[app.category]
        self.win = win = tk.Toplevel(app.root)
        win.title("📊 分析範本：套到很多筆 → 總表、報告")
        win.configure(bg=T.CARD)
        try:
            win.transient(app.root)
        except tk.TclError:
            pass
        tk.Label(win, text="範本 = 功能＋參數＋資料處理。選一個範本、要算哪些 run，按「▶ 開始」：每一筆各畫一次，"
                           "圖上方的結果（Ic、Δ、R_N…）收進總表，可以畫結果對溫度、存 CSV、出報告。",
                 bg=T.CARD, fg=acc["text"], font=T.font(9), anchor="w", justify="left",
                 wraplength=T.px(820)).pack(fill="x", padx=10, pady=(8, 4))
        r1 = tk.Frame(win, bg=T.CARD)
        r1.pack(fill="x", padx=10)
        tk.Label(r1, text="範本", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(side="left")
        self.tpl_var = tk.StringVar()
        self.tpl_box = ttk.Combobox(r1, textvariable=self.tpl_var, state="readonly", width=34)
        self.tpl_box.pack(side="left", padx=(4, 6))
        self.tpl_box.bind("<<ComboboxSelected>>", lambda e: self._show_tpl())
        b = ttk.Button(r1, text="＋ 目前的設定存成範本", style="Small.TButton", command=self._new_tpl)
        b.pack(side="left")
        Tooltip(b, "把目前的功能、改過的參數、資料處理、量測通道存成一個範本（每個資料庫都能用）")
        ttk.Button(r1, text="✕ 刪範本", style="Small.TButton", command=self._del_tpl).pack(side="left", padx=(6, 0))
        self.tpl_info = tk.Label(win, text="", bg=T.CARD, fg=T.MUTED, font=T.font(8), anchor="w", justify="left",
                                 wraplength=T.px(820))
        self.tpl_info.pack(fill="x", padx=10)
        r2 = tk.Frame(win, bg=T.CARD)
        r2.pack(fill="x", padx=10, pady=(4, 0))
        tk.Label(r2, text="算哪些", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(side="left")
        self.scope_var = tk.StringVar(value="group" if len(sel) == 1 else "sel")
        self.rb_sel = ttk.Radiobutton(r2, text=f"選取的 {len(sel)} 筆", value="sel", variable=self.scope_var)
        self.rb_sel.pack(side="left", padx=(6, 0))
        self.rb_grp = ttk.Radiobutton(r2, text="同一組的所有溫度", value="group", variable=self.scope_var,
                                      command=self._update_scope)
        self.rb_grp.pack(side="left", padx=(6, 0))
        self.auto_var = tk.BooleanVar(value=False)
        cb = ttk.Checkbutton(r2, text="新資料進來就自己算", variable=self.auto_var, command=self._auto_toggle)
        cb.pack(side="left", padx=(12, 0))
        Tooltip(cb, f"量測中：每 {AUTO_S:g} 秒看一次，有新的 run（同一組）或點數變多的就重算那一筆，總表跟著更新")
        self.go_btn = ttk.Button(r2, text="▶ 開始", style="SmallAccent.TButton", command=self.start)
        self.go_btn.pack(side="right")
        self.prog = tk.Label(r2, text="", bg=T.CARD, fg=T.MUTED, font=T.font(9))
        self.prog.pack(side="right", padx=8)
        body = tk.PanedWindow(win, orient="horizontal", bg=T.CARD, sashwidth=6, bd=0)
        body.pack(fill="both", expand=True, padx=10, pady=6)
        left = tk.Frame(body, bg=T.CARD)
        right = tk.Frame(body, bg=T.CARD)
        body.add(left, minsize=T.px(300), width=T.px(470))
        body.add(right, minsize=T.px(280))
        self.tree = ttk.Treeview(left, show="headings", height=12)
        sy = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        sx = ttk.Scrollbar(left, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=sy.set, xscrollcommand=sx.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        sy.grid(row=0, column=1, sticky="ns")
        sx.grid(row=1, column=0, sticky="ew")
        left.rowconfigure(0, weight=1)
        left.columnconfigure(0, weight=1)
        top = tk.Frame(right, bg=T.CARD)
        top.pack(fill="x")
        tk.Label(top, text="畫", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(side="left")
        self.col_var = tk.StringVar()
        self.col_box = ttk.Combobox(top, textvariable=self.col_var, state="readonly", width=16)
        self.col_box.pack(side="left", padx=4)
        self.col_box.bind("<<ComboboxSelected>>", lambda e: self.draw())
        tk.Label(top, text="對", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(side="left")
        self.x_var = tk.StringVar(value="溫度")
        xb = ttk.Combobox(top, textvariable=self.x_var, state="readonly", width=6, values=["溫度", "run"])
        xb.pack(side="left", padx=4)
        xb.bind("<<ComboboxSelected>>", lambda e: self.draw())
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
        self.fig = Figure(figsize=(4.6, 3.4), layout="constrained")
        self.canvas = FigureCanvasTkAgg(self.fig, master=right)
        self.canvas.get_tk_widget().pack(fill="both", expand=True)
        bar = tk.Frame(win, bg=T.CARD)
        bar.pack(fill="x", padx=10, pady=(0, 8))
        for text, fn, tip in (("⬇ CSV", self.save_csv, "總表存成 CSV（Excel 打得開；每個結果有文字和數值兩欄）"),
                              ("📄 報告（HTML）", self.save_report, "範本、總表、結果對溫度、每一筆的圖存成一個 .html"
                                                                   "（瀏覽器打開，不用網路；「列印」可以存成 PDF）"),
                              ("⧉ 複製總表", self.copy_table, "總表複製到剪貼簿（貼到 Excel、筆記）"),
                              ("📜 程式碼", self.show_code, "這個範本 ＋ 這幾筆 run → 一段 Python：一次跑完、印總表、存 CSV、"
                                                          "畫結果對溫度（貼進 Jupyter，論文重現用）")):
            b = ttk.Button(bar, text=text, style="Small.TButton", command=fn)
            b.pack(side="left", padx=(0, 6))
            Tooltip(b, tip)
        ttk.Button(bar, text="關閉", style="Small.TButton", command=self.close).pack(side="right")
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda e: self.close())
        try:
            win.geometry(f"{T.px(900)}x{T.px(560)}")
        except tk.TclError:
            pass
        self._fill_tpls()
        self._update_scope()

    # ---- 範本
    def _fill_tpls(self, pick=None):
        names = sorted(templates(self.app))
        a = self.app.current.get(self.app.category)
        self.tpl_box.configure(values=names)
        if pick in names:
            self.tpl_var.set(pick)
        elif self.tpl_var.get() not in names:
            same = [n for n in names if templates(self.app)[n].get("analysis") == getattr(a, "name", None)]
            self.tpl_var.set((same or names or [""])[0])
        self._show_tpl()

    def tpl(self):
        return templates(self.app).get(self.tpl_var.get())

    def _show_tpl(self):
        from ..core import pipeline as PL
        t = self.tpl()
        if not t:
            self.tpl_info.configure(text="還沒有範本：先在主畫面調好一個功能的參數，按「＋ 目前的設定存成範本」")
            return
        txt = f"功能：{t['analysis']}"
        if t.get("params"):
            txt += "　參數：" + "；".join(f"{k}={v}" for k, v in list(t["params"].items())[:8])
        if t.get("pipeline"):
            txt += "　資料處理：" + PL.describe(t["pipeline"])
        if t.get("channel"):
            txt += f"　通道：{t['channel']}"
        self.tpl_info.configure(text=txt)

    def _new_tpl(self, name=None):
        a = self.app.current.get(self.app.category)
        if a is None:
            return None
        if name is None:
            from tkinter import simpledialog
            name = simpledialog.askstring("存成範本", "範本名稱（例如「Ic 門檻 0.3、平滑 11」）：",
                                          initialvalue=a.title(self.app.probe), parent=self.win)
        if not name:
            return None
        t = save_template(self.app, name, a)
        self._fill_tpls(pick=name)
        self.app.status(f"📊 已存成範本「{name}」", "ok")
        return t

    def _del_tpl(self):
        name = self.tpl_var.get()
        if name and delete_template(self.app, name):
            self.tpl_var.set("")
            self._fill_tpls()

    # ---- 要算的 run
    def targets(self):
        if self.scope_var.get() == "group" and self.base:
            runs = self.app.same_group_runs(self.base[0])
            if runs:
                return [r.run_id for r in runs]
        return list(self.base)

    def _update_scope(self):
        try:
            n = len(self.app.same_group_runs(self.base[0])) if self.base else 0
            self.rb_grp.configure(text=f"同一組的所有溫度（{n} 筆）" if n else "同一組的所有溫度（找不到）")
        except tk.TclError:
            pass

    # ---- 計算（一筆一筆，主執行緒；每筆之間讓介面處理事件）
    def start(self, only=None, thumb=True):
        if self.running:                                   # v2.85.0：算到一半再按一次 = 停止
            return self.stop()
        t = self.tpl()
        if not t:
            self.app.status("先選一個範本（或「＋ 目前的設定存成範本」）", "warn")
            return False
        ids = list(only) if only is not None else self.targets()
        if only is None:
            self.rows = []
        self.running = True
        self._stopped = False
        self._queue = ids
        self._thumb = thumb
        self._n = len(ids)
        self._set_go(True)
        self._step()
        return True

    def stop(self):
        """■ 停止：正在算的那一筆算完就停（已經算好的留著）。"""
        self._queue = []
        self._stopped = True
        self.prog.configure(text="停止中…")
        return False

    def _set_go(self, running):
        try:
            self.go_btn.configure(text="■ 停止" if running else "▶ 開始",
                                  style="Small.TButton" if running else "SmallAccent.TButton")
        except tk.TclError:
            pass

    def _step(self):
        """v2.85.0（第二份清單「分析範本背景算」）：一筆一筆在背景執行緒算（視窗、主畫面不會卡住），算好一筆更新一次總表；
        範本指定了量測通道（要暫時改全域的 PREFERRED_MEASURED）的照舊在主執行緒算，避免和主畫面互相干擾。"""
        self._job = None
        try:
            alive = self.win.winfo_exists()
        except tk.TclError:
            alive = False
        if not alive:
            self.running = False
            return
        if not self._queue:
            self.running = False
            self._set_go(False)
            stopped = getattr(self, "_stopped", False)
            self.prog.configure(text=f"{'已停止' if stopped else '完成'}：{len(self.rows)} 筆")
            self.refresh()
            self.app.status(f"📊 範本「{self.tpl_var.get()}」：{len(self.rows)} 筆" + ("（按了停止）" if stopped else "算完"),
                            "ok")
            return
        rid = self._queue.pop(0)
        tpl, thumb = self.tpl(), self._thumb
        if tpl.get("channel"):
            self._got(rid, run_one(self.app, tpl, rid, thumb=thumb))
            return
        self.prog.configure(text=f"{self._n - len(self._queue)} / {self._n}（背景計算中，可以繼續用）")
        pre = prepare_one(self.app, rid)
        self.app.submit(lambda: run_one(self.app, tpl, rid, thumb=thumb, pre=pre), lambda row, r=rid: self._got(r, row))

    def _got(self, rid, row):
        self.rows = [r for r in self.rows if r["run"] != rid] + [row]
        self.rows.sort(key=lambda r: (r.get("T") is None, r.get("T") or 0, r["run"]))
        try:
            self.prog.configure(text=f"{self._n - len(self._queue)} / {self._n}")
            self.refresh()
            self._job = self.win.after(1, self._step)
        except tk.TclError:
            self.running = False

    def run_all_now(self, thumb=False, only=None):
        """測試用（也給 MCP）：不用等 after，直接算完。"""
        t = self.tpl()
        if not t:
            return []
        ids = list(only) if only is not None else self.targets()
        if only is None:
            self.rows = []
        for rid in ids:
            row = run_one(self.app, t, rid, thumb=thumb)
            self.rows = [r for r in self.rows if r["run"] != rid] + [row]
        self.rows.sort(key=lambda r: (r.get("T") is None, r.get("T") or 0, r["run"]))
        self.refresh()
        return self.rows

    # ---- 新資料進來就算
    def _auto_toggle(self):
        if self.auto_var.get():
            self._auto_tick()
        elif self._auto_job is not None:
            try:
                self.win.after_cancel(self._auto_job)
            except tk.TclError:
                pass
            self._auto_job = None

    def stale(self):
        """要重算的：新的 run（同一組）、點數變了的（量測中）。"""
        have = {r["run"]: r.get("n") for r in self.rows}
        out = []
        for rid in self.targets():
            try:
                n = self.app.db.info(rid).n_points
            except Exception:
                continue
            if rid not in have or have[rid] != n:
                out.append(rid)
        return out

    def _auto_tick(self):
        self._auto_job = None
        if not self.auto_var.get():
            return
        if not self.running:
            todo = self.stale()
            if todo:
                for rid in todo:                            # 量測中點數變多：丟掉舊的快取，重讀
                    self.app.cache.pop(rid, None)
                self.start(only=todo, thumb=False)
        try:
            self._auto_job = self.win.after(int(AUTO_S * 1000), self._auto_tick)
        except tk.TclError:
            pass

    # ---- 表格、圖
    def refresh(self):
        cols = S.columns(self.rows)
        allc = ("run", "T", "desc") + tuple(f"c{k}" for k in range(len(cols))) + ("err",)
        self.tree.configure(columns=allc)
        for c, txt, w in (("run", "run", 50), ("T", "T (K)", 60), ("desc", "實驗描述", 160), ("err", "備註", 120)):
            self.tree.heading(c, text=txt)
            self.tree.column(c, width=T.px(w), stretch=False, anchor="w")
        for k, c in enumerate(cols):
            self.tree.heading(f"c{k}", text=c)
            self.tree.column(f"c{k}", width=T.px(110), stretch=False, anchor="w")
        self.tree.delete(*self.tree.get_children())
        for r in self.rows:
            self.tree.insert("", "end", iid=str(r["run"]),
                             values=(r["run"], "" if r.get("T") is None else f"{r['T']:g}", r.get("desc", ""),
                                     *[(r.get("cards") or {}).get(c, "") for c in cols],
                                     ("⚠ " + r["error"]) if r.get("error") else ""))
        from .widgets import empty_note
        empty_note(self.tree, "選一個範本、按「▶ 開始」，每一筆的結果會列在這裡")
        num = [c for c in cols if S.column_values(self.rows, c)]
        self.col_box.configure(values=num)
        if self.col_var.get() not in num:
            self.col_var.set(num[0] if num else "")
        self.draw()

    def draw(self):
        col = self.col_var.get()
        self.fig.clear()
        if col:
            png, f2 = summary_png(self.rows, col, "T" if self.x_var.get() == "溫度" else "run")
            src = f2.axes[0]
            ax = self.fig.add_subplot(111)
            for ln in src.get_lines():
                ax.plot(ln.get_xdata(), ln.get_ydata(), "o-", ms=4)
            ax.set_xlabel(src.get_xlabel())
            ax.set_ylabel(src.get_ylabel())
            ax.grid(True, alpha=0.4)
        try:
            self.canvas.draw_idle()
        except tk.TclError:
            pass

    # ---- 輸出
    def _ask_path(self, ext, name):
        from tkinter import filedialog
        folder = os.path.join(self.app.db.folder, "01 Figure") if self.app.db else None
        return filedialog.asksaveasfilename(parent=self.win, defaultextension=ext, initialfile=name,
                                            initialdir=folder if folder and os.path.isdir(folder) else None,
                                            filetypes=[(ext.upper().strip("."), "*" + ext)])

    def _base_name(self):
        stem = os.path.splitext(self.app.db.name)[0] if self.app.db else "lta"
        return f"{stem}_範本_{self.tpl_var.get() or '總表'}".replace("/", "_").replace("\\", "_")

    def save_csv(self, path=None):
        if not self.rows:
            self.app.status("總表還是空的：先按「▶ 開始」", "warn")
            return None
        path = path or self._ask_path(".csv", self._base_name() + ".csv")
        if not path:
            return None
        with open(path, "w", encoding="utf-8-sig", newline="") as f:     # utf-8-sig：Excel 打開中文不會亂碼
            f.write(S.csv_text(self.rows))
        self.app.status(f"已存成 {path}", "ok")
        return path

    def report_text(self):
        from ..core import pipeline as PL
        from .. import __version__
        t = dict(self.tpl() or {})
        t["pipeline_text"] = PL.describe(t.get("pipeline") or []) if t.get("pipeline") else ""
        col = self.col_var.get()
        png = summary_png(self.rows, col, "T" if self.x_var.get() == "溫度" else "run")[0] if col else None
        return S.report_html(f"📊 {self.tpl_var.get() or t.get('analysis', '')}", t, self.rows, summary_png=png,
                             meta={"db": self.app.db.path if self.app.db else "", "app": f"LowTempAnalysis v{__version__}",
                                   "summary_title": f"{col} 對{'溫度' if self.x_var.get() == '溫度' else ' run'}"})

    def save_report(self, path=None):
        if not self.rows:
            self.app.status("總表還是空的：先按「▶ 開始」", "warn")
            return None
        if not any(r.get("png") for r in self.rows):           # 自動更新算的沒有附圖 → 補畫
            for r in self.rows:
                r.update({k: v for k, v in run_one(self.app, self.tpl(), r["run"], thumb=True).items() if k == "png"})
        path = path or self._ask_path(".html", self._base_name() + ".html")
        if not path:
            return None
        with open(path, "w", encoding="utf-8") as f:
            f.write(self.report_text())
        self.app.status(f"📄 報告存成 {path}（瀏覽器打開；列印可以存成 PDF）", "ok")
        return path

    def copy_table(self):
        if self.rows:
            self.app.copy_text(S.csv_text(self.rows, delimiter="\t"), f"已複製總表（{len(self.rows)} 筆）")

    def code_text(self):
        """📜 這個範本套到要算的那幾筆 → core.codegen.template_snippet。沒有範本 → ""。"""
        import time as _t
        from ..core.codegen import template_snippet
        from ..batch.runner import TOOL_ROOT
        from .. import __version__
        t = self.tpl()
        if not t or self.app.db is None:
            return ""
        ids = [r["run"] for r in self.rows] or self.targets()
        guids = []
        for rid in ids:
            try:
                guids.append(str(self.app.db.info(rid).guid or ""))
            except Exception:
                guids.append("")
        return template_snippet(dict(
            tool_root=TOOL_ROOT, db=self.app.db.path, runs=ids, guids=guids if all(guids) else None,
            analysis=t["analysis"], params=t.get("params") or {}, pipeline=t.get("pipeline") or [],
            channel=t.get("channel") or "", template=self.tpl_var.get(), column=self.col_var.get() or None,
            csv=self._base_name() + ".csv", version=__version__, when=_t.strftime("%Y-%m-%d %H:%M")))

    def show_code(self):
        code = self.code_text()
        if not code:
            self.app.status("先選一個範本", "warn")
            return ""
        from . import codegen_ui
        return codegen_ui.show_code(self.app, code, title="📜 分析範本的 Python 程式碼",
                                    head_text="已經複製到剪貼簿：貼進 Jupyter 一次跑完這幾筆、印總表、存 CSV、畫結果對溫度（論文重現用）。",
                                    file_name=self._base_name() + ".py",
                                    copied="📜 已複製範本的 Python 程式碼")

    def close(self):
        for j in (self._job, self._auto_job):
            if j is not None:
                try:
                    self.win.after_cancel(j)
                except tk.TclError:
                    pass
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        if getattr(self.app, "_summary_win", None) is self:
            self.app._summary_win = None
