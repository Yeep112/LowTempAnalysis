"""好幾個溫度疊在一起比的那幾頁（二極體效應 JDE、描出隨磁場變的 Ic）：參數區最上面直接選溫度，不用在清單找 run（v2.186.0）。

使用者 2026-12-28：「一個溫度會有兩個 2D 磁場量測圖，可以得到一條 1D 曲線，數個溫度可以得到數條，並且畫出 ΔI 與磁場關係圖」
「這樣分析整理實際上會變得稍微有點複雜，你想想功能列端要怎麼整理比較易懂」。
一個溫度 = 正、負電流兩張，軟體自己配（ic_trace.find_sets：同一組接點、同一段磁場、同一個閘極電壓）；點一下疊上去、再點一下拿掉。
JDE 頁多一列「看哪一張」：只看 ΔI 就是每個溫度一條的那張圖。"""
from __future__ import annotations

import tkinter as tk

from ..analysis2d import _pages as PG
from ..analysis2d import _temps as TM
from ..analysis2d import diode as D
from ..analysis2d import ic_trace as T2
from ..analysis2d._common import near_T
from ..core import rounds as RD
from . import heatstrip as HS
from . import theme as T
from .widgets import Flow, Pill, Tooltip

VIEWS = {D.NAME: (("ΔI = I⁺ − I⁻", 1), ("I⁺ + I⁻", 2), ("Ic", 0), ("全部", None))}      # 圖上由上到下第幾張
PAGES = (D.NAME, T2.NAME)
BASE = 3                 # 前面固定三張，後面是「輔助」加畫的和圓頂距離


def build(app, parent):
    bar = app._pair_bar = tk.Frame(parent, bg=T.CARD)                       # 兩列：選溫度、看哪一張（放不下各自換行）
    bar.rows = [Flow(bar, bg=T.CARD, gap=T.px(5), pady=T.px(2)) for _k in range(4)]      # 溫度、排法、看哪張、哪一頁
    app._pair_sig = None
    return bar


def _whole(infos):
    """選的裡面磁場範圍最大的那一張（一起選了只掃中間的補掃時，不能拿補掃的去找同一段磁場的；v2.190.0）。"""
    return max(infos, key=lambda i: T2._scan(i)[3] - T2._scan(i)[2])


def sets(app):
    """[(溫度, (run, …), "on"／"half"／"")]，照溫度排。自己在清單選了同一個溫度的別一對，就寫自己選的那一對；
    自己選的別種範圍的溫度（軟體不會去配）也列出來，才拿得掉。"""
    infos = [i for i in app._selected_infos() if i.is_2d and T2._scan(i) is not None]
    if not infos:
        return []
    picked = {i.run_id for i in infos}
    out = [(sum(i.T_K for i in g) / 2, tuple(sorted(i.run_id for i in g)), "on") for g in crossed(app, infos)]
    mixed = {r for _t, ids, _s in out for r in ids}
    whole, infos = _whole(infos), [i for i in infos if i.run_id not in mixed]
    for temp, ids in T2.find_sets(whole, app.all_runs, "T"):
        mine = [i for i in infos if i.T_K is not None and near_T(i.T_K, temp)]
        sides = {T2._scan(i)[0] for i in mine}
        if mine and not set(ids) <= picked and (0 in sides or {1, -1} <= sides):
            ids = tuple(sorted(i.run_id for i in mine))
        elif len(sides) == 1 and not set(ids) & picked:                    # v2.205.0：自己選的是同一個溫度、同一種電流的另一張（重掃的）→ 配它的另一邊；以前這個溫度看起來像沒有選
            other = [r for r in ids if one_side(app, (r,)) == {1: "I⁻", -1: "I⁺"}[next(iter(sides))]]
            if other:
                ids = tuple(sorted({max(i.run_id for i in mine), *other}))
        ids = _whole_scan(app, ids)
        n = len(set(ids) & picked)
        out.append((temp, ids, "on" if n == len(ids) else "half" if n else ""))
    for i in infos:
        if i.T_K is not None and not any(near_T(i.T_K, t) for t, _ids, _s in out):
            out.append((i.T_K, tuple(sorted(j.run_id for j in infos if j.T_K is not None and near_T(j.T_K, i.T_K))), "on"))
    return sorted(out, key=lambda q: q[0])


def _whole_scan(app, ids):
    """同一次量測存成好幾筆的（每個磁場輪流掃好幾條、走好幾趟；core/rounds）：一個溫度 = 那一次的每一筆，一起疊上去、平均。"""
    got = RD.find(app.all_runs).get(ids[0])
    return got.ids if got is not None and len(got.ids) > len(ids) and set(ids) <= set(got.ids) else ids


def crossed(app, infos):
    """JDE 頁把「溫度標示不同的也配成一對」打開：剩下的 I⁺、I⁻ 當成一對 → [(info, info)…]（v2.205.0）。"""
    a = (getattr(app, "current", None) or {}).get(getattr(app, "category", ""))
    if len(infos) < 2 or a is None or a.name != D.NAME or not hasattr(app, "_params") or not app._params(per_item=False).get("jde_cross"):
        return []
    return [g for g in T2.cross_infos(infos) if None not in (g[0].T_K, g[1].T_K)]


def one_side(app, ids):
    """這幾筆合起來只有一種電流 → "I⁺"／"I⁻"；兩種都有、不知道 → 空白。"""
    want = set(ids)
    got = {(T2._scan(r) or (0,))[0] for r in app.all_runs if r.run_id in want}
    return {1: "I⁺", -1: "I⁻"}.get(next(iter(got))) or "" if len(got) == 1 else ""


def lacking(app):
    """只量了一種電流的溫度 → [(溫度, run, 缺哪一邊, 另一邊還在量的 run 或 None)]（v2.189.0：以前完全不列，看起來像沒量過）。"""
    infos = [i for i in app._selected_infos() if i.is_2d and T2._scan(i) is not None]
    return T2.lone_temps(_whole(infos), app.all_runs) if infos else []


def toggle(app, temp, ids, state):
    """這個溫度疊上去／拿掉；最後一個拿不掉。"""
    now = {i.run_id for i in app._selected_infos()}
    if state == "on":
        left = now - set(ids) - {i.run_id for i in app._selected_infos() if i.T_K is not None and near_T(i.T_K, temp)}
        if not left:
            app.status("至少留一個溫度", "info")
            return
        now = left
    else:
        now |= set(ids)
    _pick(app, now)


def drop(app, ids):
    """只拿掉這幾筆；最後一對拿不掉。"""
    left = {i.run_id for i in app._selected_infos()} - set(ids)
    _pick(app, left) if left else app.status("至少留一個溫度", "info")


def pick_all(app):
    _pick(app, {i.run_id for i in app._selected_infos()} | {r for _t, ids, _s in sets(app) for r in ids})


def step(app, way):
    """一次只看一個溫度：換成下一個（way = 1）或上一個（−1）；現在疊好幾個 → 先只留第一個（最後一個）。v2.213.0：以前每換一個要點兩下。"""
    got = sets(app)
    if len(got) < 2:
        return
    on = [k for k, q in enumerate(got) if q[2] == "on"]
    _pick(app, got[(on[0] + way) % len(got) if len(on) == 1 else (0 if way > 0 else -1) if not on else on[0 if way > 0 else -1]][1])


def _pick(app, ids):
    name = app.current[app.category].name
    app.select_run_ids(sorted(ids))
    if app.current[app.category].name != name:
        app.features.select(name)


def turns(app, got=None):
    """只看一個溫度，而且是同一次量測的好幾趟（選了兩趟以上）→ 那一次；不是 → None。"""
    on = [ids for _t, ids, s in (sets(app) if got is None else got) if s]
    picked = [i for i in app._selected_infos() if i.is_2d]
    s = RD.find(app.all_runs).get(on[0][0]) if len(on) == 1 else None
    return s if s is not None and {i.run_id for i in picked} <= set(s.ids) and len(picked) > 2 and not one_side(app, tuple(i.run_id for i in picked)) else None


def arranged(app):
    """JDE 頁現在好幾個溫度（同一次量測的好幾趟）怎麼排 → "rows"（一列一個）、"over"（疊在一起）、"avg"（好幾趟平均成一條）；只有一個溫度、一趟 → ""。"""
    got = sets(app)
    picked = {i.run_id for i in app._selected_infos()}
    n = sum(s == "on" or s == "half" and not one_side(app, tuple(r for r in ids if r in picked)) for _t, ids, s in got)      # 好幾趟只選了幾趟的溫度也有一列（v2.227.0）
    if n < 2 and turns(app, got) is not None:
        way = app.current_param("jde_rows")
        return "avg" if app.current_param("jde_avg") else {TM.WAYS[1]: "rows", TM.WAYS[2]: "over"}.get(way, "avg")
    return "" if n < 2 else "rows" if TM.wanted(app.current_param("jde_rows"), n) else "over"


def arrange(app, rows):
    """排法：一列一個溫度／疊在一起；同一次量測的好幾趟：平均（"avg"）／一趟一列／疊在一起。"""
    if rows == "avg" or turns(app) is not None:
        app.set_params({"jde_rows": TM.WAYS[0 if rows == "avg" else 1 if rows else 2], **({} if rows == "avg" else {"jde_avg": False})})
        app.status("好幾趟平均成一條；± 變小多少寫在文字結果" if rows == "avg" else "一趟一列：看得出哪一趟的溫度飄了" if rows else "每一趟一個顏色疊在一起：看得出哪一趟的溫度飄了", "ok")
        return
    app.set_params({"jde_rows": TM.WAYS[1] if rows else TM.WAYS[2]})
    app.status("一個溫度一列：左邊 I⁺、|I⁻| 疊在一起（塗色 = 差多少），右邊 η，最下面是對溫度" if rows else "每個溫度一個顏色疊在一起；「看哪張」可以只看其中一張", "ok")


def turn(app, page):
    """換一頁。"""
    app.set_params({"jde_page": page})
    app.status(PG.ASK[page], "ok")


def view(app):
    """前三張現在只看第幾張：編號；三張都看 → None；看其中兩張 → -1。後面加畫的不算（要看才會自己加）。"""
    from . import panels as PN
    n = min(len(PN.groups(app.fig)), BASE) if app.fig is not None else 0
    hid = {k for k in app._hidden_panels() if k < max(n, 1)}
    left = [k for k in range(n) if k not in hid]
    return None if not hid else left[0] if len(left) == 1 else -1


def only_view(app, a, hidden):
    """「看哪張」只看前三張的一張時，實際要藏哪幾張：自己按「輔助」加畫的（圖上標了 _lta_extra）要看得到，其他的都藏。
    看畫好的圖再決定，不記第幾張：加畫的會跟著溫度有幾個出現、不見（v2.189.0；以前記第幾張，換了選取會藏錯）。手動在「多張圖」打勾的照原樣。"""
    left = {0, 1, 2} - set(hidden)
    if a is not None and a.name == D.NAME and getattr(app.fig, "_lta_rowed", False) and hidden and max(hidden) >= 7 and len(left) == 1:
        return []                                                            # 一列一個溫度：「看哪張」是疊在一起那三張用的
    if a is None or a.name not in VIEWS or len(left) != 1 or max(hidden) < 7 or app.fig is None:
        return hidden
    from . import panels as PN
    return [j for j, g in enumerate(PN.groups(app.fig)) if j not in left and not getattr(g["main"], "_lta_extra", False)]


def show_only(app, k):
    """只看第 k 張（None = 全部）；和圖上方「多張圖」的打勾是同一件事，記在這個資料庫、這個功能。"""
    a = app.current[app.category]
    d = dict(app._view.get("panels_hidden") or {})
    if k is None:
        d.pop(a.store_key, None)
    else:
        d[a.store_key] = [j for j in range(12) if j != k]                     # 後面加畫的要不要藏，畫好再看（only_view）
    app._view["panels_hidden"] = d
    app._save_per_run()
    app.plot()


def shown(app):
    """參數區現在有沒有自己的「溫度」那一列（清單上面的「只看」就不重複出現）。"""
    a = app.current.get(app.category) if app.category == "2D" else None
    bar = getattr(app, "_pair_bar", None)
    return a is not None and a.name in PAGES and bar is not None and bool(bar.winfo_manager())


def refresh(app):
    _refresh(app)
    HS.refresh(app)                                                          # 「每一趟」下面量的時候的溫度（v2.230.0；自己按才有）
    if shown(app) != app.__dict__.get("_pair_was"):              # 這一頁有沒有自己的溫度那一列變了 → 清單上面的「只看」跟著收、放
        app._pair_was = shown(app)
        from . import condchips
        condchips.refresh(app)


def _refresh(app):
    """換功能、換選取、收起子圖之後：該出現就出現，內容一樣就不動。"""
    bar = getattr(app, "_pair_bar", None)
    if bar is None:
        return
    a = app.current.get(app.category) if app.category == "2D" else None
    got = sets(app) if a is not None and a.name in PAGES and app.db else []
    miss = lacking(app) if got else []
    views = VIEWS.get(a.name, ()) if a is not None and got else ()
    if len(got) + len(miss) < 2 and not (views and got and got[0][2] == "on"):
        if bar.winfo_manager():
            bar.pack_forget()
        app._pair_sig = None
        return
    page = PG.chosen({"jde_page": app.current_param("jde_page")}) if views else None      # 分成五頁看（v2.230.0）
    paged = page not in (None, PG.ALL)
    cur, way = view(app) if views and not paged else None, arranged(app) if views and not paged else ""
    heat = HS.is_on(app) if page == PG.PASSES and app.warm_log() is not None else None      # None = 不列「＋ 量的時候幾 K」
    sig = (page, heat, a.name, tuple(got), tuple(miss), cur, way, len(app.all_runs), T.CARD, T.PX, T.ACCENTS["2D"]["main"])
    if sig != app._pair_sig:
        app._pair_sig = sig
        _fill(app, bar, got, views if way != "rows" and not paged else (), cur, miss, way, page, heat)
    if not bar.winfo_manager():
        bar.pack(fill="x", pady=(T.px(2), T.px(4)), before=app.param_scroll)
        app._drop_first_hint()


def _chip(row, text, on, tip, cmd, half=False):
    acc = T.ACCENTS["2D"]
    g = row.group()
    lab = Pill(g, text=text, bg=acc["main"] if on else acc["soft"] if half else T.SUBTLE, fg=acc.get("on", "#ffffff") if on else acc["text"] if half else T.TEXT, font=T.font(9),
               padx=T.px(9), pady=T.px(3), cursor="hand2")
    lab.pack(side="left")
    lab.bind("<Button-1>", lambda e: cmd())
    Tooltip(lab, tip)
    return lab


def _fill(app, bar, got, views, cur, miss=(), way="", page=None, heat=None):
    for row in bar.rows:
        row.clear()
        row.pack_forget()
    app._pair_chips, app._pair_views, app._pair_ways, app._pair_pages = {}, {}, {}, {}

    def head(row, text, tip):
        row.pack(fill="x")
        lab = tk.Label(row.group(), text=text, bg=T.CARD, fg=T.MUTED, font=T.font(9), anchor="w")
        lab.pack(side="left")
        Tooltip(lab, tip)
    if len(got) + len(miss) > 1:
        head(bar.rows[0], "溫度", "一個溫度 = 正、負電流兩張（軟體自己配：同一組接點、同一段磁場）。點一下疊上去，再點一下拿掉")
        from ..analysis2d import _twoway as TW
        lack = TW.missing([i for i in app.all_runs if any(i.run_id in ids for _t, ids, _s in got)], app.all_runs) if page else []      # 只有一個掃場方向的溫度（v2.229.0）
        for temp, ids, state in got:
            back = next((w for t, w in lack if near_T(t, temp)), None)
            arrow, tell = ("", "") if back is None else (" ↑" if back == "往下掃" else " ↓", f"\n只有{'往上' if back == '往下掃' else '往下'}掃（↑＝磁場往上、↓＝往下）：還缺{back}的，才分得出是不是卡住的磁通")
            runs, half_ = "/".join(map(str, ids)) if len(ids) < 4 else f"{ids[0]}–{ids[-1]}（{len(ids)} 筆）", one_side(app, ids)
            want = "只選了其中幾筆，點一下整次都選" if len(ids) > 2 else "只選了一張，點一下補上另一張"
            both_T = sorted({i.T_K for i in app._selected_infos() if i.run_id in ids and i.T_K is not None})
            if state == "on" and len(ids) == 2 and len(both_T) == 2 and not near_T(*both_T):      # 溫度標示不同、自己配成一對的
                app._pair_chips[ids] = _chip(bar.rows[0], f"✓ {both_T[0]:.3g}／{both_T[1]:.3g} K　{runs}", True, f"run {runs}：標的溫度不一樣，是你按「溫度不同也配成一對」配的。\n點一下拿掉",
                                             lambda i=ids: drop(app, i))
                continue
            if state == "on" and half_:                                      # v2.205.0：選了，但是只有一種電流：以前打勾，看起來像已經疊上去了
                lab = app._pair_chips[ids] = _chip(bar.rows[0], f"{temp:.3g} K　{runs}（只有 {half_}）", False,
                                                   f"{temp:.3g} K 選的 run {'、'.join(map(str, ids))} 只有 {half_}：只畫在 Ic 那張圖，要同一個溫度的 {'I⁻' if half_ == 'I⁺' else 'I⁺'} 才有 ΔI。\n點一下拿掉",
                                                   lambda t=temp, i=ids: toggle(app, t, i, "on"), half=True)
                continue
            app._pair_chips[ids] = _chip(bar.rows[0], f"{'✓' if state == 'on' else '＋'} {temp:.3g} K{arrow}　{runs}", state == "on",
                                         f"{temp:.3g} K：run {'、'.join(map(str, ids))}\n" + ("點一下拿掉" if state == "on" else want if state else "點一下疊上去") + tell,
                                         lambda t=temp, i=ids, s=state: toggle(app, t, i, s), half=state == "half")
        for temp, run, side, busy in miss:                                   # 灰的：點了不會疊，只說缺哪一張
            if busy is None and any(near_T(temp, t) for t, _i, _s in got):    # 上面已經有這個溫度（選了的那一張）
                continue
            what = f"缺 {side}" if busy is None else f"{side} 還沒量完"
            say = f"{temp:.3g} K 只有 {'I⁻' if side == 'I⁺' else 'I⁺'}（run {run}），" + (f"缺 {side}：同一段磁場再量一張才能算 ΔI" if busy is None else f"{side}（run {busy}）的磁場範圍還不一樣：量完就會自己配起來")
            lab = _chip(bar.rows[0], f"{temp:.3g} K　{what}", False, say, lambda t=say: app.status(t, "info"))
            lab.configure(fg=T.MUTED)
            app._pair_chips["lack", run] = lab
        if len(got) > 1:
            for key, text, back, say in (("prev", "◀", -1, "上一個"), ("next", "▶", 1, "下一個")):
                app._pair_chips[key] = _chip(bar.rows[0], text, False, f"一次只看一個溫度：換成{say}", lambda w=back: step(app, w))
        if any(s != "on" for _t, _i, s in got):
            app._pair_chips["all"] = _chip(bar.rows[0], "全部疊上來", False, f"{len(got)} 個溫度都疊上來", lambda: pick_all(app))
    if page:
        head(bar.rows[3], "哪一頁", "同一組數字，照要回答的問題換一組圖。文字結果、匯出不變")
        for key in PG.PAGES:
            app._pair_pages[key] = _chip(bar.rows[3], PG.SHORT.get(key, key), key == page, f"{PG.ASK[key]}\n⚛ {PG.MEANS[key]}", lambda k=key: turn(app, k))
        if heat is not None:
            app._pair_pages["heat"] = _chip(bar.rows[3], "✓ 量的時候幾 K" if heat else "＋ 量的時候幾 K", heat, "圖的下面多一排：每一趟量的時候樣品的溫度（冷凍機 log 的 CH9）。\n按了才讀、關掉軟體就忘記；只畫在畫面上，存圖、匯出、AI 都沒有\n⚛ 溫度高的那一趟 Ic 比較小：細線分開是因為溫度，還是真的變了", lambda: HS.toggle(app), half=not heat)
    if way:
        once = sum(s == "on" for _t, _i, s in got) < 2                       # 一個溫度、同一次量測的好幾趟
        head(bar.rows[1], "排法", "同一次量測的好幾趟怎麼放。看 I_c 的形狀：平均；看哪一趟的溫度飄了：一趟一列、疊在一起" if once
             else "好幾個溫度怎麼放。判斷有沒有二極體效應、到幾 K 消失：一列一個溫度；比 ΔI 的形狀：疊在一起")
        for key, text, say in ((("avg", "好幾趟平均", "每一趟各自描出 Ic 再平均，± 會變小；狀態不一樣的那一趟不平均進去，文字結果會寫"),
                                ("rows", "一趟一列", "每一趟自己一列：左邊 I⁺ 和 |I⁻|，右邊 η"), ("over", "疊在一起", "每一趟一個顏色，疊在同一張")) if once else
                               (("rows", "一列一個溫度", "每一列：左邊 I⁺ 和 |I⁻| 疊在一起、塗色 = 差多少，右邊 η（灰色裡面 = 分不出來），最下面是 η、ΔI 對溫度"),
                                ("over", "疊在一起", "每個溫度一個顏色，I⁺／I⁻、ΔI、I⁺ + I⁻ 各一張"))):
            app._pair_ways[key] = _chip(bar.rows[1], text, key == way, say, lambda k=key: arrange(app, k if k == "avg" else k == "rows"))
    if views:
        head(bar.rows[2], "看哪張", "只看其中一張圖；和圖上方「多張圖」的打勾一樣")
        for text, k in views:
            app._pair_views[k] = _chip(bar.rows[2], text, k == cur, "三張都畫" if k is None else f"只畫 {text} 那一張" + ("：每個溫度一條" if len(got) > 1 else ""), lambda j=k: show_only(app, j))
