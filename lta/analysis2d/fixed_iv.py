"""固定磁場量的 IV 疊到磁場色圖的描點上（v2.173.0，使用者 2026-12-27：先量 2D 找中心，再停在幾個磁場往上、往下走著量 IV）。

  · find：清單裡同一組接點、同一個溫度、同一個閘極，描述寫 By_-0.5mT 這樣停在一個磁場的 1D IV（不讀資料）。
  · arrived：磁場是往上還是往下走到那裡的——描述寫 from -5mT 就照它，不然看前一筆停在哪裡（同一台磁鐵，別的樣品也算）。
  · read：一條 IV 的 Ic，和描線用同一套規則（dV/dI 的峰、V 主要跳上去的地方；2D 認出來不隨磁場變的橫線以上不看），才能比。
  · compare：每一點和同一種電流、同一個走法的那條描線差多少；整組一起左右移對不對得上（= 中心差多少）。
  · farther：量完之後磁場有沒有去過更遠的地方 → 磁滯換了一圈，原來的中心不能沿用。
"""
from __future__ import annotations

import numpy as np

from ..core import measurement as M
from ..core import ridge as RD
from .next_scan import MINUS, _at, came_from, tesla

FAR = 80                 # 只看編號附近這麼多筆：清單再長也不變慢
MARK = {1: "^", -1: "v", 0: "D"}
SAY = {1: "往上走到", -1: "往下走到", 0: "不知道"}


# ---------------------------------------------------------------- 只看清單（不讀資料）
def map_axis(info):
    """這張 2D 掃的是哪個方向的磁鐵（x / y / z）；看不出來 → None。"""
    return next((M.field_axis(n) for n in [*(getattr(info, "ranges", None) or {}), *(getattr(info, "setpoints", None) or [])] if M.is_field(n, "")), None)


def parked(info, axis=None):
    """1D、停在一個磁場量的（描述寫 By_-0.5mT）→ T；不是、別的方向也有磁場 → None。"""
    from ..core.runfilter import field_settings
    if getattr(info, "is_2d", False) or getattr(info, "condition", "none") == "field":
        return None
    mine, rest = None, 0.0
    for ax, t, _v, _u in field_settings(getattr(info, "exp_name", "")):
        if axis is None or ax in ("", axis):
            mine = t if mine is None else mine
        else:
            rest = max(rest, abs(t))
    return None if rest > 0 else mine


def visited(info, axis=None):
    """這一筆走過的磁場 → (最後停在哪裡, 走到最遠的那一頭)（T）；沒有動磁場 → None；掃了磁場但範圍還沒讀 → (None, None)。"""
    for name, r in (getattr(info, "ranges", None) or {}).items():
        if M.is_field(name, "") and (axis is None or M.field_axis(name) in (None, axis)):
            far = max((float(r[0]), float(r[1]), came_from(info) or 0.0), key=abs)
            return (float(r[2][-1]) if len(r) > 2 and r[2] else None), far
    if getattr(info, "condition", "none") == "field":
        return (None, None) if getattr(info, "ranges", None) is None else None
    t = parked(info, axis)
    return None if t is None else (t, max((t, came_from(info) or 0.0), key=abs))


def arrived(info, runs, axis=None):
    """走到這個磁場之前在哪裡 → (1 往上走到 / −1 往下 / 0 不知道, 從哪裡 T 或 None, 是描述寫的嗎)。"""
    here = parked(info, axis)
    if here is None:
        return 0, None, False
    was, said = came_from(info), True
    if was is None:
        said = False
        for r in sorted((r for r in runs if 0 < info.run_id - r.run_id <= FAR), key=lambda r: -r.run_id):
            got = visited(r, axis)
            if got is None:
                continue
            if got[0] is None:
                break                                                     # 掃過磁場，但不知道停在哪裡：不猜
            if abs(got[0] - here) > max(5e-3 * max(abs(got[0]), abs(here)), 1e-6):
                was = got[0]
                break
    return (0, None, False) if was is None else (1 if here > was else -1, was, said)


def same_place(a, b):
    """同一組接點、同一個溫度、同一個閘極。"""
    from ..core.devices import wiring
    from ._common import near_T
    from .ic_trace import gates
    return wiring(a.exp_name)[1] == wiring(b.exp_name)[1] and near_T(a.T_K, b.T_K) and gates(a) == gates(b)


def find(infos, runs, most=60):
    """選的是磁場 × 電流的 2D → 同樣條件、停在固定磁場量的 IV [RunInfo…]（照編號）；沒有 → []。"""
    maps = [i for i in infos if getattr(i, "is_2d", False) and getattr(i, "condition", "") == "field" and getattr(i, "mode", "") == "current_bias"]
    if not maps:
        return []
    axis = map_axis(maps[0])
    out = [r for r in runs if getattr(r, "mode", "") == "current_bias" and parked(r, axis) is not None
           and any(abs(r.run_id - i.run_id) <= FAR and same_place(i, r) for i in maps)]
    return sorted(out, key=lambda r: r.run_id)[-most:]


def maps_of(info, runs):
    """停在固定磁場的 IV → 同樣條件、最近量的那一組 2D（正負、往上往下掃，最多四張）的 run 編號；沒有 → ()。"""
    from .next_scan import same_setup
    axis = next((a for a, *_ in _settings(info) if a), None)
    near = [r for r in runs if r.is_2d and r.condition == "field" and getattr(r, "mode", "") == "current_bias" and abs(r.run_id - info.run_id) <= FAR
            and (axis is None or map_axis(r) in (None, axis)) and same_place(info, r)]
    if not near:
        return ()
    best = ()
    for top in sorted(near, key=lambda r: (r.run_id > info.run_id, abs(r.run_id - info.run_id))):      # 先看這條 IV 之前量的；正、負都有的那一組才算得出中心
        got = {}
        for r, side, up in same_setup(top, near):                         # 照編號：後量的蓋掉先量的
            if r.run_id <= info.run_id or (side, up) not in got:
                got[side, up] = r.run_id
        ids = tuple(sorted(set(got.values()))) or (top.run_id,)
        if {s for s, _up in got} & {0} or {s for s, _up in got} >= {1, -1}:
            return ids
        best = best or ids
    return best


def _settings(info):
    from ..core.runfilter import field_settings
    return field_settings(getattr(info, "exp_name", ""))


def farther(maps, runs, upto=None):
    """這幾張 2D 量完之後（到 upto 那一筆之前），磁場去過比它們更遠的地方 → (第一筆的編號, 最遠到哪裡 T, 它們自己最遠 T)；沒有 → None。
    只算同一個方向的磁鐵，別的樣品也算（同一台磁鐵）。"""
    maps = [i for i in maps if getattr(i, "is_2d", False) and getattr(i, "condition", "") == "field"]
    seen = [q for q in (visited(i, map_axis(i)) for i in maps) if q and q[1] is not None]
    if not seen:
        return None
    axis, last, top = map_axis(maps[0]), max(i.run_id for i in maps), max(abs(q[1]) for q in seen)
    first = big = None
    for r in sorted((r for r in runs if last < r.run_id and (upto is None or r.run_id <= upto)), key=lambda r: r.run_id):
        got = visited(r, axis)
        if got and got[1] is not None and abs(got[1]) > 1.05 * top:
            first = r.run_id if first is None else first
            big = got[1] if big is None or abs(got[1]) > abs(big) else big
    return None if first is None else (first, big, top)


def farther_line(got):
    """farther() → 一行提醒。"""
    run, big, top = got
    return (f"⚠ 這組量完之後，磁場到過 {tesla(big, big, True)}（run {run}），比這組掃過的 ±{tesla(top, top)} 遠：磁滯換了一圈，"
            "這裡的中心不能拿去設現在的磁場。照現在的走法重新量一對正、負（往同一邊掃），再算一次")


def stale_line(infos, runs):
    """選的是停在固定磁場的 IV：找中心的那組 2D 量完之後、這幾條 IV 之前，磁場去過更遠的地方 → 一行提醒；沒有 → []。"""
    at = [i for i in infos if parked(i) is not None and getattr(i, "mode", "") == "current_bias"]
    if not at:
        return []
    last = max(at, key=lambda i: i.run_id)
    ids = set(maps_of(last, runs))
    maps = [r for r in runs if r.run_id in ids and r.run_id < last.run_id]
    got = farther(maps, runs, last.run_id) if maps else None
    if not got:
        return []
    run, big, top = got
    return [f"⚠ 這幾條 IV 的磁場如果是照 run {'、'.join(str(r.run_id) for r in maps)} 的中心設的：run {run} 磁場到過 {tesla(big, big, True)}，比那組掃過的 ±{tesla(top, top)} 遠，"
            "磁滯換了一圈，中心已經不一樣了。照現在的走法重新量一對正、負，再算一次中心"]


# ---------------------------------------------------------------- 讀一條 IV 的 Ic
def one_row(g, V, lock, line, bands=(), Rs=0.0, lo=None, hi=None, k=6.0, first=False, need=2.5, mid_on=False):
    """一條 IV（|I| 由小到大、翻成正的）→ (dV/dI 的峰, V 主要跳上去之前)（A；找不到 = NaN）。和 2D 描線同一套規則：
    line = 2D 上描的那條（用它的中位數決定要看哪一段）、bands = 2D 認出來不隨磁場變的橫線。"""
    from .ic_trace import _find, _slope
    g, V = np.asarray(g, float), np.asarray(V, float)
    span, mid = float(g[-1] - g[0]), float(np.nanmedian(line)) if np.isfinite(line).any() else 0.0
    wall = min((a for a, b in bands if b > mid), default=np.inf) - 0.01 * span
    top = min(wall, np.inf if hi is None else hi)
    W = (V - (0.0 if lock else Rs) * g)[None]
    f = max(1, int(round(len(g) / 220)))
    D, gm = _slope(g, W, lock)
    A, ga = (D, gm) if f == 1 else _slope(RD.bins(g, f), RD.bins(W, f), lock)
    score = RD.peaks_score(np.abs(A))[0]
    ok = (ga <= top) & (ga >= (lo or 0.0))
    for a, b in bands:
        ok &= (ga < a - 0.01 * span) | (ga > b + 0.01 * span)
    score = np.where(ok, score, 0.0)
    d = np.nan
    if score.size and score.max() >= need:
        d = float(ga[int(np.argmax(score))])
        if f > 1:
            j = np.flatnonzero(np.abs(gm - d) <= 0.5 * float(np.median(np.diff(ga))) * (1.0 if lock else 2.0))
            d = float(gm[j[int(np.nanargmax(np.abs(D[0, j])))]])
    s = dict(g=g, V=W)
    r = _find(s, D, gm, lock, False, lo, top if np.isfinite(top) else None, 2.0, k, first)
    v = float(r["v"][0] + (r["mid"][0] if mid_on else 0.0))                  # 和 2D 描線讀在同一個地方
    return d, v


def read(it, refs, p, fs):
    """一條 IV → [dict(side, d, v, step)]；只用從 0 往外掃的那一段（往回掃的是回復電流，不能比）。refs：{電流方向: 2D 描好的那一份}。"""
    from ..analysis1d._common import pre_order
    from ..analysis1d.mirror import halves
    from ._common import _cached, _fingerprint, to_float
    from .ic_trace import _FOUND, AT, ONSET
    c = it.curve()
    lock = pre_order(c.y) == 1
    lo, hi = (None if x is None else abs(x) * fs for x in (to_float(p.get("tr_lo")), to_float(p.get("tr_hi"))))
    k, first, out = float(p.get("tr_k") or 6.0), p.get("tr_on", ONSET[0]) == ONSET[1], []
    mid_on = p.get("tr_at") == AT[1]
    for q in halves(c.x.values, c.y.values):
        ref = refs.get(q["side"])
        if not q["out"] or ref is None or any(w["side"] == q["side"] for w in out) or len(q["x"]) < 12:
            continue
        by = ref.get("i0", 0.0)                                              # 描線扣掉了電流零點（v2.206.0）：IV 還是量的時候設定的，讀完一樣移
        line, bands = (ref["d"] if np.isfinite(ref["d"]).any() else ref["v"]) - by, [(a - by, b - by) for a, b in ref["bands"]]
        y = q["y"] if lock else q["y"] * q["side"]
        key = ("iv", _fingerprint(q["x"], y), lock, lo, hi, k, first, mid_on, tuple(bands), ref["Rs"], float(np.nanmedian(line)) if np.isfinite(line).any() else 0.0)
        d, v = _cached(key, lambda: one_row(q["x"], y, lock, line, bands, ref["Rs"], lo, hi, k, first, mid_on=mid_on), _FOUND, 300)
        out.append(dict(side=q["side"], d=d + by, v=v + by, step=float(np.median(np.diff(q["x"])))))
    return out


# ---------------------------------------------------------------- 和描線比
def lines_of(parts, near, swept):
    """2D 描好的每一份 → {(電流方向, 掃的方向 1 / −1 / 0): 那一份}；同一種有好幾張：用 run 最近的。"""
    out = {}
    for q in parts:
        up = swept(q)
        key = (q["side"], 0 if up is None else 1 if up else -1)
        if key not in out or abs(q["run"] - near) < abs(out[key]["run"] - near):
            out[key] = q
    return out


def gather(infos, book, items, parts, p, fs, axis):
    """讀好的每一點 → [dict(run, B（T）, way, was, said, side, d, v, step, T)…]。"""
    from ._common import near_T
    from .ic_trace import gates, swept_up
    pts = []
    for info in infos:
        mine = [q for q in parts if near_T(q["it"].T, info.T_K) and gates(q["it"].info) == gates(info)]
        way, was, said = arrived(info, book.runs, axis)
        ways = lines_of(mine, info.run_id, swept_up)
        refs = {s: next((ways[s, w] for w in (way, 1, -1, 0) if (s, w) in ways), None) for s in (1, -1)}
        if not any(refs.values()):
            continue
        for r in read(book.item(info.run_id, items[0]), refs, p, fs):
            pts.append(dict(r, run=info.run_id, B=parked(info, axis), way=way, was=was, said=said, ways={w: q for (s, w), q in ways.items() if s == r["side"]}, T=info.T_K))
    return pts


def merge(pts, kind):
    """同一個磁場、同一種電流、同一個走法量了好幾次 → 一點：平均、最小、最大。"""
    out = {}
    for q in pts:
        out.setdefault((round(q["B"], 9), q["side"], q["way"], q["T"] and float(f"{q['T']:.2g}")), []).append(q)
    got = []
    for qs in out.values():
        y = np.array([q[kind] for q in qs], float)
        ok = np.isfinite(y)
        got.append(dict(qs[0], runs=[q["run"] for q in qs], y=float(y[ok].mean()) if ok.any() else np.nan, lo=float(y[ok].min()) if ok.any() else np.nan,
                        hi=float(y[ok].max()) if ok.any() else np.nan, n=int(ok.sum())))
    return sorted(got, key=lambda q: (q["T"] or 0, q["B"], q["way"], -q["side"], q["run"]))


def expect(q, way, kind, shift=0.0):
    """那條描線在這個磁場的 Ic 和容許差多少；沒有那條、超出範圍 → (NaN, NaN)。shift：IV 的磁場要減掉多少才對到描線（T）。"""
    ref = q["ways"].get(way)
    if ref is None:
        return np.nan, np.nan
    B = ref["B"] + ref.get("zero", 0.0)
    y = _at(B, ref[kind], q["B"] - shift)
    if not np.isfinite(y):
        return np.nan, np.nan
    db = float(np.median(np.abs(np.diff(B))))
    side = [_at(B, ref[kind], q["B"] - shift + s) for s in (-db, db)]        # 斜的地方差一個磁場點就差很多：容許跟著放寬
    slope = np.nanmax([abs(z - y) for z in side if np.isfinite(z)] or [0.0])
    return y, max(3.0 * q["step"], 3.0 * float(np.median(np.diff(ref["g"]))), 0.04 * y, slope)


def own_way(q):
    """這一點該和哪個方向的描線比：走法一樣的；不知道走法、或描線看不出方向 → 只有一條就那條。走法知道、但沒有選那個方向的 2D → None（不能比）。"""
    if q["way"] in q["ways"]:
        return q["way"]
    if 0 in q["ways"]:
        return 0
    return next(iter(q["ways"])) if len(q["ways"]) == 1 and not q["way"] else None


def judge(q, kind):
    """→ dict(want = 描線的值, d = 差, ok = 對得上嗎, other = 比較像另一個方向的那條嗎)；沒有得比 → None。"""
    if not np.isfinite(q["y"]):
        return None
    way = own_way(q)
    if way is None and q["way"]:
        return None                                                        # 往下走到的，選的 2D 只有往上掃：磁滯不一樣，不比
    if way is None:                                                        # 兩個方向都有、不知道怎麼走到的：看比較像哪一條
        way = min((w for w in q["ways"] if np.isfinite(expect(q, w, kind)[0])), key=lambda w: abs(expect(q, w, kind)[0] - q["y"]), default=None)
    want, tol = expect(q, way, kind) if way is not None else (np.nan, np.nan)
    if not np.isfinite(want):
        return None
    d = q["y"] - want
    alt = [(w, *expect(q, w, kind)) for w in q["ways"] if w != way]
    like = next((w for w, y, t in alt if np.isfinite(y) and abs(q["y"] - y) <= t), None) if abs(d) > tol else None
    return dict(way=way, want=want, tol=tol, d=d, ok=abs(d) <= tol, other=like)


def best_shift(pts, kind):
    """整組 IV 一起左右移多少（T）最對得上描線 → dict(s, err, med = 移完還差多少, med0 = 不移差多少, tol, ok)；點太少 → None。"""
    use = [q for q in pts if np.isfinite(q["y"]) and own_way(q) is not None and np.isfinite(expect(q, own_way(q), kind)[0])]
    if len(use) < 4 or len({q["B"] for q in use}) < 2:
        return None
    ref = use[0]["ways"][own_way(use[0])]
    B = ref["B"]
    step, span = float(np.median(np.abs(np.diff(B)))), float(np.ptp(B))
    s = np.arange(-0.3 * span, 0.3 * span + step / 8, step / 4)
    d, t = np.full((len(s), len(use)), np.nan), np.full((len(s), len(use)), np.nan)
    for i, x in enumerate(s):
        for j, q in enumerate(use):
            y, tol = expect(q, own_way(q), kind, x)
            d[i, j], t[i, j] = abs(q["y"] - y), tol
    cost = np.where(np.isfinite(d), np.minimum(d / t, 6.0), 6.0)             # 移到描線外面的點算最差：不能靠「移到沒有得比」變好
    zero = int(np.argmin(np.abs(s)))

    def where(c):
        m = c.mean(axis=1)
        low = np.flatnonzero(m <= m.min() + 1e-9)
        return int(low[np.argmin(np.abs(low - zero))])                      # 平的地方：移最少的
    i = where(cost)
    left = np.array([s[where(np.delete(cost, [j for j, q in enumerate(use) if q["B"] == b], axis=1))] for b in sorted({q["B"] for q in use})])
    n = len(left)
    err = max(float(np.sqrt((n - 1) / n * np.sum((left - left.mean()) ** 2))), 0.5 * step)
    return dict(s=float(s[i]), err=err, med=float(np.nanmedian(d[i])), med0=float(np.nanmedian(d[zero])), tol=float(np.nanmedian(t[i])),
                ok=float(np.mean(cost[i] <= 1.0)), ok0=float(np.mean(cost[zero] <= 1.0)), n=len(use))


def pct(q, j):
    return f"{100 * j['d'] / j['want']:+.0f} %".replace("-", MINUS)


def report(pts, kind, ss, fs, bu, unit, mids=None):
    """→ (摘要的一行, 下面自己一段的幾行字, CSV)。pts：merge 過的。"""
    from ..core.devices import pins_text
    from .ic_trace import WAY, pm, text_table
    num = lambda x: f"{x / ss:+.4g}".replace("-", MINUS) if x else "0"      # noqa: E731
    amp = lambda y: f"{y / fs:.4g}" if np.isfinite(y) else "找不到"      # noqa: E731
    gap = lambda y: f"{y / fs:.2g} {unit}" if y > 0.5 * min(q["step"] for q in pts) else "不到一個電流點"      # noqa: E731
    got = [(q, judge(q, kind)) for q in pts]
    seen = [j for _q, j in got if j]
    fit = sum(j["ok"] for j in seen)
    worst = max(((q, j) for q, j in got if j and not j["ok"]), key=lambda t: abs(t[1]["d"] / t[1]["want"]), default=None)
    n = len({r for q in pts for r in q["runs"]})
    head = f"固定磁場的 IV（{n} 條）：{len(seen)} 點裡 {fit} 點和描線對得上" + (
        f"；差最多的是 {num(worst[0]['B'])} {bu} 的 {'Ic⁺' if worst[0]['side'] > 0 else '|Ic⁻|'}，{amp(worst[0]['y'])} {unit}，描線是 {amp(worst[1]['want'])}（{pct(*worst)}）" if worst else "")
    if not seen:
        head = f"固定磁場的 IV（{n} 條）：沒有一點可以和描線比（磁場在描線外面，或那條 IV 找不到跳變）"
    rows, by = [], {}
    for q, j in got:
        by.setdefault((q["T"] and float(f"{q['T']:.2g}"), q["B"], q["way"]), {})[q["side"]] = (q, j)
    many_T = len({k[0] for k in by}) > 1
    for (T, B, way), two in sorted(by.items(), key=lambda t: (t[0][0] or 0, t[0][1], t[0][2])):
        runs = sorted({r for q, _j in two.values() for r in q["runs"]})
        cell, say = [], []
        for side in (1, -1):
            q, j = two.get(side, (None, None))
            half = (q["hi"] - q["lo"]) / 2 / fs if q else 0.0
            cell += [" ± ".join(pm(q["y"] / fs, half)[:2]) if q and q["n"] > 1 and half > 0 else amp(q["y"]) if q else "—", amp(j["want"]) if j else "—"]
            if j:
                nm = "Ic⁺" if side > 0 else "|Ic⁻|"
                say.append(f"{nm} 對得上" if j["ok"] else f"{nm} 比較像{WAY[j['other']]}的" if j["other"] else f"{nm} {pct(q, j)}")
        rows.append(([f"{T:g} K"] if many_T else []) + [num(B), SAY[way], pins_text(runs), *cell, "都對得上" if say and all(t.endswith("對得上") for t in say) else "、".join(say) or "—"])
    table = text_table([(["溫度"] if many_T else []) + [f"磁場（{bu}）", "走法", "run", f"Ic⁺（{unit}）", "描線", f"|Ic⁻|（{unit}）", "描線", "結果"]] + rows)
    lines = ["固定磁場的 IV 和描線比（照" + (" dV/dI 的峰" if kind == "d" else "原始的 V") + "）："] + ["  " + t for t in table]
    guess = sorted({q["run"] for q in pts if q["way"] and not q["said"]})
    lost = sorted({q["run"] for q in pts if not q["way"]})
    for w in (1, -1):
        no = sorted({r for q in pts if q["way"] == w and own_way(q) is None for r in q["runs"]})
        if no:
            lines.append(f"  run {pins_text(no)} 是{SAY[w]}的，選的 2D 沒有{WAY[w]}的：磁滯不一樣，不能比。把{WAY[w]}的那一張也選起來")
    if guess:
        lines.append("  走法是看前一筆磁場停在哪裡推的；描述裡寫 from -5mT 就照你寫的")
    if lost:
        lines.append(f"  run {pins_text(lost)} 不知道磁場怎麼走到的：描述裡寫 from -5mT 才分得出往上、往下")
    sh = best_shift(pts, kind) if len({q["T"] and float(f"{q['T']:.2g}") for q in pts}) == 1 else None
    if sh and sh["ok0"] >= 0.8:
        lines.append(f"→ 整組和描線一致（差的中位數 {gap(sh['med0'])}）：描線的中心可以直接用")
    elif sh and sh["ok"] >= 0.8 and abs(sh["s"]) > sh["err"]:
        x, e, _dec = pm(sh["s"] / ss, sh["err"] / ss)
        lines.append(f"→ 整組磁場一起移 {x} ± {e} {bu} 就對得上（差的中位數 {gap(sh['med0'])} → {gap(sh['med'])}）：固定磁場量的時候，中心比描線的多 {x} {bu}")
        for w, c in (mids or {}).items():
            lines.append(f"  {WAY[w]}的中心 {pm(c, sh['err'] / ss)[0]} → {pm(c + sh['s'] / ss, sh['err'] / ss)[0]} {bu}")
    elif sh:
        low = sum(q["y"] < j["want"] for q, j in got if j and not j["ok"])
        bad = len(seen) - fit
        lines.append(f"→ 整組一起左右移也對不上（最多 {sh['ok'] * sh['n']:.0f} / {sh['n']} 點）：不是磁場差一個固定值而已" + (
            "。對不上的都比描線小：先重複量幾次，看是不是每次跳的地方不一樣" if bad >= 2 and low == bad else "。先在同一個磁場重複量 3 條，看 Ic 一不一樣"))
    csv = [[" ".join(map(str, q["runs"])), "+" if q["side"] > 0 else "-", q["B"], {1: "up", -1: "down", 0: ""}[q["way"]], q["was"] if q["was"] is not None else "", q["y"], q["lo"], q["hi"], q["n"],
            j["want"] if j else "", {1: "up", -1: "down", 0: ""}[j["way"]] if j else "", (int(j["ok"]) if j else "")] for q, j in got]
    return head, lines, (["run_id", "side", "B set (T)", "arrived", "B before (T)", "Ic (A)", "Ic min (A)", "Ic max (A)", "n", "Ic on map (A)", "map swept", "agrees"], csv)


def draw(ax, pts, kind, ss, fs, zero_of, color_of, many=False):
    """疊在描線上：▲ 往上走到、▼ 往下走到、◆ 不知道；重複量的畫平均，直線是最小到最大；對不上的外面多一圈紅的。
    many：一組一個顏色，正、負同色 → I < 0 的畫空心。"""
    for q in pts:
        if not np.isfinite(q["y"]):
            continue
        x, col = (q["B"] - zero_of(q)) / ss, color_of(q)
        j = judge(q, kind)
        if q["n"] > 1:
            ax.plot([x, x], [q["lo"] / fs, q["hi"] / fs], "-", color=col, lw=1.6, solid_capstyle="butt", zorder=10, gid="nohover")
        if j and not j["ok"]:
            ax.plot([x], [q["y"] / fs], "o", ms=13, mfc="none", mec="#ef4444", mew=1.3, zorder=10, gid="nohover")
        hollow = many and q["side"] < 0
        ax.plot([x], [q["y"] / fs], MARK[q["way"]], ms=8, mfc="white" if hollow else col, mec=col if hollow else "white", mew=1.4 if hollow else 1.0, zorder=11, gid="nohover")
    ways = {q["way"] for q in pts}
    say = "固定磁場的 IV：" + "、".join(t for w, t in ((1, "▲ 往上走到"), (-1, "▼ 往下走到"), (0, "◆ 不知道")) if w in ways) + ("；空心 I < 0" if many else "") + "；紅圈 = 和描線對不上"
    ax.annotate(say, (0.5, 0), xycoords="axes fraction", xytext=(0, 4), textcoords="offset points", fontsize=6.5, color="0.35", ha="center", va="bottom", gid="nohover")
