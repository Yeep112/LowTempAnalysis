"""清單上面「只看」那一列：這個檔案裡真的有的溫度、磁場、閘極，點一下只列那幾筆（v2.216.0，使用者 2026-12-31 傳來的介面技巧：Chip）。

以前要只看某個溫度，得知道搜尋框可以打 T=0.35；那一行說明一直佔著位置。現在換成可以直接點的：點一下只看、再點一下拿掉，好幾個一起點 = 都列出來。
點了等於幫你在搜尋框打字（T=0.35|0.8），所以按 Enter 全部疊圖、記住的搜尋、清掉（Esc）都照舊。
值只從名稱和清單已經有的溫度來，不讀數據。JDE、描線那幾頁參數區本來就有一列溫度，這裡就不重複出現。
"""
from __future__ import annotations

import tkinter as tk
from collections import Counter

from . import theme as T
from .widgets import Pill, Tooltip, one_line, text_width
from ..core.quiet import swallowed as _swallowed
from ..core import runfilter as RF

MENU_MOST = 60                                            # 選單最多列這麼多個（再多就用搜尋框打範圍）


def _same(key):
    """同一類的鍵：Bx、By、Bz、B 都是磁場。"""
    return "B" if RF._FIELD_KEY.fullmatch(key) else key.upper()


def facets(runs):
    """[(代號, 名稱, [(值, 顯示的字, 幾筆)…])]：兩個值以上才有，照溫度、磁場、閘極的順序。值 = 搜尋框裡 = 後面的字。"""
    out = []
    temps = Counter(t for t in (RF._t3(r) for r in runs) if t is not None)
    if len(temps) > 1:
        out.append(("T", "溫度", [(f"{t:g}", f"{t:g} K", n) for t, n in sorted(temps.items())]))      # 和清單的 T (K) 那一欄同樣的寫法
    seen = {}
    for r in runs:
        for ax, t, v, u in RF.field_settings(RF._name(r)):
            seen.setdefault(ax, Counter())[(round(t, 9), f"{v:g}{u}", f"{v:g} {u}".replace("-", "−"))] += 1
    for ax, vals in sorted(seen.items()):
        if len(vals) > 1:
            out.append((f"B{ax}", f"B{ax}", [(txt, show, n) for (_t, txt, show), n in sorted(vals.items())]))
    seen = {}
    for r in runs:
        for k, v in RF.voltage_settings(RF._name(r)):
            seen.setdefault(k, Counter())[round(v, 6)] += 1
    for k, vals in sorted(seen.items()):
        if len(vals) > 1:
            out.append((k, k, [(f"{v:g}", f"{v:g} V".replace("-", "−"), n) for v, n in sorted(vals.items())]))
    return out


def chosen(text, key, vals):
    """搜尋框現在的字，這一類選了哪幾個值 → {值}（打的是範圍也看得出來）。沒有這一類的條件 → 空的。"""
    cond = next((c for c in (RF.value_condition(t) for t in str(text or "").split()) if c is not None and _same(c.key) == _same(key)), None)
    if cond is None:
        return set()
    name = (lambda v: "") if key == "T" else (lambda v: f"{key}={v}")
    return {v for v, _s, _n in vals if cond.match(name(v), float(v) if key == "T" else None)}


def toggled(text, key, vals, value, only=False):
    """點了 value 之後搜尋框的字：別的條件留著，這一類換成現在選的那幾個；全部拿掉就沒有這一類。only：只留這一個。"""
    now = chosen(text, key, vals)
    now = ({value} if now != {value} else set()) if only else now ^ {value}
    keep = [t for t in str(text or "").split() if not (RF.value_condition(t) is not None and _same(RF.value_condition(t).key) == _same(key))]
    picked = [v for v, _s, _n in vals if v in now]
    return " ".join(keep + ([f"{key}={'|'.join(picked)}"] if picked else []))


def build(app, parent):
    row = app._cond_row = tk.Frame(parent, bg=T.CARD)
    app._cond_sig, app._cond_lab, app._cond_pills = None, {}, []
    row.bind("<Configure>", lambda e: _later(app), add="+")
    return row


def _later(app):
    if getattr(app, "_cond_job", None) is None and not app._dead:
        app._cond_job = app.root.after(40, lambda: _redo(app))


def _redo(app):
    app._cond_job = None
    if not app._dead and app._cond_row.winfo_manager():
        refresh(app)


def wanted(app):
    """這一頁要列的：參數區沒有自己的溫度那一列、有兩個以上的值可以分。"""
    if app.db is None or getattr(app, "_only_sel", None) is not None:
        return []
    from . import pairbar
    if pairbar.shown(app):
        return []
    return facets(app._visible_runs(search=False))


def refresh(app):
    """清單重填了、搜尋框的字變了、換了一頁：重畫那一列（內容沒變就不動）。回傳有沒有可以點的。
    這一頁不用的時候同一個位置寫搜尋的寫法（以前就有的那一行）：高度一樣，換功能時清單才不會上下跳。矮的螢幕沒有這一列（多一列給清單）。"""
    row = getattr(app, "_cond_row", None)
    if row is None:
        return False
    try:
        if app._small_screen():
            if row.winfo_manager():
                row.pack_forget()
            return False
        if not row.winfo_manager():
            row.pack(fill="x", after=app._search_row, pady=(T.px(2), 0))
        got = wanted(app)
        if not got:
            if app._cond_sig != ("hint", T.CARD):
                app._cond_sig = ("hint", T.CARD)
                _hint(app, row)
            return False
        text, W = app.filter_var.get(), row.winfo_width()
        acc = T.ACCENTS[app.category]
        sig = (tuple((k, tuple(v), frozenset(chosen(text, k, v))) for k, _n, v in got), W if W > 1 else 0, acc["main"], T.CARD)
        if sig != app._cond_sig:
            app._cond_sig = sig
            _fill(app, row, got, text, W, acc)
        return True
    except tk.TclError:
        _swallowed()
        return False


def _hint(app, row):
    for w in row.winfo_children():
        w.destroy()
    app._cond_lab, app._cond_pills = {}, []
    tall = Pill(row, text="", bg=T.CARD, font=T.font(9), pady=T.px(2))      # 和標籤一樣高
    tall.pack(side="right")
    tk.Label(row, text="", bg=T.CARD, font=T.font(9), padx=0).pack(side="right")      # 「只看」那兩個字的高度：Mac 上它比標籤高一點
    lab = tk.Label(row, text="", bg=T.CARD, fg=T.FAINT, font=T.font(8), anchor="w", justify="left", width=1)
    lab.pack(side="left", fill="x", expand=True)
    Tooltip(lab, getattr(app._filter_entry, "_lta_tip").text)
    one_line(lab, app._search_ex_text)


def _fill(app, row, got, text, W, acc):
    for w in row.winfo_children():
        w.destroy()
    app._cond_lab, app._cond_pills = {}, []
    font = T.font(9)
    pad = T.px(8)
    probe = Pill(row, text="0", bg=T.SUBTLE, font=font, padx=pad, pady=T.px(2))
    rim = probe.winfo_reqwidth() - text_width(font, "0") + T.px(4)      # 字以外要多寬：問真的（圓角的底圖比字寬一點）
    probe.destroy()
    wide = lambda s: text_width(font, s) + rim      # noqa: E731

    def pill(txt, on, cmd, tip, side="left"):
        p = Pill(row, text=txt, bg=acc["main"] if on else T.SUBTLE, fg=acc.get("on", "#ffffff") if on else T.TEXT, font=font, padx=pad, pady=T.px(2), cursor="hand2")
        p.pack(side=side, padx=(0, T.px(4)) if side == "left" else (T.px(4), 0))
        p.bind("<Button-1>", lambda e: cmd(p, e))
        Tooltip(p, tip)
        app._cond_pills.append(p)
        return p
    head = tk.Label(row, text="只看", bg=T.CARD, fg=T.MUTED, font=font, padx=0)
    head.pack(side="left", padx=(T.px(2), T.px(6)))
    room = (W if W > T.px(120) else T.px(420)) - head.winfo_reqwidth() - T.px(10)
    for key, name, vals in reversed(got[1:]):                   # 第二類以後：一類一顆選單，靠右
        on = chosen(text, key, vals)
        txt = f"{name} {len(on)} 個 ▾" if len(on) > 1 else f"{next(s for v, s, _n in vals if v in on)} ▾" if on else f"{name} ▾"
        pill(txt, bool(on), lambda p, e, a=(key, vals): popup(app, p, *a), f"{name}：這些 run 有 {len(vals)} 個不同的值，點一下選（可以選好幾個）", side="right")
        room -= wide(txt)
    key, name, vals = got[0]
    on = chosen(text, key, vals)
    more = lambda n: f"＋{n} ▾"      # noqa: E731
    fit = 0
    for k in range(len(vals), 0, -1):                          # 放得下幾個：放不下的在最後一顆選單裡
        need = sum(wide(s) for _v, s, _n in vals[:k]) + (wide(more(len(vals) - k)) if k < len(vals) else 0)
        if need <= room:
            fit = k
            break
    for v, s, n in vals[:fit]:
        app._cond_lab[v] = pill(s, v in on, lambda p, e, v=v: press(app, key, vals, v, only=bool(e.state & 0x4) if e is not None else False),
                                f"{name} {s}：{n} 筆。點一下只看這些，再點一下拿掉；好幾個一起點 = 都列出來（Ctrl + 點 = 只留這一個）")
    if fit < len(vals):
        hid = [v for v, _s, _n in vals[fit:] if v in on]
        pill(more(len(vals) - fit) if fit else f"{name} ▾", bool(hid), lambda p, e: popup(app, p, key, vals), f"其他的{name}")


def press(app, key, vals, value, only=False):
    """點了一個值 → 搜尋框的字跟著變（清單自己會重列）。"""
    app.filter_var.set(toggled(app.filter_var.get(), key, vals, value, only))
    return app.filter_var.get()


def menu(app, key, vals):
    """一類的選單（只建，不跳出來：自我測試用這個）。"""
    m = tk.Menu(app.root, tearoff=0)
    on = chosen(app.filter_var.get(), key, vals)
    for v, s, n in vals[:MENU_MOST]:
        m.add_command(label=f"{'✓ ' if v in on else '　 '}{s}（{n} 筆）", command=lambda v=v: press(app, key, vals, v))
    if len(vals) > MENU_MOST:
        m.add_command(label=f"還有 {len(vals) - MENU_MOST} 個：搜尋框打範圍，例如 {key}={vals[0][0]}..{vals[-1][0]}", state="disabled")
    if on:
        m.add_separator()
        m.add_command(label="全部都看", command=lambda: app.filter_var.set(" ".join(
            t for t in app.filter_var.get().split() if not (RF.value_condition(t) is not None and _same(RF.value_condition(t).key) == _same(key)))))
    return m


def popup(app, at, key, vals):
    m = menu(app, key, vals)
    try:
        m.tk_popup(at.winfo_rootx(), at.winfo_rooty() + at.winfo_height() + T.px(2))
    finally:
        try:
            m.grab_release()
        except tk.TclError:
            _swallowed()
    return "break"
