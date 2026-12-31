"""標題下面寫「現在在哪裡」：磁場 › 比較 ▾（v2.216.0，使用者 2026-12-31 傳來的介面技巧：Breadcrumbs）。

以前從 Ctrl+K、一鍵按鈕跳到一個功能，畫面上只有功能的名字，看不出它平常放在左欄的哪一組，下次還是找不到（左欄縮成圖示的時候更是）。
現在小字那一列最前面寫位置；點一下是同一組的其他功能，下面是別組的，直接換過去。
"""
from __future__ import annotations

import tkinter as tk

from . import theme as T
from .colors import legible
from .widgets import Tooltip
from ..core.quiet import swallowed as _swallowed

KINDS = {"1D": "1D 曲線", "2D:field": "磁場", "2D:gate": "閘極", "2D:dualgate": "雙閘極", "2D:none": "其他 2D", "2D:all": "2D"}


def short(group):
    """「比較（正負、溫度）」→「比較」。"""
    return str(group or "").partition("（")[0].strip()


def where(app):
    """(種類, 哪一組)；還沒有功能 → ("", "")。"""
    a = (getattr(app, "current", None) or {}).get(app.category)
    return (KINDS.get(app._current_kind(), app.category), short(a.group)) if a is not None else ("", "")


def build(app, parent):
    lab = app._crumb = tk.Label(parent, text="", bg=T.CARD, fg=T.MUTED, font=T.font(9), anchor="w", cursor="hand2", padx=0)
    lab._lta_plain = True
    lab.bind("<Button-1>", lambda e: popup(app))
    lab.bind("<Enter>", lambda e: lab.configure(fg=T.ACCENTS[app.category]["text"]))
    lab.bind("<Leave>", lambda e: lab.configure(fg=T.MUTED))
    Tooltip(lab, lambda: "這個功能放在左欄的哪裡：「{}」→「{}」那一組\n點一下：換成同一組的其他功能、別組的功能".format(*where(app)))
    back = app._day_back = tk.Label(parent, text="", bg=T.CARD, fg=T.ACCENTS[app.category]["text"], font=T.font(9, "bold"), anchor="w", cursor="hand2", padx=0)      # 從一天的小圖點進來的：一步回去（v2.218.0）
    back._lta_plain = True
    back.bind("<Button-1>", lambda e: app.tree.selection_set(()))
    Tooltip(back, "回到這幾天每一筆的小圖（和清單下面的「清除」一樣）")
    return lab


def refresh(app, on=True):
    """換了功能：位置跟著換。on=False（還沒有圖）：收起來。"""
    lab = getattr(app, "_crumb", None)
    if lab is None:
        return ""
    try:
        back, flt = app._day_back, app._date_filter
        say = ""
        if on and flt and not app._date_auto:
            from .dayrail import short_filter
            say = f"‹ {short_filter(flt)} 的小圖"
        back.configure(text=say, fg=legible(T.ACCENTS[app.category]["text"], T.CARD))
        if say and not back.winfo_manager():
            back.pack(side="left", padx=(0, T.px(10)), before=lab if lab.winfo_manager() else app.plot_sub)
        elif not say and back.winfo_manager():
            back.pack_forget()
        kind, group = where(app)
        text = f"{kind} › {group} ▾" if on and group else ""
        if str(lab.cget("text")) != text:
            lab.configure(text=text)
        if text and not lab.winfo_manager():
            lab.pack(side="left", padx=(0, T.px(8)), before=app.plot_sub)
        elif not text and lab.winfo_manager():
            lab.pack_forget()
        return text
    except tk.TclError:
        _swallowed()
        return ""


def groups(app):
    """[(組的名稱, [功能那一格…])]：和左欄同一份、同樣的順序；現在這一組排第一個。"""
    out = {}
    for d in app._feature_tiles():
        out.setdefault(d["group"], []).append(d)
    a = app.current.get(app.category)
    rows = [(short(g), v) for g, v in out.items()]
    now = short(a.group) if a is not None else ""
    return sorted(rows, key=lambda r: r[0] != now)


def menu(app):
    """選單（只建，不跳出來：自我測試用這個）。同一組的直接列，別組的一組一個子選單；灰的 = 不支援現在選的資料。"""
    m = tk.Menu(app.root, tearoff=0)

    def put(to, d):
        to.add_command(label=("✓ " if d["on"] else "　 ") + d["name"], command=lambda: go(app, d), foreground=T.FAINT if d["dim"] else T.TEXT)
    rows = groups(app)
    for d in rows[0][1] if rows else ():
        put(m, d)
    m._lta_subs = []
    for k, (name, tiles) in enumerate(rows[1:]):
        if not k:
            m.add_separator()
        sub = tk.Menu(m, tearoff=0)
        for d in tiles:
            put(sub, d)
        m._lta_subs.append(sub)
        m.add_cascade(label=f"{name}（{len(tiles)}）", menu=sub)
    return m


def go(app, d):
    """換到那一格的功能（合起來的卡片：上次選的那一種）。"""
    if d["on"]:
        return
    c = (getattr(app.features, "cards", {}) or {}).get(d["names"][0]) or {}
    app.features.select(c.get("active") if c.get("active") in d["names"] else d["names"][0])


def popup(app):
    lab = app._crumb
    m = menu(app)
    try:
        m.tk_popup(lab.winfo_rootx(), lab.winfo_rooty() + lab.winfo_height() + T.px(2))
    finally:
        try:
            m.grab_release()
        except tk.TclError:
            _swallowed()
    return "break"
