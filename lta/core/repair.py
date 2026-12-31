"""手動修 noise（v2.139.0，使用者 2026-12-24：「不論做過什麼分析，例如微分、取 log 或原始圖，都要能手動調整處理雜訊」）。

圖上選一段（點一下、框選）→ 選怎麼修。原始 .db 永遠不動，只記「哪一筆、第幾點到第幾點、怎麼修」，可以 Ctrl+Z、可以全部放回。
兩種修法：
- RAW：修在原始資料 → 那一筆在每個功能都是修過的（微分、Ic、擬合都跟著變）。1D 用「第幾點」，2D 用格子（慢軸 s、快軸 f）。
- VIEW：只修這張圖 → 改畫出來的那條線 / 那張色圖（任何分析都可以，例如 log dV/dI），算出來的數字不變。

這裡只有計算和存取（不 import tkinter、matplotlib），自我測試不開視窗就能測。
修法（op）：
  cut    拿掉（NaN，畫面上斷開）      line   用兩端直線補       smooth  這段平滑（w = 視窗點數）
  level  整段接回去（只平移，形狀不變；一段突然跳上去、跳下來時用）
"""
from __future__ import annotations

import numpy as np

RAW: dict = {}            # {run_id: {通道: [op, …]}}；op = {"op", "i": [a, b]}（1D）或 {"op", "box": [s0, s1, f0, f1], "dir"}（2D）
VIEW: dict = {}           # {功能名稱: {線的鍵: [op, …]}}；線的 op 另外有 "x": [x0, x1]（SI）、"n"（那時候線有幾點）
FIT_USES_FIXED = [False]  # v2.142.0：擬合也用平滑、直線補的點（預設不用：那些不是獨立的量測，± 誤差會偏小）
PAUSED = [False]          # 原始資料模式（◇ 原始）：先放回來看
MAP_HOOK = None           # 畫色圖之前先過這裡（gui/noise_ui.Ctx）；背景批次沒有
MAX_OPS = 200             # 一條線最多記幾步（避免檔案無限變大）
OPS = {"cut": "拿掉", "line": "直線補", "smooth": "平滑", "level": "接回去"}
STRENGTH = {"弱": 5, "中": 11, "強": 25, "很強": 51}


# ---------------------------------------------------------------- 計算
def groups_of(idx, gap=5):
    """選到的點 → 連續的幾段 [(a, b)]（中間漏選 gap 點以內算同一段；來回掃的去程、回程自然分開）。"""
    idx = np.unique(np.asarray(list(idx), int))
    if not idx.size:
        return []
    cut = np.flatnonzero(np.diff(idx) > gap)
    a = np.r_[idx[0], idx[cut + 1]]
    b = np.r_[idx[cut], idx[-1]]
    return [(int(p), int(q)) for p, q in zip(a, b)]


def _side(x, y, k, step, m=3):
    """第 k 點往 step 方向最近的 m 個有效點 → (x 平均, y 中位數附近的值, 斜率)；沒有 → None。"""
    out = []
    while 0 <= k < len(y) and len(out) < m:
        if np.isfinite(y[k]) and np.isfinite(x[k]):
            out.append(k)
        elif out and abs(k - out[-1]) > 3:
            break
        k += step
    if not out:
        return None
    xs, ys = x[out], y[out]
    s = float(np.polyfit(xs, ys, 1)[0]) if len(out) >= 3 and np.ptp(xs) > 0 else 0.0
    return float(np.mean(xs)), float(np.mean(ys)), s


_KERN: dict = {}


def _kernel(h, left, right, deg=2):
    """第 k 點的平滑權重：左邊有 left 點、右邊有 right 點可以用（最多各 h）。二次多項式、高斯權重；有快取。"""
    key = (h, left, right)
    c = _KERN.get(key)
    if c is None:
        if len(_KERN) > 4000:
            _KERN.clear()
        t = np.arange(-left, right + 1, dtype=float) / h
        g = np.exp(-0.5 * (t / 0.5) ** 2) if h > 1 else np.ones_like(t)
        d = min(deg, t.size - 1)
        A = np.vander(t, d + 1, increasing=True)
        c = _KERN[key] = np.linalg.pinv(A * g[:, None])[0] * g
    return c


def _savgol(y, w):
    """平滑（y 都是有限值）：每一點用附近 w 點的二次多項式；靠邊的用得到的點。"""
    y = np.asarray(y, float)
    n = len(y)
    h = max(min(int(w) // 2, n - 1), 1)
    if n < 4:
        return y.copy()
    out = np.empty(n)
    if n > 2 * h:
        out[h:n - h] = np.convolve(y, _kernel(h, h, h)[::-1], "valid")
        edge = list(range(h)) + list(range(n - h, n))
    else:
        edge = range(n)
    for k in edge:
        a, b = min(k, h), min(n - 1 - k, h)
        out[k] = float(_kernel(h, a, b) @ y[k - a:k + b + 1])
    return out


def fix(x, y, a, b, op, w=11):
    """一條線（照量測順序）的第 a 到 b 點（含）照 op 修 → 新的 y。做不到（例如整條都選了要直線補）→ 原樣。"""
    x, y = np.asarray(x, float), np.array(y, float, copy=True)
    n = len(y)
    a, b = max(0, int(a)), min(n - 1, int(b))
    if b < a or n < 2:
        return y
    if op == "cut":
        y[a:b + 1] = np.nan
        return y
    if op in ("smooth", "keep"):                                     # "keep" = v2.204.0 起的平滑：跳變留著；以前存的 "smooth" 照以前的，數字才一樣
        w = max(3, int(w) | 1)
        lo, hi = max(0, a - w), min(n, b + 1 + w)                    # 帶一點外面的點進來，接縫才不會跳
        seg = y[lo:hi]
        from .lazy import median_filter
        ok = np.isfinite(seg)
        if ok.sum() < 5:
            return y
        t = np.arange(seg.size)
        full = np.interp(t, t[ok], seg[ok])
        flat = np.asarray(median_filter(full, size=3, mode="nearest"), float)
        if op == "keep":
            from .edgesmooth import keep_edges
        sm = keep_edges(flat, w) if op == "keep" else _savgol(flat, w)
        m = np.zeros(seg.size, bool)
        m[a - lo:b + 1 - lo] = True
        seg = np.where(m & ok, sm, seg)
        y[lo:hi] = seg
        return y
    m = 8 if op == "level" else 3                                    # 平移量用多一點點平均，雜訊才不會變成偏移
    L, R = _side(x, y, a - 1, -1, m), _side(x, y, b + 1, 1, m)
    if op == "line":
        if L is None and R is None:
            return y
        xs = x[a:b + 1]
        if L is None or R is None:                                    # 選到最邊上：照旁邊的趨勢（斜率）延伸
            p = L or R
            y[a:b + 1] = p[1] + p[2] * (xs - p[0])
        elif abs(R[0] - L[0]) > 0:
            y[a:b + 1] = L[1] + (R[1] - L[1]) * (xs - L[0]) / (R[0] - L[0])
        else:
            y[a:b + 1] = 0.5 * (L[1] + R[1])
        return y
    if op == "level":
        off = []
        A, B = _side(x, y, a, 1, m), _side(x, y, b, -1, m)
        for out_, in_ in ((L, A), (R, B)):
            if out_ is not None and in_ is not None:
                s = 0.5 * (out_[2] + in_[2])                         # 兩邊各 3 點的平均位置不同：照斜率換算到同一點
                off.append(out_[1] + s * (in_[0] - out_[0]) - in_[1])
        if off:
            y[a:b + 1] += float(np.mean(off))
        return y
    return y


def fix_box(Z, box, op, w=11, along="fast"):
    """色圖的一塊 box = [s0, s1, f0, f1]（含）照 op 修 → 新的 Z。along：直線補 / 平滑沿哪個方向（"fast" 每條掃描各自、"slow" 用上下幾條）。
    level：每一條掃描整段平移，對齊沒選到的鄰居（某幾條突然整條跳掉時用）。"""
    Z = np.array(Z, float, copy=True)
    s0, s1, f0, f1 = [int(v) for v in box]
    s0, s1 = max(0, min(s0, s1)), min(Z.shape[0] - 1, max(s0, s1))
    f0, f1 = max(0, min(f0, f1)), min(Z.shape[1] - 1, max(f0, f1))
    if s1 < s0 or f1 < f0:
        return Z
    if op == "cut":
        Z[s0:s1 + 1, f0:f1 + 1] = np.nan
        return Z
    if op == "level":
        up = Z[s0 - 1] if s0 > 0 else None
        dn = Z[s1 + 1] if s1 + 1 < Z.shape[0] else None
        for s in range(s0, s1 + 1):
            if up is not None and dn is not None:
                t = (s - s0 + 1) / (s1 - s0 + 2)
                ref = (1 - t) * up + t * dn
            else:
                ref = up if up is not None else dn
            if ref is None:
                return Z
            d = (ref - Z[s])[f0:f1 + 1]
            if np.isfinite(d).any():
                Z[s, f0:f1 + 1] += float(np.nanmedian(d))
        return Z
    if along == "slow":
        t = np.arange(Z.shape[0], dtype=float)
        for f in range(f0, f1 + 1):
            Z[:, f] = fix(t, Z[:, f], s0, s1, op, w)
    else:
        t = np.arange(Z.shape[1], dtype=float)
        for s in range(s0, s1 + 1):
            Z[s] = fix(t, Z[s], f0, f1, op, w)
    return Z


# ---------------------------------------------------------------- 修在原始資料
def ops_of(run_id, channel):
    return [] if PAUSED[0] else list((RAW.get(int(run_id)) or {}).get(channel) or ())


def count(run_id):
    """手動修過幾處（整條平移另外算，不在裡面）。"""
    return sum(1 for v in (RAW.get(int(run_id)) or {}).values() for o in v if o.get("op") != "shift")


def shift_of(run_id, channel):
    """v2.140.0：這一筆手動平移了多少（量到的單位，SI）；沒有 → 0。"""
    return next((float(o["dy"]) for o in ops_of(run_id, channel) if o.get("op") == "shift"), 0.0)


def set_shift(run_id, channel, dy):
    """整條平移 dy（取代以前的）；0 = 拿掉。"""
    ch = RAW.setdefault(int(run_id), {})
    ops = [o for o in ch.get(channel, []) if o.get("op") != "shift"]
    if dy:
        ops.insert(0, {"op": "shift", "dy": float(dy)})
    if ops:
        ch[channel] = ops
    else:
        ch.pop(channel, None)
        if not ch:
            RAW.pop(int(run_id), None)


def key_of(run_id):
    """快取用：這一筆修過什麼（修法變了，算好的東西就不能再用）。"""
    if PAUSED[0]:
        return ""
    ch = RAW.get(int(run_id))
    return repr(sorted((c, [sorted(o.items()) for o in v]) for c, v in ch.items())) if ch else ""


def apply_curve(x, y, run_id, channel, fitting=False):
    """fitting：給擬合用（v2.142.0）→ 平滑過、直線補的那幾點當成拿掉；拿掉會少一半以上的點（整條都平滑）→ 照舊用。"""
    ops = [o for o in ops_of(run_id, channel) if "i" in o]
    drop = fitting and bool(made_up(ops, y))
    for o in ops:
        y = fix(x, y, o["i"][0], o["i"][1], "cut" if drop and o["op"] in MADE_UP else _how(o), o.get("w", 11))
    return y


MADE_UP = ("smooth", "line")


def made_up(ops, y):
    """平滑、直線補動到的點 → {第幾點}；沒有、使用者說照樣用、或佔一半以上（拿掉就不能擬合了）→ 空的。"""
    if FIT_USES_FIXED[0]:
        return set()
    ok = np.isfinite(np.asarray(y, float))
    got = set()
    for o in ops:
        if "i" in o and o["op"] in MADE_UP:
            got |= {k for k in range(max(0, int(o["i"][0])), min(ok.size - 1, int(o["i"][1])) + 1) if ok[k]}
    return got if len(got) < 0.5 * ok.sum() else set()


def fit_note(items):
    """擬合的文字結果多一行：哪一筆有幾點沒有用（沒有 → 空字串）。"""
    out = []
    for it in items:
        try:
            if not RAW.get(int(it.run_id)) or PAUSED[0]:
                continue
            c = it.ds.curve(it.measured)
            n = len(made_up(ops_of(it.run_id, c.y.name), c.y.values))
        except (AttributeError, KeyError, ValueError, TypeError):
            continue
        if n:
            out.append(f"run {it.run_id} {n} 點")
    return ("擬合沒有用平滑過、直線補的點（" + "、".join(out) + "）：那些不是獨立的量測，用了 ± 誤差會偏小。要照樣用：「⌫ 修 noise」勾「擬合也用」") if out else ""


def apply_map(Z, run_id, channel, fixed=False):
    """fixed：固定電流掃磁場的圖，兩個軸對調過（v2.213.0）；對調之前修的（沒有記 bi）換到現在的位置。"""
    for o in ops_of(run_id, channel):
        if "box" in o:
            box, way = o["box"], o.get("dir", "fast")
            if fixed and not o.get("bi"):
                box, way = [*box[2:], *box[:2]], "slow" if way == "fast" else "fast"
            Z = fix_box(Z, box, _how(o), o.get("w", 11), way)
    return Z


def _put(store, key1, key2, op):
    """加一步；和上一步選的是同一段 → 換掉（試另一種修法時不會疊上去）。"""
    lst = store.setdefault(key1, {}).setdefault(key2, [])
    where = lambda o: (o.get("i"), o.get("box"), o.get("x"))       # noqa: E731
    if lst and lst[-1].get("op") != "shift" and where(lst[-1]) == where(op):
        lst[-1] = op
    else:
        lst.append(op)
    del lst[:-MAX_OPS]


def _new(op):
    """新按的「平滑」記下是留住跳變的那一種（keep = 1）；以前存的沒有這一項 → 照以前的算。"""
    return dict(op, keep=1) if op.get("op") == "smooth" else dict(op)


def _how(o):
    return "keep" if o["op"] == "smooth" and o.get("keep") else o["op"]


def add_raw(run_id, channel, op):
    _put(RAW, int(run_id), str(channel), _new(op))


def add_view(name, key, op):
    _put(VIEW, str(name), str(key), _new(op))


def clear_raw(run_ids):
    n = sum(count(r) for r in run_ids)
    for r in run_ids:
        RAW.pop(int(r), None)
    return n


def clear():
    RAW.clear()
    VIEW.clear()


# ---------------------------------------------------------------- 只修這張圖
def view_index(o, x):
    """這一步現在是線的第幾點到第幾點：點數和那時候一樣 → 直接用；不一樣（改過平滑、換單位…）→ 照 x 的範圍找。"""
    x = np.asarray(x, float)
    if o.get("n") == len(x) and o.get("i"):
        return [tuple(o["i"])]
    lo, hi = sorted(o.get("x") or (np.nan, np.nan))
    with np.errstate(invalid="ignore"):
        idx = np.flatnonzero((x >= lo) & (x <= hi))
    return groups_of(idx, gap=1)


def apply_view(name, key, x_si, y):
    """一條線 → (修過的 y, 修了幾步)。x_si：換成 SI 的 x（單位的前綴變了也對得到）。"""
    ops = [] if PAUSED[0] else (VIEW.get(name) or {}).get(key) or ()
    n = 0
    for o in ops:
        for a, b in view_index(o, x_si):
            y = fix(x_si, y, a, b, _how(o), o.get("w", 11))
            n += 1
    return y, n


def apply_view_map(name, key, Z):
    ops = [] if PAUSED[0] else (VIEW.get(name) or {}).get(key) or ()
    n = 0
    for o in ops:
        if "box" in o and tuple(o.get("shape") or Z.shape) == tuple(Z.shape):
            Z = fix_box(Z, o["box"], _how(o), o.get("w", 11), o.get("dir", "fast"))
            n += 1
    return Z, n


# ---------------------------------------------------------------- 存取
def _clean(o):
    """讀回來的一步：格式不對的不要。"""
    if isinstance(o, dict) and o.get("op") == "shift":
        try:
            dy = float(o.get("dy"))
        except (TypeError, ValueError):
            return None
        return {"op": "shift", "dy": dy} if np.isfinite(dy) and dy else None
    if not isinstance(o, dict) or o.get("op") not in OPS:
        return None
    out = {"op": o["op"]}
    out.update({k: 1 for k in ("keep", "bi") if o.get(k)})
    try:
        for k, n in (("i", 2), ("box", 4), ("shape", 2)):
            if o.get(k) is not None:
                out[k] = [int(v) for v in o[k]]
                if len(out[k]) != n:
                    return None
        if o.get("x") is not None:
            out["x"] = [float(v) for v in o["x"]]
        for k in ("w", "n"):
            if o.get(k) is not None:
                out[k] = int(o[k])
    except (TypeError, ValueError):
        return None
    if o.get("dir") in ("fast", "slow"):
        out["dir"] = o["dir"]
    return out if ("i" in out or "box" in out or "x" in out) else None


def to_store():
    out = {}
    if any(RAW.values()):
        out["raw"] = {str(r): {c: [dict(o) for o in v] for c, v in ch.items() if v} for r, ch in RAW.items() if ch}
    if any(VIEW.values()):
        out["view"] = {a: {k: [dict(o) for o in v] for k, v in ks.items() if v} for a, ks in VIEW.items() if ks}
    return out


def load_store(data):
    """整份換掉（開資料庫、Ctrl+Z、讀回）。"""
    clear()
    data = data if isinstance(data, dict) else {}
    for r, chans in (data.get("raw") or {}).items():
        try:
            rid = int(r)
        except (TypeError, ValueError):
            continue
        for c, ops in (chans or {}).items():
            good = [q for q in (_clean(o) for o in ops or ()) if q]
            if good:
                RAW.setdefault(rid, {})[str(c)] = good
    for a, ks in (data.get("view") or {}).items():
        for k, ops in (ks or {}).items():
            good = [q for q in (_clean(o) for o in ops or ()) if q]
            if good:
                VIEW.setdefault(str(a), {})[str(k)] = good


def describe(o):
    """一步 → 給人看的字。"""
    t = OPS.get(o["op"], o["op"]) + (f"（{o.get('w', 11)} 點）" if o["op"] == "smooth" else "")
    if "i" in o:
        return f"{t} 第 {o['i'][0]}–{o['i'][1]} 點"
    if "box" in o:
        s0, s1, f0, f1 = o["box"]
        return f"{t} 第 {s0}–{s1} 條、每條第 {f0}–{f1} 點"
    return t
