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
    app.status(f"{who}：" + ("回到自動判斷" if value is None else "照你設定的") + "，會記住（Ctrl+Z 復原）", "ok")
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
