"""一張 2D 圖分成好幾筆量 → 接成一張（v2.219.0）。

量到一半中斷、之後從那個磁場接著量，或左右兩半分開量：以前 JDE、正負對折直接出錯（「兩張沒有一樣的磁場」），切換電流、描線少了中心和 η，
邊界那頁的 ΔB 是錯的（編的一對：8.15 寫 3.87 mT）。
同樣條件、磁場（閘極）一段接一段的自動接起來。先看接縫：兩邊差太多（中間重新降溫、磁場走過別的地方）就不接，寫差多少。

在交給分析功能之前才接（`gate`，registry 每一個 2D 功能最外面那一層）：清單、存檔、程式碼看到的還是原本那幾筆。
每一條記著是哪一筆的第幾條（`Map2D.src`）：手動刪、拖的點照舊記在原本那一筆上，之後單獨看那一筆也還在。
只用 numpy。
"""
from __future__ import annotations

import copy
import functools
from dataclasses import replace

import numpy as np

LEAST = 3                  # 一段至少幾條
NEAR = 1.6                 # 兩段之間最多空幾格
LAP = 0.5                  # 重疊到比較窄的那一段的幾成以上：是重掃，不是接著量
OFF, SEAM = 0.10, 0.04     # 電流範圍最多差幾成；接縫兩邊最多差幾成（_merge.SEAM 同一個）


class Runs(int):
    """好幾筆接成一張的編號：查設定、比先後用第一筆的，寫出來是「28&29」（「60+64」是平均，不要混在一起；檔名也可以用）。"""

    def __new__(cls, ids):
        me = int.__new__(cls, ids[0])
        me.ids = tuple(int(i) for i in ids)
        return me

    def __getnewargs__(self):
        return (self.ids,)

    def __str__(self):
        return "&".join(str(i) for i in self.ids)

    def __format__(self, spec):
        return format(str(self), spec) if not spec or spec[-1] in "s<>^" else int.__format__(self, spec)


def ids_of(it):
    """這一筆（或接起來的那幾筆）的編號。"""
    r = getattr(it, "run_id", None)
    return getattr(r, "ids", None) or (() if r is None else (int(r),))


def members(it):
    """接起來的 → 原本那幾筆；沒有接的 → [自己]。"""
    return list(getattr(it, "parts", None) or [it])


def _slow_range(info):
    """清單記得的慢軸範圍 → (最小, 最大)；還不知道 → None。快軸那一格多記了一條幾點（db.compute_ranges），沒有記的就是慢軸。"""
    r = getattr(info, "ranges", None) or {}
    got = [r[n] for n in getattr(info, "setpoints", None) or () if n in r and len(r[n]) < 4]
    return (float(got[0][0]), float(got[0][1])) if len(got) == 1 and len(r) > 1 else None


def _close(a, b):
    """兩段範圍是不是一段接一段（b 在上面；中間空的先放寬一點，看圖的時候再照一格多大看）。"""
    wide = (a[1] - a[0], b[1] - b[0])
    return a[0] < b[0] and a[1] < b[1] and min(wide) > 0 and a[1] - b[0] <= LAP * min(wide) and b[0] - a[1] <= 0.25 * max(wide)


def _maybe(infos, unknown=True):
    """哪幾筆可能接得起來（第幾筆）：只看清單記得的範圍，不讀整張圖。大家的範圍都一樣（絕大多數）→ 空的，不花時間。"""
    kinds = {}
    for k, info in enumerate(infos):
        if getattr(info, "is_2d", False) and not isinstance(info.run_id, Runs):
            kinds.setdefault((getattr(info, "condition", None), tuple(getattr(info, "setpoints", None) or ())), {}).setdefault(_slow_range(info), []).append(k)
    out = []
    for by in kinds.values():
        known, use = [r for r in by if r is not None], set()
        for a in known:
            for b in known:
                if _close(a, b):
                    use |= {a, b}
        if None in by and unknown and sum(map(len, by.values())) > 1:           # 剛開檔，範圍還沒讀完：照圖看
            use = set(by)
        out += [k for r in use for k in by[r]]
    return sorted(out)


def _same(p, q):
    """接點和方向、溫度、閘極都一樣。"""
    from ..analysis2d._common import near_T
    from ..analysis2d.ic_trace import gates, same_setup
    return p.condition == q.condition and list(p.setpoints) == list(q.setpoints) and near_T(p.T_K, q.T_K) and gates(p) == gates(q) and same_setup(p, q)


def _chain(pairs):
    """[(下面那一筆, 上面那一筆)…]（先好的先配）→ 一串一串。"""
    after, before = {}, {}
    for i, j in pairs:
        if i not in after and j not in before:
            after[i], before[j] = j, i
    out = []
    for i in after:
        if i not in before:
            out.append([i])
            while out[-1][-1] in after:
                out[-1].append(after[out[-1][-1]])
    return out


def _joined_info(infos, lo, hi, ups):
    """好幾筆的 RunInfo 合成一筆：編號、慢軸範圍、點數、時間。ups：每一段是不是往上掃。"""
    head = min(infos, key=lambda i: int(i.run_id))
    info = copy.copy(head)
    info.run_id = Runs(sorted(int(i.run_id) for i in infos))
    ranges = dict(getattr(info, "ranges", None) or {})
    name = next((n for n in getattr(info, "setpoints", None) or () if n in ranges and len(ranges[n]) < 4), None)
    if name is not None:
        ranges[name] = (lo, hi, [lo, hi][::1 if ups[0] else -1] if len(set(ups)) == 1 else None)
        info.ranges = ranges
    for key, how in (("n_points", sum), ("duration_s", sum), ("start", min)):
        got = [getattr(i, key) for i in infos if getattr(i, key, None)]
        if got:
            setattr(info, key, how(got))
    return info


OFFS = set()                       # 看過圖、接縫對不上的 {(下面, 上面)}（資料庫, 編號）：清單那邊也不要當成一張


def _who(info):
    return getattr(info, "db_path", ""), int(info.run_id)


def listed(infos, far=40):
    """清單上的每一筆 → 接著量的那幾筆合成一筆（「量測建議」、「每個溫度都疊上來」這種只看清單的用）。不讀資料：只看清單記得的範圍和名稱。沒有 → 原本那一串。"""
    from . import sides as SD
    key = None
    if len(infos) >= 50:                                                      # 整份清單：一張圖會問十幾次，沒有變就不用再看
        key = (id(infos), len(infos), sum(i.ranges is not None for i in infos), sum(getattr(i, "n_points", 0) or 0 for i in infos), hash(tuple(i.exp_name for i in infos)), tuple(sorted(SD.FIX["join"])), len(OFFS))
        if _LAST.get("key") == key:
            return _LAST["got"]
        _LAST.clear()
    some, got_ = [infos[k] for k in _maybe(infos, unknown=False)], infos
    if some:
        got_ = _merge_infos(infos, some, far)
    if key is not None:
        _LAST.update(key=key, got=got_)
    return got_


_LAST = {}


def _merge_infos(infos, some, far):
    from . import sides as SD
    from .db import grid_shape

    def near(a, b):
        """中間最多空幾格（一格多大：範圍 ÷ 幾條）。"""
        (lo, hi), (lo2, hi2) = _slow_range(a), _slow_range(b)
        step = [(y - x) / (n - 1) for (x, y), n in (((lo, hi), grid_shape(a.ranges, a.n_points)[1]), ((lo2, hi2), grid_shape(b.ranges, b.n_points)[1])) if n and n > 1]
        return _close((lo, hi), (lo2, hi2)) and lo2 - hi <= (NEAR * max(step) if step else 0.03 * (hi2 - lo))
    fast = lambda i: next((v[:2] for v in (i.ranges or {}).values() if len(v) > 3), (0.0, 0.0))      # noqa: E731
    up = lambda i: (lambda r: r is None or r[-1] >= r[0])(next((v[2] for v in (i.ranges or {}).values() if len(v) == 3), None))      # noqa: E731
    pairs = []
    for i, a in enumerate(some):
        for j, b in enumerate(some):
            (p, q), gap = (fast(a), fast(b)), abs(int(a.run_id) - int(b.run_id))
            if i != j and gap <= far and near(a, b) and max(abs(p[0] - q[0]), abs(p[1] - q[1])) <= OFF * max(p[1] - p[0], q[1] - q[0]) and _same(a, b) \
                    and "apart" not in (SD.FIX["join"].get(int(a.run_id)), SD.FIX["join"].get(int(b.run_id))) and (_who(a), _who(b)) not in OFFS:
                pairs.append((up(a) != up(b), gap, i, j))
    home = {}
    for chain in _chain([q[2:] for q in sorted(pairs)]):
        got = [some[k] for k in chain]
        one = _joined_info(got, _slow_range(got[0])[0], _slow_range(got[-1])[1], [up(i) for i in got])
        home.update({id(i): one for i in got})
    return list({id(home.get(id(i), i)): home.get(id(i), i) for i in infos}.values()) if home else infos


def _scan(it):
    """→ dict(慢軸的每一條 S, 最小、最大、一格多少, 往上掃還是往下, 快軸的範圍)；看不出來 → None。"""
    from .legs import _one
    try:
        m = it.map2d()
    except (ValueError, KeyError, AttributeError, IndexError, TypeError, NotImplementedError):
        return None
    F, S = np.asarray(m.fast.values, float), np.array(_one(m.slow.values, 0))
    on = np.isfinite(S) & np.isfinite(np.asarray(m.z.values, float)).any(axis=1)
    if on.sum() < LEAST or not np.isfinite(F).any():
        return None
    s = S[on]
    d = np.diff(np.unique(s))
    d = d[d > 0.05 * np.ptp(s) / max(len(d), 1)]
    if not len(d):
        return None
    return dict(it=it, m=m, S=S, on=on, lo=float(s.min()), hi=float(s.max()), step=float(np.median(d)), up=bool(s[-1] > s[0]), f=(float(np.nanmin(F)), float(np.nanmax(F))))


def alike(a, b):
    """除了慢軸的範圍，其他都一樣：掃的、量的、接點和方向、溫度、閘極、電流範圍。"""
    p, q, span = a["it"], b["it"], max(a["f"][1] - a["f"][0], b["f"][1] - b["f"][0])
    return bool(getattr(p, "measured", None) == getattr(q, "measured", None) and a["m"].slow.unit == b["m"].slow.unit
                and max(abs(a["f"][0] - b["f"][0]), abs(a["f"][1] - b["f"][1])) <= OFF * span and _same(p.info, q.info))


def next_to(a, b):
    """b 是不是接在 a 的上面（磁場比較大的那一邊）。"""
    lap = a["hi"] - b["lo"]
    return bool(a["lo"] < b["lo"] and a["hi"] < b["hi"] and lap <= LAP * min(a["hi"] - a["lo"], b["hi"] - b["lo"]) and -lap <= NEAR * max(a["step"], b["step"]))


def _levels(q):
    """每一條一個數字，看接縫對不對得上 → [(叫什麼, 每一條的值, 單位, 一格多少)…]。
    給電流量電壓：主要跳上去的電流（電壓到最大的四分之一；先跳的那一小步每個磁場本來就會晃，不看）、最大電流時的電壓。其他：|量測值| 的平均。"""
    from ..analysis2d._common import is_slope
    m = q["m"]
    F, Z = np.asarray(m.fast.values, float)[q["on"]], np.asarray(m.z.values, float)[q["on"]]
    if m.fast.unit == "A" and m.z.unit == "V":
        x = F[0]
        side = 1 if np.nanmax(x) >= -np.nanmin(x) else -1
        k = np.flatnonzero(side * x >= 0)
        k = k[np.argsort(side * x[k], kind="stable")]
        if len(k) >= 12:
            g, V = side * x[k], side * Z[:, k]
            if is_slope(m):                                                   # lock-in 的 dV/dI：加起來就是 V
                V = np.cumsum(np.nan_to_num(np.abs(V)), axis=1)
            V = V - np.nanmedian(V[:, :3], axis=1)[:, None]
            with np.errstate(all="ignore"):
                top = np.nanmedian(V[:, -5:], axis=1)
                up = V > 0.25 * np.abs(top)[:, None]
            up = up[:, :-2] & up[:, 1:-1] & up[:, 2:]
            at = np.where(up.any(axis=1) & (top > 0), g[up.argmax(axis=1)], np.nan)
            straight = np.nanmedian(at) < 0.35 * g[-1] and np.nanmedian(np.abs(at - 0.25 * g[-1])) < 0.06 * g[-1] if np.isfinite(at).any() else True
            out = [] if straight or np.isfinite(at).mean() < 0.5 else [("Ic", at, "A", float(np.median(np.diff(g))))]
            return out + [("最大電流時的電壓", top, "V", 0.0)]
    with np.errstate(all="ignore"):
        return [("量測值", np.nanmean(np.abs(Z), axis=1), m.z.unit, 0.0)]


def _step_at(x, y, late):
    """靠近接縫的那幾條：一條平滑的線 + 後半整個差多少 → (差多少, ±)。late：接縫另一邊的。"""
    ok = np.isfinite(y)
    x, y, late = x[ok], y[ok], late[ok]
    if late.sum() < 2 or (~late).sum() < 2:
        return None
    n, u = len(x), x / np.max(np.abs(x))
    A = np.stack([np.ones(n), u, u ** 2, late.astype(float)], axis=1)[:, [0, 1, 2, 3] if n >= 7 else [0, 1, 3] if n >= 5 else [0, 3]]
    c, *_ = np.linalg.lstsq(A, y, rcond=None)
    rest = y - A @ c
    s2 = float(np.sum(rest ** 2)) / max(n - A.shape[1], 1)
    return float(c[-1]), float(np.sqrt(max(s2 * np.linalg.pinv(A.T @ A)[-1, -1], 0.0)))


def seam(a, b):
    """接縫兩邊差多少 → dict(ok, at 接縫在哪裡, lap 重疊幾條, name 看的是什麼, off 差多少, err ±, unit, part 差幾成)。
    有重疊：比同樣磁場的那幾條；沒有：兩邊各拿靠近接縫的五條，一起配一條平滑的線，看後半有沒有整個移開。"""
    sa, sb = a["S"][a["on"]], b["S"][b["on"]]
    at, lap = 0.5 * (a["hi"] + b["lo"]), int((sa >= b["lo"] - 1e-12 * abs(b["lo"])).sum())
    worst = None
    for (name, y, unit, step), (name2, z, _unit, step2) in zip(_levels(a), _levels(b)):
        both = np.concatenate([y, z])
        big = float(np.nanmax(np.abs(both))) if np.isfinite(both).any() else 0.0
        if name != name2:
            return dict(ok=False, at=at, lap=lap, name="", off=np.nan, err=np.nan, unit="", part=np.nan)
        o = np.argsort(sb, kind="stable")
        o, inside, got = o[np.isfinite(z[o])], (sa >= b["lo"]) & np.isfinite(y), None
        if not big > 0:
            continue
        if inside.sum() >= 3 and len(o) >= 3:
            d = np.interp(sa[inside], sb[o], z[o]) - y[inside]
            got = float(np.median(d)), 1.4826 * float(np.median(np.abs(d - np.median(d)))) / np.sqrt(len(d))
        else:
            i, j = np.argsort(np.abs(sa - at), kind="stable")[:5], np.argsort(np.abs(sb - at), kind="stable")[:5]
            got = _step_at(np.concatenate([sa[i], sb[j]]) - at, np.concatenate([y[i], z[j]]), np.r_[np.zeros(len(i), bool), np.ones(len(j), bool)])
        if got is None:
            continue
        off, err = got[0], float(np.hypot(got[1], 0.4 * max(step, step2)))    # 一格電流以內本來就看不出來
        far = max((SEAM if name == "Ic" else OFF) * big, 2.0 * max(step, step2), 3.0 * err)
        w = dict(ok=bool(abs(off) <= far), at=at, lap=lap, name=name, off=off, err=err, unit=unit, part=abs(off) / big)
        if worst is None or not w["ok"] and worst["ok"]:
            worst = w
    return worst or dict(ok=True, at=at, lap=lap, name="", off=np.nan, err=np.nan, unit="", part=np.nan)


def _nth(m):
    """每一條單獨看這一筆的時候排第幾 → {1: …, −1: …}（`_common.halves` 會略過沒有量到的那幾條；手動刪的點記的是這個）。"""
    from ..analysis2d._common import halves
    F, ok, out = np.asarray(m.fast.values, float), np.isfinite(np.asarray(m.fast.values, float)) & np.isfinite(np.asarray(m.z.values, float)), {}
    for side in (1, -1):
        if m.turned is None:
            on = (ok & (side * F >= 0)).sum(axis=1) >= 8
        else:                                                                 # 蛇形掃：有遲滯的只留往外的那幾條
            h = halves(m).get(side)
            on = np.isin(np.arange(len(F)), h["idx"]) if h else np.zeros(len(F), bool)
        out[side] = np.where(on, np.cumsum(on) - 1, -1)
    return out


def _one_grid(parts):
    """每一段的電流是不是同一組。"""
    from .legs import _one
    each = [_one(q["m"].fast.values, 1) for q in parts]
    d = np.abs(np.diff(each[0]))
    return all(len(g) == len(each[0]) and np.nanmax(np.abs(g - each[0])) <= 0.5 * float(np.median(d[d > 0])) for g in each[1:])


def _stack(parts):
    """一段一段的（磁場由小到大）→ 一張 Map2D。重疊的地方從中間切開；往下掃的照原本由大到小排。"""
    from . import evenout
    keep = []
    for k, q in enumerate(parts):
        on = q["on"].copy()
        if k:
            on &= q["S"] > 0.5 * (parts[k - 1]["hi"] + q["lo"])
        if k + 1 < len(parts):
            on &= q["S"] <= 0.5 * (q["hi"] + parts[k + 1]["lo"])
        keep.append(on)
    for p, q, one, two in zip(parts, parts[1:], keep, keep[1:]):               # 同一個磁場兩筆都有、其中一條沒量完（中斷的那一條）：用完整的
        n = [np.isfinite(np.asarray(w["m"].z.values, float)).sum(axis=1) for w in (p, q)]
        for i in np.flatnonzero(p["on"] & (p["S"] >= q["lo"] - 0.1 * q["step"])):
            j = int(np.nanargmin(np.where(q["on"], np.abs(q["S"] - p["S"][i]), np.nan)))
            if abs(q["S"][j] - p["S"][i]) < 0.1 * q["step"] and one[i] != two[j] and (n[1][j] > 1.05 * n[0][i] if one[i] else n[0][i] > 1.05 * n[1][j]):
                one[i], two[j] = two[j], one[i]
    keep = [np.flatnonzero(on) for on in keep]
    down = not parts[0]["up"] and not parts[-1]["up"]
    rows = [(k, int(r)) for k, idx in enumerate(keep) for r in (idx if parts[k]["up"] else idx[::-1])]      # 由小到大
    rows = rows[::-1] if down else rows
    first = parts[0]["m"]
    one = _one_grid(parts)
    pick = lambda name: np.array([np.asarray(getattr(parts[k]["m"], name).values, float)[r] for k, r in rows])      # noqa: E731
    nth = [_nth(q["m"]) for q in parts]
    src = dict(run=np.array([int(parts[k]["it"].run_id) for k, _r in rows]), row=np.array([r for _k, r in rows]), **{name: np.array([nth[k][side][r] for k, r in rows]) for name, side in (("pos", 1), ("neg", -1))})
    evens = [getattr(q["m"], "even", None) for q in parts]
    if one:
        S, F, Z = pick("slow"), pick("fast"), pick("z")
        even = None
        if any(evens):
            at = np.array([np.asarray(evens[k]["at"])[r] if evens[k] else np.zeros(Z.shape[1], bool) for k, r in rows])
            even = dict(next(e for e in evens if e), n=len(rows), few=min(e["few"] if e else Z.shape[1] for e in evens), many=max(e["many"] if e else Z.shape[1] for e in evens),
                        filled=float(at.sum() / max(np.isfinite(Z).sum(), 1)), at=at)
            even.pop("plain", None)
    else:                                                                     # 兩段的電流格子不一樣：換到同一組（core/evenout）
        s_, f_, z_ = [], [], []
        for k, r in rows:
            m = parts[k]["m"]
            z = np.array(np.asarray(m.z.values, float)[r])
            if evens[k]:
                z[np.asarray(evens[k]["at"])[r]] = np.nan
            s_.append(np.full(len(z), parts[k]["S"][r]))
            f_.append(np.asarray(m.fast.values, float)[r])
            z_.append(z)
        got = evenout.even(np.concatenate(s_), np.concatenate(f_), np.concatenate(z_))
        if got is None or len(got[0]) != len(rows):
            return None
        S, F, Z, even = got
    turned = None
    if any(getattr(q["m"], "turned", None) is not None for q in parts):
        turned = np.array([bool(np.asarray(parts[k]["m"].turned)[r]) if getattr(parts[k]["m"], "turned", None) is not None else False for k, r in rows])
    flat = [q["m"].flat for q in parts if q["m"].flat is not None]
    return replace(first, slow=replace(first.slow, values=S), fast=replace(first.fast, values=F), z=replace(first.z, values=Z), turned=turned, even=even,
                   flat=min(flat, key=abs) if flat else None, first=0, src=src)


class Joined:
    """好幾筆接成一張，給分析功能用。沒有另外寫的都照第一筆（編號最小的）。"""

    def __init__(self, scans, seams=()):
        its = [q["it"] for q in scans]
        head = min(its, key=lambda it: int(it.run_id))
        info = _joined_info([it.info for it in its], scans[0]["lo"], scans[-1]["hi"], [q["up"] for q in scans])
        self.__dict__.update(_it=head, parts=its, scans=scans, seams=list(seams), run_id=info.run_id, info=info, label=_label(head.label, head.run_id, info.run_id))

    def __getattr__(self, name):
        if name.startswith("__") or name in ("_it", "parts"):               # copy.copy 還沒把內容放回來的時候
            raise AttributeError(name)
        return getattr(self._it, name)

    @property
    def proc_key(self):
        return "&".join(f"{int(it.run_id)}:{getattr(it, 'proc_key', '')}" for it in self.parts)

    def _sig(self):
        from .registry import LOCKIN_AMP
        return tuple((int(it.run_id), getattr(it, "proc_key", ""), getattr(it, "measured", None), LOCKIN_AMP.get(int(it.run_id)), id(getattr(it, "ds", None)), it.info.n_points) for it in self.parts)

    def each(self, f):
        """每一筆換成 f(那一筆)，照原本的接法。"""
        got = [f(it) for it in self.parts]
        return self if all(a is b for a, b in zip(got, self.parts)) else Joined([dict(q, it=it, m=it.map2d()) for q, it in zip(self.scans, got)], self.seams)

    def sharp(self):
        return self.each(lambda it: it.sharp() if callable(getattr(it, "sharp", None)) else it)

    def map2d(self, *a, **k):
        if a or k:
            return _stack([dict(q, m=q["it"].map2d(*a, **k)) for q in self.scans])
        shared = getattr(self._it, "_shared", None)                          # 接好的放在資料本身：換功能、背景先算的共用
        m = shared(("beside", self._sig()), lambda: _stack(self.scans)) if callable(shared) else _stack(self.scans)
        return replace(m, z=replace(m.z, values=np.array(m.z.values)))       # 有的頁面會就地改


def _label(text, old, ids):
    """圖例的名稱裡的編號換成「28&29」；沒有寫編號的照舊。"""
    import re
    return re.sub(rf"(?<![\d.]){int(old)}(?!\d|\.\d)", str(ids), str(text), count=1)


def _look(items):
    """→ (要接的 [[scan…]…], 每一串的接縫, 對不上的 [(scan, scan, 接縫)…], 使用者說不要接的 [(scan, scan)…])。"""
    from . import sides as SD
    scans = [q for q in (_scan(items[k]) for k in _maybe([it.info for it in items])) if q]
    pairs = sorted((a["up"] != b["up"], abs(int(a["it"].run_id) - int(b["it"].run_id)), i, j) for i, a in enumerate(scans) for j, b in enumerate(scans)
                   if i != j and next_to(a, b) and alike(a, b))
    good, marks, off, told, taken = [], {}, [], [], (set(), set())
    for _turn, _far, i, j in pairs:
        if i in taken[0] or j in taken[1]:
            continue
        a, b = scans[i], scans[j]
        if any(SD.FIX["join"].get(int(q["it"].run_id)) == "apart" for q in (a, b)):
            told.append((a, b))
            continue
        s, key = seam(a, b), (_who(a["it"].info), _who(b["it"].info))
        if s["ok"]:
            OFFS.discard(key)
            good.append((i, j))
            marks[i] = s
            taken[0].add(i)
            taken[1].add(j)
        else:
            OFFS.add(key)
            off.append((i, j, s))
    chains = [c for c in _chain(good) if _one_grid([scans[k] for k in c]) or _stack([scans[k] for k in c]) is not None]      # 電流格子不一樣的，換得到同一組才接
    return [[scans[k] for k in c] for c in chains], [[marks[k] for k in c[:-1]] for c in chains], [(scans[i], scans[j], s) for i, j, s in off if i not in taken[0] and j not in taken[1]], told


def together(items):
    """→ (接起來之後的, 幾行說明)。沒有可以接的（絕大多數）→ 原本那一串、[]。"""
    if len(items) < 2 or not _maybe([it.info for it in items]):
        return items, []
    chains, seams, off, told = _look(items)
    home = {}
    for parts, marks in zip(chains, seams):
        one = Joined(parts, marks)
        home.update({id(q["it"]): one for q in parts})
    out = list({id(home.get(id(it), it)): home.get(id(it), it) for it in items}.values())
    return out, words(chains, seams, off, told)


def first(items):
    """一次只看一筆的功能：第一筆，和接在它後面（前面）的那幾筆。"""
    if len(items) < 2:
        return items[:1]
    from . import meanof as MO
    if not _maybe([it.info for it in items]):
        return MO.first(items)
    got = MO.first(together(items)[0])
    return [it for it in items if any(it is q for w in got for q in members(w))]


def gate(func, own=False):
    """每一個 2D 功能最外面那一層：接起來的、同溫度合起來的（core/meanof，v2.228.0）當成一筆給它，哪幾筆寫在結果最前面。own：這一頁自己會平均。"""
    @functools.wraps(func)
    def run(fig, items, p):
        from . import meanof as MO
        joined, said = together(items)
        use, more = MO.together(joined, own)
        said = more + said
        if own and MO.on():
            p = dict(p, jde_avg=True)
        try:
            res = func(fig, use, p)
        except ValueError as e:                                              # 沒有接起來才畫不出來的：說為什麼沒有接
            if not said:
                raise
            raise ValueError("\n".join([str(e), *said])) from e
        from .registry import Result
        if said:
            from .limits import tell
            tell(res, said)
        _buttons(res, joined, items)
        if isinstance(res, Result):
            if own:
                res.actions = list(res.actions or []) + ([("不要合，一趟一趟看", MO.switch(False))] if MO.on() else [])
            else:
                res.actions = list(res.actions or []) + MO.buttons(use, joined)
        return res
    return run


def gate_fn(fn, every=False, own=False):
    """背景計算、每一筆的預設值也要用接起來的那一份。every：結果是 {run: 值} 的，接在一起的每一筆都要有。"""
    @functools.wraps(fn)
    def run(items, *a, **k):
        from . import meanof as MO
        use = MO.together(together(items)[0], own)[0]
        if own and MO.on() and a and isinstance(a[0], dict):
            a = (dict(a[0], jde_avg=True), *a[1:])
        out = fn(use, *a, **k)
        if every and isinstance(out, dict):
            for it in use:
                if it.run_id in out:
                    for r in ids_of(it):
                        out.setdefault(r, out[it.run_id])
        return out
    return run


def _more(items):
    """選的這幾筆，清單上還有接著量、沒有一起選的 → [run…]（只看清單，不讀資料）。"""
    book = getattr(items[0], "book", None) if items else None
    if book is None or len(items) > 12:
        return []
    have = {r for it in items for r in ids_of(it)}
    got = [set(i.run_id.ids) for i in listed(book.runs) if isinstance(i.run_id, Runs)]
    return sorted({r for q in got if q & have for r in q} - have)


def _buttons(res, use, items):
    """接了的：可以不要接；自己說不要接的：可以接回來；清單上還有接著量的：一起選。"""
    from . import sides as SD
    from .registry import Result
    if not isinstance(res, Result):
        return
    on, off = sorted({r for it in use for r in ids_of(it) if len(ids_of(it)) > 1}), sorted(r for it in items for r in ids_of(it) if SD.FIX["join"].get(r) == "apart")

    def go(ids, value):
        def do(app):
            from ..gui import side_ui
            side_ui.change(app, "join", ids, value)
        return do
    more = _more(items)

    def add(app):
        app.select_run_ids(sorted({i.run_id for i in app._selected_infos()} | set(more)))
        app.status(f"加上接著量的 run {'、'.join(map(str, more))}：接成一張看，接縫對不對得上寫在文字結果", "ok")
    front = [(f"加上接著量的 run {'、'.join(map(str, more[:3]))}", add)] if more else []
    res.actions = front + list(res.actions or []) + [(t, go(ids, v)) for t, ids, v in (("不要接成一張", on, "apart"), ("接成一張", off, None)) if ids]


def words(chains, seams, off, told):
    """接了哪幾筆、接縫差多少（不管幾張都寫成一行）；沒有接的為什麼 → 幾行。"""
    from .brief import brief
    from .limits import amount
    from .measurement import si_scale
    out = []

    def show(parts):
        s = parts[0]["m"].slow
        k, u = si_scale(np.array([parts[0]["lo"], parts[-1]["hi"]]), s.unit, name=s.name)
        return (lambda x: f"{float(f'{x / k:.3g}') + 0.0:g}".replace("-", "−")), u, "磁場" if s.unit == "T" else "閘極電壓" if s.unit == "V" else "慢軸"

    def size(w, most=""):
        if not np.isfinite(w["off"]):
            return "看不出差多少" if w["ok"] else "量到的東西不一樣"
        if abs(w["off"]) <= 2.0 * w["err"]:
            return f"的 {w['name']} 一樣（± {amount(2.0 * w['err'], w['unit'], 2)}）"
        return f"的 {w['name']} {most}差 {amount(abs(w['off']), w['unit'], 2)}（{100 * w['part']:.2g} %）"
    name = lambda parts: "&".join(str(r) for r in sorted(int(q["it"].run_id) for q in parts))      # noqa: E731
    if chains:
        marks, n = [w for q in seams for w in q], {len(c) for c in chains}
        many = "兩筆" if n == {2} else "三筆" if n == {3} else "好幾筆"
        note = "；兩段沒有重疊，只能這樣判斷" if any(w["lap"] < 3 for w in marks) else ""
        if len(chains) == 1:
            x, u, _what = show(chains[0])
            out.append(f"run {name(chains[0])} 是分成{many}量的（{x(chains[0][0]['lo'])} ~ {x(chains[0][-1]['hi'])} {u}），接成一張看：接縫 " + "、".join(f"{x(w['at'])} {u} 兩邊{size(w)}" for w in marks) + note)
        else:
            worst = max(marks, key=lambda w: (np.isfinite(w["off"]) and abs(w["off"]) > 2.0 * w["err"], np.nan_to_num(w["part"])))
            out.append("run " + "、".join(name(c) for c in chains[:4]) + (f" … 共 {len(chains)} 張" if len(chains) > 4 else "") + f" 各是分成{many}量的，接成一張看：接縫兩邊{size(worst, '最多')}" + note)
    for a, b, w in off[:3]:
        (x, u, what), who = show([a, b]), f"run {int(a['it'].run_id)}、{int(b['it'].run_id)}"
        out.append(brief(f"⚠ {who} 沒有接成一張：接縫 {x(w['at'])} {u} 兩邊{size(w)}，中間狀態可能變了（重新降溫、{what}走過別的地方）", f"{who} 的接縫對不上"))
    if len(off) > 3:
        out.append(f"　還有 {len(off) - 3} 組的接縫也對不上，沒有接")
    if told:
        out.append("你選了不要接成一張的：run " + "、".join(name(q) for q in told[:4]) + (" …" if len(told) > 4 else "") + "（要改回來：Ctrl+Z，或在清單按右鍵「✎ 改過判斷的」）")
    return out
