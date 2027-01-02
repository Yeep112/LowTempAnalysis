"""同一次量測的每一趟：run 幾到幾、平均 Ic、和第 1 趟差多少、量多久、哪幾趟溫度可能變了（v2.226.0，使用者 2027-01-02「這裡有一些量測時的細節 也可以放進分析軟體中」）。

掃場 notebook 量的時候會印這些；關掉 notebook 就看不到了。這裡從存下來的資料重算，以前量的也有。
"""
from __future__ import annotations

from datetime import datetime, timedelta

import numpy as np

MOVED = 0.025            # 整條差這麼多：溫度可能變了（和掃場 notebook 挑哪幾趟一起平均用的一樣）


def _span(infos):
    """這一趟從什麼時候到什麼時候 → (開始, 結束 or None)。"""
    a, b = [], []
    for i in infos:
        try:
            t = datetime.strptime(str(i.start)[:19], "%Y-%m-%d %H:%M:%S")
        except (ValueError, TypeError):
            continue
        d = getattr(i, "duration_s", None)
        a.append(t)
        b.append(t + timedelta(seconds=float(d)) if d is not None and np.isfinite(float(d)) else None)
    return (min(a) if a else None), (max(b) if b and all(b) else None)


def _long(t):
    m = int(round(t.total_seconds() / 60))
    return f"{m} 分" if m < 60 else f"{m // 60} 小時 {m % 60} 分"


def look(parts, done, line):
    """parts：還沒平均的每一條描線；done：這一次量測（rounds.Set）；line(q) = 那一條 Ic。
    → [dict(nth, runs, mean, off = 和第 1 趟差幾成（同一個磁場比）, a, b = 什麼時候)…]；不到兩趟 → []。"""
    rows, base = [], {}
    for nth, ids in enumerate(done.passes, 1):
        mine = [q for q in parts if q["run"] in ids]
        if not mine:
            continue
        vals, ratio = [], []
        for q in mine:
            y = np.asarray(line(q), float)
            vals.append(float(np.nanmean(y)) if np.isfinite(y).any() else np.nan)
            old = base.setdefault(q["side"], (q["B"], y))
            near = np.abs(q["B"][:, None] - old[0][None]).argmin(axis=1)
            with np.errstate(invalid="ignore", divide="ignore"):
                r = y / old[1][near]
            r = r[np.isfinite(r)]
            ratio.append(float(np.median(r)) - 1 if len(r) > 3 else np.nan)
        a, b = _span([q["it"].info for q in mine])
        rows.append(dict(nth=nth, runs=sorted({int(q["run"]) for q in mine}), mean=float(np.nanmean(vals)) if np.isfinite(vals).any() else np.nan,
                         off=float(np.nanmean(ratio)) if np.isfinite(ratio).any() else np.nan, a=a, b=b, fields=max(int(np.isfinite(line(q)).sum()) for q in mine)))
    if len(rows) < 2:
        return []
    mid = float(np.nanmedian([r["off"] for r in rows])) if any(np.isfinite(r["off"]) for r in rows) else 0.0      # 和中間那一趟比：第 1 趟自己溫度還沒穩的話，不能怪後面的
    for r in rows:
        r["moved"] = bool(np.isfinite(r["off"]) and abs(r["off"] - mid) > MOVED)
    return rows


def words(rows, fs, unit, table, way=""):
    """每一趟一列（table：把一格一格排整齊的函式）。"""
    if not rows:
        return []
    a, b = rows[0]["a"], rows[-1]["b"]
    when = f"，{a:%m-%d %H:%M} → {b:%m-%d %H:%M}，{_long(b - a)}" if a and b else ""
    out = [f"{way + '，' if way else ''}這次量測的每一趟（{len(rows)} 趟{when}）："]
    body = [["趟", "run", f"平均 Ic ({unit})", "和第 1 趟差", "量多久", ""]]
    for n, r in enumerate(rows):
        gap = r["a"] - rows[n - 1]["b"] if n and r["a"] and rows[n - 1]["b"] else None
        note = "⚠ 溫度可能變了" if r["moved"] else ""
        if gap is not None and gap > timedelta(minutes=5):
            note += ("，" if note else "") + f"和上一趟隔 {_long(gap)}"
        body.append([str(r["nth"]), "、".join(map(str, r["runs"])), f"{r['mean'] / fs:.4g}" if np.isfinite(r["mean"]) else "—", "—" if n == 0 or not np.isfinite(r["off"]) else f"{100 * r['off']:+.1f} %",
                     _long(r["b"] - r["a"]) if r["a"] and r["b"] else "還在量", note])
    out += ["  " + t.rstrip() for t in table(body)]
    bad = [r for r in rows if r["moved"]]
    if bad:
        out.append(f"  第 {'、'.join(str(r['nth']) for r in bad)} 趟和其他趟差 {100 * MOVED:.1f} % 以上：不放進來平均比較準（上面的「只選溫度沒變的」）")
    return out


def button(each, runs):
    """有幾趟溫度變了 → 一鍵只選其他的（each：每個掃場方向的 look；runs：現在選的）；沒有、或有一個方向全部都變了 → []。"""
    bad = {i for rows in each for r in rows if r["moved"] for i in r["runs"]}
    if not bad or any(all(r["moved"] for r in rows) for rows in each):
        return []
    return [("只選溫度沒變的", lambda app: app.select_run_ids([i for i in runs if int(i) not in bad]))]
