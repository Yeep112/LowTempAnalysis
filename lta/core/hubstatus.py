"""給 Yeep Hub 卡片看的「即時數據」（yeep-core 1.1.0 新增；格式見 Yeep112/YeepHub 的 docs/integration.md）。

每個軟體自己覆蓋寫一份小 JSON，Yeep Hub 打開、視窗回到前面時讀（不輪詢，離線也看得到上次的）：

  Windows  %LOCALAPPDATA%\\Yeep\\status\\<id>.json
  Mac      ~/Library/Application Support/Yeep/status/<id>.json
  其他     $XDG_DATA_HOME（或 ~/.local/share）/Yeep/status/<id>.json
  環境變數 YEEPHUB_STATUS_DIR 可以改位置（測試一定要設，不然會寫到使用者真的 Yeep Hub）。

    from yeep_core import hubstatus
    hubstatus.write("magictool", [("樣品", "18 片"), ("蝕刻速率", "1.2 nm/s", "info")],
                    line="最近一次蝕刻：P038", context={"sample": "P038"})

- items 最多 6 個（label 12 字、value 24 字）、line 80 字、context 最多 8 個（key 小寫英文／數字／底線、值 80 字）：超過的截掉，
  跟 Yeep Hub 讀的時候的限制一樣。tone：good、warn、bad、info。
- 先寫暫存檔再換名（Yeep Hub 不會讀到寫一半的）。`write` 任何錯誤都吞掉回傳 None：給卡片看的東西不能讓軟體本身壞掉。
- 卡片在別人看得到的螢幕上：金額、樣品名這類要不要寫，由軟體自己決定（例如設定裡的開關）。
- 依賴：只用標準函式庫（json、os、re、sys、time）；不 import yeep_core 的其他模組，單獨複製也能用。
"""
from __future__ import annotations

import json
import os
import re
import sys
import time

MAX_ITEMS = 6
MAX_CONTEXT = 8
TONES = ("good", "warn", "bad", "info")
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")
_KEY = re.compile(r"^[a-z][a-z0-9_]{0,23}$")


def status_dir() -> str:
    env = os.environ.get("YEEPHUB_STATUS_DIR")
    if env:
        return env
    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "Yeep", "status")
    if sys.platform == "darwin":
        return os.path.join(os.path.expanduser("~"), "Library", "Application Support", "Yeep", "status")
    return os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share"),
                        "Yeep", "status")


def _text(v, n) -> str:
    s = " ".join(str(v if v is not None else "").split())
    return s if len(s) <= n else s[:n - 1] + "…"


def item(label, value, tone=None) -> dict:
    out = {"label": _text(label, 12), "value": _text(value, 24)}
    if tone in TONES:
        out["tone"] = tone
    return out


def build(items, line="", context=None, now=None, meta=None) -> dict:
    """組出要寫的內容。items 是 (label, value) 或 (label, value, tone) 或 dict。
    meta（1.6.0）：{"msg": 認得的訊息格式, "core": yeep-core 版本}（yeepmsg.stamp() 給的），Yeep Hub 體檢比對用；只收字串和整數。"""
    rows = []
    for it in list(items or [])[:MAX_ITEMS]:
        if isinstance(it, dict):
            rows.append(item(it.get("label"), it.get("value"), it.get("tone")))
        else:
            rows.append(item(*tuple(it)[:3]))
    data = {"updated": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now if now is not None else time.time())),
            "items": rows, "line": _text(line, 80)}
    ctx = {}
    for k, v in (context or {}).items():
        if len(ctx) >= MAX_CONTEXT:
            break
        if isinstance(k, str) and _KEY.match(k) and v not in (None, ""):
            ctx[k] = _text(v, 80)
    if ctx:
        data["context"] = ctx
    m = {k: v for k, v in (meta or {}).items() if k in ("msg", "core") and isinstance(v, (int, str)) and len(str(v)) <= 20}
    if m:
        data["yeep"] = m
    return data


def write(app_id, items, line="", context=None, base=None, now=None, meta=None):
    """寫 <base>/<app_id>.json；成功回傳路徑，任何錯誤回傳 None。"""
    try:
        if not _ID.match(str(app_id)):
            return None
        d = base or status_dir()
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, f"{app_id}.json")
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(build(items, line, context, now, meta), f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
        return path
    except Exception:  # noqa: BLE001 — 給卡片看的，壞了也不能影響軟體
        return None


def read(app_id, base=None):
    """讀回來（測試、除錯用）；沒有或壞掉回傳 None。"""
    try:
        path = os.path.join(base or status_dir(), f"{app_id}.json")
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None
