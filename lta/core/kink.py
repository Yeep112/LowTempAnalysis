"""轉折點（v2.155.0）：從 X = 0 往外，第一個斜率突然改變的地方，標在「剛開始跳起來的那一點」。

使用者 2026-12-26：「轉折點的定義是第一個斜率改變量最大的點」，看圖之後說明「剛開始跳起來那個點」——
也就是平台的最後一點（起跳點），不是跳變的中間，也不是「|V − V(0)| 第一次超過門檻」（那個位置會跟著門檻跑）。
畫面上畫的可以是 V（order = 0）、dV/dI（order = 1）或 d²V/dI²（order = 2）：都換成同一個量 d²V/dI² 來找，標在同一個 X。

分兩步：
  1. 哪一個：平滑 5 點後的 |d²V/dI²| 從 0 往外第一個「夠明顯」的峰。夠明顯 =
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
    if "d²" in low or "d^2" in low or "d2" in low[:3]:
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


def first_kink(x, y, side=1, order=0, need=8.0, frac=0.0, smooth=5, x0=0.0):
    """從 x0 往 side（+1 / −1）那一邊走，第一個夠明顯的轉折的起跳點。回傳 dict 或 None：
    x, y：起跳點；mid：那個轉折平滑後的中心；how：起跳點怎麼定的——"sharp" 逐點、"band" 平台直線（雜訊大、轉折緩）、
    "mid" 平滑後的前緣重心（最不準，會差兩格左右）；sharp = (how == "sharp")；
    strength：那個峰的 |d²V/dI²|；noise：這一邊的雜訊；top：這一邊最大的；n：這一邊夠明顯的有幾個。"""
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
    a = np.abs(di - np.median(di[ui]))
    noise = 1.4826 * float(np.median(a[ui]))
    if not np.isfinite(noise) or noise <= 0:
        pos = a[ui & (a > 0)]
        noise = float(pos.min()) if len(pos) else 0.0
    if noise <= 0:
        return None
    # 完全沒有雜訊的直線，微分兩次只剩浮點數的誤差（1e-17 那種）：比它高幾倍不算數。要有曲線本身大小的十億分之一
    step = float(np.median(np.diff(xs)))
    floor = 1e-9 * float(np.ptp(ys)) / (step ** max(2 - int(order), 0)) if step > 0 else 0.0
    hot = np.flatnonzero(ui & (a >= max(float(need) * noise, floor)))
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
    peaks = [(g, float(a[g].max())) for g in groups]
    top = max(s for _g, s in peaks)
    for g, s in peaks:
        if s < float(frac) * top:
            continue
        w, xw = a[g[0]:g[-1] + 1], xi[g[0]:g[-1] + 1]
        w = np.where(w >= 0.5 * s, w, 0.0)
        mid = float(np.sum(w * xw) / np.sum(w))
        sign = np.sign(di[g[0]] - np.median(di[ui]))         # 前緣：這一群最前面、同一個方向的那幾點（斜率開始變的地方）
        lead = [g[0]]
        for k in g[1:]:
            if np.sign(di[k] - np.median(di[ui])) != sign:
                break
            lead.append(k)
        s1 = float(a[lead].max())
        wl = np.array([a[k] if a[k] >= 0.5 * s1 else 0.0 for k in lead])
        xk, how = float(np.sum(wl * xi[lead]) / np.sum(wl)), "mid"
        r = np.abs(_raw(xi, yi, order))
        sig = 1.4826 * float(np.median(r[ui])) if ui.any() else 0.0
        lo, hi = max(lead[0] - edge, 0), min(lead[-1] + edge, len(xi) - 1)
        win = np.where(ui[lo:hi + 1], r[lo:hi + 1], 0.0)
        if len(win) and win.max() > 0 and win.max() >= 4.0 * sig:
            first = np.flatnonzero(win >= max(0.25 * win.max(), 4.0 * sig))
            xk, how = float(xi[lo + int(first[0])]), "sharp"
        else:
            # 畫的是 V：折線的交點；畫的是 dV/dI（或 d² 積分一次）：直接看台階，不積分回 V（積分會把雜訊累積成慢慢飄的假訊號）
            o = int(order)
            xb = _band_onset(xi, _integrate(xi, yi, max(o - 1, 0)), ui, lead[0], g[-1], edge, step=o >= 1)
            if xb is not None:
                xk, how = xb, "band"
        return dict(x=xk, y=float(np.interp(xk, xs, ys)), mid=mid, how=how, sharp=how == "sharp",
                    strength=s, noise=noise, top=top, n=len(peaks))
    return None
