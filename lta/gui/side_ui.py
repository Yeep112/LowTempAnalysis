"""「✎ 判斷錯了…」（v2.162.0，使用者 2026-12-26「當然誤判的時候 也要有功能讓我修改」）。

自動判斷（畫哪一邊、兩邊對不對稱）錯的時候，改這一筆（或現在疊在一起的這幾筆）：
每個資料庫自己記住、每個功能一起用、可以 Ctrl+Z；其他筆照樣自動判斷。內容存在 core/sides.FIX。
"""
from __future__ import annotations

import json
import tkinter as tk

from ..core import sides as SD
from ..core.quiet import swallowed as _swallowed


def _now():
    return json.dumps(SD.to_store(), sort_keys=True)


def restore(app, js):
    """Ctrl+Z／Ctrl+Y：換回那時候的更正。"""
    try:
        SD.load_store(json.loads(js or "{}"))
    except (ValueError, TypeError):
        _swallowed()


def change(app, what, run_ids, value):
    """改這幾筆的判斷；value = None：回到自動。回傳有沒有改。"""
    old = _now()
    SD.set_fix(what, run_ids, value)
    new = _now()
    if old == new:
        return False
    app._push_history([("__side__", "", "", old, new)])
    app._save_per_run()
    who = f"run {run_ids[0]}" if len(run_ids) == 1 else f"這 {len(run_ids)} 筆"
    said = ("同溫度的好幾趟：一趟一趟看" if value is None else "同溫度的好幾趟合成一筆：每個 2D 功能都用合好的那一筆，溫度飄掉的不放進去") if what == "mean" else f"{who}：" + ("回到自動判斷" if value is None else "照你設定的")
    app.status(said + "，會記住（Ctrl+Z 復原）", "ok")
    if app.tree.selection():
        app._schedule_plot(30)
    return True


def menu(app, run_ids, fast_sym="I"):
    ids = [int(r) for r in run_ids]
    who = f"run {ids[0]}" if len(ids) == 1 else f"選的這 {len(ids)} 筆"
    m = tk.Menu(app.root, tearoff=0)
    m._vars = []

    def group(what, title, rows):
        now = {SD.FIX[what].get(r) for r in ids}
        var = tk.StringVar(m, value=str(now.pop()) if len(now) == 1 else "?")
        m._vars.append(var)                              # 不留著的話勾勾會不見
        m.add_command(label=title, state="disabled")
        for text, value in rows:
            m.add_radiobutton(label="　" + text, variable=var, value=str(value), command=lambda v=value: change(app, what, ids, v))
    group("side", f"{who}：畫哪一邊", (("自動判斷", None), ("兩邊都畫", "both"), (f"只畫 {fast_sym} > 0（另一邊沒有變化）", "pos"),
                                 (f"只畫 {fast_sym} < 0（另一邊沒有變化）", "neg")))
    m.add_separator()
    group("sc", "有沒有超導轉變", (("自動判斷", None), ("有（照常找 Ic）", "yes"), ("沒有（不要給 Ic）", "no")))
    if len(ids) == 1:
        m.add_separator()
        group("sym", "兩邊對不對稱", (("自動判斷", None), ("對稱", "same"), ("不對稱", "diff"), ("不要寫這句", "none")))
    return m


def popup(app, run_ids, fast_sym="I"):
    m = menu(app, run_ids, fast_sym)
    try:
        m.tk_popup(*app.root.winfo_pointerxy())
    finally:
        try:
            m.grab_release()
        except tk.TclError:
            _swallowed()
    return m


# ---------------------------------------------------------------- v2.163.0：改過判斷的是哪幾筆
NAMES = {"pos": "只畫 I > 0", "neg": "只畫 I < 0", "both": "兩邊都畫", "same": "兩邊對稱", "diff": "兩邊不對稱", "none": "不寫對不對稱",
         "yes": "有超導轉變", "no": "沒有超導轉變", "apart": "不要接成一張"}


def fixed_runs():
    return sorted(set().union(*(d for k, d in SD.FIX.items() if k != "mean")))      # mean 是整個資料庫的開關，不是哪一筆


def describe(run_id):
    """這一筆改過什麼（沒改過 = ""）。"""
    return "、".join(NAMES[v] for v in (d.get(int(run_id)) for d in SD.FIX.values()) if v)


def clear(app, run_ids):
    """這幾筆全部回到自動判斷（一次 Ctrl+Z 就回來）。回傳幾筆。"""
    ids = [int(r) for r in run_ids if describe(r)]
    old = _now()
    for what in SD.FIX:
        SD.set_fix(what, ids, None)
    if ids:
        app._push_history([("__side__", "", "", old, _now())])
        app._save_per_run()
        app.status(f"{len(ids)} 筆回到自動判斷（Ctrl+Z 復原）", "ok")
        if app.tree.selection():
            app._schedule_plot(30)
    return len(ids)


def select(app):
    """在清單選出改過判斷的（被篩選藏起來的不算）。回傳選了幾筆。"""
    ids = fixed_runs()
    shown = [str(r) for r in ids if app.tree.exists(str(r))]
    if shown:
        app.tree.selection_set(shown)
        app.tree.see(shown[0])
    app.status(f"改過判斷的有 {len(ids)} 筆" + (f"，清單上看得到 {len(shown)} 筆（其他的在別的圖種類，或被篩選藏起來）" if len(shown) < len(ids) else "，已選起來"), "info")
    return len(shown)


def add_run_menu(app, m, ids):
    """run 清單右鍵：有改過的才多這一項。"""
    every = fixed_runs()
    if not every:
        return None
    mine = [r for r in ids if describe(r)]
    sub = tk.Menu(m, tearoff=0)
    sub.add_command(label="在清單選出來", command=lambda: select(app))
    if mine:
        sub.add_command(label=f"選的這 {len(mine)} 筆回到自動判斷", command=lambda: clear(app, mine))
    sub.add_command(label=f"全部 {len(every)} 筆回到自動判斷", command=lambda: clear(app, every))
    m.add_cascade(label=f"✎ 改過判斷的（{len(every)} 筆）", menu=sub)
    return sub
