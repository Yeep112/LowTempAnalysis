"""range／gain 小視窗（v0.2.0）：每一項一個下拉選單（1、2、5 × 10ⁿ），也可以自己打（2e-6、2u、1k 都可以）。

按「套用」：檢查數字 → 不在平常範圍的先問 → 提醒「儀器上的開關也要撥到一樣」→ 交給 apply(新的 dict)。
apply 回傳 (成功?, 訊息)；控制台用它送給引擎並存進設定檔。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from . import look as LK
from . import ranges as R


class RangesDialog:
    def __init__(self, master, current, apply, ask=None, names=None):
        self.apply_fn = apply
        self.ask = ask or (lambda title, msg: messagebox.askyesno(title, msg, parent=self.win))
        self.current = dict(current or {})
        names = list(names or [])
        for k in R.ORDER:
            if k not in names:
                names.append(k)
        for k in self.current:
            if k not in names:
                names.append(k)
        self.names = names
        w = self.win = tk.Toplevel(master)
        w.title("range／gain")
        w.resizable(True, False)
        w.columnconfigure(1, weight=1)
        ttk.Label(w, text="要和儀器上的開關一樣（軟體只改換算，不會去撥開關）。下拉或自己打：2e-6、2u、1k。",
                  padding=(8, 6), wraplength=420, justify="left").grid(row=0, column=0, columnspan=3, sticky="ew")
        self.boxes = {}
        for i, name in enumerate(names, start=1):
            spec = R.SPEC.get(name) or {}
            ttk.Label(w, text=spec.get("label", name)).grid(row=i, column=0, sticky="w", padx=(8, 4), pady=2)
            cb = ttk.Combobox(w, values=[R.fmt(v) for v in R.options_for(name)], width=12)
            cb.set(R.fmt(self.current.get(name)) if name in self.current else "")
            cb.grid(row=i, column=1, sticky="ew", pady=2)
            cb.bind("<FocusIn>", lambda e: e.widget.after_idle(lambda: e.widget.icursor("end")))
            ttk.Label(w, text=spec.get("unit", ""), foreground=LK.c("muted")).grid(row=i, column=2, sticky="w", padx=(4, 8))
            self.boxes[name] = cb
        bar = ttk.Frame(w, padding=8)
        bar.grid(row=len(names) + 1, column=0, columnspan=3, sticky="ew")
        self.msg = ttk.Label(bar, text="", foreground=LK.c("error"), wraplength=300, justify="left")
        self.msg.pack(side="left", fill="x", expand=True)
        ttk.Button(bar, style="Ghost.TButton", text="取消", command=w.destroy).pack(side="right")
        ttk.Button(bar, style="Ghost.TButton", text="套用", command=self.apply).pack(side="right", padx=(0, 6))

    def values(self):
        """{名稱: 數值}（空白的不算）；數字不對丟 RangeError。"""
        out = {}
        for name, cb in self.boxes.items():
            t = cb.get().strip()
            if t:
                out[name] = R.parse(t)
        return out

    def apply(self):
        try:
            new = self.values()
        except R.RangeError as e:
            self.msg.configure(text=str(e))
            return False
        changed = {k: v for k, v in new.items() if self.current.get(k) != v}
        if not changed:
            self.win.destroy()
            return True
        for k, v in changed.items():
            _v, warn = R.check(k, v)
            if warn and not self.ask("range／gain", warn):
                return False
        lines = [f"・{(R.SPEC.get(k) or {}).get('label', k)}：{R.fmt(self.current.get(k)) or '—'} → {R.fmt(v)}"
                 for k, v in changed.items()]
        notes = "\n".join(R.switch_note(k, v).split("\n")[0] for k, v in changed.items())
        if not self.ask("儀器上的開關也撥了嗎？", "\n".join(lines) + "\n\n" + notes +
                        "\n\n軟體只改換算，不會去撥開關；兩邊不一樣，數值會差很多倍。都撥好了嗎？"):
            return False
        ok, msg = self.apply_fn(changed)
        if ok:
            self.win.destroy()
            return True
        self.msg.configure(text=msg)
        return False
