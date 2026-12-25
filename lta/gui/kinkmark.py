"""◆ 轉折點標記（v2.155.0）：任何曲線圖都能加，不用切到特定的功能。

使用者 2026-12-25：「想對做到一半的這種圖…作進一步分析，例如…從 I=0 向外找電流轉折點並描繪出來…不用一定要到特定介面才能處理數據」；
2026-12-26：「轉折點的定義是第一個斜率改變量最大的點」，看圖之後：「剛開始跳起來那個點」（平台的最後一點）。

圖上方「輔助：」那一列的「＋ 轉折點」（每個功能各自記開或關）。開著時，畫好的圖上每一條曲線從 X = 0 往正、負兩邊
各找第一個斜率突然改變的地方，標在起跳點（core/kink.py），用菱形標出來：
  空心 = 自動找的，實心 = 手動指定的；可以左右拖、點一下用方向鍵微調，右鍵「這一邊不標 / 回到自動 / 找得更敏感 / 更嚴格」。
手動的位置記在逐筆設定（per_run[功能]["轉折點"][run]，所以 Ctrl+Z 可以復原），連同是哪一種橫軸：橫軸換了（I ↔ V、單位）就不套用。
數字接在文字結果後面，進「⇩ CSV」「⊞ 數值表」，也放進 Result.fits →「📈 擬合參數對溫度、閘極」直接畫成對溫度的圖（不另外開新視窗）。

這裡不改資料、不重算功能本身的結果：只讀畫出來的線。
"""
from __future__ import annotations

import re

import numpy as np
from matplotlib.colors import to_hex

from ..core import fitreport as FR
from ..core import kink as K
from ..core.registry import Drag
from . import style as ST

KEY = "轉折點"                    # 逐筆設定裡的名字（Ctrl+Z 的說明會寫「run 12 轉折點：…」）
MIN_PTS = 20                      # 少於這麼多點的線不找（對溫度的小圖、擬合線的幾個點）
SKIP = ("spectrum", "transitions", "step_transitions")     # 橫軸不是掃的量，或本來就在找轉折點的功能
NEED, FRAC = 8.0, 0.0             # 預設：比雜訊高 8 倍就算、從 0 往外第一個（使用者的圖：前面比較緩的那個轉折才是他要的）
BIG = 0.3                         # 右鍵「只算夠大的」：至少要有那一邊最大那個的三成（前面的小突起不算）
NONE = "不標"
SIDE = {1: "＋邊", -1: "−邊"}
SEP_AX, SEP_AT, SEP_SIDE = " ‖ ", "　@ ", " · "
ORDER_TEXT = ("畫的是原始曲線 → 微分兩次", "畫的已經是一次微分 → 再微分一次", "畫的已經是二次微分 → 直接用")
TIP = ("轉折點：每一條曲線從 X = 0 往正、負兩邊，各自第一個斜率突然改變的地方，標在剛開始跳起來的那一點（平台的最後一點），用菱形標出來。"
       "空心 = 自動找的、實心 = 手動；可以左右拖、右鍵不標或調整要多明顯。數字會列在文字結果和 ⊞ 數值表")


# ---------------------------------------------------------------- 手動位置的文字（純函式）
def parse(text):
    """「＋邊 12.3 · −邊 不標　@ I (μA)」→ {橫軸: {+1: 12.3, −1: None}}（None = 這一邊不標；沒寫 = 自動）。"""
    out = {}
    for part in str(text or "").split(SEP_AX):
        body, sep, xl = part.rpartition(SEP_AT)
        if not sep:
            continue
        sides = {}
        for tok in body.split(SEP_SIDE):
            tok = tok.strip()
            side = next((s for s, t in SIDE.items() if tok.startswith(t)), 0)
            if not side:
                continue
            v = tok[len(SIDE[side]):].strip()
            if v == NONE:
                sides[side] = None
                continue
            try:
                sides[side] = float(v.replace("−", "-"))
            except ValueError:
                continue
        if sides:
            out[xl.strip()] = sides
    return out


def fmt(d):
    parts = []
    for xl, sides in d.items():
        toks = [f"{SIDE[s]} {NONE if sides[s] is None else format(sides[s], '.5g')}" for s in (1, -1) if s in sides]
        if toks:
            parts.append(SEP_SIDE.join(toks) + SEP_AT + xl)
    return SEP_AX.join(parts)


def set_side(text, xl, side, value):
    """換掉某個橫軸、某一邊的設定：數字 = 手動、None = 不標、"" = 回到自動。別的橫軸、另一邊的留著。"""
    d = parse(text)
    sides = dict(d.get(xl, {}))
    if value == "":
        sides.pop(side, None)
    else:
        sides[side] = None if value is None else float(value)
    if sides:
        d[xl] = sides
    else:
        d.pop(xl, None)
    return fmt(d)


def split_label(xl):
    """「I (μA)」→ ("I", "μA")；沒有括號 → (整段, "")。"""
    m = re.match(r"^(.*?)\s*[(（]([^()（）]*)[)）]\s*$", xl)
    return (m.group(1).strip(), m.group(2).strip()) if m else (xl.strip(), "")


# ---------------------------------------------------------------- 開關、設定
def available(a):
    """哪些功能的圖可以標：1D、橫軸是掃的量。「對 V」的圖不行（4 點量測時 V 是量到的，超導那一段全部擠在 V = 0，從 0 往外找沒有意義）。"""
    return (a is not None and a.category == "1D" and a.func.__module__.rsplit(".", 1)[-1] not in SKIP
            and "對 V" not in a.name)


def is_on(app, a=None):
    a = a or app.current.get(app.category)
    return a is not None and bool((app.gui_settings.get("kink_on") or {}).get(a.name))


def settings(app):
    g = app.gui_settings
    try:
        need = min(max(float(g.get("kink_need", NEED)), 2.0), 64.0)
        frac = min(max(float(g.get("kink_frac", FRAC)), 0.0), 1.0)
    except (TypeError, ValueError):
        need, frac = NEED, FRAC
    return need, frac


def tune(app, need=None, frac=None):
    """改「要多明顯才算」（所有功能共用）；記住。"""
    if need is not None:
        app.gui_settings["kink_need"] = min(max(float(need), 2.0), 64.0)
    if frac is not None:
        app.gui_settings["kink_frac"] = min(max(float(frac), 0.0), 1.0)
    ST.save_settings(app.gui_settings)
    n, f = settings(app)
    app.status(f"轉折點：比雜訊高 {n:g} 倍" + (f"、至少有那一邊最大的 {f:.0%} 才算" if f > 0 else "就算（從 0 往外第一個）"), "ok")


def toggle(app, on=None):
    """這個功能的圖要不要標轉折點（每個功能各自記）。回傳現在開著沒。"""
    a = app.current.get(app.category)
    if not available(a):
        app.status("這個功能的圖不能標轉折點（橫軸不是掃的量、是「對 V」的圖，或它本來就在找轉折點）", "info")
        return False
    d = dict(app.gui_settings.get("kink_on") or {})
    new = (not d.get(a.name)) if on is None else bool(on)
    if new:
        d[a.name] = True
    else:
        d.pop(a.name, None)
    app.gui_settings["kink_on"] = d
    ST.save_settings(app.gui_settings)
    app.status("◆ 轉折點：標在這張圖上（空心 = 自動找的；可以拖、右鍵不標；數字在文字結果）" if new else "轉折點標記拿掉了（手動指定過的位置還記著）", "ok")
    app._schedule_plot(delay=30)
    return new


def aux_items(app):
    """圖上方「輔助：」那一列多的一顆：[(代碼, 文字, 說明, 開著沒, 指令)]。這張圖沒有夠長的曲線就不列。"""
    a = app.current.get(app.category)
    if not available(a):
        return []
    on = is_on(app, a)
    if not on and not getattr(app, "_kink_ok", False):
        return []
    return [("kink", KEY, TIP, on, lambda: toggle(app))]


# ---------------------------------------------------------------- 畫出來的線 ↔ run
def _xlabel(ax, fig):
    t = ax.get_xlabel()
    if not t:
        t = next((s.get_xlabel() for s in ax.get_shared_x_axes().get_siblings(ax) if s.get_xlabel()), "")
    if not t:
        sup = getattr(fig, "_supxlabel", None)
        t = sup.get_text() if sup is not None else ""
    return str(t).replace("$", "").strip()


def _ylabel(ax, fig, axes):
    t = ax.get_ylabel()
    if not t:
        sup = getattr(fig, "_supylabel", None)
        t = sup.get_text() if sup is not None else ""
    if not t:
        t = next((a.get_ylabel() for a in axes if a.get_ylabel()), "")
    return str(t)


def data_lines(ax):
    """這張子圖裡「資料的線」：夠多點、不是標記 / 參考線 / 可以拖的東西。"""
    out = []
    for ln in ax.lines:
        if not ln.get_visible() or ln.get_gid() == "nohover" or hasattr(ln, "lta_drag"):
            continue
        if ln.get_transform() is not ax.transData:
            continue
        x = np.asarray(ln.get_xdata(orig=True), float)
        if x.size < MIN_PTS or not np.isfinite(x).any() or np.nanmax(x) == np.nanmin(x):
            continue
        out.append(ln)
    return out


def _weight(ln):
    alpha = ln.get_alpha()
    return (alpha is None or alpha >= 0.5, len(ln.get_xdata(orig=True)))


def match(ax, items):
    """{run_id: 線}：先看顏色（每筆不一樣時），再看圖例名稱，再看小標題寫的是哪一筆，最後照順序。一筆有好幾條 → 最清楚、最長的那條。"""
    from . import panels as PN
    lines = data_lines(ax)
    if not lines or not items:
        return {}
    by_color = {}
    for it in items:
        try:
            by_color.setdefault(to_hex(it.color), []).append(it)
        except ValueError:
            continue
    got, left = {}, []
    for ln in lines:
        try:
            c = to_hex(ln.get_color())
        except ValueError:
            c = None
        its = by_color.get(c) or []
        it = its[0] if len(its) == 1 else None
        if it is None:
            lab = str(ln.get_label() or "").lstrip("_")
            hit = [i for i in items if i.label and lab == str(i.label)]
            it = hit[0] if len(hit) == 1 else None
        if it is None:
            left.append(ln)
            continue
        got.setdefault(it.run_id, []).append(ln)
    if left:
        rid = PN.run_of(ax)
        rest = [i for i in items if i.run_id not in got]
        if rid is not None and any(i.run_id == rid for i in items):
            got.setdefault(rid, []).extend(left)
        elif len(left) == len(rest):
            for ln, it in zip(left, rest):
                got.setdefault(it.run_id, []).append(ln)
        elif len(items) == 1:
            got.setdefault(items[0].run_id, []).extend(left)
    return {rid: max(lns, key=_weight) for rid, lns in got.items()}


def _xy(ln):
    return np.asarray(ln.get_xdata(orig=True), float), np.asarray(ln.get_ydata(orig=True), float)


def _y_at(ln, x, side):
    return K.y_at(*_xy(ln), x, side)


# ---------------------------------------------------------------- 找、畫、寫結果
def find(app, a, items, fig):
    """[dict(run, label, T, xl, order, side, x, manual, hidden, found, where=[(ax, 線)])]：每筆 run、每種橫軸、每一邊一個。"""
    need, frac = settings(app)
    axes = app._primary_axes(fig)
    store = app.per_run.get(a.store_key, {}).get(KEY, {})
    per_xl = {}
    for ax in axes:
        m = match(ax, items)
        if m:
            per_xl.setdefault(_xlabel(ax, fig), []).append((ax, m))
    out = []
    for xl, lst in per_xl.items():
        for it in items:
            where = [(ax, m[it.run_id]) for ax, m in lst if it.run_id in m]
            if not where:
                continue
            ax0, ln0 = where[0]
            order = K.order_of(_ylabel(ax0, fig, axes))
            x, y = _xy(ln0)
            manual = parse(store.get(int(it.run_id), "")).get(xl, {})
            for side in (1, -1):
                rec = dict(run=it.run_id, label=it.label, T=it.T, color=it.color, xl=xl, order=order, side=side,
                           x=None, manual=False, hidden=False, found=None, where=where)
                if side in manual:
                    rec["manual"] = manual[side] is not None
                    rec["hidden"] = manual[side] is None
                    rec["x"] = manual[side]
                else:
                    rec["found"] = K.first_kink(x, y, side, order, need=need, frac=frac)
                    rec["x"] = rec["found"]["x"] if rec["found"] else None
                if rec["x"] is None and not rec["hidden"] and not ((x[np.isfinite(x)] * side) > 0).any():
                    continue                                   # 這一邊根本沒有掃到：不算「沒找到」
                out.append(rec)
    return out


def _menu(app, rec, need, frac):
    xl, side = rec["xl"], rec["side"]
    menu = [("✕ 這一邊不標", lambda old: set_side(old, xl, side, None))]
    if rec["manual"]:
        menu.append(("↺ 回到自動找的位置", lambda old: set_side(old, xl, side, "")))
    if need > 2:
        menu.append((f"找得更敏感：比雜訊高 {need / 2:g} 倍就算（現在 {need:g} 倍；所有的圖一起改）",
                     lambda old: tune(app, need=need / 2) or old))
    if need < 64:
        menu.append((f"找得更嚴格：要比雜訊高 {need * 2:g} 倍", lambda old: tune(app, need=need * 2) or old))
    if frac > 0:
        menu.append((f"前面比較小的也算（現在：至少要有那一邊最大的 {frac:.0%}）", lambda old: tune(app, frac=0.0) or old))
    else:
        menu.append((f"只算夠大的：至少要有那一邊最大的 {BIG:.0%}（前面的小突起、小台階跳過）", lambda old: tune(app, frac=BIG) or old))
    return menu


def draw(app, recs, drags=True):
    need, frac = settings(app)
    n = 0
    for rec in recs:
        if rec["x"] is None or rec["hidden"]:
            continue
        xl, side, rid = rec["xl"], rec["side"], rec["run"]
        for ax, ln in rec["where"]:
            y = _y_at(ln, rec["x"], side)
            if not np.isfinite(y):
                continue
            mk, = ax.plot([rec["x"]], [y], "D", ms=6.5, mfc=rec["color"] if rec["manual"] else "white",
                          mec="black" if rec["manual"] else rec["color"], mew=0.9 if rec["manual"] else 1.6,
                          zorder=14, gid="nohover")
            mk._lta_kink = (rid, side)
            n += 1
            if not drags:
                continue

            def to(v, old, xl=xl, side=side):
                if v * side <= 0:
                    raise ValueError("轉折點要留在 X = 0 的同一邊")
                return set_side(old, xl, side, v)
            mk.lta_drag = Drag(KEY, rid, value=to, group=("kink", rid, side, xl), menu=_menu(app, rec, need, frac),
                               tip=f"轉折點（{SIDE[side]}，{'手動' if rec['manual'] else '自動找的'}）：左右拖 = 手動指定；"
                                   "點一下用 ← → 微調；右鍵 = 不標 / 回到自動 / 調整要多明顯")
    return n


def _num(v):
    return format(v, ".5g").replace("-", "−")


def report(app, a, recs, res):
    """文字結果、⇩ CSV / ⊞ 數值表、Result.fits（→ 📈 對溫度、閘極）、一鍵按鈕。"""
    need, frac = settings(app)
    lines, any_rough = [], False
    for xl in dict.fromkeys(r["xl"] for r in recs):
        mine = [r for r in recs if r["xl"] == xl]
        name, unit = split_label(xl)
        order = mine[0]["order"]
        lines.append(f"◆ 轉折點（從 {name or 'X'} = 0 往兩邊，各自第一個斜率突然改變的地方：標在剛開始跳起來的那一點）　橫軸：{xl}")
        lines.append(f"　　怎麼算：{ORDER_TEXT[order]}，找第一個比雜訊高 {need:g} 倍"
                     + (f"、至少有那一邊最大的 {frac:.0%}" if frac > 0 else "")
                     + " 的峰，再回到沒平滑的資料定出從哪一點開始離開平台。空心 = 自動、實心 ✎ = 手動")
        rows, reps = [], []
        for rid in dict.fromkeys(r["run"] for r in mine):
            two = {r["side"]: r for r in mine if r["run"] == rid}
            cells, vals, pars = [], {}, []
            for side in (-1, 1):
                r = two.get(side)
                if r is None:
                    vals[side] = (float("nan"), 0)
                    continue
                if r["hidden"]:
                    cells.append(f"{SIDE[side]} {NONE}")
                elif r["x"] is None:
                    cells.append(f"{SIDE[side]} 沒找到")
                else:
                    rough = bool(r["found"]) and not r["found"]["sharp"]
                    any_rough = any_rough or rough
                    cells.append(f"{SIDE[side]} {'≈ ' if rough else ''}{_num(r['x'])}" + (" ✎" if r["manual"] else ""))
                    pars.append(FR.par(f"{KEY} {'+' if side > 0 else '−'}", r["x"], unit=unit, offset=True))
                vals[side] = (r["x"] if (r["x"] is not None and not r["hidden"]) else float("nan"), int(r["manual"]))
            lab = next(r["label"] for r in mine if r["run"] == rid) or f"run {rid}"
            lines.append(f"　　{lab}　" + "　".join(cells) + (f"　{unit}" if unit and pars else ""))
            T = next(r["T"] for r in mine if r["run"] == rid)
            rows.append([rid, float("nan") if T is None else float(T), vals[-1][0], vals[1][0], vals[-1][1], vals[1][1]])
            if pars:
                reps.append(FR.make(f"{KEY}（{name or 'X'}）", pars, run=rid, label=lab))
        if res is not None:
            res.export[f"{KEY}（{xl}）"] = (["run_id", "T_K", "x_neg", "x_pos", "manual_neg", "manual_pos"], rows)
            res.fits = list(getattr(res, "fits", None) or []) + reps
    if any_rough:
        lines.append("　　≈：雜訊和剛抬起來的那一段差不多大，分不出是哪一格 → 用平滑後的位置（可能差兩格左右；可以自己拖到對的地方）")
    missing = sum(1 for r in recs if r["x"] is None and not r["hidden"])
    if missing:
        lines.append(f"　　{missing} 處沒找到夠明顯的：在任何一個 ◆ 上按右鍵「找得更敏感」")
    if not recs:
        lines.append("◆ 轉折點：這張圖沒有可以找的曲線（要 20 點以上、橫軸有掃過 0 的某一邊）")
    if res is None:
        return lines
    res.text = (res.text + "\n\n" if res.text else "") + "\n".join(lines)
    acts = list(getattr(res, "actions", None) or [])
    if len({r["run"] for r in recs if r["x"] is not None and not r["hidden"]}) >= 2:
        acts.append((f"📈 {KEY}對溫度／閘極", open_vs))
    touched = sum(1 for r in recs if r["manual"] or r["hidden"])
    if touched:
        acts.append((f"↺ {KEY}全部回到自動（{touched} 處手動 / 不標）", reset))
    res.actions = acts
    return lines


def apply(app, a, items, res=None, fig=None, drags=True):
    """畫好之後叫（排版之前）：記下這張圖能不能標；開著就找、畫、寫結果。回傳找到的清單。"""
    main = fig is None
    fig = fig or app.fig
    if main:
        app._kinks = []
        app._kink_ok = available(a) and any(data_lines(ax) for ax in app._primary_axes(fig))
    if not available(a) or not is_on(app, a):
        return []
    recs = find(app, a, items, fig)
    draw(app, recs, drags=drags)
    if main:
        app._kinks = recs
        report(app, a, recs, res)
    return recs


# ---------------------------------------------------------------- 一鍵
def reset(app):
    """這張圖的 run 手動指定、不標的全部拿掉（一步 Ctrl+Z）。"""
    a = app.current.get(app.category)
    if a is None:
        return 0
    store = app.per_run.get(a.store_key, {}).get(KEY, {})
    ids = [it.run_id for it in getattr(app, "last_items", None) or [] if store.get(int(it.run_id))]
    app._begin_group()
    try:
        for rid in ids:
            app._set_raw(a.store_key, KEY, rid, "")
    finally:
        app._end_group()
    app._save_per_run()
    app.status(f"{KEY}：{len(ids)} 筆回到自動找的位置（Ctrl+Z 復原）", "ok")
    app._schedule_plot(delay=30)
    return len(ids)


def open_vs(app):
    """「📈 擬合參數對溫度、閘極」打開，直接選到轉折點。"""
    w = app.open_fit_plot()
    if w is None:
        return None
    name = next((n for n in w._names if n.startswith(f"{KEY} +")), None) or next((n for n in w._names if n.startswith(KEY)), None)
    if name:
        w.y_var.set(name)
        w.choose()
    return w
