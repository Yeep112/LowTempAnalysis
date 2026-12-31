"""IV 轉折點 + Ic vs T：在 IV 上標出每一個轉折，右邊畫轉折位置和 Ic 對溫度。

找法（v2.177.0）：
  · 預設：和「轉折點追蹤 + I vs T」同一組位置（step_transitions.compute，同一組設定、同一批手動改過的點），兩頁的數字一定一樣，不用填初始猜測。
  · 二次微分（以前的找法，notebook 第 18、19 格）：二次微分峰值找 4 個轉折（neg/pos × outer/inner），照 mA 的初始猜測逐溫度追蹤。
    以前存的結果檔、自己調過參數的會自動用這個（_old_how），數字和以前一模一樣；計算核心 track_transitions() 也給批次分析（batch/jobs/tseries.py）使用。
"""
import threading
from collections import OrderedDict

import numpy as np
from ..core.lazy import savgol_filter, find_peaks

from ..core import gapless as GL
from ..core.registry import P, Result, _same_value, analysis
from ..core.common import clean_sort
from . import step_transitions as ST
from ._common import parse_floats
from ._ic_rules import RULES, SUM, apply as apply_rules, dark_advice, duplicate_note, gap_note, label_lines, meaning, not_swept, one_way, swept_side
from .linearized import STORE as LIN_STORE

NAMES = ["neg outer", "neg inner", "pos inner", "pos outer"]


# ---------------------------------------------------------------------------
# 計算核心
# ---------------------------------------------------------------------------
def _prep_d2(I, V, window_length, poly_order):
    I, V = clean_sort(I, V)
    step = np.median(np.diff(I))
    I_grid = np.arange(I[0], I[-1] + step / 2, step)
    V_grid = np.interp(I_grid, I, V)
    window = min(window_length, len(I_grid) - (len(I_grid) + 1) % 2)
    V_s = savgol_filter(V_grid, window, poly_order)
    d2 = savgol_filter(V_grid, window, poly_order, deriv=2, delta=step)
    return I_grid, V_s, d2


_D2_CACHE = OrderedDict()       # 每筆的二次微分（同樣的資料與平滑設定不重算；背景預先算鄰近溫度時也放這裡）
_D2_LOCK = threading.Lock()


def prep_item(it, window_length, poly_order):
    """一筆 run → (I_grid, V_s, d2)，單位 mA、mV；有快取。"""
    key = (id(it.ds), it.run_id, getattr(it, "proc_key", ""), int(window_length), int(poly_order))
    with _D2_LOCK:
        hit = _D2_CACHE.get(key)
        if hit is not None and hit[0] is it.ds:
            _D2_CACHE.move_to_end(key)
            return hit[1]
    I, V = it.iv()
    out = _prep_d2(I / 1e-3, V / 1e-3, window_length, poly_order)
    with _D2_LOCK:
        _D2_CACHE[key] = (it.ds, out)
        while len(_D2_CACHE) > 400:
            _D2_CACHE.popitem(last=False)
    return out


def prefetch_d2(items, p):
    for it in items:
        prep_item(it, p["d2_window"], p["d2_order"])


def prefetch(items, p):
    prefetch_d2(items, p) if is_old(p) else ST.warm(items, p)


def _find_one(I, V_s, d2, low, high):
    if not low < high:
        return np.nan, np.nan
    mask = (I >= low) & (I <= high)
    if mask.sum() < 3:
        return np.nan, np.nan
    sign = 1.0 if (low + high) > 0 else -1.0
    feature = sign * d2[mask]
    idx = np.flatnonzero(mask)
    peaks, _ = find_peaks(feature)
    peaks = peaks[feature[peaks] > 0]
    if len(peaks) == 0:
        return np.nan, np.nan
    best = idx[peaks[np.argmax(feature[peaks])]]
    return I[best], V_s[best]


def track_transitions(curves, initial_guess, window_length=15, poly_order=3,
                      first_half_width=0.12, step_in=0.20, step_out=0.05, min_gap=0.08, progress=None, preps=None):
    """curves: [(I_mA, V_mV), ...]，依溫度由低到高。每條找 4 個轉折，下一條以上一條為猜測。
    回傳 (all_I, all_V)，形狀 (N, 4)，單位 mA、mV。"""
    guesses = np.array(initial_guess, float)

    def search_range(g, first):
        if first:
            return g - first_half_width, g + first_half_width
        return (g - step_in, g + step_out) if g > 0 else (g - step_out, g + step_in)

    all_I, all_V = [], []
    for index, (I, V) in enumerate(curves):
        if progress:
            progress(index, len(curves), "二次微分找轉折")
        Ig, Vs, d2 = preps[index] if preps is not None else _prep_d2(I, V, window_length, poly_order)
        tI, tV = np.full(4, np.nan), np.full(4, np.nan)
        for outer, inner in [(0, 1), (3, 2)]:
            side = np.sign(guesses[outer])
            lo, hi = search_range(guesses[outer], index == 0)
            tI[outer], tV[outer] = _find_one(Ig, Vs, d2, lo, hi)
            lo, hi = search_range(guesses[inner], index == 0)
            limit = tI[outer] if np.isfinite(tI[outer]) else guesses[outer]
            if side > 0:
                lo, hi = max(lo, 0.0), min(hi, limit - min_gap)
            else:
                lo, hi = max(lo, limit + min_gap), min(hi, 0.0)
            tI[inner], tV[inner] = _find_one(Ig, Vs, d2, lo, hi)
        found = np.isfinite(tI)
        guesses[found] = tI[found]
        all_I.append(tI)
        all_V.append(tV)
    return np.array(all_I), np.array(all_V)


# ---------------------------------------------------------------------------
# 介面
# ---------------------------------------------------------------------------
YLIM = "-0.7, 6.5"          # IV 圖預設的 Y 範圍（mV）
OFFSET = 0.5                # IV 每一條預設往上移多少（mV）
VIEWS = ["IV + 轉折位置 + Ic", "轉折位置 + Ic vs T", "只有轉折位置 vs T", "只有 Ic vs T", "只有 IV"]
NAME_COLORS = {"neg outer": "tab:blue", "neg inner": "tab:orange", "pos inner": "tab:green", "pos outer": "tab:red"}
CURVE_DEFS = [("outer", "pos outer", "neg outer"), ("inner", "pos inner", "neg inner")]

HOWS = ["和「轉折點追蹤」同一組位置（自動）", "二次微分（以前的找法，要填初始猜測）"]


def is_old(p):
    return p.get("d2_how", HOWS[0]) == HOWS[1]


def _old_how(saved, whole):
    """以前存的設定沒有「找法」：結果檔、自己調過二次微分參數的 → 照以前的，結果才重現得出來。"""
    tuned = any(q.key in saved and not _same_value(saved[q.key], q.default) for q in PARAMS if q.active is is_old)
    return HOWS[1] if whole or tuned else None


_D2 = dict(active=is_old, needs="「找法」選「二次微分」")
PARAMS = [
    P("d2_how", "找法", HOWS[0], choices=HOWS, missing=_old_how,
      tip="自動：和「轉折點追蹤 + I vs T」同一組位置（電壓剛開始跳起來的那一點、手動改過的點也一樣），任何電流大小、幾個台階都可以，不用填猜測。"
          "二次微分：以前的找法，照初始猜測在每個溫度找二次微分最大的地方，固定四個轉折；以前存的結果檔和自己調過的設定會自動用這個"),
    P("d2_view", "顯示", VIEWS[0], choices=VIEWS),
    P("d2_guess", "初始猜測 (mA)", "-0.85, -0.50, 0.53, 0.92", **_D2,
      tip="最低溫那條的四個轉折：neg outer, neg inner, pos inner, pos outer"),
    P("d2_window", "平滑點數", 15, **_D2),
    P("d2_order", "多項式階數", 3, **_D2),
    P("d2_first_hw", "第一條搜尋半寬 (mA)", 0.12, **_D2),
    P("d2_step_in", "往內搜尋 (mA)", 0.20, **_D2),
    P("d2_step_out", "往外搜尋 (mA)", 0.05, **_D2),
    P("d2_min_gap", "outer/inner 最小間距 (mA)", 0.08, **_D2),
    P("d2_offset", "IV 平移 (mV/條)", OFFSET),
    P("d2_ylim", "IV 的 Y 範圍 (mV，空白=自動)", YLIM),
] + RULES


def second_derivative(items, p, progress=None):
    """以前的找法：選取的 run（依溫度排序）→ 四個轉折位置（mA）。Ic 擬合的「IV 二次微分」也用這個。"""
    items = sorted(items, key=lambda it: (it.T is None, it.T or 0, it.run_id))
    curves = []
    for it in items:
        I, V = it.iv()
        curves.append((I / 1e-3, V / 1e-3))
    preps = [prep_item(it, p["d2_window"], p["d2_order"]) for it in items]
    all_I, all_V = track_transitions(curves, parse_floats(p["d2_guess"], 4, "初始猜測"),
                                     p["d2_window"], p["d2_order"], p["d2_first_hw"], p["d2_step_in"],
                                     p["d2_step_out"], p["d2_min_gap"], progress=progress, preps=preps)
    xs = np.array([it.T if it.T is not None else it.run_id for it in items], float)
    return dict(items=items, curves=curves, raw_I=all_I, all_V=all_V, xs=xs,
                has_T=all(it.T is not None for it in items))


class _At:
    """沒有溫度的 run：借用 run 編號當橫軸（照順序連線），其他照原本的那一筆。"""

    def __init__(self, it):
        self._it, self.T = it, float(it.run_id)

    def __getattr__(self, name):
        return getattr(self._it, name)


def follow(items, p):
    """「轉折點追蹤」的位置（v2.177.0）→ dict(items, st = 那一頁的計算結果, curves [(I mA, V mV)], names, raw_I (N × 幾條，mA), all_V, xs, has_T)。"""
    items = sorted(items, key=lambda it: (it.T is None, it.T or 0, it.run_id))
    has_T = all(it.T is not None for it in items)
    use = items if has_T else [_At(it) for it in sorted(items, key=lambda it: it.run_id)]
    st = ST.compute(use, p if has_T else dict(p, find=ST.FINDS[1]))
    items = items if has_T else [q._it for q in use]
    names = [l["name"] for l in st["lines"] if st["results"][l["name"]]]
    tab = ST.steps.table(st["results"], st["lines"], [it.run_id for it in items])
    curves = [tuple(np.asarray(a, float) / 1e-3 for a in it.iv()) for it in items]
    raw = np.array([[tab[it.run_id][n] * 1e-3 for n in names] for it in items], float).reshape(len(items), len(names))
    volt = np.array([[_v_at(*curves[k], x) for x in raw[k]] for k in range(len(items))], float).reshape(raw.shape)
    return dict(items=items, st=st, curves=curves, names=names, raw_I=raw, all_V=volt, xs=np.array([q.T for q in use], float), has_T=has_T)


def _v_at(I, V, x):
    """曲線在 x 的高度（最近的那一點）。"""
    ok = np.isfinite(I) & np.isfinite(V)
    return float(V[ok][int(np.argmin(np.abs(I[ok] - x)))]) if np.isfinite(x) and ok.any() else np.nan


def compute(items, p, progress=None):
    return second_derivative(items, p, progress) if is_old(p) else follow(items, p)


def pairs(data, p):
    """哪幾條線算 Ic：[(名稱, 正側線, 負側線)]。照「Ic vs T 擬合」的 Ic 定義，再加上其他正負都有的；只掃（或只看得到）一邊的另外回傳 [(名稱, 線, 正負號)]。"""
    from .ic_vs_T import parse_curves
    names = data["names"]
    defs = [c for c in parse_curves(p.get("ic_curves") or "outer: outer +, outer -; inner: inner +, inner -") if c[1] in names and c[2] in names]
    used, single = {n for c in defs for n in c[1:]}, []
    for b in dict.fromkeys(ST.base_name(n) for n in names):
        two = [n for n in (f"{b} +", f"{b} -") if n in names and n not in used]
        if len(two) == 2:
            defs.append((b, *two))
        elif len(two) == 1 and b not in [c[0] for c in defs]:
            single.append((b, two[0], 1.0 if two[0].endswith("+") else -1.0))
    order = {b: k for k, b in enumerate(ST.steps.AUTO_NAMES)}
    return sorted(defs, key=lambda c: order.get(c[0], 9)), single


def processed_new(data, p):
    """套用規則後 → (xs, Ic{名稱: mA}, 說明)。"""
    from .ic_vs_T import IC_DEFS
    pos = {n: data["raw_I"][:, k] for k, n in enumerate(data["names"])}
    defs, single = pairs(data, p)
    gaps, notes, sided, side = {}, [], {}, swept_side(data["curves"])
    for b, n, s in single:
        word = "正" if s > 0 else "負"
        if side == s:                                        # 只掃了一邊：Ic 就是那一邊的大小，補 0、排除溫度的規則一樣
            sided[b] = side
            defs.append((b, n, None) if s > 0 else (b, None, n))
            notes.append(f"Ic {b}：只掃了{word}電流，這是單邊的大小（兩邊相減大約是兩倍）")
        else:
            notes.append(f"{b} 只在{word}電流看得到，另一邊沒有找到：不算 Ic")
    curves = [(I * 1e-3, V * 1e-3) for I, V in data["curves"]] if data["has_T"] and ST.current(p) else None
    Ts, _pos, Ic = apply_rules(data["xs"], pos, defs, p, gaps=gaps, curves=curves)
    if p.get("ic_def") == IC_DEFS[1]:
        Ic = {n: v / (1 if n in sided else 2) for n, v in Ic.items()}
        if len(sided) < len(Ic):
            notes.append("Ic = 單邊（正側 − 負側，再除以 2）：照「Ic vs T 擬合」那一頁的設定")
    notes.append(gap_note(gaps))
    data["todo"] = dark_advice(gaps)
    data["means"] = {n: meaning(sided, p.get("ic_def") == IC_DEFS[1], [n]) for n in Ic}      # 結果卡、圖例寫清楚是不是兩邊相加（v2.206.0）
    return Ts, Ic, [t for t in notes if t]


def processed(data, p):
    """以前的找法：套用規則後 → (xs, positions{name: mA}, Ic{outer, inner})"""
    pos = {n: data["raw_I"][:, k] for k, n in enumerate(NAMES)}
    return apply_rules(data["xs"], pos, CURVE_DEFS, p)


def _shift(data, p):
    """IV 一條往上移多少（mV）。預設的 0.5 mV 比整條曲線還高（電壓只有 μV 的樣品）→ 改成曲線高度的 15 %，不然每一條都被壓成直線（v2.177.0）。"""
    step = float(p["d2_offset"])
    tall = [float(np.ptp(V[np.isfinite(V)])) for _I, V in data["curves"] if np.isfinite(V).any()]
    h = float(np.median(tall)) if tall else 0.0
    return float(f"{0.15 * h:.1g}") if step == OFFSET and 0 < h < OFFSET else step


def _draw_iv_new(ax, data, p, scale):
    """每個溫度的 IV、轉折的位置（可以左右拖，和「轉折點追蹤」改的是同一個點）；空心灰點 = 那個溫度沒有找到。"""
    st, k_, unit = data["st"], scale[0], scale[1]
    also, row = ST.freeze(st), {it.run_id: k for k, it in enumerate(data["items"])}
    for k, it in enumerate(data["items"]):
        I, V = data["curves"][k]
        ax.plot(*GL.curve(it.run_id, I * k_, V + k * p["d2_offset"]), color=it.color, lw=1.2, label=it.label)
    for empty, group in ((False, st["results"]), (True, st["empty"] if p.get("show_empty", True) else {})):
        for name, pts in group.items():
            for q in pts:
                k = row[q["run_id"]]
                I, V = data["curves"][k]
                x = q["I_uA"] * 1e-3
                look = dict(marker="o", ms=5.5, mfc="none", mec="0.55", mew=1.0) if empty else \
                    dict(marker="D", ms=6.5, mfc=data["items"][k].color, mec="black", mew=1.0) if q["manual"] else dict(marker="s" if q.get("helped") else "o", ms=5.5, mfc="white", mec=data["items"][k].color, mew=1.5)
                mk, = ax.plot([x * k_], [_v_at(I, V, x) + k * p["d2_offset"]], ls="none", zorder=10 if empty else 11, gid="nohover", **look)
                mk.lta_drag = ST._drag(name, q["run_id"], "x", to_uA=lambda v, s=1e3 / k_: v * s, step=st["dx"] * 1e-3 * k_, also=also)
    _iv_axes(ax, data, p, unit, 0.6)


def _iv_axes(ax, data, p, unit, fill=0.0):
    """fill：預設的 Y 範圍，資料至少要佔幾成才用（自動的找法 0.6；以前的找法照舊 = 0）。"""
    ax.set_xlabel(f"I ({unit})")
    ax.set_ylabel("V + shift (mV)" if len(data["items"]) > 1 and p["d2_offset"] else "V (mV)")       # 每條往上移：和其他疊圖一樣寫 + shift（v2.165.0）
    if str(p["d2_ylim"]).strip():
        lo, hi = parse_floats(p["d2_ylim"], 2, "Y 範圍")
        out = max((float(np.mean((y < lo) | (y > hi))) for k, (_I, V) in enumerate(data["curves"]) for y in [V[np.isfinite(V)] + k * p["d2_offset"]] if y.size), default=0.0)
        seen = [q + k * p["d2_offset"] for k, (_I, V) in enumerate(data["curves"]) if np.isfinite(V).any() for q in (np.nanmin(V), np.nanmax(V))] or [0.0]
        if (out <= 0.02 and max(seen) - min(seen) >= fill * (hi - lo)) or str(p["d2_ylim"]) != YLIM:       # 預設的範圍是某一個樣品的：別的樣品放不進去（v2.173.0）、或只佔一小條（v2.177.0）就照資料
            ax.set_ylim(lo, hi)
    from ..core.runfilter import legend_title
    ax.legend(title=legend_title([it.info for it in data["items"]]), fontsize=8, title_fontsize=8, loc="upper left",
              bbox_to_anchor=(1.01, 1), borderaxespad=0)


def _draw_iv(ax, data, p):
    for k, it in enumerate(data["items"]):
        I, V = data["curves"][k]
        off = k * p["d2_offset"]
        ax.plot(*GL.curve(it.run_id, I, V + off), color=it.color, lw=1.2, label=it.label)
        ax.scatter(data["raw_I"][k], data["all_V"][k] + off, s=30, facecolors="none",
                   edgecolors=it.color, linewidths=1.3, zorder=5)
    _iv_axes(ax, data, p, "mA")


def _draw_positions(ax, Ts, pos, xlab):
    for n in NAMES:
        ax.plot(Ts, pos[n], "o-", color=NAME_COLORS[n], label=n)
    ax.axhline(0, color="gray", lw=0.8, gid="nohover")
    ax.set_xlabel(xlab)
    ax.set_ylabel("Transition current (mA)")
    ax.legend(fontsize=9)


def _draw_ic(ax, Ts, Ic, xlab):
    for name, col in (("outer", "tab:blue"), ("inner", "tab:orange")):
        v = np.isfinite(Ic[name])
        ax.plot(Ts[v], Ic[name][v], "o-", lw=1.5, ms=6, color=col, label=rf"$I_c$ {name}")
    ax.set_xlabel(xlab)
    ax.set_ylabel(r"$I_c$ (mA)")
    ax.legend(fontsize=10)


def _draw_ic_new(ax, Ts, Ic, xlab, scale, means=None, p=None):
    k, unit = scale
    what = set((means or {}).values())
    order = list(ST.steps.AUTO_NAMES)
    for j, (name, v) in enumerate(Ic.items()):
        ok = np.isfinite(v)
        ax.plot(Ts[ok], v[ok] * k, "o-", lw=1.5, ms=6, color=ST.PAIR_COLORS[(order.index(name) if name in order else 3 + j) % len(ST.PAIR_COLORS)], label=rf"$I_c$ {name}")
    ax.set_xlabel(xlab)
    ax.set_ylabel(rf"$I_c$ ({unit})" if len(what) != 1 else rf"$I_c$, {next(iter(what))} only ({unit})" if next(iter(what))[1:2] == " " else rf"$I_c$ = {next(iter(what))} ({unit})")
    not_swept(ax, p or {}, k, what == {SUM})
    if Ic:
        ax.legend(fontsize=10)


def _unit_of(data):
    """這一頁的電流用什麼單位（位置、Ic 同一個）→ (mA 乘多少, 單位)。"""
    from .ic_vs_T import show_unit
    return show_unit({"I": np.abs(data["raw_I"]).ravel() if data["raw_I"].size else np.array([max(float(np.nanmax(np.abs(I))) for I, _V in data["curves"])])})


def _soft(items):
    """一半以上是慢慢彎上去的：沒有唯一的 Ic → 原因；不是 → 空白。"""
    from ..core.ivkind import verdict
    kinds = [v["kind"] for v in map(verdict, items) if v]
    if kinds and sum(k == "round" for k in kinds) >= 0.5 * len(kinds):
        return "這組資料是慢慢彎上去的，沒有突然跳起來的地方：標的是電阻開始看得到的位置，換一個標準數字就不一樣"
    return ""


def page(fig, data, p):
    """預設的找法（v2.177.0）。"""
    items, st, xlab = data["items"], data["st"], "Temperature (K)" if data["has_T"] else "run"
    Ts, Ic, notes = processed_new(data, p)
    scale = k_, unit = _unit_of(data)
    view = p["d2_view"]
    if view == VIEWS[0]:
        gs = fig.add_gridspec(2, 2, width_ratios=[1.6, 1])
        a_iv, a_pos, a_ic = fig.add_subplot(gs[:, 0]), fig.add_subplot(gs[0, 1]), fig.add_subplot(gs[1, 1])
    elif view == VIEWS[1]:
        a_iv, (a_pos, a_ic) = None, fig.subplots(1, 2)
    else:
        one = fig.add_subplot(111)
        a_iv, a_pos, a_ic = (one if view == VIEWS[4] else None), (one if view == VIEWS[2] else None), (one if view == VIEWS[3] else None)
    if a_iv is not None:
        _draw_iv_new(a_iv, data, p, scale)
    if a_pos is not None:
        ST._i_vs_T(a_pos, st, {"unit": "mA"})
        a_pos.set_xlabel(xlab)
    if a_ic is not None:
        _draw_ic_new(a_ic, Ts, Ic, xlab, scale, data.get("means"), p)

    names, raw = data["names"], data["raw_I"]
    fmt = lambda v: f"{v * k_:+.4g}" if np.isfinite(v) else "--"      # noqa: E731
    at = lambda T: f"{T:.4g} K" if data["has_T"] else f"run {T:g}"    # noqa: E731
    helped = {(n, q["run_id"]) for n, pts in st["results"].items() for q in pts if q.get("helped")}
    out = [f"轉折的位置（{unit}，和「轉折點追蹤 + I vs T」同一組；＊ = 手動改過{'；～ = 靠相鄰溫度找到' if helped else ''}）"]
    for k, it in enumerate(items):
        out.append(f"{it.label:<14} " + "  ".join(f"{n} = {fmt(raw[k][j])}{'＊' if (n, it.run_id) in st['manual'] else '～' if (n, it.run_id) in helped else ''}" for j, n in enumerate(names)))
    cards, doubt, soft = [], {}, _soft(items)
    means = data.get("means") or {}
    for name, v in Ic.items():
        ok = np.isfinite(v)
        out.append(f"\nIc {name}" + (f"（{means[name]}" + ("，單邊大約是一半）" if means[name] == SUM else "）") if means.get(name) else "") + ":")
        out += [f"  {at(T)}: {ic * k_:.4g} {unit}" for T, ic in zip(Ts[ok], v[ok])]
        if ok.any() and np.nanmax(np.abs(v)) > 0:
            j = int(np.argmin(np.where(ok, Ts, np.inf)))
            what = f"（{means[name]}）" if means.get(name) else ""
            cards.append((f"Ic {name} @ {Ts[j]:.3g} K{what}" if data["has_T"] else f"Ic {name}{what}", f"{v[j] * k_:.4g} {unit}"))
            if soft:
                doubt[cards[-1][0]] = soft
            elif any((ln, r) in helped for ln in names if ST.base_name(ln) == name for r in [it.run_id for it, x in zip(items, data["xs"]) if x == Ts[j]]):
                doubt[cards[-1][0]] = "這個溫度雜訊大，位置是照相鄰溫度找到的"
    if not names:
        out = ["⚠ 一個轉折都沒有找到：這幾筆沒有看到電阻突然變大的地方（電流可能沒有掃到，或要多選幾個溫度）。可以到「轉折點追蹤 + I vs T」自己放線"]
    out += ["", *notes] if notes else []
    if helped:
        out.append(ST.helped_note(st))
    if ST.small_note(st):
        out.append(ST.small_note(st))
    if soft:
        out.append("⚠ " + soft)
    if data["has_T"] and names:                                              # 溫度可能標錯的放最上面（v2.206.0）
        out = label_lines(items, [it.run_id for it in items], {n: raw[:, j] for j, n in enumerate(names)}) + out
    slow, why = one_way(items, {n: raw[:, j] for j, n in enumerate(names)}) if names else ([], "")      # 一邊切換、一邊退回（v2.207.0）
    if slow:
        out, doubt = slow + out, {**{c[0]: why for c in cards if "|I⁻|" in c[0]}, **doubt}
    note = duplicate_note(items)
    if note:
        out.append("\n" + note)
    acts = []
    if st.get("auto") and names:
        now = ST.freeze(st)
        acts = [("固定這些線，自己調", lambda app: app.set_params(now, "線固定下來了：拖曳、方向鍵、右鍵都可以改（「轉折點追蹤」看到的是同一組）"))]
    step = p["d2_offset"]
    lift = dict(key="item_offset", labels=[it.label for it in items], colors=[it.color for it in items], offsets=[k * step for k in range(len(items))], step=step, base=0.0,
                raws=[V for _I, V in data["curves"]], run_ids=[it.run_id for it in items]) if a_iv is not None and len(items) > 1 else None
    return Result(text="\n".join(out), cards=cards, doubt=doubt, actions=acts, curves=lift, advice=data.get("todo") or [], export={
        "transitions_raw": (["run_id", "T_K", *[f"{n} (mA)" for n in names]], [[it.run_id, it.T, *raw[k]] for k, it in enumerate(items)]),
        "transitions_Ic": (["T_K" if data["has_T"] else "run_id", *[f"Ic_{n}_mA" for n in Ic]], [[T, *[v[k] for v in Ic.values()]] for k, T in enumerate(Ts)])},
        hint="左右拖曳 IV 上的點、上下拖曳右上圖的點都可以改位置（「轉折點追蹤」跟著改）· 點一下再按方向鍵一格一格調 · 灰色空心點拖過去可以補 · 右鍵：刪除 / 恢復自動")


def _compute_hook(items, p, progress):
    return compute(items, p, progress)


@analysis("1D", "IV 轉折點 + Ic vs T（二次微分）", group="超導 × 溫度", icon="◆", order=104,
          modes=("current_bias",), needs_sc="Ic", normal_zero=lambda p: ST.current(p) and not is_old(p), store=LIN_STORE, params=PARAMS, compute=_compute_hook, prefetch=prefetch,
          titles={"4": "IV 轉折點 + Ic vs T", "2": "IV 轉折點 + Ic vs T"},      # 名字不能改（舊的結果檔、設定靠它找），畫面上不寫「二次微分」
          help="每個溫度的 IV 上標出轉折、右邊看位置和 Ic 對溫度。位置和「轉折點追蹤」同一組；規則（視為 0、強制為 0、排除溫度）和「Ic vs T 擬合」共用。")
def iv_transitions(fig, items, p):
    data = p.get("_data") or compute(items, p)
    if "st" in data:
        return page(fig, data, dict(p, d2_offset=_shift(data, p)))
    Ts, pos, Ic = processed(data, p)
    xlab = "Temperature (K)" if data["has_T"] else "run"
    view = p["d2_view"]
    if view == VIEWS[0]:
        gs = fig.add_gridspec(2, 2, width_ratios=[1.6, 1])
        _draw_iv(fig.add_subplot(gs[:, 0]), data, p)
        _draw_positions(fig.add_subplot(gs[0, 1]), Ts, pos, xlab)
        _draw_ic(fig.add_subplot(gs[1, 1]), Ts, Ic, xlab)
    elif view == VIEWS[1]:
        a1, a2 = fig.subplots(1, 2)
        _draw_positions(a1, Ts, pos, xlab)
        _draw_ic(a2, Ts, Ic, xlab)
    elif view == VIEWS[2]:
        _draw_positions(fig.add_subplot(111), Ts, pos, xlab)
    elif view == VIEWS[3]:
        _draw_ic(fig.add_subplot(111), Ts, Ic, xlab)
    else:
        _draw_iv(fig.add_subplot(111), data, p)

    lines, rows = [], []
    for k, it in enumerate(data["items"]):
        lines.append(f"{it.label:<14} " + "  ".join(f"{n} {c:+.4f}" for n, c in zip(NAMES, data["raw_I"][k])) + " mA")
        rows.append([it.run_id, it.T, *data["raw_I"][k]])
    out = ["偵測到的轉折位置（套用規則前）"] + lines
    for name in ("outer", "inner"):
        v = np.isfinite(Ic[name])
        out.append(f"\nIc {name}:")
        out += [f"  {T:.2f} K: {ic:+.4f} mA" if data["has_T"] else f"  run {T:g}: {ic:+.4f} mA"
                for T, ic in zip(Ts[v], Ic[name][v])]
    note = duplicate_note(data["items"])
    if note:
        out.append("\n" + note)
    proc_rows = [[T] + [pos[n][k] for n in NAMES] + [Ic["outer"][k], Ic["inner"][k]] for k, T in enumerate(Ts)]
    cards, blind = [], not np.isfinite(np.asarray(data["raw_I"], float)).any()
    if blind:                                              # 一個轉折都沒找到：以前結果卡會寫「Ic 0 mA」（v2.175.0）
        out.insert(0, "⚠ 一個轉折都沒有找到（二次微分是照有兩個台階的 mA 級樣品設的）：「找法」改成自動，會自己看這組資料\n")
    from ..core.ivkind import misses
    off = not blind and misses(data["items"], {it.run_id: [c * 1e-3 for c in data["raw_I"][k]] for k, it in enumerate(data["items"])})
    if off:                                                # 大小差不多、但不是這種樣品：找到的不是真正跳起來的地方
        out.insert(0, "⚠ 找到的四個轉折都不在電壓真正跳起來的地方（二次微分是照有兩個台階的樣品設的）：「找法」改成自動\n")
    for name in ("outer", "inner"):
        v = np.isfinite(Ic[name]) & (not blind)
        if v.any():
            k = int(np.argmin(np.where(v, Ts, np.inf)))
            cards.append((f"Ic {name} @ {Ts[k]:.3g} K" if data["has_T"] else f"Ic {name}", f"{Ic[name][k]:.4g} mA"))
    out.append("\n找法：二次微分（以前的找法）。以前存的設定、結果檔會自動用這個，數字才對得上；要換成自動的，參數「找法」選第一個")
    acts = [("改用自動的找法", lambda app: app.set_params({"d2_how": HOWS[0]}, "找法改成自動：和「轉折點追蹤」同一組位置（Ctrl+Z 復原）"))]
    return Result(text="\n".join(out), cards=cards, actions=acts, doubt={c[0]: "找到的不是電壓真正跳起來的地方" for c in cards} if off else {}, export={
        "transitions_raw": (["run_id", "T_K", *[f"{n} (mA)" for n in NAMES]], rows),
        "transitions_Ic": (["T_K", *[f"{n} (mA)" for n in NAMES], "Ic_outer_mA", "Ic_inner_mA"], proc_rows)},
        hint="點圖例可隱藏 / 顯示該曲線；拖曳圖例可移動位置")
