"""描出隨磁場變的 Ic，正、負電流疊在一起（v2.165.0，使用者 2026-12-27）。

「把隨著磁場會變化的 Ic 描出來，像是 1D 那樣，都畫成正的電流疊在一起……你可以畫兩種：依照原始數據描，還有根據微分後的描」

  · 照 dV/dI 的峰：整張圖一起挑一條連續的亮線（core/ridge.py）。不隨磁場變的橫線（引線、接點自己的轉變）通常比要看的還亮，先認出來拿掉。
  · 照原始的 V：每個磁場從 I = 0 往外，V 剛離開零電壓的那一點（不微分）。跳得很小、慢慢抬起來的地方亮線看不到，這個還描得到。
兩種都不平滑、不外插；訊號弱到和雜訊分不開就停。描錯的點可以在圖上拖、排除（和「描出 Ic 邊界」同一套操作）。
"""
from __future__ import annotations

import re

import numpy as np

from ..core import measurement as M
from ..core import beside as BS
from ..core import onescan as OS
from ..core import bulkline as BL
from ..core import evenout as EO
from ..core import hues as HU
from ..core import fridgelog as FL
from ..core import gapless as GL
from ..core import ridge as RD
from ..core import junction as JN
from ..core import limits as LM
from ..core import oneway as OW
from ..core import rounds as RN
from ..core import smallstep as SS
from ..core import stylekey as SK
from ..core.legs import step_of
from ..core.registry import Drag, P, Result, analysis, sharp
from . import _at_field as AF
from . import _average as AV
from . import _izero as I0
from . import _jumps as J
from . import _merge as MG
from . import _reading as RE
from . import _small as SM
from ..analysis1d._common import crossed
from ._common import cmap_param, RANGES, _cached, _fingerprint, add_map, color_limits, fmt_current, halves, is_slope, load_view, near_T, pre_order, see_both, to_float
from .ic_edges import fix_value, set_fix, without

NAME = "描出隨磁場變的 Ic（正負疊在一起）"
BY = ["兩種都畫（dV/dI 的峰、原始的 V）", "只照 dV/dI 的峰（亮線）", "只照原始的 V（剛離開零電壓）"]
LIGHT = "照描到的線（暗的那一段也看得到）"
KINDS = {"d": "照 dV/dI 的峰", "v": "照原始的 V"}
COL = HU.SIGN                                             # +I、−I 的顏色：全部的頁面同一套（core/hues.py，v2.223.0）
SIDE_KEY = {1: "I > 0", -1: "I < 0 翻成正的"}
FIND, FIX, SHADE, SIZE = "描線（怎麼找）", "手動修正", "色階", "接面的大小（Ic·R_N）"
ONSET = ["主要跳上去的地方（整張圖一起看，不亂跳）", "剛離開零電壓（一個磁場一個磁場看）"]
AT = ["剛開始跳起來的前一點（轉折點）", "校正後（跳起來的那一格裡面）"]
THEORY = ["自動（差最少的）", "AB（穿隧）", "KO-1（短、擴散）", "KO-2（短、彈道）", "SNS（長、擴散）"]
_PID = re.compile(r"(\d+)([+-])(\d+)(v?)(s?)$")


# ---------------------------------------------------------------- 手動修正：'468+120=250uA, 469-33v=81uA'（v = 照原始 V 的那條）
def point_id(run, side, row, kind, swap=False):
    """swap：這一點是另外找到的那一種 Ic（先跳的小台階），不在原本描的那條上 → 後面加 s（v2.205.0）：換成第二個 Ic 時不會跟著動。"""
    return f"{int(run)}{'+' if side > 0 else '-'}{int(row)}{'v' if kind == 'v' else ''}{'s' if swap else ''}"


def parse_marks(text):
    """→ {(run, side, kind): {第幾條掃描: 值（A）或 None}}；在小台階上的 kind 後面多一個 s。看不懂的略過。"""
    from ..core.numparse import parse
    out = {}
    for tok in str(text or "").replace("，", ",").replace("−", "-").split(","):
        head, _, val = tok.strip().partition("=")
        m = _PID.match(head.strip())
        if not m:
            continue
        v = None
        if val.strip():
            try:
                v = float(parse(val.strip()))
            except ValueError:
                continue
        out.setdefault((int(m[1]), 1 if m[2] == "+" else -1, ("v" if m[4] else "d") + m[5]), {})[int(m[3])] = v
    return out


def _moved(pid, amp, off=0.0):
    """把 pid 移到 amp（A）要改的參數；原本排除的就放回來。off：這一頁扣掉的電流零點（圖上是真的電流，記的是量的時候設定的）；每一筆扣的不一樣就給 run 編號 → A 的函式。"""
    m = _PID.match(str(pid))
    amp -= (off(int(m[1])) if callable(off) else off) * (1 if m[2] == "+" else -1)
    return {"tr_fix": lambda old: set_fix(old, pid, amp), "tr_exclude": lambda old: without(old, pid)}


# ---------------------------------------------------------------- 描線（純數值）
def side_map(h, side, odd=True):
    """halves() 的一邊 → dict(B 由小到大, row = 第幾條掃描, g 電流格點, V[磁場, 電流]（翻成正的）)。每一條的電流點不一樣才內插。"""
    o = np.argsort(h["B"], kind="stable")
    rows = [h["rows"][k] for k in o]
    n = int(np.median([len(r[0]) for r in rows]))
    ref = next(r[0] for r in rows if len(r[0]) == n) if any(len(r[0]) == n for r in rows) else rows[0][0]
    step = float(np.median(np.diff(ref)))
    far = h.get("full")
    if far is not None and far[-1] > ref[-1] + 1.5 * step:                # 平掉（量程滿了）之後的點拿掉了：格子還是到掃的最大電流（v2.206.0）
        ref = np.concatenate([ref, far[far > ref[-1] + 0.5 * step]])
    V = np.full((len(rows), len(ref)), np.nan)
    for k, (x, y) in enumerate(rows):
        if len(x) == len(ref) and np.max(np.abs(x - ref)) < 0.05 * step:
            V[k] = y
        else:
            V[k] = np.interp(ref, x, y, left=np.nan, right=np.nan)
    return dict(B=h["B"][o], row=o, g=ref, V=V * (side if odd else 1), out=h["out"])


_FOUND = {}          # 描過的（每一邊幾 KB）：八個溫度 = 16 張，開關「加畫」、改色階不用全部重描（v2.168.0；共用的快取只留 8 張）


def _slope(x, y, lock):
    return (y, x) if lock else (np.diff(y, axis=1) / np.diff(x), (x[1:] + x[:-1]) / 2)


def trace(s, lock=False, static=True, lo=None, hi=None, keep=2.0, k=6.0, first=False):
    """描一邊。lock = 量到的本身就是 dV/dI。lo、hi：只在這段電流找（A）。
    first：原始的 V 要停在「剛離開零電壓」（v2.170.0 以前的描法），不是主要跳上去的地方。
    回傳 dict(D, gm = dV/dI 和它的電流格點, d、v = 兩種描法的 Ic [A]（沒有 = NaN）, bands = 不隨磁場變的橫線 [(從, 到)…], noise,
    early = 主要跳上去之前就有一點點電壓的那幾個磁場，從多少電流開始 [A], pre = 跳之前最多有多少 [V])。"""
    D, gm = _slope(s["g"], s["V"], lock)
    return dict(_find(s, D, gm, lock, static, lo, hi, keep, k, first), D=D, gm=gm)


def _volts(g, D, noise):
    """lock-in 的 dV/dI 對電流積分 → (V, 雜訊)：超導那一段的零點先扣掉；雜訊一路加起來是 √點數 倍（v2.208.0）。"""
    n0, step = max(3, min(int(0.03 * D.shape[1]), 12)), np.diff(g)
    with np.errstate(all="ignore"):
        y = D - np.nanmedian(D[:, :n0], axis=1)[:, None]
    y = np.where(np.isfinite(y), y, 0.0)
    V = np.concatenate([np.zeros((len(y), 1)), np.cumsum(0.5 * (y[:, 1:] + y[:, :-1]) * step, axis=1)], axis=1)
    return V, noise * float(np.median(step)) * np.sqrt(D.shape[1])


def _tail(V):
    """每一列最後面空的那一段（整列都空的不算）。"""
    ok = np.isfinite(V)
    return ~(np.cumsum(ok[:, ::-1], axis=1)[:, ::-1] > 0) & ok.any(axis=1)[:, None]


def _no_edge(A):
    """|dV/dI| 每一列最後面空的那一段，用它前面幾點的中位數補滿：不補的話，斷掉的地方會變成一個假的峰（v2.206.0）。"""
    out = _tail(A)
    if not out.any():
        return A
    A = A.copy()
    for r in np.flatnonzero(out.any(axis=1)):
        k = int(np.argmax(out[r]))
        A[r, k:] = np.nanmedian(A[r, max(k - 5, 0):k])
    return A


def _coarse(g, V, D, gm, lock):
    """電流點很密：先合成約 220 格來找，再回到原本的點上 → (|dV/dI|, 它的電流格點, 幾點合成一格)。"""
    f = max(1, int(round(len(g) / 220)))
    if f == 1:
        return np.abs(D), gm, 1
    A, ga = _slope(RD.bins(g, f), RD.bins(V, f), lock)
    return np.abs(A), ga, f


def _steepest(x, D, gm, wide):
    """每一列：x 附近（左右 wide）真正最陡的那一點（x = NaN 的照舊）。"""
    x = np.array(x, float)
    for i in np.flatnonzero(np.isfinite(x)):
        j = np.flatnonzero(np.abs(gm - x[i]) <= wide)
        y = np.abs(D[i, j])
        if np.isfinite(y).any():
            x[i] = gm[j[int(np.nanargmax(y))]]
    return x


def bulk_lines(q):
    """item_parts 的一邊 → 不隨磁場動的那幾條（bulk）：[每個磁場的電流 A（看不到 = NaN）…]，由小到大（v2.181.0）。"""
    if not q["bands"] or not q["noise"] > 0:
        return []
    key = ("bulk", _fingerprint(q["g"], q["B"], q["V"]), tuple(q["bands"]), q["Rs"])
    return _cached(key, lambda: (_bulk_lines(q),), _FOUND, 300)[0]


def _bulk_lines(q):
    A, ga, f = _coarse(q["g"], q["V"], q["D"], q["gm"], q["lock"])
    W, noise = _volts(q["g"], q["V"], q["noise"]) if q["lock"] else (q["V"] - q["Rs"] * q["g"], q["noise"])      # lock-in 也看得到（v2.208.0；以前寫「沒有看到 bulk」）
    out = BL.lines(BL.views(A, ga, BL.plateau(W), noise, q["g"]), A, ga)
    return [_steepest(y, q["D"], q["gm"], float(np.median(np.diff(ga)))) for y in out] if f > 1 else out


def _find(s, D, gm, lock, static, lo, hi, keep, k, first=False, own=False, crept=False):
    """真的去找的那一段（慢的）；結果只有幾條線，留很多張也不佔記憶體。
    own：這一段磁場裡 Ic 完全不變的時候，那條平的就是 Ic（配成一對的另一邊會變才給，own_lines；v2.208.0）。"""
    g, V = s["g"], s["V"]
    A, ga, f = _coarse(g, V, D, gm, lock)
    seen = np.isfinite(A) if s.get("flat") else None
    A = _no_edge(A)
    noise = RD.noise_of(V)
    Rs = 0.0 if lock else RD.base_slope(g, V, noise)                      # 線路串聯的電阻：超導段也會有一點斜，不能算成離開零電壓
    W = V - Rs * g
    if s.get("flat"):                                                     # 平掉的那一段：微分不能用，但是電壓很大，不是不知道（v2.206.0）
        W = np.where(_tail(V), s["flat"], W)
    begin = int(np.searchsorted(g, lo)) if lo is not None else 0
    if not lock and not first and not crept and s.get("field", True) and not s.get("flat"):      # 靠近 T_c 跳之前慢慢長出來的、跳上去就停的（v2.224.0）；「剛離開零電壓」要看的就是那裡，照舊
        got = BL.own_jump(W, BL.plateau(W, begin), noise, g)
        if got is not None:                                               # 平常的找法讀得對就照平常的
            t = _find(s, D, gm, lock, static, lo, hi, keep, k, first, own, True)
            off = np.isnan(t["v"][got["rows"]]).mean() > 0.2 if got["kind"] == "only" else _off_jump(t, got, g) > (0.02 if got["kind"] == "creep" else 0.05)
            return _own_jump(t, got, W, noise, g, lo, hi) if off else t
    U, nU = _volts(g, W, noise) if lock else (W, noise)                   # 「跳上去了沒有」要看電壓：lock-in 的正常態是定值，先積分回去（v2.208.0；以前寫成沒掃到、或描到 bulk）
    short = LM.reach(g, U, nU)                                           # 電流有沒有掃到 Ic（v2.206.0）
    score = RD.peaks_score(A)
    band, up, rise, mine, vague, most = np.zeros(len(ga), bool), None, BL.plateau(U, begin), [], None, None
    two = BL.second(score, rise, nU, g, ga) if static and nU > 0 else (np.full(len(V), np.nan), np.full(len(V), np.nan), 0.0)
    if static:
        if seen is not None:                                              # 有平掉的：只看還量得到、接面已經整個跳上去的磁場（自己從零電壓跳上去的不算；v2.206.0）
            seen &= BL.seen(rise, max(nU, 0.0 if lock else 0.05 * s["flat"]), g, ga)      # 6 × → 到量程的三成
        band = RD.static_band(score, seen=seen)
        for a, b in BL.groups(band):                                     # 側峰停在一個值不會掉到 0 的樣品：那段平的是接面自己，不是 bulk（v2.181.0）
            if BL.own_tail(rise, nU, g, ga[a], ga[b]):
                band[a:b + 1] = False
            elif BL.own_step(two, ga[a], ga[b], ga[1] - ga[0]):          # 有幾個磁場在它之前先跳一小步，也是接面自己（v2.209.0）
                band[a:b + 1] = False
                mine.append((a, b))
        if noise > 0:                                                     # 只看已經有電壓的磁場：接面比 bulk 高的那幾個磁場看不到 bulk 的線（v2.181.0）
            up = rise
            band = band | BL.where(BL.views(A, ga, up, nU, g), ga)
            for a, b in BL.groups(band):                                 # 圓頂的頂很平、磁場只掃到一邊：六成的磁場 Ic 都一樣，也是接面自己（v2.208.0）
                top = BL.own_top(score, rise, nU, g, ga, ga[a], ga[b])
                if top or BL.own_step(two, ga[a], ga[b], ga[1] - ga[0]):
                    band[a:b + 1] = False
                    mine.append((a, b))
                elif top is None and vague is None and not band[:a].any():
                    most = BL.first_rows(rise, g, ga, ga[a], ga[b])       # 幾乎每個磁場都在這裡第一次跳上去（跳之前最多先慢慢抬起來一點點）：等一下看有沒有別的會動的線
                    if most.mean() >= 0.6 and BL.creeps(rise, nU, most, int(np.searchsorted(g, ga[a] - 1.5 * float(np.median(np.diff(ga)))))):
                        vague = a, b
    inside = (ga >= (lo or 0.0)) & (ga <= (hi if hi is not None else np.inf))
    raw, score = score, np.where(inside & ~band, score, 0.0)
    path = RD.tidy(RD.best_path(score), score, keep=keep)
    still = vague and inside[vague[0]:vague[1] + 1].all() and max(np.mean(path > vague[1]), np.mean((path >= 0) & (path < vague[0]))) < 0.5      # 第一次跳上去的地方每個磁場都一樣，上面、下面都沒有會動的線：這一段磁場裡 Ic 完全不變（v2.208.0）
    if still and own:
        a, b = vague
        band[a:b + 1] = False
        mine.append(vague)
        score = np.where(inside & ~band, raw, 0.0)
        path = RD.tidy(RD.best_path(score), score, keep=keep)
    d = np.where(path >= 0, ga[np.maximum(path, 0)], np.nan)
    if f > 1:
        d = _steepest(d, D, gm, 0.5 * float(np.median(np.diff(ga))) * (1.0 if lock else 2.0))
    edges = np.flatnonzero(np.diff(np.concatenate([[0], band.astype(int), [0]])))
    bands = [(float(ga[a]), float(ga[b - 1])) for a, b in zip(edges[::2], edges[1::2])]
    wall = bands[0][0] - 1.5 * float(np.median(np.diff(ga))) if bands else np.inf      # 一直到橫線才有電壓：碰到的是那條橫線，不是隨磁場變的 Ic
    past = np.zeros(len(V), bool)                                        # 過了橫線還是零電壓的磁場：接面比 bulk 高（v2.181.0）
    if bands and up is not None:
        past = BL.quiet(up, nU, int(np.searchsorted(g, wall)))
        if vague and band[vague[0]]:                                       # 大部分的磁場都在這條線才第一次真的跳上去；跳之前先慢慢抬起來一點點電壓的也是（v2.208.0；以前寫成抬起來的地方，真的 318 寫 104 μA）
            past = past | most

    step = float(np.median(np.diff(ga)))

    def onset(q):
        same = RD.fixed_rows(q, len(g)) if static else np.zeros(len(q), bool)
        at = (float(g[q[same].min()]), float(g[q[same].max()])) if same.any() else None
        if at:                                                            # 電流很小、大小差好幾成的（干涉圖的側峰）：格子上看起來都擠在一起，其實是跟著磁場變的（v2.209.0；以前整段空著）
            y = np.median(np.lib.stride_tricks.sliding_window_view(np.pad(g[q[same]], 2, mode="edge"), 5), axis=1)      # 隔壁的磁場也一樣才算：雜訊讓位置晃來晃去的不算
            a, mid_, b = np.percentile(y, (15, 50, 85))
            if b - a >= max(3 * float(np.median(np.diff(g))), 0.4 * mid_):
                same[:], at = False, None
        if at and (any(ga[a] - 4 * step <= at[1] and at[0] <= ga[b] + 4 * step for a, b in mine) or BL.own_tail(rise, nU, g, *at) or BL.own_step(two, *at, step, wide=2) or BL.own_top(raw, rise, nU, g, ga, *at)):
            same[:] = False
        y = np.where((q >= 0) & ~same, g[np.maximum(q, 0)], np.nan)
        y[(y >= wall) & ~past] = np.nan
        y[y > (hi if hi is not None else np.inf)] = np.nan
        return y
    old = onset(RD.leave_plateau(W, noise, k=k, start=begin))
    v, early, pre = old, np.full(len(old), np.nan), 0.0
    if lock and np.isfinite(d).mean() > 0.5:                               # lock-in：峰的前一點；一開始有一點點電阻的地方記在 early（v2.208.0）
        new = onset(RD.before_peak(BL.plateau(W, begin), np.where(np.isfinite(d), np.searchsorted(g, np.where(np.isfinite(d), d, 0.0) * (1 - 1e-9)), -1), noise))
        early = np.where(new - old > np.maximum(3.0 * float(np.median(np.diff(g))), 0.08 * new), old, np.nan)
        v = old if first else new
    if not lock:
        q = RD.leave_main(W, noise, k=k, start=begin, stop=int(np.searchsorted(g, min(wall, hi if hi is not None else np.inf))))
        if past.any():                                                  # 這幾個磁場橫線擋不到：看到最後
            q[past] = RD.leave_main(W[past], noise, k=k, start=begin, stop=None if hi is None else int(np.searchsorted(g, hi)))
        if s.get("flat"):                                                  # 一跳就到量程滿的磁場：不知道真的跳多高，不能用「這次跳的一成」去量，跳上去的那一格就是（v2.206.0）
            at = np.argmax(_tail(V), axis=1) - 2                         # 平掉的第一格還留著
            to = np.flatnonzero(_tail(V).any(axis=1) & (at >= max(begin, 0)) & (q >= 0))
            to = to[np.abs(W[to, at[to]]) < 0.4 * s["flat"]]
            q[to] = np.maximum(q[to], at[to])
        new = onset(q)
        soon = new - old > np.maximum(3.0 * float(np.median(np.diff(g))), 0.08 * new)      # 主要跳上去之前就離開零電壓了
        early = np.where(soon, old, np.nan)
        if soon.any():
            with np.errstate(all="ignore"):
                up = np.abs(W - np.nanmedian(W[:, begin:begin + max(3, min(int(0.03 * len(g)), 12))], axis=1)[:, None])
            at = np.maximum(q, 2)
            pre = float(np.median([np.median(up[r, at[r] - 2:at[r] + 1]) for r in np.flatnonzero(soon)]))
        v = old if first else new
    dead = RE.ohmic(W, noise, np.where(np.isfinite(v), np.searchsorted(g, np.where(np.isfinite(v), v, 0.0)), -1), g) if not lock and s.get("field", True) else np.zeros(len(V), bool)
    if dead.any():                                                       # 沒有超導的磁場：Ic = 0，不是雜訊蓋住的那一點電流（v2.207.0）
        under = np.where(dead, v, 0.0)
        gone, high = np.zeros(len(V), bool), 0.25 * float(np.nanmax(np.where(dead, 0.0, v)))
        for a, b in BL.groups(dead):                                     # 連著四個以上、旁邊的磁場 Ic 還很大：不是慢慢變小到 0，是那時候的狀態不一樣（溫度、磁通跳動）→ 不給 Ic
            if b - a >= 3 and any(0 <= j < len(v) and v[j] > max(high, 5 * float(np.median(np.diff(g)))) for j in (a - 1, b + 1)):
                gone[a:b + 1] = True
        v, d, early, new, old = np.where(gone, np.nan, np.where(dead, 0.0, v)), *(np.where(dead, np.nan, y) for y in (d, early, new, old))
    if not s.get("field", True):
        short[short == 2] = 0                                             # 閘極：電阻本來就會差很多倍，不能拿別的閘極電壓來比
    late = np.zeros(len(V), bool)
    if LM.late_start(g):
        late = dead | LM.begun(g, W, noise, np.where(np.isfinite(v) & ~dead, np.searchsorted(g, np.where(np.isfinite(v), v, 0.0) * (1 - 1e-9)), -1), lock, int(np.searchsorted(g, wall)))
        dead = np.zeros(len(V), bool)                                     # 不是從 0 開始掃的，看不出來是真的沒有超導、還是 Ic 比起點小
    if late.any():                                                        # 電流不是從 0 開始掃、一開始就有電阻的磁場：Ic 比起點小，看不到（v2.208.0）
        v, d, early, new, old = (np.where(late, np.nan, y) for y in (v, d, early, new if not lock else old, old))
        short[late] = 0
    if short.any():                                                       # 電流沒掃到 Ic 的磁場不給點（v2.206.0；以前這裡會空著、但是最大值照樣算）
        d, new, early = (np.where(short > 0, np.nan, y) for y in (d, old if lock else new, early))
        v = np.where(short == 1 if first else short > 0, np.nan, v)      # 「剛離開零電壓」：看得到一點點電壓就算有
    mid, err = RE.center(W, noise, np.where(np.isfinite(v), np.searchsorted(g, np.where(np.isfinite(v), v, 0.0)), -1), g)      # 標在跳起來的前一點：校正多少、± 多少（v2.191.0）
    if dead.any():
        mid, err = np.where(dead, 0.0, mid), np.where(dead, np.maximum(under, 0.5 * float(np.median(np.diff(g)))), err)      # 最多可能有雜訊蓋住的那麼大
    small, (huge, up_v, up_top) = [], (np.full(len(V), np.nan) for _k in range(3))      # 每個磁場：跳得最多的在哪裡、描到的那一點跳多高、最大的跳變多高（分兩種 Ic 用，_small.kinds）
    if not lock and noise > 0:                                           # 主要跳變之前的小跳變：隔壁磁場也有的才算（v2.205.0，使用者 2026-12-30）
        R, i = SS.rises(W), np.flatnonzero(np.isfinite(v))
        k_ = SS.tallest(R, noise)
        huge = np.where(k_ >= 0, g[np.maximum(k_, 0)], np.nan)
        up_v[i] = np.max([R[i, np.clip(np.searchsorted(g, v[i]) + k, 0, len(g) - 1)] for k in (-1, 0, 1, 2)], axis=0)
        up_top = R.max(axis=1)
        huge, up_v, up_top = (np.where(dead, np.nan, y) for y in (huge, up_v, up_top))
        if (short == 2).any():                                             # 只看得到小台階：主要那一跳在掃到的電流之外
            huge, up_top = np.where(short == 2, g[-1] + 10 * (g[-1] - g[-2]), huge), np.where(short == 2, np.median(up_top[short == 0]) if (short == 0).any() else np.inf, up_top)
        with np.errstate(invalid="ignore"):                               # 描到的那一點本身就是小台階的磁場：看到真的大的那一跳為止
            low = (up_v < SM.TINY * up_top) & (huge > v)
            far = 8 * float(np.median(np.diff(g)))
            j = np.where(np.isfinite(d), np.searchsorted(g, np.where(np.isfinite(d), d, 0.0)), 0)
            foot = (np.max([R[np.arange(len(d)), np.clip(j + k, 0, len(g) - 1)] for k in (-2, -1, 0, 1)], axis=0) < SM.TINY * up_top) & (np.abs(huge - d) > far)      # dV/dI 的峰描到先跳的小台階（v2.211.0）、或主要那一跳後面的雜訊（v2.212.0）上去了：那裡不是主要那一跳
            soon = (new < d - np.maximum(0.15 * d, far)) & ~foot              # 兩種描法差很多：電壓的那一點自己就是先跳的小台階，看到峰那裡為止（v2.209.0）
        big = np.where(low, huge, np.where(soon, d, np.fmin(new, np.where(foot, np.inf, d))))      # 主要的那條兩種描法差一點的時候，以先到的為準
        end = int(np.searchsorted(g, min(wall, hi if hi is not None else np.inf)))
        big = np.where(np.isfinite(big), np.searchsorted(g, np.where(np.isfinite(big), big, 0.0), side="right"), np.where(past, len(g), end))
        big = np.where(short == 2, 2 * len(g), np.where(dead, 0, big))
        for q in SS.lines(W, noise, big, begin, sure=np.isfinite(d) & ~low & ~foot & (short != 2) & ~dead):
            j, on = np.maximum(q["at"], 0), q["at"] >= 0
            half = 0.5 * np.diff(g)[np.minimum(j, len(g) - 2)]
            small.append(dict(v=np.where(on, g[j], np.nan), d=np.where(on, g[j] + half, np.nan), half=half, h=q["h"], s=q["s"], gone=q["gone"]))
        to = _too_soon(W, noise, g, v, err, small, old, begin)
        with np.errstate(invalid="ignore"):                               # 第一次離開零電壓就是這個磁場最大的那一跳，線卻照著隔壁走到後面去了、那裡什麼都沒跳（只有一兩個磁場 Ic 突然變小的；v2.212.0）
            to = np.where((np.abs(early - huge) <= 3 * float(np.median(np.diff(g)))) & (up_v < 0.3 * up_top), early, to)
        fake = np.isfinite(to)
        if fake.any():                                                    # 停在還沒有電壓的地方（雜訊）：用隔壁磁場也有的那一步（v2.209.0）、這個磁場自己真的離開零電壓的地方（v2.212.0）
            v = np.where(fake, to, v)
            early, up_v = np.where(fake, np.nan, early), up_v.copy()
            mid, err = RE.center(W, noise, np.where(np.isfinite(v), np.searchsorted(g, np.where(np.isfinite(v), v, 0.0)), -1), g)
            for r in np.flatnonzero(fake):
                up_v[r] = R[r, np.clip(np.searchsorted(g, v[r]) + np.arange(-1, 3), 0, len(g) - 1)].max()
        with np.errstate(invalid="ignore"):                               # dV/dI 的峰照著隔壁走到什麼都沒跳的地方：那是雜訊，不給（v2.213.0；用到峰的頁面會改用電壓那一點）
            at = np.where(np.isfinite(d), np.searchsorted(g, np.where(np.isfinite(d), d, 0.0)), 0)
            none = np.max([R[np.arange(len(d)), np.clip(at + k, 0, len(g) - 1)] for k in (-2, -1, 0, 1)], axis=0) < 3.0 * SS.PLAIN[SS.SIDE] * noise
            d = np.where(none & (np.abs(d - v) > np.maximum(8 * float(np.median(np.diff(g))), 0.15 * d)), np.nan, d)
    return dict(d=d, v=v, bands=bands, noise=noise, Rs=Rs, early=early, pre=pre, past=past, mid=mid, err=err, small=small, huge=huge, up_v=up_v, up_top=up_top, short=short, dead=dead, late=late,
                still=0.5 * float(ga[vague[0]] + ga[vague[1]]) if still else None)


def _off_jump(t, got, g):
    """平常找到的線，幾成的磁場不在那條 IV 自己真的跳上去的地方（BL.own_jump）、或在那之前多描了一條先跳的。"""
    rows, at = got["rows"], got["at"]
    far = np.maximum(1.5 * float(np.median(np.diff(g))), 0.07 * at)
    with np.errstate(invalid="ignore"):
        off = ~(np.abs(t["v"] - at) <= far)
        for q in t["small"]:
            off = off | (q["v"] < at - far)
    return float(off[rows].mean())


def _jumps(W, g, q, on, few=8):
    """小台階那一格真的往上跳（True），還是從那裡開始斜著長、沒有跳（False）：前面、後面各幾點畫直線，延伸到那一格差多少（很多個磁場一起看）。"""
    gap = []
    for r in np.flatnonzero(on):
        k = int(np.searchsorted(g, q["v"][r] * (1 + 1e-9), side="right")) - 1
        y = [W[r, max(k - few, 0):k], W[r, k + 2:k + 2 + few]]
        x = [g[max(k - few, 0):k], g[k + 2:k + 2 + few]]
        ok = [np.isfinite(z) for z in y]
        if min(o.sum() for o in ok) >= 5:
            left, right = (np.polyval(np.polyfit(a[o] - g[k], z[o], 1), 0.5 * (g[min(k + 1, len(g) - 1)] - g[k])) for a, z, o in zip(x, y, ok))
            gap.append(right - left)
    return len(gap) >= SS.FEW and float(np.median(gap)) > 0.4 * float(np.median(q["h"][on]))


def _own_jump(t, got, W, noise, g, lo, hi):
    """_find 的結果換成每一條 IV 自己跳上去的地方：線、峰、誤差都照它；慢慢長出來的那一段記在 early，不當成先跳的第一個 Ic。"""
    rows, at, step = got["rows"], got["at"].copy(), float(np.median(np.diff(g)))
    at[(at < (lo or 0.0)) | (at > (hi if hi is not None else np.inf))] = np.nan
    v = np.where(rows, at, np.where(np.abs(t["v"] - np.nanmedian(at)) < 0.25 * np.nanmedian(at), t["v"], np.nan))      # 自己那一條看不出來的磁場：平常找到的離大家很近才留
    R = SS.rises(np.where(np.isfinite(W), W, 0.0))
    j = np.searchsorted(g, np.where(np.isfinite(v), v, 0.0))
    up_v = np.where(np.isfinite(v), np.max([R[np.arange(len(v)), np.clip(j + x, 0, len(g) - 1)] for x in (-1, 0, 1, 2)], axis=0), np.nan)
    mid, err = RE.center(W, noise, np.where(np.isfinite(v), j, -1), g)
    small = []
    for q in t["small"]:                                                 # 七成以上的磁場都看得到、真的跳一小步的：留著（第一個 Ic）；斷斷續續的才是慢慢長出來被當成一步（v2.226.0：以前全部丟掉，
        with np.errstate(invalid="ignore"):                              # 正、負兩邊一邊丟、一邊留，會拿小台階去減主要那一跳）
            on = q["v"] < v - np.maximum(3 * step, 0.07 * v)
        if on.sum() >= max(SS.FEW, 0.7 * np.isfinite(v).sum()) and _jumps(W, g, q, on):
            small.append(dict(q, v=np.where(on, q["v"], np.nan), d=np.where(on, q["d"], np.nan)))
    out = dict(t, v=v, d=np.where(np.isfinite(v), v + 0.5 * step, np.nan), mid=mid, err=err, small=small, up_v=up_v, up_top=up_v.copy(), huge=v.copy(), still=None, jumped=got["kind"],
               early=np.where(np.isfinite(got["start"]) & (got["start"] < v), got["start"], np.nan), bands=[b for b in t["bands"] if b[0] > 1.15 * np.nanmax(v)])
    out["pre"] = float(np.nanmedian(got["pre"])) if np.isfinite(got["pre"]).any() else 0.0
    out["short"] = np.where(np.isfinite(v), 0, t["short"])
    return out


def _too_soon(W, noise, g, v, err, small, old, begin=0):
    """描到的那一點停得太前面：從頭到後面那個地方之前，電壓一直是平的 → 每個磁場該移到哪裡（不用移 = NaN；v2.209.0）。後面那個地方：
      隔壁磁場也有的那一小步（small）：一跳上去很小、後面的引線又很大的圖，照「這次跳的一成」會停在雜訊剛好高一點的地方；
      這個磁場自己離開零電壓的地方（old，v2.212.0）：只有一兩個磁場 Ic 突然變大的，線會照著隔壁的走，那裡其實還是零電壓。
    照 RSJ 慢慢彎上去的（不是平的，或 ± 本來就蓋得到）不動。"""
    step = float(np.median(np.diff(g)))
    with np.errstate(invalid="ignore"):
        far = np.maximum(3 * step, 2 * step + 1.5 * np.where(np.isfinite(err), err, 0.0))
        after = np.array([np.where(old > v + np.maximum(8 * step, 0.15 * v), old, np.inf)] + [np.where(q["v"] > v + far, q["v"], np.inf) for q in small]).min(axis=0)
    out = np.zeros(len(v), bool)
    for r in np.flatnonzero(np.isfinite(after)):
        z = W[r, begin:int(np.searchsorted(g, after[r] * (1 - 1e-9))) - 1]
        z = z[np.isfinite(z)]
        k = len(z) // 2
        out[r] = k >= 4 and abs(z[k:].mean() - z[:k].mean()) < 3.5 * noise * np.sqrt(1 / k + 1 / (len(z) - k))
        at = int(np.searchsorted(g, v[r] * (1 + 1e-9), side="right"))         # 描到的那一點和小台階中間已經有電壓 = 描到的才對（照 RSJ 上去的，小台階會標在後面一點；v2.211.0）
        low, gap = W[r, begin:at], W[r, at:int(np.searchsorted(g, after[r] * (1 + 1e-9), side="right"))]
        low, gap = low[np.isfinite(low)], gap[np.isfinite(gap)]
        if out[r] and len(low) > 1 and len(gap) and gap.mean() - low.mean() > 3.0 * noise * np.sqrt(1 / len(low) + 1 / len(gap)):
            out[r] = False
    return np.where(out, after, np.nan)


def flipped(Ba, Bb, b, c):
    """b(Bb) 的磁場繞 c 反過來，內插到 Ba 上；缺的磁場不補。"""
    ok = np.isfinite(b)
    if ok.sum() < 2:
        return np.full(len(Ba), np.nan)
    q = 2 * c - Ba
    out = np.interp(q, Bb[ok], b[ok], left=np.nan, right=np.nan)
    hole = np.interp(q, Bb, ok.astype(float), left=0, right=0) < 0.999
    return np.where(hole, np.nan, out)


def best_flip(Ba, a, Bb, b, scale=False):
    """把負電流的磁場反過來，哪個中心 B₀ 疊得最好（平均差最小；至少一半的磁場要重疊）。
    scale=True：找中心的時候先把 b 放大到和 a 差不多大（一邊是切換電流、一邊是回復電流，大小本來就不同，直接疊中心會很不準；v2.179.0）；差多少照原本的算。
    回傳 dict(B0, err = 中心大概差多少, curve, med = 差的中位數, n, same = 不反過來時差的中位數, level = 找中心時扣掉的「整條差」（沒有 = 0）) 或 None。"""
    return _cached(("flip", bool(scale), _fingerprint(Ba, a, Bb, b)), lambda: (_best_flip(Ba, a, Bb, b, scale),), _FOUND, 300)[0]


LEVEL = 0.5              # 扣掉整條差之後，平均差剩不到這個比例才算真的有整條差（v2.207.0）
MOST_LEVEL = 0.3         # 整條差最多是 Ic 的幾成：電流零點、放大倍率不會更大（v2.208.0：磁場只掃到一邊的時候，會拿「差兩百 μA」湊出一個假的中心）


def spread(B):
    """每個磁場代表多寬（中間的間距 = 1）：間距不一樣的時候，密的那一段不能說了算（v2.208.0）。間距差不多一樣 → 全部 1。"""
    B = np.asarray(B, float)
    if len(B) < 3:
        return np.ones(len(B))
    o = np.argsort(B, kind="stable")
    gap = np.abs(np.gradient(B[o]))
    unit = step_of(B)
    w = np.ones(len(B))
    if unit > 0 and (gap.max() > 1.3 * unit or gap.min() < 0.7 * unit):
        w[o] = gap / unit
    return w


def _every_other(y):
    """蛇形掃有遲滯的只用往外掃的那幾條：一條有、一條沒有。沒有的不是缺，是沒有拿來用 → 哪幾條要留。"""
    miss = ~np.isfinite(y)
    alone = miss & ~np.concatenate([[False], miss[:-1]]) & ~np.concatenate([miss[1:], [False]])
    return ~miss if miss.mean() > 0.3 and alone.sum() > 0.8 * miss.sum() else np.ones(len(y), bool)


def _best_flip(Ba, a, Bb, b, scale=False):
    keep = _every_other(np.asarray(b, float))                               # 反過來要內插的那一張：只看有用到的那幾條（v2.208.0；不然中心只能落在格子上，差 0.2 mT）
    Bb, b = np.asarray(Bb, float)[keep], np.asarray(b, float)[keep]
    a, b = (np.where(np.asarray(y, float) > 0, y, np.nan) for y in (a, b))      # 沒有超導的磁場（Ic = 0）不拿來找中心：只有一邊有的話會把中心拉走（v2.207.0）
    ok, w = np.isfinite(a), spread(Ba)
    if ok.sum() < 8 or np.isfinite(b).sum() < 8:
        return None
    there = Bb[np.isfinite(b)]                                            # b 有值的那一段在 Ba 上最多幾點：兩張的磁場間距不一樣時不能直接比點數（v2.185.0：0.1、0.2 mT 的兩張以前會漏掉對的中心）
    need = 0.5 * min(float(w[ok].sum()), np.ptp(there) / max(step_of(Ba), 1e-12))
    lo, hi = float(min(Ba.min(), Bb.min())), float(max(Ba.max(), Bb.max()))
    k_ = float(np.nanpercentile(a, 95) / np.nanpercentile(b, 95)) if scale and np.nanpercentile(b, 95) > 0 else 1.0
    top = max(float(np.nanpercentile(a, 95)), k_ * float(np.nanpercentile(b, 95)))
    mean = lambda y, on: np.nansum(y * w, axis=1) / on      # noqa: E731

    tall = lambda y: np.nanmax(y, axis=-1) - np.nanmin(y, axis=-1)      # noqa: E731
    span_a, span_b = float(tall(a)), k_ * float(tall(b))

    def at(cs, least):
        """這幾個中心裡最合的 → (cs, 差, 第幾個, 扣掉的整條差, 平均差, 重疊的那一段 Ic 變多少)；沒有一個重疊得夠多 → None。
        重疊的那一段兩條線都要真的有變（全部的四分之一以上）：只疊到兩條都很平的尾巴，怎麼疊都合（v2.208.0）。"""
        fb = np.array([k_ * flipped(Ba, Bb, b, c) for c in cs])
        off = a - fb
        both = np.isfinite(off)
        on = (both * w).sum(axis=1)
        use = (both.sum(axis=1) >= 8) & (on >= least)
        if not use.any():
            return None
        cs, off, on, fb, both = cs[use], off[use], on[use], fb[use], both[use]
        rise = tall(np.where(both, a, np.nan))
        real = (rise >= 0.25 * span_a) & (tall(np.where(both, fb, np.nan)) >= 0.25 * span_b)
        if real.any():
            cs, off, on, rise = cs[real], off[real], on[real], rise[real]
        d = np.abs(off)
        k, level = int(np.argmin(mean(d, on))), 0.0
        mids = np.nanmedian(off, axis=1) if (w == 1).all() else np.array([_middle_of(y, w) for y in off])
        flat = np.abs(off - mids[:, None])                                   # I⁺ 整條比 |I⁻| 高一截（電流零點、放大倍率、零磁場也有的二極體效應）：先扣掉再找中心，不然中心會移過去補那一截
        q = int(np.argmin(np.where(np.abs(mids) <= MOST_LEVEL * top, mean(flat, on), np.inf)))
        if abs(mids[q]) <= MOST_LEVEL * top and mean(flat, on)[q] < LEVEL * mean(d, on)[k]:
            d, k, level = flat, q, float(mids[q])
        return cs, d, k, level, float(mean(d, on)[k]), float(rise[k]) if real.any() else 0.0
    here = np.abs(a - k_ * np.interp(Ba, Bb, b, left=np.nan, right=np.nan))
    same_ = float(np.nansum(here * w) / max(float((np.isfinite(here) * w).sum()), 1e-9))
    got = at(np.linspace((lo + hi) / 2 - 0.25 * (hi - lo), (lo + hi) / 2 + 0.25 * (hi - lo), 501), need)
    if got is None or got[2] in (0, len(got[0]) - 1) or got[4] > max(0.1 * top, 0.5 * same_) or not got[5]:      # 最合的在找的範圍的邊上、或根本疊不起來：真的中心在更外面（磁場沒有掃在中間）。重疊不到一半也可以，只要重疊的那一段 Ic 真的有變（v2.208.0）
        far = at(np.linspace(lo, hi, 1001), 0.3 * need)
        if far is None or far[2] in (0, len(far[0]) - 1) or not far[4] < 0.1 * far[5]:
            return None
        got = far
    cs, d, k, level, *_rest = got
    f = flipped(Ba, Bb, b, cs[k])
    here = np.abs(a - np.interp(Ba, Bb, b, left=np.nan, right=np.nan))
    return dict(B0=float(cs[k]), err=_flip_err(cs, d, k, Ba, w), curve=f, n=int(np.isfinite(d[k]).sum()), med=float(np.nanmedian(np.abs(a - f))), level=level,
                same=float(np.nanmedian(here)) if np.isfinite(here).any() else float("nan"))


def why_no_center(Ba, a, Bb, b, unit="", scale=1.0):
    """中心找不到的原因 → 一句話（v2.208.0）。正、負的 Ic 在真正的零磁場一樣大，兩條線交叉的地方就在中心附近：太靠近掃描的邊上，反過來只疊得到一小段。"""
    a, b = (np.where(np.asarray(y, float) > 0, y, np.nan) for y in (a, b))
    if min(np.isfinite(a).sum(), np.isfinite(b).sum()) < 8:
        return "描到的點太少，算不出來"
    d = a - np.interp(Ba, Bb[np.isfinite(b)], b[np.isfinite(b)], left=np.nan, right=np.nan)
    ok = np.flatnonzero(np.isfinite(d))
    if len(ok) < 8:
        return "正、負兩張的磁場範圍重疊太少，算不出來"
    lo, hi = float(Ba.min()), float(Ba.max())
    y = np.convolve(np.pad(d[ok], 1, mode="edge"), np.ones(3) / 3, "valid")
    c = float(Ba[ok[int(np.argmin(np.abs(y)))]])
    if min(c - lo, hi - c) > 0.25 * (hi - lo) or y.min() * y.max() > 0 and np.abs(y).min() > 0.2 * float(np.median(np.abs(y))):      # 交叉的地方在中間、或根本沒有交叉
        return "正、負反過來疊不起來（整條差一截、形狀不一樣，或中間重新降溫過），算不出來"
    side = c - lo < hi - c
    return (f"零磁場太靠近掃描的邊上（兩條線在 {c / scale:.3g} {unit} 附近一樣大），反過來只疊得到一小段，算不出來。"
            f"{'往下' if side else '往上'}多掃到 {(4 * c - (hi if side else lo)) / 3 / scale:.2g} {unit} 左右就有").replace("-", "−")


def _middle_of(y, w):
    """加權的中位數。"""
    i = np.flatnonzero(np.isfinite(y))
    i = i[np.argsort(y[i])]
    c = np.cumsum(w[i])
    return float(y[i[np.searchsorted(c, 0.5 * c[-1])]]) if len(i) else np.nan


def own_center(S, Icp, Icn, unit=""):
    """同一張裡正、負電流都有掃：磁場反過來疊得最合的中心（和描線、JDE 同一套）→ (中心, 誤差, 說明)；只有一種電流、疊不起來 → (None, None, 說明)。
    v2.205.0（建議 2「磁場中心 B₀ 每頁一致」）：以前每一頁拿自己的擬合當中心，有二極體效應、或根本不是干涉圖案時會偏好幾 mT（真的 −0.30，寫 −3.2、+2.6、−3.8）。"""
    S = np.asarray(S, float)
    a, b = (np.full(S.shape, np.nan) if y is None else np.asarray(y, float) for y in (Icp, Icn))
    if min(np.isfinite(a).sum(), np.isfinite(b).sum()) < 8:
        return None, None, "磁場中心 B₀：只有一種電流，單獨一張算不出來（有二極體效應時中央峰會偏一邊）。正、負兩張一起選「描出隨磁場變的 Ic」就有"
    o = np.argsort(S, kind="stable")
    S, a, b = S[o], a[o], b[o]
    fl = best_flip(S, a, S, b)
    if fl is None:
        return None, None, "磁場中心 B₀：" + why_no_center(S, a, S, b, unit)
    x, e, _dec = pm(fl["B0"], fl["err"])
    top = max(float(np.nanmax(a)), float(np.nanmax(b)))
    poor = fl["med"] > 0.1 * top and np.isfinite(fl["same"]) and fl["med"] > 0.35 * fl["same"]
    return (None if poor else fl["B0"]), fl["err"], f"磁場中心 B₀ = {x} ± {e} {unit}（正、負電流的 Ic 反過來疊得最合的地方，和「描出隨磁場變的 Ic」同一套）" \
        + ("　⚠ 疊不太起來，只當參考" if poor else "")


# ---------------------------------------------------------------- 找另一邊的那一張
def _scan(info):
    """清單記得的掃描範圍 → (電流的方向 1 / −1 / 0 = 兩邊都有, 最大 |I|, 磁場下限, 上限)；不知道 → None。"""
    cur = fld = None
    for name, r in (getattr(info, "ranges", None) or {}).items():
        if M.is_field(name, ""):
            fld = r
        elif "current" in name or M.symbol(name, "A").startswith("I"):
            cur = r
    if cur is None or fld is None:
        return None
    a, b = float(cur[0]), float(cur[1])
    top = max(abs(a), abs(b))
    if not top > 0:
        return None
    return (0 if min(abs(a), abs(b)) > 0.2 * top and a < 0 < b else 1 if b > -a else -1), top, float(fld[0]), float(fld[1])


def same_setup(r, info, loose=False):
    """同一種接法（core/devices.same_way）、同一個方向的磁場（v2.213.0）。"""
    from ..core.devices import same_way
    axis = lambda i: getattr(i, "field_axis", None)      # noqa: E731
    return (axis(r) == axis(info) or None in (axis(r), axis(info))) and same_way(getattr(r, "exp_name", ""), getattr(info, "exp_name", ""), loose)


def picked(app):
    """選的那幾筆；分成好幾筆量的當成一筆（core/beside，v2.219.0）。"""
    return BS.listed(app._selected_infos())


def every(app):
    """清單上的每一筆；分成好幾筆量的當成一筆。選起來的時候（select_run_ids）會整組選。"""
    return BS.listed(app.all_runs)


def scan_up(info):
    """清單記得的路徑 → 磁場往上掃 True、往下掃 False；來回掃、不知道 → None。"""
    for name, r in (getattr(info, "ranges", None) or {}).items():
        if M.is_field(name, "") and len(r) > 2 and r[2] and abs(r[2][-1] - r[2][0]) > 0.8 * abs(r[1] - r[0]) > 0:      # 頭尾差不多就是整段範圍（磁場的讀值會抖，不能只看有沒有折返點）
            return bool(r[2][-1] > r[2][0])
    return None


def came_from(info):
    """描述寫的磁場從哪裡過來（from 8mT）→ T；沒寫 → None。"""
    from .next_scan import came_from as f
    return f(info)


def gates(info):
    """描述裡寫的閘極電壓（BG_26=20V, TG_10=15V）→ (V_BG, V_TG)；沒寫 = (None, None)。"""
    from .ic_edges import gate_values
    return gate_values(getattr(info, "exp_name", "") or "")


def _alike_scan(info, r, me, mine):
    """r 和 info 是不是同樣條件的一張（磁場範圍、最大電流、溫度、閘極）→ 電流的方向（1／−1／0）；不是 → None。me = _scan(info)、mine = gates(info)。"""
    if not r.is_2d or r.condition != info.condition:
        return None
    got, span = _scan(r), max(me[3] - me[2], 1e-12)
    if got is None or abs(got[1] - me[1]) > 0.1 * me[1] or abs(got[2] - me[2]) > 0.1 * span or abs(got[3] - me[3]) > 0.1 * span:
        return None
    return got[0] if near_T(info.T_K, r.T_K) and gates(r) == mine and same_setup(r, info, True) else None


def find_partner(info, runs, far=40):
    """電流往另一邊掃、磁場範圍和最大電流一樣、溫度和閘極一樣的那一張（磁場往同一邊掃的先，再來描述寫的來路一樣的，再來 run 編號最近的）；沒有 → None。"""
    me = _scan(info)
    if me is None or me[0] == 0:
        return None
    best, mine = [], gates(info)
    for r in runs:
        gap = (scan_up(r) != scan_up(info), came_from(r) != came_from(info), abs(r.run_id - info.run_id))
        if gap[2] and gap[2] <= far and not (best and gap > best[0][0]) and _alike_scan(info, r, me, mine) == -me[0]:
            best = [w for w in best if w[0] == gap] + [(gap, r.run_id)]
    if len(best) < 2:
        return best[0][1] if best else None
    by, n = {r.run_id: r for r in runs}, 0                                    # 正、負、正、負連著重掃（27 28 29 30）：29 的前後一樣近 → 兩張兩張一組，看前面連著幾張一樣的（v2.199.0；以前 29 會配到 28）
    while info.run_id - n - 1 in by and _alike_scan(info, by[info.run_id - n - 1], me, mine) is not None:
        n += 1
    return max(b[1] for b in best) if n % 2 == 0 else min(b[1] for b in best)


def other_way(info, runs, far=40):
    """同樣的條件、磁場往另一邊掃的那一對（或正負都掃的一張）→ (run, …)；沒有 → ()。比往上、往下掃的中心用（v2.171.0）。
    只量了一種電流 → 那一張（v2.172.0）：和同一種電流、往這邊掃的那張比，整條移了多少，也推得出中心。"""
    me, up = _scan(info), scan_up(info)
    if me is None or up is None:
        return ()
    span, mine = max(me[3] - me[2], 1e-12), gates(info)
    same = []
    for r in runs:
        if not r.is_2d or r.condition != info.condition or scan_up(r) is not (not up) or abs(r.run_id - info.run_id) > far or not near_T(r.T_K, info.T_K) or gates(r) != mine:
            continue
        got = _scan(r)
        if got and abs(got[1] - me[1]) <= 0.1 * me[1] and abs(got[2] - me[2]) <= 0.1 * span and abs(got[3] - me[3]) <= 0.1 * span and same_setup(r, info):
            same.append((abs(r.run_id - info.run_id), got[0], r))
    for _gap, side, r in sorted(same, key=lambda q: q[:2]):
        if side == 0:
            return (r.run_id,)
        other = find_partner(r, [q[2] for q in same])
        if other is not None:
            return tuple(sorted((r.run_id, other)))
    return (min(same, key=lambda q: q[0])[2].run_id,) if same else ()


def add_other_way(app):
    """圖上方的一鍵：往另一邊掃的那一對（只有一種電流就那一張）也選起來，比往上、往下掃的中心差多少（磁滯）。"""
    infos = picked(app)
    more = other_way(infos[0], every(app)) if infos else ()
    if not more:
        app.status("沒有找到磁場往另一邊掃的：要同一組接點、同一個溫度、同一段磁場", "info")
        return
    app.select_run_ids(sorted({i.run_id for i in infos} | set(more)))
    app.features.select(NAME)
    app.status(f"加上磁場往另一邊掃的 run {'、'.join(map(str, more))}：文字結果最上面是往上、往下各自的中心", "ok")


add_other_way.offer = lambda app, text: text if picked(app) and other_way(picked(app)[0], every(app)) else None


def open_pair(app):
    """色圖上方的一鍵：選好正、負兩張，切到這個功能。選了好幾個溫度的，每一張都找它的另一邊（v2.167.0）。"""
    infos = picked(app)
    if not infos:
        return
    want = {i.run_id for i in infos}
    lone = []
    for i in infos:
        other = find_partner(i, every(app))
        if other is not None:
            want.add(other)
        elif (_scan(i) or (0,))[0] != 0:
            lone.append(i.run_id)
    if len(want) > len(infos):
        app.select_run_ids(sorted(want))
    app.features.select(NAME)
    if lone:
        app.status(("附近" if len(infos) == 1 else f"run {'、'.join(map(str, lone[:4]))} 附近") + "沒有找到電流往另一邊掃的那一張：在清單按住 Ctrl 自己點，就會疊在一起", "info")


def unpaired(infos):
    """選的裡面配不成對的（只掃一種電流、同一個溫度和閘極沒有另一邊，或另一邊已經和別張配了）→ [info…]。配法和 match_pairs 一樣。"""
    half = [(i, _scan(i)[0]) for i in infos if i.is_2d and _scan(i) is not None and _scan(i)[0] != 0]
    pos, neg, used = [i for i, s in half if s > 0], [i for i, s in half if s < 0], set()
    if len(pos) == len(neg) == 1:
        return []
    for a, b in sorted(((a, b) for a in pos for b in neg if near_T(a.T_K, b.T_K) and gates(a) == gates(b)),
                       key=lambda q: (scan_up(q[0]) != scan_up(q[1]), came_from(q[0]) != came_from(q[1]), abs(q[0].run_id - q[1].run_id))):
        if a.run_id not in used and b.run_id not in used:
            used |= {a.run_id, b.run_id}
    return [i for i, _s in half if i.run_id not in used]


def _missing(app):
    """沒有配成對的那幾張，清單裡找得到的另一邊 → ({run: 另一邊的 run}, [找不到的 info…])。"""
    infos = picked(app)
    mine, add, none = {i.run_id for i in infos}, {}, []
    for i in unpaired(infos):
        other = find_partner(i, [r for r in every(app) if r.run_id == i.run_id or r.run_id not in mine and r.run_id not in add.values()])
        if other is None:
            none.append(i)
        else:
            add[i.run_id] = other
    return add, none


def cross_infos(infos):
    """沒有配成對的裡面，只差在溫度標示的 I⁺、I⁻ → [(I⁺ 的 info, I⁻ 的 info)…]；「溫度不同也配成一對」打開時，溫度那一列要畫在一起。"""
    left = unpaired(infos)
    cand = []
    for a in left:
        for b in left:
            qa, qb = _scan(a), _scan(b)
            wide = max(qa[3] - qa[2], qb[3] - qb[2], 1e-12)
            if qa[0] > 0 > qb[0] and gates(a) == gates(b) and same_setup(a, b) and max(abs(qa[2] - qb[2]), abs(qa[3] - qb[3])) <= 0.1 * wide and abs(a.run_id - b.run_id) <= FAR_T:
                cand.append((abs(a.run_id - b.run_id), a.run_id, a, b))
    got, used = [], set()
    for _gap, _r, a, b in sorted(cand, key=lambda q: q[:2]):
        if a.run_id not in used and b.run_id not in used:
            used |= {a.run_id, b.run_id}
            got.append((a, b))
    return got


def add_missing(app):
    """「補上缺的另一邊」（v2.205.0）：只幫沒有配成對的那幾張找同一個溫度、電流往另一邊掃的，已經成對的不動。"""
    add, none = _missing(app)
    if add:
        app.select_run_ids(sorted({i.run_id for i in picked(app)} | set(add.values())))
    from ..core.common import fmt_T
    said = [f"補上 run {'、'.join(f'{o}（配 {r}）' for r, o in add.items())}"] if add else []
    said += [f"run {'、'.join(f'{i.run_id}' + (f'（{fmt_T(i.T_K)}）' if i.T_K is not None else '') for i in none[:4])} 附近沒有同一個溫度、電流往另一邊掃的那一張"] if none else []
    app.status("；".join(said) or "選的都配成對了", "ok" if add and not none else "info")


add_missing.offer = lambda app, text: text if _missing(app)[0] else None        # 清單裡找不到就不給這個按鈕


def find_sets(info, runs, by="T", most=16, far=40):
    """同一個樣品、同一段磁場，每個溫度各一對（正、負；正負都掃的一張自己就是一對）→ [(溫度, (run, …))]，照溫度排（v2.167.0）。
    by="T"：閘極和現在這張一樣、換了溫度的（沒有記溫度的不找）；by="gate"：同一個溫度、換了閘極的。同一個溫度（閘極）量了好幾次：用現在選的那一對，再來是磁場和現在這張往同一邊掃的，不然用最後量的。"""
    me = _scan(info)
    if me is None:
        return []
    span, mine = max(me[3] - me[2], 1e-12), gates(info)
    both, half = [], {1: [], -1: []}
    for r in runs:
        if not r.is_2d or r.condition != info.condition or (by == "T" and r.T_K is None) or (by != "T" and not near_T(r.T_K, info.T_K)):
            continue
        got = _scan(r)
        if got is None or abs(got[2] - me[2]) > 0.1 * span or abs(got[3] - me[3]) > 0.1 * span:
            continue
        if not same_setup(r, info, True):
            continue
        g = gates(r)
        if by == "T" and g != mine:
            continue
        if got[0] == 0:
            both.append((r.T_K, g, (r.run_id,)))
        else:
            half[got[0]].append((r, got[1], g))
    neg, near, used = {b[0].run_id: b for b in half[-1]}, [], set()
    for a, top, g in half[1]:
        for k in range(a.run_id - far, a.run_id + far + 1):                                  # 只看附近的編號：一千張也不用兩兩都比
            b = neg.get(k)
            if b is not None and g == b[2] and near_T(a.T_K, b[0].T_K) and abs(top - b[1]) <= 0.1 * top:
                near.append((scan_up(a) != scan_up(b[0]), abs(k - a.run_id), a.run_id, b[0].run_id, (a.T_K + b[0].T_K) / 2 if by == "T" else None, g))
    up, by_id = scan_up(info), {r.run_id: r for r in runs}
    for _way, _gap, i, k, T, g in sorted(near, key=lambda q: q[:4]):
        if i not in used and k not in used:
            used |= {i, k}
            both.append((T, g, tuple(sorted((i, k)))))
    out = []
    for T, g, ids in sorted(both, key=lambda q: (info.run_id not in q[2], any(scan_up(by_id[r]) != up for r in q[2]), -max(q[2]))):     # 現在選的那一對先放，再來往同一邊掃的、新的先放
        if not any(near_T(T, t) if by == "T" else g == t for t, _ in out):
            out.append((T if by == "T" else g, ids))
    return sorted(out[:most], key=lambda q: q[0] if by == "T" else tuple(-1e9 if x is None else x for x in q[0]))


def lone_temps(info, runs, most=8):
    """同一組接點、同一段磁場、同一個閘極，只量了一種電流的溫度 → [(溫度, run, 缺 "I⁺"／"I⁻", 另一邊還在量的 run 或 None)]，照溫度排（v2.189.0）。
    另一邊有量、但磁場範圍還沒到（從同一頭開始）→ 還在量。"""
    me = _scan(info)
    if me is None:
        return []
    have = [t for t, _ids in find_sets(info, runs, "T", most=64)]
    span, mine = max(me[3] - me[2], 1e-12), gates(info)
    full, short = [], []
    for r in runs:
        if not r.is_2d or r.condition != info.condition or r.T_K is None or any(near_T(r.T_K, t) for t in have):
            continue
        q = _scan(r)
        if q is None or q[0] == 0 or gates(r) != mine or not same_setup(r, info, True):
            continue
        ends = abs(q[2] - me[2]) <= 0.1 * span, abs(q[3] - me[3]) <= 0.1 * span
        if all(ends):
            full.append((r, q[0]))
        elif any(ends) and me[2] - 0.1 * span <= q[2] and q[3] <= me[3] + 0.1 * span:
            short.append((r, q[0]))
    out = []
    for r, side in sorted(full, key=lambda q: -q[0].run_id):
        if any(near_T(r.T_K, t[0]) for t in out) or any(o is not r and s == -side and near_T(o.T_K, r.T_K) for o, s in full):
            continue
        busy = max((o.run_id for o, s in short if s == -side and near_T(o.T_K, r.T_K)), default=None)
        out.append((r.T_K, r.run_id, "I⁻" if side > 0 else "I⁺", busy))
    return sorted(out, key=lambda q: q[0])[:most]


def _sets(app, by):
    infos = picked(app)
    return find_sets(infos[0], every(app), by) if infos else []


def _named(got, k):
    """find_sets 的第 k 個叫什麼（寫在按鈕上）：2.1 K；閘極只寫有換的那一個：BG 5 V。"""
    v = got[k][0]
    if not isinstance(v, tuple):
        return f"{v:.3g} K"
    return "、".join(f"{n} {v[j]:g} V".replace("-", "−") for j, n in enumerate(("BG", "TG")) if v[j] is not None and len({q[0][j] for q in got}) > 1)


def _opener(by, what, miss):
    """圖上方的一鍵：每個溫度（閘極）都疊上來——正、負各一張，一次選好。找得到兩個以上才給按鈕，寫幾個。"""
    def go(app):
        got = _sets(app, by)
        if len(got) < 2:
            app.status(miss, "info")
            return
        app.select_run_ids(sorted(r for _v, ids in got for r in ids))
        app.features.select(NAME)
        app.status(f"疊了 {len(got)} 個{what}" + (f"：{got[0][0]:.3g} ~ {got[-1][0]:.3g} K" if by == "T" else ""), "ok")

    def offer(app, text):
        n = len(_sets(app, by))
        return f"{text}（{n} 個）" if n > 1 else None
    go.offer = offer
    return go


def stay(fn):
    """別的頁面借用這裡的一鍵（加上另一邊電流的、疊上別的溫度）：選好之後回到原本那一頁，不要跳到描線這一頁（v2.181.0）。"""
    def go(app):
        name = app.current[app.category].name
        fn(app)
        if app.current[app.category].name != name:
            app.features.select(name)
    if hasattr(fn, "offer"):
        go.offer = fn.offer
    return go


def _stepper(by, what):
    """圖上方的一鍵：換成下一個溫度（閘極）的那一對，看色圖上的線有沒有描對；最後一個之後回到第一個（v2.168.0）。"""
    def at(app):
        got, ids = _sets(app, by), {i.run_id for i in picked(app)}
        now = next((k for k, (_v, r) in enumerate(got) if ids & set(r)), -1)
        return got, (now + 1) % max(len(got), 1)

    def go(app):
        got, k = at(app)
        if len(got) < 2:
            return
        app._ic_step = (by, frozenset(got[k][1]))                           # 正在一個一個看：「看下一個」放第一顆，同一個位置一直按
        app.select_run_ids(sorted(got[k][1]))
        app.features.select(NAME)
        app.status(f"{_named(got, k)}（第 {k + 1} 個，共 {len(got)} 個{what}）", "ok")

    def offer(app, text):
        got, k = at(app)
        return f"{text}：{_named(got, k)}" if len(got) > 1 else None
    go.offer = offer
    go.first = lambda app: getattr(app, "_ic_step", None) == (by, frozenset(i.run_id for i in picked(app)))
    return go


open_all = _opener("T", "溫度", "沒有找到別的溫度：要同一組接點、同一段磁場、同一個閘極電壓，而且那一筆有記溫度（描述裡寫 T_1.6K 也可以）")
open_gates = _opener("gate", "閘極電壓", "沒有找到別的閘極電壓：要同一組接點、同一段磁場、同一個溫度，描述裡寫 BG_26=20V 這樣")
next_T, next_gate = _stepper("T", "溫度"), _stepper("gate", "閘極電壓")


def _look_at(runs, name, by):
    """疊了好幾個 → 只選其中一對：回到有色圖的樣子，看線有沒有描對。"""
    def go(app):
        app._ic_step = (by, frozenset(runs))
        app.select_run_ids(sorted(runs))
        app.status(f"{name}：色圖上是描出來的線。換別的：圖上方「看下一個…」，或在清單選", "ok")
    return go


def use_line(app):
    """描出來的這條線拿去算：切到「切換電流 Ic vs B」，切換電流用這條線（手動移過、排除過的都算）。選了兩張時用第一張。"""
    from ._common import IC_TRACE_M
    app.features.select("切換電流 Ic vs B（磁場）")
    app.set_params({"ic_method": IC_TRACE_M}, "切換電流改用「描出隨磁場變的那條」（Ctrl+Z 復原）")


def swept_up(q):
    """這一張磁場是往上掃的（True）、往下掃（False）；看不出來 → None。"""
    b = q["m"].slow_1d if q is not None else ()
    return bool(b[-1] > b[0]) if len(b) > 1 else None


def same_state(a, b):
    """兩張是不是同一個溫度、閘極、同一種接法、同一個方向的磁場（平均重掃的、和前一張比的時候用）。"""
    return bool(near_T(a["it"].T, b["it"].T) and gates(a["it"].info) == gates(b["it"].info) and same_setup(a["it"].info, b["it"].info))


def group_way(g):
    """一組的掃場方向：1 往上、−1 往下、0 = 正負兩張方向不一樣。"""
    way = {swept_up(q) for q in g if q is not None} - {None}
    return 0 if len(way) != 1 else 1 if way.pop() else -1


WAY = {1: "往上掃", -1: "往下掃"}
LEG = {True: "切換", False: "退回", None: ""}


def group_leg(g):
    """一組的電流怎麼掃：True = 都從 0 往外（切換電流）、False = 都從最大往 0（退回超導的電流）、None = 一邊一種。"""
    got = {bool(q["out"]) for q in g if q is not None}
    return got.pop() if len(got) == 1 else None


def match_pairs(pos, neg):
    """選了好幾張：正、負怎麼配成一對——同一個溫度、同一個閘極電壓裡，電流一樣往外掃（切換）、或一樣往回掃（退回）的優先（v2.207.0），再來是同一筆、磁場往同一邊掃的、run 編號最近的；一張只用一次。"""
    got, used = [], set()
    for a, b in sorted(((a, b) for a in pos for b in neg if near_T(a["it"].T, b["it"].T) and gates(a["it"].info) == gates(b["it"].info)),
                       key=lambda q: (not same_setup(q[0]["it"].info, q[1]["it"].info, True), q[0].get("out") != q[1].get("out"), q[0]["run"] != q[1]["run"], swept_up(q[0]) != swept_up(q[1]), came_from(q[0]["it"].info) != came_from(q[1]["it"].info), abs(q[0]["run"] - q[1]["run"]), q[0]["run"])):
        if id(a) not in used and id(b) not in used:
            used |= {id(a), id(b)}
            got.append((a, b))
    return got


USE = ("最先跳的（第一個 Ic，很小的峰也算）", "主要跳上去的（第二個 Ic）", "不分兩種（v2.204 以前的描法，只有一條）")      # 用哪一個 Ic（v2.205.0，使用者 2026-12-30：「這邊有那種很小的 peak 其實也是需要被判讀到的 Ic」「所以這邊會有兩種 IC」）


def _old_use(saved, whole):
    """以前存的結果檔沒有「用哪一個 Ic」→ 照以前只有一條的描法，數字才對得上。"""
    return USE[2] if whole else None
FAR_T = 6                # 溫度標示不一樣的要配成一對：run 編號最多差多少


def cross_pairs(pos, neg, far=FAR_T):
    """溫度標示不一樣、其他都一樣（同一組接點、同一個閘極、同一段磁場、run 編號相近）的 I⁺、I⁻ → [(I⁺, I⁻)…]（v2.205.0）。
    只給「溫度不同也配成一對」用：平常不配，混了兩個溫度的 ΔI 不能直接當成一個溫度的。"""
    span = lambda q: (float(np.min(q["B"])), float(np.max(q["B"])))      # noqa: E731

    def alike(a, b):
        (l1, h1), (l2, h2) = span(a), span(b)
        wide = max(h1 - l1, h2 - l2, 1e-12)
        return gates(a["it"].info) == gates(b["it"].info) and same_setup(a["it"].info, b["it"].info) and abs(l1 - l2) <= 0.1 * wide and abs(h1 - h2) <= 0.1 * wide and abs(a["run"] - b["run"]) <= far
    got, used = [], set()
    for a, b in sorted(((a, b) for a in pos for b in neg if alike(a, b)), key=lambda q: (abs(q[0]["run"] - q[1]["run"]), q[0]["run"])):
        if id(a) not in used and id(b) not in used:
            used |= {id(a), id(b)}
            got.append((a, b))
    return got


def two_temps(a, b):
    """這一對的溫度標示不一樣 → "400 mK／300 mK"（I⁺ 的在前面）；一樣、沒有標 → 空白。"""
    from ..core.common import fmt_T
    return "" if near_T(a["it"].T, b["it"].T) else f"{fmt_T(a['it'].T)}／{fmt_T(b['it'].T)}"


def group_colors(groups, items):
    """一組一個顏色，用清單的顏色：漸層的取每一對的第一個、一個一個輪的取連續的——看哪一種彼此分得最開。"""
    from matplotlib.colors import to_rgb
    ways = [[next(q for q in g if q is not None)["it"].color for g in groups], [it.color for it in items][:len(groups)]]

    def apart(cols):
        c = np.array([to_rgb(x) for x in cols])
        return min((float(np.linalg.norm(c[i] - c[j])) for i in range(len(c)) for j in range(i)), default=0.0) if len(c) == len(groups) else -1.0
    return max(ways, key=apart)


def text_table(rows, gap="  "):
    """[[字…]…] → 對齊的幾行字（中文字算兩格）。"""
    from unicodedata import east_asian_width
    size = lambda t: sum(2 if east_asian_width(ch) in "WF" else 1 for ch in t)      # noqa: E731
    wide = [max(size(r[k]) for r in rows) for k in range(len(rows[0]))]
    return [gap.join(t + " " * (w - size(t)) for t, w in zip(r, wide)).rstrip() for r in rows]


def vary(groups):
    """這幾組差在哪裡 → ([每一組的值], 軸名稱, [每一組的名字])：溫度、閘極；都一樣就用 run 編號。磁場有往上、也有往下掃的，名字後面加 ↑ ↓（v2.171.0）。"""
    x, lab, names = _vary(groups)
    leg = [group_leg(g) for g in groups]
    if True in leg and False in leg:                                        # 往上、往下各一張：切換配切換、退回配退回（v2.207.0）
        if lab == "run" and len(leg) == 2:
            return x, lab, [LEG[k] + "電流" for k in leg]
        names = [f"{n} {LEG[k]}".rstrip() for n, k in zip(names, leg)]
    way = [group_way(g) for g in groups]
    if lab == "run" and sorted(way) == [-1, 1]:                            # 同一個溫度，往上、往下各一對：直接寫方向
        return x, lab, [WAY[w] for w in way]
    if 1 in way and -1 in way:
        names = [n + {1: " ↑", -1: " ↓", 0: ""}[w] for n, w in zip(names, way)]
    return x, lab, names


def _vary(groups):
    from ..core.common import fmt_T
    T = [[q["it"].T for q in g if q is not None and q["it"].T is not None] for g in groups]
    T = [sum(t) / len(t) if t else None for t in T]                         # 正、負兩張的平均
    if None not in T and not near_T(max(T), min(T), 0.02):
        for k in (3, 4, 6):
            name = [fmt_T(float(f"{t:.{k}g}")) for t in T]
            if len(set(name)) == len(name):
                break
        return T, "T (K)", name
    vg = [gates(next(q for q in g if q is not None)["it"].info) for g in groups]
    for k, name in enumerate(("V_BG", "V_TG")):
        v = [q[k] for q in vg]
        if None not in v and max(v) > min(v):
            return v, f"{name} (V)", [f"{name[2:]} {x:g} V".replace("-", "−") for x in v]
    r = [next(q for q in g if q is not None)["run"] for g in groups]
    from ..core.runfilter import tell_apart
    say = tell_apart([next(q for q in g if q is not None)["it"].info for g in groups])      # 接點不一樣、描述裡寫的別的字（v2.174.0）
    names = [say.get(x) or f"run {x}" for x in r]
    return r, "run", names if len(set(names)) == len(names) else [f"run {x}" for x in r]


# ---------------------------------------------------------------- 參數（別的功能的「切換電流怎麼找」也用這一套：shared）
def trace_params(when=None, needs=""):
    """描線的參數。when：別的功能只在「切換電流怎麼判斷」選了這個方法時才用得到。"""
    def kw(also=None, why=""):
        out = dict(shared=True)
        if when is not None or also is not None:
            out.update(active=lambda p: (when is None or when(p)) and (also is None or also(p)), needs=why or needs)
        return out
    return [
        P("tr_by", "照什麼描", BY[0], BY, section=FIND,
          tip="dV/dI 的峰：整張圖一起挑一條連續的亮線，跳得明顯的地方最準。原始的 V：每個磁場從 I = 0 往外，V 剛離開零電壓的那一點，慢慢抬起來的地方也描得到", **kw()),
        P("tr_use", "用哪一個 Ic", USE[0], USE, section=FIND, missing=_old_use,
          tip="有些磁場會先跳一小步（dV/dI 上很小的峰）、再整個跳上去，就有兩個 Ic。最先跳的：小台階；沒有小台階的磁場就是主要那一跳。主要跳上去的：電壓跳最多的那一條。"
              "小台階要前後三個磁場、一半以上在差不多的電流也有才算，只有自己那個磁場有的是跳點。沒有小台階的圖，兩種一樣。主要那一跳停在固定的電流、不隨磁場變的不會畫出來，要看就在這裡選第二個。不分兩種：以前的描法，一條線可能一段是第一個、一段是第二個；以前存的結果檔照這樣算", **kw()),
        P("tr_static", "不理不隨磁場變的橫線", True, section=FIND,
          tip="同一個電流、六成以上的磁場都有亮線 = 不隨磁場變（引線、接點自己的轉變），不是要描的。要描的那條本來就很平時關掉", **kw()),
        P("tr_lo", "只在這段 |I| 找：從（空白 = 不限）", "", section=FIND, tip="照圖上電流軸的單位，例如 50", **kw()),
        P("tr_hi", "只在這段 |I| 找：到（空白 = 不限）", "", section=FIND, tip="照圖上電流軸的單位，例如 360（描到別條線上去時用）", **kw()),
        P("tr_keep", "亮線要多清楚才描", 2.0, section=FIND,
          tip="前後幾個磁場的平均清楚程度。尾巴描到雜訊上就調大（2.5～3），描得太短就調小（1.5）", **kw(lambda p: p.get("tr_by") != BY[2], "「照什麼描」有 dV/dI")),
        P("tr_on", "原始的 V 停在哪裡", ONSET[0], ONSET, section=FIND,
          tip="主要跳上去：整張圖一起看，挑一條連續的線；跳之前不到一成的一點點電壓不算。剛離開零電壓：每個磁場自己看，最敏感，"
              "但是跳之前有慢慢抬起來的電壓、或放大器在飄的時候，隔壁磁場會差很多（v2.170.0 以前都是這一種）", **kw(lambda p: p.get("tr_by") != BY[1], "「照什麼描」有原始的 V")),
        P("tr_at", "原始的 V 讀在哪裡", AT[0], AT, section=FIND,
          tip="前一點：剛開始跳起來的那一點，還在零電壓的最後一點（轉折點）。真正的在它和下一點之間，平均少半格電流。校正後：一格跳上去的取兩點的中間；"
              "慢慢抬起來的，用抬起來那一小段往回推到零電壓，不會跟著雜訊跑", **kw(lambda p: p.get("tr_by") != BY[1], "「照什麼描」有原始的 V")),
        P("tr_k", "V 離開零電壓多少才算（× 雜訊）", 6.0, section=FIND,
          tip="連續三點都超過才算。雜訊大、太早就跳起來時調大（10）；想看更早抬起來的地方調小（4）", **kw(lambda p: p.get("tr_by") != BY[1], "「照什麼描」有原始的 V")),
        P("tr_exclude", "排除的點（圖上點一下就會加進來）", "", section=FIX, tip="在色圖或上面的圖點一下描錯的點 = 排除（不留記號，Ctrl+Z 復原）；斜著拖一個框一次排除一段", **kw()),
        P("tr_fix", "手動移過的點（圖上把點上下拖就會加進來）", "", section=FIX, tip="移過的點變成 ◆，再點一下用 ↑ ↓ 細調；右鍵恢復自動", **kw()),
    ]


def _warm(items, p, progress):
    """背景先描好、固定磁場的 IV 先讀好（畫圖的時候直接拿）：選很多個溫度時畫面不會停住。"""
    fs, got = load_view(items[0]).f_scale or 1.0 if items else 1.0, []
    for k, it in enumerate(items):
        progress(k, len(items), f"描線 run {it.run_id}")
        item_parts(sharp(it).map2d(), p, fs, it.run_id)
    from ._leave import warm
    warm(items)                                                          # 大的那一跳之前電壓先離開 0 的地方（v2.227.0）
    p = own_lines(items, p, fs)
    for it in items:
        m = sharp(it).map2d()
        got += [dict(q, it=it, run=it.run_id, m=m) for q in item_parts(m, p, fs, it.run_id)]
        LM.missed(it, p)                                                  # 哪些磁場電流沒掃到（v2.206.0）
    if len(got) <= 4:
        for q in got:
            SM.shape_of(q)                                                # 第一步的樣子：有小台階的才算
    pos, neg = [q for q in got if q["side"] > 0], [q for q in got if q["side"] < 0]
    if pos and neg:                                                       # 電流零點（v2.206.0）：畫圖的時候直接拿
        I0.look([(pos[0], neg[0])] if len(got) == 2 else match_pairs(pos, neg))
    book = getattr(items[0], "book", None) if items else None
    if p.get("tr_iv") and book is not None:
        from .fixed_iv import find
        for r in find([it.info for it in items], book.runs):
            book.load(r.run_id)
    FL.between(items)                                                       # 冷凍機 log 在背景先看好（v2.184.0）
    FL.off_label(items)                                                 # 標的溫度對不對（v2.191.0）


def item_parts(m, p, fs, run=None):
    """一張 2D → 每一邊一份：side_map 的 + trace 的 + 手動移過、排除的（raw_ / moved_ / off_）。fs：畫面上的電流單位（tr_lo、tr_hi 用）；run = None：不看手動改的。"""
    fixed, gone = (parse_marks(p.get("tr_fix")), parse_marks(p.get("tr_exclude"))) if run is not None else ({}, {})
    lo, hi = (None if x is None else abs(x) * fs for x in (to_float(p.get("tr_lo")), to_float(p.get("tr_hi"))))
    static, keep, k = bool(p.get("tr_static", True)), float(p.get("tr_keep") or 2.0), float(p.get("tr_k") or 6.0)
    first = p.get("tr_on", ONSET[0]) == ONSET[1]
    lock, out, i0, flat_ = is_slope(m), [], I0.value(p, fs, run), p.get("tr_own") or ()
    bare = EO.plain(m)                                                       # 每個磁場的電流點不一樣多的（v2.218.0）：色圖畫沒有加雜訊的那一份
    bare = halves(bare) if bare is not m else {}
    for side, h in halves(m).items():
        s = dict(side_map(h, side, odd=not lock), flat=getattr(m, "flat", None), field=m.slow.unit == "T")
        D, gm = _slope(s["g"], s["V"], lock)
        own = (run, side) in flat_
        key = (_fingerprint(s["g"], s["B"], s["V"]), lock, static, lo, hi, keep, k, first, s["flat"], s["field"]) + (own,) * own
        t = dict(_cached(key, lambda: _find(s, D, gm, lock, static, lo, hi, keep, k, first, own), _FOUND, 300), D=D, gm=gm)
        t["owned"], t["raw_ac"] = own, lock and pre_order(m) != 1             # lock-in 還沒除以交流激發：形狀對，大小不是 Ω
        if side in bare:
            q = side_map(bare[side], side, odd=not lock)
            t["show"] = _slope(q["g"], q["V"], lock)[0]
        t.update(SM.kinds(t, float(np.median(np.diff(s["g"]))), SM.which(p)))      # 兩種 Ic：最先跳的、主要跳上去的（v2.205.0）
        t["bands"] = SM.bands(t, float(np.median(np.diff(s["g"]))))
        if (t["short"] == 2).any():                                          # 主要那一跳在掃到的電流之外的磁場：主要那一條空著
            for key in ("v", "d", "other_v", "other_d"):
                t[key] = np.where(np.asarray(t[key], float) > s["g"][-1] * (1 + 1e-9), np.nan, t[key])
        t["beyond"] = LM.few((t["short"] > 0) & ~np.isfinite(np.asarray(t["v"], float)) & ~np.isfinite(np.asarray(t["d"], float)))      # 電流沒掃到 Ic 的磁場
        skip = int(getattr(m, "first", 0))                                    # 只用了整張圖的一段（磁場來回掃）：第幾條照整張圖算（v2.213.0）
        idx = h["idx"][s["row"]]
        home = [(run, int(r) + skip) for r in s["row"]] if not m.src else list(zip(m.src["run"][idx].tolist(), m.src["pos" if side > 0 else "neg"][idx].tolist()))      # 每一條是哪一筆的第幾條（好幾筆接成一張的各記各的，v2.219.0）
        where = {w: j for j, w in enumerate(home)}

        def marks(book, kind, sw=t["swap"], side=side, where=where):
            """手動改的 → {這張圖的第幾條: 值}。"""
            return {where[r_, r]: a for on in (False, True) for r_ in dict.fromkeys(w[0] for w in where) for r, a in book.get((r_, side, kind + "s" * on), {}).items()
                    if (r_, r) in where and sw[where[r_, r]] == on}
        for kind in KINDS:
            y = np.array(t[kind])
            if kind == "v" and p.get("tr_at") == AT[1]:
                y = y + t["mid"]
            put = {j: a for j, a in marks(fixed, kind).items() if a is not None}
            for j, a in put.items():
                y[j] = a
            off = [j for j in marks(gone, kind) if np.isfinite(y[j])]
            t["raw_" + kind] = np.array(y)
            y[off] = np.nan
            t[kind], t["moved_" + kind], t["off_" + kind] = y, sorted(set(put) - set(off)), off
        t["mid_on"] = p.get("tr_at") == AT[1]
        t["fill"], t["no_fill"] = _fill(t, s["g"]) if p.get("tr_fill") else (np.zeros(len(t["d"]), bool), "")
        t["d"] = np.where(t["fill"], t["v"], t["d"])
        t.update(I0.shift(t, side, i0))                                      # 扣掉電流零點（v2.206.0）：以下都是樣品真的電流
        t["dead"] = t["dead"] & ~np.isin(np.arange(len(t["v"])), t["moved_v"])      # 沒有超導的磁場 Ic 就是 0（自己拖過的照自己的）
        for key in ("v", "raw_v") if i0 else ():
            t[key] = np.where(t["dead"] & np.isfinite(t[key]), 0.0, t[key])
        out.append(dict(dict(s, g=s["g"] + t["i0"]) if i0 else s, **t, side=side, lock=lock, idx=idx, row=np.array([w[1] for w in home]), **(dict(run_at=np.array([w[0] for w in home])) if m.src else {})))
    if len(out) == 2:                                                        # 從 −5 掃到 +500 μA：負的那邊只沾到一點點、什麼都沒有，不能當成一張 I⁻（會和自己配成一對，真的 I⁻ 那張就沒有人配）
        out = [q for q, o in (out, out[::-1]) if q["g"][-1] > 0.2 * o["g"][-1] or np.isfinite(q["v"]).any() or np.isfinite(q["d"]).any()]
    return out


def torn(q):
    """畫線的時候（gapless）：哪幾個磁場是自己刪的（再寬也接起來）、哪幾個不能接過去（電流沒掃到 Ic、那裡沒有超導）。"""
    n = len(q["B"])
    flag = lambda key: np.asarray(q[key], bool) if len(q.get(key, ())) == n else np.zeros(n, bool)      # noqa: E731
    return dict(gone=np.isin(np.arange(n), [*q.get("off_v", ()), *q.get("off_d", ())]), stop=flag("beyond") | flag("dead"))


def by_hand(parts):
    """手動拿掉的點 → {run: 幾個磁場}（Result.taken，v2.217.0）。平均過的拆回每一張；兩種描法拿掉同一個磁場只算一次。"""
    out = {}
    for q in (m for q in parts for m in AV.members(q)):
        for r in MG.origin(q)[sorted({*q.get("off_v", ()), *q.get("off_d", ())})]:      # 接起來的：各算各的
            out[int(r)] = out.get(int(r), 0) + 1
    return out


def tracer(p, fs):
    """→ trace(一邊的 side_map) = 描一次、分兩種 Ic（不看手動改的）；給重掃的先平均電壓再找小台階用（v2.213.0）。"""
    lo, hi = (None if x is None else abs(x) * fs for x in (to_float(p.get("tr_lo")), to_float(p.get("tr_hi"))))
    how = (False, bool(p.get("tr_static", True)), lo, hi, float(p.get("tr_keep") or 2.0), float(p.get("tr_k") or 6.0), p.get("tr_on", ONSET[0]) == ONSET[1])

    def one(s):
        t = _cached(("pool", _fingerprint(s["g"], s["B"], s["V"]), *how[1:]), lambda: trace(s, *how), _FOUND, 300)
        return dict(t, **SM.kinds(t, float(np.median(np.diff(s["g"]))), SM.which(p)))
    return one


def own_lines(items, p, fs):
    """選的裡面，有一邊的 Ic 在這段磁場完全不變（圓頂的頂很平、磁場只掃到一邊），配成一對的另一邊會變 → 那條平的就是它的 Ic：參數多記 tr_own = {(run, 哪一邊)}（v2.208.0）。
    單獨一張、兩邊都不變的照舊不描（分不出是接面還是引線）。以前這種一對，不變的那邊描到的是跳之前的一點點電壓：真的 318 寫 104 μA，一個字都沒有提。"""
    from ..core.registry import sharp
    parts = [dict(q, it=it, run=it.run_id) for it in items for q in item_parts(sharp(it).map2d(), p, fs, it.run_id)] if p.get("tr_static", True) else []
    seen = lambda q: max(np.isfinite(q[k]).mean() for k in KINDS)      # noqa: E731
    own = frozenset((q["run"], q["side"]) for q in parts if q["still"] is not None and seen(q) < 0.9 and any(
        r["side"] != q["side"] and seen(r) > 0.5 and near_T(q["it"].T, r["it"].T) and gates(q["it"].info) == gates(r["it"].info) for r in parts))
    return dict(p, tr_own=own) if own else p


def flat_all(q):
    """這一張在這段磁場裡 Ic 都一樣（第一次跳上去的地方就是那條不動的線），而且描得到（v2.208.0）。"""
    y = q["v"][np.isfinite(q["v"])]
    return q.get("still") is not None and len(y) > 0.5 * len(q["v"]) and float(np.percentile(y, 95) - np.percentile(y, 5)) < 0.1 * float(np.median(y))


def own_words(parts, fs, unit):
    """Ic 在這段磁場完全不變、照樣拿來比的那幾張 → 一行說明（v2.208.0）。"""
    got = {}
    for q in parts:
        if flat_all(q):
            got.setdefault(f"{np.nanmedian(q['v']) / fs:.3g}", []).append(f"run {q['run']}（I {'>' if q['side'] > 0 else '<'} 0）")
    return [f"{'、'.join(dict.fromkeys(who))}：這段磁場裡 Ic 都一樣（{v} {unit}）。照樣拿來比；是接面自己的還是引線（bulk）的，要多掃到 Ic 會變小的磁場才分得出來" for v, who in got.items()]


def _fill(t, g):
    """dV/dI 的亮線描不到的磁場，用原始的 V 補（v2.171.0）→ (哪幾個磁場是補的, 不能補的理由)。
    兩種都描得到的地方要對得起來才補：差太多表示描的不是同一條線。自己排除掉的那幾點不補回來。"""
    both = np.isfinite(t["d"]) & np.isfinite(t["v"])
    lack = ~np.isfinite(t["d"]) & np.isfinite(t["v"])
    lack[t["off_d"]] = False
    if not lack.any() or both.sum() < 5:
        return np.zeros(len(lack), bool), ""
    gap = float(np.median(np.abs(t["d"] - t["v"])[both]))
    if gap > max(3.0 * float(np.median(np.diff(g))), 0.05 * float(np.median(t["d"][both]))):
        return np.zeros(len(lack), bool), "兩種描法差太多，描的可能不是同一條線"
    return lack, ""


def pid_at(q, j, kind):
    """這條線第 j 點的 id（接了補掃的：那一點自己的 run；平均過的：離其他幾張最遠的那一張的，v2.196.0）。"""
    if "far" in q:
        return point_id(int(q["far"][kind][0][j]), q["side"], int(q["far"][kind][1][j]), kind, q["far"][kind][2][j])
    return point_id(int(q["run_at"][j]) if "run_at" in q else q["run"], q["side"], q["row"][j], kind, q["swap"][j])


def line_id(q):
    """這條線在 names、call 裡的鑰匙：「60+」「60-」（接起來的用第一筆的）。"""
    return f"{int(q['run'])}{'+' if q['side'] > 0 else '-'}"


def spikes(parts, line, names, ss, fs, bu, unit):
    """單獨突出的點 → (一行提醒或 [], [id…])。line(q) → (每個磁場的 Ic, 每一點是哪一種描法)；names：{"60+": 名字}（v2.193.0）。
    兩種高度輪流出現的磁場另外寫一行，不列進要刪的（v2.209.0）。旁邊的磁場都先跳一小步、只有它沒有的（Ic 就是主要那一跳）：是真的量到的，不說是描錯（v2.212.0）。"""
    out, ids, both, bare = [], [], [], []
    for q in parts:
        y, kind = line(q)
        step = float(np.median(np.diff(q["g"])))
        got, turn = J.in_turns(y, J.spikes(y, step), step)
        n = line_id(q)
        called = names.get(n) or f"run {q['run']}{n[-1]}"
        if turn:
            at, pair = np.sort(q["B"][[j for j, _b in turn]]) / ss, np.sort([(float(y[j]), float(b)) for j, b in turn], axis=1) / fs
            both.append(f"{called} 在 " + (f"{at[0]:.3g} ~ {at[-1]:.3g} {bu}" if len(at) > 1 else f"{at[0]:.3g} {bu} 附近").replace("-", "−") + f"（約 {np.median(pair[:, 0]):.3g} 和 {np.median(pair[:, 1]):.3g} {unit}）")
        if not got:
            continue
        ids += [pid_at(q, j, kind[j]) for j, _base in got]
        two = np.asarray(q["two"], bool) if SM.has(q) and q["use"] == 1 and len(q["two"]) == len(y) else np.zeros(len(y), bool)
        plain = [(j, base) for j, base in got if y[j] > base and not two[j] and two[max(j - 3, 0):j + 4].sum() >= 3]
        for some, where in ((plain, bare), ([w for w in got if w not in plain], out)):
            if some:
                where.append(f"{called} 在 " + "、".join(f"{q['B'][j] / ss:.3g} {bu}（{y[j] / fs:.3g}，旁邊約 {base / fs:.3g} {unit}）".replace("-", "−") for j, base in some[:4]) + (f" 等 {len(some)} 點" if len(some) > 4 else ""))
    told = ["兩種高度輪流出現：" + "；".join(both) + "。附近的磁場也有一樣的兩種高度，比較像兩種狀態在換，不是描錯，沒有列進單獨突出的點"] if both else []
    if bare:
        told += ["只有這幾個磁場沒有先跳那一小步，Ic 就是主要那一跳：" + "；".join(bare) + "。是真的量到的，不是描錯；不想畫就按圖上方「刪掉單獨突出的點」"]
    if not out:
        return told, ids
    return told + ["⚠ 單獨突出的點（只有一、兩個磁場這樣，前後都在原來的高度）：" + "；".join(out) + "。多半是那一次提早跳、或描錯；不要的話按圖上方「刪掉單獨突出的點」，或在圖上點一下那一點"], ids


def _ids(app):
    return [t.strip() for t in str(app.current_param("tr_exclude") or "").split(",") if t.strip()]


def drop(ids):
    """一鍵：這幾點刪掉（Ctrl+Z 復原）。"""
    def go(app):
        app.set_params({"tr_exclude": ", ".join(dict.fromkeys(_ids(app) + ids))},
                       f"刪掉單獨突出的 {len(ids)} 點（Ctrl+Z 或「↺ 放回刪掉的點」復原）")
    return go


def put_back(runs):
    """一鍵：現在選的這幾筆刪掉的點全部放回（別筆的不動）。"""
    def go(app):
        app.set_params({"tr_exclude": ", ".join(t for t in _ids(app) if not (_PID.match(t) and int(_PID.match(t)[1]) in runs))},
                       "刪掉的點全部放回了（Ctrl+Z 復原）")
    return go


def fix_actions(parts, ids):
    """圖上方的按鈕：刪掉單獨突出的點、放回刪掉的點。"""
    parts = [m for q in parts for m in AV.members(q)]
    gone = sum(len(q["off_v"]) + len(q["off_d"]) for q in parts)
    return ([(f"刪掉單獨突出的點（{len(ids)}）", drop(ids))] if ids else []) + ([(f"↺ 放回刪掉的點（{gone}）", put_back({int(q["run"]) for q in parts}))] if gone else [])


def reading(q, kind):
    """一邊的描線（"v"／"d"）→ (校正到真正的 Ic 還要加多少, ± 多少)（A）。dV/dI 的峰本來就在兩點中間；手動移過的點照你放的。
    ±：讀數的誤差、點和點之間的隨機跳動，取大的（v2.192.0：以前只有讀數的，跳動大的樣品會寫得太小）。"""
    if "sure_" + kind in q:                                                  # 平均過的（`_average.py`）：那裡已經照幾張之間真的差多少算好
        return q["more_" + kind], q["sure_" + kind]
    half = 0.5 * float(np.median(np.diff(q["g"])))
    hand = np.isin(np.arange(len(q["B"])), np.asarray(list(q["moved_" + kind]), int))
    if kind == "d":
        fill = np.asarray(q["fill"], bool)
        a, b = np.where(fill, q["mid"], 0.0), np.where(fill, q["err"], half)
    else:
        a, b = q["mid"], q["err"]
    more = np.where(hand | ~np.isfinite(a) | q["mid_on"], 0.0, a)
    y, low = np.asarray(q[kind], float) + more, np.asarray(q.get("swap", np.zeros(len(a), bool)), bool)
    jump = np.where(low, RE.scatter(y[low]), RE.scatter(y[~low])) if low.any() and not low.all() else RE.scatter(y)      # 兩種 Ic 接起來的：小台階那一段跳得比較多，不要算到別的磁場去（v2.205.0）
    return more, np.maximum(np.where(hand | ~np.isfinite(b), half, b), jump)


def reading_line(parts, kind, fs, unit):
    """讀數準到哪裡 → 一行字（好幾張一起看中位數；v2.191.0）。"""
    got = [(a[ok], b[ok], float(np.median(np.diff(q["g"])))) for q in parts for a, b in [reading(q, kind)] for ok in [np.isfinite(q[kind])] if ok.any()]
    if not got:
        return []
    more, err, step = float(np.median(np.concatenate([w[0] for w in got]))), float(np.median(np.concatenate([w[1] for w in got]))), max(w[2] for w in got)
    x, e, _dec = pm(more / fs, err / fs)
    jumpy = float(np.median([RE.scatter(np.asarray(q[kind], float) + reading(q, kind)[0]) for q in parts if np.isfinite(q[kind]).any()]))
    step_ = f"電流一格 {step / fs:.3g}" + (f"；點和點之間隨機跳 {jumpy / fs:.2g}，比讀數的誤差大，± 用這個" if jumpy >= 0.98 * err and jumpy > 0.75 * step else "")
    if kind == "d" or parts[0]["mid_on"]:
        return [f"每個 Ic 的讀數大約 ± {e} {unit}（{step_}）"]
    sign = "少" if more >= 0 else "多"
    return [f"每個 Ic 標在剛開始跳起來的前一點，比真正的大約{sign} {x.lstrip('-')} ± {e} {unit}（{step_}）；要畫校正後的：參數「原始的 V 讀在哪裡」"]


def map_ic(m, p, run=None):
    """給「切換電流怎麼找」用：(Ic⁺, |Ic⁻|)，每條掃描一個（A）；沒有掃的那一邊 = NaN。兩種都描的時候用 dV/dI 的峰，峰看不到的那幾個磁場補原始的 V。"""
    n = len(m.fast.values)
    out = {1: np.full(n, np.nan), -1: np.full(n, np.nan)}
    by = p.get("tr_by", BY[0])
    for q in item_parts(m, p, M.si_scale(m.fast.values, m.fast.unit, name=m.fast.name)[0] or 1.0, run):
        y = q["v"] if by == BY[2] else q["d"] if by == BY[1] else np.where(np.isfinite(q["d"]), q["d"], q["v"])
        out[q["side"]][q["idx"]] = y
    return out[1], out[-1]


def view_centered(it, Ic, shift, x0=None, cross=None):
    """讀一張圖；shift = 用描出來的線（Ic⁺ 最大的地方）當原點 B₀。只掃一邊、手動填了 X 軸平移：照 load_view 原本的規矩。"""
    from dataclasses import replace
    from ._common import cross_frac, one_sided, origin_note, peak_center, small_cross
    v = load_view(it, False, manual=x0)
    m = v.m
    if not shift or to_float(x0) is not None or not M.is_field(m.slow.name, m.slow.unit) or not np.isfinite(Ic).any():
        return v
    S = np.nanmedian(m.slow.values, axis=1)
    if one_sided(m.slow.values):
        return load_view(it, True)                                         # 只掃一邊：不平移，寫出建議的位置
    b0, top = peak_center(S, Ic, m.fast.values[0])
    sym = M.plain(m.slow.sym)[0]
    unit = v.s_label.partition(" (")[2].rstrip(")")
    note = f"{sym}₀ = {b0 / v.s_scale:.4f} {unit}（Ic⁺ 最大 {fmt_current(top)}，描出來的那條線）"
    sc = small_cross(m.slow.values, cross_frac(cross))
    if sc is not None:
        note += "\n⚠ 跨過 0 的範圍很小，B₀ 可能不準；不對的話按上面的「不要平移」，或在「X 軸平移」填原點"
    return replace(v, S=v.S - b0 / v.s_scale, s_label=f"{m.slow.sym} − {m.slow.sym[0]}₀ ({unit})", origin=b0,
                   note="\n".join(x for x in (origin_note(m.slow.sym, b0 / v.s_scale, unit), note, v.note) if x), shift_state="small_cross" if sc is not None else "auto")


def _flip_err(cs, d, k, Ba, w, parts=6):
    """中心大概差多少：重疊的磁場切成幾段，每次拿掉一段再找一次中心，看它跑多遠（block jackknife；一段一段拿，隔壁幾點一起錯也算得到）。
    最少寫半個磁場間距：間距多大，中心就只能看到多細。d：(中心, 磁場) 的差；w：每個磁場代表多寬（spread）。"""
    step = step_of(Ba)
    at = np.flatnonzero(np.isfinite(d[k]))
    got = []
    for cut in np.array_split(at, parts):
        rest, wr = np.delete(d, cut, axis=1), np.delete(w, cut)
        m = (np.isfinite(rest) * wr).sum(axis=1)
        if np.isfinite(rest).sum(axis=1).max() >= 4:
            got.append(cs[int(np.argmin(np.where(m >= 0.5 * m.max(), np.nansum(rest * wr, axis=1) / np.maximum(m, 1e-9), np.inf)))])
    c = np.array(got)
    return max(float(np.sqrt((len(c) - 1) / len(c) * np.sum((c - c.mean()) ** 2))) if len(c) > 1 else 0.0, 0.5 * step)


def _flip(g, kind):
    """一對正負反過來的中心：B0 = 圖上現在的磁場軸，raw = 資料裡記錄的磁場（磁場軸移過也一樣）。"""
    a, b = g
    fl = best_flip(a["B"], a[kind], b["B"], b[kind], scale=a["out"] != b["out"])
    return dict(fl, raw=fl["B0"] + a.get("zero", 0.0), step=float(max(np.median(np.diff(a["g"])), np.median(np.diff(b["g"]))))) if fl else None


def _to_center(v0, groups, full, want):
    """「磁場的 0 移到中心 B₀」：每一對用自己的中心；沒有配到的單邊用別對的中位數。→ (換過軸名稱的 v0, {第幾組: 移了多少})。找不到中心就不動。"""
    from dataclasses import replace
    kind = next((k for k in want if any(_flip(groups[i], k) for i in full)), want[0])
    got = {i: _flip(groups[i], kind) for i in full}
    moved = {i: fl["B0"] for i, fl in got.items() if fl}
    if not moved:
        return v0, {}
    rest = float(np.median(list(moved.values())))
    for i, g in enumerate(groups):
        for q in g:
            for m in (q, *q.get("each", ())) if q is not None else ():      # 平均過的：原本的每一張也跟著移
                m["B"] = m["B"] - moved.setdefault(i, rest)
                m["zero"] = m.get("zero", 0.0) + moved[i]                   # 對齊過的（v2.199.0）本來就移過一次：加起來才是儀器的讀值
    unit = v0.s_label.partition(" (")[2]
    return replace(v0, s_label=f"{v0.m.slow.sym} − {v0.m.slow.sym[0]}₀" + (f" ({unit}" if unit else ""), origin=rest), moved


def pm(x, err):
    """中心的寫法：位數照誤差（-0.51 ± 0.03；誤差是 1 開頭的多留一位）。→ (中心, 誤差, 小數幾位)。"""
    e = int(np.floor(np.log10(err))) if err > 0 else -3
    dec = int(np.clip(-e + (1 if err / 10.0 ** e < 1.95 else 0), 0, 6))
    return f"{round(x, dec) + 0.0:.{dec}f}", f"{err:.{dec}f}", dec


def _shift(a, b, kind):
    """同一種電流、兩次掃場：b 比 a 往右移了多少（整條一起移，平均差最小）→ (移多少, 誤差, 差的中位數)（資料的單位）；疊不起來 → None。
    b 反過來再繞 c 反過來 = 平移 2c，所以直接用 best_flip。"""
    fl = best_flip(a["B"], a[kind], -b["B"][::-1], b[kind][::-1])
    if not fl or fl["med"] > max(0.12 * float(np.nanmedian(a[kind])), 3.0 * float(np.median(np.diff(a["g"])))):
        return None
    return -2.0 * fl["B0"] + b.get("zero", 0.0) - a.get("zero", 0.0), 2.0 * fl["err"], fl["med"]


def lone_lines(groups, full, kind, mids, ss, bu):
    """只有一種電流的那幾張（v2.172.0）：和同一種電流、配得成對的那張比整條移了多少。掃的方向不同 → 推出另一個方向的中心（放進 mids）；方向一樣 → 寫重複性。"""
    out = []
    for g in groups:
        q = next((x for x in g if x is not None), None)
        if None not in g or q is None or not np.isfinite(q[kind]).any():
            continue
        side = 0 if q["side"] > 0 else 1
        ref = [groups[i][side] for i in full if near_T(groups[i][side]["it"].T, q["it"].T) and gates(groups[i][side]["it"].info) == gates(q["it"].info) and group_way(groups[i])]
        ref = min(ref, key=lambda r: abs(r["run"] - q["run"]), default=None)
        got = _shift(ref, q, kind) if ref is not None else None
        if got is None or swept_up(q) is None:
            continue
        way, was = (1 if swept_up(q) else -1), (1 if swept_up(ref) else -1)
        what = f"run {q['run']} 和 run {ref['run']}（都是 I {'>' if q['side'] > 0 else '<'} 0）"
        x, e, _dec = pm(got[0] / ss, got[1] / ss)
        if way == was:
            out.append(f"  {what}掃的方向一樣，兩次差 {x} ± {e} {bu}：重複量的中心大約有這麼準")
        elif was in mids and way not in mids:
            c, err = mids[was][0] + got[0] / ss, float(np.hypot(mids[was][1], got[1] / ss))
            mids[way] = (c, err)
            y, z, _dec = pm(c, err)
            out.append(f"磁場中心 B₀（{WAY[way]}，推的） = {y} ± {z} {bu}　← {what}整條移了 {x} {bu}，是磁滯；補上另一種電流、{WAY[way]}的那一張就能直接算")
    return out


def same_side_lines(groups, kind, ss, bu):
    """都是同一種電流的幾張（例如負電流往上掃、往下掃各一張，v2.172.0）：和第一張比，整條移了多少。"""
    qs = [q for g in groups for q in g if q is not None and np.isfinite(q[kind]).any()]
    out, say = [], lambda q: f"run {q['run']}" + (f"（{WAY[1 if swept_up(q) else -1]}）" if swept_up(q) is not None else "")
    if not 2 <= len(qs) <= 4:
        return out
    a = qs[0]
    for b in qs[1:]:
        if b["side"] != a["side"] or not near_T(a["it"].T, b["it"].T) or gates(a["it"].info) != gates(b["it"].info):
            continue
        got = _shift(a, b, kind)
        if got is None:
            out.append(f"  {say(b)} 和 {say(a)}：左右移也疊不起來，形狀不一樣")
            continue
        x, e, _dec = pm(got[0] / ss, got[1] / ss)
        far = abs(got[0]) > 2 * got[1]
        out.append(f"  {say(b)} 比 {say(a)} 整條移了 {x} ± {e} {bu}" + ("：和誤差差不多，沒有移" if not far else "：掃的方向不同，是磁滯" if swept_up(a) != swept_up(b) else "：掃的方向一樣，是兩次之間變了（磁場走過的路、或樣品裡的磁通）"))
    return out


AGAIN = {(True, "stay"): "重掃還在同樣的磁場跳（差 {near} 以內）：不是隨機的，是樣品在那個磁場換狀態",
         (True, "with"): "跳點和整條線一起移了 {by}：樣品沒變，是兩次之間磁場的零點變了（剩磁）",
         (True, "shift"): "跳點整組移了 {by}，整條線沒有跟著移這麼多：兩次之間樣品裡卡的磁通變了",
         (True, "apart"): "跳的地方對不上：每次跳的位置不一樣，比較像磁通隨機跳動。ΔI 因為它高（低）一截的地方不要當成物理",
         (False, "stay"): "往上掃、往下掃都在同樣的磁場跳（差 {near} 以內）：和磁場怎麼掃過來的沒有關係，是樣品在那個磁場本來就會換狀態",
         (False, "with"): "跳點和整條線一起移了 {by}：是磁場零點的磁滯（磁鐵的剩磁），對樣品來說還是同一個磁場",
         (False, "shift"): "跳點跟著掃的方向移了 {by}，整條線沒有跟著移這麼多：比較像磁通進出晚一步的磁滯",
         (False, "apart"): "往上掃、往下掃跳的地方對不上：磁通隨機跳動，或磁滯大到兩張走不同的狀態。同一個方向再掃一次就分得出來"}


def _sees(q, kind):
    """這條線看得到跳點的磁場範圍（最邊上幾點看不出來）和一格多大；磁場用儀器的讀值。"""
    b = np.sort(np.asarray(q["B"], float)[np.isfinite(q[kind])]) + q.get("zero", 0.0)
    return (float(b[J.SIDE - 1]), float(b[-J.SIDE]), float(np.median(np.diff(b)))) if len(b) >= 2 * J.SIDE + 2 else None


def again_lines(parts, kind, ss, fs, bu, unit, most=5):
    """同一種電流、同一個溫度量了兩次以上（重掃、往另一邊掃；v2.188.0，使用者 2026-12-28「重掃一次」）：跳點有沒有跳在同樣的磁場。
    和第一張比；→ (幾行字, 匯出的表, [(q, 跳點)…] 給圖上畫短線)。沒有重複量的、都沒有跳點 → 空的。"""
    out, rows, marks, sets = [], [], [], []
    for q in sorted(parts, key=lambda q: q["run"]):
        if not np.isfinite(q[kind]).any():
            continue
        g = next((g for g in sets if g[0]["side"] == q["side"] and near_T(g[0]["it"].T, q["it"].T) and gates(g[0]["it"].info) == gates(q["it"].info)), None)
        g.append(q) if g is not None else sets.append([q])
    say = lambda q: f"run {q['run']}" + (f"（{WAY[1 if swept_up(q) else -1]}）" if swept_up(q) is not None else "")      # noqa: E731
    at = lambda x: f"{x / ss:.3g}".replace("-", "−")      # noqa: E731
    plus = lambda x: f"{x / ss:+.2g}".replace("-", "−")      # noqa: E731
    for g in sets:
        found = [(q, J.find(q["B"] + q.get("zero", 0.0), q[kind], float(np.median(np.diff(q["g"]))))) for q in g[:4]] if len(g) > 1 else []
        if sum(bool(f) for _q, f in found) == 0:
            continue
        marks += found
        (a, ja), sa, who = found[0], _sees(found[0][0], kind), "I⁺" if g[0]["side"] > 0 else "I⁻"
        for b, jb in found[1:]:
            sb = _sees(b, kind)
            lo, hi = (max(sa[0], sb[0]), min(sa[1], sb[1])) if sa and sb else (0.0, 0.0)
            if not hi - lo > 4 * max(sa[2], sb[2]) if sa and sb else True:
                continue
            whole = _shift(a, b, kind)
            r = J.again(ja, jb, lo, hi, max(sa[2], sb[2]), None if whole is None else whole[0] if abs(whole[0]) > whole[1] else 0.0)
            n, m = r["n"]
            if not n and not m:
                continue
            same = swept_up(a) == swept_up(b)
            out.append(f"{who} 的跳點（一格就換一個高度）：{say(a)} {n} 個、{say(b)} {m} 個（兩張都量到的 {at(lo)} ~ {at(hi)} {bu}）")
            told = sorted(r["pairs"], key=lambda t: -abs(t[0][1]))[:most]
            if told:
                out.append("  " + "、".join(f"{at(x[0])} → {at(y[0])} {bu}（{plus(y[0] - x[0])}）" for x, y in sorted(told)) + (f"…共 {len(r['pairs'])} 對" if len(r["pairs"]) > most else ""))
            lone = [("只有 " + say(q), [t for t in j if lo <= t[0] <= hi and t not in had]) for q, j, had in ((a, ja, [x for x, _y in r["pairs"]]), (b, jb, [y for _x, y in r["pairs"]]))]
            if told and any(t for _w, t in lone):
                out.append("  " + "；".join(f"{w}有的：{'、'.join(at(t[0]) for t in ts[:most])}{'…' if len(ts) > most else ''} {bu}" for w, ts in lone if ts))
            by = f"{plus(r['by'])} {bu}"
            end = AGAIN.get((same, r["kind"]), "跳點太少或對不太上，這兩張還看不出來" + ("" if min(n, m) >= 3 else "；掃大一點的範圍、或再重掃一次")).format(near=f"{at(r['near'])} {bu}", by=by)
            if r["kind"] == "shift":
                end += "（整條線" + ("移多少算不出來" if whole is None else f"移了 {plus(whole[0])} {bu}") + "）"
            out.append("  → " + end)
            have = {id(x): y for x, y in r["pairs"]}
            rows += [[a["run"], b["run"], who, x[0] / ss, x[1] / fs, *((have[id(x)][0] / ss, have[id(x)][1] / fs, (have[id(x)][0] - x[0]) / ss) if id(x) in have else ("", "", ""))] for x in ja if lo <= x[0] <= hi]
            rows += [[a["run"], b["run"], who, "", "", y[0] / ss, y[1] / fs, ""] for y in lone[1][1]]
    if out and any(q.get("zero") for q in parts):
        out.append("  （跳點的磁場是儀器的讀值，沒有移到中心）")
    table = {"jumps_again": (["run A", "run B", "curve", f"B in A ({bu})", f"jump in A ({unit.replace('μ', 'u').replace('µ', 'u')})", f"B in B ({bu})", f"jump in B ({unit.replace('μ', 'u').replace('µ', 'u')})", f"B - A ({bu})"], rows)} if rows else {}
    return out, table, marks if out else []


def rescans(info, runs, most=2):
    """同一種電流、同樣的條件再量一次的（同方向或反方向；磁場範圍可以小一點，只要大部分重疊）→ (run, …)，近的先；沒有 → ()。"""
    me = _scan(info)
    if me is None:
        return ()
    mine, got = gates(info), []
    for r in runs:
        if r.run_id == info.run_id or not r.is_2d or r.condition != info.condition or not near_T(r.T_K, info.T_K) or gates(r) != mine:
            continue
        s = _scan(r)
        if s is None or me[0] * s[0] < 0 or not same_setup(r, info):
            continue
        both, less = min(me[3], s[3]) - max(me[2], s[2]), min(me[3] - me[2], s[3] - s[2])
        if less > 0 and both >= 0.6 * less:
            got.append((abs(r.run_id - info.run_id), r.run_id))
    return tuple(k for _gap, k in sorted(got)[:most])


TURNS = "同一次量測的一起看，平均"


def same_again(info, runs):
    """同樣條件重掃的：同一種電流、同一個溫度和閘極、同一組接點、往同一邊掃、磁場範圍差不多 → (run, …)，近的先（可以平均的；v2.196.0）。"""
    me, got = _scan(info), []
    if me is None:
        return ()
    by = {r.run_id: r for r in runs}
    for k in rescans(info, runs, most=12):
        s = _scan(by[k])
        whole = max(me[3], s[3]) - min(me[2], s[2])
        if scan_up(by[k]) == scan_up(info) and whole > 0 and min(me[3], s[3]) - max(me[2], s[2]) >= 0.9 * whole:
            got.append(k)
    return tuple(got)


def add_same(app):
    """一鍵：同樣條件重掃的都選起來，平均成一條（JDE、描線、多筆 Ic(B)；v2.196.0）。"""
    infos = picked(app)
    have = {i.run_id for i in infos}
    more = {k for i in infos for k in same_again(i, every(app))} - have
    if more:
        app.select_run_ids(sorted(have | more))
    app.set_params({"jde_avg": True})
    app.status((f"加上重掃的 run {'、'.join(map(str, sorted(more)))}，" if more else "") + "同樣條件的平均成一條：平均了哪幾張、哪幾張不能平均寫在文字結果", "ok")


def _same_offer(app, text):
    """有還沒選的重掃，或選了但沒有平均 → 給按鈕。"""
    infos = picked(app)
    have = {i.run_id for i in infos}
    again = {k for i in infos for k in same_again(i, every(app))} if infos and len(infos) <= 12 else set()
    from ._temps import WAYS
    if infos and app.current_param("jde_rows") == WAYS[0] and again <= have and RN.same(infos) is not None:      # 同一次量測的好幾趟：JDE 頁已經自動平均了（v2.224.0）
        return None
    return text if again - have or (again and not app.current_param("jde_avg")) else None


add_same.offer = _same_offer


def _turns(app):
    """選的第一筆屬於同一次量測（每個磁場 +I、−I 輪流掃好幾條，或走好幾趟；core/rounds）→ 那一次的每一筆；不是、或只有正負各一條 → []。"""
    infos = picked(app)
    s = RN.find(app.all_runs).get(int(infos[0].run_id)) if infos else None
    got = [i for i in every(app) if s is not None and int(i.run_id) in s.ids]
    return got if len(got) > 2 and OS.both_sides(got) and len({i.run_id for i in infos} - {r.run_id for r in got}) == 0 else []


def open_turns(app):
    """一鍵：同一次量測的全部選起來，打開「二極體效應 JDE」，正、負各平均成一條（v2.224.0，使用者 2027-01-01「分析軟體也要能分析這類的數據」）。"""
    from ._temps import WAYS
    from .diode import NAME as JDE
    got = _turns(app)
    if not got:
        app.status("這一筆不是每個磁場正、負輪流掃好幾條的（同時開始、條件一樣的好幾筆）", "info")
        return
    app.select_run_ids([r.run_id for r in got])
    app.features.select(JDE)
    app.set_params({"jde_rows": WAYS[0]})
    app.status(f"同一次量測的 {len(got)} 筆都選起來，正、負各平均成一條；± 變小多少寫在文字結果", "ok")


def _turns_offer(app, text):
    """同一次量測的還沒選齊、或還沒平均 → 按鈕寫幾筆。"""
    from .diode import NAME as JDE
    got = _turns(app)
    done = got and len(picked(app)) == len(got) and app.current[app.category].name == JDE
    return f"同一次量測的 {len(got)} 筆一起看，平均" if got and not done else None


open_turns.offer = _turns_offer


def add_rescans(app):
    """一鍵：重掃的同一段（同方向、反方向都可以）也選起來，看跳點有沒有跳在同樣的磁場。"""
    infos = picked(app)
    have = {i.run_id for i in infos}
    more = [k for i in infos[:2] for k in rescans(i, every(app)) if k not in have]
    if not more:
        app.status("沒有找到重掃的：要同一組接點、同一個溫度、同一種電流，磁場大部分重疊", "info")
        return
    app.select_run_ids(sorted(have | set(more[:4 - min(len(have), 2)])))
    app.features.select(NAME)
    app.status(f"加上重掃的 run {'、'.join(map(str, sorted(set(more[:4 - min(len(have), 2)]))))}：文字結果寫跳點有沒有跳在同樣的磁場", "ok")


def _again_offer(app, text):
    infos = picked(app)
    have = {i.run_id for i in infos}
    return text if infos and len(infos) <= 2 and any(k not in have for i in infos for k in rescans(i, every(app))) else None


add_rescans.offer = _again_offer


def finer_scans(info, runs):
    """補掃中間一小段的那一張（同一種電流、溫度、閘極、接點，磁場往同一邊掃，範圍在裡面、窄三成以上）→ 最近的 run；沒有 → None（v2.190.0）。格子細不細要讀資料才知道，接的時候再看。"""
    me = _scan(info)
    if me is None:
        return None
    mine, span, got = gates(info), max(me[3] - me[2], 1e-12), []
    for r in runs:
        if r.run_id == info.run_id or not r.is_2d or r.condition != info.condition or not near_T(r.T_K, info.T_K) or gates(r) != mine or scan_up(r) != scan_up(info):
            continue
        s = _scan(r)
        if s is not None and s[0] == me[0] and same_setup(r, info) and me[2] - 0.02 * span <= s[2] and s[3] <= me[3] + 0.02 * span and s[3] - s[2] <= 0.7 * span:
            got.append((abs(r.run_id - info.run_id), r.run_id))
    return min(got)[1] if got else None


def add_finer(app):
    """一鍵：選起來的每一張，中間有補掃的也選起來（JDE 頁會接成一條）。"""
    infos = picked(app)
    have = {i.run_id for i in infos}
    more = {finer_scans(i, every(app)) for i in infos} - have - {None}
    if not more:
        app.status("沒有找到補掃的：要同一組接點、同一個溫度、同一種電流、往同一邊掃，磁場範圍比原本的窄", "info")
        return
    app.select_run_ids(sorted(have | more))
    app.status(f"加上補掃的 run {'、'.join(map(str, sorted(more)))}：接了沒有寫在文字結果", "ok")


def _finer_offer(app, text):
    infos = picked(app)
    have = {i.run_id for i in infos}
    return text if infos and any(finer_scans(i, every(app)) not in have | {None} for i in infos) else None


add_finer.offer = _finer_offer


def _history_line(g):
    """描述寫了磁場從哪裡過來，而且正、負兩張不一樣 → 一行提醒。"""
    from .next_scan import tesla
    a, b = (came_from(q["it"].info) for q in g)
    if a is None or b is None or abs(a - b) <= 0.1 * max(abs(a), abs(b)):
        return []
    top = max(abs(a), abs(b))
    return [f"  ⚠ 磁場的來路不一樣：run {g[0]['run']} 從 {tesla(a, top, True)}、run {g[1]['run']} 從 {tesla(b, top, True)} 過來。磁滯會讓兩張各自的零點不同，這個中心是兩個的平均"]


def _center(got, want, ss):
    """一批（同一個掃場方向的）中心合起來：{描法: [flip…]} → (主要的描法, 中位數, 誤差, 每一組的值)；沒有 → None。"""
    main = next((k for k in want if got.get(k)), None)
    if main is None:
        return None
    c = np.array([fl["raw"] for fl in got[main]]) / ss
    err = float(np.median([fl["err"] for fl in got[main]])) / ss
    if len(c) > 2:                                                         # 好幾個溫度：彼此差得比各自的誤差多，就寫差的那個
        err = max(err, float(np.subtract(*np.percentile(c, [84, 16]))) / 2)
    return main, float(np.median(c)), err, c


def center_lines(v0, groups, full, many, flips, want, ss, bu):
    """文字結果最上面：軟體算出來的磁場中心，量測時可以直接填（使用者 2026-12-27：「在下方列表寫出 軟體算出來的磁場中心是多少 讓我方便量測」）。
    一律是資料裡記錄的磁場，不管圖上的軸有沒有移過。往上掃、往下掃的都有：分開寫，差多少 = 磁滯，平均 = 固定的殘留磁場（v2.171.0）。"""
    mids = {}
    if not full:
        return ["磁場中心 B₀：要正、負電流都有（同一段磁場各一張）才算得出來"] + same_side_lines(groups, want[0], ss, bu), mids
    raw, dT = v0.m.slow.unit, int(round(-np.log10(ss))) if 0 < ss < 1 else 0
    of = {}
    for i in full:
        of.setdefault(group_way(groups[i]), []).append(i)
    pick = lambda who: {k: [fl for fl in (flips.get((k, i) if many else k) for i in who) if fl] for k in want}      # noqa: E731
    two = 1 in of and -1 in of
    out, mixed = [], not two and set(of) == {0}                           # 只有一張往上、一張往下的那種配對
    for way in ([1, -1] if two else [None]):
        got = pick(of[way] if two else full)
        c = _center(got, want, ss)
        one = way if two else next(iter(of)) if len(of) == 1 else 0         # 這個中心是哪個方向的（0 = 混在一起）
        tag = f"（{WAY[one]}）" if one else ""                                 # 一律寫是哪個方向的：換方向中心就不一樣（v2.172.0）
        if c is None:
            g = groups[(of[way] if two else full)[0]]
            out.append(f"磁場中心 B₀{f'（{WAY[way]}）' if two else ''}：" + why_no_center(g[0]["B"], g[0][want[0]], g[1]["B"], g[1][want[0]], bu, ss))
            continue
        main, mid, err, every = c
        if one:
            mids[one] = (mid, err)
        x, e, dec = pm(mid, err)
        line = f"磁場中心 B₀{tag} = {x} ± {e} {bu}"
        if raw and raw != bu and dT:
            line += f"（= {round(mid * ss, dec + dT) + 0.0:.{dec + dT}f} {raw}）"
        out.append(line + ("　← 一張往上掃、一張往下掃，這是兩個方向的平均：不能拿來設磁場" if mixed else f"　← {WAY[one] + '時' if one else '量測時'}磁場設在這裡，大約就是樣品的零磁場"))
        lo, hi = pm(every.min(), err)[0], pm(every.max(), err)[0]
        more = [f"{len(every)} 組的中位數（{lo} ~ {hi} {bu}）" if lo != hi else f"{len(every)} 組都一樣"] if many and len(every) > 1 else []
        if len(want) > 1:
            each = {k: _center({k: got[k]}, [k], ss) for k in want}
            more += [f"{KINDS[k]} " + (" ± ".join(pm(q[1], q[2])[:2]) + f" {bu}" if q else "算不出來") for k, q in each.items()]
        if more:
            out.append("  " + "、".join(more) + ("（上面用的是照原始的 V）" if len(want) > 1 and main == "v" else ""))
        bad = [fl for fl in got[main] if np.isfinite(fl["same"]) and fl["med"] > max(0.35 * fl["same"], 2.0 * fl["step"])]
        if len(bad) > 0.5 * len(got[main]):
            out.append("  ⚠ 正負反過來疊不太起來，中心只當參考")
    if two and len(mids) == 2:
        (a, ea), (b, eb) = mids[1], mids[-1]
        d, e = a - b, float(np.hypot(ea, eb))
        x, y, _dec = pm(d, e)
        z = " ± ".join(pm((a + b) / 2, e / 2)[:2])
        out.append(f"  往上、往下差 {x} ± {y} {bu}" + ("：是磁滯（磁鐵剩下的磁場、或樣品裡卡住的磁通），量測時照掃的方向設" if abs(d) > 2 * e else "：和誤差差不多，看不出磁滯"))
        out.append(f"  兩個方向的平均 {z} {bu}：不跟著掃的方向變的那一部分（固定的殘留磁場）")
    elif mixed:
        out.append("  往上掃的中心在它的一邊、往下掃的在另一邊；要設磁場，正、負兩張要往同一邊掃")
    elif 0 in of:
        out.append("  有幾對的正、負兩張掃的方向不一樣：那幾對是兩個方向的平均（磁滯）")
    for i in full if len(full) <= 4 else ():
        out += _history_line(groups[i])
    more = lone_lines(groups, full, want[0], mids, ss, bu) if mids and len(full) < len(groups) <= 8 else []
    out += more
    if not two and len(mids) == 1 and not mixed and 0 not in of:
        out.append(f"  磁場都是{WAY[next(iter(of))]}的；換方向掃，磁鐵的磁滯會讓中心不一樣（往另一邊掃的那一對也選起來，就會分開比）")
    return out, {w: m[0] for w, m in mids.items()}


def _axis_note(v0, moved, names, ss, bu, on):
    """文字結果的一行：磁場軸有沒有平移、移了多少（使用者 2026-12-27：「這個磁場的 0 是磁場本身的 0 還是有修正過的」）。"""
    from ._common import ORIGIN_MARK, origin_note
    sym = v0.m.slow.sym
    if len(moved) == 1:
        return origin_note(sym, next(iter(moved.values())) / ss, bu) or "磁場軸：中心剛好在記錄的 0，沒有移動"
    if moved:
        each = {i: f"{moved[i] / ss:+.3g}" for i in sorted(moved)}
        return f"{ORIGIN_MARK}：每一組平移到自己的中心，平移後的 0 = 原本的 {M.plain(sym)} = " + (
            f"{next(iter(each.values()))} {bu}（每一組都一樣）" if len(set(each.values())) == 1 else "、".join(f"{t}（{names[i]}）" for i, t in each.items()) + f" {bu}")
    return "磁場軸：沒有平移，0 就是資料裡記錄的 0" + ("" if on else "（要移到中心：圖上方「磁場的 0 移到中心 B₀」）")


# ---------------------------------------------------------------- 功能
@analysis("2D", NAME, group="找 Ic（圖 → 一條線）", icon="⌁", order=100.5, multi=True, needs_sc="Ic", twins=True, modes=("current_bias",), conditions=("field",), compute=_warm, params=[
    *trace_params(),
    P("tr_fill", "dV/dI 描不到的磁場，用原始的 V 補（空心點）", True, section=FIND, shared=True, active=lambda p: p.get("tr_by") != BY[2], needs="「照什麼描」有 dV/dI",
      tip="跳得很小的地方看不到亮線，原始的 V 還描得到：補上去，正負重疊的磁場變多，中心 B₀ 比較準。兩種描法在都描得到的地方差太多就不補。補的點是空心的，⇩ CSV 也有標"),
    P("jde_avg", "同樣條件重掃的平均", False, section=FIND, shared=True, tip=AV.TIP),
    P("jde_align", "整條移了的先對齊再平均", False, section=FIND, shared=True, active=lambda p: bool(p.get("jde_avg")), needs="勾了同樣條件重掃的平均", tip=AV.ALIGN),
    P("tr_flip", "加畫：負電流的磁場也反過來（虛線）", False, aux=True, shared=True,
      tip="Ic⁺(B) 和 |Ic⁻|(−B) 疊得起來 = 正負不一樣是磁場造成的。反轉的中心 B₀（殘留磁場）由軟體找最合的"),
    P("tr_zero", "磁場的 0 移到中心 B₀", False, aux=True, shared=True,
      tip="沒打開：磁場軸就是資料裡記錄的值，完全沒有動。打開：每一對各自移到「正負反過來疊得最好」的中心，灰色虛線標出原本的 0，移了多少寫在文字結果。"
          "中心是假設正負反過來一樣找出來的，不能反過來拿去證明沒有零磁場的二極體效應"),
    P("tr_etaB", "加畫：η 對磁場（正負差多少）", False, aux=True, shared=True,
      tip="多一張 η = (Ic⁺ − |Ic⁻|) ÷ (Ic⁺ + |Ic⁻|) 對磁場；選了好幾個溫度時一個溫度一條。磁場反過來 η 也反號 = 正負不一樣是磁場造成的"),
    P("tr_err", "加畫：每個 Ic 的 ±", False, aux=True, shared=True,
      tip="每個磁場的 Ic 準到哪裡（讀數的誤差、點和點之間的隨機跳動，取大的）：點少畫誤差線，點多畫淡色的帶子。帶子偏在線的上面 = 線標的是「剛開始跳起來的前一點」，比真正的小一點"),
    P("tr_sw", "加畫：Ic 的隨機跳動對溫度", False, aux=True, shared=True,
      tip="兩個以上的溫度才有。每次切換的電流本來就會差一點：看旁邊的磁場差多少，算出一張圖的標準差 σ（線的彎曲、跳點、電流一格一格讀的那一份都扣掉），不用多量。"
          "虛線 = 熱擾動造成的話該怎麼隨溫度變（∝ Ic^⅓·T^⅔，只調高度）。比半格電流小的只畫「小於」（空心向下的三角形）"),
    *AF.params(FIND),
    P("tr_ab", "加畫：Ic 對溫度的理論線", False, aux=True, shared=True,
      tip="四個以上的溫度才有。Ic⁺、|Ic⁻| 一起擬合（Tc 共用），比四種接面：穿隧 AB、短接面 KO-1（擴散）和 KO-2（彈道）、長接面 SNS，畫最合的那一種，差多少寫在文字結果。"
          "用的是每個溫度最大的 Ic（那個磁場剛好抵消殘留磁場），不是 B = 0 的：中心不在 0 的時候 B = 0 的 Ic 偏小"),
    P("tr_iv", "加畫：固定磁場量的 IV", False, aux=True, shared=True,
      tip="同樣條件、停在一個磁場量的 IV（描述寫 By_-0.5mT）自動找來，Ic 用同一套規則讀，疊在描線上：▲ 往上走到那個磁場、▼ 往下走到。"
          "看得到落在往上掃還是往下掃的那條；紅圈 = 和描線對不上。同一個磁場量了好幾次畫平均和最小到最大"),
    P("tr_model", "理論線畫哪一種", THEORY[0], THEORY, shared=True, active=lambda p: bool(p.get("tr_ab")), needs="圖上方「＋ 加畫：Ic 對溫度的理論線」", section="Ic 對溫度的理論線",
      tip="自動 = 畫差最少的那一種。想看別種疊起來差在哪裡再指定；四種的 Tc、差多少都在文字結果的表"),
    I0.param(SIZE),
    P("tr_rn", "接面的 R_N（Ω，空白 = 自動）", "", section=SIZE,
      tip="接面在正常態的電阻，用來算 Ic·R_N（文字結果上面那一行）。自動：找電流是 Ic 好幾倍、V 對 I 是直線的那一段（橫線以上不用）。找不到或包含了引線的電阻時自己填"),
    JN.area_param(section=SIZE),
    P("tr_gap", "Δ(0)（meV，空白 = 有理論線時由 Tc 換算）", "", section=SIZE,
      tip="電極的超導能隙，填了就會寫 Ic·R_N 是幾倍的 Δ/e。空白：四個以上的溫度、打開理論線時用 1.764 k·Tc（弱耦合 BCS）；從 dI/dV 或文獻知道就填，例如 NbSe₂ 的塊材約 1.1"),
    P("range", "色階範圍", LIGHT, [LIGHT, *RANGES], section=SHADE, tip="照描到的線：不隨磁場變的橫線太亮，會把要看的那條壓到看不見，所以照描到的那條決定最亮是多少"),
    P("vmin", "手動下限", 0.0, active=lambda p: p.get("range") == RANGES[2], needs="色階範圍選「手動」", section=SHADE),
    P("vmax", "手動上限", 1.0, active=lambda p: p.get("range") == RANGES[2], needs="色階範圍選「手動」", section=SHADE),
    cmap_param("hot", section=SHADE),
], help="選兩張 2D：一張掃 0 → +I、一張掃 0 → −I（同一段磁場）。自動描出隨磁場變的切換電流，不隨磁場變的橫線不理，"
        "負的翻成正的疊在一起。兩種描法：照 dV/dI 的峰、照原始的 V。只選一張、或一筆正負都掃的也可以。"
        "選好幾個溫度、閘極電壓（或按「每個溫度都疊上來」）：每個溫度一個顏色，下面是最大的 Ic、η 對溫度。")
def ic_trace(fig, items, p):
    views = {}
    v0 = load_view(items[0])
    fs = v0.f_scale or 1.0
    p = own_lines(items, p, fs)                                              # 一邊在這段磁場完全不變、另一邊會變：不變的那邊照樣拿來比（v2.208.0）
    parts = [dict(q, it=it, run=it.run_id, m=m) for it in items for m in [sharp(it).map2d()] for q in item_parts(m, p, fs, it.run_id)]      # 描線不用平滑過的（Item.sharp）
    if not parts:
        few = min(len(sharp(it).map2d().z.values) for it in items)
        raise ValueError(f"才量了 {few} 個磁場：至少要 5 個才描得出 Ic。還在量就等一下，會自己更新" if few < 5 else "這張圖的電流點太少，描不出來")
    want, off_ = [q for q in KINDS if p.get("tr_by", BY[0]) in (BY[0], BY[1] if q == "d" else BY[2])], lambda r: I0.value(p, fs, r)
    main = "v" if "v" in want else "d"
    again, meant = AV.groups(parts, same_state, swept_up) if len(parts) > 1 else [], []
    if p.get("jde_avg") and again:                                         # 同樣條件重掃的平均成一條（v2.198.0；算法和 JDE 頁同一份）
        parts, meant = AV.together(parts, lambda q: q[main], same_state, swept_up, lambda a, b: bool(FL.apart(items, [(a, b)])),
                                   lambda a, b: _shift(a, b, main) if np.isfinite(a[main]).any() and np.isfinite(b[main]).any() else None, reading, bool(p.get("jde_align")), tracer(p, fs))
    pos, neg = [q for q in parts if q["side"] > 0], [q for q in parts if q["side"] < 0]
    groups = [(pos[0], neg[0])] if len(parts) == 2 and pos and neg else match_pairs(pos, neg)      # 一組 = 正、負各一（或只有一邊）
    taken = {id(q) for g in groups for q in g}
    groups += [(q, None) if q["side"] > 0 else (None, q) for q in parts if id(q) not in taken]
    many = len(groups) > 1                                                 # 好幾個溫度（閘極）：每組一個顏色，下面換成「對溫度」（v2.167.0）
    xs, xlab, names = vary(groups)
    if many:
        o = sorted(range(len(groups)), key=lambda i: xs[i])
        groups, xs, names = [groups[i] for i in o], [xs[i] for i in o], [names[i] for i in o]
        cols = group_colors(groups, items)
        tagged = [names[i] if names[i].startswith("run ") and not any(q is not None and "runs" in q for q in g) and not (g[0] is not None and g[1] is not None and g[0]["run"] != g[1]["run"]) else
                  f"{names[i]} ({' / '.join(dict.fromkeys(AV.who(q) for q in g if q is not None))})" for i, g in enumerate(groups)]      # 圖例寫是哪幾筆（v2.174.0，使用者 2026-12-27）
    pair = groups[0] if not many and None not in groups[0] else None
    full = [i for i, g in enumerate(groups) if None not in g]
    v0, moved = _to_center(v0, groups, full, want) if p.get("tr_zero") else (v0, {})
    few = many and xlab == "run" and len(parts) <= 4                       # 溫度、閘極都一樣，只有兩到四張（例如往上掃、往下掃各一張）：「對 run」沒有東西可看，下面照樣放每一張的色圖和描的線（v2.172.0）
    shown = [q for g in groups for q in g if q is not None] if few else [] if many else list(pair) if pair else parts[:1]
    shown = [AV.members(q)[0] if "each" in q else q for q in shown]        # 平均過的：下面對照的色圖和線是最早那一張自己的
    blunt = _as_smoothed(shown)                                           # 有開平滑：色圖照平滑過的畫（描線不用）

    more = bool(p.get("tr_etaB")) and bool(full)
    wob = bool(p.get("tr_sw")) and many and xlab == "T (K)"               # 隨機跳動對溫度（v2.199.0）
    still = bool(p.get(AF.ON)) and len(groups) >= 3 and xlab == "T (K)"   # 固定一個磁場的 Ic 對溫度（v2.206.0）
    hr = [1, 1.05] if shown else [1.35, 1]
    deep = max(1, -(-len(shown) // 2))                                     # 色圖排幾列（一列兩張）
    gs = fig.add_gridspec(1 + more + wob + still + deep, 2, height_ratios=[hr[0], *([0.8] * (more + wob + still)), *([hr[1]] * deep)])      # 上面結果（疊在一起），下面對照（色圖＋描的線）；窄的畫面會照這個順序往下排
    whole = slice(None)
    overs = {q: fig.add_subplot(gs[0, i if len(want) > 1 else whole]) for i, q in enumerate(want)}
    first = overs[want[0]]
    if more or wob or still or deep > 1:
        first._lta_rows = 2 + max(more + wob + still - 1, 0)                                                 # 三列：整張圖要兩個一般高度，放不下就往下捲，不要擠扁
    for ax in list(overs.values())[1:]:
        ax.sharex(first)
        ax.sharey(first)
    maps = [fig.add_subplot(gs[1 + more + wob + still + i // 2, whole if i == len(shown) - 1 and i % 2 == 0 else i % 2], sharex=first) for i in range(len(shown))]
    fname, _, unit = v0.f_label.partition(" (")
    unit = unit.rstrip(")")
    ylab = f"|{fname}|" + (f" ({unit})" if unit else "")
    d_unit = M.derivative_unit(v0.m.z.unit, v0.m.fast.unit)
    pts = []
    both_sides = bool(many and pos and neg and not (p.get("tr_flip") and full))

    call = {}                                                              # 那一筆叫什麼（框到好幾條線時問要刪哪一條；v2.193.0）
    for i, g in enumerate(groups):
        for q in g:
            for r_ in AV.runs_in(q) if q is not None else ():
                call[f"{r_}{'+' if q['side'] > 0 else '-'}"] = (f"{names[i]} " if many and not names[i].startswith("run ") else "") + ("I > 0" if q["side"] > 0 else "I < 0") + f"（run {AV.who(q)}）"

    def dots(ax, q, kind, x, col, skip=None, **kw):
        """一條描出來的線 + 排除的（紅 ×）+ 手動移過的（◆，可以再拖）；把點記下來給滑鼠點（skip = 這幾個磁場的不記：同一個地方有另一條線）。"""
        fill, before = q["fill"] if kind == "d" else np.zeros(len(x), bool), len(ax.lines)
        y, t_ = np.where(fill, np.nan, q[kind] / fs), torn(q)
        ln, = ax.plot(*GL.join(x, y, t_["gone"], t_["stop"] | fill), color=col, **kw)      # 刪掉的、描不到的磁場：線直接接到下一點（v2.216.0）
        if fill.any() and (ax in overs.values() or "v" not in want):              # 用原始的 V 補的：空心、細線；色圖上原始的 V 自己有一條，不用再畫
            edge = np.convolve(fill, [1, 1, 1])[1:-1] > 0                   # 多畫旁邊那一點，線才接得起來
            ax.plot(x, np.where(edge, q[kind] / fs, np.nan), color=col, lw=0.8, ls=":", gid="nohover")
            SK.note(ax.plot(x[fill], (q[kind] / fs)[fill], ls="none", marker=kw.get("marker") or "o", ms=kw.get("ms", 3), mfc="none", mec=col, mew=0.8, gid="nohover")[0], SK.FILLED)
            for j in np.flatnonzero(fill):                                    # 點它 = 排除原始的 V 的那一點（那裡沒有 dV/dI 的點）
                pts.append((float(x[j]), float(q[kind][j] / fs), pid_at(q, j, "v"), ax, j in q["moved_v"], ln, call[line_id(q)]))
        step = float(np.median(np.diff(q["g"]))) / fs
        if p.get("tr_err") and ax in overs.values():                          # ±（校正後的範圍；v2.196.0）
            more, err = (w / fs for w in reading(q, kind))
            mid = q[kind] / fs + more
            if np.isfinite(mid).sum() > 60:
                o = np.argsort(x)
                ax.fill_between(x[o], (mid - err)[o], (mid + err)[o], color=col, alpha=0.3, lw=0, zorder=0.6, gid="nohover", label="_nolegend_")
                ln.set_markevery([])                                          # 幾百個點擠在一起會把帶子蓋住：只畫線（照樣點得到）
                ln.set_linewidth(0.8)
            else:
                at = q[kind] / fs
                ax.errorbar(x, at, yerr=[np.maximum(at - mid + err, 0), np.maximum(mid + err - at, 0)], fmt="none", ecolor=col, elinewidth=0.9, capsize=2, alpha=0.7, label="_nolegend_", zorder=0.9)
        if q["off_" + kind]:
            crossed(ax, x[q["off_" + kind]], q["raw_" + kind][q["off_" + kind]] / fs)
        for j in q["moved_" + kind]:
            pid = pid_at(q, j, kind)
            mk, = ax.plot([x[j]], [y[j]], "D", ms=5, color=col, mec="white", mew=0.9, ls="none", zorder=9, gid="nohover")
            mk.lta_drag = Drag("tr_fix", q["run"], axis="y", value=lambda v, _old, pid=pid: _moved(pid, v * fs, off_), group=("fix", pid), step=step / 5,
                               menu=[("恢復自動", lambda _old, pid=pid: {"tr_fix": lambda old: set_fix(old, pid, None)}),
                                     ("排除這一點", lambda _old, pid=pid: {"tr_fix": lambda old: set_fix(old, pid, None),
                                                                     "tr_exclude": lambda old: (old + ", " if str(old or "").strip() else "") + pid})],
                               tip="手動移過的點：上下拖曳修改；點一下再按 ↑ ↓ 細調；右鍵恢復自動或排除")
        if both_sides and ax in overs.values():                               # 點圖例的「I > 0」：那一邊全部一起藏
            for a_ in ax.lines[before:]:
                a_.lta_groups = (*(getattr(a_, "lta_groups", None) or ()), SIDE_KEY[q["side"]])
        if "far" in q:                                                         # 平均過的：點它 = 刪掉離其他幾張最遠的那一張的那一點；細線 = 原本的每一張
            pts.extend((float(x[j]), float(y[j]), pid_at(q, j, kind), ax, False, ln, call[line_id(q)]) for j in np.flatnonzero(np.isfinite(y)))
            for m in q["each"]:
                if not many:
                    SK.note(ax.plot(*GL.join(m["B"] / ss, m[kind] / fs, **torn(m)), "-", color=col, lw=0.6, alpha=0.4, gid="nohover", label="_nolegend_")[0], SK.AVERAGED)
                off = m["off_" + kind]
                if off:
                    crossed(ax, m["B"][off] / ss, m["raw_" + kind][off] / fs)
                    pts.extend((float(m["B"][j] / ss), float(m["raw_" + kind][j] / fs), pid_at(m, j, kind), ax, False, ln, call[line_id(q)]) for j in off)
        for j in np.flatnonzero(np.isfinite(q["raw_" + kind]) & (True if skip is None else ~skip)):
            pts.append((float(x[j]), float(q["raw_" + kind][j] / fs), pid_at(q, j, kind), ax, j in q["moved_" + kind], ln, call[line_id(q)]))
        return ln

    ss = v0.s_scale or 1.0
    scale = None
    lines, cards = [], []
    for ax, q in zip(maps, shown):
        v = views.setdefault(q["run"], load_view(q["it"]))
        x = q["B"] / ss
        if scale is None:                                                  # 兩張用同一個色階：比得出來哪邊亮
            if q["lock"]:
                scale, zlab = v.z_scale or 1.0, v.z_label
            else:
                near = np.concatenate([w["D"][np.isfinite(w["D"])] for w in shown])
                scale, du = M.si_scale(np.percentile(np.abs(near), 99) if near.size else 1.0, d_unit, per=fs)
                zlab = f"{M.deriv_symbol(v0.m.z.sym, v0.m.fast.sym)} ({du})"
            top = np.concatenate([_along(w, scale) for w in shown])
            dim = np.concatenate([_along(dict(w, d=SM.first_d(w)), scale) for w in shown])      # 有兩種 Ic：色階照先跳的小台階定，不然大的那一跳把它壓到全黑（v2.205.0）
            top = np.array([2.5 * float(np.median(dim))]) if dim.size >= SS.FEW else top
        D = q.get("show", q["D"]) / scale
        lim = color_limits(D, p.get("range"), p.get("vmin", 0.0), p.get("vmax", 1.0)) if p.get("range", LIGHT) != LIGHT else \
            (0.0, float(np.percentile(top, 80))) if top.size and np.percentile(top, 80) > 0 else color_limits(D, RANGES[0])
        add_map(fig, ax, np.tile(x[:, None], (1, len(q["gm"]))), np.tile(q["gm"] / fs, (len(x), 1)), D, p.get("cmap", "hot"), lim, zlab)
        style = {"d": dict(color_="#22d3ee", lw=1.3, ls="-", marker="o", ms=2.2, label=KINDS["d"]),
                 "v": dict(color_="#4ade80", lw=1.4, ls=":", marker="", label=KINDS["v"])}
        for kind in want:
            st = dict(style[kind])
            dots(ax, q, kind, x, st.pop("color_"), skip=np.isfinite(q["raw_d"]) if kind == "v" and "d" in want else None, **st)
        SM.draw(ax, q, ss, fs, main=True)                                   # 沒有用到的那一種 Ic（v2.205.0，使用者 2026-12-30「所以這邊會有兩種IC」）
        ax.set_title(("I > 0" if q["side"] > 0 else "I < 0 翻成正的") + f"（run {q['run']}）" + (f"　{WAY[1 if swept_up(q) else -1]}" if few and swept_up(q) is not None else ""), fontsize=9)
        ax.set_ylabel(ylab)
        ax.set_xlabel(v0.s_label)
    if maps and len(want) > 1:
        maps[0].legend(fontsize=7, loc="upper right", frameon=True, framealpha=0.85, edgecolor="none")      # 蓋在色圖上：要有底色才看得到字（v2.205.0）

    flips = {}
    for kind, ax in overs.items():
        drawn = {}
        if both_sides:                                                     # 圖例最上面標出實線、虛線是哪一邊（v2.174.0，和 1D 的正負對折一樣）
            for s_, dash in ((1, "-"), (-1, "--")):
                ax.plot([], [], dash, color="0.35", lw=1.4, label=SIDE_KEY[s_], gid="nohover")
        for i, g in enumerate(groups):
            if many and None not in g:
                flips[kind, i] = _flip(g, kind)
            for q in g:
                if q is None:
                    continue
                if not many:
                    drawn[q["side"]] = dots(ax, q, kind, q["B"] / ss, COL[q["side"]], lw=1.1, ls="-", marker="o" if q["side"] > 0 else "s", ms=3,
                         label=f"{'I > 0' if q['side'] > 0 else 'I < 0 翻成正的'}　run {AV.who(q)}")
                    continue
                col, fl = cols[i], flips.get((kind, i))
                if q["side"] < 0 and fl and p.get("tr_flip"):               # 負電流的磁場也反過來：取代原本那條，不然線太多
                    ax.plot(g[0]["B"] / ss, fl["curve"] / fs, "--", lw=1.0, color=col, gid="nohover")
                    continue
                dots(ax, q, kind, q["B"] / ss, col, lw=1.0, ls="-" if q["side"] > 0 else "--", marker="o" if q["side"] > 0 else "s", ms=2,
                     label=tagged[i] if q is next(w for w in g if w is not None) else "_nolegend_")
        for i, g in enumerate(groups):                                         # 沒有用到的那一種 Ic：細點線（v2.205.0）
            for m in [m for q in g if q is not None for m in AV.members(q)]:
                SM.draw(ax, m, ss, fs, color=cols[i] if many else COL[m["side"]], label=None if many else f"　{'I > 0' if m['side'] > 0 else 'I < 0'}")
        see_both(drawn.get(1), drawn.get(-1))
        if pair:
            a, b = pair
            fl = flips[kind] = _flip(pair, kind)
            if fl and p.get("tr_flip"):
                ax.plot(a["B"] / ss, fl["curve"] / fs, "--", lw=1.4, color="0.35", label="I < 0，磁場也反過來", gid="nohover")
                ax.axvline(fl["B0"] / ss, color="0.6", lw=0.9, ls=":", gid="nohover")
        old0 = sorted({round(z / ss, 6) for z in moved.values()})
        for b0 in old0:                                                      # 原本的 0 在哪裡（使用者 2026-12-24：平移磁場軸要標出原本的原點）
            ax.axvline(-b0, color="0.45", lw=0.9, ls=(0, (4, 3)), gid="nohover")
            if len(old0) == 1:
                ax.annotate("原本的 0", (-b0, 0), xycoords=("data", "axes fraction"), xytext=(3 if b0 < 0 else -3, 3), textcoords="offset points",
                            fontsize=6.5, color="0.4", ha="left" if b0 < 0 else "right", va="bottom", gid="nohover")
        ax.set_ylabel(f"Ic ({unit})" if unit else "Ic")
        ax.set_title(KINDS[kind] + ("（虛線 I < 0：電流、磁場都反過來）" if many and pos and neg and p.get("tr_flip") and full else ""), fontsize=9)
        ax.set_xlabel(v0.s_label)
        if any(np.isfinite(q[kind]).any() for q in parts) and (not many or ax is first):
            n_ = len(groups) + 2 * both_sides + SK.add(ax)
            wide = min(n_, 3 if n_ <= 9 else 4)                             # 一列幾項：名字後面有 run 編號，比較長
            rows = -(-n_ // wide)
            if many:                                                       # 圖例橫著放在最上面，留一條空的給它：放角落會壓到線
                ax.set_ylim(0, max([np.nanmax(q[k]) / fs for q in parts for k in want if np.isfinite(q[k]).any()] + [not_reached(q) / fs for q in parts]) * (1.08 + 0.17 * rows))
                ax.legend(fontsize=7, ncol=wide, loc="upper center", columnspacing=1.2, handlelength=1.6)
            else:
                ax.legend(fontsize=7)

    over = [LM.arrows(ax, q["it"], p, ss, fs, {q["side"]: cols[i] if many else COL[q["side"]]}, origin=q.get("zero", 0.0), label=ax is first and not many)
            for ax in overs.values() for i, g in enumerate(groups) for q in g if q is not None]      # 電流沒掃到 Ic 的磁場（v2.206.0）
    if not many:                                                           # 上面兩張同一個縱軸：全部畫完、兩種描法都看過再定範圍（以前照第一張的定，另一張比較高的被切掉）
        high = max([float(np.nanmax(q["raw_" + k])) / fs for q in parts for k in want if np.isfinite(q["raw_" + k]).any()] + over, default=0.0)
        if max(over, default=0.0) > 0:
            first.legend(fontsize=7)
        first.set_ylim(0, 1.06 * high if high > 0 else None)
    bn, _, bu = v0.s_label.partition(" (")
    bu = bu.rstrip(")")
    bn = M.plain(bn)
    rng = lambda y, B: f"{B[np.isfinite(y)].min() / ss:.3g} ~ {B[np.isfinite(y)].max() / ss:.3g} {bu}"      # noqa: E731
    cur = lambda x: f"{x / fs:.4g} {unit}"      # noqa: E731
    table = None
    slow = {i: h for i in full for h in [hysteresis(groups[i], want[0])] if h}      # 一邊是切換、一邊是退回，而且真的有遲滯（v2.207.0）
    if many:
        got = _summary(fig, None if few else gs, groups, xs, xlab, names, full, want, flips, ss, fs, bn, bu, unit, dict(which=p.get("tr_model") or THEORY[0], rn=p.get("tr_rn"), gap=p.get("tr_gap")) if p.get("tr_ab") else None, slow)
        lines += got[0]
        cards, table, more_tables = got[1:]
        lines += [w for i in full for w in _warn(groups[i])]
    head, mids = center_lines(v0, groups, full, many, flips, want, ss, bu)
    head = head + FL.between(items, [(g[0]["run"], g[1]["run"]) for g in groups if g[0] is not None and g[1] is not None]) + FL.off_label(items)
    jumped, jump_table, hops = again_lines([m for q in parts for m in AV.members(q)], "v" if "v" in want else want[0], ss, fs, bu, unit)
    for q, js in hops:                                                       # 重複量的：跳的磁場畫短線，看兩次對不對得上（v2.188.0）
        g_ = next((i for i, g in enumerate(groups) if any(m is q for w in g if w is not None for m in (w, *AV.members(w)))), 0)
        for x_, _d in js:
            for ax in overs.values():
                ax.axvline((x_ - q.get("zero", 0.0)) / ss, ymax=0.12, lw=1.2, color=cols[g_] if many else COL[q["side"]], ls="-" if q["side"] > 0 else "--", gid="nohover")
    odd, odd_ids = spikes(parts, lambda q: (q["v" if "v" in want else want[0]], ["v" if "v" in want else want[0]] * len(q["B"])), call, ss, fs, bu, unit)
    head = [t for g in groups for t in [SM.uneven(*g)] if t] + head + jumped + odd
    head = (AV.words(meant, main, cur, ss, bu) if meant else [AV.offer(again)] if again else []) + head
    zero = I0.look([groups[i] for i in full])                               # 電流零點偏多少（v2.206.0）
    worst = [abs(w["d"]) if w else 0.0 for i in full for w in [_worst(groups[i], main)]]
    told0, why0 = I0.words(zero, p, fs, unit, worst, runs=[r for i in full for q in groups[i] for r in AV.runs_in(q)])
    wrong_T = label_lines(parts) if many and xlab == "T (K)" else []        # 溫度可能標錯的（v2.206.0）
    calm0 = [t for t in told0 if t[0] != "⚠"]                                # 沒有問題的放後面：最上面留給主要的結果
    halfway = [t for i in full for t in (part_only(*groups[i], ss, bu, "差最多"), "" if p.get("tr_zero") else settled(*groups[i], lambda q: q[main], ss, bu)) if t]
    head = wrong_T + (two_places([groups[i] for i in full], p) if main == "v" else []) + halfway + OW.said(list(slow.values()), [q["run"] for i in slow for q in groups[i] if not q["out"]], "正負差多少") + [t for t in told0 if t[0] == "⚠"] + head
    lines = head + [_axis_note(v0, moved, names, ss, bu, p.get("tr_zero"))] \
        + ([] if p.get("tr_ab") and xlab == "T (K)" and len(groups) >= AB_MIN else size_lines(groups, want[0], p.get("tr_rn"), p.get("tr_gap"), fs, unit, JN.area_of(p))) + lines      # 放最上面，不空行：空行以下的段落會收起來
    lines += reading_line(parts, "v" if "v" in want else "d", fs, unit) + calm0
    if blunt:
        lines.append(blunt)
    if pair:
        lines.append(f"正：run {AV.who(pair[0])}，負：run {AV.who(pair[1])}" if pair[0]["run"] != pair[1]["run"] else f"run {pair[0]['run']}：正、負各一半")
        lines += _warn(pair)
    bands = {}
    for q in parts:
        if q["bands"]:
            say = "、".join(cur(a) if b - a < 1e-3 * abs(b) else f"{a / fs:.4g} ~ {cur(b)}" for a, b in q["bands"] if not (flat_all(q) and a <= q["still"] <= b or SM.told(q, a, b)))
            bands.setdefault(say, []).append(f"{q['run']}" if many else f"{q['run']}（{'I > 0' if q['side'] > 0 else 'I < 0'}）")
    if many and lines and bands:
        lines.append("")
    if "v" in want:
        lines += _early_lines([q for q in parts if not SM.has(q)], pair if pair and not any(SM.has(q) for q in pair) else None, flips, ss, fs, bu, unit, many, p.get("tr_on") == ONSET[1])
    lines += SM.words([m for q in parts for m in AV.members(q)], fs, unit, ss, bu)
    lines += dead_lines([m for q in parts for m in AV.members(q)], ss, bu) + own_words([m for q in parts for m in AV.members(q)], fs, unit)
    lines += [f"run {'、'.join(dict.fromkeys(who))} 不隨磁場變的橫線，沒有描：{say}" for say, who in bands.items() if say]      # 每個溫度的橫線常常在同一個地方：寫成一行
    for q in parts:
        if q["Rs"] and "v" in want:
            far = q["g"] >= 0.8 * q["g"][-1]                                 # 一開始的斜率和最大電流那裡差不多 = 從頭到尾都有電阻，不是線路的
            rest = float(np.nanmedian(_slopes_at(q["g"], q["V"], far))) if far.sum() >= 6 else np.inf
            lines.append(f"run {q['run']}：從 I = 0 開始就有 {q['Rs']:.3g} Ω，和大電流時一樣：這個溫度大部分的磁場已經不超導，或 Ic 小到看不出來" if q["Rs"] > 0.6 * rest else
                         f"run {q['run']}：超導的時候也有 {q['Rs']:.3g} Ω（線路串聯的電阻），照原始的 V 描之前先扣掉")
    kind = "v" if "v" in want else want[0]                                  # 原始的 V：很暗的側峰也描得到
    told, found = flat_tails([m for q in parts for m in AV.members(q)], kind, ss, fs, bu, unit, {id(m): names[i] for i, g in enumerate(groups) for q in g if q is not None for m in AV.members(q)} if many else None)
    if told:
        lines += ["", *told]
        if not many:
            draw_tails(overs[kind], found, ss, fs)
            if found and overs[kind].get_legend() is not None:
                overs[kind].legend(fontsize=7)
    doubt = {}
    for kind in want:
        lines.append("")
        lines.append(f"{KINDS[kind]}：" if not many or any(np.isfinite(q[kind]).sum() <= 0.5 * len(q[kind]) or q["moved_" + kind] or q["off_" + kind] for q in parts)
                     else f"{KINDS[kind]}：每一筆都描到一半以上的磁場")
        for q in parts:
            y, n = q[kind], int(np.isfinite(q[kind]).sum())
            if many and n > 0.5 * len(y) and not q["moved_" + kind] and not q["off_" + kind]:
                continue                                                   # 選了很多張：只寫要注意的（描到不到一半、移過、排除過）
            who = f"  run {AV.who(q)}（{'I > 0' if q['side'] > 0 else 'I < 0'}）"
            lines.append(who + (f"描到 {n} / {len(y)} 個磁場（{rng(y, q['B'])}），最大 {cur(np.nanmax(y))}" if n else "描不到（" + _why(kind) + "）")
                         + (f"；其中 {int(q['fill'].sum())} 個用原始的 V 補（空心點）" if kind == "d" and q["fill"].any() else f"；沒有補：{q['no_fill']}" if kind == "d" and q["no_fill"] else "")
                         + (f"；{len(q['moved_' + kind])} 點是你移的" if q["moved_" + kind] else "") + (f"；排除 {len(q['off_' + kind])} 點" if q["off_" + kind] else ""))
        if pair:
            got = _compare(pair, kind, flips.get(kind), ss, fs, bn, bu, unit)
            lines += got[0]
            if got[1] and not cards and slow:
                doubt = {c[0]: OW.MIXED for c in got[1] if c[0] in ("差最多", "η")}
            cards = cards or got[1]
    if pair and len(want) == 2:
        gap = np.concatenate([np.abs(np.where(q["fill"], np.nan, q["d"]) - q["v"]) for q in pair])
        if np.isfinite(gap).any():
            lines += ["", f"兩種描法的差：中位數 {cur(np.nanmedian(gap))}（一個電流點 {cur(float(np.median(np.diff(pair[0]['g']))))}）。"
                      "dV/dI 的峰在跳變的中間，原始的 V 在剛離開零電壓的地方，差半格是正常的"]
    if not cards:
        for q in shown:
            y = q[want[0]]
            if np.isfinite(y).any():
                cards.append(("Ic⁺ 最大" if q["side"] > 0 else "|Ic⁻| 最大", (f"> {fmt_current(not_reached(q))}" if not_reached(q) else fmt_current(float(np.nanmax(y))))))
    export = _tables(parts, want, pair, flips, v0)
    both_kinds = SM.table([m for q in parts for m in AV.members(q)], ss, fs, bu, unit)
    if both_kinds:
        export["two_Ic"] = both_kinds
    if more:
        export["Ic_eta"] = _eta_panel(fig.add_subplot(gs[1, whole], sharex=first), [groups[i] for i in full], [names[i] for i in full],
                                      [cols[i] for i in full] if many else [HU.DELTA], want[0], ss, fs, v0.s_label, unit)
    if wob:
        told, export["Ic_sigma"] = _sigma_panel(fig.add_subplot(gs[1 + more, whole]), groups, xs, names, "v" if "v" in want else want[0], fs, unit)
        lines += ["", *told]
    if still:
        told, export["Ic_at_field"] = AF.panel(fig.add_subplot(gs[1 + more + wob, whole]), groups, xs, names, main, p.get(AF.AT), fs, ss, bn, bu, unit, COL, text_table)
        lines += ["", *told]
    export.update(jump_table)
    if table is not None:
        export = {"Ic_summary": table, **more_tables, **export}
    axes = [*maps, *overs.values()]
    ivs, extra = _fixed(items, parts, groups, overs, want, p, moved, cols if many else None, ss, fs, bu, unit, mids)
    if extra:
        lines[len(head):len(head)] = extra[0]
        lines += extra[1]
        export.update(extra[2])
    if many and slow and len(slow) == len(full):
        doubt["η 最大"] = OW.MIXED
    if why0 or halfway:
        doubt = {**{c[0]: why0 or PART for c in cards if c[0] in ("差最多", "η", "η 最大", *(("磁場反過來差",) if why0 else ()))}, **doubt}      # 中心不受零點影響（v2.207.0）
    from .next_scan import fixed_field
    use = next((groups[i] for i in full if group_way(groups[i]) in mids), None)
    plan = SM.average_plan([m for q in parts for m in AV.members(q)], fs, unit, ss, bu)      # 第一個 Ic 看不到的地方：平均幾次（v2.206.0）
    if any(t.startswith("⚠ 描線混了兩種") for t in head):
        doubt = {**doubt, **{c[0]: PLACES for c in cards if c[0] in ("差最多", "η", "η 最大")}}
    return Result(text="\n".join(lines), cards=cards[:4], doubt=doubt, export=export, taken=by_hand(parts), advice=(fixed_field(mids, use, want[0], ss, fs, bu, unit) if use else []) + plan,
                  pick=dict(ax=axes[0], axes=axes, key="tr_exclude", points=pts, label="點", box=True, names=call,
                            move=lambda pid, yv: _moved(pid, yv * fs, off_), moved=lambda pid: ("fix", pid)) if pts else None,
                  actions=[(t, stay(f)) for t, f in I0.buttons(zero, p, fs, unit, [r for i in full for q in groups[i] for r in AV.runs_in(q)]) + SM.buttons(parts, p)] + fix_actions(parts, odd_ids) + ([("把重掃的平均起來", stay(add_same))] if again else []) + ([("移了的對齊再平均", stay(AV.align_now))] if AV.moved_only(meant) else []) + ([("一個一個對照色圖", _look_at({q["run"] for q in groups[0] if q is not None}, names[0], "gate" if xlab.startswith("V_") else "T"))] if many and not few else [("加上磁場往另一邊掃的", add_other_way)] if few else
                  [(TURNS, open_turns), ("每個溫度都疊上來", open_all), ("看下一個溫度", next_T), ("加上磁場往另一邊掃的", add_other_way), ("和重掃的比跳點", add_rescans), ("每個閘極電壓都疊上來", open_gates), ("看下一個閘極", next_gate), ("用這條線擬合週期、有效面積", use_line)]) + ([] if again else [("加上重掃的並平均", stay(add_same))]),
                  hide_aux=(() if xlab == "T (K)" and len(groups) >= AB_MIN else ("tr_ab",)) + (() if many and xlab == "T (K)" else ("tr_sw",)) + (() if len(groups) >= 3 and xlab == "T (K)" else (AF.ON,)) + (() if ivs else ("tr_iv",)),
                  hint="刪掉一點：點一下（Ctrl+Z 復原）；刪一段：斜著拖一個框，框到好幾條線會問要刪哪一條。描錯的點也可以上下拖到對的位置（變 ◆）；"
                       + ("要看線有沒有描對：圖上方「一個一個對照色圖」" if many and not few else "描到別條線：參數區「只在這段 |I| 找」"))


def _fixed(items, parts, groups, overs, want, p, moved, cols, ss, fs, bu, unit, mids):
    """「加畫：固定磁場量的 IV」（v2.173.0，算法在 fixed_iv.py）→ (找到幾條, None 或 ([摘要…], [下面的字…], {CSV}))。磁場後來去過更遠的地方也在這裡提醒。"""
    from . import fixed_iv as FI
    book = getattr(items[0], "book", None)
    if book is None:
        return 0, None
    infos = [it.info for it in items]
    ivs, gone = FI.find(infos, book.runs), FI.farther(infos, book.runs) if mids else None
    top, low, out = [FI.farther_line(gone)] if gone else [], [], {}
    if ivs and not p.get("tr_iv"):
        top.append(f"同樣條件還有 {len(ivs)} 條停在固定磁場量的 IV：圖上方「＋ 加畫：固定磁場量的 IV」疊上來比")
    if ivs and p.get("tr_iv"):
        axis = FI.map_axis(items[0].info)
        pts = FI.gather(ivs, book, items, parts, p, fs, axis)
        rest = next(iter(moved.values()), 0.0) if moved else 0.0

        def group_of(q):
            ref = q["ways"].get(FI.own_way(q)) or next(iter(q["ways"].values()))
            return next((i for i, g in enumerate(groups) if any(w is ref for w in g)), 0)
        for k, (kind, ax) in enumerate(overs.items()):
            one = FI.merge(pts, kind)
            FI.draw(ax, one, kind, ss, fs, lambda q: moved.get(group_of(q), rest), lambda q: cols[group_of(q)] if cols else COL[q["side"]], many=bool(cols))
            hi = max([q["hi"] for q in one if np.isfinite(q["hi"])], default=0.0) / fs
            if hi > 0.97 * ax.get_ylim()[1]:
                ax.set_ylim(top=1.08 * hi)
            if k == 0 and one:
                head, more, csv = FI.report(one, kind, ss, fs, bu, unit, mids)
                top, low, out = top + [head], ["", *more], {"Ic_fixed_field": csv}
    return len(ivs), (top, low, out) if top or low else None


def _eta_panel(ax, pairs, names, cols, kind, ss, fs, slab, unit):
    """正負差多少（η）對磁場，一組一條；回傳 ⇩ CSV 的表（一列一個磁場，好幾組就接在一起）。"""
    rows = []
    for (a, b), name, col in zip(pairs, names, cols):
        here = np.interp(a["B"], b["B"], b[kind], left=np.nan, right=np.nan)
        with np.errstate(divide="ignore", invalid="ignore"):
            eta = 100 * RE.minus(a[kind], here) / np.where(a[kind] + here > 0, a[kind] + here, np.nan)
        if np.isfinite(eta).any():
            ax.plot(a["B"] / ss, eta, "-o", color=col, ms=2.5, lw=1.0, label=name)
        rows += [[name, x / ss, u / fs, w / fs, float(RE.minus(u, w)) / fs, e] for x, u, w, e in zip(a["B"], a[kind], here, eta)]
    ax.axhline(0, color="0.6", lw=0.8, gid="nohover")
    ax.set_xlabel(slab)
    ax.set_ylabel("η (%)")
    ax.set_title(f"η 對磁場（(Ic⁺ − |Ic⁻|) ÷ (Ic⁺ + |Ic⁻|)，{KINDS[kind]}）", fontsize=9)
    if len(ax.get_lines()) > 2:
        ax.legend(fontsize=7, ncol=min(len(pairs), 5))
    un = unit.replace("μ", "u")
    return ["set", M.plain(slab), f"Ic+ ({un})", f"|Ic-| ({un})", f"Ic+ - |Ic-| ({un})", "eta (%)"], rows


AB_MIN = 4           # 理論線：幾個溫度以上才擬合（兩個參數，三個點什麼都疊得起來）


def _slopes_at(g, V, cols):
    """每一列在 cols 那幾格的斜率。"""
    from ..core.icfit import _row_slopes
    use = np.isfinite(V) & cols[None, :]
    r = _row_slopes(g, V, use)[0]
    return r if len(r) else np.array([np.inf])


def normal_R(groups, kind):
    """每一張各找一次接面的 R_N → dict(R 中位數, lo, hi, n = 幾張, of = 共幾張, top 用到的最大電流, drift) 或 None。橫線（引線、接點的轉變）以上不用。"""
    from ..core import icfit as F
    got, qs = [], [q for g in groups for q in g if q is not None and not q.get("raw_ac")]
    for q in qs:
        y = np.where(np.isfinite(q[kind]), q[kind], q["v" if kind == "d" else "d"])
        if not np.isfinite(y).any():
            continue
        x = q["gm"] if q["lock"] else q["g"]
        wall = [a for a, _b in q["bands"] if a > np.nanmin(y)]
        stop = min(wall) - 3 * float(np.median(np.diff(x))) if wall else np.inf
        r = F.normal_resistance(x, q["D"] if q["lock"] else q["V"], y, stop, q["Rs"], q["lock"])
        if r is not None:
            got.append(dict(r, wall=bool(wall)))
    if not got:
        return None
    R = np.array([r["R"] for r in got])
    lo, hi = np.percentile(R, [16, 84]) if len(R) > 2 else (R.min(), R.max())
    return dict(R=float(np.median(R)), lo=float(lo), hi=float(hi), n=len(R), of=len(qs), top=max(r["top"] for r in got),
                drift=float(np.median([r["drift"] for r in got])), wall=any(r["wall"] for r in got))


def _drift(auto):
    """R_N 還在變 → 一句話。"""
    return f"斜率到最大的電流還在變（後半段{'大' if auto['drift'] > 0 else '小'} {100 * abs(auto['drift']):.0f} %）" if abs(auto["drift"]) > 0.1 else ""


def size_lines(groups, kind, rn, gap, fs, unit, area=None):
    """一個溫度也寫 R_N 和 Ic·R_N（v2.171.0；以前要四個溫度、打開理論線才有）。好幾個溫度用最低溫的那一組。"""
    from ..core import icfit as F
    from ..core.common import fmt_T
    T = [[q["it"].T for q in g if q is not None and q["it"].T is not None] for g in groups]
    i = min(range(len(groups)), key=lambda j: min(T[j], default=np.inf))
    Ic = [float(np.nanmax(q[kind])) for q in groups[i] if q is not None and np.isfinite(q[kind]).any()]
    if not Ic:
        return []
    mine = to_float(rn)
    auto = None if mine else normal_R([groups[i]], kind)
    big = float(np.mean(Ic))
    if not mine and auto is None and any(q is not None and q.get("raw_ac") for q in groups[i]):      # v2.208.0：以前照寫「R_N = 1.4e-06 Ω」
        return ["接面大小：" + (("、".join(JN.size_words(area, big)) + "；") if area else "") + "算不出 R_N（lock-in 還沒除以交流激發，要在資料處理加「lock-in → dV/dI」）"]
    if not mine and auto is None:
        return ["接面大小：" + "、".join(JN.size_words(area, big)) + f"（最大的 Ic = {big / fs:.4g} {unit}）；找不到 R_N"] if area else ["接面大小：找不到 R_N（要有電流到 Ic 的 2.5 倍以上、又在橫線以下的地方）；知道的話在參數區填「接面的 R_N」"]
    R = mine or auto["R"]
    mV = 1e3 * R * big
    line = (f"接面大小：R_N = {R:.4g} Ω（{'你填的' if mine else '自動'}）、最大的 Ic = {big / fs:.4g} {unit} → Ic·R_N = {mV:.3g} mV"
            + (f"（{fmt_T(sum(T[i]) / len(T[i]))}）" if T[i] else ""))
    D = to_float(gap)
    if D:
        line += f" = {mV / D:.2g} × Δ/e（T 遠低於 Tc 時的上限：" + "、".join(f"{m} {v:.3g}" for m, v in F.JJ_ICRN.items()) + "）"
    out = [line] + (["  " + "、".join(JN.size_words(area, big, R)) + f"（面積 {area:g} μm²）"] if area else [])
    if auto and _drift(auto):
        out.append("  ⚠ " + _drift(auto) + "，R_N 只當參考")
    return out


def dead_lines(parts, ss, bu, most=4):
    """連著四個以上的磁場沒有零電壓（電壓從 I = 0 就有）→ 幾行字（v2.207.0）；干涉圖案的谷剛好掉到 0 的一兩個不寫。
    中間忽然沒有的 = 那時候的狀態不一樣（⚠）；最外面的可能真的超過臨界磁場了，慢慢變小到 0 的 Ic 就是 0。"""
    out = []
    for q in parts:
        got = [(a, b) for a, b in BL.groups(q["dead"]) if b - a >= 3] if "dead" in q else []
        kind = lambda a, b: "zero" if np.isfinite(q["raw_v"][a]) else "edge" if a == 0 or b == len(q["dead"]) - 1 else "odd"      # noqa: E731, B023
        for which, tail in (("odd", "，左右的磁場 Ic 還很大：那時候的狀態不一樣（溫度高了、磁通跳動），沒有給 Ic"),
                            ("edge", "，旁邊的磁場 Ic 還很大：超過臨界磁場，或那時候的溫度高了，沒有給 Ic"), ("zero", "，Ic 記成 0，找磁場中心的時候不算")):
            mine = [(a, b) for a, b in got if kind(a, b) == which]
            if mine:
                say = "、".join(f"{q['B'][a] / ss:.3g} ~ {q['B'][b] / ss:.3g}".replace("-", "−") for a, b in mine[:3]) + (" …" if len(mine) > 3 else "")
                out.append(("⚠ " if which == "odd" else "") + f"run {q['run']} {'I > 0' if q['side'] > 0 else 'I < 0'} 有 {sum(b - a + 1 for a, b in mine)} 個磁場沒有零電壓（{say} {bu}，電壓從 I = 0 就有）{tail}")
    return out[:most] + ([f"… 共 {len(out)} 邊有這種磁場"] if len(out) > most else [])


PLACES = "有的磁場讀到電壓先離開 0 的地方、有的讀到大的那一跳，差會多報或少報。到「二極體效應 JDE」看，那裡每個磁場用同一種"


def two_places(pairs, p):
    """描線一條裡混了兩種地方（電壓先離開 0、大的那一跳）的 → 一行字（v2.227.0；_leave.mixed）。自己選了第二個 Ic、自己限了電流範圍的不說。"""
    from . import _leave as LV
    pairs = [g for g in pairs if g[0] is not None and g[1] is not None]
    if not pairs or SM.which(p) == 2 or any(p.get(k) not in (None, "") for k in ("tr_lo", "tr_hi")):
        return []
    seen = {i: w for i, g in enumerate(pairs) for w in [LV.look(*g)] if w}
    if not LV.mixed(pairs, seen):
        return []
    runs = "、".join(" / ".join(AV.who(q) for q in pairs[i]) for i in list(seen)[:3]) + (" …" if len(seen) > 3 else "")
    return [f"⚠ 描線混了兩種 Ic（run {runs}）：大的那一跳之前電壓就先離開 0，有的磁場讀到那裡、有的讀到大的那一跳，正負差、最大值會多報或少報。到「二極體效應 JDE」看，那裡每個磁場用同一種"]


def places_of(items, p):
    """自己沒有描線結果的頁（正負對折、多筆 Ic(B)）用：two_places。"""
    got = [dict(q, it=it, run=it.run_id, m=m) for it in items for m in [sharp(it).map2d()] for q in item_parts(m, I0.without(p), I0.unit_of(m), it.run_id)]
    return two_places(match_pairs([q for q in got if q["side"] > 0], [q for q in got if q["side"] < 0]), p)


def dead_of(items, p, ss, bu):
    """自己沒有描線結果的頁（切換電流、正負對折）用：dead_lines。"""
    return dead_lines([dict(q, run=it.run_id) for it in items for m in [sharp(it).map2d()] for q in item_parts(m, I0.without(p), I0.unit_of(m), it.run_id)], ss, bu)


def _early_lines(parts, pair, flips, ss, fs, bu, unit, many, first):
    """主要跳上去之前就有一點點電壓：說在哪些磁場、有多少。正、負在反過來的磁場都有 → 比較像樣品真的有，不是放大器在飄。"""
    got = [q for q in parts if np.isfinite(q["early"]).sum() >= max(4, 0.04 * len(q["early"]))]
    if not got:
        return []
    tail = "" if first else "。要描那裡：參數「原始的 V 停在哪裡」選「剛離開零電壓」"
    if many:
        return [f"run {'、'.join(dict.fromkeys(str(q['run']) for q in got))}：有些磁場在主要跳上去之前就有一點點電壓" + tail]
    out = []
    at = lambda q, k: f"{np.percentile(q['B'][np.isfinite(q['early'])], k) / ss:.2g}"      # noqa: E731
    for q in got:
        ok = np.isfinite(q["early"])
        v = f"{q['pre'] * 1e3:.2g} mV" if q["pre"] >= 1e-3 else f"{q['pre'] * 1e6:.2g} μV"
        v = "電阻（" if q["lock"] else f"電壓（約 {v}，"
        out.append(f"run {q['run']}（{'I > 0' if q['side'] > 0 else 'I < 0'}）：{int(ok.sum())} 個磁場（大多在 {at(q, 5)} ~ {at(q, 95)} {bu}）"
                   f"在主要跳上去之前就有一點點{v}從 {np.nanmin(q['early']) / fs:.3g} ~ {np.nanmax(q['early']) / fs:.3g} {unit} 開始）")
    fl = (flips.get("d") or flips.get("v")) if pair else None
    if fl and len(got) == 2:
        a, b = pair
        ea, eb = np.isfinite(a["early"]), np.isfinite(b["early"]).astype(float)
        at = 2 * fl["B0"] - a["B"]
        there = np.interp(at, b["B"], eb, left=np.nan, right=np.nan)
        both, base = np.nanmean(there[ea] > 0.5) if np.isfinite(there[ea]).any() else 0.0, float(eb.mean())
        if both >= 0.6 and both > base + 0.25:
            out.append("  正、負電流在反過來的磁場都有：比較像樣品真的先有一點電阻（例如渦旋在動），不是放大器在飄")
    out[-1] += tail
    return out


def _sizes(fits, groups, kind, rn, gap):
    """Ic(0)·R_N 有多大（mV）、是那一種接面上限的幾倍 → (一行說明, {模型: (mV, 幾倍, Δ meV)}, R_N 不可靠的理由 [字…])。"""
    from ..core import icfit as F
    mine, D = to_float(rn), to_float(gap)
    auto = None if mine else normal_R(groups, kind)
    if not mine and auto is None:
        wall = any(q is not None and q["bands"] for g in groups for q in g)
        return ("大小（Ic·R_N）沒有比：找不到 R_N。要有電流到 Ic 的 2.5 倍以上的地方" + ("（橫線以上是引線的轉變，不用）" if wall else "") + "；可以在參數區自己填「接面的 R_N」", {}, [])
    R, out, bad = mine or auto["R"], {}, []
    for f in fits:
        if f["model"] in F.JJ_ICRN:
            d = D or 1.764 * F.K_MEV * f["Tc"]
            mV = 1e3 * R * float(np.mean(f["amp"]))
            out[f["model"]] = (mV, mV / (F.JJ_ICRN[f["model"]] * d), d)
    d0 = D or 1.764 * F.K_MEV * fits[0]["Tc"]
    if auto:
        if _drift(auto):
            bad.append(_drift(auto))
        if 1e3 * auto["top"] * R < 2 * d0:
            bad.append(f"電壓只到 {1e3 * auto['top'] * R:.3g} mV，還沒超過 2Δ/e（{2 * d0:.3g} mV），可能是能隙裡面的電阻")
    say = f"大小：R_N = {R:.4g} Ω（" + ("你填的" if mine else f"自動，{auto['n']} / {auto['of']} 張找得到" + (f"，{auto['lo']:.4g}～{auto['hi']:.4g}" if auto["n"] > 1 else "") + ("，只用橫線以下" if auto["wall"] else ""))
    say += f"）、Δ(0) = {d0:.3g} meV（{'你填的' if D else '1.764 k·Tc'}）"
    return say, out, bad


def _judge(fits, best, steps, big, sizes, shaky, known):
    """形狀＋大小 → (幾句話, 結果卡)。大小只能用來「排除」：超過那一種的上限就不是它；比上限小很常見（界面、雜訊），排除不了誰。known：Δ 是使用者填的。"""
    from ..core import icfit as F
    name = lambda m: f"{m}（{F.JJ[m]}）"      # noqa: E731
    same, by = [f["model"] for f in fits if f["same"]], {f["model"]: f for f in fits}
    ratio = {m: v[1] for m, v in sizes.items()}
    over = [m for m in same if ratio.get(m, 0) > F.JJ_OVER[known] and not shaky]
    left = [m for m in same if m not in over]
    if best["rms"] > max(0.05, 1.5 * max(steps) / big):
        return [f"  = 每一種都不太合（最合的也差 {100 * best['rms']:.0f} %）：低溫的 Ic 被加熱或雜訊壓小、溫度沒有等穩、接面不均勻時會這樣"], ("像哪種接面", "都不太合")
    if len(same) == 1:
        say = f"  = 形狀最像 {name(same[0])}" + (f"，T₀ = {best['T0']:.3g} K（E_Th ≈ {best['T0'] * 541.4:.3g} μeV）" if best["T0"] else "")
    else:
        say = f"  = 形狀分不出來：{'、'.join(same)} 都合得起來"
    tail = "溫度多量幾個、量到 0.95 Tc，每一步電流小一點，才分得開"
    gone = "、".join(f"{m} 上限的 {ratio[m]:.2g} 倍" for m in over)
    if over and not left:
        return [say + f"；可是大小是{gone}，不可能這麼大：R_N 裡有引線的電阻、Δ 比填的大，或不是這幾種"], ("像哪種接面", f"{'／'.join(same)} 的形狀，大小不合")
    pick = by[left[0]]
    if over:
        say += f"；大小是{gone}，超過了 → 剩 {'、'.join(name(m) for m in left)}"
    elif len(same) > 1:
        say += "。" + tail
    if len(left) == 1:
        card = f"{name(left[0])}，Tc {pick['Tc']:.3g} K"
    else:
        card = f"分不出 {'／'.join(left)}"
    out = [say]
    small = [ratio[m] for m in left if m in ratio]
    if small and not over and min(small) >= 0.5 and not shaky and len(left) == 1:
        out[0] += f"；大小是它上限的 {small[0]:.2g} 倍，也說得通"
    if small and max(small) < 0.5 and not shaky:
        out.append(f"  大小只有上限的 {max(small):.2g} 倍以下：界面不乾淨、雜訊或加熱讓切換電流變小時常見，排除不了哪一種")
    return out, ("像哪種接面", card)


def label_lines(parts):
    """好幾個溫度：哪一筆的 Ic 不照溫度排（多半是溫度標錯，core/order_t.py，v2.206.0）→ 幾行提醒。用主要跳上去的那條、沒扣零點的；電流沒掃到的不算。"""
    from ..core import order_t as OT
    rows = []
    for m in {id(m): m for q in parts for m in AV.members(q)}.values():
        y = I0.main_line(m)
        if np.isfinite(y).mean() > 0.3 and not not_reached(m) and not m["lock"]:
            rows.append((m["it"], np.nanmax(y), float(np.median(np.diff(m["g"]))), m["side"]))
    return OT.of_items(rows, fmt_current)


def not_reached(q):
    """這一邊有沒有磁場電流沒掃到 Ic → 掃到多少 A（真正最大的 Ic 比這個大）；都有掃到 = 0。"""
    return max((float(m["g"][-1]) for m in AV.members(q) if np.any(m.get("beyond", False))), default=0.0) if q is not None else 0.0


def _theory(ax, groups, xs, top, sides, fs, unit, which=THEORY[0], kind="d", rn="", gap=""):
    """「最大的 Ic 對溫度」那張加畫接面的理論線（v2.169.0）：Ic⁺、|Ic⁻| 一起擬合（同一個接面：Tc 共用、大小各自），
    穿隧 AB、短接面 KO-1／KO-2、長接面 SNS 都比，畫最合的（或指定的）那一種 → (文字, ⇩ CSV 的表, 結果卡)。"""
    from ..core import icfit as F
    data, steps = [], [0.0]
    for side, name in sides:
        qs = [g[0 if side > 0 else 1] for g in groups]
        T = np.array([np.nan if q is None else float(q["it"].T or x) for q, x in zip(qs, xs)])      # 每一筆自己的溫度（正、負兩張常差一點）
        ok = np.isfinite(T) & np.isfinite(top[side]) & (top[side] > 0) & ~np.array([not_reached(q) > 0 for q in qs])      # 沒掃到最大 Ic 的溫度不拿來擬合（v2.206.0）
        if len(np.unique(np.round(T[ok], 4))) >= AB_MIN:
            data.append((side, name, T[ok], top[side][ok]))
            steps += [float(np.median(np.diff(q["g"]))) for q in qs if q is not None]
    if not data:
        return [], {}, []
    sets = [(T, y) for _s, _n, T, y in data]
    big = max(float(y.max()) for _T, y in sets)
    fits = F.jj_compare(sets, max(steps))
    alone = not fits
    if alone:                                                                 # 點太少，分不出哪一種：照舊只畫 AB
        f = F.jj_fit("AB", sets)
        fits = [dict(f, rms=(f["rss"] / f["n"]) ** 0.5 / big, d=0.0, same=True)]
    by, best = {f["model"]: f for f in fits}, fits[0]
    shown = by.get(which.partition("（")[0], best)
    Tmin = min(float(T.min()) for T, _y in sets)
    for k, (side, _name, _T, _y) in enumerate(data):
        x = np.linspace(0.7 * Tmin if shown["model"] == "SNS" else 0.0, shown["Tc"], 161)[1:]      # SNS 的式子低溫不成立：不要畫到 0
        ax.plot(x, F.jj_value(shown, k, x) / fs, ":", color=COL[side], lw=1.3, gid="nohover",
                label=f"{shown['model']}（Tc {shown['Tc']:.3g} K）" if k == 0 else "_nolegend_")
    ax.set_ylim(0, 1.06 * max(float(np.max(ln.get_ydata()[np.isfinite(ln.get_ydata())], initial=0.0)) for ln in ax.get_lines()))      # 理論線到 T = 0 比量到的高
    ax.legend(fontsize=7)
    told, sizes, shaky = _sizes(fits, groups, kind, rn, gap)
    head = ["", "Tc (K)", "可能的範圍", *[f"{n}(0)" for _s, n, _T, _y in data], "平均差", "", *(["Ic(0)·R_N", "上限的幾倍"] if sizes else [])]
    grid = [head]
    for f in fits:
        zero, size = [F.jj_zero(f, k) for k in range(len(data))], sizes.get(f["model"])
        grid.append([f"{f['model']} {F.JJ[f['model']]}", f"{f['Tc']:.3g}", f"{f['lo']:.3g}～{f['hi']:.3g}" if np.isfinite(f["hi"]) else f"{f['lo']:.3g} 以上",
                     *["—" if z is None else f"{z / fs:.4g}" for z in zero], f"{100 * f['rms']:.1f} %",
                     "" if alone else "最合" if f is best else "一樣合" if f["same"] else "不合",
                     *([f"{size[0]:.3g} mV", f"{size[1]:.2g}"] if size else ["—", "—"] if sizes else [])])
    who = "、".join(n for _s, n, _T, _y in data)
    say = ["", f"最大的 Ic 對溫度，和接面的理論線比（{who}" + ("一起擬合，Tc 共用" if len(data) > 1 else "") + f"；電流 {unit}）："] + ["  " + t for t in text_table(grid)]
    say.append("  " + told)
    say += [f"  ⚠ R_N 不太可靠：{'；'.join(shaky)}。只當參考，不拿來排除"] if shaky else []
    if alone:
        say.append("  溫度還太少，只畫穿隧（AB）的；五個溫度以上、正負都有，才比得出像哪一種接面")
        card = ("Tc（AB）", f"{best['Tc']:.3g} K")
    else:
        more, card = _judge(fits, best, steps, big, sizes, shaky, bool(to_float(gap)))
        say += more
    if not alone and "SNS" not in by:
        say.append("  長接面（SNS）多一個參數，要五個溫度以上才比")
    if best["hi"] > 1.15 * best["lo"]:
        say.append(f"  Tc 還定不準：最小的 Ic 還有最大的 {100 * min(float(y.min()) for _T, y in sets) / big:.0f} %，要再量幾個更高的溫度")
    un, names = unit.replace("μ", "u"), [M.plain(n) for _s, n, _T, _y in data]
    x = np.linspace(0, max(f["Tc"] for f in fits), 201)[1:]
    curves = [F.jj_value(f, k, x) / fs for f in fits for k in range(len(data))]
    return say, {"Ic_theory": (["T (K)"] + [f"{n} {f['model']} ({un})" for f in fits for n in names], [[float(t), *(float(c[i]) for c in curves)] for i, t in enumerate(x)]),
                 "Ic_theory_fit": (["model", "Tc (K)", "Tc low", "Tc high", "T0 (K)", *[f"{n} at 0 K ({un})" for n in names], "rms (% of max)", "dAICc", "Ic(0)*R_N (mV)", "x upper limit"],
                                   [[f["model"], f["Tc"], f["lo"], f["hi"], f["T0"] if f["T0"] else np.nan,
                                     *[np.nan if F.jj_zero(f, k) is None else F.jj_zero(f, k) / fs for k in range(len(data))], 100 * f["rms"], f["d"], *(sizes.get(f["model"], (np.nan, np.nan))[:2])] for f in fits])}, [card]


def sigma_of(q, kind):
    """一條描線的隨機跳動 → (σ, 誤差, 看得出來嗎, 電流一格, 典型的 Ic)（A）。平均過的：用原本的每一張（平均過的會變小）。"""
    got, w = [], AV.members(q)
    for m in w:
        o = np.argsort(m["B"], kind="stable")
        o = o[np.isfinite(m[kind][o])]
        b, y, step = m["B"][o], m[kind][o], float(np.median(np.diff(m["g"])))
        got.append((*RE.wobble(y, step, [int(np.searchsorted(b, x)) - 1 for x, _d in J.find(b, y, step)]), step))
    got = [g for g in got if np.isfinite(g[0])]
    if not got:
        return None
    s, step = float(np.sqrt(np.mean([g[0] ** 2 for g in got]))), max(g[3] for g in got)
    return s, float(np.mean([g[1] for g in got])) / np.sqrt(len(got)), s >= 0.5 * step, step, float(np.nanmedian(w[0][kind]))


def _sigma_panel(ax, groups, xs, names, kind, fs, unit):
    """「加畫：Ic 的隨機跳動對溫度」（v2.199.0，使用者 2026-12-29）→ (幾行字, 匯出的表)。"""
    grid, rows, use = [["", "σ(Ic⁺)", "σ(|Ic⁻|)", "σ ÷ Ic"]], [], []
    for side, name, mk in ((0, "Ic⁺", "o"), (1, "|Ic⁻|", "s")):
        got = [(xs[i], sigma_of(g[side], kind)) for i, g in enumerate(groups) if g[side] is not None and np.isfinite(g[side][kind]).sum() >= 14]
        got = [(T, s) for T, s in got if s is not None]
        good, low = [w for w in got if w[1][2]], [w for w in got if not w[1][2]]
        if good:
            ax.errorbar([T for T, _s in good], [s[0] / fs for _T, s in good], yerr=[s[1] / fs for _T, s in good], fmt=mk, ms=5, color=COL[1 if side == 0 else -1], capsize=3, lw=1.0, label=f"σ({name})")
        if low:
            ax.plot([T for T, _s in low], [0.5 * s[3] / fs for _T, s in low], "v", ms=6, mfc="none", mec=COL[1 if side == 0 else -1], ls="none", label=f"σ({name})：小於（半格電流）")
        use += [(T, *s) for T, s in good]
    say = lambda s: "" if s is None else f"{s[0] / fs:.2g} ± {s[1] / fs:.1g}" if s[2] else f"< {0.5 * s[3] / fs:.2g}"      # noqa: E731
    for i, (g, name) in enumerate(zip(groups, names)):
        two = [None if q is None or np.isfinite(q[kind]).sum() < 14 else sigma_of(q, kind) for q in g]
        rel = [100 * s[0] / s[4] for s in two if s is not None and s[2] and s[4] > 0]
        grid.append([name, *(say(s) for s in two), f"{np.mean(rel):.2g} %" if rel else ""])
        rows.append([xs[i], *(v for s in two for v in ((s[0] / fs, s[1] / fs, 0.5 * s[3] / fs) if s is not None else (np.nan,) * 3))])
    un = unit.replace("μ", "u")
    out = [f"Ic 的隨機跳動 σ（{unit}；每個磁場只切換一次，從旁邊的點差多少算的，線的彎曲、跳點、電流格子都扣掉）："] + ["  " + t for t in text_table(grid)]
    T, s, e, Ic = (np.array([w[k] for w in use]) for k in (0, 1, 2, 5)) if use else (np.array([]),) * 4
    if len(set(np.round(T, 3))) >= 3:
        y, w = np.log(s / np.cbrt(Ic)), s / np.maximum(e, 0.05 * s)           # σ ÷ Ic^⅓ 隨溫度的幾次方：熱擾動 = 2/3
        x = np.log(T) - np.average(np.log(T), weights=w ** 2)
        c = np.average(y, weights=w ** 2)
        n = float(np.sum(w ** 2 * x * (y - c)) / np.sum(w ** 2 * x ** 2))
        chi = float(np.sum((w * (y - c - n * x)) ** 2)) / max(len(T) - 2, 1)
        err = float(np.sqrt(max(chi, 1.0) / np.sum(w ** 2 * x ** 2)))
        a = float(np.exp(np.average(y - 2 / 3 * np.log(T), weights=w ** 2)))
        Tu = np.unique(T)
        Iu = np.array([np.mean(Ic[T == t]) for t in Tu])
        tt = np.linspace(Tu[0], Tu[-1], 60)
        ax.plot(tt, a * np.cbrt(np.interp(tt, Tu, Iu)) * tt ** (2 / 3) / fs, "--", color="0.45", lw=1.1, label="熱擾動的樣子（只調高度）", gid="nohover")
        out.append(f"  σ ÷ Ic^⅓ 隨溫度的次方 = {n:.2f} ± {err:.2f}（熱擾動造成的是 0.67）：" + (
            "和熱擾動合得起來" if abs(n - 2 / 3) <= 2 * err and err < 0.35 else "誤差太大，還看不出來：多量幾個溫度、或磁場點數多一點" if abs(n - 2 / 3) <= 2 * err else
            "長得比熱擾動慢。低溫不再變小：量測的雜訊或量子穿隧；高溫反而變小：常見於相位擴散" if n < 2 / 3 else "長得比熱擾動快：高溫那幾張可能還有別的（溫度不穩、磁通在動）"))
    elif use:
        out.append("  三個以上的溫度看得出 σ，才會和熱擾動的樣子比")
    else:
        out.append("  都比半格電流小：電流格子改細才看得出來")
    out.append("  要更準：停在一個磁場重複量幾十次（1D 的「重複量 I⁺、I⁻」）")
    ax.set_xlabel("T (K)")
    ax.set_ylabel(f"σ ({unit})")
    ax.set_title("Ic 的隨機跳動對溫度", fontsize=9)
    ax.set_ylim(bottom=0)
    if ax.get_legend_handles_labels()[0]:
        ax.legend(fontsize=7)
    return out, (["T (K)"] + [f"{h} ({un})" for c in ("Ic+", "|Ic-|") for h in (f"sigma {c}", f"sigma {c} error", f"half step {c}")], rows)


def _summary(fig, gs, groups, xs, xlab, names, full, want, flips, ss, fs, bn, bu, unit, theory=None, slow=()):
    """好幾組：Ic 最大值、η 對溫度（閘極）。回傳 (文字, 結果卡, 表, 理論線的表)。gs = None：只要文字和表，不畫（下面放色圖的時候）。slow：一邊切換、一邊退回的那幾組，η 的結果卡不用。"""
    main = want[0]
    whole = slice(None)
    top = {side: np.array([np.nan if q is None or not np.isfinite(q[main]).any() else np.nanmax(q[main]) for q in (g[0 if side > 0 else 1] for g in groups)])
           for side in (1, -1)}
    past = {side: np.array([not_reached(g[0 if side > 0 else 1]) for g in groups]) for side in (1, -1)}      # 電流沒掃到最大 Ic 的那幾組：掃到多少（v2.206.0）
    if gs is not None:
        ax = fig.add_subplot(gs[-1, 0 if len(full) > 1 else whole])
        for side, name, ls, mk in ((1, "Ic⁺", "-", "o"), (-1, "|Ic⁻|", "--", "s")):
            low = past[side] > 0
            if np.isfinite(top[side]).any():
                ax.plot(xs, np.where(low, np.nan, top[side]) / fs, ls + mk, color=COL[side], ms=4, lw=1.2, label=name)
            if low.any():
                ax.plot(np.asarray(xs, float)[low], past[side][low] / fs, "^", color=COL[side], ms=5, mfc="none", mew=0.9, ls="none", gid="nohover", label="真正的更大（電流沒掃到）" if side > 0 or not (past[1] > 0).any() else "_nolegend_")
        ax.set_xlabel(xlab)
        ax.set_ylabel(f"Ic ({unit})" if unit else "Ic")
        if xlab == "run" and len(xs) <= 12:                                # run 編號：只標量過的那幾個，不要 27.25
            ax.set_xticks(xs, names if len(xs) <= 4 else [f"{x:g}" for x in xs])
        ax.set_title(f"最大的 Ic（{KINDS[main]}）", fontsize=9)
        ax.set_ylim(bottom=0)
        ax.legend(fontsize=7)
    worst = {side: {i: _worst(groups[i], main, side) for i in full} for side in (1, -1)}      # 正負不對稱會跟著磁場換邊：兩邊各找一個，才不會一下正一下負
    if len(full) > 1 and gs is not None:
        axe = fig.add_subplot(gs[-1, 1], sharex=ax)
        for side, ls, name in ((1, "-o", "Ic⁺ 大最多的磁場"), (-1, "--s", "|Ic⁻| 大最多的磁場")):
            at = [i for i in full if worst[side][i]]
            if at:
                axe.plot([xs[i] for i in at], [worst[side][i]["eta"] for i in at], ls, color=COL[side], ms=4, lw=1.2, label=name)
        axe.axhline(0, color="0.6", lw=0.8, gid="nohover")
        axe.set_xlabel(xlab)
        axe.set_ylabel("η (%)")
        axe.set_title(f"η 對{ {'T (K)': '溫度', 'run': ' run'}.get(xlab, '閘極電壓')}（(Ic⁺ − |Ic⁻|) ÷ (Ic⁺ + |Ic⁻|)）", fontsize=9)
        axe.legend(fontsize=7)
    cur = lambda x: f"{x / fs:.4g} {unit}"      # noqa: E731
    num = lambda x: f"{x / fs:.4g}" if np.isfinite(x) else "描不到"      # noqa: E731
    sides = [(1, "Ic⁺"), (-1, "|Ic⁻|")]
    head = ["", "run"] + [f"{lab} 最大" for side, lab in sides if np.isfinite(top[side]).any()]
    if full:
        head += [f"{lab} 大最多（{bn}、η）" for _s, lab in sides] + ["中心 B₀", "磁場反過來，差的中位數"]
    grid, rows = [head], []
    for i, (g, name) in enumerate(zip(groups, names)):
        runs = " / ".join(dict.fromkeys(AV.who(q) for q in g if q is not None))
        ws, fl = [worst[side].get(i) for side in (1, -1)], flips.get((main, i))
        row = [name, runs] + [("" if g[0 if side > 0 else 1] is None else f"> {num(past[side][i])}" if past[side][i] else num(top[side][i])) for side, _lab in sides if np.isfinite(top[side]).any()]
        if full:
            row += [f"{RE.signed(w['d'] / fs, '.4g')}（{w['B'] / ss:.3g}、{RE.pct(w['eta'])}）" if w else "" for w in ws]
            half = 0.5 * max(float(np.median(np.diff(q["g"]))) for q in g if q is not None)              # 差不到半格：寫「< 半格」，不寫 4e-16 這種
            gap = lambda v, half=half: f"{v / fs:.3g}" if v >= half else f"< {half / fs:.2g}"      # noqa: E731
            row += [" ± ".join(pm(fl["raw"] / ss, fl["err"] / ss)[:2]), (f"{gap(fl['same'])} → " if np.isfinite(fl["same"]) else "") + gap(fl["med"])] if fl else ["", ""]
        grid.append(row)
        rows.append([xs[i], runs, *(np.nan if past[s_][i] else top[s_][i] / fs for s_ in (1, -1))] + [v for w in ws for v in ((w["d"] / fs, w["B"] / ss, w["eta"]) if w else (np.nan,) * 3)]
                    + ([fl["raw"] / ss, fl["err"] / ss] if fl else [np.nan] * 2) + ([past[s_][i] / fs or np.nan for s_ in (1, -1)] if any(past[s_].any() for s_ in (1, -1)) else []))
    lines = [f"{len(groups)} 組（{names[0]}{'、' if names[0] in WAY.values() else ' ~ '}{names[-1]}），{KINDS[main]}（電流 {unit}、磁場 {bu}）："] + ["  " + t for t in text_table(grid)]
    say, extra, told = _theory(ax, groups, xs, top, sides, fs, unit, kind=main, **theory) if theory and xlab == "T (K)" and gs is not None else ([], {}, [])
    lines += say
    un = unit.replace("μ", "u")
    table = ([xlab, "runs", f"Ic+ max ({un})", f"|Ic-| max ({un})"] + [h for c in ("largest +", "largest -") for h in (f"{c}(Ic+ - |Ic-|) ({un})", f"at {bn} ({bu})", "eta (%)")]
             + [f"flip centre B0 ({bu})", f"B0 error ({bu})"] + ([f"{n} not reached, swept to ({un})" for n in ("Ic+", "|Ic-|")] if any(past[s_].any() for s_ in (1, -1)) else []), rows)
    cards = told or [("疊了", f"{len(groups)} 組")]
    for side, lab in ((1, "Ic⁺ 最大"), (-1, "|Ic⁻| 最大")):
        ok = np.flatnonzero(np.isfinite(top[side]))
        if len(ok) and len(cards) < 3:
            real = np.where(past[side] > 0, np.maximum(past[side], np.nan_to_num(top[side])), top[side])
            j = ok[int(np.argmax(real[ok]))]
            cards.append((lab, f"{'> ' if past[side][j] else ''}{cur(real[j])}（{names[j]}）"))
    etas = [(abs(w["eta"]), side, i) for side in worst for i, w in worst[side].items() if w and np.isfinite(w["eta"])]
    if etas:
        _e, side, i = max([w for w in etas if w[2] not in slow] or etas)
        cards.append(("η 最大", f"{RE.pct(worst[side][i]['eta'])}（{names[i]}）"))
    return lines, cards, table, extra


def _as_smoothed(shown):
    """「處理」開了平滑的那幾張：描線用沒平滑的，色圖換成平滑過的 dV/dI（q["D"]）。→ 文字結果要說的那一行（沒有開 = ""）。"""
    from ..core.pipeline import smooth_note
    say = ""
    for q in shown:
        it = q["it"]
        if sharp(it) is it:
            continue
        say = max(say, smooth_note(it.steps, "描線", ("Ic ", "色圖", "，靠近橫線的還會描不到")), key=len)
        h = halves(it.map2d()).get(q["side"])
        if h is None:
            continue
        s = side_map(h, q["side"], odd=not q["lock"])
        D, gm = _slope(s["g"], s["V"], q["lock"])
        if D.shape == q["D"].shape:
            q["D"], q["gm"] = D, gm
    return say


def _worst(pair, kind, side=0):
    """正、負在同一個磁場差最多的地方 → dict(d, eta %, B, here = 那裡的 |Ic⁻|, j) 或 None。side：1 = 只看 Ic⁺ 比較大的磁場、−1 = 只看 |Ic⁻| 比較大的。"""
    a, b = pair
    here = np.interp(a["B"], b["B"], b[kind], left=np.nan, right=np.nan)
    d, s = RE.minus(a[kind], here), a[kind] + here
    size = np.abs(d) if not side else np.where(side * d > 0, side * d, np.nan)
    if not np.isfinite(size).any():
        return None
    j = int(np.nanargmax(size))
    return dict(d=float(d[j]), eta=float(100 * d[j] / s[j]) if s[j] > 0 else float("nan"), B=float(a["B"][j]), here=float(here[j]), j=j)


def flat_tails(parts, kind, ss, fs, bu, unit, names=None):
    """接面 Ic(B) 的外側停在一個值、不再隨磁場掉下去的那幾段（v2.182.0，使用者 2026-12-28）→ (幾行字, [(q, 那一段)…])。
    只用原始資料判斷；不平的、窄到可能只是一個側峰的頂，不當成結論。names：{id(q): 溫度…}（選了好幾個條件）。"""
    out, say = [], []
    for q in parts:
        for t in BL.tails(q["B"], q[kind], float(np.median(np.diff(q["g"])))):
            if t["sure"] or t["lobes"] >= 0.8:                              # 差一點才夠寬的提醒再往外掃；更窄的多半就是側峰，不寫
                out.append((q, t))
    if names is not None:                                                   # 選很多張：只寫夠寬的
        out = [w for w in out if w[1]["sure"]]
    if not out:
        return [], []
    b = lambda x: f"{x / ss:.3g}".replace("-", "−")      # noqa: E731
    for q, t in out:
        who = (names[id(q)] + "　" if names is not None else "") + ("I⁺" if q["side"] > 0 else "I⁻")
        low, high = f"{t['low'] / fs:.3g}", f"{t['high'] / fs:.3g}"
        say.append(f"  {who} {'左' if t['way'] < 0 else '右'}邊 {b(t['lo'])} ~ {b(t['hi'])} {bu}：{low if low == high else low + ' ~ ' + high} {unit}（最大的 {100 * t['share']:.0f} %），大約 {t['lobes']:.1f} 個側峰寬")
    best = max(t["sure"] for _q, t in out)
    far = max(abs(t["far"]) for _q, t in out if t["sure"] == best)
    say.append("  → " + (
        "不像側峰（側峰中間會掉到 0）：有一條幾乎不隨磁場變的超導路徑，例如一小塊短路、邊緣，或電流集中在很窄的地方。用 ΔB 算面積、看 η 的時候要記得有它" if best == 2 else
        f"可能是一條不隨磁場變的超導路徑（短路、邊緣），也可能是電流分布不均勻，把側峰中間補起來。兩邊掃到大約 ±{far / ss:.2g} {bu} 就分得出來" if best == 1 else
        f"還太窄，可能剛好是一個側峰的頂。兩邊掃到大約 ±{far / ss:.2g} {bu} 才分得出來"))
    return ["外側停在一個值，不再隨磁場掉下去：", *say], [w for w in out if w[1]["sure"]]


def draw_tails(ax, found, ss, fs, signed=False, label="外側停住的值"):
    """每一段畫一條灰色虛線（signed：I⁻ 畫在 0 的下面）。"""
    for k, (q, t) in enumerate(found):
        y = t["level"] / fs * (q["side"] if signed else 1)
        ax.plot([t["lo"] / ss, t["hi"] / ss], [y, y], "--", color="0.25", lw=1.3, zorder=8, label=label if k == 0 else "_nolegend_", gid="nohover")


def _along(q, scale):
    """描到的那條線上的 dV/dI（決定色圖要多亮）；還沒描到 → 空的。"""
    ok = np.isfinite(q["d"])
    if not ok.any():
        return np.array([])
    j = np.clip(np.searchsorted(q["gm"], q["d"][ok]), 0, len(q["gm"]) - 1)
    r = np.flatnonzero(ok)
    v = np.nanmax([np.abs(q["D"][r, np.clip(j + s, 0, len(q["gm"]) - 1)]) for s in (-1, 0, 1)], axis=0) / scale
    return v[np.isfinite(v)]


def _why(kind):
    return "看不到連續的亮線：試試「亮線要多清楚」調小，或「不理橫線」關掉" if kind == "d" else "V 一直沒有離開零電壓，或整段都被不隨磁場變的橫線擋住"


PART = "正、負兩張的磁場範圍不一樣（還在量？）：只算兩張都有的那一段"


def part_only(a, b, ss, bu, what):
    """正、負兩張的磁場範圍不一樣（多半是還在量）→ 一行提醒，what：最大不一定是最後的那個數字；一樣 → ""（JDE v2.188.0；描線、正負對折 2D v2.206.0：以前 −236 μA 寫成 +232，沒有說只看了一半的磁場）。"""
    def seen(q):
        B, V = np.asarray(q["B"], float), np.asarray(q.get("V", 0.0), float)
        x = B[np.isfinite(V).any(axis=1)] if V.ndim == 2 and len(V) == len(B) else B
        return (float(x.min()), float(x.max())) if len(x) else None
    ra, rb = seen(a.get("coarse", a)), seen(b.get("coarse", b))
    if not ra or not rb:
        return ""
    lo, hi, whole = max(ra[0], rb[0]), min(ra[1], rb[1]), max(ra[1], rb[1]) - min(ra[0], rb[0])
    if hi - lo >= 0.95 * whole:
        return ""
    at = lambda x: f"{float(f'{x / ss:.3g}'):g}".replace("-", "−")      # noqa: E731
    say = lambda q, r: f"run {q['run']} 量到 {at(r[0])} ~ {at(r[1])} {bu}"      # noqa: E731
    return f"⚠ 兩張的磁場範圍不一樣：{say(a, ra)}、{say(b, rb)}。" + (f"下面只算兩張都有的 {at(lo)} ~ {at(hi)} {bu}，{what}不一定是最後的；還在量就等量完再看" if hi > lo else "沒有重疊，還在量就等量完再看")


def settled(a, b, line, ss, bu):
    """一張磁場掃完、另一張還在掃（或只掃一半）→ 中心定了沒，一行（v2.213.0，使用者 2026-12-31「1-10」）；兩張範圍一樣 → ""。
    「定了」= 掃過中心一點、少看最後幾條算出來還是一樣、± 不到一格磁場。編的 132 種（圓頂、干涉、慢慢變小、兩種 Ic，往上掃和往下掃）：
    掃過中心一成五的時候八成說得出來，差最多 0.44 mT（磁場一格 0.4）；九成的差在 0.12 mT 以內。"""
    if not part_only(a, b, ss, bu, ""):
        return ""
    whole, now = (a, b) if np.ptp(a["B"]) >= np.ptp(b["B"]) else (b, a)
    up = swept_up(now)
    if up is None or line is None:
        return ""
    way, (B, y), (Bw, yw) = (1 if up else -1), *((q["B"], np.asarray(line(q), float)) for q in (now, whole))
    half, grid = 0.5 * float(np.ptp(Bw)), max(step_of(B), step_of(Bw))
    if B.min() < Bw.min() - 1.5 * grid or B.max() > Bw.max() + 1.5 * grid:      # 兩張各掃各的範圍（−4 ~ 6、−6 ~ 4）：都掃完了，不是量到一半
        return ""
    end, sgn = float(B.max() if up else B.min()), lambda x: f"{float(f'{x / ss:.3g}'):g}".replace("-", "−")      # noqa: E731
    centre = lambda z: best_flip(whole["B"], yw, B, z, scale=a["out"] != b["out"])      # noqa: E731
    fl = centre(y)
    c = fl["B0"] if fl and abs(fl["B0"] - 0.5 * (Bw.max() + Bw.min())) < 0.5 * half else 0.5 * float(Bw.max() + Bw.min())
    need = c + way * 0.15 * half
    who = f"run {now['run']}"
    if way * (end - need) < -0.5 * grid:
        return f"中心還不知道：{who} 大約再掃到 {sgn(need)} {bu} 就定得出來"
    if not fl or fl["err"] > 1.05 * grid:
        return f"{who} 已經掃過中間了，但是中心還定不出來（正負兩張還對不起來）：再多掃一段，這裡會寫"
    order, k = np.argsort(way * B), max(3, int(round(0.06 * half / grid)))
    for cut in (k, 2 * k):
        z = y.copy()
        z[order[-cut:]] = np.nan
        g = centre(z)
        if not g or abs(g["B0"] - fl["B0"]) > max(0.5 * grid, 1e-4):
            return f"{who} 已經掃過中間了，中心還在動：再多掃一段，不再動了這裡會寫"
    return f"中心已經定了：{sgn(fl['B0'])} ± {sgn(max(fl['err'], 0.5 * grid))} {bu}。{who} 只是要找中心的話，現在停也可以；ΔI 最大、零磁場也有的二極體效應，要兩張都掃完才算數"


def hysteresis(pair, kind):
    """一對裡一邊是切換、一邊是退回，而且退回的真的比較小 → core/oneway.of_two 的結果；不是 → None。"""
    a, b = pair
    return OW.of_two(a, b, lambda q: q[kind], float(max(np.median(np.diff(q["g"])) for q in pair)))


def _warn(pair):
    a, b = pair
    out = []
    ta, tb = a["it"].T, b["it"].T
    if a["run"] != b["run"] and not near_T(ta, tb, 0.02):
        out.append(f"⚠ 兩張的溫度不一樣（{ta:g} K、{tb:g} K）")
    return out


def _compare(pair, kind, fl, ss, fs, bn, bu, unit):
    """同一個磁場差多少、反過來差多少 → (文字, 結果卡)。"""
    a, b = pair
    step = float(max(np.median(np.diff(a["g"])), np.median(np.diff(b["g"]))))
    w = _worst(pair, kind)
    if not w:
        return ["  正、負沒有同一個磁場都描到的，沒辦法比"], []
    lines = [f"  同一個磁場：差最多 {RE.signed(w['d'] / fs, '.4g')} {unit}（{bn} = {w['B'] / ss:.3g} {bu}，Ic⁺ {a[kind][w['j']] / fs:.4g}、|Ic⁻| {w['here'] / fs:.4g}），η = {RE.pct(w['eta'])}"]
    cards = [("差最多", f"{RE.signed(w['d'] / fs, '.4g')} {unit}"), ("η", RE.pct(w["eta"]))]
    if fl:
        b0 = " ± ".join(pm(fl["raw"] / ss, fl["err"] / ss)[:2]) + f" {bu}"
        med = f"{fl['med'] / fs:.3g} {unit}" if fl["med"] >= 0.5 * step else f"不到半個電流點（{0.5 * step / fs:.3g} {unit}）"
        lines.append(f"  把負電流的磁場反過來（中心 B₀ = {b0}）：差的中位數 {fl['same'] / fs:.3g} {unit} → {med}（{fl['n']} 個磁場）" + (f"；Ic⁺ 整條比 |Ic⁻| {'多' if fl['level'] > 0 else '少'} {abs(fl['level']) / fs:.3g} {unit}，找中心的時候先扣掉" if fl.get("level") else ""))
        if np.isfinite(fl["same"]) and fl["same"] <= 1.5 * step:
            lines.append("  = 不反過來就差不到兩個電流點：看不出正負不對稱")
        elif fl["med"] <= max(0.35 * fl["same"], 2.0 * step) and fl["med"] < fl["same"]:
            lines.append("  = 反過來就疊得起來：正負不一樣是跟著磁場走的（Ic⁺(B) ≈ |Ic⁻|(−B)），中心大約就是真正的零磁場（假設正負反過來一樣）")
        else:
            lines.append("  = 反過來還是疊不起來：不全是磁場造成的（兩張之間溫度或磁通飄了、發熱，或樣品本身不對稱）")
        if hysteresis(pair, kind):
            lines.append("  （一邊是切換電流、一邊是退回超導的電流，大小本來就不同：找中心的時候先把小的那條照比例放大）")
        cards += [("磁場反過來差", f"{fl['med'] / fs:.3g} {unit}" if fl["med"] >= 0.5 * step else f"< {0.5 * step / fs:.3g} {unit}"), ("中心 B₀", b0)]
    return lines, cards


FILLED = "filled from V onset (1 = yes)"


def _tables(parts, want, pair, flips, v0):
    """⇩ CSV：每一筆一張表（單位和圖上一樣）；正負一對的再多一張並排的。"""
    from ._common import before_label
    ss, fs = v0.s_scale or 1.0, v0.f_scale or 1.0
    bl, un = M.plain(v0.s_label), v0.f_label.partition("(")[2].rstrip(")").replace("μ", "u")
    names = {"d": f"dV/dI peak ({un})", "v": f"V onset ({un})"}
    out = {}
    for q in parts:
        fill = q["fill"].any() and "d" in want                              # 哪幾個磁場是用原始的 V 補的（v2.171.0）
        z = q.get("zero")                                                   # 磁場軸移過：最後多一欄移之前（記錄的）磁場
        more, err = reading(q, "v")                                          # 校正後的 Ic、± 多少（v2.191.0）
        rows = [[q["B"][j] / ss] + [q[k][j] / fs for k in want] + ([(q["v"][j] + more[j]) / fs, err[j] / fs if np.isfinite(q["v"][j]) else np.nan] if "v" in want else []) + ([int(q["fill"][j])] if fill else []) + ([] if z is None else [(q["B"][j] + z) / ss]) for j in range(len(q["B"]))]
        out[f"Ic_{'plus' if q['side'] > 0 else 'minus'}_run{AV.who(q)}"] = ([bl] + [("Ic+ " if q["side"] > 0 else "|Ic-| ") + names[k] for k in want] + ([f"corrected ({un})", f"+- ({un})"] if "v" in want else []) + ([FILLED] if fill else []) + ([] if z is None else [before_label(v0)]), rows)
    if pair:
        a, b = pair
        head, cols = [bl], [a["B"] / ss]
        for k in want:
            head += [f"Ic+ {names[k]}", f"|Ic-| {names[k]}"]
            cols += [a[k] / fs, np.interp(a["B"], b["B"], b[k], left=np.nan, right=np.nan) / fs]
            if flips.get(k):
                head.append(f"|Ic-| flipped B {names[k]}")
                cols.append(flips[k]["curve"] / fs)
        if "zero" in a:
            head.append(before_label(v0))
            cols.append((a["B"] + a["zero"]) / ss)
        out = {"Ic": (head, [list(r) for r in zip(*cols)]), **out}
    return out


__all__ = ["NAME", "trace", "trace_params", "map_ic", "side_map", "best_flip", "flipped", "parse_marks", "point_id", "fix_value"]
