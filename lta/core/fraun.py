"""Ic(B) 的 |sinc| 擬合：先把可能的週期都掃過一遍，再說得出這個 ΔB 能不能信（v2.178.0）。

起因：以前從「最大值往兩邊走到第一個谷」當起點直接擬合，會卡在錯的週期——編的資料真正是 4 mT，
描到 25／41 個磁場時算出 6.7 mT、描到 21 個時算出 10.1 mT，都沒有提醒；連沒有缺點的也有 17 % 會錯。
  search  每個 ΔB 都試（振幅直接解、B₀ 掃 17 × 2 個），挑最好的幾個再細修 → [(平方差, ΔB, B₀, 振幅)]
  valleys 圖案裡真的看得到的第一個谷離峰多遠：看得到谷的時候，第一個零點就要在那附近（電流集中在兩邊時，
          一條很寬、幾乎平的曲線平方差反而比較小，不能只比平方差）
  why     這個 ΔB 為什麼不能信（空白 = 可以）
只用 numpy；一條約 5 ms。
"""
from __future__ import annotations

import numpy as np

MOST = 160               # 粗掃最多用幾點
STEPS = 64               # 粗掃幾個 ΔB
SAME = 0.12              # 兩個 ΔB 的 ln 差不到這個 = 同一個


def _sinc(u):
    return np.abs(np.sinc(u))


def _polish(B, y, a, b0, d, lo, hi):
    """Gauss–Newton（有阻尼）：|sinc| 的三個參數 → (平方差, ΔB, B₀, 振幅)。"""
    q, lam = np.array([a, b0, d], float), 1e-3
    f = lambda p: p[0] * _sinc((B - p[1]) / p[2])            # noqa: E731
    r = y - f(q)
    best = float(r @ r)
    for _ in range(25):
        u = (B - q[1]) / q[2]
        s = np.sinc(u)
        with np.errstate(divide="ignore", invalid="ignore"):
            ds = np.where(np.abs(u) > 1e-6, (np.cos(np.pi * u) - s) / u, 0.0) * np.sign(s)
        J = np.stack([np.abs(s), -q[0] * ds / q[2], -q[0] * ds * u / q[2]], axis=1)
        H, g, step = J.T @ J, J.T @ r, None
        for _k in range(6):
            try:
                step = np.linalg.solve(H + lam * np.diag(np.diag(H) + 1e-12), g)
            except np.linalg.LinAlgError:
                return best, float(q[2]), float(q[1]), float(q[0])
            new = q + step
            new = np.array([min(max(new[0], 0.0), 3.0), min(max(new[1], B.min()), B.max()), min(max(new[2], lo), hi)])
            rn = y - f(new)
            val = float(rn @ rn)
            if val < best:
                break
            lam *= 10
        else:
            break
        done = best - val < 1e-9 * max(best, 1e-300)
        q, r, best, lam = new, rn, val, lam / 10
        if done:
            break
    return best, float(q[2]), float(q[1]), float(q[0])


def valleys(B, y):
    """峰的兩邊各看：一路往外，掉下來之後有沒有再升起來 → [第一個谷離峰多遠（看得到的那幾邊）]。"""
    o = np.argsort(B)
    B, y = B[o], y[o] / np.max(y)
    k, out = int(np.argmax(y)), []
    noise = 1.4826 * float(np.median(np.abs(np.diff(y, 2)))) / np.sqrt(6) if len(y) > 5 else 0.0
    for z, b in ((y[k:], B[k:] - B[k]), (y[:k + 1][::-1], B[k] - B[:k + 1][::-1])):
        if len(z) < 4:
            continue
        s = z.copy()
        s[1:-1] = np.median(np.stack([z[:-2], z[1:-1], z[2:]]), axis=0)
        low = np.minimum.accumulate(s)
        up = np.flatnonzero((s - low > min(max(0.1, 4 * noise), 0.13)) & (low < 0.75))
        if len(up):
            out.append(float(b[int(np.argmin(s[:up[0] + 1]))]))
    return out


def search(B, Ic):
    """→ [(平方差（Ic 除以最大值之後）, ΔB, B₀, 振幅)]，最合理的在最前面。"""
    B, Ic = np.asarray(B, float), np.asarray(Ic, float)
    y = Ic / np.max(Ic)
    o = np.argsort(B)
    b, z = B[o], y[o]
    if len(b) > MOST:
        k = np.linspace(0, len(b) - 1, MOST).round().astype(int)
        b, z = b[k], z[k]
    span = float(b[-1] - b[0])
    if not span > 0:
        return []
    lo, hi = max(1.5 * float(np.median(np.diff(b))), span / 60), 2 * span
    d = np.geomspace(lo, hi, STEPS)
    w = np.clip(z, 0, None) ** 2
    t = np.linspace(-1.2, 1.2, 17)
    c = np.clip(np.stack([np.r_[b[int(np.argmax(z))] + t * q, float((w * b).sum() / w.sum()) + t * q] for q in d]), b[0], b[-1])
    s = _sinc((b[None, None, :] - c[:, :, None]) / d[:, None, None])
    a = (s @ z) / np.maximum((s * s).sum(-1), 1e-300)
    r = np.maximum((z * z).sum() - a * (s @ z), 0.0)         # 振幅是最小平方解：平方差 = Σz² − a·Σsz
    j = np.argmin(r, axis=1)
    i = np.arange(STEPS)
    r, a, c = r[i, j], a[i, j], c[i, j]
    dip = [q for q in range(STEPS) if r[q] <= r[max(q - 1, 0)] and r[q] <= r[min(q + 1, STEPS - 1)]]
    seen = valleys(B, y)
    starts = [(a[q], c[q], d[q]) for q in sorted(dip, key=lambda q: r[q])[:4]]
    if seen:
        near = np.flatnonzero((d > 0.6 * min(seen)) & (d < 1.6 * max(seen)))
        if len(near):
            q = int(near[int(np.argmin(r[near]))])
            starts.append((a[q], c[q], d[q]))
    got = []
    for a_, c_, d_ in starts:
        q = _polish(B, y, min(max(a_, 0.05), 2.9), c_, d_, span / 200, hi)
        if not any(abs(np.log(q[1] / g[1])) < 0.02 for g in got):
            got.append(q)
    got.sort()
    if seen:                                                 # 看得到谷：第一個零點就在那附近的排前面
        ok = [q for q in got if 0.5 * min(seen) <= q[1] <= 1.7 * max(seen)]
        got = ok + [q for q in got if q not in ok]
    return got


def why(B, Ic, found):
    """search 的結果能不能信 → 一句原因；可以信 = 空白。B、Ic：真的拿來擬合的點。"""
    if not found:
        return ""
    B, Ic = np.asarray(B, float), np.asarray(Ic, float)
    r, d, b0, _a = found[0]
    n, view = len(B), {}
    for sg in (1, -1):
        u = (B - b0) * sg / d
        view[sg] = (int(((u > 0) & (u < 1)).sum()), int((np.abs(u - 1) <= 0.4).sum()), int((u > 1).sum()), int(((u > 1) & (u < 2)).sum()))
    blind = [sg for sg, (peak, dip, out, _lobe) in view.items() if peak < 2 and not (dip and out)]
    if blind:
        return f"只看得到中央峰的一邊（{'負' if blind[0] > 0 else '正'}磁場那邊），B₀ 和 ΔB 分不開"
    if not any((dip >= 2 and out >= 2) or lobe >= 3 for _peak, dip, out, lobe in view.values()):
        return "第一個谷（Ic 降到最低的地方）沒有描到，ΔB 是照中央峰的形狀推的"
    y = Ic / np.max(Ic)
    far = np.abs(B - b0) > 1.2 * d
    if far.sum() >= 6 and np.ptp(B[far & (B > b0)] if (B[far] > b0).sum() >= (B[far] < b0).sum() else B[far & (B < b0)]) > 0.8 * d:
        lobe = np.sort(y[far])
        if lobe[int(0.95 * (len(lobe) - 1))] - lobe[int(0.05 * len(lobe))] < 0.07:      # 標準的圖案旁邊第一個峰有中間的 22 %
            return "中央峰旁邊是平的、看不到第二個峰：這個圖案不是標準的 Fraunhofer，ΔB 只反映中央峰有多寬"
    seen = valleys(B, Ic)
    fits = lambda q: bool(seen) and 0.6 * min(seen) <= q <= 1.5 * max(seen)      # noqa: E731    第一個零點就在看得到的谷那裡
    for q in found[1:]:
        if abs(np.log(q[1] / d)) > SAME and q[0] - r < (20 if not fits(d) else 9 if fits(q[1]) else 4) * max(r, 1e-12) / max(n - 3, 1):
            return f"另一個週期也差不多說得通（{q[1]:.3g} 和 {d:.3g}）"
    o, move = np.argsort(B), [0.0]                           # 每次拿掉一段磁場（六分之一）再擬合：ΔB 會跟著跑 = 靠某幾點撐著
    b, z = B[o], y[o]
    for k in range(6):
        keep = np.ones(n, bool)
        keep[k * n // 6:(k + 1) * n // 6] = False
        move.append(_polish(b[keep], z[keep], _a, b0, d, 0.2 * d, 5 * d)[1] / d)
    if max(abs(np.log(q)) for q in move[1:]) > 0.05:
        return f"拿掉其中一段磁場，ΔB 就會在 {min(move[1:]) * d:.3g} ～ {max(move[1:]) * d:.3g} 之間變"
    return ""
