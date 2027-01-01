"""一條 IV 上每一個「一下子跳上去」的地方，和它們怎麼隨磁場走（v2.224.0，使用者 2027-01-01「有數個peak都要能判斷」）。

Ic 上面常常還有別的跳：別的接面、電極（bulk）、接點那一段先後失去超導，dV/dI 上就是第二個、第三個 peak。Ic 是哪一個由 `smallstep`、
`ic_trace` 決定；這裡只把每一跳都找出來，不挑。

一跳 = 這一格的斜率比前面、後面各一小段都高一倍以上，而且跳上去之後沒有掉回來（不是跳點）。一路彎上去、慢慢隆起的寬峰不算。
每個磁場自己找，再看旁邊的磁場有沒有：只有自己有的不算。

電流點不一樣密的（只細量 Ic 附近）要用真的量到的點：補的那些點把一跳攤成一整段斜坡，就看不出來了（`rows`）。

只用 numpy。
"""
from __future__ import annotations

import numpy as np

MOST = 6                  # 一條最多找幾個
NEAR = 0.06               # 隔壁磁場差這麼多以內 = 同一個 peak
LAST = 5                  # 至少幾個磁場看得到才算


def of_line(i, v, slope=False, least=0.01):
    """一條 0 → ±I 的 IV → [(在多少 |電流|, 跳多高, 那一格多寬)…]，由小到大。slope：v 本來就是 dV/dI。least：最小是整條的幾成。"""
    i, v = np.abs(np.asarray(i, float)), np.asarray(v, float)
    on = np.isfinite(i) & np.isfinite(v)
    i, v = i[on], v[on]
    if len(i) < 12:
        return []
    di = np.maximum(np.diff(i), 1e-300)
    if slope:
        d = 0.5 * (v[1:] + v[:-1]) * di
        v = np.r_[0.0, np.cumsum(d)]
    v = (v - np.median(v[:3])) * (1 if np.median(v[-3:]) >= np.median(v[:3]) else -1)
    d = np.diff(v)
    few = np.abs(np.diff(v[:max(len(v) // 6, 10)]))
    noise, top, s, found = 2.8 * float(np.quantile(few, 0.2)), float(np.ptp(v)), d / di, []
    for k in np.flatnonzero(d > max(12 * noise, least * top)):
        near = [float(np.median(q)) for q in (s[max(k - 5, 0):max(k - 1, 1)], s[k + 2:k + 6]) if len(q)]      # 緊接著的那一格可能也在跳：不拿來比
        base = max(near + [0.0])
        jump = float(d[k] - base * di[k])
        if s[k] <= 2 * base or jump <= max(12 * noise, least * top):
            continue
        if np.median(v[k + 1:k + 4]) - np.median(v[max(k - 2, 0):k + 1]) < 0.5 * jump:      # 馬上掉回來：跳點
            continue
        found.append((jump, float(0.5 * (i[k] + i[k + 1])), float(di[k])))
    out = []
    for jump, x, w in sorted(found, reverse=True):
        if all(abs(x - y[0]) > max(0.05 * y[0], 1.5 * w) for y in out):                      # 靠在一起的是同一個
            out.append((x, jump, w))
    return sorted(out[:MOST])


def rows(m):
    """一張 2D → {+1: [(第幾條, |電流|, 值)…], -1: …}：真的量到的點，由 0 往外排。"""
    from .evenout import plain
    made = np.asarray(m.even["at"], bool) if getattr(m, "even", None) else None
    m = plain(m)
    F, Z = np.asarray(m.fast.values, float), np.asarray(m.z.values, float)
    out = {1: [], -1: []}
    for j in range(len(F)):
        on = np.isfinite(F[j]) & np.isfinite(Z[j])
        if made is not None and made.shape == F.shape:
            on &= ~made[j]
        for side in (1, -1):
            k = np.flatnonzero(on & (side * F[j] >= 0))
            if len(k) >= 12 and np.ptp(F[j][k]) > 0:
                k = k[np.argsort(np.abs(F[j][k]), kind="stable")]
                out[side].append((j, np.abs(F[j][k]), Z[j][k]))
    return out


def tracks(B, found):
    """每個磁場找到的 [(電流, 高, 寬)…] → 一個 peak 一條：[dict(at=電流（看不到的磁場 NaN）, jump, wide)…]，由小到大。B：每一條的磁場。"""
    n, order, alive, done = len(B), np.argsort(B, kind="stable"), [], []
    for step, j in enumerate(order):
        left = list(found[j])
        for t in sorted(alive, key=lambda t: t["seen"], reverse=True):
            if not left:
                break
            q = min(left, key=lambda q: abs(q[0] - t["last"]))       # noqa: B023
            if abs(q[0] - t["last"]) <= max(NEAR * t["last"], 1.5 * max(q[2], t["w"])):
                left.remove(q)
                t.update(last=q[0], w=q[2], seen=t["seen"] + 1, step=step)
                t["got"][j] = q
        for q in left:
            alive.append(dict(last=q[0], w=q[2], seen=1, step=step, first=step, got={j: q}))
        gone = [t for t in alive if step - t["step"] > 3]
        done += gone
        alive = [t for t in alive if step - t["step"] <= 3]
    out = []
    for t in done + alive:
        if t["seen"] < min(LAST, max(n // 2, 3)) or t["seen"] < 0.5 * (t["step"] - t["first"] + 1):
            continue
        q = np.full((3, n), np.nan)
        for j, w in t["got"].items():
            q[:, j] = w
        out.append(dict(at=q[0], jump=q[1], wide=q[2]))
    return sorted(out, key=lambda t: float(np.nanmedian(t["at"])))


def of_map(m, slope=False):
    """一張 2D → {+1: 一個 peak 一條的清單, -1: …}（`tracks`；電流是大小，第幾條照圖的順序）。"""
    with np.errstate(all="ignore"):
        B = np.nanmedian(np.asarray(m.slow.values, float), axis=1)
    out = {}
    for side, got in rows(m).items():
        if not got:
            continue
        found = [[] for _ in B]
        for j, i, v in got:
            found[j] = of_line(i, v, slope)
        out[side] = tracks(B, found)
    return out
