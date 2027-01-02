"""掃描有正有負時，哪一邊有東西看（v2.161.0）。

使用者 2026-12-26：「會只取正電流主要原因是負電流沒有變化，要能判斷實驗的目的」。
實驗在看的是「掃描軸的結構隨慢軸（磁場、閘極）怎麼變」：某一邊每一條掃描都長一樣，那一邊就沒有這次實驗要看的東西。
做法（只看原始資料的 dZ/dF，不受 log、平滑、微分影響）：每個電流取沿慢軸的中位數當「不變的樣子」，
離它超過雜訊 5σ、也超過正常態微分 10 % 的格子算有變；一個電流有 10 % 以上的列在變 = 這個電流會變。比兩邊會變的電流各有多寬。
分不清楚就兩邊都畫：只有一邊明顯在變、另一邊幾乎完全沒有，才只畫一邊。
"""
from __future__ import annotations

import numpy as np

AUTO, BOTH, POS, NEG = "自動（只畫有變化的那邊）", "兩邊都畫", "只畫正的（> 0）", "只畫負的（< 0）"
CHOICES = [AUTO, BOTH, POS, NEG]
RENAMED = {"True": POS, "False": AUTO, "1": POS, "0": AUTO, "true": POS, "false": AUTO}      # 以前是打勾的
FIX = {"side": {}, "sym": {}, "sc": {}, "join": {}, "mean": {}}         # 判斷錯了、使用者自己改的（每個資料庫自己記）：run → "pos"／"neg"／"both"；"same"／"diff"／"none"
VALID = {"side": ("pos", "neg", "both"), "sym": ("same", "diff", "none"), "sc": ("yes", "no"), "join": ("apart",), "mean": ("yes",)}      # sc：有沒有超導轉變（core/ivkind，v2.175.0）；join：分開量的不要接成一張（core/beside，v2.219.0）
MAX_ROWS, MAX_COLS = 240, 160                     # 判斷用不到每一格：大的色圖先抽稀，不會拖慢


def set_fix(what, run_ids, value):
    """記下使用者的更正；value = None：回到自動判斷。"""
    for r in run_ids:
        if value in VALID[what]:
            FIX[what][int(r)] = value
        else:
            FIX[what].pop(int(r), None)


def to_store():
    return {k: {str(r): v for r, v in sorted(d.items())} for k, d in FIX.items() if d}


def load_store(data):
    """整份換掉（開資料庫、Ctrl+Z、讀回）；看不懂的略過。"""
    data = data if isinstance(data, dict) else {}
    for k in FIX:
        FIX[k].clear()
        for r, v in (data.get(k) or {}).items() if isinstance(data.get(k), dict) else ():
            if str(r).lstrip("-").isdigit() and v in VALID[k]:
                FIX[k][int(r)] = v


def _fixed(run_ids, show, got):
    """套上使用者的更正（好幾筆疊在一起：過半都改成同一邊才算，剛加進來的一筆不會讓更正失效）。"""
    ids = [int(r) for r in run_ids if r is not None]
    vals = [FIX["side"].get(r) for r in ids]
    side = next((s for s in VALID["side"] if ids and vals.count(s) > len(ids) / 2), None)
    sym = FIX["sym"].get(ids[0]) if len(ids) == 1 else None
    if side is None and sym is None:
        return show, got
    got = dict(got or dict(pos=0.0, neg=0.0, show="both"), auto=show)
    if side:
        got["fixed"], show = True, side
    if sym:
        got["sym"] = None if sym == "none" else dict(kind=sym, fixed=True)
    return show, got


def _changing(D, scale, sigma):
    """這一邊有幾個電流會隨慢軸變。"""
    dev = np.abs(D - np.nanmedian(D, axis=0))
    with np.errstate(invalid="ignore"):
        hit = dev > max(5 * sigma, 0.1 * scale)
    return int((hit.mean(axis=0) >= 0.1).sum())


def judge(F, Z, is_deriv=False, slow=None, min_rows=8):
    """F、Z = (慢軸, 快軸)；is_deriv：Z 本來就是 dZ/dF（lock-in）；slow：每一列的慢軸（磁場才給，比 B → −B）。→ dict(show="pos"／"neg"／"both", pos=正的有幾成在變, neg=…) 或 None（沒有兩邊、點太少）。"""
    F, Z = np.asarray(F, float), np.asarray(Z, float)
    if F.ndim != 2 or F.shape != Z.shape or F.shape[0] < min_rows or F.shape[1] < 24:
        return None
    r = np.arange(0, F.shape[0], max(1, F.shape[0] // MAX_ROWS))
    c = np.arange(0, F.shape[1], max(1, F.shape[1] // MAX_COLS))
    F, Z = F[np.ix_(r, c)], Z[np.ix_(r, c)]
    f = np.nanmedian(F, axis=0)
    df = np.diff(f)
    if not (np.all(df > 0) or np.all(df < 0)):
        return None                               # 來回掃、不等距亂跳：不判斷
    ok = np.isfinite(Z).all(axis=1)               # 還沒量完的列不算
    if ok.sum() < min_rows:
        return None
    slow = None if slow is None else np.asarray(slow, float)[r][ok]
    out = None
    for k in (1, 2, 4):                           # 雜訊大：隔 2、4 點算一次斜率（雜訊小一半、四分之一），還看不出來就算了
        if k > 1 and len(f) // k < 48:
            break
        if is_deriv:
            n = len(f) // k
            mid, D = (a[..., :n * k].reshape(a.shape[:-1] + (n, k)).mean(axis=-1) for a in (f, Z[ok]))
        else:
            f_, Z_ = f[::k], Z[ok][:, ::k]
            mid, D = 0.5 * (f_[1:] + f_[:-1]), np.diff(Z_, axis=1) / np.diff(f_)
        out, clear = _sides(mid, D, is_deriv, few=ok.sum() < 20)
        if out is None or clear:
            if out and out["show"] == "both" and min(out["pos"], out["neg"]) > 0.05 and ok.sum() >= 8:
                out["sym"] = _symmetry(mid, D, out["_noise"], out["_scale"], slow)
            return out
    return dict(out, show="both", noisy=True)     # 雜訊蓋過變化：不能說「沒有變化」，兩邊都畫


def _sides(mid, D, is_deriv=False, few=False):
    """→ (判斷結果, 雜訊夠不夠小)。"""
    hi, lo = mid.max(), -mid.min()
    P, N = mid > 0, mid < 0
    if min(P.sum(), N.sum()) < 8 or min(hi, lo) < 0.2 * max(hi, lo):
        return None, True
    sig = max(1.4826 * float(np.median(np.abs(np.diff(D[:, s], axis=0)))) / np.sqrt(2) for s in (P, N))
    if few:                                       # 筆數少（1D 的溫度系列）：隔壁兩筆本來就差很多，雜訊改用同一筆隔壁兩點的差
        sig = min(sig, max(1.4826 * float(np.median(np.abs(np.diff(D[:, s], axis=1)))) / np.sqrt(2 if is_deriv else 3) for s in (P, N)))
    scale = max(float(np.median(np.abs(D[:, s]))) for s in (mid > 0.8 * hi, mid < -0.8 * lo) if s.any())
    if not np.isfinite(scale) or scale <= 0:
        return None, True
    D3 = np.median(np.stack([D[:-2], D[1:-1], D[2:]]), axis=0)      # 單獨一條掃描的跳動（Ic 每次不太一樣）不算變化
    p, n = _changing(D3[:, P], scale, sig), _changing(D3[:, N], scale, sig)
    out = dict(pos=p / P.sum(), neg=n / N.sum(), show="both", _noise=sig, _scale=scale)
    big, small, name = (p, n, "pos") if out["pos"] >= out["neg"] else (n, p, "neg")
    if big >= max(5, 0.08 * (P if name == "pos" else N).sum()) and small <= max(1, 0.1 * big):
        out["show"] = name
    return out, 5 * sig < 0.5 * scale


def _symmetry(mid, D, sigma, scale, slow=None):
    """兩邊都有變化時：I > 0 和 I < 0 一不一樣。→ dict(kind, gap=平均每條差幾格, shift=電流要移多少才最像) 或 None。
    kind："same"（差不到一格）、"offset"（差一個固定的量）、"bflip"（B → −B 之後一樣）、"diff"（不一樣）；介於中間不說。"""
    o = np.argsort(mid)
    x, D = mid[o], D[:, o]
    D = np.median(np.stack([D[:-2], D[1:-1], D[2:]]), axis=0)
    step = float(np.median(np.diff(x)))
    top = min(x[-1], -x[0]) - 7 * step
    g = np.arange(0.5 * step, top, step)
    if len(g) < 12 or len(D) < 8:
        return None
    lim = max(5 * sigma, 0.25 * scale)

    def gap(neg_rows, s):                         # 每條掃描有幾格不一樣（邊界差一格 ≈ 1～2 格不一樣）
        a = np.array([np.interp(g + s, x, d) for d in D])
        b = np.array([np.interp(-g + s, x, d) for d in neg_rows])
        n = (np.abs(a - b) > lim).sum(axis=1)
        worst[0] = float(np.percentile(n, 90))    # 只有中間幾條差很多，平均會被稀釋
        return float(n.mean())
    worst = [0.0]
    g0 = gap(D, 0.0)
    w0 = worst[0]
    if g0 <= 1.5 and w0 <= 2:
        return dict(kind="same", gap=g0, step=step)
    trial = [(gap(D, k * step / 4), k * step / 4) for k in range(-24, 25)]
    best, s = min(trial)
    if best <= 2 and best < 0.4 * g0:
        return dict(kind="offset", gap=g0, shift=s, step=step)
    if slow is not None:
        b = slow[1:-1]
        q = np.argsort(b)
        if b.min() < 0 < b.max() and min(-b.min(), b.max()) > 0.7 * max(-b.min(), b.max()):
            flip = np.array([np.interp(-b, b[q], D[q, j]) for j in range(D.shape[1])]).T
            near = np.abs(b) <= min(-b.min(), b.max())
            keep, D = D, D[near]
            g_flip, g_same = gap(flip[near], 0.0), gap(keep[near], 0.0)
            if g_flip <= 2 and g_flip < 0.4 * g_same:
                return dict(kind="bflip", gap=g0, step=step)
    if (best < 2.5 and w0 < 5) or not _steady(x, D, g, scale):
        return None
    return dict(kind="diff", gap=g0, step=step)


def _steady(x, D, g, scale):
    """兩邊的差別是不是隔壁幾條掃描都一致（不是每次 Ic 隨機跳動造成的）。每條的「有效 Ic」= 微分還沒到正常態的寬度。"""
    def width(s):
        return np.array([np.sum(1 - np.clip(np.interp(s * g, x, d) / scale, 0, 1)) for d in D])
    d = width(1) - width(-1)
    if len(d) < 8:
        return False
    smooth = np.convolve(d, np.ones(5) / 5, "valid")
    jump = float(np.std(np.diff(d))) / np.sqrt(2)
    return float(np.sqrt(np.mean(smooth ** 2))) > 3 * jump / np.sqrt(5) + 0.05


def symmetry_sentence(got, fast_sym, slow_sym, scale=1.0, unit="", tail=True):
    """「兩邊對稱／不對稱」那一句。scale、unit：電流的顯示單位。"""
    s = (got or {}).get("sym")
    if not s:
        return ""
    if s.get("fixed"):
        return "兩邊對稱（你設定的）" if s["kind"] == "same" else "兩邊不對稱（你設定的）"
    one = f"{s['step'] / scale:.2g} {unit}".strip()
    if s["kind"] == "same":
        return f"兩邊對稱（差不到一格，{one}）"
    if s["kind"] == "offset":
        return (f"兩邊差一個固定的量，{fast_sym} 移 {abs(s['shift']) / scale:.2g} {unit}".rstrip() +
                f" 就對稱：多半是電流原點偏了；也可能是 Ic+、Ic− 本來就差固定的量")
    if s["kind"] == "bflip":
        return f"兩邊不一樣，但 {slow_sym} → −{slow_sym} 之後就一樣（以 {slow_sym} = 0 為準）" + ("；要量差多少用「切換電流 Ic vs B」" if tail else "")
    return ("兩邊不對稱：二極體效應，或遲滯（只往一個方向掃時，一邊是 switching、另一邊是 retrapping）"
            + ("；要量差多少用「切換電流 Ic vs B」" if tail else ""))


def choose(value, it, m):
    """參數的值（新的選單，或以前的 True／False）＋資料 → ("both"／"pos"／"neg", 判斷結果或 None)。"""
    if isinstance(value, (bool, np.bool_)):
        return ("pos" if value else "both"), None
    value = RENAMED.get(str(value), value)
    if value != AUTO:
        return {POS: "pos", NEG: "neg"}.get(value, "both"), None
    from .measurement import is_field, is_gate, is_lockin_name
    from .ivkind import _raw
    if getattr(it, "steps", None) and getattr(it, "ds", None) is not None:
        try:
            m = _raw(it).map2d()                                   # 用沒處理過的資料判斷：開了 log、微分也不會變
        except (ValueError, KeyError):
            return "both", None
    fast, z = m.fast, m.z
    if is_gate(fast.name, fast.unit) or is_field(fast.name, fast.unit):
        return _fixed([getattr(it, "run_id", None)], "both", None)      # 快軸是閘極、磁場：正負不是「兩個方向的電流」
    try:
        with np.errstate(all="ignore"):
            sv = np.nanmedian(np.asarray(m.slow.values, float), axis=1) if is_field(m.slow.name, m.slow.unit) else None
            got = judge(fast.values, z.values, bool(getattr(z, "d_order", 0)) or is_lockin_name(z.name), slow=sv)
    except (ValueError, IndexError, FloatingPointError):
        got = None
    return _fixed([getattr(it, "run_id", None)], got["show"] if got else "both", got)


def flat_side(it, m):
    """會算 Ic+、Ic− 的功能用：哪一邊不隨慢軸變（"I < 0"…）→ (一句提示, 一鍵按鈕)；線照樣畫（平的可能就是結果）。"""
    show, got = choose(AUTO, it, m)
    from .measurement import plain
    f, s = plain(m.fast.sym), plain(m.slow.sym)
    if not got:
        return "", []
    acts = buttons([it.run_id], show, got, f, draws=False)
    if show != "both":
        mine = "（你設定的）" if got.get("fixed") else ""
        return (f"{f} {'<' if show == 'pos' else '>'} 0 那一邊不隨 {s} 變（平的一條）{mine}：如果那邊是從正常態掃回來的，量到的是 retrapping 電流。"
                "線照樣畫，不需要可以自己關掉"), acts
    from .measurement import si_scale
    p, u = si_scale(m.fast.values, m.fast.unit, name=m.fast.name)
    return symmetry_sentence(got, f, s, p, u, tail=False), acts


def choose_1d(value, items, curves):
    """1D 疊圖（溫度系列）：→ (show, 判斷結果)。至少 6 筆、每一筆正負都有掃到才判斷，其他一律兩邊。"""
    if isinstance(value, (bool, np.bool_)):
        return ("pos" if value else "both"), None
    value = RENAMED.get(str(value), value)
    if value != AUTO:
        return {POS: "pos", NEG: "neg"}.get(value, "both"), None
    from .measurement import is_field, is_gate, is_lockin_name
    from .registry import Item
    c0 = curves[0]
    if len(items) < 6 or is_gate(c0.x.name, c0.x.unit) or is_field(c0.x.name, c0.x.unit):
        return _fixed([it.run_id for it in items], "both", None)
    try:
        raw = [Item(it.ds, "", "", steps=[]).curve() if getattr(it, "steps", None) and getattr(it, "ds", None) is not None else c
               for it, c in zip(items, curves)]
        order = sorted(range(len(items)), key=lambda k: (items[k].T is None, items[k].T or 0, k))
        order = order[::max(1, len(order) // 60)]
        legs = []
        for k in order:
            x, y = np.asarray(raw[k].x.values, float), np.asarray(raw[k].y.values, float)
            ok = np.isfinite(x) & np.isfinite(y)
            x, y = x[ok], y[ok]
            if len(x) < 24:
                return "both", None
            a, b = sorted((int(np.argmin(x)), int(np.argmax(x))))           # 來回掃：只看最長的那一段
            x, y = x[a:b + 1], y[a:b + 1]
            x, i = np.unique(x, return_index=True)
            legs.append((x, y[i]))
        lo, hi = max(x[0] for x, _y in legs), min(x[-1] for x, _y in legs)
        n = int(min(np.sum((x >= lo) & (x <= hi)) for x, _y in legs))
        if not lo < 0 < hi or n < 24:
            return "both", None
        g = np.linspace(lo, hi, min(n, MAX_COLS))
        Z = np.array([np.interp(g, x, y) for x, y in legs])
        with np.errstate(all="ignore"):
            got = judge(np.tile(g, (len(Z), 1)), Z, bool(getattr(raw[0].y, "d_order", 0)) or is_lockin_name(raw[0].y.name), min_rows=6)
    except (ValueError, KeyError, IndexError, FloatingPointError):
        got = None
    return _fixed([it.run_id for it in items], got["show"] if got else "both", got)


def buttons(run_ids, show, got, fast_sym, draws=True):
    """圖上方的一鍵：收掉一邊時「兩邊都畫」（只改這一筆）；自己改過的可以回到自動；其他都在「✎ 判斷錯了」。
    draws=False：這個功能不收圖（只有提示），不放第一顆。"""
    if not got:
        return []
    ids = [int(r) for r in run_ids]

    def put(value):
        def go(app):
            from ..gui import side_ui
            side_ui.change(app, "side", ids, value)
        return go

    def menu(app):
        from ..gui import side_ui
        side_ui.popup(app, ids, fast_sym)
    out = []
    if draws and show != "both" and not got.get("fixed"):
        out.append(("兩邊都畫", put("both")))
    elif got.get("fixed") and got.get("auto") != show:
        out.append(("回到自動判斷", put(None)))
    return out + [("✎ 判斷錯了…", menu)]


def sentence(show, got, fast_sym, slow_sym, scale=1.0, unit=""):
    """文字結果的一行（自動判斷時才有）。"""
    if not got:
        return ""
    if got.get("fixed"):
        name = {"pos": f"只畫 {fast_sym} > 0", "neg": f"只畫 {fast_sym} < 0", "both": "兩邊都畫"}
        sym = symmetry_sentence(got, fast_sym, slow_sym, scale, unit) if show == "both" else ""
        return f"你設定的：{name[show]}" + (f"（自動判斷是{name[got['auto']]}）" if got["auto"] != show else "") + (f"\n{sym}" if sym else "")
    if show == "both":
        if got.get("noisy"):
            return "自動判斷：雜訊太大，看不出哪一邊有變化 → 兩邊都畫"
        if got["pos"] < 0.05 and got["neg"] < 0.05:
            return f"自動判斷：兩邊沿 {slow_sym} 都沒有明顯變化 → 兩邊都畫"
        sym = symmetry_sentence(got, fast_sym, slow_sym, scale, unit)
        return f"自動判斷：{fast_sym} > 0 和 {fast_sym} < 0 沿 {slow_sym} 都有變化 → 兩邊都畫" + (f"\n{sym}" if sym else "")
    on, off, a, b = (">", "<", got["pos"], got["neg"]) if show == "pos" else ("<", ">", got["neg"], got["pos"])
    sp = f" {slow_sym} " if slow_sym.isascii() or "⊥" in slow_sym or "∥" in slow_sym else slow_sym      # 中文（溫度）前後不空格
    return (f"自動判斷：只有 {fast_sym} {on} 0 會隨{sp}變（{a:.0%} 的點會變；{fast_sym} {off} 0 是 {b:.0%}）"
            f"→ 只畫 {fast_sym} {on} 0")
