"""「樣品」那一列（v2.166.0，使用者 2026-12-26：「一個好的樣品會量很多筆數據 或是同時會量好幾個樣品…到 400 多筆」）。

一個資料庫裡有好幾個樣品的 run 混在一起時，清單上面多一列：全部｜A 接點 1–4｜B 接點 11–14…，點一下只看那一個。
怎麼分的在 core/devices.py（共用接點的算同一個樣品）；名字按右鍵改，每個資料庫各自記住。只有一個樣品時這一列不會出現。
篩選走原本 🏷 的那一套（_group_filter）：("dev", 那個樣品最早的 run)、("wire", 最早的 run, 接法)。
"""
from __future__ import annotations

import tkinter as tk
from collections import Counter

from ..core import devices as DV
from . import theme as T
from .widgets import Flow, Pill, Tooltip

MIN_RUNS = 3            # 少於這麼多筆的不算一個樣品（描述打錯一次就會多一組）
MAX_CHIPS = 6           # 一列最多放幾個，其他的在 🏷 選單


def index(app):
    """([Device], {run: 第幾個樣品}, [看不出接點的 run])；run 沒有變就用上次的。"""
    runs = (app.all_runs or []) if app.db is not None else []
    key = (id(app.db), len(runs), hash(tuple((r.run_id, r.exp_name) for r in runs)))
    got = app.__dict__.get("_dev_idx")
    if got is None or got[0] != key:
        devs, loose = DV.split([(r.run_id, r.exp_name) for r in runs])
        got = app._dev_idx = (key, devs, {rid: k for k, d in enumerate(devs) for rid in d.runs}, loose)
    return got[1], got[2], got[3]


def title(app, k):
    """自己取的名字；沒有 → 「樣品 A」。名字記在最早的那一筆：後來的 run 把兩組接起來也找得到。"""
    devs, _w, _l = index(app)
    names = ((app._view or {}).get("dev_names") or {}) if app.db is not None else {}
    if names:
        got = next((names[str(r)] for r in sorted(devs[k].runs) if str(r) in names), "")
        if got:
            return got
    return f"樣品 {DV.letter(k)}"


def named(app, k):
    return not title(app, k).startswith("樣品 ")


def predicate(app, flt):
    """篩選 → 函式（這一筆要不要列）。("dev", 編號)、("wire", 編號, 接法)、("dev", None) = 看不出接點的。"""
    devs, where, loose = index(app)
    if flt[1] is None:
        some = set(loose)
        return lambda r: r.run_id in some
    k = where.get(int(flt[1]))
    if k is None:
        return lambda r: False
    if flt[0] == "wire":
        some = set(devs[k].sets.get(flt[2], ()))
        return lambda r: r.run_id in some
    return lambda r: where.get(r.run_id) == k


def filter_text(app, flt):
    """「樣品 A（接點 1–4）」、「樣品 A 的 I 1–4 · V 2–3」。"""
    if flt[1] is None:
        return "描述看不出接點的"
    devs, where, _l = index(app)
    k = where.get(int(flt[1]))
    if k is None:
        return "（找不到的樣品）"
    if flt[0] == "wire":
        return f"「{title(app, k)}」接 {flt[2]} 的"
    return f"「{title(app, k)}」（接點 {DV.pins_text(devs[k].pins)}）"


def rename(app, k, name):
    """取名字（空白 = 回到「樣品 A」）。每個資料庫各自記住。"""
    devs, _w, _l = index(app)
    names = dict((app._view or {}).get("dev_names") or {})
    for r in devs[k].runs:
        names.pop(str(r), None)
    if str(name or "").strip():
        names[str(devs[k].first)] = str(name).strip()[:24]
    app._view["dev_names"] = names
    app._save_per_run()
    app._dev_sig = None
    refresh(app)
    app.set_group_filter(app._group_filter)              # 🏷 上面的字跟著換


def ask_name(app, k):
    from tkinter import simpledialog
    devs, _w, _l = index(app)
    got = simpledialog.askstring("樣品的名字", f"接點 {DV.pins_text(devs[k].pins)}，{len(devs[k].runs)} 筆。\n取個名字（例如「NbSe₂ #3」；空白 = 回到「樣品 {DV.letter(k)}」）：",
                                 initialvalue=title(app, k) if named(app, k) else "", parent=app.root)
    if got is not None:
        rename(app, k, got)


def add_menu(app, m, cur):
    """🏷 選單裡的「樣品」那一段（窄螢幕沒有那一列時從這裡選）。回傳有沒有放東西。"""
    devs, where, loose = index(app)
    if not devs:
        return False
    n = Counter(where.get(r.run_id) for r in app._bucket_runs())
    m.add_separator()
    for k, d in sorted(enumerate(devs), key=lambda kd: -len(kd[1].runs))[:12]:
        m.add_command(label=("✓ " if cur == ("dev", d.first) else "") + f"{title(app, k)}：接點 {DV.pins_text(d.pins)}（{n.get(k, 0)} 筆）",
                      command=lambda f=d.first: app.set_group_filter(("dev", f)))
    if len(devs) > 1 and loose and n.get(None):
        m.add_command(label=("✓ " if cur == ("dev", None) else "") + f"描述看不出接點的（{n[None]} 筆）", command=lambda: app.set_group_filter(("dev", None)))
    k = where.get(int(cur[1])) if cur and cur[0] in ("dev", "wire") and cur[1] is not None else (0 if len(devs) == 1 else None)
    if k is not None and len(devs[k].sets) > 1:              # 同一個樣品量了好幾種接法
        m.add_cascade(label=f"接法（{title(app, k)}）", menu=wire_menu(app, m, k))
    return True


def wire_menu(app, parent, k):
    devs, _w, _l = index(app)
    d, cur = devs[k], getattr(app, "_group_filter", None)
    sub = tk.Menu(parent, tearoff=0)
    sub.add_command(label="全部的接法", command=lambda: app.set_group_filter(("dev", d.first)))
    for text, ids in sorted(d.sets.items(), key=lambda kv: -len(kv[1]))[:20]:
        sub.add_command(label=("✓ " if cur == ("wire", d.first, text) else "") + f"{text}（{len(ids)} 筆）",
                        command=lambda t=text: app.set_group_filter(("wire", d.first, t)))
    return sub


def chip_menu(app, k):
    """樣品按右鍵。"""
    devs, where, _l = index(app)
    m = tk.Menu(app.root, tearoff=0)
    m.add_command(label="✎ 取名字…", command=lambda: ask_name(app, k))
    if len(devs[k].sets) > 1:
        m.add_cascade(label="只看一種接法", menu=wire_menu(app, m, k))
    ids = [str(r.run_id) for r in app._bucket_runs() if where.get(r.run_id) == k]
    m.add_command(label=f"全部選起來（這一類 {len(ids)} 筆）", command=lambda: select_all(app, k), state="normal" if ids else "disabled")
    return m


def select_all(app, k):
    devs, where, _l = index(app)
    app.set_group_filter(("dev", devs[k].first))
    ids = [i for i in app.tree.get_children() if where.get(int(i)) == k]
    if ids:
        app.tree.selection_set(ids)
        app._on_select()
    return ids


def build(app, parent):
    """清單上面的那一列（平常不佔位置）。"""
    bar = app._dev_bar = tk.Frame(parent, bg=T.CARD)
    app._dev_flow = Flow(bar, bg=T.CARD, gap=T.px(4), pady=T.px(1))
    app._dev_flow.pack(fill="x")
    app._dev_sig, app._dev_chips = None, {}


def refresh(app):
    """樣品有兩個以上（或正在只看其中一個）才出現；內容沒變就不動。"""
    bar = getattr(app, "_dev_bar", None)
    if bar is None:
        return False
    flt = getattr(app, "_group_filter", None)
    mine = bool(flt and flt[0] in ("dev", "wire"))
    show, sig, big, n = False, None, [], Counter()
    if app.db is not None and app.all_runs and not app._small_screen():
        devs, where, loose = index(app)
        big = [k for k, d in enumerate(devs) if len(d.runs) >= MIN_RUNS]
        show = len(big) >= 2 or (mine and len(devs) >= 2)
        if show:
            n = Counter(where.get(r.run_id) for r in app._bucket_runs())
            big = sorted(sorted(big, key=lambda k: -len(devs[k].runs))[:MAX_CHIPS])
            sig = (app.category, flt, tuple((k, title(app, k), DV.pins_text(devs[k].pins), n.get(k, 0)) for k in big), n.get(None, 0), sum(n.values()))
    try:
        if show and sig != app._dev_sig:
            _fill(app, big, n, flt)
        app._dev_sig = sig
        if show and not bar.winfo_manager():
            tf = getattr(app, "_tree_frame", None)
            bar.pack(fill="x", pady=(T.px(4), 0), **({"before": tf} if tf is not None else {}))
        elif not show and bar.winfo_manager():
            bar.pack_forget()
    except tk.TclError:
        return False
    return show


def _fill(app, big, n, flt):
    devs, _where, loose = index(app)
    flow, acc = app._dev_flow, T.ACCENTS[app.category]
    flow.clear()
    app._dev_chips = {}
    tk.Label(flow.group(), text="樣品（接點）", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(side="left", padx=(0, T.px(2)))
    on_k = None
    if flt and flt[0] in ("dev", "wire") and flt[1] is not None:
        on_k = _where.get(int(flt[1]))
    items = [("all", "全部", sum(n.values()), not (flt and flt[0] in ("dev", "wire")), lambda: app.set_group_filter(None),
              "這個資料庫有好幾個樣品的量測。怎麼分的：描述裡用到同一個接點的算同一個樣品（1-2-3-4 和 3-4-5-6 是同一個）。\n"
              "點一下只看那一個；按右鍵可以取名字、只看一種接法。同一組接點換過樣品（重新上樣品）的分不出來，那種用 🏷 標籤。")]
    for k in big:
        d, own = devs[k], named(app, k)
        text = title(app, k) if own else f"{DV.letter(k)}：{DV.pins_text(d.pins)}"
        first = min(d.runs)
        items.append((k, text if len(text) <= 14 else text[:13].rstrip("、") + "…", n.get(k, 0), on_k == k, lambda f=d.first: app.set_group_filter(("dev", f)),
                      f"{title(app, k)}：接點 {DV.pins_text(d.pins)}，一共 {len(d.runs)} 筆（run {first} 起），{len(d.sets)} 種接法。\n點一下只看這個樣品；右鍵：取名字、只看一種接法、全部選起來"))
    if n.get(None):
        items.append((None, "沒寫接點", n[None], bool(flt and flt[0] == "dev" and flt[1] is None), lambda: app.set_group_filter(("dev", None)),
                      "實驗描述裡看不出用哪些接點的量測"))
    for key, text, num, on, go, tip in items:
        dim = not num and not on
        c = Pill(flow.group(), text=f"{text} · {num}", bg=acc["main"] if on else T.CHIP, fg=acc.get("on", "#ffffff") if on else T.BORDER if dim else T.TEXT,
                 font=T.font(9, "bold" if on else "normal"), padx=T.px(8), pady=T.px(3), radius=8, cursor="hand2")
        c.pack(side="left")
        c.bind("<Button-1>", lambda e, g=go: g())
        if isinstance(key, int):
            c.bind("<Button-3>", lambda e, k=key: _popup(chip_menu(app, k), e))
        Tooltip(c, tip)
        app._dev_chips[key] = c
    flow.after_idle(flow.reflow)


def _popup(m, e):
    try:
        m.tk_popup(e.x_root, e.y_root)
    finally:
        m.grab_release()
