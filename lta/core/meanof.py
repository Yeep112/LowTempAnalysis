"""同一個溫度、同一種電流重掃的好幾張 2D → 合成「一筆」，每個 2D 功能都吃得到（v2.228.0）。

使用者 2027-01-02：「我希望可以做到 相同溫度平均起來 變成一個完整的I⁺、I⁻ 然後 數個溫度比較JDE 等等不同的分析」。
JDE、描線、多筆 Ic(B) 本來就會平均（`analysis2d/_average.py`：每一張各自描線再平均，± 也照幾張之間真的差多少算）：
這三頁照舊用自己的，這裡只把溫度飄掉的那幾趟先拿掉。其他頁（色圖、切線、正負對折、接面和 bulk、切換電流…）拿到的是合好的那一張圖。

怎麼合：不能直接把電壓加起來除。同一個磁場每次跳上去的電流本來就差一點（隨機切換、溫度晃一點），直接平均會變成一格一格的好幾個小台階，
最先跳的那一趟先把平均值拉上去，Ic 也偏小。所以每一個磁場：
  1. 每一趟找自己跳上去的電流（第一次跳、和電壓到最大的四分之一那一次），各趟取平均；
  2. 每一趟的電流軸照比例拉一點點，讓那幾個跳的地方疊在一起；
  3. 再平均電壓：Ic = 各趟的平均，跳還是一格就跳上去，跳之前的雜訊照趟數的平方根變小。
不合的：整條 Ic 和中間那一趟差 2.5 % 以上的（溫度可能變了）、形狀不一樣的、只有兩趟又差很多的（分不出誰對）。哪幾筆合了、哪幾筆沒有、為什麼，都寫在結果最前面。

開關在 sides.FIX["mean"]（每個資料庫自己記，Ctrl+Z）；原始資料、清單、存檔看到的還是一筆一筆的。只用 numpy。
"""
from __future__ import annotations

import copy
import warnings
from dataclasses import replace

import numpy as np

from . import beside as BS
from . import evenout as EO

MOVED = 0.025              # 整條差這麼多：溫度可能變了（和 _passes.MOVED、掃場 notebook 同一個數字）
SHAPE = 0.06               # 扣掉整條差多少之後，每個磁場還差這麼多（十個磁場裡差最多的那一個，換成標準差）：形狀不一樣，不是同一個狀態
SPAN = 0.10                # 電流範圍、磁場範圍最多差幾成
ROW = 0.6                  # 磁場對不到這麼多格以內的，不算同一個磁場
ON = 0                     # 開關記在 FIX["mean"] 的這一格（run 沒有 0 號）


class Means(BS.Runs):
    """合起來的編號：查設定、比先後用第一筆的，寫出來是「60+64」（「28&29」是接起來的，不要混在一起）。"""

    def __str__(self):
        return "+".join(str(i) for i in self.ids)


def on():
    from . import sides as SD
    return SD.FIX["mean"].get(ON) == "yes"


# ---------------------------------------------------------------- 哪幾張是同一個條件
def _current(it):
    """快軸是電流的 2D（給電流量電壓、lock-in）才合；其他的不動。"""
    info = getattr(it, "info", None)
    return bool(getattr(info, "is_2d", False)) and getattr(info, "mode", "") == "current_bias"


def _alike(a, b):
    """掃的、量的、接點和方向、溫度、閘極都一樣，電流同一種、範圍差不多，磁場範圍一樣、往同一邊掃。"""
    def near(p, q):
        wide = max(p[1] - p[0], q[1] - q[0])
        return wide > 0 and max(abs(p[0] - q[0]), abs(p[1] - q[1])) <= SPAN * wide
    p, q = a["it"], b["it"]
    return bool(a["up"] == b["up"] and a["m"].slow.unit == b["m"].slow.unit and getattr(p, "measured", None) == getattr(q, "measured", None)
                and near(a["f"], b["f"]) and near((a["lo"], a["hi"]), (b["lo"], b["hi"])) and max(a["step"], b["step"]) <= 1.35 * min(a["step"], b["step"]) and BS._same(p.info, q.info))


def _maybe(items):
    """只看清單：可能有同樣條件的兩張以上嗎（絕大多數的選取沒有，不花時間讀圖）。→ [第幾筆…]。"""
    got = {}
    for k, it in enumerate(items):
        if _current(it):
            i = it.info
            got.setdefault((getattr(i, "condition", None), tuple(getattr(i, "setpoints", None) or ()), None if i.T_K is None else round(float(i.T_K), 2)), []).append(k)
    return sorted(k for v in got.values() if len(v) > 1 for k in v)


def sets(items):
    """→ [[scan, …], …]：同樣條件的兩張以上（照 run 編號）。scan 見 beside._scan。"""
    out = []
    for k in _maybe(items):
        q = BS._scan(items[k])
        if q is None or q["m"].fast.unit != "A" or getattr(q["m"], "turned", None) is not None:      # 蛇形掃的一半是退回來的：不合
            continue
        home = next((g for g in out if _alike(g[0], q)), None)
        home.append(q) if home is not None else out.append([q])
    return [sorted(g, key=lambda q: int(q["it"].run_id)) for g in out if len(g) > 1]


# ---------------------------------------------------------------- 每一個磁場在哪裡跳
_KEPT = {}


def _jumps(q):
    """→ {1／−1: (2 × 磁場) 第一次真的跳上去的電流、電壓到最大的四分之一的電流（|I|；沒有 = nan）}。"""
    from ..analysis2d import _leave as LV
    from ..analysis2d._common import _cached, _fingerprint, is_slope
    m = q["m"]
    F, Z = np.asarray(m.fast.values, float), np.asarray(m.z.values, float)

    def make():
        out, slope = {}, is_slope(m)
        for s in (1, -1):
            if np.nanmax(s * F) <= 0.05 * np.nanmax(np.abs(F)):
                continue
            at = np.full((2, len(F)), np.nan)
            for r in range(len(F)):
                x, y = s * F[r], (1 if slope else s) * Z[r]
                ok = np.flatnonzero((x >= -1e-15) & np.isfinite(y))
                if len(ok) < 20:
                    continue
                ok = ok[np.argsort(x[ok], kind="stable")]
                i, v = x[ok], y[ok]
                if slope:                                                    # lock-in 的 dV/dI：加起來就是 V
                    v = np.cumsum(np.nan_to_num(np.abs(v))) * np.r_[0.0, np.diff(i)]
                v = v - np.median(v[:3])
                if not slope:
                    at[0, r] = LV.jump(i, v)
                top = float(np.median(v[-5:]))
                up = v > 0.25 * top if top > 0 else np.zeros(len(v), bool)
                k = np.flatnonzero(up[:-2] & up[1:-1] & up[2:])
                if len(k) and k[0] > 2:
                    at[1, r] = 0.5 * (i[k[0] - 1] + i[k[0]])
            straight = np.nanmedian(at[1]) < 0.35 * np.nanmax(s * F) and np.nanmedian(np.abs(at[1] - 0.25 * np.nanmax(s * F))) < 0.06 * np.nanmax(s * F) if np.isfinite(at[1]).any() else True
            if straight:                                                     # 一條直線（正常電阻）：四分之一那一點不是跳
                at[1] = np.nan
            out[s] = at
        return out
    return _cached(("mean_jumps", _fingerprint(F, Z)), make, _KEPT, 120)


def _rows(base, q):
    """q 的第幾條是 base 的每一條的同一個磁場（沒有 = −1）。"""
    a, b = base["S"], np.where(q["on"], q["S"], np.nan)
    with np.errstate(invalid="ignore"):
        d = np.abs(a[:, None] - b[None])
    d = np.where(np.isfinite(d), d, np.inf)
    k = d.argmin(axis=1)
    return np.where(d[np.arange(len(a)), k] <= ROW * min(base["step"], q["step"]), k, -1)


def compare(group):
    """每一趟和中間那一趟比 → [dict(off 整條差幾成, rough 每個磁場還差幾成)…]；看不出來 → off = nan。
    每個磁場各趟的中位數當標準（只有兩趟：和第一趟比）；以前想過和第一趟比，第一趟自己怪的時候會變成其他每一趟都不一樣。"""
    jumps, rows, n = [_jumps(q) for q in group], [_rows(group[0], q) for q in group], len(group[0]["S"])
    parts = []
    for s in jumps[0]:
        for a in (0, 1):
            Y = np.array([np.where(k >= 0, w[s][a][k], np.nan) if s in w else np.full(n, np.nan) for w, k in zip(jumps, rows)])
            if (np.isfinite(Y).sum(axis=1) >= 8).sum() > len(group) / 2:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", RuntimeWarning)          # 整個磁場都沒有跳
                    parts.append((Y / np.nanmean(Y, axis=0), Y / (Y[0] if len(group) == 2 else np.nanmedian(Y, axis=0))))
                break
    out = []
    for p in range(len(group)):
        lev, y = (np.concatenate([w[k][p] for w in parts]) if parts else np.array([]) for k in (0, 1))
        lev, y = np.sort(lev[np.isfinite(lev)]), y[np.isfinite(y)]
        if len(y) < 8:
            out.append(dict(off=np.nan, rough=np.nan))
            continue
        cut, mid = len(lev) // 10, float(np.median(y))                       # 整條差多少用平均（去掉頭尾一成）：電流一格就有 1～2 %，中位數會卡在格子上，4 % 看成 2 %
        out.append(dict(off=float(np.mean(lev[cut:len(lev) - cut])) - 1.0, rough=float(np.percentile(np.abs(y / mid - 1.0), 90)) / 1.645))
    if len(group) == 2:                                                      # 只有兩趟：寫「和第一趟差多少」
        out[1]["off"], out[0]["off"] = (1.0 + out[1]["off"]) / (1.0 + out[0]["off"]) - 1.0, 0.0
    return out


def sort_out(group):
    """→ (合起來的 [scan…], 沒有放進去的 [(scan, 為什麼)…])。"""
    if len(group) < 2:
        return [], []
    got = compare(group)
    off = np.array([w["off"] for w in got])
    if not np.isfinite(off).any():                                           # 沒有跳（正常電阻）：沒有東西要對齊，直接平均
        return list(group), []
    if len(group) == 2:
        if np.isfinite(off[1]) and abs(off[1]) > MOVED:
            return [], [(group[1], f"和 run {int(group[0]['it'].run_id)} 整條差 {100 * off[1]:+.1f} %，只有兩趟，分不出哪一趟的溫度才對".replace("-", "−"))]
    mid, keep, out = float(np.nanmedian(off)), [], []
    most = max(SHAPE, 2.0 * float(np.nanmedian([w["rough"] for w in got])))   # 本來就跳得很兇的樣品，標準跟著放寬
    for q, w in zip(group, got):
        if not np.isfinite(w["off"]):
            out.append((q, "看不到 Ic"))
        elif w["rough"] > most:
            out.append((q, f"Ic 對磁場的形狀不一樣（每個磁場差 {100 * w['rough']:.0f} %），可能是不同的狀態"))
        elif abs(w["off"] - mid) > MOVED:
            out.append((q, f"整條和其他趟差 {100 * (w['off'] - mid):+.1f} %，溫度可能變了".replace("-", "−")))
        else:
            keep.append(q)
    return (keep, out) if len(keep) > 1 else ([], out)


def _mates(a, b):
    """+I、−I 兩組：哪一趟和哪一趟是一起量的（照編號排成一列，一正一負緊接著的是一對）→ {(哪一組, 第幾趟): 第幾趟}。"""
    line = sorted([(int(q["it"].run_id), 0, i) for i, q in enumerate(a)] + [(int(q["it"].run_id), 1, j) for j, q in enumerate(b)])
    out, k = {}, 0
    while k + 1 < len(line):
        (_r, w, i), (_s, v, j) = line[k], line[k + 1]
        if w != v:
            out[w, i], out[v, j] = j, i
            k += 1
        k += 1
    return out


def _twins(groups):
    """→ [(第幾組, 第幾組)…]：同一個溫度、同樣的掃法，一組 +I、一組 −I。"""
    def sign(g):
        lo, hi = g[0]["f"]
        return 1 if hi > 0 and lo > -0.05 * hi else -1 if lo < 0 and hi < -0.05 * lo else 0
    side = [sign(g) for g in groups]
    return [(i, j) for i, g in enumerate(groups) for j, h in enumerate(groups)
            if side[i] == 1 and side[j] == -1 and g[0]["up"] == h[0]["up"] and BS._same(g[0]["it"].info, h[0]["it"].info)]


def decide(groups):
    """每一組分好 → [(合起來的, 沒有放進去的)…]。+I、−I 是一起量的：一邊飄掉，另一邊也不算，不然正負差是假的。"""
    got = [sort_out(g) for g in groups]
    for i, j in _twins(groups):
        mate, pair = _mates(groups[i], groups[j]), (i, j)
        if bool(got[i][0]) != bool(got[j][0]):                               # 只有一邊合得起來：兩邊都不要合
            w = 0 if got[i][0] else 1
            got[pair[w]] = ([], [(got[pair[w]][0][-1], "另一種電流的那幾趟差太多，不能合；只合一邊，正負差會是假的")])
            continue
        gone = [{id(q["it"]) for q, _w in got[k][1]} for k in pair]
        for w in (0, 1):
            for n, q in enumerate(groups[pair[w]]):
                m = mate.get((w, n))
                if id(q["it"]) in gone[w] or m is None or id(groups[pair[1 - w]][m]["it"]) not in gone[1 - w]:
                    continue
                keep, out = got[pair[w]]
                got[pair[w]] = ([x for x in keep if x is not q], out + [(q, f"一起量的 run {int(groups[pair[1 - w]][m]['it'].run_id)} 沒有合進去")])
    return got


# ---------------------------------------------------------------- 合起來
def _grain(q):
    """每個磁場的電流點不一樣多的那一趟：補的點要加多少雜訊（evenout.grain 的做法，每一趟不一樣）；一般的圖 → None。
    合起來之後再加就不對了：有的點是三趟補的、一趟量的，雜訊忽大忽小，會被當成先跳的那一小步。"""
    e = getattr(q["m"], "even", None)
    if not e:
        return None
    Z, at = np.asarray(q["m"].z.values, float), np.asarray(e["at"], bool)
    return np.where(at, np.random.default_rng(int(q["it"].run_id)).normal(0, 1, Z.shape), 0.0) * EO.noise(Z, at)


def _stack(group):
    """好幾張 → 一張 Map2D（格子用磁場最多條、電流最細的那一張）。"""
    base = min(group, key=lambda q: (-int(q["on"].sum()), float(np.nanmedian(np.abs(np.diff(np.asarray(q["m"].fast.values, float)[0])))), int(q["it"].run_id)))
    m = base["m"]
    F, Z0 = np.asarray(m.fast.values, float), np.asarray(m.z.values, float)
    n, sides = len(F), [s for s in (1, -1) if s in _jumps(base)]
    at, rows = [_jumps(q) for q in group], [_rows(base, q) for q in group]
    step = float(np.nanmedian(np.abs(np.diff(F[0]))))
    total, count, made, extra = np.zeros_like(Z0), np.zeros_like(Z0), np.ones(Z0.shape, bool), np.zeros_like(Z0)
    evens, grains = [getattr(q["m"], "even", None) for q in group], [_grain(q) for q in group]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)                      # 整欄都沒有跳的磁場
        for s in sides:
            here = s * F > 0 if s < 0 else s * F >= 0
            J = np.array([np.where(k >= 0, a[s][:, k], np.nan) if s in a else np.full((2, n), np.nan) for a, k in zip(at, rows)])      # 趟 × 2 × 磁場
            mean = np.nanmean(J, axis=0)
            for r in range(n):
                x = s * F[r][here[r]]
                if len(x) < 2:
                    continue
                o = np.argsort(x, kind="stable")
                x, line = x[o], []
                for a in range(2):                                           # 跳的地方放在格子中間：一格就跳上去，不會變成兩格
                    if np.isfinite(mean[a, r]):
                        k = int(np.clip(np.searchsorted(x, mean[a, r]), 1, len(x) - 1))
                        line.append((a, 0.5 * (x[k - 1] + x[k])))
                if len(line) == 2 and line[1][1] <= line[0][1] + 1.5 * step:
                    line = line[:1]
                for p, (q, k) in enumerate(zip(group, rows)):
                    have = [(y, J[p, a, r]) for a, y in line if np.isfinite(J[p, a, r])]
                    if k[r] < 0 or line and not have and np.isfinite(J[:, line[0][0], r]).sum() * 2 > len(group):      # 這一趟這個磁場沒有跳（沒掃到、沒量完）、其他的有：不算它
                        continue
                    have = have if all(b[1] > a[1] for a, b in zip(have, have[1:])) else have[:1]
                    f, z = s * np.asarray(q["m"].fast.values, float)[k[r]], np.asarray(q["m"].z.values, float)[k[r]]
                    good = np.isfinite(f) & np.isfinite(z) & (f >= -1.5 * step)
                    if good.sum() < 2:
                        continue
                    j = np.flatnonzero(good)[np.argsort(f[good], kind="stable")]
                    last = have[-1] if have else (0.0, 0.0)
                    to = np.interp(x, [0.0, *[h[0] for h in have]], [0.0, *[h[1] for h in have]]) + np.maximum(x - last[0], 0.0)
                    y = np.interp(to, f[j], z[j], left=np.nan, right=np.nan)
                    for _y, at_ in have:                                     # 這一趟自己跳的那一格：不是下面就是上面，不拿中間的（會變成提早一格離開 0）
                        g = int(np.clip(np.searchsorted(f[j], at_), 1, len(j) - 1))
                        within = (to > f[j][g - 1]) & (to < f[j][g])
                        y = np.where(within, np.where(to < at_, z[j][g - 1], z[j][g]), y)
                    y = np.where((to <= f[j][-1] + 0.5 * step), np.where(np.isnan(y), z[j][-1], y), np.nan)
                    c = np.flatnonzero(here[r])[o]
                    fine = np.isfinite(y)
                    total[r, c[fine]] += y[fine]
                    if grains[p] is not None:
                        extra[r, c[fine]] += grains[p][k[r]][j][np.clip(np.searchsorted(f[j], to[fine]), 0, len(j) - 1)]
                    count[r, c[fine]] += 1
                    e = evens[p]
                    if e is None:
                        made[r, c] = False
                    else:
                        made[r, c] &= np.interp(to, f[j], np.asarray(e["at"])[k[r]][j].astype(float)) > 0.5
    with np.errstate(invalid="ignore", divide="ignore"):
        Z = np.where(count > 0, total / count, np.nan)
    Z = np.where(np.isfinite(Z0) | (count > 0), Z, np.nan)
    even = None
    if any(evens) and all(e is not None for e in evens):
        made &= np.isfinite(Z)
        even = {**{k: v for k, v in evens[group.index(base)].items() if k != "plain"}, "at": made, "filled": float(made.sum() / max(np.isfinite(Z).sum(), 1))}
        with np.errstate(invalid="ignore", divide="ignore"):
            even["noisy"] = Z + np.where(count > 0, extra / count, 0.0)
    src = getattr(m, "src", None)
    if src is None:                                                          # 手動刪的點記在格子用的那一張上
        nth = BS._nth(m)
        src = dict(run=np.full(n, int(base["it"].run_id)), row=np.arange(n), pos=nth[1], neg=nth[-1])
    flat = [q["m"].flat for q in group if q["m"].flat is not None]
    return replace(m, z=replace(m.z, values=Z), even=even, flat=min(flat, key=abs) if flat else None, src=src)


class Mean(BS.Joined):
    """好幾趟合成一筆，給分析功能用。沒有另外寫的都照第一筆（編號最小的）。"""

    def __init__(self, scans):
        its = [q["it"] for q in scans]
        head = min(its, key=lambda it: int(it.run_id))
        ids = Means(sorted(r for it in its for r in BS.ids_of(it)))
        info = copy.copy(head.info)
        info.run_id = ids
        for key in ("n_points", "duration_s"):
            got = [getattr(it.info, key) for it in its if getattr(it.info, key, None)]
            if got:
                setattr(info, key, sum(got))
        self.__dict__.update(_it=head, parts=its, scans=list(scans), seams=[], run_id=ids, info=info, label=BS._label(head.label, head.run_id, ids))

    def each(self, f):
        got = [f(it) for it in self.parts]
        return self if all(a is b for a, b in zip(got, self.parts)) else Mean([dict(q, it=it, m=it.map2d()) for q, it in zip(self.scans, got)])

    def map2d(self, *a, **k):
        if a or k:
            return _stack([dict(q, m=q["it"].map2d(*a, **k)) for q in self.scans])
        shared = getattr(self._it, "_shared", None)                          # 合好的放在資料本身：換功能、背景先算的共用
        m = shared(("mean", self._sig()), lambda: _stack(self.scans)) if callable(shared) else _stack(self.scans)
        return replace(m, z=replace(m.z, values=np.array(m.z.values)))


def together(items, own=False):
    """→ (給功能用的, 幾行說明)。沒有開 → 原本那一串。own：這一頁自己會平均，只把不該放進去的拿掉。"""
    if len(items) < 2 or not on():
        return items, []
    groups, home, drop, good, bad = sets(items), {}, set(), [], []
    for keep, out in decide(groups):
        bad += out
        if not keep:
            continue
        if len(keep) > 1:
            good.append(keep)
        drop |= {id(q["it"]) for q, _w in out}
        if not own and len(keep) > 1:
            one = Mean(keep)
            home.update({id(q["it"]): one for q in keep})
    use = list({id(home.get(id(it), it)): home.get(id(it), it) for it in items if id(it) not in drop}.values())
    return use, words(good, bad)


def words(good, bad):
    """合了哪幾筆、沒有放進去的是哪幾筆、為什麼 → 幾行。"""
    from .brief import brief
    from .common import fmt_T
    out, by = [], {}
    for g in good:
        i = g[0]["it"].info
        by.setdefault(None if i.T_K is None else round(float(i.T_K), 3), []).append(g)
    for T_, gs in by.items():
        say = []
        for g in gs:
            lo, hi = g[0]["f"]
            side = "I⁺" if hi > 0 and lo > -0.05 * hi else "I⁻" if lo < 0 and hi < -0.05 * lo else ""
            way = "" if len({q["up"] for w in gs for q in w}) < 2 else "往上掃的 " if g[0]["up"] else "往下掃的 "
            say.append(f"{way}{side} run {'+'.join(str(q['it'].run_id) for q in g)}（{len(g)} 趟）".strip())
        out.append(("同溫度合成一筆" if T_ is None else f"{fmt_T(T_)} 合成一筆") + "：" + "、".join(say))
    for q, why in bad[:4]:
        out.append(brief(f"⚠ run {q['it'].run_id} 沒有合進去：{why}", f"run {q['it'].run_id} 沒有合進去"))
    if len(bad) > 4:
        out.append(f"　還有 {len(bad) - 4} 筆也沒有合進去")
    return out


def first(items):
    """一次只看一筆的功能：第一筆那個條件的每一趟。"""
    one = next((g for g in (sets(items) if on() else []) if any(q["it"] is items[0] for q in g)), None)
    return [q["it"] for q in one] if one else items[:1]


def switch(value):
    """按鈕：開、關（記在這個資料庫，Ctrl+Z）。"""
    def go(app):
        from ..gui import side_ui
        side_ui.change(app, "mean", [ON], "yes" if value else None)
    return go


def buttons(use, items):
    """沒有開、選的裡面有同樣條件的兩張以上 → 合起來；開著而且真的合了 → 可以一趟一趟看。只看清單，不讀資料。"""
    if on():
        return [("不要合，一趟一趟看", switch(False))] if len(use) < len(items) else []
    return [("同溫度的合成一筆", switch(True))] if _pairs([getattr(it, "info", None) for it in items]) else []


def _pairs(infos):
    """清單上看得出來有同樣條件的兩張以上嗎：同一種電流、同一個溫度，往同一邊掃。"""
    from .rounds import _One, _alike as same
    got = []
    for i in infos:
        if getattr(i, "is_2d", False) and getattr(i, "mode", "") == "current_bias":
            q = _One(i, 0.0)
            if q.lo is None:
                continue
            if any(q.side == w.side and q.up == w.up and abs(q.lo - w.lo) + abs(q.hi - w.hi) <= 2 * SPAN * (w.hi - w.lo) and same(q, w) for w in got):
                return True
            got.append(q)
    return False
