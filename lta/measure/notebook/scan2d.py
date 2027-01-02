"""掃場 2D（磁場 × 電流 → 電壓）的一格版 notebook，「以下不用改」的那一段（v2.225.0 起；V18 = v2.226.0；V19 = v2.228.0：可以自己反過來掃）。

正本在這裡；上面的設定在 scan2d_nb.py，存 notebook 的時候接在一起。那一格最後一行是 scan_start()；這個檔案自己 import 只有定義、不會動。
做法（每一條都是為了量得準、又不要太久）：
  · +I、-I 每個磁場輪流掃，兩張的經過一樣，直接相減才有意義。走好幾趟，各存各的。
  · 先掃一條 200 點的 IV，把每一個一下子跳上去的地方找出來；I_c 附近用六成的點量細，別的 peak 各多量一段，各自跟著磁場移動。
  · I_c 跑出細量的範圍：移過去、這一條重掃。一直找不到 I_c：換成快的粗掃，看到了再改細。
  · 量完把每個溫度的 I⁺ + I⁻ 疊在一起（COMPARE；讀同一個 database 裡同一組接點的，每個溫度用同一種找法）。兩邊不是同一種跳的磁場畫空心。
  · 大的那一跳下面也量細（LOW）：電壓第一次離開 0 的地方（照定義最小的 I_c）另外判斷正負差，往上掃、往下掃放在同一張比（scan_first；和軟體 analysis2d/_leave.py 同一套）。
  · 走幾趟自己決定：溫度飄了、每次跳的地方不一樣、正負差還不夠確定 → 再加一趟。
磁場沒有到、停止、出錯，電流都回到 0。在 qcodes 0.38.1（Python 3.9）用假儀器試過；要改先在那個環境重跑，VERSION 加一號。
"""
# flake8: noqa
from __future__ import annotations

VERSION = "V19"

# 〔存 notebook 的時候拿掉這一段：最上面的設定，寫在這裡只是讓這個檔案讀得懂〕
DO = T_K = I_MAX = I_LIMIT = V_LIMIT = B = B_FROM = WAY = POINTS = FINE = LOW = PEAKS = PASSES = BACK = COMPARE = REPEAT = FAST = TEMP = T_TOL = SRC = VOLT = FIELD = WAIT = REST = B_WAIT = None
CONTACTS = NOTE = ""
# 〔到這裡〕
import os
import re
from time import monotonic, sleep

import matplotlib.pyplot as plt
import numpy as np
import qcodes as qc
from matplotlib.colors import LogNorm
from qcodes.dataset import Measurement, connect, load_by_id, load_or_create_experiment


def scan_text(x):
    return f"{x * 1e3:.4g} mA" if abs(x) >= 9.9995e-4 else f"{x * 1e6:.4g} uA" if abs(x) >= 1e-6 or x == 0 else f"{x * 1e9:.4g} nA"


def scan_long(sec):
    m = int(round(sec / 60))
    return f"{m} 分" if m < 60 else f"{m // 60} 小時 {m % 60} 分"


def scan_name(way):
    tail = {"+": "I_0_I+, ", "-": "I_0_I-, ", "full": ""}[way]
    return f"IV_{CONTACTS}, T_{T_K:g}K, B{scan_axis}, {tail}" + (f"{NOTE}, " if NOTE else "") + f"from {fields_[0] if from_ is None else from_:g}mT"


def scan_kelvin(name):
    """名稱裡的溫度（T_3.1K、T_450mK）→ K；沒有寫 → None。"""
    t = re.search(r"T_([\d.]+)\s*(m?)[kK]", name)
    return None if t is None else round(float(t.group(1)) * (1e-3 if t.group(2) else 1.0), 6)


def scan_rows():
    """資料庫裡每一筆 → (在哪個檔案, [(run, 名稱)…])。"""
    here = os.path.expanduser(qc.config["core"]["db_location"])
    if not os.path.isfile(here):
        raise RuntimeError(f"找不到資料庫 {here}：先跑你的初始化")
    conn = connect(here)
    rows = conn.execute("SELECT r.run_id, e.sample_name FROM runs r JOIN experiments e ON r.exp_id = e.exp_id ORDER BY r.run_id").fetchall()
    conn.close()
    return here, [(r, str(n)) for r, n in rows]


def scan_past():
    """資料庫在哪、最後一筆、這個接點有沒有量過、這個溫度量過哪幾筆。"""
    here, rows = scan_rows()
    pins = re.findall(r"[IV][+-]_\w+", CONTACTS)
    mine = [(r, n) for r, n in rows if re.findall(r"[IV][+-]_\w+", n) == pins]
    same = [r for r, n in mine if scan_kelvin(n) is not None and abs(scan_kelvin(n) - T_K) < 1e-6 and f"B{scan_axis}," in n]
    return here, rows[-1][0] if rows else 0, bool(mine), same


def scan_ramp(to):
    now = float(SRC() or 0.0)
    for x in np.linspace(now, to, max(int(np.ceil(abs(to - now) / (I_MAX / 10))), 1) + 1)[1:]:
        SRC(float(x))
        sleep(0.005)


def scan_go(b, first=False):
    """磁場走到 b (mT)，真的到了才回來；沒到就停，不加電流。"""
    near, ok, last, still, t0 = max(0.15, 0.003 * abs(b)), 0, None, 0, monotonic()
    FIELD(b * 1e-3)
    while True:
        now = 1e3 * float(FIELD())
        if abs(now - b) < near and (last is None or abs(now - last) < 0.2 * near):
            ok += 1
            if ok >= (2 if first else 1):
                break
        else:
            ok = 0
        still = still + 1 if last is not None and abs(now - last) < 0.003 else 0
        if abs(now - b) >= near and still > 120 or monotonic() - t0 > 1800:
            raise RuntimeError(f"磁場停在 {now:.2f} mT，要的是 {b:g} mT：沒有加電流。確認磁鐵可以動（pause、heater）")
        last = now
        sleep(0.5 if first or abs(now - b) >= near else 0.1)
    sleep(B_WAIT)


def scan_warm():
    """溫度離 T_K 太遠就等，最多半小時；→ 現在幾 K（沒有溫度計 → None）。"""
    if TEMP is None:
        return None
    t0 = monotonic()
    while abs((now := float(TEMP())) - T_K) > T_TOL:
        if monotonic() - t0 > 1800:
            raise RuntimeError(f"等了半小時，溫度還是 {now:.3f} K（要 {T_K:g} ± {T_TOL:g}）")
        print(f"\r溫度 {now:.3f} K，等它回到 {T_K:g} ± {T_TOL:g} K …          ", end="", flush=True)
        sleep(10)
    return now


def scan_grid(fine, others=()):
    """一條 0 → I_MAX 走哪些電流：fine 那一段用六成的點；下面越靠近 0 越密（I_c 突然變很小也看得到），上面平均分；others = 別的 peak 也要量細的那幾段（另外加點）。None = 一樣粗（"auto"：找 I_c 的那一條，越靠近 0 越密；一直找不到就少掃幾點）。"""
    if fine is None:
        return np.linspace(0, I_MAX, POINTS) if not auto_ else I_MAX * np.linspace(0, 1, POINTS if max(miss_.values()) < 3 else max(POINTS // 2, 30)) ** 1.7
    lo, hi = fine
    rest = max(int(round(0.4 * POINTS)), 14)
    low = max(int(round(rest * 0.5)), 7) if hi < I_MAX else rest
    parts = [lo * (np.arange(low) / low) ** 1.7, np.linspace(lo, hi, POINTS - rest, endpoint=hi >= I_MAX)]
    if LOW and auto_:                                                    # 大的那一跳下面：0.3 倍的 I_c 以上平均分（I_c 大概在這一段的中間）
        a = min(0.15 * (lo + hi), 0.9 * lo)
        parts[0] = np.concatenate([a * np.arange(4) / 4, np.linspace(a, lo, low - 4 + scan_under(), endpoint=False)])
    if hi >= I_MAX:
        return np.concatenate(parts)
    zones, at = [], hi                                                   # 上面：粗、細（一個 peak）、粗、細…
    for a, b in sorted(others):
        a, b = max(a, at), min(b, I_MAX)
        if b - a > 0.02 * b:
            zones += [(at, a, False), (a, b, True)]
            at = b
    zones = [z for z in zones + [(at, I_MAX, False)] if z[1] - z[0] > 1e-3 * I_MAX]
    peaks = sum(z[2] for z in zones)
    bare = sum(z[1] - z[0] for z in zones if not z[2])
    spare = rest - low + (4 if peaks else 0)                             # 粗的那幾段照長度分
    each = scan_extra(peaks) // max(peaks, 1)
    for z in zones:
        n = each if z[2] else max(int(round(spare * (z[1] - z[0]) / bare)), 2)
        parts.append(np.linspace(z[0], z[1], n, endpoint=False))
    return np.concatenate(parts + [[I_MAX]])


def scan_under():
    """大的那一跳下面多量幾點。"""
    return int(round(0.4 * POINTS)) if LOW and auto_ else 0


def scan_extra(n):
    """再量細 n 個 peak，一條多幾點。"""
    return int(round({0: 0, 1: 0.3, 2: 0.5}.get(n, 0.63) * POINTS))

def scan_short(i, v, got):
    """掃到最大電流還沒有跳：電壓還是 0、或才剛開始慢慢長 → True。已經是正常態（V 和 I 成正比）的不算。"""
    if any(np.isfinite(x) for x in got.values()) and len(got) == 1 or len(i) < 20 or V_LIMIT and abs(v[-1]) > V_LIMIT:
        return False
    parts = [(i, v)] if len(got) == 1 else [(i[k], v[k]) for w, k in (("+", i >= 0), ("-", np.flatnonzero(i <= 0)[::-1])) if not np.isfinite(got[w])]
    for a, y in parts:
        a, y = np.abs(np.asarray(a, float)), np.asarray(y, float)
        y = np.abs(y - np.median(y[:3]))
        noise = 1.6 * float(np.quantile(np.abs(np.diff(y[:max(len(y) // 6, 10)], 2)), 0.2)) + 1e-12      # 兩次相減：一開始就有電阻（斜的）不算雜訊
        end, (half, low) = float(np.median(y[-3:])), (float(np.median(y[np.argsort(np.abs(a - x * a.max()))[:3]])) for x in (0.5, 0.25))
        if a.max() > 0.98 * I_MAX and (end < 30 * noise or half < 0.3 * end and (half < 30 * noise or low < 0.3 * half)):      # 正常態：四分之一的電流就有四分之一的電壓
            return True
    return False


def scan_amps(text):
    """打進來的電流 → A：1.3e-3、1.3 mA、1300 uA 都可以；看不懂 → None。"""
    t = re.fullmatch(r"\s*([\d.]+(?:[eE]-?\d+)?)\s*(mA|uA|μA|nA|A)?\s*", text)
    try:
        return None if t is None else float(t.group(1)) * {"mA": 1e-3, "uA": 1e-6, "μA": 1e-6, "nA": 1e-9}.get(t.group(2), 1.0)
    except ValueError:
        return None


def scan_ask(why, suggest):
    """電流已經是 0，停下來問：→ 新的 I_MAX；照舊 → None；要停 → RuntimeError。等你的時間不算進剩餘時間。"""
    t0 = monotonic()
    print(f"\n⏸ {why}\n　電流是 0，停在這裡等你。打新的最大電流（例如 {suggest * 1e3:.3g} mA），樣品承受得了才加；直接按 Enter = 照舊量；打 q = 停止")
    while True:
        try:
            got = input("新的 I_MAX：").strip()
        except (EOFError, NotImplementedError, RuntimeError) as e:           # 這個環境不能打字
            raise RuntimeError(f"{why}。把 I_MAX 改大再跑（或先寫 I_LIMIT，讓它自己加大）") from e
        wide_["wait"] += monotonic() - t0
        t0 = monotonic()
        if not got:
            return None
        if got.lower() in ("q", "停", "停止"):
            raise RuntimeError(f"{why}，你選了停止")
        new = scan_amps(got)
        if new is None or not I_MAX < new <= 3 * I_MAX:
            print(f"　「{got}」不行：要比現在的 {scan_text(I_MAX)} 大、不超過三倍；寫法像 {suggest * 1e3:.3g} mA 或 {suggest:.3g}")
            continue
        return new


def scan_widen(why, suggest):
    """電流不夠大 → 加大 I_MAX（問你，或照 I_LIMIT 自己加）。改了 → True；照舊 → False（這一次不再問）。"""
    global I_MAX
    scan_ramp(0.0)
    if wide_["no"]:
        return False
    if I_LIMIT:
        if I_MAX >= I_LIMIT * (1 - 1e-9):
            wide_["no"] = True
            print(f"\n⚠ {why}，已經到 I_LIMIT = {scan_text(I_LIMIT)}，不再加大：那幾個磁場看不到 I_c，其他照量")
            return False
        new = min(suggest, I_LIMIT)
    else:
        new = scan_ask(why, suggest)
    if new is None:
        wide_["no"] = True
        print("　照舊量：看不到 I_c 的磁場會空著（疊圖上畫成「至少這麼大」）")
        return False
    print(f"\n↑ {'' if not I_LIMIT else why + '：'}最大電流 {scan_text(I_MAX)} → {scan_text(new)}，從這裡接著量")
    I_MAX = float(new)
    return True


def scan_round(x):
    """往上湊成兩位數：1.137e-3 → 1.2e-3。"""
    e = 10.0 ** (np.floor(np.log10(x)) - 1)
    return float(np.ceil(x / e - 1e-9) * e)


def scan_expect():
    """看同一組接點以前量過的溫度，推 T_K 的 I_c 最大多少 → (至少要掃到多少 A, 一句話)；推不出來 → None。"""
    past = {}
    for T, (runs, data, _up) in scan_sets("auto").items():
        ic = [[q[0] for q in d[w].values() if np.isfinite(q[0])] for d in data for w in "+-"]
        far = [q[2] for d in data for w in "+-" for q in d[w].values() if np.isfinite(q[2])]
        top = max([float(np.percentile(x, 97)) for x in ic if len(x) > 4] + ([max(far)] if far else []) + [0.0])
        if top > 0:
            past[T] = top, bool(far), runs
    say = lambda T: f"{T:g} K {'掃到 ' + scan_text(past[T][0]) + ' 還沒有跳' if past[T][1] else '最大 ' + scan_text(past[T][0])}（run {'、'.join(map(str, past[T][2][:4]))}）"      # noqa: E731
    more = lambda *Ts: max([1.25 * past[T][0] for T in Ts if past[T][1]] + [0.0])      # noqa: E731   以前就沒有掃到頂的：真正的更大
    guess = lambda x, why: f"I_c 大概最大 {scan_text(x)}：{why}"      # noqa: E731
    same = [T for T in past if abs(T - T_K) <= 0.02 * T_K]
    if same:
        T = min(same, key=lambda T: abs(T - T_K))
        return max(1.1 * past[T][0], more(T)), ("I_c 比那時候掃到的大：" if past[T][1] else "I_c 看以前量的：") + say(T)
    below, above = sorted(T for T in past if T < T_K)[-1:], sorted(T for T in past if T > T_K)[:2]
    if below and above:
        (a, b), (x, y) = (below[0], above[0]), (past[below[0]][0], past[above[0]][0])
        x = max(x + (y - x) * (T_K - a) / (b - a), y)
        return max(1.1 * x, more(b)), guess(x, f"{say(a)}、{say(b)}，中間推的")
    if below:
        return 1.1 * past[below[0]][0], f"I_c 不會比 {say(below[0])} 大（溫度比較高）"
    if len(above) == 2:
        (a, b), (x, y) = above, (past[above[0]][0], past[above[1]][0])
        x = min(x + max(x - y, 0.0) * (a - T_K) / (b - a), 2 * x)
        return max(1.1 * x, more(a)), guess(x, f"{say(a)}、{say(b)}，往低溫推的（極低溫會變平，可能沒有這麼大）")
    return None


def scan_path(way):
    """這一邊現在要走的電流（"full" = -I_MAX 一路到 +I_MAX）。"""
    if way == "full":
        if FINE is None:
            return np.linspace(-I_MAX, I_MAX, POINTS)
        up = scan_grid(fine_["+"], more_["+"])
        return np.r_[-up[::-1], up[1:]]
    return scan_grid(fine_[way], more_[way]) * (1 if way == "+" else -1)


def scan_guess(w, b):
    """照前面幾個磁場的 I_c 推磁場 b 大概多少（一次最多推三成）；不夠推的 → 最近的那一個；沒有 → None。"""
    old = trail_[w][-4:]
    if not old:
        return None
    x, slope = old[-1][1], 0.0
    if len(old) > 2:
        slope = float(np.median([(q[1] - p[1]) / (q[0] - p[0]) for p, q in zip(old, old[1:])]))
    return float(np.clip(x + slope * (b - old[-1][0]), 0.7 * x, 1.3 * x)), x + 2 * slope * (b - old[-1][0])


def scan_around(*xs):
    """I_c 大概在 xs → 細量哪一段：上下各留兩成。"""
    return max(0.8 * min(xs), 0.005 * I_MAX), min(1.2 * max(xs), I_MAX)

def scan_inside(x, fine):
    """I_c 在細量的那一段中間嗎（離兩頭兩成以上；上面頂到 I_MAX 的不算）。"""
    lo, hi = fine
    edge = 0.2 * (hi - lo)
    return lo + edge <= x <= (hi - edge if hi < I_MAX else hi)


def scan_sides(i, v, way):
    """一條 → 每一邊的 I_c：{"+": …, "-": …}。"""
    if way != "full":
        return {way: scan_ic(i, v)}
    return {s: scan_ic(i[k], v[k]) for s, k in (("+", i >= 0), ("-", np.flatnonzero(i <= 0)[::-1]))}


def scan_follow(got, b=None):
    """看這一條的 I_c，把細量的範圍移好 → 這一條要不要用新的範圍重掃。b：現在的磁場（給了才記下來，推下一個磁場用）。"""
    move = False
    for w, x in got.items():
        if not np.isfinite(x):
            fading = b is not None and (g := scan_guess(w, b)) is not None and g[1] < 0.25 * max(q[1] for q in trail_[w])      # 一路變小、快到 0 了才看不到：真的沒有了
            miss_[w] = 3 if fading else miss_[w] + 1
            if miss_[w] > 2:                                             # 沒有 I_c 了：換成快速的 IV，再看到才改細
                fine_[w], trail_[w] = None, []
            continue
        miss_[w] = 0
        if fine_[w] is None or not fine_[w][0] < x < fine_[w][1]:
            move, fine_[w] = True, scan_around(x)
    return move


def scan_peaks(i, v, first, most=3):
    """I_c（first）上面，每一個一下子跳上去的地方 → [|電流|…]，由小到大，最多 most 個（跳得最大的）。一路彎上去的不算。"""
    i, v = np.abs(np.asarray(i, float)), np.asarray(v, float)
    v = (v - np.median(v[:3])) * (1 if np.median(v[-3:]) >= np.median(v[:3]) else -1)
    noise = 2.8 * float(np.quantile(np.abs(np.diff(v[:max(len(v) // 6, 10)])), 0.2)) + 1e-12
    d, di = np.diff(v), np.maximum(np.diff(i), 1e-15)
    s, found = d / di, []
    for k in np.flatnonzero(i[:-1] > 1.1 * first):
        near = [float(np.median(q)) for q in (s[max(k - 5, 0):max(k - 1, 1)], s[k + 2:k + 6]) if len(q)]      # 前面、後面各一小段的電阻（緊接著的那一格可能也在跳）
        slope = max(near + [0.0])
        jump = d[k] - slope * di[k]
        if s[k] > 2 * slope and jump > max(12 * noise, 0.01 * np.ptp(v)):
            found.append((float(jump), float(0.5 * (i[k] + i[k + 1])), float(di[k])))
    out = []
    for jump, x, w in sorted(found, reverse=True):
        if all(abs(x - y) > max(0.05 * y, 1.5 * w) for y in out):            # 靠在一起的是同一個 peak
            out.append(x)
    return sorted(out[:most])


def scan_follow2(i, v, way, got):
    """看這一條上面還有哪幾個 peak，把它們的細量範圍移好（下一條開始用，不重掃）。連續三條沒有看到的那一個就不量細了。"""
    if PEAKS is None or not auto_:
        return
    for w in got:
        k = np.arange(len(i)) if way != "full" else np.flatnonzero(i >= 0) if w == "+" else np.flatnonzero(i <= 0)[::-1]
        seen = scan_peaks(i[k], v[k], got[w]) if np.isfinite(got[w]) else []
        keep = []
        for a, b, miss in lost_[w]:
            near = [x for x in seen if abs(x / (0.5 * (a + b)) - 1) < 0.15]
            if near:
                x = min(near, key=lambda x: abs(x - 0.5 * (a + b)))      # noqa: B023
                seen.remove(x)
                keep.append((a, b, 0) if a + 0.2 * (b - a) <= x <= b - 0.2 * (b - a) else (0.93 * x, 1.07 * x, 0))
            elif miss < 2:
                keep.append((a, b, miss + 1))
        keep += [(0.93 * x, 1.07 * x, 0) for x in seen]
        lost_[w] = sorted(keep, key=lambda q: q[2])[:3]
        more_[w] = [(a, b) for a, b, _m in lost_[w]]


def scan_ahead(b):
    """走到磁場 b 之前：照趨勢把細量的範圍先移過去（靠近邊邊了才動）。"""
    for w in "+-":
        g = scan_guess(w, b)
        if g is not None and fine_[w] is not None and not scan_inside(g[0], fine_[w]):
            fine_[w] = scan_around(g[0], trail_[w][-1][1])

def scan_ic(i, v):
    """一條 0 → ±I 的 IV → 第一次真的跳上去的 |電流|；沒有 → nan。跳之前慢慢長出來的電壓不算；沒有一下子跳的（靠近 T_c）= 電阻升到一半的地方。"""
    i, v = np.abs(np.asarray(i, float)), np.asarray(v, float)
    v = (v - np.median(v[:3])) * (1 if np.median(v[-3:]) >= np.median(v[:3]) else -1)
    if len(i) < 20:
        return np.nan
    low = slice(1, max(len(i) // 12, 6))
    v = v - float(np.sum(v[low] * i[low]) / max(np.sum(i[low] ** 2), 1e-30)) * i if np.ptp(v[low]) < 0.02 * np.ptp(v) else v      # 一開始就有的小電阻（串聯的）：不算
    noise = 2.8 * float(np.quantile(np.abs(np.diff(v[:max(len(v) // 6, 10)])), 0.2)) + 1e-12      # 最安靜的那幾格：I_c 很小的時候，前面十格大半已經跳上去了
    d = np.diff(v)
    s = d / np.maximum(np.diff(i), 1e-15)                                # 每一格的電阻（一格多大可以不一樣）
    for k in np.flatnonzero(d > max(12 * noise, 0.004 * np.ptp(v))):     # 太小的（整條的 0.4 % 以下）是慢慢長出來的漏電壓
        if k < 2 or len(v) <= k + 2:
            continue
        before, after = np.median(v[max(k - 3, 0):k + 1]), np.median(v[k + 1:k + 4])
        calm, then = np.median(np.abs(s[max(k - 8, 0):k])), np.median(s[k + 1:k + 4]) if len(s) > k + 2 else 0.0
        jump = d[k] - then * (i[k + 1] - i[k])                           # 後面那一段往回延伸到跳之前，還高多少：斜率變了的話會在下面
        if s[k] > 6 * calm and jump > max(0.1 * d[k], 6 * noise) and after > 2.8 * before + 12 * noise:      # 跳之前就有不小的電阻 = 更上面那一跳（bulk），不是 I_c
            return float(0.5 * (i[k] + i[k + 1]))
    top = np.median(s[-max(len(s) // 5, 3):])
    w = max(len(i) // 40, 2)
    x, s = i[w:-w], (v[2 * w:] - v[:-2 * w]) / np.maximum(i[2 * w:] - i[:-2 * w], 1e-15)
    for k in range(len(x)):
        ahead = s[(x > 1.1 * x[k]) & (x < 1.6 * x[k])]
        if len(ahead) >= 4 and v[k + w] < 0.4 * np.median(ahead) * x[k] and np.median(ahead) > 0.01 * top and np.median(ahead) * x[k] > 30 * noise and s[k] >= 0.5 * np.median(ahead) and np.median(s[k:k + 4]) >= 0.5 * np.median(ahead):
            return float(x[k])
    return np.nan



def scan_more(tab, step):
    """量完的幾趟夠不夠。tab = {"+": [一趟一列、一個磁場一欄的 I_c], "-": …}，step = 細的那一格多大。
    → (還要再量的原因；夠了 = "", 夠了的話寫什麼, 哪幾趟可以一起平均)。"""
    two = lambda x: scan_text(float(f"{x:.2g}"))      # noqa: E731
    tab = {w: np.array(t, float) for w, t in tab.items()}
    n = len(next(iter(tab.values())))
    both = np.concatenate(list(tab.values()), axis=1)
    seen = np.isfinite(both).all(axis=0)                                 # 每一趟都看得到 I_c 的磁場才拿來比
    if seen.sum() < 5:
        return "", "看得到 I_c 的磁場太少，再多量也判斷不了", list(range(n))
    size = both[:, seen].mean(axis=1)
    near = [[j for j in range(n) if abs(size[j] / size[k] - 1) < 0.025] for k in range(n)]
    keep = max(near, key=len)                                            # 整體一樣大的那幾趟
    if len(keep) < 2:
        return f"溫度可能飄了：每一趟的平均 I_c 是 {'、'.join(scan_text(x) for x in size)}，沒有兩趟一樣", "", keep
    k, ic = len(keep), float(np.median(both[keep][:, seen]))
    e = both[keep][:, seen]
    e = e - np.median(e - e.mean(axis=0), axis=1)[:, None]               # 整趟一起大一點、小一點的不算
    e = e - e.mean(axis=0)
    jump = 1.48 * float(np.median(np.abs(e))) * np.sqrt(k / (k - 1))      # 同一個磁場，每一趟差多少
    jump = max(jump, float(np.sqrt((e ** 2).sum() / max((k - 1) * e.shape[1], 1))) * 0.7)
    err = float(np.hypot(jump, step / 3.5) / np.sqrt(k))
    if err > max(0.01 * ic, 0.5 * step):
        return f"每次跳的地方不太一樣：平均 {k} 趟之後還差 ±{two(err)}（I_c 的 {100 * err / ic:.1f} %）", f"誤差 ±{two(err)}", keep
    say = f"誤差 ±{two(err)}（I_c 的 {100 * err / ic:.1f} %）"
    if len(tab) == 2:
        d = np.nanmean(tab["+"][keep], axis=0) - np.nanmean(tab["-"][keep], axis=0)
        if np.isfinite(d).sum() >= 10:
            d = d[np.isfinite(d)]
            five = np.convolve(d, np.ones(5) / 5, "valid")               # 旁邊五個磁場一起看
            sure = float(np.abs(five).max()) / (err * np.sqrt(2 / 5))
            big = two(float(np.abs(five).max()))
            if 3.5 < sure < 6:                                           # 一百多個磁場裡，只有雜訊也會碰到 3 倍左右
                return f"I+、I- 好像有差（最多 {big}），可是還不夠確定", say + f"；I+、I- 最多差 {big}，還不夠確定", keep
            say += f"；I+、I- 最多差 {big}，" + ("很清楚" if sure >= 6 else "分不出來（在誤差裡）")
    return "", say, keep

def scan_line(way, amps, add, stop):
    """掃一條 → (電流, 電壓)；每一點叫一次 add。"""
    got, over = [], 0
    try:
        scan_ramp(amps[0])
        for x in amps:
            SRC(float(x))
            sleep(WAIT)
            row = [(p, float(p())) for p in VOLT]
            add((SRC, float(x)), *row)
            got.append((x, row[0][1]))
            if V_LIMIT and abs(row[0][1]) > V_LIMIT:
                if not scan_said:
                    print(f"\n⚠ {scan_text(x)} 的電壓超過 V_LIMIT：每一條到這裡就停（只提醒一次）")
                    scan_said.append(1)
                break
            over = over + 1 if stop and abs(row[0][1] - got[0][1]) > stop else 0
            if over > max(POINTS // 20, 6):
                break
    finally:
        scan_ramp(0.0)
    sleep(REST)
    return np.array(got).T


def scan_draw(lines, runs):
    """2D（+I、-I 拼在一起）、每個磁場的 I+、I-、兩個加起來（正、負差多少）。"""
    both = WAY == "+-"
    fig, ax = plt.subplots(3 if both else 2 if WAY != "full" else 1, 1, figsize=(6.4, 8 if both else 6 if WAY != "full" else 4), sharex=True, squeeze=False, layout="constrained",
                           gridspec_kw={"height_ratios": [2, 1.3, 0.8][:3 if both else 2 if WAY != "full" else 1]})
    ax, k, unit = ax[:, 0], *((1e6, "uA") if I_MAX >= 1e-6 else (1e9, "nA"))
    unit = unit.replace("u", "μ")
    Bs = np.array(sorted({b for b, _s in lines}))
    least = min(float(np.diff(np.sort(np.abs(i))).max()) if len(i) < 3 else float(np.median(np.diff(np.sort(np.abs(i))))) for q in lines.values() for i, _v in q)      # 細的那一格多大
    grid = np.linspace(-I_MAX, I_MAX, 2 * int(np.clip(round(I_MAX / max(least, 1e-15)), POINTS, 1000)) - 1)
    Z = np.full((len(grid), len(Bs)), np.nan)
    for j, b in enumerate(Bs):
        for way in "+-" if both else (WAY,):
            many = []
            for i, v in lines.get((b, way), ()):
                if len(i) > 5:
                    o = np.argsort(i)
                    many.append(np.interp(grid, i[o], v[o] - (np.median(v[np.argsort(np.abs(i))[:2]]) if way != "full" else 0.0), left=np.nan, right=np.nan))
            if many:
                with np.errstate(all="ignore"):
                    m = np.nanmedian(np.array(many), axis=0) if np.isfinite(many).any() else np.full(len(grid), np.nan)
                Z[:, j] = np.where(np.isfinite(m), m, Z[:, j])
    top, low = (float(np.nanpercentile(np.abs(Z), q)) or 1e-9 for q in (99.5, 10))
    vk, vu = next((a, u) for a, u in ((1.0, "V"), (1e3, "mV"), (1e6, "μV"), (1e9, "nV")) if top * a >= 1 or u == "nV")
    norm = LogNorm(vmin=float(np.clip(low, top / 3e3, top / 30)) * vk, vmax=top * vk)      # 對數的顏色：接面的小跳、更上面的大跳都看得到
    pc = ax[0].pcolormesh(Bs, grid * k, np.maximum(np.abs(Z) * vk, norm.vmin), shading="nearest", cmap="magma", norm=norm, rasterized=True)
    fig.colorbar(pc, ax=ax[0], label=f"$|V|$ ({vu})")
    ax[0].set_ylabel(f"$I$ ({unit})")
    ax[0].set_title(f"$T$ = {T_K:g} K   run {runs[0]}" + (f"–{runs[-1]}" if len(runs) > 1 else ""), fontsize=10)
    ic = {}
    for way, color, mark, label in (("+", "#b2182b", "o", "$I^+$"), ("-", "#2166ac", "s", "$|I^-|$")):
        if way in WAY and WAY != "full":
            got = [np.array([scan_ic(*q) for q in lines.get((b, way), ())]) for b in Bs]
            ic[way] = np.array([np.nanmedian(g) if np.isfinite(g).sum() * 2 > len(g) else np.nan for g in got])
            sd = np.array([np.nanstd(g, ddof=1) if np.isfinite(g).sum() > 1 else 0.0 for g in got])
            n = np.array([max(np.isfinite(g).sum(), 1) for g in got])
            ax[1].errorbar(Bs, ic[way] * k, sd / np.sqrt(n) * k, fmt=mark + "-", ms=3, lw=1, elinewidth=0.8, color=color, label=label)
            sign = 1 if way == "+" else -1
            ax[0].plot(Bs, sign * ic[way] * k, ".", ms=3, color="#5ec8e5")
            for j, b in enumerate(Bs):                                   # 別的 peak：小一點的點
                more = [x for q in lines.get((b, way), ())[-1:] if np.isfinite(ic[way][j]) for x in scan_peaks(*q, ic[way][j])]
                ax[0].plot([b] * len(more), np.array(more) * sign * k, ".", ms=1.8, color="#5ec8e5")
    if ic:
        ax[1].set_ylabel(f"$I_c$ ({unit})")
        ax[1].legend(frameon=False, fontsize=8)
    if both:
        ax[2].axhline(0, color="0.6", lw=0.8)
        ax[2].plot(Bs, (ic["+"] - ic["-"]) * k, "o-", ms=3, lw=1, color="k")
        ax[2].set_ylabel(f"$I^+ + I^-$ ({unit})")
    ax[-1].set_xlabel(f"$B_{scan_axis}$ (mT)")
    os.makedirs("scan_figures", exist_ok=True)
    fig.savefig(os.path.join("scan_figures", f"run{runs[0]}_scan_{T_K:g}K.png"), dpi=300)
    plt.show()


def scan_read(run):
    """讀一筆存好的掃場 2D → {"+": {磁場 mT: (I_c, 跳上去多高, 沒有看到 I_c 又還是 0 的掃到多少, 上面跳得最大的那一個在哪裡)}, "-": …}, 磁場往上走嗎；不是掃場的、不到 15 個磁場的 → None。
    一路從 -I 掃過 0 到 +I 的也不要：先到的那一邊是退回的電流，和另一邊不能直接比。"""
    if run in memo_:
        return memo_[run]
    memo_[run] = None
    data = load_by_id(run)
    names = [p.name for p in data.get_parameters()]
    volt = next((n for n in [VOLT[0].full_name] + [n for n in names if "volt" in n.lower() and "AC" not in n] if n in names), None)
    if volt is None:
        return None
    got = data.get_parameter_data(volt)[volt]
    field = next((k for k in got if k != volt and "field" in k.lower()), None)
    amp = next((k for k in got if k not in (volt, field) and "field" not in k.lower()), None)
    if field is None or amp is None:
        return None
    b, i, v = (np.asarray(got[k], float).ravel() for k in (field, amp, volt))
    ok = np.isfinite(b) & np.isfinite(i) & np.isfinite(v)
    b, i, v = np.round(1e3 * b[ok], 3), i[ok], v[ok]
    every, first = np.unique(b, return_index=True)
    if len(every) < 15 or min(i.max(), -i.min()) > 0.05 * max(i.max(), -i.min()):
        return None
    o = np.argsort(b, kind="stable")
    out, w = {"+": {}, "-": {}}, "+" if i.max() > -i.min() else "-"
    raw_[run] = {}
    for x, k in zip(every, np.split(o, np.flatnonzero(np.diff(b[o])) + 1)):
        if len(k) < 20:
            continue
        k = k[np.argsort(np.abs(i[k]), kind="stable")]
        ic = scan_ic(i[k], v[k])
        raw_[run][float(x)] = (np.abs(i[k]), (v[k] - np.median(v[k][:3])) * (1 if w == "+" else -1), ic)
        j = int(np.searchsorted(np.abs(i[k]), ic)) if np.isfinite(ic) else 0
        out[w][float(x)] = (ic, abs(float(np.median(v[k][j:j + 3]) - np.median(v[k][max(j - 3, 0):j]))) if 0 < j < len(k) else np.nan, abs(float(np.median(v[k][-3:]) - np.median(v[k][:3]))), float(np.abs(i[k]).max()), (scan_peaks(i[k], v[k], ic, 1) + [np.nan])[0] if np.isfinite(ic) else np.nan)
    high = [q[1] for q in out[w].values() if np.isfinite(q[1])]
    for x, (ic, h, end, far, two) in out[w].items():                              # 掃到最大電流還沒有跳：真正的 I_c 更大
        out[w][x] = (ic, h, far if not np.isfinite(ic) and high and end < 0.2 * float(np.median(high)) else np.nan, two)
    raw_[run] = (w, raw_[run])
    memo_[run] = out, bool(first[-1] > first[0])
    return memo_[run]


def scan_sets(want, only=None, way=None):
    """每個溫度要用哪幾筆（want = COMPARE 的寫法）→ {K: ([run…], [scan_read 的結果…])}。"""
    rows = scan_rows()[1]
    if want != "auto":
        pick = [int(r) for q in want for r in (q if isinstance(q, (tuple, list)) else (q,))]
        rows = [(r, n) for r, n in rows if r in pick]
        if len(rows) < len(set(pick)):
            print(f"⚠ COMPARE 裡的 run {'、'.join(str(r) for r in pick if r not in dict(rows))} 不在這個 database")
    else:
        pins = re.findall(r"[IV][+-]_\w+", CONTACTS)
        rows = [(r, n) for r, n in rows if re.findall(r"[IV][+-]_\w+", n) == pins and f"B{scan_axis}" in n]
    out = {}
    for T in sorted({scan_kelvin(n) for _r, n in rows} - {None}):
        if only is not None and T != only:
            continue
        for ask in ((way,) if way is not None or want != "auto" else (B[1] > B[0], None)):      # 反過來掃的也有：先拿和 B 同一個方向的，每個溫度同一個方向才能比；沒有才拿另一個
            took, data, up, looked = [], [], ask, 0                      # only、way：只看這個溫度、這個掃場方向（True = 往上）
            for run, _n in [q for q in rows if scan_kelvin(q[1]) == T][::-1]:    # 從最新的往回找
                full = {w for d in data for w in "+-" if d[w]} == {"+", "-"}
                if want == "auto" and (looked >= (12 if way is None and ask is None else 30) or full and took[-1] - run > 2):
                    break
                looked += 1
                print(f"\r讀 {T:g} K 的 run {run} …          ", end="", flush=True)
                try:
                    one = scan_read(run)
                except Exception as e:                                       # 一筆讀不了：跳過，其他照看
                    one = None
                    print(f"\rrun {run} 讀不了（{type(e).__name__}：{e}，第 {e.__traceback__.tb_next.tb_lineno if e.__traceback__.tb_next else e.__traceback__.tb_lineno} 行），先跳過          ")
                if one is None or want == "auto" and up is not None and one[1] != up:      # 磁場往另一邊掃的：磁滯不一樣，不混在一起
                    continue
                up = one[1] if up is None else up
                took.append(run)
                data.append(one[0])
            if {w for d in data for w in "+-" if d[w]} == {"+", "-"}:
                break
        if want == "auto":                                               # 掃到一半就停的：整段都量完的那幾筆已經有那些磁場，就不要
            whole = {w: [d[w] for d in data if len(d[w]) >= 0.9 * max(len(q[w]) for q in data)] for w in "+-"}
            use = [any(d[w] and (len(d[w]) >= 0.9 * max(len(q[w]) for q in data) or not set(d[w]) <= {b for q in whole[w] for b in q}) for w in "+-") for d in data]
            took, data = [r for r, u in zip(took, use) if u], [d for d, u in zip(data, use) if u]
        if {w for d in data for w in "+-" if d[w]} == {"+", "-"}:
            out[T] = took[::-1], data, up
        elif took and way is None:
            print(f"\r{T:g} K：只有一邊電流的（run {'、'.join(map(str, took[::-1]))}），不畫          ")
    print("\r" + " " * 40 + "\r", end="")
    return out


def scan_curves(sets):
    """每個溫度：好幾趟平均、兩邊配起來 → [dict(name, color, B, p = I+, m = |I-|, odd = 兩邊不是同一種跳, more = ΔI 至少多少)…]，同時印每個溫度的結果。"""
    k, unit = (1e6, "uA") if I_MAX >= 1e-6 else (1e9, "nA")
    out = []
    for T, color in zip(sets, plt.cm.plasma(np.linspace(0.02, 0.82, len(sets)))):
        runs, data, up = sets[T]
        side, val, ats = {}, {}, {}
        for w in "+-":
            have = [d[w] for d in data if d[w]]
            ats[w] = np.array(sorted({b for d in have for b in d}))
            val[w] = np.array([[d.get(b, (np.nan,) * 4) for b in ats[w]] for d in have], float)
        for w in "+-":
            mid = [np.array([f(q[np.isfinite(q)]) if np.isfinite(q).any() else np.nan for q in val[w][:, :, j].T]) for j, f in ((0, np.mean), (1, np.median), (2, np.max), (3, np.mean))]
            side[w] = ats[w], mid[0], mid[1], np.where(np.isfinite(mid[0]), np.nan, mid[2]), mid[3]
        B_, p, hp, op, p2 = side["+"]
        near = np.abs(B_[:, None] - side["-"][0][None]).argmin(axis=1)       # 兩邊的磁場不一定一樣：找最近的，差超過半格的不算
        both = np.abs(side["-"][0][near] - B_) <= 0.6 * np.median(np.diff(B_))
        m, hm, om, m2 = (np.where(both, side["-"][j][near], np.nan) for j in (1, 2, 3, 4))
        d, ok = p - m, np.isfinite(p - m)
        if ok.sum() < 5:
            print(f"{T:g} K（run {'、'.join(map(str, runs))}）：兩邊都看得到 I_c 的磁場只有 {ok.sum()} 個，不畫")
            continue
        odd = ok & (np.maximum(hp, hm) > 5 * np.minimum(hp, hm))             # 跳上去的高度差五倍以上：一邊是先跳的一小步、一邊是大跳
        least = np.where(ok, np.nan, np.where(np.isfinite(p), p, op) + np.where(np.isfinite(m), m, om))
        fair = np.where(odd, np.nan, d) if (ok & ~odd).sum() >= 5 else d     # 最大、最小只看兩邊同一種跳的
        five = np.array([np.median(q[np.isfinite(q)]) if np.isfinite(fair[j]) else np.nan for j in range(len(d)) for q in (fair[max(j - 2, 0):j + 3],)])      # 旁邊五個磁場取中間的：不被單獨一點帶走
        hi, lo, top = int(np.nanargmax(five)), int(np.nanargmin(five)), int(np.nanargmax(p + m))
        lost, over = both & ~ok, np.isfinite(least)
        said = (f"{T:g} K（run {'、'.join(map(str, runs))}{'' if up else '，磁場往下掃'}）：ΔI 最大 {(p + m)[top] * k:.4g} {unit}（{B_[top]:g} mT）；I+ + I- 從 {five[hi] * k:+.3g}（{B_[hi]:g} mT）到 {five[lo] * k:+.3g} {unit}（{B_[lo]:g} mT）"
              + (f"；{lost.sum()} 個磁場有一邊沒有看到 I_c" + (f"，其中 {over.sum()} 個是掃到的電流不夠大（三角形 = 至少這麼大）" if over.any() else "") if lost.any() else "") + (f"；{odd.sum()} 個磁場兩邊不是同一種跳（空心），先不要當成二極體效應" if odd.any() else ""))
        halves = [fair[(B_ * g > 0.05 * np.abs(B_).max()) & np.isfinite(fair)] for g in (-1, 1)]      # 負磁場、正磁場各平均差多少：過 0 有沒有換號
        mean = [float(np.mean(h)) if len(h) > 5 else np.nan for h in halves]
        err = [float(np.std(h) / np.sqrt(len(h) / 5)) if len(h) > 5 else np.nan for h in halves]      # 旁邊幾個磁場會一起動：當作五個算一個
        sure = [abs(m_) > 3 * e_ for m_, e_ in zip(mean, err)]
        jde = ("看不出正負差" if not any(sure) else "過 0 換號，像磁場造成的二極體效應" if all(sure) and mean[0] * mean[1] < 0 else "正、負磁場同一邊：零磁場也有，或電流、電壓的零點偏掉" if all(sure) else "只有一邊的磁場看得出來，再多量幾趟") if np.isfinite(mean + err).all() else "磁場只有一邊，看不出有沒有換號"
        said += (f"\n　　I+ + I- 平均：負磁場 {mean[0] * k:+.3g} ± {err[0] * k:.2g}、正磁場 {mean[1] * k:+.3g} ± {err[1] * k:.2g} {unit} → {jde}" if np.isfinite(mean + err).all() else f"\n　　{jde}")
        out.append(dict(T=T, name=f"{T:g} K ({'/'.join(map(str, runs)) if len(runs) < 5 else f'{runs[0]}-{runs[-1]}'})", color=color, B=B_, p=p, m=m, odd=odd, more=least, p2=p2, m2=m2, said=said))
    print("\n【JDE：大的那一跳（上面畫的 I_c）】")
    for q in out:
        print(q["said"])
    return out


def scan_same(runs):
    """好幾趟裡，大的那一跳整條差 2.5 % 以上的（溫度變了）不要 → (用哪幾筆, 不用的)。兩筆（+I、-I）是一趟。"""
    size = {r: np.nanmedian([q[2] for q in raw_[r][1].values()]) for r in runs}
    mid = {w: np.nanmedian([size[r] for r in runs if raw_[r][0] == w]) for w in "+-"}
    bad = [r for r in runs if abs(size[r] / mid[raw_[r][0]] - 1) > 0.025]
    bad += [r + d for r in bad for d in (1, -1) if r + d in runs and raw_[r + d][0] != raw_[r][0] and abs(size[r + d] / mid[raw_[r + d][0]] - 1) > 0.015]
    good = [r for r in runs if r not in bad]
    return (good, sorted(set(bad))) if {raw_[r][0] for r in good} == {"+", "-"} else (list(runs), [])


def scan_cross(at, g, left, main, level, near, usual):
    """每個磁場第一次連續超過 level 的電流；大的那一跳之前都沒有 → 就是大的那一跳。"""
    got = {}
    for w in "+-":
        got[w] = main[w].copy()
        for n in range(len(at)):
            y, far = left[w][n], 3 * near
            over = np.where(np.isfinite(y), y > level, True)             # 跳上去之後當作一直超過
            hit = [j for j in np.flatnonzero(over[:-far] & np.isfinite(y[:-far]) & (g[:-far] > 0.1 * usual)) if over[j:j + far].all()]
            if hit and np.isfinite(main[w][n]):
                j = hit[0]
                x = g[j] if j == 0 or not y[j] > y[j - 1] else g[j - 1] + (level - y[j - 1]) / (y[j] - y[j - 1]) * (g[j] - g[j - 1])
                got[w][n] = min(x, main[w][n])
    return got


def scan_low(runs):
    """電壓第一次離開 0 的電流（照定義最小的 I_c），兩邊、每個磁場 → dict；看不出有更早的小台階 → None。
    好幾趟的同一個磁場先平均電壓；扣掉一直都在的小電阻（接線、接觸），剩下的連續超過雜訊五倍 = 離開 0。大的那一跳之前都沒有 → 就是大的那一跳。"""
    sides = {w: [raw_[r][1] for r in runs if raw_[r][0] == w] for w in "+-"}
    at = np.array(sorted({b for q in sides["+"] for b in q} & {b for q in sides["-"] for b in q}))
    tops = np.array([q[b][2] for w in "+-" for q in sides[w] for b in q], float)
    if len(at) < 15 or np.isfinite(tops).sum() < 15:
        return None
    usual = float(np.nanmedian(tops))
    g = np.linspace(0, 1.02 * float(np.nanmax(tops)), 260)
    V, main = {}, {}
    for w in "+-":
        V[w], main[w] = np.full((len(at), len(g)), np.nan), np.full(len(at), np.nan)
        for n, b in enumerate(at):
            have = [q[b] for q in sides[w] if b in q]
            line = [np.where(g < (ic if np.isfinite(ic) else i.max()) - 0.012 * usual, np.interp(g, i, v), np.nan) for i, v, ic in have]      # 各自只看到大的那一跳之前
            V[w][n] = np.mean(line, axis=0)                              # 有一趟已經跳上去了就不算
            main[w][n] = np.nanmean([ic for _i, _v, ic in have]) if any(np.isfinite(ic) for _i, _v, ic in have) else np.nan
    calm = (g > 0.05 * usual) & (g < 0.28 * usual)
    near = max(int(round(0.03 * usual / (g[1] - g[0]))), 1)
    still = {w: np.tile(calm, (len(at), 1)) for w in "+-"}               # 哪些點還沒離開 0：先用最小的電流，找到之後再用到那裡重算
    for _ in range(3):
        xy = []
        for w in "+-":
            q = np.where(still[w] & np.isfinite(V[w]), V[w], np.nan)
            x = np.where(np.isfinite(q), g, np.nan)
            xy.append(((x - np.nanmean(x, axis=1, keepdims=True)).ravel(), (q - np.nanmean(q, axis=1, keepdims=True)).ravel()))
        x, y = (np.concatenate(z) for z in zip(*xy))
        ok = np.isfinite(x * y)
        slope = float(np.sum(x[ok] * y[ok]) / np.sum(x[ok] ** 2))        # 一直都在的電阻（接線、接觸）：所有磁場同一個
        left = {}
        for w in "+-":
            q = V[w] - slope * g
            q = q - np.nanmean(np.where(still[w], q, np.nan), axis=1, keepdims=True)
            one = np.array([np.convolve(np.pad(np.nan_to_num(z, nan=0.0), near, mode="edge"), np.ones(2 * near + 1) / (2 * near + 1), "valid") for z in q])
            left[w] = np.where(np.isfinite(V[w]), one, np.nan)
        noise = 1.48 * float(np.nanmedian(np.abs(np.concatenate([left[w][still[w]] for w in "+-"]))))
        line_ = max(5 * noise, 1e-7)
        first = scan_cross(at, g, left, main, line_, near, usual)
        still = {w: (g > 0.05 * usual) & (g[None] < np.maximum(0.8 * np.nan_to_num(first[w], nan=0.35 * usual), 0.28 * usual)[:, None]) for w in "+-"}
    other = scan_cross(at, g, left, main, 2 * line_, near, usual)
    early = {w: first[w] < 0.88 * main[w] for w in "+-"}
    if max(early[w].mean() for w in "+-") < 0.25:
        return dict(none=True, level=line_, B=at, P=main["+"], M=main["-"])
    return dict(none=False, B=at, p=first["+"], m=first["-"], p2=other["+"], m2=other["-"], P=main["+"], M=main["-"], level=line_, g=g, V=V, early=early)


def scan_halves(B_, d):
    """I+ + I- 在負磁場、正磁場各平均多少 ± → (平均, ±, 結論)。"""
    ok = np.isfinite(d)
    parts = [d[(B_ * s > 0.05 * np.abs(B_).max()) & ok] for s in (-1, 1)]
    if min(len(q) for q in parts) < 6:
        return None
    rough = [q - np.array([np.median(q[max(j - 2, 0):j + 3]) for j in range(len(q))]) for q in parts]      # 差本來就隨磁場變：只算和旁邊幾個磁場比的亂跳
    mean, err = [float(np.mean(q)) for q in parts], [float(max(np.std(q), np.std(np.diff(p)) / 2) / np.sqrt(len(q) / 5)) for q, p in zip(rough, parts)]
    sure = [abs(a) > 3 * e for a, e in zip(mean, err)]
    return mean, err, ("看不出正負差" if not any(sure) else "過 0 換號" if all(sure) and mean[0] * mean[1] < 0 else "正、負磁場同一邊" if all(sure) else "只有一邊的磁場看得出來")


def scan_first(T):
    """JDE 看電壓第一次離開 0 的地方：同一個溫度，磁場往上掃、往下掃各一組，放在同一張比。"""
    k, unit, u = (1e6, "uA", "μA") if I_MAX >= 1e-6 else (1e9, "nA", "nA")
    print(f"\n【JDE：{T:g} K，電壓第一次離開 0 的地方（最小的 I_c）】")
    got, jump = {}, {}
    for way, name in ((True, "往上掃"), (False, "往下掃")):
        sets = scan_sets("auto" if COMPARE in (None, "auto") else COMPARE, T, way)
        if T not in sets:
            continue
        runs, bad = scan_same(sets[T][0])
        q = scan_low(runs)
        txt = "、".join(map(str, runs)) + (f"；{'、'.join(map(str, bad))} 溫度變了，不用" if bad else "")
        if q is None or q["none"]:
            print(f"{name}（run {txt}）：" + ("資料太少，看不出來" if q is None else f"大的那一跳之前電壓都是 0（到 {q['level'] * 1e6:.2g} μV 以內），沒有更早的小台階：看上面大的那一跳就好"))
            big = scan_halves(q["B"], q["P"] - q["M"]) if q is not None and "P" in q else None
            if big is not None:                                          # 沒有小台階：往上掃、往下掃比大的那一跳
                jump[way] = big
                print(f"　　大的那一跳 I+ + I- 平均：負磁場 {big[0][0] * k:+.3g} ± {big[1][0] * k:.2g}、正磁場 {big[0][1] * k:+.3g} ± {big[1][1] * k:.2g} {unit} → {big[2]}")
            continue
        half, twice = scan_halves(q["B"], q["p"] - q["m"]), scan_halves(q["B"], q["p2"] - q["m2"])
        flip = np.interp(-q["B"], q["B"], q["m"], left=np.nan, right=np.nan)
        far = np.isfinite(q["p"] - flip) & np.isfinite(q["p"] - q["m"])
        a, b = (float(np.sqrt(np.mean((q["p"] - y)[far] ** 2))) for y in (q["m"], flip))
        size = float(np.nanmedian(np.r_[q["p"], q["m"]]))
        print(f"{name}（run {txt}）：超過 {q['level'] * 1e6:.2g} μV 算離開 0；一般在 {size * k:.3g} {unit}，大的那一跳在 {np.nanmedian(np.r_[q['P'], q['M']]) * k:.3g} {unit}")
        if half is None:
            print("　　磁場只有一邊，看不出有沒有換號")
        else:
            same = twice is not None and twice[2] == half[2] and all(x * y > 0 for x, y in zip(half[0], twice[0]))
            print(f"　　I+ + I- 平均：負磁場 {half[0][0] * k:+.3g} ± {half[1][0] * k:.2g}、正磁場 {half[0][1] * k:+.3g} ± {half[1][1] * k:.2g} {unit}（大約 {100 * max(map(abs, half[0])) / size:.0f} %）→ {half[2]}"
                  + ("" if half[2] == "看不出正負差" else "；標準放寬兩倍也一樣" if same else "；⚠ 標準放寬兩倍就不一樣，不可靠"))
            if half[2] != "看不出正負差":
                print(f"　　I+ 和 |I-| 差 {a * k:.3g}，和磁場翻過來的 |I-| 差 {b * k:.3g} {unit}" + ("：翻過來比較像，是二極體效應該有的對稱" if b < 0.8 * a else "：不翻比較像，正負沒有差" if a < 0.8 * b else "：分不出來"))
        got[way] = dict(q, half=half, runs=runs, flip=flip)
    if len(got) == 2 and all(q["half"] for q in got.values()):
        (x, _e, xs), (y, _f, ys) = got[True]["half"], got[False]["half"]
        both = xs == ys == "過 0 換號"
        print("　→ " + ("兩個方向都過 0 換號、而且同一邊：不是掃場方向（磁通卡住）造成的，很像真的二極體效應（樣品兩邊邊緣不一樣也會這樣，要看對稱、對溫度才分得出來）" if both and x[0] * y[0] > 0 else "兩個方向換號的邊相反：跟著掃場方向走，像磁通卡住，不是二極體效應" if both
                        else "兩個方向都看不出正負差" if xs == ys == "看不出正負差" else f"往上掃：{xs}；往下掃：{ys}。兩個方向不一樣，還不能說是二極體效應"))
    elif len(got) == 1:
        print(f"　→ 只有{'往上' if True in got else '往下'}掃的：還要反過來掃一次（BACK = 1；或只補反掃：B = ({B[1]:g}, {B[0]:g}, {abs(B[2]):g})、PASSES = 1、BACK = 0），兩個方向一樣才算數")
    if len(jump) == 2 and not got:
        (x, _e, xs), (y, _f, ys) = jump[True], jump[False]
        print("　→ " + ("兩個方向都過 0 換號、而且同一邊：不是掃場方向（磁通卡住）造成的" if xs == ys == "過 0 換號" and x[0] * y[0] > 0 and x[1] * y[1] > 0 else
                       "兩個方向都過 0 換號，可是反過來：跟著掃場方向走，是磁通卡住造成的，不是二極體效應" if xs == ys == "過 0 換號" else
                       f"往上掃：{xs}；往下掃：{ys}"))
    if not got:
        return
    fig, ax = plt.subplots(3, 1, figsize=(7.2, 10), sharex=True, layout="constrained", gridspec_kw={"height_ratios": [1.5, 1, 1]})
    for way, q in got.items():
        full, tag = dict(ls="-", mfc=None) if way else dict(ls="--", mfc="white"), ("B up" if way else "B down") + f" ({'/'.join(map(str, q['runs'])) if len(q['runs']) < 5 else str(q['runs'][0]) + '-' + str(q['runs'][-1])})"
        for y, big, color, lab in ((q["p"], q["P"], "#b2182b", "$I^+$"), (q["m"], q["M"], "#2166ac", "$|I^-|$")):
            ax[0].plot(q["B"], big * k, "-", lw=0.8, alpha=0.35, color=color)
            ax[0].plot(q["B"], y * k, "o", ms=3, lw=1.1, color=color, label=f"{lab} {tag}", **full)
        ax[1].plot(q["B"], (q["p"] - q["m"]) * k, "o", ms=3, lw=1.1, color="k", label=tag, **full)
        j = int(np.argmin(np.abs(q["g"] - 1.15 * np.nanmedian(np.r_[q["p"], q["m"]]))))      # 固定一個電流看電壓：不用挑標準
        for w, color, lab in (("+", "#b2182b", "+I"), ("-", "#2166ac", "$-$I")):
            ax[2].plot(q["B"], q["V"][w][:, j] * 1e6, "o", ms=3, lw=1.1, color=color, label=f"{lab}, {q['g'][j] * k:.3g} {u}" if way == max(got) else None, **full)
        if way == max(got):
            ax[2].plot(-q["B"], q["V"]["-"][:, j] * 1e6, ":", lw=1.4, color="#2166ac", label="$-$I, B flipped")
    ax[0].set_ylabel(f"first |V| > {next(iter(got.values()))['level'] * 1e6:.2g} μV ({u})")
    ax[0].set_title(f"{T:g} K (thin lines: the large jump)", fontsize=10)
    ax[1].axhline(0, color="0.6", lw=0.8)
    ax[1].set_ylabel(f"$I^+ + I^-$ ({u})")
    ax[2].set_ylabel("|V| (μV)")
    ax[2].set_xlabel(f"$B_{scan_axis}$ (mT)")
    for one in ax:
        one.axvline(0, color="0.8", lw=0.8, zorder=0)
        one.legend(frameon=False, fontsize=8, ncol=2)
    fig.savefig(os.path.join("scan_figures", f"JDE_first_{T:g}K.png"), dpi=300)
    lines = [(1 if way else -1, b, q["p"][n], -q["m"][n], q["p"][n] - q["m"][n], q["P"][n], -q["M"][n]) for way, q in got.items() for n, b in enumerate(q["B"])]
    np.savetxt(os.path.join("scan_figures", f"JDE_first_{T:g}K.csv"), np.array(lines), delimiter=",", header="sweep (1 up, -1 down),B (mT),first I+ (A),first I- (A),first I+ + I- (A),large jump I+ (A),large jump I- (A)", comments="")
    plt.show()
    print(f"圖：scan_figures 的 JDE_first_{T:g}K（最下面那格：固定一個電流，+I 和「磁場翻過來的 -I」疊得起來 = 二極體效應的對稱）")


def scan_five(y):
    """旁邊五個磁場平均（空的不算）。"""
    return np.array([np.mean(q[np.isfinite(q)]) if np.isfinite(y[j]) and np.isfinite(q).sum() > 2 else np.nan for j in range(len(y)) for q in (y[max(j - 2, 0):j + 3],)])


def scan_second(curves):
    """第一個（I_c）上面跳得最大的那個 peak：隨磁場怎麼動、兩邊一不一樣大、是不是被第一個帶著走。這時候接面已經有電壓，會發熱；兩邊不一樣大不能直接叫 JDE。"""
    k, unit = (1e6, "μA") if I_MAX >= 1e-6 else (1e9, "nA")
    use = []
    print("\n【第二個 peak：接面已經有電壓，不算 JDE】")
    for q in curves:
        seen = [np.isfinite(y).mean() for y in (q["p2"], q["m2"])]
        if min(seen) < 0.4:
            print(f"{q['T']:g} K：上面沒有看到第二個 peak（或電流掃得不夠遠、和第一個一起跳）")
            continue
        two = [scan_five(y) for y in (q["p2"], q["m2"])]
        one = [scan_five(y) for y in (q["p"], q["m"])]
        mid = float(np.nanmedian(np.concatenate(two)))
        swing = float(np.mean([np.nanpercentile(y, 95) - np.nanpercentile(y, 5) for y in two])) / 2
        rough = float(np.median([1.05 * np.nanmedian(np.abs(np.diff(y[np.isfinite(y)]))) for y in (q["p2"], q["m2"])]))      # 每個磁場隨機跳多少
        pairs = [(x[g], y[g]) for x, y in zip(one, two) for g in (np.isfinite(x) & np.isfinite(y),) if g.sum() > 10]
        link = [float(np.corrcoef(x, y)[0, 1]) for x, y in pairs if np.std(x) > 0 and np.std(y) > 0]
        d = scan_five(q["p2"] - q["m2"])
        hi, lo = (int(f(d)) for f in (np.nanargmax, np.nanargmin))
        still = swing < max(1.5 * rough, 0.01 * mid)
        rho = float(np.mean(link)) if link else 0.0
        print(f"{q['T']:g} K 第二個 peak：{mid * k:.4g} {unit.replace('μ', 'u')}，" + ("幾乎不隨磁場變" if still else f"隨磁場上下 ±{100 * swing / mid:.1f} %")
              + ("" if still or not link else f"，{'和第一個一起動' if rho > 0.6 else '和第一個相反' if rho < -0.6 else '和第一個沒有一起動'}（相關 {rho:+.2f}）")
              + f"；兩邊相加從 {d[hi] * k:+.3g}（{q['B'][hi]:g} mT）到 {d[lo] * k:+.3g} {unit.replace('μ', 'u')}（{q['B'][lo]:g} mT），雜訊約 ±{rough * k / np.sqrt(2.5):.2g}")
        use.append(q)
    if not use:
        return
    fig, ax = plt.subplots(3, 1, figsize=(7.2, 10), layout="constrained")
    for q in use:
        for y, one, sign, mark in ((q["p2"], q["p"], 1, "o"), (q["m2"], q["m"], -1, "s")):
            ax[0].plot(q["B"], sign * y * k, mark + "-", ms=2.6, lw=1, color=q["color"], label=q["name"] if sign > 0 else None)
            ax[2].plot(one * k, y * k, mark, ms=3, color=q["color"], mfc=q["color"] if sign > 0 else "white", label=f"{q['T']:g} K  {'$I^+$' if sign > 0 else '$|I^-|$'}")
        ax[1].plot(q["B"], (q["p2"] - q["m2"]) * k, "o-", ms=2.6, lw=1, color=q["color"])
    for one in ax[:2]:
        one.axhline(0, color="0.6", lw=0.8, zorder=0)
        one.set_xlabel(f"$B_{scan_axis}$ (mT)")
    ax[0].set_ylabel(f"second jump ({unit})")
    ax[1].set_ylabel(f"second jump: $I^+ + I^-$ ({unit})")
    ax[2].set_ylabel(f"second jump ({unit})")
    ax[2].set_xlabel(f"first jump $I_c$ ({unit})")
    ax[2].set_title("one point per field; on a line = the second jump follows the first (e.g. heating)", fontsize=9)
    ax[0].legend(frameon=False, fontsize=8, ncol=min(len(use), 4), loc="lower center", bbox_to_anchor=(0.5, 1.0))
    ax[2].legend(frameon=False, fontsize=7, ncol=2)
    fig.savefig(os.path.join("scan_figures", "compare_T_second.png"), dpi=300)
    plt.show()


def scan_panel(one, kind, curves, legend):
    """畫一張：kind = "Ic"、"dI"、"sum"、"eta"。"""
    k, unit = (1e6, "μA") if I_MAX >= 1e-6 else (1e9, "nA")
    one.axhline(0, color="0.6", lw=0.8, zorder=0)
    for q in curves:
        p, m, odd = q["p"], q["m"], q["odd"]
        lines = {"Ic": ((p * k, "o"), (-m * k, "s")), "dI": (((p + m) * k, "o"),), "sum": (((p - m) * k, "o"),), "eta": ((100 * (p - m) / (p + m), "o"),)}[kind]
        for n, (y, mark) in enumerate(lines):
            one.plot(q["B"], y, "-", lw=1.1, color=q["color"], label=q["name"] if n == 0 else None)
            one.plot(q["B"][~odd], y[~odd], mark, ms=2.6, color=q["color"])
            one.plot(q["B"][odd], y[odd], mark, ms=4, mfc="white", mec=q["color"], mew=0.9)
        if kind == "dI":
            one.plot(q["B"], q["more"] * k, "^", ms=4, mfc="white", mec=q["color"], mew=0.9)
    if legend:
        if any(q["odd"].any() for q in curves):
            one.plot([], [], "o", ms=4, mfc="white", mec="0.3", label="open: small step on one side, big jump on the other")
        if kind == "dI" and any(np.isfinite(q["more"]).any() for q in curves):
            one.plot([], [], "^", ms=4, mfc="white", mec="0.3", label="at least this large (sweep too short)")
        one.legend(frameon=False, fontsize=8, ncol=2, loc="lower center", bbox_to_anchor=(0.5, 1.0))
    if kind == "dI":
        one.set_ylim(bottom=0)
    one.set_ylabel({"Ic": f"$I_c$ ({unit})", "dI": rf"$\Delta I = I^+ - I^-$ ({unit})", "sum": f"$I^+ + I^-$ ({unit})", "eta": r"$\eta = (I^+ + I^-)\,/\,(I^+ - I^-)$ (%)"}[kind])


def scan_compare():
    """每個溫度疊在一起：I+ 和 I-、ΔI（超導範圍多寬）、I+ + I-（正、負差多少）、η 對磁場。每個溫度都用同一種找法（第一次跳上去的地方）。整張顯示，四張另外各存一個檔。"""
    sets = scan_sets(COMPARE)
    curves = scan_curves(sets) if sets else []
    if not curves:
        print("沒有可以疊在一起的：要同一組接點、同一個磁場方向，+I、-I 都有")
        return
    os.makedirs("scan_figures", exist_ok=True)
    kinds = ("Ic", "dI", "sum", "eta")
    for kind in kinds:                                                       # 單獨一張一張的：直接貼投影片
        fig, one = plt.subplots(figsize=(7.2, 4.5), layout="constrained")
        scan_panel(one, kind, curves, True)
        one.set_xlabel(f"$B_{scan_axis}$ (mT)")
        fig.savefig(os.path.join("scan_figures", f"compare_T_{kind}.png"), dpi=300)
        plt.close(fig)
    fig, ax = plt.subplots(4, 1, figsize=(7.2, 12.5), sharex=True, layout="constrained", gridspec_kw={"height_ratios": [1.3, 1.3, 1.3, 1]})
    for n, (one, kind) in enumerate(zip(ax, kinds)):
        scan_panel(one, kind, curves, False)
        if n == 0:
            one.legend(frameon=False, fontsize=8, ncol=min(len(curves), 4), loc="lower center", bbox_to_anchor=(0.5, 1.0))
    ax[-1].set_xlabel(f"$B_{scan_axis}$ (mT)")
    fig.savefig(os.path.join("scan_figures", "compare_T.png"), dpi=300)
    table = [(q["T"], b, q["p"][j], -q["m"][j], q["p"][j] + q["m"][j], q["p"][j] - q["m"][j], 100 * (q["p"][j] - q["m"][j]) / (q["p"][j] + q["m"][j]), int(q["odd"][j]), q["more"][j], q["p2"][j], -q["m2"][j])
             for q in curves for j, b in enumerate(q["B"]) if np.isfinite(q["p"][j] + q["m"][j]) or np.isfinite(q["more"][j])]
    np.savetxt(os.path.join("scan_figures", "compare_T.csv"), np.array(table), delimiter=",", header="T (K),B (mT),I+ (A),I- (A),dI = I+ - I- (A),I+ + I- (A),eta (%),different jumps,dI at least (A),second I+ (A),second I- (A)", comments="", fmt="%.8g")
    plt.show()
    print("空心圓 = 一邊是先跳的一小步、一邊是大跳；空心三角形 = 至少這麼大（掃到的電流不夠）。單獨一張一張的在 scan_figures：compare_T_Ic、_dI、_sum、_eta")
    try:
        scan_first(min((q["T"] for q in curves), key=lambda T: abs(T - (T_K or 0))))
    except Exception as e:                                               # 這一張畫不出來，其他照畫
        print(f"（看小台階的那張畫不出來：{type(e).__name__}：{e}，第 {e.__traceback__.tb_next.tb_lineno if e.__traceback__.tb_next else e.__traceback__.tb_lineno} 行）")
    scan_second(curves)


def scan_back():
    """BACK = "ask"：正著掃完，電流在 0，問你要不要反過來掃。"""
    if BACK != "ask":
        return True
    try:
        return input("正著掃完了。要反過來掃一趟嗎？要就打 y 再按 Enter，不要就直接按 Enter：").strip().lower() in ("y", "yes", "要", "1")
    except (EOFError, KeyboardInterrupt):
        return False


def scan_start():
    """照最上面的設定量（DO = 0 只檢查，DO = 2 只畫每個溫度疊在一起）。"""
    global DO, _, again_, back_, turn_, whole_run_, at0_, at_, auto_, c_, done_, each_, fields_, fine_, first_, from_, go_, got_, here_, hours_, i_, j_, k_, keep_, known_, \
        last_, least_, left_, lines_, lost_, m_, mean_, memo_, miss_, more_, most_, n_, need_, off_, ok_, one_, open_, out_, p_, r_, raw_, row_, \
        rows_, runs_, s_, same_, say_, scan_axis, scan_said, seen_, sets_, side_, size_, step_, stop_, sum_, t0_, t_, tab_, to_, trail_, try_, v_, w_, \
        warm_, ways_, whole_, why_, wide_, x_, y, zero_
    got_ = re.search(r"(?:^|_)([xyz])(?:$|_)", str(getattr(FIELD, "full_name", "")))
    scan_axis = got_.group(1) if got_ else "y"
    if WAY not in ("+-", "+", "-", "full"):
        raise ValueError('WAY 要寫 "+-"、"+"、"-" 或 "full"')
    least_, most_ = (2, 5) if PASSES == "auto" else PASSES if isinstance(PASSES, (tuple, list)) else (PASSES, PASSES)
    if not I_MAX:
        raise ValueError("I_MAX 要自己填：這個樣品能承受的最大電流 (A)，例如 500e-6")
    if not T_K:
        raise ValueError("T_K 還沒填：現在的溫度 (K)")
    if DO not in (0, 1, 2) or not (COMPARE in ("auto", None) if COMPARE is None or isinstance(COMPARE, str) else len(COMPARE)):
        raise ValueError('DO 要寫 0、1 或 2；COMPARE 要寫 "auto"、None，或 run 編號，例如 [12, 13]')
    if I_LIMIT is not None and not I_MAX <= I_LIMIT <= 5 * I_MAX:
        raise ValueError(f"I_LIMIT 要寫 None，或比 I_MAX 大、不超過五倍 (A)，例如 {1.5 * I_MAX:.3g}；現在是 {I_LIMIT}")
    if not I_MAX > 0 or REPEAT < 1 or not 1 <= least_ <= most_:
        raise ValueError('I_MAX 要大於 0（-I 程式自己會翻），REPEAT 至少 1，PASSES 要寫 "auto"、幾趟，或 (至少, 最多)')
    if POINTS < (80 if WAY == "full" else 40):
        raise ValueError(f"POINTS = {POINTS} 太少，軟體讀不出 I_c：最少 {80 if WAY == 'full' else 40}。想省時間，把 B 的一格改大（例如 0.25 → 0.5，時間少一半）")
    if isinstance(BACK, str) and BACK != "ask" or not isinstance(BACK, str) and (BACK < 0 or BACK != int(BACK)):
        raise ValueError('BACK 要寫 0（不反掃）、1、2（反過來掃幾趟）或 "ask"（量完先問你）')
    if len(B) != 3 or not B[2] or abs(B[1] - B[0]) < 2 * abs(B[2]):
        raise ValueError("B 要寫成 (從, 到, 一格)，單位是 mT，例如 (-15, 15, 0.25)")
    if max(abs(B[0]), abs(B[1])) < 0.1:
        raise ValueError(f"B 的單位是 mT，不是 T：{B} 會變成不到 0.1 mT")
    fields_ = [round(B[0] + k * abs(B[2]) * (1 if B[1] > B[0] else -1), 5) for k in range(int(round(abs(B[1] - B[0]) / abs(B[2]))) + 1)]
    from_ = round(B[0] - (1 if B[1] > B[0] else -1), 5) if B_FROM == "auto" else B_FROM
    ways_ = ["+", "-"] if WAY == "+-" else [WAY]
    auto_ = FINE == "auto"
    if not auto_ and FINE is not None and not (len(FINE) == 2 and 0 < FINE[0] < FINE[1] <= I_MAX):
        raise ValueError(f'FINE 要寫 "auto"、None，或 (從, 到)：單位是 A、都是正的、不超過 I_MAX，例如 (300e-6, 480e-6)；現在是 {FINE}')
    if PEAKS not in ("auto", None):
        raise ValueError('PEAKS 要寫 "auto" 或 None')
    more_, lost_ = {"+": [], "-": []}, {"+": [], "-": []}                    # 別的 peak：細量哪幾段、（同樣那幾段，連續幾條沒有看到）
    fine_, miss_, trail_ = dict.fromkeys("+-", None if auto_ else FINE), dict.fromkeys("+-", 0), {"+": [], "-": []}      # 每一邊現在細量哪一段、連續幾條沒有看到 I_c、前面幾個磁場的 I_c
    step_ = float(np.diff(scan_path(ways_[0])).min())
    raw_, memo_ = {}, {}                                                                # 每一筆每個磁場的那一條（看小台階用）
    wide_ = {"no": False, "wait": 0.0}                                       # 要不要加大最大電流：不要再問了嗎、等你等了多久
    if DO == 2:
        print(f"不量，只畫每個溫度疊在一起：{CONTACTS}，B{scan_axis}")
        scan_compare() if COMPARE is not None else print("COMPARE = None：沒有東西可以畫")
    else:
        here_, last_, known_, same_ = scan_past()
        zero_, t_ = abs(float(SRC() or 0.0)) < 1e-12, monotonic()
        for _ in range(5):
            [p() for p in VOLT]
            SRC(0.0) if zero_ else SRC()                                         # 電流本來就是 0：再設一次 0，樣品沒有差別，量得到設一次要多久
        each_ = (monotonic() - t_) / 5 + WAIT                                    # 讀電壓、設電流、等
        hours_ = len(fields_) * (1.5 + len(ways_) * REPEAT * ((len(scan_path(ways_[0])) + scan_under() + 10 + (scan_extra(1) * (2 if WAY == "full" else 1) if auto_ and PEAKS else 0)) * each_ + REST)) / 3600

        scan_said = []
        print(f"{CONTACTS}　T = {T_K:g} K{'　' + NOTE if NOTE else ''}\n資料庫：{here_}（接在 run {last_} 後面）")
        print(f"B{scan_axis} " + (f"先走到 {from_:g} mT，再 " if from_ is not None else "") + f"{fields_[0]:g} → {fields_[-1]:g} mT，{len(fields_)} 個磁場（現在 {1e3 * float(FIELD()):.2f} mT）；每個磁場 " + "、".join({"+": "0→+I", "-": "0→-I", "full": "-I→+I"}[w] for w in ways_) + f" 各 {REPEAT} 條，走 {least_ if least_ == most_ else f'{least_}～{most_}'} 趟，到 {scan_text(I_MAX)}，" + ("先掃一條 IV，I_c 附近量細" if auto_ else f"{scan_text(FINE[0])}～{scan_text(FINE[1])} 一格 {scan_text(step_)}，其他快速帶過" if FINE is not None else f"一格 {scan_text(step_)}"))
        print(f"一趟大約 {scan_long(3600 * hours_)}" + (f"，{least_} 趟 {scan_long(3600 * least_ * hours_)}" if least_ > 1 else "") + (f"，最多 {most_} 趟 {scan_long(3600 * most_ * hours_)}" if most_ > least_ else "") + ("以內（跳上去就停，通常少很多）" if FAST else "") + f"（一點 {each_:.2f} 秒）")
        if BACK:
            print(f"正著掃完" + ("先問你要不要" if BACK == "ask" else "再") + f"反過來掃（{fields_[-1]:g} → {fields_[0]:g} mT）" + (f" {int(BACK)} 趟，多 {scan_long(3600 * int(BACK) * hours_)}" if BACK != "ask" else f"，一趟 {scan_long(3600 * hours_)}") + "；不要的話 BACK = 0")
        if not known_:
            print(f"⚠ 這個接點第一次量：確定 {scan_text(I_MAX)} 樣品承受得了？")
        if same_:
            print(f"⚠ 這個接點 {T_K:g} K 已經掃過（run {'、'.join(map(str, same_[-4:]))}）：換了溫度的話，T_K 還沒改")

    if DO != 2:                                                              # 量之前先推：這個溫度的 I_c 會不會比 I_MAX 大
        try:
            need_ = scan_expect()
        except Exception as e_:                                              # 推不出來不影響量測
            need_ = None
            print(f"（看不了以前量的：{type(e_).__name__}）")
        if need_ is not None:
            ok_ = need_[0] <= I_MAX * (1 + 1e-9)
            print(f"{'✓' if ok_ else '⚠'} {T_K:g} K 的 {need_[1]}。I_MAX = {scan_text(I_MAX)} {'夠' if ok_ else '不夠，建議至少 ' + scan_text(scan_round(need_[0]))}")
            if not ok_ and DO == 1:
                try:
                    scan_widen(f"還沒開始量：I_MAX = {scan_text(I_MAX)} 可能不夠", scan_round(need_[0]))
                except (RuntimeError, KeyboardInterrupt) as e_:
                    print(f"✗ {str(e_) or '手動停止，還沒開始量'}")
                    DO = 0
                wide_.update({"no": False, "wait": 0.0})

    for back_ in ([False, True] if BACK else [False]) if DO == 1 else []:       # 正著掃；要反掃的話再反過來掃一次（一樣的做法，各存各的）
        if back_:
            if not turn_:
                break
            fields_ = fields_[::-1]
            from_ = None if from_ is None else round(fields_[0] + (1 if fields_[0] > fields_[-1] else -1), 5)
            least_ = most_ = 1 if BACK == "ask" else int(BACK)
            more_, lost_, trail_ = {"+": [], "-": []}, {"+": [], "-": []}, {"+": [], "-": []}
            fine_, miss_ = dict.fromkeys("+-", None if auto_ else FINE), dict.fromkeys("+-", 0)
            print(f"\n━━━ 反過來掃：{fields_[0]:g} → {fields_[-1]:g} mT，{most_} 趟 ━━━")
        whole_run_ = turn_ = False
        scan_ramp(0.0)
        lines_, seen_, runs_, mean_, done_, again_, at0_ = {}, [], [], [], 0, 0, fields_[0]
        tab_, keep_ = {w: [] for w in ways_}, []
        sets_, open_, at_ = {}, [], None
        try:
            for go_ in range(most_):
                sets_, open_, at_, sum_, t0_ = {}, [], None, [], monotonic()
                wide_["wait"] = 0.0
                try:
                    if from_ is not None:
                        scan_go(from_, True)
                    scan_go(fields_[0], True)
                    if auto_ and not go_:                                      # 先用一條 IV 找 I_c（不存）：先粗的，再用找到的範圍細的確認
                        for w_ in ways_:
                            for n_ in range(3):
                                x_ = scan_path(w_) if n_ or not PEAKS else I_MAX * np.linspace(0, 1, 200) ** 1.7 * (-1 if w_ == "-" else 1)      # 第一條 200 點：每個 peak 都要看得到
                                if n_ == 0 and PEAKS and w_ == "full":
                                    x_ = np.r_[-x_[::-1], x_[1:]]
                                i_, v_ = scan_line(w_, x_, lambda *row: None, 0.0)
                                first_ = scan_sides(i_, v_, w_)
                                while scan_short(i_, v_, first_) and scan_widen(f"{at0_:g} mT 的 {'+I' if w_ == '+' else '-I' if w_ == '-' else 'I'} 掃到 {scan_text(I_MAX)} 還沒有跳，I_c 更大", scan_round(1.3 * I_MAX)):
                                    i_, v_ = scan_line(w_, scan_path(w_), lambda *row: None, 0.0)
                                    first_ = scan_sides(i_, v_, w_)
                                scan_follow2(i_, v_, w_, first_)
                                if not scan_follow(first_):
                                    break
                            for s_, x_ in first_.items():
                                if not np.isfinite(x_):
                                    fine_[s_] = None
                                print(f"先掃 IV（{at0_:g} mT，{'+I' if s_ == '+' else '-I'}）：" + (f"I_c 大約 {scan_text(x_)} → 細量 {scan_text(fine_[s_][0])}～{scan_text(fine_[s_][1])}，一格 {scan_text(float(np.diff(scan_grid(fine_[s_])).min()))}" if fine_[s_] else "沒有看到 I_c（已經是正常態，或比 I_MAX 大）→ 先用一樣粗的格子量，看到了再自動改細") + ("；上面還有 " + "、".join(scan_text((a_ + b_) / 2) for a_, b_ in sorted(more_[s_])) + "，也量細" if fine_[s_] and more_[s_] else ""))
                    for c_ in range(REPEAT):
                        for w_ in ways_:
                            m_ = Measurement(exp=load_or_create_experiment(f"IV vs B{scan_axis}", scan_name(w_)))
                            m_.register_parameter(FIELD)
                            m_.register_parameter(SRC)
                            for p_ in VOLT:
                                m_.register_parameter(p_, setpoints=(FIELD, SRC))
                            r_ = m_.run()
                            sets_[c_, w_] = r_.__enter__()
                            open_.append(r_)
                            runs_.append(sets_[c_, w_].run_id)
                    for k_, at_ in enumerate(fields_):
                        if k_:
                            scan_go(at_)
                        else:
                            trail_.update({"+": [], "-": []})
                        if auto_:
                            scan_ahead(at_)
                        warm_ = scan_warm()
                        for c_ in range(REPEAT):
                            for w_ in ways_ if (k_ + c_ + go_) % 2 == 0 else ways_[::-1]:      # 先掃哪一邊輪流換：前一條留下的影響不會變成假的正負差
                                stop_ = 0.5 * float(np.median(seen_[-20:])) if FAST and WAY != "full" and len(seen_) >= len(ways_) else 0.0
                                for try_ in range(4 if auto_ else 1):          # I_c 跑出細量的範圍：範圍移過去，這一條重掃（最多三次），存的是最後一條
                                    rows_ = []
                                    i_, v_ = scan_line(w_, scan_path(w_), lambda *row: rows_.append(row), stop_)
                                    side_ = scan_sides(i_, v_, w_)
                                    while scan_short(i_, v_, side_) and scan_widen(f"{at_:g} mT 的 {'+I' if w_ == '+' else '-I' if w_ == '-' else 'I'} 掃到 {scan_text(I_MAX)} 還沒有跳，I_c 更大", scan_round(1.3 * I_MAX)):
                                        if auto_:                              # 不知道跳到哪裡了：先整條掃一次，找到再量細
                                            fine_.update({s_: None for s_ in side_ if not np.isfinite(side_[s_])})
                                        rows_ = []
                                        i_, v_ = scan_line(w_, scan_path(w_), lambda *row: rows_.append(row), stop_)
                                        side_ = scan_sides(i_, v_, w_)
                                    side_ = side_ if auto_ else {}
                                    scan_follow2(i_, v_, w_, side_)
                                    if not auto_ or not scan_follow(side_, at_) or try_ == 3:
                                        break
                                    again_ += 1
                                for s_, x_ in side_.items():
                                    if np.isfinite(x_):
                                        trail_[s_] = [q for q in trail_[s_] if q[0] != at_][-3:] + [(at_, x_)]
                                for row_ in rows_:
                                    sets_[c_, w_].add_result((FIELD, at_ * 1e-3), *row_)
                                lines_.setdefault((at_, w_), []).append((i_, v_))
                                x_ = scan_ic(i_, v_) if w_ != "full" else np.nan
                                if np.isfinite(x_):                            # 跳上去之後的電壓：FAST 用來判斷「跳了沒」
                                    sum_.append(x_)
                                    j_ = int(np.searchsorted(np.abs(i_), x_))
                                    seen_.append(abs(float(np.median(v_[j_ + 1:j_ + 5]) - v_[0])) if len(v_) > j_ + 2 else np.inf)
                                    if x_ > 0.95 * I_MAX:                      # 快要頂到了：下一個磁場可能就看不到
                                        scan_widen(f"{at_:g} mT 的 I_c 是 {scan_text(x_)}，快要超過 I_MAX = {scan_text(I_MAX)}", scan_round(1.3 * I_MAX))
                        if k_ == 4 and not auto_ and sum_:
                            if np.median(sum_) < 12 * step_:
                                print(f"\n⚠ I_c 大約 {scan_text(np.median(sum_))}，一格 {scan_text(step_)} 太粗，會讀不準：停下來，把 FINE 改成 \"auto\"")
                            elif FINE is not None and not FINE[0] + 2 * step_ < np.median(sum_) < FINE[1] - 2 * step_:
                                print(f"\n⚠ I_c 大約 {scan_text(np.median(sum_))}，不在 FINE 那一段裡面：停下來，把 FINE 改成 \"auto\"，或包住它的範圍")
                        one_ = (monotonic() - t0_ - wide_["wait"]) / (k_ + 1)
                        left_ = one_ * (len(fields_) - k_ - 1)
                        to_ = max(least_, go_ + 1)                               # 現在確定要量到第幾趟
                        whole_ = left_ + one_ * len(fields_) * (to_ - go_ - 1)
                        say_ = "　".join(f"{n} {scan_text(np.nanmedian(y))}" for w, n in (("+", "I+"), ("-", "|I-|")) if w in ways_ and np.isfinite(y := [scan_ic(*q) for q in lines_[at_, w][-REPEAT:]]).any())
                        print(f"\r第 {go_ + 1}{f'/{most_}' if least_ == most_ else ''} 趟　{at_:+.2f} mT（{k_ + 1}/{len(fields_)}）{say_}" + (f"　{warm_:.3f} K" if warm_ is not None else "") + f"　這一趟還要 {scan_long(left_)}" + (f"，{to_} 趟量完還要 {scan_long(whole_)}" if go_ + 1 < to_ else "") + "      ", end="", flush=True)
                    done_ += 1
                    if WAY != "full":
                        for w_ in ways_:                                      # 這一趟每個磁場的 I_c
                            tab_[w_].append([float(np.nanmedian(y)) if np.isfinite(y := [scan_ic(*q) for q in lines_[b_, w_][-REPEAT:]]).any() else np.nan for b_ in fields_])
                    mean_.append(float(np.mean(sum_)) if sum_ else np.nan)
                    off_ = 100 * (mean_[-1] / mean_[0] - 1) if np.isfinite(mean_[-1] * mean_[0]) else 0.0
                    print(f"\n✓ 第 {go_ + 1} 趟：run {'、'.join(str(d.run_id) for d in sets_.values())}" + (f"，平均 I_c {scan_text(mean_[-1])}" if sum_ else "")
                          + (f"，和第 1 趟差 {off_:+.1f} %" + ("（⚠ 溫度可能變了）" if abs(off_) > 3 else "") if go_ and sum_ else ""))
                    if WAY != "full" and go_ + 1 >= max(least_, 2) and sum_:
                        why_, say_, keep_ = scan_more(tab_, float(np.diff(scan_grid(fine_[ways_[0]])).min()))
                        if least_ < most_:
                            if not why_:
                                print(f"　夠了：{say_}")
                                break
                            print(f"　{why_}" + ("　→ 再加一趟" if go_ + 1 < most_ else f"　→ 已經 {most_} 趟，先停在這裡"))
                        elif go_ + 1 == most_:
                            print(f"　{say_ or why_}")
                    elif WAY == "full" and least_ < most_ and go_ + 1 >= least_:
                        print(f"　一路掃的（WAY = \"full\"）不自動判斷：量 {least_} 趟")
                        break
                    elif WAY != "full" and least_ < most_ and not sum_:
                        print("　整趟都沒有看到 I_c：再多量也一樣，停在這裡")
                        break
                finally:
                    scan_ramp(0.0)
                    for r_ in open_:
                        r_.__exit__(None, None, None)
                    open_ = []
            whole_run_ = True
        except (KeyboardInterrupt, RuntimeError) as e_:
            print(f"\n{'✗ ' + str(e_) if str(e_) else '手動停止'}\n量完 {done_} 趟，都有存" + (f"。要接著把這一趟量完：B = ({at_:g}, {fields_[-1]:g}, {abs(B[2]):g})、B_FROM = None、PASSES = 1、BACK = 0" if at_ is not None else ""))
        finally:
            scan_ramp(0.0)
            print(f"電流 {scan_text(float(SRC() or 0.0))}")
        if len(keep_) > 1:
            size_ = len(ways_) * REPEAT                                      # 一趟幾筆
            out_ = [k for k in range(done_) if k not in keep_]
            print("一起選、平均：run " + "、".join(str(r) for k in keep_ for r in runs_[k * size_:(k + 1) * size_]) + (f"（第 {'、'.join(str(k + 1) for k in out_)} 趟和其他趟差太多，不要放進來）" if out_ else ""))
        if again_:
            print(f"I_c 跑出細量的範圍、自動移過去重掃：{again_} 條")
        if lines_:
            scan_draw(lines_, runs_)
            turn_ = bool(BACK) and whole_run_ and not back_ and scan_back()      # 先看得到正著掃的圖再問
            if COMPARE is not None and WAY == "+-" and not turn_:      # 要反掃的：兩個方向都量完再比
                try:
                    scan_compare()
                except Exception as e_:                                          # 量到的已經存好了，這張畫不出來不影響
                    print(f"每個溫度疊在一起的那張畫不出來（{type(e_).__name__}：{e_}）；資料都存好了")
