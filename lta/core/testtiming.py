"""自我測試的計時：每一項花多久、最花時間的幾項、預計還要幾分鐘。（Magic Tool 和 LowTempAnalysis 共用，見 docs/shared-code.md）

一個「狀態」（new_state()）記這次跑的每一段；可以巢狀（外層「自己花的時間」扣掉裡面各段）：

  st = new_state()
  reset(st, log=print, hist=load_times(路徑))     開始；hist = 上次通過的完整測試每一項花多久（沒有就不猜時間）
  t0 = begin(st) … end(st, "check:讀檔", t0, "讀檔")   一段做完：記下來，必要時印「…預計還要約 N 分鐘」
  timed(st, fn, key, label)                       把函式包上計時（裝飾器用）
  lap(st, key, label) … lap_end(st)               一大段測試裡面「從這裡開始是下一段」（不用重新縮排程式）
  slowest(st["rec"], 5) / summary_lines(st["rec"]) 最花時間的 5 項（用自己花的時間；同名的加起來）
  save_times(路徑, st["rec"], 版本) / load_times(路徑)

預計時間 eta_minutes：上次各項時間加起來，扣掉這次已經做完的那些項目上次花的時間，再乘這次比上次快或慢多少（0.5 ～ 2 倍）。

依賴：只用標準函式庫（os、json、time、functools）；能在 Python 3.9 跑。這個檔案兩個 repo 要一模一樣（改了照 docs/shared-code.md 兩邊都記）。
"""
from __future__ import annotations

import functools
import json
import os
import time

ETA_EVERY_S = 45                            # 最多每 45 秒印一次「預計還要約 N 分鐘」


def new_state():
    return {"on": False, "log": None, "t0": 0.0, "hist": {}, "total": 0.0, "done": 0.0, "last": 0.0,
            "stack": [], "rec": [], "every": ETA_EVERY_S, "lap": None}


def reset(st, log=None, hist=None, every_s=ETA_EVERY_S):
    hist = dict(hist or {})
    now = time.perf_counter()
    st.update(on=True, log=log, t0=now, hist=hist, total=float(sum(hist.values())), done=0.0, last=now,
              stack=[], rec=[], every=every_s, lap=None)


def eta_minutes(total_hist, done_hist, elapsed):
    """還要幾分鐘；沒有上次的紀錄 → None。"""
    if total_hist <= 0:
        return None
    left = max(0.0, total_hist - done_hist)
    speed = (elapsed / done_hist) if done_hist > 30 else 1.0
    speed = max(0.5, min(2.0, speed))
    return left * speed / 60.0


def eta_text(minutes):
    if minutes is None:
        return ""
    if minutes < 1:
        return "不到 1 分鐘"
    return f"約 {minutes:.0f} 分鐘"


def fmt_dur(s):
    if s < 10:
        return f"{s:.1f} 秒"
    s = int(round(s))
    return f"{s // 60} 分 {s % 60:02d} 秒" if s >= 60 else f"{s} 秒"


def begin(st):
    st["stack"].append(0.0)
    return time.perf_counter()


def end(st, key, t0, label=None):
    """一段做完：記下花了多久（own = 不含裡面其他段的時間），需要時印「預計還要約 N 分鐘」。"""
    if not st["on"] or not st["stack"]:
        return
    dt = time.perf_counter() - t0
    child = st["stack"].pop()
    if st["stack"]:
        st["stack"][-1] += dt
    own = max(0.0, dt - child)
    st["rec"].append((key, dt, own, label or key))
    st["done"] += st["hist"].get(key, 0.0)
    now = time.perf_counter()
    if st["log"] and st["total"] > 0 and now - st["last"] >= st["every"]:
        st["last"] = now
        m = eta_minutes(st["total"], st["done"], now - st["t0"])
        if m is not None:
            st["log"](f"    …測試進行中（剛做完：{(label or key)[:30]}）預計還要{eta_text(m)}")


def timed(st, fn, key=None, label=None):
    """把函式包上計時（st["on"] 時才記）。"""
    @functools.wraps(fn)
    def w(*a, **k):
        t0 = begin(st) if st["on"] else None
        try:
            return fn(*a, **k)
        finally:
            if t0 is not None:
                end(st, key or fn.__name__, t0, label)
    return w


def lap(st, key, label=None):
    """一大段測試裡「從這裡開始是下一段」：先結束上一段（有的話），再開始新的一段。"""
    lap_end(st)
    if st["on"]:
        st["lap"] = (key, label or key, begin(st))


def lap_end(st):
    cur = st.get("lap")
    if cur is not None:
        st["lap"] = None
        end(st, cur[0], cur[2], cur[1])


def slowest(rec, n=5):
    """→ [(花多久 秒, 說明)]：最花時間的 n 項（用自己花的時間，不含裡面其他段；同名的加起來）。"""
    agg = {}
    for key, _dt, own, label in rec:
        a = agg.setdefault(key, [0.0, label])
        a[0] += own
    return sorted(((v[0], v[1]) for v in agg.values()), key=lambda t: -t[0])[:n]


def summary_lines(rec, n=5):
    """結束時印的幾行：「最花時間的 5 項」（花多久、佔全部幾 %）。沒有紀錄 → []。"""
    top = slowest(rec, n)
    if not top:
        return []
    tot = sum(o for _k, _d, o, _l in rec)
    out = [f"最花時間的 {n} 項（不含裡面其他測試的時間；看哪幾項最值得加快）："]
    for i, (sec, label) in enumerate(top, 1):
        pct = f"，佔 {sec / tot * 100:.0f}%" if tot > 0 else ""
        out.append(f"  {i}. {fmt_dur(sec)}{pct}　{label}")
    out.append(f"  （全部 {fmt_dur(tot)}）")
    return out


def load_times(path):
    """上次存的每一項時間 {key: 秒}；讀不到 → {}。也讀得懂舊格式（直接是 {名稱: 秒, "_total": …}）。"""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(d, dict):
        return {}
    items = d.get("items") if isinstance(d.get("items"), dict) else {k: v for k, v in d.items() if not str(k).startswith("_")}
    return {str(k): float(v) for k, v in items.items() if isinstance(v, (int, float))}


def save_times(path, rec, version=""):
    items = {}
    for key, _dt, own, _label in rec:
        items[key] = round(items.get(key, 0.0) + own, 2)
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "version": version,
                       "total": round(sum(items.values()), 1), "items": items}, f, ensure_ascii=False, indent=0)
    except OSError:
        pass
