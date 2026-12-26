"""⏱ 效能報告（v2.84.0，改進清單第 17 項）：這台電腦實際最慢的幾個動作（畫圖、換功能、開資料庫）和畫面卡住的時候，
不用開 AI 連線也看得到；「⧉ 複製」貼給 Claude 就知道要先優化哪裡。資料是 perflog 本來就記的（只記功能名稱、筆數、秒數）。"""
from __future__ import annotations

import time

import tkinter as tk
from tkinter import ttk

from . import theme as T
from .widgets import Tooltip

KIND = {"plot": "畫圖", "panel": "換功能（建參數區）", "open": "開資料庫", "open_db": "開資料庫", "stall": "畫面卡住", "startup": "開啟軟體",
        "batch": "批次", "export": "存圖"}


def what(r):
    """「畫圖：曲線（IV / VI）」；沒有名稱的只寫是什麼事（「開資料庫」）。"""
    kind = KIND.get(r["kind"], r["kind"])
    return f"{kind}：{r['name']}" if r["name"] and r["name"] != "—" else kind


def week_line(r):
    """一行：「畫圖：曲線（IV / VI）　中位數 0.12 s、最慢 0.50 s、40 次」。"""
    return (f"{what(r)}　中位數 {r['median_s']:.2f} s、"
            f"最慢 {r['max_s']:.2f} s、{r['count']} 次")


def week_summary(app, n=5):
    """⚙ 設定「效能」那一節的幾行字（最近一週最慢的 n 件事）；沒有紀錄回說明。"""
    from . import perflog as PLG
    try:
        wk, stalls = PLG.week_top(app.perf.load(), n=n)
    except Exception:
        wk, stalls = [], 0
    if not wk:
        return "最近 7 天還沒有效能紀錄（用一陣子就會有）。"
    lines = [f"{k + 1}. {week_line(r)}" for k, r in enumerate(wk)]
    lines.append(f"畫面卡住（> 0.45 秒沒反應）：{stalls} 次")
    return "\n".join(lines)


def report(app, top=3):
    """(最慢的幾項 [(說明, 中位數秒, 最慢秒, 次數)], 卡住幾次, 文字)。"""
    from . import perflog as PLG
    try:
        ent = app.perf.load()
    except Exception:
        ent = []
    s = PLG.summarize(ent, only_slow=True)            # v2.104.0：不算背景預先算的、第一次開資料庫（含選檔時間）
    rows = [(what(r), r["median_s"], r["max_s"], r["count"])
            for r in s["slowest"]]
    stalls = s["stalls"]
    lines = [f"LowTempAnalysis 效能報告（{time.strftime('%Y-%m-%d %H:%M')}，{s['total_entries']} 筆紀錄）", "",
             f"最慢的 {top} 個動作（中位數 / 最慢 / 次數）："]
    lines += [f"{k + 1}. {n}　{m:.2f} s / {x:.2f} s / {c} 次" for k, (n, m, x, c) in enumerate(rows[:top])]
    wk, wk_stalls = PLG.week_top(ent)
    if wk:
        lines += ["", f"最近 7 天最慢的 {len(wk)} 件事（卡住 {wk_stalls} 次）："]
        lines += [f"{k + 1}. {week_line(r)}" for k, r in enumerate(wk)]
    steps = PLG.startup_breakdown(ent)
    if steps:
        lines += ["", "開啟軟體每一步（最近 5 次的中位數）：" + "、".join(f"{k} {v:.2f} s" for k, v in steps.items())]
    if stalls:
        lines += ["", f"畫面卡住 {len(stalls)} 次，最久的："]
        lines += [f"・{float(e.get('s', 0)):.2f} s　{e.get('during') or e.get('what') or e.get('action') or ''}"
                  + (f"　停在：{e['where']}" if e.get("where") else "") for e in stalls[:5]]
    from ..core import quiet as _Q                    # v2.117.0：這次開軟體到現在，程式選擇忽略的錯誤
    lines += ["", _Q.summary_text(5)]
    return rows, len(stalls), "\n".join(lines)


def open_window(app):
    rows, n_stall, text = report(app, top=10)
    win = tk.Toplevel(app.root)
    win.title("⏱ 效能報告")
    win.configure(bg=T.CARD)
    pad = T.px(10)
    tk.Label(win, text="這台電腦實際最慢的動作（照「中位數 × 次數」排）。複製下來貼給 Claude，就知道要先優化哪裡。",
             bg=T.CARD, fg=T.MUTED, font=T.font(9), wraplength=T.px(560), justify="left").pack(anchor="w", padx=pad,
                                                                                            pady=(pad, 4))
    tree = ttk.Treeview(win, columns=("what", "med", "max", "n"), show="headings", height=12)
    for c, h, w in (("what", "動作", 300), ("med", "中位數 (s)", 80), ("max", "最慢 (s)", 80), ("n", "次數", 60)):
        tree.heading(c, text=h)
        tree.column(c, width=T.px(w), anchor="w" if c == "what" else "e")
    for n, m, x, c in rows[:30]:
        tree.insert("", "end", values=(n, f"{m:.2f}", f"{x:.2f}", c))
    tree.pack(fill="both", expand=True, padx=pad)
    tk.Label(win, text=f"畫面卡住（> 0.45 秒沒反應）：{n_stall} 次", bg=T.CARD, fg=T.WARNING if n_stall else T.FAINT,
             font=T.font(9)).pack(anchor="w", padx=pad, pady=(4, 0))
    bar = tk.Frame(win, bg=T.CARD)
    bar.pack(fill="x", padx=pad, pady=pad)

    def copy():
        app.root.clipboard_clear()
        app.root.clipboard_append(text)
        app.status("⧉ 效能報告複製好了：貼給 Claude（或寫在 issue 裡）", "ok")
    b = ttk.Button(bar, text="⧉ 複製報告", style="Small.TButton", command=copy)
    b.pack(side="left")
    Tooltip(b, "最慢的 3 項、卡住的紀錄，純文字")
    ttk.Button(bar, text="關閉", style="Small.TButton", command=win.destroy).pack(side="right")
    win._text, win._copy = text, copy
    return win
