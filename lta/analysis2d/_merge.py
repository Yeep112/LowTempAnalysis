"""補掃中間一小段（格子比較細）的那一張，接進原本那一張的描線（v2.190.0，使用者 2026-12-28）。

零磁場附近 Ic 變最快，格子粗的時候跳點看不到；只補掃中間一小段最省時間。接的風險是兩次走的狀態不一樣（磁滯、溫度飄、重新降溫），接縫會多出一個假的跳點，所以：
  · 只接同一種電流、同一個溫度和閘極、磁場往同一邊掃的，而且中間沒有重新降溫；
  · 重疊的地方先比：整段差多少、兩個接縫差多少，超過就不接，寫出差多少；
  · 跳點各自在自己的格子上找，再合起來：接縫不會被當成跳點。
"""
from __future__ import annotations

import numpy as np

from . import _jumps as J, _reading as RE

NARROW, FINER = 0.7, 0.75      # 範圍要比原本的窄、格子要比原本的細，才算補掃
CLOSE, SEAM = 0.03, 0.04       # 重疊的地方差到最大 Ic 的幾成以內才接；接縫兩邊


def scans(q):
    """這條線用到哪幾筆 → [(那一筆, 已經被換掉的那一段磁場；沒有 = None)…]：寫「電流沒掃到 Ic」、畫三角形的時候要看接上去之後的（v2.225.0）。"""
    return [(q["coarse"]["it"], q["part"]), (q["fine"]["it"], None)] if "fine" in q else [(q["it"], None)]


def filled(parts):
    """{(run, 哪一邊): (從, 到)}：原本那一筆的哪一段換成補掃的了（core/limits.reach_words 用）。"""
    return {(int(r), q["side"]): q["part"] for q in parts if "fine" in q for r in (q["coarse"].get("runs") or [q["coarse"]["run"]])}


def origin(q):
    """這條線每一點是哪一筆量的（接了補掃、分成好幾筆量接起來的 → 原本那一筆；v2.219.0）。"""
    return np.asarray(q["run_at"]) if "run_at" in q else np.full(len(q["B"]), q["run"])


def grid(B):
    return float(np.median(np.abs(np.diff(np.sort(B))))) if len(B) > 1 else np.inf


def cell(pair):
    """正、負兩張找跳點用的一格有多大（接了補掃的看補掃的；一張細一張粗 = 粗的）。"""
    return max(grid(q.get("fine", q)["B"]) for q in pair)


def finer(a, b):
    """b 是不是 a 的補掃：範圍在 a 裡面、比較窄、格子比較細。a、b = 磁場陣列。"""
    (lo, hi), (x, y) = (np.min(a), np.max(a)), (np.min(b), np.max(b))
    g = grid(a)
    return bool(len(b) >= 2 * J.SIDE + 2 and lo - g <= x and y <= hi + g and y - x <= NARROW * (hi - lo) and grid(b) <= FINER * g)


def higher(a, b):
    """b 是不是補 a 沒掃到 Ic 的那一段（v2.225.0，使用者 2027-01-01「我晚點補掃這個溫度」）：電流掃得比較大、範圍在 a 裡面，a 空著的磁場有一半以上在它裡面。
    格子粗一點沒關係（到兩倍半）：那裡本來什麼都沒有。"""
    lost = np.asarray(a.get("beyond", []), bool)
    if not lost.any() or len(b["B"]) < 2 * J.SIDE + 2 or not b["g"][-1] > 1.03 * a["g"][-1]:
        return False
    g, (lo, hi), at = grid(a["B"]), (np.min(b["B"]), np.max(b["B"])), a["B"][lost] if len(lost) == len(a["B"]) else np.zeros(0)
    return bool(len(at) and np.min(a["B"]) - g <= lo and hi <= np.max(a["B"]) + g and np.mean((at >= lo) & (at <= hi)) >= 0.5 and grid(b["B"]) <= 2.5 * g)


def steady(d, wide=9):
    """兩條線的差 d（照磁場順序）→ (整條一起差多少（典型值）, 點和點之間隨機跳多少, 隨機跳動最多會讓前面那個數字看起來多大)。
    每次切換的電流本來就會差一點，要平均的正是這個：先把旁邊幾點平均掉再看，不然隨機跳得大的（最需要平均的）反而被當成「兩次狀態不一樣」（v2.198.0）。"""
    w = max(1, min(int(wide), len(d) // 3))
    s = RE.scatter(d)
    mid = float(np.median(d))
    d = np.clip(d, mid - 4 * s, mid + 4 * s) if s > 0 else d                 # 單獨一、兩點描錯：不要拖著旁邊一起差
    flat = np.convolve(d, np.ones(w) / w, mode="valid") if w > 1 else d
    return float(np.median(np.abs(flat))), s, 1.5 * s / np.sqrt(w)


def fits(a, b, line, step):
    """重疊的地方對不對得上 → (可以接嗎, 整段差的中位數, 接縫差多少)（A）。line(q) → 每個磁場的 Ic。"""
    y, z = line(a), line(b)
    ok = np.isfinite(z)
    inside = (a["B"] >= b["B"].min()) & (a["B"] <= b["B"].max()) & np.isfinite(y)
    if ok.sum() < 2 * J.SIDE + 2 or inside.sum() < 4:
        return False, np.nan, np.nan
    x = a["B"][inside]
    d = np.interp(x, b["B"][ok], z[ok]) - y[inside]
    top = float(np.nanmax(y))
    k = min(3, len(d) // 2)
    (whole, jump, luck), seam = steady(d[np.argsort(x, kind="stable")]), max(abs(float(np.median(d[:k]))), abs(float(np.median(d[-k:]))))
    return bool(whole <= max(CLOSE * top, 1.5 * step, luck) and seam <= max(SEAM * top, 2.0 * step, 3.0 * jump / np.sqrt(k))), whole, seam


def join(a, b):
    """a 中間那一段換成 b 的點 → 一份新的（描線、原始的描線、移過／排除的點都帶著；每一點記著是哪一筆 run 的第幾條）。"""
    lo, hi = float(b["B"].min()), float(b["B"].max())
    keep = np.flatnonzero((a["B"] < lo) | (a["B"] > hi))
    src = [(a, keep), (b, np.arange(len(b["B"])))]
    B = np.concatenate([q["B"][k] for q, k in src])
    o = np.argsort(B, kind="stable")
    out = dict(a, B=B[o], coarse=a, fine=b, part=(lo, hi), run_at=np.concatenate([np.full(len(k), "+".join(map(str, q["runs"]))) if "runs" in q else origin(q)[k] for q, k in src])[o], row=np.concatenate([np.asarray(q["row"])[k] for q, k in src])[o])
    for name in ("v", "d", "raw_v", "raw_d", "mid", "err", "fill", "more_v", "more_d", "sure_v", "sure_d"):
        if name in a and name in b:
            out[name] = np.concatenate([np.asarray(q[name], float)[k] for q, k in src])[o]
    for name in ("two", "swap", "other_v", "other_d", "beyond", "dead"):      # 兩種 Ic（v2.205.0）；沒掃到 Ic、沒有超導的磁場（v2.216.0）
        if name in a and name in b:
            out[name] = np.concatenate([np.asarray(q[name])[k] for q, k in src])[o]
    if "far" in a or "far" in b:                                             # 平均過的：點一下要刪哪一張的哪一點，接起來之後還是對的（v2.196.0）
        each = lambda q, kind: q["far"][kind] if "far" in q else (origin(q), np.asarray(q["row"]), np.asarray(q.get("swap", np.zeros(len(q["B"]), bool))))      # noqa: E731
        out["far"] = {kind: tuple(np.concatenate([np.asarray(each(q, kind)[j])[k] for q, k in src])[o] for j in (0, 1, 2)) for kind in ("v", "d")}
    for name in ("off_v", "off_d", "moved_v", "moved_d"):
        flag = np.concatenate([np.isin(k, np.asarray(list(q[name]), int)) for q, k in src])[o]
        out[name] = [int(i) for i in np.flatnonzero(flag)]
    return out


def jumps(q, line, step):
    """接起來的那一條的跳點：細的那一段用細格子找，其他用原本的格子找，靠近接縫的不重複算。沒有接過的 → 照舊。"""
    if "fine" not in q:
        return J.find(q["B"], line(q), step)
    a, b = q["coarse"], q["fine"]
    edge = J.SIDE * grid(b["B"])
    lo, hi = q["part"][0] + edge, q["part"][1] - edge                        # 最邊上幾點看不出來：那裡還是用粗的
    small = J.find(b["B"], line(b), step)
    out = [w for w in J.find(a["B"], line(a), step) if not lo <= w[0] <= hi and not any(abs(w[0] - s[0]) <= 1.5 * grid(a["B"]) and w[1] * s[1] > 0 for s in small)]
    return sorted(out + small)


def together(parts, line, same, up, apart=None, loose=None):
    """parts 裡的補掃接到原本那一張 → (新的 parts, [(粗, 細, 接了嗎, 整段差, 接縫差, 為什麼不接)…])。
    same(a, b)：同一個溫度、閘極；up(q)：往上掃 True／往下掃 False；apart(run, run)：中間重新降溫過。一張只接最近的一張補掃。
    loose(q)：不理「不隨磁場變的橫線」重描一次——補掃的範圍窄，圓頂頂端 Ic 幾乎不變，會被當成橫線拿掉；原本那張（範圍寬）看得出來不是，和它對得上才用（v2.196.0）。"""
    log, gone, out = [], set(), []
    for a in parts:
        near = [b for b in parts if b is not a and id(b) not in gone and b["side"] == a["side"] and b.get("out") == a.get("out") and same(a, b) and up(a) == up(b) and (finer(a["B"], b["B"]) or higher(a, b))]
        if not near:
            continue
        b = min(near, key=lambda q: abs(q["run"] - a["run"]))
        gone.add(id(b))
        step = float(max(np.median(np.diff(a["g"])), np.median(np.diff(b["g"]))))
        ok, whole, seam = fits(a, b, line, step)
        if loose is not None and np.isfinite(line(b)).mean() < 0.9:
            c = loose(b)
            got = fits(a, c, line, step) if c is not None and np.isfinite(line(c)).sum() > np.isfinite(line(b)).sum() else (False,)
            if got[0]:
                b, (ok, whole, seam) = c, got
        why = "" if ok else "描不到" if not np.isfinite(whole) else "差太多"
        if ok and apart is not None and apart(a["run"], b["run"]):
            ok, why = False, "中間重新降溫過"
        log.append((a, b, ok, whole, seam, why))
    joined = {id(a): join(a, b) for a, b, ok, *_ in log if ok}
    for q in parts:
        if id(q) not in gone:
            out.append(joined.get(id(q), q))
    return out, log
