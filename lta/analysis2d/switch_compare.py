"""「切換電流 Ic vs B」選兩張以上：每張各自找 Ic(B)、各自做 Fraunhofer 擬合，疊在同一張圖比（v2.174.0，
使用者 2026-12-27：「切換電流這個功能的分析挺好的…單一一張圖也可以試用這樣的分析，若我有選兩張圖也要能比較分析」）。

  · 找 Ic 的方法、擬合範圍、W / L 和選一張時同一套參數，數字和單獨選那一張時一樣
  · 兩、三張：左邊把每張色圖也畫出來（看描得對不對）；更多張只疊 Ic(B)
  · 兩條曲線：下面寫最大 Ic、ΔB、B₀、Ic₀ 各差多少、超不超過擬合誤差，和這個差通常代表什麼
"""
from __future__ import annotations

import numpy as np

from ..core.common import word_ink
from ..core.measurement import is_field
from ..core import hues as HU
from ..core import oneway as OW
from ..core.registry import Result, sharp
from . import _izero as I0
from ._common import (IC_EDGE_M, IC_METHODS, IC_TRACE_M, add_map, color_limits, current_unit, fmt_current, fraunhofer_fit, fraunhofer_report, fraunhofer_width,
                      ic_doubt, load_view, origin_note, to_float, RANGES)

MAPS = 3                                          # 最多畫幾張色圖
SIDE = {1: "Ic⁺", -1: "|Ic⁻|"}


def scanned(I):
    """這張圖掃了哪幾邊的電流 → {1}、{-1} 或 {1, -1}。"""
    I = np.asarray(I, float)
    top = float(np.nanmax(np.abs(I))) if np.isfinite(I).any() else 0.0
    return {s for s in (1, -1) if top > 0 and np.nanmax(s * I) > 0.05 * top}


def traced(it, p):
    """描出隨磁場變的那條 → ((Ic⁺, |Ic⁻|), "")；三成以上的磁場描不到 → (None, 為什麼改用電壓門檻)。"""
    return traced_map(sharp(it).map2d(), p, it.run_id)


def strays(m, got):
    """門檻、斜率找的 Ic 和「描出隨磁場變的那條」比：一成五以上的磁場差很多（超過三個電流點和一成）→ 要說的那一行；不然 ""（v2.204.0）。
    編的資料：小的 Ic 低於自動門檻的時候，真的 96 μA 會量成 160；斜率法整排抓到橫線。"""
    from .ic_trace import map_ic
    from .switching import moves
    I = np.asarray(m.fast.values, float)
    row = I[0][np.isfinite(I[0])]
    if len(row) < 8 or len(I) < 12:
        return ""
    step, ref = float(np.median(np.abs(np.diff(row)))), map_ic(m, dict(tr_use=""), None)
    for r, y in zip(ref, got):
        y = np.asarray(y, float)
        ok = np.isfinite(r) & np.isfinite(y)
        if ok.sum() < 12 or not moves(I, r):
            continue
        off = ok & (np.abs(y - r) > np.maximum(3 * step, 0.1 * np.abs(r)))
        if off.sum() >= 0.15 * ok.sum():
            k = int(np.argmax(np.where(off, np.abs(y - r), 0)))
            return (f"⚠ {off.sum() / ok.sum():.0%} 的磁場和「描出隨磁場變的那條」差很多（最多的一個：{fmt_current(y[k])}，描線是 {fmt_current(r[k])}）："
                    "小的 Ic 還沒到門檻、或抓到一直不動的橫線 → 「切換電流怎麼判斷」改用描線")
    return _second(m, got)


def _second(m, got):
    """這張圖有兩種 Ic（先跳一小步、再整個跳上去），門檻、斜率找到的是第二個 → 說一聲；不然 ""（v2.205.0）。"""
    from ._small import SHORT, has
    from .ic_trace import item_parts
    for q in item_parts(m, {}, 1.0, None):
        y = np.asarray(got[0 if q["side"] > 0 else 1], float)[q["idx"]]
        ok = q["two"] & np.isfinite(y) & np.isfinite(q["v"]) & np.isfinite(q["other_v"]) if has(q) else np.zeros(1, bool)
        if ok.sum() >= 5 and np.mean(np.abs(y - q["other_v"])[ok] < np.abs(y - q["v"])[ok]) > 0.5:
            a, b = float(np.median(q["v"][ok])), float(np.median(y[ok]))
            return (f"有 {int(q['two'].sum())} 個磁場會先跳一小步（大約 {fmt_current(a)}）再整個跳上去（大約 {fmt_current(b)}），有兩種 Ic："
                    f"這裡找到的是{SHORT[2]}。要{SHORT[1]}（最先跳的）→「切換電流怎麼判斷」改用描線")
    return ""


def traced_map(m, p, run=None):
    """traced，直接給一張 Map2D（兩張拼起來的沒有 run 編號：手動改過的點不算）。"""
    from .ic_trace import map_ic
    got = map_ic(m, p, run)
    share = max((float(np.isfinite(got[0 if s > 0 else 1]).mean()) for s in scanned(m.fast.values)), default=0.0)
    if share >= 0.3 or str(p.get("tr_by") or "").startswith("原始") or str(p.get("tr_fix") or "").strip():
        return got, ""
    return None, (f"看不清楚隨磁場變的那條線（只描到 {share:.0%} 的磁場：點太少或雜訊太大）→ 這次改用「電壓門檻」，參數沒有改")


def read(it, p):
    """一張 2D → dict(it, v, x = 磁場（v 的顯示單位）, B = 平移後的磁場 T, 1: Ic⁺, −1: |Ic⁻|（照設定的電流）, off = 電流零點, sides, note)。"""
    method, note = p.get("ic_method", IC_METHODS[0]), ""
    p0, p = p, I0.without(p)
    shift, x0 = bool(p.get("shift")), p.get("x0")
    got = None
    if method == IC_TRACE_M:
        got, note = traced(it, p)
        method = method if got is not None else IC_METHODS[0]
    if got is None:
        from .ic_overlay import SIDES, _item_ic
        got = _item_ic(it, dict(p, ic_method=method, side=SIDES[2]))[1:3]
    sides = scanned(it.map2d().fast.values)
    ref = got[0] if 1 in sides else got[1]
    if method in (IC_EDGE_M, IC_TRACE_M):
        from .ic_trace import view_centered
        v = view_centered(it, np.asarray(ref, float), shift, x0, p.get("cross_pct"))
    else:
        v = load_view(it, shift, p.get("thr") or 0, x0, method=method, smooth=int(p.get("ic_smooth") or 0), window=int(p.get("ic_win") or 5), cross=p.get("cross_pct"))
    return {"it": it, "v": v, "x": np.asarray(v.s_axis, float), "sides": sides, "note": note, "method": method, "off": I0.value(p0, v.f_scale or 1.0, it.run_id),
            1: np.asarray(got[0], float), -1: np.asarray(got[1], float)}


def lines_of(data, negative=True):
    """要畫的曲線：每一筆的每一邊一條 → [dict(d, side, x（第一筆的單位）, y（A）, name, color)]。只掃一邊的，圖例本來就分得出來。"""
    s0, out = data[0]["v"].s_scale, []
    for d in data:
        both = d["sides"] == {1, -1} and negative
        for s in (1, -1):
            if s not in d["sides"] or (s < 0 and d["sides"] == {1, -1} and not negative):
                continue
            lab = str(d["it"].label)
            out.append(dict(d=d, side=s, run=d["it"].run_id, x=d["x"] * d["v"].s_scale / s0, y=np.abs(d[s]) + s * d["off"], color=d["it"].color, both=both,
                            name=f"{SIDE[s]}　{lab}" if both or f"I {'>' if s > 0 else '<'} 0" not in lab else lab))
    if len(out) == 2 and {q["side"] for q in out} == {1, -1}:                # 只有一對正負：+I、−I 的顏色（core/hues.py）；好幾筆的顏色是「哪一筆」
        for q in out:
            q["color"] = HU.SIGN[q["side"]]
    return out


def _gap(fa, fb, key):
    """兩個擬合出來的數字差多少、超不超過誤差（殘差前後相關時誤差照低估的倍數放大）→ (差, 誤差, 誤差內一樣)。"""
    err = [f.get("d_" + key, np.nan) * max(1.0, float(f["rep"].get("corr", 1.0) or 1.0)) for f in (fa, fb)]
    d, e = fb[key] - fa[key], float(np.hypot(*(q if np.isfinite(q) else 0.0 for q in err)))
    return d, e, bool(e > 0 and abs(d) <= 2.0 * e)


def slide(a, b, flip=False):
    """不靠擬合，直接比兩條曲線的形狀：b 要左右移多少（flip：磁場先反過來，回傳對稱的中心 at ± err）才和 a 疊得最好
    → dict(at, rms, plain)；重疊的磁場不到六成、移了也沒有變好 → None。"""
    ga, gb = (np.isfinite(q["x"]) & np.isfinite(q["y"]) for q in (a, b))
    if ga.sum() < 8 or gb.sum() < 8:
        return None
    if flip:                                                          # 磁場中心每一頁同一套（v2.207.0）
        from .ic_trace import best_flip
        (xa, ya), (xb, yb) = ((q["x"][o], q["y"][o]) for q in (a, b) for o in [np.argsort(q["x"], kind="stable")])
        fl = best_flip(xa, ya, xb, yb)
        if fl is None:
            return None
        rms = lambda d: float(np.sqrt(np.nanmean(d ** 2))) if np.isfinite(d).any() else np.inf      # noqa: E731
        return dict(at=fl["B0"], err=fl["err"], rms=rms(ya - fl["curve"]), plain=rms(ya - np.interp(xa, xb, yb, left=np.nan, right=np.nan)))
    oa, ob = np.argsort(a["x"][ga]), np.argsort(b["x"][gb])
    xa, ya, xb, yb = a["x"][ga][oa], a["y"][ga][oa], b["x"][gb][ob], b["y"][gb][ob]
    span, step = float(np.ptp(xa)), float(np.median(np.diff(np.unique(xa))))
    if not span > 0 or not step > 0:
        return None

    def rms(d):
        q = xa - d
        ok = (q >= xb[0]) & (q <= xb[-1])
        return float(np.sqrt(np.mean((ya[ok] - np.interp(q[ok], xb, yb)) ** 2))) if ok.sum() >= 0.6 * len(xa) else np.inf
    mid = (xa[0] + xa[-1] - xb[0] - xb[-1]) / 2                       # 兩段磁場的中間對齊，再左右找四成的範圍
    ds = mid + np.arange(-0.4 * span, 0.4 * span + step / 10, step / 5)
    got = np.array([rms(d) for d in ds])
    k = int(np.argmin(got))
    plain = rms(0.0) if np.isfinite(rms(0.0)) else np.inf
    if not np.isfinite(got[k]) or k in (0, len(ds) - 1) or got[k] > 0.7 * plain:
        return None
    return dict(at=-ds[k], rms=got[k], plain=plain)


def two(a, b, unit, cs, cu):
    """兩條曲線各差多少 → (文字, 結果卡)。"""
    from .ic_trace import pm, scan_up
    ia, ib = a["d"]["it"].info, b["d"]["it"].info
    n1, n2 = f"run {a['run']}", f"run {b['run']}"
    if a["run"] == b["run"]:
        n1, n2 = SIDE[a["side"]], SIDE[b["side"]]
    out, cards = [f"{n2} − {n1}："], []
    ta, tb = (float(np.nanmax(q["y"])) if np.isfinite(q["y"]).any() else np.nan for q in (a, b))
    if np.isfinite(ta) and np.isfinite(tb) and ta > 0:
        out.append(f"  最大 Ic {(tb - ta) / cs:+.4g} {cu}（{(tb / ta - 1) * 100:+.1f} %）")
        cards.append(("最大 Ic", f"{ta / cs:.4g} / {tb / cs:.4g} {cu}"))
    ways = {scan_up(ia), scan_up(ib)}
    if a["side"] != b["side"]:                                       # 一正一負：對稱的樣品 Ic⁺(B) = |Ic⁻|(2B₀ − B)
        g = slide(a, b, flip=True)
        if g:
            at = " ± ".join(pm(g["at"], g["err"])[:2])
            out.append(f"  磁場反過來，以 {at} {unit} 為中心疊得最好（平均差 {fmt_current(g['rms'])}）= 磁場真正的 0 大約設在這裡"
                       + ("" if len(ways) == 1 else "（⚠ 兩張的磁場掃描方向不一樣，磁滯也算在裡面）"))
            cards.append(("磁場中心", f"{at} {unit}"))
    else:
        g = slide(a, b)
        if g:
            out.append(f"  形狀：{n2} 往{'右' if g['at'] < 0 else '左'}移 {abs(g['at']):.3g} {unit} 和 {n1} 疊得最好（平均差 {fmt_current(g['plain'])} → {fmt_current(g['rms'])}）"
                       + ("：磁場往上、往下掃，差的是磁鐵（或樣品裡的磁通）的磁滯" if ways == {True, False} else ""))
            cards.append(("左右差", f"{g['at']:+.3g} {unit}"))
    fa, fb = a.get("fit"), b.get("fit")
    if not fa or not fb:
        return out, cards
    d, e, same = _gap(fa, fb, "dB")
    out.append(f"  ΔB {d:+.3g} ± {e:.2g} {unit}（{d / fa['dB'] * 100:+.1f} %）" + ("：在擬合誤差內，週期（有效面積）一樣" if same else ""))
    cards.append(("ΔB", f"{fa['dB']:.4g} / {fb['dB']:.4g} {unit}"))
    d, e, same = _gap(fa, fb, "Ic0")
    out.append(f"  Ic₀ {d / cs:+.3g} ± {e / cs:.2g} {cu}（{(fb['Ic0'] / fa['Ic0'] - 1) * 100:+.1f} %）" + ("：在擬合誤差內一樣" if same else ""))
    if a["side"] != b["side"]:                                       # v2.205.0：一正一負的中心看上面「反過來疊」的那一個；各自擬合的會被二極體效應拉偏
        return out, cards
    d, e, same = _gap(fa, fb, "B0")
    out.append(f"  B₀ {d:+.3g} ± {e:.2g} {unit}" + ("：在擬合誤差內一樣" if same else ""))
    cards.append(("B₀", f"{fa['B0']:.4g} / {fb['B0']:.4g} {unit}"))
    return out, cards


def compare(fig, items, p):
    from .ic_overlay import _with_own
    from .ic_trace import text_table
    p = _with_own(items, p)                                                  # 一邊在這段磁場完全不變的照樣拿來比（v2.208.0）
    data = [read(it, p) for it in items]
    curves = [q for q in lines_of(data, bool(p.get("negative", True)))]
    every = np.concatenate([q["y"] for q in curves])
    cs, cu = current_unit(every)
    v0 = data[0]["v"]
    unit = v0.s_label.partition("(")[2].rstrip(")") if v0.s_label.endswith(")") else ""
    maps = len(data) if len(data) <= MAPS else 0
    gs = fig.add_gridspec(max(maps, 1), 2 if maps else 1, width_ratios=[1, 1.15] if maps else None)
    first = None
    for k, d in enumerate(data[:maps]):                                      # 左邊：每張色圖和找到的點
        ax = fig.add_subplot(gs[k, 0], sharex=first)
        first = first or ax
        v = d["v"]
        S, F, Z, lab = v.S, v.F, v.Z, v.z_label
        if p.get("map_d"):
            from ._common import derivative_view, is_slope
            if not is_slope(v.m):
                S, F, Z, lab, _sc = derivative_view(v)
        add_map(fig, ax, S, F, Z, p.get("cmap", "magma"), color_limits(Z, RANGES[0]), lab)
        for s in sorted(d["sides"], reverse=True):
            if s > 0 or p.get("negative", True):
                ax.plot(d["x"], s * d[s] / v.f_scale, ".", ms=3, color="cyan" if s > 0 else "lime", gid="nohover")
        ax.set_title(str(d["it"].label), fontsize=9, color=word_ink(d["it"].color, ax))
        ax.set_ylabel(v.f_label)
        if k == maps - 1:
            ax.set_xlabel(v.s_label)
        else:
            ax.tick_params(labelbottom=False)
    ax2 = fig.add_subplot(gs[:, 1] if maps else gs[0])
    field = is_field(v0.m.slow.name, v0.m.slow.unit)
    want, lo, hi = bool(p.get("fraun", True)) and field, to_float(p.get("lo")), to_float(p.get("hi"))
    W, L = float(p.get("W_um") or 0), float(p.get("L_um") or 0)
    fits, doubt, any_fit = [], {}, False
    rows = [["", "最大 Ic", f"在（{unit}）", *(["ΔB", "B₀", "Ic₀", "A_eff（μm²）", "R²"] if want else [])]]
    for q in curves:
        o = np.argsort(q["x"])
        ln, = ax2.plot(q["x"][o], q["y"][o] / cs, "o-" if q["side"] > 0 else "s-", ms=3, lw=1.1, color=q["color"], mfc=q["color"] if not q["both"] or q["side"] > 0 else "none", label=q["name"])
        ln.lta_groups = (q["name"],)
        top = int(np.nanargmax(q["y"])) if np.isfinite(q["y"]).any() else None
        row = [q["name"], "—" if top is None else fmt_current(q["y"][top]), "—" if top is None else f"{q['x'][top]:.4g}"]
        if want:
            f = q["fit"] = fraunhofer_width(fraunhofer_fit(q["x"], q["y"], lo, hi), unit)
            if f is None:
                row += ["擬合不起來", "", "", "", ""]
            elif f["lone"]:                                   # v2.205.0：只有一個中央峰：不給 ΔB
                row += ["沒有看到干涉", "", "", "", ""]
                q["fit"] = None
            else:
                any_fit = True
                xx = np.linspace(np.nanmin(q["x"]) if lo is None else lo, np.nanmax(q["x"]) if hi is None else hi, 600)
                fl, = ax2.plot(xx, f["func"](xx) / cs, "--", color=q["color"], lw=1.1, alpha=0.75, gid="nohover", label="_nolegend_")
                fl.lta_groups = (q["name"],)
                fraunhofer_report(f, v0.s_scale, unit, W, L)
                f["rep"].update(run=q["run"], label=q["name"])
                fits.append(f["rep"])
                A = 2.067833848e-15 / (f["dB"] * v0.s_scale) * 1e12 if f["dB"] > 0 else np.nan
                pm = lambda k, s=1.0, f=f: f"{f[k] / s:.4g}" + (f" ± {f['d_' + k] / s:.2g}" if np.isfinite(f.get("d_" + k, np.nan)) else "")      # noqa: E731
                row += [pm("dB") + (" ⚠" if f["why"] else ""), pm("B0"), pm("Ic0", cs), f"{A:.4g}", f"{f['r2']:.3f}"]
                if f["r2_all"] < 0.5:
                    doubt.update({k: f"{q['name']} 的 Fraunhofer 擬合不起來（R² = {f['r2_all']:.2g}）" for k in ("ΔB", "B₀")})
                elif f["why"]:
                    doubt.setdefault("ΔB", f"{q['name']}：{f['why']}")
        rows.append(row)
    if any_fit:
        ax2.plot([], [], "--", color="0.35", lw=1.1, label="sinc 擬合", gid="nohover")
    ax2.set_xlabel(v0.s_label)
    ax2.set_ylabel(f"Ic ({cu})")
    y1 = np.nanmax(every) / cs if np.isfinite(every).any() else 1.0
    n_leg = len(curves) + any_fit
    ax2.set_ylim(min(0.0, ax2.get_ylim()[0]), y1 * (1.08 + 0.065 * -(-n_leg // 2)))      # 上面留給圖例，不壓到曲線
    ax2.legend(fontsize=7, loc="upper center", ncol=2, columnspacing=1.2, handlelength=1.8)
    if lo is not None or hi is not None:
        ax2.axvspan(lo if lo is not None else float(np.nanmin(curves[0]["x"])), hi if hi is not None else float(np.nanmax(curves[0]["x"])),
                    color="#3b82f6", alpha=0.08, lw=0, gid="nohover", zorder=0)
    how = p.get("ic_method", IC_METHODS[0])
    zero, runs = I0.of_items([d["it"] for d in data], p) if {q["side"] for q in curves} == {1, -1} else None, [d["it"].run_id for d in data]      # 電流零點（v2.207.0）
    fs0, fu0 = v0.f_scale or 1.0, v0.f_label.partition(" (")[2].rstrip(")")
    said0, why0 = I0.brief(zero, p, fs0, fu0, runs, float(np.nanmax(np.nan_to_num(every))))
    lines, cards = said0 + text_table(rows), [("筆數", str(len(data)))]      # 第一段：表、差多少（「量測建議」會接在第一段後面，不能把它們擠到看不到）
    pair = curves if len(curves) == 2 else [q for q in curves if q["side"] == 1] if len(data) == 2 else []
    if len(pair) == 2:                                                       # 兩筆正負都有掃：比 Ic⁺
        said, cards = two(pair[0], pair[1], unit, cs, cu)
        if len(curves) > 2:
            said[0] = said[0][:-1] + "（比 Ic⁺）："
        lines += said
    lines += ["", f"判斷方式：{how.partition('（')[0]}（和選一張時同一套設定）"]
    lines += [f"⚠ {q['name']} 的 ΔB 不可信：{q['fit']['why']}" for q in curves if q.get("fit") and q["fit"]["why"]]
    lines += [f"{q['name']}：{q['fit']['odd']}" for q in curves if q.get("fit") and q["fit"]["odd"]]
    lines += [f"run {d['it'].run_id}：⚠ {d['note']}" for d in data if d["note"]]
    from .ic_trace import dead_of
    lines += dead_of([d["it"] for d in data if d["method"] == IC_TRACE_M], p, v0.s_scale or 1.0, unit)      # 沒有超導的磁場（v2.207.0）
    for d in data:
        said = origin_note(d["v"].m.slow.sym, (d["v"].origin or 0.0) / d["v"].s_scale, unit, f" run {d['it'].run_id}")
        lines += [said] if said else []
        for name, why in ic_doubt(d["it"].map2d().fast.values, d[1], d[-1] if -1 in d["sides"] else None).items():
            doubt.setdefault("最大 Ic", f"run {d['it'].run_id}：{why}")
    if not np.isfinite(every).any():
        lines.append("每一張都找不到切換電流：換一個「切換電流怎麼判斷」試試")
    if why0:
        doubt["最大 Ic"] = why0
    slow = [(d["it"].run_id, h) for d in data for h in [OW.of_rows(d["it"].map2d().fast.values, d[1], d[-1])] if h]      # 一邊是切換、一邊是退回（v2.207.0）
    lines = [OW.alone(h, f"run {r}") for r, h in slow[:3]] + lines
    if slow:
        doubt.setdefault("最大 Ic", OW.alone(slow[0][1], f"run {slow[0][0]}")[2:])
    actions = I0.buttons(zero, p, fs0, fu0, runs)
    if {q["side"] for q in curves} == {1, -1}:
        actions.append(("正負疊在一起、找磁場中心", lambda app: app.features.select("描出隨磁場變的 Ic（正負疊在一起）")))
    if len(data) > 2:
        actions.append(("往上平移疊開", lambda app: app.features.select("多筆 Ic(B) 疊圖（干涉圖案比較）")))
    ue = cu.replace("μ", "u")
    export = {"Ic": (["run_id", "side", "label", v0.s_label, f"Ic ({ue})"],
                     [[q["run"], "+" if q["side"] > 0 else "-", q["name"], a, b / cs] for q in curves for a, b in zip(q["x"], q["y"])])}
    if want:
        num = lambda f, k, s=1.0: f[k] / s if f and k in f else ""      # noqa: E731
        export["fraunhofer_fits"] = (["run_id", "side", f"dB ({unit})", "d_dB", f"B0 ({unit})", f"Ic0 ({ue})", "R2"],
                                     [[q["run"], "+" if q["side"] > 0 else "-", num(q["fit"], "dB"), num(q["fit"], "d_dB"), num(q["fit"], "B0"), num(q["fit"], "Ic0", cs), num(q["fit"], "r2")] for q in curves])
    return Result(text="\n".join(lines), export=export, cards=cards, doubt={k: w for k, w in doubt.items() if k in dict(cards)}, fits=fits, actions=actions,
                  span=dict(ax=ax2, lo="lo", hi="hi", label="Fraunhofer 擬合範圍") if want else None,
                  hint="Shift + 拖曳右邊的 Ic 圖：每一條都只擬合那一段（Shift + 右鍵清除）· 點圖例的一項可以藏起那一條" if want else "")
