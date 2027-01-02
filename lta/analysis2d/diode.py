"""二極體效應（JDE）：I⁺、I⁻、ΔI 對磁場（v2.181.0，使用者 2026-12-28）。

「單純提取出 I>0 以及 I<0 描點畫出 Ic 與 B 的關係圖……根據特定磁場找出 I difference 與磁場關係圖，我懷疑現在這個樣品有 JDE」
「不對 I<0 做翻轉，直接作圖；delta I 是直接將 I+ 減去 I−，不用將 I− 取絕對值」

描點和「描出隨磁場變的 Ic」同一套（手動移過、排除的也共用）。I⁻ 一律保留負號：
  · 上：I⁺、I⁻ 對磁場，只有點，不翻轉
  · 中：ΔI = I⁺ − I⁻（= 兩邊大小相加）：超導的範圍有多寬，一定是正的，看不出正負一不一樣大
  · 下：I⁺ + I⁻（= I⁺ − |I⁻|，文獻寫 ΔIc）：正負不對稱多少，看 JDE 用這個。虛線 = 磁場反過來也不變號的那一部分
  · 拆法：以 B₀ 為中心，不對稱 A 的反號部分 =〔A(B₀+b) − A(B₀−b)〕/2、不變的部分 =〔A(B₀+b) + A(B₀−b)〕/2。
    時間反轉要求 I⁺(B) = −I⁻(−B)，所以 A 只能反號；不變的那一部分才是零磁場也會有的二極體效應。
  · B₀ 沒有填就用「正負反過來疊得最合」的中心——這是假設正負對稱找出來的，會把不變的部分壓到最小，不能拿來證明沒有零磁場的二極體效應；知道真正的零磁場就自己填。
  · 不用知道零磁場在哪裡的判斷：兩邊大小的**最大值**一定一樣大（殘留磁場只會把整條線左右移）。最大值不一樣大 = 有不變號的部分。
  · 跳點（v2.187.0，`_jumps.py`）：ΔI 突然高一截、低一截，常常是 I⁺ 和 I⁻ 各在一個磁場跳一次。標出來，再看正負對不對稱：對得上才像樣品的。
  · 兩個圓頂的距離：兩邊最大值七成的高度量中間的位置。電流自己的磁場造成的話，距離會跟著 Ic 變小（三個以上的溫度會畫出來）。

程式裡：p = I⁺、n = |I⁻|（都是正的）、d = p − n = I⁺ + I⁻（不對稱）、w = p + n = I⁺ − I⁻（ΔI）。
"""
from __future__ import annotations

import numpy as np

from ..core.registry import P, Result, analysis
from ._common import load_view, near_T, to_float
from ..core.common import fmt_T
from ..analysis1d._common import crossed, dot
from ..core import fridgelog as FL, gapless as GL, hues as HU, jdeplan as JP, leftout as LO, limits as LM, measurement as M, onescan as OS, oneway as OW, rounds as RD, stylekey as SK, tpower as TP, wave as WV
from . import _izero as I0
from . import _jumps as J
from . import _least as LE
from . import _average as AV
from . import _both_map as BM
from . import _leave as LV
from . import _passes as PA
from . import _controls as CT
from . import _merge as MG
from . import _reading as RE
from . import _small as SM
from . import _strict as X
from . import _twoway as TW
from . import _temps as TM
from . import _pages as PG
from . import ic_trace as T

NAME = "二極體效應 JDE（I⁺、I⁻、ΔI 對磁場）"
BY = ["原始的 V（剛離開零電壓）", "dV/dI 的峰（描不到的磁場用原始的 V 補）"]
MAP_T = 5                # 幾個溫度以上才給「不對稱的色圖」（少的話看線就好）
LEVEL = 0.7              # 圓頂的位置：最大值的幾成
MIX = 1.4                # 不變號的比雜訊大這麼多倍、又有反號的一半以上 → 不能說「都是磁場造成的」
FEW_B = 5                # 幾個磁場以上才描得出線
SHARE = 0.05             # 和 0 分得出來的磁場至少要佔幾成，才說有二極體效應
SURE = 2.0               # 不對稱要超過誤差的幾倍，才說和 0 分得出來（編的樣品：2 倍約九成五）
ALONE = "最大的地方是單獨突出的一點，只有那個磁場這樣（見文字結果最上面）：刪掉那一點，最大值會不一樣"
TWO_KINDS = "那個磁場一邊先跳一小步，可是另一邊到同樣的電流，電壓也已經離開 0：拿一小步減另一邊主要的跳，差會看起來特別大。「用哪一個 Ic」改成主要跳上去的再看一次"
BARS = "±：每一趟差多少"
COOLED = "正、負兩張不是同一次降溫量的：磁通卡的位置不同也會有這個差，不能當成二極體效應"


# ---------------------------------------------------------------- 算（電流 A、磁場 = 資料的單位）
def side_line(q, by):
    """一邊的描線 → 每個磁場一個 Ic（描不到 = NaN）。"""
    return np.array(q["v"]) if by == BY[0] else np.where(np.isfinite(q["d"]), q["d"], q["v"])


def other_line(q, by):
    """side_line 換成另一種 Ic（v2.205.0）：分得出兩種的磁場用另一種，其他磁場一樣。"""
    y = side_line(q, by)
    if not SM.has(q):
        return y
    return np.where(q["two"], q["other_v"] if by == BY[0] else np.where(np.isfinite(q["other_d"]), q["other_d"], q["other_v"]), y)


def second_pair(a, b, by):
    """一對換成另一種 Ic → dict(w = ΔI, d = I⁺ + I⁻, on = 和現在畫的不一樣的磁場)；兩邊都只有一種、或有一邊的第二個不隨磁場變（沒有畫）→ None。"""
    if not (SM.has(a) or SM.has(b)) or any(SM.has(q) and not SM.shown(q) for q in (a, b)):
        return None
    p, n = other_line(a, by), differ(a["B"], None, b["B"], other_line(b, by))
    w = side_line(a, by) + differ(a["B"], None, b["B"], side_line(b, by))
    on = np.isfinite(p + n) & ~(np.abs(p + n - w) < 1e-12)
    return dict(w=p + n, d=RE.minus(p, n), on=on, use=next(q for q in (a, b) if SM.has(q))["use"]) if on.any() else None


def reading(q, by):
    """side_line 那條線 → (校正還要加多少, ± 多少)，和 T.reading 一樣，兩種描法照用到的那一種。"""
    (av, ev), (ad, ed) = T.reading(q, "v"), T.reading(q, "d")
    use = np.ones(len(q["B"]), bool) if by == BY[0] else ~np.isfinite(q["d"])
    return np.where(use, av, ad), np.where(use, ev, ed)


def used(q, by):
    """side_line 每一點用的是哪一種描法（"v"／"d"）。"""
    return np.where(np.isfinite(q["v"]), "v", "d") if by == BY[0] else np.where(np.isfinite(q["d"]), "d", "v")


def differ(Ba, a, Bb, b):
    """I⁺(Ba)、|I⁻|(Bb) → 在 Ba 上的 |I⁻|（磁場不一樣才內插；描不到的旁邊不硬接）。"""
    ok = np.isfinite(b)
    if ok.sum() < 2:
        return np.full(len(Ba), np.nan)
    here = np.interp(Ba, Bb[ok], b[ok], left=np.nan, right=np.nan)
    hole = np.interp(Ba, Bb, ok.astype(float), left=0.0, right=0.0) < 0.999
    return np.where(hole, np.nan, here)


def split(B, d, c):
    """ΔI(B) 以 c 為中心拆成兩部分 → (反號的, 不變號的)，都在 B 上；對面那個磁場沒量到的 = NaN。"""
    ok = np.isfinite(d)
    if ok.sum() < 4:
        z = np.full(len(B), np.nan)
        return z, z.copy()
    other = differ(2 * c - B, d, B, d)
    return (d - other) / 2, (d + other) / 2


def dome(B, y):
    """圓頂的中間在哪個磁場：最外面兩個「最大值七成」的地方的中點（左右都要掉到七成以下才算）→ 磁場或 NaN。"""
    ok = np.isfinite(y)
    if ok.sum() < 5:
        return np.nan
    b, v = B[ok], y[ok]
    lv, k = LEVEL * float(np.max(v)), int(np.argmax(v))
    hi = np.flatnonzero(v >= lv)
    lo_, hi_ = hi[0], hi[-1]
    if lo_ == 0 or hi_ == len(v) - 1 or not lo_ <= k <= hi_:
        return np.nan
    cross = lambda i, j: b[i] + (b[j] - b[i]) * (lv - v[i]) / (v[j] - v[i]) if v[j] != v[i] else b[i]      # noqa: E731
    return 0.5 * (cross(lo_ - 1, lo_) + cross(hi_ + 1, hi_))


noise = RE.scatter      # 一條描線點和點之間的跳動


def measure(a, b, by, zero=None):
    """一對正負 → dict(B, p = I⁺, n = |I⁻|, d = I⁺ + I⁻（不對稱）, w = I⁺ − I⁻（ΔI）, eta, c = 中心, given = 自己填的嗎, err, odd, even, R_odd、R_even = 均方根, floor = 分得出來的最小差, sep = 兩個圓頂的距離, top)。"""
    B, p = a["B"], side_line(a, by)
    y = side_line(b, by)
    n = differ(B, p, b["B"], y)
    d = RE.minus(p, n)
    with np.errstate(divide="ignore", invalid="ignore"):
        eta = d / np.where(p + n > 0, p + n, np.nan)
    step = float(max(np.median(np.diff(a["g"])), np.median(np.diff(b["g"]))))
    fl = T.best_flip(B, p, b["B"], y, scale=a["out"] != b["out"])
    c = zero if zero is not None else fl["B0"] if fl else np.nan
    lost = None if np.isfinite(c) else (b["B"], y)                          # 中心找不到：文字結果說為什麼（v2.208.0）
    odd, even = split(B, d, c) if np.isfinite(c) else (np.full(len(B), np.nan),) * 2
    rms = lambda v: float(np.sqrt(np.nanmean(v ** 2))) if np.isfinite(v).any() else np.nan      # noqa: E731
    half = 0.5 * step * max(a.get("shrink", 1.0), b.get("shrink", 1.0))      # 平均過的：半格電流也跟著 ± 變小（v2.196.0）
    floor = max(half, float(np.hypot(noise(p), noise(y))) / np.sqrt(2))
    up, down = (SM.real_jumps(q_, MG.jumps(q_, lambda q: side_line(q, by), step)) for q_ in (a, b))
    lo, hi = float(max(B.min(), b["B"].min())), float(min(B.max(), b["B"].max()))
    (ap, ep), (an, en) = reading(a, by), reading(b, by)
    an, en = (np.interp(B, b["B"], x) for x in (an, en))
    we, wide, near = np.hypot(ep, en), p + n + ap + an, np.abs(B[:, None] - b["B"][None, :]).argmin(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):                     # 不對稱、η 校正後的值和 ±（v2.192.0）
        dc = RE.minus(p + ap, n + an)
        ec = dc / np.where(wide > 0, wide, np.nan)
        ee = 2.0 * np.hypot((n + an) * ep, (p + ap) * en) / np.where(wide > 0, wide, np.nan) ** 2
        de = np.hypot(ep, en)
        if AV.paired(a, b):                                                  # 每一趟都輪流量的：一起飄的溫度相減抵消，不對稱的 ± 比 ΔI 的小（v2.225.0）
            kinds_ = {k_: AV.odd_error(a, b, k_, ep, en) for k_ in ("v", "d") if "offs_" + k_ in a and "offs_" + k_ in b}
            use_ = used(a, by)
            de = np.where(use_ == "v", kinds_.get("v", de), kinds_.get("d", de))
            ee = np.where(np.isfinite(ee), 2.0 * np.maximum(n + an, p + ap) * de / np.where(wide > 0, wide, np.nan) ** 2, ee)
    return dict(lost=lost, more=ap + an, we=we, de=de, dc=dc, ec=ec, ee=ee, fixed=bool(a["mid_on"]), run_p=_runs(a), run_n=_runs(b)[near], near=near, up=up, down=down, twin=J.mirrored(up, down, c, lo, hi, float(np.median(np.abs(np.diff(B))))), blocks=J.blocks(up, down, lo, hi), B=B, p=p, n=n, d=d, w=p + n, eta=eta, c=c, given=zero is not None, err=fl["err"] if fl else np.nan, fit=fl["B0"] if fl else np.nan, odd=odd, even=even,
                R_odd=rms(odd), R_even=rms(even), floor=floor, step=step, half=half, sep=dome(b["B"], y) - dome(B, p), top=float(max(np.nanmax(p), np.nanmax(y))) if np.isfinite(p).any() and np.isfinite(y).any() else np.nan,
                tops=(_top(p), _top(y)), same_way=a["out"] == b["out"], slow=OW.of_two(a, b, lambda q: side_line(q, by), step))


def ends(g, pair, by):
    """兩邊各自「最先跳的」「整個跳上去的」電流，磁場都對到 g["B"] → ((p1, p2), (n1, n2))。"""
    def two(q, on_g):
        y, z = on_g(side_line(q, by)), on_g(other_line(q, by))
        return np.fmin(y, z), np.fmax(y, z)
    return two(pair[0], lambda y: y), two(pair[1], lambda y: differ(g["B"], None, pair[1]["B"], y))


def switch_plan(g, pair, by):
    """要做 ±I 輪流切換（1D 的整流那一頁）：磁場、電流設多少（v2.199.0，使用者 2026-12-29「以這張圖來說 我應該怎麼設定範圍」）
    → dict(B, lo, hi = 可以用的電流, I, on = 哪一邊會有電阻, V = 那時候的電壓（沒有就 NaN）, rest = 另一邊的電壓（分不出 0 就 0）, part = 有電阻的那一邊只跳了先跳的那一小步時，電阻是整個跳上去的幾成（不是就 None）,
    main、first = part 時，那一邊整個跳上去、另一邊先跳的電流)；兩邊差得不夠多 → None。
    電流：離兩邊的 Ic 各 4 倍誤差以上；比較小的那一邊跳了之後還有別的台階（bulk、接點自己的轉變）→ 要在最後一個台階上面，正常態才是一個乾淨的值。
    先跳一小步的樣品（v2.219.0）：一邊 0、一邊完全正常態，要「小的那一邊整個跳上去」到「大的那一邊先跳」中間；挑這一段最寬的磁場，不管頁面上選哪一種 Ic。
    哪個磁場都沒有這一段 → 退而求其次：小的那一邊只跳先跳的那一小步，另一邊還是 0，照實說（以前寫成「會是正常態」）。"""
    (p1, p2), (n1, n2) = ends(g, pair, by)

    def widest(lp, ln):
        """有電阻的那一邊從 lp／ln 開始算 → (最寬的那個磁場, 哪一邊)。單獨一點突出的不算。"""
        room = np.array([n1 - lp, p1 - ln])
        on_ = np.isfinite(room).all(axis=0)
        w = np.where(on_, room.max(axis=0, initial=-np.inf, where=np.isfinite(room)), np.nan)
        three = np.array([np.nanmedian(w[max(i - 1, 0):i + 2]) if np.isfinite(w[max(i - 1, 0):i + 2]).sum() >= 2 else np.nan for i in range(len(w))])
        if not np.isfinite(np.where(on_, three, np.nan)).any():
            return None
        j_ = int(np.nanargmax(np.where(on_, three, np.nan)))
        return j_, 1 if room[0, j_] >= room[1, j_] else -1

    def span(lp, ln):
        got = widest(lp, ln)
        if got is None:
            return None
        j_, on_ = got
        low_, high_ = (float(lp[j_]), float(n1[j_])) if on_ > 0 else (float(ln[j_]), float(p1[j_]))
        e = max(float(g["we"][j_]) / np.sqrt(2), 0.5 * g["step"])
        a_, b_ = low_ + 4 * e, high_ - 4 * e
        return (j_, on_, low_, high_, a_, b_) if b_ - a_ > 4 * g["step"] else None

    whole = span(p2, n2)
    got_ = whole or span(p1, n1)
    if got_ is None:
        return None
    j, on, low, high, a, b = got_
    near = lambda side: (lambda m: (m, int(np.abs(m["B"] - g["B"][j]).argmin())))(min(AV.members(side), key=lambda m: float(np.abs(m["B"] - g["B"][j]).min())))      # noqa: E731
    (q, k), (q0, k0), V = near(pair[0] if on > 0 else pair[1]), near(pair[1] if on > 0 else pair[0]), np.nan
    D, gm = np.abs(np.asarray(q["D"][k], float)), np.asarray(q["gm"], float)
    top = D[gm > high] if (gm > high).sum() >= 5 else D[-max(len(D) // 5, 5):]
    steps = gm[(gm > low + 3 * g["step"]) & (gm < high) & (D > 1.8 * np.nanmedian(top))]
    if len(steps) and b - (steps[-1] + 3 * g["step"]) > 4 * g["step"]:
        a = max(a, float(steps[-1]) + 3 * g["step"])
    I, rest, part = 0.5 * (a + b), 0.0, None
    v0, g0 = np.asarray(q0["V"][k0], float), np.asarray(q0["g"], float)
    flat = v0[g0 < 0.5 * low]
    if not q0.get("lock") and not q.get("lock") and len(flat) >= 4 and len(g0) >= 9:      # 另一邊是不是真的 0：和同一條 IV 小電流那一段比（零點偏掉的不算）。描線沒看到的小台階也擋得住
        calm = np.array([np.nanmedian(v0[max(i - 3, 0):i + 4]) for i in range(len(v0))]) - np.nanmedian(flat)
        sure = max(0.01 * abs(float(np.interp(I, q["g"], q["V"][k]))), 3 * float(np.nanstd(flat)))
        off = g0[(np.abs(calm) > sure) & (g0 > 0.5 * low)]
        if len(off) and off[0] < b:
            room = high - b                                                  # 離 Ic 留多遠
            if off[0] - room - a > 4 * g["step"]:
                b = float(off[0]) - room
                I = 0.5 * (a + b)
            else:
                rest = abs(float(np.interp(I, g0, calm))) if off[0] <= I else 0.0
                b = b if rest else max(float(off[0]), I)
    if not q.get("lock"):
        V, full = abs(float(np.interp(I, q["g"], q["V"][k]))), abs(float(np.nanmedian(q["V"][k][-5:] / q["g"][-5:]))) * I
        if whole is None and full > 0:
            part = V / full if V < 0.6 * full else None                      # 電壓已經是整個跳上去的六成以上：描線分兩種分得不乾淨，照電壓說
    elif whole is None:
        part = np.nan
    hops = []                                                                # 兩邊各自最先跳的那一步有多少電壓：notebook 的 V_TH 要比它低（v2.220.0）
    for m_, k_, at_ in ((q, k, float((p1 if on > 0 else n1)[j])), (q0, k0, high)):
        x_, y_ = np.asarray(m_["g"], float), np.asarray(m_["V"][k_], float)
        after, before = y_[(x_ > at_ + g["step"]) & (x_ < at_ + 6 * g["step"])], y_[x_ < at_ - 3 * g["step"]]
        if not m_.get("lock") and len(after) and len(before) >= 4 and abs(np.nanmedian(after) - np.nanmedian(before)) > 10 * float(np.nanstd(before)):      # 一半還要比雜訊大五倍，掃的時候才不會誤判
            hops.append(abs(float(np.nanmedian(after) - np.nanmedian(before))))
    return dict(B=float(g["B"][j]), lo=a, hi=b, I=I, on=on, V=V, low=low, high=high, rest=rest, part=part, main=float((p2 if on > 0 else n2)[j]), first=high, hop=min(hops) if len(hops) == 2 else 0.0)


def temp_rows(T_, most=1.5):
    """每個溫度在色圖上佔哪一段 → [(下緣, 上緣)…]，和 T_ 同一個順序（v2.220.0）。到隔壁溫度的一半；隔很遠的不拉長（最多一般間隔的 most ÷ 2 倍），中間留空 = 沒有量。
    同一個溫度有好幾對（往上、往下掃，重掃）：平分那一段。"""
    order, group = np.argsort(T_, kind="stable"), []
    for i in order:
        if group and near_T(T_[group[-1][0]], T_[i]):
            group[-1].append(int(i))
        else:
            group.append([int(i)])
    t = np.array([np.mean([T_[i] for i in g]) for g in group])
    gap = np.diff(t)
    cap = 0.5 * most * float(np.median(gap)) if len(gap) else 0.5
    low = np.r_[min(cap, 0.5 * gap[0]) if len(gap) else cap, np.minimum(0.5 * gap, cap)]
    high = np.r_[np.minimum(0.5 * gap, cap), min(cap, 0.5 * gap[-1]) if len(gap) else cap]
    out = [None] * len(T_)
    for g, c, a, b in zip(group, t, low, high):
        cut = np.linspace(c - a, c + b, len(g) + 1)
        for k, i in enumerate(g):
            out[i] = (float(cut[k]), float(cut[k + 1]))
    return out


def draw_temp_map(fig, axm, got, ok, xs, ss, scale, key, label):
    """不對稱（或 η）對磁場和溫度的色圖：一個溫度一列，量到幾個就畫幾列、不內插。0 = 白色，灰色 = 沒有量或描不到。
    合成一張網格（不是一列一張）：滑鼠讀值、調色階、不畫格線都跟別的色圖一樣（lta_grid）。"""
    from matplotlib.colors import Normalize
    B = [np.asarray(got[i]["B"], float) / ss for i in ok]
    vals = [np.asarray(got[i][key], float)[np.argsort(b, kind="stable")] / scale for i, b in zip(ok, B)]
    B = [np.sort(b, kind="stable") for b in B]
    x = B[0]
    if not all(len(b) == len(x) and np.allclose(b, x, atol=0.05 * abs(x[1] - x[0])) for b in B):      # 磁場的格子不一樣：用最細的那一種，各自放到最近的一格
        step = min(float(np.median(np.diff(b))) for b in B)
        lo, hi = min(b[0] for b in B), max(b[-1] for b in B)
        x = np.linspace(lo, hi, int(round((hi - lo) / step)) + 1)
        for k, (b, v) in enumerate(zip(B, vals)):
            near = np.abs(x[:, None] - b[None, :]).argmin(axis=1)
            vals[k] = np.where(np.abs(b[near] - x) <= 0.51 * float(np.median(np.diff(b))) + 1e-12, v[near], np.nan)
    ys, T_, Z = [], [], []
    for (lo, hi), t, v in sorted(zip(temp_rows([xs[i] for i in ok]), [xs[i] for i in ok], vals), key=lambda q: q[0]):
        if ys and lo > ys[-1] + 1e-9:                                        # 中間隔很遠：空一列
            T_.append(0.5 * (ys[-1] + lo))
            Z.append(np.full(len(x), np.nan))
            ys.append(lo)
        ys = ys or [lo]
        ys.append(hi)
        T_.append(float(t))
        Z.append(v)
    Z = np.array(Z)
    top = float(np.nanpercentile(np.abs(Z), 99.5)) if np.isfinite(Z).any() else 1.0
    edge = np.r_[x[0] - 0.5 * (x[1] - x[0]), 0.5 * (x[1:] + x[:-1]), x[-1] + 0.5 * (x[-1] - x[-2])]
    axm.set_facecolor("#d9dde3")
    mesh = axm.pcolormesh(edge, ys, np.ma.masked_invalid(Z), cmap="RdBu_r", norm=Normalize(-(top or 1.0), top or 1.0), shading="flat", rasterized=True)
    mesh.lta_grid = (x, np.array(T_), Z.T, label)
    axm.grid(False)
    fig.colorbar(mesh, ax=axm, location="bottom", shrink=0.6, aspect=45, pad=0.02, label=label)      # 放下面：左右寬度才和上面幾張一樣，磁場對得起來


def switch_best(got, pairs, ok, by):
    """好幾個溫度挑電流範圍最寬的 → (switch_plan 的結果, 第幾對)；都不行 → None。"""
    return max(((w, i) for i in ok for w in [switch_plan(got[i], pairs[i], by)] if w), key=lambda t: (t[0]["part"] is None, (t[0]["hi"] - t[0]["lo"]) / t[0]["hi"]), default=None)


def mirrors(g):
    """正、負翻過來真的疊得起來嗎（core/jdeplan.mirror，v2.224.0）：疊不起來的（掃的途中磁通進出）中心是碰巧，不能拿來算對照的磁場。"""
    return bool(np.isfinite(g["c"])) and (g["given"] or JP.mirror(g["B"], g["p"], g["n"], g["step"])[1])


def switch_code(best, got, pairs, bu, unit):
    """「複製方波的參數」（v2.220.0）：上面那個寫成 notebook 的參數（core/wave.code）。磁場不是 T、電流不是 A 的 → ""。"""
    if best is None or not bu.endswith("T") or not unit.endswith("A"):
        return ""
    w, i = best
    a, b = pairs[i]
    T_K = next((q["it"].T for q in (a, b) if q["it"].T is not None), None)
    return WV.code(f"run {AV.who(a)}、{AV.who(b)}", T_K, w["B"], 2 * got[i]["c"] - w["B"] if mirrors(got[i]) else None, w["I"], w["lo"], w["hi"], WV.does(w["on"], w["V"], w["part"] is not None), w["hop"], w["first"])


def switch_words(best, got, pairs, names, ok, ss, bu, cur):
    """上面那個寫成一行建議。"""
    if best is None:
        return []
    w, i = best
    say = lambda x: f"{x / ss:.3g}".replace("-", "−")      # noqa: E731
    c = got[i]["c"]
    volt = "，約 " + M.si_text(w["V"], "V", 3) if np.isfinite(w["V"]) and w["V"] > 0 else ""
    does = "會是正常態"
    if w["part"] is not None:
        does = "只會先跳一步"
        volt += f"（整個跳上去的 {100 * w['part']:.2g} %）" if volt and np.isfinite(w["part"]) else ""
    return [f"想做 ±I 輪流切換（論文的方波、整流圖）：{names[i] + '、' if len(ok) > 1 else ''}磁場 {say(w['B'])} {bu}，|I| = {cur(w['I'])}（{cur(w['lo'])} ~ {cur(w['hi'])} 都可以）。"
            f"{'I > 0' if w['on'] > 0 else 'I < 0'} {does}{volt}，另一邊{'是 0' if not w['rest'] else '約 ' + M.si_text(w['rest'], 'V', 2) + '，不是 0'}"
            + (f"；對照量在 {say(2 * c - w['B'])} {bu}，要對調" if mirrors(got[i]) else "；正、負翻過來疊不起來（磁通進出），對照的磁場不能用中心算：按「量測進度…」→「判斷去哪裡量」")
            + (f"。做不到一邊 0、一邊完全正常態：要整個跳上去得超過 {cur(w['main'])}，可是另一邊 {cur(w['first'])} 就先跳一步了" if w["part"] is not None and w["main"] > w["first"] else "")
            + ("。正、負是分開掃的兩張，差有可能是磁通狀態不同：先用 notebook 的 DO = 8（每個磁場正負輪流量）確認" if AV.who(pairs[i][0]) != AV.who(pairs[i][1]) and not OS.together(pairs[i][0]["it"].info, pairs[i][1]["it"].info) else "") + "。寫法和注意事項：1D「±I 輪流切換」的說明"]


def _runs(q):
    """每一點來自哪一筆 run（接了補掃的，中間那一段是補掃的 run；平均過的 = 「60+64」）。"""
    return np.asarray(q["run_at"]) if "run_at" in q else np.full(len(q["B"]), AV.who(q) if "runs" in q else q.get("run", 0))


def _run(r):
    """表裡的 run：一筆 → 數字，平均的 → 「60+64」。"""
    return int(r) if str(r).isdigit() else str(r)


def second_words(rows, cur):
    """改用另一種 Ic 的話，ΔI、不對稱最大是多少（一對一行）。rows：[(名字, measure 的結果, second_pair 的結果)…]。"""
    out = []
    for name, q, two in rows:
        if two is not None:
            out.append(f"  {name + '：' if name else ''}用{SM.SHORT[1 if two['use'] == 2 else 2]} 的話，ΔI 最大 {cur(np.nanmax(two['w']))}（現在 {cur(np.nanmax(q['w']))}），"
                       f"I⁺ + I⁻ 差最多 {cur(two['d'][int(np.nanargmax(np.abs(two['d'])))], True)}（現在 {cur(q['d'][int(np.nanargmax(np.abs(q['d'])))], True)}）")
    return out


def clear(q):
    """不對稱比兩倍誤差大、和 0 分得出來的磁場 → ([(從, 到, 正負)…], 佔幾成)。要連續三點以上、同一個正負：只有兩倍誤差的話，二十點裡本來就會有一點超過（v2.192.0）。"""
    with np.errstate(invalid="ignore"):
        s = np.where(np.isfinite(q["dc"]) & (np.abs(q["dc"]) > SURE * q["de"]), np.sign(q["dc"]), 0.0)
    out, n, i = [], 0, 0
    while i < len(s):
        j = i
        while j + 1 < len(s) and s[j + 1] == s[i]:
            j += 1
        if s[i] and j - i >= 2:
            n += j - i + 1
            if out and out[-1][2] == s[i] and i - out[-1][1] <= 3:           # 中間只隔一、兩點：同一段
                i = out.pop()[0]
            out.append((i, j, int(s[i])))
        i = j + 1
    return [(float(q["B"][a]), float(q["B"][b]), k) for a, b, k in out], n / max(int(np.isfinite(q["dc"]).sum()), 1)


def gray(q, key="d"):
    """和 0 分不出來的範圍 → 每個磁場的 (下, 上)：畫出來的線落在裡面 = 校正後不到兩倍誤差。key："d" 不對稱（A）、"eta" η。"""
    c, e = (q["dc"], q["de"]) if key == "d" else (q["ec"], q["ee"])
    off = q[key] - c
    return off - SURE * e, off + SURE * e


def _top(y):
    """圓頂最高多少：最高的三點的中位數（一個尖刺不算）。最高的地方在掃描範圍的邊上 → 還沒掃到頂，NaN。"""
    ok = np.flatnonzero(np.isfinite(y))
    if len(ok) < 5:
        return np.nan
    v = y[ok]
    return np.nan if int(np.argmax(v)) in (0, len(v) - 1) else float(np.median(np.sort(v)[-3:]))


def lopsided(q):
    """兩邊的最大值差多少（和零磁場在哪裡無關）→ (差 A, 差 ÷ 和) 或 None（還沒掃到頂、一邊切換一邊回復）。"""
    a, b = q["tops"]
    return (a - b, (a - b) / (a + b)) if np.isfinite(a) and np.isfinite(b) and a + b > 0 and q["same_way"] else None


def verdict(q):
    """看得出什麼 → "none" 沒有差、"field" 磁場造成的、"both" 有不變號的部分、"mix" 兩種差不多大又沒有比雜訊大很多，分不出來（v2.192.0：以前會說成磁場造成的）、"?" 磁場不夠對稱，拆不開。"""
    if q["slow"]:                                                            # 一邊切換、一邊退回：差的那一塊分不出是不是遲滯（v2.207.0）
        return "slow"
    least = 3.0 * max(q["floor"], q["half"])
    top = lopsided(q)
    if top and abs(top[0]) > least and abs(top[1]) > 0.03:
        return "both"
    if not np.isfinite(q["d"]).any() or np.nanpercentile(np.abs(q["d"]), 90) <= least:
        return "none"
    if clear(q)[1] < SHARE:                                                  # 每個磁場的差很大、可是沒有連著幾個都同一個方向：是每次切換自己在跳，不是二極體效應（v2.224.0：只掃一趟、Ic 跳得兇的會寫成「磁場造成的」）
        return "none"
    if not np.isfinite(q["R_even"]) or np.isfinite(q["even"]).sum() < 6:
        return "?"
    if q["R_even"] > max(3.0 * q["floor"], 0.25 * q["R_odd"]):
        return "both"
    return "mix" if q["R_even"] > max(MIX * q["floor"], 0.5 * q["R_odd"]) else "field"


def fields(text, B, ss, most=11):
    """要讀的磁場（圖上的單位）：使用者填的；沒填 → 整數的間隔，最多 most 個，盡量包含 0。"""
    got = []
    for t in str(text or "").replace("，", ",").replace("、", ",").replace("−", "-").split(","):
        v = to_float(t)
        if v is not None:
            got.append(v)
    if got:
        return sorted(set(got))
    lo, hi = float(np.min(B)) / ss, float(np.max(B)) / ss
    raw = (hi - lo) / max(most - 1, 1)
    if not raw > 0:
        return [lo]
    e = 10.0 ** np.floor(np.log10(raw))
    step = next(k * e for k in (1, 2, 5, 10) if k * e >= raw * 0.999)
    k = np.arange(np.ceil(lo / step - 1e-9), np.floor(hi / step + 1e-9) + 1)
    return [float(round(x * step, 10)) + 0.0 for x in k]


def row_word(q):
    """一列一個溫度的標題：一句結論，有的話帶 η 最大多少。"""
    kind = verdict(q)
    h, e, _k = most(q, "ec")
    return TM.SHORT[kind] + (f"，η {T.pm(abs(100 * h), 100 * e)[0]} ± {T.pm(abs(100 * h), 100 * e)[1]} %" if kind in ("field", "both", "mix", "?") and np.isfinite(h + e) else "")


def read_at(q, at):
    """在指定的磁場讀 (I⁺, |I⁻|, 不對稱, η)：最近的那兩個磁場內插；範圍外、描不到 = NaN。"""
    out = []
    for b in at:
        i = int(np.argmin(np.abs(q["B"] - b)))
        near = np.isfinite(q["d"])
        gap = float(np.median(np.abs(np.diff(q["B"])))) if len(q["B"]) > 1 else 0.0
        j = i + (1 if (b > q["B"][i]) == (q["B"][-1] > q["B"][0]) else -1)      # 磁場間距不一樣、疏的那一段：夾在兩個量到的磁場中間就內插（v2.208.0）
        if not near[i] or abs(q["B"][i] - b) > 1.01 * gap and not (0 <= j < len(near) and near[j]):
            out.append((np.nan,) * 4)
            continue
        p, n = (float(np.interp(b, q["B"][near], q[k][near])) for k in ("p", "n"))
        out.append((p, n, p - n, (p - n) / (p + n) if p + n > 0 else np.nan))
    return out


# ---------------------------------------------------------------- 文字
def _n(v, digits=3):
    return f"{v + 0.0:.{digits}g}".replace("-", "−")                         # + 0.0：−0 寫 0


def _plus(v):
    return "0" if abs(v) < 1e-6 else f"{v:+.4g}".replace("-", "−")


def _pc(v):
    return RE.pct(v).replace("-", "−")


def _eta(q):
    """η，太小的地方不算（兩邊都快到 0 的磁場，差一格就 100 %）。"""
    both = q["p"] + q["n"]
    with np.errstate(invalid="ignore"):
        return np.where(both >= 0.2 * np.nanmax(both), q["eta"], np.nan)


SAY = {"none": "兩邊大小差不到分得出來的程度：看不出二極體效應",
       "field": "二極體效應幾乎都跟著磁場反號：是磁場造成的，看不出零磁場也有的那種",
       "both": "有一部分磁場反過來也不變號：可能是零磁場也有的二極體效應，也可能是兩張之間溫度或磁通飄了、卡住的渦旋。回到 Tc 以上、零磁場降溫重量一次，還在才算",
       "mix": "有差，但會反號的和不變號的差不多大，不能說是磁場造成的，也還不能說零磁場就有：正、負兩張各重掃一次，同樣的磁場還是差一樣多才算",
       "?": "有差，但中心兩邊量到的磁場不夠對稱，分不出是不是磁場造成的：往另一邊多掃一點",
       "slow": "差的那一塊可能都是遲滯：一邊是切換電流、一邊是退回超導的電流，本來就不一樣大，看不出有沒有二極體效應"}


def slope_at(q):
    """對稱中心附近，不對稱每 1 T 差多少 [A/T]（反號的那一部分）；點太少 → NaN。"""
    if not np.isfinite(q["c"]):
        return np.nan
    x = q["B"] - q["c"]
    near = max(4.0 * float(np.median(np.abs(np.diff(q["B"])))), 0.08 * 0.5 * float(np.ptp(q["B"])))
    k = np.isfinite(q["d"]) & (np.abs(x) <= near)
    return float((x[k] * q["d"][k]).sum() / (x[k] ** 2).sum()) if k.sum() >= 4 else np.nan


def widest(q):
    """ΔI 最大的那一點 → (畫出來的, 校正後的, ± 多少)（A）。"""
    k = int(np.nanargmax(q["w"]))
    return float(q["w"][k]), float(q["w"][k] + q["more"][k]), float(q["we"][k])


def fixed_words(q, fs):
    """「校正後 460 ± 4」；圖上已經是校正後的 → 「誤差 ± 4」。"""
    y, c, e = widest(q)
    a, b, _dec = T.pm(c / fs, e / fs)
    return f"誤差 ± {b}" if c == y else f"校正後 {a} ± {b}"


def joined(q, y, e):
    """拿掉單獨跳出來的點再找最大：和旁邊兩個磁場的中位數差 3 倍誤差以上、又差三成以上的換成空的（v2.230.0：最邊上的一點跳上去，標題寫的 η 就多報一半）。
    最邊上的和裡面那兩個比。全部都跳（雜訊很大）→ 照原本的。"""
    y, e = np.asarray(y, float), np.asarray(e, float)
    o = np.argsort(q["B"])
    z, w = y[o], e[o]
    if np.isfinite(z).sum() < 8:
        return y
    near = np.full(len(z), np.nan)
    for j in range(len(z)):
        a = [k for k in ((j - 2, j - 1, j + 1, j + 2) if 1 < j < len(z) - 2 else range(5) if j < 2 else range(len(z) - 5, len(z))) if k != j]
        got = z[a][np.isfinite(z[a])]
        near[j] = np.median(got) if len(got) >= 2 else np.nan
    with np.errstate(invalid="ignore"):
        odd = (np.abs(z) > np.abs(near)) & (np.abs(z - near) > 3 * np.where(np.isfinite(w), w, 0.0)) & (np.abs(z - near) > 0.3 * np.abs(z))
    if odd.sum() > 0.1 * np.isfinite(z).sum():
        return y
    out = y.copy()
    out[o[odd]] = np.nan
    return out


def most(q, key="dc"):
    """不對稱（"dc"）或 η（"ec"，太小的地方不算）校正後差最多的那一點 → (值, ± 多少, 第幾點)。"""
    y = q["dc"] if key == "dc" else np.where(np.isfinite(_eta(q)), q["ec"], np.nan)
    if not np.isfinite(y).any():
        return np.nan, np.nan, 0
    k = int(np.nanargmax(np.abs(joined(q, y, q["de" if key == "dc" else "ee"]))))
    return float(y[k]), float(q["de" if key == "dc" else "ee"][k]), k


def _pm(x, e, sign=True):
    """「+14 ± 4」；沒有 → "—"。"""
    if not (np.isfinite(x) and np.isfinite(e)):
        return "—"
    a, b, _dec = T.pm(x, e)
    return f"{'+' if sign and float(a) > 0 else ''}{a} ± {b}".replace("-", "−")


def clear_words(q, ss, bu, show=4):
    """和 0 分得出來的磁場 → 「−8 ~ −2 mT（I⁺ 大）、3 ~ 9 mT（I⁻ 大），43 % 的點」；沒有 → ""。"""
    got, part = clear(q)
    if not got:
        return ""
    big = sorted(sorted(got, key=lambda w: abs(w[1] - w[0]), reverse=True)[:show], key=lambda w: min(w[:2]))
    return "、".join(f"{_n(min(a, b) / ss)} ~ {_n(max(a, b) / ss)} {bu}（{'I⁺' if s > 0 else 'I⁻'} 大）" for a, b, s in big) + (f" 等 {len(got)} 段" if len(got) > show else "") + f"，{100 * part:.0f} % 的點"


def sure_words(q, fs, unit, ss, bu):
    """不對稱、η 準到哪裡、哪些磁場和 0 分得出來 → 兩行（v2.192.0）。"""
    (x, e, k), (h, he, k2), where = most(q), most(q, "ec"), clear_words(q, ss, bu)
    return [f"  不對稱差最多的地方{'' if q['fixed'] else '校正後'} {_pm(x / fs, e / fs)} {unit}（{_n(q['B'][k] / ss)} {bu}）；η 最大 {_pm(100 * h, 100 * he)} %（{_n(q['B'][k2] / ss)} {bu}）",
            f"  不對稱比兩倍誤差大、和 0 分得出來的磁場：{where}" if where else "  沒有一段磁場的不對稱比兩倍誤差大：和 0 分不出來，先不要當成二極體效應"]


def still_zero(a, b, q, j, up):
    """第 j 個磁場只有一邊先跳一小步（up：是 I⁺ 那邊）：另一邊在同樣的電流下電壓還是 0 嗎。是 → 這個差就是二極體效應的定義；
    不是（靠近 T_c，兩邊都先慢慢長出電壓）→ 那一小步不能單獨當 Ic。看不出來 → 當作是。"""
    def row(p, B):
        m = p["m"]
        r = int(np.nanargmin(np.abs(np.nanmedian(np.asarray(m.slow.values, float), axis=1) - B)))
        i, v = p["side"] * np.asarray(m.fast.values, float)[r], p["side"] * np.asarray(m.z.values, float)[r]
        k = np.flatnonzero((i >= 0) & np.isfinite(v))
        k = k[np.argsort(i[k], kind="stable")]
        return i[k], v[k] - (np.median(v[k][:4]) if len(k) > 4 else 0.0)
    one, two = (a, b) if up else (b, a)
    at = float(q["p"][j] if up else q["n"][j])
    (i1, v1), (i2, v2) = row(one, q["B"][j]), row(two, q["B"][j])
    after, same = np.flatnonzero(i1 > at)[:4], np.argsort(np.abs(i2 - at))[:4]
    if len(after) < 3 or len(same) < 3:
        return True
    return bool(abs(np.median(v2[same])) < 0.5 * abs(np.median(v1[after])))


def one_sided(a, b, q, by):
    """每個磁場，先跳的那一小步哪一邊有（v2.211.0）→ dict(up, down = I⁺、I⁻ 有沒有, main = 兩邊都用主要那一跳的 η)；都沒有、或現在用的是第二個 Ic → None。
    一邊的 Ic 是先跳的一小步、另一邊是整個跳上去的磁場，比的不是同一種跳變：編的 24 對裡 23 對，η 最大都落在這種磁場（45 %，兩邊同一種的只有 24 %）。"""
    if not any(SM.has(w) and w.get("use") == 1 for w in (a, b)):
        return None
    ta, tb = (np.asarray(w["two"], bool) if SM.has(w) else np.zeros(len(w["B"]), bool) for w in (a, b))
    p, n = other_line(a, by), differ(a["B"], None, b["B"], other_line(b, by))
    with np.errstate(divide="ignore", invalid="ignore"):
        main = np.where(p + n >= 0.2 * np.nanmax(q["w"]), (p - n) / (p + n), np.nan)
    return dict(up=ta, down=tb[q["near"]], main=main)


PALE, OPEN = "淡色：只有一邊先跳一小步", "空心：先跳的那一小步"      # 圖例寫清楚（stylekey，v2.216.0，使用者 2026-12-31：「為何數據點部分是淺色的」；以前只寫在 ΔI 那張的標題後面）


def torn(a, b, near):
    """ΔI 這種用兩邊算的：任一邊是自己刪的、任一邊不能接過去的 → dict(gone=, stop=)（gapless）。"""
    p, m = T.torn(a), T.torn(b)
    return {key: p[key] | m[key][near] for key in ("gone", "stop")}


def faded(ax, x, y, alone, hole=None, **kw):
    """畫一條線；只有一邊先跳一小步的磁場（alone）那幾段畫淡（v2.213.0，使用者 2026-12-31「1-10」）：那裡比的不是同一種跳變 → 實的那條線。
    hole：中間少的幾個磁場怎麼接（torn；v2.216.0）。"""
    x, y, alone = GL.join(x, y, with_=(np.zeros(len(x), bool) if alone is None else alone,), **(hole or {}))
    if not alone.any():
        return ax.plot(x, y, "-", **kw)[0]
    wide = alone | np.r_[alone[1:], False] | np.r_[False, alone[:-1]]        # 多畫旁邊一點，線才接得起來
    ln, = ax.plot(x, np.where(wide, y, np.nan), "-", **dict(kw, alpha=0.3, label="_nolegend_"))
    SK.note(ln, PALE, kw.get("label"))._lta_pale = True                      # 論文的圖說照這個寫淡色是什麼
    return ax.plot(x, np.where(alone, np.nan, y), "-", **kw)[0]


def _mixed(uneven, got, names, told):
    """只有一邊先跳一小步的磁場有幾個 → 一行（v2.221.0：預設不畫淡了，使用者 2027-01-01「可以顯示正常顏色就好」，改在這裡寫）；沒有 → []。"""
    n = [(nm, int(w.sum()), int(np.isfinite(q["d"]).sum())) for w, q, nm in zip(uneven, got, names) if w is not None and w.any()]
    if not n:
        return []
    return ["只有一邊先跳一小步的磁場：" + "、".join((f"{nm} " if len(got) > 1 else "") + f"{k} 個（共 {m} 個）" for nm, k, m in n) + "。ΔI、I⁺ + I⁻ 在那裡是兩種不同的跳變相減"
            + ("，圖上是淡色" if told else "；要看是哪幾段：「輔助 → 標出：只有一邊先跳的」")]


def hollow(ax, q, y, ss, fs, mk, col, owner):
    """Ic 那張：先跳的那一小步畫成空心點（v2.216.0）：一邊空心、一邊實心的磁場，下面兩張就是淡色。"""
    on = np.asarray(q["two"], bool) & np.isfinite(y)
    if on.any():
        ln, = ax.plot(np.asarray(q["B"], float)[on] / ss, y[on] / fs, mk, ls="none", ms=3.4, mfc=ax.get_facecolor(), mec=col, mew=0.8, label="_nolegend_", gid="nohover")
        SK.note(ln, OPEN, owner)._lta_hollow = True


def one_sided_words(got, names, ss, bu):
    """η 最大的磁場只有一邊先跳一小步 → 一行：是哪一邊、兩邊同一種跳變的磁場裡最大是多少。got：[(measure 的結果, one_sided 的結果)…]；沒有這種情形 → []。"""
    out, many = [], len(got) > 1
    for name, (q, s) in zip(names, got):
        e = np.abs(_eta(q))
        if s is None or not np.isfinite(e).any():
            continue
        k = int(np.nanargmax(e))
        if s["up"][k] == s["down"][k]:
            continue
        same = (s["up"] == s["down"]) & np.isfinite(e)
        at = lambda j: f"（{_n(q['B'][j] / ss)} {bu}）"      # noqa: E731
        t = f"只有 {'I⁺' if s['up'][k] else 'I⁻'} 先跳一小步{at(k)}" if many else f"η 最大的磁場{at(k)}只有 {'I⁺' if s['up'][k] else 'I⁻'} 先跳一小步，{'I⁻' if s['up'][k] else 'I⁺'} 沒有：兩邊比的不是同一種跳變"
        if same.sum() >= 3:
            j = int(np.nanargmax(np.where(same, e, np.nan)))
            t += f"；兩邊同一種的 {int(same.sum())} 個磁場裡，η 最大 {_pm(100 * q['ec'][j], 100 * q['ee'][j])} %{at(j)}"
        else:
            t += "；沒有幾個磁場兩邊是同一種"
        if np.isfinite(s["main"]).any():
            j = int(np.nanargmax(np.abs(s["main"])))
            t += f"；兩邊都用主要那一跳，η 最大 {_pc(100 * s['main'][j])}{at(j)}"
        out.append(f"  {name}：{t}" if many else "  " + t)
    return ["η 最大的磁場只有一邊先跳一小步，兩邊比的不是同一種跳變：", *out] if many and out else out


def _words(q, cur, ss, bu, way, fs, unit):
    """一對 → 幾行字：ΔI 最寬、不對稱最多多少、反號和不變的各多少、所以是什麼。"""
    i, j, k, e, kind = int(np.nanargmax(q["d"])), int(np.nanargmin(q["d"])), int(np.nanargmax(q["w"])), 100 * q["eta"], verdict(q)
    out = [f"  ΔI = I⁺ − I⁻（超導範圍的寬度）最大 {cur(q['w'][k])}（{_n(q['B'][k] / ss)} {bu}）；{fixed_words(q, fs)}",
           f"  不對稱 I⁺ + I⁻：從 {cur(q['d'][i], True)}（{_n(q['B'][i] / ss)} {bu}，η {_pc(e[i])}）到 {cur(q['d'][j], True)}（{_n(q['B'][j] / ss)} {bu}，η {_pc(e[j])}）；兩邊一樣大就是 0", *sure_words(q, fs, unit, ss, bu)]
    top = lopsided(q)
    if top:
        out.append(f"  兩邊最大：I⁺ {cur(q['tops'][0])}、I⁻ {cur(-q['tops'][1])}，" + (
            f"大小差 {cur(abs(top[0]))}（{100 * abs(top[1]):.1f} %）：不管真正的零磁場在哪裡都不該差，表示有不隨磁場反號的部分" if kind == "both" and abs(top[1]) > 0.03 else "一樣大（磁場造成的就該一樣大，和真正的零磁場在哪裡無關）"))
    small = float(f"{q['floor']:.1g}")
    if np.isfinite(q["R_even"]) and kind != "none":
        out.append(f"  不對稱以 {_n(q['c'] / ss)} {bu}{'（你填的零磁場）' if q['given'] else '（正負反過來疊得最合的中心）'}拆開：會反號的 {cur(q['R_odd'])}、不變號的 {cur(q['R_even'])}（均方根；雜訊大約 {cur(small)}）")
    if q["lost"] is not None:
        out.append("  中心：" + T.why_no_center(q["B"], q["p"], *q["lost"], bu, ss))
    k_, a0 = slope_at(q), read_at(q, [0.0])[0][2]
    if kind != "none" and np.isfinite(k_) and abs(k_) * ss > 2 * q["floor"]:       # 0 mT 的不對稱：零點偏一點點就有（v2.182.0）
        out.append(f"  中心附近每 1 {bu} 差 {cur(abs(k_) * ss)}" + (f"：0 {bu} 的 {cur(a0, True)} 只要零點偏 {_n(abs(a0 / k_) / ss, 2)} {bu} 就會有，單看這一點不能說是零磁場 JDE"
                                                               if np.isfinite(a0) and abs(a0) > 2 * q["floor"] and kind == "field" else ""))
    out.append("  → " + SAY[kind] + ("。不過沒有連續三點以上比兩倍誤差大，先當作還看不出來" if kind in ("field", "both", "mix") and not clear(q)[0] else ""))
    if way == 0:
        out.append("  ⚠ 正、負兩張的磁場往不同邊掃：磁滯會變成假的不對稱，兩張要往同一邊掃")
    return out


TWIN = {"same": "以中心反過來，I⁺ 的跳點在 I⁻ 的對面找得到（{n} 對），一個變大、一個變小：不是隨機的，比較像樣品每次都在同樣的磁場換狀態。重掃一次、選起來按「和重掃的比跳點」，還在同樣的地方就能確定",
        "apart": "以中心反過來，I⁺ 和 I⁻ 的跳點對不上：比較像磁通隨機跳動。那幾段的高低不要當成物理，重掃一次看跳的地方變不變",
        "?": "跳點太少，看不出正負對不對稱；那幾段的高低先不要當成物理，重掃一次看跳的地方變不變"}


def jump_words(q, cur, ss, bu, most=4, brief=False):
    """跳點 → 幾行字：各有幾個、大的在哪裡、ΔI 哪一段是兩頭跳出來的、正負對不對稱。沒有跳點 → []。
    brief = 選了好幾個溫度：一個溫度一行（對不對稱最前面那行寫了，不用每個溫度再講一遍；v2.188.0）。"""
    if not q["up"] and not q["down"]:
        return []
    big = sorted([(abs(d), "I⁺", x, d) for x, d in q["up"]] + [(abs(d), "I⁻", x, d) for x, d in q["down"]], reverse=True)[:most]
    out = [f"  跳點（一格就跳，不是慢慢變的；變大、變小說的是大小）：I⁺ {len(q['up'])} 個、I⁻ {len(q['down'])} 個；" + ("最大的是 " if len(q["up"]) + len(q["down"]) > most else "")
           + "、".join(f"{who} 在 {_n(x / ss)} {bu} {'變大' if d > 0 else '變小'} {cur(abs(d))}" for _a, who, x, d in big)]
    if brief:
        where = "、".join(f"{_n(a / ss)} ~ {_n(b / ss)} {bu} {'高出' if d > 0 else '低了'}約 {cur(abs(d))}" for a, b, d, _wa, _wb in q["blocks"][:2])
        return [f"I⁺ {len(q['up'])} 個、I⁻ {len(q['down'])} 個" + (f"；ΔI 在 {where}" if where else f"；最大的是 {big[0][1]} 在 {_n(big[0][2] / ss)} {bu} {'變大' if big[0][3] > 0 else '變小'} {cur(big[0][0])}")]
    for a, b, d, wa, wb in q["blocks"][:2]:
        out.append(f"  ΔI 在 {_n(a / ss)} ~ {_n(b / ss)} {bu} {'高出' if d > 0 else '低了'}約 {cur(abs(d))}：一頭是 {wa} 跳、一頭是 {wb} 跳")
    return out + ["  → " + TWIN[q["twin"]["kind"]].format(n=len(q["twin"]["pairs"]))]


def unfinished(a, b, ss, bu):
    """正、負兩張的磁場範圍不一樣（多半是還在量）→ 一行提醒；一樣 → ""（v2.188.0：量到一半時 ΔI 最大只看兩張都有的那一段，以前沒有寫）。"""
    return T.part_only(a, b, ss, bu, "ΔI 最大")


TWIN_SHORT = {"same": "正負對得上，比較像樣品的", "apart": "正負對不上，比較像磁通隨機跳動", "?": "太少，看不出正負對不對稱"}


def jump_head(qs, names, cur, ss, bu):
    """跳點的結論，一行，放文字結果的最前面（v2.188.0：以前在第九行以後，不往下捲看不到）；都沒有跳點 → []。"""
    has = [(n, q) for n, q in zip(names, qs) if q["up"] or q["down"]]
    if not has:
        return []
    if len(qs) == 1:
        q = qs[0]
        a, b, d = q["blocks"][0][:3] if q["blocks"] else (0, 0, 0)
        what = f"ΔI 在 {_n(a / ss)} ~ {_n(b / ss)} {bu} {'高出' if d > 0 else '低了'}約 {cur(abs(d))}，是兩頭各跳一次造成的" if q["blocks"] else f"I⁺ {len(q['up'])} 個、I⁻ {len(q['down'])} 個"
        return [f"跳點：{what}；{TWIN_SHORT[q['twin']['kind']]}（細節在下面）"]
    return ["跳點：" + "；".join(f"{'、'.join(n for n, q in has if q['twin']['kind'] == k)} {t}" for k, t in TWIN_SHORT.items() if any(q["twin"]["kind"] == k for _n_, q in has)) + "（細節在下面）"]


def merge_words(log, cur, ss, bu, fs):
    """補掃的接了沒有 → 一張一行。"""
    out = []
    for a, b, ok, whole, seam, why in log:
        off = [x if x >= 0.5 * np.median(np.diff(a["g"])) else 0.0 for x in (whole, seam)] if np.isfinite(whole) else []
        apart_ = ("重疊的地方差 " + cur(off[0]) + "、接縫差 " + cur(off[1]) if any(off) else "重疊的地方和接縫都差不到一格電流") if off else ""
        who = f"{'I⁺' if a['side'] > 0 else 'I⁻'} run {a['run']} 的 {_n(b['B'].min() / ss)} ~ {_n(b['B'].max() / ss)} {bu}"
        cells = f"一格 {_n(MG.grid(b['B']) / ss)} {bu}，原本 {_n(MG.grid(a['B']) / ss)}"
        if MG.higher(a, b):                                                  # 補的是電流沒掃到的那一段（v2.225.0）
            cells = f"原本掃到 {cur(a['g'][-1])}，補掃的到 {cur(b['g'][-1])}"
        out.append(f"{who} 換成補掃的 run {b['run']}（{cells}）；{apart_}" if ok else
                   f"⚠ {who} 沒有換成補掃的 run {b['run']}：" + {"差太多": f"{apart_}，兩次的狀態不一樣（磁滯、溫度），硬接會多出假的跳點", "描不到": "補掃的那張描不到線",
                                                                  "中間重新降溫過": "中間重新降溫過，卡住的磁通不一樣"}[why])
    return out


def steepest(q):
    """中間那一段坡最陡的地方：每一格 Ic 變多少（扣掉跳點：五格取中位數），兩條取大的 → (那一段的頭, 尾, 一格變最大值的幾成)；整條都平 → None。"""
    B, big = np.asarray(q["B"], float), max(q["top"], 1e-30)
    if len(B) < 24:
        return None
    each = []
    for y in (q["p"], q["n"]):
        d = np.abs(np.diff(y)) / np.diff(B)
        w = np.lib.stride_tricks.sliding_window_view(np.concatenate([[np.nan] * 3, d, [np.nan] * 3]), 7)
        each.append(np.where(np.isfinite(w).sum(1) >= 4, np.nanmedian(np.where(np.isfinite(w), w, np.nan), 1), 0.0) if np.isfinite(d).any() else np.zeros(len(d)))
    slope, x = np.max(each, axis=0) / big, (B[1:] + B[:-1]) / 2                # 每 T 變最大值的幾倍
    level = float(np.percentile(slope, 97))
    if level <= 0:
        return None
    on = np.flatnonzero(slope > 0.5 * level)
    runs_ = np.split(on, np.flatnonzero(np.diff(x[on]) > 0.05 * np.ptp(B)) + 1)
    best = max(runs_, key=lambda k: float(np.sum(slope[k] * np.diff(B)[k])))
    return float(x[best[0]]), float(x[best[-1]]), float(np.percentile(slope[best], 75)) * MG.grid(B)


def rescan_plan(got, pairs, names, ok, ss, bu):
    """格子太粗、看不出跳點的那幾組：補掃哪一段、一格多細 → 幾行字（量測建議；v2.190.0）。
    一格裡 Ic 變太多，跳點和坡就分不開。用編的線試過（v2.190.0）：一格變最大值的 2 %，靠很近的兩個跳點也找得到 97 %；3 % 剩 64 %；4 % 連單獨一個都漏四分之一。
    或比別的溫度粗（個數不能直接比）。已經接了補掃的不算。別的溫度補掃過 → 掃一樣的那一段，才能直接比。
    正負一樣、哪裡都沒有跳點的不寫：補掃了也沒有東西看。"""
    if not any(got[i]["up"] or got[i]["down"] or verdict(got[i]) in ("field", "both", "mix") for i in ok):
        return []
    cell = {i: MG.cell(pairs[i]) for i in ok}
    best, out = min(cell.values()), []
    same = next((x["part"] for i in ok for x in pairs[i] if "part" in x), None)
    for i in ok:
        q, a = got[i], pairs[i][0]
        if any("fine" in x for x in pairs[i]):
            continue
        hard, coarse = steepest(q), cell[i] > 1.4 * best
        if not (coarse or (hard is not None and hard[2] > 0.024)):
            continue
        want = cell[i] * min(0.02 / hard[2], 1.0) if hard is not None else cell[i]
        want = _nice((min(want, best) if coarse else want) / ss) * ss
        if want >= 0.8 * cell[i]:
            continue
        lo, hi = float(q["B"].min()), float(q["B"].max())
        if same is not None and same[0] >= lo and same[1] <= hi:
            a_, b_ = same
        else:
            if hard is None:
                continue
            a_, b_, edge = hard[0], hard[1], 0.04 * (hi - lo)
            near = [x for k in ok for x, _d in got[k]["up"] + got[k]["down"] if a_ - edge <= x <= b_ + edge]      # 旁邊的跳點（別的溫度看到的也算）也要在裡面
            a_, b_ = min([a_, *near]) - 0.5 * edge, max([b_, *near]) + 0.5 * edge
            if b_ - a_ > 0.6 * (hi - lo):                                       # 大半張都很陡：直接整張重掃細一點，不是補掃
                continue
            round_ = _nice(0.03 * (hi - lo) / ss) * ss
            a_, b_ = max(np.floor(a_ / round_ + 1e-6) * round_, lo), min(np.ceil(b_ / round_ - 1e-6) * round_, hi)
        n = int(round((b_ - a_) / want)) + 1
        way = T.group_way(pairs[i])
        s_, e_ = (b_, a_) if way < 0 else (a_, b_)
        start = hi if way < 0 else lo
        long = _spend(pairs[i], n) or f"大約原本 {100 * n / max(len(a['B']), 1):.0f} % 的時間"
        out.append(f"跳點要看得清楚，補掃 Ic 變最快的那一段就好（{names[i]}，I⁺、I⁻ 各一張）：磁場先回到 {_n(start / ss)} {bu}，再走到 {_n(s_ / ss)}，掃 {_n(s_ / ss)} → {_n(e_ / ss)} {bu}，一格 {_n(want / ss)} {bu}，{n} 點"
                   f"（原本一格 {_n(cell[i] / ss)}；{long}）。電流、每點等的時間、掃的方向和原本一樣；量完按「加上補掃的」")
    return out


def _spend(pair, n):
    """補掃 n 個磁場要多久，照原本那兩張每個磁場花的時間 → 「照 run 30、31 的速度，兩張加起來大約 35 分鐘」；不知道（還在量）→ ""（v2.192.0）。"""
    from .next_scan import _took
    each = {}
    for q in pair:                                                           # 正負掃在同一筆 run 裡的只算一次
        sec, V = float(getattr(q["it"].info, "duration_s", None) or np.nan), np.asarray(q["V"], float)
        rows = int(np.isfinite(V).any(axis=1).sum()) if V.ndim == 2 else len(q["B"])
        each[q["run"]] = sec / rows if np.isfinite(sec) and sec > 0 and rows > 3 else np.nan
    known = [x for x in each.values() if np.isfinite(x)]
    if not known:
        return ""
    t = n * sum(x if np.isfinite(x) else float(np.mean(known)) for x in each.values())
    return f"照 run {'、'.join(str(r) for r, x in each.items() if np.isfinite(x))} 的速度，{'兩張加起來' if len(each) > 1 else '這一張'}{'大約 ' + _took(t) if _took(t) else '不到 2 分鐘'}（磁場先回去的時間不算）"


def repeat_plan(got, pairs, names, ok, by, cur):
    """不對稱還分不出來的那幾組：再掃幾張、平均起來，單點看得出多小的不對稱、約多久；誤差大部分是電流一格的大小時，再掃沒有用 → 建議格子改細（v2.196.0）。"""
    kind0, out = "v" if by == BY[0] else "d", []
    for i in ok:
        q, pair = got[i], pairs[i]
        meant = any("runs" in x for x in pair)
        if not meant and (verdict(q) == "none" or clear(q)[0] and verdict(q) != "mix"):      # 兩邊差不多大、或已經分得出來：不用再掃
            continue
        kinds = [kind0 if np.isfinite(x[kind0]).any() else "v" for x in pair]
        now, one, three = (AV.after(pair, kinds, T.reading, n) for n in (0, 1, 3))
        if not np.isfinite(now) or now <= 0:
            continue
        head = (f"{names[i]}：" if len(ok) > 1 else "") + f"不對稱現在單點看得出 {cur(now)} 以上的（兩倍誤差）；"
        if three > 0.85 * now:                                               # 再掃三張也小不到一成五：卡在每一張都一樣的誤差
            out.append(head + f"誤差大部分是電流一格的大小（{cur(q['step'])}），再多掃幾張也不會變小：電流一格改成 {cur(q['step'] / 2)} 重掃比較有用")
            continue
        long = _spend(pair, max(len(x["B"]) for x in pair))
        out.append(head + f"正、負交錯，各再掃 1 張一起平均 → 約 {cur(one)}，各再掃 3 張 → 約 {cur(three)}。磁場範圍、格子、掃的方向都和原本一樣，量完按「加上重掃的並平均」" + (f"（各 1 張：{long}）" if long else ""))
    return out[:3]


def _nice(x):
    """取 1、2、5 的整數格：不超過 x（多一成以內可以）。"""
    e = 10.0 ** np.floor(np.log10(x))
    return float(max(m * e for m in (1, 2, 5) if m * e <= x * 1.1))


def size_words(lines_T, qs, names, fs):
    """跳點的大小和 Ic 一起比（v2.190.0）：從最冷到最熱，跳點剩幾成、Ic 最大剩幾成。"""
    a, b = [], []
    for who, k in (("I⁺", 0), ("I⁻", 1)):
        for c in lines_T.get(who, ()):
            tops = {q["T"]: q["tops"][k] for q in qs}
            if len(c) >= 2 and np.isfinite(tops[c[0][0]]) and np.isfinite(tops[c[-1][0]]) and c[0][0] == qs[0]["T"] and c[-1][0] == qs[-1]["T"]:
                a.append(abs(c[-1][2] / c[0][2]))
                b.append(tops[c[-1][0]] / tops[c[0][0]])
    if not a:
        return []
    x, y = float(np.median(a)), float(np.median(b))
    say = "縮得比 Ic 快：不是跟著 Ic 等比例變小，升溫會先不見" if x < 0.8 * y else "縮得比 Ic 慢" if x > 1.25 * y else "和 Ic 差不多等比例變小"
    return [f"  大小：{names[0]} → {names[-1]} 跳點剩 {_n(100 * x, 2)} %（{len(a)} 個的中位數），Ic 最大剩 {_n(100 * y, 2)} %：{say}"]


def _all_pages(app):
    from ..gui import basket_ui
    basket_ui.add_pages(app)


def where_T(pair):
    """這一組是幾 K；沒寫 → None。"""
    return next((q["it"].T for q in pair if q is not None and q["it"].T is not None), None)


def four_sets(pairs, got, ok):
    """同一個溫度、閘極，往上掃一對、往下掃一對 → [(往上掃的第幾組, 往下掃的第幾組, _strict.compare 的結果)…]（v2.189.0）。"""
    out, used = [], set()
    where = lambda i: next(q for q in pairs[i] if q is not None)["it"]      # noqa: E731
    for i in ok:
        for j in ok:
            if T.group_way(pairs[i]) != 1 or T.group_way(pairs[j]) != -1 or used & {i, j}:
                continue
            a, b = where(i), where(j)
            if not T.near_T(a.T, b.T) or T.gates(a.info) != T.gates(b.info):
                continue
            r = X.compare((got[i]["B"], got[i]["p"], got[j]["B"], got[j]["n"]), (got[j]["B"], got[j]["p"], got[i]["B"], got[i]["n"]),
                          max(got[i]["step"], got[j]["step"]), max(got[i]["floor"], got[j]["floor"]))
            if r:
                used |= {i, j}
                out.append((i, j, r))
    return out


def strict_lines(r, up, down, name, cur, ss, bu):
    """四張的嚴格檢查 → 結論一行、怎麼比的一行（放文字結果最前面）。"""
    head = f"零磁場也有的二極體效應{'（' + name + '）' if name else ''}："
    who = lambda g: "、".join(dict.fromkeys(str(q["run"]) for q in g))      # noqa: E731
    how = [f"  用往上掃（run {who(up)}）、往下掃（run {who(down)}）四張比：電流、磁場、掃的方向一起反過來，不用找中心"]
    move = f"整張移 {_n(r['c'] / ss)} {bu}"
    if r["kind"] == "none":
        return [head + f"看不出來：四張反過來都對得上（差的中位數 {cur(r['gap'])}），不對稱都是磁場造成的"] + how
    if r["kind"] == "shift":
        return [head + f"看不出來：{move} 就都對得上，是外面固定的磁場（或磁鐵讀值的零點），不是二極體效應"] + how
    if r["kind"] == "real":
        return [head + f"有。I⁺ 平均比 I⁻ 的大小{'大' if r['mean'] > 0 else '小'} {cur(abs(r['mean']))} ± {cur(r['err'])}（兩邊和的 {_n(100 * abs(r['part']), 2)} %），反過來也不變號" + (f"；另外{move}" if r["moved"] else ""),
                *how, "  卡在樣品裡的磁通、幾張之間 Ic 飄 2 %（溫度、接觸）也會這樣：零磁場重新降溫再量一組四張，變號 = 卡住的磁通，不變 = 比較像樣品本身"]
    return [head + f"還不能說：反過來對不上（差的中位數 {cur(r['gap'])}），但沒有固定方向，多半是幾張之間樣品的狀態變了。先按「和重掃的比跳點」看跳的地方有沒有變"] + how


def drift_words(lines_T, qs, ss, bu, grid, span):
    """跳點隨溫度移不移（v2.189.0）：要跟得到三個溫度以上才說趨勢。"""
    long = [(who, c) for who, cs in lines_T.items() for c in cs if len(c) >= 3]
    if not any(lines_T.values()):
        return []
    if len(qs) < 3 or not long:
        few = "只有兩個溫度" if len(qs) < 3 else "沒有一個跳點在三個溫度都找得到"
        return ["", f"跳點的磁場對溫度：{few}，看不出趨勢"]
    mid = float(np.nanmedian([q["c"] for q in qs])) if any(np.isfinite(q["c"]) for q in qs) else 0.0
    least = max(2.5 * grid, 0.01 * span)
    still, inward, outward, bend = [], [], [], []
    for who, c in long:
        t, b = np.array([(x[0], x[1]) for x in c]).T
        go = float(np.polyfit(t, b, 1)[0] * np.ptp(t))
        kind = still if np.ptp(b) <= least else bend if abs(go) < 0.6 * np.ptp(b) else inward if abs(b[-1] - mid) < abs(b[0] - mid) else outward
        kind.append((who, float(b[0]), float(b[-1]), float(t[0]), float(t[-1])))
    show = lambda q: "、".join(f"{who} {_n(a / ss)} → {_n(b / ss)}" for who, a, b, _s, _e in q[:4]) + ("…" if len(q) > 4 else "")      # noqa: E731
    out = ["", f"跳點的磁場對溫度（三個溫度以上都找得到的有 {len(long)} 個）："]
    if still:
        out.append(f"  {len(still)} 個固定在同一個磁場（移動不到 {_n(least / ss)} {bu}）：和 Ic 的大小無關，跳不跳由磁場決定")
    if inward:
        out.append(f"  {len(inward)} 個升溫往中心靠：{show(inward)} {bu}。和 Ic、臨界磁場一起變小的樣子")
    if outward:
        out.append(f"  {len(outward)} 個升溫往外移：{show(outward)} {bu}")
    if bend:
        out.append(f"  {len(bend)} 個來回動，沒有固定方向：{show(bend)} {bu}")
    return out


def follow_words(qs, Ts, halves, cur):
    """不對稱跟著 Ic 的幾次方變（v2.213.0，core/tpower）→ (幾行字, 結果卡或 None)。qs：能用的那幾對（切換配切換、電流有掃到、沒有重新降溫過）；溫度不到四個 → ([], None)。
    只看兩邊是同一種跳變的磁場：一邊先跳一小步、另一邊沒有的，比的是兩種跳變。"""
    if len({round(float(t), 3) for t in Ts}) < TP.LEAST:
        return [], None
    x, y = [], []
    for q, s in zip(qs, halves):
        d = np.abs(np.where(np.ones(len(q["d"]), bool) if s is None else s["up"] == s["down"], q["dc"], np.nan))
        k = int(np.nanargmax(d)) if np.isfinite(d).any() else None
        x.append(widest(q)[1:3])
        y.append((np.nan, np.nan) if k is None or not d[k] > 3 * q["de"][k] else (d[k], q["de"][k]))
    x, y = np.array(x, float), np.array(y, float)
    seen = np.isfinite(y[:, 0]) & np.isfinite(x[:, 0])
    if len({round(float(t), 3) for t, on in zip(Ts, seen) if on}) < TP.LEAST:
        return [], None
    got = TP.slope(x[seen, 0], y[seen, 0], x[seen, 1], y[seen, 1])
    head = f"不對稱跟著 Ic 怎麼變（{len({round(float(t), 3) for t, on in zip(Ts, seen) if on})} 個溫度，ΔI 最大 {cur(x[seen, 0].min())} ~ {cur(x[seen, 0].max())}）："
    if got is None:
        return ["", head + "這幾個溫度的 ΔI 差不多大，看不出來；要量到 ΔI 剩一半以下的溫度"], None
    p, e = got
    if e > TP.SURE:
        return ["", head + f"不對稱 ∝ (ΔI) 的 {p:.1f} ± {e:.1f} 次方，還分不出是哪一種；要更多溫度、或量到 ΔI 剩一半以下"], None
    same = TP.fits(p, e)
    return ["", head + f"不對稱 ∝ (ΔI) 的 {p:.2f} ± {e:.2f} 次方 → " + ("和" + "、".join(f"「{t}」" for t in same) + ("都合，分不開" if len(same) > 1 else "合") if same else "三種都不合"),
            "  對照：整條一起縮放 1、沒有反轉中心的薄膜理論 1.4 ~ 1.6、電流自己的磁場 2（薄膜理論不是接面，只拿來比；合不代表就是）"], ("不對稱 ∝ Ic 的", f"{p:.2f} ± {e:.2f} 次方")


def crest(w):
    """ΔI 的最大值（最高三點的中位數，一個尖刺不算）。"""
    v = w[np.isfinite(w)]
    return float(np.median(np.sort(v)[-3:])) if len(v) >= 3 else np.nan


def span_over(B, w, part=0.5):
    """ΔI 還有最大值 part 以上的磁場範圍 → (寬, 左右都掉下去了嗎)；太少點 → None。"""
    ok = np.isfinite(w)
    top = crest(w)
    if ok.sum() < 5 or not top > 0:
        return None
    b, on = B[ok], np.flatnonzero(w[ok] >= part * top)
    return float(abs(b[on[-1]] - b[on[0]])), bool(on[0] > 0 and on[-1] < ok.sum() - 1)


def _table(q, at, cur_u, ss, bu, fs):
    rows = [[f"磁場 ({bu})", f"I⁺ ({cur_u})", "I⁻", "ΔI = I⁺ − I⁻", "I⁺ + I⁻", "η"]]
    for b, (p, n, d, e) in zip(at, read_at(q, [x * ss for x in at])):
        rows.append([_n(b, 6)] + (["—"] * 5 if not np.isfinite(d) else [_n(p / fs, 4), _n(-n / fs, 4), _n((p + n) / fs, 4), _plus(d / fs), _pc(100 * e)]))
    return ["  " + t for t in T.text_table(rows)]


def self_field(rows):
    """[(溫度, Ic 最大, 圓頂距離)…] → 距離跟不跟著 Ic：dict(slope = 距離變幾成 ÷ Ic 變幾成, n) 或 None。1 = 成正比（電流自己的磁場），0 = 不變。"""
    r = np.array([(a, b) for _t, a, b in rows if np.isfinite(a) and np.isfinite(b) and abs(b) > 0 and a > 0])
    if len(r) < 2 or np.ptp(np.log(r[:, 0])) < 0.2:
        return None
    k = np.polyfit(np.log(r[:, 0]), np.log(np.abs(r[:, 1])), 1)[0]
    return dict(slope=float(k), n=len(r))


def _shade(ax, qs, key, k, ss):
    """灰色 = 和 0 分不出來（校正後不到兩倍誤差）；好幾組 → 每個磁場畫最寬的。圖例不寫（會多一行擋到線），寫在標題。"""
    B = np.unique(np.concatenate([q["B"] for q in qs]))
    lows, highs = [], []
    for q in qs:
        lo, hi = gray(q, key)
        o, on = np.argsort(q["B"]), np.isfinite(lo) & np.isfinite(hi)
        o = o[on[o]]
        if len(o) > 1:
            lows.append(np.interp(B, q["B"][o], lo[o], left=np.nan, right=np.nan))
            highs.append(np.interp(B, q["B"][o], hi[o], left=np.nan, right=np.nan))
    if not lows:
        return
    lo, hi = np.fmin.reduce(lows), np.fmax.reduce(highs)
    ax.fill_between(B / ss, lo * k, hi * k, color="0.5", alpha=0.22, lw=0, zorder=0.5, gid="nohover", label="_nolegend_")


# ---------------------------------------------------------------- 沒有配成對的（v2.205.0，使用者 2026-12-30 的影片：「好像沒有包含所有選取數據」）
LONE_COLORS = ["#d97706", "#0e7490", "#4d7c0f", "#be185d"]


def left_out(parts, pairs, by):
    """選了、描得到線，但是沒有配成一對的那幾邊（同一個溫度、閘極沒有另一種電流，或另一種電流已經和別張配了）；照 run 排。"""
    used_ = {id(q) for g in pairs for q in g}
    return sorted((q for q in parts if id(q) not in used_ and np.isfinite(side_line(q, by)).any()), key=lambda q: q["run"])


def pair_anyway(app):
    """一鍵：剩下的 I⁺、I⁻ 溫度標示不一樣也配成一對。"""
    app.set_params({"jde_cross": True})
    app.status("溫度標示不同的也配成一對：圖例兩個溫度都寫；不要的話在參數「ΔI」把「溫度標示不同的也配成一對」取消", "ok")


def _no_line(items, parts, by):
    """選了但是一點都沒畫的：整張描不到 Ic。"""
    has = {r for q in parts if np.isfinite(side_line(q, by)).any() for r in AV.runs_in(q)}
    return [(it.run_id, "描不到 Ic（電流不夠大、還在量，或沒有跳變）；到「描出隨磁場變的 Ic」看是哪裡") for it in items if it.run_id not in has]


def _pair_more(could):
    return [(f"溫度不同也配成一對（run {AV.who(could[0][0])}、{AV.who(could[0][1])}）", pair_anyway)] if could else []


def open_controls(app):
    """圖上方「對照實驗」：要排除哪些假的來源、哪幾項量過了（gui/controls_ui.py）。"""
    from ..gui.controls_ui import open_dialog
    open_dialog(app)


def left_words(lone, names, pairs, could):
    """沒有配成對的寫在文字結果最上面：是哪幾張、為什麼、怎麼補。"""
    if not lone:
        return []
    out = [f"⚠ 選的裡面有 {len(lone)} 張沒有配成對，只畫在最上面的 Ic 圖（ΔI、I⁺ + I⁻ 要同一個溫度的正、負兩張）："]
    for q, name in zip(lone, names):
        side, other = ("I⁺", "I⁻") if q["side"] > 0 else ("I⁻", "I⁺")
        same = [g for g in pairs if any(T.same_state(q, w) for w in g)]
        who = f"run {AV.who(q)}" + ("" if name.startswith("run ") else f"（{name}，{side}）")
        why = f"同一個溫度的 {other}（run {AV.who(same[0][1 if q['side'] > 0 else 0])}）已經和 run {AV.who(same[0][0 if q['side'] > 0 else 1])} 配成一對；要換成這一張，就在清單拿掉那一張" if same \
            else f"選的裡面沒有同一個溫度的 {other}"
        out.append(f"  {who}：{why}")
    if any(not any(any(T.same_state(q, w) for w in g) for g in pairs) for q in lone):
        out.append("  清單裡有同一個溫度、電流往另一邊掃的那一張的話，圖上方會有「補上缺的另一邊」")
    for a, b in could[:3]:
        out.append(f"  run {AV.who(a)} 和 {AV.who(b)} 只差在標的溫度（{T.two_temps(a, b)}）：標錯了、或差一點沒關係，就按「溫度不同也配成一對」")
    return out + [""]


# ---------------------------------------------------------------- 功能
def one_way_scans(parts):
    """選的這幾筆照掃場方向分開，每個方向都是同一次量測（好幾趟）嗎 → [(往上掃？, 那幾條描線, rounds.Set)…]，只列走了好幾趟的；有一個方向不是同一次（隔很久又重掃的）→ []。"""
    out = []
    for up in (True, False, None):
        mine = [q for q in parts if T.swept_up(q) is up]
        if len({q["run"] for q in mine}) < 3:                                # 一趟（+I、−I 各一張）：沒有好幾趟可以平均
            continue
        done = RD.same([q["it"].info for q in mine])
        if done is None:
            return []
        out.append((up, mine, done))
    return out


def _warm(items, p, progress):
    T._warm(items, dict(p, tr_iv=False), progress)
    LV.warm(items)                                                           # 大的那一跳之前電壓先離開 0 的地方（v2.226.0）


@analysis("2D", NAME, group="比較（正負、溫度）", icon="►", order=120, multi=True, needs_sc="Ic", twins=True, modes=("current_bias",), conditions=("field",), compute=_warm, params=[
    P("jde_at", "要讀的磁場（逗號分開；空白 = 自動）", "", section="ΔI", tip="照圖上磁場軸的單位，例如 -5, -2, 0, 2, 5。這幾個磁場的 I⁺、I⁻、ΔI = I⁺ − I⁻、I⁺ + I⁻ 列成一張表，圖上畫菱形"),
    P("jde_zero", "真正的零磁場（空白 = 自動找中心）", "", section="ΔI",
      tip="知道殘留磁場是多少就填（圖上的單位）。自動 = 正負反過來疊得最合的中心，那是假設正負對稱找出來的，會看不到零磁場也有的二極體效應"),
    I0.param("ΔI"),
    P("jde_ic", "用哪一個電流當 Ic", LV.KINDS[0], LV.KINDS, section="ΔI", tip="有的樣品大的那一跳之前電壓就先慢慢長出來：這兩個地方都有人叫 Ic，正負差可以不一樣。JDE 照定義看的是電壓第一次離開 0（最小的 Ic，超過雜訊五倍才算）。自動：平常照描線描到的；"
      "描線在有的磁場、有的溫度讀到先離開 0 的地方，有的讀到大的那一跳，相減就沒有意義，這時候全部改用電壓第一次離開 0，第一行會寫。自己選了第二個 Ic、或填了「只在這段 |I| 找」就照描線"),
    P("jde_by", "照哪一種描點", BY[0], BY, section="ΔI", tip="原始的 V：每個磁場都描得到。dV/dI 的峰：跳得明顯的地方比較準，看不到亮線的磁場用原始的 V 補"),
    P("jde_page", "看哪一頁", PG.ALL, PG.PAGES, section="ΔI", shared=True, tip="同一組數字，換一組圖：" + "；".join(f"{k} = {PG.ASK[k]}" for k in PG.PAGES) + "。文字結果、匯出不變。左邊「哪一頁」也可以換"),
    P("jde_merge", "接上補掃的", True, section="ΔI", tip="同一種電流、同一個溫度、往同一邊掃的補掃（範圍窄、格子細；或原本電流沒掃到 Ic、補掃的掃得比較大）一起選起來，就把那一段換成補掃的。重疊的地方對得上才接，接縫不會被當成跳點；關掉 = 補掃的自己算一組"),
    P("jde_cross", "溫度標示不同的也配成一對", False, section="ΔI", tip="選的裡面剩下沒配到的 I⁺、I⁻，接點、閘極、磁場範圍都一樣，只有標的溫度不同（標錯了，或差一點沒關係）：也配成一對。"
      "圖例兩個溫度都寫；兩個溫度差很多的話，I⁺ + I⁻ 裡面會混進溫度造成的差"),
    P("jde_rows", "好幾個溫度怎麼排", TM.WAYS[0], TM.WAYS, section="ΔI", tip="一列一個溫度：左邊 I⁺ 和 |I⁻| 疊在一起、塗色 = 差多少，右邊 η，最下面是 η、ΔI 對溫度。判斷有沒有二極體效應、到幾 K 消失用這個。疊在一起：每個溫度一個顏色，比 ΔI 的形狀用"),
    P("jde_list", "要列出來的溫度（空白 = 自動挑六個）", "", section="ΔI", active=lambda p: p.get("jde_rows") != TM.WAYS[2], needs="「好幾個溫度怎麼排」選一列一個溫度", tip="例如 0.5, 1.2, 2.4。沒有列出來的，表格和對溫度的圖還是都有"),
    P("jde_avg", "同樣條件重掃的平均", False, section="ΔI", shared=True, tip=AV.TIP),
    P("jde_align", "整條移了的先對齊再平均", False, section="ΔI", shared=True, active=lambda p: bool(p.get("jde_avg")), needs="勾了同樣條件重掃的平均", tip=AV.ALIGN),
    P("jde_jump", "標出跳點", True, section="ΔI", tip="ΔI 那張圖上的細直線：Ic 一格就跳到另一個高度的磁場（紅 = I⁺、藍 = I⁻），淡色塊 = ΔI 因為兩頭各跳一次而高（低）一截的地方。選好幾個溫度時只寫在文字結果"),
    P("jde_band", "標出和 0 分不出來的範圍", True, section="ΔI", tip="I⁺ + I⁻（和 η）那張圖的灰色：校正後不到兩倍誤差，線落在裡面 = 看不出正負不一樣大。誤差 = 讀數的誤差、點和點之間的隨機跳動，取大的；兩張之間溫度飄掉的不在裡面。選好幾個溫度時每個磁場畫最大的那一個"),
    P("jde_onestep", "標出：只有一邊先跳的（淡色）", False, aux=True, shared=True, tip="有的磁場只有一個方向的電流先跳一小步，另一個方向直接整個跳上去：ΔI、I⁺ + I⁻、η 在那裡是兩種不同的跳變相減。勾了那幾段畫成淡色，Ic 那張把先跳的那一小步畫成空心點；"
      "不勾整條同一個顏色，文字結果照樣寫有幾個磁場。數字不變。想兩邊都用同一種：「用哪一個 Ic」改成主要跳上去的"),
    P("jde_eta", "加畫：η 對磁場", False, aux=True, shared=True, tip="η =（I⁺ + I⁻）÷（I⁺ − I⁻），I⁻ 是負的；就是文獻的（Ic⁺ − |Ic⁻|）÷（Ic⁺ + |Ic⁻|），二極體效率。除過大小，不同溫度、不同樣品比得起來"),
    P("jde_2d", "加畫：量到的 2D、I⁺ 和 |I⁻| 疊在一起", False, aux=True, shared=True, tip="0 → +I、0 → −I 拼成一張 |V| 的色圖（對數的顏色：接面的小電壓、更上面的大跳都看得到），好幾趟的先平均，疊上描出來的 Ic；"
      "再一張是 I⁺ 和 |I⁻|（翻上來）疊在一起、拉近看，± = 每一趟差多少。看線有沒有描在真的跳上去的地方、哪一段磁場哪一邊比較大。只有一組（一個溫度）的時候才畫"),
    P("jde_leave", "加畫：電壓第一次離開 0 的地方", False, aux=True, shared=True, tip="大的那一跳之前，電壓可能就先長出來了（斜率變了、沒有跳）：那是照定義最小的 Ic，正負差可能和大的那一跳不一樣。上面一張是先離開 0 的 I⁺、|I⁻|（細線 = 大的那一跳，"
      "往下掃的空心）；下面一張固定一個電流比電壓，不用挑標準：+I 和「磁場翻過來的 −I」疊得起來 = 二極體效應的對稱。扣掉一直都在的小電阻、超過雜訊五倍才算。數字在文字結果，往上掃、往下掃一起選會比兩個方向一不一樣"),
    P("jde_T", "加畫：ΔI、不對稱對溫度", False, aux=True, shared=True, tip="一個溫度一點：ΔI 的最大值、I⁺ + I⁻ 差最多的地方差多少。⇩ CSV 的 dI_by_T 一個溫度一列。要選兩個溫度以上"),
    P("jde_map", "加畫：不對稱的色圖（磁場 × 溫度）", False, aux=True, shared=True, tip="五個溫度以上才有：一個溫度一列，顏色 = I⁺ + I⁻（紅 = I⁺ 大、藍 = I⁻ 大、白 = 一樣大）；同時勾了「η 對磁場」，顏色就是 η。"
      "不對稱從幾 K 開始出現、最大的磁場有沒有隨溫度移，一張看完。只畫量到的溫度，不內插；灰色 = 沒有量"),
    P("jde_jT", "加畫：跳點的磁場對溫度", False, aux=True, shared=True, tip="每個跳點在哪個磁場跳（▲ 變大、▼ 變小；紅 = I⁺、藍 = I⁻），同一個跳點用線接起來：直的往上 = 固定在同一個磁場，斜的 = 跟著溫度移。要選兩個溫度以上"),
    P("jde_strict", "加畫：四張的嚴格檢查", False, aux=True, shared=True, tip="往上掃的 I⁺ 減掉往下掃的 I⁻（磁場反過來），另外兩張也一樣。在 0 附近來回 = 不對稱都是磁場造成的；一直在 0 的上面（下面）= 有不隨磁場反號的部分。要有往上、往下掃各一對"),
    P("jde_split", "加畫：往上、往下掃拆成兩部分", False, aux=True, shared=True, tip="同一個溫度往上掃、往下掃都有才行。不隨掃場方向變的（二極體效應在這裡）和跟著掃場方向換的（卡住的磁通）分開畫；"
      "好幾個溫度就畫兩部分各多大、磁滯多寬對溫度。更上面那一跳（接面已經有電壓，不算 JDE）也照樣拆，寫在文字結果"),
    P("jde_norm", "加畫：ΔI ÷ 最大", False, aux=True, shared=True, tip="每個溫度的 ΔI 除以自己的最大值，疊在一起比形狀：重疊 = 整條一起變小；不重疊 = 只有某一段磁場變小。要選兩個溫度以上"),
    *[q for q in T.trace_params() if q.key not in ("tr_by",)],
], help="選兩張 2D：一張掃 0 → +I、一張掃 0 → −I（同一段磁場）。只畫描出來的點，I⁻ 不翻轉、保留負號：I⁺ 和 I⁻、ΔI = I⁺ − I⁻（超導範圍多寬）、"
        "I⁺ + I⁻（正負不對稱多少，看二極體效應用這個）對磁場。不對稱再拆成「磁場反過來會反號」和「不變號」：不變號的才是零磁場也有的。可以一次選好幾個溫度。")
def diode(fig, items, p):
    from ..analysis1d._common import empty_page
    v0 = load_view(items[0])
    fs, ss = v0.f_scale or 1.0, v0.s_scale or 1.0
    unit, bu = (s.partition(" (")[2].rstrip(")") for s in (v0.f_label, v0.s_label))
    by, pp = p.get("jde_by", BY[0]), T.own_lines(items, dict(p, tr_by=T.BY[0], tr_fill=False), fs)      # 一邊在這段磁場完全不變也拿來比（v2.208.0）
    from ..core.registry import sharp
    parts = [dict(q, it=it, run=it.run_id, m=m) for it in items for m in [sharp(it).map2d()] for q in T.item_parts(m, pp, fs, it.run_id)]
    lock = any(q["lock"] for q in parts)
    by = BY[1] if lock else by                                               # lock-in 量到的就是 dV/dI，沒有「原始的 V」：照峰描（v2.208.0）
    merged, meant, kind0 = [], [], "v" if by == BY[0] else "d"
    alike = T.same_state                                                     # 切換、退回分開（AV.same_scan、MG.together 自己看）
    cooled_ = lambda a, b: bool(FL.apart(items, [(a, b)]))      # noqa: E731
    again = AV.groups(parts, alike, T.swept_up) if len(parts) > 2 else []
    temps_ = [q["it"].T for q in parts if q["it"].T is not None]
    way_, one_T = p.get("jde_rows", TM.WAYS[0]), not temps_ or all(near_T(t, temps_[0]) for t in temps_)
    add_ = any(MG.higher(a, b) for a in parts for b in parts if a is not b and a["side"] == b["side"])      # 補掃沒掃到 Ic 的那一段：補掃的走了好幾趟就先平均再接（v2.225.0）
    scans = one_way_scans(parts) if one_T else []
    once = one_T and bool(again) and way_ == TM.WAYS[0] and not p.get("jde_avg") and bool(scans)      # 同一次量測的好幾趟：自動平均（要一趟一趟看：排法）；往上掃、往下掃各量一次的也是（v2.226.0）
    each_T = way_ != TM.WAYS[2] and not one_T                                # 好幾個溫度、一列一個：同一個溫度重掃的自動平均，不然同一個溫度會佔好幾列（v2.224.0）
    passes = [w for up_, mine, done_ in scans for w in [dict(up=up_, rows=PA.look(mine, done_, lambda q: side_line(q, by)))] if w["rows"]]      # 每一趟的細節（v2.226.0）：平均之前看
    if (p.get("jde_avg") or each_T or once or add_) and again:                               # 同樣條件重掃的平均（v2.196.0）；再接補掃的
        parts, meant = AV.together(parts, lambda q: side_line(q, by), alike, T.swept_up, cooled_, lambda a, b: T._shift(a, b, kind0) if np.isfinite(a[kind0]).any() and np.isfinite(b[kind0]).any() else None, T.reading, bool(p.get("jde_align")), T.tracer(pp, fs),
                                    one=lambda a, b: RD.same([a["it"].info, b["it"].info]) is not None)
    if p.get("jde_merge", True) and len(parts) > 2:                          # 補掃中間一小段的細格子：對得上才接（v2.190.0）
        def loose(q):
            got_ = [w for w in T.item_parts(q["m"], dict(pp, tr_static=False), fs, q["run"]) if w["side"] == q["side"]] if p.get("tr_static", True) else []
            if not got_:
                return None
            one = dict(got_[0], it=q["it"], run=q["run"], m=q["m"])
            if meant:                                                        # 要和平均過的接：也帶著自己的校正和 ±
                one.update({k_ + kind_: w for kind_ in ("v", "d") for k_, w in zip(("more_", "sure_"), T.reading(one, kind_))})
            return one
        parts, merged = MG.together(parts, lambda q: side_line(q, by), alike, T.swept_up, cooled_, loose)
    pos, neg = [q for q in parts if q["side"] > 0], [q for q in parts if q["side"] < 0]
    pairs = [(pos[0], neg[0])] if len(pos) == len(neg) == 1 else T.match_pairs(pos, neg)
    spare = left_out(parts, pairs, by)
    could = T.cross_pairs([q for q in spare if q["side"] > 0], [q for q in spare if q["side"] < 0]) if pairs or len(spare) > 2 else []
    if p.get("jde_cross"):                                                   # 溫度標示不一樣也配（使用者自己按的）
        pairs, could = pairs + could, []
    if not pairs and pos and neg:                                           # 正、負都有，但是溫度（閘極）都不一樣
        say = "、".join(f"run {AV.who(q)}（{T.vary([(q, None), (None, r)])[2][0]}，{'I⁺' if q['side'] > 0 else 'I⁻'}）" for q, r in [(q, (neg if q["side"] > 0 else pos)[0]) for q in (pos + neg)[:4]])
        empty_page(fig, "選的正、負電流不是同一個溫度（或閘極），配不成對", f"{say}{' …' if len(pos + neg) > 4 else ''}\n按圖上方「補上缺的另一邊」，或在清單各選同一個溫度的正、負兩張。")
        return Result(text=f"選的正、負電流不是同一個溫度（或閘極），配不成對：{say}", actions=_pair_more(could) + [("補上缺的另一邊", T.stay(T.add_missing))])
    if not pairs:
        have = "正" if pos else "負"
        few = min(len(sharp(it).map2d().z.values) for it in items)
        if few < FEW_B and len(items) > 1 and OS.both_sides([it.info for it in items]):      # 正、負都選了，可是剛開始量：不要寫成少選一張（v2.224.0）
            empty_page(fig, f"才量了 {max(few, 1)} 個磁場，還畫不出來", f"至少要 {FEW_B} 個磁場才描得出 Ic。還在量的話會自己更新，等一下就有；\n掃過 0 以後磁場中心才算得出來")
            return Result(text=f"正、負電流都有，可是才量了 {max(few, 1)} 個磁場：至少要 {FEW_B} 個才描得出 Ic。還在量就等一下，會自己更新。")
        empty_page(fig, "要有正、負電流兩張才能比", f"現在只有{have}電流的：按圖上方「加上另一邊電流的」，\n或按住 Ctrl 再選一張 0 → {'−' if pos else '+'}I、同一段磁場的")
        return Result(text="要有正、負電流兩張（同一段磁場）才能算 ΔI = I⁺ − I⁻。", actions=[("加上另一邊電流的", T.stay(T.open_pair))])
    many = len(pairs) > 1
    xs, xlab, names = T.vary(pairs)
    if many:
        o = sorted(range(len(pairs)), key=lambda i: xs[i])
        pairs, xs, names = [pairs[i] for i in o], [xs[i] for i in o], [names[i] for i in o]
    mixed_T = [i for i, g in enumerate(pairs) if T.two_temps(*g)]            # 正、負溫度標示不一樣的那幾對：名字兩個溫度都寫
    if many and xlab == "T (K)":
        names = [T.two_temps(*g) or n for g, n in zip(pairs, names)]
    traced, pick_ = pairs, p.get("jde_ic", LV.KINDS[0])                       # 描線原本描到的；用哪一個 Ic（v2.227.0）
    leave_ = {} if lock or by != BY[0] else {i: w for i, g in enumerate(pairs) for w in [LV.look(*g)] if w}      # 大的那一跳之前，電壓就先離開 0 的（v2.226.0）
    own_ = SM.which(p) != 1 or any(pp.get(k_) not in (None, "") for k_ in ("tr_lo", "tr_hi"))      # 自己選了第二個 Ic、自己限了範圍：照你的
    both_kinds_ = pick_ == LV.KINDS[0] and not own_ and LV.mixed(pairs, leave_)      # 描線一條裡面混了兩種
    pick_ = LV.KINDS[1] if both_kinds_ else LV.KINDS[3] if pick_ == LV.KINDS[0] else pick_
    pairs = [LV.swapped(g, leave_.get(i), pick_) for i, g in enumerate(pairs)]
    lone = left_out(parts, traced, by)                                       # v2.205.0：沒有配成對的也畫出來（以前直接不見：選 8 張只看得到 6 張）
    both_ = pairs + [(q, None) if q["side"] > 0 else (None, q) for q in lone]
    cols = T.group_colors(both_, items) if many else [HU.DELTA] + LONE_COLORS * (1 + len(lone) // len(LONE_COLORS))
    warm_ = [q["it"].T for g in pairs for q in g if q["it"].T is not None]
    alone = [f"run {AV.who(q)}" if q["it"].T is None or warm_ and all(near_T(q["it"].T, t) for t in warm_) else fmt_T(q["it"].T) for q in lone]
    runs = [" / ".join(dict.fromkeys(AV.who(q) for q in g)) for g in pairs]
    tagged = [n if n.startswith("run ") and "/" not in r else f"{n} ({r})" for n, r in zip(names, runs)]
    z = to_float(p.get("jde_zero"))
    got = [measure(a, b, by, None if z is None else z * ss) for a, b in pairs]
    zero, off_ = I0.look(pairs), lambda r: I0.value(p, fs, r)                # 電流零點（v2.206.0）
    ok = [i for i, q in enumerate(got) if np.isfinite(q["d"]).any()]
    part = [unfinished(a, b, ss, bu) for a, b in pairs]
    done = [T.settled(a, b, lambda q: side_line(q, by), ss, bu) if t and z is None else "" for t, (a, b) in zip(part, pairs)]      # 另一張還在量：中心定了沒（v2.213.0）
    short_ = [i for i in range(len(pairs)) if i not in ok and any(T.not_reached(q) for q in pairs[i])]      # 電流沒掃到 Ic，沒有一個磁場兩邊都有（v2.206.0）
    if not ok and short_:
        top_ = "、".join(f"{'I⁺' if q['side'] > 0 else 'I⁻'}（run {AV.who(q)}）掃到 {T.not_reached(q) / fs:.4g} {unit}" for q in pairs[short_[0]] if T.not_reached(q))
        empty_page(fig, "電流沒掃到 Ic，沒有一個磁場 I⁺、I⁻ 兩邊都量得到", f"{top_}，真正的 Ic 更大。\n電流掃大一點再量，才算得出 ΔI、I⁺ + I⁻。")
        return Result(text=f"電流沒掃到 Ic：{top_}，真正的 Ic 更大。沒有一個磁場 I⁺、I⁻ 兩邊都量得到，算不出 ΔI、I⁺ + I⁻。", actions=[("看描到哪裡", lambda app: app.features.select(T.NAME))])
    if not ok:
        raise ValueError(next((t[2:].partition("。")[0] + "。兩張都有的那一段描不到線：還在量就等量完再看" for t in part if t), "") or "正、負兩張沒有同一個磁場都描得到的點：到「描出隨磁場變的 Ic」看線描在哪裡")
    at = fields(p.get("jde_at"), np.concatenate([got[i]["B"] for i in ok]), ss)
    self_rows = [(x, got[i]["top"], got[i]["sep"]) for i, x in enumerate(xs)] if many and xlab == "T (K)" else []
    apart_ = [abs(r[2]) for r in self_rows if np.isfinite(r[2])]
    if apart_ and max(apart_) < max(float(np.median(np.abs(np.diff(got[i]["B"])))) for i in ok):      # 每個溫度都差不到一格磁場：是雜訊，不談它跟不跟著 Ic（v2.213.0）
        self_rows = []
    far = len([r for r in self_rows if np.isfinite(r[2])]) >= 3
    more, norm = bool(p.get("jde_eta")), bool(p.get("jde_norm")) and len(ok) > 1
    eta_map = more                                                            # 對磁場、溫度的色圖畫哪一個：勾了「加畫 η」就是 η
    fours = four_sets(pairs, got, ok)                                         # 同一個溫度，往上、往下掃各一對
    heat = many and xlab == "T (K)"
    hot, hopT = bool(p.get("jde_T")) and heat, bool(p.get("jde_jT")) and heat and any(got[i]["up"] or got[i]["down"] for i in ok)
    sure = bool(p.get("jde_strict")) and bool(fours)
    two_way = []                                                             # 往上、往下掃都有的溫度：拆成兩部分（v2.229.0）
    for i, j in TW.sets(pairs, ok):
        r_ = TW.look(got[i], got[j])
        if r_:
            two_way.append((where_T(pairs[i]), "" if not many or names[i] in T.WAY.values() else names[i].rstrip(" ↑↓"), tuple("、".join(dict.fromkeys(str(AV.who(q)) for q in pairs[k])) for k in (i, j)), r_, TW.upper(pairs, got, i, j, pp, fs) if p.get("jde_split") else None))
    apart_ = bool(p.get("jde_split")) and bool(two_way)
    n_apart = 0 if not apart_ else 2 if len({r[0] for r in two_way if r[0] is not None}) > 1 else 1
    if n_apart == 2:
        two_way = sorted([r for r in two_way if r[0] is not None], key=lambda r: r[0])
    enough = heat and len({round(float(xs[i]), 4) for i in ok}) >= MAP_T
    chart = bool(p.get("jde_map")) and enough
    rest = iter(range(3, 10))                                                  # 加畫的一張一列，照這個順序往下排
    page = PG.chosen(p)                                                       # 分成五頁看（v2.230.0）：上下三張、加畫的都不用
    paged = page != PG.ALL
    rowed = not paged and many and TM.wanted(p.get("jde_rows", TM.WAYS[0]), len(ok))         # 一列一個溫度（v2.224.0）：η、對溫度的圖本來就有，不用再加畫
    show = TM.choose(xs if heat else list(range(len(xs))), ok, p.get("jde_list") if heat else "") if rowed else []
    if rowed:
        more, hot, chart = False, False, (chart or len(show) < len(ok)) and enough
    flat = bool(p.get("jde_2d")) and len(pairs) == 1 and not rowed and BM.ready(*pairs[0])
    low_on = bool(p.get("jde_leave")) and bool(leave_) and not rowed
    if paged:
        more = norm = hot = chart = hopT = sure = far = flat = low_on = apart_ = False
        n_apart = 0
    n_more = more + norm + hot + chart + hopT + sure + far + 2 * flat + 2 * low_on + n_apart
    fig._lta_page = page if paged else None
    fig._lta_rowed = rowed                                                   # 「看哪張」只用在疊在一起的（gui/pairbar.py）
    if paged:
        from matplotlib.figure import Figure
        gs, base = None, Figure(figsize=fig.get_size_inches(), dpi=fig.dpi).add_gridspec(3, 1)
    elif rowed:
        from matplotlib.figure import Figure
        rest = iter(range(len(show) + heat, len(show) + heat + 10))
        gs = fig.add_gridspec(len(show) + heat + n_more, 1, height_ratios=[1.0] * len(show) + [1.05] * heat + [1.1] * n_more)
        base = Figure(figsize=fig.get_size_inches(), dpi=fig.dpi).add_gridspec(3, 1)      # 疊在一起的那三張不用：畫在看不到的圖上，下面的程式照舊
    else:
        gs = base = fig.add_gridspec(3 + n_more, 1, height_ratios=[1.35, 0.95, 1.0] + [0.8] * n_more)

    def extra(**kw):
        one = fig.add_subplot(gs[next(rest)], **kw)
        one._lta_extra = True                                                 # 自己按「輔助」加畫的：「看哪張」只看一張時也要看得到（gui/pairbar.py）
        return one
    ax = base.figure.add_subplot(base[0])
    axw, axd = base.figure.add_subplot(base[1], sharex=ax), base.figure.add_subplot(base[2], sharex=ax)
    calc = {}                                                                 # ΔI、不對稱、η 也點得到：那個磁場的 I⁺、I⁻ 哪一點離旁邊比較遠，就刪那一點（v2.193.0）
    for i in ok:
        a, b = pairs[i]
        (ya, ka), (yb, kb), near_ = (side_line(a, by), used(a, by)), (side_line(b, by), used(b, by)), got[i]["near"]
        pa, pb = [T.pid_at(a, j, ka[j]) for j in range(len(ya))], [T.pid_at(b, j, kb[j]) for j in range(len(yb))]
        calc[i] = [pa[j] if x_ >= y_ else pb[k] for j, (k, x_, y_) in enumerate(zip(near_, J.off_line(ya), J.off_line(yb)[near_]))]

    def clickable(one, ln, i, y):
        return [(x_, y_, pid, one, False, ln, f"{names[i]} 的 I⁺、I⁻" if many else "I⁺、I⁻") for x_, y_, pid in zip((got[i]["B"] / ss).tolist(), y.tolist(), calc[i]) if y_ == y_]
    ax._lta_rows = 2                                                        # 三張以上：放不下就往下捲，不要擠扁
    halves = [one_sided(a, b, q, by) if i in ok else None for i, ((a, b), q) in enumerate(zip(pairs, got))]
    uneven = [None if s is None else (s["up"] != s["down"]) & np.isfinite(q["d"]) for s, q in zip(halves, got)]      # 只有一邊先跳一小步的磁場：畫淡
    lopsided, tell = any(w is not None and w.any() for w in uneven), bool(p.get("jde_onestep"))
    alone_ = [w if tell else None for w in uneven]
    hole = [torn(a, b, q["near"]) if i in ok else None for i, ((a, b), q) in enumerate(zip(pairs, got))]
    seconds = [second_pair(*pairs[i], by) for i in range(len(pairs))]          # 換成另一種 Ic 的 ΔI、I⁺ + I⁻（有兩種的才有；v2.205.0）
    first_two = next((m for g in both_ for q in g if q is not None and "traced" not in q for m in AV.members(q) if SM.shown(m)), None)      # 圖例只寫一次
    pts, call = [], {}                                                        # call：{"60+": "1.2 K I⁺"}，框到好幾條線時問要刪哪一條（v2.193.0）
    ax.axhline(0, color="0.6", lw=0.9, gid="nohover")
    for i, (a, b) in enumerate(both_):
        for q, sign, mk in ((a, 1, "o"), (b, -1, "s")):                      # I⁻ 不翻轉：畫在 0 的下面（使用者 2026-12-28）
            if q is None:                                                    # 沒有配成對的：只有這一邊
                continue
            y, col, half = sign * side_line(q, by), cols[i] if many or i >= len(pairs) else T.COL[sign], i >= len(pairs)
            who_ = alone[i - len(pairs)] if half else names[i]
            deg = f"（{fmt_T(q['it'].T)}）" if not many and mixed_T else ""     # 只有一對、溫度標示不一樣：圖例也寫溫度
            if half:
                lab = f"{'I⁺' if sign > 0 else 'I⁻'}　{who_}（沒有配對）" if who_.startswith("run ") else f"{who_} ({AV.who(q)}，只有 {'I⁺' if sign > 0 else 'I⁻'})"
            else:
                lab = (tagged[i] if sign > 0 else "_nolegend_") if many else ("I⁺" if sign > 0 else "I⁻") + f"　run {AV.who(q)}{deg}"
            name = (f"{who_} " if (many or half) and not who_.startswith("run ") else "") + ("I⁺" if sign > 0 else "I⁻") + ("" if many and not who_.startswith("run ") else f"（run {AV.who(q)}）")
            call.update({f"{r}{'+' if sign > 0 else '-'}": name for r in AV.runs_in(q)})
            line = GL.join(q["B"] / ss, y / fs, **T.torn(q))                  # 刪掉的、描不到的磁場：線直接接到下一點（v2.216.0）
            if len(both_) < 3:
                ln, = ax.plot(*line, marker=mk, ls="-", color=col, ms=3, lw=0.9, label=lab)
            else:                                                            # 三個溫度以上：只畫線，點會互相蓋住；旁邊都沒有描到的單獨一點才畫（v2.189.0）
                on = np.isfinite(line[1])
                single = np.flatnonzero(on & ~np.r_[False, on[:-1]] & ~np.r_[on[1:], False])
                ln, = ax.plot(*line, marker=mk, ls="-", color=col, ms=3, lw=1.2, markevery=list(single), label=lab)
            if not half and len(both_) < 3 and alone_[i] is not None and alone_[i].any() and SM.has(q):
                hollow(ax, q, y, ss, fs, mk, col, tagged[i] if many else lab)
            kind = used(q, by)
            if "traced" in q:                                                # 換成電壓第一次離開 0（大的那一跳）的：點就是畫出來的那一點
                pts += [(float(q["B"][j] / ss), float(y[j] / fs), T.pid_at(q, j, "v"), ax, j in q["moved_v"], ln, name) for j in np.flatnonzero(np.isfinite(y))]
                continue
            if "far" in q:                                                   # 平均過的：細線 = 原本的每一張；點平均的那一點 → 離其他幾張最遠的那一張的那一點
                pts += [(float(q["B"][j] / ss), float(y[j] / fs), T.pid_at(q, j, kind[j]), ax, False, ln, name) for j in np.flatnonzero(np.isfinite(y))]
            for m in AV.members(q):                                          # 沒有用到的那一種 Ic（v2.205.0）：細點線，I⁻ 也畫在下面
                SM.draw(ax, m, ss, fs, sign, color=col, label="" if m is first_two else None)
            for m in AV.members(q) if "far" in q else [q]:
                if m is not q and not many:
                    SK.note(ax.plot(*GL.join(m["B"] / ss, sign * side_line(m, by) / fs, **T.torn(m)), "-", color=col, lw=0.6, alpha=0.4, gid="nohover", label="_nolegend_")[0], SK.AVERAGED, lab)
                kind = used(m, by)
                for k in ("v", "d"):
                    off, raw = m["off_" + k], sign * m["raw_" + k] / fs
                    if off:
                        crossed(ax, m["B"][off] / ss, raw[off])
                    pts += [(float(m["B"][j] / ss), float(raw[j]), T.point_id(int(m["run_at"][j]) if "run_at" in m else m["run"], sign, m["row"][j], k, m["swap"][j]), ax, j in m["moved_" + k], ln, name)
                            for j in (np.flatnonzero(np.isfinite(raw)) if m is q else off) if np.isfinite(raw[j]) and (kind[j] == k or j in off)]
    for lo_, hi_ in sorted({tuple(round(x, 9) for x in q["part"]) for g in pairs for q in g if "part" in q})[:3] if not many else []:      # 接起來的地方標出來
        for k, x_ in enumerate((lo_, hi_)):
            ax.axvline(x_ / ss, color="0.55", lw=0.9, ls=(0, (3, 3)), gid="nohover")
        ax.annotate("中間是補掃的", ((lo_ + hi_) / 2 / ss, 0.02), xycoords=("data", "axes fraction"), ha="center", va="bottom", fontsize=7, color="0.4", gid="nohover")
    ax.set_ylabel(f"Ic ({unit})" if unit else "Ic")
    ax.set_xlabel(v0.s_label)
    if len(ok) == 1 and all("each" in q for q in pairs[ok[0]]):              # 好幾趟平均成一條的：每個磁場畫 ±（v2.225.0，使用者 2027-01-01「軟體要能分析這種平均後的數據」）
        for q, sign in zip(pairs[ok[0]], (1, -1)):
            ax.errorbar(q["B"] / ss, sign * side_line(q, by) / fs, yerr=reading(q, by)[1] / fs, fmt="none", ecolor=T.COL[q["side"]], elinewidth=0.8, label=BARS if sign > 0 else "_nolegend_")
    over = [LM.arrows(ax, it_, pp, ss, fs, {q["side"]: cols[i] if many or i >= len(pairs) else T.COL[q["side"]]}, signed=True, label=not many and k == 0, filled=got_)
            for i, g in enumerate(both_) for k, q in enumerate(g) if q is not None for it_, got_ in MG.scans(q)]      # 電流沒掃到 Ic 的磁場（v2.206.0；補掃的換掉的那一段不算，v2.225.0）
    top = max([x * fs for x in over] + [got[i]["top"] for i in ok] + [float(np.nanmax(side_line(q, by))) for q in lone] + [float(np.nanmax(q["other_v"])) for g in both_ for q in g if q is not None and SM.shown(q) and np.isfinite(q["other_v"]).any()]) / fs
    SK.add(ax)
    n_ = len(ax.get_legend_handles_labels()[0])
    roomy = fig.get_figwidth() * fig.dpi / dot(fig) > 560                      # 窄視窗：圖例少排幾欄
    wide = min(n_, 4 if many and roomy else 2)
    ax.set_ylim(-1.08 * top, top * (1.08 + 0.2 * -(-n_ // wide)))
    ax.legend(fontsize=7.5, ncol=wide, loc="upper center", columnspacing=1.3)
    axd.axhline(0, color="0.6", lw=0.9, gid="nohover")
    for i in ok:
        q = got[i]
        w = np.array(read_at(q, [x * ss for x in at]), float)
        for one, y, dots, name, c_ in ((axw, q["w"], w[:, 0] + w[:, 1], "ΔI = I⁺ − I⁻", HU.DELTA), (axd, q["d"], w[:, 2], "I⁺ + I⁻", HU.ODD)):
            col = cols[i] if many else c_
            ln = faded(one, q["B"] / ss, y / fs, alone_[i], hole[i], color=col, lw=1.3, label=tagged[i] if many else f"{name}　run {runs[i]}")
            pts += clickable(one, ln, i, y / fs)
            rd, = one.plot(at, dots / fs, "D", ms=5, color=col, mec="white", mew=0.7, label="_nolegend_" if many else "要讀的磁場", gid="nohover")
            rd._lta_read = True                                               # 論文圖預設不放（gui/paperfig.py）
        if np.isfinite(q["even"]).any() and not many:
            o_, lost = np.argsort(q["B"], kind="stable"), hole[i]["gone"]      # 這一條用到對面的磁場：對面刪掉的，這邊也會少
            lost = lost | (np.interp(2 * q["c"] - q["B"], q["B"][o_], lost[o_].astype(float), left=0.0, right=0.0) > 0)
            axd.plot(*GL.join(q["B"] / ss, q["even"] / fs, lost, hole[i]["stop"]), "--", color="0.35", lw=1.1, label="不隨磁場反號的部分", gid="nohover")
            axd.axvline(q["c"] / ss, color="0.5", lw=0.9, ls=":", gid="nohover")
            axd.annotate("你填的零磁場" if q["given"] else "對稱中心", (q["c"] / ss, 0.02), xycoords=("data", "axes fraction"), xytext=(-4, 2), textcoords="offset points", ha="right", va="bottom", fontsize=7, color="0.4", gid="nohover")
    if len(ok) == 1 and all("each" in q for q in pairs[ok[0]]):
        q = got[ok[0]]
        axd.errorbar(q["B"] / ss, q["d"] / fs, yerr=q["de"] / fs, fmt="none", ecolor=HU.ODD, elinewidth=0.8, label=BARS)
    least = [0.0, 0.0]                                                       # 電流沒掃到 Ic 的磁場：至少（最多）多少，畫空心三角形（v2.225.0）
    for n, i in enumerate(ok):
        high = LE.draw(axw, axd, *pairs[i], pp, by, ss, fs, cols[i] if many else HU.DELTA, cols[i] if many else HU.ODD, label=not any(least))
        least = [max(a, b) for a, b in zip(least, high)]
    told_two = False
    for i in ok:                                                              # 換成另一種 Ic：細點線（v2.205.0）
        two_ = seconds[i]
        if two_ is None:
            continue
        near_ = np.convolve(two_["on"], [1, 1, 1])[1:-1] > 0                # 多畫旁邊一點，線才接得起來
        for one, key, c_ in ((axw, "w", HU.DELTA), (axd, "d", HU.ODD)):
            one.plot(got[i]["B"] / ss, np.where(near_, two_[key], np.nan) / fs, ls=(0, (1, 1.3)), lw=1.2, color=cols[i] if many else c_, gid="nohover", label="_nolegend_" if told_two else f"細點線：用{SM.SHORT[1 if two_['use'] == 2 else 2]}")
        told_two = True
    band = bool(p.get("jde_band", True))
    if band:
        _shade(axd, [got[i] for i in ok], "d", 1.0 / fs, ss)
    if not many and p.get("jde_jump", True):
        q = got[ok[0]]
        for a_, b_, _d, _wa, _wb in q["blocks"][:2]:
            axw.axvspan(a_ / ss, b_ / ss, color=HU.DELTA, alpha=0.08, lw=0, gid="nohover")
        for side, xs_ in ((1, q["up"]), (-1, q["down"])):
            for k, (x_, _d) in enumerate(xs_):
                axw.axvline(x_ / ss, ymax=0.16, color=T.COL[side], lw=1.1, alpha=0.75, gid="nohover", label="_nolegend_" if k else ("I⁺" if side > 0 else "I⁻") + " 的跳點")
    axw.set_ylabel(f"ΔI = I⁺ − I⁻ ({unit})" if unit else "ΔI = I⁺ − I⁻")
    axd.set_ylabel(f"I⁺ + I⁻ ({unit})" if unit else "I⁺ + I⁻")
    axw.set_title("ΔI = I⁺ − I⁻：超導範圍多寬" + (f"（沒有 run {'、'.join(AV.who(q) for q in lone[:6])}：缺另一種電流）" if lone else ""), fontsize=9)
    axd.set_title("I⁺ + I⁻：正負不對稱多少（" + ("灰色裡面 = 和 0 分不出來）" if band else "看二極體效應）"), fontsize=9)
    hw, hi = (max([np.nanmax(np.abs(got[i][k])) for i in ok] + [np.nanmax(np.abs(q[k])) for q in seconds if q is not None]) / fs for k in ("w", "d"))
    hw, hi = max(hw, least[0]), max(hi, least[1])
    axw.set_ylim(0, 1.35 * hw if hw > 0 else None)
    axd.set_ylim(-1.1 * hi if hi > 0 else None, (1.8 if least[1] else 1.5) * hi if hi > 0 else None)
    for one in (axw, axd):
        one.set_xlabel(v0.s_label)
        SK.add(one)
        n_ = len(one.get_legend_handles_labels()[0])
        one.legend(fontsize=7.5, ncol=min(max(len(ok), 1), 4 if roomy else 2) if many else min(max(n_, 3), 4) if roomy else 2, loc="upper center", columnspacing=1.3)
    share, axes_, moves = ax, [ax, axw, axd], [ax]
    if rowed:                                                                # 一列一個溫度（_temps）
        pts = []

        def dots(q, sign, axis, ln, name, y):
            kind = used(q, by)
            if "far" in q:
                pts.extend((float(q["B"][j] / ss), float(y[j] / fs), T.pid_at(q, j, kind[j]), axis, False, ln, name) for j in np.flatnonzero(np.isfinite(y)))
                return
            for k in ("v", "d"):
                off, raw = q["off_" + k], q["raw_" + k] / fs
                if off:
                    crossed(axis, q["B"][off] / ss, raw[off])
                pts.extend((float(q["B"][j] / ss), float(raw[j]), T.point_id(int(q["run_at"][j]) if "run_at" in q else q["run"], sign, q["row"][j], k, q["swap"][j]), axis, j in q["moved_" + k], ln, name)
                           for j in np.flatnonzero(np.isfinite(raw)) if kind[j] == k or j in off)
        say_ = {i: row_word(got[i]) for i in show}
        rows_ = TM.draw(fig, gs, show, got, pairs, tagged, say_, by, dots, lambda one, ln, i, y: pts.extend(clickable(one, ln, i, y)), lambda one, q: _shade(one, [q], "eta", 100.0, ss) if band else None,
                        lambda one, q, sign: [LM.arrows(one, it_, pp, ss, fs, {sign: T.COL[sign]}, label=False, filled=got_) for it_, got_ in MG.scans(q)], ss, fs, unit, v0.s_label, hole, roomy)
        share, axes_, moves = rows_[0][0], [w for g in rows_ for w in g], [g[0] for g in rows_]
        share._lta_rows = int(np.ceil(0.55 * (len(show) + heat + n_more)))     # 一列不用一整個畫面高
        ax = share                                                             # 後面加畫的、點得到的都照這一張
        spot_ = TM.spots(got, ok, [i for i in ok if verdict(got[i]) in ("field", "both")]) if heat else None
        if spot_ is None:
            heat_rows = []
        else:
            *_axes, heat_rows = TM.summary(fig, gs[len(show)], xs, got, ok, spot_, ss, fs, unit, bu, {i: T.group_way(pairs[i]) for i in ok})
    if apart_:
        axs_ = [extra(sharex=ax)] if n_apart == 1 else [extra(), extra()]
        TW.draw(axs_, two_way if n_apart == 2 else two_way[:1], ss, fs, unit, bu)
        if n_apart == 1:
            axs_[0].set_xlabel(v0.s_label)
    page_said = []
    if paged:
        pts = []

        def dots_(q, sign, axis, ln, name, y):
            kind = used(q, by)
            pts.extend((float(q["B"][j] / ss), float(abs(y[j]) / fs if axis.get_ylim()[0] >= 0 else y[j] / fs), T.pid_at(q, j, kind[j]), axis, False, ln, name) for j in np.flatnonzero(np.isfinite(y)))
        g_ = PG.Page(fig, pairs=pairs, got=got, names=names, tagged=tagged, cols=cols, ok=ok, ss=ss, fs=fs, unit=unit, bu=bu, xlab=v0.s_label, by=by, pp=pp, hole=hole, leave=leave_, kind=pick_, Ts=[where_T(q) for q in pairs], two_way=two_way, roomy=roomy,
                     side=lambda q: side_line(q, by), err=lambda q: reading(q, by)[1], dots=dots_, shade=lambda one, q, key, k: _shade(one, [q], key, k, ss) if band else None)
        if page in (PG.UPPER, PG.PASSES):
            g_.high = {i: TW.high(pairs[i], got[i], pp, fs) for i in ok}
        page_said = PG.DRAW[page](g_)
        share = ax = g_.first or g_.axes[0]
        axes_, moves = list(g_.axes), []
        share._lta_rows = g_.n_rows or PG.rows(page, len(ok), roomy, second=any(g_.high.values()))
        if page == PG.TEMPS:
            pts = [(x_, y_ if "I⁻" not in n_ else -abs(y_), *r_) for (x_, y_, *r_) in pts for n_ in (r_[-1],)]
    if low_on:                                                               # 電壓第一次離開 0 的地方（v2.226.0）
        axl = extra(sharex=ax)
        axn = extra(sharex=ax)
        at_ = LV.draw(axl, axn, leave_, [names[i] if many else "" for i in range(len(pairs))], [T.group_way(g) for g in pairs], ss, fs, unit, v0.s_label)
        axl.set_title("電壓第一次離開 0 的地方（細線 = 大的那一跳）", fontsize=9)
        axn.set_title(f"固定 {at_}，比電壓", fontsize=9)
        for one in (axl, axn):
            one.axvline(0, color="0.8", lw=0.8, zorder=0, gid="nohover")
            one.legend(fontsize=7.5)
    if flat:                                                                 # 量到的 2D（v2.225.0）
        axm, (a_, b_) = extra(sharex=ax), pairs[0]
        BM.draw(axm, *([m["it"] for m in AV.members(q)] for q in (a_, b_)), [(a_["B"], side_line(a_, by)), (b_["B"], -side_line(b_, by))], ss, fs, unit)
        axm.set_xlabel(v0.s_label)
        axm.set_title("量到的電壓（點 = 描出來的 Ic）", fontsize=9)
        axq = extra(sharex=ax)
        for q, name, mk in ((a_, "I⁺", "o"), (b_, "|I⁻|", "s")):
            y, e_ = side_line(q, by) / fs, reading(q, by)[1] / fs
            o_ = np.argsort(q["B"], kind="stable")
            axq.errorbar(q["B"] / ss, y, yerr=e_, fmt="none", ecolor=T.COL[q["side"]], elinewidth=0.8, label="_nolegend_")
            axq.plot(q["B"][o_] / ss, y[o_], "-", marker=mk, ms=3, lw=1.1, color=T.COL[q["side"]], label=f"{name}　run {AV.who(q)}")
        axq.set_ylabel(f"Ic ({unit})" if unit else "Ic")
        axq.set_xlabel(v0.s_label)
        axq.set_title("I⁺ 和 |I⁻| 疊在一起（± = 每一趟差多少）" if "each" in a_ else "I⁺ 和 |I⁻| 疊在一起", fontsize=9)
        axq.legend(fontsize=7.5)
    if more:
        axe = extra(sharex=share)
        axe.axhline(0, color="0.65", lw=0.8, gid="nohover")
        for i in ok:
            ln = faded(axe, got[i]["B"] / ss, 100 * got[i]["eta"], alone_[i], hole[i], color=cols[i], lw=1.2, label=tagged[i])
            pts += clickable(axe, ln, i, 100 * got[i]["eta"])
        if band:
            lim = axe.get_ylim()                                             # 邊上 ΔI 很小，誤差會很大：灰色不能把圖撐開
            _shade(axe, [got[i] for i in ok], "eta", 100.0, ss)
            axe.set_ylim(lim)
            axe.set_title("η：灰色裡面 = 和 0 分不出來", fontsize=9)
        axe.set_ylabel("η (%)")
        axe.set_xlabel(v0.s_label)
        SK.add(axe)
        if many or any(getattr(ln, "_lta_pale", False) for ln in axe.lines):
            axe.legend(fontsize=7, ncol=min(max(len(ok), 2), 4))
    if norm:
        axn = extra(sharex=share)
        for i in ok:
            axn.plot(*GL.join(got[i]["B"] / ss, got[i]["w"] / crest(got[i]["w"]), **hole[i]), "-", color=cols[i], lw=1.3, label=tagged[i])
        axn.set_ylim(0, 1.3)
        axn.set_ylabel("ΔI ÷ 最大")
        axn.set_xlabel(v0.s_label)
        axn.set_title("ΔI ÷ 各自的最大值：比形狀", fontsize=9)
        axn.legend(fontsize=7.5, ncol=min(len(ok), 4 if roomy else 2), loc="upper center", columnspacing=1.3)
    steps = [dict(T=xs[i], up=got[i]["up"], down=got[i]["down"]) for i in ok] if heat else []
    span = max(float(np.ptp(got[i]["B"])) for i in ok)
    grid = max(float(np.median(np.abs(np.diff(got[i]["B"])))) for i in ok)
    lines_T = {who: J.follow([(q["T"], q[k_]) for q in steps], max(2.5 * grid, 0.03 * span)) for who, k_ in (("I⁺", "up"), ("I⁻", "down"))} if steps else {}
    if hot:
        axt = extra()
        for y, col, mk, name in ((lambda q: np.nanmax(q["w"]), HU.DELTA, "o", "ΔI 最大"), (lambda q: np.nanmax(np.abs(q["d"])), HU.ODD, "s", "I⁺ + I⁻ 差最多")):
            axt.plot([xs[i] for i in ok], [y(got[i]) / fs for i in ok], "-", marker=mk, color=col, ms=5, lw=1.2, label=name)
        w3 = np.array([widest(got[i]) for i in ok]) / fs                          # 校正後的範圍：誤差線（偏一邊 = 標在跳起來的前一點）
        axt.errorbar([xs[i] for i in ok], w3[:, 0], yerr=[np.maximum(w3[:, 0] - w3[:, 1] + w3[:, 2], 0), np.maximum(w3[:, 1] + w3[:, 2] - w3[:, 0], 0)], fmt="none", ecolor=HU.DELTA, elinewidth=1.1, capsize=3, label="_nolegend_")
        far_ = [int(np.nanargmax(np.abs(got[i]["d"]))) for i in ok]              # 不對稱也一樣：校正後的範圍（v2.192.0）
        w4 = np.array([(abs(got[i]["d"][k]), abs(got[i]["dc"][k]), got[i]["de"][k]) for i, k in zip(ok, far_)]) / fs
        axt.errorbar([xs[i] for i in ok], w4[:, 0], yerr=[np.maximum(w4[:, 0] - w4[:, 1] + w4[:, 2], 0), np.maximum(w4[:, 1] + w4[:, 2] - w4[:, 0], 0)], fmt="none", ecolor=HU.ODD, elinewidth=1.1, capsize=3, label="_nolegend_")
        axt.set_ylim(0, 1.2 * max(np.nanmax(got[i]["w"]) for i in ok) / fs)
        axt.set_xlabel("T (K)")
        axt.set_ylabel(f"電流 ({unit})" if unit else "電流")
        axt.set_title("對溫度：ΔI 最大、不對稱最大", fontsize=9)
        axt.legend(fontsize=7.5)
    if chart:
        axm = extra(sharex=share)
        draw_temp_map(fig, axm, got, ok, xs, ss, *((0.01, "eta", "η (%)") if eta_map else (fs, "d", f"I⁺ + I⁻ ({unit})" if unit else "I⁺ + I⁻")))
        axm.set_xlabel(v0.s_label)
        axm.set_ylabel("T (K)")
        axm.set_title(("η" if eta_map else "正負不對稱") + "對磁場、溫度：一個溫度一列，灰色 = 沒有量", fontsize=9)
    if hopT:
        axh = extra()
        most_ = max(abs(w[2]) for cs in lines_T.values() for c_ in cs for w in c_)
        for who, side in (("I⁺", 1), ("I⁻", -1)):
            for c_ in lines_T[who]:
                t_, b_, d_ = np.array(c_, float).T
                if len(t_) > 1:
                    axh.plot(b_ / ss, t_, "-", color=T.COL[side], lw=0.9, alpha=0.6, gid="nohover")
                for x_, y_, z_ in zip(b_ / ss, t_, d_):                       # 大的跳點畫大一點（和這張圖最大的比）
                    axh.plot([x_], [y_], "^" if z_ > 0 else "v", color=T.COL[side], ms=3.0 + 5.0 * abs(z_) / most_, label="_nolegend_")
            axh.plot([], [], "^", color=T.COL[side], ms=5, label=f"{who} 的跳點（▲ 變大、▼ 變小）", gid="nohover")
        axh.set_xlim(*ax.get_xlim())
        axh.set_xlabel(v0.s_label)
        axh.set_ylabel("T (K)")
        lo_, hi_ = min(xs[i] for i in ok), max(xs[i] for i in ok)
        axh.set_ylim(lo_ - 0.1 * (hi_ - lo_), hi_ + 0.35 * (hi_ - lo_))
        axh.set_title("跳點在哪個磁場：直的往上 = 不隨溫度移", fontsize=9)
        axh.legend(fontsize=7.5, ncol=2, loc="upper center")
    if sure:
        axr = extra(sharex=share)
        axr.axhline(0, color="0.6", lw=0.9, gid="nohover")
        for k, (i, j, r) in enumerate(fours[:3]):
            for (b_, d_, a_, n_), dash in zip(((got[i]["B"], r["D"][0], i, j), (got[j]["B"], r["D"][1], j, i)), ("-", "--")):
                axr.plot(b_ / ss, d_ / fs, dash, color=cols[i] if len(fours) > 1 else HU.DELTA, lw=1.1, label=f"{T.WAY[T.group_way(pairs[a_])]}的 I⁺ − {T.WAY[T.group_way(pairs[n_])]}的 I⁻（run {pairs[a_][0]['run']} / {pairs[n_][1]['run']}）")
            if r["kind"] == "real":
                axr.axhline(r["mean"] / fs, color="#b91c1c", lw=1.0, ls=":", gid="nohover")
        axr.set_xlabel(v0.s_label)
        axr.set_ylabel(f"差 ({unit})" if unit else "差")
        axr.set_title("四張的嚴格檢查：電流、磁場、掃的方向一起反過來，還差多少", fontsize=9)
        axr.legend(fontsize=7, ncol=2 if roomy else 1, loc="upper center")
        lo_, hi_ = axr.get_ylim()
        axr.set_ylim(lo_, hi_ + 0.35 * (hi_ - lo_))
    cur = lambda x, s=False: (f"{x / fs:+.3g} {unit}" if s and abs(x) > 0 else f"{x / fs:.3g} {unit}").replace("-", "−")      # noqa: E731
    lines, grow = [], None
    far_ = [float(np.nanmax(np.abs(q["d"]))) if i in ok else 0.0 for i, q in enumerate(got)]      # 每一對差最多的
    runs0, off0 = [r for g in pairs for q in g for r in AV.runs_in(q)], I0.wrong(zero, p, fs, far_)
    apart = FL.apart(items, [(a["run"], b["run"]) for a, b in pairs])            # 哪幾對的正、負中間重新降溫過（v2.187.0；和下面文字用同一次判斷，不多讀）
    if many:
        big = [["", f"I⁺ 最大 ({unit})", "I⁻ 最大", "ΔI 最大", "校正後 ± 誤差", "不對稱最大", "η 最大", f"中心 ({bu})", "不變號的", f"圓頂距離 ({bu})", "看起來是"]]
        short = {"slow": "混了遲滯，分不出來", "none": "看不出差", "field": "磁場造成的", "both": "有不變號的部分", "mix": "兩種差不多大，分不出來", "?": "分不出來"}
        past = {i: tuple(T.not_reached(q_) for q_ in pairs[i]) for i in ok}      # 電流沒掃到 Ic 的那幾對（v2.206.0）：寫「> 掃到的」
        for i in ok:
            q = got[i]
            big.append([tagged[i], *[(">" if k > 0 else "<") + f" {_n(k * o_ / fs)}" if o_ else _n(k * t / fs) if np.isfinite(t) else "還沒到頂" for k, t, o_ in zip((1, -1), q["tops"], past[i])], ("> " if any(past[i]) else "") + _n(np.nanmax(q["w"]) / fs), " ± ".join(T.pm(*(v_ / fs for v_ in widest(q)[1:]))[:2]), _n(np.nanmax(np.abs(q["d"])) / fs), f"{100 * np.nanmax(np.abs(_eta(q))):.0f} %",
                        _n(q["c"] / ss), _n(q["R_even"] / fs if q["R_even"] > 1e-3 * np.nanmax(q["w"]) else 0.0) if np.isfinite(q["R_even"]) else "—", _n(q["sep"] / ss) if np.isfinite(q["sep"]) else "—", short[verdict(q)] + ("（⚠ 不同次降溫）" if i in apart else "") + ("（⚠ 電流沒掃到）" if any(past[i]) else "") + ("（⚠ 電流零點）" if i in off0 else "")])
        lines += T.text_table(big)
        if rowed and heat and heat_rows:
            lines += ["", *TM.words(xs, got, ok, spot_, heat_rows, None, ss, bu)]
        if rowed and len(show) < len(ok):
            lines.append(f"圖上列了 {len(show)} 個溫度，其他的在表格裡" + ("和色圖裡" if chart else "") + "；要看哪幾個：參數「要列出來的溫度」，或上面的溫度點掉幾個")
        lines += ["", f"不對稱準到哪裡（{'' if got[ok[0]]['fixed'] else '校正後 '}± 誤差；電流 {unit}）："] + ["  " + t for t in T.text_table([["", "差最多", "η 最大 (%)", "比兩倍誤差大、和 0 分得出來的磁場"]] + [
            [tagged[i], _pm(*(v_ / fs for v_ in most(got[i])[:2])), _pm(*(100 * v_ for v_ in most(got[i], "ec")[:2])), clear_words(got[i], ss, bu, 3) or "沒有"] for i in ok])]
        said = one_sided_words([(got[i], halves[i]) for i in ok], [tagged[i] for i in ok], ss, bu)
        lines += ["", *said] if said else []
        kinds = {verdict(got[i]) for i in ok}
        lines += ["", *["→ " + (SAY[k] if len(kinds) == 1 else f"{short[k]}（{'、'.join(names[i] for i in ok if verdict(got[i]) == k)}）：{SAY[k]}") for k in ("both", "mix", "field", "?", "slow", "none") if k in kinds]]
        mixed = [names[i] for i in ok if T.group_way(pairs[i]) == 0]
        if mixed:
            lines.append(f"⚠ {'、'.join(mixed)}：正、負兩張的磁場往不同邊掃，磁滯會變成假的不對稱")
        said = [f"  {tagged[i]}：{t}" for i in ok for t in jump_words(got[i], cur, ss, bu, brief=True)]
        lines += ["", "跳點（一格就換一個高度；ΔI 高、低一截的地方都是一頭 I⁺ 跳、一頭 I⁻ 跳）：", *said] if said else []
        cells = [MG.cell(pairs[i]) / ss for i in ok]
        if said and max(cells) > 1.4 * min(cells):
            lines.append(f"  ⚠ 磁場一格的大小不一樣（{_n(min(cells))} ~ {_n(max(cells))} {bu}）：格子粗的會少看到跳點，尤其是 Ic 變很快的地方，個數不能直接比")
        if norm:
            how = [(names[i], span_over(got[i]["B"], got[i]["w"])) for i in ok]
            lines += ["", "ΔI 還有最大值一半以上的磁場範圍：" + "、".join(f"{n} {'' if q_[1] else '超過 '}{_n(q_[0] / ss)} {bu}" for n, q_ in how if q_)
                      + ("。只有兩個溫度：看得出形狀一不一樣，看不出隨溫度的趨勢" if len(ok) == 2 else "")]
    else:
        q = got[ok[0]]
        lines.append(f"I⁺：run {AV.who(pairs[0][0])}，I⁻：run {AV.who(pairs[0][1])}" + ("（平均）" if any("runs" in q_ for q_ in pairs[0]) else ""))
        told_ = _words(q, cur, ss, bu, T.group_way(pairs[0]), fs, unit)
        lines += told_[:4] + one_sided_words([(q, halves[ok[0]])], [""], ss, bu) + told_[4:]
        if np.isfinite(q["sep"]):
            lines.append(f"  兩個圓頂的中間差 {_n(q['sep'] / ss)} {bu}（在最大值七成的高度量）")
        lines += jump_words(q, cur, ss, bu)
    if steps and len(ok) > 1:
        said = drift_words(lines_T, [got[i] for i in ok], ss, bu, grid, span)
        lines += said + (size_words(lines_T, [dict(got[i], T=xs[i]) for i in ok], [names[i] for i in ok], fs) if said else [])
        fine = [i for i in ok if not (i in apart or i in mixed_T or part[i] or got[i]["slow"] or any(T.not_reached(q_) for q_ in pairs[i]))]
        said, grow = follow_words([got[i] for i in fine], [xs[i] for i in fine], [halves[i] for i in fine], cur)
        lines += said
    lines = merge_words(merged, cur, ss, bu, fs) + lines
    if meant:
        how_ = "每一趟的電壓先平均，再找第一次離開 0 的地方" if pick_ == LV.KINDS[1] else "每一趟各自找大的那一跳，再平均"
        other_how = {(q["side"], AV.who(q)): f"{how_}；± {cur(float(np.median(q['sure_v'])))}（旁邊磁場之間的跳動）" for g in pairs for q in g if "traced" in q}
        lines = AV.words(meant, kind0, cur, ss, bu, other_how) + (["同一次量測的好幾趟，自動平均成一條；要一趟一趟看（溫度有沒有飄）：左邊「排法」"] if once and any("runs" in q for q, _b in meant) else []) + lines
    elif again:
        lines = [AV.offer(again)] + lines
    checked = [t for i, j, r in fours for t in strict_lines(r, pairs[i], pairs[j], names[i].rstrip(" ↑↓") if heat else "", cur, ss, bu)]
    checked = page_said + checked + (TW.words(two_way, cur, ss, bu, fs, unit) if two_way else [])
    odd, odd_ids = T.spikes([q for g in pairs for q in g], lambda q: (side_line(q, by), used(q, by)), call, ss, fs, bu, unit)
    lines = ([f"⚠ {'、'.join(tagged[i] for i in short_)}：沒有一個磁場 I⁺、I⁻ 兩邊都掃得到 Ic，沒有畫 ΔI、不對稱"] if short_ else []) + [t for g in pairs for t in [SM.uneven(*g)] if t] + _mixed(uneven, got, tagged, tell) + left_words(lone, alone, pairs, could) + LO.said(_no_line(items, parts, by)) + [f"⚠ {T.two_temps(*pairs[i])}：I⁺（run {AV.who(pairs[i][0])}）、I⁻（run {AV.who(pairs[i][1])}）標的溫度不一樣，I⁺ + I⁻ 裡面混了溫度造成的差。"
                                                          "標錯的話在清單按 F2 改成對的溫度" for i in mixed_T] + [w for t, s in zip(part, done) for w in (t, s) if w] + checked + odd + jump_head([got[i] for i in ok], [names[i] for i in ok], cur, ss, bu) + lines
    if any(verdict(got[i]) == "field" and not got[i]["given"] for i in ok):
        lines.append(("" if many else "  ") + "中心是假設正負對稱找出來的，拆開的「不變號」會被壓到最小；知道真正的零磁場（霍爾探頭、消磁之後）就填在參數「真正的零磁場」")
    even_ = [float(np.nanmean(got[i]["even"])) for i in ok if np.isfinite(got[i]["even"]).any()]
    slow = [i for i in ok if got[i]["slow"]]
    told0, why0 = I0.words(zero, p, fs, unit, far_, float(np.median(even_)) if even_ and not slow else None, runs0)
    lines = OW.said([got[i]["slow"] for i in slow], [AV.who(q_) for i in slow for q_ in pairs[i] if not q_["out"]]) + [t for t in told0 if t[0] == "⚠"] + lines + [t for t in told0 if t[0] != "⚠"]
    cooled = (T.label_lines([q_ for g in pairs for q_ in g] + lone) if heat else []) + FL.between(items, [(a["run"], b["run"]) for a, b in pairs]) + FL.off_label(items)
    lines = [t for t in cooled if t[0] == "⚠"] + lines + [t for t in cooled if t[0] != "⚠"]       # 正、負兩張隔了一次降溫：假的不對稱，放最上面（v2.184.0）
    sf = self_field(self_rows)
    if sf:
        lines += ["", f"圓頂距離跟不跟著 Ic：Ic 變成兩倍，距離變成 {2 ** sf['slope']:.2g} 倍（{sf['n']} 個溫度）→ " + (
            "大約成正比：像是電流自己的磁場造成的（電流分布不均勻）" if 0.6 <= sf["slope"] <= 1.6 else
            "幾乎不變：不像電流自己的磁場" if abs(sf["slope"]) < 0.3 else "介於中間，分不清楚")]
    if far:
        axs = fig.add_subplot(gs[-1])
        r = np.array([(a / fs, s / ss) for _x, a, s in self_rows if np.isfinite(s)])
        axs.plot(r[:, 0], np.abs(r[:, 1]), "o", color="#2563eb", ms=5, label="兩個圓頂的距離")
        k = float(np.sum(r[:, 0] * np.abs(r[:, 1])) / np.sum(r[:, 0] ** 2))
        axs.plot([0, r[:, 0].max()], [0, k * r[:, 0].max()], "--", color="0.5", lw=1, label="和 Ic 成正比（電流自己的磁場）", gid="nohover")
        axs.set_xlabel(f"最大的 Ic ({unit})")
        axs.set_ylabel(f"圓頂距離 ({bu})")
        axs.set_ylim(bottom=0)
        axs.legend(fontsize=7)
    kind = "v" if by == BY[0] else "d"
    whole_ = lambda q_: [q_] if "traced" in q_ else AV.members(q_.get("coarse", q_))      # noqa: E731
    tiny = SM.words([m for g in both_ for q in g if q is not None and "traced" not in q for m in AV.members(q)], fs, unit, ss, bu)
    lines += T.dead_lines([m for g in both_ for q in g if q is not None for m in AV.members(q)], ss, bu) + T.own_words([m for g in both_ for q in g if q is not None and "traced" not in q for m in AV.members(q)], fs, unit)
    if lock:
        lines.append("量測值是 lock-in 量到的 dV/dI：Ic = dV/dI 峰的位置（沒有「原始的 V」可以描）")
    lines += ["", *tiny, *second_words([(tagged[i] if many else "", got[i], seconds[i]) for i in ok], cur)] if tiny else []
    told, found = T.flat_tails([m for a, b in pairs for q in (a, b) for m in whole_(q)], kind, ss, fs, bu, unit, {id(m): names[i] for i, g in enumerate(pairs) for q in g for m in whole_(q)} if many else None)
    if told:
        lines += ["", *told]
        if not many and found:
            T.draw_tails(ax, found, ss, fs, signed=True)
            ax.legend(fontsize=7.5, ncol=3 if roomy else 2, loc="upper center", columnspacing=1.3)
    said_ = LV.words(leave_, [tagged[i] if many else "" for i in range(len(pairs))], [(i, j) for i, j, _r in fours], cur)
    later = [i for i, w in leave_.items() if LV.moves(w) and np.nanmedian(got[i]["p"] + got[i]["n"]) > 1.15 * np.nanmedian(w["p"] + w["n"])]      # 上面畫的是大的那一跳，不是最小的 Ic
    if said_:
        lines += ["", *said_]
    for w in passes:
        lines += ["", *PA.words(w["rows"], fs, unit, T.text_table, "" if len(passes) < 2 else "往上掃" if w["up"] else "往下掃")]
    other_ = [i for i, (g, t) in enumerate(zip(pairs, traced)) if g is not t]
    at_zero = other_ if pick_ == LV.KINDS[1] else []
    which_ = lambda w: "（" + "、".join(tagged[i] for i in w) + "）" if many and len(w) < len(pairs) else ""      # noqa: E731
    if at_zero:
        lines = [f"Ic = 電壓第一次離開 0 的電流（最小的 Ic）{which_(at_zero)}：{'大的那一跳之前電壓就先有了，描線在有的磁場讀到那裡、有的讀到大的那一跳，所以全部換成同一種' if both_kinds_ else '大的那一跳之前電壓就先有了'}。要看大的那一跳：參數「用哪一個電流當 Ic」"] + lines
    elif other_:
        lines = [f"Ic = 大的那一跳{which_(other_)}：之前電壓就先離開 0 了，照你選的沒有用。照定義看 JDE：參數「用哪一個電流當 Ic」選「{LV.KINDS[1]}」"] + lines
    elif later:
        lines = [f"⚠ 大的那一跳之前電壓就先離開 0{which_(later)}：上面畫的是大的那一跳，不是最小的 Ic。照定義看 JDE：參數「用哪一個電流當 Ic」選「{LV.KINDS[1]}」，或看下面「電壓第一次離開 0 的地方」"] + lines
    if p.get("jde_leave") and leave_ and rowed:
        lines += ["  （「加畫：電壓第一次離開 0 的地方」要選一個溫度、或兩個掃場方向才畫；一列一個溫度的排法只寫數字）"]
    if p.get("jde_leave") and not leave_:
        lines += ["", "電壓第一次離開 0 的地方沒有畫：" + ("只看得了直流電壓，這幾筆是鎖相（dV/dI）" if lock else f"「照哪一種描點」要選「{BY[0]}」" if by != BY[0] else "大的那一跳之前電壓都是 0，沒有更早離開 0 的地方")]
    title = "指定的磁場" if str(p.get("jde_at") or "").strip() else "每隔一段磁場"
    if many:                                                                # 一列一個磁場、一欄一個溫度
        w = [read_at(got[i], [x * ss for x in at]) for i in ok]
        for name, val in (("ΔI = I⁺ − I⁻", lambda r: _n((r[0] + r[1]) / fs)), ("不對稱 I⁺ + I⁻", lambda r: _plus(r[2] / fs))):
            lines += ["", f"{title}的 {name}（{unit}）："] + ["  " + t for t in T.text_table([[f"磁場 ({bu})", *[tagged[i] for i in ok]]] + [
                [_n(b, 6), *[val(r[j]) if np.isfinite(r[j][2]) else "—" for r in w]] for j, b in enumerate(at)])]
    else:
        lines += ["", title + "："] + _table(got[ok[0]], at, unit, ss, bu, fs)
    fair = [i for i in ok if not got[i]["slow"]] or ok                       # 切換配切換的優先；一邊切換、一邊退回的不當結論（v2.207.0）
    fair = [i for i in fair if T.group_leg(pairs[i])] or fair
    best = max(fair, key=lambda i: np.nanmax(np.abs(got[i]["d"])))
    q = got[best]
    d_, e_ = joined(q, q["d"], q["de"]), joined(q, _eta(q), q["ee"])         # 單獨跳出來的一點不當最大（v2.230.0）
    k, e = int(np.nanargmax(np.abs(d_))), int(np.argmax(np.where(np.isfinite(e_), np.abs(e_), -1.0)))      # 算不出 η 的磁場（兩邊都是 0）不挑（v2.212.0）
    v = int(np.nanargmax(q["w"]))
    spot = lambda j, y: f"（{_n(q['B'][j] / ss)} {bu}）" if abs(y) > 1e-12 else ""      # noqa: E731    每個磁場都剛好 0：沒有「在哪裡最大」
    cards = [("ΔI 最大", f"{cur(q['w'][v])}（{_n(q['B'][v] / ss)} {bu}）"), ("I⁺ + I⁻ 最大", cur(q["d"][k], True) + spot(k, q["eta"][k])), ("η 最大", _pc(100 * q["eta"][e]) + spot(e, q["eta"][e])),
             ("中心", f"{_n(q['c'] / ss)} {bu}" if np.isfinite(q["c"]) else "—")] + ([grow] if grow else [])
    doubt = {k_: COOLED for k_ in ("I⁺ + I⁻ 最大", "η 最大", "中心")} if best in apart else {"中心": "兩邊大小差太少，中心只是大約"} if verdict(q) == "none" else {}
    if got[best]["slow"]:
        doubt = {**{k_: OW.MIXED for k_ in ("ΔI 最大", "I⁺ + I⁻ 最大", "η 最大", "中心")}, **doubt}
    if best in mixed_T:
        doubt = {**{k_: "正、負兩張標的溫度不一樣：裡面混了溫度造成的差" for k_ in ("I⁺ + I⁻ 最大", "η 最大", "中心")}, **doubt}
    if why0:
        doubt = {**{k_: why0 for k_ in ("I⁺ + I⁻ 最大", "η 最大")}, **doubt}        # 中心不受零點影響（v2.207.0）
    if part[best]:
        doubt = {**{k_: T.PART for k_ in ("ΔI 最大", "I⁺ + I⁻ 最大", "η 最大")}, **doubt}
    doubt = {**{k_: ALONE for k_, j in (("ΔI 最大", v), ("I⁺ + I⁻ 最大", k), ("η 最大", e)) if calc[best][j] in odd_ids}, **doubt}      # 最大的那一點只有那個磁場這樣（v2.212.0）
    if uneven[best] is not None:                                             # 最大的地方只有一邊先跳一小步：另一邊那裡真的還是 0 才能這樣減（v2.225.0）
        doubt = {**{k_: TWO_KINDS for k_, j in (("I⁺ + I⁻ 最大", k), ("η 最大", e)) if uneven[best][j] and not still_zero(*pairs[best], q, j, bool(halves[best]["up"][j]))}, **doubt}
    unasc = unit.replace("μ", "u")
    names_ = [f"B ({bu})", f"I+ ({unasc})", f"I- ({unasc})", f"dI = I+ - I- ({unasc})", f"I+ + I- ({unasc})", "eta"]
    num = lambda v: float(v) if np.isfinite(v) else ""      # noqa: E731
    rows = [[tagged[i], got[i]["B"][j] / ss, num(got[i]["p"][j] / fs), num(-got[i]["n"][j] / fs), num(got[i]["w"][j] / fs), num(got[i]["d"][j] / fs), num(got[i]["eta"][j]), num(got[i]["odd"][j] / fs), num(got[i]["even"][j] / fs),
             num((got[i]["w"][j] + got[i]["more"][j]) / fs), *((num(got[i]["we"][j] / fs), num(got[i]["dc"][j] / fs), num(got[i]["de"][j] / fs), num(got[i]["ec"][j]), num(got[i]["ee"][j])) if np.isfinite(got[i]["w"][j]) else ("",) * 5),
             _run(got[i]["run_p"][j]), _run(got[i]["run_n"][j]), *([{(1, 1): "both", (1, 0): "I+", (0, 1): "I-"}.get((int(halves[i]["up"][j]), int(halves[i]["down"][j])), "") if halves[i] else ""] if any(halves) else [])]
            for i in ok for j in range(len(got[i]["B"]))]
    picked = [[tagged[i], b, num(w[0] / fs), num(-w[1] / fs), num((w[0] + w[1]) / fs), num(w[2] / fs), num(w[3])] for i in ok for b, w in zip(at, read_at(got[i], [x * ss for x in at]))]
    export = {"dI_vs_B": (["set", *names_, f"I+ + I- odd ({unasc})", f"I+ + I- even ({unasc})", f"dI corrected ({unasc})", f"dI +- ({unasc})",
                          f"I+ + I- corrected ({unasc})", f"I+ + I- +- ({unasc})", "eta corrected", "eta +-", "run I+", "run I-", *(["small first step on"] if any(halves) else [])], rows), "dI_at_fields": (["set", *names_], picked)}
    if many:                                                                # 一個溫度三欄（磁場、ΔI、I⁺ + I⁻）：直接貼進 Origin 就是一個溫度一條（v2.186.0）
        cols3 = [(got[i]["B"] / ss, got[i]["w"] / fs, got[i]["d"] / fs) for i in ok]
        export = {"dI_by_set": ([h for i in ok for h in (f"B ({bu}) {tagged[i]}", f"dI = I+ - I- ({unasc}) {tagged[i]}", f"I+ + I- ({unasc}) {tagged[i]}")],
                                [[num(c[j]) if j < len(c) else "" for tri in cols3 for c in tri] for j in range(max(len(tri[0]) for tri in cols3))]), **export}
    if many:                                                                # 一組（一個溫度）一列，直接畫對溫度（v2.189.0：以前要自己抄）
        sign = lambda i: {1: "up", -1: "down", 0: "mixed"}[T.group_way(pairs[i])]      # noqa: E731
        export = {"dI_by_set": export.pop("dI_by_set"), "dI_by_T": (
            ["T (K)" if heat else "set", "field sweep", "runs", f"I+ max ({unasc})", f"I- max ({unasc})", f"dI max ({unasc})", f"B at dI max ({bu})", f"I+ + I- highest ({unasc})", f"I+ + I- lowest ({unasc})", "eta max", f"center ({bu})", f"even part rms ({unasc})", f"dome distance ({bu})", f"dI max corrected ({unasc})", f"dI max +- ({unasc})", "jumps in I+", "jumps in I-",
             f"I+ + I- largest corrected ({unasc})", f"I+ + I- largest +- ({unasc})", "eta max corrected", "eta max +-"],
            [[xs[i] if heat else names[i], sign(i), runs[i], num(got[i]["tops"][0] / fs), num(-got[i]["tops"][1] / fs), num(np.nanmax(got[i]["w"]) / fs), num(got[i]["B"][int(np.nanargmax(got[i]["w"]))] / ss), num(np.nanmax(got[i]["d"]) / fs),
              num(np.nanmin(got[i]["d"]) / fs), num(np.nanmax(np.abs(_eta(got[i])))), num(got[i]["c"] / ss), num(got[i]["R_even"] / fs), num(got[i]["sep"] / ss), *(v_ / fs for v_ in widest(got[i])[1:]), len(got[i]["up"]), len(got[i]["down"]),
              *(num(v_ / fs) for v_ in most(got[i])[:2]), *(num(v_) for v_ in most(got[i], "ec")[:2])] for i in ok]), **export}
    if leave_:
        export["first_departure"] = LV.table(leave_, tagged, ss, fs, bu, unit)
    both_kinds = SM.table([m for g in both_ for q in g if q is not None and "traced" not in q for m in AV.members(q)], ss, fs, bu, unit)
    if both_kinds:
        export["two_Ic"] = both_kinds
    if lone:                                                                 # 沒有配成對的也存（I⁻ 保留負號）
        export["unpaired"] = (["run", "side", f"B ({bu})", f"Ic ({unasc})"],
                              [[AV.who(q), "I+" if q["side"] > 0 else "I-", b_ / ss, num(q["side"] * y_ / fs)] for q in lone for b_, y_ in zip(q["B"], side_line(q, by))])
    if two_way:
        export["two_way_split"], export["two_way_by_T"] = TW.table(two_way, ss, fs, bu, unasc)
    if fours:
        export["strict_check"] = (["up-sweep pair", "down-sweep pair", "difference", f"B ({bu})", f"difference ({unasc})"],
                                  [[runs[i], runs[j], w_, b_ / ss, num(d_ / fs)] for i, j, r in fours for w_, k_, D_ in (("I+ up - |I-| down (field reversed)", i, r["D"][0]), ("I+ down - |I-| up (field reversed)", j, r["D"][1])) for b_, d_ in zip(got[k_]["B"], D_)])
    if norm:
        cols2 = [(got[i]["B"] / ss, got[i]["w"] / crest(got[i]["w"])) for i in ok]
        export["dI_over_max"] = ([h for i in ok for h in (f"B ({bu}) {tagged[i]}", f"dI / max {tagged[i]}")],
                                 [[num(c[j]) if j < len(c) else "" for two in cols2 for c in two] for j in range(max(len(two[0]) for two in cols2))])
    hop = [[tagged[i], who, x / ss, d / fs, _run(got[i][from_][int(np.argmin(np.abs(got[i]["B"] - x)))])] for i in ok for who, qs, from_ in (("I+", got[i]["up"], "run_p"), ("|I-|", got[i]["down"], "run_n")) for x, d in qs]
    if steps and len(ok) > 1 and any(lines_T.values()):                      # 同一個跳點一列，一個溫度三欄（v2.190.0）
        tops = {(xs[i], who): got[i]["tops"][k] for i in ok for k, who in enumerate(("I⁺", "I⁻"))}
        table = []
        for who, cs in lines_T.items():
            for c_ in sorted(cs, key=lambda c: c[0][1]):
                at_T = {t: (b, d) for t, b, d in c_}
                table.append(["I+" if who == "I⁺" else "|I-|", "up" if c_[0][2] > 0 else "down", *[v_ for i in ok for v_ in ((at_T[xs[i]][0] / ss, abs(at_T[xs[i]][1]) / fs, num(abs(at_T[xs[i]][1]) / tops[xs[i], who])) if xs[i] in at_T else ("", "", ""))]])
        export["jumps_by_T"] = (["curve", "step", *[h for i in ok for h in (f"B ({bu}) {tagged[i]}", f"size ({unasc}) {tagged[i]}", f"size / Ic max {tagged[i]}")]], table)
    if hop:
        export["jumps"] = (["set", "curve", f"B ({bu})", f"jump of the size ({unasc})", "run"], hop)
    gw = [q if g is t else measure(*t, by, None if z is None else z * ss) for q, g, t in zip(got, pairs, traced)]      # 方波的電流看大的那一跳：先離開 0 那裡只差幾 μV，切換看不清楚
    square = switch_best(gw, traced, ok, by)
    book_ = getattr(getattr(items[0], "book", None), "runs", None) or [it.info for it in items]
    lack_ = TW.missing([it.info for it in items], book_) if any(verdict(got[i]) in ("field", "both", "mix") for i in ok) else []
    back_ = [f"補反掃（掃場 notebook 的 BACK = 1，或把 B 的前後對調）：{'；'.join('、'.join(f'{t:g} K' for t, w in lack_ if w == w_) + f' 還缺{w_}的' for w_ in dict.fromkeys(w for _t, w in lack_))}。兩個方向都有，才分得出正負差是二極體效應還是卡住的磁通"] if lack_ else []
    advice = ([OW.AGAIN] if slow else []) + back_ + SM.average_plan([m for g in (traced if both_kinds_ else both_) for q_ in g if q_ is not None and "traced" not in q_ for m in AV.members(q_)], fs, unit, ss, bu) + rescan_plan(got, pairs, names if many else [f"run {runs[ok[0]]}"], ok, ss, bu) + repeat_plan(got, pairs, names, ok, by, cur) + switch_words(square, got, pairs, names, ok, ss, bu, cur)
    wave = switch_code(square, gw, traced, bu, unit)
    if any(verdict(got[i]) in ("field", "both", "mix") for i in ok):
        c = q["c"] / ss
        advice += [f"確認零磁場有沒有：加熱到 Tc 以上、零磁場降溫，在 {c - 0.5:.2g} ~ {c + 0.5:.2g} {bu} 之間重複量 I⁺、I⁻ 各 10 次以上，看 I⁺ + I⁻ 的平均是不是 0（那些 IV 在 1D 一起選起來，用「重複量 I⁺、I⁻」）".replace("-", "−")]
        if not many:
            advice.append("再量兩三個溫度一起選起來：看兩個圓頂的距離跟不跟著 Ic 變小（跟著變 = 電流自己的磁場）")
        runs_ = getattr(getattr(items[0], "book", None), "runs", None) or [it.info for it in items]
        seen_ = CT.seen([it.info for it in items], runs_)
        todo = [q[1] for q in CT.missing(seen_)]                              # 只看清單看得到的；自己勾的只在那個視窗裡（v2.213.0）
        if todo:
            advice.append(f"對照實驗（排除假的二極體效應）：清單裡看得到 {len(seen_)} 項，還沒看到的 {len(todo)} 項：{'、'.join(todo[:4])}{'…' if len(todo) > 4 else ''}。要排除什麼、怎麼做：按圖上方「對照實驗」")
    return Result(text="\n".join(lines), cards=cards, doubt=doubt, advice=advice, export=export, taken=T.by_hand(parts), filled=MG.filled(parts), hide_aux=(PG.AUX if paged else ()) + (("jde_eta", "jde_T", "jde_onestep") if rowed else () if lopsided else ("jde_onestep",)) + (() if len(ok) > 1 else ("jde_norm",)) + (() if heat else ("jde_T", "jde_jT")) + (() if enough else ("jde_map",)) + (() if fours else ("jde_strict",)) + (() if two_way else ("jde_split",)),
                  pick=dict(ax=ax, axes=axes_ + ([axe] if more else []), move_axes=moves, names=call, key="tr_exclude", points=pts, label="點", box=True, move=lambda pid, yv: T._moved(pid, abs(yv) * fs, off_), moved=lambda pid: ("fix", pid)) if pts else None,
                  actions=[(t, T.stay(f)) for t, f in I0.buttons(zero, p, fs, unit, runs0) + LV.buttons(leave_, pick_) + PA.button([w["rows"] for w in passes], [it.run_id for it in items])] + _pair_more(could) + ([("補上缺的另一邊", T.stay(T.add_missing))] if lone else [])
                  + [(t, T.stay(f)) for t, f in SM.buttons([m for g in both_ for q in g if q is not None and "traced" not in q for m in AV.members(q)], p)] + T.fix_actions([q for g in both_ for q in g if q is not None], odd_ids) + [(T.TURNS, T.open_turns), ("把重掃的平均起來" if again else "加上重掃的並平均", T.stay(T.add_same))] + ([("移了的對齊再平均", T.stay(AV.align_now))] if AV.moved_only(meant) else []) + ([("五頁都放進簡報籃", _all_pages)] if paged else []) + [("看描得對不對", lambda app: app.features.select(T.NAME)), ("對照實驗", open_controls)] + ([("加上補掃的", T.stay(T.add_finer))] if many else [("每個溫度都疊上來", T.stay(T.open_all)), ("加上磁場往另一邊掃的", T.stay(T.add_other_way)), ("加上補掃的", T.stay(T.add_finer)), ("和重掃的比跳點", T.add_rescans)])
                  + ([("複製方波的參數", lambda app: app.copy_text(wave, WV.COPIED)), JP.plan_button()] if wave else []),
                  hint="刪掉一點：在任何一張圖上點一下（Ctrl+Z 復原）；刪一段：斜著拖一個框，框到好幾條線會問要刪哪一條。描錯的點也可以在上面那張圖上下拖到對的位置")
