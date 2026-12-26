"""🌡 冷凍機 log 視窗（v2.77.0）：選的幾筆量測時，冷凍機的溫度（或壓力）隨時間，量測的時段畫成色塊；
下面的表每筆一行：平均 ± 標準差、最低～最高、量測中漂了多少。讀檔在 core/fridgelog.py。

設定存在介面設定 gui_settings["fridge_log"] = {"folder": log 資料夾, "main": "6", "names": {"6": "MXC", …}}
（每台電腦自己設；不寫死在程式裡）。"""
from __future__ import annotations

import time
import tkinter as tk
from tkinter import ttk

import numpy as np

from . import theme as T
from .widgets import Tooltip
from ..core import fridgelog as FL

PAD_S = 600              # 圖的左右多看 10 分鐘


class FridgeWindow:
    def __init__(self, app, ids):
        self.app = app
        self.ids = [int(i) for i in ids or []]
        old = getattr(app, "_fridge_win", None)
        try:
            if old is not None and old.win.winfo_exists():
                old.win.destroy()
        except tk.TclError:
            pass
        app._fridge_win = self
        acc = T.ACCENTS[app.category]
        self.win = win = tk.Toplevel(app.root)
        win.title("🌡 冷凍機 log：量測時的溫度")
        win.configure(bg=T.CARD)
        try:
            win.transient(app.root)
        except tk.TclError:
            pass
        tk.Label(win, text="讀 BlueFors 的 log（每天一個資料夾，例如 24-12-17）：選的每一筆量測時冷凍機的溫度，"
                           "量測的時段畫成色塊；表格是平均 ± 標準差、量測中漂了多少。只讀檔案，不用網路。",
                 bg=T.CARD, fg=acc["text"], font=T.font(9), anchor="w", justify="left",
                 wraplength=T.px(820)).pack(fill="x", padx=10, pady=(8, 4))
        r1 = tk.Frame(win, bg=T.CARD)
        r1.pack(fill="x", padx=10)
        tk.Label(r1, text="log 資料夾", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(side="left")
        self.folder_var = tk.StringVar(value=app.fridge_cfg().get("folder", ""))
        e = ttk.Entry(r1, textvariable=self.folder_var, width=48)
        e.pack(side="left", padx=4, fill="x", expand=True)
        e.bind("<Return>", lambda ev: self.set_folder(self.folder_var.get()))
        ttk.Button(r1, text="選資料夾…", style="Small.TButton", command=self._browse).pack(side="left")
        r2 = tk.Frame(win, bg=T.CARD)
        r2.pack(fill="x", padx=10, pady=(4, 0))
        tk.Label(r2, text="看", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(side="left")
        self.ch_var = tk.StringVar()
        self.ch_box = ttk.Combobox(r2, textvariable=self.ch_var, state="readonly", width=16)
        self.ch_box.pack(side="left", padx=4)
        self.ch_box.bind("<<ComboboxSelected>>", lambda ev: self._on_channel())
        Tooltip(self.ch_box, "哪一個通道：MXC（混合室）、Still、4K…，或真空計的壓力 P1～P6；"
                             "選的溫度通道會變成清單下面那一行顯示的溫度")
        b = ttk.Button(r2, text="✎ 通道名稱", style="Small.TButton", command=self._rename)
        b.pack(side="left", padx=(4, 0))
        Tooltip(b, "每台冷凍機的通道不一樣：例如 CH6 = MXC、CH5 = Still（記在這台電腦）")
        self.msg = tk.Label(r2, text="", bg=T.CARD, fg=T.MUTED, font=T.font(9), anchor="w")
        self.msg.pack(side="left", padx=8, fill="x", expand=True)
        bar = tk.Frame(win, bg=T.CARD)
        bar.pack(side="bottom", fill="x", padx=10, pady=(4, 8))
        ttk.Button(bar, text="⧉ 複製表格", style="Small.TButton", command=self.copy_table).pack(side="left")
        ttk.Button(bar, text="關閉", style="Small.TButton", command=self.close).pack(side="right")
        cols = ("run", "desc", "mean", "range", "drift", "n")
        self.tree = ttk.Treeview(win, columns=cols, show="headings", height=5)
        for c, txt, w in (("run", "run", 50), ("desc", "描述裡的 T", 80), ("mean", "平均 ± 標準差", 160),
                          ("range", "最低～最高", 160), ("drift", "量測中漂", 90), ("n", "點數", 50)):
            self.tree.heading(c, text=txt)
            self.tree.column(c, width=T.px(w), stretch=c == "mean", anchor="w")
        self.tree.pack(side="bottom", fill="x", padx=10)
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
        self.fig = Figure(figsize=(7.5, 3.2), layout="constrained")
        self.canvas = FigureCanvasTkAgg(self.fig, master=win)
        self.canvas.get_tk_widget().pack(fill="both", expand=True, padx=10, pady=4)
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda ev: self.close())
        try:
            win.geometry(f"{T.px(880)}x{T.px(560)}")
        except tk.TclError:
            pass
        self._fill_channels()
        self.refresh()

    # ---- 設定
    def cfg(self):
        return self.app.fridge_cfg()

    def _save(self, **kw):
        from . import style as ST
        c = self.cfg()
        c.update(kw)
        self.app.gui_settings["fridge_log"] = c
        ST.save_settings(self.app.gui_settings)

    def names(self):
        return dict(FL.DEFAULT_NAMES, **(self.cfg().get("names") or {}))

    def set_folder(self, path):
        self._save(folder=str(path or "").strip())
        self.folder_var.set(self.cfg().get("folder", ""))
        self._fill_channels()
        self.refresh()
        self.app._show_desc()
        return self.cfg().get("folder")

    def _browse(self):
        from tkinter import filedialog
        p = filedialog.askdirectory(parent=self.win, title="BlueFors log 資料夾（裡面是 24-12-17 這種每天一個的資料夾）",
                                    initialdir=self.folder_var.get() or None)
        if p:
            self.set_folder(p)

    def _fill_channels(self):
        root = self.cfg().get("folder")
        nm = self.names()
        chs = FL.channels(root) if root else []
        vals = [f"CH{c} {nm.get(c, '')}".strip() for c in chs] + [f"壓力 P{k}" for k in range(1, 7)] if chs else []
        self.ch_box.configure(values=vals)
        main = str(self.cfg().get("main") or FL.DEFAULT_MAIN)
        pick = next((v for v in vals if v.split()[0] == f"CH{main}"), vals[0] if vals else "")
        self.ch_var.set(pick)

    def channel(self):
        v = self.ch_var.get()
        if v.startswith("壓力"):
            return "P", "CH" + v.split("P")[-1]
        if v.startswith("CH"):
            return "T", v.split()[0][2:]
        return "T", str(self.cfg().get("main") or FL.DEFAULT_MAIN)

    def _on_channel(self):
        kind, ch = self.channel()
        if kind == "T":
            self._save(main=ch)
            self.app._show_desc()
        self.refresh()

    def _rename(self):
        kind, ch = self.channel()
        if kind != "T":
            return
        from tkinter import simpledialog
        name = simpledialog.askstring("通道名稱", f"CH{ch} 是哪裡（例如 MXC、Still、4K）：",
                                      initialvalue=self.names().get(ch, ""), parent=self.win)
        if name is not None:
            names = dict(self.cfg().get("names") or {})
            names[ch] = name.strip()
            self._save(names=names)
            self._fill_channels()
            self.refresh()

    # ---- 圖、表
    def rows(self):
        """每一筆：(run, info, stats)；也給測試用。"""
        root = self.cfg().get("folder")
        kind, ch = self.channel()
        out = []
        for rid in self.ids:
            try:
                info = self.app.db.info(rid)
            except Exception:
                continue
            w = FL.run_window(info)
            s = None
            if w and root:
                t, v = FL.series(root, w[0], w[1], ch, kind)
                s = FL.stats(t, v)
            out.append((rid, info, s))
        return out

    def refresh(self):
        root = self.cfg().get("folder")
        kind, ch = self.channel()
        self.fig.clear()
        ax = self.fig.add_subplot(111)
        self.tree.delete(*self.tree.get_children())
        if not root:
            return self._blank("先選 log 資料夾（BlueFors 存 log 的地方，例如 C:\\BlueFors\\logs）")
        if not self.ids:
            return self._blank("先在清單選幾筆 run，再打開這個視窗")
        wins = [FL.run_window(self.app.db.info(r)) for r in self.ids]
        wins = [w for w in wins if w]
        if not wins:
            return self._blank("這幾筆 run 沒有記時間，對不到 log")
        t0, t1 = min(w[0] for w in wins) - PAD_S, max(w[1] for w in wins) + PAD_S
        t, v = FL.series(root, t0, t1, ch, kind)
        unit = "K" if kind == "T" else "mbar"
        n = 0
        if t.size:
            x = (t - t0) / 3600.0
            scale = 1e3 if kind == "T" and np.nanmax(v) < 1 else 1.0
            if scale == 1e3:
                unit = "mK"
            ax.plot(x, v * scale, lw=1, color=T.ACCENTS[self.app.category]["main"])
            if kind == "P":
                ax.set_yscale("log")
            n = int(t.size)
        cmap = __import__("matplotlib").colormaps["tab10"]
        for k, rid in enumerate(self.ids):
            w = FL.run_window(self.app.db.info(rid))
            if w:
                ax.axvspan((w[0] - t0) / 3600, (w[1] - t0) / 3600, color=cmap(k % 10), alpha=0.15)
                ax.text((w[0] - t0) / 3600, 1.0, f" {rid}", transform=ax.get_xaxis_transform(), fontsize=7,
                        va="top", color=cmap(k % 10))
        ax.set_xlabel(f"時間（小時，從 {time.strftime('%m/%d %H:%M', time.localtime(t0))} 起）")
        nm = self.names().get(ch, f"CH{ch}") if kind == "T" else ch
        ax.set_ylabel(f"{nm} ({unit})")
        ax.grid(True, alpha=0.4)
        for rid, info, s in self.rows():
            if s is None:
                vals = (rid, f"{info.T_K:g} K" if info.T_K is not None else "", "（這段時間沒有 log）", "", "", 0)
            elif kind == "T":
                vals = (rid, f"{info.T_K:g} K" if info.T_K is not None else "", f"{FL.fmt_T(s['mean'])} ± {FL.fmt_T(s['std'])}",
                        f"{FL.fmt_T(s['min'])} ～ {FL.fmt_T(s['max'])}", FL.fmt_T(s["drift"]), s["n"])
            else:
                vals = (rid, "", f"{s['mean']:.3g} ± {s['std']:.2g} mbar", f"{s['min']:.3g} ～ {s['max']:.3g}",
                        f"{s['drift']:.2g}", s["n"])
            self.tree.insert("", "end", iid=str(rid), values=vals)
        self.msg.configure(text=f"{len(self.ids)} 筆、log {n} 點" if n else "這段時間的 log 找不到（資料夾、日期對嗎？）")
        self._draw()
        return n

    def _blank(self, why):
        """沒有東西可以畫：圖的地方寫為什麼（以前是一張 0～1 的空座標軸，看起來像壞掉）。"""
        self.msg.configure(text=why)
        self.fig.clear()
        self.fig.text(0.5, 0.5, why, ha="center", va="center", fontsize=10, color=T.PLOT_DARK["label"] if T.DARK and "label" in T.PLOT_DARK else "#6b7280")
        self._draw()
        return 0

    def _draw(self):
        try:
            self.canvas.draw_idle()
        except tk.TclError:
            pass

    def copy_table(self):
        lines = ["\t".join(self.tree.heading(c, "text") for c in self.tree["columns"])]
        for iid in self.tree.get_children():
            lines.append("\t".join(str(x) for x in self.tree.item(iid, "values")))
        self.app.copy_text("\n".join(lines), "已複製冷凍機溫度表")

    def close(self):
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        if getattr(self.app, "_fridge_win", None) is self:
            self.app._fridge_win = None
