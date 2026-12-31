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
    return getattr(it.run_id, "ids", (int(it.run_id),))


def members(it):
    """接起來的 → 原本那幾筆；沒有接的 → [自己]。"""
    return list(getattr(it, "parts", None) or [it])


def _slow_range(info):
    """清單記得的慢軸範圍 → (最小, 最大)；還不知道 → None。快軸那一格多記了一條幾點（db.compute_ranges），沒有記的就是慢軸。"""
    r = getattr(info, "ranges", None) or {}
    got = [r[n] for n in getattr(info, "setpoints", None) or () if n in r and len(r[n]) < 4]
    return (float(got[0][0]), float(got[0][1])) if len(got) == 1 and len(r) > 1 else None


def _maybe(items):
    """哪幾筆可能接得起來：只看清單記得的範圍，不讀整張圖。大家的範圍都一樣（絕大多數）→ 空的，不花時間。"""
    kinds = {}
    for it in items:
        info = getattr(it, "info", None)
        if getattr(info, "is_2d", False) and not isinstance(it, Joined):
            kinds.setdefault((getattr(info, "condition", None), tuple(getattr(info, "setpoints", None) or ())), {}).setdefault(_slow_range(info), []).append(it)
    out = []
    for by in kinds.values():
        known, use = [r for r in by if r is not None], set()
        for a in known:
            for b in known:
                wide = (a[1] - a[0], b[1] - b[0])
                if a[0] < b[0] and a[1] < b[1] and min(wide) > 0 and a[1] - b[0] <= LAP * min(wide) and b[0] - a[1] <= 0.25 * max(wide):
                    use |= {a, b}
        if None in by and sum(map(len, by.values())) > 1:                       # 剛開檔，範圍還沒讀完：照圖看
            use = set(by)
        out += [it for r in use for it in by[r]]
    return out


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
    from ..analysis2d._common import near_T
    from ..analysis2d.ic_trace import gates, same_setup
    p, q = a["it"], b["it"]
    if p.info.condition != q.info.condition or list(p.info.setpoints) != list(q.info.setpoints) or getattr(p, "measured", None) != getattr(q, "measured", None) or a["m"].slow.unit != b["m"].slow.unit:
        return False
    span = max(a["f"][1] - a["f"][0], b["f"][1] - b["f"][0])
    return bool(max(abs(a["f"][0] - b["f"][0]), abs(a["f"][1] - b["f"][1])) <= OFF * span and near_T(p.T, q.T) and gates(p.info) == gates(q.info) and same_setup(p.info, q.info))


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
        keep.append(np.flatnonzero(on))
    down = not parts[0]["up"] and not parts[-1]["up"]
    rows = [(k, int(r)) for k, idx in enumerate(keep) for r in (idx if parts[k]["up"] else idx[::-1])]      # 由小到大
    rows = rows[::-1] if down else rows
    first = parts[0]["m"]
    grid = lambda q: np.asarray(q["m"].fast.values, float)      # noqa: E731
    ref = grid(parts[0])[0]
    d = np.abs(np.diff(ref))
    one = all(grid(q).shape[1] == len(ref) and np.nanmax(np.abs(np.nanmedian(grid(q), axis=0) - ref)) <= 0.5 * float(np.median(d[d > 0])) for q in parts)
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
        ids = Runs(sorted(int(it.run_id) for it in its))
        info, infos = copy.copy(head.info), [it.info for it in its]
        info.run_id = ids
        name = (getattr(info, "setpoints", None) or [""])[0]
        ranges = dict(getattr(info, "ranges", None) or {})
        name = next((n for n in getattr(info, "setpoints", None) or () if n in ranges and len(ranges[n]) < 4), None)
        if name is not None:
            up = [q["up"] for q in scans]
            ranges[name] = (scans[0]["lo"], scans[-1]["hi"], [scans[0]["lo"], scans[-1]["hi"]][::1 if up[0] else -1] if len(set(up)) == 1 else None)
            info.ranges = ranges
        for key, how in (("n_points", sum), ("duration_s", sum), ("start", min)):
            got = [getattr(i, key) for i in infos if getattr(i, key, None)]
            if got:
                setattr(info, key, how(got))
        self.__dict__.update(_it=head, parts=its, scans=scans, seams=list(seams), run_id=ids, info=info, label=_label(head.label, head.run_id, ids))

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
    return re.sub(rf"(?<!\d){int(old)}(?!\d)", str(ids), str(text), count=1)


def _look(items):
    """→ (要接的 [[scan…]…], 每一串的接縫, 對不上的 [(scan, scan, 接縫)…], 使用者說不要接的 [(scan, scan)…])。"""
    from . import sides as SD
    scans = [q for q in (_scan(it) for it in _maybe(items)) if q]
    pairs = sorted(((a["up"] != b["up"], abs(int(a["it"].run_id) - int(b["it"].run_id)), i, j) for i, a in enumerate(scans) for j, b in enumerate(scans)
                    if i != j and next_to(a, b) and alike(a, b)), key=lambda q: q[:4])
    after, before, marks, off, told = {}, {}, {}, [], []
    for _turn, _far, i, j in pairs:
        if i in after or j in before:
            continue
        if any(SD.FIX["join"].get(int(scans[k]["it"].run_id)) == "apart" for k in (i, j)):
            told.append((scans[i], scans[j]))
            continue
        s = seam(scans[i], scans[j])
        if s["ok"]:
            after[i], before[j], marks[i] = j, i, s
        else:
            off.append((i, j, s))
    chains, seams = [], []
    for i in after:
        if i not in before:
            chain = [i]
            while chain[-1] in after:
                chain.append(after[chain[-1]])
            if _stack([scans[k] for k in chain]) is not None:
                chains.append([scans[k] for k in chain])
                seams.append([marks[k] for k in chain[:-1]])
    return chains, seams, [(scans[i], scans[j], s) for i, j, s in off if i not in after and j not in before], told


def together(items):
    """→ (接起來之後的, 幾行說明)。沒有可以接的（絕大多數）→ 原本那一串、[]。"""
    if len(items) < 2 or not _maybe(items):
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
    if len(items) < 2 or not _maybe(items):
        return items[:1]
    got = together(items)[0][0]
    return [it for it in items if any(it is q for q in members(got))]


def gate(func):
    """每一個 2D 功能最外面那一層：接起來的當成一筆給它，接了哪幾筆寫在結果最前面。"""
    @functools.wraps(func)
    def run(fig, items, p):
        use, said = together(items)
        try:
            res = func(fig, use, p)
        except ValueError as e:                                              # 沒有接起來才畫不出來的：說為什麼沒有接
            if not said:
                raise
            raise ValueError("\n".join([str(e), *said])) from e
        if said:
            from .limits import tell
            tell(res, said)
            _buttons(res, use, items)
        return res
    return run


def gate_fn(fn, every=False):
    """背景計算、每一筆的預設值也要用接起來的那一份。every：結果是 {run: 值} 的，接在一起的每一筆都要有。"""
    @functools.wraps(fn)
    def run(items, *a, **k):
        use = together(items)[0]
        out = fn(use, *a, **k)
        if every and isinstance(out, dict):
            for it in use:
                if it.run_id in out:
                    for r in ids_of(it):
                        out.setdefault(r, out[it.run_id])
        return out
    return run


def _buttons(res, use, items):
    """接了的：可以不要接；自己說不要接的：可以接回來。"""
    from . import sides as SD
    from .registry import Result
    if not isinstance(res, Result):
        return
    on, off = sorted({r for it in use for r in ids_of(it) if len(ids_of(it)) > 1}), sorted(int(it.run_id) for it in items if SD.FIX["join"].get(int(it.run_id)) == "apart")

    def go(ids, value):
        def do(app):
            from ..gui import side_ui
            side_ui.change(app, "join", ids, value)
        return do
    res.actions = list(res.actions or []) + [(t, go(ids, v)) for t, ids, v in (("不要接成一張", on, "apart"), ("接成一張", off, None)) if ids]


def words(chains, seams, off, told):
    """接了哪幾筆、接縫差多少；沒有接的為什麼 → 幾行。"""
    from .brief import brief
    from .limits import amount
    from .measurement import si_scale
    out = []

    def show(parts):
        s = parts[0]["m"].slow
        k, u = si_scale(np.array([parts[0]["lo"], parts[-1]["hi"]]), s.unit, name=s.name)
        return (lambda x: f"{float(f'{x / k:.3g}'):g}".replace("-", "−")), u, "磁場" if s.unit == "T" else "閘極電壓" if s.unit == "V" else "慢軸"

    def size(w):
        if not np.isfinite(w["off"]):
            return "看不出差多少" if w["ok"] else "量到的東西不一樣"
        if abs(w["off"]) <= 2.0 * w["err"]:
            return f"的 {w['name']} 一樣（± {amount(2.0 * w['err'], w['unit'], 2)}）"
        return f"的 {w['name']} 差 {amount(abs(w['off']), w['unit'], 2)}（{100 * w['part']:.2g} %）"
    name = lambda parts: "&".join(str(int(q["it"].run_id)) for q in sorted(parts, key=lambda q: int(q["it"].run_id)))      # noqa: E731
    loose = [w for marks in seams for w in marks if w["lap"] < 3]
    note = "。沒有重疊的磁場，中間狀態有沒有變只能這樣看" if loose else ""
    if 0 < len(chains) <= 3:
        for parts, marks in zip(chains, seams):
            n, u, what = show(parts)
            out.append(f"run {name(parts)}：{what}一段接一段（{n(parts[0]['lo'])} ~ {n(parts[-1]['hi'])} {u}），接成一張看。接縫 "
                       + "、".join(f"{n(w['at'])} {u} 兩邊{size(w)}" for w in marks))
        out[-1] += note
    elif chains:
        worst = max((w for marks in seams for w in marks if np.isfinite(w["part"])), key=lambda w: w["part"], default=None)
        out.append(f"{len(chains)} 張是分成好幾筆量、接起來看的（run " + "、".join(name(c) for c in chains[:4]) + (" …" if len(chains) > 4 else "") + "）"
                   + (f"，接縫兩邊{size(worst).replace(' 差 ', ' 最多差 ')}" if worst else "") + note)
    for a, b, w in off[:3]:
        n, u, what = show([a, b])
        out.append(brief(f"⚠ run {int(a['it'].run_id)}、{int(b['it'].run_id)} 沒有接成一張：接縫 {n(w['at'])} {u} 兩邊{size(w)}，中間狀態可能變了（重新降溫、{what}走過別的地方）",
                         f"run {int(a['it'].run_id)}、{int(b['it'].run_id)} 的接縫對不上"))
    if len(off) > 3:
        out.append(f"　還有 {len(off) - 3} 組的接縫也對不上，沒有接")
    if told:
        out.append("你選了不要接成一張的：" + "、".join(f"run {int(a['it'].run_id)}、{int(b['it'].run_id)}" for a, b in told[:4]) + (" …" if len(told) > 4 else ""))
    return out
