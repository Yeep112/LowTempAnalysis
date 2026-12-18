"""🌡 冷凍機 log（v2.77.0，使用者 2026-12-18，學 pyplotter、Lake Shore MeasureLINK 的 chart recorder）。

讀 BlueFors 控制軟體存的 log（每天一個資料夾，例如 24-12-17\\CH6 T 24-12-17.log、maxigauge 24-12-17.log），
看每一筆量測時冷凍機的實際溫度、穩不穩（平均 ± 標準差、量測中漂了多少）。只讀檔案、不改；不用網路。

格式（BlueFors LD / XLD 預設）：
    溫度、電阻：CHn T yy-mm-dd.log、CHn R yy-mm-dd.log，每行「dd-mm-yy,HH:MM:SS,數值」
    壓力：      maxigauge yy-mm-dd.log，每行「dd-mm-yy,HH:MM:SS,CH1,名稱,開,數值,狀態,…,CH2,…」
    流量：      Flowmeter yy-mm-dd.log，每行「dd-mm-yy,HH:MM:SS,數值」
通道預設名稱：CH1 50K、CH2 4K、CH3 磁鐵、CH5 Still、CH6 MXC（每台不一樣，介面可以改）。"""
from __future__ import annotations

import math
import os
import re
from datetime import datetime, timedelta

import numpy as np

DEFAULT_NAMES = {"1": "50K", "2": "4K", "3": "磁鐵", "5": "Still", "6": "MXC"}
DEFAULT_MAIN = "6"
_DAY_DIR = re.compile(r"^(\d{2})-(\d{2})-(\d{2})$")
_CACHE = {}
_CACHE_MAX = 40


def day_folders(root):
    """{日期: 資料夾}；root 底下的 yy-mm-dd 資料夾（也接受直接選到某一天的資料夾）。"""
    out = {}
    if not root or not os.path.isdir(root):
        return out
    m = _DAY_DIR.match(os.path.basename(os.path.normpath(root)))
    if m:
        out[_ymd(m)] = root
        root = os.path.dirname(os.path.normpath(root))
    try:
        names = os.listdir(root)
    except OSError:
        return out
    for n in names:
        m = _DAY_DIR.match(n)
        if m and os.path.isdir(os.path.join(root, n)):
            out[_ymd(m)] = os.path.join(root, n)
    return out


def _ymd(m):
    return f"20{m.group(1)}-{m.group(2)}-{m.group(3)}"


def channels(root):
    """log 裡有哪些溫度通道：["1", "2", "6", …]。"""
    found = set()
    for folder in list(day_folders(root).values())[-5:]:
        try:
            for n in os.listdir(folder):
                m = re.match(r"^CH(\d+) T ", n)
                if m:
                    found.add(m.group(1))
        except OSError:
            pass
    return sorted(found, key=int)


def _parse_time(d, t):
    """「17-12-24」「13:05:22」→ epoch 秒（電腦的時區，和 qcodes 的 run_timestamp 一樣）。"""
    try:
        dd, mm, yy = d.strip().split("-")
        hh, mi, ss = t.strip().split(":")
        return datetime(2000 + int(yy), int(mm), int(dd), int(hh), int(mi), int(float(ss))).timestamp()
    except (ValueError, TypeError):
        return None


def _read_file(path, kind):
    """一個 log 檔 → (時間陣列, 數值陣列)；maxigauge 回傳 {通道: (t, v)}。有快取（照修改時間）。"""
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = (path, kind)
    hit = _CACHE.get(key)
    if hit and hit[0] == (st.st_mtime, st.st_size):
        return hit[1]
    ts, vs, pres = [], [], {}
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                parts = line.strip().split(",")
                if len(parts) < 3:
                    continue
                t = _parse_time(parts[0], parts[1])
                if t is None:
                    continue
                if kind == "pressure":
                    rest = parts[2:]
                    for k in range(0, len(rest) - 5, 6):
                        ch = rest[k].strip()
                        try:
                            v = float(rest[k + 3])
                        except (ValueError, IndexError):
                            continue
                        pres.setdefault(ch, ([], []))
                        pres[ch][0].append(t)
                        pres[ch][1].append(v)
                else:
                    try:
                        v = float(parts[2])
                    except ValueError:
                        continue
                    ts.append(t)
                    vs.append(v)
    except OSError:
        return None
    if kind == "pressure":
        out = {ch: (np.array(a, float), np.array(b, float)) for ch, (a, b) in pres.items()}
    else:
        out = (np.array(ts, float), np.array(vs, float))
    if len(_CACHE) >= _CACHE_MAX:
        _CACHE.pop(next(iter(_CACHE)))
    _CACHE[key] = ((st.st_mtime, st.st_size), out)
    return out


def _days_between(t0, t1):
    d = datetime.fromtimestamp(t0).date() - timedelta(days=1)       # 前一天也看（log 的日期界線、時差）
    end = datetime.fromtimestamp(t1).date()
    while d <= end:
        yield d.strftime("%Y-%m-%d")
        d += timedelta(days=1)


def series(root, t0, t1, ch=DEFAULT_MAIN, kind="T"):
    """t0～t1（epoch 秒）之間的 (t, v)：kind = "T"（溫度 K）、"R"（電阻 Ω）、"P"（壓力，ch = "CH1"…）、"flow"。"""
    days = day_folders(root)
    ts, vs = [], []
    for d in _days_between(t0, t1):
        folder = days.get(d)
        if not folder:
            continue
        yymmdd = d[2:]
        if kind in ("T", "R"):
            name, k = f"CH{ch} {kind} {yymmdd}.log", "value"
        elif kind == "P":
            name, k = f"maxigauge {yymmdd}.log", "pressure"
        else:
            name, k = f"Flowmeter {yymmdd}.log", "value"
        got = _read_file(os.path.join(folder, name), k)
        if got is None:
            continue
        if k == "pressure":
            got = got.get(str(ch).upper(), (np.array([]), np.array([])))
        t, v = got
        m = (t >= t0) & (t <= t1)
        ts.append(t[m])
        vs.append(v[m])
    if not ts:
        return np.array([]), np.array([])
    t = np.concatenate(ts)
    v = np.concatenate(vs)
    order = np.argsort(t, kind="stable")
    return t[order], v[order]


def run_window(info, now=None):
    """一筆 run 量的時間（epoch 秒）：(開始, 結束)；量測中（沒有結束時間）→ 到現在。"""
    try:
        t0 = datetime.strptime(info.start, "%Y-%m-%d %H:%M:%S").timestamp()
    except (ValueError, TypeError, AttributeError):
        return None
    dur = getattr(info, "duration_s", float("nan"))
    if dur is None or not math.isfinite(dur):
        t1 = now if now is not None else datetime.now().timestamp()
    else:
        t1 = t0 + max(float(dur), 1.0)
    return t0, t1


def stats(t, v):
    """平均、標準差、最小、最大、量測中漂了多少（線性擬合的斜率 × 時間長度）、點數；沒有資料 → None。"""
    v = np.asarray(v, float)
    t = np.asarray(t, float)
    ok = np.isfinite(v) & np.isfinite(t)
    t, v = t[ok], v[ok]
    if v.size == 0:
        return None
    drift = 0.0
    if v.size >= 3 and t[-1] > t[0]:
        drift = float(np.polyfit(t - t[0], v, 1)[0] * (t[-1] - t[0]))
    return dict(mean=float(v.mean()), std=float(v.std()), min=float(v.min()), max=float(v.max()),
                drift=drift, n=int(v.size))


def fmt_T(x):
    """溫度 K → 好讀的字：12.3 mK、1.52 K。"""
    if x is None or not math.isfinite(x):
        return "—"
    a = abs(x)
    if a < 1:
        return f"{x * 1e3:.3g} mK"
    return f"{x:.4g} K"


def describe(root, info, ch=DEFAULT_MAIN, name=None):
    """清單下面那一行用：「🌡 MXC 12.3 mK ± 0.2 mK（漂 +0.5 mK）」；沒有 log → ""。"""
    w = run_window(info)
    if w is None or not root:
        return ""
    t, v = series(root, w[0], w[1], ch)
    s = stats(t, v)
    if s is None:
        return ""
    nm = name or DEFAULT_NAMES.get(str(ch), f"CH{ch}")
    txt = f"🌡 {nm} {fmt_T(s['mean'])} ± {fmt_T(s['std'])}"
    if abs(s["drift"]) > max(3 * s["std"], 1e-12) and s["n"] >= 3:
        txt += f"（量測中漂 {'+' if s['drift'] > 0 else ''}{fmt_T(s['drift'])}）"
    return txt


# ---------------------------------------------------------------- v2.82.0：第幾次降溫（改進清單第 30 項）
WARM_K = 50.0          # 4K 板一天裡最高溫超過這個 = 那天有回溫（或還沒降溫）


def cooldowns(root, ch="2", warm_K=WARM_K):
    """依 log 的 4K 板溫度（CH2）判斷每一次降溫：回傳 [(第幾次, 開始日期, 結束日期)]，日期是 "YYYY-MM-DD"。
    一天裡最低溫 < 10 K 算冷；前一天熱（或沒有 log）、這一天冷 → 新的一次降溫。只讀檔案，結果放在記憶體快取。"""
    key = ("cooldowns", os.path.normpath(str(root or "")), str(ch), float(warm_K))
    if key in _CACHE:
        return _CACHE[key]
    days = day_folders(root)
    out, cur, prev_cold, prev_day = [], None, False, None
    for d in sorted(days):
        got = _read_file(os.path.join(days[d], f"CH{ch} T {d[2:]}.log"), "value")
        if got is None or not len(got[1]):
            cold = False
        else:
            v = np.asarray(got[1], float)
            v = v[np.isfinite(v)]
            cold = bool(v.size) and float(v.min()) < 10.0 and not (float(v[0]) > warm_K and float(v[-1]) > warm_K)
        gap = prev_day is not None and (datetime.strptime(d, "%Y-%m-%d") - datetime.strptime(prev_day, "%Y-%m-%d")).days > 3
        if cold and (not prev_cold or gap):
            cur = [len(out) + 1, d, d]
            out.append(cur)
        elif cold and cur is not None:
            cur[2] = d
        prev_cold, prev_day = cold, d
    res = [tuple(x) for x in out]
    if len(_CACHE) >= _CACHE_MAX:
        _CACHE.pop(next(iter(_CACHE)))
    _CACHE[key] = res
    return res


def cooldown_of(start, cds):
    """run 的開始時間（"YYYY-MM-DD HH:MM:SS"）→ 第幾次降溫；不在任何一次裡 → None。"""
    day = str(start or "")[:10]
    for n, a, b in cds:
        if a <= day <= b:
            return n
    return None
