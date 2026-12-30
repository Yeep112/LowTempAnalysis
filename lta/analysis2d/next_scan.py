"""量測建議（v2.172.0，使用者 2026-12-27「在軟體中增加量測建議 下面附註列可以用 你思考一下怎麼整理」）。

放在文字結果下面自己一段，兩部分：
- 這組條件還缺哪幾張（missing）：只看清單記得的（掃描範圍、描述），不讀資料，所以每一頁都可以有。
- 固定磁場量 IV 時磁場要設多少、怎麼用幾條 IV 校正中心（fixed_field）：要有描出來的 Ic，由「描出隨磁場變的 Ic」那一頁給。
"""
from __future__ import annotations

import re
from functools import lru_cache

import numpy as np

from ..core.legs import step_of

TITLE = "量測建議"
MINUS = "−"


@lru_cache(4096)
def _from(name):
    m = re.search(r"\bfrom\s*([+\-−]?\s*\d+(?:\.\d+)?)\s*(m?)T\b", str(name or ""), re.I)
    return float(m.group(1).replace("−", "-").replace(" ", "")) * (1e-3 if m.group(2) else 1.0) if m else None


def came_from(info):
    """描述裡寫的「磁場從哪裡過來」（from 8mT、from -8mT）→ T；沒寫 → None。磁滯看的是走過哪裡，不只是往哪邊掃。"""
    return _from(getattr(info, "exp_name", ""))


def tesla(v, top=None, sign=False):
    """0.005 → 「5 mT」；0.5 T 以上寫 T。"""
    k, u = (1.0, "T") if abs(top if top is not None else v) >= 0.5 else (1e3, "mT")
    return f"{v * k:{'+' if sign else ''}.4g} {u}".replace("-", MINUS)


def same_setup(info, runs, far=40):
    """和這一張一樣條件的 2D（同一組接點、溫度、閘極、最大電流、磁場範圍）→ [(run 的資訊, 電流方向 1/−1/0 = 兩邊, 磁場往上掃 True/False)]，照編號。"""
    from .ic_trace import _scan, gates, scan_up
    from ._common import near_T
    from ..core.devices import wiring
    me = _scan(info)
    if me is None:
        return []
    span, pins, mine, out = max(me[3] - me[2], 1e-12), wiring(info.exp_name)[1], gates(info), []
    for r in runs:
        if not r.is_2d or r.condition != info.condition or abs(r.run_id - info.run_id) > far or not near_T(r.T_K, info.T_K) or gates(r) != mine:
            continue
        got, up = _scan(r), scan_up(r)
        if got and up is not None and abs(got[1] - me[1]) <= 0.1 * me[1] and abs(got[2] - me[2]) <= 0.1 * span and abs(got[3] - me[3]) <= 0.1 * span \
                and wiring(r.exp_name)[1] == pins:
            out.append((r, got[0], up))
    return sorted(out, key=lambda q: q[0].run_id)


def _took(sec):
    m = int(round(float(sec or 0) / 60.0))
    return "" if m < 2 else f"{m} 分鐘" if m < 90 else f"{m // 60} 小時 {m % 60} 分"


def missing(infos, runs):
    """選的是磁場 × 電流的 2D：同樣條件的四種（正、負電流 × 往上、往下掃）量了哪些、缺哪些 → 幾行字；用不到 → []。"""
    from .ic_trace import _scan, text_table
    info = next((i for i in infos if getattr(i, "is_2d", False) and getattr(i, "condition", "") == "field"), None)
    if info is None or getattr(info, "mode", "") != "current_bias":
        return []
    got = same_setup(info, runs)
    if not got:
        return []
    _side, top, lo, hi = _scan(info)
    big = max(abs(lo), abs(hi))
    ends = lambda up: f"{tesla(lo if up else hi, big, True).rsplit(' ', 1)[0]} → {tesla(hi if up else lo, big, True)}"      # noqa: E731

    def cell(side, up):
        who = [r for r, s, u in got if u is up and s in (side, 0)]
        return "、".join(f"{r.run_id}" + (f"（從 {tesla(came_from(r), big, True)}）" if came_from(r) is not None else "") for r in who) or "缺"
    table = {(s, u): cell(s, u) for s in (1, -1) for u in (True, False)}
    near = lambda s, u: next((r.run_id for r, k, w in reversed(got) if w is u and k in (s, 0)), None)      # noqa: E731
    lines = ["同樣條件量過的（run）："] + ["  " + t for t in text_table(
        [["", f"往上掃 {ends(True)}", f"往下掃 {ends(False)}"]] + [[f"I {'>' if s > 0 else '<'} 0", table[s, True], table[s, False]] for s in (1, -1)])]
    lack = [k for k, v in table.items() if v == "缺"]
    last = got[-1][0]
    if not lack:
        lines.append("→ 四種都有：一起選起來，「描出隨磁場變的 Ic」會把往上、往下掃的中心分開寫")
    elif len(lack) < 4:
        lack.sort(key=lambda k: table[-k[0], k[1]] == "缺")                    # 補了馬上湊成一對的先
        first = lack[0]
        say = lambda k: f"I {'>' if k[0] > 0 else '<'} 0、{ends(k[1])}"      # noqa: E731
        t = _took(getattr(last, "duration_s", 0))
        mate = near(-first[0], first[1])
        lines.append(f"→ 先補 {say(first)}" + (f"，和 run {mate} 配成一對，才算得出{'往上' if first[1] else '往下'}掃的中心" if mate is not None else "")
                     + (f"（照 run {last.run_id} 約 {t}）" if t else ""))
        if len(lack) > 1:
            lines.append("  再來：" + "；".join(say(k) for k in lack[1:]))
    seen = {came_from(r) for r, _s, _u in got}
    if len(seen) > 1 or lack:
        lines.append("→ 一對的兩張磁場要走一樣的路（從同一個磁場過來、往同一邊掃，中間不要去更大的磁場）：磁滯會讓中心差好幾個磁場點")
    return lines


def moved_on(infos, runs, text=""):
    """磁場後來去過更遠的地方：這裡算的中心（或這幾條 IV 用的中心）不能沿用 → 一行提醒（v2.173.0）；文字結果已經寫了就不重複。"""
    from . import fixed_iv as FI
    if "磁滯換了一圈" in text:
        return []
    maps = [i for i in infos if getattr(i, "is_2d", False) and getattr(i, "condition", "") == "field" and getattr(i, "mode", "") == "current_bias"]
    if not maps:
        return FI.stale_line(infos, runs)
    got = FI.farther(maps, runs)
    return [FI.farther_line(got)] if got else []


def _nice(x):
    e = 10.0 ** np.floor(np.log10(x))
    return float(max(m * e for m in (1, 2, 5) if m * e <= x * 1.0001))


def _at(B, y, x, w=None):
    """線在 x 的高度；旁邊沒有描到 → NaN。w：用 ±w 裡面的點擬合直線 → (高度, 斜率)。"""
    ok = np.isfinite(y)
    if w is not None:
        s = ok & (np.abs(B - x) <= w)
        if s.sum() < 4 or B[s].min() > x or B[s].max() < x:
            return np.nan, np.nan
        k, c = np.polyfit(B[s] - x, y[s], 1)
        return (float(c), float(k)) if np.std(y[s] - np.polyval([k, c], B[s] - x)) < 0.12 * abs(c) else (np.nan, np.nan)
    if ok.sum() < 2 or not B[ok].min() <= x <= B[ok].max():
        return np.nan
    j = int(np.argmin(np.abs(B[ok] - x)))
    return float(np.interp(x, B[ok], y[ok])) if abs(B[ok][j] - x) <= 2.5 * float(np.median(np.abs(np.diff(B)))) else np.nan


def fixed_field(mids, pair, kind, ss, fs, bu, unit):
    """固定磁場量 IV：樣品真正的磁場 b → 磁場要設多少（往上、往下走到各一個），和預期的 Ic；最後是用 4 條 IV 校正中心的方法。
    mids：{1 往上 / −1 往下: 中心（畫面的單位）}；pair：（正, 負）描好的兩張（磁場是記錄的值），用 pair_way 那個方向的中心。→ 幾行字。"""
    from .ic_trace import WAY, group_way, text_table
    if not mids or None in pair:
        return []
    a, b = pair
    zero = a.get("zero", 0.0)
    Ba, Bb = (a["B"] + zero) / ss, (b["B"] + b.get("zero", 0.0)) / ss
    way = group_way(pair) or next(iter(mids))
    c0 = mids.get(way, next(iter(mids.values())))
    half = min(max(abs(Ba).max(), abs(Bb).max()) - max(abs(c) for c in mids.values()), 1e9)
    if not half > 0:
        return []
    s = _nice(half / 4.0)
    dec = max(0, int(-np.floor(np.log10((step_of(Ba) or 1.0) * 1.0001))))      # 小數位數照量的時候的磁場間距
    num = lambda x: f"{x:+.{dec}f}".replace("-", MINUS)      # noqa: E731
    ic = lambda y: "描不到" if not np.isfinite(y) else f"{y / fs:.3g}"      # noqa: E731
    ways = [w for w in (1, -1) if w in mids]
    # 走法寫清楚：往上掃的中心只適用「從下面走上來」
    edge = max(abs(Ba).max(), abs(Bb).max())
    head = [f"真正的磁場（{bu}）"] + [f"從 {num(-w * edge)} {WAY[w][:2]}走到" for w in ways] + [f"Ic⁺（{unit}）", f"|Ic⁻|（{unit}）"]
    rows = []
    for t in (0.0, s, -s, 2 * s, -2 * s):
        rows.append(["0" if t == 0 else f"{t:+g}".replace("-", MINUS)] + [num(mids[w] + t) for w in ways] + [ic(_at(Ba, a[kind], c0 + t)), ic(_at(Bb, b[kind], c0 + t))])
    out = ["固定磁場量 IV：磁場設這裡（Ic 是從這兩張讀的預期值）"] + ["  " + x for x in text_table([head] + rows)]
    out.append("→ 每個磁場都從同一邊走到就停，不要超過再退回來（退回來就換成另一種磁滯）；電流掃一圈 0 → +I → 0 → −I → 0，切換、回捕、正負一次都有")
    out.append("→ 每到一個磁場，同樣的 IV 先重複 3 條看 Ic 一不一樣：切換電流本來就會跳，磁場剛變完、電極裡的磁通也可能還在動；差很多就不能只看一條")
    best = None
    for t in (s, -s, 2 * s, -2 * s):                                           # 中心差一點，Ic⁺(+t) 和 |Ic⁻|(−t) 就往反方向變：找斜率最大的那個磁場
        (y1, k1), (y2, k2) = _at(Ba, a[kind], c0 + t, 0.6 * s), _at(Bb, b[kind], c0 - t, 0.6 * s)
        if np.isfinite([y1, k1, y2, k2]).all() and k1 * k2 < 0 and 0.4 < abs(k1 / k2) < 2.5 and (best is None or abs(k1 - k2) > 1.3 * abs(best[1])):
            best = t, k1 - k2
    if best is not None and abs(best[1]) * 0.1 * s > 0.01 * np.nanmax(a[kind]):
        t, k = best[0], best[1] / fs
        p, m = (f"{x:+g}".replace("-", MINUS) for x in (t, -t))
        more = "加" if k < 0 else "減"
        out.append(f"→ 校正中心只要 IV：量「{p}」的 Ic⁺ 和「{m}」的 |Ic⁻|，中心對的話一樣大。Ic⁺ 比較大 → 中心要{more}（差多少 {unit} ÷ {abs(k):.3g}）{bu}；比較小就反過來")
    return out
