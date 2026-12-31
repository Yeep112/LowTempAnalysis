"""色圖上描一條線（v2.165.0，使用者 2026-12-27「把隨著磁場會變化的 Ic 描出來」）。

一張 0 → I 的 2D：每個磁場一條 V(I)。超導區的邊界（切換電流）會隨磁場移動；另外常有幾條不隨磁場變的橫線（引線、接點自己的轉變），
那些比要看的邊界亮很多，一列一列各自找最大值會跳到橫線上去。這裡把整張圖一起看：

  1. 每一列的候選 = 局部的峰，分數 = log(1 + 比雜訊高幾倍)；峰很高不會無限加分，才不會被一兩個特別亮的點拉走。
  2. 拿掉不隨磁場變的：同一個電流附近、六成以上的磁場都有峰 = 橫線，那幾格不算數（`static_band`）。
  3. 動態規劃（Viterbi）挑一條路：分數加起來最大、相鄰磁場的電流盡量接近。跳得再遠，代價也有上限（真的會一次跳幾十 μA）；
     看不到峰的磁場可以空著（不硬畫）。
只用 numpy。
"""
from __future__ import annotations

import numpy as np


def robust_sigma(v):
    """雜訊的大小：1.4826 × MAD（少數很大的值不影響）。"""
    v = np.asarray(v, float)
    v = v[np.isfinite(v)]
    return float(1.4826 * np.median(np.abs(v - np.median(v)))) if v.size else float("nan")


def _wide_max(A, wide):
    """每一列、每一格：左右 wide 格裡最大的。"""
    pad = np.pad(A, ((0, 0), (wide, wide)), mode="constant", constant_values=-np.inf)
    return np.max([pad[:, k:k + A.shape[1]] for k in range(2 * wide + 1)], axis=0)


def static_band(score, wide=None, high=2.0, share=0.6, seen=None):
    """哪些電流是「不隨磁場變」的亮線：大部分（share）的磁場在這個電流附近（左右 wide 格，預設是電流範圍的 1.5 %：
    橫線自己也會飄一點）都有明顯的峰。回傳每一格 True / False（連同左右一格）。
    seen[磁場, 電流]：哪些格子算數（電壓平掉之後的不算）：只跟這些磁場比（至少要四分之一的磁場）。"""
    score = np.asarray(score, float)
    if score.shape[0] < 5:
        return np.zeros(score.shape[1], bool)
    wide = wide or max(2, int(np.ceil(0.015 * score.shape[1])))
    hit = _wide_max(score, wide) >= high
    hit = np.mean(hit, axis=0) >= share if seen is None else np.sum(hit & seen, axis=0) >= share * np.maximum(np.sum(seen, axis=0), 0.25 * len(seen))
    pad = np.pad(hit, 1)
    return pad[:-2] | pad[1:-1] | pad[2:]


def _run_median(A, half):
    """每一列的移動中位數（左右各 half 格；兩端用比較短的窗）。"""
    pad = np.pad(A, ((0, 0), (half, half)), mode="edge")
    return np.median(np.lib.stride_tricks.sliding_window_view(pad, 2 * half + 1, axis=1), axis=2)


def peaks_score(D, half=12):
    """每一列的局部峰 → 分數 log(1 + 比旁邊高多少 / 那附近的雜訊)；不是峰的地方 = 0。D ≥ 0（例如 |dV/dI|）。
    高度、雜訊都看左右 half 格：超導區和正常態的底、雜訊差很多，不能整列用同一個。"""
    D = np.where(np.isfinite(D), D, 0.0)
    half = int(max(3, min(half, (D.shape[1] - 1) // 2)))
    up = D - _run_median(D, half)
    noise = 1.4826 * _run_median(np.abs(up), half)
    typ = float(np.median(noise[noise > 0])) if np.any(noise > 0) else 1.0
    noise = np.maximum(noise, 0.3 * typ)
    left = np.pad(D, ((0, 0), (1, 0)), constant_values=-np.inf)[:, :-1]
    right = np.pad(D, ((0, 0), (0, 1)), constant_values=-np.inf)[:, 1:]
    top = (D >= left) & (D > right) & (up > 0)
    return np.where(top, np.log1p(np.maximum(up, 0) / noise), 0.0)


def best_path(score, step=None, jump=1.6, need=1.6, gap=1.2):
    """每一列挑一格（或 −1 = 空著），整條分數最高。
    step：每差一格扣多少（預設：差到電流範圍的兩成就扣到頂）；jump：最多扣這麼多（允許真的跳）；
    need：分數要到多少才比「空著」好；gap：開始 / 結束空著各扣多少。"""
    score = np.asarray(score, float)
    n, m = score.shape
    step = step or 8.0 / max(m, 1)
    if not n or not m:
        return np.full(n, -1, int)
    j = np.arange(m)
    cost, none = -score[0], -need + 0.0
    keep = [(cost.copy(), none)]
    for i in range(1, n):
        fwd = np.minimum.accumulate(cost - step * j) + step * j                  # min_k cost[k] + step·|j − k|（O(m)）
        back = np.minimum.accumulate((cost + step * j)[::-1])[::-1] - step * j
        best = float(cost.min())
        cost, none = (np.minimum(np.minimum(np.minimum(fwd, back), best + jump), none + gap) - score[i],
                      min(none, best + gap) - need)
        keep.append((cost.copy(), none))
    out = np.full(n, -1, int)
    c, nn = keep[-1]
    k = int(np.argmin(c)) if c.min() < nn else -1
    for i in range(n - 1, -1, -1):
        out[i] = k
        if i == 0:
            break
        c, nn = keep[i - 1]
        if k < 0:
            q = int(np.argmin(c))
            k = q if c[q] + gap < nn else -1
        else:
            t = c + np.minimum(step * np.abs(j - k), jump)
            q = int(np.argmin(t))
            k = q if t[q] <= nn + gap else -1
    return out


def tidy(path, score, far=None, keep=2.0, win=3):
    """描出來的線：從最清楚的地方往兩邊走，走到訊號弱得和雜訊分不開就停（不硬接、不外插）。
    far：一次跳超過這麼多格就當成另一條線；keep：前後 win 列的平均分數至少要這麼高（只有雜訊時大約 1.4～1.8）。
    中間斷掉一小段（例如剛好穿過一條橫線）、另一頭一樣清楚的，兩段都留。"""
    path, score = np.array(path, int), np.asarray(score, float)
    n, m = score.shape
    out = np.full(n, -1, int)
    idx = np.flatnonzero(path >= 0)
    if not len(idx):
        return out
    far = far or max(12, int(0.15 * m))
    cut = np.flatnonzero((np.diff(idx) > 1) | (np.abs(np.diff(path[idx])) > far)) + 1
    good, sure = [], []                                        # 每一段裡夠清楚的部分；sure = 長度和清楚程度加起來（雜訊剛好排在一起的很小）
    for seg in np.split(idx, cut):
        if len(seg) < 2:
            continue
        q = score[seg, path[seg]] - np.minimum(24.0 / m * np.abs(np.diff(path[seg], prepend=path[seg][0])), 2.4)
        k = np.ones(min(2 * win + 1, len(seg)))
        mean = np.convolve(q, k, "same")[:len(q)] / np.convolve(np.ones(len(q)), k, "same")[:len(q)]
        if mean.max() < keep:
            continue
        lo = hi = int(np.argmax(mean))
        while lo > 0 and mean[lo - 1] >= keep:
            lo -= 1
        while hi < len(seg) - 1 and mean[hi + 1] >= keep:
            hi += 1
        if hi - lo >= win:
            good.append(seg[lo:hi + 1])
            sure.append(float(np.sum(q[lo:hi + 1] - 1.6)))
    if not good or max(sure) < 8.0:
        return out
    best = int(np.argmax(sure))
    out[good[best]] = path[good[best]]
    gap = max(6, int(0.08 * n))
    side = lambda seg, last: float(np.median(path[seg[-5:] if last else seg[:5]]))      # noqa: E731
    for step in (1, -1):                                       # 往兩邊接：隔得不遠、電流也接得上（只看頭尾那一個磁場的話，剛好是單獨突出的那一點，外面整段就丟掉了；v2.213.0）
        now, i = good[best], best + step
        while 0 <= i < len(good):
            nxt = good[i]
            a, b = (now[-1], nxt[0]) if step > 0 else (now[0], nxt[-1])
            if abs(b - a) > gap or min(abs(path[b] - path[a]), abs(side(nxt, step < 0) - side(now, step > 0))) > far:
                break
            out[nxt] = path[nxt]
            now, i = nxt, i + step
    return out


def bins(A, f):
    """每 f 格平均成一格（最後不足的丟掉）：電流點很密時先合起來看，雜訊小、也不會因為格子多就變慢。"""
    A = np.asarray(A, float)
    if f <= 1:
        return A
    k = A.shape[-1] // f * f
    B = A[..., :k].reshape(*A.shape[:-1], -1, f)
    ok = np.isfinite(B)
    with np.errstate(all="ignore"):
        return np.where(ok, B, 0.0).sum(axis=-1) / np.where(ok.any(axis=-1), ok.sum(axis=-1), np.nan)


def noise_of(V):
    """V 每一點的雜訊 σ（每一列二次差分的中位數；曲線本身的彎曲不算進去）。"""
    V = np.asarray(V, float)
    with np.errstate(all="ignore"):
        d = np.abs(np.diff(V, 2, axis=1))
        d = d[np.isfinite(d)]
    return float(1.4826 * np.median(d) / np.sqrt(6)) if d.size else float("nan")


def base_slope(g, V, noise):
    """超導段共同的斜率（串聯的電阻，Ω）：低電流那一段斜率最小的一群列；小到看不出來 → 0。
    先用最前面一成的點粗估，再用離開平台之前的六成擬合準一點。整張圖用同一個值：有一點電壓就是有電阻的那幾列才看得出來。"""
    g, V = np.asarray(g, float), np.asarray(V, float)
    n1 = max(8, int(0.1 * len(g)))
    if len(g) < 2 * n1 or not noise > 0:
        return 0.0
    x = g[:n1] - g[:n1].mean()
    y = V[:, :n1]
    y = y[np.isfinite(y).all(axis=1)]
    if len(y) < 5:
        return 0.0
    s = (y * x).sum(axis=1) / (x ** 2).sum()
    bent = np.std(y - y.mean(axis=1)[:, None] - s[:, None] * x, axis=1) > 2.0 * noise     # 這一段就已經有台階：不是一條直線，不能拿來估
    if bent.mean() > 0.5:
        return 0.0
    s = s[~bent]
    se = noise / np.sqrt((x ** 2).sum())
    if g[0] > max(3.0 * float(np.median(np.diff(g))), 0.02 * g[-1]) and np.percentile(s, 3) <= 3 * se:      # 不是從 0 開始掃：可能大多數的磁場一開始就有電阻，最平的那幾條才是超導的（v2.208.0）
        return 0.0
    low = s[s <= np.percentile(s, 10) + 3 * se]
    R = float(np.median(low))
    if R <= 3 * se / np.sqrt(len(low)):
        return 0.0
    at = leave_plateau(V - R * g, noise)
    at = np.where(at < 0, len(g), at)
    fits = [np.polyfit(g[:int(0.6 * j)], V[i, :int(0.6 * j)], 1)[0] for i, j in enumerate(at)
            if 0.6 * j >= 8 and np.isfinite(V[i, :int(0.6 * j)]).all() and j >= 0.15 * len(g)]
    return float(np.median(fits)) if len(fits) >= 3 else R


def leave_plateau(V, noise, k=6.0, hold=3, start=0):
    """每一列：從 I = 0 往外，V「剛開始離開平台」的那一格 = 離開前的最後一點（照原始的 V，不微分）；一直沒有離開 → −1。
    平台的高度 = 最前面幾點的中位數（放大器的零點每一列可以不一樣）。先找「確定離開了」：連續 hold 點都差 k × noise 以上、同一個方向；
    再往回走到平台上最後的位置（那一點和前面四點的平均還和平台分不開）——慢慢抬起來的，才不會跟著門檻往後跑。
    start：從第幾格開始看（使用者只要看某一段時，平台就用那一段的開頭）。"""
    V = np.asarray(V, float)
    n, m = V.shape
    out = np.full(n, -1, int)
    if m - start < hold + 3 or not np.isfinite(noise) or noise <= 0:
        return out
    n0 = max(3, min(int(0.03 * m), 12))
    with np.errstate(all="ignore"):
        base = np.nanmedian(V[:, start:start + n0], axis=1)
    up = V - base[:, None]
    sure = np.zeros((n, m), bool)
    for sg in (1, -1):
        hit = np.where(np.isfinite(up), sg * up > k * noise, False)
        w = np.lib.stride_tricks.sliding_window_view(hit, hold, axis=1).all(axis=2)
        sure[:, :w.shape[1]] |= w
    sure[:, :start] = False
    for i in np.flatnonzero(sure.any(axis=1)):
        j0 = int(np.argmax(sure[i]))
        z = V[i, start:j0]
        ok = np.isfinite(z)
        if ok.sum() < 6:                                       # 平台太短：沒有得修
            out[i] = max(j0 - 1, start)
            continue
        half = z[:max(n0, int(0.6 * len(z)))]
        z = np.where(ok, z - np.nanmean(half), 0.0)            # 平台的高度用整段的前六成重算一次（只用最前面幾點，誤差和要分的東西一樣大）
        c = np.cumsum(np.concatenate([[0.0], z]))
        j = np.arange(len(z))
        lo = np.maximum(j - 4, 0)
        size = j - lo + 1
        flat = np.flatnonzero((np.abs(c[j + 1] - c[lo]) / size <= 2.6 * noise / np.sqrt(size)) & (np.abs(z) <= 4.0 * noise))
        out[i] = start + (flat[-1] if len(flat) else 0)
    return out


def rise_score(V, noise, k=6.0, start=0, stop=None):
    """每一列、每一格：V 從這裡開始「抬了多少倍」（取對數；還在雜訊裡的算 1 倍）。一下子跳上去的分數高（最多 RISE_TOP），慢慢爬的每一格都很小。
    跳得再高也不加分（RISE_TOP）：很清楚的小台階和後面的大台階一樣重要。stop：這一格以上不看。→ (分數, 離平台多遠 |V − 平台|)。"""
    V = np.asarray(V, float)
    n, m = V.shape
    n0 = max(3, min(int(0.03 * m), 12))
    with np.errstate(all="ignore"):
        up = np.abs(V - np.nanmedian(V[:, start:start + n0], axis=1)[:, None])
    up = np.where(np.isfinite(up), up, 0.0)
    L = np.log(np.maximum(up / (k * noise), 1.0))
    pad = lambda q, a, b: np.pad(q, ((0, 0), (a, b)), mode="edge")      # noqa: E731
    before = np.max([pad(L, 2, 0)[:, 2 - q:2 - q + m] for q in range(3)], axis=0)          # 這一格和前面兩格裡最高的
    low3 = np.min([pad(L, 0, 2)[:, q:q + m] for q in range(3)], axis=0)                     # 從某一格起連續三格裡最低的（一個尖刺不算）
    out = np.zeros((n, m))
    for w, much in ((1, 1.0), (3, 0.8), (max(5, int(0.03 * m)), 0.6)):                      # 一格就跳上去、三格、一小段
        q = much * (pad(low3, 0, w)[:, w:w + m] - before)
        q[:, max((m if stop is None else int(stop)) - w - 2, 0):] = 0.0                      # 不能看到 stop（橫線）以上：那裡一定跳得很高
        out = np.maximum(out, q)
    out[:, :start] = 0.0
    return np.clip(out, 0.0, RISE_TOP), up


RISE_TOP = 2.1           # 一下子抬 8 倍（門檻的 8 倍 ≈ 雜訊的 50 倍）就算滿分


def leave_main(V, noise, k=6.0, start=0, stop=None, near=0.1):
    """每一列：V「主要跳上去」之前的最後一格（−1 = 沒有）。和 leave_plateau 一樣照原始的 V，但是整張圖一起看（v2.171.0，使用者 2026-12-27：
    「照原始的 V」在 Ic 很大的那一側亂跳）。那裡主要的跳變之前常常先有一點點慢慢抬起來的電壓，或放大器的零點在飄：只看「剛離開雜訊」，
    停在哪裡是看那一列的雜訊剛好多大，隔壁磁場就差上百 μA。這裡：
      1. 每一格算「從這裡開始抬了多少倍」（rise_score），用和 dV/dI 一樣的方法挑一條連續的線；
      2. 從那一格往回，還不到這次跳的 near（一成）都算平台上（沒有明顯一格跳上去的：0.3 成）——跳得很小、慢慢抬起來的地方比雜訊還小，就退到和雜訊分不開的地方（和 leave_plateau 一樣）。
    stop：每一列看到第幾格為止（不隨磁場變的橫線以上不看）。"""
    V = np.asarray(V, float)
    n, m = V.shape
    old = leave_plateau(V, noise, k=k, start=start)
    if m - start < 8 or not np.isfinite(noise) or noise <= 0:
        return old
    score, up = rise_score(V, noise, k, start, stop)
    path, n0 = best_path(score, need=0.1, gap=0.4), max(3, min(int(0.03 * m), 12))
    out = old.copy()
    for i in np.flatnonzero(path >= 0):
        j = int(path[i])
        w = max(5, int(0.03 * m))
        q = up[i, j:min(j + w + 1, m)]
        sharp = len(q) > 1 and np.max(np.diff(q)) > max(0.35 * (q[-1] - q[0]), 6.0 * noise)      # 一格就跳了三成五以上、比雜訊大很多
        if sharp:
            j += int(np.argmax(np.diff(q)))                     # 視窗裡真正跳的那一格
        else:                                                   # 慢慢抬起來：往前走到連續三點都比雜訊高的地方，再從那裡往回退
            hit = np.flatnonzero(np.lib.stride_tricks.sliding_window_view(up[i, j:min(j + w + 4, m)] > k * noise, 3).all(axis=1)) if j + 3 <= m else []
            j += max(int(hit[0]) - 1, 0) if len(hit) else 0
        high = (1.0 if sharp else 0.3) * float(np.median(up[i, min(j + 1, m - 1):min(j + 4, m)]))
        z = V[i, start:j + 1]
        good = np.isfinite(z)
        if good.sum() < 6:
            continue                                            # 平台太短：照 leave_plateau 的
        z = np.where(good, z - np.nanmean(z[:max(n0, int(0.6 * len(z)))]), 0.0)
        if sharp and (abs(z[-1]) <= max(4.0 * noise, near * high)
                      or abs(z[-1]) <= 0.25 * high and abs(z[-1] - float(np.median(z[-4:-1]))) < 0.15 * abs(float(up[i, min(j + 1, m - 1)] - up[i, j]))
                      and (bend(up[i, start:j + 1], noise, 3.0) or 1.0) < 0.5):      # 前面慢慢抬起來的有點高，可是跳的那一格比它陡很多：也是這裡（v2.208.0；以前會多退三、四格）
            out[i] = j                                          # 一格就跳上去、前一點還在平台上：就是它，不用再退
            continue
        c = np.cumsum(np.concatenate([[0.0], z]))
        q = np.arange(len(z))
        lo = np.maximum(q - 4, 0)
        size = q - lo + 1
        ok = np.flatnonzero((np.abs(c[q + 1] - c[lo]) / size <= np.maximum(2.6 * noise / np.sqrt(size), near * high)) & (np.abs(z) <= max(4.0 * noise, near * high)))
        out[i] = start + int(ok[-1]) if len(ok) else j
        if j - out[i] >= max(8, int(0.04 * m)):                              # 退了很遠：中間是跳之前慢慢抬起來的那一點點電壓，不是 Ic（v2.208.0）
            t = _knee(up[i], j, w, noise)
            out[i] = t if t > out[i] else out[i]
    return out


def bend(y, noise, k=6.0):
    """跳之前的那一段電壓（|V|，由小電流往大）是怎麼上來的：從開始有電壓到最後，走到一半的地方有幾成高（0 ~ 1；看不出來 → None）。
    慢慢抬起來的越來越陡（1.5 次方是三成多）；接面已經跳上去了的先陡後緩（一格就跳、照 RSJ 彎上去的都有六成以上）。v2.208.0。"""
    y = np.convolve(np.pad(np.asarray(y, float), 2, mode="edge"), np.ones(5) / 5, "valid") if len(y) >= 8 else np.zeros(3)
    end = float(np.median(y[-3:]))
    if not end > k * noise:
        return None
    low = np.flatnonzero(y < 0.1 * end)
    i0 = int(low[-1]) + 1 if len(low) else 0
    half = (i0 + len(y)) // 2
    return (float(np.median(y[half - 1:half + 2])) / end - 0.1) / 0.9 if len(y) - i0 >= 6 else None


def _knee(y, j, w, noise):
    """慢慢抬起來的電壓忽然變很陡的那一格：在 j 附近找轉得最急的地方；一小段裡抬不到四倍（本來就是慢慢彎上去的）→ −1。
    以前「先慢慢抬起來、再照 RSJ 彎上去」的樣品（沒有一格跳上去）會讀到剛抬起來的地方：真的 320 寫 152 μA。"""
    lo, hi = max(j - w, 3), min(j + w, len(y) - 4)
    if hi - lo < 3:
        return -1
    t = np.arange(lo, hi + 1)
    t = int(t[np.argmax(y[t + 3] - 2 * y[t] + y[t - 3])])
    base, after = float(np.median(y[max(t - 2, 0):t + 1])), float(np.median(y[min(t + w, len(y)) - 2:min(t + w, len(y)) + 1]))
    return t if after > 4.0 * max(base, 3.0 * noise) else -1


def before_peak(up, at, noise, part=0.25):
    """lock-in 量的 dV/dI（up：扣掉超導那一段的零點）：每一列從峰（第 at 格；−1 = 沒有）往回走到還沒抬起來的那一格 → 第幾格（−1 = 沒有）。
    和原始的 V「跳起來的前一點」同樣的意思；峰前面先有一點點電阻的不算（v2.208.0：以前寫成一開始有電阻的地方，真的 324 寫 140 μA）。"""
    out = np.full(len(at), -1)
    for i in np.flatnonzero(np.asarray(at) > 0):
        low = np.flatnonzero(up[i, :at[i]] <= max(part * up[i, at[i]], 4.0 * noise))
        out[i] = int(low[-1]) if len(low) else -1
    return out


def fixed_rows(at, m, wide=None, share=0.6):
    """六成以上的列都停在同一個地方（左右 wide 格）= 不隨磁場變的：回傳那幾列 True。at：每一列第幾格（−1 = 沒有）。"""
    at = np.asarray(at, int)
    ok = at >= 0
    if ok.sum() < 5:
        return np.zeros(len(at), bool)
    wide = wide or max(2, int(np.ceil(0.015 * m)))
    n = np.bincount(at[ok], minlength=m).astype(float)
    near = np.convolve(n, np.ones(2 * wide + 1), "same")
    j = int(np.argmax(near))
    return ok & (np.abs(at - j) <= wide) if near[j] >= share * len(at) else np.zeros(len(at), bool)
