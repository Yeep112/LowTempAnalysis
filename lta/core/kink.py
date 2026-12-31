"""轉折點（v2.155.0）：從 X = 0 往外，第一個斜率突然改變的地方，標在「剛開始跳起來的那一點」。

使用者 2026-12-26：「轉折點的定義是第一個斜率改變量最大的點」，看圖之後說明「剛開始跳起來那個點」——
也就是平台的最後一點（起跳點），不是跳變的中間，也不是「|V − V(0)| 第一次超過門檻」（那個位置會跟著門檻跑）。
畫面上畫的可以是 V（order = 0）、dV/dI（order = 1）或 d²V/dI²（order = 2）：都換成同一個量 d²V/dI² 來找，標在同一個 X。

分兩步：
  1. 哪一個：從 0 往外第一個「夠明顯」的。兩種找法，哪一種認出來都算（v2.157.0 加第二種）：
     - 平滑 5 點後的 |d²V/dI²| 的峰：跳變、尖的轉折很靈；但是微分兩次雜訊放大很多，緩的轉折（斜率只變一點）在雜訊裡看不到。
     - 每一點的裡面、外面各取十幾點擬合一條直線，看兩條線的斜率差和高度差（`_fit_stats`）：平均掉雜訊，緩的轉折也認得出來。
     夠明顯 =
     (a) 比雜訊高 need 倍（雜訊 = 這一邊的 1.4826 × MAD，少數幾個峰不影響）；
     (b) frac > 0 時還要至少是這一邊最大那個的 frac 倍（前面比較小的不算）。預設 0 = 第一個夠明顯的就是：
         使用者的圖上，負的那一邊先有一個比較緩的轉折、後面才是更陡的台階，他指的是前面那個。
  2. 標在哪：回到沒有平滑的二次差分，在那個峰的前緣找第一個明顯離開平台的點（≥ 前緣最大的 1/4，而且比逐點雜訊高 4 倍）。
     一格就跳上去的 → 剛好是平台最後一點。
  3. 逐點看分不出來時（緩的轉折、雜訊和剛抬起來那一段差不多大；v2.156.0）：`_band_onset`——在轉折前面的平台上擬合一條直線，
     往外走到連續三點都離開那條線 3σ 以上的地方；再用離開後的五點擬合第二條線，兩條線的交點落在附近就取交點前面那個量到的點。
     平台的雜訊是用好幾十點平均掉的，所以不受單一個點影響。畫的是 dV/dI 時轉折是一個台階：同樣的做法直接用在 dV/dI 上，不算交點。這個也做不了（轉折太靠近 0、沒有平台）才退回平滑過的前緣重心（how = "mid"）。
只用 numpy（不載入 scipy）。
"""
from __future__ import annotations

import numpy as np


def order_of(ylabel: str) -> int:
    """從 Y 軸名稱看畫的是幾次微分：「d²V/dI²」→ 2、「dV/dI」「dI/dV」→ 1、其他 → 0。"""
    t = str(ylabel or "").replace("$", "").replace("{", "").replace("}", "").replace("\\mathrm", "").replace(" ", "")
    low = t.lower()
    if any(k in low for k in ("d²", "d^2", "d³", "d^3", "d⁴", "d^4")) or "d2" in low[:3]:       # 三次以上也當二次看（往外找峰）
        return 2
    head = low.lstrip("|(log₁₀10_")                       # 舊的 matplotlib（量測電腦）下標會被換成 log$_{10}$ → 這裡看到的是 log_10
    if head.startswith("d") and "/d" in head:
        return 1
    return 0


def _prep(x, y):
    x, y = np.asarray(x, float), np.asarray(y, float)
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    if len(x) < 8:
        return x, y
    o = np.argsort(x, kind="stable")
    x, y = x[o], y[o]
    keep = np.concatenate([[True], np.diff(x) > 0])       # 同一個 X 重複的（來回掃）留第一個
    return x[keep], y[keep]


def segments(x):
    """來回掃畫在同一條線上：照掃的方向切段 → [(開始, 結束)]（含頭尾）。只有一個方向、或方向一直變（橫軸是量到的值，本身有雜訊）→ 整條一段。"""
    x = np.asarray(x, float)
    n = len(x)
    if n < 12:
        return [(0, n - 1)]
    d = np.sign(np.diff(x))
    for k in range(1, len(d)):                               # 同一個值重複量的（差 0）算原本的方向
        if d[k] == 0:
            d[k] = d[k - 1]
    cut = np.flatnonzero(d[1:] * d[:-1] < 0) + 1
    if not len(cut) or len(cut) > 6:
        return [(0, n - 1)]
    edges = [0] + list(cut) + [n - 1]
    return [(int(a), int(b)) for a, b in zip(edges[:-1], edges[1:]) if b - a >= 5] or [(0, n - 1)]


def side_part(x, y, side, x0=0.0):
    """這一邊要用哪一段：來回掃時優先用「往外掃」的那一段（從 0 往外 = 切換；回來的那一段是 retrapping），沒有就用點最多的。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    segs = segments(x)
    if len(segs) == 1:
        return x, y
    best = None
    for a, b in segs:
        xs = x[a:b + 1]
        m = (xs - x0) * side > 0
        if m.sum() < 6:
            continue
        on = xs[m]
        key = (abs(on[-1] - x0) > abs(on[0] - x0), int(m.sum()))
        if best is None or key > best[0]:
            best = (key, a, b)
    if best is None:
        return x, y
    return x[best[1]:best[2] + 1], y[best[1]:best[2] + 1]


def y_at(x, y, xk, side=1, x0=0.0):
    """曲線在 xk 的高度（標記畫在哪）：和找的時候用同一段。"""
    xs, ys = _prep(*side_part(x, y, side, x0))
    return float(np.interp(xk, xs, ys)) if len(xs) else float("nan")


def _smooth(y, n):
    n = int(n or 0)
    if n < 3 or len(y) < n + 2:
        return y
    n += (n % 2 == 0)
    pad = n // 2
    # 兩端照原本的斜率往外延伸（用平的補，直線的兩端會被壓彎，變成假的轉折）
    lo = y[0] - (y[1] - y[0]) * np.arange(pad, 0, -1)
    hi = y[-1] + (y[-1] - y[-2]) * np.arange(1, pad + 1)
    return np.convolve(np.concatenate([lo, y, hi]), np.ones(n) / n, mode="valid")


def _grid(x, y):
    """排好、去掉重複。很靠近的兩點一除就是一根假的尖峰：只有零星幾對（掉頭的那一點、兩段接起來的地方）→ 拿掉後面那一點，
    其他的點不動（起跳點才會剛好在量的點上）；到處都不平均（橫軸是量到的值）→ 整條放到等間隔上。"""
    x, y = _prep(x, y)
    if len(x) >= 8:
        dx = np.diff(x)
        close = dx < 0.5 * np.median(dx)
        if close.any() and close.mean() <= 0.02:
            keep = np.concatenate([[True], ~close])
            x, y = x[keep], y[keep]
        elif close.any():
            xu = np.linspace(x[0], x[-1], len(x))
            x, y = xu, np.interp(xu, x, y)
    return x, y


def _d2(x, y, order, smooth):
    d = _smooth(y, smooth)
    for _ in range(max(2 - int(order), 0)):
        d = np.gradient(d, x)
    return d - np.median(d) if int(order) >= 2 else d


def curvature(x, y, order=0, smooth=5):
    """(x, d)：d = d²V/dI²（有正負號，平滑過），x 由小到大。order = 畫面上的 y 已經微分過幾次。"""
    x, y = _grid(x, y)
    if len(x) < 8:
        return x, np.zeros(len(x))
    return x, _d2(x, y, order, smooth)


def _raw(xo, yo, order):
    """沒有平滑的二次差分（xo 已經排成往外走）：只影響最近的一兩點，拿來定「從哪一點開始離開平台」。
    一格跳上去時，三種畫法都在平台最後一點第一次不是 0（d²V/dI² 那種用兩次中央差分算的會早一格）。"""
    r = np.zeros(len(xo))
    if int(order) >= 2:
        return yo - np.median(yo)
    if int(order) == 1:
        r[1:] = np.diff(yo) / np.diff(xo)
        return r
    h = np.diff(xo)
    r[1:-1] = 2.0 * ((yo[2:] - yo[1:-1]) / h[1:] - (yo[1:-1] - yo[:-2]) / h[:-1]) / (h[1:] + h[:-1])
    return r


def _integrate(xo, yo, order):
    """畫的是 dV/dI（order 1）或 d²V/dI²（2）時，沿著往外的方向積分回「像 V」的曲線（差一個常數、一條直線沒關係）。"""
    v = np.asarray(yo, float)
    for _ in range(int(order)):
        v = np.concatenate([[0.0], np.cumsum(0.5 * (v[1:] + v[:-1]) * np.diff(xo))])
    return v


def _band_onset(xi, v, ui, k_lead, k_end, edge, span=40, step=False):
    """平台直線 + 離開 3σ + 兩條線的交點（見檔頭第 3 點）。xi、v 已經排成往外走。回傳起跳點的 x 或 None（做不了）。
    step=True：v 是 dV/dI 那種（轉折在它上面是一個台階，不是折線）→ 不算交點。中央差分算的 dV/dI 在平台最後一點已經抬到一半：
    第一個離開的點如果只有後面的七成五不到，它就是平台最後一點；不然是它前面那一點。"""
    hi = k_lead - edge
    idx = [k for k in range(max(0, hi - span), hi) if ui[k]]
    if len(idx) < 8:
        return None
    px = np.polyfit(xi[idx], v[idx], 1)
    res = v - np.polyval(px, xi)
    sig = 1.4826 * float(np.median(np.abs(res[idx] - np.median(res[idx]))))
    if not sig > 0:
        sig = float(np.abs(res[idx]).max()) or float(np.finfo(float).eps * (np.abs(v).max() or 1.0))
    k = None
    for j in range(max(hi, 0), min(len(xi) - 2, k_end + 3 * edge)):
        r3 = res[j:j + 3]
        if np.all(np.abs(r3) > 3.0 * sig) and (np.all(r3 > 0) or np.all(r3 < 0)):
            k = j
            break
    if k is None or k < 1:
        return None
    onset = xi[k - 1]
    j5 = np.arange(k, min(k + 5, len(xi)))
    if step:
        after = np.abs(res[k + 1:k + 4])
        if len(after) and abs(res[k]) < 0.75 * float(np.median(after)):
            onset = xi[k]
    elif len(j5) >= 3:
        q = np.polyfit(xi[j5], v[j5], 1)
        if q[0] != px[0]:
            xc = (px[1] - q[1]) / (q[0] - px[0])
            lo = max(k - 10, 0)
            if min(xi[lo], xi[k]) <= xc <= max(xi[lo], xi[k]):
                out = 1.0 if xi[-1] >= xi[0] else -1.0
                onset = xi[max(i for i in range(lo, k + 1) if (xi[i] - xc) * out <= 0)]
    return float(onset)


def _fit_stats(xi, w, L):
    """每一點 k：裡面那 L+1 點（k−L … k）和外面那 L+1 點（k+1 … k+L+1）各擬合一條直線
    → (D 兩條線的斜率差, J 兩條線在 k 和 k+1 中間的高度差, S 兩條線裡比較陡的那個斜率)；窗放不下的地方 = NaN。xi 已經排成往外走。
    用累積和算，整條 O(n)。這是找「緩的轉折」用的：平均了十幾點，雜訊裡的小斜率變化也看得出來（v2.157.0）。"""
    n, m = len(xi), int(L) + 1
    D, J, S = np.full(n, np.nan), np.full(n, np.nan), np.full(n, np.nan)
    if n < 2 * m + 1:
        return D, J, S
    xc = xi - xi.mean()

    def cs(v):
        return np.concatenate([[0.0], np.cumsum(v)])
    c1, cy, cxx, cxy = cs(xc), cs(w), cs(xc * xc), cs(xc * w)

    def fit(s0):
        sx, sy = c1[s0 + m] - c1[s0], cy[s0 + m] - cy[s0]
        sxx, sxy = cxx[s0 + m] - cxx[s0], cxy[s0 + m] - cxy[s0]
        sl = (m * sxy - sx * sy) / (m * sxx - sx * sx)
        return sl, (sy - sl * sx) / m
    k = np.arange(L, n - m)
    s_in, a_in = fit(k - L)
    s_out, a_out = fit(k + 1)
    xm = 0.5 * (xc[k] + xc[k + 1])
    D[k] = s_out - s_in
    J[k] = (a_out + s_out * xm) - (a_in + s_in * xm)
    S[k] = np.maximum(np.abs(s_in), np.abs(s_out))
    return D, J, S


ARC_W = 25                                                   # 比「折點 / 圓弧」時兩邊各看幾點
ARC_SCORE = 20.0


def _arc_score(xi, v, c, lo, hi, step=False):
    """這一段是「一個折點」還是「整段慢慢彎」（v2.158.0）：同一段資料擬合折線（折點在 c 附近 ±5 點找最好的）和三次曲線
    （兩個都是 4 個參數），回傳 n·ln(折線殘差 ÷ 三次曲線殘差)：正 = 三次曲線比較合（慢慢彎，沒有折點），負 = 真的有折點。
    step=True：折線可以在折點同時跳一格（|d²| 的峰那種找法會找到跳變）。兩邊各不到 8 點 → None（看不出來，不拿來否決）。"""
    lo, hi = max(int(lo), c - ARC_W, 0), min(int(hi), c + ARC_W + 1, len(xi))
    if c - lo < 8 or hi - 1 - c < 8:
        return None
    x, y = xi[lo:hi], v[lo:hi]
    half = 0.5 * float(np.ptp(x))
    if not half > 0 or not np.isfinite(y).all():
        return None
    t = (x - x.mean()) / half
    y = y - y.mean()
    scale = float(np.abs(y).max())
    if not scale > 0:
        return None
    y = y / scale

    def sse(A):
        r = y - A @ np.linalg.lstsq(A, y, rcond=None)[0]
        return float(r @ r)
    one = np.ones_like(t)
    tiny = 1e-20 * len(t)
    arc = sse(np.column_stack([one, t, t * t, t ** 3])) + tiny
    bent = min(sse(np.column_stack([one, t, np.maximum(t - t[j], 0.0)] + ([(t > t[j]).astype(float)] if step else [])))
               for j in range(max(c - lo - 5, 3), min(c - lo + 6, len(t) - 3))) + tiny
    return len(t) * float(np.log(bent / arc))


REFINE_W = 40                                                # 微調緩的轉折時兩邊各看幾點
TWO_APART = 15                                               # 兩個折點至少要隔這麼多格才分得開（更近的和「圓角」長得一樣）


def _refine(xi, v, c, lo, hi):
    """緩的轉折（by = "fit"）認出來之後的兩個修正（v2.159.0），回傳新的位置（xi 的第幾點）或 None：
    1. 兩個折點靠得近時，斜率差最大的是後面那個 → 「兩個折點」比「一個折點」明顯合、而且隔 15 格以上，就用前面那個。
    2. 圓的轉折（RSJ：V ∝ √(I² − Ic²)，剛離開平台時像平方根）→ 兩段直線的交點會早幾格；平方根的形狀明顯比較合就用它的起點。
    都是最小平方；先把常數、直線投影掉，剩下的用公式一次算完所有候選，不用一個一個擬合。"""
    lo, hi = max(int(lo), c - REFINE_W, 0), min(int(hi), c + REFINE_W + 1, len(xi))
    n, cc = hi - lo, c - lo
    if cc < 8 or n - cc < 10:
        return None
    x, y = xi[lo:hi], v[lo:hi]
    half = 0.5 * float(np.ptp(x))
    if not half > 0 or not np.isfinite(y).all():
        return None
    t = (x - x.mean()) / half
    base, _r = np.linalg.qr(np.column_stack([np.ones(n), t]))

    def out(M):
        return M - base @ (base.T @ M)
    r = out(y - y.mean())
    yy = float(r @ r)
    if not yy > 0:
        return None
    knee = np.maximum(t[:, None] - t[None, :], 0.0)          # 第 j 欄：折點在第 j 點
    Q, R = out(knee), out(np.sqrt(knee))
    b = Q.T @ r
    qq = np.einsum("ij,ij->j", Q, Q)
    tiny = 1e-20 * yy + 1e-300

    def pair(b1, g11, b2, g22, g12):
        """兩個基底一起擬合之後剩下的平方和。"""
        det = g11 * g22 - g12 * g12
        with np.errstate(divide="ignore", invalid="ignore"):
            gain = (b1 * b1 * g22 - 2 * b1 * b2 * g12 + b2 * b2 * g11) / det
        return np.where(det > 1e-12 * g11 * g22, yy - gain, yy)
    one = np.arange(max(cc - 6, 4), min(cc + 7, n - 4))
    if not len(one):
        return None
    s_one = max(float((yy - b[one] ** 2 / qq[one]).min()), 0.0) + tiny
    late = np.arange(max(cc - 4, 4 + TWO_APART), min(cc + 5, n - 4))
    early = np.arange(4, cc)
    if len(late) and len(early):
        G = Q[:, early].T @ Q[:, late]
        s2 = pair(b[early][:, None], qq[early][:, None], b[late][None, :], qq[late][None, :], G)
        s2 = np.where(late[None, :] - early[:, None] >= TWO_APART, s2, yy)
        k = np.unravel_index(int(np.argmin(s2)), s2.shape)
        s_two = max(float(s2[k]), 0.0) + tiny
        # 圓角（斜率從 i 到 j 慢慢換過去）也很像「i、j 各折一次」→ 同一段再和圓角比，明顯比圓角還像兩個折點才算
        if n * np.log(s_two / s_one) < -60.0:
            C = np.cumsum(np.cumsum(np.pad(Q.T @ Q, ((1, 0), (1, 0))), axis=0), axis=1)
            cb = np.concatenate([[0.0], np.cumsum(b)])
            i, j = np.triu_indices(n - 7, 2)
            i, j = i + 4, j + 4
            num = cb[j] - cb[i]
            den = C[j, j] - C[i, j] - C[j, i] + C[i, i]
            s_round = max(float((yy - num * num / np.maximum(den, 1e-300)).min()), 0.0) + tiny
            if n * np.log(s_two / s_round) < -20.0:
                return lo + int(early[k[0]])
    root = np.arange(max(cc - 12, 4), min(cc + 18, n - 6))
    if len(root):
        g12 = np.einsum("ij,ij->j", Q[:, root], R[:, root])
        s3 = pair(b[root], qq[root], (R.T @ r)[root], np.einsum("ij,ij->j", R[:, root], R[:, root]), g12)
        k = int(np.argmin(s3))
        if root[k] >= cc + 1 and n * np.log((max(float(s3[k]), 0.0) + tiny) / s_one) < -20.0:
            return lo + int(root[k])                         # 只往外修：圓角（往裡修）不是這種形狀
    return None


def _zscore(v, ok, floor):
    """和這一邊自己平常的起伏比，高出幾倍（1.4826 × MAD 當 1 倍；整條都彎的曲線，「平常的起伏」就大，不會到處都算轉折）。"""
    good = ok & np.isfinite(v)
    z = np.zeros(len(v))
    if good.sum() < 6:
        return z
    dev = np.abs(v - np.median(v[good]))
    sig = max(1.4826 * float(np.median(dev[good])), float(floor))
    if not sig > 0:
        return z
    z[good] = dev[good] / sig
    return z


def first_kink(x, y, side=1, order=0, need=8.0, frac=0.0, smooth=5, x0=0.0, bends=None, rounded=False):
    """從 x0 往 side（+1 / −1）那一邊走，第一個夠明顯的轉折的起跳點。回傳 dict 或 None：
    （rounded=True：整段慢慢彎、沒有折點的也標（v2.159.0，右鍵「很圓的也標」）；
    bends：給一個 list → 因為「慢慢彎、沒有折點」所以跳過的位置會加進去，畫面上說明用）
    x, y：起跳點；mid：那個轉折的中心；how：起跳點怎麼定的——"sharp" 逐點、"band" 平台直線（雜訊大）、
    "fit" 兩段直線斜率差最大的地方（緩的轉折）、"mid" 只知道大概在哪（最不準）；sharp = (how == "sharp")；by：是哪一種找法認出來的——"curv" 平滑後 |d²| 的峰（跳變、尖的轉折）、
    "fit" 兩邊各擬合一條直線的斜率差 / 高度差（緩的轉折；v2.157.0）；
    strength / noise：那個轉折比這一邊平常的起伏高幾倍（curv 是 |d²V/dI²| 和它的雜訊；fit 是倍數和 1）；top：這一邊最大的 |d²|；n：夠明顯的有幾個。"""
    x, y = side_part(x, y, side, x0)
    xs, ys = _grid(x, y)
    if len(xs) < 8:
        return None
    d = _d2(xs, ys, order, smooth)
    edge = max(int(smooth or 0), 3)                          # 最外面那幾點的微分是單邊的、又被平滑補過：不拿來找
    use = np.ones(len(xs), bool)
    use[:edge] = False
    use[len(xs) - edge:] = False
    m = (xs - x0) * side > 0
    if (m & use).sum() < 6:
        return None
    xi, yi, di, ui = xs[m], ys[m], d[m], use[m]
    if side < 0:
        xi, yi, di, ui = xi[::-1], yi[::-1], di[::-1], ui[::-1]      # 都排成「往外走」
    o = int(order)
    med_d = np.median(di[ui])
    a = np.abs(di - med_d)
    noise = 1.4826 * float(np.median(a[ui]))
    if not np.isfinite(noise) or noise <= 0:
        pos = a[ui & (a > 0)]
        noise = float(pos.min()) if len(pos) else 0.0
    # 完全沒有雜訊的直線，微分兩次只剩浮點數的誤差（1e-17 那種）：比它高幾倍不算數。要有曲線本身大小的十億分之一
    step = float(np.median(np.diff(xs)))
    span_y = float(np.ptp(ys))
    floor = 1e-9 * span_y / (step ** max(2 - o, 0)) if step > 0 else 0.0
    hot_c = ui & (a >= max(float(need) * noise, floor)) if noise > 0 else np.zeros(len(a), bool)
    # 找法二：兩邊各擬合一條直線，看斜率差和高度差。畫的是 dV/dI、d² 時先積分回「像 V」的曲線再做（直接在 dV/dI 上看台階，
    # 雜訊大一倍就認不出來：編的緩轉折、雜訊 0.2 只認出四成）。積分累積出來的慢慢飄，會被「和這一邊平常的起伏比」吃掉。
    L = int(min(max(len(xi) // 25, 6), 15))
    wv = _integrate(xi, yi, max(o - 1, 0))                   # 定位（平台直線）用的：V 或 dV/dI
    vv = _integrate(xi, yi, o)                               # 找轉折用的：像 V
    D, J, S = _fit_stats(xi, vv, L)
    span_v = float(np.ptp(vv[np.isfinite(vv)])) if np.isfinite(vv).any() else 0.0
    zt = np.maximum(_zscore(J, ui, 1e-9 * span_v), _zscore(D, ui, 1e-9 * span_v / (L * step) if step > 0 else 0.0))
    hot_t = ui & (zt >= float(need))
    hot = np.flatnonzero(hot_c | hot_t)
    if not len(hot):
        return None
    gap = max(int(smooth or 0), 3) + 1                       # 一個跳變在 d² 上是一正一負兩三點：連在一起算同一個
    groups, cur = [], [int(hot[0])]
    for k in hot[1:]:
        if k - cur[-1] <= gap:
            cur.append(int(k))
        else:
            groups.append(cur)
            cur = [int(k)]
    groups.append(cur)
    # 「只算夠大的」（frac）比的是 |d²| 的峰有多高（和 v2.155.0 一樣）：緩的轉折在這個量上本來就小，開了 frac 就會被跳過
    peaks = [(g, float(a[g].max())) for g in groups]
    top = max(s for _g, s in peaks)
    r = np.abs(_raw(xi, yi, order))
    sig = 1.4826 * float(np.median(r[ui])) if ui.any() else 0.0

    def sharp_in(lo, hi):
        """沒平滑的二次差分在 lo…hi 裡第一個明顯離開平台的點（≥ 這一段最大的 1/4、而且比逐點雜訊高 4 倍）；分不出來 = None。"""
        lo, hi = max(lo, 0), min(hi, len(xi) - 1)
        win = np.where(ui[lo:hi + 1], r[lo:hi + 1], 0.0)
        if len(win) and win.max() > 0 and win.max() >= 4.0 * sig:
            return float(xi[lo + int(np.flatnonzero(win >= max(0.25 * win.max(), 4.0 * sig))[0])])
        return None

    runs, where_c = [], np.flatnonzero(hot_c)                # |d²| 的峰一片一片的（中間隔超過 gap 才算兩片）
    if len(where_c):
        cut = np.flatnonzero(np.diff(where_c) > gap) + 1
        runs = [(int(q[0]), int(q[-1])) for q in np.split(where_c, cut)]

    def clear_of_others(c):
        """c 附近可以拿來擬合的範圍：不跨進別片 |d²| 的峰。"""
        return (max([b_ + edge for _a, b_ in runs if b_ < c - edge], default=0),
                min([a_ - edge for a_, _b in runs if a_ > c + edge], default=len(xi)))

    def step_at(c, reach):
        """c 附近（±reach 點）是台階（兩條線中間差一截）而不是折線？→ 高度差最大的那一點；是折線 = None。"""
        nb = np.arange(max(c - reach, 0), min(c + reach + 1, len(xi)))
        nb = nb[np.isfinite(D[nb])]
        if not len(nb):
            return c
        k = int(nb[np.argmax(np.abs(J[nb]))])
        return None if abs(J[k]) < 0.5 * float(np.abs(D[nb]).max()) * L * step else k

    def smooth_bend(c, step=False):
        """中心在 c 的那個，其實是整段慢慢彎（沒有折點）？比的那一段不跨進前後別的轉折（別片 |d²| 的峰）。
        平滑的曲線雜訊很小時，|d²| 是一大片連在一起：c 自己在的那一片不算「別的」。"""
        if rounded:
            return False
        score = _arc_score(xi, vv, c, *clear_of_others(c), step)
        if score is None or score <= ARC_SCORE:
            return False
        if bends is not None:
            bends.append(float(xi[c]))
        return True

    def small_alone(c):
        """「只算夠大的」、而這一邊只有一個轉折（v2.158.0）：沒有別的可以比 → 看它自己改變多少：
        斜率變不到 frac、跳的高度也不到這一邊起伏的 frac = 小的，不標。窗放不下（太靠近兩端）→ 看不出來，照標。"""
        if not (float(frac) > 0 and len(peaks) == 1):
            return False
        near = np.arange(max(c - edge, 0), min(c + edge + 1, len(xi)))
        near = near[np.isfinite(D[near])]
        if not len(near):
            return False
        c = int(near[np.argmax(zt[near])])                   # 兩條線剛好分在轉折兩邊的那一點（差一格，台階會被算成斜率變了）
        turn = abs(D[c]) / S[c] if S[c] > 0 else 0.0
        jump = abs(J[c]) / span_v if span_v > 0 else 0.0
        return max(turn, jump) < float(frac)

    todo = list(peaks)
    while todo:
        g, s = todo.pop(0)
        if s < float(frac) * top:
            continue
        gc = [k for k in g if hot_c[k]]
        for j in range(1, len(gc)):                          # 兩段直線那個找法的窗很寬，會把相鄰的兩個轉折連成一群：
            if gc[j] - gc[j - 1] > gap:                      # |d²| 的峰只取最前面連在一起的那一個（不然會拿後面比較大的那個來定位）
                gc = gc[:j]
                break
        if gc:                                               # 跳變、尖的轉折（|d²| 的峰）：和 v2.155.0 一樣
            w, xw = a[gc[0]:gc[-1] + 1], xi[gc[0]:gc[-1] + 1]
            sc = float(a[gc].max())
            if small_alone(gc[int(np.argmax(a[gc]))]):
                continue
            if smooth_bend(gc[int(np.argmax(a[gc]))], step=True):    # 雜訊很小時，慢慢彎的曲線在 |d²| 上也比雜訊高很多
                rest = [k for k in g if hot_c[k] and k > gc[-1] + gap]    # 同一群後面還有別片：接著看
                if rest:
                    todo.insert(0, (rest, float(a[rest].max())))
                continue
            w = np.where(w >= 0.5 * sc, w, 0.0)
            mid = float(np.sum(w * xw) / np.sum(w))
            sign = np.sign(di[gc[0]] - med_d)                # 前緣：這一群最前面、同一個方向的那幾點（斜率開始變的地方）
            lead = [gc[0]]
            for k in gc[1:]:
                if np.sign(di[k] - med_d) != sign:
                    break
                lead.append(k)
            s1 = float(a[lead].max())
            wl = np.array([a[k] if a[k] >= 0.5 * s1 else 0.0 for k in lead])
            xk, how = float(np.sum(wl * xi[lead]) / np.sum(wl)), "mid"
            k_lead, k_end, by, strength, base = lead[0], gc[-1], "curv", sc, noise
            xsh = sharp_in(lead[0] - edge, lead[-1] + edge)
            # v2.159.0：抓到的可能是「兩個靠近的折點」裡後面比較尖的那個 → 前面還有一個就改標前面的。
            # 只在這裡是折線（兩條線接得起來）時才看；跳變（兩條線中間差一截）完全不走這一段
            c2 = int(gc[int(np.argmax(a[gc]))])
            if step_at(c2, edge) is None:
                c1 = _refine(xi, vv, c2, *clear_of_others(c2))
                if c1 is not None and c1 <= c2 - TWO_APART + edge:
                    by, strength, base = "fit", float(zt[c1]), 1.0
                    mid = float(xi[c1])
                    xsh = mid
        else:                                                # 緩的轉折：只有兩段直線那個找法認得出來
            c0 = g[int(np.argmax(zt[g]))]                    # 斜率差最大的地方 ≈ 轉折本身（窗一邊全在裡面、一邊全在外面）
            if small_alone(c0):
                continue
            if smooth_bend(c0):                         # v2.158.0：慢慢變平、慢慢彎上去的曲線沒有折點 → 不標，繼續往外看
                continue
            mid = float(xi[c0])
            # 位置就用它：編的緩轉折實測（雜訊 0.2～0.8，各 200 條）比「平台直線」準——雜訊 0.4 時 92 %～96 % 在 1 格以內（平台直線 66 %～79 %）
            c1 = step_at(c0, L)                              # 小台階（兩條線中間差一截）：高度差最大的地方；折線才用 _refine
            if c1 is None:
                c1 = _refine(xi, vv, c0, *clear_of_others(c0))
            xk, how = float(xi[c1 if c1 is not None else c0]), "fit"
            k_lead, k_end, by, strength, base = c0, c0, "fit", float(zt[c0]), 1.0
            xsh = sharp_in(c0 - edge, c0 + edge)
        if xsh is not None:
            xk, how = xsh, ("fit" if by == "fit" and xsh == mid else "sharp")
        elif by == "curv":
            # 畫的是 V：折線的交點；畫的是 dV/dI（或 d² 積分一次）：直接看台階，不積分回 V（積分會把雜訊累積成慢慢飄的假訊號）
            xb = _band_onset(xi, wv, ui, k_lead, k_end, edge, step=o >= 1)
            if xb is not None:
                xk, how = xb, "band"
        return dict(x=xk, y=float(np.interp(xk, xs, ys)), mid=mid, how=how, sharp=how == "sharp", by=by,
                    strength=strength, noise=base, top=top, n=len(peaks))
    return None


# ---------------------------------------------------------------- 每一個轉折（v2.177.0，「轉折點追蹤」自動找用）
CELLS = 160              # 一邊最多合併成幾格來分段（點很密的先平均：雜訊小、也不會變慢）
PARTS = 9                # 最多分幾段
GAIN = 30.0              # 多分一段，平方差要少這麼多倍的雜訊變異數才算（亂數最多大約 20）


def _two_lines(x, y, i, j, lo, hi, w, out=None):
    """x[:i] 的最後 w 點、x[j:] 的前 w（或 out）點各擬合一條直線（不跨出 lo…hi），都算到 x[i − 1] 那裡 → (斜率差, 高度差, 斜率差的誤差, 高度差的誤差, 裡外比較大的斜率)；點不夠 → None。"""
    p, q = slice(max(i - w, lo), i), slice(j, min(j + (out or w), hi))
    if p.stop - p.start < 3 or q.stop - q.start < 3:
        return None
    a, fit = x[i - 1], []
    for g in (p, q):
        u, v = x[g] - a, y[g]
        um, suu = u.mean(), float(((u - u.mean()) ** 2).sum())
        k = float(((u - um) * (v - v.mean())).sum() / suu)
        fit.append((k, float(v.mean() - k * um), 1.0 / suu, 1.0 / len(u) + um * um / suu))
    (k1, c1, a1, b1), (k2, c2, a2, b2) = fit
    return k2 - k1, c2 - c1, np.sqrt(a1 + a2), np.sqrt(b1 + b2), max(abs(k1), abs(k2))


def _split(x, y, gain=GAIN):
    """y（單位：雜訊的 σ）分成幾段直線最划算（每一段各自擬合，段和段可以接不起來）→ 每一段的開頭 [0, i, j, …]。動態規劃，一次算完，沒有起始猜測。"""
    n = len(x)
    c = lambda a: np.concatenate([[0.0], np.cumsum(a)])      # noqa: E731
    xm, ym = x - x.mean(), y - y.mean()
    s1, sx, sy, sxx, sxy, syy = c(np.ones(n)), c(xm), c(ym), c(xm * xm), c(xm * ym), c(ym * ym)
    d = lambda a: a[None, :] - a[:, None]                    # noqa: E731    d[i, j] = i … j−1 的和
    m = np.maximum(d(s1), 1.0)
    vx, vy, vxy = d(sxx) - d(sx) ** 2 / m, d(syy) - d(sy) ** 2 / m, d(sxy) - d(sx) * d(sy) / m
    cost = np.maximum(vy - vxy ** 2 / np.maximum(vx, 1e-300), 0.0)
    i, j = np.indices(cost.shape)
    cost[j - i < 2] = np.inf
    best, back = [cost[0]], []
    for _ in range(PARTS - 1):
        tot = best[-1][:, None] + cost
        back.append(np.argmin(tot, axis=0))
        best.append(np.min(tot, axis=0))
    k = int(np.argmin([b[n] + gain * q for q, b in enumerate(best)]))
    cuts, at = [], n
    for q in range(k - 1, -1, -1):
        at = int(back[q][at])
        cuts.append(at)
    return [0] + cuts[::-1]


def every_kink(x, y, side=1, most=4, firm=True):
    """往 side 那一邊從 0 走到底，每一個突然的轉折的起跳點 → [(|x|, 高出雜訊幾倍)]，由內往外。
    和 first_kink 同一個定義（電壓剛開始跳起來的那一點），但是要的是全部的，所以用不同的算法：整段分成幾條直線最划算（動態規劃），再看每一個分界是不是
      ① 往外變陡、或往上跳（離開之後慢慢彎回來的不是轉折）；
      ② 突然的：前後那一段用一條平滑的曲線（三次）擬合，要比兩條直線差很多。
    firm=False：勉強看得到的也列（v2.178.0）：單獨一條不能信，要好幾個溫度排成一條線才算（step_transitions._faint_lines）。"""
    gain, need = (GAIN, 6.0) if firm else (14.0, 4.0)
    x, y = np.asarray(x, float), np.asarray(y, float)
    xs, ys = _grid(*side_part(x, y, side))
    m = xs * side > 0
    xs, ys = (xs[m], ys[m]) if side > 0 else (-xs[m][::-1], -ys[m][::-1])      # 都排成「往外走、往上」
    n = len(xs)
    if n < 16 or not np.ptp(ys) > 0:
        return []
    top, full = float(xs[-1]), float(np.ptp(ys))
    u, r = xs / top, np.abs(np.diff(ys, 2))
    raw = max(1.4826 * float(np.median(r)) / np.sqrt(6), 1e-5 * full)
    f = max(1, int(np.ceil(n / CELLS)))
    cut = n // f * f
    bx, by = u[:cut].reshape(-1, f).mean(axis=1), ys[:cut].reshape(-1, f).mean(axis=1)
    v = by / max(raw / np.sqrt(f), 1e-4 * full)
    N = len(bx)
    heads = _split(bx, v, gain)
    group = []                                               # 靠得很近的分界是同一個（跳上去的中間會多一小段）：[第一個, 最後一個]
    for h in heads[1:]:
        if group and h - group[-1][1] <= 4:
            group[-1][1] = h
        else:
            group.append([h, h])
    out, last = [], 0
    for k, (i, j) in enumerate(group):
        lo, hi = group[k - 1][1] if k else 0, group[k + 1][0] if k + 1 < len(group) else N
        w = max(3, min(max(i - lo, hi - j), N // 4))
        got = _two_lines(bx, v, i, j, lo, hi, w)
        if got is None:
            continue
        D, J, eD, eJ, steep = got                            # 高度差不到「斜率差 × 一格」：只是分界沒有剛好在格子上，不是跳
        jump = J > need * eJ and J > 1.5 * abs(D) * (bx[1] - bx[0]) and J * max(raw / np.sqrt(f), 1e-4 * full) > 0.004 * full
        if jump and j > i:                                   # 花了好幾格才上去的：前面那一段要是平的，不然只是慢慢彎的曲線最陡的地方
            d = np.diff(v[i - 1:j + 1])
            if float(np.convolve(d, np.ones(2), "valid").max() if len(d) > 1 else d.max()) < 0.5 * J and _bends(bx, v, i, i, max(last, i - max(12, N // 6)), j):
                continue
        if not jump:
            if not (D > need * eD and D > 0.1 * steep):
                continue
            if _bends(bx, v, i, j, lo, hi, firm):
                continue                                     # 慢慢彎的
        out.append((_where(u, ys / raw, float(bx[i - 1]), f, w * f, jump, lo * f, hi * f) * top, float(max(J / eJ, D / eD))))
        last = j
    sharp = _sharp(xs, ys / raw, 0.004 * full / raw)
    out = _with_sharp(xs, ys / raw, out, sharp, 4 * f * (xs[1] - xs[0]))
    own = {a for a, _h in sharp}
    for k in range(len(out) - 1, 0, -1):                     # 有點圓的轉變會分成「開始彎」和「真的跳上去」兩段：靠得很近（兩成以內）的算同一個，留最先的那一點（v2.178.0）
        if out[k][0] < 1.2 * out[k - 1][0] and out[k][0] - out[k - 1][0] < 0.08 * top and not (out[k][0] in own and out[k - 1][0] in own):
            out[k - 1:k + 1] = [(out[k - 1][0], max(out[k - 1][1], out[k][1]))]
    return out[-most:]


def _sharp(x, y, least):
    """一格就跳起來的地方（v2.207.0）→ [(跳之前的最後一點, 幾倍雜訊)…]：這一格往上的量是雜訊的十倍以上、比前面三格都大四倍以上、跳完沒有掉回來。
    合併成粗的格子再分段的找法分不開隔幾格的兩個轉折（接近 Tc 的 outer、inner），會挑到兩個中間；這種一格就跳的一眼就看得到，直接找。"""
    d = np.diff(y)
    if len(d) < 7:
        return []
    i = np.arange(3, len(d) - 2)
    before = np.max(np.abs(np.stack([d[i - 1], d[i - 2], d[i - 3]])), axis=0)
    stay = np.min(np.stack([y[i + 1], y[i + 2], y[i + 3]]), axis=0) - np.max(np.stack([y[i], y[i - 1], y[i - 2]]), axis=0)
    ok = (d[i] > max(10.0 * np.sqrt(2), least)) & (d[i] > 4 * before) & (stay > 0.5 * d[i])
    out = []
    for k in i[ok]:
        if not out or k - out[-1] > 3:                       # 剛好在格子上跳起來的：第一格小、第二格大，都算；是同一個，留第一格
            out.append(int(k))
    return [(float(x[k]), float(max(d[k:k + 3]) / np.sqrt(2))) for k in out]


def _with_sharp(x, y, out, sharp, near):
    """分段找到的 out 和一格就跳的 sharp 合起來：同一個的用 sharp 的位置（分段的常常拉偏幾格），沒有的補上。
    out 在 sharp 前面一點點、而且那中間已經離開裡面那條直線 → 真的先開始彎，留 out 的。"""
    out = list(out)
    for a, h in sharp:
        k = next((k for k, (b, _h) in enumerate(out) if -near <= b - a <= 0.5 * near and not any(b == c for c, _g in sharp)), None)
        if k is None:
            if not any(b == a for b, _h in out):
                out.append((a, h))
        else:
            i, j = int(np.searchsorted(x, out[k][0], side="right")), int(np.searchsorted(x, a, side="right"))
            if j - i >= 2 and i >= 6:
                p = slice(max(i - 12, 0), i)
                r = y[i:j] - np.polyval(np.polyfit(x[p], y[p], 1), x[i:j])
                if float(r.mean()) > 4.0 / np.sqrt(j - i) + 1.0:
                    continue
            out[k] = (a, max(out[k][1], h))
        out.sort()
    return out


def _bends(x, y, i, j, lo, hi, firm=True):
    """lo…i、j…hi 這一段是慢慢彎的？一條三次曲線和兩條直線參數一樣多：曲線的平方差沒有比直線大（10 倍雜訊變異數以上）= 慢慢彎的。點太少看不出來 → 當作不是。"""
    g = np.r_[lo:i, j:hi]
    if len(g) < 9:
        return False
    line = sum(float(((y[p] - np.polyval(np.polyfit(x[p], y[p], 1), x[p])) ** 2).sum()) for p in (slice(lo, i), slice(j, hi)))
    t = (x[g] - x[g[0]]) / max(x[g[-1]] - x[g[0]], 1e-300) * 2 - 1
    A = np.stack([np.ones_like(t), t, 2 * t * t - 1, 4 * t ** 3 - 3 * t], axis=1)
    q, _r = np.linalg.qr(A)
    e = y[g] - q @ (q.T @ y[g])
    return float((e ** 2).sum()) < line + (max(10.0, 0.5 * line) if firm else max(3.0, 0.1 * line))


def _rest(x, y, i, j):
    """i…j 這幾點擬合直線剩下的平方差。"""
    u, v = x[i:j] - x[i:j].mean(), y[i:j] - y[i:j].mean()
    return float(v @ v - (u @ v) ** 2 / max(float(u @ u), 1e-300))


def _where(x, y, a, f, w, jump, lo, hi):
    """粗的格子的分界 → 原本的哪一點：跳上去的 = 跳之前的最後一點；變陡的 = 裡外兩條直線的交點。"""
    k = int(np.searchsorted(x, a, side="right"))
    if jump:
        near = np.arange(max(k - 2 * f - 1, 0), min(k + 3 * f + 1, len(x) - 1))
        d = np.diff(y)[near]
        if d.max() > 8:                                      # 一格就跳上去，看得比雜訊大很多
            return float(x[near[int(np.flatnonzero(d >= 0.5 * d.max())[0])]])
        p, q = max(k - 2 * f - w, lo), min(k + 6 * f, hi)    # 花了好幾格、每一格都在雜訊裡（v2.178.0：以前挑到的是雜訊最大的那一格）：裡外各一條直線，分在哪裡剩下的最少
        cost = [_rest(x, y, p, i) + _rest(x, y, i, q) if i - p >= 3 and q - i >= 3 else np.inf for i in near + 1]
        return float(x[near[int(np.argmin(cost))]])
    out = w
    for _ in range(8):                                       # 分界偏了幾點，兩條線就會混到對面的點：用交點重新分一次
        got = _two_lines(x, y, k, k, lo, hi, w, out)
        if got is None or not got[0] > 0:
            break
        t = x[k - 1] - got[1] / got[0]
        if abs(t - a) > 5 * f * (x[1] - x[0]) + 0.25 * a:
            break
        new = int(np.argmin(np.abs(x - t))) + 1
        if new != k:
            k = new
            continue
        half = _two_lines(x, y, k, k, lo, hi, w, out // 2)   # 離開之後是彎的（弱連接：√(I² − Ic²)）：外面那條線越長，交點越偏裡面 → 還看得清楚就縮短再對一次
        if out < 16 or half is None or not half[0] > 12 * half[2]:
            break
        out //= 2
    return float(x[max(k - 1, 0)])


def near_kink(x, y, side, at, tol, inner=0.0, outer=np.inf, need=5.0):
    """已經知道大概在哪裡（相鄰溫度內插的位置 at ± tol）：那一小段裡最像轉折的地方（v2.178.0）→ (|x|, 高出雜訊幾倍) 或 None。
    inner、outer：同一邊前後那兩個轉折的位置，擬合不跨過去。範圍小，亂數剛好湊到的機會小很多，所以門檻比自己找的（6 倍）低；
    裡外兩段都用到底，不是只看旁邊幾點，雜訊大也分得出來。
    不給的：兩段都不是直線（中間還有別的轉折沒找到，會把位置拉歪）→ 窗縮一半再試；位置本身就分不清（前後 5 % 都一樣好）。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    xs, ys = _grid(*side_part(x, y, side))
    m = xs * side > 0
    xs, ys = (xs[m], ys[m]) if side > 0 else (-xs[m][::-1], -ys[m][::-1])
    n = len(xs)
    if n < 16:
        return None
    raw = max(1.4826 * float(np.median(np.abs(np.diff(ys, 2)))) / np.sqrt(6), 1e-5 * float(np.ptp(ys)))
    v = ys / raw
    lo, hi = int(np.searchsorted(xs, inner, side="right")), int(np.searchsorted(xs, outer))
    first, last = max(int(np.searchsorted(xs, at - tol)) + 1, lo + 3), min(int(np.searchsorted(xs, at + tol)) + 1, hi - 3)
    if last <= first:
        return None
    c = lambda a: np.concatenate([[0.0], np.cumsum(a)])      # noqa: E731
    xm, vm = xs - xs[lo:hi].mean(), v - v[lo:hi].mean()
    sums = [c(np.ones(n)), c(xm), c(vm), c(xm * xm), c(xm * vm), c(vm * vm)]
    i = np.arange(first, last)

    def rest(p, q):
        """p…q 這幾點擬合直線剩下的平方差（單位 σ²）。"""
        k, sx, sy, sxx, sxy, syy = (s[q] - s[p] for s in sums)
        return np.maximum(syy - sy ** 2 / k - (sxy - sx * sy / k) ** 2 / np.maximum(sxx - sx ** 2 / k, 1e-300), 0.0)
    w = max(10, n // 2)
    while w >= 10:
        p, q = max(int(at_i := np.searchsorted(xs, at)) - w, lo), min(int(at_i) + w, hi)      # 兩段的外緣固定，分界在中間移動：每個分界用的點一樣多，才能比
        ok = (i - p >= 3) & (q - i >= 3)
        if not ok.any():
            return None
        cost = np.where(ok, rest(np.full(len(i), p), i) + rest(i, np.full(len(i), q)), np.inf)
        k = int(np.argmin(cost))
        if cost[k] > 1.5 * (q - p):
            w //= 2
            continue
        same = xs[i[cost < cost[k] + 9.0] - 1]               # 一樣好的位置有多寬（3σ）
        if same[-1] - same[0] > 0.12 * at or i[k] in (first, last - 1):      # 最好的在範圍的邊上：真正的在外面
            return None
        D, J, eD, eJ, _steep = _two_lines(xs, v, int(i[k]), int(i[k]), p, q, n)
        here = float(xs[i[k] - 1])
        if J > need * eJ and J > 1.5 * abs(D) * (xs[1] - xs[0]):
            return here, float(J / eJ)
        if not D > need * eD:
            return None
        t = here - J / D
        return float(xs[int(np.argmin(np.abs(xs - (t if abs(t - at) <= tol else here))))]), float(D / eD)
    return None


def edge_gain(x, y, side, at, inner=0.0, outer=np.inf):
    """|x| = at 那裡「折一下」比「慢慢彎」好多少（v2.178.0）：前後那一段用三次曲線擬合的平方差 − 兩條直線的（參數一樣多，單位 = 雜訊變異數）。
    一個溫度的不準；好幾個溫度加起來，真的折的越加越大，慢慢彎的是負的。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    xs, ys = _grid(*side_part(x, y, side))
    m = xs * side > 0
    xs, ys = (xs[m], ys[m]) if side > 0 else (-xs[m][::-1], -ys[m][::-1])
    raw = max(1.4826 * float(np.median(np.abs(np.diff(ys, 2)))) / np.sqrt(6), 1e-5 * float(np.ptp(ys)))
    i = int(np.searchsorted(xs, at * (1 + 1e-9), side="right"))
    lo, hi = int(np.searchsorted(xs, inner, side="right")), int(np.searchsorted(xs, outer))
    w = min(i - lo, hi - i)
    if w < 6:
        return 0.0
    p, q, best = i - w, i + w, -np.inf
    t = np.linspace(-1, 1, 2 * w)
    Q, _r = np.linalg.qr(np.stack([np.ones_like(t), t, 2 * t * t - 1, 4 * t ** 3 - 3 * t], axis=1))
    v = ys[p:q] / raw
    e = v - Q @ (Q.T @ v)
    for k in range(max(i - w // 6, p + 3), min(i + w // 6 + 1, q - 2)):
        best = max(best, -(_rest(xs, ys / raw, p, k) + _rest(xs, ys / raw, k, q)))
    return float(e @ e + best)
