"""待同步摘要。（Magic Tool 和 LowTempAnalysis 共用，見 docs/shared-code.md）

每個軟體把自己還沒送出去的東西寫一份小摘要到 %LOCALAPPDATA%\\Yeep\\queues\\<軟體>.json
（network.json 旁邊；Mac：~/Library/Application Support/Yeep/queues），別的軟體讀得到，
所以任何一個軟體都看得到這台電腦全部待送的東西。摘要只有種類、時間、一句說明（不放內容、不放帳號）；
真正的待送清單還是各存各的（送的方法、帳號只有那個軟體有），要送 / 刪還是回到那個軟體做。

  write(app, items)            items：[{"kind": "Telegram 通知", "t": 秒（epoch）, "label": "run 153 量完了"}]；
                               內容沒變就不寫（回傳 False）；沒有東西就把摘要刪掉
  read(app) / read_all(exclude) 讀摘要；超過 STALE_SUMMARY_DAYS 天沒更新的不算（那個軟體可能已經不用了）
  oldest(items) / stale(items, now, days)   最舊那筆的時間、排超過 days 天的有幾筆
  remind_due(app, items, now, days)         該不該提醒「排太久了」：同一批（最舊那筆的時間一樣）只提醒一次
  stale_text(n, days) / recovered_text(sent, failed) / others_text(exclude)   狀態列、清單用的一句話
  parse_time("2026-12-11 13:05")            Magic Tool 待送清單的時間字串 → 秒

設定：環境變數 YEEP_QUEUES 可以指定別的資料夾（測試用）；沒指定就放在 netstate.mode_path() 旁邊。
依賴：只用標準函式庫（json、os、time）和同一個資料夾的 netstate；能在 Python 3.9 跑。
這個檔案兩個 repo 要一模一樣（改了照 docs/shared-code.md 兩邊都記）。
"""
from __future__ import annotations

import json
import os
import time

from . import netstate

APP_NAMES = {"lta": "LowTempAnalysis", "magic": "Magic Tool"}
STALE_DAYS = 7                  # 排超過 7 天還沒送出 → 提醒一次
STALE_SUMMARY_DAYS = 30         # 超過 30 天沒更新的摘要不算
MAX_ITEMS = 50                  # 摘要最多列 50 筆（筆數照實際的算）


def folder() -> str:
    p = os.environ.get("YEEP_QUEUES")
    if p:
        return p
    return os.path.join(os.path.dirname(os.path.abspath(netstate.mode_path())), "queues")


def _path(app, suffix=".json"):
    return os.path.join(folder(), f"{app}{suffix}")


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path, d):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def _clean(items):
    out = []
    for x in items or ():
        try:
            t = float(x.get("t") or 0)
        except (TypeError, ValueError):
            t = 0.0
        out.append({"kind": str(x.get("kind") or "")[:40], "t": t, "label": str(x.get("label") or "")[:120]})
    return out


def write(app, items, now=None) -> bool:
    """寫這個軟體的摘要（內容和上次一樣就不寫，回傳 False）。"""
    items = _clean(items)
    path = _path(app)
    if not items:
        if os.path.exists(path):
            try:
                os.remove(path)
                return True
            except OSError:
                return False
        return False
    old = _read_json(path)
    count = len(items)
    shown = sorted(items, key=lambda x: x["t"])[:MAX_ITEMS]
    if old.get("count") == count and old.get("items") == shown:
        return False
    return _write_json(path, {"app": app, "name": APP_NAMES.get(app, app), "count": count,
                              "updated": float(now if now is not None else time.time()), "items": shown})


def read(app, now=None):
    """這個軟體的摘要 {"name", "count", "items", "updated"}；沒有、太舊、壞掉 → None。"""
    d = _read_json(_path(app))
    if not d or not d.get("count"):
        return None
    now = float(now if now is not None else time.time())
    try:
        if now - float(d.get("updated") or 0) > STALE_SUMMARY_DAYS * 86400:
            return None
    except (TypeError, ValueError):
        return None
    d["items"] = _clean(d.get("items"))
    d.setdefault("name", APP_NAMES.get(app, app))
    return d


def read_all(exclude=None, now=None):
    """這台電腦所有軟體的摘要 {app: 摘要}（exclude = 自己，不用再讀）。"""
    out = {}
    try:
        names = os.listdir(folder())
    except OSError:
        return out
    for n in sorted(names):
        if not n.endswith(".json") or n.endswith(".remind.json"):
            continue
        app = n[:-5]
        if app == exclude:
            continue
        d = read(app, now)
        if d:
            out[app] = d
    return out


def oldest(items):
    ts = [float(x.get("t") or 0) for x in items or () if x.get("t")]
    return min(ts) if ts else None


def stale(items, now=None, days=STALE_DAYS) -> int:
    now = float(now if now is not None else time.time())
    return sum(1 for x in items or () if x.get("t") and now - float(x["t"]) > days * 86400)


def remind_due(app, items, now=None, days=STALE_DAYS) -> bool:
    """有排超過 days 天的、而且這一批還沒提醒過 → True（並記下來，下次不再提醒）。
    「這一批」= 最舊那筆的時間：送掉了、換了一批新的又排太久，才會再提醒。"""
    now = float(now if now is not None else time.time())
    if not stale(items, now, days):
        return False
    first = oldest(items)
    path = _path(app, ".remind.json")
    d = _read_json(path)
    if d.get("oldest") == first:
        return False
    d["oldest"] = first
    d["at"] = now
    _write_json(path, d)
    return True


def stale_text(n, days=STALE_DAYS) -> str:
    return f"有 {n} 筆排了超過 {days} 天還沒送出"


def recovered_text(sent, failed=0) -> str:
    s = f"已連線，補送 {sent} 筆"
    if failed:
        s += f"、{failed} 筆送不出去"
    return s


def others_text(exclude=None, now=None) -> str:
    """「Magic Tool 有 2 筆待送」（別的軟體的；沒有就空字串）。"""
    parts = [f"{d['name']} 有 {d['count']} 筆待送" for d in read_all(exclude, now).values()]
    return "、".join(parts)


def parse_time(s):
    """"2026-12-11 13:05" → 秒（本機時間）；看不懂 → None。"""
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return time.mktime(time.strptime(str(s).strip(), fmt))
        except (ValueError, OverflowError):
            continue
    return None
