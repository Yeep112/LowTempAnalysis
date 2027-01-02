"""同樣條件重掃的幾張，描線平均成一條（v2.196.0，使用者 2026-12-29「好啊 1-4」）。

不對稱常常和「每次切換本來就會差一點」一樣大：重掃幾張平均，隨機的部分照張數的平方根變小。平均錯會多出假的東西，所以：
  · 只平均同一種電流、同一個溫度和閘極、磁場往同一邊掃、範圍和格子差不多的；中間重新降溫過的不平均；
  · 先比對：整條差太多、整條移了、跳點對不上 → 不平均（兩次走的是不同的狀態），寫為什麼；
  · ± 不是直接除以平方根：同一個磁場、幾張之間真的差多少，用量到的算。隨機的部分、整條一起差的部分（溫度、接觸飄）會變小；
    每一張都一樣的部分（電流一格太粗、慢慢抬起來的轉變往回推）平均幾張都不會變小，照舊算進去；
  · 整條一起差的部分只有幾張可以估：張數少的時候照 t 分布放大（兩張 1.84 倍、三張 1.32 倍）。
"""
from __future__ import annotations

import re

import numpy as np

from . import _jumps as J
from . import _merge as MG
from . import _pooled as PO
from . import _reading as RE

COVER, GRID = 0.9, 1.35        # 範圍重疊幾成以上、格子差幾倍以內才算同樣的掃描
T68 = {1: 1.84, 2: 1.32, 3: 1.20, 4: 1.14, 5: 1.11}      # 幾個自由度的 t 分布：蓋住 68 % 要放大幾倍
ENOUGH = 8                     # 兩張都描得到的磁場要幾個以上才平均
WHY = {"描不到": "描不到線", "差太多": "整條差太多，兩次的狀態不一樣", "移了": "整條線左右移了，兩次的磁場零點不一樣（剩磁）", "跳點": "跳的地方對不上，兩次走的狀態不一樣；平均會把跳點抹平",
       "中間重新降溫過": "中間重新降溫過，卡住的磁通不一樣",
       "正負不同": "正、負電流移的不一樣多：不是磁鐵的零點變了，是正負的不對稱變了，對齊會把它藏起來"}
ALIGN = ("只差在磁鐵的剩磁（整條左右移）的重掃：先移到和最早那一張疊在一起，再平均。零磁場的位置照最早那一張。正、負電流移的要一樣多才做；"
         "不一樣多代表是正負的不對稱變了，照舊不平均。移了多少寫在文字結果")


TIP = ("同一種電流、同一個溫度、往同一邊掃、範圍一樣的幾張，平均成一條，± 會變小（隨機的部分照張數的平方根）。先比對：整條差太多、整條移了、跳點對不上、中間重新降溫過的不平均，寫在文字結果。細線 = 原本的每一張；點平均的那一點 = 刪掉離其他幾張最遠的那一張的那一點。這個設定 JDE、描線、多筆 Ic(B) 三頁共用")


def offer(again):
    """選了重掃的、還沒平均 → 一行字說可以平均。"""
    return "同樣條件重掃的：" + "；".join(f"{'I⁺' if g[0]['side'] > 0 else 'I⁻'} run {'、'.join(str(q['run']) for q in g)}" for g in again[:6]) + "。現在各算各的；要平均成一條（± 變小）：圖上方「把重掃的平均起來」"


def differ(Ba, a, Bb, b):
    """I⁺(Ba)、|I⁻|(Bb) → 在 Ba 上的 |I⁻|（磁場不一樣才內插；描不到的旁邊不硬接）。"""
    ok = np.isfinite(b)
    if ok.sum() < 2:
        return np.full(len(Ba), np.nan)
    o = np.argsort(Bb, kind="stable")
    Bb, b, ok = np.asarray(Bb)[o], np.asarray(b)[o], ok[o]
    here = np.interp(Ba, Bb[ok], b[ok], left=np.nan, right=np.nan)
    hole = np.interp(Ba, Bb, ok.astype(float), left=0.0, right=0.0) < 0.999
    return np.where(hole, np.nan, here)


def same_scan(a, b):
    """磁場範圍、格子差不多（不是只補掃中間一小段的），電流也往同一邊掃（切換和退回不能平均在一起，v2.207.0）。"""
    if a.get("out") != b.get("out"):
        return False
    (lo, hi), (x, y) = ((float(np.min(q["B"])), float(np.max(q["B"]))) for q in (a, b))
    g, h = MG.grid(a["B"]), MG.grid(b["B"])
    return bool(min(hi, y) - max(lo, x) >= COVER * max(hi - lo, y - x) > 0 and max(g, h) <= GRID * min(g, h))


def groups(parts, same, up):
    """同樣條件重掃的 → [[part, …], …]（兩張以上的才列；照 run 編號，每一批的第一張是最早的）。"""
    sets = []
    for q in sorted(parts, key=lambda q: q["run"]):
        g = next((g for g in sets if g[0]["side"] == q["side"] and g[0]["run"] != q["run"] and up(g[0]) is not None and up(g[0]) == up(q) and same(g[0], q) and same_scan(g[0], q)), None)
        g.append(q) if g is not None else sets.append([q])
    return [g for g in sets if len(g) > 1]


def alike(a, b, line, shift):
    """b 和 a 走的是不是同一個狀態 → ""（可以平均）或 WHY 的哪一個。shift(a, b) → (整條移多少, 誤差, …) 或 None。"""
    y, z = line(a), differ(a["B"], None, b["B"], line(b))
    ok = np.isfinite(z - y)
    d = (z - y)[ok][np.argsort(a["B"][ok], kind="stable")]
    if len(d) < ENOUGH:
        return "描不到"
    step = float(max(np.median(np.diff(a["g"])), np.median(np.diff(b["g"]))))
    lo, hi = max(a["B"].min(), b["B"].min()), min(a["B"].max(), b["B"].max())
    cell = max(MG.grid(a["B"]), MG.grid(b["B"]))
    moved = shift(a, b)
    if moved is not None and abs(moved[0]) > max(3.0 * moved[1], 1.5 * cell):      # 先看有沒有移：移了也會「差太多」，但原因不一樣
        return "移了"
    whole, _jump, luck = MG.steady(d)
    if whole > max(MG.CLOSE * float(np.nanmax(y)), 1.5 * step, luck):
        return "差太多"
    ja, jb = J.find(a["B"], y, step), J.find(b["B"], line(b), step)
    if ja or jb:
        r = J.again(ja, jb, lo, hi, cell, None)
        both, gap = [w for two in r["pairs"] for w in two], z - y

        def stays(x, size):
            """兩張在這個跳點的左邊、右邊都還是一樣高 = 其實兩張都跳了，只是有一張的大小剛好不到認得出來的門檻（v2.211.0：以前同一個狀態重掃，十對有三對說對不上、不給平均）。"""
            k = np.isfinite(gap) & (np.abs(a["B"] - x) <= 4.5 * cell)
            return all(len(w) >= 2 and abs(np.median(w)) <= 0.4 * abs(size) for w in (gap[k & (a["B"] < x)], gap[k & (a["B"] > x)]))
        if any(lo <= w[0] <= hi and w not in both and not stays(*w[:2]) for w in ja + jb):
            return "跳點"
    return ""


def finer_shift(a, b, line, x):
    """粗略的移動 x → 用整條線的斜率再配一次（線斜的地方差多少 ÷ 斜率）→ (移多少, 誤差)。粗略的是照磁場一格找的，誤差會寫得太大。
    同時讓整條高低差一點（溫度、接觸飄），才不會被當成移動。"""
    y0, cell = line(a), max(MG.grid(a["B"]), MG.grid(b["B"]))
    ok = np.isfinite(y0)
    y = np.interp(np.arange(len(y0)), np.flatnonzero(ok), y0[ok])
    y = np.convolve(np.pad(y, 2, mode="edge"), np.ones(5) / 5, mode="valid")
    with np.errstate(divide="ignore", invalid="ignore"):
        s = np.gradient(y, a["B"])
    at, err = x, cell
    for _turn in range(4):
        d = differ(a["B"], None, b["B"] - at, line(b)) - y0
        k = np.isfinite(d) & np.isfinite(s)
        if k.sum() < 12:
            return x, cell
        rough = max(1.4826 * float(np.median(np.abs(d[k] - np.median(d[k])))), 0.3 * float(np.median(np.diff(a["g"]))))
        k &= np.abs(d - np.median(d[k])) <= 4 * rough                        # 跳點附近差很多：不要拖著整條移
        w, u = d[k] - d[k].mean(), s[k] - s[k].mean()
        if not np.sum(u * u) > 0:
            return x, cell
        move = -float(np.sum(u * w) / np.sum(u * u))
        at += move
        err = max(float(np.std(w)), 0.3 * float(np.median(np.diff(a["g"])))) / float(np.sqrt(np.sum(u * u)))
        if abs(move) < 0.01 * cell:
            break
    return (at, err) if abs(at - x) <= 1.5 * cell else (x, cell)


def slip(first, q, parts, line, same, up, shift):
    """q 比同一批最早那張移了多少（資料的單位）→ (移多少, 誤差, 對過另一種電流了嗎, 不能對齊的原因 或 "")。
    磁鐵的零點變了，正、負電流一定移得一樣多；移得不一樣多是不對稱變了。兩邊都有就用兩邊的（照誤差加權）。"""
    me = shift(first, q)
    if me is None:
        return 0.0, 0.0, False, "移了"
    cell = max(MG.grid(first["B"]), MG.grid(q["B"]))
    me = finer_shift(first, q, line, float(me[0]))
    other = sorted((w for w in parts if w["side"] == -q["side"] and up(w) == up(q) and same(first, w)), key=lambda w: w["run"])
    if len(other) > 1:
        two = min(other[1:], key=lambda w: abs(w["run"] - q["run"]))
        him = shift(other[0], two) if same_scan(other[0], two) and abs(two["run"] - q["run"]) <= max(3, abs(other[0]["run"] - first["run"])) else None
        if him is not None:
            him = finer_shift(other[0], two, line, float(him[0]))
            apart_ = abs(me[0] - him[0])
            if apart_ > max(4.0 * float(np.hypot(me[1], him[1])), 1.0 * cell):
                return 0.0, 0.0, True, "正負不同"
            w = np.array([me[1] ** -2, him[1] ** -2])
            return float((w * (me[0], him[0])).sum() / w.sum()), max(float(w.sum() ** -0.5), 0.5 * apart_), True, ""
    return float(me[0]), float(me[1]), False, ""


def aligned(q, x, err, both):
    """整張的磁場移 x：zero = 儀器的讀值還要加多少（跳點比較、CSV 用讀值）；slip = 移多少的誤差。"""
    return dict(q, B=q["B"] - x, zero=q.get("zero", 0.0) + x, slip=err, slid=(q["run"], x, err, both))


def members(q):
    """這條線是由哪幾張原本的描線來的（平均過的、接了補掃的拆開；都沒有 → 自己）。"""
    if "coarse" in q:
        return members(q["coarse"]) + members(q["fine"])
    return list(q["each"]) if "each" in q else [q]


def runs_in(q):
    return sorted({int(m["run"]) for m in members(q)})


def average(qs, reading):
    """同樣條件的幾張 → 一份新的：描線平均在第一張的磁場上；more_、sure_ = 校正還要加多少、± 多少（T.reading 直接用）。
    reading(q, 描法) → (校正, ±)。each = 原本的每一張；spread = 隨機差、整條差、± 剩幾成（寫在文字結果）。"""
    a, K = qs[0], len(qs)
    out = dict(a, runs=[q["run"] for q in qs], each=list(qs), off_v=[], off_d=[], moved_v=[], moved_d=[], fill=np.zeros(len(a["B"]), bool))
    said, far = {}, {}
    rows = [np.arange(len(a["B"])) if q is a else np.abs(a["B"][:, None] - q["B"][None, :]).argmin(axis=1) for q in qs]
    for kind in ("v", "d"):
        on = lambda q, x: x if q is a else np.interp(a["B"], *(np.asarray(w)[np.argsort(q["B"], kind="stable")] for w in (q["B"], x)))      # noqa: E731, B023
        got = [reading(q, kind) for q in qs]
        Y = np.array([q[kind] if q is a else differ(a["B"], None, q["B"], q[kind]) for q in qs], float)
        have, all_ = np.isfinite(Y).sum(axis=0), np.isfinite(Y).all(axis=0)
        with np.errstate(invalid="ignore"):                                  # 圖上點平均的那一點 = 刪掉離其他幾張最遠的那一張的那一點
            away = np.abs(Y - np.nanmedian(np.where(have > 0, Y, 0.0), axis=0)) if K > 2 else np.array([J.off_line(y_) for y_ in Y])      # 只有兩張：看不出誰錯，比誰離自己旁邊的點遠
            odd = np.where(np.isfinite(Y), np.nan_to_num(away), -1.0).argmax(axis=0)
        far[kind] = (np.array([MG.origin(q)[r] for q, r in zip(qs, rows)])[odd, np.arange(len(a["B"]))], *(np.array([np.asarray(q.get(name, np.zeros(len(q["B"]), bool)))[r] for q, r in zip(qs, rows)])[odd, np.arange(len(a["B"]))] for name in ("row", "swap")))
        more, single = (np.mean([on(q, w[k]) for q, w in zip(qs, got)], axis=0) for k in (0, 1))
        if all_.sum() < ENOUGH:                                                   # 這種描法幾乎描不到：沒有東西可以平均，用第一張的
            out["raw_" + kind], out["more_" + kind], out["sure_" + kind] = np.full(len(a["B"]), np.nan), *got[0]
            continue
        off = np.median(Y[:, all_] - Y[:, all_].mean(axis=0), axis=1)        # 每一張整條高（低）多少：溫度、接觸飄
        off = off - off.mean()
        with np.errstate(invalid="ignore"):
            y = np.where(have > 0, np.nansum(Y - off[:, None], axis=0) / np.maximum(have, 1), np.nan)
        r = Y - off[:, None] - y
        step = float(np.median(np.diff(a["g"])))
        cap = 4.0 * max(step, 1.4826 * float(np.median(np.abs(r[:, all_]))))      # 少數幾個磁場差很多（描錯、剛好在跳點上）：不要讓它決定整條的
        rand = float(np.sqrt(np.mean(np.clip(r[:, all_], -cap, cap) ** 2) * K / (K - 1)))
        whole = float(np.std(off, ddof=1))
        n = np.maximum(have, 1)
        stay = np.maximum(single ** 2 - rand ** 2, 0.0)                      # 每一張都一樣的誤差：平均不會變小
        err = np.sqrt(stay + rand ** 2 / n + (T68.get(K - 1, 1.05) * whole) ** 2 / n)
        near = np.sqrt(np.nanmean(np.where(have > 1, r, np.nan) ** 2, axis=0) * K / (K - 1)) if (have > 1).any() else np.zeros(len(y))
        near = np.nan_to_num(near)
        near = np.median(np.lib.stride_tricks.sliding_window_view(np.pad(near, 2, mode="edge"), 5), axis=1)      # 連續幾個磁場都差很多：那一段照那裡真的差多少算
        err = np.where(near > 2.5 * max(rand, 0.3 * step), np.maximum(err, near / np.sqrt(n)), err)
        loose = float(np.sqrt(sum(q.get("slip", 0.0) ** 2 for q in qs)))
        if loose > 0:                                                        # 對齊過的：移多少本來就有誤差，線斜的地方要算進去
            fill = np.interp(np.arange(len(y)), np.flatnonzero(np.isfinite(y)), y[np.isfinite(y)])
            fill = np.convolve(np.pad(fill, 2, mode="edge"), np.ones(5) / 5, mode="valid")
            with np.errstate(divide="ignore", invalid="ignore"):
                err = np.hypot(err, np.nan_to_num(np.abs(np.gradient(fill, a["B"])), posinf=0.0) * loose / n)
        out["offs_" + kind], out["share_" + kind] = off, T68.get(K - 1, 1.05) * whole / np.sqrt(K)
        out[kind], out["raw_" + kind], out["more_" + kind], out["sure_" + kind] = y, np.full(len(y), np.nan), more, err
        ok = np.isfinite(y)
        said[kind] = dict(n=K, rand=rand, whole=whole, was=float(np.median(single[ok])), now=float(np.median(err[ok])), stay=float(np.median(np.sqrt(stay[ok]))), step=step)
    out["mid"], out["err"] = out["more_v"], out["sure_v"]
    out["spread"], out["far"] = said, far
    out["slid"] = [q["slid"] for q in qs if "slid" in q]
    main = said.get("v") or said.get("d")
    out["shrink"] = min(1.0, main["now"] / main["was"]) if main and main["was"] > 0 else 1.0
    return out


def fits(first, q, parts, line, same, up, shift, align):
    """q 能不能和同一批最早那張平均 → (要平均的那一份, "") 或 (q, 為什麼不行)。align：只是整條移了的先對齊。"""
    why = alike(first, q, line, shift)
    if why == "差太多" or align and why in ("移了", ""):
        x, err, both, no = slip(first, q, parts, line, same, up, shift)
        if no or not why and abs(x) < max(4.0 * err, 0.3 * MG.grid(first["B"])):      # 本來就對得上、移得很少：不動它
            return q, why if why == "差太多" else why and no
        c = aligned(q, x, err, both)
        no = alike(first, c, line, lambda a, b: shift(dict(a, zero=0.0), dict(b, zero=0.0)))
        if no:
            return q, why if why == "差太多" else why and no
        return (c, "") if align else (q, "移了")                             # 只移兩三格、線又陡：看起來像差太多，其實對齊就疊得起來
    return q, why


def _turns(a, b):
    """兩份描線是不是同一次掃、輪流量的（core/onescan）。"""
    from ..core import onescan as OS
    i, j = (getattr(q.get("it"), "info", None) for q in (a, b))
    return i is not None and j is not None and OS.together(i, j)


def paired(a, b):
    """平均過的正、負兩條，是不是每一趟都輪流量的（每個磁場 +I、−I 接著掃；v2.225.0）：一起飄的溫度兩邊一樣大，相減就抵消了。"""
    p, q = a.get("each") or [], b.get("each") or []
    return bool(p) and len(p) == len(q) and "offs_v" in a and "offs_v" in b and all(_turns(x, y) for x, y in zip(p, q))


def odd_error(a, b, kind, ep, en):
    """I⁺ + I⁻ 的 ±（A）。平常就是兩邊的 ± 合起來；每一趟都輪流量的，整條一起差的那一部分兩邊抵消，只算「差得不一樣多」的（v2.225.0）。"""
    if not paired(a, b) or "offs_" + kind not in a or "offs_" + kind not in b:
        return np.hypot(ep, en)
    k = len(a["each"])
    left = float(np.std(np.asarray(a["offs_" + kind]) - np.asarray(b["offs_" + kind]), ddof=1)) * T68.get(k - 1, 1.05) / np.sqrt(k)
    return np.sqrt(np.maximum(ep ** 2 - a["share_" + kind] ** 2, 0.0) + np.maximum(en ** 2 - b["share_" + kind] ** 2, 0.0) + left ** 2)


def together(parts, line, same, up, apart, shift, reading, align=False, trace=None, one=None):
    """parts 裡同樣條件重掃的平均起來 → (新的 parts, [(平均的那一份, [(沒有平均的那一張, 為什麼)…])…])。沒有可以平均的 → 原本的 parts。
    align（v2.199.0）：只是整條移了的，對齊之後再平均。
    one(a, b)（v2.225.0，使用者 2027-01-01「軟體要能分析這種平均後的數據」）：兩張是不是同一次量測的兩趟。是的話整條差很多（溫度還在飄）也平均，差多少寫出來、算進 ± 裡。
    trace（v2.213.0）：很小的先跳那一步，電壓先平均再找（`_pooled.lift`）；兩張只差在那一步一張看得到、一張看不到的，也算同一個狀態。"""
    lift = (lambda use: PO.lift(use, trace)) if trace is not None else None
    log, gone, new, drift = [], set(), {}, []
    for g in groups(parts, same, up):
        use, bad = [g[0]], []
        for q in g[1:]:
            turns = _turns(g[0], q)                                          # 同一次掃、每個磁場輪流量的：一定是同一個狀態，不用比對（v2.224.0）；差很多的那幾個磁場算進 ± 裡
            c, why = (q, "太少" if len(g[0]["B"]) < ENOUGH else "" if alike(g[0], q, line, shift) != "描不到" else "描不到") if turns else \
                (q, "中間重新降溫過") if apart(g[0]["run"], q["run"]) else fits(g[0], q, parts, line, same, up, shift, align)
            if why in ("差太多", "跳點") and lift is not None and not alike(g[0], c, PO.main_line, shift) and PO.only_hidden(g[0], c, lambda a, b: alike(a, b, line, shift)):
                a_, b_ = lift([g[0], c])
                why = why if a_ is g[0] or alike(a_, b_, line, shift) else ""
            if why in ("差太多", "跳點") and one is not None and one(g[0], q):      # 同一次量測的下一趟：照樣平均，差多少寫出來
                y_, z_ = line(g[0]), differ(g[0]["B"], None, q["B"], line(q))
                drift.append((id(g[0]), q["run"], float(np.nanmedian(z_ / np.where(y_ > 0, y_, np.nan)) - 1)))
                c, why = q, ""
            if why:
                bad.append((q, why))
            else:
                use.append(c)
                gone.add(id(q))
        if len(use) > 1:
            new[id(g[0])] = average(lift(use) if lift is not None else use, reading)
            new[id(g[0])]["drift"] = [(r, x) for k, r, x in drift if k == id(g[0])]
        log.append((new.get(id(g[0]), g[0]), bad))
    if not new:
        return parts, log
    out = [new.get(id(q), q) for q in parts if id(q) not in gone]
    for q in out:                                                            # 之後可能要和補掃的接起來：每一份都帶著自己的校正和 ±
        for kind in ("v", "d"):
            if "sure_" + kind not in q:
                q["more_" + kind], q["sure_" + kind] = reading(q, kind)
    return out, log


def washed(qs, kind):
    """每一張的起伏疊不疊得起來（v2.225.0）：起伏比雜訊大很多、位置卻對不上 → True，平均會把起伏抹掉（磁通每次停的地方不一樣，峰就左右錯開）。"""
    a, out = qs[0], []
    for q in qs:
        y = q[kind] if q is a else differ(a["B"], None, q["B"], q[kind])
        ok = np.isfinite(y)
        if ok.sum() < max(20, 0.8 * len(y)):
            return False
        o = np.argsort(a["B"], kind="stable")
        B, y = a["B"][o], np.interp(a["B"][o], a["B"][o][ok[o]], y[o][ok[o]])
        noise = RE.scatter(y)
        y = np.convolve(np.pad(y, 2, mode="edge"), np.ones(5) / 5, mode="valid")
        x = (B - B.mean()) / max(np.ptp(B), 1e-30)
        y = y - np.polyval(np.polyfit(x, y, 2), x)                           # 整條的高低、圓頂不算，只看起伏
        if not np.std(y) > 2.0 * noise / np.sqrt(5) or not np.std(y) > 0.3 * float(np.median(np.diff(a["g"]))):
            return False
        out.append(y)
    return bool(min(np.corrcoef(p, q)[0, 1] for i, p in enumerate(out) for q in out[i + 1:]) < 0.4)


def who(q):
    """「60」「60+64」：平均了哪幾筆。"""
    return "+".join(str(r) for r in q.get("runs", [q.get("run", 0)]))


def parts_of(q, kind, reading):
    """這一條的誤差拆成（每一張都一樣的部分, 一張裡隨機的部分, 平均了幾張）（A）：再掃幾張會變多小，用這個算。"""
    s = (q.get("coarse", q).get("spread") or {}).get(kind)
    if s:
        return s["stay"], s["rand"], s["n"]
    more, err = reading(q, kind)
    y = np.asarray(q[kind], float) + more
    rand = RE.scatter(y)
    ok = np.isfinite(y)
    err = float(np.median(err[ok])) if ok.any() else np.nan
    return float(np.sqrt(max(err ** 2 - rand ** 2, 0.0))), rand, 1


def after(pair, kinds, reading, extra):
    """正、負各再掃 extra 張、平均起來，單點看得出多大的不對稱（兩倍誤差，A）。"""
    e2 = 0.0
    for q, kind in zip(pair, kinds):
        stay, rand, n = parts_of(q, kind, reading)
        e2 += stay ** 2 + rand ** 2 / (n + extra) * (1.25 if n + extra > 1 else 1.0)      # 平均的時候還要算整條飄多少，張數少會再大一點（編的線：變異數大約 1.25 倍）
    return 2.0 * float(np.sqrt(e2))


def how_many(text):
    """文字結果（`words` 寫的那幾行）→ 真的平均了的那幾條各是幾張平均的（圖說草稿用）；沒有平均 → []。"""
    return [t.count("+") + 1 for t in re.findall(r"run (\d+(?:\+\d+)+) 平均：", str(text or ""))]


def slid_words(slid, first, ss, bu):
    """對齊過的那幾張各移了多少 → 幾行字。slid = [(run, 移多少, 誤差, 對過另一種電流了嗎)…]。"""
    say = lambda x: f"{x / ss:.3g}".replace("-", "−")      # noqa: E731
    return [f"  run {r} 的磁場先移 {say(-x)} ± {say(e)} {bu} 和 run {first} 對齊（零磁場照 run {first}）"
            + ("；正、負電流移的一樣多" if both else "；只有一種電流，看不出是磁鐵的零點變了還是正負的不對稱變了") for r, x, e, both in slid]


def moved_only(log):
    """因為整條移了才沒有平均的 → 可以給「對齊再平均」的按鈕。"""
    return any(why == "移了" for _q, bad in log for _b, why in bad)


def align_now(app):
    """一鍵：整條移了的先對齊再平均。"""
    app.set_params({"jde_avg": True, "jde_align": True})
    app.status("整條移了的先對齊再平均：各移了多少、哪幾張還是不能平均，寫在文字結果", "ok")


def words(log, line_kind, cur, ss=1.0, bu="", other=None):
    """平均了哪幾張、± 變成多少；沒有平均的為什麼 → 一批一行（cur：電流 → 文字；ss、bu：磁場的單位）。
    other：{(電流方向, run): 怎麼找的}——JDE 頁換成另一種 Ic 的，± 是另外算的，描線那一份不能寫（v2.227.0）。"""
    out = []
    for q, bad in log:
        side = "I⁺" if q["side"] > 0 else "I⁻"
        s = (q.get("spread") or {}).get(line_kind) or next(iter((q.get("spread") or {}).values()), None)
        how = (other or {}).get((q["side"], who(q)))
        if how:
            out.append(f"{side} run {who(q)} 平均：{how}")
        elif s:
            big = "；大部分是每一張都一樣的誤差（電流一格的大小），再多掃幾張也不會變小，要把電流格子改細" if s["stay"] > 1.5 * s["rand"] / np.sqrt(s["n"]) else ""
            out.append(f"{side} run {who(q)} 平均：每個磁場的 ± 從 {cur(s['was'])} 變成 {cur(s['now'])}（同一個磁場、幾張之間隨機差 {cur(s['rand'])}，整條一起差 {cur(s['whole'])}）{big}")
        found = max((int(np.sum(m["pooled"])) for m in q.get("each", []) if "pooled" in m), default=0)
        if found and not how:                                                # 很小的先跳那一步（`_pooled.py`，v2.213.0）
            out.append(f"  先跳的那一小步單獨一張看不到：有 {found} 個磁場是 {len(q['each'])} 張的電壓先平均才找到的（主要那一跳照舊各自找再平均）")
        out += [f"⚠ {side} run {r} 整條比 run {q['runs'][0]} {'大' if x > 0 else '小'} {100 * abs(x):.1f} %（溫度可能還沒穩）：是同一次量測，照樣平均，這個差算進 Ic、ΔI 的 ±" for r, x in q.get("drift") or []]
        if "runs" in q and washed(q["each"], line_kind if np.isfinite(q["each"][0][line_kind]).any() else "v"):
            out.append(f"⚠ {side} 每一張起伏的位置對不上（run {who(q)}）：平均會把起伏抹掉，不能拿平均的看週期。可能是磁通每次停的地方不一樣；先一張一張疊著看")
        out += slid_words(q.get("slid") or [], q["runs"][0], ss, bu) if "runs" in q else []
        out += [f"⚠ {side} run {b['run']} 沒有和 run {q['run']} 平均：{WHY[why]}" for b, why in bad if why != "太少"]
    if any(why == "太少" for _q, bad in log for _b, why in bad):
        out.append(f"才量了 {len(log[0][0]['B'])} 個磁場，先不平均；{ENOUGH} 個以上就會平均成一條")
    return out
