"""這一筆 I–V 是哪一種樣品的樣子（v2.174.0，使用者 2026-12-27：「目標是要做到可以分析所有種類的樣品，一步一步來」）。

起因：用編的 10 種樣品試過，會找 Ic 的功能對不超導的樣品（一般電阻、發熱、像二極體的接觸、只有雜訊）常常硬給一個 Ic、週期、Tc。
所以先看樣子，再決定給不給數字。只看曲線的形狀，不猜材料：

  flat    整段只有雜訊：電壓沒有跟著電流變
  ohmic   一條直線：一般電阻
  up      電阻一路隨電流變大（像發熱），低電流沒有零電阻的一段
  down    電阻隨電流變小（像接觸不好、半導體、穿隧）
  jump    從零電阻（或固定的接觸電阻）突然離開：一下跳上去，或一個尖的轉折（弱連接）
  steps   好幾個台階
  round   低電流是零電阻，慢慢彎上去：有超導，但 Ic 看用什麼標準
  dip     低電流的電阻比較小、但沒有到零：看不出是不是超導

「有沒有超導轉變」分三種：yes（jump、steps、round）、no（flat、ohmic、up、down）、unsure（dip）。寧可說看不出來，也不要把超導的說成沒有。
只用 numpy；一條約 0.3 ms，2D 最多看 40 條。
"""
from __future__ import annotations

import numpy as np

from . import limits as LM

KINDS = ("flat", "ohmic", "up", "down", "jump", "steps", "round", "dip")
SC = {"jump": "yes", "steps": "yes", "round": "yes", "dip": "unsure", "flat": "no", "ohmic": "no", "up": "no", "down": "no"}
NAME = {"flat": "只有雜訊", "ohmic": "一般電阻", "up": "電阻隨電流變大（像發熱）", "down": "電阻隨電流變小（像接觸、半導體）", "jump": "一下離開零電壓",
        "steps": "好幾個台階", "round": "慢慢彎上去", "dip": "低電流電阻比較小，沒有到零"}
BINS = 200               # 點很多的先合成約 200 格：雜訊小、也不會變慢
MAX_ROWS = 40            # 2D 最多看幾條


def _line(x, y):
    """直線擬合 → (斜率, 截距, 殘差 σ, 斜率的誤差)。"""
    n = len(x)
    xm = x.mean()
    sxx = float(((x - xm) ** 2).sum())
    if n < 3 or sxx <= 0:
        return 0.0, float(np.mean(y)) if n else 0.0, np.inf, np.inf
    k = float(((x - xm) * (y - y.mean())).sum() / sxx)
    c = float(y.mean() - k * xm)
    s = float(np.sqrt(((y - k * x - c) ** 2).sum() / (n - 2)))
    return k, c, s, s / np.sqrt(sxx)


def _slopes(x, y, w):
    """每 w 點一窗的直線斜率（累加和，一次算完全部的窗）→ 長度 n − w + 1。"""
    x, y = x - x.mean(), y - y.mean()
    c = lambda a: np.concatenate([[0.0], np.cumsum(a)])      # noqa: E731
    sx, sy, sxx, sxy = (q[w:] - q[:-w] for q in (c(x), c(y), c(x * x), c(x * y)))
    return (sxy - sx * sy / w) / np.maximum(sxx - sx * sx / w, 1e-300)


def _noise(y):
    """每一點的雜訊 σ（二次差分的中位數：曲線的彎曲、少數幾個跳變不算進去）；電表一格一格的（大部分差是 0）用一格的大小。"""
    d = np.abs(np.diff(y, 2))
    s = 1.4826 * float(np.median(d)) / np.sqrt(6)
    if s > 0:
        return s
    step = np.abs(np.diff(y))
    step = step[step > 0]
    return max(float(np.min(step)) / np.sqrt(12) if step.size else 0.0, 1e-9 * float(np.ptp(y)), 1e-300)


def one(x, y, lock=False):
    """一段從 0 往外（或往回）的 I–V：x = |I| 由小到大、y = 翻成正的 V（lock：y 本身就是 dV/dI）。
    → dict(kind, R0, Rn, at = 離開零電壓的電流或 None, jumps = [跳的電流…], sigma, top) ；點太少、不是從 0 附近開始 → None。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    if len(x) < 16 or not x[-1] > 0 or x[0] > 0.15 * x[-1]:
        return None
    x, first = np.unique(x, return_index=True)
    y = y[first]
    if len(x) < 16:
        return None
    f = max(1, len(x) // BINS)
    if f > 1:
        n = len(x) // f * f
        x, y = x[:n].reshape(-1, f).mean(axis=1), y[:n].reshape(-1, f).mean(axis=1)
    n, top, sig = len(x), float(x[-1]), _noise(y)
    full = float(np.ptp(y))
    w = max(4, int(round(0.05 * n)))                                       # 一個窗：電流範圍的 5 %
    smooth = np.convolve(y, np.ones(w) / w, "valid")
    base = dict(sigma=sig, top=top, at=None, jumps=[], R0=0.0, Rn=0.0)
    if np.ptp(smooth) < 7.0 * sig / np.sqrt(w) and (not lock or abs(np.median(y)) < 5.0 * sig / np.sqrt(n)):
        return dict(base, kind="flat", R0=float(np.median(y)) if lock else _line(x, y)[0], Rn=float(np.median(y)) if lock else _line(x, y)[0])
    # 一段一段的斜率 r（lock：直接是量到的）
    if lock:
        er = sig
        R0, e0 = float(np.median(y[:max(3, int(0.06 * n))])), sig / np.sqrt(max(3, int(0.06 * n)))
        Rn = float(np.median(y[x >= 0.8 * top]))
    else:
        m = max(5, int(0.08 * n))                                          # 零電流的斜率：從 8 % 開始，還是直線就一直加長（雜訊大的時候才準）
        R0, _c, _s, e0 = _line(x[:m], y[:m])
        for k in (0.12, 0.18, 0.27, 0.4, 0.6, 1.0):
            j = max(m + 1, int(k * n))
            a, b, s, e = _line(x[:j], y[:j])
            far = np.abs(y[m:j] - a * x[m:j] - b)
            if s > 1.35 * sig or np.median(far[-max(3, (j - m) // 3):]) > 1.6 * sig:
                break
            R0, e0, m = a, e, j
        e0 = max(e0, sig / np.sqrt(((x[:m] - x[:m].mean()) ** 2).sum()))
        hi = x >= 0.8 * top
        Rn = _line(x[hi], y[hi])[0]
        er = sig / np.sqrt(((x[:w] - x[:w].mean()) ** 2).sum())
    big = max(abs(R0), abs(Rn))
    base.update(R0=R0, Rn=Rn)
    # 突然的地方：左邊一窗、右邊一窗的斜率差多少（lock：量到的值差多少）
    idx = np.arange(w, n - w + 1)
    if lock:
        roll = np.convolve(y, np.ones(w) / w, "valid")
        left, right = roll[idx - w], roll[idx]
    else:
        roll = _slopes(x, y, w)
        left, right = roll[idx - w], roll[idx - 1]
    rise = right - left
    er2 = max(er * (np.sqrt(2.0 / w) if lock else np.sqrt(2.0)), 1e-300)
    whole = max(abs(Rn - R0), 0.0)
    # 一格一格的跳：比旁邊的增量大很多、比雜訊大很多
    jumps = []
    if not lock:
        d = np.diff(y)
        typ = np.median(np.lib.stride_tricks.sliding_window_view(np.pad(np.abs(d), 8, mode="reflect"), 17), axis=1) if len(d) > 8 else np.full(len(d), np.median(np.abs(d)))
        hit = np.flatnonzero((d > 9.0 * sig) & (d > 5.0 * typ) & (d > 0.012 * full))
        for i in hit:
            if jumps and i - jumps[-1][0] <= 2:                            # 隔壁兩格都在跳 = 同一個
                if d[i] > d[jumps[-1][0]]:
                    jumps[-1] = (i, float(x[i]))
                continue
            jumps.append((int(i), float(x[i])))
    line = _line(x, y) if not lock else (0.0, float(np.median(y)), float(np.std(y - np.median(y))), 0.0)
    bent = line[2] > 1.5 * sig and line[2] > 0.004 * full
    j = int(np.argmax(rise)) if len(rise) else 0
    sharp = len(rise) > 0 and rise[j] > 6.0 * er2 and rise[j] > 0.5 * max(whole, 0.0) and rise[j] > 0.04 * big
    # 尖的轉折要「之前是平的（斜率沒有一直在變）」：慢慢彎的曲線在最陡的地方也會有一點
    if sharp and not jumps:
        i = int(idx[j])
        before = left[:max(j - w, 1)]
        steady = len(before) < 3 or float(np.ptp(np.convolve(before, np.ones(min(3, len(before))) / min(3, len(before)), "valid"))) < 0.35 * rise[j] + 6 * er2
        sharp = steady
    at = float(x[jumps[0][0]]) if jumps else float(x[int(idx[j]) - 1]) if sharp else None
    base.update(at=at, jumps=[q for _i, q in jumps])
    zero = R0 <= 0.1 * Rn or (R0 <= 3.0 * e0 and R0 + 2.0 * e0 <= 0.3 * Rn)
    if len(jumps) >= 2:
        return dict(base, kind="steps")
    if jumps or (sharp and rise[j] > 0):
        return dict(base, kind="jump")
    if not bent or (abs(Rn - R0) <= 0.05 * big and line[2] < 0.01 * full):
        return dict(base, kind="ohmic", R0=line[0] if not lock else line[1], Rn=line[0] if not lock else line[1])
    if Rn > R0 and zero:
        return dict(base, kind="round")
    if Rn < R0:
        return dict(base, kind="down")
    # 到最大電流還在變大：發熱是電流越大越快（R − R0 ∝ I²：走到一半只變了四分之一）；很圓的超導轉變是前面變得快、後面慢下來 → 不敢說沒有
    a, b = 0.42 * top, 0.58 * top
    sel = (x >= a) & (x <= b)
    half = (float(np.median(y[sel])) if lock else _line(x[sel], y[sel])[0]) - R0
    full_ = Rn - R0
    if Rn > R0 > 0.2 * Rn and 0.1 * full_ < half < 0.36 * full_:
        return dict(base, kind="up")
    return dict(base, kind="dip")


# ---------------------------------------------------------------- 一筆 run（1D 或 2D）的判斷
_SEEN = {}                                        # 資料的指紋 → 判斷（同一筆資料只算一次）
ROWS = 20                                         # 2D 看幾個磁場（每個磁場正、負各一條）


def _print(*arrays):
    return tuple((a.shape, hash(np.ascontiguousarray(a).ravel()[::max(1, a.size // 4096)].tobytes())) for a in arrays)


def _raw(it):
    """沒做過資料處理的同一筆（開了平滑、微分、log 都不影響判斷）。"""
    from .beside import Joined
    if isinstance(it, Joined):
        return it.each(_raw)
    if getattr(it, "steps", None) and getattr(it, "ds", None) is not None:
        from .registry import Item
        return Item(it.ds, "", "", steps=[])
    return it


def _legs(x, y, lock):
    """一條掃描 → [(哪一邊, |I|, 翻成正的 V)]：每一邊只看一段，從 0 往外的優先。"""
    from ..analysis1d.mirror import halves
    got = {}
    for q in sorted(halves(x, y), key=lambda q: not q["out"]):
        got.setdefault(q["side"], (q["side"], q["x"], q["y"] if lock or q["side"] > 0 else -q["y"]))
    return list(got.values())


def _sum(kinds):
    """好幾條的判斷 → (yes／no／unsure, 最多的那一種)。有幾條看得到轉變就算有（磁場會把超導壓掉）；幾乎全部都說沒有才算沒有。"""
    sc = [SC[q["kind"]] for q in kinds]
    n, yes, no = len(sc), sc.count("yes"), sc.count("no")
    ans = "yes" if yes >= max(1, 0.15 * n) else "no" if no >= 0.8 * n and not yes else "unsure"
    pool = [q["kind"] for q in kinds if SC[q["kind"]] == ans] or [q["kind"] for q in kinds]
    return ans, max(sorted(set(pool)), key=pool.count)


def verdict(it):
    """這一筆有沒有超導轉變 → dict(sc, kind, n = 看了幾條, R0 = 低電流電阻, Rn = 高電流電阻, top = 最大電流, one = 代表的那一條, fixed = 使用者自己改的)；
    不是「施加電流、量電壓」、點太少 → None。"""
    got = _auto(it)
    if got is None:
        return None
    from .sides import FIX
    mine = FIX["sc"].get(int(getattr(it, "run_id", -1) or -1))
    got = dict(got, sc=mine, fixed=True, auto=got["sc"]) if mine else got
    try:
        it.info._sc = got["sc"]                               # 左邊的功能清單用（core/relevance）：只留在記憶體
    except AttributeError:
        pass
    return got


def _auto(it):
    from ..analysis1d._common import pre_order
    try:
        it = LM.trimmed(_raw(it))                                 # 平掉的那一段微分是 0，會看成又回到超導（v2.206.0）
        if getattr(getattr(it, "info", None), "is_2d", None) or not hasattr(it, "curve"):
            m = it.map2d()
            X, Y, x_unit, z = np.asarray(m.fast.values, float), np.asarray(m.z.values, float), m.fast.unit, m.z
            if X.ndim != 2:
                return None
        else:
            c = it.curve()
            X, Y, x_unit, z = np.asarray(c.x.values, float)[None, :], np.asarray(c.y.values, float)[None, :], c.x.unit, c.y
        if x_unit != "A" or X.shape != Y.shape or X.shape[1] < 16:
            return None
        lock = pre_order(z) == 1
        if not lock and (z.unit != "V" or pre_order(z)):
            return None
        key = (_print(X, Y), lock)
        if key not in _SEEN:
            if len(_SEEN) > 2000:
                _SEEN.clear()
            _SEEN[key] = _judge(X, Y, lock)
        return _SEEN[key]
    except (ValueError, KeyError, AttributeError, IndexError, TypeError):
        return None


def _judge(X, Y, lock):
    rows = np.unique(np.linspace(0, len(X) - 1, min(len(X), ROWS)).round().astype(int))
    kinds = []
    with np.errstate(all="ignore"):
        for r in rows:
            for side, x, y in _legs(X[r], Y[r], lock):
                q = one(x, y, lock)
                if q is not None:
                    kinds.append(dict(q, row=int(r), side=side, xy=(x, y)))
    if not kinds:
        return None
    sc, kind = _sum(kinds)
    rep = next((q for q in kinds if q["kind"] == kind), kinds[0])
    med = lambda k: float(np.median([q[k] for q in kinds]))      # noqa: E731
    return dict(sc=sc, kind=kind, n=len(kinds), R0=med("R0"), Rn=med("Rn"), top=max(q["top"] for q in kinds), sigma=med("sigma"), one=rep, lock=lock)


def marks(it):
    """1D：看得最清楚的突然跳起來的地方（A，帶正負號；一邊可能好幾個）。沒有 → []。"""
    v = _auto(it)
    if not v or v["kind"] not in ("jump", "steps"):
        return []
    c = _raw(it).curve()
    out = []
    with np.errstate(all="ignore"):
        for side, x, y in _legs(np.asarray(c.x.values, float), np.asarray(c.y.values, float), v["lock"]):
            q = one(x, y, v["lock"])
            if q and SC[q["kind"]] == "yes":
                out += [side * a for a in (q["jumps"] or [q["at"]]) if a]
    return out


def misses(items, found):
    """found：{run: [轉折位置（A）…]}。大部分的 run（七成以上、至少兩筆）真正跳起來的地方，found 對到的不超過一半 → True：找法不適合這組資料。"""
    seen, bad = 0, 0
    for it in items:
        real = marks(it)
        if not real:
            continue
        seen += 1
        near = [any(abs(a - f) <= 0.05 * abs(a) for f in found.get(it.run_id, ()) if np.isfinite(f)) for a in real]
        bad += sum(near) <= 0.5 * len(near)                  # 真正跳的地方超過一半有描到才算對（碰巧撞到一個的不算）
    return seen >= 2 and bad >= 0.7 * seen


def ohm(R):
    a = abs(R)
    for s, u in ((1e6, "MΩ"), (1e3, "kΩ"), (1.0, "Ω"), (1e-3, "mΩ")):
        if a >= 0.9995 * s:
            return f"{float(f'{R / s:.3g}'):g} {u}"
    return f"{R / 1e-6:.3g} μΩ"


def why(v):
    """為什麼說沒有（或看不出來）：一句話，寫得出根據的數字。"""
    from ..analysis2d._common import fmt_current
    k, top = v["kind"], fmt_current(v["top"])
    if k == "flat":
        lim = 5 * v["sigma"] / v["top"] if v["top"] > 0 else 0.0
        return f"電流掃到 {top} 都沒有電壓，只有雜訊（電阻不到 {ohm(lim)}）：可能整段都還在超導（Ic 比 {top} 大），或電壓接點沒有接好"
    if k == "ohmic":
        return f"從頭到尾是一條直線，R = {ohm(v['Rn'])}：一般電阻，或溫度、磁場已經讓它變回正常態"
    if k == "up":
        return f"電阻隨電流慢慢變大（{ohm(v['R0'])} → {ohm(v['Rn'])}），低電流不是零電阻、也沒有突然的轉折：比較像發熱"
    if k == "down":
        return f"電阻隨電流變小（{ohm(v['R0'])} → {ohm(v['Rn'])}）：像接觸不好、半導體或穿隧，不是從零電阻離開"
    if k == "dip":
        return f"低電流的電阻比較小（{ohm(v['R0'])}，高電流 {ohm(v['Rn'])}），但沒有到零、也沒有明顯的轉折：可能是很圓的超導轉變、有接觸電阻，也可能不是超導"
    return f"看到的樣子：{NAME[k]}（低電流 {ohm(v['R0'])}、高電流 {ohm(v['Rn'])}）"


def criteria(v):
    """慢慢彎上去的那一條，用不同標準各是多少 → [(標準, 電流 A)]；算不出來的不列。"""
    x, y = v["one"]["xy"]
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    n = len(x)
    if n < 24 or not v["one"]["Rn"] > 0:
        return []
    Rn, w = v["one"]["Rn"], max(5, n // 25)
    if v["lock"]:
        r, at = np.convolve(y, np.ones(w) / w, "valid"), np.convolve(x, np.ones(w) / w, "valid")
    else:
        r, at = _slopes(x, y, w), np.convolve(x, np.ones(w) / w, "valid")
    out = []
    for share in (0.1, 0.5):
        hit = np.flatnonzero(np.convolve(r > share * Rn, np.ones(3), "valid") >= 3)
        if hit.size and hit[0] > 0:
            out.append((f"dV/dI 到高電流的 {share:.0%}", float(at[hit[0]])))
    if not v["lock"]:
        hi = x >= 0.8 * x[-1]
        k, c, _s, _e = _line(x[hi], y[hi])
        x0 = -(c - float(np.median(y[:max(3, n // 25)]))) / k if k > 0 else np.nan
        if 0 < x0 < x[-1]:
            out.append(("高電流的直線往回延伸到 0", float(x0)))
    return out


# ---------------------------------------------------------------- 接到功能上（registry.analysis 的 needs_sc=）
def split(items, warm=False):
    """→ (照常分析的, 沒有超導轉變的 [(it, v)], 看不出來的 [(it, v)], 每一筆的判斷)。
    warm=True（對溫度的功能，v2.179.0）：更高溫、已經回到正常態的那幾筆也留著（`gone_normal`）——「這個溫度沒有 Ic」就是 Tc 的上限。"""
    seen = [(it, verdict(it)) for it in items]
    no = [(it, v) for it, v in seen if v and v["sc"] == "no"]
    if warm and no:
        stay = gone_normal(seen)
        no = [(it, v) for it, v in no if not any(it is q for q in stay)]
    return [it for it, v in seen if not any(it is q for q, _v in no)], no, [(it, v) for it, v in seen if v and v["sc"] == "unsure"], seen


def gone_normal(seen):
    """同一組裡，比每一筆看得到超導的都高溫、從頭到尾一條直線、電阻又和它們高電流時差不多的 → 已經回到正常態（不是別的樣品、不是接觸電阻）。"""
    hot = [(it.T, v["Rn"]) for it, v in seen if v and v["sc"] != "no" and getattr(it, "T", None) is not None]
    if not hot:
        return []
    last, Rn = max(T for T, _r in hot), float(np.median([r for _T, r in hot]))
    return [it for it, v in seen if v and v["sc"] == "no" and v["kind"] == "ohmic" and not v.get("fixed") and getattr(it, "T", None) is not None and it.T > last
            and Rn > 0 and 0.5 < v["Rn"] / Rn < 2]


def _warm(warm, p):
    """normal_zero 可以是 True，或看參數決定（以前存的結果檔照以前的，數字才對得上）。"""
    return bool(warm(p) if callable(warm) else warm)


def gate_compute(compute, warm=False, needs_T=False):
    """背景計算也只算有轉變的那幾筆（和 gate 留下的同一批）。"""
    import functools
    from .leftout import with_T

    @functools.wraps(compute)
    def run(items, p, progress):
        items = with_T(items)[0] if needs_T else items
        keep = split(items, _warm(warm, p))[0]
        return compute(keep, p, progress) if keep else None
    return run


def gate(func, name, what, warm=False, needs_T=False):
    """先看是哪一種樣品再決定給不給數字（使用者 2026-12-27 20:16「先認出這筆是哪一種，再決定給不給數字」）：
    全部沒有轉變 → 畫原始資料和電阻、寫為什麼；有幾筆沒有 → 不拿它們算，寫出來；看不出來的 → 照算，結果卡標成不可信。"""
    import functools
    from . import leftout as LO

    @functools.wraps(func)
    def run(fig, items, p):
        items, cold = LO.with_T(items) if needs_T else (items, [])          # v2.205.0：一筆沒有溫度，以前整頁畫不出來
        keep, no, unsure, seen = split(items, _warm(warm, p))
        if no and not keep:
            return LO.tell(_page(fig, items, seen, what), [(it.run_id, LO.NO_T) for it in cold])
        far = out_of_reach(no, seen)
        res = func(fig, keep, dict(p, _over=[(it.T, top) for it, top in far]) if far else p)
        _tell(res, [w for w in no if not any(w[0] is it for it, _top in far)], unsure, seen, what, _warm(warm, p))
        LM.tell(res, over_words(far), "最低溫的幾筆電流沒掃到 Ic（見下面的說明），真正最大的 Ic 比這個大" if any(it.T < min(k.T for k in keep if k.T is not None) for it, _t in far) else "", LM.PEAK)
        LM.tell(res, LM.reach_words(keep, p, getattr(res, "filled", None)), "有些磁場電流沒掃到 Ic（見下面的說明），真正的比掃到的大，這個數字不準")
        LM.tell(res, LM.late_words(keep, p), "有些磁場的 Ic 比開始掃的電流還小、看不到（見下面的說明），真正差最多的可能在那裡", LM.LOW)
        return LO.tell(res, [(it.run_id, LO.NO_T) for it in cold])
    run.lta_needs_sc = what
    return run


def _act(value, ids):
    def go(app):
        from ..gui import side_ui
        side_ui.change(app, "sc", ids, value)
    return go


def _wrong(ids):
    def go(app):
        from ..gui import side_ui
        side_ui.popup(app, ids)
    return go


def out_of_reach(no, seen):
    """整筆都沒有電壓的裡面，哪幾筆是「還在超導，電流沒掃到 Ic」：選的裡面有更高溫、看得到轉變的（v2.206.0）→ [(it, 掃到多少 A)…]。"""
    hot = [it.T for it, v in seen if v and v["sc"] == "yes" and getattr(it, "T", None) is not None]
    return [(it, v["top"]) for it, v in no if v["kind"] == "flat" and not v.get("fixed") and getattr(it, "T", None) is not None and hot and it.T < max(hot) - 1e-9]


def over_words(far):
    from ..analysis2d._common import fmt_current
    if not far:
        return []
    from .brief import brief
    tops = sorted({fmt_current(t) for _it, t in far})
    return [brief("⚠ " + "、".join(f"run {it.run_id}（{it.T:g} K）" for it, _t in far[:6]) + (f" …共 {len(far)} 筆" if len(far) > 6 else "") + f"：電流掃到 {' ~ '.join(tops[:2])} 都沒有電壓，更高溫的看得到轉變 → 還在超導，Ic 比掃到的電流大。沒有給數字：電流掃大一點再量",
                  f"run {'、'.join(str(it.run_id) for it, _t in far[:6])}{' …' if len(far) > 6 else ''} 電流沒掃到 Ic（掃到 {' ~ '.join(tops[:2])}）")]


def _tell(res, no, unsure, seen, what, warm=False):
    from ..analysis2d._common import fmt_current
    from .beside import ids_of
    from .registry import Result
    if not isinstance(res, Result):
        return
    out, mine = [], [(it, v) for it, v in seen if v and v.get("fixed")]
    stay = [it for it in (gone_normal(seen) if warm else ()) if not any(it is q for q, _v in no)]
    if stay:
        out.append("已經回到正常態、那個溫度沒有轉折的：" + "、".join(f"run {it.run_id}（{it.T:g} K）" for it in stay[:8]) + (f" …共 {len(stay)} 筆" if len(stay) > 8 else "") + "，留著當作 Tc 的上限")
    if no:
        out.append(f"沒有用來算 {what}：" + "；".join(f"run {it.run_id} {NAME[v['kind']]}" for it, v in no[:6]) + (f" …共 {len(no)} 筆" if len(no) > 6 else "")
                   + "（沒有看到超導轉變）")
        res.actions = list(res.actions or []) + [("那幾筆也要算", _act("yes", [r for it, _v in no for r in ids_of(it)]))]
    for it, v in unsure[:3]:
        out.append(f"⚠ run {it.run_id} 看不出是不是超導轉變：{why(v)}")
    if len(unsure) > 3:
        out.append("　還有 run " + "、".join(str(it.run_id) for it, _v in unsure[3:15]) + " 也是")
    if unsure and len(unsure) >= 0.5 * max(1, len(seen) - len(no)):          # 一半以上看不出來：數字標成不可信；只有幾筆的話上面那行寫哪幾筆就好
        for name, _text in res.cards or ():
            res.doubt.setdefault(name, f"run {unsure[0][0].run_id} 看不出是不是超導轉變：" + why(unsure[0][1]))
    if unsure:
        res.actions = list(res.actions or []) + [("✎ 判斷錯了…", _wrong([r for it, _v in unsure for r in ids_of(it)]))] if not any(t.startswith("✎ 判斷錯了") for t, _f in res.actions or ()) else res.actions
    soft = next(((it, v) for it, v in seen if v and v["kind"] == "round" and v["sc"] == "yes"), None)
    if soft:
        got = criteria(soft[1])
        if len(got) > 1:
            out.append(f"run {soft[0].run_id} 是慢慢彎上去的，沒有唯一的 Ic，數字跟著標準走：" + "、".join(f"{n} → {fmt_current(a)}" for n, a in got)
                       + "。比較不同 run 時用同一種標準，寫報告時寫清楚用哪一種")
    for it, v in mine[:3]:
        if v["auto"] != v["sc"] and v["sc"] == "yes":
            out.append(f"run {it.run_id}：照你設定的當作有超導轉變（軟體原本的判斷：{why(v)}）")
            res.actions = list(res.actions or []) + [("回到自動判斷", _act(None, [it.run_id]))]
    if out:
        res.text = (str(res.text or "").rstrip() + "\n\n" + "\n".join(out)).strip()


def _page(fig, items, seen, what):
    """整批都沒有超導轉變：畫資料和電阻，不給 Ic。"""
    from .measurement import si_scale
    from .registry import Result
    use = [(it, v) for it, v in seen if v]
    ids = [it.run_id for it, _v in use]
    fig.clear()
    m = None
    try:
        m = _raw(use[0][0]).map2d() if not hasattr(use[0][0], "curve") or getattr(use[0][0].info, "is_2d", False) else None
    except (ValueError, KeyError, AttributeError):
        m = None
    ax, ax2 = fig.subplots(1, 2) if m is not None else fig.subplots(2, 1, sharex=True)
    rows = []
    if m is not None:
        from ..analysis2d._common import RANGES, add_map, color_limits, load_view
        v = load_view(_raw(use[0][0]))
        add_map(fig, ax, v.S, v.F, v.Z, "magma", color_limits(v.Z, RANGES[0]), v.z_label)
        ax.set_xlabel(v.s_label)
        ax.set_ylabel(v.f_label)
        for it, _q in use:
            q = _raw(it).map2d()
            B = np.nanmedian(q.slow.values, axis=1) / v.s_scale
            lock = _q["lock"]
            R = np.array([np.nanmedian(z) if lock else _line(x[np.isfinite(x) & np.isfinite(z)], z[np.isfinite(x) & np.isfinite(z)])[0] for x, z in zip(q.fast.values, q.z.values)])
            o = np.argsort(B)
            ax2.plot(B[o], R[o], ".-", ms=3, lw=1, color=it.color, label=it.label)
            rows += [[it.run_id, a, b] for a, b in zip(B[o], R[o])]
        lo, hi = np.nanmin([r[2] for r in rows]), np.nanmax([r[2] for r in rows])
        if hi - lo < 0.04 * abs(hi + lo) / 2:                 # 幾乎不變：不要把雜訊放大到整張圖
            mid = (lo + hi) / 2
            ax2.set_ylim(sorted((0.95 * mid, 1.05 * mid)))
        ax2.set_xlabel(v.s_label)
        ax2.set_ylabel("R (Ω)")
        head = ["run_id", v.s_label, "R (ohm)"]
    else:
        cs = [(it, q, _raw(it).curve()) for it, q in use]
        sx, ux = si_scale(np.concatenate([np.ravel(c.x.values) for _i, _q, c in cs]), "A")
        lock = use[0][1]["lock"]
        sy, uy = (1.0, "Ω") if lock else si_scale(np.concatenate([np.ravel(c.y.values) for _i, _q, c in cs]), "V")
        for it, q, c in cs:
            x, y = np.asarray(c.x.values, float), np.asarray(c.y.values, float)
            ok = np.isfinite(x) & np.isfinite(y)
            x, y = x[ok], y[ok]
            ax.plot(x / sx, y / sy, "-", lw=1.1, color=it.color, label=it.label)
            w = max(5, len(x) // 25)
            if len(x) > 2 * w:
                o = np.argsort(x, kind="stable")
                xs, ys = x[o], y[o]
                r = np.convolve(ys, np.ones(w) / w, "valid") if lock else _slopes(xs, ys, w)
                ax2.plot(np.convolve(xs, np.ones(w) / w, "valid") / sx, r, "-", lw=1.1, color=it.color, label="_nolegend_")
            rows.append([it.run_id, "" if it.T is None else it.T, q["R0"], q["Rn"], NAME[q["kind"]]])
        ax.set_ylabel(f"dV/dI ({uy})" if lock else f"V ({uy})")
        ax2.set_xlabel(f"I ({ux})")
        ax2.set_ylabel("dV/dI (Ω)")
        head = ["run_id", "T_K", "R_low_I (ohm)", "R_high_I (ohm)", "kind"]
    if len(use) > 1:
        (ax if m is None else ax2).legend(fontsize=8)
    title = "這一筆" if len(use) == 1 else f"這 {len(use)} 筆"
    (ax if m is None else ax2).set_title(f"沒有看到超導轉變：不給 {what}", fontsize=10)
    lines = [f"{title}沒有看到超導轉變，所以不給 {what}。畫的是原始資料和電阻。"]
    alike = {}
    for it, q in use:                                         # 樣子一樣的寫在一起
        alike.setdefault(q["kind"], []).append((it, q))
    for same in alike.values():
        ids_ = [str(it.run_id) for it, _q in same]
        lines.append(f"run {'、'.join(ids_[:8])}{f' …共 {len(ids_)} 筆' if len(ids_) > 8 else ''}：{why(same[0][1])}" + (f"（寫的是 run {ids_[0]} 的數字）" if len(ids_) > 1 else ""))
    lines.append("判斷錯了：按上面的「當作有超導轉變」，會記住這幾筆，隨時可以改回來")
    cards = [(what, "沒有看到"), ("看到的樣子", NAME[max(sorted({q["kind"] for _i, q in use}), key=[q["kind"] for _i, q in use].count)])]
    if len(use) == 1 and use[0][1]["kind"] != "flat":
        cards.append(("電阻", ohm(use[0][1]["Rn"])))
    acts = [("當作有超導轉變", _act("yes", ids))]
    if m is None:
        acts.append(("看電阻 R", lambda app: app.features.select("電阻 R（直線擬合）vs T")))
    return Result(text="\n".join(lines), cards=cards, actions=acts, export={"resistance": (head, rows)})
