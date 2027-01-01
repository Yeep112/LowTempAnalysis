"""正負對折比較（v2.164.0，使用者 2026-12-26：「把橘色翻成正的再對 0 鏡像，畫在一起，用顏色區分」）。

I < 0 那一半繞原點翻過來（I → −I、V → −V），和 I > 0 那一半疊在同一張圖：兩邊的轉折差多少直接看得到（超導二極體效應、
接觸不對稱、零點沒對準）。可以是同一筆的兩半，也可以是兩筆（一筆 0 → +、一筆 0 → −）。
dV/dI 是偶函數，翻的時候只翻 X；V 是奇函數，X、Y 都變號：看兩邊最外面的正負號自動判斷。

比較的兩半要是「同一個方向」掃的：從 0 往外量到的是切換電流，回到 0 量到的是回復電流（retrapping），本來就不一樣大。
所以自動只拿往外掃的那兩段（−800 → +800 那種單向掃的，一半往外、一半往回；選兩筆相反方向的就能各取一半）。
"""
from __future__ import annotations

import numpy as np

from ..core import oneway as OW
from ..core import pipeline as PL
from ..core import wave as WV
from ..core.leftout import said
from ..core.registry import P, Result, analysis, sharp
from ..analysis2d import _izero as I0
from ._common import axis_scale, break_jumps, contrast_color, curves_of, empty_page, pre_order, sweep_legs

NAME = "正負對折比較（Ic⁺、|Ic⁻| 差多少）"
RED, BLUE = "#c0392b", "#2b7bba"                                             # 標方波的時候：正的一種顏色、負的一種顏色
LEGS = ["自動（兩邊都有往外掃的就只比往外）", "往外掃（0 → 最大，切換電流）", "往回掃（最大 → 0，回復電流）", "全部"]
FLIP = ["自動", "X、Y 都變號（V 對 I）", "只有 X 變號（dV/dI、電阻）"]


def halves(x, y):
    """一筆拆成每一段掃描的正、負兩半：[dict(side, out, x=|x| 由小到大, y)]。out = 往外掃。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    res = []
    for a, b, _f in sweep_legs(x):
        xs, ys = x[a:b], y[a:b]
        for side in (1, -1):
            m = np.isfinite(xs) & np.isfinite(ys) & (side * xs >= 0)
            if m.sum() < 6 or np.ptp(xs[m]) <= 0:
                continue
            u, v = np.abs(xs[m]), ys[m]
            o = np.argsort(u, kind="stable")
            res.append(dict(side=side, out=bool(u[-1] > u[0]), x=u[o], y=v[o]))
    return res


def pick(parts, how=LEGS[0]):
    """照「掃的方向」留下要比較的；同一筆、同一邊有好幾段的留第一段。回傳 (留下的, 方向一致嗎)。"""
    def have(ps, side):
        return any(q["side"] == side for q in ps)
    out, back = [q for q in parts if q["out"]], [q for q in parts if not q["out"]]
    if how == LEGS[1]:
        use = out
    elif how == LEGS[2]:
        use = back
    elif how == LEGS[0] and have(out, 1) and have(out, -1):
        use = out
    elif how == LEGS[0] and have(back, 1) and have(back, -1):
        use = back
    else:
        use = list(parts)
    if how != LEGS[3]:
        seen, one = set(), []
        for q in use:
            k = (q.get("run"), q["side"])
            if k not in seen:
                seen.add(k)
                one.append(q)
        use = one
    return use, len({q["out"] for q in use}) <= 1


def is_odd(parts):
    """V 對 I（奇函數）→ True；dV/dI、電阻（偶函數）→ False。看兩邊最外面兩成的正負號。"""
    end = {}
    for q in parts:
        far = q["x"] >= 0.8 * q["x"][-1]
        end.setdefault(q["side"], []).append(float(np.median(q["y"][far])))
    if len(end) < 2:
        return True
    return float(np.median(end[1])) * float(np.median(end[-1])) <= 0


def pairs(parts):
    """正的那一半配哪一條負的：同一筆優先，不然找溫度、磁場一樣而且 run 編號最近的。"""
    neg, out = [q for q in parts if q["side"] < 0], []
    for own in (True, False):
        for q in [q for q in parts if q["side"] > 0 and not any(q is a for a, _b in out)]:
            ok = [r for r in neg if (r["run"] == q["run"]) == own and r["cond"] == q["cond"]]
            if ok:
                r = min(ok, key=lambda r: abs(r["run"] - q["run"]))
                out.append((q, r))
                neg = [n for n in neg if n is not r]
    return out


def repeats(pr, kinks, name_of, fmt, sx, unit):
    """同一個條件（溫度、磁場、閘極）量了兩對以上（v2.173.0，使用者 2026-12-27）：Ic 平均 ± 每次差多少、有沒有一次比一次大（還在變）、
    正負差的有沒有比每次的跳動大（= 這個磁場是不是真的正負不一樣）→ (幾行字, [[條件, 次數, Ic⁺, ±, |Ic⁻|, ±]…])。"""
    P_, N_ = name_of
    by, out, rows = {}, [], []
    for q, r in pr:
        by.setdefault(q["cond"], []).append((q, r))
    for cond, two in by.items():
        if len(two) < 2:
            continue
        stat = []
        for k in (0, 1):
            got = sorted({t[k]["run"]: (kinks.get(id(t[k])), float(np.median(np.diff(np.unique(t[k]["x"]))))) for t in two}.items())
            y = np.array([v for _r, (v, _s) in got if v], float)
            stat.append((y, max((s for _r, (_v, s) in got), default=0.0)))
        if min(len(y) for y, _s in stat) < 2:
            continue
        say = []
        for (y, _s), nm in zip(stat, (P_, N_)):
            say.append(f"{nm} {fmt(y.mean())} ± {np.std(y, ddof=1) / sx:.2g}（最大差 {np.ptp(y) / sx:.3g}）")
        out.append(f"重複 {min(len(y) for y, _s in stat)} 次　{two[0][0]['named']}：" + "、".join(say))
        for (y, s), nm in zip(stat, (P_, N_)):
            d = np.diff(y)
            if len(y) >= 3 and (np.all(d > 0) or np.all(d < 0)) and np.ptp(y) > 3 * s:
                out.append(f"  ⚠ {nm} 一次比一次{'大' if d[0] > 0 else '小'}（{fmt(y[0])} → {fmt(y[-1])}）：還在變，不是亂跳。磁場停下來之後等久一點再量，先不要拿來校正中心")
        (a, sa), (b, sb) = stat
        gap, err = a.mean() - b.mean(), float(np.sqrt(np.var(a, ddof=1) / len(a) + np.var(b, ddof=1) / len(b) + (sa ** 2 + sb ** 2) / 12))
        out.append(f"  {P_} − {N_} = {gap / sx:+.3g} ± {err / sx:.2g} {unit}".rstrip() + (
            "：比每次的跳動大，這個磁場正負真的不一樣大" if abs(gap) > (4.5 if len(a) < 4 else 3) * err else "：和每次的跳動差不多，這個磁場正負一樣大（像是零場的中心）"))
        rows.append([two[0][0]["named"], min(len(a), len(b)), float(a.mean()), float(np.std(a, ddof=1)), float(b.mean()), float(np.std(b, ddof=1))])
    return out, rows


def on_map(app):
    """圖上方的一鍵：跳到同樣條件的磁場色圖，把這些固定磁場的 IV 疊在描線上（v2.173.0）。"""
    from ..analysis2d import fixed_iv as FI
    from ..analysis2d.ic_trace import NAME as TRACE
    infos = [i for i in app._selected_infos() if FI.parked(i) is not None]
    ids = FI.maps_of(infos[-1], app.all_runs) if infos else ()
    if not ids:
        app.status("沒有找到同樣條件的磁場色圖：要同一組接點、同一個溫度、同一個閘極", "info")
        return
    app.select_run_ids(sorted(ids))
    app.features.select(TRACE)
    app.set_params({"tr_iv": True}, f"run {'、'.join(map(str, sorted(ids)))} 的描線，疊上固定磁場量的 IV：▲ 往上走到、▼ 往下走到，紅圈 = 對不上")


def _offer_map(app, text):
    from ..analysis2d import fixed_iv as FI
    i = next((i for i in reversed(app._selected_infos()) if FI.parked(i) is not None), None)
    return text if i is not None and FI.maps_of(i, app.all_runs) else None


on_map.offer = _offer_map


def show_wave(app, ids=None):
    """「標出方波的電流範圍」：ids = 先只選這幾筆（好幾個磁場一起選的時候）。"""
    if ids:
        app.select_run_ids(sorted(ids))
    app.set_params({"mirror_wave": True}, "正負對折：黃色 = 方波可以用的電流，虛線 = 正中間（再按「加畫」那一顆就關掉）")


def remembered(pr, kinks, name_of, fmt):
    """同一個條件重複量的：Ic 會不會跟著「前一次掃哪一邊」變（core/wave.memory）→ ({條件: 同樣條件的跳動}, 幾行字)。一筆裡正負都有的不看（沒有前一次）。"""
    by, sds, out = {}, {}, []
    for t in {id(t): t for ab in pr for t in ab if ab[0]["run"] != ab[1]["run"]}.values():
        by.setdefault(t["cond"], []).append((t["run"], t["side"], kinks.get(id(t)), t))
    for cond, got in by.items():
        step = max(float(np.median(np.diff(np.unique(t["x"])))) for *_q, t in got)
        mem, sds[cond] = WV.memory([q[:3] for q in got], step)
        if not mem:
            sds[cond] = None
        for s, (a, b) in mem.items():
            out.append(f"⚠ {name_of[0 if s > 0 else 1]} 會記得前一次掃的方向：{got[0][3]['named']}，前一次同方向 {fmt(a)}、反方向 {fmt(b)}。多半是卡住的磁通：每個磁場先掃過更上面那一跳洗掉再量；"
                       "分開掃正、負的 2D，正負差有一部分可能是這樣來的")
    return sds, out


def waves_of(pr, kinks, order, sds=None):
    """每一個條件（溫度、磁場、閘極）→ [(條件, 那幾對, core/wave.window 的結果)…]。"""
    by = {}
    for q, r in pr:
        by.setdefault(q["cond"], []).append((q, r))
    out = []
    for cond, two in by.items():
        runs = [[(t[k]["x"], t[k]["y"], kinks.get(id(t[k]))) for t in {(t[k]["run"]): t for t in two}.values()] for k in (0, 1)]
        w = WV.window(runs[0], runs[1], order, (sds or {}).get(cond))
        if w:
            out.append((cond, two, w))
    return out


def _start(q):
    """I ≈ 0 的 Y（最裡面幾點的中位數）；沒有量到 0 附近 → None。"""
    n = max(3, int(0.01 * len(q["x"])))
    return float(np.median(q["y"][:n])) if q["x"][0] <= 0.05 * q["x"][-1] else None


@analysis("1D", NAME, group="看圖", icon="⇋", order=39, trim=True, params=[
    P("legs", "比哪一段", LEGS[0], LEGS, tip="往外掃（0 → 最大）量到的是切換電流，往回掃的是回復電流，本來就不一樣大：兩邊要用同一種才能比"),
    P("flip", "翻過來的時候", FLIP[0], FLIP, tip="V 對 I 是奇函數：X、Y 都變號；dV/dI、電阻是偶函數：只有 X 變號。自動看兩邊最外面的正負號"),
    P("zero", "兩條都從 0 開始（減掉 I = 0 的電壓）", False, tag="從 0 開始",
      tip="放大器的零點沒對準時，翻過來兩條會差兩倍的零點，看起來像不對稱"),
    P("kink", "標出剛開始跳起來的那一點", True, tip="和 ◈ 轉折點同一個找法：從 0 往外第一個明顯的轉折。找不到、慢慢彎的不標"),
    I0.param("看圖"),
    P("mirror_diff", "下面加畫兩條的差", False, aux=True, shared=True, tip="同一個 |I|：（I > 0）−（I < 0 翻過來）"),
    P("mirror_b", "下面加畫 Ic⁺、|Ic⁻| 對磁場", False, aux=True, shared=True, active=lambda p: p.get("kink", True), needs="「標出剛開始跳起來的那一點」要開著",
      tip="停在三個以上的磁場各量正、負：磁場是描述裡寫的那個（By_-0.5mT）。可以和磁場掃描的 2D「描出隨磁場變的 Ic」對照"),
    P("mirror_wave", "加畫：方波可以用的電流範圍", False, aux=True, shared=True, active=lambda p: p.get("kink", True), needs="「標出剛開始跳起來的那一點」要開著",
      tip="要做 ±I 輪流切換（方波、整流）的時候用。黃色 = 一邊有電阻、另一邊還是 0 的電流，虛線 = 正中間。同一個磁場的正、負 IV 一起選（各重複 3 次以上最好），正的一種顏色、負的一種顏色"),
], help="把 I < 0 那一半繞原點翻過來，和 I > 0 那一半疊在一起（不同顏色），直接看兩邊差多少。"
        "同一筆的兩半，或兩筆（0 → + 和 0 → −）都可以。")
def mirror(fig, items, p):
    from ..core.kink import first_kink, y_at
    from ..core.runfilter import condition, field_settings, field_text, run_span, tell_apart, varies, voltage_settings
    from ..core import ivkind as IK
    seen = [IK.verdict(it) for it in items]
    flat = p.get("kink", True) and seen and all(v and v["sc"] == "no" for v in seen)      # 沒有超導轉變的：對折照畫，不標轉折點、不給 Ic（v2.175.0）
    if flat:
        p = dict(p, kink=False)
    curves = curves_of(items)
    sx, xl = axis_scale([c.x for c in curves])
    sy, yl = axis_scale([c.y for c in curves])
    order = min(2, max(pre_order(curves[0].y), int(getattr(curves[0].y, "times", 0) or 0)))      # lock-in 的 dV/dI、資料處理微分過的
    runs_, amp_ = [it.run_id for it in items], curves[0].x.unit == "A"
    off = lambda run: I0.value(p, sx, run) if amp_ else 0.0                  # 扣掉電流零點（v2.206.0）：橫軸是樣品真的電流      # noqa: E731
    parts, blunt, few = [], "", []
    for it, c in zip(items, curves):
        exp = getattr(it.info, "exp_name", "")
        cond = (None if it.T is None else float(f"{it.T:.2g}"), tuple((ax, round(b, 9)) for ax, b, _v, _u in field_settings(exp)), tuple(voltage_settings(exp)))
        own = sharp(it)         # 開了平滑：曲線照平滑的畫，轉折點用沒平滑的找（平滑會把跳變抹寬，Ic 變小；v2.173.0）
        cs = c if own is it else own.curve()
        blunt = max(blunt, PL.smooth_note(it.steps, "轉折點", ("會", "曲線", "")), key=len) if own is not it else blunt
        two_ = halves(c.x.values, c.y.values)
        if not two_:
            few.append((it.run_id, "點太少（一半不到 6 點）"))
        for q, w in zip(two_, halves(cs.x.values, cs.y.values)):
            parts.append(dict(q, x=q["x"] + q["side"] * off(it.run_id), raw=(w["x"], w["y"]), it=it, run=it.run_id, cond=cond, named=(condition(it.info, {"T", "B", "gate"}) if hasattr(it.info, "exp_name") else "") or it.label))
    use, same = pick(parts, p.get("legs", LEGS[0]))
    name, _, unit = xl.partition(" (")
    unit = unit.rstrip(")")
    sides = {q["side"] for q in use}
    if len(sides) < 2:
        have = "正" if 1 in sides else "負"
        more = "" if not use else f"現在只有{have}電流的：\n再選一筆{'負' if have == '正' else '正'}電流的（按住 Ctrl 點），\n或選正負都有掃的那一筆"
        if len({q["side"] for q in parts}) == 2:
            more = "「比哪一段」選的方向只有一邊有：\n改成「自動」或「全部」"
        empty_page(fig, "要有正電流、負電流兩半才能對折", more)
        return Result(text="要有正電流、負電流兩半才能對折。" + more.replace("\n", ""))
    odd = {FLIP[1]: True, FLIP[2]: False}.get(p.get("flip"), is_odd(use))
    runs = {q["run"] for q in use}
    pr = pairs(use)
    if len(pr) > 1:                                           # 好幾個磁場：照溫度、磁場由小到大排（圖例、表都是）
        rank = lambda q: (q["cond"][0] or 0.0, [b for _ax, b in q["cond"][1]], q["run"])      # noqa: E731
        pr.sort(key=lambda ab: rank(ab[0]))
        use = sorted(use, key=rank)
    for q in use:
        q["y"] = -q["y"] if odd and q["side"] < 0 else q["y"]
        q["y0"] = _start(q)
        if p.get("zero") and q["y0"] is not None:
            q["y"] = q["y"] - q["y0"]
    at_B = {b for q, _r in pr for _ax, b in q["cond"][1][:1]}      # 停在哪幾個磁場
    vs = bool(p.get("mirror_b")) and p.get("kink", True) and len(at_B) >= 3
    gs = fig.add_gridspec(1 + bool(p.get("mirror_diff")) + vs, 1, height_ratios=[2.2] + [1] * bool(p.get("mirror_diff")) + [1.3] * vs)
    ax = fig.add_subplot(gs[0])
    axd = fig.add_subplot(gs[1], sharex=ax) if p.get("mirror_diff") else None
    lone = len({q["cond"] for q, _r in pr}) == 1 and amp_                     # 只有一個磁場：可以標方波的電流
    wave = bool(p.get("mirror_wave")) and p.get("kink", True) and lone
    two = len(use) == 2 and not wave                          # 兩條：一定兩種顏色；好幾對：同一對同一色，翻過來的用虛線
    vary = varies([it.info for it in items])
    say = tell_apart([q["it"].info for q, _r in pr]) if len(pr) > 1 and all(hasattr(q["it"].info, "exp_name") for q, _r in pr) else {}
    mate = {id(r): q for q, r in pr} if not two and not wave else {}        # 好幾個磁場：正、負兩筆同一個顏色，圖例一對一行，寫是哪個磁場（v2.172.0，使用者 2026-12-27）
    paired = {id(q): r for q, r in pr} if not two and not wave else {}
    named = lambda q: condition(q["it"].info, vary)      # noqa: E731

    def both(q, r):
        """一對的名字：「By −0.5 mT (12 / 13)」。"""
        ids, t = str(q["run"]) if q["run"] == r["run"] else f"{q['run']} / {r['run']}", say.get(q["run"]) or named(q)
        return f"{t} ({ids})" if t else f"run {ids}"
    sign = {s: t.replace("I", name.replace("$", ""), 1) for s, t in ((1, "I > 0"), (-1, "I < 0 翻過來"))}
    if paired:                                                 # 圖例最上面兩行：實線 = I > 0、虛線 = I < 0 翻過來（v2.173.0，使用者 2026-12-27「確實需要標記」；以前只有一行小字）
        for s, dash in ((1, "-"), (-1, "--")):
            ax.plot([], [], dash, color="0.35", lw=1.6, label=sign[s], gid="nohover")

    if wave:                                                   # 重複量的：正的同一種顏色、負的同一種，每次差多少一眼看到（v2.221.0）
        sign = {s: f"{t}（{run_span(q['run'] for q in use if q['side'] == s)}）" for s, t in sign.items()}
        for s, col in ((1, RED), (-1, BLUE)):
            ax.plot([], [], "-", color=col, lw=1.6, label=sign[s], gid="nohover")

    def line_name(q):
        """一條一行的圖例：「I > 0　By −0.5 mT (12)」。自己改過名字的（點兩下圖例）照自己的。"""
        it = q["it"]
        if f"({it.run_id})" not in it.label and it.label != f"run {it.run_id}":
            return f"{sign[q['side']]}　{it.label}"
        say = named(q) or field_text(getattr(it.info, "exp_name", ""))
        return sign[q["side"]] + (f"　{say}" if say else "") + f" ({it.run_id})"
    for q in sorted(use, key=lambda q: -q["side"]):
        col = mate[id(q)]["it"].color if id(q) in mate else q["it"].color
        if two and q["side"] < 0 and len(runs) == 1:
            col = contrast_color(col)
        if wave:
            col = RED if q["side"] > 0 else BLUE
        q["color"] = col
        neg = q["side"] < 0
        ln, = ax.plot(*break_jumps(q["x"] / sx, q["y"] / sy)[:2], "--" if neg and not two and not wave else "-", color=col, lw=1.1 if wave else 1.4,
                      label="_nolegend_" if id(q) in mate or wave else both(q, paired[id(q)]) if id(q) in paired else line_name(q))
        q["line"] = ln
        ln.lta_groups = (sign[q["side"]],) if paired or wave else ()   # 點圖例的「I > 0」：所有 I > 0 的一起藏
    if two:
        from ..analysis2d._common import see_both
        see_both(*(next((q["line"] for q in use if q["side"] == s), None) for s in (1, -1)))
    kinks = {}
    if p.get("kink", True):
        for q in use:
            x_, y_ = q["raw"]
            got = first_kink(x_, -y_ if odd and q["side"] < 0 else y_, side=1, order=order)
            if got:
                kinks[id(q)] = at = float(got["x"]) + q["side"] * off(q["run"])
                mk, = ax.plot([at / sx], [y_at(q["x"], q["y"], at) / sy], "o", ms=8, mfc="none", mew=1.8, color=q["color"], gid="nohover")
                mk.lta_groups = (sign[q["side"]],) if paired or wave else ()
    cur = lambda v: f"{v / sx:.4g} {unit}".strip()      # noqa: E731
    P_, N_ = ("Ic⁺", "|Ic⁻|") if curves[0].x.unit == "A" else ("+ 邊", "− 邊")
    sds, kept = remembered(pr, kinks, (P_, N_), cur) if kinks and use[0]["out"] else ({}, [])
    waves = waves_of(pr, kinks, order, sds) if kinks and amp_ and odd == (order == 0) and same and use[0]["out"] else []      # 要都是往外掃的（切換電流）
    best = max((t for t in waves if t[2]["I"] is not None), key=lambda t: (t[2]["hi"] - t[2]["lo"]) / t[2]["hi"], default=None)
    if wave and best:
        w = best[2]
        ax.axvspan(w["lo"] / sx, w["hi"] / sx, color=WV.YELLOW, alpha=0.25, lw=0, zorder=0, gid="nohover", label=f"方波可以用：{w['lo'] / sx:.4g}–{cur(w['hi'])}")
        ax.axvline(w["I"] / sx, color=WV.EDGE, lw=0.9, ls="--", gid="nohover", label=f"正中間：{cur(w['I'])}")
    ax.set_xlabel(f"|{name}|" + (f" ({unit})" if unit else ""))
    ax.set_ylabel(yl)
    ax.legend(fontsize=8)
    ax.margins(x=0.02)
    lines = [("I < 0 的那一半繞原點翻過來（I → −I、V → −V）" if odd else "I < 0 的那一半左右翻過來（I → −I，Y 不變號）")
             + "；" + ("兩邊都是往外掃（0 → 最大）" if same and use[0]["out"] else "兩邊都是往回掃（最大 → 0）" if same else
                      "一邊往外掃（切換）、一邊往回掃（退回超導）")]
    cards, table, actions = [], [], []
    fmt = lambda v: f"{v / sx:.4g} {unit}".strip()      # noqa: E731
    rows_ = []
    for q, r in pr:
        who = f"run {q['run']}" if q["run"] == r["run"] else f"run {q['run']}（+）、{r['run']}（−）"
        if vary:
            who = f"{named(q)}　{who}"
        a, b = kinks.get(id(q)), kinks.get(id(r))
        step = float(max(np.median(np.diff(np.unique(q["x"]))), np.median(np.diff(np.unique(r["x"])))))
        if a and b:
            d, eta = a - b, (a - b) / (a + b)
            tie = abs(d) <= 1.5 * step
            if len(pr) < 3:
                lines.append(f"{who}：{P_} {fmt(a)}、{N_} {fmt(b)}，差 {d / sx:+.3g} {unit}"
                             + (f"（不到兩個電流點，每步 {fmt(step)}：分不出來）" if tie else f"，η = {eta * 100:+.1f} %"))
            else:                                              # 好幾個磁場：排成表，一眼看得到 Ic 怎麼跟著磁場變
                rows_.append([named(q) or q["it"].label.split(" (")[0], f"{q['run']}" + (f" / {r['run']}" if r["run"] != q["run"] else ""), f"{a / sx:.4g}", f"{b / sx:.4g}",
                              f"{d / sx:+.3g}", "分不出來" if tie else f"{eta * 100:+.1f} %"])
            B_ = field_settings(getattr(q["it"].info, "exp_name", ""))
            table.append([q["run"], r["run"], a, b, d, eta, q["it"].T if q["it"].T is not None else "", B_[0][1] if B_ else ""])
            if not cards:
                cards = [(P_, fmt(a)), (N_, fmt(b)), ("差", f"{d / sx:+.3g} {unit}")] + ([] if tie else [("η", f"{eta * 100:+.1f} %")])
        elif p.get("kink", True):
            lines.append(f"{who}：" + ("兩邊都" if not a and not b else P_ if not a else N_) + "找不到明顯的轉折，只畫圖")
        if q["y0"] is not None and r["y0"] is not None and not p.get("zero"):
            gap = q["y0"] - r["y0"]
            full = max(np.ptp(q["y"]), np.ptp(r["y"]))
            if odd and abs(gap) > 0.01 * full:
                lines.append(f"⚠ {who}：I = 0 的電壓差 {gap / sy:+.3g}（零點沒對準的話，翻過來會差兩倍）")
                if not actions:
                    actions.append(("兩條都從 0 開始", lambda app: app.set_params({"zero": True}, "正負對折：減掉 I = 0 的電壓（Ctrl+Z 復原）")))
        if axd is not None:
            hi = min(q["x"][-1], r["x"][-1])
            g = np.linspace(max(q["x"][0], r["x"][0]), hi, max(200, min(len(q["x"]), 4000)))
            axd.plot(g / sx, (np.interp(g, q["x"], q["y"]) - np.interp(g, r["x"], r["y"])) / sy, color=q["color"], lw=1.1, label=who)
    if rows_:
        from ..analysis2d.ic_trace import text_table
        if lone:                                               # 都是同一個條件：那一欄每一列一樣，不寫（條件在「重複 N 次」那一行）
            rows_ = [[""] + q[1:] for q in rows_]
        lines += ["  " + t for t in text_table([["" if lone else "條件", "run", f"{P_}（{unit}）" if unit else P_, f"{N_}（{unit}）" if unit else N_, "差", "η"]] + rows_)]
        cards = [] if lone else [(f"{len(rows_)} 組", "、".join(dict.fromkeys(q[0] for q in rows_)) if len(rows_) <= 3 else f"{rows_[0][0]} ~ {rows_[-1][0]}")]
        big = max(table, key=lambda t: abs(t[5]))
        cards += [("η 最大", f"{big[5] * 100:+.1f} %" + ("" if lone else f"（{rows_[table.index(big)][0]}）"))]
    if blunt and kinks:
        lines.append(blunt)
    again, rep = repeats(pr, kinks, (P_, N_), fmt, sx, unit) if len(pr) > 1 else ([], [])
    lines += again + kept
    if lone and len(rep) == 1:                                 # 同一個條件重複量：結果卡寫平均（以前是「4 組　1.9 K ~ 1.9 K」，看不出是多少；v2.221.0）
        _n, n_, a, sa, b, sb = rep[0]
        cards = [(f"{P_}（{n_} 次平均）", f"{fmt(a)} ± {sa / sx:.2g}"), (f"{N_}（{n_} 次平均）", f"{fmt(b)} ± {sb / sx:.2g}"), ("差", f"{(a - b) / sx:+.3g} {unit}"), ("η", f"{100 * (a - b) / (a + b):+.1f} %")]
    show = best or (waves[0] if waves and wave else None)
    if show and (wave or show[2]["n"] >= 2 and not show[2]["tight"]):          # 沒有勾的：重複量過、真的差很多才提一行
        lines += WV.words(show[2], cur, "" if len(waves) == 1 else f"最適合的是 {show[1][0][0]['named']}")
    if best:
        cond, sel, w = best
        here = [b for _ax, b in cond[1][:1]]
        ids = {t["run"] for ab in sel for t in ab}
        text = WV.code(run_span(ids), sel[0][0]["it"].T, here[0] if here else None, None, w["I"], w["lo"], w["hi"], WV.does(w["on"], w["V"]), w["hop"], w["first"])
        if not wave and w["n"] >= 2:                          # 只有一對：不多一顆按鈕，「加畫」裡面一樣有
            actions.append(("標出方波的電流範圍" if lone else "只看最適合方波的那一組", lambda app: show_wave(app, None if lone else ids)))
        if wave or w["n"] >= 2:
            actions.append(("複製方波的參數", lambda app: app.copy_text(text, WV.COPIED)))
        cards += [("方波的電流", cur(w["I"]))] if wave else []
    if table:
        lines.append(f"η =（{P_} − {N_}）÷（{P_} + {N_}）")
        if len(table) == 1:
            lines += ["只有一對：切換電流每次量本來就會跳一點。", "要重複量幾次、或反轉磁場看差的方向會不會跟著反過來，才能說是二極體效應"]
        if curves[0].x.unit == "A":
            worst = max(table, key=lambda t: abs(t[4]))[4]
            lines = I0.told(p, sx, unit, runs_) + lines + ([I0.caveat(worst, sx, unit)] if not I0.filled(p, sx, runs_) and cards and any(c[0] in ("η", "η 最大") for c in cards) else [])
    left = [q for q in use if not any(q is x for ab in pr for x in ab)]
    if left:
        lines.append("沒有配到對的（溫度、磁場、閘極不一樣）：" + "、".join(f"run {q['run']}（{'+' if q['side'] > 0 else '−'}）" for q in left))
    if axd is not None:
        axd.axhline(0, color="0.6", lw=0.8, gid="nohover")
        axd.set_xlabel(ax.get_xlabel())
        axd.set_ylabel("（+）−（−）" + (" " + yl[yl.rfind("("):] if yl.endswith(")") else ""), fontsize=8)
        ax.set_xlabel("")
        ax.tick_params(labelbottom=False)
    if vs and table:
        axb = fig.add_subplot(gs[-1])
        got = np.array([[t[7], t[2], t[3]] for t in table if t[7] != ""], float)
        got = got[np.argsort(got[:, 0], kind="stable")]
        kb, ub = (1.0, "T") if np.abs(got[:, 0]).max() >= 0.5 else (1e-3, "mT")      # 和描述、表裡寫的一樣（以前 −1.3 mT 會寫成 −1300 μT）
        at = np.unique(got[:, 0])                              # 同一個磁場量了好幾次：線走平均，每一次是淡的點（v2.173.0）
        for k, (lab, mark, col) in enumerate(((P_, "o-", "#2563eb"), (N_, "s--", "#f59e0b"))):
            axb.plot(at / kb, [got[got[:, 0] == b, 1 + k].mean() / sx for b in at], mark, ms=5, lw=1.3, color=col, label=lab)
            if len(at) < len(got):
                axb.plot(got[:, 0] / kb, got[:, 1 + k] / sx, "o", ms=3, color=col, alpha=0.45, gid="nohover")
        axb.set_xlabel(f"B ({ub})")
        axb.set_ylabel("Ic" + (f" ({unit})" if unit else ""))
        axb.set_ylim(bottom=0)
        axb.legend(fontsize=8)
    c0 = curves[0]
    rows = [[q["run"], "+" if q["side"] > 0 else "-", a, b] for q in use for a, b in zip(q["x"], q["y"])]
    ex = {"folded": (["run_id", "side", f"|{c0.x.name}| ({c0.x.unit})", f"{c0.y.name} ({c0.y.unit})"], rows)}
    if table:
        ex["Ic"] = (["run_plus", "run_minus", f"Ic+ ({c0.x.unit})", f"|Ic-| ({c0.x.unit})", f"delta ({c0.x.unit})", "eta", "T (K)", "B in name (T)"], table)
    if best:
        w = best[2]
        ex["square_wave"] = (["condition", "n", f"I ({c0.x.unit})", f"from ({c0.x.unit})", f"to ({c0.x.unit})", "resistive side", "V (V)"],
                             [[best[1][0][0]["named"], w["n"], w["I"], w["lo"], w["hi"], "+" if w["on"] > 0 else "-", "" if not np.isfinite(w["V"]) else w["V"]]])
    if rep:
        ex["Ic_repeat"] = (["condition", "n", f"Ic+ mean ({c0.x.unit})", f"Ic+ std ({c0.x.unit})", f"|Ic-| mean ({c0.x.unit})", f"|Ic-| std ({c0.x.unit})"], rep)
    if rep and max(r[1] for r in rep) >= 3:                                 # 重複量了三對以上：有一頁專門看（v2.182.0）
        from . import repeat as RP
        actions.append(("重複量的平均、誤差", RP.open_page))
    if at_B:
        actions.append(("和磁場色圖的描線比", on_map))
    if flat:
        lines.append(f"沒有標轉折點、不給 Ic：沒有看到超導轉變（run {items[0].run_id}：{IK.why(seen[0])}）")
        actions.append(("當作有超導轉變", IK._act("yes", [it.run_id for it in items])))
    step_ = float(np.median(np.diff(np.unique(use[0]["x"]))))               # 退回的真的比較小才提醒（v2.207.0）
    slow = next((h for q, r in pr if kinks.get(id(q)) and kinks.get(id(r)) for h in [OW.of_two(q, r, lambda w: [kinks[id(w)]], step_)] if h), None) if curves[0].x.unit == "A" and not same else None
    lines = OW.said([slow], [q["run"] for ab in pr for q in ab if not q["out"]], "正負差多少") + lines if slow else lines
    return Result(text="\n".join(said(few) + lines), cards=cards, doubt={c[0]: OW.MIXED for c in cards if c[0] in ("差", "差最多", "η", "η 最大")} if slow else {}, actions=actions, export=ex, hide_aux=(() if len(at_B) >= 3 else ("mirror_b",)) + (() if lone else ("mirror_wave",)),
                  hint="圈 = 從 0 往外剛開始跳起來的那一點；想看哪裡差最多：「＋ 輔助 → 下面加畫兩條的差」")
