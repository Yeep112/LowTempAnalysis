"""量測中的那一筆：已經量多久、還要多久、預計幾點量完（使用者 2026-12-16）。

只用資料庫裡已經有的東西，不碰量測程式：
  · 開始時間：qcodes runs 表的 run_timestamp
  · 目前的點數：結果表的筆數（每次重新讀資料庫都會更新）
  · 總點數（照這個順序找）：
      1. qcodes 的 run_description 有 shapes（doNd / dond、datasaver 有 set_shapes 時會存）
      2. 手動設定（量測中標籤按右鍵「這筆總共幾點…」，存在這個資料庫的設定裡）
      3. 前一筆「同樣的量測」（同一種實驗名稱、同樣的掃描軸，而且量完了）的點數
     都沒有 → 只顯示已量多久、速度
  · 速度：最近幾次重新讀資料庫之間的點數變化（停下來等溫度之類的不會讓估計亂跳太久）；
    最近的不夠（剛開始、點數沒變）就用「目前點數 ÷ 已經量的時間」
"""
from __future__ import annotations

import json
import time
from datetime import datetime


def shape_points(desc_text):
    """run_description（JSON）的 shapes → 總點數（取第一個有 shape 的量測值；沒有 → None）。"""
    try:
        desc = json.loads(desc_text) if isinstance(desc_text, str) else (desc_text or {})
        shapes = desc.get("shapes") or {}
    except Exception:
        return None
    best = None
    for _name, shp in shapes.items():
        try:
            n = 1
            for k in shp:
                n *= int(k)
        except (TypeError, ValueError):
            continue
        if n > 0 and (best is None or n > best):
            best = n
    return best


def parse_start(text):
    """RunInfo.start（'2026-12-16 15:04:05'，本機時間）→ time.time() 的秒數；看不懂 → None。"""
    try:
        return datetime.strptime(str(text), "%Y-%m-%d %H:%M:%S").timestamp()
    except (TypeError, ValueError):
        return None


def fmt_dur(s):
    """秒 → 「45 s」「12 m」「1 h 05 m」「2 d 3 h」。"""
    if s is None or s != s:
        return "?"
    s = max(0, int(round(float(s))))
    if s < 60:
        return f"{s} s"
    m = s // 60
    if m < 60:
        return f"{m} m"
    h, m = divmod(m, 60)
    if h < 48:
        return f"{h} h {m:02d} m"
    d, h = divmod(h, 24)
    return f"{d} d {h} h"


def rate_from(history, n_now, elapsed, window=600.0):
    """每秒幾點。history：[(時間, 點數), …]（舊的在前）。最近 window 秒內、至少隔 20 秒、點數有增加 → 用最近的；
    否則用 n_now / elapsed。回傳 (速度, 怎麼算的)。"""
    pts = [(t, n) for t, n in (history or []) if t is not None and n is not None]
    if len(pts) >= 2:
        t1, n1 = pts[-1]
        old = [(t, n) for t, n in pts if t1 - t <= window and t1 - t >= 20 and n < n1]
        if old:
            t0, n0 = old[0]
            return (n1 - n0) / (t1 - t0), f"最近 {fmt_dur(t1 - t0)} 的速度"
    if elapsed and elapsed > 0 and n_now > 0:
        return n_now / elapsed, "從開始到現在的平均速度"
    return None, ""


def estimate(n_now, t_start, total=None, history=None, now=None, total_how=""):
    """回傳 dict：elapsed、rate（點 / 秒）、rate_how、total、total_how、frac（0–1 或 None）、remaining（秒或 None）、
    finish（預計量完的時間 time.time() 或 None）、text（一行）、detail（滑鼠提示用的幾行）。"""
    now = time.time() if now is None else float(now)
    elapsed = (now - t_start) if t_start else None
    rate, rate_how = rate_from(history, n_now, elapsed)
    frac = remaining = finish = None
    if total and total > 0:
        frac = min(max(n_now / total, 0.0), 1.0)
        if rate and rate > 0:
            remaining = max(total - n_now, 0) / rate
            finish = now + remaining
    parts = []
    if frac is not None:
        parts.append(f"{frac * 100:.0f} %")
    if elapsed is not None:
        parts.append(f"已量 {fmt_dur(elapsed)}")
    if remaining is not None:
        when = time.strftime("%H:%M", time.localtime(finish))
        if remaining > 20 * 3600:
            when = time.strftime("%m/%d %H:%M", time.localtime(finish))
        parts.append(f"還要約 {fmt_dur(remaining)}（{when} 量完）")
    elif total is None and rate:
        parts.append("總點數不知道（右鍵設定）")
    detail = [f"目前 {n_now} 點" + (f" / 總共 {total} 點（{total_how}）" if total else "")]
    if rate:
        per = 1.0 / rate if rate > 0 else None
        detail.append(f"速度：{rate:.3g} 點 / 秒" + (f"（每點約 {per:.2g} 秒）" if per else "") + f"，{rate_how}")
    if t_start:
        detail.append("開始：" + time.strftime("%m/%d %H:%M:%S", time.localtime(t_start)))
    if finish:
        detail.append("預計量完：" + time.strftime("%m/%d %H:%M", time.localtime(finish)))
    if total is None:
        detail.append("不知道總點數：量測程式用 doNd / dond（或 datasaver 有 set_shapes）會自動知道；"
                      "或在這個標籤按右鍵「這筆總共幾點…」自己填，或先量完一筆同樣的量測")
    return dict(elapsed=elapsed, rate=rate, rate_how=rate_how, total=total, total_how=total_how, frac=frac,
                remaining=remaining, finish=finish, text="　".join(parts), detail="\n".join(detail))


def similar_total(runs, info):
    """前一筆「同樣的量測」（同一種實驗名稱、同樣的掃描軸、量完了）的點數 → (點數, 「照 run 57」)；沒有 → (None, "")。"""
    best = None
    for r in runs or []:
        if r.run_id >= info.run_id or r.duration_s != r.duration_s:      # 之後的、還沒量完的不算
            continue
        if r.kind == info.kind and list(r.setpoints) == list(info.setpoints) and r.n_points > 0:
            if best is None or r.run_id > best.run_id:
                best = r
    if best is None:
        return None, ""
    return best.n_points, f"照 run {best.run_id}（同樣的量測）"
