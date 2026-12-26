"""📈 擬合參數對溫度 / 閘極（v2.126.0）：一次選很多筆擬合之後，把某個參數（ΔB、R_N、n…）對溫度、閘極電壓、run 畫成一張圖，帶 ± 誤差棒。

數字從 Result.fits 來（core/fitreport 的 rep），不重算；橫軸從 run 的溫度和實驗名稱裡的「BG_26=20V」讀。
上半部是純函式（自我測試直接驗），下半部是小視窗。"""
from __future__ import annotations

from ..core.quiet import swallowed as _swallowed
import os
import tkinter as tk
from tkinter import ttk, filedialog

import numpy as np

from . import darkfig as DF, theme as T
from .widgets import Tooltip

RUN_AXIS = "run 編號"
T_AXIS = "T (K)"


def with_run(reps):
    return [r for r in reps or [] if r and r.get("run") is not None]


def params(reps):
    """[(擬合名稱, 參數, 單位)]：至少有兩筆 run 有數值的才列（一個點畫不成圖）；固定的參數不列。"""
    runs = {}
    for r in with_run(reps):
        for p in r["params"]:
            if not p["fixed"] and np.isfinite(p["value"]):
                runs.setdefault((r["name"], p["name"]), set()).add(r["run"])
    units = {}
    for r in with_run(reps):
        for p in r["params"]:
            units.setdefault((r["name"], p["name"]), p["unit"])
    return [(n, p, units[(n, p)]) for (n, p), s in runs.items() if len(s) >= 2]


def x_axes(reps, info):
    """{橫軸名稱: {run: 數值}}。info(run) → (溫度 K 或 None, 實驗名稱)。每一筆都一樣的不列；run 編號一定有、放最後。"""
    from ..analysis2d.ic_overlay import name_settings
    ids = list(dict.fromkeys(r["run"] for r in with_run(reps)))
    out = {}
    for rid in ids:
        t, name = info(rid)
        for k, v, u in name_settings(name or ""):
            out.setdefault(f"{k} ({u})" if u else k, {}).setdefault(rid, float(v))
        if t is not None and np.isfinite(t):
            out.setdefault(T_AXIS, {})[rid] = float(t)
    for r in with_run(reps):                               # v2.157.0：這一份自己帶的橫軸（2D 切線的位置：每條切線算一「筆」）
        for k, v in (r.get("x") or {}).items():
            out.setdefault(k, {})[r["run"]] = float(v)
    out = {k: v for k, v in out.items() if len(set(v.values())) >= 2}
    out[RUN_AXIS] = {rid: float(rid) for rid in ids}
    return out


def all_reps(result):
    """這張圖可以畫趨勢的東西：擬合的參數（Result.fits）＋ 不是擬合、但是一筆一個數字的（Result.trend：2D 每條切線的轉折點，
    「run」是負的編號，橫軸自己帶；不進 ⊞ 數值表的擬合參數、⇩ CSV——它們有自己的表）。"""
    return with_run(getattr(result, "fits", None)) + with_run(getattr(result, "trend", None))


def custom_axis(ids, text):
    """自己填的橫軸 → {run: 數值}：照 run 編號的順序，「−20:10:20」（起點:間距:終點）、「−20:10」（自動補滿）或「−20, 0, 20」。
    個數對不上 → ValueError（訊息說怎麼改）。"""
    from ..core.registry import series_values
    ids = sorted(ids)
    vals = [float(v) for v in series_values(text, len(ids))]
    if len(set(vals)) < 2:
        raise ValueError(f"每一筆都是 {vals[0]:g}，畫不出趨勢：填 {len(ids)} 個不同的數值")
    return dict(zip(ids, vals))


def nearest(s, xy_px, ev_px, tol=12.0):
    """點的位置（像素）附近有沒有資料點 → 第幾個；太遠 → None。xy_px：每個資料點的像素位置 (n, 2)。"""
    if s is None or len(s["run"]) == 0:
        return None
    d = np.hypot(*(np.asarray(xy_px, float) - np.asarray(ev_px, float)).T)
    k = int(np.argmin(d))
    return k if d[k] <= tol else None


def best_axis(axes):
    """預設的橫軸：不同的數值最多的那個（一樣多就照名稱出現的順序）；run 編號最後才用。"""
    real = [(k, len(set(v.values()))) for k, v in axes.items() if k != RUN_AXIS]
    return max(real, key=lambda t: t[1])[0] if real else RUN_AXIS


def series(reps, fit, param, xs):
    """→ dict(run, x, y, err, bound, missing)：照橫軸排好。誤差不知道的是 NaN；沒有這個橫軸數值的 run 放在 missing。"""
    pts, missing, seen = [], [], set()
    for r in with_run(reps):
        if r["name"] != fit:
            continue
        for p in r["params"]:
            if p["name"] != param or not np.isfinite(p["value"]) or r["run"] in seen:
                continue
            seen.add(r["run"])
            if r["run"] not in xs:
                missing.append(r["run"])
                continue
            pts.append((xs[r["run"]], r["run"], p["value"], p["err"], p["bound"]))
    pts.sort(key=lambda q: (q[0], q[1]))
    return dict(run=[q[1] for q in pts], x=np.array([q[0] for q in pts], float), y=np.array([q[2] for q in pts], float),
                err=np.array([q[3] for q in pts], float), bound=np.array([q[4] for q in pts], bool), missing=missing)


def draw(fig, s, xlabel, ylabel, color="#2563eb", line=True, title=""):
    """畫到 fig。貼著擬合範圍邊界的點：空心、不畫誤差棒（數值本身就不可信）。回傳 ax。"""
    fig.clear()
    ax = fig.add_subplot(111)
    x, y, e, b = s["x"], s["y"], s["err"], s["bound"]
    if line and x.size > 1:
        ax.plot(x, y, "-", color=color, lw=0.9, alpha=0.45, zorder=1)
    ok = ~b
    if ok.any():
        ee = np.where(np.isfinite(e[ok]), e[ok], 0.0)
        ax.errorbar(x[ok], y[ok], yerr=ee if (ee > 0).any() else None, fmt="o", color=color, ms=5, capsize=3, lw=1.1, zorder=3)
    if b.any():
        ax.plot(x[b], y[b], "o", mfc="white", mec=color, ms=6, zorder=3, label="貼著擬合範圍的邊界（不可信）")
        ax.legend(fontsize=8)
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    if title:
        ax.set_title(title, fontsize=10)
    ax.grid(alpha=0.25)
    ax.margins(0.06)
    return ax


def as_tsv(s, xlabel, ylabel):
    def c(v):
        return f"{v:.10g}" if np.isfinite(v) else ""
    return "\n".join(["\t".join(["run", xlabel, ylabel, "± 誤差"])]
                     + ["\t".join([str(r), c(x), c(y), c(e)]) for r, x, y, e in zip(s["run"], s["x"], s["y"], s["err"])])


class FitPlotWindow:
    """app._fitplot_win。open_window(app) 打開；refresh() 重畫後叫（跟著目前這張圖更新）。"""

    def __init__(self, app):
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
        self.app = app
        self.s = None
        self._params, self._axes = [], {}
        self._want = (None, None)              # 使用者自己選過的（參數, 橫軸）：暫時沒有時先換預設，再有就換回來
        self.win = win = tk.Toplevel(app.root)
        win.title("📈 擬合參數對溫度、閘極")
        win.configure(bg=T.CARD)
        try:
            win.transient(app.root)
        except tk.TclError:
            _swallowed()
        pad = T.px(10)
        top = tk.Frame(win, bg=T.CARD)
        top.pack(fill="x", padx=pad, pady=(pad, 4))
        self.y_var, self.x_var, self.line_var = tk.StringVar(), tk.StringVar(), tk.BooleanVar(value=True)
        tk.Label(top, text="參數", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(side="left")
        self.y_box = ttk.Combobox(top, textvariable=self.y_var, state="readonly", width=16)
        self.y_box.pack(side="left", padx=(4, 10))
        Tooltip(self.y_box, "要畫哪一個擬合參數（至少兩筆 run 有這個參數才列得出來）")
        tk.Label(top, text="橫軸", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(side="left")
        self.x_box = ttk.Combobox(top, textvariable=self.x_var, state="readonly", width=12)
        self.x_box.pack(side="left", padx=(4, 10))
        Tooltip(self.x_box, "溫度，或實驗名稱裡寫的設定（例如 BG_26=20V 的 BG）；每一筆都一樣的不列")
        for box in (self.y_box, self.x_box):
            box.bind("<<ComboboxSelected>>", lambda e: self.choose())
        ob = ttk.Button(top, text="✎ 自己填", style="Small.TButton", command=self.ask_axis)
        ob.pack(side="left", padx=(0, 10))
        Tooltip(ob, "實驗名稱裡沒寫的條件（例如閘極電壓）自己填：起點:間距:終點，或一個一個用逗號分開")
        lb = ttk.Checkbutton(top, text="連線", variable=self.line_var, command=self.redraw)
        lb.pack(side="left")
        Tooltip(lb, "把點照橫軸的順序連起來（只是方便看趨勢，不是擬合）")
        self.fig = Figure(figsize=(6.0, 3.9), layout="constrained", facecolor=T.PLOT_DARK["bg"] if T.DARK else "white")      # v2.166.0：深色版面以前是白底亮字，軸名稱看不到
        self.canvas = FigureCanvasTkAgg(self.fig, master=win)
        bar = tk.Frame(win, bg=T.CARD)                       # 先放按鈕列，視窗縮小時按鈕不會被圖擠掉
        bar.pack(side="bottom", fill="x", padx=pad, pady=(4, pad))
        for text, fn, tip in (("⧉ 複製圖", self.copy_image, "複製這張圖，到 PowerPoint 按 Ctrl+V"),
                              ("⧉ 複製數字", self.copy_numbers, "run、橫軸、參數、± 誤差：貼進 Excel、Origin"),
                              ("⇩ 存圖", self.save, "存成 PNG、PDF 或 SVG")):
            b = ttk.Button(bar, text=text, style="Small.TButton", command=fn)
            b.pack(side="left", padx=(0, 6))
            Tooltip(b, tip)
        self.info = tk.Label(bar, text="", bg=T.CARD, fg=T.MUTED, font=T.font(8), anchor="w", justify="left", width=1)
        self.info.pack(side="left", fill="x", expand=True)
        self.canvas.get_tk_widget().pack(fill="both", expand=True, padx=pad)
        self.canvas.mpl_connect("button_press_event", self._on_click)
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda e: self.close())
        try:
            win.geometry(f"{T.px(640)}x{T.px(470)}")
            win.minsize(T.px(520), T.px(320))
        except tk.TclError:
            _swallowed()
        self.refresh()

    def alive(self):
        try:
            return bool(self.win.winfo_exists())
        except tk.TclError:
            return False

    def close(self):
        try:
            self.win.destroy()
        except tk.TclError:
            _swallowed()
        if getattr(self.app, "_fitplot_win", None) is self:
            self.app._fitplot_win = None

    # ------------------------------------------------------------------
    def reps(self):
        return all_reps(getattr(self.app, "result", None))

    def _info(self, rid):
        it = next((i for i in getattr(self.app, "last_items", None) or [] if i.run_id == rid), None)
        return (it.T, getattr(it.info, "exp_name", "")) if it is not None else (None, "")

    def refresh(self):
        """主視窗重畫了：參數、橫軸的清單換成新的（原本選的還在就留著）。"""
        if not self.alive():
            return
        reps = self.reps()
        self._params = params(reps)
        many = len({n for n, _p, _u in self._params}) > 1
        self._names = [f"{p}（{n}）" if many else p for n, p, _u in self._params]
        self._axes = x_axes(reps, self._info)
        ids = {r["run"] for r in reps}
        for name, xs in getattr(self.app, "_fitplot_custom", {}).items():     # 自己填的：這幾筆至少有兩筆有值才列
            if len(ids & set(xs)) >= 2:
                self._axes = {name: xs, **{k: v for k, v in self._axes.items() if k != name}}
        self.y_box.configure(values=self._names)
        self.x_box.configure(values=list(self._axes))
        y, x = self._want
        self.y_var.set(y if y in self._names else self._names[0] if self._names else "")
        self.x_var.set(x if x in self._axes else best_axis(self._axes))
        self.redraw()

    def choose(self):
        self._want = (self.y_var.get(), self.x_var.get())
        self.redraw()

    def labels(self):
        n, p, u = self._params[self._names.index(self.y_var.get())]
        return n, p, f"{p} ({u})" if u else p

    def redraw(self):
        if self.y_var.get() not in getattr(self, "_names", []):
            self.s = None
            self.fig.clear()
            self.fig.text(0.5, 0.5, "選 2 筆以上、有擬合的 run\n（霍爾、過剩電流、電阻、多筆 Ic(B) 疊圖…）", ha="center", va="center", color=T.MUTED)
            self.info.configure(text="")
            self.canvas.draw_idle()
            return
        fit, p, ylab = self.labels()
        xlab = self.x_var.get()
        self.s = series(self.reps(), fit, p, self._axes.get(xlab, {}))
        draw(self.fig, self.s, xlab, ylab, T.ACCENTS[self.app.category]["main"], self.line_var.get(), fit)
        DF.darken(self.fig, [T.ACCENTS[self.app.category]["main"]])
        bits = [f"{len(self.s['run'])} 筆" + ("，誤差棒 = ±1σ 擬合誤差" if np.isfinite(self.s["err"]).any() else "（這個量沒有誤差棒）")]
        if self.s["missing"]:
            bits.append("沒有這個橫軸的值：run " + "、".join(map(str, self.s["missing"][:6])) + ("…" if len(self.s["missing"]) > 6 else ""))
        self.info.configure(text="；".join(bits))
        self.canvas.draw_idle()

    def set_axis(self, name, text):
        """自己填橫軸（只記到關掉軟體）。回傳錯誤訊息；成功是 ""。"""
        name = str(name or "").strip()
        if not name:
            return "橫軸要有名稱，例如 V_BG (V)"
        try:
            xs = custom_axis({r["run"] for r in self.reps()}, text)
        except ValueError as e:
            return str(e)
        self.app.__dict__.setdefault("_fitplot_custom", {})[name] = xs
        self._want = (self.y_var.get() or self._want[0], name)
        self.refresh()
        return ""

    def ask_axis(self):
        """「✎ 自己填」的小視窗。"""
        ids = sorted({r["run"] for r in self.reps()})
        if len(ids) < 2:
            self.app.status("先選 2 筆以上、有擬合的 run，才能填橫軸", "warn")
            return None
        w = tk.Toplevel(self.win)
        w.title("自己填橫軸")
        w.configure(bg=T.CARD)
        w.transient(self.win)
        pad = T.px(12)
        runs = "、".join(map(str, ids[:12])) + (f"…（共 {len(ids)} 筆）" if len(ids) > 12 else "")
        tk.Label(w, text=f"照這個順序填：run {runs}", bg=T.CARD, fg=T.TEXT, font=T.font(9), justify="left",
                 wraplength=T.px(360)).pack(anchor="w", padx=pad, pady=(pad, 6))
        nv, vv, err = tk.StringVar(value="V_BG (V)"), tk.StringVar(), tk.StringVar()
        for text, var in (("名稱", nv), ("數值", vv)):
            r = tk.Frame(w, bg=T.CARD)
            r.pack(fill="x", padx=pad, pady=2)
            tk.Label(r, text=text, bg=T.CARD, fg=T.MUTED, font=T.font(9), width=5, anchor="w").pack(side="left")
            e = ttk.Entry(r, textvariable=var, width=36)
            e.pack(side="left", fill="x", expand=True)
        e.focus_set()
        tk.Label(w, text="−20:10:20（起點:間距:終點）、−20:10（自動補滿）或 −20, 0, 20", bg=T.CARD, fg=T.FAINT, font=T.font(8)).pack(anchor="w", padx=pad)
        tk.Label(w, textvariable=err, bg=T.CARD, fg=T.ERROR, font=T.font(9), justify="left", wraplength=T.px(360)).pack(anchor="w", padx=pad)

        def ok(_e=None):
            m = self.set_axis(nv.get(), vv.get())
            err.set(m)
            if not m:
                w.destroy()
        b = ttk.Button(w, text="套用", style="SmallAccent.TButton", command=ok)
        b.pack(anchor="e", padx=pad, pady=(4, pad))
        w.bind("<Return>", ok)
        w.bind("<Escape>", lambda _e: w.destroy())
        w._lta_try = (nv, vv, err, ok)               # 自我測試用
        return w

    def _on_click(self, ev):
        """點一個點：狀態列寫是哪一筆、數值；主視窗的圖上那一筆加粗。"""
        if self.s is None or ev.inaxes is None or getattr(ev, "button", 1) != 1:
            return None
        px = ev.inaxes.transData.transform(np.column_stack([self.s["x"], self.s["y"]]))
        k = nearest(self.s, px, (ev.x, ev.y))
        if k is None:
            return None
        from ..core.physics import fmt_pm
        rid = self.s["run"][k]
        n, p, ylab = self.labels()
        unit = ylab[len(p) + 2:-1] if ylab != p else ""
        who = f"run {rid}"
        if rid < 0:                                          # 不是 run（2D 的切線）：寫它自己的名字，主視窗沒有哪一筆可以加粗
            who = next((r.get("label") for r in self.reps() if r["run"] == rid and r.get("label")), who)
            self.app.status(f"{who}：{p} = {fmt_pm(self.s['y'][k], self.s['err'][k], unit)}　{self.x_var.get()} = {self.s['x'][k]:g}", "ok")
            return rid
        self.app.status(f"run {rid}：{p} = {fmt_pm(self.s['y'][k], self.s['err'][k], unit)}"
                        f"　{self.x_var.get()} = {self.s['x'][k]:g}", "ok")
        try:
            self.app._highlight_item(rid)
        except Exception:
            _swallowed()
        return rid

    # ------------------------------------------------------------------
    def copy_numbers(self):
        if self.s is None:
            return ""
        text = as_tsv(self.s, self.x_var.get(), self.labels()[2])
        try:
            self.app.root.clipboard_clear()
            self.app.root.clipboard_append(text)
        except tk.TclError:
            _swallowed()
        self.app.status(f"已複製 {len(self.s['run'])} 筆擬合參數：到 Excel 按 Ctrl+V", "ok")
        return text

    def copy_image(self):
        if self.s is None:
            return False
        from . import clipboard
        from ..core import tmpfiles as TMP
        tmp = TMP.mkdtemp("lta_fitplot_")
        try:
            path = os.path.join(tmp, "fit.png")
            with DF.light_export(self.fig):
                self.fig.savefig(path, dpi=200, facecolor="white")
            ok, msg = clipboard.copy_image(path)
        except Exception as e:
            ok, msg = False, f"複製失敗：{e}"
        self.app.root.after(60000, lambda: TMP.remove(tmp))          # 貼上的程式讀完就刪
        self.app.status(msg + ("：到 PowerPoint 按 Ctrl+V 貼上" if ok else ""), "ok" if ok else "error")
        return ok

    def save(self, path=None):
        if self.s is None:
            return None
        if path is None:
            from ..core.common import safe_name
            name = safe_name(f"{self.labels()[1]}_vs_{self.x_var.get().split(' ')[0]}") or "fit"
            path = filedialog.asksaveasfilename(parent=self.win, title="存圖", initialdir=self.app._fig_dir(), initialfile=name + ".png",
                                                defaultextension=".png",
                                                filetypes=[("PNG", "*.png"), ("PDF", "*.pdf"), ("SVG", "*.svg")])
        if not path:
            return None
        try:
            with DF.light_export(self.fig):
                self.fig.savefig(path, dpi=300, facecolor="white")
        except (OSError, ValueError) as e:
            self.app.status(f"存圖失敗：{e}", "error")
            return None
        self.app.status(f"已存圖：{os.path.basename(path)}", "ok")
        return path


def open_window(app):
    win = getattr(app, "_fitplot_win", None)
    if win is not None and win.alive():
        win.refresh()
        try:
            win.win.lift()
        except tk.TclError:
            _swallowed()
        return win
    if not params(all_reps(getattr(app, "result", None))):
        app.status("先選 2 筆以上的 run、畫有擬合的功能（霍爾、過剩電流、電阻、多筆 Ic(B) 疊圖勾 Fraunhofer 擬合…），才有參數可以畫", "warn")
        return None
    app._fitplot_win = FitPlotWindow(app)
    return app._fitplot_win
