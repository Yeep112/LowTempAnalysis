"""每個溫度找到的轉折 → 照溫度連成幾條線（v2.207.0，建議 1）。正、負兩邊一起連。

以前一邊一邊連、拿上一個溫度的位置比：越接近 Tc 掉得越快，外圈會掉到內圈上一次的位置，這時候常常只剩一個轉折看得到 → 接成內圈；
名字再用「整條線的平均位置」配對，一邊多看到兩個高溫的點，平均就變小，outer 和 inner 整條對調。編的 400 組：189 組至少接錯一點。

現在：
  每條線正、負合起來當一條（中心位置 × 固定的正負比），照前幾個溫度估下一個溫度應該在哪裡，是一段範圍：對 T² 直線往前接（掉得快）～ 每一步縮一樣多（掉得慢）。
    比範圍還大的幾乎不可能；比範圍小的，接近 Tc 會發生，但是幾條線會一起（DROP：大家一起再多掉多少）
  一個溫度的兩邊一起配：外圈一定在外面、每個轉折最多給一條線；離範圍多遠、正負比變了多少、少了哪一條、多出哪一個，各要付代價，挑總代價最小的
  換一條線也差不多好的 = 看不出是哪一條 → 先不給（後面 step_transitions._ask_neighbours 會拿隔壁溫度幫忙找）
  全部連完，再用上下兩個溫度內插的位置重配兩輪
只用 numpy。"""
from __future__ import annotations

from functools import cmp_to_key, lru_cache

import numpy as np

LOST, SPARE = 2.0, 3.0   # 這個溫度少了一條線、多出一個沒有人要的轉折，各付多少（½χ²）
MARGIN = 1.2             # 換一條線只多付這麼多 = 看不出是哪一條
UP, DOWN = 0.05, 0.08    # 比範圍大、比範圍小（log）多少算一倍誤差
SAME = 0.06              # 正負比（log）一個溫度到下一個溫度大概變多少
DROP = -np.array([0.0, 0.1, 0.2, 0.3, 0.45, 0.6, 0.8, 1.0])      # 幾條線一起再多掉多少
DROPS = 0.3              # 一起多掉這麼多算一倍誤差
CROSS = 6.0              # 負的那邊說這是外圈、正的那邊說同樣大的是內圈
GAP = 2                  # 中間最多缺一個溫度
MOST = 4                 # 一次最多看幾條線


class Line:
    """一條線：at[±1] = {第幾個溫度: |位置|}。"""

    def __init__(self):
        self.at = {-1: {}, 1: {}}

    def seen(self):
        return sorted(set(self.at[-1]) | set(self.at[1]))

    def ratio(self, q):
        """正、負的位置比（log，正 ÷ 負）：離第 q 個溫度最近的三個兩邊都有的溫度的中位數 → (比, 有幾個溫度)。"""
        both = sorted((k for k in set(self.at[-1]) & set(self.at[1]) if k != q), key=lambda k: abs(k - q))[:3]
        return (float(np.median([np.log(self.at[1][k] / self.at[-1][k]) for k in both])), len(both)) if both else (0.0, 0)

    def middle(self, k, s):
        """第 k 個溫度正負合起來的位置（log）：只有一邊的用正負比換算。"""
        return float(np.mean([np.log(self.at[sg][k]) - 0.5 * sg * s for sg in (-1, 1) if k in self.at[sg]]))

    def expect(self, q, x, both_ways=False):
        """第 q 個溫度應該在哪裡（x = 每個溫度的 T²）→ (範圍小的那頭 log, 大的那頭, 再加多少誤差, 能不能一起多掉, 正負比, 正負比有幾個溫度)；沒有根據 → None。"""
        s, n = self.ratio(q)
        have = [k for k in self.seen() if k != q]
        low, high = [k for k in have if k < q], [k for k in have if k > q]
        if both_ways and low and high:
            a, b = low[-1], high[0]
            ya, yb = np.exp(self.middle(a, s)), np.exp(self.middle(b, s))
            w = (x[q] - x[a]) / (x[b] - x[a]) if x[b] > x[a] else 0.5
            mid = float(np.log(ya + (yb - ya) * w))
            return mid, mid, 0.1 * abs(np.log(yb / ya)), False, s, n
        side = low[::-1] if low else high                                    # 往高溫接；最低溫的前面沒有 → 從高溫往回接
        if not side:
            return None
        a = side[0]
        ya = self.middle(a, s)
        b = next((k for k in side[1:] if abs(x[k] - x[a]) > 1e-9 * max(x[a], 1e-12)), None)
        if b is None:
            return ya - (0.3 if low and x[q] > x[a] else 0.0), ya + (0.0 if low else 0.3), 0.1, bool(low), s, n
        yb, u = self.middle(b, s), (x[q] - x[a]) / (x[a] - x[b])             # u = 這一步是上一步（對 T²）的幾倍
        curve = ya + u * (min if low else max)(ya - yb, 0.0)                 # 每一步縮一樣多
        straight = float(np.log(max(np.exp(ya) + u * (np.exp(ya) - np.exp(yb)), 0.3 * np.exp(curve))))      # 對 T² 直線
        return min(straight, curve), max(straight, curve), 0.03 * abs(curve - ya), bool(low), s, n


@lru_cache(maxsize=None)
def _ways(lines, cands):
    """幾條線（由外往內）、幾個候選（由外往內）所有不交叉的配法 → [配法, 線] = 第幾個候選（cands = 沒有）。"""
    if not lines:
        return np.zeros((1, 0), int)
    out = []
    for j in list(range(cands)) + [cands]:
        rest = _ways(lines - 1, cands - j - 1 if j < cands else cands)
        shift = np.where(rest == (cands - j - 1 if j < cands else cands), cands, rest + (j + 1 if j < cands else 0))
        out.append(np.column_stack([np.full(len(rest), j), shift]))
    return np.concatenate(out)


def _costs(line, want, cand, cell, close):
    """一條線在這個溫度（close：和隔壁那條只差幾格，看起來會像一個轉折）→ 代價[一起多掉哪一種, 負的第幾個（最後一個 = 沒有）, 正的第幾個]。"""
    lo, hi, more, drop, s, n = want
    m = DROP if drop else np.zeros(len(DROP))
    one = {}
    for sg in (-1, 1):
        a = np.array([c[0] for c in cand[sg]], float)
        y = np.log(a)[None, :] - 0.5 * sg * s - m[:, None]
        w = cell / np.maximum(a, 1e-300)[None, :]
        cost = 0.5 * np.where(y > hi, (y - hi) ** 2 / ((UP + more) ** 2 + w ** 2), np.where(y < lo, (y - lo) ** 2 / ((DOWN + more) ** 2 + w ** 2), 0.0))
        gone = 0.3 if close or np.exp(hi) < 5 * cell or not line.at[sg] else LOST      # 快到 0 了、和隔壁那條分不開、這一邊從來沒有：看不到很正常
        one[sg] = np.concatenate([cost, np.full((len(m), 1), gone)], axis=1)
    out = one[-1][:, :, None] + one[1][:, None, :]
    if len(cand[-1]) and len(cand[1]):
        am, ap = (np.array([c[0] for c in cand[sg]], float) for sg in (-1, 1))
        d = np.log(ap[None, :] / am[:, None]) - s
        out[:, :-1, :-1] += 0.5 * d ** 2 / ((SAME if n >= 2 else 0.1 if n else 0.15) ** 2 + (cell / am[:, None]) ** 2 + (cell / ap[None, :]) ** 2)
    return out


def _crossed(want, cand, A, B):
    """外圈（一邊看到的）和內圈（另一邊看到的）差不多大：兩邊互相矛盾 → [負的配法, 正的配法] 多付多少。同一邊的本來就排好了。"""
    out = np.zeros((len(A), len(B)))
    at = []
    for i, (_ln, w) in enumerate(want):
        at.append([np.append([np.log(c[0]) - 0.5 * sg * w[4] for c in cand[sg]], np.nan)[W[:, i]] for sg, W in ((-1, A), (1, B))])
    for i in range(len(want)):
        for k in range(i + 1, len(want)):
            apart = 0.3 * (want[i][1][0] + want[i][1][1] - want[k][1][0] - want[k][1][1]) / 2      # 應該差這麼多的三成
            for d in (at[i][0][:, None] - at[k][1][None, :], at[i][1][None, :] - at[k][0][:, None]):
                out += CROSS * (np.nan_to_num(d, nan=np.inf) < apart)
    return out


def _match(lines, q, cand, x, cell, both_ways=False):
    """第 q 個溫度的候選配給 lines → ([(哪一條, ±1, 第幾個候選, 位置)…], {(±1, 第幾個)…} 看不出是哪一條的)。"""
    want = [(ln, w) for ln in lines for w in [ln.expect(q, x, both_ways)] if w]
    if not want or not (cand[-1] or cand[1]):
        return [], set()
    want.sort(key=lambda t: -t[1][1])
    mid = np.exp([0.5 * (w[0] + w[1]) for _ln, w in want])
    firm = np.array([len(ln.seen()) >= 2 for ln, _w in want])
    close = ((np.abs(mid[:, None] - mid[None, :]) < 4 * cell) & (firm[:, None] == firm[None, :])).sum(axis=1) > 1      # 只有一個溫度的（可能是雜訊）不算
    C = np.stack([_costs(ln, w, cand, cell, close[i]) for i, (ln, w) in enumerate(want)], axis=1)      # [多掉, 線, 負, 正]
    A, B = (_ways(len(want), len(cand[sg])) for sg in (-1, 1))
    total = np.zeros((len(DROP), len(A), len(B)))
    for i in range(len(want)):
        total += C[:, i][:, A[:, i][:, None], B[:, i][None, :]]
    spare = [SPARE * (len(cand[sg]) - (W < len(cand[sg])).sum(axis=1)) for sg, W in ((-1, A), (1, B))]
    total += spare[0][None, :, None] + spare[1][None, None, :] + 0.5 * (DROP / DROPS)[:, None, None] ** 2
    total = total.min(axis=0) + _crossed(want, cand, A, B)
    ia, ib = np.unravel_index(int(np.argmin(total)), total.shape)
    best, out, unsure = float(total[ia, ib]), [], set()
    for i, (ln, _w) in enumerate(want):
        for sg, W, w in ((-1, A, ia), (1, B, ib)):
            j = int(W[w, i])
            if j == len(cand[sg]):
                continue
            swap = (np.delete(W, i, axis=1) == j).any(axis=1)                # 這個候選換給別條線的那些配法
            alt = (total[swap] if sg < 0 else total[:, swap]) if swap.any() else np.array([np.inf])
            if float(alt.min()) - best < MARGIN:
                unsure.add((sg, j))
            else:
                out.append((ln, sg, j, float(cand[sg][j][0])))
    return out, unsure


def link(Ts, cands, cell):
    """Ts：由低到高；cands[第幾個溫度] = {-1: [(|位置|, 大小)…], 1: …}；cell：一格電流 → [Line…]，由外往內。"""
    n, x = len(Ts), [float(T) ** 2 for T in Ts]
    cand = [{sg: sorted((c for c in q.get(sg, ()) if c[0] > 0), key=lambda c: -c[0]) for sg in (-1, 1)} for q in cands]
    lines = []
    for q in range(n):
        live = sorted((ln for ln in lines if q - ln.seen()[-1] <= GAP), key=lambda ln: -len(ln.seen()))[:MOST]
        got, unsure = _match(live, q, cand[q], x, cell)
        for ln, sg, _j, a in got:
            ln.at[sg][q] = a
        used = {(sg, j) for _ln, sg, j, _a in got} | unsure
        near = lambda sg, a: any(abs(a - cand[q][s][j][0]) < max(0.03 * a, 1.5 * cell) for s, j in used if s == sg)      # noqa: B023, E731    同一個轉折找到兩次：不要多開一條線
        lines += _new({sg: [c[0] for j, c in enumerate(cand[q][sg]) if (sg, j) not in used and not near(sg, c[0])] for sg in (-1, 1)}, q, cell)
    lines = _join(lines, x, cell)
    for _round in range(2):                                                  # 上下兩個溫度都知道了再配一次
        for q in range(n):
            live = [ln for ln in lines if len([k for k in ln.seen() if k != q]) >= 2 and any(abs(k - q) <= GAP for k in ln.seen() if k != q)]
            live = sorted(live, key=lambda ln: -len(ln.seen()))[:MOST]
            if not live:
                continue
            got, _unsure = _match(live, q, cand[q], x, cell, True)
            mine = {(sg, a) for _ln, sg, _j, a in got}
            for ln in lines:
                for sg in (-1, 1):
                    if any(ln is o for o in live) or (sg, ln.at[sg].get(q)) in mine:
                        ln.at[sg].pop(q, None)
            for ln, sg, _j, a in got:
                ln.at[sg][q] = a
        lines = [ln for ln in lines if ln.seen()]
    return sorted(lines, key=cmp_to_key(lambda a, b: -1 if outside(a, b) > 0 else 1))


def _join(lines, x, cell):
    """斷成兩截的同一條線（中間幾個溫度沒看到、或只有一邊看到）接起來：沒有同一個溫度同一邊的點，而且短的那截都在長的那截應該在的地方。"""
    lines = sorted(lines, key=lambda ln: -len(ln.seen()))
    k = 1
    while k < len(lines):
        b = lines[k]
        for a in lines[:k]:
            if len(a.seen()) < 2 or any(q in a.at[sg] for sg in (-1, 1) for q in b.at[sg]):
                continue
            off = []
            for sg in (-1, 1):
                for q, v in b.at[sg].items():
                    lo, hi, more, _drop, s, _n = a.expect(q, x, True) or (0.0, 0.0, 9.0, False, 0.0, 0)
                    y = np.log(v) - 0.5 * sg * s
                    off.append(max(lo - y, y - hi, 0.0) / (UP + more + cell / v))
            if off and np.median(off) < 1.5 and max(off) < 3.0:
                for sg in (-1, 1):
                    a.at[sg].update(b.at[sg])
                del lines[k]
                k = 0
                break
        k += 1
    return lines


def _new(left, q, cell):
    """沒有人要的轉折 → 新的線。兩邊一樣多：最外面的和最外面的一條、依序往裡面（正負差五成的樣品，負的外圈會剛好和正的內圈一樣大，不能挑大小最接近的）；
    不一樣多：由外往內、大小差最少的配法。差到兩倍半以上的不是同一條。"""
    neg, pos = (sorted(left[sg], reverse=True) for sg in (-1, 1))
    few, many = (neg, pos) if len(neg) <= len(pos) else (pos, neg)
    pairs = []
    if few:
        ways = _ways(len(few), len(many))
        cost = [sum(abs(np.log(few[i] / many[j])) if j < len(many) else 0.9 for i, j in enumerate(w)) for w in ways]
        best = ways[int(np.argmin(cost))] if len(few) < len(many) else np.arange(len(few))
        pairs = [(i, int(j)) for i, j in enumerate(best) if j < len(many) and abs(np.log(few[i] / many[j])) < 0.9 + cell / many[j]]
    out, used = [], ({i for i, _j in pairs}, {j for _i, j in pairs})
    for i, j in pairs:
        ln = Line()
        ln.at[-1 if few is neg else 1][q], ln.at[1 if few is neg else -1][q] = few[i], many[j]
        out.append(ln)
    for side, group, mine in ((-1 if few is neg else 1, few, used[0]), (1 if few is neg else -1, many, used[1])):
        for k, a in enumerate(group):
            if k not in mine:
                ln = Line()
                ln.at[side][q] = a
                out.append(ln)
    return out


def outside(a, b):
    """a 這條線在 b 的外面多少（log；同一邊、兩條都有的溫度的中位數；沒有共同的溫度就比平均）。"""
    d = [np.log(a.at[sg][k] / b.at[sg][k]) for sg in (-1, 1) for k in set(a.at[sg]) & set(b.at[sg])]
    d = d or [a.middle(k, 0.0) - b.middle(k, 0.0) for k in set(a.seen()) & set(b.seen())]
    return float(np.median(d)) if d else float(np.mean([a.middle(k, 0.0) for k in a.seen()]) - np.mean([b.middle(k, 0.0) for k in b.seen()]))


def together(pairs, singles, most):
    """已經配好的 pairs = [{±1: {第幾個溫度: |位置|}}…]，再加上只有一邊的 singles = [(±1, {第幾個溫度: |位置|})…]：兩邊大小差不多的（兩成半以內）配成同一條 → [{±1: …}…]，由外往內，最多 most 條
    （超過的：不管差多少，照順序把只有負的和只有正的湊成一條）。每一份 dict 原封不動放回去，呼叫的人認得出來是哪一條。"""
    out = [dict(p) for p in pairs]

    def gap(a, b):
        k = set(a) & set(b)
        return float(np.median([abs(np.log(a[q] / b[q])) for q in k])) if k else abs(float(np.log(np.mean(list(a.values())) / np.mean(list(b.values()))))) + 0.1
    for sg, at in singles:
        d = [(gap(at, p[-sg]), i) for i, p in enumerate(out) if sg not in p]
        if d and min(d)[0] < 0.25:
            out[min(d)[1]][sg] = at
        else:
            out.append({sg: at})
    as_line = lambda p: _filled(p)                                           # noqa: E731
    while len(out) > most:
        neg, pos = ([p for p in out if list(p) == [sg]] for sg in (-1, 1))
        if not neg or not pos:
            out.remove(min(out, key=lambda p: len(set(p.get(-1, ())) | set(p.get(1, ())))))
            continue
        a, b = min(((a, b) for a in neg for b in pos), key=lambda t: gap(t[0][-1], t[1][1]))
        out.remove(b)
        a[1] = b[1]
    return sorted(out, key=cmp_to_key(lambda a, b: -1 if outside(as_line(a), as_line(b)) > 0 else 1))


def _filled(p):
    ln = Line()
    for sg, at in p.items():
        ln.at[sg] = dict(at)
    return ln
