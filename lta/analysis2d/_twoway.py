"""磁場往上掃、往下掃都有：把 I⁺ + I⁻ 拆成兩部分（v2.229.0，使用者 2027-01-02）。

  不隨掃場方向變的 = （往上 ＋ 往下）÷ 2：二極體效應在這裡（磁場造成的過 0 換號；零磁場也有的不換號）。
  跟著掃場方向換的 = （往上 − 往下）÷ 2：卡住的磁通。時間反轉要求往上掃的 I⁺(B) = 往下掃的 |I⁻|(−B)，所以這一部分對磁場左右對稱。

整條曲線往旁邊移（磁鐵、超導電極的剩磁）不算第二部分：先把往上、往下對齊，移了多少另外寫（磁滯）。I⁺、|I⁻| 各自找移多少、取平均：
卡住的磁通會讓兩條往相反的方向移，平均剛好是 0，不會被對齊吃掉。大小是整段磁場的均方根（不算隨機的亂跳）。只用 numpy。
"""
from __future__ import annotations

import numpy as np

REACH = 0.12             # 最多移磁場範圍的幾成去找磁滯
SURES = 4.0              # 比「什麼都沒有的時候會剩多少」大幾倍才算看得到


def sets(pairs, ok):
    """同一個溫度、閘極，往上掃一組、往下掃一組 → [(往上的第幾組, 往下的第幾組)…]。"""
    from . import ic_trace as T
    out, used = [], set()
    where = lambda i: next(q for q in pairs[i] if q is not None)["it"]      # noqa: E731
    for i in ok:
        for j in ok:
            if T.group_way(pairs[i]) == 1 and T.group_way(pairs[j]) == -1 and not used & {i, j} and T.near_T(where(i).T, where(j).T) and T.gates(where(i).info) == T.gates(where(j).info):
                used |= {i, j}
                out.append((i, j))
    return out


def _on(x, B, y):
    """(B, y) → 在 x 上的值；沒量到、描不到的旁邊 = NaN。"""
    o = np.argsort(B)
    B, y = np.asarray(B, float)[o], np.asarray(y, float)[o]
    fine = np.isfinite(y)
    if fine.sum() < 4:
        return np.full(len(x), np.nan)
    out = np.interp(x, B[fine], y[fine], left=np.nan, right=np.nan)
    return np.where(np.interp(x, B, fine.astype(float), left=0.0, right=0.0) < 0.5, np.nan, out)


def _shift(Bu, yu, Bd, yd, step, span):
    """往上掃的比往下掃的往右移多少 → (移多少, 移了之後還差多少 ÷ 不移的時候)；看不出來 → (nan, 1)。"""
    cs = np.arange(-int(REACH * span / step * 4), int(REACH * span / step * 4) + 1) * 0.25 * step
    lost = []
    for c in cs:
        d = _on(Bu - c, Bd, yd)                                              # 往上掃在 B 的樣子 = 往下掃在 B − c 的
        good = np.isfinite(d) & np.isfinite(yu)
        r = (yu[good] - d[good])
        lost.append(float(np.mean((r - np.median(r)) ** 2)) if good.sum() > 0.6 * np.isfinite(yu).sum() else np.inf)
    lost = np.array(lost)
    k, z = int(np.argmin(lost)), len(cs) // 2
    if not np.isfinite(lost[k]) or not np.isfinite(lost[z]) or k in (0, len(cs) - 1):
        return np.nan, 1.0
    c = cs[k]
    if 0 < k < len(cs) - 1 and np.isfinite(lost[k - 1]) and np.isfinite(lost[k + 1]):
        a = lost[k - 1] + lost[k + 1] - 2 * lost[k]
        c += 0.25 * step * 0.5 * (lost[k - 1] - lost[k + 1]) / a if a > 0 else 0.0
    return float(c), float(lost[k] / lost[z]) if lost[z] > 0 else 1.0


def look(u, d, grid=0.0):
    """u、d = 往上、往下掃的一組：dict(B, p = I⁺, n = |I⁻|, dc = I⁺ + I⁻, de = ±)，A、T。grid：電流一格一半（沒有校正過的讀數）。→ dict 或 None（重疊的磁場太少）。"""
    o = np.argsort(u["B"])
    B = np.asarray(u["B"], float)[o]
    step, span = float(np.median(np.diff(B))), float(np.ptp(B))
    if not step > 0 or len(B) < 15:
        return None
    moves = [_shift(B, np.asarray(u[k], float)[o], d["B"], d[k], step, span) for k in ("p", "n")]
    both = all(np.isfinite(c) for c, _r in moves) and max(r for _c, r in moves) < 0.9      # 移了真的比較合：兩條都要
    lag = float(np.mean([c for c, _r in moves])) if both else 0.0
    lag_e = max(0.5 * abs(moves[0][0] - moves[1][0]), 0.25 * step) if both else np.nan
    if both and abs(lag) < 1.5 * lag_e:                                      # 兩條往不同方向移：不是整條移，不要對齊
        both, lag = False, 0.0
    x = B - 0.5 * lag                                                        # 對齊之後的磁場
    a, b = _on(x + 0.5 * lag, u["B"], u["dc"]), _on(x - 0.5 * lag, d["B"], d["dc"])
    ea, eb = _on(x + 0.5 * lag, u["B"], u["de"]), _on(x - 0.5 * lag, d["B"], d["de"])
    S, H, e = 0.5 * (a + b), 0.5 * (a - b), 0.5 * np.hypot(ea, eb)
    good = np.isfinite(S + H + e)
    if good.sum() < 12:
        return None
    size = 0.25 * (_on(x + 0.5 * lag, u["B"], u["p"]) + _on(x + 0.5 * lag, u["B"], u["n"]) + _on(x - 0.5 * lag, d["B"], d["p"]) + _on(x - 0.5 * lag, d["B"], d["n"]))
    rough = lambda y: 1.4826 * float(np.median(np.abs(np.diff(y[good], 2)))) / np.sqrt(6)      # noqa: E731   旁邊磁場之間的亂跳
    big = float(np.nanmedian(size[good]))
    parts = {}
    for key, y in (("S", S), ("H", H)):
        # 隔一格的兩個磁場相乘再平均：隨機的亂跳互相抵消，剩下真的有的；不用先知道雜訊多大（扣掉猜的雜訊，什麼都沒有的樣品常常剩一點）
        two = y[:-2] * y[2:]
        two = two[good[:-2] & good[2:]]
        s, n = rough(y), max(len(two), 1)
        power = float(np.mean(two)) if len(two) else 0.0
        amp = float(np.sqrt(max(power, 0.0)))
        err = float(np.sqrt((4 * amp ** 2 * s ** 2 + s ** 4) / n)) / (2 * max(amp, s * n ** -0.25, 1e-30))
        err, sure = float(np.hypot(err, 0.5 * grid)), power > SURES * s ** 2 / np.sqrt(n) and amp > grid
        sides = [y[good & (x * k > 0.05 * span)] for k in (-1, 1)]
        mean = [float(np.mean(q)) if len(q) > 4 else np.nan for q in sides]
        parts[key] = dict(amp=amp, err=err, sure=sure, mean=mean, flips=bool(mean[0] * mean[1] < 0), noise=s)
    return dict(x=x, S=S, H=H, e=e, size=big, lag=lag if both else np.nan, lag_e=lag_e if both else np.nan, parts=parts, step=step)


def verdict(r):
    """→ "diode"（只有不隨方向變的）、"flux"（只有跟著方向換的）、"both"、"none"。"""
    s, h = (r["parts"][k]["sure"] for k in ("S", "H"))
    return "both" if s and h else "diode" if s else "flux" if h else "none"


def _pm(v, e, unit):
    """「6.2 ± 0.1 μA」：小數照 ± 的第一位。"""
    k = int(np.clip(-np.floor(np.log10(e)) if e > 0 else 2, 0, 6))
    return f"{v:.{k}f} ± {e:.{k}f} {unit}".strip()


def words(rows, cur, ss, bu, fs=1.0, unit="A"):
    """rows = [(溫度或 None, 名稱, (哪幾筆往上, 哪幾筆往下), look 的結果, 上面那個 Ic 的結果或 None)…] → 幾行。"""
    out = ["往上掃、往下掃都有：I⁺ + I⁻ 拆成兩部分（大小 = 整段磁場的均方根，不算亂跳）"]
    for _t, name, (up, down), r, high in rows:
        one = lambda q: _pm(q["amp"] / fs, q["err"] / fs, unit) + ("" if q["sure"] else "（看不出來）")      # noqa: E731
        s, h = r["parts"]["S"], r["parts"]["H"]
        say = {"diode": "正負差不是磁通卡住造成的", "flux": "正負差跟著掃場方向換：是卡住的磁通，不是二極體效應",
               "both": f"兩種都有，{'大部分不隨掃場方向變' if s['amp'] > 1.5 * h['amp'] else '大部分是卡住的磁通' if h['amp'] > 1.5 * s['amp'] else '差不多大'}", "none": "兩個方向都看不出正負差"}[verdict(r)]
        out.append(f"  {name + '：' if name else ''}不隨掃場方向變的 {one(s)}" + (f"（Ic 的 {100 * s['amp'] / r['size']:.2g} %{'，過 0 換號' if s['flips'] else '，兩邊同號' if s['sure'] else ''}）" if s["sure"] else "")
                   + f"；跟著掃場方向換的 {one(h)} → {say}")
        out.append("    " + (f"磁滯：往上掃的比往下掃的往{'右' if r['lag'] > 0 else '左'}移 {_pm(abs(r['lag']) / ss, r['lag_e'] / ss, bu)}（已經先對齊）" if np.isfinite(r["lag"]) else "磁滯：看不出整條移了多少") + f"　run {up} ↑、{down} ↓")
        if high is not None:
            s, h = high["parts"]["S"], high["parts"]["H"]
            out.append(f"    更上面那一跳（{cur(high['size'])}，接面已經有電壓，不算 JDE）：不隨方向變的 {one(s)}、跟著方向換的 {one(h)}")
    out.append("  支持二極體效應的：不隨掃場方向變、過 0 換號、越冷越大。邊緣不一樣、電流自己的磁場也會過 0 換號，這張圖分不出來")
    return out


def missing(infos, runs):
    """選的這幾個溫度，清單裡只有一個掃場方向的 → [(K, 缺哪個方向)…]（只看清單，不讀資料）。"""
    from ..core.rounds import _One
    from . import ic_trace as T
    def way(i):
        q = _One(i, 0.0)
        return None if q.lo is None else q.up
    here, out = [i for i in infos if getattr(i, "is_2d", False) and i.T_K is not None], []
    for i in here:
        if any(T.near_T(i.T_K, t) for t, _w in out):
            continue
        mates = [r for r in runs if getattr(r, "is_2d", False) and r.T_K is not None and T.near_T(r.T_K, i.T_K) and r.condition == i.condition and T.gates(r) == T.gates(i)]
        ways = {way(r) for r in mates + [i]} - {None}
        if len(ways) == 1:
            out.append((float(i.T_K), "往下掃" if ways == {True} else "往上掃"))
    return sorted(out)


def high(pair, q, pp, fs, top=None):
    """更上面的那一跳（接面已經有電壓之後）：只在 JDE 用的那個 Ic 以上找，好幾趟平均 → dict(B, p, n, dc, de, each = {1：每一趟, −1：…})；沒有那一跳 → None。"""
    from ..core.registry import sharp
    from . import _average as AV, ic_trace as T
    have = np.r_[q["p"], q["n"]]
    if not np.isfinite(have).any():
        return None
    top = top or float(np.nanmax(have))
    use = dict(pp, tr_lo=f"{1.1 * top / fs:.6g}", tr_hi="", tr_exclude="", tr_fix="", tr_use="", tr_own=())
    each = {}
    for s, side in zip((1, -1), pair):
        lines = []
        for w in AV.members(side):
            m = sharp(w["it"]).map2d()
            if float(np.nanmax(np.abs(m.fast.values))) < 1.25 * top:         # 電流沒有掃到那麼大
                return None
            one = next((g for g in T.item_parts(m, use, fs) if g["side"] == s), None)
            if one is None:
                return None
            lines.append((one["B"], np.where(np.isfinite(one["v"]), one["v"], one["d"])))
        each[s] = lines
    B, mean = np.asarray(q["B"], float), {}
    for s, lines in each.items():
        Y = np.array([_on(B, b, y) for b, y in lines])
        n = np.isfinite(Y).sum(axis=0)
        mean[s] = np.where(n > 0, np.nansum(Y, axis=0) / np.maximum(n, 1), np.nan)
        on = mean[s][np.isfinite(mean[s])]
        if len(on) < 0.7 * len(B) or np.median(np.abs(np.diff(on))) > 0.03 * np.median(on):      # 每個磁場亂跳：不是同一個跳
            return None
    return dict(B=B, p=mean[1], n=mean[-1], dc=mean[1] - mean[-1], de=np.full(len(B), 0.7 * q["step"]), each=each)


def upper(pairs, got, i, j, pp, fs):
    """更上面的那一跳也照樣拆成兩部分 → look 的結果；沒有那一跳 → None。"""
    tops = [float(np.nanmax(np.r_[got[k]["p"], got[k]["n"]])) for k in (i, j) if np.isfinite(np.r_[got[k]["p"], got[k]["n"]]).any()]
    two = [high(pairs[k], got[k], pp, fs, max(tops)) for k in (i, j)] if tops else [None]
    return look(*two, grid=0.5 * max(got[i]["step"], got[j]["step"])) if all(t is not None for t in two) else None


def draw(ax, rows, ss, fs, unit, bu):
    """一個溫度：拆開的兩條對磁場。好幾個溫度：大小對溫度、磁滯對溫度（ax 兩張）。"""
    from ..core import gapless as GL
    from ..core import hues as HU
    if len(rows) == 1:
        r, one = rows[0][3], ax[0]
        one.axhline(0, color="0.6", lw=0.9, gid="nohover")
        for key, name, col, dash in (("S", "不隨掃場方向變的", HU.ODD, "-"), ("H", "跟著掃場方向換的", HU.BACK, "--")):
            y, e = r[key] / fs, r["e"] / fs
            one.fill_between(r["x"] / ss, y - e, y + e, color=col, alpha=0.14, lw=0, gid="nohover", label="_nolegend_")
            one.plot(*GL.join(r["x"] / ss, y), dash, color=col, lw=1.3, label=name)
        one.set_ylabel(f"I⁺ + I⁻ ({unit})" if unit else "I⁺ + I⁻")
        one.set_title("往上、往下掃拆成兩部分（淡色 = ±）", fontsize=9)
        lo, hi = one.get_ylim()
        one.set_ylim(lo, hi + 0.3 * (hi - lo))
        one.legend(fontsize=7.5, ncol=2, loc="upper center")
        return
    t = np.array([float(r[0]) for r in rows])
    for key, name, col, mk, face, dash in (("S", "不隨掃場方向變的", HU.ODD, "o", HU.ODD, "-"), ("H", "跟著掃場方向換的", HU.BACK, "s", "white", "--")):
        q = [r[3]["parts"][key] for r in rows]
        ax[0].errorbar(t, [w["amp"] / fs for w in q], yerr=[2 * w["err"] / fs for w in q], fmt=mk + dash, color=col, mfc=face, ms=5, lw=1.2, elinewidth=1.0, capsize=3, label=name)
    ax[0].set_ylim(0, None)
    ax[0].set_ylabel(f"大小 ({unit})" if unit else "大小")
    ax[0].set_title("往上、往下掃拆開的兩部分對溫度（誤差線 = 兩倍誤差）", fontsize=9)
    ax[0].legend(fontsize=7.5)
    lag, e = (np.array([r[3][k] for r in rows]) / ss for k in ("lag", "lag_e"))
    on = np.isfinite(lag)
    if on.any():
        ax[1].axhline(0, color="0.6", lw=0.9, gid="nohover")
    ax[1].errorbar(t[on], lag[on], yerr=e[on], fmt="o-", color=HU.ODD, ms=5, lw=1.2, elinewidth=1.0, capsize=3, label="_nolegend_")
    if not on.any():
        ax[1].text(0.5, 0.5, "每個溫度都看不出整條移了多少", transform=ax[1].transAxes, ha="center", va="center", fontsize=9.5, color="0.35")
        ax[1].set_yticks([])
        ax[1].set_xlim(ax[0].get_xlim())
    ax[1].set_ylabel(f"磁滯 ({bu})")
    ax[1].set_title("往上掃比往下掃多移多少" + ("" if on.all() else f"（{int((~on).sum())} 個溫度看不出來，沒有畫）"), fontsize=9)
    for one in ax:
        one.set_xlabel("T (K)")


def table(rows, ss, fs, bu, unit):
    """→ (每個磁場拆開的, 每個溫度的大小) 兩張表。"""
    num = lambda v: "" if not np.isfinite(v) else float(v)      # noqa: E731
    fields = [[name, x / ss, num(s / fs), num(h / fs), num(e / fs)] for _t, name, _w, r, *_ in rows for x, s, h, e in zip(r["x"], r["S"], r["H"], r["e"])]
    sizes = [[num(float(t)) if t is not None else "", name, *[num(r["parts"][k][w] / fs) for k in ("S", "H") for w in ("amp", "err")], num(r["lag"] / ss), num(r["lag_e"] / ss), num(r["size"] / fs)] for t, name, _w, r, *_ in rows]
    return ((["set", f"B ({bu})", f"same for both sweep directions ({unit})", f"reverses with sweep direction ({unit})", f"+- ({unit})"], fields),
            (["T (K)", "set", f"same rms ({unit})", "+-", f"reversing rms ({unit})", "+-", f"hysteresis ({bu})", "+-", f"Ic ({unit})"], sizes))
