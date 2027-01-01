"""超導二極體的 IV（v2.223.0，使用者 2027-01-01「分析軟體要能繪製並且分析這類的圖」「之後會需要換溫度、換樣品」）。

論文常見的那一張：0 → +I、0 → −I 往外掃的是紅、藍，往回走的是灰，負的不翻；標 I_c⁺、I_c⁻（往外，切換）和 I_r⁺、I_r⁻（往回，退回超導）。
  · 一筆裡來回都有的、或分成四筆（0 → +、+ → 0、0 → −、− → 0；方波 notebook 和 🔬 量測存的就是）都可以，照資料本身看往哪邊掃，不看名字。
  · 同一個溫度、磁場的算一組。磁場正、負各一組 → 左右兩張，看大的那一邊有沒有對調；好幾個溫度（或磁場）→ 下面加畫 I_c±、I_r±、效率對溫度（磁場）。
  · I_c 的定義和 ◈ 轉折點、正負對折比較一樣（`kink.first_kink`）；前面粗、後面細的那種它找不到，才用「電壓超過跳起來的 5 %」（notebook 的做法）。
"""
from __future__ import annotations

import numpy as np

from ..core import hues as HU
from ..core.leftout import said
from ..core.registry import P, Result, analysis, sharp
from ..analysis2d import _izero as I0
from ..analysis2d._common import to_float
from ._common import axis_scale, curves_of, empty_page
from .mirror import halves, is_odd

NAME = "超導二極體的 IV（I_c±、I_r±、效率）"
ROWS = 40                                                         # 表最多寫幾組


def level(x, y, noise):
    """電壓超過多少算有電阻：第一次跳起來之後（電流再大一半以內）最大電壓的 5 %。再上面還有更大的一跳（bulk）也不會把第一跳蓋掉。"""
    y = np.abs(y)
    low = max(0.005 * float(np.nanmax(y)), 10 * noise, 1e-12)
    first = over(x, y, low)
    near = y[x <= 1.5 * first] if first is not None else y
    return max(0.05 * float(np.nanmax(near)), 10 * noise, 1e-12)


def over(x, y, lim):
    """從 0 往外，第一次連續兩點超過 lim 的位置；沒有 → None。"""
    up = np.abs(y) > lim
    k = np.flatnonzero(up & np.r_[up[1:], True])
    return float(x[k[0]]) if len(k) else None


def lead(x, y):
    """該是 0 的那一段的斜率（串聯的電阻）→ (Ω, ±)；太少點 → (0, nan)。"""
    w = (x > 0.05 * x[-1]) & (x < 0.25 * x[-1])
    if w.sum() < 5:
        return 0.0, np.nan
    (s, c), u = np.polyfit(x[w], y[w], 1), x[w] - x[w].mean()
    left = y[w] - s * x[w] - c
    return float(s), float(np.sqrt(np.sum(left ** 2) / max(w.sum() - 2, 1) / np.sum(u ** 2)))


def jump(q):
    """一段（|I| 由小到大、電壓已經翻成正的）→ (Ic 或 Ir, 怎麼找到的)；沒有 → (None, "")。"""
    from ..core.kink import first_kink
    x, y = q["rx"], q["ry"]
    got = first_kink(x, y, side=1, order=0)
    if got:
        return float(got["x"]), "kink"
    s, _e = lead(x, y)
    w = (x > 0.05 * x[-1]) & (x < 0.25 * x[-1])
    noise = float(np.std(np.diff(y[w]))) if w.sum() > 3 else 0.0
    c = float(np.median(y[x <= max(0.05 * x[-1], x[min(2, len(x) - 1)])]))
    lim = level(x, y - s * x - c, noise)
    at = over(x, y - s * x - c, lim)
    return (at, "5 %") if at is not None and at > x[0] and np.nanmax(np.abs(y)) > 20 * max(noise, 1e-15) else (None, "")


def wires(info):
    """接點和電流方向 → (比對用的, 寫出來的字)：接點不一樣、接反的不能放在一起平均。"""
    from ..core.devices import leads, wiring
    name = str(getattr(info, "exp_name", ""))
    w = wiring(name)
    return (w[1], leads(name)), w[0]


def mates(items):
    """同一個溫度、磁場、接點還沒有選到的 IV（notebook 存的四筆只選了幾筆）→ run 編號。"""
    book, have = getattr(items[0], "book", None), {it.run_id for it in items}
    if book is None:
        return []
    from ..core.runfilter import condition
    key = lambda i: (getattr(i, "T_K", None), condition(i, {"B", "gate"}), wires(i)[0], tuple(getattr(i, "setpoints", None) or []), getattr(i, "is_2d", False))      # noqa: E731
    want = {key(it.info) for it in items}
    near = lambda r: min(abs(r - h) for h in have) <= 8      # noqa: E731
    return sorted(i.run_id for i in book.runs if i.run_id not in have and near(i.run_id) and key(i) in want and str(getattr(i, "kind", "")) == str(getattr(items[0].info, "kind", "")))


def _requires(info):
    return not getattr(info, "is_2d", False) and str((getattr(info, "setpoints", None) or [""])[0]).startswith("appl_current")


@analysis("1D", NAME, group="超導 × 溫度", icon="⟲", order=106.6, modes=("current_bias",), requires=_requires, needs_sc="Ic", params=[
    P("ji_flip", "−I 那一半翻上來", False, tip="不勾 = 論文常見的樣子，負的在左下。勾了：和正的疊在一起，差多少看得比較清楚"),
    P("ji_back", "畫往回走的（灰色、I_r）", True, tip="往回走（最大 → 0）量到的是退回超導的電流 I_r，本來就比 I_c 小。沒有量往回走的就不會畫"),
    P("ji_mark", "標 I_c、I_r", True, tip="圖上寫 I_c⁺、I_c⁻、I_r⁺、I_r⁻"),
    P("ji_T", "IV 那張畫哪個溫度（空白 = 最低溫）", "", tip="好幾個溫度一起選的時候，上面的 IV 只畫一個溫度（正、負磁場各一張）。填溫度，單位 K"),
    P("ji_vs", "好幾個溫度：下面加畫對溫度的圖", True, tip="I_c±、I_r±、效率對溫度。溫度都一樣、磁場不一樣的，橫軸是磁場"),
    I0.param("超導 × 溫度"),
], help="論文常見的超導二極體 IV：0 → +I、0 → −I 往外掃的紅、藍，往回走的灰色，標 I_c±、I_r±，算差多少和效率 η。"
        "同一個磁場的四筆（0 → +、+ → 0、0 → −、− → 0）一起選；正、負磁場都選會看有沒有對調；好幾個溫度一起選會畫對溫度的圖。")
def jde_iv(fig, items, p):
    from ..core.runfilter import field_settings, voltage_settings
    curves = curves_of(items)
    sx, xl = axis_scale([c.x for c in curves])
    sy, yl = axis_scale([c.y for c in curves])
    unit = xl.partition(" (")[2].rstrip(")")
    parts, few = [], []
    for it, c in zip(items, curves):
        own = sharp(it)
        cs = c if own is it else own.curve()
        fld = field_settings(getattr(it.info, "exp_name", ""))
        cond = (None if it.T is None else float(f"{it.T:.3g}"), tuple((ax, round(b, 9)) for ax, b, _v, _u in fld), tuple(voltage_settings(getattr(it.info, "exp_name", ""))), wires(it.info)[0])
        off = I0.value(p, sx, it.run_id)
        two, raw = halves(c.x.values, c.y.values), halves(cs.x.values, cs.y.values)
        if not two:
            few.append((it.run_id, "點太少（一半不到 6 點）"))
        for q, w in zip(two, raw):
            parts.append(dict(q, x=q["x"] + q["side"] * off, rx=w["x"] + q["side"] * off, ry=w["y"], it=it, run=it.run_id, cond=cond, B=fld[0][1] if fld else 0.0))
    if {q["side"] for q in parts} != {1, -1}:
        empty_page(fig, "要有正電流、負電流兩邊", "同一個磁場的 0 → +I、0 → −I（有量往回走的也一起）一起選，按住 Ctrl 點")
        return Result(text="要有正電流、負電流兩邊：同一個磁場的 0 → +I、0 → −I 一起選。" + _mates_text(items), actions=_mates_act(items))
    if not is_odd(parts):
        empty_page(fig, "要選電壓對電流（V 對 I）", "這幾筆是 dV/dI：用「正負對折比較」")
        return Result(text="這一頁要電壓對電流。dV/dI 的用「正負對折比較」。")
    for q in parts:
        zero = np.median(q["ry"][:max(3, int(0.02 * len(q["ry"])))])
        q["ry"] = q["side"] * (q["ry"] - zero)
        q["at"], q["how"] = jump(q)
        q["step"] = float(np.median(np.diff(np.unique(q["rx"]))))
    groups = {}
    for q in parts:
        groups.setdefault(q["cond"], []).append(q)
    got, alone = [], []
    for cond in sorted(groups, key=lambda c: (c[0] if c[0] is not None else 0.0, [b for _a, b in c[1]], str(c[2:]))):
        g = _group(groups[cond], cond)
        (got if g["both"] else alone).append(g)
    few += [(q["run"], "同一個溫度、磁場只有一邊的電流") for g in alone for q in g["parts"][:1]]
    if not got:
        empty_page(fig, "配不起來", "正、負電流的溫度或磁場不一樣：同一個磁場的 0 → +I、0 → −I 一起選")
        return Result(text="\n".join(said(few) + ["正、負電流的溫度或磁場不一樣，配不起來。" + _mates_text(items)]), actions=_mates_act(items))
    who = list(dict.fromkeys(g["cond"][3] for g in got))             # 好幾個樣品（接點）一起選：圖上只畫第一個，數字都寫
    rows, devices = got, {k: wires(next(g for g in got if g["cond"][3] == k)["parts"][0]["it"].info)[1] for k in who}
    if len(who) > 1:
        for g in rows:
            g["name"] = f"{devices[g['cond'][3]] or '沒有寫接點'}、{g['name']}"
        few += [(q["run"], f"接點不一樣，圖上只畫 {devices[who[0]] or '沒有寫接點的'}（數字下面都有；要看這個就只選它）") for g in rows if g["cond"][3] != who[0] for q in g["parts"]]
        got = [g for g in rows if g["cond"][3] == who[0]]
    Ts = sorted({g["T"] for g in got if g["T"] is not None})
    want = to_float(p.get("ji_T"))
    T0 = min(Ts, key=lambda t: abs(t - want)) if Ts and want is not None else Ts[0] if Ts else None
    here = [g for g in got if g["T"] == T0]
    show = [next((g for g in here if g["B"] > 0), None), next((g for g in here if g["B"] < 0), None)]
    show = [g for g in show if g] or here[:1]
    many = p.get("ji_vs", True) and (len(Ts) > 1 or len({g["B"] for g in got}) > 2)
    gs = fig.add_gridspec(2 if many else 1, 1, height_ratios=[1.25, 1.0] if many else [1])
    top, first = gs[0].subgridspec(1, len(show)), None
    for k, g in enumerate(show):
        ax = fig.add_subplot(top[k], sharey=first)
        first = first or ax
        _draw(ax, g, p, sx, sy, unit, xl, yl if k == 0 else "")
    if many:
        along = "T" if len(Ts) > 1 else "B"
        both = along == "T" and {g["B"] > 0 for g in got} == {True, False}      # 對溫度、正負磁場都有：分兩張（I_c⁺(B) = |I_c⁻|(−B)，放一起剛好疊住）
        low, a = gs[1].subgridspec(1, 3 if both else 2), None
        for k, pos in enumerate((True, False) if both else (None,)):
            a = fig.add_subplot(low[k], sharey=a)
            _versus(a, [g for g in got if pos is None or (g["B"] > 0) == pos], sx, unit if k == 0 else "", along, {True: "B > 0", False: "B < 0"}.get(pos, ""))
        _eta(fig.add_subplot(low[2 if both else 1]), got, along, both)
    lines = I0.told(p, sx, unit, [it.run_id for it in items])
    cur = lambda v, e=0.0: "—" if v is None else f"{v / sx:.4g}" + (f" ± {e / sx:.2g}" if e else "") + f" {unit}"      # noqa: E731
    lines += _verdict(rows)                                          # 最想知道的放最前面：大的那一邊有沒有對調
    for g in rows[:ROWS]:
        c, r = g["Ic"], g["Ir"]
        t = f"{g['name']}（{_runs(g)}）：I_c⁺ = {cur(*c[1])}，|I_c⁻| = {cur(*c[-1])}" + (f"，差 {(c[1][0] - c[-1][0]) / sx:+.3g} {unit}，效率 η = {100 * g['eta']:+.2g} %" if g["eta"] is not None else "：有一邊沒有看到跳上去，不給差多少")
        if r[1][0] is not None or r[-1][0] is not None:
            same = None not in (r[1][0], r[-1][0]) and abs(r[1][0] - r[-1][0]) <= 1.5 * g["step"]
            t += f"；往回走 I_r⁺ = {cur(*r[1])}，|I_r⁻| = {cur(*r[-1])}" + ("（一樣大，差不到一格）" if same else "")
        lines.append(t)
    if len(rows) > ROWS:
        lines.append(f"…還有 {len(rows) - ROWS} 組，匯出的表都有")
    left = [(g["lead"][0], 100 * g["lead"][0] / g["RN"]) for g in rows if np.isfinite(g["lead"][1]) and abs(g["lead"][0]) > 5 * g["lead"][1] and g["RN"] and abs(g["lead"][0]) > 0.002 * g["RN"]]
    if left:
        span = lambda v, f: f(min(v)) if f(min(v)) == f(max(v)) else f"{f(min(v))} ~ {f(max(v))}"      # noqa: E731
        lines.append(f"還沒跳之前有 {span([a for a, _b in left], _ohm)}（正常態的 {span([b for _a, b in left], lambda x: f'{x:.2g}')} %）：多半是串聯的引線、接點，圖說不要寫成零電阻")
    back = [g for g in rows if g["Ir"][1][0] is None and g["Ir"][-1][0] is None]
    if len(back) == len(rows) and p.get("ji_back", True):
        lines.append("沒有往回走的：這幾筆只量 0 → 最大。要 I_r 就再量 最大 → 0（方波 notebook、🔬 量測的「方波…」會一起量）")
    lines += [t for t in [_mates_text(items)] if t]
    g = show[0]
    cards = []
    if g["eta"] is not None:
        cards = [("I_c⁺", cur(*g["Ic"][1])), ("|I_c⁻|", cur(*g["Ic"][-1])), ("效率 η", f"{100 * g['eta']:+.2g} %")]
        if None not in (g["Ir"][1][0], g["Ir"][-1][0]):
            cards.append(("I_r⁺ / |I_r⁻|", f"{g['Ir'][1][0] / sx:.4g} / {cur(*g['Ir'][-1])}"))
    val = lambda v: "" if v is None else float(v)      # noqa: E731
    table = [[g["T"] if g["T"] is not None else "", g["B"], *(val(g[w][s][k]) for w in ("Ic", "Ir") for s in (1, -1) for k in (0, 1)), val(g["eta"]), _runs(g).replace("run ", ""), devices[g["cond"][3]]] for g in rows]
    ex = {"jde": (["T (K)", "B in name (T)", "Ic+ (A)", "Ic+ std (A)", "|Ic-| (A)", "|Ic-| std (A)", "Ir+ (A)", "Ir+ std (A)", "|Ir-| (A)", "|Ir-| std (A)", "eta = (Ic+ - |Ic-|)/(Ic+ + |Ic-|)", "runs", "contacts"], table)}
    from ..core.jdeplan import links
    return Result(text="\n".join(said(few) + lines), cards=cards, export=ex, actions=_mates_act(items) + links(items, "square"))


def _group(parts, cond):
    """一組（同一個溫度、磁場）→ I_c±、I_r±（平均、重複量的標準差）、效率、串聯的電阻、正常態的電阻。"""
    from ..core.runfilter import condition
    g = dict(parts=parts, cond=cond, T=cond[0], B=parts[0]["B"], step=max(q["step"] for q in parts))
    q0 = next((q for q in parts if q["out"]), parts[0])
    g["name"] = (condition(q0["it"].info, {"T", "B", "gate"}) if hasattr(q0["it"].info, "exp_name") else "") or str(q0["it"].label)

    def stat(side, out):
        v = [q["at"] for q in parts if q["side"] == side and q["out"] == out and q["at"] is not None]
        return (float(np.mean(v)), float(np.std(v, ddof=1)) if len(v) > 1 else 0.0) if v else (None, 0.0)
    g["Ic"], g["Ir"] = {s: stat(s, True) for s in (1, -1)}, {s: stat(s, False) for s in (1, -1)}
    a, b = g["Ic"][1][0], g["Ic"][-1][0]
    g["eta"] = (a - b) / (a + b) if None not in (a, b) and a + b > 0 else None
    g["both"] = {q["side"] for q in parts} == {1, -1}
    fits = [lead(q["rx"], q["ry"]) for q in parts if q["out"]] or [(0.0, np.nan)]
    g["lead"] = (float(np.mean([s for s, _e in fits])), float(np.sqrt(np.nansum([e ** 2 for _s, e in fits])) / len(fits)) if np.isfinite([e for _s, e in fits]).all() else np.nan)
    ends = []                                                     # 跳上去之後的電阻：看 I_c 上面一點點，不看掃到最大的地方（再上面可能還有 bulk 的一跳）
    for q in parts:
        w = (q["rx"] > 1.03 * q["at"]) & (q["rx"] < 1.3 * q["at"]) if q["at"] is not None and q["out"] else np.zeros(1, bool)
        if w.any():
            ends.append(float(np.median(q["ry"][w] / q["rx"][w])))
    g["RN"] = float(np.median(ends)) if ends else None
    return g


def _draw(ax, g, p, sx, sy, unit, xl, yl):
    """一組的 IV：往外紅、藍，往回灰。"""
    flip = bool(p.get("ji_flip"))
    top = max(float(np.nanmax(np.abs(q["y"]))) for q in g["parts"]) / sy
    told = set()
    for q in sorted(g["parts"], key=lambda q: q["out"]):
        s = q["side"]
        if not q["out"] and not p.get("ji_back", True):
            continue
        x, y = (q["x"], s * q["y"]) if flip else (s * q["x"], q["y"])
        name = {(1, True): "I > 0", (-1, True): "I < 0" + (" 翻上來" if flip else "")}.get((s, q["out"]), "往回走")
        ax.plot(x / sx, y / sy, "-", color=HU.SIGN[s] if q["out"] else HU.BACK, lw=1.8 if q["out"] else 1.2, zorder=3 if q["out"] else 2, label="_nolegend_" if name in told else name)
        told.add(name)
    if p.get("ji_mark", True):
        for key, word, high in (("Ic", "c", 0.30), ("Ir", "r", 0.62)):
            for s in (1, -1):
                at = g[key][s][0]
                if at is None or key == "Ir" and not p.get("ji_back", True):
                    continue
                x, y, ha = (at, high * top - (0.1 * top if s < 0 else 0), "right") if flip else (s * at, s * high * top, "right" if s > 0 else "left")
                ax.annotate(rf"$I_{{\mathrm{{{word}}}{'+' if s > 0 else '-'}}}$", (x / sx, y), xytext=(-5 if ha == "right" else 5, 0), textcoords="offset points", ha=ha, va="center", fontsize=10,
                            color=HU.SIGN[s] if key == "Ic" else "0.35", gid="nohover")
    ax.axhline(0, color="0.75", lw=0.7, zorder=0, gid="nohover")
    ax.set_xlabel(f"|I| ({unit})" if flip else xl)
    ax.set_ylabel(yl)
    ax.set_ylim((-0.06 if flip else -1.15) * top, 1.15 * top)
    ax.margins(x=0.02)
    ax.set_title(f"{g['name']}（{_runs(g)}）", fontsize=9)
    ax.legend(fontsize=8, loc="lower right" if not flip else "upper left")


def _place(g, along):
    return g["T"] if along == "T" else g["B"] * 1e3


def _versus(a, got, sx, unit, along, title):
    """I_c±（實心）、I_r±（灰色空心、虛線）對溫度（磁場）。"""
    from matplotlib.lines import Line2D
    got = [g for g in got if along != "T" or g["T"] is not None]
    for key, ls in (("Ir", ":"), ("Ic", "-")):
        for s, mk in ((1, "o"), (-1, "s")):
            pts = sorted((_place(g, along), *g[key][s]) for g in got if g[key][s][0] is not None)
            if pts:
                col = HU.SIGN[s] if key == "Ic" else HU.BACK
                a.errorbar([t for t, _v, _e in pts], [v / sx for _t, v, _e in pts], yerr=[e / sx for _t, _v, e in pts] if any(e for _t, _v, e in pts) else None, fmt=mk, ls=ls, ms=4.5, lw=1.1, capsize=2,
                           color=col, mfc=col if key == "Ic" else "white", label="_nolegend_")
    hs = [Line2D([], [], color=HU.SIGN[s], marker=mk, ms=4.5, lw=1.1, label=t) for s, mk, t in ((1, "o", r"$I_{\mathrm{c}+}$"), (-1, "s", r"$|I_{\mathrm{c}-}|$"))]
    hs += [Line2D([], [], color=HU.BACK, ls=":", marker=mk, mfc="white", ms=4.5, lw=1.1, label=t) for s, mk, t in ((1, "o", r"$I_{\mathrm{r}+}$"), (-1, "s", r"$|I_{\mathrm{r}-}|$")) if any(g["Ir"][s][0] is not None for g in got)]
    if unit:
        a.legend(handles=hs, fontsize=7)
        a.set_ylabel(f"I ({unit})")
    else:
        a.tick_params(labelleft=False)
    a.set_ylim(bottom=0)
    a.set_xlabel("T (K)" if along == "T" else "B (mT)")
    if title:
        a.set_title(title, fontsize=9)


def _eta(b, got, along, both):
    """效率對溫度（磁場）；正、負磁場都有：實心、空心。"""
    for pos in (True, False) if along == "T" else (None,):
        pts = sorted((_place(g, along), 100 * g["eta"]) for g in got if g["eta"] is not None and (pos is None or (g["B"] > 0) == pos) and (along != "T" or g["T"] is not None))
        if pts:
            b.plot(*zip(*pts), "D-", ms=4.5, lw=1.1, color=HU.ODD, mfc="white" if pos is False and both else HU.ODD, label="B > 0" if pos or not both else "B < 0")
    b.axhline(0, color="0.75", lw=0.7, zorder=0, gid="nohover")
    b.set_ylabel("效率 η (%)")
    b.set_xlabel("T (K)" if along == "T" else "B (mT)")
    if both:
        b.legend(fontsize=7)


def _verdict(got):
    """磁場換邊，大的那一邊有沒有對調：每個溫度看一次。"""
    by = {}
    for g in got:
        if g["eta"] is not None and g["B"]:
            by.setdefault((g["T"], g["cond"][2:]), {}).setdefault(g["B"] > 0, []).append(g)
    yes, no, half = [], [], []
    for (T, _v), two in by.items():
        name = f"{T:g} K" if T is not None else "這個溫度"
        if len(two) < 2:
            half.append(name)
            continue
        a, b = (float(np.mean([g["eta"] for g in two[k]])) for k in (True, False))
        sure = all(abs(g["Ic"][1][0] - g["Ic"][-1][0]) > 2 * g["step"] for k in two for g in two[k])
        (yes if a * b < 0 and sure else no).append(name)
    out = []
    if yes:
        out.append("磁場換邊，比較大的那一邊也對調（" + "、".join(yes) + "）：不對稱是跟著磁場的，這就是超導二極體效應的樣子")
    if no:
        out.append("⚠ 磁場換邊，大的那一邊沒有對調、或差不到兩格（" + "、".join(no) + "）：不能當成跟著磁場的二極體效應。先看電流零點、接線、兩張之間溫度有沒有變")
    if half and not yes and not no:
        out.append("對照：還差另一邊的磁場。正、負磁場各一組，大的那一邊要對調，才說得上是跟著磁場的二極體效應")
    elif half:
        out.append("還沒有另一邊磁場的：" + "、".join(half))
    return out


def _runs(g):
    """run 27–30；不連號的照 run_span 寫，幾筆不寫（外面已經有括號）。"""
    from ..core.runfilter import run_span
    return run_span(sorted({q["run"] for q in g["parts"]}), most=2).split("（")[0]


def _ohm(r):
    return f"{1e3 * r:.2g} mΩ" if abs(r) < 1 else f"{r:.2g} Ω"


def _mates_text(items):
    more = mates(items)
    return f"同一個溫度、磁場還有 run {'、'.join(str(r) for r in more[:8])} 沒有選：圖上方「一起選」可以全部放進來" if more else ""


def _mates_act(items):
    more = mates(items)
    if not more:
        return []
    runs = sorted({it.run_id for it in items} | set(more))
    return [(f"一起選（再加 {len(more)} 筆）", lambda app: app.select_run_ids(runs))]
