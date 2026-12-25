"""峰的半高寬（FWHM）：找峰、量半高的左右兩點、判斷是不是被量測間隔限制（v2.143.0，使用者 2026-12-24「找尋這些 peak 的半高寬…以溫度對半高寬作圖」）。

全部用 SI 單位、和圖無關，分析頁（analysis1d/peak_width.py）和自我測試共用。
· 底：峰左右兩側各取一段的中位數，兩側不一樣高（超導 → 正常態）時左右各用自己的底
· 半高 = 底 + 峰高的一半；從峰頂往兩邊走，低於半高的地方內插出左右兩點
· 分辨率：理想的「一格跳上去」經過同樣的微分方法會變成多寬（width_of_step）；量到的寬度太接近它（limit_of）= 只知道「不超過這麼寬」"""
from __future__ import annotations

import numpy as np



def limit_of(res, dx):
    """量到的寬度小於這個 = 只知道「不超過」：很窄的峰剛好落在兩個量測點中間時會量成兩格寬（加上雜訊取 2.5 格）；有平滑時是分辨率的 1.6 倍。"""
    return max(2.5 * dx, 1.6 * res)


def noise_of(d, lag=1):
    """微分曲線的雜訊 σ：隔 lag 點相減的 MAD（峰、台階只佔少數點，不影響）。平滑過的資料相鄰幾點的雜訊是連在一起的，lag 要跟著變大。"""
    d = np.asarray(d, float)
    d = d[np.isfinite(d)]
    q = d[lag:] - d[:-lag]
    if len(q) < 5:
        return 0.0
    return float(1.4826 * np.median(np.abs(q - np.median(q))) / np.sqrt(2))


def _cross(x, d, k, step, level, low):
    """從峰頂 k 往 step（±1）走，低於 level 的位置（內插）。雜訊會讓曲線在半高附近來回跨好幾次：取第一次和最後一次的中間；
    低到 low（半高和底的中間）就不再往外看。回傳 (位置, 斜率)；走到底都沒有 → nan。"""
    i, first, last, s1 = k, None, None, np.nan
    while 0 <= i + step < len(x):
        j = i + step
        if d[i] >= level > d[j]:
            pos = float(x[i] + (d[i] - level) / (d[i] - d[j]) * (x[j] - x[i]))
            if first is None:
                first, s1 = pos, float(abs((d[i] - d[j]) / (x[j] - x[i])))
            last = pos
        if first is not None and d[j] < low:
            break
        i = j
    if first is None:
        return np.nan, np.nan
    pos = 0.5 * (first + last)
    m = np.abs(x - pos) <= 0.25 * abs(x[k] - pos)               # 點夠多時斜率用一小段的直線（相鄰兩點的斜率大多是雜訊）
    if m.sum() >= 4:
        s1 = max(abs(float(np.polyfit(x[m] - pos, d[m], 1)[0])), 1e-300)
    return pos, s1


def _top_of(x, d, k, x1, x2, level):
    """峰頂的高度：半高以上有 9 點以上時，用上面那一截的拋物線（最高的那一點會被雜訊墊高）；點少就用最高點。"""
    m = (x >= x1) & (x <= x2)
    cut = level + 0.5 * (d[k] - level)
    n = m & (d >= cut) & (np.abs(x - x[k]) <= 0.4 * (x2 - x1))
    if m.sum() < 9 or n.sum() < 5:
        return float(d[k]), 0
    n = np.abs(x - x[n].mean()) <= 0.36 * (x2 - x1)             # 固定一段（不挑高的點，不然又偏高）
    c = np.polyfit(x[n] - x[k], d[n], 2)
    if not c[0] < 0:
        return float(d[k]), 0
    t = float(c[2] - c[1] ** 2 / (4 * c[0]))
    return (t, int(n.sum())) if np.isfinite(t) and level < t <= d[k] * 1.05 else (float(d[k]), 0)


def _side_base(x, d, x_c, w, side, dx):
    """半高點外面 2～6 個寬度（至少 8 點）那一段的中位數。"""
    near, far = x_c + side * 2 * w, x_c + side * (2 * w + max(4 * w, 8 * dx))
    m = (x >= min(near, far)) & (x <= max(near, far))
    if m.sum() < 3:                                        # 靠近掃描的盡頭：有多少用多少
        m = (x <= near) if side < 0 else (x >= near)
        if m.sum() < 2:
            return np.nan
    return float(np.median(d[m]))


def measure(x, d, k, base="auto", sigma=None, res=None):
    """第 k 點是峰頂 → dict(x0, top, b1, b2, height, l1, l2, x1, x2, fwhm, err, limited, res, area)。量不到 → fwhm = nan。
    左右兩側的底不一樣高（超導 → 正常態）時，左右各用自己的底加半個峰高（l1、l2），寬度才不會偏窄。"""
    x, d = np.asarray(x, float), np.asarray(d, float)
    dx = float(np.median(np.diff(x))) if len(x) > 1 else np.nan
    res = dx if res is None else res
    sigma = noise_of(d, max(1, int(round(res / dx)))) if sigma is None else sigma
    top, x0 = float(d[k]), float(x[k])
    zero = base == "zero"
    left, right = d[max(k - 40, 0):max(k - 1, 0)], d[k + 2:k + 41]
    b1 = 0.0 if zero else float(np.median(left)) if len(left) else np.nan
    b2 = 0.0 if zero else float(np.median(right)) if len(right) else np.nan
    b1, b2 = (b2 if np.isfinite(b2) else 0.0) if not np.isfinite(b1) else b1, (b1 if np.isfinite(b1) else 0.0) if not np.isfinite(b2) else b2
    out = dict(x0=x0, top=top, b1=b1, b2=b2, height=top - 0.5 * (b1 + b2), l1=np.nan, l2=np.nan, x1=np.nan, x2=np.nan, fwhm=np.nan,
               err=np.nan, limited=False, res=float(res), dx=dx, area=np.nan)
    s1 = s2 = np.nan
    n_top = 0
    for _ in range(8):
        h = top - 0.5 * (b1 + b2)
        l1, l2 = b1 + h / 2, b2 + h / 2
        if not h > 0 or not d[k] > max(l1, l2):
            return out
        x1, s1 = _cross(x, d, k, -1, l1, b1 + h / 4)
        x2, s2 = _cross(x, d, k, +1, l2, b2 + h / 4)
        w = x2 - x1
        out.update(top=top, b1=b1, b2=b2, height=h, l1=l1, l2=l2, x1=x1, x2=x2, fwhm=w)
        if not np.isfinite(w) or not w > 0:
            out["fwhm"] = np.nan
            return out
        n1, n2 = (b1, b2) if zero else (_side_base(x, d, x1, w, -1, dx), _side_base(x, d, x2, w, +1, dx))
        n1, n2 = n1 if np.isfinite(n1) else b1, n2 if np.isfinite(n2) else b2
        nt, n_top = _top_of(x, d, k, x1, x2, 0.5 * (l1 + l2))
        done = max(abs(n1 - b1), abs(n2 - b2), abs(nt - top)) < 1e-3 * h
        b1, b2, top = n1, n2, nt
        if done:
            break
    # 半高點的誤差：雜訊 / 斜率（各自）＋ 半高本身的誤差（峰頂的雜訊，兩邊一起動）＋ 峰只有幾點寬時的取樣誤差
    st = 0.5 * sigma / np.sqrt(max(n_top / 2.0, 1.0))
    w = out["fwhm"]
    out["err"] = float(np.sqrt((sigma / s1) ** 2 / 2 + (sigma / s2) ** 2 / 2 + (st * (1 / s1 + 1 / s2)) ** 2 + dx ** 2 / 12 * min(1.0, 2 * dx / w) ** 2))
    out["limited"] = bool(w < limit_of(res, dx))
    m = (x >= out["x1"] - w) & (x <= out["x2"] + w)
    y = d[m] - np.interp(x[m], [out["x1"], out["x2"]], [out["b1"], out["b2"]])
    out["area"] = float(np.sum(0.5 * (y[1:] + y[:-1]) * np.diff(x[m]))) if m.sum() > 1 else np.nan
    return out


def nice_down(v):
    """不超過 v 的 1、2、5 × 10ⁿ（量測時好填的間隔）。"""
    if not v > 0 or not np.isfinite(v):
        return np.nan
    e = 10.0 ** np.floor(np.log10(v) + 1e-9)
    return float(e * max(k for k in (1, 2, 5) if k * e <= v * (1 + 1e-9)))


def rescan(m, x_min, x_max, finer=5.0):
    """峰只有一兩格寬時建議的重掃：dict(a, b, step, n)（SI）。m = measure() 的結果；x_min、x_max = 這次掃到哪裡，不會建議超出去。
    間隔 = 現在的 1/finer 以下、取好填的數字；範圍 = 峰的左右各 6 個（量到的）寬度，峰兩側的底才量得到。"""
    dx, w = float(m["dx"]), float(m["fwhm"])
    step = nice_down(dx / finer)
    if not np.isfinite(step) or not np.isfinite(w):
        return None
    half, grid = 6 * max(w, dx), 5 * step
    a = max(np.floor((m["x0"] - half) / grid) * grid, np.ceil(x_min / step - 1e-6) * step)
    b = min(np.ceil((m["x0"] + half) / grid) * grid, np.floor(x_max / step + 1e-6) * step)
    if not b > a:
        return None
    return dict(a=float(a), b=float(b), step=step, n=int(round((b - a) / step)) + 1)


def rescan_all(rows):
    """[(名稱, rescan 結果)…] → 全部共用一段時的設定（間隔取最小的）。同一邊的峰才放在一起。"""
    g = [r for _n, r in rows if r]
    if not g:
        return None
    a, b, step = min(r["a"] for r in g), max(r["b"] for r in g), min(r["step"] for r in g)
    return dict(a=a, b=b, step=step, n=int(round((b - a) / step)) + 1)


def width_of_step(deriv, dx, n=201):
    """分辨率：一格之內跳上去的台階，經過同樣的微分 deriv(x, y) → (x, d) 之後峰的半高寬。相鄰點差分 = 一格；平滑越多越寬。"""
    x = (np.arange(n) - n // 2) * float(dx)
    y = np.where(np.arange(n) > n // 2, 1.0, 0.0) * float(dx)
    try:
        xd, d = deriv(x, y)
        got = measure(xd, d, int(np.argmax(d)), base="zero", sigma=0.0, res=dx)["fwhm"]
        return float(max(got, dx)) if np.isfinite(got) else float(dx)
    except Exception:
        return float(dx)


def candidates(x, d, lo=-np.inf, hi=np.inf, need=8.0, sigma=None):
    """範圍裡明顯的峰（突出程度 ≥ need × 雜訊；不和別的峰比高低：旁邊常有高幾十倍的峰）→ 峰頂的序號（由左到右）。"""
    from .lazy import find_peaks
    x, d = np.asarray(x, float), np.asarray(d, float)
    sigma = noise_of(d) if sigma is None else sigma
    m = (x >= lo) & (x <= hi)
    if m.sum() < 3:
        return np.array([], int)
    thr = max(need * sigma, 1e-3 * float(np.max(d[m]) - np.median(d[m])), 1e-300)
    idx, _ = find_peaks(d, prominence=thr)
    return idx[(x[idx] >= lo) & (x[idx] <= hi)]


def clear_ones(x, d, idx, ratio=0.3):
    """裡面真的像峰的：比旁邊（左右 5～25 點）較高的那一側再高出 ratio 倍以上。台階的邊緣、背景上的小凸起會被去掉；全部都不夠 → 原樣回傳。"""
    keep = []
    for k in idx:
        s = [np.median(q) for q in (d[max(k - 25, 0):max(k - 4, 0)], d[k + 5:k + 26]) if len(q) >= 3]
        b = max(s) if s else 0.0
        if d[k] - b >= ratio * abs(b):
            keep.append(k)
    return np.array(keep, int) if keep else np.asarray(idx, int)


def nearest_top(x, d, at, reach):
    """手動指的位置附近（± reach）最高的那一點。"""
    m = np.flatnonzero(np.abs(np.asarray(x) - at) <= reach)
    if not len(m):
        return int(np.argmin(np.abs(np.asarray(x) - at)))
    return int(m[np.argmax(np.asarray(d)[m])])


def local_noise(x, d, a, b, min_pts=30):
    """範圍 a～b 附近的雜訊（左右各多看一個範圍的寬度，至少 min_pts 點）。
    整條曲線的雜訊常常是外面那一段（進了正常態、雜訊大）決定的；中間安靜的地方有小峰時，要用附近的雜訊判斷它明不明顯
    （v2.149.0：旁邊有高十幾倍的峰、外面雜訊大幾十倍時，用整條的雜訊判斷就找不到矮的那個）。"""
    x, d = np.asarray(x, float), np.asarray(d, float)
    w = max(float(b - a), 0.0)
    m = (x >= a - w) & (x <= b + w)
    if m.sum() < min_pts and len(x):
        k = np.argsort(np.abs(x - 0.5 * (a + b)), kind="stable")[:min_pts]
        m = np.zeros(len(x), bool)
        m[k] = True
    s = noise_of(d[m])
    return s if s > 0 else noise_of(d)


def pick_in(x, d, a, b, need=8.0, prev=None):
    """使用者框的範圍 a～b 裡要比的那個峰 → 峰頂的序號；裡面沒有夠明顯的峰 → None（這個溫度沒有這個峰，也是一種結果）。
    明不明顯：突出程度 ≥ need × 範圍附近的雜訊（local_noise）；不和整條、也不和別的峰比高低。
    裡面有好幾個 → 最突出的；prev（上一個溫度這個峰的位置）有給時，突出程度有最大那個一半以上的裡面挑離 prev 最近的。"""
    from .lazy import find_peaks
    x, d = np.asarray(x, float), np.asarray(d, float)
    if ((x >= a) & (x <= b)).sum() < 3:
        return None
    sigma = local_noise(x, d, a, b)
    idx, props = find_peaks(d, prominence=max(need * sigma, 1e-300))
    keep = (x[idx] >= a) & (x[idx] <= b)
    idx, prom = idx[keep], np.asarray(props["prominences"])[keep]
    if not len(idx):
        return None
    if prev is not None:
        near = prom >= 0.5 * prom.max()
        return int(idx[near][np.argmin(np.abs(x[idx[near]] - prev))])
    return int(idx[np.argmax(prom)])


def track_in(curves, a, b, manual=None, need=8.0):
    """框的範圍 a～b 裡，每個溫度挑同一個峰（由低溫到高溫）。回傳每條的峰頂序號（那個溫度沒有 → None）。
    manual = {第幾條: 位置 或 None（這筆不要）}，和 track 一樣。"""
    out, prev = [], None
    for i, (x, d) in enumerate(curves):
        if manual and i in manual:
            at = manual[i]
            dx = float(np.median(np.diff(x))) if len(x) > 1 else 0.0
            k = None if at is None else nearest_top(x, d, at, 3 * dx)
        else:
            k = pick_in(x, d, a, b, need, prev)
        out.append(k)
        if k is not None:
            prev = float(x[k])
    return out


def track(curves, side, rule="inner", manual=None, reach=0.35, lo=None, hi=None, need=8.0):
    """每個溫度挑同一個峰。curves = [(x, d)…]（由低溫到高溫），side = +1 / −1。回傳每條的峰頂序號（沒有 → None）。
    rule = "inner"：最低溫挑最靠近 0 的明顯峰，之後挑離上一個溫度最近的（跑太遠就當作沒有）；"max"：範圍裡最高的。
    manual = {第幾條: 位置 或 None（這筆不要）}。"""
    out, prev = [], None
    a = -np.inf if lo is None else lo
    b = np.inf if hi is None else hi
    a, b = (max(a, 0.0), b) if side > 0 else (a, min(b, 0.0))
    for i, (x, d) in enumerate(curves):
        dx = float(np.median(np.diff(x))) if len(x) > 1 else 0.0
        if manual and i in manual:
            at = manual[i]
            k = None if at is None else nearest_top(x, d, at, 3 * dx)
        else:
            c = candidates(x, d, a, b, need)
            if rule != "max":
                c = clear_ones(x, d, c)
            if not len(c):
                k = None
            elif rule == "max":
                k = int(c[np.argmax(d[c])])
            elif prev is None:
                k = int(c[np.argmin(np.abs(x[c]))])
            else:
                j = int(c[np.argmin(np.abs(x[c] - prev))])
                k = j if abs(x[j] - prev) <= max(reach * abs(prev), 10 * dx) else None
        out.append(k)
        if k is not None:
            prev = float(x[k])
    return out
