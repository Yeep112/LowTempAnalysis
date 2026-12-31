"""拼圖「自由擺」的幾何：吸附、對齊、等距、撐滿寬（v2.197.0，使用者 2026-12-29「這個的自由度需要比較高」）。

全部用公分、左上角是原點；一個框 = [左, 上, 寬, 高]。這個檔不碰 Tk、不碰 matplotlib。
框 = 座標軸的框（照片就是照片本身），不是連刻度數字一起的外圍：論文裡要對齊的是框，字變大、數字變寬都不會讓它跑掉。
"""
from __future__ import annotations

LEAST = 0.8                                                    # 框最小多大（cm）
HOW = ("left", "center", "right", "top", "middle", "bottom", "width", "height", "spread_x", "spread_y")


def lines(box, axis):
    """一個框在這個方向上可以對齊的三條線：[(位置, 種類)]。種類一樣的才互相吸（邊對邊、中間對中間）。"""
    a, n = box[axis], box[axis + 2]
    return [(a, "edge"), (a + n, "edge"), (a + n / 2, "mid")]


def snap(mine, theirs, tol):
    """mine、theirs = [(位置, 種類)] → (要移多少, [吸到哪幾條線])；太遠 → (0, [])。"""
    best = None
    for v, kind in mine:
        for t, k in theirs:
            if k == kind and abs(t - v) <= tol and (best is None or abs(t - v) < abs(best) - 1e-9):
                best = t - v
    if best is None:
        return 0.0, []
    return best, sorted({t for t, k in theirs for v, kind in mine if k == kind and abs(v + best - t) < 1e-6})


def resized(box, side, dx, dy, ratio=None):
    """拉「side」那個角（邊）：side 是 n s e w 的組合。ratio = 高 ÷ 寬固定（照片、按住 Shift）。對面那一邊不動。"""
    x0, y0, x1, y1 = box[0], box[1], box[0] + box[2], box[1] + box[3]
    x0 += dx if "w" in side else 0.0
    x1 += dx if "e" in side else 0.0
    y0 += dy if "n" in side else 0.0
    y1 += dy if "s" in side else 0.0
    if x1 - x0 < LEAST:
        x0, x1 = (x1 - LEAST, x1) if "w" in side else (x0, x0 + LEAST)
    if y1 - y0 < LEAST:
        y0, y1 = (y1 - LEAST, y1) if "n" in side else (y0, y0 + LEAST)
    if ratio:
        w, h = x1 - x0, y1 - y0
        if side in ("n", "s"):
            w = h / ratio
        elif side in ("e", "w"):
            h = w * ratio
        elif h > w * ratio:                                      # 拉角：跟著拉得比較多的那一邊
            w = h / ratio
        else:
            h = w * ratio
        w, h = max(w, LEAST, LEAST / ratio), max(h, LEAST, LEAST * ratio)
        x0, y0 = x1 - w if "w" in side else x0, y1 - h if "n" in side else y0
        x1, y1 = x0 + w, y0 + h
    return [x0, y0, x1 - x0, y1 - y0]


def align(boxes, how):
    """好幾個框：第一個不動，其他的照它（等距：頭尾不動，中間的分開一樣遠）。回傳新的框；how 不對、不夠多 → 原本的。"""
    out = [list(b) for b in boxes]
    if len(out) < 2 or how not in HOW:
        return out
    x, y, w, h = out[0]
    if how.startswith("spread"):
        k = 0 if how == "spread_x" else 1
        order = sorted(range(len(out)), key=lambda i: out[i][k] + out[i][k + 2] / 2)
        if len(order) < 3:
            return out
        a, b = out[order[0]], out[order[-1]]
        room = b[k] - (a[k] + a[k + 2]) - sum(out[i][k + 2] for i in order[1:-1])
        at = a[k] + a[k + 2]
        for i in order[1:-1]:
            at += room / (len(order) - 1)
            out[i][k] = at
            at += out[i][k + 2]
        return out
    for b in out[1:]:
        if how == "left":
            b[0] = x
        elif how == "center":
            b[0] = x + w / 2 - b[2] / 2
        elif how == "right":
            b[0] = x + w - b[2]
        elif how == "top":
            b[1] = y
        elif how == "middle":
            b[1] = y + h / 2 - b[3] / 2
        elif how == "bottom":
            b[1] = y + h - b[3]
        elif how == "width":
            b[2] = w
        else:
            b[3] = h
    return out


def fill(boxes, outer, width):
    """整組一起放大（縮小）到剛好撐滿整張寬：框和間隔用同一個倍率，字的大小不變。outer = 連字一起的外圍。"""
    if not boxes:
        return []
    k0 = min(range(len(boxes)), key=lambda i: outer[i][0])
    k1 = max(range(len(boxes)), key=lambda i: outer[i][0] + outer[i][2])
    left, right = boxes[k0][0] - outer[k0][0], outer[k1][0] + outer[k1][2] - boxes[k1][0] - boxes[k1][2]      # 兩邊的字佔多寬（不跟著放大）
    a, b = boxes[k0][0], boxes[k1][0] + boxes[k1][2]
    if b - a < 1e-6 or width - left - right < LEAST:
        return [list(q) for q in boxes]
    s = (width - left - right) / (b - a)
    top = min(q[1] for q in boxes)
    return [[left + (q[0] - a) * s, top + (q[1] - top) * s, q[2] * s, q[3] * s] for q in boxes]


def spot(taken, width, size, left=1.4, gap=0.6):
    """新的一格放哪裡：最下面那一排的右邊還放得下就放右邊，不然換下一排。taken = [(框, 外圍)]。"""
    if not taken:
        return [left, 0.5, *size]
    low = max(o[1] + o[3] for _b, o in taken)
    row = [(b, o) for b, o in taken if o[1] + o[3] > low - 0.35 * o[3]]
    x = max(o[0] + o[2] for _b, o in row) + left
    y = row[0][0][1]
    if x + size[0] + 0.3 <= width and all(x - left >= o[0] + o[2] - 1e-6 or y >= o[1] + o[3] or y + size[1] <= o[1] for _b, o in taken):
        return [x, y, *size]
    return [left, low + gap, *size]
