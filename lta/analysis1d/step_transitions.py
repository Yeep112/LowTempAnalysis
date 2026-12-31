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
from ..core import linkup as LK
from ..core import smallstep as SS
from ..core import steps
from ..core.kink import _grid, edge_gain, every_kink, near_kink, side_part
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


def current(p):
    """用的是現在的找法（不是以前存的結果檔、舊的設定）：補 0、留下正常態的規則也用現在的（v2.179.0）。"""
    return p.get("at", ATS[0]) == ATS[0]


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


def kinks(it, firm=True):
    """這一筆每一個突然的轉折（v2.177.0）→ {-1: [(|位置| μA, 大小)…], 1: [...]}，由內往外；慢慢彎的、沒有轉折的 → 空的。firm=False：勉強看得到的也列。"""
    key = (id(it.ds), it.run_id, getattr(it, "proc_key", ""), firm)
    hit = _KINKS.get(key)
    if hit is None or hit[0] is not it.ds:
        I, V = (np.asarray(a, float) for a in it.iv())
        ok = np.isfinite(I) & np.isfinite(V)
        if len(_KINKS) > 600:
            _KINKS.clear()
        hit = _KINKS[key] = (it.ds, {sg: [(a / 1e-6, float(np.log10(max(h, 1.0)))) for a, h in every_kink(I[ok], V[ok], sg, firm=firm)] for sg in (-1, 1)})
    return hit[1]


def tiny(it):
    """這一筆、每一邊，主要跳上去之前的小台階（v2.206.0，core/smallstep.single）→ {-1: [(|位置| μA, 雜訊的幾倍, 跳多高 V)…], 1: …}。單獨一條的不能信，看 _small_lines。"""
    key = (id(it.ds), it.run_id, getattr(it, "proc_key", ""), "tiny")
    hit = _KINKS.get(key)
    if hit is None or hit[0] is not it.ds:
        out = {}
        for sg in (-1, 1):
            x, v = _grid(*side_part(*it.iv(), sg))
            m = x * sg > 0
            x, v = (x[m], v[m]) if sg > 0 else (-x[m][::-1], -v[m][::-1])
            out[sg] = [(a / 1e-6, s, h) for a, s, h in SS.single(x, v)]
        if len(_KINKS) > 600:
            _KINKS.clear()
        hit = _KINKS[key] = (it.ds, out)
    return hit[1]


def _path(cand, partner):
    """每個溫度（由低到高）的候選 [(位置, 幾倍雜訊, 高)…] → 最清楚的一條 {第幾個溫度: 第幾個候選}：溫度越高位置越小（最多往外 8 %、一個溫度縮到不到一半不算），中間可以缺一個溫度。"""
    best, last = [], None
    for q, cs in enumerate(cand):
        best.append([])
        for i, (a, s, _h) in enumerate(cs):
            gain, back = min(s, 12.0) + 3.0 * partner[q][i], None
            for p in range(max(q - 2, 0), q):
                for j, (b, _s, _h2) in enumerate(cand[p]):
                    if 0.45 * b < a < 1.08 * b and best[p][j][0] + min(s, 12.0) + 3.0 * partner[q][i] - 2.0 * (q - p - 1) > gain:
                        gain, back = best[p][j][0] + min(s, 12.0) + 3.0 * partner[q][i] - 2.0 * (q - p - 1), (p, j)
            best[q].append((gain, back))
            if last is None or gain > best[last[0]][last[1]][0]:
                last = (q, i)
    out = {}
    while last is not None:
        out[last[0]] = last[1]
        last = best[last[0]][last[1]][1]
    return out


def _smooth_only(Ts, at, width):
    """{第幾個溫度: 位置} → 落在同一條平滑曲線（對溫度的二次曲線；點少的用旁邊兩點連線）上的那幾個溫度，由低到高：雜訊湊巧排進來的拿掉。"""
    q_ = sorted(at)
    while len(q_) >= 4:
        x, a = Ts[q_], np.array([at[q] for q in q_])
        u, off = (x - x.mean()) / max(np.ptp(x), 1e-12), np.zeros(len(q_))
        for i in range(len(q_)):                                             # 拿掉自己，看其他溫度說這裡應該是多少
            k = np.flatnonzero(np.arange(len(q_)) != i)
            off[i] = abs(a[i] - np.polyval(np.polyfit(u[k], a[k], 2 if len(k) >= 5 else 1), u[i])) / a[i]
        lim = np.maximum(0.08, 0.2 * width / a) * (2.0 if len(q_) < 6 else 1.0)
        i = int(np.argmax(off / lim))
        if off[i] <= lim[i]:
            break
        # 差最多的那一點被拿掉之後，其他的要更合才拿；不然是曲線本來就彎
        k = np.flatnonzero(np.arange(len(q_)) != i)
        rest = np.abs(a[k] - np.polyval(np.polyfit(u[k], a[k], 2 if len(k) >= 5 else 1), u[k])) / a[k]
        if rest.max() > 0.7 * off[i]:
            break
        q_ = [q_[j] for j in k]
    return q_


def _small_lines(items, found, width):
    """主要跳上去之前很小的台階（幾 μV），好幾個溫度排成一條線、或正負兩邊都在差不多的地方才算（使用者 2026-12-30：「要能分辨不是跳點，是訊號，主要根據他的周圍都有同樣訊號」；
    v2.206.0）→ [(哪一邊, {第幾筆: 帶正負號的位置}, 通常跳多高 V, 正負都有的有幾個溫度)…]。位置完全不隨溫度動、主要那一跳卻有在動的：比較像電流源換檔，不算。"""
    order = sorted(range(len(items)), key=lambda a: (items[a].T, items[a].run_id))
    n, Ts, out, main = len(order), np.array([items[k].T for k in sorted(range(len(items)), key=lambda a: (items[a].T, items[a].run_id))], float), [], {}
    cand = {}
    for sg in (-1, 1):
        track = [sorted((items[k].T, abs(v)) for k, v in at.items()) for ln, at in found if (ln["side"] == "neg") == (sg < 0)]
        near = lambda q, a, track=track: any(abs(a - np.interp(Ts[q], *zip(*t))) < max(0.1 * np.interp(Ts[q], *zip(*t)), width) for t in track if t[0][0] <= Ts[q] <= t[-1][0])      # noqa: E731
        cand[sg] = [[c for c in tiny(items[k])[sg] if not near(q, c[0])] for q, k in enumerate(order)]
        main[sg] = max((np.array([v for _t, v in t]) for t in track), key=np.mean, default=np.array([]))
    for sg in (-1, 1):
        both = [[any(abs(b - a) <= max(0.08 * a, 0.3 * width) for b, _s, _h in cand[-sg][q]) for a, _s, _h in cand[sg][q]] for q in range(n)]
        path = _path(cand[sg], both)
        if not path:
            continue
        q_ = _smooth_only(Ts, {q: cand[sg][q][i][0] for q, i in path.items()}, width)
        if not q_:
            continue
        a, s, h = (np.array([cand[sg][q][path[q]][k] for q in q_]) for k in range(3))
        two = sum(both[q][path[q]] for q in q_)
        if len(q_) < 0.6 * (q_[-1] - q_[0] + 1) or not (len(q_) >= 4 and np.mean(s) >= 5.0 or len(q_) >= 3 and two >= 2 or n <= 2 and two == len(q_) == n):
            continue
        if len(q_) >= 3 and np.ptp(a) <= 0.02 * np.mean(a) and len(main[sg]) >= 3 and np.ptp(main[sg]) > 0.15 * np.mean(main[sg]):
            continue
        out.append((sg, {order[q]: sg * float(v) for q, v in zip(q_, a)}, float(np.median(h)), two))
    return out


def small_note(data):
    """哪一條線是很小的台階 → 一行；沒有 → ""。"""
    small = {}
    for n, pts in data["results"].items():
        for q in pts:
            if q.get("small"):
                small.setdefault(base_name(n), []).append((q["small"], q.get("both"), q["run_id"]))
    out = []
    for b, got in small.items():
        h, runs = float(np.median([g[0] for g in got])), {g[2] for g in got}
        out.append(f"{b} 是很小的台階（大約 {h * 1e6:.2g} μV，在主要跳上去之前）：{len(runs)} 個溫度" + ("都在差不多的電流" if len(runs) > 1 else "") + (f"，{max(g[1] or 0 for g in got)} 個溫度正負兩邊都有" if any(g[1] for g in got) else "") + "，才算。單獨一條有的不列")
    return "；".join(out)


def _from_kinks(items, curves):
    """自動找（v2.177.0）：每個溫度每一個突然跳起來的地方，照溫度連成線 → (線, 曲線, 一格, 結果)；慢慢彎的樣品沒有這種地方、或連不起來 → None（看 dV/dI 台階）。"""
    prof = [steps.floored_log(I, V) for _T, I, V in curves]
    dx = float(np.nanmedian([q[2] for q in prof]))
    if not np.isfinite(dx):
        return None
    width = 2 * np.median([q[3] for q in prof]) * dx
    found = steps.kink_lines([it.T for it in items], [kinks(it) for it in items], width, dx)
    _match_sides(items, found)
    faint = _faint_lines(items, found, width)
    small = _small_lines(items, found + [(dict(side="neg" if sg < 0 else "pos"), at) for sg, at in faint], width)
    small = [w for w in small if sum((ln["side"] == "neg") == (w[0] < 0) for ln, _at in found) + sum(sg == w[0] for sg, _at in faint) < len(steps.AUTO_NAMES)]
    faint, own = faint + [w[:2] for w in small], {id(w[1]): w[2:] for w in small}
    if not found and not faint:
        return None
    helped = _ask_neighbours(items, found)
    _match_sides(items, found)
    if faint:                                                # 兩側的線重新配對、照由外往內命名
        found, helped = _rename(items, found, faint, helped, width)
        helped = {(name, k) for name, k in helped if not any(ln["name"] == name and id(at) in own for ln, at in found)}
    results = {}
    for line, at in found:
        results[line["name"]] = [dict(run_id=it.run_id, T=it.T, label=it.label, I_uA=float(f"{at[k]:.6g}"), y=_y_at(prof[k], at[k]), step=float("nan"), manual=False,
                                      helped=(line["name"], k) in helped, small=own.get(id(at), (0.0, 0))[0], both=own.get(id(at), (0.0, 0))[1]) for k, it in enumerate(items) if k in at]
    return [line for line, _at in found], prof, dx, results


def _match_sides(items, found):
    """同一條線的正、負兩邊大小差不多固定（v2.178.0）：某個溫度突然差很多，而另一邊的對面剛好有一個沒用到的轉折 → 那一邊接錯了，換成它。直接改 found。"""
    pair = {}
    for ln, at in found:
        pair.setdefault(base_name(ln["name"]), {})[-1 if ln["side"] == "neg" else 1] = (ln, at)
    for two in pair.values():
        if len(two) < 2:
            continue
        both = sorted(set(two[1][1]) & set(two[-1][1]))
        if len(both) < 4:
            continue
        ratio = {k: abs(two[-1][1][k]) / abs(two[1][1][k]) for k in both}
        mid = float(np.median(list(ratio.values())))
        for k in both:
            if abs(np.log(ratio[k] / mid)) < 0.2:
                continue
            fix = []
            for sg, want in ((-1, abs(two[1][1][k]) * mid), (1, abs(two[-1][1][k]) / mid)):
                taken = [abs(at[k]) for ln, at in found if k in at and (ln["side"] == "neg") == (sg < 0)]
                fix += [(sg, a) for a, _h in kinks(items[k])[sg] if abs(a / want - 1) < 0.1 and not any(abs(a - t) < 1e-9 * a for t in taken)]
            if len({sg for sg, _a in fix}) == 1:             # 兩邊都有得換就不知道是哪一邊錯，不動
                sg, a = fix[0]
                two[sg][1][k] = sg * a
                two[sg][0]["guess_uA"] = [[items[j].T, v] for j, v in sorted(two[sg][1].items(), key=lambda q: items[q[0]].T)]


def _sharp_there(it, sg, a):
    """這一筆在 |I| = a（μA）那裡，折一下比慢慢彎好多少（kink.edge_gain，前後不跨過別的候選）。"""
    I, V = (np.asarray(v, float) for v in it.iv())
    ok, c = np.isfinite(I) & np.isfinite(V), [b for b, _h in kinks(it, False)[sg]]
    inner, outer = max([b for b in c if b < 0.98 * a], default=0.0), min([b for b in c if b > 1.02 * a], default=np.inf)
    return edge_gain(I[ok], V[ok], sg, a * 1e-6, inner * 1e-6, outer * 1e-6)


def _faint_lines(items, found, width):
    """勉強看得到的轉折（單獨一個溫度不敢認），好幾個溫度排成一條平滑的線就算（v2.178.0）→ [(哪一邊, {第幾筆: 帶正負號的位置})]。
    任三個溫度的位置定一條二次曲線，看有幾個溫度也落在上面（4 %）；要五個以上、而且佔全部溫度的六成。已經有線的地方不重複找。"""
    from itertools import combinations
    order = sorted(range(len(items)), key=lambda a: items[a].T)
    n = len(order)
    if n < 5:
        return []
    Ts, out = np.array([items[k].T for k in order], float), []
    u = (Ts - Ts.mean()) / max(np.ptp(Ts), 1e-12)
    for sg in (-1, 1):
        track = []
        for ln, at in found:
            if (ln["side"] == "neg") == (sg < 0):
                got = sorted((items[k].T, abs(v)) for k, v in at.items())
                line = np.interp(Ts, *zip(*got))
                line[(Ts < got[0][0]) | (Ts > got[-1][0])] = np.nan          # 線沒有到的溫度：不知道在哪，不擋
                track.append(line)
        pts = [(q, a) for q, k in enumerate(order) for a, _h in kinks(items[k], False)[sg] if not any(abs(a - t[q]) < max(0.1 * t[q], width) for t in track)]
        while len(track) < len(steps.AUTO_NAMES) and len({q for q, _a in pts}) >= max(5, 0.6 * n):
            Q, X = np.array([q for q, _a in pts]), np.array([a for _q, a in pts])
            tri = np.array([c for c in combinations(range(len(pts)), 3) if Q[c[0]] < Q[c[1]] < Q[c[2]] and Q[c[2]] - Q[c[0]] >= n // 2][:20000])
            if not len(tri):
                break
            V = np.stack([np.ones(tri.shape), u[Q[tri]], u[Q[tri]] ** 2], axis=2)
            C = np.linalg.solve(V + 1e-9 * np.eye(3), X[tri][..., None])[..., 0]
            P = C @ np.stack([np.ones(len(Q)), u[Q], u[Q] ** 2])               # 每一條曲線在每一個候選點那個溫度的位置
            off = np.where(P > 0, np.abs(X[None, :] - P) / np.maximum(P, 1e-300), np.inf)
            hit = np.zeros((len(tri), n), bool)
            np.logical_or.at(hit, (slice(None), Q), off < 0.04)
            count = hit.sum(1)
            k = int(np.lexsort((np.minimum(off, 0.04).sum(1), -count))[0])
            if count[k] < max(5, 0.6 * n):
                break
            best = {}
            for i in np.flatnonzero(off[k] < 0.04):
                if Q[i] not in best or off[k][i] < off[k][best[Q[i]]]:
                    best[Q[i]] = i
            at = {int(q): float(X[i]) for q, i in best.items()}
            line = np.interp(Ts, Ts[sorted(at)], [at[q] for q in sorted(at)])
            pts = [(q, a) for q, a in pts if abs(a - line[q]) >= max(0.1 * line[q], width)]
            if np.mean([_sharp_there(items[order[q]], sg, v) for q, v in at.items()]) < 8:
                continue                                     # 每個溫度都差不多的平滑曲線，分段的地方也會排成一條線：不是轉折
            track.append(line)
            out.append((sg, {order[q]: sg * v for q, v in at.items()}))
    return out


def _rename(items, found, faint, helped, width):
    """多了勉強看得到的線：兩側重新配對、照由外往內命名 → (found, helped)。"""
    size = lambda at: {k: abs(v) for k, v in at.items()}                     # noqa: E731
    old, two, back = {id(at): ln["name"] for ln, at in found}, {}, {}
    for ln, at in found:
        sg = -1 if ln["side"] == "neg" else 1
        two.setdefault(base_name(ln["name"]), {})[sg] = plus = size(at)
        back[id(plus)] = (at, False)
    more_ = [(sg, size(at)) for sg, at in faint]
    back.update({id(plus): (at, True) for (_sg, plus), (_s, at) in zip(more_, faint)})
    out, more = [], set()
    for name, both in zip(steps.AUTO_NAMES, LK.together(two.values(), more_, len(steps.AUTO_NAMES))):
        for sg, plus in sorted(both.items()):
            at, new = back[id(plus)]
            name_ = f"{name} {'-' if sg < 0 else '+'}"
            plain = lambda k, sg=sg, at=at: any(abs(a - abs(at[k])) < 0.01 * a for a, _h in kinks(items[k])[sg])      # noqa: E731    那個溫度自己就看得清楚的不算靠別人
            more |= {(name_, k) for k in at if (new and not plain(k)) or (old.get(id(at)), k) in helped}
            out.append((dict(name=name_, side="neg" if sg < 0 else "pos", guess_uA=[[items[k].T, v] for k, v in sorted(at.items(), key=lambda q: items[q[0]].T)], search_uA=float(1.5 * width), min_step=0.1,
                             window_uA=float(width), max_missing=2, seen=sorted(items[k].T for k in at)), at))
    return sorted(out, key=lambda q: steps._line_order(q[0])), more


def _ask_neighbours(items, found):
    """線上缺的溫度，用隔壁溫度的位置幫忙找（v2.178.0，使用者 2026-12-28）：直接補進 found → {(線, 第幾筆)…} = 靠隔壁才找到的。
    先看那個溫度自己找到、但是看不出是哪一條的；沒有才在內插的位置附近用低一點的門檻找。中間缺的內插；最外面只往外推一個溫度。
    同一個溫度、電流的另一邊有看到同一條線的（v2.207.0）：照兩邊的比例換過來，比隔壁溫度內插的準，先試這個。"""
    order = sorted(range(len(items)), key=lambda a: items[a].T)
    helped, pair = set(), {}
    for ln, at in found:
        pair.setdefault(base_name(ln["name"]), {})[-1 if ln["side"] == "neg" else 1] = at

    def places(at, other, q, k):
        """這條線在第 k 筆可能在哪裡 → [(位置, 前後可以差多少)…]，準的在前。"""
        have, out = [h for h in range(len(order)) if order[h] in at], []
        both = sorted(set(at) & set(other or ()), key=lambda m: abs(items[m].T - items[k].T))[:3]
        if other and k in other and len(both) >= 2:
            x = abs(other[k]) * float(np.median([abs(at[m] / other[m]) for m in both]))
            out.append((x, 0.06 * x))
        left, right = [h for h in have if h < q], [h for h in have if h > q]
        if len(have) < 3 or not (left and right or left and q - left[-1] == 1 or right and right[0] - q == 1):
            return out
        a, b = (left[-1], right[0]) if left and right else left[-2:] if left else right[:2]
        Ta, Tb, xa, xb = items[order[a]].T, items[order[b]].T, abs(at[order[a]]), abs(at[order[b]])
        if Ta != Tb:
            x = xa + (xb - xa) * (items[k].T - Ta) / (Tb - Ta)
            if x > 0:
                out.append((x, max(0.5 * abs(xb - xa) * (1.0 if left and right else 2.0), 0.06 * x)))
        return out

    def seek(line, at, sg, k, x, tol):
        """在 x ± tol 找 → (位置, 是不是靠隔壁才看得到) 或 None。"""
        others = sorted(abs(o[k]) for ln, o in found if o is not at and k in o and (ln["side"] == line["side"]))
        inner, outer = max([o for o in others if o < x], default=0.0), min([o for o in others if o > x], default=np.inf)
        free = [a_ for a_, _h in kinks(items[k])[sg] if abs(a_ - x) <= tol and not any(abs(a_ - o) < 1e-9 * a_ for o in others)]
        if free:
            return min(free, key=lambda a_: abs(a_ - x)), False
        faint = [a_ for a_, _h in kinks(items[k], False)[sg] if abs(a_ - x) <= tol and inner < a_ < outer]
        if faint:                                            # 那個溫度勉強看得到、位置又剛好接得上
            return min(faint, key=lambda a_: abs(a_ - x)), True
        I, V = (np.asarray(v, float) for v in items[k].iv())
        ok = np.isfinite(I) & np.isfinite(V)
        got = near_kink(I[ok], V[ok], sg, x * 1e-6, min(tol, 0.5 * (x - inner), 0.5 * (outer - x)) * 1e-6, inner * 1e-6, outer * 1e-6)
        return (got[0] / 1e-6, True) if got else None
    for _round in range(len(order)):                         # 補了一個之後，隔壁的缺口就有得內插；一輪都沒有補到就停
        before = sum(len(at) for _ln, at in found)
        for line, at in found:
            sg = -1 if line["side"] == "neg" else 1
            for q, k in enumerate(order):
                if k in at:
                    continue
                got = next((g for x, tol in places(at, pair[base_name(line["name"])].get(-sg), q, k) for g in [seek(line, at, sg, k, x, tol)] if g), None)
                if got:
                    at[k] = sg * got[0]
                    if got[1]:
                        helped.add((line["name"], k))
            line["guess_uA"] = [[items[k].T, v] for k, v in sorted(at.items(), key=lambda t: items[t[0]].T)]
            line["seen"] = sorted(items[k].T for k in at)
        if sum(len(at) for _ln, at in found) == before:
            break
    return helped


def _y_at(q, x):
    """log dV/dI 曲線在 x（μA）的高度。"""
    return float(q[1][int(np.argmin(np.abs(np.asarray(q[0], float) - x)))])


def _snap(items, processed, lines, results, empty, mine):
    """自己設的線、固定下來的線（v2.177.0）：點對到旁邊真正跳起來的那一點；固定下來的線照它記的位置對，沒找到的也補。手動放的、刪掉的點不動。"""
    by, info = {it.run_id: it for it in items}, {l["name"]: l for l in lines}
    for q in processed:
        near = [sg * a for sg in (-1, 1) for a, _h in kinks(by[q["run_id"]])[sg]]
        want, lost = [], []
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
            hits = [(abs(a - x), n, r, a) for a in near if a * x > 0 and abs(a - x) <= tol]
            want += hits
            if mine and not hits and not (r and "manual" in r and abs(r["I_uA"] - x) <= tol) and any(abs(q["T"] - g[0]) < 1e-5 for g in l["guess_uA"]):
                lost.append((n, r, x))                       # 靠相鄰溫度才找到的：自己看不清楚，照固定的時候記的位置
        done, used = set(), set()
        for _d, n, r, a in sorted(want, key=lambda t: t[0]):
            if n in done or a in used:
                continue
            done.add(n)
            used.add(a)
            for group in (results[n], empty[n]):
                group[:] = [o for o in group if o is not r]
            results[n].append(dict(run_id=q["run_id"], T=q["T"], label=q["label"], I_uA=float(f"{a:.6g}"), y=_y_at((q["I"], q["log"]), a), step=float("nan"), manual=False))
        for n, r, x in lost:
            for group in (results[n], empty[n]):
                group[:] = [o for o in group if o is not r]
            results[n].append(dict(run_id=q["run_id"], T=q["T"], label=q["label"], I_uA=float(f"{x:.6g}"), y=_y_at((q["I"], q["log"]), x), step=float("nan"), manual=False, helped=True))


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
                    results[n].append(dict(run_id=q["run_id"], T=q["T"], label=q["label"], I_uA=float(v), y=_y_at((q["I"], q["log"]), v), step=float("nan"), manual=(n, q["run_id"]) in manual,
                                           helped=bool(have and have.get("helped")) and (n, q["run_id"]) not in manual, small=(have or {}).get("small", 0.0), both=(have or {}).get("both", 0)))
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
            elif q.get("helped"):
                mk, = ax.plot([q["I_uA"]], [y], "s", ms=5.5, mfc="white", mec=RED, mew=1.4, zorder=11, gid="nohover")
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
            if q.get("helped"):                              # 靠相鄰溫度找到的：外面多一個方框
                ax.plot([q["T"]], [q["I_uA"] * scale], "s", ms=10, mfc="none", mec=col, mew=1.0, zorder=10, gid="nohover")
            mk, = ax.plot([q["T"]], [q["I_uA"] * scale], "D" if q["manual"] else "o",
                          ms=7 if q["manual"] else 6, color=col, mfc="white" if hollow else col,
                          mec="black" if q["manual"] else col, mew=1.2 if q["manual"] else 1.0,
                          zorder=11, gid="nohover")
            mk.lta_drag = _drag(name, q["run_id"], "y", to_uA=lambda v, s=scale: v / s, step=data.get("dx", 0.0) * scale, also=also)
    ax.axhline(0, color="gray", lw=0.8, gid="nohover")
    ax.set_xlabel("Temperature (K)")
    ax.set_ylabel(f"I ({unit})")
    if any(q.get("helped") for pts in data["results"].values() for q in pts):
        ax.plot([], [], "s", ms=8, mfc="none", mec="0.4", label="靠相鄰溫度", gid="nohover")
    if order:
        ax.legend(fontsize=8, loc="upper left", bbox_to_anchor=(1.01, 1), borderaxespad=0)


def helped_note(data):
    """有幾個點是靠相鄰溫度找到的、能不能信（v2.178.0）；沒有 → 空白。"""
    n = sum(bool(q.get("helped")) for pts in data["results"].values() for q in pts)
    return f"～（方框）= 那個溫度雜訊大、自己看不清楚，照相鄰溫度的位置找到的，共 {n} 點：比較不準（用已知答案試過，八成差 5 % 以內），重要的溫度自己看一下" if n else ""


def report(data):
    """文字表格與匯出資料。"""
    names = [l["name"] for l in data["lines"]]
    tab = steps.table(data["results"], data["lines"], [q["run_id"] for q in data["processed"]])
    manual = data["manual"]
    helped = {(n, q["run_id"]) for n, pts in data["results"].items() for q in pts if q.get("helped")}
    out = ["轉折位置 (μA)　＊ = 手動修改" + ("　～ = 靠相鄰溫度" if helped else ""),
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
            mark = "＊" if (n, rid) in manual else "～" if (n, rid) in helped else " "
            row += (f"{v:+10.{nd}f}{mark}" if np.isfinite(v) else f"{'--':>10s}{mark}")
        out.append(row)
        wide.append([rid, q["T"]] + [keep(tab[rid][n]) if np.isfinite(tab[rid][n]) else "" for n in names])
    for n in names:
        for q in sorted(data["results"][n], key=lambda q: q["T"]):
            long_rows.append([n, q["run_id"], q["T"], keep(q["I_uA"]), round(q["y"], 5),
                              "" if not np.isfinite(q["step"]) else round(q["step"], 4),
                              "manual" if q["manual"] else "neighbour" if q.get("helped") else "auto"])
    if helped:
        out.append(helped_note(data))
    if small_note(data):
        out.append(small_note(data))
    if data["unknown"]:
        out.append(f"\n⚠ 手動轉折點裡有不存在的線名稱：{', '.join(data['unknown'])}")
    export = {"transitions": (["run_id", "T_K"] + [f"{n} (uA)" for n in names], wide),
              "transitions_long": (["line", "run_id", "T_K", "I_uA", "log10_dVdI", "step_decade", "source"],
                                   long_rows)}
    return "\n".join(out), export


@analysis("1D", "轉折點追蹤 + I vs T（log dV/dI 台階）", group="超導 × 溫度", icon="◈", order=102,
          modes=("current_bias",), needs_sc="轉折點", needs_T=True, normal_zero=current, item_defaults=defaults, store=LIN.STORE, compute=_compute_hook,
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
    from ._ic_rules import label_lines, one_way
    runs = [q["run_id"] for q in data["processed"]]
    mA = {n: {q["run_id"]: q["I_uA"] * 1e-3 for q in pts} for n, pts in data["results"].items()}
    wrong = label_lines(items, runs, {n: [v.get(r, np.nan) for r in runs] for n, v in mA.items()}) if mA else []      # 溫度可能標錯的（v2.206.0）
    wrong += one_way(items, {n: [v.get(it.run_id, np.nan) for it in items] for n, v in mA.items()}, both=False)[0] if mA else []      # 一邊切換、一邊退回（v2.207.0）
    text = "\n".join(x for x in (*wrong, text, note) if x)
    return Result(text=text, export=export, actions=actions,
                  hint="疊圖左右拖曳紅點、I vs T 上下拖曳都可修改 · 點一下再按方向鍵一格一格調（Shift 十格） · 空心點拖曳可補點 · 右鍵：刪除 / 恢復自動")
