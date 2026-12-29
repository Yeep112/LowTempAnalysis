"""「🎚 色階」視窗：色圖的數值分布（直方圖）＋ 拖曳上下限 ＋ gamma。

做法參考 InSpectra Gadget（色條旁的直方圖，拖曳反白區或上下限調整範圍）與 Spyview 的色階轉換
（上下限之間是 ((值 − 下限) / 寬度) 的 gamma 次方）。

調整結果依「功能」記住（存在樣品資料夾，每個資料庫各一份），之後重畫、換 run 都會套用；
按「自動」就回到參數區的色階設定。"""
from __future__ import annotations

import math
import tkinter as tk
from tkinter import ttk

import numpy as np
from matplotlib.colors import Normalize, PowerNorm

from . import theme as T
from .widgets import Flow, ScrollFrame, Tooltip, fit_scroll_dialog


def color_meshes(fig):
    """圖裡所有可調色階的色圖（add_map 畫的，掛著 lta_grid）。"""
    out = []
    for ax in fig.axes:
        for art in list(ax.images) + list(ax.collections):
            if getattr(art, "lta_grid", None) is not None and hasattr(art, "set_clim"):
                out.append(art)
    return out


def two_sided(mesh, lo, hi):
    """兩頭不同顏色、中間是 0 的（V 對 I、磁場、差值用的紅藍）：gamma 要從 0 往兩邊算。"""
    from .paperfig import _TWO_SIDED
    return mesh.get_cmap().name in _TWO_SIDED and lo < 0 < hi and min(-lo, hi) >= 0.2 * max(-lo, hi)


def apply_norm(mesh, lo, hi, gamma):
    """把色階套到一張色圖（gamma ≠ 1 用 PowerNorm）；色條會跟著更新。"""
    lo, hi = float(lo), float(hi)
    if not (math.isfinite(lo) and math.isfinite(hi)) or hi <= lo:
        return
    g = float(gamma or 1.0)
    if abs(g - 1.0) < 1e-3:
        mesh.set_norm(Normalize(vmin=lo, vmax=hi))
    elif two_sided(mesh, lo, hi):
        mesh.set_norm(SignedPower(g, lo, hi))
    else:
        mesh.set_norm(PowerNorm(gamma=g, vmin=lo, vmax=hi))


class SignedPower(Normalize):
    """有正有負的（中間白色 = 0）也能放大弱的：0 留在原來的顏色，正、負兩邊各自是 |值| 的 gamma 次方。"""

    def __init__(self, gamma, vmin=None, vmax=None, clip=False):
        super().__init__(vmin, vmax, clip)
        self.gamma = float(gamma)

    def _f(self, v):
        return np.sign(v) * np.ma.abs(v) ** self.gamma

    def __call__(self, value, clip=None):
        value, one = self.process_value(value)
        self.autoscale_None(value)
        a, b = self._f(float(self.vmin)), self._f(float(self.vmax))
        out = np.ma.array((self._f(value) - a) / (b - a), mask=np.ma.getmask(value))
        return out[0] if one else out

    def inverse(self, value):
        a, b = self._f(float(self.vmin)), self._f(float(self.vmax))
        v = np.ma.asarray(value, float) * (b - a) + a
        return np.sign(v) * np.ma.abs(v) ** (1.0 / self.gamma)


WEAK = 0.5            # 「看弱的結構」：顏色照數值的平方根（實測：比背景高 6 Ω、最亮 100 多 Ω 的圖，兩者的顏色差從 8 % 變 19 %）


def weak_helps(mesh):
    """放大弱的有沒有用：大部分的值已經在顏色的中間，拉大下面那一段反而把它們擠在一起（平方根在 1/4 以下才是放大）。"""
    lo, hi = (float(v) for v in mesh.get_clim())
    v = float(np.median(finite_values(mesh))) if finite_values(mesh).size else lo
    t = abs(v) / max(-lo, hi) if two_sided(mesh, lo, hi) else (v - lo) / ((hi - lo) or 1.0)
    return t < 0.25


def show_weak(mesh):
    """弱的結構放大：顏色多留給小的值，上下限不變。已經是 log、自己調過的不動。"""
    if type(mesh.norm) is not Normalize:
        return False
    lo, hi = (float(v) for v in mesh.get_clim())
    if not (math.isfinite(lo) and math.isfinite(hi)) or hi <= lo:
        return False
    apply_norm(mesh, lo, hi, WEAK)
    return True


def finite_values(mesh, limit=400_000):
    Z = np.asarray(mesh.lta_grid[2], float).ravel()
    Z = Z[np.isfinite(Z)]
    if Z.size > limit:                                   # 大色圖：取樣就夠畫分布
        Z = Z[:: int(math.ceil(Z.size / limit))]
    return Z


class ClimDialog:
    W, H = 380, 130          # 直方圖區（100% 大小的像素）

    def __init__(self, app):
        self.app = app
        old = getattr(app, "_clim_dlg", None)
        try:
            if old is not None and old.win is not None and old.win.winfo_exists():
                old.refresh()
                old.win.deiconify()
                old.win.lift()
                self.win = None
                return
        except tk.TclError:
            pass
        app._clim_dlg = self
        self.win = win = tk.Toplevel(app.root)
        win.title("🎚 色階（直方圖 · 上下限 · gamma）")
        win.configure(bg=T.CARD)
        try:
            win.transient(app.root)
        except tk.TclError:
            pass
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda e: self.close())
        self.w, self.h = T.px(self.W), T.px(self.H)
        pad = T.px(10)
        # 按鈕固定在最下面；其他放在可以捲動的區塊（150% 縮放、768 高的螢幕也放得下，視窗可以拖大拖小）
        btns = tk.Frame(win, bg=T.CARD)
        btns.pack(side="bottom", fill="x", padx=pad, pady=(6, pad))
        self.sf = ScrollFrame(win, bg=T.CARD)
        self.sf.pack(fill="both", expand=True)
        body = self.sf.body
        top = tk.Frame(body, bg=T.CARD)
        top.pack(fill="x", padx=pad, pady=(pad, 4))
        tk.Label(top, text="色圖", bg=T.CARD, fg=T.MUTED).pack(side="left")
        self.which = tk.StringVar()
        self.which_cb = ttk.Combobox(top, textvariable=self.which, state="readonly", width=28)
        self.which_cb.pack(side="left", padx=(6, 0))
        self.which_cb.bind("<<ComboboxSelected>>", lambda e: self._load_mesh())
        self.info = tk.Label(body, text="", bg=T.CARD, fg=T.FAINT, font=T.font(8), anchor="w", justify="left")
        self.info.pack(fill="x", padx=pad)
        self.cv = tk.Canvas(body, width=self.w, height=self.h, bg=T.FIELD if T.DARK else "white", highlightthickness=1,
                            highlightbackground=T.BORDER, cursor="sb_h_double_arrow")
        self.cv.pack(padx=pad, pady=4)
        for ev, fn in (("<ButtonPress-1>", self._press), ("<B1-Motion>", self._drag),
                       ("<ButtonRelease-1>", self._release), ("<Double-Button-1>", lambda e: self.auto())):
            self.cv.bind(ev, fn)
        Tooltip(self.cv, "拖曳兩條直線調整下限 / 上限；拖曳反白區整段平移；在外面點一下把最近的那條移過去。"
                         "灰色曲線 = 色階轉換（gamma）；點兩下 = 自動")
        row = tk.Frame(body, bg=T.CARD)
        row.pack(fill="x", padx=pad, pady=2)
        self.lo_var, self.hi_var = tk.StringVar(), tk.StringVar()
        for lab, var in (("下限", self.lo_var), ("上限", self.hi_var)):
            tk.Label(row, text=lab, bg=T.CARD, fg=T.MUTED).pack(side="left")
            e = ttk.Entry(row, textvariable=var, width=11)
            e.pack(side="left", padx=(4, 10))
            e.bind("<Return>", lambda ev: self._from_entries())
            e.bind("<FocusOut>", lambda ev: self._from_entries())
        grow = tk.Frame(body, bg=T.CARD)
        grow.pack(fill="x", padx=pad, pady=2)
        tk.Label(grow, text="gamma", bg=T.CARD, fg=T.MUTED).pack(side="left")
        self.gvar = tk.DoubleVar(value=0.0)                       # log10(gamma)
        sc = ttk.Scale(grow, from_=-1.0, to=1.0, variable=self.gvar, command=lambda *a: self._gamma_moved())
        sc.pack(side="left", fill="x", expand=True, padx=6)
        Tooltip(sc, "gamma < 1：放大暗部（弱訊號看得見，不用改成 log）；gamma > 1：壓低背景、突顯最強的訊號")
        self.glab = tk.Label(grow, text="1.00", bg=T.CARD, fg=T.TEXT, width=5)
        self.glab.pack(side="left")
        fl = Flow(btns, T.CARD, gap=T.px(4), pady=T.px(2))
        fl.pack(fill="x")
        for text, cmd, tip in (("看弱的結構", self.app.toggle_weak, "顏色多留給小的值，弱的線、暗的地方比較看得出來；數值、上下限不變，再按一次回來"),
                               ("自動（回到參數設定）", self.auto, "清掉這裡的調整，回到參數區的「色階範圍」"),
                               ("1–99%", lambda: self.percent(1, 99), "上下限 = 第 1 與第 99 百分位（去掉尖峰）"),
                               ("全部", lambda: self.percent(0, 100), "上下限 = 最小值與最大值"),
                               ("對稱 ±", self.symmetric, "以 0 為中心（有正負號的微分、閘極微分好用）"),
                               ("γ = 1", self.reset_gamma, "gamma 回到 1（線性）")):
            b = ttk.Button(fl.group(), text=text, style="Small.TButton", width=0, command=cmd)
            b.pack(side="left")
            Tooltip(b, tip)
        self.meshes, self.k, self.vals = [], 0, None
        self.lo = self.hi = None
        self.gamma = 1.0
        self.edges = self.counts = None
        self.x0 = self.x1 = 0.0
        self._job = None
        self._grab = None
        self.refresh()
        self._btns = btns

        def place(w, h):                         # 放在主視窗右邊、圖的上方
            return (app.root.winfo_rootx() + app.root.winfo_width() - w - T.px(40), app.root.winfo_rooty() + T.px(120))
        fit_scroll_dialog(win, self.sf, bottom=btns, place=place)

    # ------------------------------------------------------------------ 資料
    def refresh(self):
        """重畫或換功能之後：重新抓圖上的色圖。"""
        if self.win is None:
            return
        self.meshes = color_meshes(self.app.fig)
        names = []
        for k, m in enumerate(self.meshes):
            try:
                from ..core.measurement import plain
                lab = plain(str(m.lta_grid[3] or f"色圖 {k + 1}"))
            except Exception:
                lab = str(m.lta_grid[3] or f"色圖 {k + 1}").replace("$", "")
            names.append(f"{k + 1}. {lab}"[:60])
        self.which_cb.configure(values=names)
        if not self.meshes:
            self.which.set("")
            self.info.configure(text="目前的圖沒有色圖（畫 2D 色圖類的功能後再打開）")
            self.cv.delete("all")
            return
        self.k = min(self.k, len(self.meshes) - 1)
        self.which.set(names[self.k])
        self._load_mesh(keep=True)

    def _load_mesh(self, keep=False):
        if not self.meshes:
            return
        try:
            cur = self.which_cb.current()
            if isinstance(cur, int) and 0 <= cur < len(self.meshes):
                self.k = cur
        except tk.TclError:
            pass
        m = self.meshes[self.k]
        self.vals = finite_values(m)
        lo, hi = m.norm.vmin, m.norm.vmax
        self.lo, self.hi = (float(lo), float(hi)) if lo is not None and hi is not None else (None, None)
        self.gamma = float(getattr(m.norm, "gamma", 1.0) or 1.0)
        self.gvar.set(math.log10(self.gamma))
        self.glab.configure(text=f"{self.gamma:.2f}")
        if self.vals.size == 0:
            self.info.configure(text="這張色圖沒有有效的數值")
            self.cv.delete("all")
            return
        if self.lo is None:
            self.lo, self.hi = float(np.percentile(self.vals, 1)), float(np.percentile(self.vals, 99))
        a, b = np.percentile(self.vals, [0.2, 99.8])
        self.x0 = float(min(a, self.lo))
        self.x1 = float(max(b, self.hi))
        if self.x1 <= self.x0:
            self.x1 = self.x0 + 1.0
        span = self.x1 - self.x0
        self.x0 -= 0.03 * span
        self.x1 += 0.03 * span
        self.counts, self.edges = np.histogram(self.vals, bins=120, range=(self.x0, self.x1))
        over = self.app.clim_override(self.k)
        self.info.configure(text=(f"{self.vals.size:,} 個點　最小 {self.vals.min():.4g}　最大 {self.vals.max():.4g}"
                                  + ("　· 目前用這裡的設定" if over else "　· 目前用參數區的色階範圍")))
        self._sync_entries()
        self.draw()

    # ------------------------------------------------------------------ 畫直方圖
    def _px(self, v):
        return (v - self.x0) / (self.x1 - self.x0) * self.w

    def _val(self, px):
        return self.x0 + px / self.w * (self.x1 - self.x0)

    def draw(self):
        cv = self.cv
        cv.delete("all")
        if self.counts is None:
            return
        w, h = self.w, self.h
        c = np.log1p(self.counts.astype(float))              # log：尖峰旁邊的弱訊號也看得到
        top = c.max() or 1.0
        bw = w / len(c)
        a, b = sorted((self._px(self.lo), self._px(self.hi)))
        cv.create_rectangle(a, 0, b, h, fill=T.mix_color(T.FIELD, T.ACCENTS["2D"]["main"], 0.22) if T.DARK else "#dbeafe", outline="")
        for i, v in enumerate(c):
            if v <= 0:
                continue
            x = i * bw
            cv.create_rectangle(x, h - 4 - v / top * (h - 14), x + bw, h - 4, fill=T.MUTED if T.DARK else "#64748b", outline="")
        # 色階轉換曲線（gamma）
        pts = []
        norm = SignedPower(self.gamma, self.lo, self.hi) if two_sided(self.meshes[self.k], self.lo, self.hi) else PowerNorm(self.gamma, self.lo, self.hi)
        for j in range(41):
            t = j / 40
            c = float(norm(self.lo + t * (self.hi - self.lo)))
            pts += [a + t * (b - a), h - 4 - c * (h - 14)]
        cv.create_line(*pts, fill="#94a3b8", width=2, smooth=True)
        for x in (a, b):
            cv.create_line(x, 0, x, h, fill=T.ACCENTS["2D"]["main"], width=3)
        if self.x0 < 0 < self.x1:
            z = self._px(0.0)
            cv.create_line(z, 0, z, h, fill="#cbd5e1", dash=(3, 3))

    # ------------------------------------------------------------------ 滑鼠
    def _press(self, e):
        if self.counts is None:
            return
        pa, pb = self._px(self.lo), self._px(self.hi)
        tol = T.px(7)
        if abs(e.x - pa) <= tol:
            self._grab = ("lo", 0.0)
        elif abs(e.x - pb) <= tol:
            self._grab = ("hi", 0.0)
        elif min(pa, pb) < e.x < max(pa, pb):
            self._grab = ("both", self._val(e.x))
        else:                                              # 外面點一下：最近的那條移過來
            key = "lo" if abs(e.x - pa) < abs(e.x - pb) else "hi"
            self._grab = (key, 0.0)
            self._drag(e)

    def _drag(self, e):
        if not self._grab or self.counts is None:
            return
        key, ref = self._grab
        v = self._val(min(max(e.x, 0), self.w))
        if key == "lo":
            self.lo = min(v, self.hi - 1e-12 * max(abs(self.hi), 1))
        elif key == "hi":
            self.hi = max(v, self.lo + 1e-12 * max(abs(self.lo), 1))
        else:
            d = v - ref
            self.lo, self.hi = self.lo + d, self.hi + d
            self._grab = ("both", v)
        self._sync_entries()
        self.draw()
        self._apply_soon()

    def _release(self, e):
        if self._grab:
            self._grab = None
            self._apply(final=True)

    # ------------------------------------------------------------------ 按鈕
    def _sync_entries(self):
        self.lo_var.set(f"{self.lo:.5g}")
        self.hi_var.set(f"{self.hi:.5g}")

    def _from_entries(self):
        try:
            lo, hi = float(self.lo_var.get()), float(self.hi_var.get())
        except ValueError:
            self._sync_entries()
            return
        if hi <= lo or (lo == self.lo and hi == self.hi):
            self._sync_entries()
            return
        self.lo, self.hi = lo, hi
        self._load_range()

    def _load_range(self):
        self.x0, self.x1 = min(self.x0, self.lo), max(self.x1, self.hi)
        if self.vals is not None and self.vals.size:
            self.counts, self.edges = np.histogram(self.vals, bins=120, range=(self.x0, self.x1))
        self.draw()
        self._apply(final=True)

    def percent(self, a, b):
        if self.vals is None or not self.vals.size:
            return
        self.lo, self.hi = (float(v) for v in np.percentile(self.vals, [a, b]))
        if self.hi <= self.lo:
            self.hi = self.lo + 1e-9
        self._sync_entries()
        self._load_range()

    def symmetric(self):
        if self.vals is None or not self.vals.size:
            return
        m = float(np.percentile(np.abs(self.vals), 99))
        self.lo, self.hi = -m, m
        self._sync_entries()
        self._load_range()

    def reset_gamma(self):
        self.app.set_weak(False)
        self.gvar.set(0.0)
        self._gamma_moved(final=True)

    def _gamma_moved(self, final=False):
        self.gamma = round(10 ** float(self.gvar.get()), 3)
        self.glab.configure(text=f"{self.gamma:.2f}")
        self.draw()
        if final:
            self._apply(final=True)
        else:
            self._apply_soon(final=True)

    def auto(self):
        self.app.set_clim_override(self.k, None)
        self.app.set_weak(False)
        self.app.after_clim_reset()

    # ------------------------------------------------------------------ 套用
    def _apply_soon(self, final=False):
        if self._job is not None:
            try:
                self.win.after_cancel(self._job)
            except tk.TclError:
                pass
        self._job = self.win.after(40 if not final else 250, lambda: self._apply(final=final))

    def _apply(self, final=False):
        self._job = None
        if not self.meshes or self.lo is None:
            return
        m = self.meshes[self.k]
        apply_norm(m, self.lo, self.hi, self.gamma)
        self.app.canvas.draw_idle()
        if final:
            self.app.set_weak(False)                          # 自己調的比較準：不再另外放大
            self.app.set_clim_override(self.k, (self.lo, self.hi, self.gamma))
            txt = str(self.info.cget("text") or "")
            self.info.configure(text=txt.replace("目前用參數區的色階範圍", "目前用這裡的設定"))

    def close(self):
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        self.win = None
        self.app._clim_dlg = None
