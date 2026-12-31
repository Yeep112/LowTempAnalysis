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


# ---------------------------------------------------------------- v2.183.0：兩筆之間樣品有沒有升到 Tc 以上（重複量零磁場時分第幾次降溫）
SAMPLE = "9"           # 樣品 holder（FSE）的溫度；沒有這個通道就用 🌡 視窗選的那一個
HOLE_S = 1800.0        # log 每分鐘一筆；空白超過半小時 = 看不出來（v2.184.0：不管隔多久。以前隔得久的允許空白兩成，10 小時裡少了 2 小時還說「沒有升溫」）
SCAN_DAYS, SCAN_S = 60, 6.0          # 一次最多看幾天、花幾秒（Synology 隨選同步：沒網路時一個檔可能卡好幾秒）


# 升到幾 K 以上算重新降溫。只有這幾種可以選（v2.184.0）：可以隨便填的話，AI 連線或別的程式一直換門檻重問，就猜得出 log 裡的溫度
ABOVE = {"8 K（NbSe₂、NbS₂…）": 8.0, "10 K（有 Nb）": 10.0, "20 K（有 NbN、NbTiN）": 20.0}


def above_of(choice):
    """選的門檻 → K；不在清單裡的一律當第一種。"""
    return ABOVE.get(choice, next(iter(ABOVE.values())))


def _infos(items):
    """選的每一筆；分成好幾筆量、接成一張的拆開來看（v2.219.0：不然兩段中間重新降溫過會寫成「沒有」）。"""
    from .beside import members
    return [q.info for it in items for q in members(it)]


def _inside(r, a, b):
    """r 之前重新降溫的話，a、b（各自可能是接起來的好幾筆）是不是不在同一次降溫裡。"""
    ids = [*getattr(a, "ids", (a,)), *getattr(b, "ids", (b,))]
    return min(ids) < r <= max(ids)


def between(items, pairs=()):
    """選了好幾張磁場圖：中間有沒有重新降溫 → 幾行字；pairs = [(正電流的 run, 負電流的 run)…]：一對裡面隔了一次降溫的要特別提醒（v2.184.0；使用者 2026-12-28 同意兩次）。只寫有／沒有／看不出來和 run 編號，沒有 log 就什麼都不寫。"""
    warm = getattr(getattr(items[0], "book", None), "warm", None) if items else None
    infos = _infos(items) if warm is not None else []
    if len({i.run_id for i in infos}) < 2:
        return []
    above = above_of(None)
    new, blank = warm.starts(infos, above)
    out, other = [], sorted(r for r in new if not any(_inside(r, a, b) for a, b in pairs))      # 隔在一對中間的寫在 ⚠ 那一行，不要講兩次
    if other:
        out.append(f"run {'、'.join(map(str, other))} 之前重新降溫過（樣品升到 {above:g} K 以上；照冷凍機 log）：卡住的磁通每次降溫會變，前後的磁場中心、正負不一樣，可能是這樣來的")
    apart = [f"{a} 和 {b}" for a, b in pairs if any(_inside(r, a, b) for r in new)]
    if apart:
        out.append(f"⚠ 正、負電流不是同一次降溫量的：run {'、'.join(apart[:4])}{'…' if len(apart) > 4 else ''}（中間樣品升到 {above:g} K 以上；照冷凍機 log）。I⁺、I⁻ 的差別可能只是磁通卡的位置不同，不能當成二極體效應；同一次降溫裡補量一張")
    if blank:
        some = "、".join(f"{a} 和 {b}" for a, b in blank[:3]) + ("…" if len(blank) > 3 else "")
        out.append(f"run {some} 中間的冷凍機 log 不完整，看不出來有沒有重新降溫")
    return out or [f"這 {len({i.run_id for i in infos})} 張中間沒有重新降溫（樣品沒有升到 {above:g} K 以上；照冷凍機 log）"]


def apart(items, pairs):
    """pairs = [(正電流的 run, 負電流的 run)…] → 哪幾對（第幾個）中間重新降溫過；沒有 log、看不出來的不算（v2.187.0：結果卡標 ⚠ 用）。和 between 同一次判斷，不會再讀一次。"""
    warm = getattr(getattr(items[0], "book", None), "warm", None) if items else None
    infos = _infos(items) if warm is not None else []
    if len({i.run_id for i in infos}) < 2:
        return []
    new, _blank = warm.starts(infos, above_of(None))
    return [k for k, (a, b) in enumerate(pairs) if any(_inside(r, a, b) for r in new)]


# 名稱標的溫度和 log 差多少算「差太多」（v2.191.0）。固定的，不能調：可以調的話一直換就猜得出溫度
OFF_REL, OFF_K, OFF_ASKS = 0.05, 0.05, 3


def off_label(items):
    """名稱標的溫度（T_1.6K）和量測時樣品的溫度（FSE）差不差 → 幾行字（v2.191.0）。
    涉及隱私，使用者 2026-12-28 同意兩次（「6做A」「同意」）：只讀選的那幾筆開始到結束的 CH9，只在這台電腦上比；寫出去的只有 run 編號＋差不多／差太多／看不出來，
    溫度、時間、資料夾都不寫。只有 JDE、描線、多筆 Ic(B) 三頁用（測試會擋別的頁面）。"""
    warm = getattr(getattr(items[0], "book", None), "warm", None) if items else None
    if warm is None:
        return []
    got = warm.labels(_infos(items))
    say = lambda want: "、".join(str(r) for r in sorted(got) if got[r] is want)      # noqa: E731
    good, bad, blank = say(True), say(False), say(None)
    out = [f"⚠ run {bad} 名稱標的溫度和冷凍機 log 差太多（差 5 % 或 0.05 K 以上）：對溫度比的時候先不要用，或在清單改成對的溫度"] if bad else []
    if good and not bad:
        out.append(f"名稱標的溫度和冷凍機 log 差不多（run {good}）")
    if blank and (good or bad):                                              # 全部都看不出來（沒有 log、太短）就不寫
        out.append(f"run {blank} 的冷凍機 log 不夠，看不出來標的溫度對不對")
    return out


class WarmLog:
    """給分析用的：只回答「哪幾筆之前樣品升到 above 以上過」。溫度、時間不往外給——分析結果會進文字、CSV、AI 連線，log 的內容不要跟著出去
    （使用者 2026-12-28 同意的範圍：只在這台電腦上讀，不寫進別的地方）。"""

    def __init__(self, root, main=None):
        self.root, self._main, self._memo, self._ch = root, str(main or DEFAULT_MAIN), {}, None
        self._label, self._asked, self._has = {}, {}, None

    def _channel(self):
        if self._ch is None:
            self._ch = SAMPLE if SAMPLE in channels(self.root) else self._main
        return self._ch

    def labels(self, infos):
        """→ {run: 標的溫度對嗎 True／False／None（看不出來）}；沒有標溫度的不在裡面。只看 CH9（沒有這個通道就都看不出來）；溫度不往外給。"""
        import time
        out, t_end = {}, time.monotonic() + SCAN_S
        if self._has is None:
            self._has = SAMPLE in channels(self.root)
        for i in infos:
            T_, w = getattr(i, "T_K", None), run_window(i)
            if T_ is None or not math.isfinite(T_) or w is None:
                continue
            key, now = (i.run_id, round(float(T_), 6)), time.monotonic()
            hit = self._label.get(key)
            if hit is not None and (hit[0] is not None or now - hit[1] < 60):
                out[i.run_id] = hit[0]
                continue
            asked = self._asked.setdefault(i.run_id, set())
            if key[1] not in asked and len(asked) >= OFF_ASKS:                 # 一直換標的溫度來問，就猜得出 log 裡的溫度：同一筆最多問三種
                out[i.run_id] = None
                continue
            asked.add(key[1])
            good = None
            if now < t_end and w[1] - w[0] < 3 * 86400 and self._has:
                t, v = series(self.root, w[0], w[1], SAMPLE)
                v = v[np.isfinite(v)]
                if v.size >= 3 and v.size * 60.0 > 0.5 * (w[1] - w[0]):            # log 每分鐘一筆，少一半以上就不算數
                    good = bool(abs(float(np.median(v)) - T_) <= max(OFF_REL * abs(T_), OFF_K))
            self._label[key] = (good, now)
            out[i.run_id] = good
        return out

    def starts(self, infos, above):
        """→ (重新降溫後的第一筆…, [(前一筆, 後一筆)…中間沒有 log、看不出來的])。infos：RunInfo，照開始時間排。"""
        key = (tuple(sorted(i.run_id for i in infos)), float(above))
        import time
        now = time.monotonic()
        hit = self._memo.get(key)
        if hit is not None and (not hit[1] or now - hit[2] < 60):             # 有看不出來的：可能是還沒同步下來，過一分鐘再看一次
            return hit[:2]
        t_end, days = now + SCAN_S, 0
        seen = sorted(((w[0], w[1], i.run_id) for i in infos for w in [run_window(i)] if w), key=lambda q: (q[0], q[2]))
        new, blank = [], []
        for (_a, t0, before), (t1, _b, after) in zip(seen, seen[1:]):
            gap = t1 - t0
            if gap <= 120:                                                  # 一分鐘一筆的 log 看不到、也來不及升溫再降溫
                continue
            days += gap / 86400
            got = None if days > SCAN_DAYS or time.monotonic() > t_end else warmed(self.root, t0, t1, self._channel(), above)
            if got:
                new.append(after)
            elif got is None:
                blank.append((before, after))
        self._memo[key] = (new, blank, time.monotonic())
        return new, blank


def warmed(root, t0, t1, ch, above):
    """t0～t1 之間升到 above（K）以上過嗎：True / False；這段時間的 log 不夠 → None。一點突然跳很高的不算（要連續兩點）。"""
    t, v = series(root, t0, t1, ch)
    ok = np.isfinite(v)
    t, v = t[ok], v[ok]
    if v.size >= 2 and bool(np.any(np.minimum(v[1:], v[:-1]) >= above)):
        return True
    edge = np.concatenate([[t0], t, [t1]])
    return None if float(np.max(np.diff(edge))) > HOLE_S or (v.size == 0 and t1 - t0 > 600) else False
