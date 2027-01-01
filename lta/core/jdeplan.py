"""JDE 方波量測做到哪、下一步量什麼（v2.224.0，使用者 2027-01-01「指導使用者一次要跑甚麼 量測分析軟體也一併納入」）。

最前面先決定去哪個磁場、多少電流（使用者同一天「前置動作是不是要先判斷當下溫度的掃場2D圖」；analysis2d/where.py）：沿著磁場走、每個磁場 +I、−I 輪流量的 Ic(B)（notebook 的 DO = 8）最準；
+I、−I 分開掃的兩張 2D 只能參考——每掃一次磁場，磁通卡的位置不一樣，相減減出來的可能是磁通狀態的差。
再來一個接點、一個溫度要四樣：正、負磁場各一筆方波（±I 輪流切換）、各一組 IV（0 → +I、0 → −I；有往回走的更好）。只看清單裡的描述（接點、T_…、By_…、I_0_I+），不讀資料。
DO 的號碼和 notebook（measure/notebook/jde_square.py 的 STEPS）一樣，自我測試會比。
"""
from __future__ import annotations

import re

import numpy as np

from . import measurement as M, onescan as OS

STEPS = {"+": 1, "-": 2, "square": 3, "iv": 4, "scan": 8}
IC = ("Ic_plus", "Ic_minus")                     # notebook 的 DO = 8 存的兩個量
WORD = {"+": "正的磁場", "-": "負的磁場", "square": "方波", "iv": "IV"}
_TAIL = re.compile(r"(?<![A-Za-z])I_(?:0_I([+-])|I([+-])_0)(?![\w])")


def _sides(info):
    """這筆 IV 掃哪一邊 → {1}、{−1}、{1, −1}；看不出來 → 空的。"""
    from .runfilter import sweep_side
    m = _TAIL.search(str(getattr(info, "exp_name", "")))
    if m:
        return {1 if (m.group(1) or m.group(2)) == "+" else -1}
    one = sweep_side(info)
    if one:
        return {one[1]} if one[0] == "I" else set()
    r = next((r for n, r in (getattr(info, "ranges", None) or {}).items() if n.startswith("appl_current")), None)
    return {1, -1} if r and float(r[0]) < 0 < float(r[1]) else set()


def pick(B, P, N, c, least, most=None):
    """Ic⁺(B)、|Ic⁻|(B)、中心 → 兩邊差得最多、而且反過來的那兩個磁場 {"+", "-"}；沒有 → 為什麼（"none" 分不出來、"same" 沒有對調、"range" 中心偏太多）。差不多的挑離中心近的。
    和方波 notebook 的 _pick 一樣（notebook 要能單獨跑，各放一份；自我測試會比）。"""
    D = P - N
    three = np.array([np.nanmedian(D[max(k - 1, 0):k + 2]) if np.isfinite(D[max(k - 1, 0):k + 2]).any() else np.nan for k in range(len(D))])
    ok, db = np.isfinite(three), float(np.median(np.diff(B)))
    b = np.arange(1, int((B[-1] - B[0]) / db) + 1) * 0.5 * db
    at = lambda x: np.interp(x, B[ok], three[ok], left=np.nan, right=np.nan)      # noqa: E731
    up, down = at(c + b), at(c - b)
    has = np.isfinite(up + down)
    both = np.where(has, np.minimum(np.abs(up), np.abs(down)), 0.0)
    turn = np.where(up * down < 0, both, 0.0)
    if not has.any():
        return "range"
    if turn.max() < least:
        return "same" if both.max() >= 1.5 * least else "none"
    turn = np.where((c + b > 0.25 * db) & (c - b < -0.25 * db) & (np.maximum(np.abs(c + b), np.abs(c - b)) <= (most or np.inf)), turn, 0.0)
    if turn.max() < least:                                           # 有，可是兩個都在正的（負的）那一邊、或超過上限
        return "range"
    k = int(np.flatnonzero(turn >= 0.9 * turn.max())[0])
    return {"+": float(c + b[k]), "-": float(c - b[k])}


def apart(B, P, N, least, most=None):
    """正、負翻過來疊不起來的（掃的途中磁通進出，找不到中心）：正的磁場、負的磁場各挑一個，差得夠多、而且方向相反；離 0 最近的先。沒有 → 為什麼。和 notebook 的 _apart 一樣。"""
    D = P - N
    three = np.array([np.nanmedian(D[max(k - 1, 0):k + 2]) if np.isfinite(D[max(k - 1, 0):k + 2]).any() else 0.0 for k in range(len(D))])
    use = np.abs(B) <= (most or np.inf)
    best = {}
    for way in (1, -1):
        up, down = np.where(use & (B > 0), way * three, 0.0), np.where(use & (B < 0), -way * three, 0.0)
        level = min(up.max(), down.max())
        if level >= least and level > best.get("level", 0.0):
            best = {"level": level, "+": up, "-": down}
    if not best:
        return "same" if np.nanmax(np.abs(three)) >= 1.5 * least else "none"
    return {s: float(min(B[best[s] >= 0.8 * best["level"]], key=abs)) for s in "+-"}


def weak(B, P, N, noise, most=None):
    """差很小、單獨一個磁場分不出來的：和旁邊幾個磁場一起平均（1 2 3 2 1）→ 正的、負的磁場各挑差最多的一個，方向要相反；平均過還是分不出來 → "none"。和 notebook 的 _weak 一樣。"""
    D, w = P - N, np.array([1.0, 2.0, 3.0, 2.0, 1.0])
    mean = np.zeros(len(D))
    for k in range(2, len(D) - 2):
        ok = np.isfinite(D[k - 2:k + 3])
        mean[k] = float(np.sum((w * D[k - 2:k + 3])[ok]) / w[ok].sum()) if ok.sum() >= 4 else 0.0
    use, best = np.abs(B) <= (most or np.inf), {}
    for way in (1, -1):
        up, down = np.where(use & (B > 0), way * mean, 0.0), np.where(use & (B < 0), -way * mean, 0.0)
        level = min(up.max(), down.max())
        if level >= 3 * noise * np.sqrt(np.sum(w ** 2)) / w.sum() and level > best.get("level", 0.0):
            best = {"level": level, "+": up, "-": down}
    return {s: float(B[int(np.argmax(best[s]))]) for s in "+-"} if best else "none"


def mirror(B, P, N, step):
    """負的那條對哪個磁場翻過來，和正的疊得最好 → (中心, 真的疊得起來嗎, 還差多少, 隨便翻差多少)。疊得起來 = 剩下的不到隨便翻的一半。和 notebook 的 _mirror 一樣。"""
    cs = 0.5 * (B[0] + B[-1]) + np.arange(-0.25, 0.2501, 0.25 * float(np.median(np.diff(B))) / (B[-1] - B[0])) * (B[-1] - B[0])
    ok, cost = np.isfinite(N), np.full(len(cs), np.inf)
    for k, c in enumerate(cs):
        d = np.abs(P - np.interp(2 * c - B, B[ok], N[ok], left=np.nan, right=np.nan))
        if np.isfinite(d).sum() >= 0.5 * len(B):
            cost[k] = float(np.nanmean(d))
    if not np.isfinite(cost).any():
        return 0.0, False, np.nan, np.nan
    least, usual = float(cost.min()), float(np.median(cost[np.isfinite(cost)]))
    return float(np.mean(cs[cost <= least + 0.01 * step])), bool(usual - least > 0.3 * step and least < 0.5 * usual + 0.3 * step), least, usual


def onset(i, v, noise):
    """一條 |I|、|V|（零點、串聯的小電阻扣掉了）→ (電壓超過多少算有電阻, 轉變有多寬 A；一下子跳的 = 0)。靠近 T_c 熱擾動把跳抹平，Ic 本來就沒有一個確定的值。和 notebook 的 _onset 一樣。"""
    v, d = np.abs(v), np.diff(np.abs(v))
    for k in np.flatnonzero(d > max(0.05 * float(d.max()), 15 * noise, 1e-9)):
        if k < 3 or len(v) <= k + 2 or d[k] < 8 * float(np.median(np.abs(d[max(k - 8, 0):k]))):      # 和跳之前那幾格比：跳上去之後本來就一格一格變大
            continue
        if d[k] + max(d[k - 1], d[k + 1]) < 0.45 * float(v[min(k + 5, len(v) - 1)] - v[max(k - 4, 0)]):      # 附近的上升大半在這一、兩格裡才是跳；分好幾格慢慢上去的不是
            continue
        before, after = float(np.median(v[max(k - 3, 0):k + 1])), float(np.median(v[k + 1:k + 4]))
        if after > 1.8 * before + 15 * noise:                        # 跳完要留在上面，而且比跳之前大很多（單獨一點突出的不算）
            return before + 0.35 * (after - before), 0.0
    w = max(len(i) // 30, 2)
    at, slope = i[w:-w], (v[2 * w:] - v[:-2 * w]) / np.maximum(np.abs(i[2 * w:] - i[:-2 * w]), 1e-15)
    flat = float(np.percentile(slope, 90))
    if len(at) < 8 or not flat * abs(i[-1]) > 40 * noise + 1e-8:     # 整條都沒有電壓：沒有掃到
        return max(20 * noise, 1e-9), 0.0
    up = [next((k for k in range(len(at) - 1) if slope[k] >= f * flat <= slope[k + 1]), len(at) - 1) for f in (0.25, 0.5, 0.75)]
    wide = float(abs(at[up[2]] - at[up[0]]))
    return float(v[w + up[1]]), wide if wide > 1.5 * float(np.median(np.abs(np.diff(i)))) else 0.0      # 一格左右就上去了：還是算跳


def _key(info):
    """同一組 = 同一個接點、電壓接點、閘極、溫度（三位有效數字）。"""
    from .devices import leads, wiring
    from .runfilter import voltage_settings
    name = str(getattr(info, "exp_name", ""))
    return wiring(name)[1], leads(name), tuple(voltage_settings(name)), float(f"{info.T_K:.3g}")


def maps(infos):
    """掃場 2D（電流 × 磁場、磁場正負都掃到）→ {同一組: {1／−1: 最後一筆}}；一張正、負電流都有 → 兩邊都是它。"""
    from ..analysis2d.ic_trace import _scan
    out = {}
    for i in infos:
        if not getattr(i, "is_2d", False) or getattr(i, "T_K", None) is None:
            continue
        got = _scan(i)
        if got is None and getattr(i, "ranges", None) is None and any(M.is_field(n, "") for n in getattr(i, "setpoints", None) or []):
            sides = _sides(i)                                # 剛開資料庫、背景還沒看到這一筆：先信描述裡寫的 I_0_I+
        elif got is None or not got[2] < 0 < got[3]:
            continue
        else:
            sides = (1, -1) if got[0] == 0 else (got[0],)
        for s in sides:
            q = out.setdefault(_key(i), {})
            if s not in q or q[s].run_id < i.run_id:
                q[s] = i
    return out


def is_scan(info):
    """方波 notebook 的 DO = 8（v2.224.0）：沿著磁場走，每個磁場 +I、−I 輪流量 Ic 的那一筆。"""
    sp = list(getattr(info, "setpoints", None) or [])
    return len(sp) == 1 and M.is_field(sp[0], "") and set(IC) <= set(getattr(info, "measured", None) or [])


def scans(infos):
    """正、負輪流量的 Ic(B) → {同一組: 最後一筆}。"""
    out = {}
    for i in infos:
        if is_scan(i) and getattr(i, "T_K", None) is not None and (_key(i) not in out or out[_key(i)].run_id < i.run_id):
            out[_key(i)] = i
    return out


def whole(q, infos):
    """正、負各一張 → 要一起看的 run：同一次掃、輪流量了好幾條的（core/onescan）全部都要。"""
    return sorted({i.run_id for i in OS.mates(q[1], infos)} | {i.run_id for i in q.values()} if OS.together(q[1], q[-1]) else {i.run_id for i in q.values()})


def map_for(infos, T=None, label=""):
    """要判斷的那一筆：這個溫度（差 3 % 以內；None = 最近量的）、這個接點（label 裡有寫才看）→ ([run…], 缺哪一邊)；沒有 → ([], None)。
    有正、負輪流量的（DO = 8）就用它：同一個狀態，最準。沒有才用 +I、−I 分開掃的兩張 2D（判斷會寫只能參考）。"""
    from ..analysis2d._common import near_T
    from .devices import wiring
    pins = wiring(label)[1] if label else None
    mine = lambda k: (T is None or near_T(k[3], T)) and (not pins or k[0] == pins)      # noqa: E731
    got = [q for k, q in maps(infos).items() if mine(k)]
    one = max((i.run_id for k, i in scans(infos).items() if mine(k)), default=None)
    if one is not None and (T is not None or one > max((i.run_id for q in got for i in q.values()), default=0)):
        return [one], None
    full = [q for q in got if len(q) == 2]
    if full:
        q = max(full, key=lambda q: max(i.run_id for i in q.values()))
        return whole(q, infos), None
    if got:
        q = max(got, key=lambda q: max(i.run_id for i in q.values()))
        return [next(iter(q.values())).run_id], -next(iter(q))
    return [], None


def progress(infos):
    """清單 → [{T, pins, "map": [分開掃的 2D…], "scan": 輪流量的那一筆或 None, "+": {"square": [run…], "iv": [run…], "B": …}, "-": {…}, new = 最後一筆}]，最近量的在前面。
    有方波、或磁場不是 0 而且正負電流都有 IV、或正負兩張掃場 2D 都有、或正負輪流量過 Ic(B) 的才算。一個磁場的 IV 量了好幾次就全部放一起；好幾個磁場用最後量的那一個。"""
    from ..analysis1d.switch_pm import _requires as is_square
    from .devices import wiring
    from .runfilter import field_settings, voltage_settings
    new = lambda i: {"pins": wiring(i.exp_name)[0], "T": float(f"{i.T_K:.3g}"), "gate": tuple(voltage_settings(i.exp_name)), "map": [], "scan": None, "+": {}, "-": {}}      # noqa: E731
    got = {}
    for k, q in maps(infos).items():
        if len(q) == 2:
            row = got.setdefault(k, new(q[1]))
            row["map"] = whole(q, infos)
            row["turns"] = len(row["map"]) > 1 and OS.together(q[1], q[-1])
    for k, i in scans(infos).items():
        got.setdefault(k, new(i))["scan"] = i.run_id
    for i in infos:
        name, T = str(getattr(i, "exp_name", "")), getattr(i, "T_K", None)
        fld = field_settings(name)
        if T is None or getattr(i, "is_2d", False) or not fld or not fld[0][1]:
            continue
        x = str((getattr(i, "setpoints", None) or [""])[0])
        kind = "square" if is_square(i) else "iv" if x.startswith("appl_current") and not x.endswith("_AC") and any("volt" in str(m).lower() for m in getattr(i, "measured", None) or []) else None
        if kind is None:
            continue
        q = got.setdefault(_key(i), new(i))
        B = round(fld[0][1], 9)
        q["+" if B > 0 else "-"].setdefault(kind, {}).setdefault(B, []).append(i)
    out = []
    for q in got.values():
        row = {k: q[k] for k in ("pins", "T", "gate", "map", "scan")}
        row["turns"] = bool(q.get("turns"))                                     # 2D 是每個磁場正、負輪流量的：同一個狀態
        for s in "+-":
            sq = {B: [i.run_id for i in v] for B, v in q[s].get("square", {}).items()}
            iv = {B: [i.run_id for i in v] for B, v in q[s].get("iv", {}).items() if set().union(*(_sides(i) for i in v)) >= {1, -1}}
            a, b = (max(d, key=lambda B: max(d[B])) if d else None for d in (sq, iv))
            row[s] = {"square": sq.get(a, [])[-1:], "iv": sorted(iv.get(b, [])), "B": {"square": a, "iv": b}}
        runs = row["map"] + [row["scan"]] * (row["scan"] is not None) + [r for s in "+-" for k in ("square", "iv") for r in row[s][k]]
        if runs:
            row["new"] = max(runs)
            out.append(row)
    return sorted(out, key=lambda r: -r["new"])


def todo(row):
    """還缺什麼 → [("+"／"-", ["square", "iv"]…)]；都有 → []。"""
    return [(s, lack) for s in "+-" for lack in [[k for k in ("square", "iv") if not row[s][k]]] if lack]


def same_state(row):
    """正、負電流是同一個狀態量的（輪流量的 Ic(B)、輪流量的 2D、或一張正負都掃）。"""
    return row["scan"] is not None or row["turns"] or len(row["map"]) == 1


def say(row):
    """下一步（一句）：缺哪一邊、量什麼、notebook 的 DO 寫多少。"""
    left = todo(row)
    if not left:
        return "正、負磁場的方波、IV 都有了：換下一個溫度"
    if len(left) == 2 and len(left[0][1]) == len(left[1][1]) == 2:
        return "下一步：按「判斷去哪裡量」，看要去哪兩個磁場、多少電流，再照著量方波、IV" if same_state(row) else \
            f"下一步：notebook 的 DO = {STEPS['scan']}（沿著磁場走，每個磁場 +I、−I 輪流量 Ic）決定去哪兩個磁場" + ("；上面兩張 2D 是分開掃的，只能參考" if row["map"] else "")
    s, lack = left[0]
    do = [STEPS[s]] + [STEPS[k] for k in lack]
    return f"下一步：{WORD[s]}，量{'、'.join(WORD[k] for k in lack).replace('IV', ' IV')}（notebook 的 DO = ({', '.join(str(x) for x in do)})）" + (f"，再換{WORD[left[1][0]]}" if len(left) > 1 else "") + ("" if same_state(row) else f"。這個溫度還沒有正、負輪流量的 Ic(B)（DO = {STEPS['scan']}）：換了溫度先掃再量比較準")


def after(row, q):
    """按過「判斷去哪裡量」之後的下一步；已經在量的照舊（say）。q = analysis2d/where.judge 的結果。"""
    left = todo(row)
    if len(left) < 2 or len(left[0][1]) + len(left[1][1]) < 4:
        return say(row)
    if not q.get("at"):
        return "下一步：" + (f"照上面寫的處理；要確定有沒有，跑 notebook 的 DO = {STEPS['scan']}（每個磁場正、負輪流量）" if q.get("pair") else "這個溫度先不用量方波，照上面寫的處理，或換一個溫度")
    if q.get("pair"):
        return f"下一步：按「複製給方波 notebook」貼過去，先 DO = {STEPS['scan']}（每個磁場正、負輪流量，確定差在哪裡），它會自己選好磁場，再 DO = (1, 3, 4)、(2, 3, 4)"
    return "下一步：按「複製給方波 notebook」貼過去，DO = (1, 3, 4) 量正的磁場、DO = (2, 3, 4) 量負的磁場"


def same_set(infos, info, kind):
    """和這一筆同一個接點、溫度、磁場那一邊的方波（"square"）或 IV（"iv"）→ [run…]；沒有 → []。"""
    from .devices import same_way
    from .runfilter import field_settings, voltage_settings
    name, T = str(getattr(info, "exp_name", "")), getattr(info, "T_K", None)
    fld = field_settings(name)
    if T is None or not fld or not fld[0][1]:
        return []
    near = [i for i in infos if getattr(i, "T_K", None) is not None and f"{i.T_K:.3g}" == f"{T:.3g}" and same_way(name, str(getattr(i, "exp_name", "")))
            and tuple(voltage_settings(str(getattr(i, "exp_name", "")))) == tuple(voltage_settings(name))]
    here = [i for i in near if field_settings(str(getattr(i, "exp_name", "")))[:1] == fld[:1]] or near      # 先找一模一樣的磁場；沒有就同一邊的
    for pool in (here, near):
        for row in progress(pool):
            runs = row["+" if fld[0][1] > 0 else "-"][kind]
            if runs:
                return runs
    return []


def plan_button():
    """「量測進度…」：每個溫度量到哪、判斷去哪裡量。"""
    def go(app):
        from ..gui import jde_ui                                 # 按了才載入：沒有視窗的環境也能算
        return jde_ui.open_progress(app)
    return "量測進度…", go


def links(items, kind):
    """結果頁圖上方的按鈕：看同一組的方波（IV）、量測進度。"""
    book = getattr(items[0], "book", None) if items else None
    if book is None:
        return []
    runs = sorted({r for it in items for r in same_set(book.runs, it.info, kind)})

    def ui():
        from ..gui import jde_ui                                 # 按了才載入：沒有視窗的環境也能算
        return jde_ui
    out = [("看同一組的方波（±I 輪流切換）" if kind == "square" else "看同一組的 IV（JDE IV）", lambda app: ui().show(app, runs, kind))] if runs else []
    return out + [plan_button()]
