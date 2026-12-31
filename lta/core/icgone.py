"""某個溫度找不到轉折：是真的已經沒有了（Ic = 0），還是雜訊太大看不到（v2.179.0，使用者 2026-12-28）。

以前更高溫找不到的一律當作 Ic = 0。隨機試的時候，大約十條 Ic(T) 就有一條被這樣補了假的 0，Tc 的上限跟著被壓低。
做法：低溫看得到的時候，轉折長什麼樣子（電壓比「沒有轉折」多出來多少）是量得到的，而且大小跟著 Ic 縮放。
把這個形狀放到要判斷的那個溫度，問「這條曲線裡有幾成的這種轉折」：
  · 有 0 成、誤差又小 → 真的沒有，可以補 0
  · 誤差大到「有一整個」也說得通 → 看不出來，留空
每一個可能的位置（從上一次看到的地方一路往 0）都要問過；只剩很靠近 0 的地方分不出來也沒有關係（Ic 本來就快到 0）。
只用 numpy。
"""
from __future__ import annotations

import numpy as np

FAR = 2.2                # 轉折外面看到幾倍遠
SMALL = 0.1              # Ic 比最大的小到這個比例以下就當作 0
GRID = 4                 # 或小到只剩幾格（再小就看不出來了；但是不能超過最大的 COARSE）
COARSE = 0.2
STEPS = 0.88             # 可能的位置每次往內縮多少


def _side(I, V, sg):
    ok = np.isfinite(I) & np.isfinite(V)
    u, v = sg * I[ok], sg * V[ok]
    m = u >= 0
    o = np.argsort(u[m], kind="stable")
    return u[m][o], v[m][o]


def _noise(v):
    return 1.4826 * float(np.median(np.abs(np.diff(v, 2)))) / np.sqrt(6) if len(v) > 5 else 0.0


def shape(u, v, x, lo=0.0, hi=np.inf):
    """轉折（在 u = x）讓外面的電壓多了多少 → f(z)，z = u ÷ x（1 到 FAR），已經除以 x；點不夠 → None。"""
    a = (u > max(lo * 1.03, 0.25 * x)) & (u < 0.98 * x)
    b = (u > 1.02 * x) & (u < min(hi * 0.97, FAR * x))
    if a.sum() < 4 or b.sum() < 5:
        return None
    p, q = np.polyfit(u[a] / x, v[a], 1), np.polyfit(u[b] / x, v[b], 2 if b.sum() >= 10 else 1)
    end = float(u[b][-1] / x)
    z = np.linspace(1.0, FAR, 25)
    f = (np.polyval(q, z) - np.polyval(p, z)) / x
    f[z > end * 1.02] = np.nan
    return f


def _share(parts):
    """兩邊一起看：曲線在這個位置有幾成的這種轉折 → (幾成, 誤差)；點不夠 → None。parts [(正負號, u, v, x, 形狀, 裡面的線, 外面的線, 雜訊)]。
    沒有轉折時是一條通過原點的直線（兩邊共用斜率、差一個零點偏移）：Ic 很小的時候，看得出來的就是「直線的延長線沒有通過原點」。"""
    rows, z = [], np.linspace(1.0, FAR, 25)
    big = max(p[3] for p in parts)
    for sg, u, v, x, f, lo, hi, noise in parts:
        good = np.isfinite(f)
        if not good.any():
            continue
        m = (u > lo * 1.03) & (u < min(hi * 0.97, float(z[good][-1]) * x))
        t = u[m] / x
        if (t < 1).sum() < 2 or (t > 1).sum() < 3:
            continue
        rows.append((np.full(m.sum(), float(sg)), u[m] / big, np.where(t > 1, np.interp(t, z[good], f[good]), 0.0) * x, v[m], noise))
    n = sum(len(r[0]) for r in rows)
    if n < 8:
        return None
    M = np.column_stack([np.concatenate([r[k] for r in rows]) for k in range(3)])
    y = np.concatenate([r[3] for r in rows])
    size = np.sqrt((M * M).sum(0))
    if not size[2] > 0:
        return None
    Q = M / size
    G = np.linalg.pinv(Q.T @ Q)
    c = G @ (Q.T @ y)
    r = y - Q @ c
    s = max(max(q[4] for q in rows), float(np.sqrt(r @ r / max(n - 3, 1))))
    return float(c[2] / size[2]), float(s * np.sqrt(max(G[2, 2], 0.0)) / size[2])


def really_gone(curves, Ts, tracks, others=(), need=None):
    """每個溫度：這條線找不到的地方，是不是真的沒有了 → 跟 Ts 一樣長的 bool（True = 確定沒有、可以補 0；找得到的溫度是 False）。
    need：給一個空的 dict → {第幾個溫度: 同樣的設定總共要量幾次（平均）才分得出來}，只有看不出來的那幾個；inf = 平均也沒用（點太少）（v2.180.0）。
    curves [(I, V)]、Ts：同樣的順序；tracks {+1／−1: |位置|（和 I 同單位，NaN = 沒找到）}；others：同一筆的其他線 [{+1／−1: |位置|}]。"""
    n = len(Ts)
    Ts = np.asarray(Ts, float)
    out = np.zeros(n, bool)
    seen = np.zeros(n, bool)
    for v in tracks.values():
        seen |= np.isfinite(v)
    if not seen.any():
        return out
    last = float(Ts[seen].max())
    big = max(float(np.nanmax(v)) for v in tracks.values() if np.isfinite(v).any())
    sides = [sg for sg, v in tracks.items() if np.isfinite(v).any()]
    cut = {(k, sg): _side(*(np.asarray(a, float) for a in curves[k]), sg) for k in range(n) for sg in sides}

    def room(k, sg, x):
        """k 這一筆在 x 裡外最近的別條線。"""
        near = [float(o[sg][k]) for o in others if sg in o and np.isfinite(o[sg][k])]
        return max([a for a in near if a < x], default=0.0), min([a for a in near if a > x], default=np.inf)
    forms = {}
    for sg in sides:
        got = []
        for k in sorted(np.flatnonzero(np.isfinite(tracks[sg])), key=lambda q: -Ts[q])[:4]:
            x = float(tracks[sg][k])
            f = shape(*cut[k, sg], x, *room(k, sg, x)) if x > 0 else None
            if f is not None:
                got.append(f)
        if got:
            with np.errstate(all="ignore"):
                import warnings
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    forms[sg] = np.nanmedian(np.array(got), axis=0)
    dx = float(np.median([np.median(np.diff(u)) for u, _v in cut.values() if len(u) > 2] or [0.0]))
    tiny = min(max(SMALL * big, GRID * dx), COARSE * big)    # 小到這裡就不用再分了
    at = {sg: float(tracks[sg][max(np.flatnonzero(np.isfinite(tracks[sg])), key=lambda q: Ts[q])]) for sg in forms}      # 上一次看到的位置
    top = max(at.values(), default=0.0)
    if not top > 0:
        return out
    zero_from, floor = np.inf, max(tiny / top, 1e-3)

    def ask(k, part):
        """k 這一筆在「上一次看到的位置 × part」有幾成的這種轉折。"""
        return _share([(sg, *cut[k, sg], part * at[sg], f, *room(k, sg, part * at[sg]), _noise(cut[k, sg][1])) for sg, f in forms.items()]) if forms else None
    for k in sorted(np.flatnonzero(~seen & (Ts > last)), key=lambda q: Ts[q]):
        if Ts[k] >= zero_from:                               # 比較低溫的已經確定沒有了：更高溫也沒有
            out[k] = True
            continue
        part, limit = 1.0, np.inf
        while True:
            got = ask(k, part)
            if not got or got[0] + 3 * got[1] > 0.5:
                break
            limit = part * top
            if limit <= tiny * 1.0001:
                break
            part = max(part * STEPS, tiny / top)
        if limit <= tiny * 1.0001:
            out[k] = True
            zero_from = Ts[k]
        elif need is not None:                               # 平均 N 次，誤差小 √N 倍；要小到 0.1 才穩（0.5 ÷ 3 是剛剛好，試起來只有三成分得出來；0.1 → 真的沒有了的 87%、還有的 68%）
            got = [ask(k, q) for q in np.geomspace(1.0, floor, 9)]
            need[k] = max((10.0 * max(g[1] for g in got)) ** 2, 2.0) if all(got) else np.inf
    return out
