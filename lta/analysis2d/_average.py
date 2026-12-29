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
from . import _reading as RE

COVER, GRID = 0.9, 1.35        # 範圍重疊幾成以上、格子差幾倍以內才算同樣的掃描
T68 = {1: 1.84, 2: 1.32, 3: 1.20, 4: 1.14, 5: 1.11}      # 幾個自由度的 t 分布：蓋住 68 % 要放大幾倍
WHY = {"描不到": "描不到線", "差太多": "整條差太多，兩次的狀態不一樣", "移了": "整條線左右移了，兩次的磁場零點不一樣（剩磁）", "跳點": "跳的地方對不上，兩次走的狀態不一樣；平均會把跳點抹平",
       "中間重新降溫過": "中間重新降溫過，卡住的磁通不一樣"}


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
    """磁場範圍、格子差不多（不是只補掃中間一小段的）。"""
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
    if len(d) < 8:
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
        if sum(r["n"]) > 2 * len(r["pairs"]):
            return "跳點"
    return ""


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
        far[kind] = (np.array([q["run"] for q in qs])[odd], np.array([np.asarray(q["row"])[r] for q, r in zip(qs, rows)])[odd, np.arange(len(a["B"]))])
        more, single = (np.mean([on(q, w[k]) for q, w in zip(qs, got)], axis=0) for k in (0, 1))
        if all_.sum() < 8:                                                   # 這種描法幾乎描不到：沒有東西可以平均，用第一張的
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
        out[kind], out["raw_" + kind], out["more_" + kind], out["sure_" + kind] = y, np.full(len(y), np.nan), more, err
        ok = np.isfinite(y)
        said[kind] = dict(n=K, rand=rand, whole=whole, was=float(np.median(single[ok])), now=float(np.median(err[ok])), stay=float(np.median(np.sqrt(stay[ok]))), step=step)
    out["mid"], out["err"] = out["more_v"], out["sure_v"]
    out["spread"], out["far"] = said, far
    main = said.get("v") or said.get("d")
    out["shrink"] = min(1.0, main["now"] / main["was"]) if main and main["was"] > 0 else 1.0
    return out


def together(parts, line, same, up, apart, shift, reading):
    """parts 裡同樣條件重掃的平均起來 → (新的 parts, [(平均的那一份, [(沒有平均的那一張, 為什麼)…])…])。沒有可以平均的 → 原本的 parts。"""
    log, gone, new = [], set(), {}
    for g in groups(parts, same, up):
        use, bad = [g[0]], []
        for q in g[1:]:
            why = "中間重新降溫過" if apart(g[0]["run"], q["run"]) else alike(g[0], q, line, shift)
            bad.append((q, why)) if why else use.append(q)
        if len(use) > 1:
            new[id(g[0])] = average(use, reading)
            gone |= {id(q) for q in use[1:]}
        log.append((new.get(id(g[0]), g[0]), bad))
    if not new:
        return parts, log
    out = [new.get(id(q), q) for q in parts if id(q) not in gone]
    for q in out:                                                            # 之後可能要和補掃的接起來：每一份都帶著自己的校正和 ±
        for kind in ("v", "d"):
            if "sure_" + kind not in q:
                q["more_" + kind], q["sure_" + kind] = reading(q, kind)
    return out, log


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


def words(log, line_kind, cur):
    """平均了哪幾張、± 變成多少；沒有平均的為什麼 → 一批一行（cur：電流 → 文字）。"""
    out = []
    for q, bad in log:
        side = "I⁺" if q["side"] > 0 else "I⁻"
        s = (q.get("spread") or {}).get(line_kind) or next(iter((q.get("spread") or {}).values()), None)
        if s:
            big = "；大部分是每一張都一樣的誤差（電流一格的大小），再多掃幾張也不會變小，要把電流格子改細" if s["stay"] > 1.5 * s["rand"] / np.sqrt(s["n"]) else ""
            out.append(f"{side} run {who(q)} 平均：每個磁場的 ± 從 {cur(s['was'])} 變成 {cur(s['now'])}（同一個磁場、幾張之間隨機差 {cur(s['rand'])}，整條一起差 {cur(s['whole'])}）{big}")
        out += [f"⚠ {side} run {b['run']} 沒有和 run {q['run']} 平均：{WHY[why]}" for b, why in bad]
    return out
