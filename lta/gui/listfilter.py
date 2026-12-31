"""清單的篩選：現在開著哪幾個、一次回到全部；篩到一筆都不剩時寫為什麼（v2.216.0）。

搜尋、📅 哪幾天、🏷 哪一組、只看 ⭐、藏 ✗、藏起沒有資料的、磁場方向、只看選取，八種各在各的地方開。以前有兩件事：
- 篩到一筆都不剩是一片空白，看起來像資料不見了。
- 別的功能要看某一筆（起始頁的卡片、開結果檔、AI 選資料），那一筆被藏起來時只會清搜尋框，其他的就說「清單裡找不到」。
"""
from __future__ import annotations

import tkinter as tk

from . import theme as T
from ..core.quiet import swallowed as _swallowed


def active(app):
    """現在開著的：{名稱: 寫在畫面上的字}，照畫面上的順序。"""
    from .dayrail import short_filter
    got, q = {}, " ".join(app.filter_var.get().split())
    if q:
        got["search"] = f"搜尋「{q if len(q) <= 24 else q[:23] + '…'}」"
    if app.only_star_var.get():
        got["star"] = "只看 ⭐"
    if app.hide_x_var.get():
        got["x"] = "藏 ✗"
    if getattr(app, "_date_filter", None):
        got["date"] = ("最近 " if app._date_filter[0] == "days" else "日期 ") + short_filter(app._date_filter)
    if getattr(app, "_group_filter", None):
        got["group"] = app.group_filter_text()
    if app.dir_var.get() != app.DIR_FILTERS[0]:
        got["dir"] = app.dir_var.get()
    if getattr(app, "_only_sel", None) is not None:
        got["sel"] = "只看選取"
    if app.gui_settings.get("hide_empty"):
        got["empty"] = "藏起還沒有資料點的"
    return got


def clear(app, ids=None):
    """回到全部。ids：這幾筆都看得到就不動，有被藏起來的才清。回傳清掉的那幾個（畫面上的字）。"""
    want = [str(i) for i in ids or ()]
    hidden = lambda: any(not app.tree.exists(i) for i in want) if want else not app.tree.get_children()      # noqa: E731
    if want and not hidden():
        return []
    on = active(app)
    if set(on) & {"star", "x"}:
        app.only_star_var.set(False)
        app.hide_x_var.set(False)
        app._view["marks_filter"] = [False, False]
        app._schedule_view_save()
    app._date_filter = app._group_filter = app._only_sel = None
    app._filter_btn(app._date_btn, "📅", None)
    app._filter_btn(app._group_btn, "🏷", None)
    app.dir_var.set(app.DIR_FILTERS[0])
    if "search" in on:
        from .pickbar import flush
        app.filter_var.set("")                               # 會自己重列；筆數多的時候排隊，這裡先列好
        flush(app)
    else:
        app._fill_tree()
    if "empty" in on:                                        # 記住的設定：清掉別的還是看不到，才動它
        if hidden():
            app.set_hide_empty(False)
        else:
            on.pop("empty")
    if want and on:
        app.status(f"要看的被篩選藏起來了，先回到全部（拿掉：{'、'.join(on.values())}）", "info")
    return list(on.values())


def show_all(app):
    got = clear(app)
    app.status(f"回到全部 {len(app.tree.get_children())} 筆（拿掉：{'、'.join(got)}）" if got else "已經是全部了", "ok")
    return got


def refresh(app):
    """清單重填之後叫：這一類有資料、但是一筆都不剩 → 在清單中間寫開著哪幾個篩選，點一下回到全部。回傳有沒有寫。"""
    lab, tree = getattr(app, "_list_none", None), app.tree
    try:
        if lab is not None and not lab.winfo_exists():       # 換過配色，介面重建了
            lab = app._list_none = None
        n = len(app._bucket_runs()) if app.db is not None and not tree.get_children() else 0
        on = list(active(app).values()) if n else []
        if not on:
            if lab is not None:
                lab.place_forget()
            return False
        if lab is None:
            lab = app._list_none = tk.Label(tree, bg=T.CARD, fg=T.MUTED, font=T.font(10), cursor="hand2", justify="center")
            lab.bind("<Button-1>", lambda e: show_all(app))
            tree.bind("<Configure>", lambda e: app._list_none and app._list_none.configure(wraplength=max(e.width - T.px(24), T.px(120))), add="+")
        lab.configure(text=f"這一類的 {n} 筆都被篩掉了\n{'、'.join(on)}\n▸ 點這裡看全部", wraplength=max(tree.winfo_width() - T.px(24), T.px(120)))
        lab.place(relx=0.5, y=T.px(40), anchor="n")          # 標題列下面
        return True
    except tk.TclError:
        _swallowed()
        return False
