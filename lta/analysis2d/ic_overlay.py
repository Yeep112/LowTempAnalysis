"""多筆 Ic(B) 疊圖：比較不同閘極電壓（或不同 run）的干涉圖案（Fraunhofer / SQUID 振盪）。

和 notebook 的做法一樣，但不用自己 reshape、對齊：
  · 每一筆 IV vs B 的 2D 資料，每個磁場找切換電流：預設「斜率變化最大」（dV/dI 跳最多的地方，
    不用設門檻，μV / nA 等級的小訊號也穩）；也可以改用電壓門檻
  · 每筆往上平移疊在一起：自動剛好不重疊，或用「✎ 逐條」每筆填自己的平移量（例如 0、60、120 … nA）
  · 圖例自動從實驗名稱抓閘極設定（BG_26=20V, TG_10=15V → BG=20V, TG=15V）
  · 可以每筆以自己的 B₀（Ic 最大處）為中心、只看一段磁場（Shift + 拖曳）
  · 可以每筆做 Fraunhofer sinc 擬合，列出 ΔB、Ic₀、有效面積對每一筆的變化
  · v2.64.0（使用者 2026-12-16）：搬到「干涉圖案（Ic 邊界）」那一組（v2.186.0 起在「比較（正負、溫度）」）；切換電流可以用「描邊」（和「描出 Ic 邊界」同一套：
    往兩邊追、不超導的尾巴不畫、拿掉突出的點）；可以畫振盪（Ic − 包絡）或 Ic ÷ 包絡；標籤可以寫 (V_BG, V_TG)、寫在曲線旁邊
"""
import re

import numpy as np

from ..core import fridgelog as FL, gapless as GL, limits as LM, oneway as OW, stacking, stylekey as SK
from ..core.common import word_ink
from ..core.measurement import is_field, plain, si_scale
from ..core.registry import P, Result, analysis, sections, sharp
from . import _izero as I0
from ._common import (IC_SECTION, auto_slope, IC_METHODS, IC_METHOD_TIP, IC_WIN_TIP, PHI0, current_unit, fmt_current, fraunhofer_fit,
                      fraunhofer_rep, fraunhofer_width, ic_rows,
                      is_slope_method, peak_center, to_float, is_slope, bg_sub_param, bg_on, threshold_unusable, threshold_too_high,
                      bg_compare_param, compare_lines, one_sided, small_cross, B0_SECTION, cross_param, cross_frac,
                      SLOPE_SECTION, STACK_SECTION, STYLE_SECTION, IC_EDGE_M, IC_TRACE_M, IC_ALL, uses_threshold, ic_find_params, origin_note, resolve_threshold,
                      IC_THERMAL, thermal_rows, thermal_text)
from ._average import ALIGN as AV_ALIGN, TIP as AV_TIP, align_now, slid_words, who as _who
from .overlay import COLOR_SETS, _color

SIDES = ["Ic+（正電流）", "|Ic−|（負電流）", "兩邊都畫（Ic+ 實心、|Ic−| 空心）"]
AUTO = "自動（有掃的那一邊）"
EDGE_M = IC_EDGE_M
METHODS = IC_ALL
WHATS = ["Ic（原本的）", "振盪：Ic − 包絡", "Ic ÷ 包絡（比形狀）"]
LABEL_AT = ["圖例", "曲線旁邊（左右交錯）"]
ORDERS = ["照清單的順序", "照 V_BG、再照 V_TG（名稱裡的閘極）", "照 V_TG、再照 V_BG", "照 Ic 最大值"]
FFT_VIEWS = ["ΔB 對 V_TG（每個 V_BG 一條線）", "2D 色塊（橫軸 V_TG、縱軸 V_BG、顏色 = ΔB）", "頻譜（每筆一條，橫軸 1/ΔB）"]
FFT_QTYS = ["週期 ΔB", "有效面積 A_eff = Φ₀/ΔB", "Ic 最大值", "偏離 Fraunhofer 的 RMS（% of Ic₀）"]
STYLES = ["點", "點 + 線", "線"]
COLORS = ["清單上的顏色"] + COLOR_SETS
LABEL_TIP = ("可以用：{gate} = 名稱裡的閘極設定（BG=20V, TG=15V）、{vg} = 只寫數字 (20, 15)（照名稱裡的順序）、"
             "{run} = run 編號、{T} = 溫度、{label} = 清單上的名字、{name} = 完整實驗名稱。例如 #{run} {gate}、{vg}")

_KV = re.compile(r"(?<![A-Za-z0-9])([A-Za-z][A-Za-z]*)(?:_\d+)?\s*=\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*"
                 r"([A-Za-zμΩ]*)")


def name_settings(name):
    """實驗名稱裡的「名稱_接腳=值單位」：'BG_26=20V, TG_10=15V' → [('BG', 20.0, 'V'), ('TG', 15.0, 'V')]"""
    out = []
    for key, val, unit in _KV.findall(str(name or "")):
        try:
            out.append((key, float(val), unit))
        except ValueError:
            pass
    return out


def gate_text(name):
    """'..., BG_26=20V, TG_10=-15V, By, T_50mk' → 'BG=20V, TG=−15V'（沒有就空字串）"""
    return ", ".join(f"{k}={v:g}{u}".replace("-", "−") for k, v, u in name_settings(name))


def vg_text(name):
    """'..., BG_26=20V, TG_10=-15V, ...' → '(20, −15)'（只寫電壓的數字；沒有就空字串）。"""
    vals = [v for _k, v, u in name_settings(name) if u.upper().endswith("V") or not u]
    return "(" + ", ".join(f"{v:g}".replace("-", "−") for v in vals) + ")" if vals else ""


def _label(fmt, it):
    name = getattr(it.info, "exp_name", "") or ""
    gate = gate_text(name)
    T = it.T
    t_txt = (f"{T * 1e3:.0f} mK" if T < 1 else f"{T:.3g} K") if isinstance(T, (int, float)) and T else ""
    try:
        lab = str(fmt or "").format(gate=gate, vg=vg_text(name), run=it.run_id, T=t_txt, label=it.label,
                                    name=name).strip(" ,")
    except (KeyError, IndexError, ValueError):
        lab = ""
    return lab or (f"#{it.run_id} {gate}".strip() if gate else str(it.label))


def _item_ic(it, p, why=None, alt=None, high=None, heat=None, note=None):
    """一筆的 _set_ic，扣掉電流零點（參數「電流零點」，v2.207.0）：Ic 是樣品真的電流。"""
    S, a, b, ax = _set_ic(it, I0.without(p), why, alt, high, heat, note)
    if not I0.value(p, I0.unit_of(it.map2d()), it.run_id):
        return S, a, b, ax
    fs = I0.unit_of(it.map2d())
    if alt and alt[-1] is not None:
        alt[-1] = I0.real(p, fs, it.run_id, *alt[-1])
    return S, *I0.real(p, fs, it.run_id, a, b), ax


def _set_ic(it, p, why=None, alt=None, high=None, heat=None, note=None):
    """一筆（照設定的電流）：(慢軸 SI, Ic+ SI, |Ic−| SI, 慢軸 Axis)。why（list）：門檻法判斷不了這筆時加上原因（背景電阻…）。
    alt（list）：比較模式時加上另一種（有扣 ↔ 沒扣背景）的 (Ic+, |Ic−|)。"""
    if p.get("ic_method") == EDGE_M:                                  # 描邊：和「描出 Ic 邊界」同一套
        from .ic_edges import extract
        ex = extract(it, p, shift=False)
        v = ex["v"]
        if alt is not None:
            alt.append(None)
        return ex["S"] * v.s_scale + v.origin, ex["p"], np.abs(ex["n"]), v.m.slow
    if p.get("ic_method") == IC_TRACE_M:                              # v2.167.0：和「描出隨磁場變的 Ic」同一套
        from .switch_compare import traced
        got, said = traced(it, p)
        if got is not None:
            m = it.map2d()
            if alt is not None:
                alt.append(None)
            return (np.nanmedian(m.slow.values, axis=1) if m.slow.values.ndim == 2 else m.slow.values, *got, m.slow)
        if note is not None:
            note.append(f"⚠ run {it.run_id}：{said}")
        p = dict(p, ic_method=IC_METHODS[0])
    m = sharp(it).map2d()                                             # 開了平滑也用沒平滑的找（v2.175.0）
    if m.mode != "current_bias":
        raise ValueError(f"run {it.run_id} 不是「施加電流、量電壓」的 2D 資料，不能找切換電流")
    I, V = m.fast.values, m.z.values
    S = np.nanmean(m.slow.values, axis=1) if m.slow.values.ndim == 2 else m.slow.values
    from .switch_compare import scanned
    neg = p.get("side", AUTO) in SIDES[1:] or scanned(I) == {-1}      # 只掃負電流的：不管選哪一邊都要找得到 |Ic⁻|
    zo = 1 if is_slope(m) else 0
    bg = bg_on(p) and not is_slope_method(p.get("ic_method")) and not zo
    thr, auto_thr = 5e-4, None
    if not zo and not is_slope_method(p.get("ic_method")):        # v2.163.0：門檻 0 = 自動，每一筆各自定
        thr, V, auto_thr = resolve_threshold(p.get("thr"), I, V, bg=bg or alt is not None)
    Icp, Icn = ic_rows(I, V, p.get("ic_method"), thr, int(p.get("ic_smooth") or 0), neg,
                       int(p.get("ic_win") or 5), zo, bg)
    if not zo and not is_slope_method(p.get("ic_method")) and not np.isfinite(Icp).any() and not np.isfinite(Icn).any():
        found = auto_slope(I, V, neg, int(p.get("ic_smooth") or 0), int(p.get("ic_win") or 5))      # v2.134.0
        if found is not None:
            if alt is not None:
                alt.append(None)
            if why is not None:
                why.append((it.run_id, f"門檻 {thr * 1e3:.3g} mV 比整張圖的電壓都大 → 這筆自動改用「斜率變化最大」"))
            return np.asarray(S, float), found[0], found[1], m.slow
    if alt is not None and not zo and not is_slope_method(p.get("ic_method")):
        alt.append(ic_rows(I, V, p.get("ic_method"), thr, int(p.get("ic_smooth") or 0),
                           neg, int(p.get("ic_win") or 5), 0, not bg))
    elif alt is not None:
        alt.append(None)
    if why is not None and not zo and not is_slope_method(p.get("ic_method")):
        w = threshold_unusable(I, V, Icp, thr, bg)
        if w:
            why.append((it.run_id, w))
        elif high is not None:                             # v2.150.0：門檻設太高（Ic 小的地方量到的是 V = R·I 碰到門檻的電流）
            try:
                got = threshold_too_high(I, V, Icp, Icn, thr, int(p.get("ic_smooth") or 0),
                                         neg, int(p.get("ic_win") or 5), bg)
            except Exception:
                got = None
            if got and not auto_thr:
                high.append((it.run_id, got))
    if not zo and p.get("ic_method") == IC_THERMAL:                  # v2.164.0
        fit = thermal_rows(IC_THERMAL, I, m.z.values, Icp, neg)
        if fit and fit["ok"]:
            Icp, Icn = fit["p"], fit["n"]
        if heat is not None:
            heat.append((it.run_id, fit))
    return np.asarray(S, float), Icp, Icn, m.slow


def _draws(d, side):
    """這一筆要畫哪幾條（v2.205.0）：自動 = 有掃的那一邊（兩邊都掃的畫 Ic⁺，和以前一樣）；指定的那一邊沒有 → ()。"""
    has = [k for k in ("p", "n") if np.isfinite(d[k]).any()]
    if side == AUTO:
        return tuple(has[:1])
    want = SIDE_KEYS.get(side, ("p",))
    return tuple(k for k in want if k in has)


SIDE_KEYS = {SIDES[0]: ("p",), SIDES[1]: ("n",), SIDES[2]: ("p", "n")}


def _choose(data, side):
    """→ (要畫的, 說明, 要不要「改成自動」的按鈕)：每一筆記下要畫哪一邊（d["on"]）；沒有的不佔圖例和間距，寫出是哪幾筆。"""
    for d in data:
        d["on"] = _draws(d, side)
    said, ask = [], False
    if not any(d["on"] for d in data):                    # 選的那一邊每一張都沒掃：改畫有掃的，不要給一張空的圖
        for d in data:
            d["on"] = _draws(d, AUTO)
        if any(d["on"] for d in data):
            said.append(f"⚠ 選的這幾筆都沒有「{side.split('（')[0]}」（沒掃那個方向的電流）→ 改畫有掃的那一邊")
    who_of = lambda rows: "、".join(str(_who(d) if "runs" in d else d["it"].run_id) for d in rows)      # noqa: E731
    other = [d for d in data if not d["on"] and (np.isfinite(d["p"]).any() or np.isfinite(d["n"]).any())]
    none = [d for d in data if not d["on"] and d not in other]
    if other:
        said.append(f"沒有畫：run {who_of(other)}（只掃了另一個方向的電流；「畫哪一邊」選「{AUTO}」就會畫）")
        ask = True
    keep = [d for d in data if d["on"]]
    if none and keep:
        said.append(f"⚠ 沒有畫：run {who_of(none)}（找不到切換電流）")
    if len({d["on"] for d in keep if len(d["on"]) == 1}) == 2:      # 有的畫 Ic⁺、有的畫 |Ic⁻|：名字要分得出來
        for d in keep:
            pos = d["on"] == ("p",)
            if len(d["on"]) == 1 and f"I {'>' if pos else '<'} 0" not in d["label"]:
                d["label"] += "　Ic⁺" if pos else "　|Ic⁻|"
    return keep or data, said, ask


def _err(d, key):
    """一筆的每個 Ic 準到哪裡（A）：電流半格、點和點之間的隨機跳動，取大的；平均過的（`_again`）用那裡算好的。描不到的 = NaN。"""
    from ._reading import scatter
    y = np.asarray(d[key], float)
    if "e" + key in d:
        return np.where(np.isfinite(y), d["e" + key], np.nan)
    step = float(np.median(np.abs(np.diff(np.asarray(d["it"].map2d().fast.values[0], float)))))
    return np.where(np.isfinite(y), max(0.5 * step, scatter(y) or 0.0), np.nan)


def _again(data, cooled, align=False):
    """同樣條件重掃的平均成一條（v2.198.0；規矩和 JDE、描線頁同一份 `_average.py`）→ (新的 data, 一行一行的說明, [(run, …)] 可以平均的)。
    cooled(a, b) → 中間有沒有重新降溫過；None = 只找有哪些可以平均，不真的平均。align：只是整條移了的先對齊（v2.199.0）。
    一筆的 Ic⁺、|Ic⁻| 都要對得上才平均（只對得上一邊：兩次的狀態還是不一樣）。"""
    from . import _average as AV, ic_trace as T

    def part(d, key, side):
        m, y = d["it"].map2d(), np.asarray(d[key], float)
        step = float(np.median(np.abs(np.diff(np.asarray(m.fast.values[0], float))))) or 1.0
        err = _err(d, key)
        none, n = np.full(len(y), np.nan), len(y)
        return dict(B=np.asarray(d["x"], float), v=y, d=none, raw_v=none, raw_d=none, row=np.arange(n), g=np.arange(3) * step, it=d["it"], run=d["it"].run_id, m=m, side=side, out=OW.outward(m.fast.values, side), off_v=[], off_d=[], moved_v=[], moved_d=[],
                    err=float(np.nanmax(err)) if np.isfinite(err).any() else np.nan, of=d)

    def reading(q, kind):
        return np.zeros(len(q["B"])), np.full(len(q["B"]), q["err"] if kind == "v" and np.isfinite(q["err"]) else np.nan)
    sides = (("p", 1), ("n", -1))
    parts = [part(d, *on[0]) for d in data for on in [[w for w in sides if np.isfinite(d[w[0]]).sum() >= 8]] if on]      # 只掃一種電流的：正和正、負和負
    sets = AV.groups(parts, T.same_state, T.swept_up)
    if cooled is None or not sets:
        return data, [], [tuple(q["run"] for q in g) for g in sets]
    gone, new, said = set(), {}, []
    every = [part(d, *w) for d in data for w in sides if np.isfinite(d[w[0]]).sum() >= 8]      # 對齊的時候要看另一種電流移得一不一樣多
    line, shift = (lambda w: w["v"]), (lambda s, t: T._shift(s, t, "v") if np.isfinite(s["v"]).any() and np.isfinite(t["v"]).any() else None)
    for g in sets:
        first, use, slid = g[0]["of"], [g[0]["of"]], []
        for q in g[1:]:
            why, moves = "中間重新降溫過" if cooled(first["it"].run_id, q["run"]) else "", []
            for key, side in sides if not why else ():
                a, b = part(first, key, side), part(q["of"], key, side)
                if not why and (np.isfinite(a["v"]).any() or np.isfinite(b["v"]).any()):
                    c, why = AV.fits(a, b, every, line, T.same_state, T.swept_up, shift, align)
                    moves += [c["slid"]] if "slid" in c else []
            if why:
                said.append((why, f"⚠ run {q['run']} 沒有和 run {first['it'].run_id} 平均：{AV.WHY[why]}"))
            else:
                x = moves[0][1] if moves else 0.0
                use.append(dict(q["of"], x=np.asarray(q["of"]["x"], float) - x, slip=moves[0][2]) if moves else q["of"])
                slid += moves[:1]
                gone.add(id(q["of"]))
        if len(use) < 2:
            continue
        one = {k: v for k, v in first.items() if k not in ("p2", "n2")}     # 有扣、沒扣背景的比較：平均過的不畫
        one.update(runs=[d["it"].run_id for d in use], each=use, slid=slid)
        one["label"] = re.sub(rf"(?<!\d){first['it'].run_id}(?!\d)", AV.who(one), first["label"], count=1)
        for key, side in sides:
            if not np.isfinite(first[key]).any():
                continue
            got = AV.average([dict(part(d, key, side), slip=d.get("slip", 0.0)) for d in use], reading)
            one[key], one["e" + key] = got["v"], got["sure_v"]
            s = got["spread"].get("v")
            if s:
                said.append(("Ic⁺" if side > 0 else "|Ic⁻|", AV.who(one), s))
        if slid:
            said.append(slid)
        new[id(first)] = one
    return [new.get(id(d), d) for d in data if id(d) not in gone], said, [tuple(q["run"] for q in g) for g in sets]


def _fft_range():
    from .ic_edges import fft_range_params
    return fft_range_params(active=lambda p: bool(p.get("fft")), needs="勾「振盪做 FFT」")


def _edge_params():
    from .ic_edges import edge_params
    from .switching import _trace_params
    return edge_params(active=lambda p: p.get("ic_method") == EDGE_M, needs="切換電流選「描邊」") + _trace_params()


def _with_own(items, p):
    """一邊的 Ic 在這段磁場完全不變、另一邊會變的一對：不變的那邊照樣拿來比（v2.208.0）。"""
    if p.get("ic_method") != IC_TRACE_M or len(items) < 2:
        return p
    from .ic_trace import own_lines
    f = items[0].map2d().fast
    return own_lines(items, p, si_scale(f.values, f.unit, name=f.name)[0] or 1.0)


def _warm(items, p, progress):
    """背景先看這幾張中間有沒有重新降溫（冷凍機 log；使用者 2026-12-28 同意兩次，v2.187.0）：畫圖時直接拿，畫面不會停住。"""
    FL.between(items)
    FL.off_label(items)
    p = _with_own(items, p)
    if p.get("ic_method") == IC_TRACE_M:                             # 描線、電流零點也先算好（v2.207.0）
        for k, it in enumerate(items):
            progress(k, len(items), f"描線 run {it.run_id}")
            I0.of_items([it], p)
        I0.of_items(items, p)


@analysis("2D", "多筆 Ic(B) 疊圖（干涉圖案比較）", group="比較（正負、溫度）", icon="≋", order=122, multi=True,
          needs_sc="Ic", modes=("current_bias",), conditions=("field",), compute=_warm, params=sections({"offset": STACK_SECTION, "stack_auto": STACK_SECTION, "stack_pair": STACK_SECTION,
               "curve_offsets": STACK_SECTION, "label_fmt": STYLE_SECTION, "style": STYLE_SECTION, "ms": STYLE_SECTION,
               "colors": STYLE_SECTION, "legend_out": STYLE_SECTION, "label_at": STYLE_SECTION,
               "order": STACK_SECTION, "order_desc": STACK_SECTION}, [
    *ic_find_params(IC_TRACE_M, tip_bg="每一筆、每一列分開扣（和 Ic vs B 頁同一個判斷）。"),
    *_edge_params(),
    I0.param(IC_SECTION),
    P("what", "畫什麼", WHATS[0], WHATS,
      tip="振盪：每筆減掉自己的平滑包絡（寬度在「▪ 描邊」的包絡寬度），只看干涉的起伏；Ic ÷ 包絡：大小不同的也能比形狀"),
    P("side", "畫哪一邊", AUTO, [AUTO] + SIDES, tip="自動：正、負電流分成兩張掃的，每一張畫它有掃的那一邊（圖例會寫 Ic⁺ 或 |Ic⁻|）；兩邊都掃的畫 Ic⁺。選了某一邊，沒掃那個方向的就不畫，下面會寫是哪幾筆"),
    P("jde_avg", "同樣條件重掃的平均", False, shared=True, tip=AV_TIP),
    P("jde_align", "整條移了的先對齊再平均", False, shared=True, active=lambda p: bool(p.get("jde_avg")), needs="上面勾了同樣條件重掃的平均", tip=AV_ALIGN),
    P("center", "每筆以自己的 B₀（Ic 最大處）為中心", False, raw=False, tag="B − B₀", section=B0_SECTION,
      tip="不同 run 的剩磁、磁通陷入讓中心偏掉時，對齊中央的 lobe 比較好比"),
    P("ov_err", "加畫：每個 Ic 的 ±", False, aux=True, shared=True, active=lambda p: p.get("what", WHATS[0]) == WHATS[0], needs="「畫什麼」選 Ic（原本的）",
      tip="每個磁場的 Ic 準到哪裡：電流半格、點和點之間的隨機跳動，取大的；平均過的用幾張之間真的差多少。點少畫誤差線，點多畫淡色的帶子。兩條線的差比 ± 還小 = 還看不出不一樣"),
    cross_param(conditions=None, active=lambda p: bool(p.get("center")), needs="上面勾了每筆以自己的 B₀ 為中心"),
    P("fraun", "每筆做 Fraunhofer sinc 擬合（ΔB、Ic₀、有效面積）", False, hideable=True,
      tip="Ic(B) = Ic₀·|sinc(π(B − B₀)/ΔB)|，每筆分開擬合；虛線畫在各自的曲線上，右邊列出 ΔB 對每一筆"),
    P("label_fmt", "圖例文字", "{gate}", tip=LABEL_TIP),
    P("label_at", "標籤放在", LABEL_AT[0], LABEL_AT,
      tip="曲線旁邊：每條曲線的標籤寫在曲線的右端 / 左端（一條右、一條左，比較不會擠），像論文的疊圖"),
    P("order", "由下往上的順序", ORDERS[0], ORDERS,
      tip="照閘極：從名稱讀 V_BG、V_TG（BG_30=20V, TG_10=15V），先照第一個排、一樣的再照第二個排，自動等距平移；"
          "照 Ic 最大值：小的在下面"),
    P("order_desc", "反過來（大的在下面）", False, active=lambda p: p.get("order", ORDERS[0]) != ORDERS[0],
      needs="「由下往上的順序」不是照清單", tip="例如照 V_BG 排時，V_BG 大的放在最下面"),
    P("fft", "振盪做 FFT：每筆的週期 ΔB、有效面積（右邊畫 ΔB 對閘極）", False,
      tip="每筆 Ic − 包絡（「▪ 描邊」的包絡）做 FFT，找最大的週期 ΔB，有效面積 = Φ₀ / ΔB；"
          "右邊畫 ΔB 對 V_TG（每個 V_BG 一條線；只有一個閘極就對那個閘極）"),
    P("fft_view", "FFT 右邊畫", FFT_VIEWS[0], FFT_VIEWS, active=lambda p: bool(p.get("fft")), needs="勾「振盪做 FFT」",
      tip="ΔB 對閘極：線圖；2D 色塊：閘極組合多的時候比較清楚（格子裡寫 ΔB）；"
          "頻譜：每筆的 FFT 疊在一起（照疊圖的順序往上平移），有兩個峰 = 兩個週期"),
    P("fft_qty", "線 / 色塊畫什麼", FFT_QTYS[0], FFT_QTYS,
      active=lambda p: bool(p.get("fft")) and p.get("fft_view", FFT_VIEWS[0]) != FFT_VIEWS[2],
      needs="勾「振盪做 FFT」、「FFT 右邊畫」選線或 2D 色塊",
      tip="同一張圖看閘極對各種量的影響：週期 ΔB、有效面積 Φ₀/ΔB、Ic 最大值、偏離 Fraunhofer 的 RMS"
          "（每筆 |Ic| 用 Ic₀|sinc| 擬合，RMS(Ic − 理論)/Ic₀）"),
    *_fft_range(),
    P("offset", "每筆之間的間距（Ic 單位，0 = 自動）", 0.0, tip="notebook 的例子：每筆 +60 nA"),
    bg_compare_param(),
    P("lo", "磁場範圍下限（顯示單位，空白 = 全部）", "", tip="Shift + 拖曳圖也可以選；擬合也只用這一段"),
    P("hi", "磁場範圍上限（顯示單位，空白 = 全部）", ""),
    P("stack_auto", "間距是 0 時自動等距（剛好不重疊）", True),
    P("stack_pair", "同溫度的 I⁺、|Ic⁻| 放同一條基線", True, missing=lambda saved, whole: False if whole else None,
      tip="溫度、閘極、接點都一樣，一筆只有正電流、一筆只有負電流的算一對：往上平移的時候兩條一起移，直接比得到差多少。關掉 = 每一筆各移各的"),
    P("curve_offsets", "逐筆平移（逗號分開；空白 = 等距；可以用通用設定的「✎ 逐條」編輯）", "",
      tip="例如 0, 60, 120, 170, 90, 180, 280, 300（照清單順序，Ic 的單位）"),
    P("style", "樣式", STYLES[0], STYLES),
    P("ms", "點的大小", 3.0, tip="notebook 的例子：每筆用不同大小（3–4）；點很密時調小"),
    P("colors", "顏色", COLORS[0], COLORS),
    P("legend_out", "圖例放在圖外右側", True),
]), help="選好幾筆 IV vs 磁場的 2D 資料：每筆找切換電流 Ic(B)，往上平移疊在一起比較干涉圖案；"
        "圖例自動寫閘極設定，可以每筆做 sinc 擬合比較 ΔB / 有效面積。")
def ic_overlay(fig, items, p):
    cooled = FL.between(items) + FL.off_label(items)                               # 這幾張中間有沒有重新降溫：只寫有／沒有／看不出來和 run 編號
    p = _with_own(items, p)
    method = p.get("ic_method", IC_METHODS[1])
    side = p.get("side", AUTO)
    m0 = items[0].map2d()
    ps, us = si_scale(m0.slow.values, m0.slow.unit)
    lo, hi = to_float(p.get("lo")), to_float(p.get("hi"))
    from ..core.registry import HIDDEN_PARAMS
    thrm = uses_threshold(method)                                    # 電壓門檻（描邊、描線、斜率法沒有門檻）
    compare = bool(p.get("bg_compare")) and thrm and not {"bg_sub", "bg_compare"} & HIDDEN_PARAMS
    data, notes, whys, alts, highs, heats, every = [], [], [], ([] if compare else None), [], [], list(items)
    from ._small import note as two_kinds
    for it in items:
        S, Icp, Icn, ax_s = _item_ic(it, p, whys, alts, highs, heats, notes)
        if method != IC_TRACE_M and method != EDGE_M:
            from .switch_compare import strays
            t_ = strays(sharp(it).map2d(), (Icp, Icn))
            if t_:
                notes.append(f"run {it.run_id}：{t_}")
        else:
            notes += [f"run {it.run_id}：{t_}" for t_ in two_kinds(sharp(it).map2d(), p, it.run_id, page=0 if method == IC_TRACE_M else 2)]
        if ax_s.unit != m0.slow.unit:
            notes.append(f"run {it.run_id} 慢軸單位是 {ax_s.unit}，和第一筆（{m0.slow.unit}）不同，照數字直接畫")
        x = S / ps
        b0, how = 0.0, ""
        if p.get("center") and one_sided(S):              # 只掃一邊：找不出對稱中心，照原始數據（使用者 2026-12-15）
            how = "只掃一邊，沒有平移"
        elif p.get("center"):
            ref = Icp if np.isfinite(Icp).any() else Icn
            try:
                b0, _pk = peak_center(x, ref, it.map2d().fast.values[0])
                how = f"平移 {b0:+.4g} {us}" + ("（跨過 0 的範圍很小，可能不準）" if small_cross(S, cross_frac(p.get("cross_pct"))) is not None else "")
            except ValueError:
                notes.append(f"run {it.run_id} 找不到切換電流，沒有平移中心")
                how = "找不到切換電流，沒有平移"
        x = x - b0
        keep = np.isfinite(x)
        if lo is not None:
            keep &= x >= lo
        if hi is not None:
            keep &= x <= hi
        o = np.argsort(x[keep])
        data.append(dict(it=it, x=x[keep][o], p=Icp[keep][o], n=Icn[keep][o], b0=b0, how=how,
                         label=_label(p.get("label_fmt"), it)))
        if compare and alts[-1] is not None:
            data[-1]["p2"], data[-1]["n2"] = alts[-1][0][keep][o], alts[-1][1][keep][o]
    told, again, vs_field = [], [], is_field(m0.slow.name, m0.slow.unit)
    if vs_field and method == IC_TRACE_M:                                           # 沒有零電壓的磁場（v2.207.0）
        from .ic_trace import dead_of, places_of
        notes += places_of(items, p) + dead_of(items, p, ps, us)
    if vs_field and len(data) > 1:
        data, told, again = _again(data, (lambda a, b: bool(FL.apart(items, [(a, b)]))) if p.get("jde_avg") else None, bool(p.get("jde_align")))
        items = [d["it"] for d in data]
    from .ic_edges import make_env, env_width, gate_values, osc_period, PHI0 as _PHI0
    order = p.get("order", ORDERS[0])
    if order != ORDERS[0] and len(data) > 1:              # 照閘極 / Ic 排順序（由下往上），自動等距
        def key_of(d):
            bg, tg = gate_values(getattr(d["it"].info, "exp_name", "") or "")
            big = 1e30
            if order == ORDERS[1]:
                return (bg if bg is not None else big, tg if tg is not None else big)
            if order == ORDERS[2]:
                return (tg if tg is not None else big, bg if bg is not None else big)
            y = np.concatenate([d["p"], d["n"]])
            return (float(np.nanmax(np.abs(y))) if np.isfinite(y).any() else big, 0)
        data.sort(key=key_of, reverse=bool(p.get("order_desc")))
        items = [d["it"] for d in data]
        if str(p.get("curve_offsets") or "").strip():
            notes.append("排了順序：「逐筆平移」還是照清單順序的數字，要照新的順序請清空讓它自動等距")
    data, said, ask_auto = _choose(data, side)                                      # 沒有東西可以畫的不佔圖例和間距（v2.205.0）
    notes += said
    for d in data:                                                                  # 畫的那一邊是退回超導的電流（v2.207.0）
        h_ = OW.of_rows(d["it"].map2d().fast.values, d["p"], d["n"])
        if h_ and ("n" if h_["side"] < 0 else "p") in d["on"]:
            notes.append(OW.alone(h_, f"run {d['it'].run_id}"))
    items = [d["it"] for d in data]
    if p.get("ic_method") == EDGE_M and str(p.get("edge_per_run") or "").strip():
        from .ic_edges import parse_per_run, format_per_run
        own = {k: v for k, v in parse_per_run(p.get("edge_per_run")).items() if k in [d["it"].run_id for d in data]}
        if own:
            notes.append("這幾筆用自己的描邊設定（「每一筆另外設」）：" + format_per_run(own))
    w_env = env_width(p, np.concatenate([d["x"] for d in data]) if data else np.array([0.0]))
    for d in data:
        d["p0"], d["n0"] = d["p"], d["n"]
    what = p.get("what", WHATS[0])
    env_how = ""
    if what != WHATS[0] or p.get("fft"):                   # 振盪 / 比形狀 / FFT：每筆自己的包絡
        for d in data:
            for key in ("p", "n"):
                env, env_how = make_env(d["x"], np.abs(d[key]), p, w_env)
                d["env_" + key] = env
                if what != WHATS[0]:
                    d[key] = np.abs(d[key]) - env if what == WHATS[1] else np.abs(d[key]) / env
        notes.append(f"包絡：{env_how.split('（')[0]}，寬 {w_env:.4g} {us}（「▪ 描邊」的包絡設定，兩頁共用）")
    allI = np.concatenate([np.concatenate([d["p"], d["n"]]) for d in data])
    if not np.isfinite(allI).any():
        raise ValueError("每一筆都找不到切換電流" + ("" if not thrm else
                                                  "：門檻可能太大（訊號是 μV 等級時改小，或改用「斜率變化最大」）"))
    cs, cu = current_unit(allI)
    if what == WHATS[2]:                                   # Ic ÷ 包絡：沒有單位
        cs, cu = 1.0, ""
    lead = lambda d: d["on"][0] if d["on"] else "p"      # noqa: E731
    main = [np.concatenate([d[k] for k in d["on"] or ("p",)]) / cs for d in data]
    pair_of = _pairs_of(data) if p.get("stack_pair") and vs_field else None      # 同溫度的正、負放同一條基線（v2.206.0）
    offs, step = stacking.stack(main, 0.0, float(p.get("offset") or 0.0), p.get("curve_offsets", ""),
                                bool(p.get("stack_auto")) and len(items) > 1 and (pair_of is None or max(pair_of, default=0) > 0), groups=pair_of)
    fits = []
    want_fit = bool(p.get("fraun")) and is_field(m0.slow.name, m0.slow.unit) and what == WHATS[0]
    if p.get("fraun") and what != WHATS[0]:
        notes.append("Fraunhofer 擬合只在「畫什麼」選 Ic（原本的）時做")
    want_fft = bool(p.get("fft")) and is_field(m0.slow.name, m0.slow.unit)
    ncol = 1 + int(want_fit) + int(want_fft)
    gs = fig.add_gridspec(1, ncol, width_ratios=[2.6] + [1] * (ncol - 1))
    ax = fig.add_subplot(gs[0])
    axf = fig.add_subplot(gs[1]) if want_fit else None
    axq = fig.add_subplot(gs[ncol - 1]) if want_fft else None
    style = p.get("style", STYLES[0])
    all_neg = bool(data) and all(d["on"] == ("n",) for d in data)
    ls = "-" if style != STYLES[0] else "none"
    mk = "o" if style != STYLES[2] else "none"
    ms = float(p.get("ms") or 3.0)
    labels, colors, rows, errs = [], [], [], bool(p.get("ov_err")) and what == WHATS[0]
    for n, (d, off) in enumerate(zip(data, offs)):
        it = d["it"]
        col = it.color if p.get("colors", COLORS[0]) == COLORS[0] else _color(p["colors"], n, len(data))
        labels.append(d["label"])
        colors.append(col)
        for m in d.get("each", ()) if what == WHATS[0] else ():            # 平均過的：細線 = 原本的每一筆
            for key in d["on"]:
                if key in m:
                    SK.note(ax.plot(*GL.join(m["x"], m[key] / cs + off), "-", lw=0.6, color=col, alpha=0.4, gid="nohover", label="_nolegend_")[0], SK.AVERAGED, d["label"])
        for key in d["on"] if errs else ():                                # ±（v2.199.0）
            y, e = d[key] / cs + off, _err(d, key) / cs
            if np.isfinite(y).sum() > 60:
                ax.fill_between(d["x"], y - e, y + e, color=col, alpha=0.25, lw=0, zorder=0.6, gid="nohover", label="_nolegend_")
            else:
                ax.errorbar(d["x"], y, yerr=e, fmt="none", ecolor=col, elinewidth=0.9, capsize=2, alpha=0.7, label="_nolegend_", zorder=0.9)
        for j, key in enumerate(d["on"]):
            hollow = key == "n" and not all_neg                             # 只有 |Ic⁻| 的圖照舊用實心
            far = LM.past(it, p, -1 if key == "n" else 1, (d["x"] + d.get("b0", 0.0)) * ps)
            ax.plot(*GL.join(d["x"], d[key] / cs + off, stop=far), ls=ls if not hollow else (":" if ls == "-" else "none"),
                    marker=mk, ms=ms, lw=1.0, color=col, mfc="none" if hollow else col, label=d["label"] if j == 0 else None)
        more = [_err(d, k_) / cs for k_ in ("p", "n")] if errs else []
        rows += [[_who(d) if "runs" in d else it.run_id, d["label"], x, a / cs, b / cs, off, *(e[j] for e in more)] for j, (x, a, b) in enumerate(zip(d["x"], d["p"], d["n"]))]
        if want_fit:
            y = d[lead(d)]
            f = fraunhofer_width(fraunhofer_fit(d["x"], y), us)
            if f is not None and f["lone"]:
                notes.append(f"run {it.run_id}（{d['label']}）：{f['why']}")
            elif f is not None:
                xx = np.linspace(np.nanmin(d["x"]), np.nanmax(d["x"]), 500)
                ax.plot(xx, f["func"](xx) / cs + off, "--", color=col, lw=1.0, alpha=0.8, gid="nohover")
                A_um2 = PHI0 / (f["dB"] * ps) * 1e12 if f["dB"] > 0 else np.nan
                fits.append(dict(n=n, it=it, label=d["label"], col=col, f=f, A=A_um2))
            else:
                notes.append(f"run {it.run_id}（{d['label']}）擬合失敗：點太少或看不出中央的 lobe")
    cmp_text = []
    if compare and any("p2" in d for d in data):           # 比較：虛線 = 另一種（有扣 ↔ 沒扣背景），同顏色、同平移
        alt, now = ("沒扣背景", "有扣背景") if bg_on(p) else ("有扣背景", "沒扣背景")
        xs, ys, cols, offl = [], [], [], []
        for d, c, off in zip(data, colors, offs):
            if "p2" not in d:
                continue
            for key, key2 in (("p", "p2"), ("n", "n2")):
                if key in d["on"]:
                    xs.append(d["x"])
                    ys.append((d[key], d[key2]))
                    cols.append(c)
                    offl.append(off)
        mean_d, max_d, at, _hs = compare_lines(ax, xs, ys, cols, f"虛線 = {alt}", cs, offl)
        top = float(np.nanmax(np.abs(allI))) if np.isfinite(allI).any() else np.nan
        if np.isfinite(mean_d) and np.isfinite(top) and abs(max_d) <= 1e-6 * top:
            cmp_text.append("比較：有扣、沒扣背景的 Ic 完全一樣（背景電阻可以忽略，扣不扣都可以）")
        elif np.isfinite(mean_d):
            cmp_text.append(f"比較（實線 = {now}，虛線 = {alt}）：Ic 平均差 {fmt_current(mean_d)}，"
                            f"差最多 {max_d / cs:+.3g} {cu} @ {at:+.4g} {us}")
        else:
            cmp_text.append(f"比較：{alt}的 Ic 都找不到（虛線沒有點）")
    xlab = f"{m0.slow.sym}{' − ' + m0.slow.sym[0] + '₀' if p.get('center') else ''} ({us})"
    ax.set_xlabel(xlab)
    ylab = {WHATS[0]: "|Ic⁻|" if all_neg else "Ic", WHATS[1]: "Ic − 包絡", WHATS[2]: "Ic ÷ 包絡"}[what]
    ax.set_ylabel(f"{ylab} + shift" + (f" ({cu})" if cu else "") if any(offs) else f"{ylab}" + (f" ({cu})" if cu else ""))
    if lo is not None or hi is not None:
        allx = np.concatenate([d["x"] for d in data]) if data else np.array([0.0])
        ax.set_xlim(lo if lo is not None else np.nanmin(allx), hi if hi is not None else np.nanmax(allx))
    ax.set_title(f"Ic({plain(m0.slow.sym)}) 疊圖：{method.split('（')[0]}", fontsize=9)
    SK.add(ax)
    if p.get("label_at", LABEL_AT[0]) == LABEL_AT[1]:   # 標籤寫在曲線旁邊：一條右端、一條左端（像論文的疊圖）
        for n, (d, off, col) in enumerate(zip(data, offs, colors)):
            y = d[lead(d)] / cs + off
            ok = np.isfinite(y) & np.isfinite(d["x"])
            if not ok.any():
                continue
            j = np.where(ok)[0][-1 if n % 2 == 0 else 0]
            ax.annotate(d["label"], (d["x"][j], y[j]), xytext=(4 if n % 2 == 0 else -4, 4), textcoords="offset points",
                        ha="left" if n % 2 == 0 else "right", va="bottom", fontsize=9, fontweight="bold", color=col)
        wide = max(sum(2.0 if ord(c) > 0x2e80 else 1.0 for c in str(d["label"])) for d in data)      # 名字多長就留多寬（v2.205.0：以前固定 12 %，長的蓋到刻度的數字）
        f = min((wide * 7.6 + 8) / max(fig.get_figwidth() * 100 * 0.85 * 2.6 / (2.6 + ncol - 1), 100.0), 0.3)
        ax.margins(x=max(0.12, f / (1 - 2 * f)))
    elif p.get("legend_out", True):
        ax.legend(fontsize=8, loc="upper left", bbox_to_anchor=(1.01, 1), borderaxespad=0, markerscale=1.5)
    else:
        ax.legend(fontsize=8, markerscale=1.5)
    bg = bg_on(p) and thrm
    lines = [f"判斷方式：{method}" + ("" if not thrm else
                                    f"（門檻 {float(p.get('thr') or 0):g} mV" + ("，已扣背景 V − R·I" if bg else "") + "）")]
    big = lambda s: "；大部分是電流一格的大小，再多掃幾張也不會變小，要把電流格子改細" if s["stay"] > 1.5 * s["rand"] / np.sqrt(s["n"]) else ""      # noqa: E731
    for t in told:
        if isinstance(t, list):                                            # 對齊過的各移了多少（v2.199.0）
            lines += slid_words(t, next(d["runs"][0] for d in data if d.get("slid") is t), 1.0, us)      # x 已經是圖上的單位
            continue
        if len(t) == 2:                                                    # 沒有平均的：為什麼
            lines.append(t[1])
            continue
        us_, un = current_unit(np.array([t[2]["was"]]))
        cur = lambda x: f"{x / us_:.3g} {un}"      # noqa: E731, B023
        lines.append(f"{t[0]} run {t[1]} 平均：每個磁場的 ± 從 {cur(t[2]['was'])} 變成 {cur(t[2]['now'])}（同一個磁場、幾張之間隨機差 {cur(t[2]['rand'])}，整條一起差 {cur(t[2]['whole'])}）{big(t[2])}")
    if again and not p.get("jde_avg"):
        lines.append("同樣條件重掃的：" + "；".join("run " + "、".join(map(str, g)) for g in again[:6]) + "。現在一筆一條；要平均成一條：圖上方「把重掃的平均起來」")
    lines += [f"run {r}：" + thermal_text(f) for r, f in heats]
    lines += cmp_text
    zero, fs0, fu0, runs0 = I0.of_items(every, p) if vs_field else None, I0.unit_of(m0), si_scale(m0.fast.values, m0.fast.unit, name=m0.fast.name)[1], [it.run_id for it in every]      # 電流零點（v2.207.0）
    notes = I0.brief(zero, p, fs0, fu0, runs0, float(np.nanmax(np.nan_to_num(np.abs(np.concatenate([np.concatenate([d["p0"], d["n0"]]) for d in data]))))))[0] + notes
    actions = I0.buttons(zero, p, fs0, fu0, runs0)
    if whys:                                       # 門檻法判斷不了的筆（μV 訊號、超導段有背景電阻）→ 一鍵改法
        from ..core.registry import HIDDEN_PARAMS
        back = [r for r, w in whys if "背景電阻" in w]
        lines.append(f"⚠ 門檻法判斷不了：" + "；".join(f"run {r}：{w}" for r, w in whys[:3])
                     + (f" …（共 {len(whys)} 筆）" if len(whys) > 3 else ""))
        if back and not bg and "bg_sub" not in HIDDEN_PARAMS:
            actions.append(("扣掉背景再用門檻", lambda app: app.set_params(
                {"bg_sub": True}, "多筆 Ic(B)：先扣掉低電流的背景 V = R·I 再用門檻（Ctrl+Z 復原）")))
        actions.append(("改用斜率變化最大", lambda app: app.set_params(
            {"ic_method": IC_METHODS[1]}, "多筆 Ic(B)：判斷方式改成「斜率變化最大」（Ctrl+Z 復原）")))
    if highs and not whys:                          # 門檻太高：所有筆都能用的門檻 = 各筆建議的裡面最大的
        thr_now = float(p.get("thr") or 0) or 0.5
        new = float(f"{max(g['suggest'] for _r, g in highs) * 1e3:.2g}")
        if new < thr_now:
            lines.append(f"⚠ 門檻 {thr_now:g} mV 可能太高：" + "、".join(f"run {r}（{g['moved']}/{g['n']} 列）" for r, g in highs[:4])
                         + (f" …共 {len(highs)} 筆" if len(highs) > 4 else "")
                         + f" 的切換電流是跟著門檻走的：切換時電壓跳得比門檻小，量到的是正常態 V = R·I 碰到門檻的電流，比真正的大（Ic 小的地方最明顯）。"
                         f"門檻改成 {new:g} mV 這些列的 Ic 會變小；不想管門檻可以改用「斜率變化最大」")
            actions.append((f"門檻改成 {new:g} mV", lambda app: app.set_params(
                {"thr": f"{new:g}"}, f"多筆 Ic(B)：切換門檻 {thr_now:g} → {new:g} mV（Ctrl+Z 復原）")))
    for d, off in zip(data, offs):
        top_ = "，".join(f"{'Ic+' if k == 'p' else '|Ic−|'} 最大 {fmt_current(np.nanmax(d[k]))}" for k in d["on"])
        lines.append(f"run {_who(d) if 'runs' in d else d['it'].run_id:>4}  {d['label']:<22} {top_}"
                     + (f"，{d['how']}" if p.get("center") and d.get("how") else "")     # 每一筆有沒有平移、平移多少
                     + (f"，平移 {off:+g} {cu}" if off else ""))
    lines += [t for t in (origin_note(m0.slow.sym, d["b0"], us, f" run {d['it'].run_id}") for d in data) if t]
    cards = [("筆數", str(len(data)))]
    export = {"ic_overlay": (["run_id", "label", f"B ({us})", f"Ic+ ({cu.replace('μ', 'u')})",
                              f"|Ic-| ({cu.replace('μ', 'u')})", "offset", *([f"+- Ic+ ({cu.replace('μ', 'u')})", f"+- |Ic-| ({cu.replace('μ', 'u')})"] if errs else [])], rows)}
    if any(d["b0"] for d in data):                         # v2.131.0：平移過 → 最後多一欄平移之前的磁場
        b0_of = {_who(d) if "runs" in d else d["it"].run_id: d["b0"] for d in data}
        export["ic_overlay"] = (export["ic_overlay"][0] + [f"B before shift ({us})"], [r + [r[2] + b0_of[r[0]]] for r in rows])
    if want_fft:                                           # 振盪的週期（FFT）→ ΔB 對閘極
        lines += [""] + _fft_panel(axq, data, colors, us, ps, export, p.get("fft_view", FFT_VIEWS[0]), fig, p)
    reps, shaky = [], {}
    if want_fit:
        lines += [""] + _fit_table(axf, fits, us, cu, cs, ps)
        if fits:
            reps = [q["rep"] for q in fits]
            use = [q for q in fits if not q["f"]["why"]] or fits      # 不可信的不拿來平均；每一筆都不可信 → 照算、標出來（v2.178.0）
            dB = np.array([q["f"]["dB"] for q in use])
            cards += [("ΔB 平均", f"{np.mean(dB):.4g} {us}" + (f" ± {np.std(dB):.2g}" if len(dB) > 1 else "")),
                      ("A_eff 平均", f"{np.nanmean([q['A'] for q in use]):.4g} μm²")]
            if use[0]["f"]["why"]:
                shaky = {k: f"run {use[0]['it'].run_id}：{use[0]['f']['why']}" for k in ("ΔB 平均", "A_eff 平均")}
            elif len(use) < len(fits):
                lines.append(f"  ΔB 平均只用 {len(use)}／{len(fits)} 筆：標 ⚠ 的沒有算進去")
            export["fraunhofer_fits"] = (["run_id", "label", f"dB ({us})", "d_dB", f"B0 ({us})", "Ic0 (A)",
                                          "A_eff (um2)", "R2"],
                                         [[q["it"].run_id, q["label"], q["f"]["dB"], q["f"]["d_dB"], q["f"]["B0"],
                                           q["f"]["Ic0"], q["A"], q["f"]["r2"]] for q in fits])
    elif p.get("fraun"):
        notes.append("Fraunhofer 擬合：慢軸不是磁場，略過")
    hint = (f"自動等距：每筆 {step:g} {cu}；「✎ 逐條」可以每筆填自己的平移量 · " if step and not p.get("offset") else "") \
        + "Shift + 拖曳：只看 / 只擬合一段磁場（Shift + 右鍵清除）"
    if ask_auto:
        actions.append(("每筆畫有掃的那一邊", lambda app: app.set_params({"side": AUTO}, "多筆 Ic(B)：每一筆畫它有掃的那一邊（Ctrl+Z 復原）")))
    if len(items) == 1:
        hint = "多選幾筆 IV vs 磁場的 2D 資料（Ctrl / Shift + 點清單）就能疊在一起比較 · " + hint
    on_click = None
    cells_ax = next((a_ for a_ in fig.axes if getattr(a_, "_lta_cells", None)), None)
    if cells_ax is not None:                               # 2D 色塊：點一下格子 → 跳到那一筆的描邊頁
        def on_click(event, _ax=cells_ax):
            if event.inaxes is not _ax or getattr(event, "button", 1) != 1 or event.xdata is None:
                return
            rid = _ax._lta_cells.get((int(round(event.ydata)), int(round(event.xdata))))
            if rid is not None and on_click.app is not None:
                from .ic_edges import goto_run
                goto_run(on_click.app, rid)
        on_click.app = None
        on_click.cell = lambda i, j, _ax=cells_ax: _ax._lta_cells.get((i, j))
    if p.get("ic_method") == EDGE_M:                       # 描邊：排除的點、每一筆另外設可以存成小檔、讀回來
        actions = list(actions or []) + [("⇩ 存排除的點和每一筆另外設…", lambda app: app.export_edge_settings()),
                                         ("⇧ 讀回排除的點…", lambda app: app.import_edge_settings())]
    if vs_field:
        from .ic_trace import add_same, stay
        actions = ([("把重掃的平均起來", stay(add_same))] if again else []) + ([("移了的對齊再平均", stay(align_now))] if any(t[0] == "移了" for t in told if len(t) == 2) else []) + list(actions or []) + (
            [] if again else [("加上重掃的並平均", stay(add_same))])
    n_sh = sum(1 for d in data if d["how"].startswith("平移"))
    sec_st = ({B0_SECTION: f"每筆各自對準：{n_sh} / {len(data)} 筆有平移"} if p.get("center")
              else {B0_SECTION: "沒有平移"})
    if vs_field and what == WHATS[0]:
        cooled = _label_lines(data, p) + cooled
    return Result(text="\n".join(notes + cooled + lines), hint=hint, export=export, cards=cards, doubt=shaky, actions=actions, on_click=on_click, fits=reps,
                  section_status=sec_st, step_marks=["④ 多筆比較"] if len(data) >= 2 else [],
                  span=dict(ax=ax, lo="lo", hi="hi", label="磁場範圍"),
                  curves=dict(key="curve_offsets", labels=labels, colors=colors, offsets=offs,
                              step=step if not p.get("offset") else float(p["offset"]), base=0.0, raws=main))


def _pairs_of(data):
    """每一筆排在第幾條基線：同一個溫度、閘極、接點，一筆只畫 I⁺、一筆只畫 |Ic⁻| 的算同一條（磁場掃的方向一樣、編號最近的優先）→ [0, 0, 1, 1…]；沒有這種一對的 → None。"""
    from .ic_trace import same_state, swept_up
    lone, mate = [k for k, d in enumerate(data) if len(d["on"]) == 1 and "runs" not in d], {}
    way = {k: swept_up(dict(m=data[k]["it"].map2d())) for k in lone}
    for i in lone:
        free = [j for j in lone if j not in mate and i not in mate and j != i and data[j]["on"] != data[i]["on"] and same_state(data[i], data[j])]
        if free:
            j = min(free, key=lambda j: (way[i] != way[j], abs(data[i]["it"].run_id - data[j]["it"].run_id)))
            mate[i], mate[j] = j, i
    if not mate:
        return None
    out, n = {}, 0
    for k in range(len(data)):
        if k not in out:
            out[k] = n
            if k in mate:
                out[mate[k]] = n
            n += 1
    return [out[k] for k in range(len(data))]


def _label_lines(data, p):
    """好幾個溫度的 Ic 不照溫度排：溫度可能標錯（core/order_t.py，v2.206.0）→ 幾行提醒。"""
    from ..core import order_t as OT
    rows = []
    for d in data:
        it = d["it"]
        lost = {q["side"] for q in LM.missed(it, p) if not q.get("low")}
        I = np.asarray(it.map2d().fast.values, float)[0]
        cell = float(np.nanmedian(np.abs(np.diff(I)))) if len(I) > 1 else 0.0
        rows += [(it, np.nanmax(d[k]), cell, s) for k, s in (("p", 1), ("n", -1)) if k in d["on"] and s not in lost and np.isfinite(d[k]).any()]
    return OT.of_items(rows, fmt_current)


def _fft_panel(axq, data, colors, us, ps, export, view=None, fig=None, p=None):
    """每筆的振盪做 FFT → 週期 ΔB、有效面積；右邊畫選的量（ΔB / A_eff / Ic 最大值 / 偏離 Fraunhofer）對閘極：
    線（橫軸 V_TG、每個 V_BG 一條）、2D 色塊（V_TG × V_BG）或每筆的頻譜。p 的 fft_lo / fft_hi：FFT 只用這段磁場。"""
    from .ic_edges import check_period, osc_period, gate_values, segment_periods, ic_for_period, SEGMENTS, PHI0 as _P
    from ._common import fraunhofer_fit, current_unit
    p = p or {}
    lo, hi = to_float(p.get("fft_lo")), to_float(p.get("fft_hi"))
    qty = p.get("fft_qty", FFT_QTYS[0])
    res = []
    for d, col in zip(data, colors):
        key = d["on"][0] if d["on"] else "p"
        y0, env = np.abs(d[key + "0"]), d.get("env_" + key)
        if env is None:
            continue
        q = osc_period(d["x"], y0 - env, lo, hi, ic_for_period(y0, p))
        if q and ic_for_period(y0, p) is not None:         # 振盪太少時 FFT 會被中央的峰帶著走：和「描出 Ic 邊界」一樣對過（v2.179.0）
            dB, _said, why = check_period(d["x"], y0, q, us, lo, hi)
            if dB != q["dB"]:
                q = dict(q, dB=dB, sure=not why, swapped=True)
        bg, tg = gate_values(getattr(d["it"].info, "exp_name", "") or "")
        ff = fraunhofer_fit(d["x"], y0) if qty == FFT_QTYS[3] else None
        okf = np.isfinite(y0)
        dev = (float(np.sqrt(np.mean((y0[okf] - ff["func"](d["x"][okf])) ** 2)) / ff["Ic0"] * 100)
               if ff is not None and ff["Ic0"] > 0 and okf.any() else np.nan)
        res.append(dict(d=d, col=col, q=q, bg=bg, tg=tg, icmax=float(np.nanmax(y0)) if okf.any() else np.nan, dev=dev,
                        A=(_P / (q["dB"] * ps) * 1e12) if q and q["dB"] > 0 else np.nan))
    ics, icu = current_unit(np.array([r["icmax"] for r in res] or [np.nan]))
    for r in res:                                          # 要畫的量、誤差、單位
        q = r["q"]
        if qty == FFT_QTYS[1]:
            r["val"], r["err"] = r["A"], (r["A"] * q["d_dB"] / q["dB"] if q else np.nan)
        elif qty == FFT_QTYS[2]:
            r["val"], r["err"] = r["icmax"] / ics, np.nan
        elif qty == FFT_QTYS[3]:
            r["val"], r["err"] = r["dev"], np.nan
        else:
            r["val"], r["err"] = (q["dB"], q["d_dB"]) if q else (np.nan, np.nan)
    qlab = {FFT_QTYS[0]: f"ΔB ({us})", FFT_QTYS[1]: "A_eff (μm²)", FFT_QTYS[2]: f"Ic 最大值 ({icu})",
            FFT_QTYS[3]: "偏離 Fraunhofer (%)"}[qty]
    ok = [r for r in res if r["q"] is not None]
    okv = [r for r in res if np.isfinite(r["val"])]
    export["fft_periods"] = (["run_id", "label", "V_BG", "V_TG", f"dB ({us})", "d_dB", "A_eff (um2)", "Ic_max (A)",
                              "Fraunhofer_RMS (%)"],
                             [[r["d"]["it"].run_id, r["d"]["label"], "" if r["bg"] is None else r["bg"],
                               "" if r["tg"] is None else r["tg"], r["q"]["dB"] if r["q"] else "",
                               r["q"]["d_dB"] if r["q"] else "", r["A"], r["icmax"],
                               "" if not np.isfinite(r["dev"]) else r["dev"]] for r in res])
    view = view or FFT_VIEWS[0]
    use = ok if view == FFT_VIEWS[2] else okv
    if not use:
        axq.text(0.5, 0.5, "振盪太少，找不到週期", ha="center", va="center", transform=axq.transAxes, fontsize=9)
        axq.set_axis_off()
        return ["振盪的週期（FFT）：每一筆都找不到（磁場範圍裡至少要看得到 2 個週期）"]
    two = all(r["bg"] is not None and r["tg"] is not None for r in use)
    one = all(r["bg"] is not None for r in use)
    out_note = []
    swapped = [r["d"]["it"].run_id for r in res if r["q"] and r["q"].get("swapped")]
    if swapped:
        out_note.append(f"run {'、'.join(str(r) for r in swapped[:12])}{' …' if len(swapped) > 12 else ''}：磁場範圍裡的振盪太少，FFT 和整個圖案對不上，ΔB 改用照圖案擬合的")
    if view == FFT_VIEWS[2]:                               # 頻譜：每筆一條，照疊圖的順序往上平移
        fmax = 3.0 * max(r["q"]["f"] for r in ok)
        for k, r in enumerate(ok):
            f_, a_ = r["q"]["spec_f"], r["q"]["spec_a"]
            a_ = a_ / (np.nanmax(a_[f_ >= 0.5 * r["q"]["f"]]) or 1.0)
            axq.plot(f_, a_ + 1.1 * k, "-", color=r["col"], lw=1.1)
            axq.plot([r["q"]["f"]], [1.0 + 1.1 * k], "v", color=r["col"], ms=5)
            axq.text(fmax * 0.98, 1.1 * k + 0.5, r["d"]["label"], ha="right", fontsize=7, color=word_ink(r["col"], axq))
        axq.set_xlim(0, fmax)
        axq.set_yticks([])
        axq.set_xlabel(f"1 / ΔB (1/{us})")
        axq.set_ylabel("振盪的頻譜（每筆最大 = 1，往上平移）")
    elif view == FFT_VIEWS[1] and two:                     # 2D 色塊：橫軸 V_TG、縱軸 V_BG、顏色 = 選的量
        tgs, bgs = sorted({r["tg"] for r in use}), sorted({r["bg"] for r in use})
        Z = np.full((len(bgs), len(tgs)), np.nan)
        for r in use:
            Z[bgs.index(r["bg"]), tgs.index(r["tg"])] = r["val"]
        im = axq.imshow(Z, origin="lower", aspect="auto", cmap="viridis", interpolation="nearest")
        cell = {(bgs.index(r["bg"]), tgs.index(r["tg"])): r["d"]["it"].run_id for r in use}
        axq._lta_cells = cell                              # 點一下格子 → 跳到那一筆的「描出 Ic 邊界」
        for i in range(len(bgs)):
            for j in range(len(tgs)):
                if np.isfinite(Z[i, j]):
                    zn = (Z[i, j] - np.nanmin(Z)) / ((np.nanmax(Z) - np.nanmin(Z)) or 1.0)
                    axq.text(j, i, f"{Z[i, j]:.3g}", ha="center", va="center", fontsize=8,
                             color="k" if zn > 0.55 else "w")
        axq.set_xticks(range(len(tgs)))
        axq.set_xticklabels([f"{v:g}" for v in tgs])
        axq.set_yticks(range(len(bgs)))
        axq.set_yticklabels([f"{v:g}" for v in bgs])
        axq.set_xlabel("V_TG (V)")
        axq.set_ylabel("V_BG (V)")
        if fig is not None:
            cb = fig.colorbar(im, ax=axq, fraction=0.08, pad=0.02)
            cb.set_label(qlab)
    else:
        if view == FFT_VIEWS[1]:
            out_note.append("（2D 色塊要每一筆的名稱都有 V_BG、V_TG，改畫線圖）")
        if two:                                            # 橫軸 V_TG、每個 V_BG 一條線
            for k, bg in enumerate(sorted({r["bg"] for r in use})):
                g = sorted([r for r in use if r["bg"] == bg], key=lambda r: r["tg"])
                axq.errorbar([r["tg"] for r in g], [r["val"] for r in g], yerr=[r["err"] for r in g],
                             fmt="o-", ms=5, capsize=3, color=f"C{k % 10}", label=f"V_BG = {bg:g} V")
            axq.set_xlabel("V_TG (V)")
            axq.legend(fontsize=7)
        elif one:
            g = sorted(use, key=lambda r: r["bg"])
            axq.errorbar([r["bg"] for r in g], [r["val"] for r in g], yerr=[r["err"] for r in g],
                         fmt="o-", ms=5, capsize=3, color="C0")
            axq.set_xlabel("V_g (V)")
        else:
            for k, r in enumerate(use):
                axq.errorbar([k], [r["val"]], yerr=[r["err"]], fmt="o", ms=5, capsize=3, color=r["col"])
            axq.set_xticks(range(len(use)))
            axq.set_xticklabels([r["d"]["label"] for r in use], rotation=60, fontsize=7, ha="right")
        axq.set_ylabel(qlab)
        axq.grid(alpha=0.3)
    seg_mode = p.get("fft_seg")
    seg_lines, seg_rows = [], []
    if seg_mode and seg_mode != SEGMENTS[0]:               # 自動分段：每筆每一段的 ΔB
        for r in res:
            key = r["d"]["on"][0] if r["d"]["on"] else "p"
            y0, env = np.abs(r["d"][key + "0"]), r["d"].get("env_" + key)
            parts = []
            for nm, a_, b_, qs in segment_periods(r["d"]["x"], y0 - env, y0, seg_mode, ic_for_period(y0, p)):
                parts.append(f"{nm} {qs['dB']:.4g}" + ("" if qs["sure"] else "（⚠）") if qs else f"{nm} —")
                seg_rows.append([r["d"]["it"].run_id, r["d"]["label"], nm, a_, b_, qs["dB"] if qs else "",
                                 qs["d_dB"] if qs else ""])
            seg_lines.append(f"  {r['d']['it'].run_id:>5}  {r['d']['label']:<18} " + "、".join(parts))
        export["fft_segments"] = (["run_id", "label", "段", f"下限 ({us})", f"上限 ({us})", f"dB ({us})", "d_dB"], seg_rows)
    rng = (f"，只用 {lo if lo is not None else '…'} ~ {hi if hi is not None else '…'} {us}" if lo is not None or hi is not None else "")
    axq.set_title(("振盪的頻譜（FFT）" if view == FFT_VIEWS[2] else qty.split("（")[0]) + rng, fontsize=9)
    out = [f"振盪的週期（FFT{rng}）：", f"  {'run':>5}  {'設定':<18} {'ΔB':>12}  {'A_eff':>10}"] + out_note
    for r in res:
        if r["q"] is None:
            out.append(f"  {r['d']['it'].run_id:>5}  {r['d']['label']:<18} 找不到週期")
        else:
            out.append(f"  {r['d']['it'].run_id:>5}  {r['d']['label']:<18} {r['q']['dB']:>8.4g} ± {r['q']['d_dB']:.2g} {us}"
                       f"  {r['A']:>7.4g} μm²" + (f"  偏離 Fraunhofer {r['dev']:.1f} %" if np.isfinite(r["dev"]) else "")
                       + ("" if r["q"]["sure"] else "  ⚠ 不確定"))
    if any(r["q"] is not None and not r["q"]["sure"] for r in res):
        out.append("⚠ 不確定 = 頻譜有好幾個差不多高的峰：右邊選「頻譜」看，或把磁場範圍改一下")
    if seg_lines:
        out += [f"各段的週期 ΔB（{us}，{seg_mode.split('（')[0]}）："] + seg_lines
    if view == FFT_VIEWS[1] and two:
        out.append("點一下色塊的格子：跳到那一筆的「描出 Ic 邊界」檢查描邊")
    return out


def _fit_table(axf, fits, us, cu, cs, ps=1.0):
    """右邊：每筆的 ΔB（誤差棒）＋ 文字表。"""
    if not fits:
        axf.text(0.5, 0.5, "沒有成功的擬合", ha="center", va="center", transform=axf.transAxes, fontsize=9)
        axf.set_axis_off()
        return ["Fraunhofer 擬合：每一筆都失敗（可以 Shift + 拖曳只留中央幾個 lobe）"]
    ys = np.arange(len(fits))
    dB = np.array([q["f"]["dB"] for q in fits])
    err = np.array([q["f"]["d_dB"] if np.isfinite(q["f"]["d_dB"]) else 0.0 for q in fits])
    for y, q, e in zip(ys, fits, err):
        axf.errorbar([q["f"]["dB"]], [y], xerr=[e], fmt="o", color=q["col"], ms=6, capsize=3, mfc="none" if q["f"]["why"] else q["col"])      # 空心 = 不可信
    axf.set_yticks(ys)
    axf.set_yticklabels([q["label"] for q in fits], fontsize=7)
    axf.invert_yaxis()
    axf.set_xlabel(f"ΔB ({us})")
    axf.set_title("擬合的週期" + ("（空心 = 不可信）" if any(q["f"]["why"] for q in fits) else ""), fontsize=9)
    axf.grid(axis="x", alpha=0.3)
    from ..core import fitreport as FR
    out = ["Fraunhofer 擬合（每筆分開，± 是 1σ 擬合誤差）："]
    for q in fits:
        q["rep"] = fraunhofer_rep(q["f"], ps, us, run=q["it"].run_id, label=q["label"])
        out.append("  " + FR.line(q["rep"]))
        if q["f"]["odd"]:
            out.append(f"    {q['f']['odd']}")
        if q["f"]["why"]:
            out.append(f"    ⚠ 這個 ΔB 不可信：{q['f']['why']}")
    if len(fits) > 1:
        out.append(f"  ΔB 範圍 {dB.min():.4g} – {dB.max():.4g} {us}（相差 {100 * (dB.max() / dB.min() - 1):.1f}%）")
    return out


# ---- v2.68.0：和「描出 Ic 邊界」同一排步驟列（①②③ 跳回描邊頁的那一步，④ 是這一頁）
def _overlay_steps():
    from .ic_edges import NAME as EDGES_NAME, STEPS as ES
    return [(n, None, (), {}, EDGES_NAME) for n, *_r in ES[:3]] + [("④ 多筆比較", "*", (), {}, None)]


ic_overlay.steps = _overlay_steps()
def _edges_name():
    from .ic_edges import NAME as EDGES_NAME
    return EDGES_NAME


ic_overlay.steps_home = _edges_name()                    # 和描邊頁共用 ✓（兩頁的步驟列一樣）
