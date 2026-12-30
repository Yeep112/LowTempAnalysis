"""每一張 2D 磁場圖：整張圖往左、往右偏了多少（v2.185.0）。

使用者 2026-12-28：「在動大場的時候一定會有左右偏移的問題……在每一次掃 2D 磁場的時候在說明列都增加一個直接找 IC 最大點或是找對稱點決定每次掃場的時候整張圖
偏移多少……要大範圍的掃場才看的出來，小範圍的掃場 ±1 mT 是看不出來的。」

只看一種電流的 Ic 最大點不能當中心：電流自己的磁場會把 I⁺、I⁻ 的最大值推到兩邊，離真正的零磁場可以有好幾 mT。
所以照看得到的資料，從準到不準：
  self  同一張有正、負電流            → 正負反過來疊得最合的中心
  pair  同條件、電流往另一邊掃的那一張  → 一樣（兩張各自的偏移不同時，得到的是兩張的平均）
  ref   只有一種電流，但同溫度以前量過一對 → 整條線比那一對裡同一種電流的那張移了多少 ＋ 那一對的中心
  loose 有另一種電流的，但磁場範圍不一樣  → 正負反過來疊；掃的範圍不同，磁滯可能不同
  peak  都沒有                       → 只說 Ic 最大在哪裡（不是偏移）
  small 掃的範圍裡看不到線轉彎          → 不給數字
比的都是整條描出來的線（ic_trace：認得出不隨磁場變的 bulk、不怕突然跳一下的幾個磁場），不是單獨一個最大點。"""
from __future__ import annotations

import numpy as np

from ..core import measurement as M
from . import ic_trace as T
from ._common import near_T

GOOD = ("self", "pair", "ref", "loose")          # 有偏移的數字
TURN = 0.10                                      # 線要在範圍裡轉彎（最大或最小），兩邊都差最大值的一成以上
FAR = 60                                         # 往前、往後找幾筆


def wanted(info):
    """要不要算：2D、慢軸是磁場、知道電流怎麼掃。"""
    return bool(info.is_2d and info.condition == "field" and T._scan(info) is not None)


def lines_of(it):
    """一張圖 → {1: (B, Ic, 一個電流點), -1: …}（磁場由小到大；描不到的 = NaN）；不是超導的樣品、描不到 → {}。"""
    from ..core.ivkind import verdict
    v = verdict(it)
    if v and v["sc"] == "no":
        return {}
    m, out = it.map2d(), {}
    if not M.is_field(m.slow.name, m.slow.unit):
        return {}
    for q in T.item_parts(m, dict(tr_by=T.BY[0], tr_use=""), 1.0, None):      # 比兩張移了多少：用主要那一條，每個磁場都有
        y = q["d"] if q["lock"] or np.isfinite(q["d"]).sum() > 1.2 * np.isfinite(q["v"]).sum() else q["v"]
        if np.isfinite(y).sum() >= max(8, 0.4 * len(y)):
            out[q["side"]] = (np.asarray(q["B"], float), np.asarray(y, float), float(np.median(np.diff(q["g"]))))
    return out


def _calm(y, n=5):
    """每一點換成左右幾點的中位數：突然跳一下的那幾個磁場（磁通跳動）不算。"""
    ok = np.isfinite(y)
    v = y[ok]
    h = n // 2
    pad = np.concatenate([np.full(h, np.nan), v, np.full(h, np.nan)])      # 邊邊只用有的那幾點：最邊上那一點剛好在跳也不算
    return ok, np.nanmedian(np.stack([pad[k:k + len(v)] for k in range(n)]), axis=0)


def turns(line):
    """範圍裡看不看得到線轉彎：中間有一個最大（或最小），而且左右兩邊都差最大值的一成以上。一路往上或往下的一小段 → False。"""
    B, y, step = line
    m = int(np.isfinite(y).sum())
    if m < 9:
        return False
    _ok, v = _calm(y, max(5, m // 10 | 1))                                   # 看大的形狀：好幾個跳動靠在一起也不能當成轉彎
    need = max(TURN * float(v.max()), 3.0 * step)
    for w in (v, -v):
        k = int(np.argmax(w))
        if 2 <= k <= len(w) - 3 and w[k] - w[:k].min() >= need and w[k] - w[k + 1:].min() >= need:
            return True
    return False


def peak(line):
    """Ic 最大在哪個磁場：最大值 95 % 以上那一段的中間（不是單獨一點）；最大在邊邊、還沒量到往下掉 → None。"""
    B, y, step = line
    ok, v = _calm(y)
    b = B[ok]
    on = np.flatnonzero(v >= v.max() - max(0.05 * v.max(), 1.5 * step))
    k = int(np.argmax(v))
    lo = hi = k
    while lo - 1 in on:
        lo -= 1
    while hi + 1 in on:
        hi += 1
    return None if lo == 0 or hi == len(v) - 1 else 0.5 * float(b[lo] + b[hi])


def _flip(a, b):
    """正、負兩條線 → (中心, 誤差)；反過來也疊不起來 → None。"""
    fl = T.best_flip(a[0], a[1], b[0], b[1])
    lo, hi = np.nanpercentile(a[1], [5, 95])                                 # 正負本來就差一點（二極體效應、跳點）：和整條線的起伏比，不是和中間的高度比（v2.187.0；差多少會算進誤差）
    if not fl or fl["med"] > max(0.12 * float(np.nanmedian(a[1])), 0.08 * float(hi - lo), 3.0 * max(a[2], b[2])):
        return None
    return fl["B0"], fl["err"]


def _moved(a, b):
    """同一種電流的兩條線：b 比 a 往右移多少 → (移多少, 誤差)；疊不起來 → None。"""
    got = _flip(a, (-b[0][::-1], b[1][::-1], b[2]))
    return (-2.0 * got[0], 2.0 * got[1]) if got else None


def _like(info, r):
    """同一組接點、同一個溫度和閘極、磁場同一個方向的 2D 磁場圖。"""
    from ..core.devices import wiring
    return r.run_id != info.run_id and wanted(r) and near_T(info.T_K, r.T_K) and T.gates(r) == T.gates(info) and list(r.setpoints)[:1] == list(info.setpoints)[:1] \
        and wiring(r.exp_name)[1] == wiring(info.exp_name)[1]


def plan(info, runs):
    """要用到哪幾張（只看清單，不讀資料）→ dict(pair, ref = (同一種電流的, 它的另一半), loose)，都是 run 編號或 None。"""
    me = T._scan(info)
    out = dict(pair=None, ref=None, loose=None)
    if me is None or me[0] == 0:
        return out
    near = sorted((r for r in runs if abs(r.run_id - info.run_id) <= FAR and _like(info, r)), key=lambda r: abs(r.run_id - info.run_id))
    way = T.scan_up(info)
    same_way = lambda r: way is None or T.scan_up(r) in (None, way)      # noqa: E731
    got = T.find_partner(info, [r for r in near if same_way(r)], far=FAR)
    out["pair"] = got
    if got is not None:
        return out
    for r in near:
        q = T._scan(r)
        if q[0] == me[0] and out["ref"] is None:
            up = T.scan_up(r)
            other = T.find_partner(r, [x for x in near if up is None or T.scan_up(x) in (None, up)], far=FAR)
            if other is not None:
                out["ref"] = (r.run_id, other)
        elif q[0] == -me[0] and out["loose"] is None and same_way(r):
            out["loose"] = r.run_id
    return out


def needs(info, runs):
    """→ 會用到的 run 編號（記結果時一起記：之後多量了更好的一張就重算）。"""
    p = plan(info, runs)
    return tuple(x for x in (p["pair"], *(p["ref"] or ()), p["loose"]) if x is not None)


def find(info, runs, line):
    """→ dict(kind, B0 [T], err, run = 和哪幾張比, side)；line(run 編號) → lines_of()（讀資料、描線由呼叫的人做、自己記著）。看不出來 → kind "none"。"""
    mine = line(info.run_id)
    if not mine:
        return dict(kind="none")
    seen = {s: turns(q) for s, q in mine.items()}
    if len(mine) == 2:
        got = _flip(mine[1], mine[-1]) if all(seen.values()) else None
        return dict(kind="self", B0=got[0], err=got[1], run=()) if got else dict(kind="none" if all(seen.values()) else "small")
    side = next(iter(mine))
    if not seen[side]:
        return dict(kind="small")
    p = plan(info, runs)

    def flip(run):
        q = (line(run) or {}).get(-side)
        return _flip(*((mine[side], q) if side > 0 else (q, mine[side]))) if q is not None and turns(q) else None
    if p["pair"] is not None:
        got = flip(p["pair"])
        if got:
            return dict(kind="pair", B0=got[0], err=got[1], run=(p["pair"],))
    if p["ref"]:
        a, b = (line(r) or {} for r in p["ref"])
        if side in a and -side in b and turns(a[side]):
            c = _flip(*((a[side], b[-side]) if side > 0 else (b[-side], a[side])))
            d = _moved(a[side], mine[side])
            if c and d:
                return dict(kind="ref", B0=c[0] + d[0], err=float(np.hypot(c[1], d[1])), run=p["ref"], moved=d[0])
    if p["loose"] is not None:
        got = flip(p["loose"])
        if got:
            return dict(kind="loose", B0=got[0], err=got[1], run=(p["loose"],))
    at = peak(mine[side])
    return dict(kind="peak", at=at, side=side) if at is not None else dict(kind="small")      # 最大在邊邊：還沒掃到


# ---------------------------------------------------------------- 文字
def _n(x, err=None):
    if err is None:
        return f"{1e3 * x:+.1f}".replace("-", "−")
    a, b, _d = T.pm(1e3 * x, 1e3 * err)
    return ("" if a.startswith("-") else "+") + a.replace("-", "−"), b


def cell(s):
    """清單那一欄的字（mT）。"""
    if not s:
        return ""
    k = s["kind"]
    if k in GOOD:
        return "≈ " + _n(s["B0"]) if k == "loose" else ("" if k in ("self", "pair") else "≈ ") + _n(s["B0"], s["err"])[0]
    return {"small": "範圍小", "peak": f"只有 I{'⁺' if s.get('side', 1) > 0 else '⁻'}"}.get(k, "—")


def short(s):
    """圖上方說明列的字。"""
    if not s or s["kind"] == "none":
        return ""
    k = s["kind"]
    if k in GOOD:
        x, e = _n(s["B0"], s["err"])
        way = "沒有偏" if abs(s["B0"]) <= s["err"] else "往左偏" if s["B0"] < 0 else "往右偏"
        return f"整張圖{way}：" + (f"大約 {_n(s['B0'])} mT" if k == "loose" else f"{x} ± {e} mT" + ("（推的）" if k == "ref" else ""))      # loose：兩張的磁滯差多少不知道，不寫誤差
    if k == "small":
        return "磁場範圍太小，看不出偏移"
    return f"I{'⁺' if s['side'] > 0 else '⁻'} 最大在 {_n(s['at'])} mT（只有一邊電流，不是偏移）"


def explain(s):
    """滑鼠提示：怎麼算的、可不可信、要怎麼做才算得出來。"""
    if not s:
        return ""
    k, run = s["kind"], s.get("run") or ()
    if k == "none":
        return "磁場偏移：看不出來（描不到隨磁場變的 Ic，或正負反過來疊不起來）"
    if k == "small":
        return "磁場偏移：看不出來。這段磁場裡 Ic 一路往同一邊變，沒有看到最大或最小；範圍掃大一點"
    if k == "peak":
        i = "⁺" if s["side"] > 0 else "⁻"
        return (f"I{i} 最大在 {_n(s['at'])} mT（最大值 95 % 以上那一段的中間）。這不是偏移：電流自己的磁場會把 I⁺、I⁻ 的最大值推到兩邊。"
                f"補一張同樣磁場範圍、同方向掃的 {'0 → −I' if s['side'] > 0 else '0 → +I'}，就算得出整張圖偏多少")
    x, e = _n(s["B0"], s["err"])
    head = f"磁場偏移 {'大約 ' + _n(s['B0']) if k == 'loose' else x + ' ± ' + e} mT：磁鐵讀到這個值的時候，大約才是樣品的零磁場。"
    how = {"self": "這一張的正、負電流反過來疊得最合的中心",
           "pair": f"和 run {'、'.join(map(str, run))}（電流往另一邊掃）正負反過來疊得最合的中心；兩張各自偏得不一樣的話，這是兩張的平均",
           "ref": f"和 run {run[0] if run else ''}（同一種電流）比，整條線移了 {_n(s.get('moved', 0.0))} mT，加上 run {'、'.join(map(str, run))} 那一對的中心：推出來的，補一張另一邊電流的就能直接算",
           "loose": f"和 run {'、'.join(map(str, run))} 正負反過來疊；那張掃的磁場範圍不一樣，磁鐵的磁滯可能不同，只當大約"}[k]
    return head + "\n" + how + "。\n（假設磁場、電流一起反過來樣品就一樣；不能反過來拿去證明沒有零磁場的二極體效應）"
