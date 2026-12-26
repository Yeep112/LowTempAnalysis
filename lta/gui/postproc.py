"""再處理（v2.156.0）：對畫面上的曲線再微分 / 取 log / 取絕對值 / 平滑，不用切到別的功能。

使用者 2026-12-25：「想對做到一半的這種圖或是其他種類分析到一半的圖做進一步分析，例如再微分或是取 log…
不用一定要到特定介面才能處理數據」；12-26 貼回建議清單：「沒做的都做」。

圖上方「輔助：」那一列的「＋ 再處理 ▾」：選一步就加在後面（最多四步，順序 = 選的順序），每個功能各自記。
做法和 ◆ 轉折點一樣是「畫好之後」：只改畫面上那幾條資料的線（y 值、Y 軸名稱、Y 範圍），不改資料、不重算這個功能自己的結果。所以：
  - 這個功能自己畫的記號、擬合線、文字（位置是照原本的 y 放的）在有再處理時先藏起來；垂直的參考線留著。
  - 文字結果、卡片上的數字還是原本的；再處理後的曲線另外放進 ⇩ CSV / ⊞ 數值表。
  - 「⌫ 修 noise」在有再處理時不能點圖上的點（點的位置對不上）：先拿掉再處理。
  - 這個功能記住的 Y 範圍不套用（量已經不一樣了）。
  - 逐條往上平移的圖再微分之後會疊回同一個高度（常數微分是 0）。
  - 原始資料模式（看原始）不做。
之後的 ◆ 轉折點是照再處理後的線找的（知道已經多微分了幾次）。

v2.156.0 只開給畫曲線的那五類；v2.157.0（使用者貼回建議）開給所有 1D 的功能，除了 SKIP 那幾個：
  FFT / 直方圖（橫軸是頻率、數值的格子，不是掃的量）、Ic vs T、電阻 vs T、TLM（圖上是幾個點加一條擬合線，再處理到的會是擬合線）。
只處理「橫軸和主圖一樣、而且線對得到 run」的子圖：旁邊「對溫度」的小圖（擬合線有幾百點）不會被當成資料拿去微分。
自我測試在「每個分析畫一次」那一段，把開給的每一個功能都實際套一次再微分。
"""
from __future__ import annotations

import os
import tkinter as tk

import numpy as np

from ..core import kink as K
from ..core import measurement as M
from . import kinkmark as KM
from . import style as ST

SKIP = ("spectrum", "ic_vs_T", "resistance", "tlm")
MAX_STEPS = 4
SMOOTH_N = 5
STEPS = {                                   # 代碼 → (選單上的字, 接在標題後面的短字)
    "diff": ("再微分一次（d/dX）", "微分"),
    "log": ("取 log₁₀|Y|", "log"),
    "abs": ("取絕對值 |Y|", "|Y|"),
    "smooth": (f"平滑（{SMOOTH_N} 點移動平均）", f"平滑{SMOOTH_N}"),
}
TIP = ("再處理：對現在畫出來的曲線再微分、取 log、取絕對值或平滑，照選的順序一步一步做，不用切到別的功能。"
       "只改畫面上的線（Y 軸名稱會跟著改、標題後面會寫做了什麼）；這個功能自己的數字不變")


# ---------------------------------------------------------------- 計算（純函式）
def _runs(ok):
    """連續是 True 的每一段 → [(開始, 結束+1)]。"""
    ok = np.asarray(ok, bool)
    if not ok.any():
        return []
    edge = np.flatnonzero(np.diff(np.concatenate([[False], ok, [False]]).astype(int)))
    return list(zip(edge[::2], edge[1::2]))


def diff(x, y):
    """dy/dx，一段一段算（去程、回程中間用 NaN 斷開的各算各的）；一段少於 3 點、或 x 沒有在動的地方 = NaN。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    out = np.full(len(y), np.nan)
    for a, b in _runs(np.isfinite(x) & np.isfinite(y)):
        if b - a < 3:
            continue
        xs, ys = x[a:b], y[a:b]
        if np.any(np.diff(xs) == 0):
            keep = np.concatenate([[True], np.diff(xs) != 0])
            if keep.sum() < 3:
                continue
            d = np.full(b - a, np.nan)
            d[keep] = np.gradient(ys[keep], xs[keep])
            out[a:b] = d
        else:
            out[a:b] = np.gradient(ys, xs)
    return out


def smooth(y, n=SMOOTH_N):
    """移動平均，一段一段算；兩端用比較短的窗（不補值）。"""
    y = np.asarray(y, float)
    out = np.full(len(y), np.nan)
    h = max(int(n) // 2, 1)
    for a, b in _runs(np.isfinite(y)):
        seg = y[a:b]
        c = np.concatenate([[0.0], np.cumsum(seg)])
        i = np.arange(b - a)
        lo, hi = np.maximum(i - h, 0), np.minimum(i + h + 1, b - a)
        out[a:b] = (c[hi] - c[lo]) / (hi - lo)
    return out


def logabs(y):
    y = np.abs(np.asarray(y, float))
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(y > 0, np.log10(y), np.nan)


def run_chain(x, y, chain):
    y = np.asarray(y, float)
    for code in chain:
        if code == "diff":
            y = diff(x, y)
        elif code == "log":
            y = logabs(y)
        elif code == "abs":
            y = np.abs(y)
        elif code == "smooth":
            y = smooth(y)
    return y


def relabel(ylabel, xlabel, chain):
    """Y 軸名稱跟著改：「V (mV)」對「I (μA)」再微分 →「dV/dI (kΩ)」；已經是 dV/dI 的 →「d²V/dI² (kΩ/μA)」（v2.165.0）；
    log →「log₁₀|V [mV]|」；絕對值 →「|V| (mV)」。"""
    name, unit = KM.split_label(str(ylabel).strip())
    xname, xunit = KM.split_label(str(xlabel).strip())
    xname = xname or "X"
    for code in chain:
        if code == "diff":
            name, unit = M.deriv_symbol(name, xname), M.derivative_unit(unit, xunit)
        elif code == "log":
            name, unit = f"log₁₀|{M.plain(name)}" + (f" [{unit}]" if unit else "") + "|", ""
        elif code == "abs":
            name = f"|{M.plain(name)}|"
    return f"{name} ({unit})" if unit else name


def fit_unit(label, ys):
    """再處理後的數字太大、太小 → (除以多少, 換了單位的名稱)：再微分一次常常變成 1e4、1e-5 那種。"""
    name, unit = KM.split_label(label)
    v = np.concatenate([np.abs(y[np.isfinite(y)]) for y in ys] or [np.array([])])
    if not unit or not v.size:
        return 1.0, label
    div, u = M.rescale_unit(float(v.max()), unit)
    return (div, f"{name} ({u})") if div != 1.0 else (1.0, label)


def chain_text(chain, xname="X"):
    words = {"diff": f"d/d{xname}", "log": "log₁₀|Y|", "abs": "|Y|", "smooth": f"平滑 {SMOOTH_N} 點"}
    return " → ".join(words[c] for c in chain)


# ---------------------------------------------------------------- 開關
def available(a):
    """1D：除了 SKIP。2D（v2.159.0）：色圖 + 點擊切線的那兩個（只處理右邊的切線，色圖不變）。"""
    if a is None:
        return False
    mod = a.func.__module__.rsplit(".", 1)[-1]
    return mod == "color_map" if a.category == "2D" else a.category == "1D" and mod not in SKIP


def chain_of(app, a=None):
    """這個功能現在的再處理（代碼的清單）；原始資料模式、不能用的功能 = []。"""
    a = a or app.current.get(app.category)
    if not available(a) or getattr(app, "raw_mode", False):
        return []
    got = (app.gui_settings.get("post") or {}).get(a.name) or []
    return [c for c in got if c in STEPS][:MAX_STEPS]


def set_chain(app, chain, a=None):
    a = a or app.current.get(app.category)
    if not available(a):
        app.status("這個功能的圖不能再處理（沒有切線圖的 2D、FFT / 直方圖、Ic vs T、電阻 vs T、TLM：圖上不是掃出來的曲線）", "info")
        return []
    chain = [c for c in chain if c in STEPS][:MAX_STEPS]
    d = dict(app.gui_settings.get("post") or {})
    if chain:
        d[a.name] = chain
    else:
        d.pop(a.name, None)
    app.gui_settings["post"] = d
    ST.save_settings(app.gui_settings)
    if getattr(app, "raw_mode", False) and chain:
        app.status("再處理記下來了，但是現在是「看原始資料」：關掉原始模式才會套用", "warn")
    else:
        app.status(("再處理：" + chain_text(chain, xname_now(app)) + "（只改畫面上的線；這個功能自己的記號先藏起來）") if chain
                   else "再處理拿掉了：回到這個功能原本的圖", "ok")
    app._schedule_plot(delay=30)
    return chain


def add(app, code):
    now = chain_of(app)
    if len(now) >= MAX_STEPS:
        app.status(f"再處理最多 {MAX_STEPS} 步：先「↶ 拿掉最後一步」", "warn")
        return now
    return set_chain(app, now + [code])


def pop(app):
    return set_chain(app, chain_of(app)[:-1])


def clear(app):
    return set_chain(app, [])


def xname_now(app):
    """現在這張圖的橫軸叫什麼（「I」）：選單、狀態列寫「d/dI」比「d/dX」清楚。看不出來 = X。"""
    try:
        a = app.current.get(app.category)
        ax = next(ax for ax in (KM.target_axes(app, a, app.fig) if a is not None else []))
    except StopIteration:
        return "X"
    return KM.split_label(KM._xlabel(ax, app.fig))[0] or "X"


def tags(app, a):
    """接在標題後面的字（和減平均那些處理排在一起）。"""
    chain = chain_of(app, a)
    return ["再處理：" + "→".join(STEPS[c][1] for c in chain)] if chain else []


def menu_items(app):
    """選單的每一列：[(文字, 指令)]；None = 分隔線。"""
    now = chain_of(app)
    out = [(("＋ " if len(now) < MAX_STEPS else "　") + STEPS[c][0], (lambda c=c: add(app, c))) for c in STEPS]
    if now:
        out += [None, (f"↶ 拿掉最後一步（{STEPS[now[-1]][1]}）", lambda: pop(app)), ("✕ 全部拿掉，回到原本的圖", lambda: clear(app))]
    return out


def menu(app):
    """「再處理 ▾」按下去：在滑鼠的位置跳出選單。"""
    m = tk.Menu(app.root, tearoff=0)
    now = chain_of(app)
    if now:
        m.add_command(label="現在：" + chain_text(now, xname_now(app)), state="disabled")
        m.add_separator()
    for it in menu_items(app):
        if it is None:
            m.add_separator()
        else:
            m.add_command(label=it[0], command=it[1])
    app._post_menu = m
    if os.environ.get("LTA_SELFTEST"):                       # 測試時不真的跳出來（Windows 的選單會卡住等人點）
        return m
    try:
        m.tk_popup(*app.root.winfo_pointerxy())
    finally:
        m.grab_release()
    return m


def aux_items(app):
    """「輔助：」那一列的一顆：[(代碼, 文字, 說明, 開著沒, 指令)]。"""
    a = app.current.get(app.category)
    if not available(a) or getattr(app, "raw_mode", False):
        return []
    if a.category == "2D" and not KM.cut_axes(app, app.fig):
        return []
    now = chain_of(app, a)
    text = ("再處理：" + "→".join(STEPS[c][1] for c in now) + " ▾") if now else "再處理 ▾"
    return [("post", text, TIP, bool(now), lambda: menu(app))]


# ---------------------------------------------------------------- 套到畫好的圖
def _vertical(ln):
    x = np.asarray(ln.get_xdata(orig=True), float)
    x = x[np.isfinite(x)]
    return len(x) >= 2 and np.ptp(x) == 0


def _apply_cuts(app, chain, items, res, fig, note):
    """2D：交給切線圖自己套（之後點色圖加的、拖的切線也會是處理過的）。回傳改了幾條。"""
    oc = getattr(res, "on_click", None)
    ax = next((ax for ax in fig.axes if getattr(ax, "_lta_cutpanel", False)), None)
    if ax is None or not hasattr(oc, "set_post"):
        return 0
    xl, yl = oc.cut_labels
    new, div = relabel(yl, xl, chain), 1.0
    if "diff" in chain and "log" not in chain:
        div, new = fit_unit(new, [run_chain(np.asarray(ln.get_xdata(orig=True), float), np.asarray(getattr(ln, "lta_raw", ln.get_ydata(orig=True)), float), chain)
                                  for ln in KM.data_lines(ax)])
    oc.set_post(lambda x, y: run_chain(x, y, chain) / div, new)
    ax._lta_post = tuple(chain)
    if "log" not in chain and "abs" not in chain:
        ax._lta_post_order = min(2, K.order_of(yl) + chain.count("diff"))
    lines = KM.data_lines(ax)
    if note and lines:
        res.text = (res.text + "\n\n" if res.text else "") + (
            f"再處理：{chain_text(chain, KM.split_label(str(xl).replace('$', ''))[0] or 'X')}　→ 右邊切線的 Y 軸現在是 {new}\n"
            "　　色圖不變；之後點色圖加的、拖的切線也會照這樣處理")
        rid = items[0].run_id if items else 0
        rows = [[rid, str(ln.get_label()), float(p), float(q)] for ln in lines
                for p, q in zip(*(np.asarray(v, float) for v in (ln.get_xdata(orig=True), ln.lta_raw if hasattr(ln, "lta_raw") else ln.get_ydata(orig=True))))
                if np.isfinite(p) and np.isfinite(q)]
        if rows:
            res.export["再處理（" + "→".join(STEPS[c][1] for c in chain) + "）"] = (["run_id", "cut", M.plain(xl), M.plain(new)], rows)
    return len(lines)


def apply(app, a, items, res=None, fig=None):
    """畫好之後、標 ◆ 轉折點之前叫。回傳 (改了幾條線, 藏了幾個這個功能自己的記號)。"""
    main = fig is None
    fig = fig or app.fig
    chain = chain_of(app, a)
    if main:
        app._post_done = (0, 0)
    if not chain:
        return 0, 0
    if a.category == "2D":
        n = _apply_cuts(app, chain, items, res, fig, note=main)
        if main:
            app._post_done = (n, 0)
        return n, 0
    axes = [ax for ax in app._primary_axes(fig) if not getattr(ax, "_lta_cutpanel", False)]
    n_lines = n_hidden = 0
    rows, head = [], None
    owners = {id(ax): KM.match(ax, items) for ax in axes}
    main_xl = next((KM._xlabel(ax, fig) for ax in axes if owners[id(ax)]), None)     # 主圖的橫軸（第一張對得到 run 的子圖）
    for ax in axes:
        lines = KM.data_lines(ax)
        if not lines or not owners[id(ax)] or KM._xlabel(ax, fig) != main_xl:        # 「對溫度」的小圖、只有擬合線的子圖：不動
            continue
        xl, yl = KM._xlabel(ax, fig), KM._ylabel(ax, fig, axes)
        owner = {id(ln): rid for rid, ln in owners[id(ax)].items()}
        done = [run_chain(np.asarray(ln.get_xdata(orig=True), float), ln.get_ydata(orig=True), chain) for ln in lines]
        div, new = fit_unit(relabel(yl, xl, chain), done) if "diff" in chain and "log" not in chain else (1.0, relabel(yl, xl, chain))
        for ln, y in zip(lines, done):
            x = np.asarray(ln.get_xdata(orig=True), float)
            y = y / div
            ln.set_ydata(y)
            n_lines += 1
            if id(ln) in owner:
                ok = np.isfinite(x) & np.isfinite(y)
                rows += [[owner[id(ln)], float(p), float(q)] for p, q in zip(x[ok], y[ok])]
        for ln in ax.lines:                                  # 這個功能自己的記號：位置是照原本的 y 放的
            if ln in lines or getattr(ln, "_lta_kink", None) or not ln.get_visible() or _vertical(ln):
                continue
            if ln.get_transform() is ax.transData:
                ln.set_visible(False)
                n_hidden += 1
        for art in list(ax.collections) + [t for t in ax.texts if t.get_transform() is ax.transData] \
                + [p for p in ax.patches if p.get_transform() is ax.transData]:
            if art.get_visible():
                art.set_visible(False)
                n_hidden += 1
        ax.__dict__["_lta_erase"] = []                       # ⌫ 修 noise 的點對不上了
        ax.set_ylabel(new)
        head = head or ["run_id", M.plain(xl) or "x", M.plain(new)]
        ax._lta_post = tuple(chain)
        if "log" not in chain and "abs" not in chain:
            ax._lta_post_order = min(2, K.order_of(yl) + chain.count("diff"))
        if ax.get_yscale() != "linear":
            ax.set_yscale("linear")
        ax.relim(visible_only=True)
        ax.autoscale_view(scalex=False, scaley=True)
    if main:
        app._post_done = (n_lines, n_hidden)
        if res is not None and n_lines:
            xname = KM.split_label(head[1])[0] if head else "X"
            note = [f"再處理：{chain_text(chain, xname or 'X')}　→ Y 軸現在是 {head[2] if head else ''}",
                    "　　只改畫面上的線：上面的數字還是這個功能原本算的；再處理後的曲線在 ⇩ CSV、⊞ 數值表（「再處理」那一張）"]
            if n_hidden:
                note.append(f"　　這個功能自己畫的 {n_hidden} 個記號 / 擬合線先藏起來（它們的位置是照原本的 Y 放的）；「⌫ 修 noise」要先拿掉再處理")
            res.text = (res.text + "\n\n" if res.text else "") + "\n".join(note)
            if rows and head:
                res.export["再處理（" + "→".join(STEPS[c][1] for c in chain) + "）"] = (head, rows)
    return n_lines, n_hidden
