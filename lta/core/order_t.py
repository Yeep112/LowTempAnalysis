"""Ic 不照溫度排的那幾筆：溫度可能標錯（v2.206.0，使用者 2026-12-30「1-13」第 4 項）。

溫度越高 Ic 越小。編的五個溫度裡把 2.4 K 的標成 1.2 K：那一筆的 Ic 反而比 1.6 K 小，以前兩頁都照畫、照擬合，沒有說。
只看選到的這幾筆自己的 Ic（不讀冷凍機 log）：兩兩比，溫度低的 Ic 反而明顯小、或同一個溫度的正負差很多 → 不合；拿掉「不合」最多的那一筆，再看還有沒有。
兩筆互相不合、分不出是誰的時候兩種都說。照其他筆的 Ic 內插出它比較像幾 K。只用 numpy。
"""
from __future__ import annotations

import numpy as np

from .brief import brief

LEAST = 0.08             # 差不到 8 % 的不說：每次降溫、磁場沒掃到最大都會差一點（標錯但只差這麼多的，對結果影響很小）
SIGMA = 4.0
SAME_T = 0.02            # 溫度差不到 2 %：當作同一個溫度


def _clash(T, y, e, who, side):
    """兩兩合不合 → [n, n] True = 不合。who：編號；同一筆的正、負兩邊是同一個溫度，不互相比。side：哪一邊的電流（正負本來就可能不一樣大，沒有換算過的只和同一邊比）。"""
    n = len(T)
    bad = np.zeros((n, n), bool)
    for i in range(n):
        for j in range(n):
            tol = max(SIGMA * float(np.hypot(e[i], e[j])), LEAST * max(y[i], y[j]))
            if T[j] > T[i] * (1 + SAME_T):
                bad[i, j] = y[j] - y[i] > tol                                # 比較熱的反而比較大
            elif T[i] <= T[j] * (1 + SAME_T):
                bad[i, j] = i != j and abs(y[i] - y[j]) > 2 * tol            # 同一個溫度：正、負兩張本來就會差一點，放寬一倍
    return (bad | bad.T) & ~(who[:, None] == who[None, :]) & (side[:, None] == side[None, :])


def where(T, y, rest_T, rest_y):
    """這個 Ic 照其他筆看比較像幾 K → (從, 到, 大約)；None = 那一頭沒有資料。"""
    hi = rest_T[rest_y > y]                                                  # Ic 比它大的：溫度比它低
    lo = rest_T[rest_y < y]
    a, b = (float(hi.max()) if len(hi) else None), (float(lo.min()) if len(lo) else None)
    if a is None or b is None or not b > a:
        return a, b, None
    ya, yb = float(np.mean(rest_y[rest_T == a])), float(np.mean(rest_y[rest_T == b]))
    return a, b, float(a + (b - a) * (ya - y) / (ya - yb)) if ya > yb else 0.5 * (a + b)


def odd(rows):
    """rows：[(編號, 溫度 K, 最大的 Ic, 誤差, 哪一邊 1／−1／0)…]（同一種電流、同一個條件的）→ [dict(ids, T, Ic, than = (溫度, Ic, 編號), at = (從, 到, 大約), tie = 分不出是哪一筆)…]。
    正、負兩邊本來就不一樣大的樣品：先除掉整組的比例。至少三個溫度。"""
    rows = [r for r in rows if r[1] is not None and np.isfinite(r[1]) and np.isfinite(r[2]) and r[2] > 0]
    if len({round(r[1], 3) for r in rows}) < 3:
        return []
    T, y, e, s = (np.array([r[k] for r in rows], float) for k in (1, 2, 3, 4))
    z = y.copy()
    if (s > 0).any() and (s < 0).any():
        twins = [y[i] / y[j] for i in np.flatnonzero(s > 0) for j in np.flatnonzero(s < 0) if abs(T[i] - T[j]) <= SAME_T * T[i]]
        if len(twins) >= 3:
            z, s = np.where(s < 0, y * float(np.median(twins)), y), np.zeros(len(y))
    out, live, who = [], np.arange(len(rows)), np.array([list(dict.fromkeys(r[0] for r in rows)).index(r[0]) for r in rows])
    while len(live) >= 3:
        bad = _clash(T[live], z[live], e[live], who[live], s[live])
        n = bad.sum(axis=1)
        if not n.any() or len(out) > max(1, len(rows) // 4):
            break
        top = np.flatnonzero(n == n.max())
        k = int(top[0])
        mates = [int(j) for j in top if bad[k, j]] if n.max() == 1 else []      # 只和一筆不合、那一筆也只和它不合：分不出是誰
        out.append((int(live[k]), [int(live[j]) for j in mates], int(live[int(np.flatnonzero(bad[k])[0])])))
        live = np.delete(live, k)
    if not out or len(live) < 2 or len({round(t, 3) for t in T[live]}) < 2 or len(out) > max(1, len(rows) // 4):
        return []                                                            # 一堆都不合：不是標錯一筆，是別的原因（別的樣品、閘極、磁場），不亂說
    got = []
    for k, mates, j in out:
        def one(i, rest):
            return dict(id=rows[i][0], T=float(T[i]), Ic=float(y[i]), at=where(T[i], z[i], T[rest], z[rest]))
        calm = [i for i in live if i not in mates]                           # 分不出是誰：說哪一筆標錯，就當作另一筆是對的
        got.append(dict(one(k, live), than=(float(T[j]), float(y[j]), rows[j][0]), tie=[one(i, np.array([*calm, k])) for i in mates]))
    return got


def _like(at):
    a, b, mid = at
    if mid is not None:
        return f"大約 {mid:.2g} K（{a:g} ~ {b:g} K 之間）"
    return f"比 {b:g} K 還低" if a is None and b is not None else f"比 {a:g} K 還高" if a is not None else "看不出來"


DOUBT = "有一筆的溫度可能標錯（見文字結果最上面）：這個數字用到了溫度"


def of_items(rows, fmt):
    """rows：[(it, 最大的 Ic, 誤差, 哪一邊)…]：閘極、停在的磁場一樣的放在一起比 → 幾行提醒。"""
    from .runfilter import field_settings, voltage_settings
    by = {}
    for it, y, e, side in rows:
        exp = getattr(it.info, "exp_name", "")
        fixed = tuple(voltage_settings(exp)) + (() if getattr(it.info, "is_2d", False) else tuple((ax, round(b, 9)) for ax, b, _v, _u in field_settings(exp)))
        by.setdefault(fixed, []).append((it.run_id, it.T, float(y), float(e), side))
    return [t for rs in by.values() for t in words(rs, fmt)]


def words(rows, fmt, runs=None):
    """→ 幾行提醒（沒有 → []）。fmt：A → 「260 μA」；runs：編號怎麼寫（預設 run N）。"""
    say = runs or (lambda i: f"run {i}")
    out, seen = [], {}
    for q in odd(rows):
        seen.setdefault((round(q["T"], 3), bool(q["tie"])), []).append(q)
    for qs in seen.values():
        q = qs[0]
        who = "、".join(dict.fromkeys(say(w["id"]) for w in qs))
        T2, y2, _i = q["than"]
        cmp_ = f"反而比 {T2:g} K 的 {fmt(y2)} {'小' if y2 > q['Ic'] else '大'}" if abs(T2 - q["T"]) > SAME_T * q["T"] else f"和同樣標 {T2:g} K 的另一張（{fmt(y2)}）差很多"
        t = f"⚠ 溫度可能標錯：{who}（標 {q['T']:g} K）最大的 Ic {fmt(q['Ic'])}，{cmp_}（溫度越高 Ic 應該越小）。照其他溫度的 Ic，"
        if q["tie"]:
            w = q["tie"][0]
            t += f"可能是 {who} 其實{_like(q['at'])}，也可能是 {say(w['id'])}（標 {w['T']:g} K）其實{_like(w['at'])}"
        else:
            t += f"它比較像{_like(q['at'])}"
        out.append(brief(t + "。標錯的話在清單按 F2 改；沒有標錯，就是那一筆沒掃到 Ic 最大的磁場、或條件不一樣",
                         f"{who} 的溫度可能標錯（標 {q['T']:g} K" + ("）" if q["tie"] else f"，比較像{_like(q['at']).partition('（')[0]}）")))
    return out


def suspects(text, infos=()):
    """文字結果說溫度可能標錯、和冷凍機 log 差太多的 → [[run…]…]：同一組的標示一樣，可以一次改（v2.211.0）。只看畫面上寫的編號，不重算、不讀 log。
    infos：選的那幾筆的 RunInfo；同一次掃、輪流量的（onescan）溫度一定一樣，一次改完（v2.224.0：以前十筆要改十次）。"""
    from .onescan import mates
    import re
    out, t = [], str(text or "")
    for m in re.finditer(r"溫度可能標錯：((?:run \d+、?)+)（標 ", t):
        out.append([int(r) for r in re.findall(r"\d+", m[1])])
    out += [[int(r)] for r in re.findall(r"也可能是 run (\d+)（標 ", t)]
    for m in re.finditer(r"⚠ run ([\d、]+) 名稱標的溫度和冷凍機 log 差太多", t):
        bad, by = [int(r) for r in m[1].split("、")], {i.run_id: i for i in infos}
        out += [[r.run_id for r in mates(by[k], infos) if r.run_id in bad] or [k] if k in by else [k] for k in bad]
    seen = set()
    return [g for g in out if not seen & set(g) and not seen.update(g)]


def with_fix(res, most=2, infos=()):
    """「溫度可能標錯」旁邊直接給按鈕：打開那幾筆的「改標籤」，溫度那一格等著打（以前要去清單找到那一筆、選起來、按 F2，再把原本那幾筆選回來）。"""
    if not hasattr(res, "actions") or "標" not in str(getattr(res, "text", "")):
        return res

    def fix(runs):
        def go(app):
            app.edit_run_labels(runs, "T")
        return go
    new = [(f"改 run {'、'.join(map(str, g[:3]))}{' …' if len(g) > 3 else ''} 的溫度…", fix(g)) for g in suspects(res.text, infos)[:most]]
    if new:
        res.actions = new + [a for a in res.actions or [] if a[0] not in {n[0] for n in new}]
    return res
