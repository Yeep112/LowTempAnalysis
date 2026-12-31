"""拼圖：疊到的時候一鍵挪開（v2.199.0，使用者 2026-12-29）。

按了才做，復原得回來。順序：格子和格子分開（搬得最少的那個方向；整張寬固定，往下可以變高）→ 放在別格裡面的小圖在那一格裡找空的地方，
找不到就縮小一點 → 自己加的字移到旁邊空的地方。故意疊在一起、沒有蓋到線或字的（色圖上的小圖、緊貼共用 X 軸的）不動。
全部用公分、左上角是原點；沒有 Tk。
"""
from __future__ import annotations

import copy

import numpy as np

from . import papermarks as PM

GAP = 0.15                                                     # 分開之後中間留多少（cm）
LESS = (1.0, 0.85, 0.72, 0.6)                                  # 裡面的小圖放不下：縮小到幾成再找


def _over(a, b, gap=0.0):
    return a[0] < b[0] + b[2] + gap - 1e-6 and b[0] < a[0] + a[2] + gap - 1e-6 and a[1] < b[1] + b[3] + gap - 1e-6 and b[1] < a[1] + a[3] + gap - 1e-6


def apart(outer, width, pairs, gap=GAP):
    """連字一起的外圍 [左, 上, 寬, 高]、整張多寬、哪幾對要分開 → (每一格搬多少 [(dx, dy)…], 每一格的寬要少多少 […])。
    照由上而下、由左而右的順序：前面的不動，後面的移到最近的空位（貼著別格的左、右、上、下）。原本就疊著、不在 pairs 裡的不管。"""
    n = len(outer)
    now = [list(o) for o in outer]
    thin = [max(o[2] - width, 0.0) for o in now]                             # 比整張還寬：只能變窄
    for o, t in zip(now, thin):
        o[2] -= t
        o[0], o[1] = min(max(o[0], 0.0), max(width - o[2], 0.0)), max(o[1], 0.0)
    was = {(i, j) for i in range(n) for j in range(n) if i != j and _over(outer[i], outer[j])}
    must = {tuple(q) for q in pairs} | {(b, a) for a, b in pairs}
    order, done = sorted(range(n), key=lambda i: (round(outer[i][1], 1), outer[i][0])), []
    for i in order:
        x, y, w, h = now[i]
        space = {j: gap if (i, j) in must else 0.0 for j in done if (i, j) in must or (i, j) not in was}      # 要和誰分開、留多少
        clear = lambda a, b: all(not _over([a, b, w, h], now[j], s) for j, s in space.items())      # noqa: E731, B023
        if not clear(x, y):
            space = {j: gap if (i, j) in must else 0.0 for j in done}        # 要搬家：新的地方誰都不能疊到
            xs = {x, 0.0, width - w} | {now[j][0] + now[j][2] + s for j, s in space.items()} | {now[j][0] - w - s for j, s in space.items()}
            ys = {y, 0.0} | {now[j][1] + now[j][3] + s for j, s in space.items()} | {now[j][1] - h - s for j, s in space.items()}
            at = [(abs(a - x) + abs(b - y), b, a) for a in xs for b in ys if -1e-6 <= a <= width - w + 1e-6 and b >= -1e-6 and clear(a, b)]
            _d, y, x = min(at)                                               # 最下面一定放得下，所以一定有
            now[i][0], now[i][1] = max(x, 0.0), max(y, 0.0)
        done.append(i)
    return [(a[0] - b[0], a[1] - b[1]) for a, b in zip(now, outer)], thin


def near(busy, size, at, room, step=0.1):
    """busy = 哪些地方有東西（真假，一格 step cm）；size = 要放的東西多大；at = 現在的左上角；room = 只能在這裡面 [左, 上, 寬, 高]
    → 離現在最近、整塊都空的左上角；沒有 → None。"""
    w, h = (max(int(np.ceil(v / step)), 1) for v in size)
    x0, y0 = int(np.ceil(room[0] / step - 1e-6)), int(np.ceil(room[1] / step - 1e-6))
    x1, y1 = int(np.floor((room[0] + room[2]) / step + 1e-6)) - w, int(np.floor((room[1] + room[3]) / step + 1e-6)) - h
    x0, y0, x1, y1 = max(x0, 0), max(y0, 0), min(x1, busy.shape[1] - w), min(y1, busy.shape[0] - h)
    if x1 < x0 or y1 < y0:
        return None
    s = np.pad(np.cumsum(np.cumsum(busy.astype(np.int64), axis=0), axis=1), ((1, 0), (1, 0)))      # 每一塊裡有幾格有東西：四個角加減就知道
    Y, X = np.mgrid[y0:y1 + 1, x0:x1 + 1]
    free = s[Y + h, X + w] - s[Y, X + w] - s[Y + h, X] + s[Y, X] == 0
    if not free.any():
        return None
    d = np.where(free, np.hypot(X * step - at[0], Y * step - at[1]), np.inf)
    j = np.unravel_index(int(np.argmin(d)), d.shape)
    return float(X[j] * step), float(Y[j] * step)


def _busy(S, ks, step=0.1, frame=True):
    """第 ks 格畫的東西落在整張的哪裡（真假，一格 step cm）。frame=False：框線不算（裡面的小圖可以貼著框）。"""
    W, H = S.size_cm()
    out = np.zeros((int(np.ceil(H / step)) + 2, int(np.ceil(W / step)) + 2), bool)
    for k in ks:
        on, _solid, edge = S._inks(k)
        y, x = np.nonzero(on if frame else on & ~edge)
        cx, cy = S.corner(k, S.LOOK)
        gx, gy = ((x + cx) / S.LOOK * 2.54 / step).astype(int), ((y + cy) / S.LOOK * 2.54 / step).astype(int)
        ok = (gx >= 0) & (gy >= 0) & (gx < out.shape[1]) & (gy < out.shape[0])
        out[gy[ok], gx[ok]] = True
    return out


def hosts(S):
    """放在別格框裡面的小圖 → {第幾格: 放在第幾格裡}。"""
    out = {}
    for z, i in enumerate(S.order):
        x, y, w, h = S.frames[i]
        for j in reversed(S.order[:z]):
            a, b, c, d = S.frames[j]
            inside = max(min(x + w, a + c) - max(x, a), 0.0) * max(min(y + h, b + d) - max(y, b), 0.0)
            if inside >= 0.85 * w * h and w * h < 0.7 * c * d:
                out[i] = j
                break
    return out


def untangle(S, sheet):
    """S 排好的樣子 → 挪開之後的設定（sheet 不動）。每一步都重新畫過再看還有沒有疊到。"""
    sheet = copy.deepcopy(sheet)
    S.apply(sheet)
    free = sheet["mode"] == "free"
    if free and any(c[0] in ("out", "over") for c in S.clashes()):
        for _turn in range(3):                                               # 搬開之後可能換別的疊到：再看一次
            inner = hosts(S)
            root = lambda k: root(inner[k]) if k in inner else k      # noqa: E731, B023
            main = [k for k in range(len(sheet["cells"])) if k not in inner]
            now = S.clashes()
            pairs = [(main.index(a), main.index(b)) for kind, a, b in now if kind == "over" and a not in inner and b not in inner]
            if not pairs and not any(c[0] == "out" for c in now):
                break
            move, thin = apart([S.outer[k] for k in main], sheet["w"], pairs)
            for k, c in enumerate(sheet["cells"]):
                (dx, dy), t = move[main.index(root(k))], thin[main.index(root(k))]
                c["box"] = [round(float(c["box"][0] + dx), 3), round(float(c["box"][1] + dy), 3), round(max(c["box"][2] - (t if k in main else 0.0), 0.8), 3), c["box"][3]]
            S.apply(sheet)
        inner = hosts(S)
        for i in sorted(inner, key=S.order.index):
            if not any(kind == "over" and i in (a, b) for kind, a, b in S.clashes()):
                continue
            j, c = inner[i], sheet["cells"][i]
            home, was = S.frames[j], list(c["box"])
            for k in LESS:
                c["box"] = [was[0], was[1], round(was[2] * k, 3), round(was[3] * k, 3)]
                S.apply(sheet)
                o = S.outer[i]
                at = near(_busy(S, [q for q in range(len(S.kids)) if q != i and (q == j or inner.get(q) == j)], frame=False), (o[2] + 0.1, o[3] + 0.1), (o[0], o[1]),
                          (home[0] + 0.08, home[1] + 0.08, home[2] - 0.16, home[3] - 0.16))
                if at is not None:
                    c["box"][0], c["box"][1] = round(float(c["box"][0] + at[0] + 0.05 - o[0]), 3), round(float(c["box"][1] + at[1] + 0.05 - o[1]), 3)
                    break
            else:
                c["box"] = was                                               # 怎麼縮都放不下：留在原地，讓他自己決定
            S.apply(sheet)
    words = [m for m in sheet["marks"] if ("mark", m["id"]) in {c[:2] for c in S.clashes()}]
    if words:
        busy = _busy(S, range(len(S.kids)))
        for m in words:
            x, y, w, h = S.mark_boxes[m["id"]]
            others = busy.copy()
            for q in sheet["marks"]:
                if q is not m:
                    a, b, c, d = (int(v / 0.1) for v in S.mark_boxes[q["id"]])
                    others[max(b, 0):b + d + 1, max(a, 0):a + c + 1] = True
            W, H = S.size_cm()
            at = near(others, (w + 0.1, h + 0.1), (x - 0.05, y - 0.05), (max(x - 2.5, 0.0), max(y - 2.5, 0.0), min(w + 5.0, W), min(h + 5.0, H)))
            if at is not None:
                pts = [(X + at[0] + 0.05 - x, Y + at[1] + 0.05 - y) for X, Y in PM.points(m, S.spots)]
                PM.put(m, pts, S.spots, [sheet["cells"][k]["id"] for k in S.order])
        S.apply(sheet)
    return sheet
