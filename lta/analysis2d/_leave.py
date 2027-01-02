"""電壓第一次離開 0 的電流（照定義最小的 Ic），正、負各一條（v2.226.0，使用者 2027-01-02 問 JDE 是不是只看最小的 Ic）。

描線找的是「一下子跳上去」的地方。有的樣品在那之前電壓就先長出來了（斜率變了、沒有跳），線會照規則讀後面真的跳的那裡；JDE 照定義要比的是電壓第一次離開 0 的電流，兩個地方的正、負差可以不一樣。
這裡不找跳，只看「超過雜訊」：
  1. 好幾趟的同一個磁場先平均電壓，各自只看到大的那一跳之前；
  2. 扣掉一直都在的小電阻（接線、接觸）：所有磁場同一個斜率，用還沒離開 0 的那些點一起算；
  3. 剩下的連續超過雜訊五倍 = 離開 0；大的那一跳之前都沒有 → 就是大的那一跳。
標準放寬兩倍再算一次，結論不一樣就說不可靠。往上掃、往下掃都有的時候，兩個方向換號的邊相反 = 跟著掃的方向走（磁通卡住），不是二極體效應。
和掃場 notebook（V18）的 scan_low 同一套。
"""
from __future__ import annotations

import warnings

import numpy as np

from . import _average as AV
from ._common import _cached, _fingerprint
from . import _reading as RE
from ._common import halves as halves_of
from ..core import evenout as EO
from ..core import hues as HU
from ..core.registry import sharp

CELLS = 260              # 電流換到幾格
TIMES = 5.0              # 雜訊的幾倍算離開 0
SHARE = 0.25             # 至少幾成的磁場在大的那一跳之前就離開 0，才值得說
KINDS = ["自動", "電壓第一次離開 0（最小的 Ic）", "大的那一跳", "照描線描到的"]
SMALL = 0.15             # 大的那一跳之前的電壓不到跳完的這麼多，才算「先長出來一點點」
MISSED = 0.12            # 先跳的那一小步和雜訊差不多大：描線在這麼多的磁場看漏、讀到大的那一跳（v2.230.0：圖上一直往下掉的尖刺）→ 全部換成電壓第一次離開 0
RUN = 3                  # 至少幾個磁場一起看，才說描線讀的是不是真的跳
NO, TURN, SAME, ONE = "看不出正負差", "過 0 換號", "正、負磁場同一邊", "只有一邊的磁場看得出來"


def jump(i, v):
    """一條 0 → I（i 由小到大、v 已經扣掉零點、翻成正的）→ 第一次真的跳上去的電流；沒有 → nan。跳之前慢慢長出來的、不到整條千分之四的小台階不算（和掃場 notebook 的 scan_ic 一樣）。"""
    if len(i) < 20:
        return np.nan
    noise = 2.8 * float(np.quantile(np.abs(np.diff(v[:max(len(v) // 6, 10)])), 0.2)) + 1e-12
    d, di = np.diff(v), np.maximum(np.diff(i), 1e-15)
    s = d / di
    for k in np.flatnonzero(d > max(12 * noise, 0.004 * np.ptp(v))):
        if k < 2 or len(v) <= k + 2:
            continue
        before, after = np.median(v[max(k - 3, 0):k + 1]), np.median(v[k + 1:k + 4])
        calm, then = np.median(np.abs(s[max(k - 8, 0):k])), np.median(s[k + 1:k + 4]) if len(s) > k + 2 else 0.0
        if s[k] > 6 * calm and d[k] - then * di[k] > max(0.1 * d[k], 6 * noise) and after > 2.8 * before + 12 * noise:
            return float(0.5 * (i[k] + i[k + 1]))
    return np.nan


_KEPT = {}


def curves(m, side):
    """一張 2D、一種電流 → (每一列的磁場, [(i, v, 大的那一跳) 或 None…])。算過的留著：改個設定重畫不用再找一次。"""
    one = EO.plain(m)
    b, F, Y = np.nanmedian(np.asarray(one.slow.values, float), axis=1), np.asarray(one.fast.values, float), np.asarray(one.z.values, float)

    def make():
        rows = []
        for r in range(len(b)):
            x, y = side * F[r], side * Y[r]
            ok = np.flatnonzero((x >= -1e-15) & np.isfinite(y))
            if len(ok) < 20:
                rows.append(None)
                continue
            ok = ok[np.argsort(x[ok], kind="stable")]
            i, v = x[ok], y[ok] - np.median(y[ok][:3])
            rows.append((i, v, jump(i, v)))
        return b, rows
    return _cached(("leave", side, _fingerprint(b, F, Y)), make, _KEPT, 60)


def warm(items):
    """在背景先算好（diode 的 compute）：一張圖幾百條，畫的時候才找會卡一下。"""
    for it in items:
        m = sharp(it).map2d()                                                # 平滑過的會晚離開 0：一律用原始的
        if getattr(m.z, "unit", "") == "V":
            for side in halves_of(m):
                curves(m, side)


def _lines(q, B):
    """一邊的好幾趟 → [{第幾個磁場: (i, v, 大的那一跳)}…]。"""
    out, cell = [], 0.6 * float(np.median(np.abs(np.diff(np.sort(B)))))
    for m in AV.members(q):
        b, rows = curves(sharp(m["it"]).map2d(), m["side"])
        near = np.abs(b[None, :] - B[:, None])
        at, off = near.argmin(axis=1), {float(x) for x in np.asarray(m["B"])[list(m.get("off_v", ()))]}      # 手動刪掉的：這一趟的這個磁場不算
        out.append({n: rows[r] for n, r in enumerate(at) if near[n, r] <= cell and rows[r] is not None and not any(abs(b[r] - x) <= cell for x in off)})
    return out


def _rows(rows_, g, B, gap):
    """一邊的好幾趟 → (|V|：磁場 × 電流 g，平均過、各自只看到大的那一跳之前, 大的那一跳)。"""
    V, main = [], []
    for one in rows_:
        rows, tops = np.full((len(B), len(g)), np.nan), np.full(len(B), np.nan)
        for n, (i, v, big) in one.items():
            tops[n] = big
            rows[n] = np.where(g < (big if np.isfinite(big) else i[-1]) - gap, np.interp(g, i, v, right=np.nan), np.nan)
        V.append(rows)
        main.append(tops)
    V, main = np.array(V), np.array(main)
    there = np.isfinite(V).any(axis=2)                                       # 這一趟有這個磁場
    n = np.maximum(there.sum(axis=0), 1)[:, None]
    full = (np.isfinite(V) | ~there[:, :, None]).all(axis=0)                 # 有一趟已經跳上去了：不算
    some = np.isfinite(main)
    return np.where(full & there.any(axis=0)[:, None], np.nansum(V, axis=0) / n, np.nan), np.where(some.any(axis=0), np.nansum(main, axis=0) / np.maximum(some.sum(axis=0), 1), np.nan)


def _before(rows_, n_B):
    """每個磁場：大的那一跳之前的電壓 ÷ 跳完的電壓（好幾趟取中位數）。小 = 之前只是先長出來一點點；大 = 之前就已經是正常電阻了，那一跳是別的地方（接點、電極）的。"""
    out = np.full((len(rows_), n_B), np.nan)
    for k, one in enumerate(rows_):
        for n, (i, v, big) in one.items():
            if np.isfinite(big):
                a, b = v[(i > 0.95 * big) & (i < big)][-4:], v[(i > big) & (i < 1.06 * big)][:4]
                if len(a) and len(b) and np.median(b) > 0:
                    out[k, n] = np.median(a) / np.median(b)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return np.nanmedian(out, axis=0) if len(out) else np.full(n_B, np.nan)


def _cross(g, left, main, level, near, usual):
    """每個磁場第一次連續超過 level 的電流；沒有 → 大的那一跳。"""
    got, far = {}, 3 * near
    for s in (1, -1):
        y = left[s]
        over = np.where(np.isfinite(y), y > level, True)                     # 跳上去之後當作一直超過
        runs = np.lib.stride_tricks.sliding_window_view(over, far, axis=1).all(axis=2)
        m = runs.shape[1]
        hit = runs & np.isfinite(y[:, :m]) & (g[:m] > 0.1 * usual)
        got[s] = main[s].copy()
        def put(n, low=0.0):
            at = np.flatnonzero(hit[n] & (g[:m] > low))
            if not len(at):
                return main[s][n]
            j = int(at[0])
            x = g[j] if j == 0 or not y[n, j] > y[n, j - 1] or y[n, j - 1] > level else g[j - 1] + (level - y[n, j - 1]) / (y[n, j] - y[n, j - 1]) * (g[j] - g[j - 1])
            return min(x, main[s][n])
        rows = np.flatnonzero(hit.any(axis=1) & np.isfinite(main[s]))
        for n in rows:
            got[s][n] = put(n)
        one = got[s].copy()                                                  # 只有這一個磁場特別早、前後都不是：雜訊，從旁邊的六成以上再找
        for n in rows:
            near_ = np.r_[one[max(n - 2, 0):n], one[n + 1:n + 3]]
            near_ = near_[np.isfinite(near_)]
            if len(near_) >= 2 and one[n] < 0.6 * near_.min():
                got[s][n] = put(n, 0.6 * float(np.median(near_)))
    return got


def first(a, b):
    """一對正負（diode 的 parts）→ dict(B, p、n = 第一次離開 0 的 I⁺、|I⁻|, P、N = 大的那一跳, p2、n2 = 標準放寬兩倍, level, g, V, part = 幾成的磁場先離開 0)；看不了 → None。"""
    if any(q["lock"] or sharp(m["it"]).map2d().z.unit != "V" for q in (a, b) for m in AV.members(q)):
        return None
    B = a["B"]
    if len(B) < 15:
        return None
    each = {1: _lines(a, B), -1: _lines(b, B)}
    tops = np.array([w[2] for s in each for rows in each[s] for w in rows.values()], float)
    tops = tops[np.isfinite(tops)]
    if len(tops) < 15:
        return None
    usual = float(np.median(tops))
    g = np.linspace(0, 1.02 * float(tops.max()), CELLS)
    V, main = {}, {}
    for s, rows in each.items():
        V[s], main[s] = _rows(rows, g, B, 0.012 * usual)
    near = max(int(round(0.03 * usual / (g[1] - g[0]))), 1)
    calm = (g > 0.05 * usual) & (g < 0.28 * usual)
    still = {s: np.tile(calm, (len(B), 1)) for s in V}
    wide = np.ones(2 * near + 1) / (2 * near + 1)
    with np.errstate(invalid="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)                      # 整列都空著的磁場
        for _turn in range(3):
            xy = []
            for s in V:
                y = np.where(still[s] & np.isfinite(V[s]), V[s], np.nan)
                x = np.where(np.isfinite(y), g, np.nan)
                xy.append(((x - np.nanmean(x, axis=1, keepdims=True)).ravel(), (y - np.nanmean(y, axis=1, keepdims=True)).ravel()))
            x, y = (np.concatenate(z) for z in zip(*xy))
            ok = np.isfinite(x * y)
            if ok.sum() < 50:
                return None
            slope, left = float(np.sum(x[ok] * y[ok]) / np.sum(x[ok] ** 2)), {}
            for s in V:
                z = V[s] - slope * g
                z = z - np.nanmean(np.where(still[s], z, np.nan), axis=1, keepdims=True)
                one = np.array([np.convolve(np.pad(np.nan_to_num(r, nan=0.0), near, mode="edge"), wide, "valid") for r in z])
                left[s] = np.where(np.isfinite(V[s]), one, np.nan)
            noise = 1.48 * float(np.nanmedian(np.abs(np.concatenate([left[s][still[s]] for s in V]))))
            level = max(TIMES * noise, 1e-9)
            at = _cross(g, left, main, level, near, usual)
            still = {s: (g > 0.05 * usual) & (g[None] < np.maximum(0.8 * np.nan_to_num(at[s], nan=0.35 * usual), 0.28 * usual)[:, None]) for s in V}
        more = _cross(g, left, main, 2 * level, near, usual)
        part = max(float((at[s] < 0.88 * main[s]).mean()) for s in V)
    return dict(B=B, p=at[1], n=at[-1], P=main[1], N=main[-1], p2=more[1], n2=more[-1], level=level, g=g, V=V, part=part, slope=slope, before={s: _before(rows, len(B)) for s, rows in each.items()})


def halves(B, d):
    """I⁺ + I⁻ 在負磁場、正磁場各平均多少 → (平均, ±, 結論)；磁場只有一邊 → None。±：只算和旁邊幾個磁場比的亂跳（差本來就隨磁場變）。"""
    ok = np.isfinite(d)
    parts = [d[(B * s > 0.05 * np.abs(B).max()) & ok] for s in (-1, 1)]
    if min(len(q) for q in parts) < 6:
        return None
    rough = [q - np.array([np.median(q[max(j - 2, 0):j + 3]) for j in range(len(q))]) for q in parts]
    mean = [float(np.mean(q)) for q in parts]
    err = [float(max(np.std(q), np.std(np.diff(p)) / 2) / np.sqrt(len(q) / 5)) for q, p in zip(rough, parts)]
    sure = [abs(m) > 3 * e for m, e in zip(mean, err)]
    return mean, err, NO if not any(sure) else TURN if all(sure) and mean[0] * mean[1] < 0 else SAME if all(sure) else ONE


def look(a, b):
    """一對 → first 的結果加上 half（結論）、safe（標準放寬兩倍也一樣嗎）、sym（和磁場翻過來的比、直接比，各差多少）。沒有先離開 0 的、看不了的 → None。"""
    key = ("first", _fingerprint(a["B"], b["B"]), tuple((m["side"], tuple(sorted(m.get("off_v", ()))), _fingerprint(np.asarray(sharp(m["it"]).map2d().z.values, float))) for q in (a, b) for m in AV.members(q)))
    q = _cached(key, lambda: (first(a, b),), _KEPT, 60)[0]
    if q is None or q["part"] < SHARE:
        return None
    B, half, twice = q["B"], halves(q["B"], q["p"] - q["n"]), halves(q["B"], q["p2"] - q["n2"])
    o = np.argsort(B)
    turned = np.interp(-B, B[o], q["n"][o], left=np.nan, right=np.nan)
    ok = np.isfinite(q["p"] - turned) & np.isfinite(q["p"] - q["n"])
    sym = tuple(float(np.sqrt(np.mean((q["p"] - y)[ok] ** 2))) for y in (turned, q["n"])) if ok.sum() > 5 else None
    safe = half is not None and twice is not None and half[2] == twice[2] and all(x * y > 0 for x, y in zip(half[0], twice[0]))
    return dict(q, half=half, safe=safe, sym=sym, size=float(np.nanmedian(np.r_[q["p"], q["n"]])), main=float(np.nanmedian(np.r_[q["P"], q["N"]])))


def moves(q):
    """先離開 0 的地方隨磁場變嗎：一直停在同一個電流的是接線、接觸（引線自己先轉成正常態），不是接面。"""
    return q["half"] is not None and q["half"][2] in (TURN, SAME) or any(np.ptp(np.nanpercentile(y, [5, 95])) > 0.15 * np.nanmedian(y) for y in (q["p"], q["n"]))


def _line(q, B, y):
    """一邊的描線換成 y（每個磁場一個）→ 新的一份。手動刪掉的磁場還是空的，拖過的照你放的；兩種 Ic 的標記、每一趟各自的 ± 是舊的那條線的，拿掉。"""
    ms = AV.members(q)
    step = 0.6 * float(np.median(np.abs(np.diff(np.sort(B)))))
    at = lambda key: [set(np.abs(m["B"][list(m[key])][:, None] - B[None]).argmin(axis=1).tolist()) if len(m[key]) else set() for m in ms]      # noqa: E731
    gone, hand = set.intersection(*at("off_v")), set.union(*at("moved_v"))
    y = np.interp(q["B"], B[np.argsort(B)], y[np.argsort(B)]) if len(q["B"]) != len(B) or np.abs(q["B"] - B).max() > step else np.array(y, float)
    old = np.asarray(q["v"], float)
    for j in hand - gone:
        y[j] = old[j] if np.isfinite(old[j]) else y[j]
    told = _known(dict(q, off_v=()))                                         # 沒掃到、沒有零電壓…的磁場：照描線說的
    y[told] = old[told]
    y[sorted(gone)] = np.nan
    out = {k: w for k, w in q.items() if not k.startswith("offs_")}
    half = 0.5 * float(np.median(np.diff(q["g"])))
    return dict(out, v=y, other_v=np.full(len(y), np.nan), other_d=np.full(len(y), np.nan), two=np.zeros(len(y), bool), early=np.full(len(y), np.nan), more_v=np.zeros(len(y)), sure_v=np.full(len(y), max(half, RE.scatter(y))), traced=q)


def _run(on):
    """最長連續幾個。"""
    best = now = 0
    for x in on:
        now = now + 1 if x else 0
        best = max(best, now)
    return best


def _hops(q, side, rows, at):
    """描線讀的那幾個磁場，電壓在那裡真的往上跳嗎：前面、後面各一段（大的那一跳的一成寬）畫直線，延伸到那裡差多少，和後面那一段爬了多少比。
    斜率先變的：差的只有「超過雜訊才算」晚讀到的那一點點，是爬的兩到四成；真的跳一小步的七成以上。很多個磁場一起看（中位數）。"""
    g, V, part = q["g"], q["V"][side], []
    wide = 0.1 * float(np.nanmedian(np.r_[q["P"], q["N"]]))
    for n, x in zip(rows, at):
        y = V[n]
        left, right = (g > x - 1.35 * wide) & (g < x - 0.35 * wide) & np.isfinite(y), (g > x + 0.12 * wide) & (g < x + 1.12 * wide) & np.isfinite(y)
        if left.sum() < 6 or right.sum() < 6:
            continue
        after, before = np.polyfit(g[right] - x, y[right], 1), np.polyfit(g[left] - x, y[left], 1)
        part.append((after[1] - before[1], (after[0] - before[0]) * wide))
    if len(part) < RUN:
        return True                                                          # 看不出來：不動描線
    gap, rise = np.median(np.array(part), axis=0)
    return bool(gap > 0.55 * max(rise, 0.0))


def _known(w):
    """描線說得出為什麼沒有 Ic 的磁場：自己刪掉的、電流沒掃到、從比 Ic 還大的電流開始掃、沒有零電壓。"""
    out = np.isin(np.arange(len(w["v"])), list(w.get("off_v", ())))
    for key in ("late", "beyond", "dead"):
        if key in w:
            out = out | np.asarray(w[key], bool)
    return out


def mixed(pairs, seen):
    """描線在有的磁場（有的溫度）讀到「沒有跳、斜率先變」的地方，有的讀到大的那一跳（或整段描不到）嗎：那樣相減出來的正負差沒有意義。
    真的先跳一小步的不算：那是另一種 Ic，描線自己分得開（_small.py）；可是那一小步和雜訊差不多大、描線看漏很多個磁場的（MISSED）要換：電壓好幾點一起看，看得到描線看漏的。讀到斜率先變的要連續一成的磁場以上（兩三個是讀錯）；讀到大的那一跳的連續兩個就算（只有那幾個讀錯，最大值也會多報五成）。"""
    soft = high = lost = 0
    seen_, lack = False, False                                               # 有的磁場（溫度）讀得到那一小步；有的看漏很多個
    for g in pairs:                                                          # 那一小步夠大的樣品（溫度），描線本來就讀得到：「大的那一跳」之前沒有別的，不在 seen 裡
        seen_ |= any(w is not None and w.get("use") == 1 and "two" in w and np.mean(np.asarray(w["two"], bool)) >= 0.08 for w in g)
    for i, q in seen.items():
        if not moves(q):
            continue
        step = miss = fields = 0                                             # 一個溫度一個溫度看：四個溫度只有一個看漏，也要換（不然低溫比小的、高溫比大的）
        for w, side, k, big in zip(pairs[i], (1, -1), ("p", "n"), ("P", "N")):
            B, v = np.asarray(w["B"], float), np.asarray(w["v"], float)
            near = np.abs(q["B"][None] - B[:, None]).argmin(axis=1)
            first_, main = q[k][near], q[big][near]
            two = first_ < 0.93 * main
            low = two & (np.abs(v - first_) < np.abs(v - main)) & (np.abs(v - first_) < 0.15 * first_)      # 真的讀在那裡才算（上面還有接點自己的跳：描線讀的是第三個地方）
            low &= q["before"][side][near] < SMALL                           # 之後就是正常電阻的：那裡就是 Ic，上面那一跳不是接面的
            gone = ~np.isfinite(v) & np.isfinite(first_) & ~_known(w)
            high, lost = max(high, _run(two & ~low & (np.abs(v - main) < 0.05 * main))), max(lost, _run(gone) / max(0.08 * len(v), 5))
            fields, miss = fields + len(v), miss + int((two & ~low & (q["before"][side][near] < SMALL) & (np.abs(v - main) < 0.05 * main)).sum())
            if low.sum() >= RUN and not _hops(q, side, near[low], v[low]):
                soft = max(soft, _run(low) / max(0.1 * len(v), 5))
            elif low.sum() >= RUN:
                step += int(low.sum())
        seen_, lack = seen_ or step >= 0.08 * fields > 0, lack or miss >= MISSED * fields > 0
    return soft >= 1 and high >= 2 or lost >= 1 or seen_ and lack


def swapped(pair, q, kind):
    """一對描線換成電壓第一次離開 0 的（KINDS[1]）或大的那一跳（KINDS[2]）；照描線的、看不了的 → 原本那一對。"""
    if q is None or kind not in KINDS[1:3] or kind == KINDS[1] and not moves(q):
        return pair
    return tuple(_line(w, q["B"], q[k]) for w, k in zip(pair, ("p", "n") if kind == KINDS[1] else ("P", "N")))


def buttons(seen, kind):
    """大的那一跳之前電壓先離開 0 的才給：一鍵換成另一種。"""
    if not any(moves(q) for q in seen.values()):
        return []
    to = KINDS[2] if kind == KINDS[1] else KINDS[1]
    return [("改看大的那一跳" if to == KINDS[2] else "改看最小的 Ic（電壓第一次離開 0）", lambda app: app.set_params({"jde_ic": to}))]


def words(seen, names, fours, cur):
    """seen：{第幾組: look 的結果}；fours：[(往上掃的, 往下掃的)…] → 文字結果。"""
    if not seen:
        return []
    out = ["電壓第一次離開 0 的地方（最小的 Ic；大的那一跳之前就先有電壓了）："]
    for i, q in seen.items():
        head = f"  {names[i]}：" if names[i] else "  "
        out.append(f"{head}一般在 {cur(q['size'])}，大的那一跳在 {cur(q['main'])}（超過 {1e6 * q['level']:.2g} μV 算離開 0）")
        if q["half"] is None:
            out.append("    磁場只有一邊，看不出有沒有換號")
            continue
        (lo, hi), (el, eh), say = q["half"]
        out.append(f"    I⁺ + I⁻ 平均：負磁場 {cur(lo, True)}（± {cur(el)}）、正磁場 {cur(hi, True)}（± {cur(eh)}），大約 {100 * max(abs(lo), abs(hi)) / q['size']:.0f} % → {say}"
                   + ("" if say == NO else "；標準放寬兩倍也一樣" if q["safe"] else "；⚠ 標準放寬兩倍就不一樣，不可靠"))
        if say != NO and q["sym"]:
            t, s = q["sym"]
            out.append(f"    I⁺ 和磁場翻過來的 |I⁻| 差 {cur(t)}，直接比差 {cur(s)}" + ("：翻過來才疊得起來，是二極體效應該有的對稱" if t < 0.8 * s else "：直接比比較像，正負沒有差" if s < 0.8 * t else "：分不出來"))
    for i, j in fours:
        if i in seen and j in seen and seen[i]["half"] and seen[j]["half"]:
            x, y = seen[i]["half"], seen[j]["half"]
            both = x[2] == y[2] == TURN
            out.append("  → " + ("往上掃、往下掃都過 0 換號，而且同一邊：不是掃的方向（磁通卡住）造成的，像二極體效應。樣品兩邊邊緣不一樣（渦旋比較好進出的那一邊）也有同樣的對稱，要看對溫度、對厚度才分得出來" if both and x[0][0] * y[0][0] > 0
                                else "往上掃、往下掃換號的邊相反：跟著掃的方向走，像磁通卡住，不是二極體效應" if both
                                else "往上掃、往下掃都看不出正負差" if x[2] == y[2] == NO else f"往上掃：{x[2]}；往下掃：{y[2]}。兩個方向不一樣，還不能說是二極體效應"))
    if not any(i in seen or j in seen for i, j in fours) and any(q["half"] and q["half"][2] == TURN for q in seen.values()):
        out.append("  → 只有一個掃場方向：磁通卡住也會這樣。磁場反過來再掃一次（15 → −15），兩個方向換號的邊一樣才算數")
    return out


def draw(ax, axv, seen, names, way, ss, fs, unit, bu):
    """上：第一次離開 0 的 I⁺、|I⁻|（細線 = 大的那一跳；往下掃的空心、虛線）。下：固定一個電流比電壓，不用挑標準。"""
    show = list(seen)[:2]
    for i in show:
        q, down = seen[i], way[i] == -1
        style = dict(ls="--", mfc="none") if down else dict(ls="-")
        tag = f"（{names[i]}）" if names[i] else ""
        for y, big, color, name in ((q["p"], q["P"], HU.PLUS, "I⁺"), (q["n"], q["N"], HU.MINUS, "|I⁻|")):
            ax.plot(q["B"] / ss, big / fs, "-", lw=0.8, alpha=0.4, color=color, gid="nohover")
            ax.plot(q["B"] / ss, y / fs, "o", ms=3, lw=1.1, color=color, label=f"{name} 先離開 0{tag}", **style)
    q = seen[show[0]]
    k = int(np.argmin(np.abs(q["g"] - 1.15 * q["size"])))
    at = f"{q['g'][k] / fs:.3g} {unit}"
    for s, color, name in ((1, HU.PLUS, "+I"), (-1, HU.MINUS, "−I")):
        axv.plot(q["B"] / ss, 1e6 * q["V"][s][:, k], "o-", ms=3, lw=1.1, color=color, label=f"{name}，{at}")
    axv.plot(-q["B"] / ss, 1e6 * q["V"][-1][:, k], ":", lw=1.5, color=HU.MINUS, label="−I，磁場翻過來", gid="nohover")
    ax.set_ylabel(f"先離開 0 ({unit})")
    axv.set_ylabel("|V| (μV)")
    axv.set_xlabel(bu)
    return at


def table(seen, tagged, ss, fs, bu, unit):
    """匯出：每一組每個磁場第一次離開 0 的 I⁺、I⁻ 和大的那一跳。"""
    u = unit.replace("μ", "u")
    num = lambda v: float(v) if np.isfinite(v) else ""      # noqa: E731
    return (["set", f"B ({bu})", f"first I+ ({u})", f"first I- ({u})", f"first I+ + I- ({u})", f"large jump I+ ({u})", f"large jump I- ({u})", "criterion (uV)"],
            [[tagged[i], q["B"][n] / ss, num(q["p"][n] / fs), num(-q["n"][n] / fs), num((q["p"][n] - q["n"][n]) / fs), num(q["P"][n] / fs), num(-q["N"][n] / fs), 1e6 * q["level"]] for i, q in seen.items() for n in range(len(q["B"]))])
