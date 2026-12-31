"""二極體效應的對照實驗：要排除哪些假的來源、哪幾項清單裡已經看得到（v2.213.0，使用者 2026-12-31「1-10」）。

整理自文獻補充資料列的檢查（Commun. Phys. 8, 125 (2025)，10.1038/s42005-025-02054-9：換接點、換接線、漏電到地、沒有二極體效應的樣品、升溫過 Tc 零場再冷、殘留磁場、掃的方向、磁場的方向）和一般的做法。
只看清單記得的東西（描述、磁場和電流的範圍）：不讀數據、不看冷凍機 log。看不出來的由使用者自己勾，勾了什麼只存在這台電腦、不寫進文字結果（gui/controls_ui.py）。
"""
from __future__ import annotations

from ..core.common import fmt_T
from ..core.devices import leads, wiring
from . import ic_trace as T
from ._common import near_T

#        代碼, 做什麼, 排除什麼, 怎麼做
ITEMS = (("dir", "磁場往上、往下各掃一次", "磁鐵的磁滯、卡在樣品裡的磁通", "同一個溫度，I⁺、I⁻ 各往上、往下掃一張（四張一起選，JDE 會做嚴格檢查）"),
         ("zero", "從 + 磁場、− 磁場各回到 0 一次", "殘留磁場", "描述寫 from 8mT、from -8mT，軟體會分開算；或用霍爾探頭量真正的零磁場"),
         ("cool", "加熱到 Tc 以上、零磁場重新降溫再量", "降溫時卡住的磁通", "變號 = 卡住的磁通；不變 = 比較像樣品本身"),
         ("many", "零磁場附近 I⁺、I⁻ 輪流各量 10 次以上", "每次切換本來就會差一點", "那些 IV 在 1D 一起選起來，用「重複量 I⁺、I⁻」"),
         ("swap", "電流反著接（I+ 和 I− 對調）", "電流源正負不一樣大、電流零點", "樣品本身的二極體效應會跟著變號，儀器造成的不會"),
         ("contacts", "換一組接點進出電流", "電流分布不均勻、電流自己的磁場", "圖案跟著接點變 = 電流分布造成的"),
         ("leak", "量漏電到地", "有一部分電流沒有走樣品", "每個接點對地的電阻（文獻的標準是 10 GΩ 以上），或把流回來的電流也量一次"),
         ("dummy", "同一套接線量一個沒有二極體效應的", "整套儀器、濾波、程式造成的", "別的超導樣品，或同一個樣品加熱到正常態：正負應該一樣大"),
         ("again", "同樣條件重掃", "只有那一次才有的", "跳點、不對稱要在同樣的磁場再出現"),
         ("temps", "四個以上的溫度", "分不出是哪一種來源", "看不對稱跟著 Ic 的幾次方：電流自己的磁場 2、一起縮放 1"),
         ("axis", "磁場換一個方向", "磁場方向的關係", "垂直、平行樣品各量一次：多半只有一個方向有"))


def _axis(r):
    return getattr(r, "field_axis", None)


def _ids(runs, most=6):
    ids = sorted({int(r) for r in runs})
    return "run " + "、".join(map(str, ids[:most])) + (f" …共 {len(ids)} 筆" if len(ids) > most else "")


def _sides(maps):
    """這幾張有沒有正、負兩種電流。"""
    s = {q[0] for r in maps for q in [T._scan(r)] if q}
    return 0 in s or {1, -1} <= s


def _alike(infos, runs):
    """和選起來的同一個樣品的 → (全部, 2D 圖, 同樣條件的圖照溫度分好 [[…]…], 其中和選的同一個溫度的)。"""
    pins = frozenset().union(*(wiring(i.exp_name)[1] for i in infos))
    mine = [r for r in runs if wiring(r.exp_name)[1] & pins] if pins else list(infos)      # 同一個樣品：有共用接點的
    maps = [r for r in mine if r.is_2d and T._scan(r) is not None]
    same = [r for r in maps if any(T.same_setup(r, i) and T.gates(r) == T.gates(i) for i in infos)]
    Ts = []
    for r in sorted((r for r in same if r.T_K is not None), key=lambda r: r.T_K):
        if not Ts or not near_T(Ts[-1][0].T_K, r.T_K):
            Ts.append([])
        Ts[-1].append(r)
    return mine, maps, Ts, [g for g in Ts if any(near_T(g[0].T_K, i.T_K) for i in infos)]


def seen(infos, runs):
    """選起來的（infos）、整個資料庫的清單（runs）→ {代碼: "run 45、46…"}：清單裡已經看得到的那幾項。"""
    infos = [i for i in infos if T._scan(i) is not None]
    if not infos:
        return {}
    mine, maps, Ts, here = _alike(infos, runs)
    out = {}
    for g in here:
        way = {w: [r for r in g if T.scan_up(r) is w] for w in (True, False)}
        if _sides(way[True]) and _sides(way[False]):
            out.setdefault("dir", _ids([r.run_id for w in way.values() for r in w]))
        back = {s: [r for r in g for b in [T.came_from(r)] if b and (b > 0) == (s > 0)] for s in (1, -1)}
        if back[1] and back[-1]:
            out.setdefault("zero", _ids([r.run_id for w in back.values() for r in w]))
    again = {k for i in infos for k in T.same_again(i, runs)}
    if again:
        out["again"] = _ids(again | {i.run_id for i in infos if T.same_again(i, runs)})
    both = [g for g in Ts if _sides(g)]
    if len(both) >= 4:
        out["temps"] = f"{len(both)} 個溫度（{fmt_T(both[0][0].T_K)} ~ {fmt_T(both[-1][0].T_K)}）"
    want = {leads(i.exp_name) for i in infos} - {None}
    turned = [r.run_id for r in maps if leads(r.exp_name) in {q[::-1] for q in want} - want]
    if turned:
        out["swap"] = _ids(turned)
    used = {frozenset(q) for q in want}
    other = [r.run_id for r in maps for q in [leads(r.exp_name)] if q and used and frozenset(q) not in used]
    if other:
        out["contacts"] = _ids(other)
    axis = [r.run_id for r in maps if _axis(r) and _axis(r) not in {_axis(i) for i in infos}]
    if axis:
        out["axis"] = _ids(axis)
    ivs = {}
    for r in mine:                                                            # 固定磁場的 IV：同一組接點、同一個溫度量了很多次
        cur = next((q for n, q in (getattr(r, "ranges", None) or {}).items() if not r.is_2d and "current" in n), None)
        if cur is None or r.T_K is None or leads(r.exp_name) not in want:
            continue
        top = max(abs(cur[0]), abs(cur[1]))
        g = ivs.setdefault((round(r.T_K, 2), wiring(r.exp_name)[0]), ([], []))
        for k, on in enumerate((cur[1] > 0.2 * top, cur[0] < -0.2 * top)):
            if on:
                g[k].append(r.run_id)
    for p, n in ivs.values():
        if min(len(p), len(n)) >= 10:
            out.setdefault("many", _ids(p + n))
    return out


MORE = {"cool": 2, "swap": 2, "contacts": 2, "dummy": 2, "again": 2, "axis": 2}      # 再量幾張和選的一樣大的圖（I⁺、I⁻ 各一張）
IVS = {"zero": 4, "many": 20}                                                        # 再量幾條 I–V


def need(infos, runs, got, done=(), lines=0):
    """還沒有的那幾項大約還要多久 → {代碼: (秒, 要量什麼)}（v2.218.0）：照選的那幾張圖量了多久算（資料庫記的開始、結束時間，取中間的）。
    升降溫、換接線、等磁場要多久不知道，沒有算進去；漏電不用掃，不估。lines：一張圖有幾條 I–V（不知道就不估那幾項）。"""
    infos = [i for i in infos if T._scan(i) is not None]
    took = sorted(float(d) for i in infos if i.is_2d for d in [getattr(i, "duration_s", None)] if d and d == d)
    if not took:
        return {}
    one, out = took[len(took) // 2], {}
    _mine, _maps, Ts, here = _alike(infos, runs)
    half = any(_sides([r for r in g if T.scan_up(r) is w]) for g in here for w in (True, False))      # 有一個方向 I⁺、I⁻ 都有了
    for key, *_rest in missing(got, done):
        n = {"dir": 2 if half else 4, "temps": 2 * max(4 - len([g for g in Ts if _sides(g)]), 1)}.get(key, MORE.get(key, 0))
        if n:
            out[key] = (n * one, f"再量 {n} 張，和選的一樣大")
        elif lines and key in IVS:
            out[key] = (IVS[key] * one / lines, f"{IVS[key]} 條 I–V")
    return out


def missing(got, done=()):
    """還沒有的那幾項（照重要的先後）→ [ITEMS 的一列…]。"""
    return [q for q in ITEMS if q[0] not in got and q[0] not in done]
