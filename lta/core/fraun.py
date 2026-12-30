"""Ic(B) 的 |sinc| 擬合：先把可能的週期都掃過一遍，再說得出這個 ΔB 能不能信（v2.178.0）。

起因：以前從「最大值往兩邊走到第一個谷」當起點直接擬合，會卡在錯的週期——編的資料真正是 4 mT，
描到 25／41 個磁場時算出 6.7 mT、描到 21 個時算出 10.1 mT，都沒有提醒；連沒有缺點的也有 17 % 會錯。
  search  每個 ΔB 都試（振幅直接解、B₀ 掃 17 × 2 個），挑最好的幾個再細修 → [(平方差, ΔB, B₀, 振幅)]
  valleys 圖案裡真的看得到的第一個谷離峰多遠：看得到谷的時候，第一個零點就要在那附近（電流集中在兩邊時，
          一條很寬、幾乎平的曲線平方差反而比較小，不能只比平方差）
  why     這個 ΔB 為什麼不能信（空白 = 可以）
  seen    到底有沒有干涉（v2.205.0）：只有一個中央峰的不給 ΔB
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


# ---------------------------------------------------------------- 有沒有干涉（v2.205.0）
"""只有一個中央峰、兩邊一路掉下去的 Ic(B)（三角形、高斯、尖峰……渦旋、塊材、很寬的轉變都長這樣）以前照樣給 ΔB 和有效面積。
seen：掉下去之後有沒有再升起來。四種看法有一種看得到就算：第一個側峰夠高（valleys）、小但是比雜訊大很多的起伏（_ripples）、
|sinc| 比「從峰往兩邊一路往下」合得好很多（_falls，磁場點很稀的時候靠這個）、起伏很小但是很規律（_rhythm）。
門檻用假資料校過：八種沒有干涉的形狀 × 雜訊 0.05～3 % × 有沒有電流格子，說有的 0～2 %。"""


def _ripples(y):
    """從最高的地方往兩邊走，掉下去之後又升起來幾次（起伏要超過雜訊的 6 倍、電流格子的 2.5 倍）。y：照磁場排好、最大值是 1。"""
    sig = 1.4826 * float(np.median(np.abs(np.diff(y, 2)))) / np.sqrt(6)
    lv = np.unique(np.round(y, 7))
    grid = float(np.median(np.diff(lv))) if 1 < len(lv) < 0.6 * len(y) else 0.0
    h = max(6 * sig, 2.5 * grid, 0.012)
    s = y.copy()
    s[1:-1] = np.median(np.stack([y[:-2], y[1:-1], y[2:]]), axis=0)
    k, n = int(np.argmax(s)), 0
    for z in (s[k:], s[:k + 1][::-1]):
        low = top = float(z[0])
        down = True
        for v in z[1:]:
            if down:
                low = min(low, v)
                if v - low > h:
                    n, down, top = n + 1, False, v
            else:
                top = max(top, v)
                if top - v > h:
                    down, low = True, v
    return n


def _down(y):
    """從最高的地方往兩邊「只准往下」的最好的曲線。"""
    k, out = int(np.argmax(y)), np.array(y, float)
    for part in (slice(k, None), slice(k, None, -1)):
        mean, size = [], []
        for v in y[part]:                                    # 相鄰的違反順序就合起來取平均（pool adjacent violators）
            mean.append(float(v))
            size.append(1)
            while len(mean) > 1 and mean[-2] < mean[-1]:
                n = size[-2] + size[-1]
                mean[-2:] = [(mean[-2] * size[-2] + mean[-1] * size[-1]) / n]
                size[-2:] = [n]
        out[part] = np.repeat(mean, size)
    return out


def _falls(y):
    """「只准往下」的曲線和量到的差多少（平方和）。"""
    return float(((y - _down(y)) ** 2).sum())


def _side_lobes(b, y, d, b0):
    """側峰該在的地方有沒有側峰：扣掉「只准往下」的曲線之後，中央峰外面是不是在離中心 1.5、2.5…個 ΔB 高、1、2…個 ΔB 低 → 幾倍誤差（t）。
    磁場點很稀、側峰只有幾 %、混著 3 % 雜訊的時候，一個一個看不出來，全部一起看就很清楚。範圍不夠（兩邊各不到半個側峰）→ 0。"""
    e = y - _down(y)
    q, s = (v.ravel()[:, None] for v in np.meshgrid(np.linspace(0.75, 1.7, 20), (-0.2, -0.1, 0.0, 0.1, 0.2), indexing="ij"))      # ΔB、中心差一點也試
    u = (b[None, :] - b0 - s * d) / (q * d)
    w, on = np.maximum(np.abs(u), 1e-9), np.abs(u) > 0.85
    n, right, left = on.sum(axis=1), np.maximum(u.max(axis=1) - 0.85, 0), np.maximum(-u.min(axis=1) - 0.85, 0)
    ok = (n >= 9) & ((np.minimum(right, left) >= 0.6) | (np.maximum(right, left) >= 1.8))
    if not ok.any():
        return 0.0
    u, w, on, n = u[ok], w[ok], on[ok], n[ok]
    X = np.stack([np.ones_like(w), 1 / w, -np.cos(2 * np.pi * u) / w], axis=-1) * on[..., None]
    A = np.einsum("kij,kil->kjl", X, X) + 1e-12 * np.eye(3)
    C = np.linalg.inv(A)
    c = np.einsum("kjl,kil,i->kj", C, X, e)
    r = (e[None, :] - np.einsum("kij,kj->ki", X, c)) * on
    t = c[:, 2] / np.sqrt((r * r).sum(axis=1) / (n - 3) * C[:, 2, 2] + 1e-30)
    return float(np.max(t))


def _beat(b, y):
    """「只准往下」解釋不了的部分裡最明顯的週期 → (比雜訊高多少（自然對數的單位）, 週期, 那部分的均方根)。"""
    e, n = y - _down(y), len(b)
    f = np.linspace(1.5 / (b[-1] - b[0]), 0.5 / float(np.median(np.diff(b))), 400)
    q = e - e.mean()
    p = np.abs(np.exp(-2j * np.pi * np.outer(f, b)) @ q) ** 2 / (float((q * q).sum()) + 1e-300)
    j = int(np.argmax(p))
    return float(p[j] - np.log(n / 2)), 1.0 / float(f[j]), float(np.sqrt(np.mean(e ** 2)))


def _rhythm(b, y, least=4.0):
    """起伏很小但是很規律：扣掉慢的起伏之後，頻譜上有一根明顯高出來的，而且左右兩半都看得到同一個週期（範圍裡至少 least 個週期）。"""
    n, span, step = len(b), float(b[-1] - b[0]), float(np.median(np.diff(b)))
    if n < 24 or not step > 0:
        return False
    f = np.linspace(least / span, 0.48 / step, min(max(200, int(2 * span / step)), 1600))
    if f[0] >= f[-1]:
        return False
    w = max(int(round(1.2 * span / least / step)), 5) | 1
    h = w // 2
    if h + 1 >= n:
        return False
    k = np.hanning(w + 2)[1:-1]
    e = y - np.convolve(np.r_[2 * y[0] - y[h:0:-1], y, 2 * y[-1] - y[-2:-h - 2:-1]], k / k.sum(), mode="valid")
    turn = np.exp(-2j * np.pi * np.outer(f, b))

    def power(m):
        q, i = np.zeros(n), np.flatnonzero(m)
        q[i] = (e[i] - e[i].mean()) * np.hanning(len(i) + 2)[1:-1]
        return np.abs(turn @ q) ** 2 / (float((q * q).sum()) + 1e-300)
    p = power(np.ones(n, bool))
    j = int(np.argmax(p))
    if j in (0, len(f) - 1) or p[j] < np.log(len(f) / 4) + 8:      # 白雜訊的 p 平均是 1
        return False
    near, left = np.abs(f - f[j]) <= 1.5 / span, b <= b[0] + span / 2
    return bool(power(left)[near].max() > 4 and power(~left)[near].max() > 4)


_SEEN = {}


def seen(B, Ic, found=None, whole=False):
    """Ic(B) 有沒有干涉 → True／False；點太少（不到 9 點）→ True（說不準，照以前的）。found：search 的結果（有就不重算）。
    whole=False：有沒有週期性的起伏（給頻譜用，小的起伏也算）。
    whole=True：整條是不是干涉圖案（給 |sinc|、J(x) 的寬度用）：要看得到側峰，或干涉的式子比「從峰往兩邊一路往下」合得好——
      平台上有 3 % 的小起伏、另一邊一路斜下去的，硬套會給 ΔB = 4.6 mT、中心 −3.2 mT（真的 −0.30）。"""
    B, Ic = np.asarray(B, float), np.asarray(Ic, float)
    ok = np.isfinite(B) & np.isfinite(Ic)
    B, Ic = B[ok], Ic[ok]
    if len(B) < 9 or not np.max(Ic) > 0:
        return True
    key = (B.tobytes(), Ic.tobytes(), bool(whole))
    if key in _SEEN:
        return _SEEN[key]
    if len(_SEEN) > 400:
        _SEEN.clear()
    o = np.argsort(B, kind="stable")
    b, y = B[o], np.maximum(Ic[o], 0.0) / np.max(Ic)
    sig, up = 1.4826 * float(np.median(np.abs(np.diff(y, 2)))) / np.sqrt(6), bool(valleys(B, Ic))
    yes = up and sig < 0.03 or not whole and _ripples(y) > 0
    if not yes:                                              # 雜訊超過 3 % 時，第一個側峰的門檻（最多 13 %）會被雜訊碰到：還要干涉的式子真的合得比較好
        got = search(B, Ic) if found is None else found
        if got:
            best, fall, much = got[0][0], _falls(y), 1 + (10 if up else 25) / len(y)
            yes = fall > much * best + 1e-9
            if whole and not yes:                            # 電流不均勻的（中間多、兩邊少，或集中在兩邊）：|sinc| 合不起來
                big, turn, rms = _beat(b, y)                 # 起伏的週期就是 ΔB（或起伏本來就很大），或側峰都在該在的地方
                hint = big > 5 and (abs(np.log(turn / got[0][1])) < 0.35 or rms > 0.06) or any(_side_lobes(b, y, g[1], g[2]) > 5 for g in got[:2])
                if hint or up or _ripples(y) > 0:            # J(x) 的式子（慢，約 70 ms）：不能比「一路往下」差太多——平台＋斜坡那種差六倍以上
                    best = min(best, (1 - spread(B, Ic, got[0][1], got[0][2])["r2"]) * float(((y - y.mean()) ** 2).sum()))
                    yes = fall > much * best + 1e-9 or hint and best < 4 * fall
    if whole and float(np.percentile(y, 3)) > 0.85:          # 整條幾乎是平的：不管起伏多規律，都不是干涉圖案（|sinc| 的谷會到 0）
        yes = False
    if not yes and not whole:
        yes = _rhythm(b, y) or _rhythm(b, np.log(y + max(0.05, min(3 * sig, 0.2))))
    _SEEN[key] = bool(yes)
    return _SEEN[key]


def lone(B, Ic, dB=None, unit="", of=None):
    """整條不是干涉圖案時的說明（一句）。dB：硬當成干涉時中央峰推出來的 ΔB；of：一共量了幾個磁場（只描到一部分時要說）。"""
    B, Ic = np.asarray(B, float), np.asarray(Ic, float)
    if seen(B, Ic):                                          # 有小的起伏，但是整條的形狀不是
        return "Ic 有小小的起伏，但整條的形狀不是干涉圖案（中央峰往兩邊一路往下），不給 ΔB 和有效面積；起伏的週期看「描出 Ic 邊界」右邊的頻譜"
    text = "只有一個中央峰，Ic 掉下去之後沒有再升起來：看不出是不是干涉，不給 ΔB 和有效面積"
    if of and len(B) < 0.8 * of:
        return text + f"。{of} 個磁場只描到 {len(B)} 個，側峰也可能是沒有描到：先把線描完整（調「描線」的參數，或手動把點拖上去）"
    if dB and np.isfinite(dB):
        text += f"。真的是干涉的話，照中央峰的寬度 ΔB 大約 {dB:.3g} {unit}，磁場要掃到中心的 ±{2 * dB:.3g} {unit} 以上才看得到側峰".replace("  ", " ")
    return text


# ---------------------------------------------------------------- 電流不均勻的接面（v2.179.0，J(x) 那一頁用）
TERMS = 2                # J(x) = 常數 ＋ 幾個對稱的餘弦（再加一個左右不對稱的正弦）


def _phase(y, G, S, sign, turns):
    """|F| 知道、相位不知道：在「量到的大小」和「這種 J(x) 做得出來的形狀」之間來回，直到不動 → (實部, 虛部)。G、S 最後兩維 = (幾個磁場, 幾個基底)。"""
    Pg, Ps = np.linalg.pinv(G), np.linalg.pinv(S)
    re, im = y * sign, 0.1 * y * sign * np.sign(S[..., 0] + 1e-300)
    for _ in range(turns):
        a, b = (G @ (Pg @ re[..., None]))[..., 0], (S @ (Ps @ im[..., None]))[..., 0]
        size = np.sqrt(a * a + b * b) + 1e-12
        re, im = y * a / size, y * b / size
    return a, b


def _bases(u):
    G = np.stack([np.sinc(u)] + [0.5 * (np.sinc(u - k) + np.sinc(u + k)) for k in range(1, TERMS + 1)], axis=-1)
    return G, (0.5 * (np.sinc(u - 1) - np.sinc(u + 1)))[..., None]


def _starts(u):
    """正負號從哪裡開始猜：均勻的、只有兩邊的（零點在半個週期）、中間多的（中央峰寬到 1.5 個週期）。"""
    s = np.where(np.sinc(u) >= 0, 1.0, -1.0)
    return s, np.where(np.cos(np.pi * u) >= 0, 1.0, -1.0), np.where(np.abs(u) < 1.5, 1.0, -s)


def middle(B, y):
    """左右最對稱的地方（實數的 J(x)，不管均不均勻，|Ic(B)| 都對中心對稱）→ B₀；兩邊至少要重疊到整個範圍的六成。"""
    o = np.argsort(B)
    b, z = B[o], y[o]
    span, t = b[-1] - b[0], np.linspace(0, 1, 81)
    best = (np.inf, float(b[int(np.argmax(z))]))
    for c in np.linspace(b[0] + 0.3 * span, b[-1] - 0.3 * span, 161):
        h = min(c - b[0], b[-1] - c)
        p, q = np.interp(c + t * h, b, z), np.interp(c - t * h, b, z)
        v = float(np.mean((p - q) ** 2) / max(np.var(np.r_[p, q]), 1e-300))
        if v < best[0]:
            best = (v, float(c))
    return best[1]


def beat(B, y):
    """Ic² 振盪得最明顯的週期（只有兩邊有電流時很規則，像 SQUID）；沒有明顯的 → None。"""
    o = np.argsort(B)
    b, z = B[o], y[o] ** 2
    span, step = b[-1] - b[0], float(np.median(np.diff(b)))
    if not step > 0 or len(b) < 12:
        return None
    x = (b - b[0]) / span
    A = np.stack([np.ones(len(b)), x, x * x], axis=1)
    z = (z - A @ np.linalg.lstsq(A, z, rcond=None)[0]) * np.hanning(len(b) + 2)[1:-1]
    f = np.linspace(2.5 / span, 0.45 / step, 400)
    p = np.abs(np.exp(-2j * np.pi * np.outer(f, b)) @ z)
    k = int(np.argmax(p))
    return float(1 / f[k]) if 0 < k < len(f) - 1 and p[k] > 4 * np.median(p) else None


def _scan(B, y, b0, ds, floors=(0.0,)):
    """中心固定，每一個寬度各自最合的平方差 → (平方差, 用了多高的底)。floors：Ic 的谷沒有到 0（有限溫度、門檻）時先扣掉的底，哪一個最合用哪一個。"""
    u = (B - b0)[None, :] / ds[:, None]
    G, S = _bases(u)
    r, at = np.full(len(ds), np.inf), np.zeros(len(ds))
    for c in floors:
        z = np.maximum(y - c, 0.0)
        for s in _starts(u):
            a, b = _phase(z, G, S, s, 12)
            q = ((z - np.sqrt(a * a + b * b)) ** 2).sum(1)
            at = np.where(q < r, c, at)
            r = np.minimum(r, q)
    return r, at


_MEMO = {}


def spread(B, Ic, d0, b0, dB=None, fixed=False):
    """見 _spread；同樣的資料不重算（換顏色、改單位會重畫，一次約 20 ms）。"""
    B, Ic = np.asarray(B, float), np.asarray(Ic, float)
    key = (B.tobytes(), Ic.tobytes(), float(d0), float(b0), dB, bool(fixed))
    if key not in _MEMO:
        if len(_MEMO) > 200:
            _MEMO.clear()
        _MEMO[key] = _spread(B, Ic, d0, b0, dB, fixed)
    return dict(_MEMO[key])


def _flat(B, y, b0, d0, floor):
    """均勻的接面合得多好 → (剩下的, ΔB, 高度, 底)。整張圖有一個不會降到 0 的底（floor）時多一個常數，ΔB 也要跟著重找：
    不加底的 |sinc| 會把 ΔB 拉大 2 %，差這一點就會被當成電流不均勻（v2.180.0：只看得到一個多側峰的時候，ΔB 從 6 變成 4.1）。"""
    def fit(d):
        q = _sinc((B - b0) / d)
        A = np.column_stack([q, np.ones(len(B))]) if floor else q[:, None]
        w = np.linalg.lstsq(A, y, rcond=None)[0]
        return float(((y - A @ w) ** 2).sum()), float(d), float(w[0]), float(w[1]) if floor else 0.0
    if not floor:
        return fit(d0)
    best, wide = fit(d0), 0.1
    for _k in range(4):
        best = min((fit(d) for d in best[1] * np.linspace(1 - wide, 1 + wide, 13)), key=lambda t: t[0])
        wide /= 5
    return best


def _spread(B, Ic, d0, b0, dB=None, fixed=False):
    """電流不一定均勻時的週期（決定 J(x) 的寬度）→ dict(dB, B0, sign 每個磁場的正負號, how, lo, hi 說得通的範圍, middle、edge 中間和兩邊的電流各有多少, r2, tall、floor 均勻時的高度和底（最大的 Ic = 1）)；
    d0、b0：|sinc| 擬合的 ΔB、B₀（fixed：中心是自己給的，不動）；dB：自己給的寬度，只找正負號。
    how："even" 均勻的就說得通 → 直接用 |sinc| 的（和「切換電流」那一頁同一套）；"free" 電流不均勻：每一個可能的寬度都試，J(x) 是常數加幾個餘弦，看哪一個最合；"given"。
    編的資料：電流集中在兩邊的，|sinc| 的 ΔB 會小 15 %、甚至去追外面的包絡線，中間多的會大 28 %。"""
    B, Ic = np.asarray(B, float), np.asarray(Ic, float)
    y = Ic / np.max(Ic)
    n, how, lo, hi, left, tall, low = len(B), "given", dB, dB, np.inf, 0.0, 0.0
    tiny = 1e-12 * n                                         # 完全沒有雜訊的資料：比到這裡就好
    if dB is None:
        ds, p = d0 * np.geomspace(0.5, 1.8, 48), beat(B, y)
        if p and not 0.6 * d0 < 0.85 * p < 1.5 * d0:         # 振盪比 |sinc| 的快很多：那附近也要試
            ds = np.sort(np.r_[ds, p * np.geomspace(0.6, 1.3, 32)])
        base = float(np.percentile(y, 4))
        floors = (0.0, 0.5 * base, base) if base > 0.03 else (0.0,)
        tries = [(c, *_scan(B, y, c, ds, floors)) for c in ([b0] if fixed else [b0, middle(B, y)])]
        c, r, at = min(tries, key=lambda t: t[1].min())
        if not fixed:                                        # 中心再細調一次
            k = int(np.argmin(r))
            d, near_c = ds[k], c + np.linspace(-0.12, 0.12, 9) * ds[k]
            c = float(near_c[int(np.argmin([_scan(B, y, q, np.array([d]), (at[k],))[0][0] for q in near_c]))])
            r, at = _scan(B, y, c, ds, floors)
        k = int(np.argmin(r))
        r0, de, tall, low = _flat(B, y, b0, d0, base > 0.03)
        poor = r0 / max(float(((y - y.mean()) ** 2).sum()), 1e-300)          # 當成均勻的，剩下幾成沒有解釋
        same = poor < 0.3 and (n * np.log((r0 + tiny) / (r[k] + tiny)) < 2.0 * (TERMS + 3) * np.log(n)
                               or (poor < 0.08 and abs(np.log(ds[k] / de)) < 0.05 and abs(c - b0) < 0.1 * de))      # 差不多、均勻的也合得很好：用同一個數字
        near = ds[n * np.log((r + tiny) / (r[k] + tiny)) < 6.0]
        how, dB, lo, hi = "even" if same else "free", float(de if same else ds[k]), float(near.min()), float(near.max())
        b0, left = (b0, r0) if same else (c, float(r[k]))
    v = (B - b0) / dB
    G, S = _bases(v)
    best = None
    for s in _starts(v):
        a, b = _phase(y, G, S, s, 40)
        q = float(((y - np.sqrt(a * a + b * b)) ** 2).sum())
        if best is None or q < best[0]:
            w = np.linalg.pinv(G) @ a                        # J(x) = w₀ ＋ w₁ cos 2πx ＋ …：中間（x = 0）和兩邊（x = ±½）各有多少
            best = (q, np.where(a >= 0, 1.0, -1.0), abs(float(w.sum())), abs(float((w * (-1.0) ** np.arange(len(w))).sum())))
    ss = float(((y - y.mean()) ** 2).sum())
    return dict(dB=dB, B0=float(b0), sign=best[1], how=how, lo=lo, hi=hi, middle=best[2], edge=best[3], r2=1 - min(left, best[0]) / ss if ss > 0 else np.nan,
                tall=tall if how == "even" else 0.0, floor=low if how == "even" else 0.0)


def width_doubt(q, sinc_dB, unit=""):
    """spread 的結果能不能信 → 一句原因；可以信 = 空白。sinc_dB：當成均勻接面的 ΔB。"""
    if q["how"] == "free" and q["dB"] < 0.95 * sinc_dB and q["middle"] > q["edge"]:
        return f"電流中間多、兩邊少的圖案和比較窄的均勻接面很像，ΔB 可能差到三成（當成均勻的是 {sinc_dB:.4g} {unit}）".replace(" ）", "）")
    if q["how"] != "given" and q["hi"] > 1.1 * q["lo"]:
        return f"ΔB 在 {q['lo']:.3g} ～ {q['hi']:.3g} {unit} 之間都說得通".replace("  ", " ")
    return ""


def where(q):
    """不均勻的電流集中在哪裡：「，集中在兩邊（像 SQUID）」「，集中在中間」、看不出偏哪邊 = 空白。"""
    return "，集中在兩邊（像 SQUID）" if like_squid(q) else "，集中在中間" if q["middle"] > 1.5 * q["edge"] else ""


def like_squid(q):
    """電流集中在兩邊：圖案的振盪週期是兩邊的「距離」決定的，不是整個寬度。"""
    return q["how"] == "free" and q["edge"] > 1.5 * q["middle"]
