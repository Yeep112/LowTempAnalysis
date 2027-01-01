"""手動平移（v2.140.0，使用者 2026-12-24「DC 的 drift 造成整條線平移…點選該筆數據後手動調整其平移量」）。

「處理」→「手動平移」：圖上方多一列。點圖上那條線（或用選單）選一筆 → 上下拖、↑↓ 微調、直接打數字。
平移量記在那一筆資料上（core/repair 的 shift，量到的單位）：每個分析都用，Ctrl+Z、匯出、結果檔都跟著；原始 .db 不動。
排在「對齊平台」「減平均」後面（pipeline.with_shift）→ 可以先自動對齊再微調。和「⚙ 通用」的疊圖平移不同：那個只是把線排開，不改數字。
"""
from __future__ import annotations

import re
import tkinter as tk
from tkinter import ttk

import numpy as np

from . import theme as T
from .widgets import Tooltip
from ..core import pipeline as PL
from ..core import repair as RP
from ..core.quiet import swallowed as _swallowed

BENT = ("deriv", "abs", "norm", "log")          # 做過這些，圖上移多少 ≠ 資料移多少


def _channel(it):
    return it.measured or (list(getattr(it.ds, "dependents", None) or [""]) or [""])[0]


def grabbing(app):
    """左鍵現在歸誰：修 noise 或手動平移開著 → True（切線、選點、拖分界這些先不要動）。"""
    return bool(getattr(app, "_eraser_on", False)) or is_on(app)


def is_on(app):
    """手動平移真的在用：開著、而且現在是 1D（v2.172.0：以前在 2D 按了，色圖就點不出切線，也沒有說為什麼）。"""
    return app.category == "1D" and "shift" in (getattr(app, "_work_open", None) or ())


def items(app):
    return [it for it in (getattr(app, "last_items", None) or []) if app.category == "1D" and not getattr(it.info, "is_2d", False)]      # 2D → 1D 換到一半：還是上一張的


def current(app):
    its = items(app)
    return next((it for it in its if it.run_id == getattr(app, "_shift_run", None)), its[0] if its else None)


def _y_unit(ax):
    from ..core.measurement import base_unit
    m = re.search(r"\(([^()]*)\)\s*$", str(ax.get_ylabel() or ""))
    return (*base_unit(m.group(1)), m.group(1)) if m else ("", 1.0, "")


def lines(app):
    """圖上可以直接拖的線：[(run, ax, 線, 這張圖一格是多少 SI)]。縱軸要是量到的那個量（V 對 V），微分、log 的圖不行。"""
    if any(st["key"] in BENT for st in app.steps_now()):
        return []
    unit = {}
    for it in items(app):
        try:
            unit[it.run_id] = it.ds.curve(it.measured).y.unit
        except Exception:
            _swallowed()
    out = []
    for ax in app.fig.axes:
        if not ax.get_visible() or ax.get_yscale() != "linear":
            continue
        base, k, _u = _y_unit(ax)
        for ln in ax.get_lines():
            m = re.match(r"r(\d+)\|", str(getattr(ln, "_lta_vkey", "")))
            rid = int(m.group(1)) if m else None
            if rid in unit and unit[rid] == base and ln.get_visible():
                out.append((rid, ax, ln, k))
    return out


def scale(app):
    """數字框用的單位：(一格是多少 SI, 單位)。照圖上的；看不到量到的那個量 → 照資料大小。"""
    got = lines(app)
    if got:
        _b, k, u = _y_unit(got[0][1])
        return k, u
    from ..core.measurement import si_scale
    it = current(app)
    try:
        c = it.ds.curve(it.measured)
        return si_scale(c.y.values, c.y.unit)
    except Exception:
        return 1.0, ""


def step(app):
    """↑↓ 一次移多少（圖上的單位）：縱軸範圍的千分之一，取整齊的數字。"""
    got = lines(app)
    if got:
        lo, hi = got[0][1].get_ylim()
        span = abs(hi - lo)
    else:
        span = 1.0
    e = 10.0 ** np.floor(np.log10(max(span, 1e-12) / 1000))
    return float(next(m * e for m in (1, 2, 5, 10) if m * e >= span / 1000 * 0.999))


def get(app, it):
    return RP.shift_of(it.run_id, _channel(it))


def put(app, it, dy, msg=None):
    """這一筆平移 dy（SI，取代以前的）；可以 Ctrl+Z。"""
    if getattr(app, "raw_mode", False):
        app.toggle_raw(False)
    old = app._spikes_json()
    RP.set_shift(it.run_id, _channel(it), dy)
    k, u = scale(app)
    app._shift_run = it.run_id
    app._after_spikes(old, True, msg or f"手動平移：{it.label} {dy / k:+.4g} {u}（所有分析都用；Ctrl+Z 復原）")
    refresh(app)
    return dy


def nudge(app, n):
    it = current(app)
    if it is None:
        return None
    k, _u = scale(app)
    return put(app, it, get(app, it) + n * step(app) * k)


def clear_all(app):
    old = app._spikes_json()
    n = 0
    for it in items(app):
        if get(app, it):
            RP.set_shift(it.run_id, _channel(it), 0)
            n += 1
    app._after_spikes(old, True, f"手動平移：{n} 筆歸零（Ctrl+Z 復原）")
    refresh(app)
    return n


def choose(app, rid):
    app._shift_run = int(rid)
    refresh(app)
    tool = next((t for t in getattr(app, "_tools", []) if isinstance(t, ShiftTool)), None)
    if tool is not None:
        tool.highlight()


# ---------------------------------------------------------------- 那一列
def build(app, fr, acc, flow, group):
    """workbar 開著「平移」時叫這裡。"""
    g = group(flow, acc)
    for text, d in (("◀", -1), ("▶", 1)):
        if d == 1:
            fr._sh_cb = ttk.Combobox(g, state="readonly", width=16)
            fr._sh_cb.pack(side="left", padx=T.px(2))
            fr._sh_cb.bind("<<ComboboxSelected>>", lambda e: choose(app, items(app)[fr._sh_cb.current()].run_id))
            Tooltip(fr._sh_cb, "要平移哪一筆；也可以直接點圖上那條線")
        b = ttk.Button(g, text=text, style="Small.TButton", width=0, command=lambda s=d: _next(app, s))
        b.pack(side="left")
        Tooltip(b, "上一筆" if d < 0 else "下一筆")
    g = group(flow, acc)
    b = ttk.Button(g, text="−", style="Small.TButton", width=2, command=lambda: nudge(app, -1))
    b.pack(side="left")
    Tooltip(b, lambda: f"往下 {step(app):g} {scale(app)[1]}（鍵盤 ↓；按住 Shift 一次 10 倍）")
    fr._sh_var = tk.StringVar(master=fr)
    e = fr._sh_e = ttk.Entry(g, textvariable=fr._sh_var, width=9, justify="right")
    e.pack(side="left", padx=T.px(2))
    Tooltip(e, "這一筆平移多少：打數字按 Enter（可以用負的）")
    for k in ("<Return>", "<KP_Enter>"):
        e.bind(k, lambda ev: (typed(app), "break")[1])
    fr._sh_u = tk.Label(g, text="", bg=acc["soft"], fg=T.TEXT, font=T.font(9))
    fr._sh_u.pack(side="left")
    b = ttk.Button(g, text="＋", style="Small.TButton", width=2, command=lambda: nudge(app, 1))
    b.pack(side="left", padx=(T.px(2), 0))
    Tooltip(b, lambda: f"往上 {step(app):g} {scale(app)[1]}（鍵盤 ↑；按住 Shift 一次 10 倍）")
    g = group(flow, acc)
    for text, tip, fn in (("這筆歸零", "拿掉這一筆的手動平移", lambda: current(app) and put(app, current(app), 0.0)),
                          ("全部歸零", "圖上每一筆的手動平移都拿掉（自動的「對齊平台」不受影響）", lambda: clear_all(app))):
        b = ttk.Button(g, text=text, style="Small.TButton", width=0, command=fn)
        b.pack(side="left", padx=(0, T.px(3)))
        Tooltip(b, tip)
    fr._sh_hint = tk.Label(group(flow, acc), text="", bg=acc["soft"], fg=T.MUTED, font=T.font(9))
    fr._sh_hint.pack()


def typed(app):
    fr = app._work_bar
    from ..core.numparse import parse
    k, u = scale(app)
    try:
        v = float(parse(fr._sh_var.get())) if fr._sh_var.get().strip() else 0.0
    except (TypeError, ValueError):
        app.status(f"「{fr._sh_var.get()}」不是數字：打圖上的單位（{u}），例如 -0.35", "warn")
        return None
    it = current(app)
    return put(app, it, v * k) if it is not None else None


def _next(app, d):
    its = items(app)
    if its:
        i = next((k for k, it in enumerate(its) if it.run_id == getattr(app, "_shift_run", None)), 0)
        choose(app, its[(i + d) % len(its)].run_id)


def refresh(app):
    fr = getattr(app, "_work_bar", None)
    if fr is None or not hasattr(fr, "_sh_cb"):
        return
    try:
        its, it = items(app), current(app)
        fr._sh_cb.configure(values=[str(q.label) + ("　↕" if get(app, q) else "") for q in its])
        if it is None:
            fr._sh_cb.set("")
            return
        fr._sh_cb.current(its.index(it))
        k, u = scale(app)
        fr._sh_var.set(f"{get(app, it) / k:.6g}")
        fr._sh_u.configure(text=u)
        fr._sh_hint.configure(text="點圖上的線、上下拖；↑↓ 微調" if lines(app) else "這張圖不能直接拖（微分、log）：打數字，或先看曲線")
    except tk.TclError:
        _swallowed()


# ---------------------------------------------------------------- 在圖上點、拖
class ShiftTool:
    """「手動平移」開著：點線 = 選那一筆，上下拖 = 平移（放開才算數）。"""

    TOL = 14

    def __init__(self, app):
        self.app, self.drag, self._bold = app, None, []
        c = app.canvas
        self.cids = [c.mpl_connect("button_press_event", self.on_press), c.mpl_connect("motion_notify_event", self.on_motion),
                     c.mpl_connect("button_release_event", self.on_release), c.mpl_connect("key_press_event", self.on_key)]
        if self._on():
            self.highlight(draw=False)

    def disconnect(self):
        for cid in self.cids:
            try:
                self.app.canvas.mpl_disconnect(cid)
            except Exception:
                _swallowed()
        self.cids = []

    def _on(self):
        return is_on(self.app) and not str(getattr(self.app.toolbar, "mode", ""))

    def highlight(self, draw=True):
        """選到的那一條粗一點、畫在最上面。"""
        for ln, lw, z in self._bold:
            ln.set_linewidth(lw)
            ln.set_zorder(z)
        self._bold = []
        it = current(self.app)
        for rid, _ax, ln, _k in (lines(self.app) if it is not None and self._on() else []):
            if rid == it.run_id:
                self._bold.append((ln, ln.get_linewidth(), ln.get_zorder()))
                ln.set_linewidth(ln.get_linewidth() * 2.2)
                ln.set_zorder(30)
        if draw:
            self.app.canvas.draw_idle()

    def nearest(self, x, y):
        best, hit = self.TOL, None
        for rid, ax, ln, k in lines(self.app):
            if not ax.bbox.contains(x, y):
                continue
            p = ax.transData.transform(np.column_stack([np.asarray(ln.get_xdata(), float), np.asarray(ln.get_ydata(), float)]))
            p = p[np.isfinite(p).all(axis=1)]
            if len(p) < 2:
                continue
            a, b = p[:-1], p[1:]                            # 離線段多遠（往上跳的那段點很少，也要點得到）
            d = b - a
            t = np.clip(((x - a[:, 0]) * d[:, 0] + (y - a[:, 1]) * d[:, 1]) / np.maximum((d ** 2).sum(axis=1), 1e-9), 0, 1)
            r = float(np.min(np.hypot(a[:, 0] + t * d[:, 0] - x, a[:, 1] + t * d[:, 1] - y)))
            if r < best or (r == best and rid == getattr(self.app, "_shift_run", None)):
                best, hit = r, (rid, ax, k)
        return hit

    def on_press(self, event):
        if not self._on() or event.button != 1:
            return
        try:
            self.app.canvas.get_tk_widget().focus_set()          # ↑↓ 才收得到
        except Exception:
            _swallowed()
        hit = self.nearest(event.x, event.y)
        cur = current(self.app)
        near = [q for q in lines(self.app) if cur is not None and q[0] == cur.run_id and q[1].bbox.contains(event.x, event.y)]
        if hit is None:
            return
        if near and self._dist(near, event) <= self.TOL:           # 好幾條疊在一起：已經選的那條優先，才拖得到想要的
            hit = (cur.run_id, near[0][1], near[0][3])
        if cur is None or hit[0] != cur.run_id or getattr(self.app, "_shift_run", None) is None:
            choose(self.app, hit[0])
        sel = [(ax, ln, np.asarray(ln.get_ydata(), float).copy()) for rid, ax, ln, _k in lines(self.app) if rid == hit[0] and ax is hit[1]]
        self.drag = dict(rid=hit[0], ax=hit[1], k=hit[2], y0=event.y, lines=sel, d=0.0, live=False)

    def _dist(self, near, event):
        keep = getattr(self.app, "_shift_run", None)
        best = 1e9
        for _r, ax, ln, _k in near:
            p = ax.transData.transform(np.column_stack([np.asarray(ln.get_xdata(), float), np.asarray(ln.get_ydata(), float)]))
            if len(p):
                best = min(best, float(np.nanmin(np.hypot(p[:, 0] - event.x, p[:, 1] - event.y))))
        return best if keep is not None else 1e9

    def on_motion(self, event):
        g = self.drag
        if g is None or event.y is None or abs(event.y - g["y0"]) < 3 and not g["live"]:
            return
        from .interact import rubber
        ax = g["ax"]
        inv = ax.transData.inverted()
        g["d"] = float(inv.transform((0, event.y))[1] - inv.transform((0, g["y0"]))[1])
        if not g["live"]:
            g["live"] = True
            if len(g["lines"]) == 1:                        # 一條線：只重畫它（順）；去程、回程兩條就整張畫
                g["lines"][0][1].set_animated(True)
                self.app.canvas.draw()
        for _ax, ln, y in g["lines"]:
            ln.set_ydata(y + g["d"])
        if len(g["lines"]) == 1:
            rubber(self.app, ax, g["lines"][0][1])
        else:
            self.app.canvas.draw_idle()
        fr = getattr(self.app, "_work_bar", None)
        it = current(self.app)
        if fr is not None and hasattr(fr, "_sh_var") and it is not None:
            fr._sh_var.set(f"{get(self.app, it) / g['k'] + g['d']:.4g}")

    def on_release(self, event):
        g, self.drag = self.drag, None
        if g is None or not g["live"]:
            return
        from .interact import rubber_done
        for _ax, ln, _y in g["lines"]:
            rubber_done(self.app, ln)
            ln.set_animated(False)
        it = next((q for q in items(self.app) if q.run_id == g["rid"]), None)
        if it is not None and g["d"]:
            put(self.app, it, get(self.app, it) + g["d"] * g["k"])

    def on_key(self, event):
        if not self._on():
            return
        n = {"up": 1, "down": -1, "shift+up": 10, "shift+down": -10}.get(str(event.key or "").lower())
        if n:
            nudge(self.app, n)


# ---------------------------------------------------------------- 每一筆移了多少
def report(app, its):
    """文字結果：每一筆自動對齊、手動平移各移了多少（= 那一筆的 DC 偏移）。沒有在移 → ""。"""
    from ..core import plateau as PT
    from ..core.measurement import si_scale
    if app.category != "1D" or getattr(app, "raw_mode", False):
        return ""
    steps = app.steps_now()
    k = next((i for i, st in enumerate(steps) if st["key"] == "offset" and str(st.get("how", "")).startswith("超導平台")), None)
    auto = k is not None and not any(st["key"] in ("bg", "submean", "lockin", "ref", "linearize") for st in steps[:k])
    rows = []
    for it in its[:60]:
        man = get(app, it)
        if not (auto or man):
            continue
        try:
            c = it.raw_curve()
        except Exception:
            continue
        mine = auto and bool(PL.on_axis([{"key": "offset", "how": PL.PLATEAU}], c.x.name))      # 方波（橫軸是第幾次讀數）不對齊
        if mine or man:
            rows.append((it, c, PT.find(c.x.values, c.y.values) if mine else None, man))
    if not rows:
        return ""
    vals = [abs(r[2]["level"]) for r in rows if r[2]] + [abs(r[3]) for r in rows]
    s, u = si_scale([max(vals) or 1.0], rows[0][1].y.unit)
    sx, ux = si_scale([max(abs(r[1].x.values[np.isfinite(r[1].x.values)]).max() for r in rows)], rows[0][1].x.unit)
    out = ["整條平移（量測時的 DC 偏移；微分不受影響，log、電阻、比較高低會）："]
    for it, _c, g, man in rows:
        t = f"  run {it.run_id:>4}  {it.label:<14}"
        if g:
            t += f" 對齊平台 {-g['level'] / s:+.4g} {u}" + (f"（平台 {g['lo'] / sx:+.4g} ~ {g['hi'] / sx:+.4g} {ux}）" if g["ok"] else "（沒有平台：用電流 0 附近的值）")
        out.append(t + (f"　手動 {man / s:+.4g} {u}" if man else ""))
    lv = [r[2]["level"] for r in rows if r[2]]
    if len(lv) > 1:
        out.append(f"  這幾筆的 DC 偏移差最多 {(max(lv) - min(lv)) / s:.3g} {u}")
    return "\n".join(out)
