"""算好的掃描範圍記在這台電腦上（v2.77.0，使用者 2026-12-18「大資料庫只讀需要的部分」）。

清單的「掃描範圍」「I 範圍」「B 範圍」要讀過每一筆資料才知道；以前每次開資料庫都在背景全部讀一遍，
大的資料庫（幾千筆、放在網路磁碟）在舊電腦上會拖很久。現在算好的照「GUID ＋ 點數」記在使用者資料夾，
下次開同一個資料庫（或它的複本）直接用，不用再讀資料。點數變了（量測中、續量）就重算。

v2.165.0：資料體檢（清單的「△」）、是不是空的也一起記（"extra"）：以前每次開檔為了這兩樣還是整個讀一遍。舊版讀到會略過。

v2.185.0：2D 磁場圖的偏移（"shift"：中心、誤差、和哪幾張比）也一起記。

v2.206.0：體檢也記是第幾版的檢查（"c"）。檢查多了新的項目 → 以前記的體檢不算，背景重看一次（範圍、偏移照用）；不然以前開過的資料庫永遠看不到新的提醒。

檔案：<使用者資料夾>/range_cache/<資料庫路徑的雜湊>.json；只放範圍、偏移的數字和體檢的說明文字，不放量測資料。"""
from __future__ import annotations

import hashlib
import json
import os
import threading

VERSION = 2          # v2.89.1：帶前綴的單位（nA…）換成 SI，以前算好的範圍作廢
CHECKS = 4           # 資料體檢（health.data_checks）多了、改了檢查的項目就 +1。2：沒掃到 Ic、電壓平掉、超出量程（v2.206.0）；3：R(T)、霍爾、轉移曲線的量程滿了（v2.207.0）；4：不是 I–V 的色圖量程滿了（v2.213.0）
MAX_ENTRIES = 20000
_LOCK = threading.Lock()


def _dir(create=True):
    """自我測試時（LTA_SELFTEST）不寫到使用者的資料夾：只用 LTA_RANGE_CACHE_DIR（測試自己的暫存資料夾）。"""
    from . import paths as P
    d = os.environ.get("LTA_RANGE_CACHE_DIR")
    if not d:
        if os.environ.get("LTA_SELFTEST"):
            raise OSError("自我測試不寫範圍快取")
        d = os.path.join(P.user_dir(create=create), "range_cache")
    if create:
        os.makedirs(d, exist_ok=True)
    return d


def path_for(db_path, create=True):
    key = hashlib.sha1(os.path.abspath(str(db_path)).lower().encode("utf-8")).hexdigest()[:16]
    return os.path.join(_dir(create), key + ".json")


def _key(info):
    g = str(getattr(info, "guid", "") or "")
    sig = str(getattr(info, "chan_sig", "") or "")              # v2.130.0：🔌 指定通道改了 → 名稱、單位都不同，重算
    return f"{g or 'run' + str(info.run_id)}:{int(info.n_points)}" + (":" + hashlib.sha1(sig.encode("utf-8")).hexdigest()[:8] if sig else "")


def _tup(v):
    """JSON 讀回來是 list → 和 compute_ranges 一樣的 (最小, 最大, 路徑)。"""
    if isinstance(v, list) and len(v) in (4, 5):                # v2.150.0：2D 的快軸多一個「一條幾點」；每一條不一樣多的再多一個「幾條」（v2.218.0）
        return (float(v[0]), float(v[1]), [float(x) for x in (v[2] or [])], *(int(x) for x in v[3:5]))
    if isinstance(v, list) and len(v) == 3:
        return (float(v[0]), float(v[1]), [float(x) for x in (v[2] or [])])
    if isinstance(v, list) and len(v) == 2:
        return (float(v[0]), float(v[1]))
    return None


def load(db_path):
    try:
        with open(path_for(db_path, create=False), encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("v") == VERSION and isinstance(data.get("runs"), dict):
            return data
    except (OSError, ValueError, TypeError):
        pass
    return {"v": VERSION, "runs": {}}


def get(cache, info):
    """記得的範圍 → dict（和 compute_ranges 一樣）；沒有 → None。"""
    raw = (cache or {}).get("runs", {}).get(_key(info))
    if not isinstance(raw, dict):
        return None
    out = {}
    for name, v in raw.items():
        t = _tup(v)
        if t is not None:
            out[name] = t
    return out


def put(cache, info):
    if info.ranges is None:
        return
    with _LOCK:
        cache.setdefault("runs", {})[_key(info)] = {n: [v[0], v[1], list(v[2]) if len(v) > 2 else []] + [int(x) for x in v[3:5]]
                                                    for n, v in info.ranges.items()}


def _same_checks(c, info):
    """以前那一版記的體檢還能不能用。第 4 版只多看「不是 I–V 的色圖」：其他的照舊用，不要整個資料庫重讀一次。"""
    return c == CHECKS or c == 3 and not (getattr(info, "is_2d", False) and "I→V" not in str(getattr(info, "mode_short", "") or ""))


def get_extra(cache, info):
    """記得的體檢 → {"tau": lock-in 時間常數或 None, "data": [說明…], "empty": 是不是一個點都沒有}；沒有記過、是以前那一版的檢查 → None。"""
    raw = (cache or {}).get("extra", {}).get(_key(info))
    if not isinstance(raw, dict) or not _same_checks(raw.get("c", 1), info) and not raw.get("e"):      # 一個點都沒有的不用重看
        return None
    tau = raw.get("t")
    return {"tau": float(tau) if isinstance(tau, (int, float)) else None,
            "data": [str(x) for x in raw.get("h") or []], "empty": bool(raw.get("e"))}


def put_extra(cache, info, tau=None, data=(), empty=False):
    with _LOCK:
        cache.setdefault("extra", {})[_key(info)] = {k: v for k, v in (("c", CHECKS), ("t", tau), ("h", list(data)), ("e", 1 if empty else 0)) if v}


def get_shift(cache, info):
    """記得的偏移 → field_shift.find 的 dict ＋ deps（算的時候用到的那幾筆的 _key）；沒有 → None。"""
    raw = (cache or {}).get("shift", {}).get(_key(info))
    if not isinstance(raw, dict) or not isinstance(raw.get("kind"), str):
        return None
    try:
        out = {k: float(raw[k]) for k in ("B0", "err", "moved", "at") if k in raw}
        out.update(kind=raw["kind"], deps=[str(d) for d in raw.get("deps") or []])
        if "side" in raw:
            out["side"] = int(raw["side"])
        if "run" in raw:
            out["run"] = tuple(int(r) for r in raw["run"])
        return out
    except (TypeError, ValueError):
        return None


def put_shift(cache, info, got, deps):
    with _LOCK:
        cache.setdefault("shift", {})[_key(info)] = dict({k: list(v) if isinstance(v, tuple) else v for k, v in got.items()}, deps=list(deps))


def save(db_path, cache):
    """寫回（太多筆時丟掉最早記的）；寫不進去不影響使用。"""
    try:
        with _LOCK:
            runs, extra, shift = cache.get("runs", {}), cache.get("extra", {}), cache.get("shift", {})
            for d in (runs, extra, shift):
                if len(d) > MAX_ENTRIES:
                    for k in list(d)[:len(d) - MAX_ENTRIES]:
                        d.pop(k, None)
            text = json.dumps({"v": VERSION, "db": os.path.abspath(str(db_path)), "runs": runs, "extra": extra, "shift": shift}, ensure_ascii=False)
        p = path_for(db_path)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, p)
        return True
    except (OSError, TypeError, ValueError):
        return False
