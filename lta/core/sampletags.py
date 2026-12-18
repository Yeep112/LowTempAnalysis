"""樣品的標籤：所有 Yeep 軟體共用（1.9.0，使用者 2026-12-18「標籤和 Magic Tool 共用，同一個樣品在兩個軟體看到一樣的標籤」）。

檔案：%LOCALAPPDATA%\\Yeep\\sample_tags.json（Mac：~/Library/Application Support/Yeep；YEEP_DATA 可以改位置，測試用）
內容：{"v": 1, "samples": {"P038": {"tags": ["論文", "降溫 2"], "t": 1734500000.0, "by": "LowTempAnalysis"}}}

做什麼
  key(樣品)                 樣品編號 → 存的 key（去空白、英文字母大寫：p038 和 P038 是同一個）
  get(樣品)                 這個樣品的標籤（沒有 → []）
  set_tags(樣品, 標籤, by)  整串換掉（空的 = 清掉）；回傳換之前的（給「復原」用）
  add(樣品, 標籤, by)       加上（已經有的不重複）
  remove(樣品, 標籤, by)    拿掉
  all_tags()                用過的標籤，用最多的在前面
  samples_with(標籤)        有這個標籤的樣品（標籤比對不分大小寫、可以只打一部分）
  parse(字串)               「論文, 降溫 2；#好」→ ["論文", "降溫 2", "好"]

兩個軟體同時開著：每次讀都看檔案的修改時間（別的軟體改了就重讀），寫的時候先讀最新的再改那一個樣品、寫 .tmp 再改名，
不會蓋掉另一個軟體剛改的別的樣品。只放樣品編號和標籤，不放量測資料。

依賴：只有標準函式庫（位置和 identity.folder() 一樣，自己算，單獨複製也能用）；Python 3.9 可以跑。
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
from pathlib import Path

FILE = "sample_tags.json"
MAX_TAG = 30
_LOCK = threading.Lock()
_cache = {"mtime": None, "path": None, "data": None}


def folder():
    """和 identity.folder() 一樣的位置（自己算：LowTempAnalysis 複製的是單一模組，旁邊沒有 yeep_core 的 identity）。"""
    env = os.environ.get("YEEP_DATA")
    if env:
        return Path(env)
    if os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "Yeep"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Yeep"
    return Path.home() / ".yeep"


def path():
    return folder() / FILE


def key(sample):
    s = re.sub(r"\s+", "", str(sample or ""))
    return re.sub(r"[A-Za-z]+", lambda m: m.group(0).upper(), s)


def parse(text):
    out = []
    for t in re.split(r"[,，、;；#\n]+", str(text or "")):
        t = t.strip()[:MAX_TAG]
        if t and t not in out:
            out.append(t)
    return out


def _clean(tags):
    out = []
    for t in tags or []:
        t = str(t).strip()[:MAX_TAG]
        if t and t not in out:
            out.append(t)
    return out


def _load():
    p = path()
    try:
        mt = p.stat().st_mtime
    except OSError:
        return {"v": 1, "samples": {}}
    if _cache["path"] == str(p) and _cache["mtime"] == mt and _cache["data"] is not None:
        return _cache["data"]
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or not isinstance(data.get("samples"), dict):
            data = {"v": 1, "samples": {}}
    except (OSError, ValueError):
        data = {"v": 1, "samples": {}}
    _cache.update(path=str(p), mtime=mt, data=data)
    return data


def _write(data):
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)
    try:
        _cache.update(path=str(p), mtime=p.stat().st_mtime, data=data)
    except OSError:
        _cache.update(data=None)


def get(sample):
    k = key(sample)
    if not k:
        return []
    ent = _load()["samples"].get(k) or {}
    return _clean(ent.get("tags"))


def set_tags(sample, tags, by=""):
    """整串換掉；回傳換之前的標籤。"""
    k = key(sample)
    if not k:
        return []
    with _LOCK:
        _cache["data"] = None                       # 寫之前一定讀最新的（另一個軟體可能剛改）
        data = _load()
        data = {"v": 1, "samples": dict(data.get("samples") or {})}
        old = _clean((data["samples"].get(k) or {}).get("tags"))
        new = _clean(tags)
        if new:
            data["samples"][k] = {"tags": new, "t": time.time(), "by": str(by or "")}
        else:
            data["samples"].pop(k, None)
        if new != old:
            _write(data)
    return old


def add(sample, tags, by=""):
    cur = get(sample)
    return set_tags(sample, cur + [t for t in _clean(tags) if t not in cur], by)


def remove(sample, tags, by=""):
    gone = set(_clean(tags))
    return set_tags(sample, [t for t in get(sample) if t not in gone], by)


def all_tags():
    cnt = {}
    for ent in _load()["samples"].values():
        for t in _clean((ent or {}).get("tags")):
            cnt[t] = cnt.get(t, 0) + 1
    return [t for t, _n in sorted(cnt.items(), key=lambda kv: (-kv[1], kv[0]))]


def samples_with(tag):
    want = str(tag or "").strip().lower()
    if not want:
        return []
    return sorted(k for k, ent in _load()["samples"].items()
                  if any(want in t.lower() for t in _clean((ent or {}).get("tags"))))


def all_samples():
    """{樣品: [標籤]}（給清單、測試）。"""
    return {k: _clean((ent or {}).get("tags")) for k, ent in _load()["samples"].items()}
