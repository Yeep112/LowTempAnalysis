"""「每個溫度量正、負兩張 2D」小視窗（v2.169.0，使用者 2026-12-27 同意）：填幾個溫度，一次排好一整串。

每個溫度兩個 2D：電流 0 → +最大、0 → −最大，磁場（慢軸）兩張都從同一邊掃（sweep.pair_specs）。其他設定照 2D 表單。
**軟體不控制冷凍機的溫度**：輪到下一個溫度時由使用者去設，引擎看 Fridge log 的 CH9，到了、穩定了才開始量；等太久就停在那裡，不在錯的溫度量。
量完在分析頁用「描出隨磁場變的 Ic」：正負自動配對，按「每個溫度都疊上來」。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from . import look as LK
from . import sweep as SW


class PairDialog:
    """panel：2D 的 SweepPanel（表單、加到排隊都用它的）。"""
    KEEP = "pair_dialog"                                       # 上次填的（溫度、差幾 %、最多等幾小時、從哪一個開始）

    def __init__(self, panel):
        from .sweep_ui import _num, _nums
        self._num, self._nums = _num, _nums
        self.panel, self.con = panel, panel.con
        self.specs_ = []
        w = self.win = tk.Toplevel(panel.frame)
        w.title("每個溫度量正、負兩張")
        w.transient(panel.frame.winfo_toplevel())
        w.columnconfigure(1, weight=1)
        w.rowconfigure(8, weight=1)
        old = dict(panel._pref(self.KEEP) or {})
        try:
            top, n = SW.one_side(panel.spec())
        except (ValueError, KeyError):
            top, n = 1e-6, 51
        from .gui import fmt_si
        unit = (panel.outputs.get(panel.swp.get()) or {}).get("unit", "A")
        self.head = ttk.Label(w, padding=(10, 8), justify="left", wraplength=460,
                              text="每個溫度排兩個 2D：電流 0 → ＋最大、0 → −最大，磁場都從同一邊掃，才能疊起來比；其他設定照 2D 表單。\n"
                                   "軟體不會動冷凍機的溫度：你去設，樣品（CH9）到了、穩定了就自己開始量；等太久就停在那裡，不會在錯的溫度量。")
        self.head.grid(row=0, column=0, columnspan=3, sticky="ew")
        self.ent = {}

        def field(row, key, text, value, tail=""):
            ttk.Label(w, text=text).grid(row=row, column=0, sticky="w", padx=(10, 6), pady=2)
            e = ttk.Entry(w, width=14)
            e.insert(0, value)
            e.grid(row=row, column=1, columnspan=1 if tail is not None else 2, sticky="ew", pady=2, padx=(0, 0 if tail is not None else 10))
            if tail is not None:
                ttk.Label(w, text=tail, foreground=LK.c("muted")).grid(row=row, column=2, sticky="w", padx=(6, 10))
            e.bind("<KeyRelease>", lambda ev: self.refresh(), add="+")
            self.ent[key] = e
        field(1, "temps", "溫度（K，逗號分開）", str(old.get("temps") or ""), None)          # 會打很多個：用整個寬
        field(2, "top", "電流掃到 ±", fmt_si(top, unit).replace(unit, "").replace(" ", ""), f"{unit}（可以寫 5u、200n）")
        field(3, "points", "每張幾點（電流）", str(n), "")
        field(4, "percent", "溫度差多少算到了", str(old.get("percent") or "1"), "%（最少 5 mK），最近 3 筆都要在裡面")
        field(5, "hours", "每個溫度最多等", str(old.get("hours") or "3"), "小時（到不了就停在那裡）")
        from . import notify as NT
        self.tell = tk.BooleanVar(value=NT.prefs()["temp"])
        ttk.Checkbutton(w, text="輪到下一個溫度時傳 Telegram 提醒我（只寫溫度和還有幾個，不寫樣品名稱）", variable=self.tell).grid(
            row=6, column=0, columnspan=3, sticky="w", padx=10, pady=(4, 0))
        self.junction = tk.BooleanVar(value=True)
        if self.con.mode == "sim":
            ttk.Checkbutton(w, text="模擬的樣品用超導接面（Ic 會隨磁場、溫度變；不勾是 1 kΩ 電阻，看不到 Ic）", variable=self.junction).grid(
                row=7, column=0, columnspan=3, sticky="w", padx=10)
        rows = ttk.Frame(w, padding=(10, 8, 10, 0))
        rows.grid(row=8, column=0, columnspan=3, sticky="nsew")
        self.box = tk.Listbox(rows, height=8, width=58, activestyle="none", bg=LK.c("field"), fg=LK.c("text"), highlightthickness=1, relief="flat",
                              highlightbackground=LK.c("border"), selectbackground=LK.c("soft"), selectforeground=LK.c("text"))
        sb = ttk.Scrollbar(rows, orient="vertical", command=self.box.yview)
        sb.pack(side="right", fill="y")
        self.box.pack(side="left", fill="both", expand=True)
        self.box.configure(yscrollcommand=sb.set)
        bar = ttk.Frame(w, padding=10)
        bar.grid(row=9, column=0, columnspan=3, sticky="ew")
        bar.columnconfigure(0, weight=1)
        self.msg = ttk.Label(bar, text="", wraplength=280, justify="left")
        self.msg.grid(row=0, column=0, sticky="ew")
        self.btn = ttk.Button(bar, style="Accent.TButton", text="＋ 加到排隊", command=self.apply)
        self.btn.grid(row=0, column=1, padx=(8, 0))
        ttk.Button(bar, style="Ghost.TButton", text="取消", command=w.destroy).grid(row=0, column=2, padx=(6, 0))
        w.bind("<Escape>", lambda e: w.destroy())
        self.ent["temps"].focus_set()
        self.refresh()
        w.update_idletasks()
        self._wrap(w.winfo_reqwidth())
        w.bind("<Configure>", lambda e: self._wrap(e.width) if e.widget is w else None, add="+")
        w.update_idletasks()
        tall = min(w.winfo_reqheight(), int(w.winfo_screenheight() * 0.85))      # 小螢幕、放大 150 %：清單變矮，按鈕照樣看得到
        w.minsize(w.winfo_reqwidth(), tall)
        w.geometry(f"{w.winfo_reqwidth()}x{tall}")

    def _wrap(self, width):
        """文字照視窗的寬度換行（說明用整個寬、下面的訊息讓出按鈕的位置）。"""
        for lab, room in ((self.head, 24), (self.msg, 40 + self.btn.master.winfo_reqwidth() - self.msg.winfo_reqwidth())):
            want = max(200, int(width) - room)
            if abs(int(str(lab.cget("wraplength") or 0)) - want) > 2:
                lab.configure(wraplength=want)

    def specs(self):
        """照填的 → 一串 spec；填錯丟 ValueError（SpecError 也是）。"""
        def num(key, what):
            try:
                return self._num(self.ent[key].get())
            except ValueError:
                raise ValueError(f"「{what}」不是數字：{self.ent[key].get()}")
        try:
            temps = self._nums(self.ent["temps"].get())
        except ValueError as e:
            raise ValueError(f"溫度不是數字：{e}")
        return SW.pair_specs(self.panel.spec(), temps, top=num("top", "電流掃到 ±"), points=int(num("points", "每張幾點")),
                             percent=num("percent", "溫度差多少算到了"), most=3600.0 * num("hours", "每個溫度最多等"))

    def refresh(self):
        """下面的清單、總共多久：打字就更新（只算、不碰儀器）。"""
        self.box.delete(0, "end")
        try:
            self.specs_ = self.specs()
            cfg = {"outputs": self.panel.limits}
            secs = []
            for sp in self.specs_:
                ss = SW.setpoints(sp["slow_start"], sp["slow_stop"], sp["slow_points"])
                fs = SW.setpoints(sp["start"], sp["stop"], sp["points"])
                secs.append(SW.estimate2d(cfg, sp, ss, fs))
        except (ValueError, KeyError, TypeError) as e:
            self.specs_ = []
            blank = not self.ent["temps"].get().strip()
            self.msg.configure(text="先填要量哪幾個溫度，例如 1.6, 2, 2.4（照這個順序量）" if blank else f"✗ {e}", foreground=LK.c("muted" if blank else "error"))
            self.btn.state(["disabled"])
            return []
        from .gui import fmt_si
        for k, (sp, s) in enumerate(zip(self.specs_, secs), 1):
            u = (self.panel.outputs.get(sp["sweep"]) or {}).get("unit", "")
            self.box.insert("end", f"{k}. {sp['wait_T']:.6g} K（± {sp['wait_tol'] * 1e3:.3g} mK）　{sp['sweep']} 0 → {fmt_si(sp['stop'], u)}　"
                                   f"{sp['slow_points']} × {sp['points']} 點，約 {SW.fmt_seconds(s)}")
        self.msg.configure(text=f"{len(self.specs_) // 2} 個溫度、{len(self.specs_)} 張，量測約 {SW.fmt_seconds(sum(secs))}（不含等溫度）", foreground=LK.c("text"))
        self.btn.state(["!disabled"])
        return self.specs_

    def apply(self):
        """排進去（引擎會再檢查每一個上限）；一個排不進去就停在那裡，前面的留著。"""
        got = self.refresh()
        if not got:
            return 0
        from . import notify as NT
        if bool(self.tell.get()) != NT.prefs()["temp"]:
            NT.set_pref("temp", bool(self.tell.get()))
        self.panel._set_pref(self.KEEP, {k: self.ent[k].get().strip() for k in ("temps", "percent", "hours")})
        if self.con.mode == "sim":
            self.con._call("sim_sample", kind="junction" if self.junction.get() else "load")
        n = self.panel.add_to_queue(specs=got)
        if n == len(got):
            self.con.say(f"每個溫度兩張：排了 {n // 2} 個溫度。按「▶ 開始排隊」，照著把冷凍機設到要的溫度就好"
                         + ("（模擬：溫度會自己變）" if self.con.mode == "sim" else ""))
            self.win.destroy()
            self.panel.show_queue()
        else:
            self.msg.configure(text=f"只排了 {n} / {len(got)} 個，看控制台下面的訊息", foreground=LK.c("error"))
        return n
