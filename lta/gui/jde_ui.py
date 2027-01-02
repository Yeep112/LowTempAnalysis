"""「JDE 量測進度」小視窗（v2.224.0）：每個溫度去哪個磁場、方波、IV 量到哪，點一下就打開；沒有量的寫下一步量什麼、notebook 的 DO 是多少。
有正、負輪流量的 Ic(B)（或分開掃的兩張 2D，只能參考）的溫度：「判斷去哪裡量」→ 磁場中心、哪兩個磁場、多少電流，和每個數字的物理意義（analysis2d/where.py）。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from ..core import jdeplan as JP
from . import theme as T
from .widgets import ScrollFrame, Tooltip, fit_scroll_dialog

MOST = 40                                                  # 最多列幾組（最近的）
HOW = ("一個溫度：先決定去哪個磁場（沿著磁場走，+I、−I 輪流量 I_c）→ 正、負磁場各一筆方波、各一組 IV。有電阻的那一邊跟著磁場對調，才說得上是超導二極體效應。\n"
       "怎麼量：🔬 量測 → 1D →「方波…」→「存成 notebook…」，在量測電腦先跑你的初始化，再跑那一格；每次跑完它會寫下一次 DO 要改成多少。")


def show(app, runs, what):
    """選這幾筆、開那一頁。"""
    from ..analysis1d import jde_iv as J, scan_b as SB, switch_pm as SP
    from ..analysis2d import diode as D
    from .guide import goto_feature
    app.select_run_ids(list(runs))
    goto_feature(app, {"square": SP.NAME, "iv": J.NAME, "map": D.NAME, "scan": SB.NAME}[what])


def judge(app, runs, done):
    """背景判斷去哪個磁場（analysis2d/where.judge），好了在主執行緒叫 done(結果)；資料在這裡先讀。"""
    from ..analysis2d import where as WH
    from ..core.registry import Item

    def work():
        try:
            return WH.judge(items)
        except Exception as e:                              # 描不到線、資料不完整：照實說，不要整個沒反應
            return {"lines": [f"✗ 判斷不了：{str(e) or type(e).__name__}"], "at": None, "code": ""}
    items = [Item(app._get_ds(r), f"run {r}", f"C{k}", steps=[]) for k, r in enumerate(runs)]
    app.submit(work, done)


def open_progress(app):
    """→ 視窗（自我測試用：.lta_rows = [(那一組, {按鈕的名字: 按鈕})…]）。"""
    from ..core.runfilter import run_span
    win = tk.Toplevel(app.root)
    win.title("JDE 量測進度")
    win.configure(bg=T.CARD)
    win.transient(app.root)
    pad = T.px(14)
    bar = tk.Frame(win, bg=T.CARD)
    bar.pack(side="bottom", fill="x", padx=pad, pady=(T.px(6), pad))
    sf = ScrollFrame(win, bg=T.CARD)
    sf.pack(fill="both", expand=True)
    body = sf.body
    tk.Label(body, text=HOW, bg=T.CARD, fg=T.NOTE, font=T.font(9), justify="left", anchor="w", wraplength=T.px(560)).pack(fill="x", padx=pad, pady=(pad, T.px(4)))
    win.lta_physics = physics_row(body, ("看掃場 2D 判斷去哪裡量", "JDE 量測進度"), pad)
    rows, win.lta_rows = JP.progress(getattr(app, "all_runs", None) or []), []

    def go(runs, what, mean=False):
        show(app, runs, what)
        if mean:
            app.set_params({"jde_avg": True})
        app.root.lift()

    def ask(row, button, said, box):
        button.state(["disabled"])
        said.configure(text="正在看…", fg=T.NOTE)
        said.grid(row=4, column=0, columnspan=4, sticky="ew", padx=T.px(10), pady=(T.px(4), 0))

        def done(q):
            if not said.winfo_exists():                     # 算好之前就關掉了
                return
            button.state(["!disabled"])
            said.configure(text="\n".join(q["lines"]), fg=T.TEXT)
            row["judged"] = q
            row["next"].configure(text=JP.after(row, q))
            if q.get("code") and "copy" not in row:
                from ..core import wave as WV
                row["copy"] = b = ttk.Button(box, style="Accent.TButton", text="複製給方波 notebook", command=lambda: app.copy_text(row["judged"]["code"], WV.COPIED))
                b.grid(row=5, column=0, columnspan=4, sticky="w", padx=T.px(10), pady=(T.px(6), T.px(2)))      # 在判斷的下面：放右邊的話，字比較寬的電腦會超出視窗
                Tooltip(b, "溫度、兩個磁場、方波的電流寫成 notebook 的樣子，貼到「以下不用改」那一行上面；🔬 量測的「方波…」也貼得進去。I_MAX 要自己決定")
            win.after_idle(lambda: see(said))
        judge(app, [row["scan"]] if row["scan"] is not None else row["map"], done)

    def see(w):
        """判斷寫在看不到的地方：捲過去。"""
        if not w.winfo_exists():
            return
        win.update_idletasks()
        top, tall, view = w.winfo_rooty() - body.winfo_rooty(), body.winfo_height(), sf.canvas.winfo_height()
        at = sf.canvas.canvasy(0)
        if top + w.winfo_height() > at + view and tall > view:
            sf.canvas.yview_moveto(min(top + w.winfo_height() + T.px(80) - view, top - T.px(140)) / tall)

    for row in rows[:MOST]:
        box = tk.Frame(body, bg=T.CARD, highlightthickness=1, highlightbackground=T.BORDER)
        box.pack(fill="x", padx=pad, pady=(0, T.px(8)))
        box.columnconfigure(3, weight=1)
        gate = "、".join(f"{k} {v:g} V" for k, v in row["gate"])
        tk.Label(box, text=f"{row['T']:g} K", bg=T.CARD, fg=T.TEXT, font=T.font(11, "bold")).grid(row=0, column=0, sticky="w", padx=(T.px(10), T.px(8)), pady=(T.px(8), T.px(2)))
        tk.Label(box, text="　".join(t for t in (row["pins"], gate) if t), bg=T.CARD, fg=T.NOTE, font=T.font(9)).grid(row=0, column=1, columnspan=3, sticky="w", pady=(T.px(8), T.px(2)))
        buttons = {}
        tk.Label(box, text="去哪個磁場", bg=T.CARD, fg=T.TEXT, font=T.font(9)).grid(row=1, column=0, sticky="w", padx=(T.px(10), T.px(8)), pady=T.px(2))
        said = tk.Label(box, text="", bg=T.CARD, fg=T.TEXT, font=T.font(9), justify="left", anchor="w", wraplength=T.px(520))
        if row["map"] or row["scan"] is not None:
            if row["scan"] is not None:
                b = ttk.Button(box, style="Ghost.TButton", text=f"✓ 輪流量　run {row['scan']}", command=lambda r=row["scan"]: go([r], "scan"))
                Tooltip(b, "每個磁場 +I、−I 輪流量的 I_c（notebook 的 DO = 8）：打開「I_c± 對磁場」")
            else:
                b = ttk.Button(box, style="Ghost.TButton", text=("✓ 輪流量的 2D　" if row["turns"] else "✓ 2D　" if len(row["map"]) == 1 else "2D（參考）　") + f"{run_span(row['map'], most=1).split('（')[0]}", command=lambda runs=row["map"], turns=row["turns"]: go(runs, "map", turns and len(runs) > 2))
                Tooltip(b, f"同一次掃：每個磁場 +I、−I 輪流量，存成 {len(row['map'])} 筆。全部選起來，打開「二極體效應 JDE」並平均成一條" if row["turns"] else "每個磁場正、負電流都掃的一張：打開「二極體效應 JDE」" if len(row["map"]) == 1 else "+I、−I 分開掃的兩張：打開「二極體效應 JDE」。兩張的磁通狀態可能不一樣，差多少只能參考；notebook 的 DO = 8 每個磁場輪流量才準")
            b2 = ttk.Button(box, style="Ghost.TButton", text="判斷去哪裡量")
            b2.configure(command=lambda row=row, b=b2, said=said, box=box: ask(row, b, said, box))
            Tooltip(b2, "看量到的 I⁺、I⁻：磁場中心在哪、去哪兩個磁場、方波灌多少電流，每個數字是什麼意思。看不出正、負的差就說先不用量。只在這台電腦上算")
            b2.grid(row=1, column=2, sticky="w", padx=(0, T.px(10)), pady=T.px(2))
            buttons["judge"] = b2
        else:
            b = tk.Label(box, text="□ 還沒有（DO = 8）", bg=T.CARD, fg=T.MUTED, font=T.font(9))
        b.grid(row=1, column=1, sticky="w", padx=(0, T.px(10)), pady=T.px(2))
        buttons["map"] = b
        for r, s in enumerate("+-", 2):
            tk.Label(box, text=JP.WORD[s], bg=T.CARD, fg=T.TEXT, font=T.font(9)).grid(row=r, column=0, sticky="w", padx=(T.px(10), T.px(8)), pady=T.px(2))
            for c, k in enumerate(("square", "iv"), 1):
                runs, B = row[s][k], row[s]["B"][k]
                if runs:
                    b = ttk.Button(box, style="Ghost.TButton", text=f"✓ {JP.WORD[k]}　{run_span(runs, most=1).split('（')[0]}", command=lambda runs=runs, k=k: go(runs, k))
                    Tooltip(b, f"{1e3 * B:g} mT。按一下：選這{'一筆' if len(runs) == 1 else '幾筆'}，打開「{'±I 輪流切換' if k == 'square' else '超導二極體的 IV'}」")
                else:
                    b = tk.Label(box, text=f"□ {JP.WORD[k]}　還沒量", bg=T.CARD, fg=T.MUTED, font=T.font(9))
                b.grid(row=r, column=c, sticky="w", padx=(0, T.px(10)), pady=T.px(2))
                buttons[s + k] = b
        row["next"] = tk.Label(box, text=JP.say(row), bg=T.CARD, fg=T.TEXT if JP.todo(row) else T.NOTE, font=T.font(9), justify="left", anchor="w", wraplength=T.px(520))
        row["next"].grid(
            row=6, column=0, columnspan=4, sticky="ew", padx=T.px(10), pady=(T.px(4), T.px(8)))
        win.lta_rows.append((row, buttons))
    if not rows:
        tk.Label(body, text="這個資料庫裡還沒有正、負輪流量的 Ic(B)、成對的掃場 2D、方波，也沒有磁場下正、負電流都量了的 IV。\n描述裡要有溫度、磁場（T_2K、By_0.5mT）才認得出來。", bg=T.CARD, fg=T.TEXT, font=T.font(10), justify="left").pack(anchor="w", padx=pad, pady=pad)
    elif len(rows) > MOST:
        tk.Label(body, text=f"只列最近的 {MOST} 組，還有 {len(rows) - MOST} 組。", bg=T.CARD, fg=T.NOTE, font=T.font(9)).pack(anchor="w", padx=pad)
    first = rows[0]["pins"] if rows else ""
    same = [r for r in rows if r["pins"] == first and r["gate"] == rows[0]["gate"]] if rows else []
    every = sorted({x for r in same for s in "+-" for x in r[s]["iv"]})
    ttk.Button(bar, style="Ghost.TButton", text="關閉", command=win.destroy).pack(side="right")
    if len({r["T"] for r in same if r["+"]["iv"] or r["-"]["iv"]}) > 1:
        win.lta_all = ttk.Button(bar, style="Accent.TButton", text="每個溫度的 IV 一起看", command=lambda: go(every, "iv"))
        win.lta_all.pack(side="right", padx=(0, T.px(8)))
        Tooltip(win.lta_all, f"{first or '這個樣品'}：I_c±、I_r±、效率對溫度")
    def scan():
        from .scan_nb_ui import open_window
        return open_window(app)
    win.lta_scan = ttk.Button(bar, style="Ghost.TButton", text="掃場 notebook…", command=scan)      # v2.225.0：換溫度第一件事就是掃場
    win.lta_scan.pack(side="left")
    Tooltip(win.lta_scan, "掃場 2D 的 notebook：+I、−I 每個磁場輪流掃，I_c 和每一個 peak 附近自動量細；選著一筆 2D 就照它先填好")
    win.bind("<Escape>", lambda e: win.destroy())
    win.lta_scroll = sf

    def place(w, h):                                        # 主視窗中間
        return app.root.winfo_rootx() + (app.root.winfo_width() - w) // 2, app.root.winfo_rooty() + (app.root.winfo_height() - h) // 3
    fit_scroll_dialog(win, sf, bottom=bar, place=place)
    return win


def physics_row(parent, names, pad):
    """「⚛ 物理 ▸」那一列：點整列打開，寫怎麼量、看到什麼 → 可能是什麼、最常見的誤認（physics.TOOLS）；再點一下收起來。→ (那一列, 內容)。"""
    from .. import physics as PHY
    head = tk.Label(parent, text="⚛ 物理 ▸　這些數字是什麼意思、最常見的誤認", bg=T.CARD, fg=T.ACCENTS["1D"]["text"], font=T.font(9, "bold"), cursor="hand2", anchor="w")
    head.pack(fill="x", padx=pad, pady=(0, T.px(8)))
    text = tk.Label(parent, text="\n\n".join(f"【{n}】\n{PHY.text(n)}" for n in names), bg=T.CHIP, fg=T.TEXT, font=T.font(9), justify="left", anchor="w", wraplength=T.px(540), padx=T.px(10), pady=T.px(8))

    def flip(_e=None):
        on = not text.winfo_ismapped()
        head.configure(text=head.cget("text").replace("▸" if on else "▾", "▾" if on else "▸", 1))
        text.pack(fill="x", padx=pad, pady=(0, T.px(8)), after=head) if on else text.pack_forget()
    for w in (head, text):                                  # 點標題那一列、打開的那一塊都可以收
        w.bind("<Button-1>", flip)
    return head, text
