"""🧪 樣品總覽（v2.82.0，改進清單第 6 項）：同一個樣品的 Magic Tool 製程紀錄、共用的標籤、這個資料庫的 run、
分析筆記放在同一個視窗；「在 Magic Tool 打開」直接跳到 Magic Tool 的那個樣品（yeepmsg，Magic Tool 那邊也有「在 LowTempAnalysis 打開」）。
只讀，不改 Magic Tool 的紀錄。"""
from __future__ import annotations

import os

import tkinter as tk
from tkinter import ttk

from . import theme as T
from .widgets import Tooltip, ScrollFrame


def overview(app):
    """[(區塊標題, [行…])]：介面和測試共用。"""
    from ..core import fabinfo as FI
    out = []
    sample = app.current_sample() or "（檔名看不出樣品編號）"
    rec = app.fab_record()
    head = [f"樣品：{sample}"]
    if app.db is not None:
        head.append(f"資料庫：{os.path.basename(getattr(app.db, 'path', '') or '')}")
    out.append(("樣品", head))
    if rec:
        lines = [FI.summary(rec)]
        st = FI.stack(rec)
        if st:
            lines.append("堆疊（由下往上）：" + " / ".join(f"{m} {t:g} nm" if t else m for m, t in st))
        top = FI.top_hbn_nm(rec)
        if top:
            lines.append(f"頂部 hBN：{top:g} nm（「▾ 工具 → ⚡ 閘極換算」可以一鍵帶入）")
        ms = FI.metals(rec)
        if ms:
            lines.append("電極：" + "、".join(ms))
        res = rec.get("results") or {}
        if res.get("tc_k"):
            lines.append(f"T_c（Magic Tool 記的）：{res['tc_k']} K")
        if res.get("r_ohm"):
            lines.append(f"低溫電阻（Magic Tool 記的）：{res['r_ohm']} Ω")
        steps = [s for s in rec.get("steps") or [] if isinstance(s, dict)]
        for s in steps[-8:]:
            lines.append(f"・{s.get('date') or ''} {s.get('kind') or ''}" + (f"　{s.get('notes')}" if s.get("notes") else ""))
        out.append(("製程（Magic Tool）", lines))
    else:
        out.append(("製程（Magic Tool）", ["找不到這個樣品的製程紀錄（Magic Tool 樣品頁的紀錄存在樣品資料夾的 <資料夾>.json；"
                                         "資料庫要放在樣品資料夾裡面，往上三層內找得到）"]))
    tags = app.sample_tags() if hasattr(app, "sample_tags") else []
    out.append(("標籤（和 Magic Tool 共用）", ["、".join(tags) if tags else "（還沒有：清單右鍵「🏷 標籤…」）"]))
    runs = list(app.all_runs or [])
    if runs:
        days = sorted({str(r.start)[:10] for r in runs if getattr(r, "start", "")})
        kinds = {}
        for r in runs:
            kinds[r.mode_short] = kinds.get(r.mode_short, 0) + 1
        Ts = sorted({r.T_K for r in runs if r.T_K is not None})
        lines = [f"{len(runs)} 筆，{days[0]} ～ {days[-1]}（{len(days)} 天）" if days else f"{len(runs)} 筆",
                 "量測：" + "、".join(f"{k} {v} 筆" for k, v in sorted(kinds.items(), key=lambda kv: -kv[1]))]
        if Ts:
            lines.append(f"溫度：{Ts[0]:g} ～ {Ts[-1]:g} K（{len(Ts)} 種）")
        cds = app._cooldowns() if hasattr(app, "_cooldowns") else []
        if cds:
            lines.append("降溫：" + "、".join(f"第 {n} 次 {a}～{b}" for n, a, b in cds[-4:]))
        bad = [r.run_id for r in runs if app.run_health(r)]
        if bad:
            lines.append(f"△ 可能有問題的：{len(bad)} 筆（清單上標 △）")
        out.append(("這個資料庫的 run", lines))
    notes = [n for n in (getattr(app, "_notes", None) or []) if isinstance(n, dict)]
    if notes:
        out.append(("分析筆記", [f"・{(n.get('title') or n.get('text') or '')[:60]}" for n in notes[-6:]]))
    return out


class SampleWindow:
    def __init__(self, app):
        self.app = app
        win = self.win = tk.Toplevel(app.root)
        win.title(f"🧪 樣品總覽：{app.current_sample() or ''}")
        win.configure(bg=T.CARD)
        win.geometry(f"{T.px(620)}x{T.px(520)}")
        try:
            win.transient(app.root)
        except tk.TclError:
            pass
        sf = ScrollFrame(win)
        sf.pack(fill="both", expand=True, padx=T.px(10), pady=(T.px(10), 0))
        self.body = sf.body
        bar = tk.Frame(win, bg=T.CARD)
        bar.pack(fill="x", padx=T.px(10), pady=T.px(10))
        b = ttk.Button(bar, text="📤 在 Magic Tool 打開這個樣品", style="Small.TButton",
                       command=app.send_sample_to_magictool)
        b.pack(side="left")
        Tooltip(b, "Magic Tool 打開（或切到它）時跳到這個樣品的製程頁（只傳樣品編號）")
        b = ttk.Button(bar, text="🏷 改樣品標籤", style="Small.TButton",
                       command=lambda: app.tag_dialog([int(i) for i in app.tree.selection()]))
        b.pack(side="left", padx=(6, 0))
        Tooltip(b, "和 Magic Tool 共用的樣品標籤")
        ttk.Button(bar, text="關閉", style="Small.TButton", command=win.destroy).pack(side="right")
        self.refresh()

    def refresh(self):
        for w in self.body.winfo_children():
            w.destroy()
        self.sections = overview(self.app)
        for title, lines in self.sections:
            tk.Label(self.body, text=title, bg=T.CARD, fg=T.ACCENTS[self.app.category]["text"],
                     font=T.font(10, "bold"), anchor="w").pack(fill="x", pady=(8, 2))
            for ln in lines:
                tk.Label(self.body, text=ln, bg=T.CARD, fg=T.TEXT, font=T.font(9), anchor="w", justify="left",
                         wraplength=T.px(560)).pack(fill="x")


def open_window(app):
    w = getattr(app, "_sample_win", None)
    try:
        if w is not None and w.win.winfo_exists():
            w.refresh()
            w.win.lift()
            return w
    except tk.TclError:
        pass
    app._sample_win = SampleWindow(app)
    return app._sample_win
