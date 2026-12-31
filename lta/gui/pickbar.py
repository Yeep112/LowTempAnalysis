"""用打字的選資料（v2.140.0，使用者 2026-12-24「一個一個選取…輸入 run number 或是標題」）。

搜尋框打 run 編號（`261, 289-290, 316`）、名稱、溫度 → 下面一行寫找到幾筆，按 Enter 全部選起來疊圖、Ctrl+Enter 加到已經選的。
選過的組合自動記住最近幾組，也可以取名（存在這個資料庫）：搜尋框右邊的「▾」。「＋ 點選累加」開著時點一下就加選，不用按 Ctrl。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from . import theme as T
from .widgets import Tooltip, one_line, text_width
from ..core.quiet import swallowed as _swallowed
from ..core.runfilter import run_list

MAX_PICK = 80            # 一次最多選這麼多筆（再多畫起來慢，也看不出東西）
RECENT = 6


def build(app, parent):
    """搜尋框下面那一行：找到幾筆、疊圖、加到已選的（搜尋框有字才出現）。"""
    row = app._found_row = tk.Frame(parent, bg=T.CARD)
    app._found_lab = tk.Label(row, text="", bg=T.CARD, fg=T.TEXT, font=T.font(9), anchor="w", width=1)
    b2 = ttk.Button(row, text="＋ 加到已選的", style="Small.TButton", width=0, command=lambda: pick(app, add=True))
    b1 = ttk.Button(row, text="✓ 疊圖", style="SmallAccent.TButton", width=0, command=lambda: pick(app))
    b2.pack(side="right", padx=(T.px(4), 0))
    b1.pack(side="right", padx=(T.px(4), 0))
    app._found_lab.pack(side="left", fill="x", expand=True)
    Tooltip(b1, "Enter：把找到的全部選起來，疊在一起畫")
    Tooltip(b2, "Ctrl+Enter：加到已經選的那幾筆，搜尋框清空，可以接著找下一批")
    Tooltip(app._found_lab, lambda: getattr(app, "_found_tip", ""))
    app._found_btns = (b1, b2)
    return row


def widen(app, on):
    """點進搜尋框（或裡面有字）：同一列的篩選先讓開，搜尋框變成整行寬，放得下一串編號；清空、離開就回來。"""
    side = app._search_side
    try:
        if on and side.winfo_manager():
            side.pack_forget()
        elif not on and not side.winfo_manager():
            side.pack(side="left")
    except tk.TclError:
        _swallowed()


def fit_side(app):
    """搜尋那一列放不放得下（v2.166.0）：1 = 「只看 ⭐」「藏 ✗」只留符號；2 = 搜尋框也先短一點（點進去就變成整行寬）；0 = 都照平常。
    用平常那個樣子要的寬度算，不看現在是哪一種 → 不會來回換。"""
    side, cks, ent = app._search_side, getattr(app, "_mark_cks", None) or {}, app._filter_entry
    if len(cks) < 2 or not side.winfo_manager():
        return None
    try:
        W, now = int(app._search_row.winfo_width()), int(getattr(app, "_side_tier", 0))
        if W < 60:
            return now
        if now < 2:
            app._entry_full = int(ent.winfo_reqwidth())
        save = sum(text_width(ttk.Style(side).lookup("TCheckbutton", "font") or T.font(10), x) for x in ("只看 ", "藏 "))
        rest = sum(int(w.winfo_reqwidth()) for w in app._search_row.pack_slaves() if w not in (side, ent)) + app._entry_full + 6
        full = int(side.winfo_reqwidth()) + (save if now else 0)
        room = W + T.px(3)                                   # 差兩三個像素看不出來
        tier = 0 if rest + full <= room else 1 if rest + full - save <= room else 2
        if tier != now:
            app._side_tier = tier
            cks["star"].configure(text="⭐" if tier else "只看 ⭐")
            cks["x"].configure(text="✗" if tier else "藏 ✗")
            ent.configure(width=4 if tier == 2 else 7)
        return tier
    except (tk.TclError, ValueError, TypeError, AttributeError):
        _swallowed()
        return None


def _focus(app, inside):
    if inside:
        widen(app, True)
    else:
        app.root.after(150, lambda: None if app._dead or app.filter_var.get().strip() or app.root.focus_get() is app._filter_entry else widen(app, False))


def found(app):
    return [int(i) for i in app.tree.get_children()]


def missing(app):
    """打的 run 編號有、清單裡卻沒有的：(這個資料庫沒有的, {在別一類的 run: 為什麼看不到})。"""
    want = run_list(app.filter_var.get())
    if not want:
        return [], []
    shown, have = set(found(app)), {r.run_id for r in (getattr(app, "all_runs", None) or [])}
    single = [r for a, b in want if a == b for r in (a,) if r not in shown]
    return [r for r in single if r not in have], [r for r in single if r in have]


def refresh(app):
    """搜尋框的字變了、清單重填了：更新「找到幾筆」那一行。"""
    row = getattr(app, "_found_row", None)
    if row is None:
        return
    try:
        text = app.filter_var.get().strip()
        if text and not app._clear_x.winfo_manager():
            app._clear_x.pack(side="left", after=app._filter_entry)
        elif not text and app._clear_x.winfo_manager():
            app._clear_x.pack_forget()
        if not text or getattr(app, "_search_problem", ""):
            row.pack_forget()
            return
        n = len(found(app))
        gone, other = missing(app)
        extra = []
        if gone:
            extra.append("沒有 run " + "、".join(map(str, gone[:4])) + ("…" if len(gone) > 4 else ""))
        if other:
            extra.append("run " + "、".join(map(str, other[:4])) + ("…" if len(other) > 4 else "") + " 不在這一類（或被篩選藏起來）")
        msg = (f"找到 {n} 筆" if n else "沒有找到") + ("（" + "；".join(extra) + "）" if extra else ("　Enter 全選疊圖" if 0 < n <= MAX_PICK else ""))
        app._found_tip = msg + "\nEnter：全部選起來疊圖。Ctrl+Enter：加到已經選的" if n else msg
        one_line(app._found_lab, msg)
        app._found_lab.configure(fg=T.WARNING if extra or not n else T.TEXT)
        for b in app._found_btns:
            b.state(["!disabled"] if n else ["disabled"])
        ex = getattr(app, "_search_ex", None)
        if ex is not None and ex.winfo_manager():
            ex.pack_forget()
        if not row.winfo_manager():                            # 「只看」那一列在的時候放它下面：正在點的那幾顆不會跳走
            cond = getattr(app, "_cond_row", None)
            row.pack(fill="x", after=cond if cond is not None and cond.winfo_manager() else app._search_row, pady=(T.px(2), 0))
    except tk.TclError:
        _swallowed()


def flush(app):
    """搜尋框剛打完就按 Enter（還在等 0.18 秒才重列）：先列好。"""
    job, app._filter_job = getattr(app, "_filter_job", None), None
    if job is not None:
        try:
            app.root.after_cancel(job)
        except Exception:
            _swallowed()
        app._fill_tree()
        app._check_search()


def pick(app, add=False):
    """Enter / Ctrl+Enter：選找到的那幾筆。回傳選了哪些 run（[] = 沒選）。"""
    flush(app)
    app._remember_search()
    if not app.filter_var.get().strip():
        return []
    ids = found(app)
    if not ids:
        app.status("沒有找到：檢查 run 編號或名稱（也可能在左邊別的圖的種類）", "warn")
        return []
    old = [int(i) for i in set(app.tree.selection()) | set(getattr(app, "_held_sel", ()))] if add else []
    want = sorted(set(ids) | set(old))
    if len(want) > MAX_PICK:
        app.status(f"找到 {len(ids)} 筆，太多了疊不出來（一次最多 {MAX_PICK} 筆）：再打一個條件縮小，例如溫度 T=1..2；真的要全部就按清單下面的「全選」", "warn")
        return []
    if add:
        app.filter_var.set("")
        app._filter_job = getattr(app, "_filter_job", None) or None
        flush(app)
    select(app, want)
    gone, other = missing(app) if not add else ([], [])
    app.status(f"選了 {len(want)} 筆疊在一起" + (f"（新加 {len(set(want) - set(old))} 筆；可以接著搜尋下一批再按 Ctrl+Enter）" if add else "")
               + (f"；沒有 run {'、'.join(map(str, gone[:6]))}" if gone else ""), "ok")
    return want


def select(app, ids):
    """選這幾筆（被篩選藏起來的：先把搜尋框清掉，還看不到就回到全部）。回傳真的選到的。"""
    want = [str(i) for i in ids]
    if any(not app.tree.exists(i) for i in want) and app.filter_var.get().strip():
        app.filter_var.set("")
        flush(app)
    here = {str(r.run_id) for r in app._bucket_runs()}
    if any(i in here and not app.tree.exists(i) for i in want):
        from .listfilter import clear
        clear(app, [i for i in want if i in here])
    if getattr(app, "_only_sel", None) is not None:
        app.toggle_only_selected(False)
    shown = [i for i in want if app.tree.exists(i)]
    app._held_sel = set()                                   # 換成這幾筆：以前被篩選藏起來的選取不再留著
    if shown:
        app.tree.selection_set(shown)
        app.tree.see(shown[-1])
        app.tree.see(shown[0])
    app._last_fill_sel = None
    app._update_count()
    return [int(i) for i in shown]


# ---------------------------------------------------------------- 選過的組合
def note_plotted(app, ids):
    """畫好了：記住這一組（一筆一筆加選時只留最後那組）。"""
    ids = sorted(int(i) for i in ids)
    if len(ids) < 2:
        return
    rec = app._view.setdefault("sel_recent", {}).setdefault(app.category, [])
    if ids in rec:
        rec.remove(ids)
    elif rec and set(rec[0]) < set(ids):
        rec.pop(0)
    rec.insert(0, ids)
    del rec[RECENT:]


def label(app, ids):
    by = {r.run_id: r for r in (getattr(app, "all_runs", None) or [])}
    ts = sorted(by[i].T_K for i in ids if i in by and by[i].T_K is not None)
    f = lambda v: f"{v * 1000:g} mK" if v < 1 else f"{v:g} K"                    # noqa: E731
    runs = ", ".join(map(str, ids[:5])) + ("…" if len(ids) > 5 else "")
    return f"{len(ids)} 筆：run {runs}" + (f"（{f(ts[0])} – {f(ts[-1])}）" if ts and ts[0] != ts[-1] else f"（{f(ts[0])}）" if ts else "")


def save_named(app, name=None):
    """把現在選的這幾筆取名字記住（存在這個資料庫）。"""
    ids = sorted(int(i) for i in app.tree.selection())
    if not ids:
        app.status("先選好幾筆，再記住這一組", "warn")
        return None
    if name is None:
        from tkinter import simpledialog
        name = simpledialog.askstring("記住這一組", f"{label(app, ids)}\n\n取個名字（例如「1.6 K 以下」「Fig 2a」）：", parent=app.root)
    name = " ".join(str(name or "").split())
    if not name:
        return None
    app._view.setdefault("sel_named", {}).setdefault(app.category, {})[name] = ids
    app._schedule_view_save()
    app.status(f"⭐ 記住「{name}」（{len(ids)} 筆）：搜尋框右邊的「▾」可以叫回來", "ok")
    return name


def forget_named(app, name):
    (app._view.get("sel_named") or {}).get(app.category, {}).pop(name, None)
    app._schedule_view_save()
    app.status(f"已忘記「{name}」這一組（資料沒有動）", "ok")


def use_group(app, ids, name=""):
    got = select(app, ids)
    lost = len(ids) - len(got)
    app.status((f"「{name}」：" if name else "") + f"選了 {len(got)} 筆" + (f"（{lost} 筆不在現在這個圖的種類，或被篩選藏起來）" if lost else ""),
               "ok" if got else "warn")
    return got


def fill_menu(app, menu):
    """「▾」選單的上半：記住的組合、最近選過的。"""
    named = (app._view.get("sel_named") or {}).get(app.category) or {}
    rec = [i for i in (app._view.get("sel_recent") or {}).get(app.category) or [] if i not in list(named.values())]
    n = len(app.tree.selection())
    menu.add_command(label=f"⭐ 記住現在選的 {n} 筆…" if n else "⭐ 記住現在選的（先選幾筆）", command=lambda: save_named(app),
                     state="normal" if n else "disabled")
    for name, ids in named.items():
        menu.add_command(label=f"⭐ {name}　{label(app, ids)}", command=lambda i=ids, t=name: use_group(app, i, t))
    if named:
        sub = tk.Menu(menu, tearoff=0)
        for name in named:
            sub.add_command(label=name, command=lambda t=name: forget_named(app, t))
        menu.add_cascade(label="忘記某一組…", menu=sub)
    if rec:
        menu.add_separator()
        menu.add_command(label="最近選過的", state="disabled")
        for ids in rec:
            menu.add_command(label="↺ " + label(app, ids), command=lambda i=ids: use_group(app, i))
    menu.add_separator()


# ---------------------------------------------------------------- 點一下就加選
def click_add(app, event):
    """「＋ 點選累加」開著：點一下 = 加選，再點一下 = 取消那一筆（不用按 Ctrl）。"""
    var = getattr(app, "click_add_var", None)
    if var is None or not var.get() or (event.state & 0x0005):          # Shift、Ctrl 照原本的
        return None
    if app.tree.identify_region(event.x, event.y) != "cell" or app.tree.identify_column(event.x) == "#1":
        return None
    row = app.tree.identify_row(event.y)
    if not row:
        return None
    app.tree.selection_toggle(row)
    app.tree.focus(row)
    return "break"
