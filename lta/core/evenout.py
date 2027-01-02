"""每個磁場（閘極）量的電流點不一樣多的 2D（v2.218.0）。

只細量 Ic 附近、量到有電壓就停、第一條比較密…：每一條的點數不一樣。以前照第一條的點數一刀一刀切，後面整張錯位、不同磁場混在一起，一個字都沒有提。
現在一條一條分開，換到同一組電流：量到的點照舊，中間沒量的用直線補，兩頭沒量到的留空。每一條都一樣多的（一般的圖）完全不動。

找 Ic 的時候，補的那些點另外加上和量到的一樣大的雜訊（`Grained`）：直線補的那一段特別平，細量的地方一開始就是「忽然有雜訊」，會被當成先跳的
那一小步（編的 10 張：九成以上的磁場都錯；加了之後和整張細量的一樣，差 0.15 μA）。只有計算用，圖上畫的、存檔的都是直線補的那一份（`plain`）。

只用 numpy。
"""
from __future__ import annotations

from dataclasses import replace

import numpy as np

LEAST = 8                 # 一條至少幾點，才看得出是一條一條量的
FEW = 4                   # 比 LEAST 少的：要每一條都一路往同一邊、慢軸每個值只出現一次才算（v2.222.0：方波找電流那一筆，兩邊都有電阻就停，一條常常只有五、六點）
MOST = 4001               # 換成同一組電流之後，一條最多幾點


def lines(slow, fast):
    """慢軸換一個值 = 新的一條 → [(從, 到)…]。一條一條都一樣多、也是同一組電流（最後一條可以還沒量完；同一個磁場重複掃幾次的也算）、
    或本來就不是一條一條的 → None（照以前的）。"""
    slow, fast = np.asarray(slow, float), np.asarray(fast, float)
    n = len(slow)
    if n < 3 * FEW:
        return None
    cut = np.flatnonzero((slow[1:] != slow[:-1]) & ~(np.isnan(slow[1:]) & np.isnan(slow[:-1]))) + 1
    ends = np.concatenate([[0], cut, [n]])
    k = np.diff(ends)
    if len(k) < 3 or np.median(k) < FEW:
        return None
    if np.median(k) < LEAST:
        ways = {float(w) for a, b in zip(ends[:-1], ends[1:]) for w in np.unique(np.sign(np.diff(fast[a:b])))}
        if len(ways) != 1 or 0.0 in ways or len(np.unique(slow[ends[:-1]])) != len(k):
            return None
    first = int(k[0])

    def again(a, m):
        """同樣的電流重複掃了 m 次（一來一回的也算）。"""
        q = fast[a:a + m * first].reshape(m, first)
        with np.errstate(all="ignore"):
            off = np.fmin(np.max(np.abs(q - q[0]), axis=1), np.max(np.abs(q - q[0][::-1]), axis=1))
            return bool(np.nanmax(off) <= 0.02 * np.nanmax(np.abs(q[0] - q[0][0])))
    if all(m == first or m % first == 0 and again(a, m // first) for a, m in zip(ends[:-2], k[:-1])) and (k[-1] <= first or k[-1] % first == 0 and again(ends[-2], k[-1] // first)):
        if _one_grid(fast[:n // first * first].reshape(-1, first)):
            return None
        ends = np.arange(0, n // first * first + 1, first)          # 一樣多，可是每一條是不同的電流（細量的那一段跟著 Ic 走，剛好點數一樣）
    return [(int(a), int(b)) for a, b in zip(ends[:-1], ends[1:])]


def _one_grid(F):
    """每一條是不是同一組電流（反過來掃的也算）。讀回來的電流差一點點、少數幾條怪怪的不算；一成以上的條差超過兩格 → 不是。"""
    ref = F[0]
    d = np.abs(np.diff(ref))
    d = d[d > 0]
    if len(F) < 3 or not len(d):
        return True
    with np.errstate(all="ignore"):
        off = np.fmin(np.max(np.abs(F - ref), axis=1), np.max(np.abs(F - ref[::-1]), axis=1))
    return not (off > 2 * np.median(d)).mean() >= 0.1


def shape(slow, fast):
    """清單用：每一條不一樣多 → (換到同一組電流之後一條幾點, 幾條)；一般的圖 → None。"""
    n = min(len(slow), len(fast))
    cut = lines(slow[:n], fast[:n])
    if cut is None:
        return None
    parts = [np.asarray(fast[a:b], float) for a, b in cut]
    step, wide = _step(parts), float(np.nanmax(fast) - np.nanmin(fast))
    return (min(int(round(wide / step)) + 1, MOST), len(cut)) if step > 0 else None


def _step(parts):
    """量得最密的地方一格多少（每一條最小的一成間距，再取中間的那一條）。"""
    got = []
    for f in parts:
        d = np.abs(np.diff(f))
        d = d[d > 1e-9 * max(float(np.nanmax(np.abs(f))), 1e-300)]
        if len(d):
            got.append(float(np.percentile(d, 10)))
    return float(np.median(got)) if got else 0.0


def _lone(u, v):
    """單獨跳開的一點（左右兩點都在原來的地方）：它自己照樣留著，補旁邊的時候不用它——粗量的地方一個跳點會被拉成一整段斜坡。"""
    on = np.zeros(len(v), bool)
    if len(v) >= 5:
        off = np.abs(v[1:-1] - v[:-2] - (v[2:] - v[:-2]) * (u[1:-1] - u[:-2]) / (u[2:] - u[:-2]))
        s = 8 * 1.2 * np.median(off)
        on[1:-1] = off > s + 3 * np.abs(v[2:] - v[:-2])
        on[0] = abs(v[0] - v[1]) > s + 3 * max(abs(v[1] - v[2]), abs(v[1] - v[3]))      # 頭一點：後面三點都在同一個地方
    return on


def _onto(g, f, z, step):
    """一條 → 同一組電流 g（由小到大）：(值, 哪幾格是補的)。同一個電流量了好幾次的先平均。"""
    ok = np.isfinite(f) & np.isfinite(z)
    if ok.sum() < 2:
        return np.full(len(g), np.nan), np.zeros(len(g), bool)
    u, at = np.unique(f[ok], return_inverse=True)
    at = np.ravel(at)
    v = np.bincount(at, weights=z[ok]) / np.bincount(at)
    odd = _lone(u, v)
    out = np.interp(g, u[~odd], v[~odd])
    out[np.abs(g[:, None] - u[odd]).argmin(axis=0)] = v[odd]
    out[(g < u[0] - 0.5 * step) | (g > u[-1] + 0.5 * step)] = np.nan
    i = np.clip(np.searchsorted(u, g), 1, len(u) - 1)
    near = np.minimum(np.abs(g - u[i - 1]), np.abs(g - u[i]))
    return out, np.isfinite(out) & (near > 0.6 * step)


def even(slow, fast, z):
    """→ (慢軸, 快軸, 量測值) 都是 (幾條 × 幾點)、說明；每一條一樣多 → None。
    說明：n 幾條、few／many 最少和最多幾點、filled 補了幾成、step 一格多少。"""
    total = min(len(slow), len(fast), len(z))
    slow, fast, z = (np.asarray(a[:total], float) for a in (slow, fast, z))
    cut = lines(slow, fast)
    if cut is None:
        return None
    from .legs import pieces
    wide = [float(np.nanmax(fast[a:b]) - np.nanmin(fast[a:b])) if np.isfinite(fast[a:b]).any() else 0.0 for a, b in cut]
    if len(cut) > 3 and wide[-1] < 0.9 * min(wide[:-1]):             # 最後一條還在量：和一般的圖一樣，量完再算進來
        cut = cut[:-1]
    rows = []
    for a, b in cut:
        f = fast[a:b]
        got = pieces(f) if b - a >= 2 else []
        rows.append([(a + i, a + j + 1, w) for i, j, w in got])
    count = [len(r) for r in rows if r]
    if not count:
        return None
    n = int(np.bincount(count).argmax())                             # 一條分成幾段：單程 1、來回 2…；照最多條的那一種
    S, F, Z, filled = [], [], [], []
    grids = []
    for j in range(n):
        have = [fast[r[j][0]:r[j][1]] for r in rows if len(r) > j]
        step = _step(have)
        lo, hi = min(float(np.nanmin(f)) for f in have), max(float(np.nanmax(f)) for f in have)
        if not step > 0 or not hi > lo:
            return None
        m = min(int(round((hi - lo) / step)) + 1, MOST)
        way = np.sign(sum(r[j][2] for r in rows if len(r) > j)) or 1
        grids.append((np.linspace(lo, hi, m), (hi - lo) / (m - 1), int(way)))
    for (a, _b), r in zip(cut, rows):
        f_, z_, p_ = [], [], []
        for j, (g, step, way) in enumerate(grids):
            mine = r[j][2] if len(r) > j else way
            if len(r) > j and (mine == way or n == 1):               # 蛇形掃（一條往上、一條往下）照原本的方向放，後面 unfold 再翻
                v, p = _onto(g, fast[r[j][0]:r[j][1]], z[r[j][0]:r[j][1]], step)
            else:
                v, p, mine = np.full(len(g), np.nan), np.zeros(len(g), bool), way
            o = slice(None, None, 1 if mine > 0 else -1)
            f_.append(g[o])
            z_.append(v[o])
            p_.append(p[o])
        F.append(np.concatenate(f_))
        Z.append(np.concatenate(z_))
        filled.append(np.concatenate(p_))
        S.append(np.full(len(F[-1]), slow[a]))
    S, F, Z, filled = np.array(S), np.array(F), np.array(Z), np.array(filled)
    k = np.array([b - a for a, b in cut[:-1]] or [b - a for a, b in cut])
    seen = np.isfinite(Z)
    return S, F, Z, dict(n=len(cut), few=int(k.min()), many=int(k.max()), filled=float(filled.sum() / max(seen.sum(), 1)), step=float(grids[0][1]), at=filled)


def noise(Z, at):
    """量到的點的雜訊多大：連在一起的三點看彎多少（斜率、跳上去的那一下不算進去）。"""
    Z, on = np.asarray(Z, float), ~np.asarray(at, bool)
    k = on[:, 2:] & on[:, 1:-1] & on[:, :-2]
    d = (Z[:, 2:] - 2 * Z[:, 1:-1] + Z[:, :-2])[k]
    d = d[np.isfinite(d)]
    return 1.4826 * float(np.median(np.abs(d - np.median(d)))) / np.sqrt(6) if len(d) >= 30 else 0.0


def grain(m):
    """找 Ic 用的那一份：補的那些點加上雜訊。每次都一樣（同一個種子），重畫、換功能不會變。"""
    e = getattr(m, "even", None)
    if not e or "plain" in e or np.shape(e["at"]) != np.shape(m.z.values):
        return m
    Z, at = np.asarray(m.z.values, float), np.asarray(e["at"], bool)
    if "noisy" in e:                                                         # 好幾趟合起來的（core/meanof）：每一趟先加好再平均
        return replace(m, z=replace(m.z, values=np.array(e["noisy"])), even={**{k: v for k, v in e.items() if k != "noisy"}, "plain": Z})
    s = noise(Z, at)
    if not s > 0:
        return m
    out = np.array(Z)
    out[at] += np.random.default_rng(7).normal(0, s, int(at.sum()))
    return replace(m, z=replace(m.z, values=out), even={**e, "plain": Z})


def plain(m):
    """畫圖用的那一份：沒有加雜訊的。"""
    e = getattr(m, "even", None)
    return replace(m, z=replace(m.z, values=e["plain"])) if e and "plain" in e else m


def shown(v):
    """畫圖用的 View（`load_view` 的）：沒有加雜訊的。"""
    q = plain(v.m)
    return v if q is v.m else replace(v, m=q, Z=np.asarray(q.z.values, float) / v.z_scale)


class Grained:
    """每個磁場的電流點不一樣多的那一筆，找 Ic 的時候用；其他的都照原本那一筆。"""

    def __init__(self, it):
        self.__dict__.update(_it=it, _made={})

    def __getattr__(self, name):
        if name.startswith("__") or name == "_it":
            raise AttributeError(name)
        return getattr(self._it, name)

    @property
    def proc_key(self):
        return f"{getattr(self._it, 'proc_key', '')}#grain"

    def sharp(self):
        f = getattr(self._it, "sharp", None)
        q = f() if callable(f) else self._it
        return self if q is self._it else Grained(q)

    def map2d(self, *a, **k):
        m, key = self._it.map2d(*a, **k), (a, tuple(sorted(k.items())))
        hit = self._made.get(key)                                    # 一頁裡會叫很多次：雜訊只算一次
        if hit is None or hit[0].shape != np.shape(m.z.values):
            got = grain(m)
            if got is m:
                return m
            hit = self._made[key] = (got.z.values, got.even)
        return replace(m, z=replace(m.z, values=hit[0].copy()), even=hit[1])


def of(it):
    """這一筆的說明（even）；一般的圖、1D → None。"""
    if not getattr(getattr(it, "info", None), "is_2d", False):
        return None
    try:
        return getattr(it.map2d(), "even", None)
    except (ValueError, KeyError, AttributeError, IndexError, TypeError, NotImplementedError):
        return None


def grained(it):
    return it if isinstance(it, Grained) or not of(it) else Grained(it)


def words(items):
    """→ 幾行（一般的圖 → []）。"""
    from .limits import amount
    same = {}
    for it in items:
        e = of(it)
        if e:
            m = it.map2d()
            same.setdefault(("磁場" if m.slow.unit == "T" else "閘極電壓" if m.slow.unit == "V" else "慢軸", amount(e["step"], m.fast.unit)), []).append((str(it.run_id), e))
    out = []
    for (what, step), got in same.items():
        ids, few, many = list(dict.fromkeys(r for r, _e in got)), min(e["few"] for _r, e in got), max(e["many"] for _r, e in got)
        fill = sorted(100 * e["filled"] for _r, e in got)
        say = f"{fill[0]:.0f} ~ {fill[-1]:.0f}" if round(fill[0]) != round(fill[-1]) else f"{fill[-1]:.0f}"
        out.append(f"run {'、'.join(ids[:8])}{' …' if len(ids) > 8 else ''}：每個{what}量的電流點不一樣（一條 {few}{f' ~ {many}' if many != few else ''} 點），換到同一組電流來看（{step} 一格）"
                   + (f"；中間沒量的 {say} % 用直線補" if fill[-1] > 0.5 else ""))
    return out
