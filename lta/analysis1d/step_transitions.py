"""轉折點追蹤（log10 dV/dI 台階）+ 轉折電流 I vs T。

和「線性化 dV/dI」共用 edge、平移、修補區間（逐筆設定表的同一組值）。
紅點可以直接在圖上修改：
  · 左邊疊圖：左右拖曳紅點 → 這筆 run 這條線的位置
  · 右邊 I vs T：上下拖曳 → 同上
  · 空心灰點 = 這個溫度沒找到；拖曳它就補上一個點
  · 右鍵紅點：刪除（這筆不畫）或恢復自動偵測
修改會寫進逐筆設定表的「手動轉折點」欄，例如  inner + = 430; center - = none
"""
import numpy as np

from ..core.registry import P, Result, Drag, _same_value, analysis, item_value
from ..core import steps
from ..core.kink import every_kink
from . import linearized as LIN

VIEWS = ["疊圖 + I vs T", "只有疊圖", "只有 I vs T"]
UNITS = ["mA", "μA"]
PAIR_COLORS = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd", "#8c564b", "#e377c2", "#17becf"]
RED = "#e11d1d"

FINDS = ["自動判斷（設定不合用才自動找）", "一律自動找", "照下面的設定", "固定下來的線（自動找到、自己調過的）"]
_MAN = lambda p: p.get("find") not in (FINDS[1], FINDS[3])          # noqa: E731
_MINE = lambda p: p.get("find") == FINDS[3]                          # noqa: E731

ATS = ["電壓剛開始跳起來的那一點", "dV/dI 台階開始變大的地方（v2.176.0 以前）"]
_TUNED = ("find", "lines", "mine", "median_uA", "step_window", "max_missing", "min_gap")


def _old_at(saved, whole):
    """以前存的設定沒有「轉折點放在哪裡」：結果檔、自己調過線的 → 照以前的，結果才重現得出來。"""
    return ATS[1] if whole or any(k in saved and not _same_value(saved[k], q.default) for k, q in _BY_KEY.items() if k in _TUNED) else None


PARAMS = [
    P("at", "轉折點放在哪裡", ATS[0], choices=ATS, missing=_old_at,
      tip="電壓剛開始跳起來的那一點：和圖上右鍵的「轉折點」同一個定義，每一個突然的轉折都看，再照溫度連成線（最多 outer、inner、center 三條）；慢慢彎、沒有突然轉折的樣品照舊看 dV/dI。"
          "dV/dI 台階：以前的找法，位置會小一點、小的台階會漏掉；以前存的結果檔和自己調過的線會自動用這個，數字才對得上"),
    P("find", "轉折線怎麼找", FINDS[0], choices=FINDS,
      tip="自動找：每個溫度找 log dV/dI 往上跳的台階，照「幾條會一起往內縮」連成線（最多 outer、inner、center 三條），不用填位置，任何電流大小都可以；"
          "看不出是哪一條的溫度留空，可以拖曳補。自動判斷：下面的設定還是預設、而且這些資料的電流根本掃不到預設的位置時才自動找。"
          "位置是電阻開始變大的地方，會比斜率最大的位置略小"),
    P("lines", "轉折線設定　名稱 | 猜測 (μA) | 搜尋寬 (μA) | 門檻 (decade) | 其他", steps.DEFAULT_LINES_TEXT,
      active=_MAN, needs="轉折線不是一律自動找", lines=7, tip="猜測：edge（用 edge 位置）、數字（最低溫起點，之後追蹤）、或 溫度:位置, 溫度:位置（內插）。"
                   "搜尋寬可寫數字或 溫度:寬度。其他：window=台階窗寬 missing=可連續漏失次數。"
                   "名稱以 + / - 結尾決定正負側。"),
    P("mine", "固定下來的線　名稱 | 溫度:位置 (μA) | 搜尋寬 | 門檻 | 其他", "", active=_MINE, needs="轉折線選「固定下來的線」", lines=7,
      tip="自動找完按「固定這些線」、或直接拖一個點就會填好。可以改名稱、位置，刪掉一行 = 不要那條線；only = 只在列出的溫度找，manual = 不自動找、空心點自己拖"),
    P("median_uA", "偵測前中值濾波寬度 (μA)", 9.0, active=_MAN, needs="轉折線不是一律自動找"),
    P("step_window", "台階左右平均窗寬 (μA)", 15.0, active=_MAN, needs="轉折線不是一律自動找"),
    P("max_missing", "連續找不到幾個溫度就停止", 1, active=_MAN, needs="轉折線不是一律自動找"),
    P("min_gap", "同側相鄰兩線最小間距 (μA)", 20.0, active=_MAN, needs="轉折線不是一律自動找"),
    P("view", "顯示", VIEWS[0], choices=VIEWS),
    P("unit", "I vs T 的電流單位", UNITS[0], choices=UNITS),
    P("show_empty", "顯示沒找到的空位（拖曳可補點）", True),
    P("connect", "疊圖上用紅線連接", True),
]
_BY_KEY = {q.key: q for q in PARAMS}
FIX = P("fix", "手動轉折點", "", per_item=True,
        tip="例：inner + = 430; center - = none（none = 這筆不畫點）。在圖上拖曳紅點會自動填入。")


def defaults(items, p):
    d = LIN.defaults(items, p)
    for v in d.values():
        v["fix"] = ""
    return d


def base_name(name):
    n = name.strip()
    while n and n[-1] in "+-−":
        n = n[:-1]
    return n.strip() or name


def use_auto(items, p):
    """要不要自動找轉折線（v2.138.0）。沒有動過設定、每一筆都掃不到預設的位置 → 自動；其他照設定（結果和以前一樣）。"""
    how = p.get("find", FINDS[0])
    if how != FINDS[0]:
        return how == FINDS[1] or (how == FINDS[3] and not str(p.get("mine") or "").strip())
    if not _untouched(p):
        return False
    edge_of = LIN.parse_T_table(p["edges"], 2, "edges")
    return bool(items) and all(LIN.auto_edges(it, *edge_of(it.T), float(p.get("width", 500)))[2] for it in items)


def _auto(items, p):
    """自動找：不經過兩側線性化（edge 可能剛好切到轉折），雜訊以下的 dV/dI 壓平。找不到任何線 → None。"""
    curves = []
    for it in items:
        I, V = LIN.clean_sort(*it.iv())
        curves.append((it.T, np.asarray(I, float) / 1e-6, np.asarray(V, float) / 1e-3))
    if _MINE(p) and str(p.get("mine") or "").strip():            # 固定下來的線：同樣的曲線、同樣的找法，只是線不重新連
        lines = steps.normalize_lines(steps.parse_lines_text(p["mine"]))
        prof = [steps.floored_log(I, V) for _T, I, V in curves]
        return lines, prof, float(np.nanmedian([q[2] for q in prof]))
    if p.get("at", ATS[0]) == ATS[0]:
        got = _from_kinks(items, curves)
        if got:
            return got
    lines, prof, dx = steps.auto_lines(curves)
    return (lines, prof, dx) if lines else _from_jumps(items, prof, dx)


_KINKS = {}                                   # 每一筆的轉折（同樣的資料不重算）


def kinks(it):
    """這一筆每一個突然的轉折（v2.177.0）→ {-1: [(|位置| μA, 大小)…], 1: [...]}，由內往外；慢慢彎的、沒有轉折的 → 空的。"""
    key = (id(it.ds), it.run_id, getattr(it, "proc_key", ""))
    hit = _KINKS.get(key)
    if hit is None or hit[0] is not it.ds:
        I, V = (np.asarray(a, float) for a in it.iv())
        ok = np.isfinite(I) & np.isfinite(V)
        if len(_KINKS) > 600:
            _KINKS.clear()
        hit = _KINKS[key] = (it.ds, {sg: [(a / 1e-6, float(np.log10(max(h, 1.0)))) for a, h in every_kink(I[ok], V[ok], sg)] for sg in (-1, 1)})
    return hit[1]


def _from_kinks(items, curves):
    """自動找（v2.177.0）：每個溫度每一個突然跳起來的地方，照溫度連成線 → (線, 曲線, 一格, 結果)；慢慢彎的樣品沒有這種地方、或連不起來 → None（看 dV/dI 台階）。"""
    prof = [steps.floored_log(I, V) for _T, I, V in curves]
    dx = float(np.nanmedian([q[2] for q in prof]))
    if not np.isfinite(dx):
        return None
    found = steps.kink_lines([it.T for it in items], [kinks(it) for it in items], 2 * np.median([q[3] for q in prof]) * dx)
    if not found:
        return None
    results = {}
    for line, at in found:
        results[line["name"]] = [dict(run_id=it.run_id, T=it.T, label=it.label, I_uA=float(f"{at[k]:.6g}"), y=_y_at(prof[k], at[k]), step=float("nan"), manual=False)
                                 for k, it in enumerate(items) if k in at]
    return [line for line, _at in found], prof, dx, results


def _y_at(q, x):
    """log dV/dI 曲線在 x（μA）的高度。"""
    return float(q[1][int(np.argmin(np.abs(np.asarray(q[0], float) - x)))])


def _snap(items, processed, lines, results, empty, mine):
    """自己設的線、固定下來的線（v2.177.0）：點對到旁邊真正跳起來的那一點；固定下來的線照它記的位置對，沒找到的也補。手動放的、刪掉的點不動。"""
    by, info = {it.run_id: it for it in items}, {l["name"]: l for l in lines}
    for q in processed:
        near = [sg * a for sg in (-1, 1) for a, _h in kinks(by[q["run_id"]])[sg]]
        want = []
        for n, l in info.items():
            r = next((r for r in results[n] + empty[n] if r["run_id"] == q["run_id"]), None)
            if (r is None and not mine) or (r and (r.get("manual") or r.get("removed"))):
                continue
            if mine:
                if l.get("seen") is not None and not any(abs(q["T"] - t) < 1e-5 for t in l["seen"]):
                    continue
                x = float(steps.line_guess(l, q, None))
            elif "manual" in r:
                x = r["I_uA"]
            else:
                continue
            tol = max(float(l.get("window_uA") or 15.0), 0.03 * abs(x) if mine else 0.0)
            want += [(abs(a - x), n, r, a) for a in near if a * x > 0 and abs(a - x) <= tol]
        done, used = set(), set()
        for _d, n, r, a in sorted(want, key=lambda t: t[0]):
            if n in done or a in used:
                continue
            done.add(n)
            used.add(a)
            for group in (results[n], empty[n]):
                group[:] = [o for o in group if o is not r]
            results[n].append(dict(run_id=q["run_id"], T=q["T"], label=q["label"], I_uA=float(f"{a:.6g}"), y=_y_at((q["I"], q["log"]), a), step=float("nan"), manual=False))


def _from_jumps(items, prof, dx):
    """log dV/dI 看不到台階（電壓一格就跳上去，dV/dI 是一根尖峰）：直接用電壓跳起來的地方，照由外往內一條一條接起來（v2.175.0）→ (線, 曲線, 一格, 結果)；兩個溫度以下看得到 → None。"""
    from ..core.ivkind import marks
    lines, results = [], {}
    got = {it.run_id: marks(it) for it in items}
    for side, sg in (("neg", -1), ("pos", 1)):
        at = {it.run_id: sorted((abs(a) / 1e-6 for a in got[it.run_id] if a * sg > 0), reverse=True) for it in items}
        n = int(np.median([len(v) for v in at.values() if v])) if sum(bool(v) for v in at.values()) >= 2 else 0
        for k in range(min(n, len(steps.AUTO_NAMES))):
            name, pts = f"{steps.AUTO_NAMES[k]} {'-' if sg < 0 else '+'}", []
            for it, q in zip(items, prof):
                if len(at[it.run_id]) != n:                    # 條數不一樣的溫度接不起來：留空
                    continue
                x = sg * at[it.run_id][k]
                j = int(np.argmin(np.abs(np.asarray(q[0], float) - x)))
                pts.append(dict(run_id=it.run_id, T=it.T, label=it.label, I_uA=float(f"{x:.6g}"), y=float(q[1][j]), step=float("nan"), manual=False))
            if len(pts) >= 2:
                lines.append(dict(name=name, side=side, guess_uA=[[q["T"], q["I_uA"]] for q in pts], search_uA=float(15 * dx), min_step=0.1, window_uA=float(10 * dx), max_missing=2,
                                  seen=[q["T"] for q in pts]))
                results[name] = pts
    order = [f"{b} {s}" for s, names in (("-", steps.AUTO_NAMES), ("+", steps.AUTO_NAMES[::-1])) for b in names]
    lines.sort(key=lambda l: order.index(l["name"]))
    return (lines, prof, dx, results) if lines else None


def _untouched(p):
    """找法、線、edge 都還是預設的。"""
    return p.get("find", FINDS[0]) == FINDS[0] and str(p["lines"]).strip() == steps.DEFAULT_LINES_TEXT.strip() and str(p.get("edges", "")).strip() == LIN.EDGE_DEFAULT


def _none(items, p):
    """自動也找不到任何一條（雜訊太大、沒有掃到）：照樣畫曲線，沒有線（以前是「edge 點數不足」的錯誤，看不懂；v2.177.0）。"""
    from ..core.runfilter import legend_title
    settings, out, dx = LIN.item_settings(items, p), [], []
    for it in items:
        I, V = LIN.clean_sort(*it.iv())
        x, y, d, _k = steps.floored_log(np.asarray(I, float) / 1e-6, np.asarray(V, float) / 1e-3)
        neg, pos, off, _r = settings[it.run_id]
        out.append(dict(run_id=it.run_id, T=it.T, label=it.label, color=it.color, I=x, log=y, neg_edge=neg, pos_edge=pos, shift=off))
        dx.append(d)
    return dict(auto=True, mine=False, exact=False, legend=legend_title([it.info for it in items]), tried_auto=True, dx=float(np.nanmedian(dx)), lines=[], processed=out,
                results={}, empty={}, unknown=[], manual={})


def compute(items, p, _again=False):
    """選取的 run → 轉折點。Ic 擬合也用這個函式。"""
    if any(it.T is None for it in items):
        miss = ", ".join(str(it.run_id) for it in items if it.T is None)
        raise ValueError(f"轉折線追蹤需要溫度，這些 run 沒有溫度：{miss}")
    auto, mine = use_auto(items, p), _MINE(p) and bool(str(p.get("mine") or "").strip())
    got = _auto(items, p) if auto or mine else None
    lines = got[0] if got else steps.parse_lines_text(p["lines"])
    names = {l["name"] for l in lines}
    settings = LIN.item_settings(items, p)
    processed, manual, unknown = [], {}, set()
    for k_, it in enumerate(items):
        neg, pos, off, ranges = settings[it.run_id]
        try:
            r = (dict(x_uA=got[1][k_][0], y=got[1][k_][1]) if got else
                 LIN.process(it, neg, pos, p["width"], True, p["despike"], ranges))
        except ValueError:                                       # 預設的 edge 放不進這筆（例如只掃正電流）：沒動過設定就自動找（v2.177.0）
            if mine or not (auto or _again or _untouched(p)):
                raise
            return _none(items, p) if auto or _again else compute(items, dict(p, find=FINDS[1]), True)
        processed.append(dict(run_id=it.run_id, T=it.T, label=it.label, color=it.color,
                              I=r["x_uA"], log=r["y"], neg_edge=neg, pos_edge=pos, shift=off))
        for n, v in steps.parse_fix(item_value(p, "fix", it, "")).items():
            if n in names:
                manual[(n, it.run_id)] = v
            else:
                unknown.add(n)
    if got and len(got) > 3:                                     # 用電壓跳起來的地方；手動改過的照手動的
        results, empty = {l["name"]: [] for l in lines}, {l["name"]: [] for l in lines}
        for n, pts in got[3].items():
            at, pts = {q["run_id"]: q for q in pts}, sorted(pts, key=lambda q: q["T"])
            for q in processed:                                 # 線上缺的溫度留空心點，可以拖過去補（v2.177.0）
                have = at.get(q["run_id"])
                v = manual.get((n, q["run_id"]), have["I_uA"] if have else None)
                x = have["I_uA"] if have else float(np.interp(q["T"], [r["T"] for r in pts], [r["I_uA"] for r in pts]))
                if v is None:
                    empty[n].append(dict(run_id=q["run_id"], T=q["T"], I_uA=x, y=_y_at((q["I"], q["log"]), x), removed=(n, q["run_id"]) in manual))
                else:
                    results[n].append(dict(run_id=q["run_id"], T=q["T"], label=q["label"], I_uA=float(v), y=_y_at((q["I"], q["log"]), v), step=float("nan"), manual=(n, q["run_id"]) in manual))
    elif got:
        results, empty = steps.detect(processed, lines, got[2], 10 * got[2], 2, 0.0, manual)
    else:
        results, empty = steps.detect(processed, lines, p["median_uA"], p["step_window"],
                                      p["max_missing"], p["min_gap"], manual)
        if not manual and not _again and _untouched(p):          # 預設的線是照某一個樣品寫的：大小差不多的別種樣品會硬描到別的地方（v2.175.0）
            from ..core.ivkind import misses
            hit = {}
            for q in (q for pts in results.values() for q in pts):
                hit.setdefault(q["run_id"], []).append(q["I_uA"] * 1e-6)
            if misses(items, hit):
                return compute(items, dict(p, find=FINDS[1]), True)
    if p.get("at", ATS[0]) == ATS[0] and not (got and len(got) > 3):
        _snap(items, processed, lines, results, empty, mine)
    dx = got[2] if got else float(np.median([np.median(np.abs(np.diff(q["I"]))) for q in processed if len(q["I"]) > 1] or [0.0]))
    from ..core.runfilter import legend_title
    return dict(auto=bool(got) and auto, mine=mine, exact=bool(got) and len(got) > 3, legend=legend_title([it.info for it in items]), tried_auto=auto, dx=dx, lines=lines, processed=processed, results=results, empty=empty,
                unknown=sorted(unknown), manual=manual)


def warm(items, p, progress=None):
    """背景先把每筆的線性化 dV/dI 算好（之後畫圖直接用快取）。"""
    settings = LIN.item_settings(items, p)
    for k, it in enumerate(items):
        if progress:
            progress(k, len(items), f"線性化 run {it.run_id}")
        neg, pos, off, ranges = settings[it.run_id]
        try:
            LIN.process(it, neg, pos, p["width"], True, p["despike"], ranges)
        except ValueError:                                       # 放不進預設的 edge：compute 會自動找，或在那裡說清楚
            return


def _compute_hook(items, p, progress):
    warm(items, p, progress)
    if any(it.T is None for it in items):
        return None
    return compute(sorted(items, key=lambda it: (it.T, it.run_id)), p)


def _sig(v):
    """拖曳的位置（μA）：平常到 0.01；小電流的樣品留 4 位有效數字（v2.138.0：以前 nA 的位置會變成 0）。"""
    return round(v, 2) if abs(v) >= 10 else float(f"{v:.4g}")


def _top(data):
    v = [abs(q["I_uA"]) for pts in data["results"].values() for q in pts]
    return max(v) if v else np.nan


def _unit(data, p):
    """I vs T 的單位：設定是 mA、但整張圖都不到 0.1 mA → μA / nA。回傳 (乘多少, 單位)。"""
    top = _top(data)
    if p["unit"] == "mA" and not top < 100:
        return 1e-3, "mA"
    return (1e3, "nA") if top < 0.1 else (1.0, "μA")


def freeze(data):
    """自動找的線：動到任何一點就先固定下來（v2.142.0）。以前每次重新找，換了選的 run，名稱可能對調，調過的點就跑到別條線。"""
    return {"find": FINDS[3], "mine": steps.lines_text(data["lines"])} if data.get("auto") else {}


def _drag(name, rid, axis, to_uA=lambda v: v, step=0.0, also=None):
    return Drag("fix", rid, axis=axis,
                value=lambda v, old: steps.set_fix(old, name, _sig(to_uA(v))),
                group=("tr", name, rid, axis), step=step, also=also or {},
                menu=[("刪除這個點（這筆不畫）", lambda old: steps.set_fix(old, name, None)),
                      ("恢復自動偵測", lambda old: steps.set_fix(old, name, "auto"))],
                tip=f"{name} · run {rid}：{'左右' if axis == 'x' else '上下'}拖曳修改位置；點一下再按方向鍵一格一格調；右鍵可刪除或恢復自動")


def _overlay(ax, data, p):
    by_run, also = {q["run_id"]: q for q in data["processed"]}, freeze(data)
    for q in data["processed"]:
        ax.plot(q["I"], q["log"] + q["shift"], color=q["color"], lw=1.2, label=q["label"])
    for name, pts in data["results"].items():
        pts = sorted(pts, key=lambda q: q["T"])
        if p["connect"] and len(pts) > 1:
            ax.plot([q["I_uA"] for q in pts], [q["y"] + by_run[q["run_id"]]["shift"] for q in pts],
                    "-", color=RED, lw=2.0, zorder=9, gid="nohover")
        for q in pts:
            y = q["y"] + by_run[q["run_id"]]["shift"]
            if q["manual"]:
                mk, = ax.plot([q["I_uA"]], [y], "D", ms=6.5, color=RED, mec="black", mew=1.0,
                              zorder=11, gid="nohover")
            else:
                mk, = ax.plot([q["I_uA"]], [y], "o", ms=5.5, color=RED, zorder=11, gid="nohover")
            mk.lta_drag = _drag(name, q["run_id"], "x", step=data["dx"], also=also)
    if p["show_empty"]:
        for name, pts in data["empty"].items():
            for q in pts:
                y = q["y"] + by_run[q["run_id"]]["shift"]
                mk, = ax.plot([q["I_uA"]], [y], "o", ms=6, mfc="none",
                              mec=RED if q["removed"] else "0.55", mew=1.2,
                              alpha=0.55 if q["removed"] else 0.8, zorder=10, gid="nohover")
                spec = _drag(name, q["run_id"], "x", step=data["dx"], also=also)
                spec.tip = (f"{name} · run {q['run_id']}：已刪除，右鍵可恢復自動；拖曳可放回"
                            if q["removed"] else f"{name} · run {q['run_id']}：沒找到，拖曳到正確位置可補點")
                mk.lta_drag = spec
    ax.set_xlabel("I (μA)")
    ax.set_ylabel("log₁₀(dV/dI [Ω])" + (" + shift" if any(q["shift"] for q in data["processed"]) else ""))      # v2.165.0：每條往上移要寫出來
    ax.legend(title=data["legend"], fontsize=8, title_fontsize=8, loc="upper left",
              bbox_to_anchor=(1.01, 1), borderaxespad=0)


def _i_vs_T(ax, data, p):
    scale, unit = _unit(data, p)
    also = freeze(data)
    bases = []
    for l in data["lines"]:
        b = base_name(l["name"])
        if b not in bases:
            bases.append(b)
    color_of = {b: PAIR_COLORS[k % len(PAIR_COLORS)] for k, b in enumerate(bases)}
    side_of = {l["name"]: l["side"] for l in data["lines"]}

    def mean_I(n):
        v = [q["I_uA"] for q in data["results"][n]]
        return np.mean(v) if v else (-np.inf if side_of[n] == "neg" else np.inf)
    order = sorted(data["results"], key=mean_I, reverse=True)
    for name in order:
        pts = sorted(data["results"][name], key=lambda q: q["T"])
        if not pts:
            continue
        col = color_of[base_name(name)]
        hollow = side_of[name] == "neg"
        ax.plot([q["T"] for q in pts], [q["I_uA"] * scale for q in pts], "-", color=col, lw=1.5,
                marker="o", ms=6, mfc="white" if hollow else col, mec=col, label=name)
        for q in pts:
            mk, = ax.plot([q["T"]], [q["I_uA"] * scale], "D" if q["manual"] else "o",
                          ms=7 if q["manual"] else 6, color=col, mfc="white" if hollow else col,
                          mec="black" if q["manual"] else col, mew=1.2 if q["manual"] else 1.0,
                          zorder=11, gid="nohover")
            mk.lta_drag = _drag(name, q["run_id"], "y", to_uA=lambda v, s=scale: v / s, step=data.get("dx", 0.0) * scale, also=also)
    ax.axhline(0, color="gray", lw=0.8, gid="nohover")
    ax.set_xlabel("Temperature (K)")
    ax.set_ylabel(f"I ({unit})")
    if order:
        ax.legend(fontsize=8, loc="upper left", bbox_to_anchor=(1.01, 1), borderaxespad=0)


def report(data):
    """文字表格與匯出資料。"""
    names = [l["name"] for l in data["lines"]]
    tab = steps.table(data["results"], data["lines"], [q["run_id"] for q in data["processed"]])
    manual = data["manual"]
    out = ["轉折位置 (μA)　＊ = 手動修改",
           "run    T(K) " + "".join(f"{n:>12s}" for n in names)]
    wide, long_rows = [], []
    top = _top(data)
    nd = 1 if not top < 100 else 3 if top >= 1 else 5       # 小電流的樣品多寫幾位（以前 ±1.3 μA 只剩兩位）
    keep = lambda v: round(v, 3) if not top < 100 else float(f"{v:.5g}")     # noqa: E731
    for q in sorted(data["processed"], key=lambda q: q["T"]):
        rid = q["run_id"]
        row = f"{rid:<5d} {q['T']:5.2f} "
        for n in names:
            v = tab[rid][n]
            mark = "＊" if (n, rid) in manual else " "
            row += (f"{v:+10.{nd}f}{mark}" if np.isfinite(v) else f"{'--':>10s}{mark}")
        out.append(row)
        wide.append([rid, q["T"]] + [keep(tab[rid][n]) if np.isfinite(tab[rid][n]) else "" for n in names])
    for n in names:
        for q in sorted(data["results"][n], key=lambda q: q["T"]):
            long_rows.append([n, q["run_id"], q["T"], keep(q["I_uA"]), round(q["y"], 5),
                              "" if not np.isfinite(q["step"]) else round(q["step"], 4),
                              "manual" if q["manual"] else "auto"])
    if data["unknown"]:
        out.append(f"\n⚠ 手動轉折點裡有不存在的線名稱：{', '.join(data['unknown'])}")
    export = {"transitions": (["run_id", "T_K"] + [f"{n} (uA)" for n in names], wide),
              "transitions_long": (["line", "run_id", "T_K", "I_uA", "log10_dVdI", "step_decade", "source"],
                                   long_rows)}
    return "\n".join(out), export


@analysis("1D", "轉折點追蹤 + I vs T（log dV/dI 台階）", group="超導 × 溫度", icon="◈", order=102,
          modes=("current_bias",), needs_sc="轉折點", item_defaults=defaults, store=LIN.STORE, compute=_compute_hook,
          prefetch=lambda items, p: warm(items, p),
          progressive=True,
          params=LIN.EDGE_PARAMS + PARAMS + LIN.ITEM_PARAMS[:3] + [FIX] + LIN.ITEM_PARAMS[3:],
          help="和「線性化 dV/dI」共用 edge 與逐筆設定。紅點可拖曳修改，結果也會用在「Ic vs T 擬合」。")
def step_transitions(fig, items, p):
    items = sorted(items, key=lambda it: (it.T is None, it.T or 0, it.run_id))
    data = p.get("_data") or compute(items, p)
    view = p["view"]
    if view == VIEWS[0]:
        gs = fig.add_gridspec(1, 2, width_ratios=[1.55, 1], wspace=0.02)      # 自動排版自己會替圖例、軸名稱留位置（v2.169.0：以前多留 0.55，中間空一大塊、兩張都被擠扁）
        ax_ov, ax_it = fig.add_subplot(gs[0]), fig.add_subplot(gs[1])
    elif view == VIEWS[1]:
        ax_ov, ax_it = fig.add_subplot(111), None
    else:
        ax_ov, ax_it = None, fig.add_subplot(111)
    if ax_ov is not None:
        _overlay(ax_ov, data, p)
    if ax_it is not None:
        _i_vs_T(ax_it, data, p)
    text, export = report(data)
    if data.get("auto") and not data["lines"]:
        note = "⚠ 沒有找到轉折線：至少要 2–3 個溫度看得到電阻突然變大。可能是雜訊太大（先開「處理 › 平滑」）、電流沒有掃到，或這些溫度已經不超導"
    elif data.get("auto"):
        n_ = "、".join(f"{l['name']}（{len(data['results'][l['name']])}／{len(items)} 個溫度）" for l in data["lines"])
        note = (f"自動找到 {len(data['lines'])} 條：{n_}。位置 = 電阻開始變大的地方；看不出是哪一條的溫度留空（空心點，拖曳可以補）。"
                "雜訊以下的 dV/dI 畫成平的")
    else:
        note = LIN.auto_note(items, p)
        if data.get("tried_auto"):
            note += "\n自動也找不到轉折線：至少要 2–3 個溫度看得到電阻突然變大"
    actions = []
    if data.get("auto") and data["lines"]:
        now = freeze(data)
        actions = [("固定這些線，自己調", lambda app: app.set_params(now, "線固定下來了：拖曳、方向鍵、右鍵都可以改；參數「固定下來的線」可以改名稱、刪掉不要的"))]
    elif data.get("mine"):
        note = "用固定下來的線（自動找到之後自己調過的）。名稱和條數不會因為換了選的 run 而改變"
        top = _top(data)
        at = 0.5 * top if np.isfinite(top) else 0.25 * max(np.abs(q["I"]).max() for q in data["processed"])

        def add(app, side):
            t, name = steps.add_line_text(app.current_param("mine"), side, -at if side == "neg" else at)
            app.set_params({"mine": t, "show_empty": True}, f"多了一條「{name}」：空心點先放在 {at:.4g} μA，拖到正確的位置（或點一下用方向鍵）")
        actions = [("＋ 加一條（正電流）", lambda app: add(app, "pos")), ("＋ 加一條（負電流）", lambda app: add(app, "neg")),
                   ("重新自動找", lambda app: app.set_params({"find": FINDS[1]}, "重新自動找；你手動調過的點還留著（右鍵「恢復自動偵測」可以拿掉）"))]
    text = "\n".join(x for x in (text, note) if x)
    return Result(text=text, export=export, actions=actions,
                  hint="疊圖左右拖曳紅點、I vs T 上下拖曳都可修改 · 點一下再按方向鍵一格一格調（Shift 十格） · 空心點拖曳可補點 · 右鍵：刪除 / 恢復自動")
