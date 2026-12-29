"""圖上方的「處理」「輸出」兩列（v2.140.0，使用者 2026-12-24「根據選取的數據做微分、取對數…並且要能複製或匯出，由當下決定」）。

處理：平滑、減直線、減平均、對齊 0、微分、二次微分、正規化、log₁₀ 一按就好，順序自己排（core/pipeline.quick_toggle）；「原始」= 先全部放回。
輸出：先選要哪一張——現在看到的／單純疊圖（原始、不處理）／兩個都要，再選複製圖、存圖、複製數據、存 CSV。
      單純疊圖在背景另外畫（offscreen），畫面上的圖不會動。數據直接從圖上讀（core/figdata），所以每一個分析都有。
兩列放在標題下面（和「⌫ 修 noise」同一個位置），開著時提示和結果卡先收起來。
"""
from __future__ import annotations

import os
import tkinter as tk
from tkinter import filedialog, ttk

from . import theme as T
from .widgets import Flow, Pill, Tooltip, round_box
from . import shift_ui as SH
from ..core import figdata as FD
from ..core import pipeline as PL
from ..core import tmpfiles as TMP
from ..core.quiet import swallowed as _swallowed

WHAT = (("now", "現在看到的"), ("raw", "單純疊圖（原始）"), ("both", "兩個都要"))
BASE = {"1D": "曲線（IV / VI）", "2D": "色圖（量測值）+ 點擊切線"}
WINDOWS = ("5", "11", "25", "51")


# ---------------------------------------------------------------- 開、關、更新
def is_open(app, key):
    return key in getattr(app, "_work_open", ())


def toggle(app, key, on=None):
    """開 / 關「處理」（proc）或「輸出」（out）那一列。"""
    op = app.__dict__.setdefault("_work_open", set())
    on = (key not in op) if on is None else bool(on)
    if on and getattr(app, "last_items", None) is not None and not app.last_items:
        app.status("先選資料、畫出圖，再用「處理」「輸出」", "info")
        return False
    if on and key == "shift" and app.category != "1D":       # 2D 沒有哪一條線可以拖（v2.172.0：以前打得開、什麼都沒出現，還把點色圖的左鍵搶走）
        app.status("手動平移是 1D 曲線用的（點一條線上下拖）；色圖要每條對齊：「處理」→「對齊平台」或「減平均」", "info")
        return False
    if on:
        if getattr(app, "_eraser_on", False):               # 同一個位置：先關掉修 noise
            app.toggle_eraser(False)
        op.add(key)
    else:
        op.discard(key)
    show(app)
    return on


def show(app):
    """照現在開著的重建。"""
    old, app._work_bar = getattr(app, "_work_bar", None), None
    if old is not None:
        try:
            old.destroy()
        except tk.TclError:
            _swallowed()
    if getattr(app, "_work_open", None):
        acc = T.ACCENTS[app.category]
        fr = app._work_bar = tk.Frame(app._head_extra, bg=acc["soft"], padx=T.px(8), pady=T.px(3))
        fr._cat, fr._chips = app.category, {}
        if is_open(app, "proc"):
            _build_proc(app, fr, acc)
        if is_open(app, "shift") and app.category == "1D":
            line, fl = _flow(fr, acc, "平移")
            _close_label(app, line, acc, "shift").pack(side="right", anchor="n")
            fl.pack(side="left", fill="x", expand=True)
            SH.build(app, fr, acc, fl, _group)
        if is_open(app, "out"):
            _build_out(app, fr, acc)
        round_box(fr)
        refresh(app)
    app._relayout_head()
    _paint_buttons(app)
    tool = next((t for t in getattr(app, "_tools", None) or [] if isinstance(t, SH.ShiftTool)), None)
    if tool is not None:
        tool.highlight()


def _paint_buttons(app):
    for key, icon in (("proc", "pipe"), ("out", "out")):
        b = getattr(app, "_icon_btns", {}).get(icon)
        if b is not None:
            try:
                b.configure(style="SmallAccent.TButton" if is_open(app, key) else "Small.TButton")
            except tk.TclError:
                _swallowed()


def _close_label(app, parent, acc, key):
    x = tk.Label(parent, text="✕", bg=acc["soft"], fg=T.MUTED, font=T.font(10), cursor="hand2", padx=T.px(4))
    x.bind("<Button-1>", lambda e: toggle(app, key, False))
    Tooltip(x, "收起這一列（開著的處理照舊）")
    return x


def _flow(fr, acc, title):
    line = tk.Frame(fr, bg=acc["soft"])
    line.pack(fill="x")
    tk.Label(line, text=title, bg=acc["soft"], fg=acc["text"], font=T.font(9, "bold"), anchor="n").pack(side="left", padx=(0, T.px(6)), pady=T.px(4), anchor="n")
    fl = Flow(line, bg=acc["soft"], gap=T.px(4), pady=T.px(2))
    return line, fl


def _group(fl, acc):
    g = fl.group()
    g.configure(bg=acc["soft"])
    return g


def _chip(parent, text, tip, fn):
    """開關用的小標籤：開、關字一樣寬，按了旁邊的不會移位。"""
    c = Pill(parent, back=str(parent.cget("bg")), text=text, font=T.font(9, "bold"), padx=T.px(8), pady=T.px(3), cursor="hand2",
                 highlightthickness=1, highlightbackground=T.BORDER)
    c.bind("<Button-1>", lambda e: fn())
    Tooltip(c, tip)
    return c


# ---------------------------------------------------------------- 處理
def _build_proc(app, fr, acc):
    line, fl = _flow(fr, acc, "處理")
    _close_label(app, line, acc, "proc").pack(side="right", anchor="n")
    fl.pack(side="left", fill="x", expand=True)
    c = fr._chips["raw"] = _chip(_group(fl, acc), "原始", "先把所有處理放回，看量到的樣子（平滑、扣背景、B₀ 平移、修過的 noise 都先不算）；再按一次回來",
                                 lambda: app.toggle_raw())
    c.pack()
    for key, text, tip in PL.QUICK:
        g = _group(fl, acc)
        c = fr._chips[key] = _chip(g, text, tip, lambda k=key: press(app, k))
        c.pack(side="left")
        if key == "offset" and app.category == "1D":        # 自動對齊旁邊：手動調哪一筆（2D 沒有「哪一條線」可以拖，不列；v2.172.0）
            m = fr._chips["shift"] = _chip(g, "手動平移", "選一筆（點圖上那條線），上下拖、按 ↑↓ 或打數字，調整那一筆的高低。"
                                           "記在那一筆資料上，每個分析都用；可以先「對齊平台」再微調", lambda: press_shift(app))
            m.pack(side="left", padx=(T.px(4), 0))
        if key == "smooth":
            fr._win = tk.StringVar(master=fr, value="11")
            cb = ttk.Combobox(g, textvariable=fr._win, values=WINDOWS, state="readonly", width=3)
            cb.pack(side="left", padx=(T.px(2), 0))
            Tooltip(cb, "平滑用幾個點：越大越平。往上跳的那一步、窄的峰自己用小的，不會變寬；彎得很緩的地方太大還是會變鈍")
            cb.bind("<<ComboboxSelected>>", lambda e: set_window(app, fr._win.get()))
    fr._log, fr._weak = tk.BooleanVar(master=fr, value=False), tk.BooleanVar(master=fr, value=False)
    g = _group(fl, acc)
    look = dict(bg=acc["soft"], fg=T.TEXT, selectcolor=T.CARD, activebackground=acc["soft"], font=T.font(9), bd=0, highlightthickness=0)
    k = tk.Checkbutton(g, text="Y 軸 log", variable=fr._log, command=lambda: set_ylog(app, fr._log.get()), **look)
    k.pack(side="left")
    fr._logw = k
    Tooltip(k, "縱軸改成 log 刻度（色圖是 log 色階）：數字還是原本的數字。負的點在 log 軸上畫不出來")
    if app.category == "2D":                                # v2.204.0（建議 8）：一鍵，不用開色階視窗調 gamma
        k = fr._weakw = tk.Checkbutton(g, text="看弱的結構", variable=fr._weak, command=lambda: (app.toggle_weak(), refresh(app)), **look)
        k.pack(side="left", padx=(T.px(4), 0))
        Tooltip(k, "顏色多留給小的值：弱的線、暗的地方比較看得出來。數值、上下限都不變，色條的刻度會跟著變；要細調按「色階」")
    b = ttk.Button(_group(fl, acc), text="詳細…", style="Small.TButton", width=0, command=app.open_pipeline)
    b.pack()
    Tooltip(b, "每一步的參數、順序、範本；裁切範圍、和另一筆相減、對稱化、lock-in 換算也在裡面")
    fr._flow = fl                                           # 會出現、消失的提醒放在最後面：前面的按鈕不會被推來推去（v2.172.0）
    fr._twice = tk.Label(_group(fl, acc), text="", bg=acc["soft"], fg=T.WARNING, font=T.font(9, "underline"), cursor="hand2")
    fr._twice.bind("<Button-1>", lambda e: app.features.select(BASE[app.category]))
    Tooltip(fr._twice, "現在這個分析本來就會微分，處理又先微分一次 → 等於多微一次。按這裡換成單純的曲線（色圖），微分交給這裡就好")
    fr._same = tk.Label(_group(fl, acc), text="", bg=acc["soft"], fg=T.MUTED, font=T.font(9))
    Tooltip(fr._same, lambda: _same_tip(app, fr))


def _same_tip(app, fr):
    t = str(fr._same.cget("text"))
    out = []
    if "微分後" in t:
        out.append("減平均、對齊平台只是把一條線整條上下移（減掉一個數字）。微分看的是斜率，整條上下移斜率不變，所以現在這張圖看起來和沒開一樣；換成量測值的圖就看得到")
    if "平滑" in t:
        p = getattr(app, "_smooth_part", None) or 0.0
        out.append(f"平滑抹掉的雜訊只有{'顏色' if app.category == '2D' else '縱軸'}範圍的 {100 * p:.2g} %，眼睛看不出來（數字還是有變乾淨）。"
                   + ("要看弱的結構：勾右邊的「看弱的結構」，或按「色階」把上限拉低" if app.category == "2D" else "要看小的結構：把縱軸範圍縮小，或勾「Y 軸 log」"))
    return "\n".join(out)


def press_shift(app):
    """「手動平移」：原始資料模式開著 → 先關掉（原始的時候本來就沒有平移）。"""
    if getattr(app, "raw_mode", False) and not is_open(app, "shift"):
        app.toggle_raw(False)
    toggle(app, "shift")


DERIV_ONLY = ("微分 dV/dI · dI/dV", "色圖（微分")          # 圖上只有微分後的東西的分析


def unseen(app, st):
    """開著、可是微分後看不出差別的處理（每條減一個數字）→ ["減平均", …]。後面有正規化、log 的話數字會變，不算。"""
    a = app.current.get(app.category)
    if a is None or st.get("raw") or st.get("norm") or st.get("log") or not (st.get("deriv") or st.get("deriv2") or a.name.startswith(DERIV_ONLY)):
        return []
    from ..core.pipeline import SUBMEAN, active_steps
    whole = any(q["key"] == "submean" and q.get("how", SUBMEAN[0]) in SUBMEAN[:2] for q in active_steps(getattr(app, "_pipeline", None), app.category))
    return (["減平均"] if st.get("submean") and whole else []) + (["對齊平台"] if st.get("offset") else [])


SEEN = 0.012                       # 平滑改變的大小不到顏色（縱軸）範圍的這個比例 = 眼睛看不出來


def smooth_change(app, items):
    """「平滑」把現在這張圖改變了多少：占顏色範圍（2D）、縱軸範圍（1D）的比例；沒開平滑、圖上畫的不是資料本身 → None（v2.203.0）。
    挑幾條出來，有平滑、沒平滑各算一次；使用者按了平滑覺得沒差別時，要說得出是雜訊本來就小。"""
    import numpy as np
    cat, a = app.category, app.current.get(app.category)
    steps = PL.active_steps(getattr(app, "_pipeline", None), cat)
    bare = [st for st in steps if st["key"] != "smooth"]
    if a is None or getattr(app, "raw_mode", False) or len(bare) == len(steps) or not items or not (a.name == BASE.get(cat) or a.name.startswith(DERIV_ONLY)):
        return None
    if any(st["key"] in ("ref", "lockin") or PL._is_col(st) for st in steps):
        return None
    from ..core.measurement import si_scale
    it, out = items[0], []
    if cat == "2D":
        m = it.raw_map()
        Z, F = np.asarray(m.z.values, float), np.asarray(m.fast.values, float)
        rows = [(F[k], Z[k]) for k in sorted({int(q) for q in np.linspace(0, len(Z) - 1, 8)})]
        unit = m.fast.unit
    else:
        c = it.ds.curve(it.measured)
        rows, unit = [(np.asarray(c.x.values, float), np.asarray(c.y.values, float))], c.x.unit
    xs, steps = si_scale(rows[0][0], unit)[0], PL.with_spikes(steps, m.z if cat == "2D" else c.y)
    again = a.name.startswith(DERIV_ONLY) and not any(st["key"] == "deriv" for st in steps) and not getattr(m.z if cat == "2D" else c.y, "d_order", 0)
    for x, y in rows:
        two = []
        for use in (steps, bare):
            x1, y1 = PL.run_1d(x, y, use, x_scale=xs)
            two.append(PL._slopes(x1, y1)[1] if again else y1)
        out.append(two)
    diff, now = np.concatenate([p - q for p, q in out]), np.concatenate([q for _p, q in out])
    diff, now = np.abs(diff[np.isfinite(diff)]), now[np.isfinite(now)]
    if diff.size < 20:
        return None
    lo, hi = np.percentile(now, [1, 99])
    return float(np.percentile(diff, 90) / (hi - lo)) if hi > lo else None


def press(app, key):
    """按一個處理：開 ↔ 關（可以 Ctrl+Z）。原始資料模式開著 → 先關掉，不然看不到效果。"""
    if getattr(app, "raw_mode", False):
        app.toggle_raw(False)
    win = None
    fr = getattr(app, "_work_bar", None)
    if key == "smooth" and fr is not None and hasattr(fr, "_win"):
        win = fr._win.get()
    if key == "log" and not PL.quick_state(app._pipeline, app.category)["log"] and _ylog(app):
        set_ylog(app, False)                                # 取過 log 的數字再放 log 軸：負的全部不見
    new = PL.quick_toggle(getattr(app, "_pipeline", None), key, app.category, win)
    app.set_pipeline(new)
    refresh(app)
    return PL.quick_state(new, app.category).get(key)


def set_window(app, w):
    pipe = PL.normalize(getattr(app, "_pipeline", None))
    if PL.quick_state(pipe, app.category)["smooth"]:
        for st in pipe["steps"]:
            if st["key"] == "smooth" and st["on"]:
                st["window"] = str(w)
        app.set_pipeline(pipe)
    else:
        press(app, "smooth")


def _ylog(app):
    try:
        return bool(app.gen_vars["ylog"].get())
    except (AttributeError, KeyError, tk.TclError):
        return False


def set_ylog(app, on):
    if on and PL.quick_state(getattr(app, "_pipeline", None), app.category)["log"]:
        app.set_pipeline(PL.quick_toggle(app._pipeline, "log", app.category))
    app.gen_vars["ylog"].set(bool(on))
    app._commit_general()
    refresh(app)


def refresh(app):
    """設定變了（這裡按的、別的地方改的、Ctrl+Z）：開關的顏色、文字跟著。1D ↔ 2D 顏色不同 → 重建。"""
    fr = getattr(app, "_work_bar", None)
    if fr is None:
        return
    try:
        if fr._cat != app.category:
            show(app)
            return
        acc = T.ACCENTS[app.category]
        raw = bool(getattr(app, "raw_mode", False))
        if is_open(app, "proc"):
            st = dict(PL.quick_state(getattr(app, "_pipeline", None), app.category), raw=raw, shift=is_open(app, "shift"))
            for key, c in fr._chips.items():
                on = st.get(key) and (key == "raw" or not raw)
                c.configure(bg=acc["main"] if on else T.CARD, fg=acc.get("on", "white") if on else (T.FAINT if raw and key != "raw" else T.TEXT))
            win = next((q["window"] for q in PL.normalize(getattr(app, "_pipeline", None))["steps"] if q["key"] == "smooth"), None)
            if win:
                fr._win.set(str(win))
            a = app.current.get(app.category)
            can = a is not None and app._general_map(a)["ylog"] is not None
            twice = a is not None and not raw and (st["deriv"] or st["deriv2"]) and any(w in a.name for w in ("微分", "dV/dI", "轉折", "MAR"))
            fr._twice.configure(text="⚠ 這個分析自己會再微分：換成曲線" if twice else "")
            (fr._twice.pack if twice else fr._twice.pack_forget)()
            none = unseen(app, st)
            part = getattr(app, "_smooth_part", None) if st.get("smooth") and not raw else None
            say = ([f"{'、'.join(none)}：微分後看不出差別"] if none else []) + (["平滑：雜訊本來就很小，看不出差別"] if part is not None and part < SEEN else [])
            fr._same.configure(text="ⓘ " + "；".join(say) if say else "")
            (fr._same.pack if say else fr._same.pack_forget)()
            fr._flow.reflow()                               # 出現、消失 Tk 不會通知排版：自己叫，不然會留一塊空的、或整個沒出現
            fr._logw.configure(state="normal" if can else "disabled")
            fr._log.set(_ylog(app) if can else False)
            fr._weak.set(app.weak_on())
            if getattr(fr, "_weakw", None) is not None:      # log 色階開著：小的值已經放大了，兩個不一起用
                fr._weakw.configure(state="disabled" if _ylog(app) else "normal")
        SH.refresh(app)
        if is_open(app, "out"):
            fr._now_tip = _now_text(app)
        _notes(app, fr, acc)
    except tk.TclError:
        _swallowed()


def _notes(app, fr, acc):
    """這幾筆要先注意的（電壓頂到上限、減平均的假位移）：這兩列開著時「一鍵」那一列收起來了，寫在這裡。"""
    from .widgets import one_line
    note = (getattr(app, "_curve_notes", None) or [None])[0]
    old = getattr(fr, "_note_row", None)
    if old is not None and getattr(old, "_text", None) == (note[0] if note else None):
        return
    if old is not None:
        old.destroy()
        fr._note_row = None
    if note is None:
        return
    row = fr._note_row = tk.Frame(fr, bg=acc["soft"])
    row._text = note[0]
    row.pack(fill="x", pady=(T.px(2), 0))
    b = ttk.Button(row, text=note[1], style="Small.TButton", width=0, command=note[2])
    b.pack(side="right", padx=(T.px(6), 0))
    Tooltip(b, note[0])
    lab = tk.Label(row, text="", bg=acc["soft"], fg=T.WARNING, font=T.font(9), anchor="w", width=1)
    lab.pack(side="left", fill="x", expand=True)
    one_line(lab, note[0])
    Tooltip(lab, note[0])


# ---------------------------------------------------------------- 輸出
def _now_text(app):
    try:
        tags = ["原始"] if app.raw_mode else app.proc_tags(items=getattr(app, "last_items", None))
    except Exception:
        tags = []
    t = "、".join(tags)
    return "現在看到的" + (f"（{t if len(t) <= 14 else t[:13] + '…'}）" if t else "")


def _build_out(app, fr, acc):
    line, fl = _flow(fr, acc, "輸出")
    _close_label(app, line, acc, "out").pack(side="right", anchor="n")
    fl.pack(side="left", fill="x", expand=True)
    fr._what = tk.StringVar(master=fr, value="now")
    tips = {"raw": "同樣選的這幾筆，只疊原始的曲線（色圖 = 量到的值），不做任何處理；畫面上的圖不會動",
            "both": "複製圖：左邊原始、右邊現在看到的；存圖：存兩個檔；數據：兩份左右並排"}
    for k, text in WHAT:
        r = tk.Radiobutton(_group(fl, acc), text=text, value=k, variable=fr._what, bg=acc["soft"], fg=T.TEXT, selectcolor=T.CARD,
                           activebackground=acc["soft"], font=T.font(9), bd=0, highlightthickness=0)
        r.pack()
        Tooltip(r, (lambda: getattr(fr, "_now_tip", "") + "：畫面上這張圖，現在的分析、處理、範圍") if k == "now" else tips[k])
    g = _group(fl, acc)
    for text, tip, fn in (("⧉ 複製圖", "貼到 PowerPoint、Word（Ctrl+V）", copy_figure), ("⬇ 存圖…", "PNG、PDF、SVG、HTML；大小照「存圖大小」", save_figure),
                          ("⧉ 複製數據", "圖上每一條線的數字：直接貼進 Excel、Origin。橫軸一樣 → 共用一欄；不一樣 → 每一筆自己的 X、Y。"
                                       "不含疊圖平移；藏起來的線不算", copy_data),
                          ("⇩ 存數據…", "和「複製數據」一樣的內容，存成 CSV", save_data)):
        b = ttk.Button(g, text=text, style="Small.TButton", width=0, command=lambda f=fn: f(app, fr._what.get()))
        b.pack(side="left", padx=(0, T.px(3)))
        Tooltip(b, tip)
    b = ttk.Button(_group(fl, acc), text="論文圖…", style="SmallAccent.TButton", width=0, command=lambda: app.open_paper())      # v2.194.0
    b.pack()
    Tooltip(b, "放進論文的圖：形狀、大小（公分）、字型、框線、刻度、每條線、圖例都能改，左邊看到的就是存出來的樣子。畫面上的圖不會動")
    b = ttk.Button(_group(fl, acc), text="放進別的地方 ▾", style="Small.TButton", width=0)
    b.configure(command=lambda: app._popup_menu_at(app._group_menu_build("out"), b))
    b.pack()
    Tooltip(b, "簡報籃、論文圖板、互動 HTML、Python 程式碼、方法段落、成果庫、傳給 Magic Tool")


def base_analysis(app):
    return next((a for a in app.analyses[app.category] if a.name == BASE.get(app.category)), None)


def offscreen(app, raw=False, data=False, again=False):
    """again = 照畫面上這一次的（同樣那幾筆、背景算好的結果直接用，不重算；論文圖，v2.194.1）。在背景另外畫一張：raw = 單純疊圖（同樣選的幾筆、不處理）；data = 給數據用，把疊圖平移拿掉。回傳 fig。畫面、設定都不變。"""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from ..core import spikes as SP
    from . import style as ST
    cat = app.category
    cur, was_raw = app.current[cat], app.raw_mode
    a = (base_analysis(app) or cur) if raw else cur
    fig = Figure(figsize=tuple(app.fig.get_size_inches()), dpi=100, layout="constrained")
    FigureCanvasAgg(fig)
    fig._lta_legend = app.gui_settings.get("legend_place", "auto")
    want = {int(it.run_id) for it in app.last_items}
    try:
        app.current[cat] = a
        if raw:
            app.raw_mode = True
            SP.pause(True)
        items = [it for it in app._items() if int(it.run_id) in want] or list(app.last_items)
        done = getattr(app, "_shown_with", None) if again else None
        done = done if done and done[0] is a and done[1] is app.last_items else None
        if done:
            items = list(app.last_items)
        if not a.multi:
            items = items[:1]
        p = dict(app._plot_params())
        if done and done[2] is not None:
            p["_data"] = done[2]
        off = app._general_map(a)["offset"]
        if data or raw:
            if off:
                p[off] = 0.0
            if "item_offset" in p:
                p["item_offset"] = {}
        res = app._render(fig, a, items, p)
        try:
            app._restore_cuts(res, a, items)
        except Exception:
            _swallowed()
        ST.apply_style(fig, app.plot_style)
        app._apply_clims(fig)
        if not raw:
            app._apply_fallback_log(a, fig)
            app._apply_ranges(a, fig)
        app._apply_end_labels(a, items, fig)
        if getattr(fig, "_suptitle", None) is None:
            t = app.auto_title(items)
            short, _foot = app._short_title(t, items) if t else ("", "")
            if short or t:
                fig.suptitle(short or t, fontsize=11, wrap=True)
        if raw and cat == "2D":                             # 單純的色圖：不要切線那幾張
            from . import panels as PN
            gs = PN.groups(fig)
            if len(gs) > 1:
                fig._lta_keep = PN.Keep(fig, [0])
                fig._lta_keep.__enter__()
        return fig
    finally:
        app.current[cat] = cur
        if raw:
            app.raw_mode = was_raw
            SP.pause(was_raw)


def _ready(app):
    if app.result is None or not getattr(app, "last_items", None):
        app.status("先選資料、畫出圖", "warn")
        return False
    return True


def _fail(app, what, e):
    import traceback
    traceback.print_exc()
    app.status(f"{what}沒有成功：{e}", "error")
    return False


def copy_figure(app, what="now"):
    if not _ready(app):
        return False
    if what == "now":
        return app.copy_figure()
    from . import clipboard
    tmp = TMP.mkdtemp(prefix="lta_clip_")
    try:
        png = os.path.join(tmp, "raw.png")
        app._export_figure(offscreen(app, raw=True), png)
        if what == "both":
            from PIL import Image
            now = os.path.join(tmp, "now.png")
            app._export_figure(app.fig, now)
            a, b = Image.open(png).convert("RGB"), Image.open(now).convert("RGB")
            h = max(a.height, b.height)
            im = Image.new("RGB", (a.width + b.width + 40, h), "white")
            im.paste(a, (0, (h - a.height) // 2))
            im.paste(b, (a.width + 40, (h - b.height) // 2))
            png = os.path.join(tmp, "both.png")
            im.save(png, dpi=(app.settings.get("dpi", 300),) * 2)
            app.canvas.draw_idle()
        ok, msg = clipboard.copy_image(png)
    except Exception as e:
        TMP.remove(tmp)
        return _fail(app, "複製", e)
    app.root.after(60000, lambda: TMP.remove(tmp))
    app.status(f"{msg}：" + ("單純疊圖（原始）" if what == "raw" else "左邊原始、右邊現在看到的") + " → 到 PowerPoint / Word 按 Ctrl+V" if ok else msg,
               "ok" if ok else "error")
    return ok


def _raw_name(app):
    ids = [it.run_id for it in app.last_items]
    return (f"run{ids[0]}" if len(ids) == 1 else f"run{min(ids)}-{max(ids)}_{len(ids)}runs") + "_原始"


def save_figure(app, what="now", path=None):
    """path：測試、程式用（不問位置）；「兩個都要」時原始那張存在旁邊，檔名多「_原始」。"""
    if not _ready(app):
        return None
    if what == "now" and path is None:
        return app.save_figure()
    if path is None:
        path = filedialog.asksaveasfilename(title="存圖", initialdir=app._fig_dir(), initialfile=(_raw_name(app) if what == "raw" else app._default_name()) + ".png",
                                            defaultextension=".png", filetypes=[("PNG", "*.png"), ("PDF", "*.pdf"), ("SVG", "*.svg"), ("JPEG", "*.jpg")])
        if not path:
            return None
    out = []
    try:
        if what in ("now", "both"):
            app._export_figure(app.fig, path)
            app.canvas.draw_idle()
            out.append(path)
        if what in ("raw", "both"):
            stem, ext = os.path.splitext(path)
            q = path if what == "raw" else stem + "_原始" + ext
            app._export_figure(offscreen(app, raw=True), q)
            out.append(q)
    except Exception as e:
        _fail(app, "存圖", e)
        return None
    app.status("已存圖：" + "、".join(os.path.basename(p) for p in out) + f"　在 {os.path.dirname(path)}", "ok")
    return out


def table(app, what="now"):
    """要輸出的數據：(header, rows, 說明)；沒有 → ([], [], "")。"""
    out, notes = None, []
    for k in (("raw", "now") if what == "both" else (what,)):
        if k == "raw":
            fig = offscreen(app, raw=True, data=True)
        else:
            fig = offscreen(app, data=True) if _shifted(app) else app.fig
        tabs = FD.tables(fig)
        if not tabs:
            continue
        got = FD.to_rows(tabs, "原始 " if k == "raw" and what == "both" else "")
        out = got if out is None else FD.beside(out, got)
        notes.append(("原始：" if k == "raw" else "") + FD.describe(tabs))
    return (*out, "；".join(notes)) if out else ([], [], "")


def _shifted(app):
    """畫面上的線有沒有疊圖平移（數據要給沒有平移的）。"""
    try:
        a = app.current[app.category]
        p, off = app._params(), app._general_map(a)["offset"]
        return bool(float(p.get(off) or 0) if off else 0) or any(float(v or 0) for v in (p.get("item_offset") or {}).values())
    except Exception:
        _swallowed()
        return False


def copy_data(app, what="now"):
    if not _ready(app):
        return ""
    try:
        header, rows, note = table(app, what)
    except Exception as e:
        _fail(app, "複製數據", e)
        return ""
    if not rows:
        app.status("這張圖上沒有可以複製的數據（3D 圖、只有文字的圖）", "warn")
        return ""
    text = FD.as_tsv(header, rows)
    app.root.clipboard_clear()
    app.root.clipboard_append(text)
    app.status(f"⧉ 已複製數據（{note}，{len(rows)} 列 × {len(header)} 欄，單位和圖上一樣）：到 Excel、Origin 按 Ctrl+V", "ok")
    return text


def save_data(app, what="now", path=None):
    if not _ready(app):
        return None
    try:
        header, rows, note = table(app, what)
    except Exception as e:
        _fail(app, "存數據", e)
        return None
    if not rows:
        app.status("這張圖上沒有可以存的數據（3D 圖、只有文字的圖）", "warn")
        return None
    if path is None:
        name = _raw_name(app) if what == "raw" else app._default_name()
        path = filedialog.asksaveasfilename(title="存數據（CSV）", initialdir=app._fig_dir(), initialfile=f"{name}_數據.csv", defaultextension=".csv",
                                            filetypes=[("CSV", "*.csv")])
        if not path:
            return None
    write_csv(path, header, rows)
    app.status(f"⇩ 已存數據（{note}，{len(rows)} 列）：{path}", "ok")
    return path


def write_csv(path, header, rows):
    import csv
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


# ---------------------------------------------------------------- 看圖之前先提醒
def checks(app, items):
    """這幾筆有沒有要先說的：[(文字結果那一行, 一鍵按鈕文字, 動作)]。只看 1D、I→V；最多看 40 筆。"""
    from ..core import curvecheck as CC
    from ..core.measurement import si_scale
    if app.category != "1D" or getattr(app, "raw_mode", False):
        return []
    steps = {st["key"]: st for st in PL.active_steps(getattr(app, "_pipeline", None), "1D")}
    out, curves, flats = [], [], []
    for it in items[:40]:
        try:
            c = it.ds.curve(it.measured)
        except (ValueError, KeyError, TypeError, NotImplementedError):
            continue
        if c.x.unit != "A" or c.y.unit != "V":
            continue
        curves.append((it, c))
        got = None if "crop" in steps or "unclip" in steps else CC.flat_ends(c.x.values, c.y.values)
        if got:
            flats.append((it, got))
    if flats:
        s, u = si_scale([max(abs(float(v)) for v in curves[0][1].x.values if v == v)], "A")
        lv, vu = si_scale([max(g[2] for _it, g in flats)], "V")
        side = []
        for k, sign in ((0, "負"), (1, "正")):
            v = sorted(abs(g[k]) for _it, g in flats if g[k] is not None)
            if v:
                side.append(f"{sign}向超過約 {v[0] / s:.3g}" + (f"–{v[-1] / s:.3g}" if v[-1] > 1.02 * v[0] else "") + f" {u}")
        out.append((f"⚠ {len(flats)} 筆（run {'、'.join(str(it.run_id) for it, _g in flats[:6])}{'…' if len(flats) > 6 else ''}）{'、'.join(side)} 之後，電壓停在 "
                    f"{max(g[2] for _i, g in flats) / lv:.3g} {vu} 不動：多半是電源的電壓上限（compliance）或電表量程，不是樣品；那一段不要拿去算斜率、微分、擬合",
                    "✂ 拿掉頂到上限的那幾段", lambda: add_step(app, "unclip")))
    st = steps.get("submean") or (steps.get("offset") if str((steps.get("offset") or {}).get("how", "")).startswith("平均") else None)
    if st is not None and len(curves) > 1:
        act = PL.active_steps(app._pipeline, "1D")
        pre = [q for q in act[:act.index(st)] if q["key"] in ("crop", "unclip", "smooth", "bg", "symx")]       # 減平均之前做過的先做，數字才和圖上一樣
        got = CC.mean_shift([PL.run_1d(c.x.values, c.y.values, pre, si_scale(c.x.values, "A")[0])[:2] for _it, c in curves])
        if got:
            lv, vu = si_scale([got[0]], "V")
            out.insert(0, (f"⚠ 「減平均」把超導平台推開了：平台之間差到 {got[0] / lv:.3g} {vu}（原本只差 {got[1] / lv:.3g} {vu}）。"
                        "往上跳的位置、掃的範圍不一樣，每條的平均就不一樣。要對齊請用「對齊平台」",
                        "改用「對齊平台」（不要減平均）", lambda: plateau_not_mean(app)))
    return out


def add_step(app, key):
    """打開（或加上）一個處理步驟，放在該在的位置。"""
    pipe = PL.normalize(getattr(app, "_pipeline", None))
    if not any(st["key"] == key for st in PL.active_steps(pipe, app.category)):
        app.set_pipeline(PL.quick_toggle(pipe, key, app.category))
    refresh(app)


def plateau_not_mean(app):
    pipe = PL.normalize(app._pipeline)
    for st in pipe["steps"]:
        if st["key"] in ("submean", "offset"):
            st["on"] = False
    pipe = PL.quick_toggle(pipe, "offset", app.category)
    for st in pipe["steps"]:
        if st["key"] == "offset" and st["on"]:
            st["how"] = PL.PLATEAU
    app.set_pipeline(pipe)
