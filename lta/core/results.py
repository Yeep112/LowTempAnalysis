"""分析結果檔（*.mtres.json，格式 magic-sample-result，schema 2）。

按「存圖」或「CSV」時可以順便存一份，記下「這個結果是怎麼來的」（provenance），
之後 Magic Tool 等其他軟體可以讀進樣品紀錄。欄位說明：docs/data-format.md。

    {
      "format": "magic-sample-result",
      "schema": 2,
      "created": "2026-12-07T10:45:12+08:00",
      "provenance": {
        "app": "LowTempAnalysis", "app_version": "2.43.0", "user": "顯示名稱",
        "db_path": "D:\\\\data\\\\...\\\\X001.db",
        "run_id": 153, "qcodes_guid": "aaaaaaaa-0000-...",      ← 第一筆
        "runs": [{"run_id": 153, "qcodes_guid": "..."}, ...],    ← 全部（多筆分析）
        "params": {...完整分析參數...}
      },
      "analysis": {"name": "切換電流 Ic vs B（磁場）", "category": "2D"},
      "results": {"cards": [{"label": "Ic+ 最大", "value": "1.28 mA"}], "text": "..."},
      "files": {"figure": "xxx.png", "csv": "xxx.csv"}
    }

舊的 schema 1（沒有 provenance）讀得到：read() 會補上空的 provenance。
"""
from __future__ import annotations

import json
import math
import os
import time

from .common import safe_name

FORMAT = "magic-sample-result"
SCHEMA = 2
EXT = ".mtres.json"
APP = "LowTempAnalysis"
TEXT_LIMIT = 20000                 # 結果文字最多存這麼多字（太長的表格不用整段放進來）


def _plain(v, depth=0):
    """轉成 JSON 可以存的值（numpy 數字、tuple、set、NaN…）。"""
    if depth > 8:
        return str(v)
    if v is None or isinstance(v, (bool, str)):
        return v
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if hasattr(v, "item") and callable(getattr(v, "item")) and getattr(v, "ndim", 1) == 0:
        try:
            return _plain(v.item(), depth + 1)
        except Exception:
            return str(v)
    if isinstance(v, dict):
        return {str(k): _plain(x, depth + 1) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [_plain(x, depth + 1) for x in v]
    if hasattr(v, "tolist"):
        try:
            return _plain(v.tolist(), depth + 1)
        except Exception:
            return str(v)
    return str(v)


def _now_iso():
    t = time.time()
    off = -time.altzone if time.localtime(t).tm_isdst and time.daylight else -time.timezone
    sign = "+" if off >= 0 else "-"
    off = abs(off)
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(t)) + f"{sign}{off // 3600:02d}:{off % 3600 // 60:02d}"


def build(analysis, category, runs, db_path, params, cards=(), text="", files=None, user="", app_version="",
          preset=None, spikes=None, repairs=None, steps=None):
    """組出一份 schema 2 的結果。runs：[(run_id, guid), ...]（第一筆是主要的）。
    preset：用了哪個「☰ 組合」（v2.68.0，可有可無）：{"name": 組合名稱, "changed": [套用後又改過的參數]}。"""
    runs = [(int(r), str(g or "")) for r, g in runs]
    prov = {"app": APP, "app_version": str(app_version or ""), "user": str(user or ""),
            "db_path": str(db_path or ""),
            "run_id": runs[0][0] if runs else None,
            "qcodes_guid": runs[0][1] if runs else "",
            "runs": [{"run_id": r, "qcodes_guid": g} for r, g in runs],
            "params": _plain(dict(params or {}))}
    if spikes:                                      # v2.72.0：⌫ 移除的跳點 {run_id: {通道: [[第幾點, 掃描值], …]}}
        prov["removed_points"] = _plain({str(r): v for r, v in spikes.items() if v})
    if repairs:                                     # v2.139.0：⌫ 修 noise（平滑、直線補、接回去）：raw = 修在原始資料、figure_only = 只改圖
        prov["manual_repairs"] = _plain(repairs)
    if steps is not None:                           # v2.195.0：「🧪 資料處理」當時做了哪些（[] = 沒有處理）；以前沒記，重畫時用的是現在的處理
        prov["steps"] = _plain(list(steps))
    if preset and preset.get("name"):
        prov["preset"] = {"name": str(preset["name"]), "changed": [str(k) for k in (preset.get("changed") or [])]}
    text = str(text or "")
    return {"format": FORMAT, "schema": SCHEMA, "created": _now_iso(), "provenance": prov,
            "analysis": {"name": str(analysis or ""), "category": str(category or "")},
            "results": {"cards": [{"label": str(k), "value": str(v)} for k, v in (cards or ())],
                        "text": text[:TEXT_LIMIT] + ("…" if len(text) > TEXT_LIMIT else "")},
            "files": {k: os.path.basename(str(v)) for k, v in (files or {}).items() if v}}


def default_name(runs, analysis, exp_name=""):
    """檔名：<量測描述>_run153_<分析>.mtres.json（多筆：run153-160）。"""
    ids = sorted(int(r) for r, _g in runs)
    rid = f"run{ids[0]}" if len(ids) == 1 else f"run{ids[0]}-{ids[-1]}" if ids else "run"
    parts = [p for p in (str(exp_name or "").split(",")[0].strip(), rid,
                         "".join(str(analysis or "").split("（")[0].split())) if p]
    return safe_name("_".join(parts))[:120] + EXT


def unique_path(folder, name):
    """同名就加 (2)、(3)…，不會蓋掉舊檔。"""
    base = name[:-len(EXT)] if name.endswith(EXT) else os.path.splitext(name)[0]
    p = os.path.join(folder, base + EXT)
    k = 2
    while os.path.exists(p):
        p = os.path.join(folder, f"{base} ({k}){EXT}")
        k += 1
    return p


def write(folder, data, name=None):
    """寫到資料夾（不存在就建立），回傳檔案路徑。"""
    os.makedirs(folder, exist_ok=True)
    p = unique_path(folder, name or "result" + EXT)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
    os.replace(tmp, p)
    return p


def read(path):
    """讀結果檔（schema 1 或 2），回傳 schema 2 形式的 dict；不是結果檔 → ValueError。"""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or data.get("format") not in (FORMAT, None) or "schema" not in data:
        raise ValueError(f"不是結果檔：{os.path.basename(path)}")
    sch = int(data.get("schema") or 1)
    if sch > SCHEMA:
        raise ValueError(f"結果檔是較新的 schema {sch}（這一版只認得到 {SCHEMA}），請先更新軟體")
    if sch == 1:                                   # 舊格式：沒有 provenance → 補空的，其他照原樣
        data = dict(data)
        data.setdefault("provenance", {})
        data.setdefault("analysis", {})
        data.setdefault("results", {})
        data.setdefault("files", {})
    prov = data.setdefault("provenance", {})
    for k, v in (("app", ""), ("app_version", ""), ("user", ""), ("db_path", ""), ("run_id", None),
                 ("qcodes_guid", ""), ("runs", []), ("params", {})):
        prov.setdefault(k, v)
    data["schema_read"] = sch
    return data
