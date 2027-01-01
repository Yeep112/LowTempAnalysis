"""超導二極體（JDE）的方波量測：找電流 → 方波（±I 輪流切換）→ IV（往外掃、往回走），正、負磁場各一次。

這是方波 notebook 裡「以下不用改」的那一段（正本在 LowTempAnalysis 的 lta/measure/notebook/，「方波…」小視窗存 notebook 時放進去）；上面的設定、DO 在 square_nb.py。
做法（每一條都是為了不要被騙）：
  · 每個磁場都從 B_from 走過去、讀回來對過才加電流；先掃到 ±I_wash 一次，把卡住的磁通洗掉。先量哪一邊就先洗哪一邊，+I、-I 的經過剛好鏡像。
  · 方波的電流不是從 IV 猜的：直接用方波由小到大試，只有一邊每次都有電阻的才算。先切 +I、先切 -I 都要是同一邊，不然只是先後順序造成的，不是二極體。
  · IV 在方波之後才掃（掃 IV 會改變樣品的狀態）。
電流不會超過 I_max、I_wash 裡大的那個；量完、中斷、出錯，電流都會回到 0，磁場停在原地。
"""
from __future__ import annotations

import json
import os
import re
from math import comb
from time import monotonic, sleep

import matplotlib.pyplot as plt
import numpy as np
import qcodes as qc
from qcodes.dataset import Measurement, connect, initialise_or_create_database_at, load_by_id, load_or_create_experiment
from qcodes.parameters import ManualParameter, Parameter

VERSION = "V19"
PLUS, MINUS, BACK = "#b2182b", "#2166ac", "#7f7f7f"                   # 紅 = +I（電壓）、藍 = -I（電流）、灰 = 往回走：論文最常用的紅藍（ColorBrewer RdBu），和分析軟體同一套
uA = 1e6
NEAR_B = 0.15                                                        # 讀到的磁場差多少以內才加電流 (mT)

S = {}                                                               # 樣品、儀器（sample）
NOW = {"T": None, "B": None, "I": None, "plus": None, "minus": None, "step": None, "n": (50, 50), "cycles": 20, "hold": 8.0, "ivs": 1, "I_b": None, "V_th": None, "auto": (False, False), "map": None, "scan": (-3.0, 3.0, 0.2)}      # 這次（this）、現在的磁場和定好的電流
K = {}                                                               # 這個溫度找出來的：從多少開始試、一格多少、門檻（scout）


# ---------------------------------------------------------------------------
# 設定
# ---------------------------------------------------------------------------
def sample(src=None, volt=None, field=None, contacts="", I_max=None, I_wash=None, B_from=None, B_max=None, database="",
           wait=0.3, rest=1.0, iv_wait=0.02, b_wait=10.0, set_field=True, figures="png", simulate=False, lockin=None, I_ac=None, say=True):
    """樣品、儀器：換樣品才改。電流 (A)、磁場 (mT)、時間 (s)。

    src, volt, field：你的初始化裡的名稱，例如 appl_current, meas_voltage_K2, magnet_y.field
    I_max：方波、IV 最大到多少。一定要自己填，樣品能承受的
    I_wash：洗磁通掃到多少（要掃過更上面那一跳才洗得掉）；None = 不洗
    B_from：每次都先走到這裡再走過去，和 2D 一樣；None = 不先走
    lockin, I_ac：要同時記 lock-in 的電壓就給它和交流電流 (A)；None = 不記
    """
    if not I_max or not I_max > 0:
        raise ValueError("I_MAX 要自己填：這個樣品能承受的最大電流 (A)")
    if I_wash is not None and I_wash < I_max:
        raise ValueError("I_WASH 要比 I_MAX 大；不洗就寫 None")
    S.clear()
    K.clear()
    NOW.update(T=None, B=None, I=None, plus=None, minus=None, step=None)
    S.update(contacts=contacts, I_max=float(I_max), I_wash=I_wash, B_from=B_from, B_max=B_max, wait=float(wait),
             rest=float(rest), iv_wait=float(iv_wait), b_wait=float(b_wait), set_field=bool(set_field), figures=figures, simulate=bool(simulate), lockin=None if simulate else lockin, I_ac=I_ac)
    if simulate:
        initialise_or_create_database_at("jde_simulated.db")
        src, volt, field = _simulated(float(I_max))
        if say:
            print("模擬：存在 jde_simulated.db，不碰儀器。換成真的：simulate=False，先重跑你開資料庫的那一格")
    else:
        if src is None or volt is None or field is None:
            raise ValueError("src、volt、field 要填你的儀器，例如 src=appl_current, volt=meas_voltage_K2, field=magnet_y.field")
        _database(database, say)
    S.update(src=src, volt=volt, field=field, axis=_axis(field))
    t0 = monotonic()
    for _ in range(5):
        _v()
    S["read"] = (monotonic() - t0) / 5                               # 電壓表讀一次要多久：估時間、方波停多久要用
    if not say:
        return
    top = max(S["I_max"], I_wash or 0)
    if not I_wash:
        print("⚠ 沒有洗磁通（I_wash = None）：樣品會記得前一次掃的方向，量到的正負差可能會變小")
    print(f"磁場現在是 {_read_field():.2f} mT\n電流最大會到 ±{_A(top)}\n✓ {VERSION} 樣品設定好了")


def this(T, plus=None, minus=None, step=0.2, I_b=None, V_th=None, n_plus=50, n_minus=50, cycles=20, hold=8.0, ivs=1, say=True, auto=(False, False)):
    """這次：換溫度才改。T (K)；plus、minus：正、負的磁場找哪一段 (mT)，例如 (0.5, 2.5)、(-2.5, -0.5)；只寫一個數字 = 就量那個磁場；None = 那一邊不量。
    I_b：方波想用的電流 (A)，找到的範圍裡有它就用它；None = 用正中間。V_th：電壓超過多少算有電阻 (V)；None = 自己看（先跳一小步的樣品可能要填小一點）。
    方波：+I 讀 n_plus 次、-I 讀 n_minus 次，交替 cycles 輪；每一邊停 hold 秒（0 = 讀完就換）。ivs：方波之後 IV 掃幾次（0 = 不掃）。"""
    _need()
    _fields(plus, minus, I_b, ivs, auto)
    K.clear()
    NOW.update(T=float(T), B=None, I=None, fail=None, map=None, auto=auto, plus=plus, minus=minus, step=float(step), I_b=I_b, V_th=V_th, ivs=int(ivs))
    _counts(n_plus, n_minus, cycles, hold)
    if say:
        _tell()


def _tell():
    plus, minus, T = NOW["plus"], NOW["minus"], NOW["T"]
    print(f"T = {T:g} K；" + ("、".join(f"{n} {_span(r)}" + ("（DO = 8 決定的）" if a and not S["simulate"] else "") for n, r, a in (("正的磁場", plus, NOW["auto"][0]), ("負的磁場", minus, NOW["auto"][1])) if r is not None) or "磁場還沒決定")
          + f"\n方波：+I 讀 {NOW['n'][0]} 次、-I 讀 {NOW['n'][1]} 次，交替 {NOW['cycles']} 輪；IV 掃 {NOW['ivs']} 次"
          + f"\n全部大約 {_minutes():.0f} 分鐘（磁場走的時間另外算）\n✓ {VERSION} 設定讀得懂")


def _fields(plus, minus, I_b, ivs, auto=(False, False)):
    """要量的磁場、電流、次數合不合理。"""
    for name, r in (("plus", plus), ("minus", minus)):
        for b in np.atleast_1d(r) if r is not None else ():
            _allowed(float(b))
        if r is not None and np.mean(r) * (1 if name == "plus" else -1) < 0:
            raise ValueError(f"PLUS 填正的磁場、MINUS 填負的：{_span(r)} 填反了")
    if plus is None and minus is None and not any(auto):
        raise ValueError("PLUS、MINUS 至少要填一邊")
    if I_b is not None and not 0 < I_b <= S["I_max"]:
        raise ValueError("I_b 要大於 0，而且不能超過 I_MAX；不知道就寫 None")
    if int(ivs) < 0:
        raise ValueError("ivs 不能是負的；不掃 IV 就寫 0")


def use(settings, now):
    """一格版用：每次跑都把最上面填的拿來比。樣品、儀器有改 → 全部重來；溫度有改 → 磁場、電流重新找；其他的（磁場範圍、次數…）改了就用新的，定好的電流留著。"""
    key = tuple((k, id(v) if callable(v) else repr(v)) for k, v in sorted(settings.items()))
    if S.get("key") != key:
        sample(**settings, say=False)
        S["key"] = key
    if NOW["T"] is None or abs(NOW["T"] - now["T"]) > 1e-9:
        this(**now, say=False)
        return
    _fields(now["plus"], now["minus"], now["I_b"], now["ivs"], now["auto"])
    if now["auto"] != NOW["auto"]:
        NOW["map"] = None
    now = dict(now, **({k: NOW[k] for k, a in zip(("plus", "minus"), now["auto"]) if a} if NOW["map"] else {}))      # 自己決定的：看過就留著
    if now["V_th"] != NOW["V_th"]:
        K.clear()
        NOW["map"] = None
    NOW.update({k: now[k] for k in ("plus", "minus", "step", "I_b", "V_th", "ivs", "auto")})
    _counts(now["n_plus"], now["n_minus"], now["cycles"], now["hold"])


def check():
    """只看，不動磁場、不加電流：資料庫、磁場、電流、上限、這次要量什麼。"""
    _need(True)
    print("模擬：存在 jde_simulated.db，不碰儀器" if S["simulate"] else "", end="\n" if S["simulate"] else "")
    _database("")
    now, top = float(S["src"]() or 0.0), max(S["I_max"], S["I_wash"] or 0)
    print(f"磁場現在是 {_read_field():.2f} mT；電流現在是 {_A(now)}" + ("" if abs(now) < 1e-3 * S["I_max"] else "，量之前會先回 0"))
    print(f"電流最大會到 ±{_A(top)}" + ("" if S["I_wash"] else "。⚠ 沒有洗磁通：樣品會記得前一次掃的方向，量到的正負差可能會變小"))
    _tell()


def _counts(n_plus=None, n_minus=None, cycles=None, hold=None):
    """方波的次數：沒寫的照原本的。"""
    n = [int(NOW["n"][k] if v is None else v) for k, v in enumerate((n_plus, n_minus))]
    cycles, hold = int(NOW["cycles"] if cycles is None else cycles), float(NOW["hold"] if hold is None else hold)
    if min(n) < 1 or cycles < 1 or hold < 0:
        raise ValueError("n_plus、n_minus、cycles 至少要 1，hold 不能是負的")
    NOW.update(n=tuple(n), cycles=cycles, hold=hold)


def _axis(field):
    """磁場是哪個方向：看名稱（magnet_y.field → y），寫進 run 的名字；看不出來當 y。"""
    got = re.search(r"(?:^|_)([xyz])(?:$|_)", str(getattr(field, "full_name", "") or getattr(field, "name", "")))
    return got.group(1) if got else "y"


def _need(ready=False):
    if not S.get("src"):
        raise RuntimeError("樣品還沒設定：先跑 DO = 0")
    if ready and NOW["T"] is None:
        raise RuntimeError("溫度還沒設定：先跑 DO = 0")


def _A(x):
    """電流寫成 520 uA、4.2 uA、350 nA。"""
    x = float(x)
    if not np.isfinite(x):
        return "掃到 I_MAX 都沒有跳"
    return f"{x * 1e3:.4g} mA" if abs(x) >= 9.9995e-3 else f"{x * 1e6:.4g} uA" if abs(x) >= 1e-6 or x == 0 else f"{x * 1e9:.4g} nA"


def _side(s):
    return "+I" if s > 0 else "-I"


def _span(r):
    return " ~ ".join(f"{b:g}" for b in np.atleast_1d(r)) + " mT"


def _allowed(B):
    if S["B_max"] is not None and abs(B) > S["B_max"]:
        raise ValueError(f"{B:g} mT 超過 B_TOP = {S['B_max']:g} mT")


def _grid(r):
    lo, hi = sorted(float(b) for b in r)
    n = max(int(round((hi - lo) / NOW["step"])), 1)
    return [round(lo + (hi - lo) * k / n, 4) for k in range(n + 1)]


def _minutes():
    """估計要幾分鐘（不含磁場走的時間）。"""
    rd = S["read"]
    one = 0.3 + max(S["wait"] / 3, 0.05) + 4 * rd + 0.3              # 試一下
    wash = 2 * (S["rest"] + 5 * rd + 41 * (S["iv_wait"] + rd) + 0.3) if S["I_wash"] else 0.0
    total = 2 * (S["rest"] + 75 * (S["iv_wait"] + rd)) + 2 * wash    # 粗略找
    for r in (NOW["plus"], NOW["minus"]):
        if r is None:
            continue
        n = len(_grid(r)) if np.ndim(r) else 0
        total += n * (wash + 2 * 14 * one + 3) + 4 * wash + 4 * (18 if n else 60) * one + 16 * (S["rest"] + one) + S["b_wait"]
        total += NOW["cycles"] * sum(S["rest"] + 5 * rd + S["wait"] + max(NOW["hold"], n_ * rd) + 0.3 for n_ in NOW["n"]) + NOW["ivs"] * (2 * wash + 4 * 170 * (S["iv_wait"] + rd))
    return total / 60


def _tag():
    return f"{S['contacts']}, T_{NOW['T']:g}K, B{S['axis']}_{NOW['B']:g}mT" + (f", lockin_{S['I_ac']:g}" if S["lockin"] is not None and S["I_ac"] else "")


def _title():
    return f"$T$ = {NOW['T']:g} K, $B$ = {NOW['B']:g} mT" + ("  (SIMULATED)" if S["simulate"] else "")


def _database(path, say=True):
    """接在你現在用的資料庫後面；不是原本就在用的（模擬的、空的、找不到的）就停下來，不會另外開新的。"""
    if path:
        if not os.path.isfile(os.path.expanduser(path)):
            raise FileNotFoundError(f"找不到這個資料庫：{path}")
        initialise_or_create_database_at(path)
    here, last = os.path.expanduser(qc.config["core"]["db_location"]), 0
    if os.path.isfile(here):
        conn = connect(here)
        last = conn.execute("SELECT max(run_id) FROM runs").fetchone()[0] or 0
        conn.close()
    if not S.get("simulate") and ("simulated" in os.path.basename(here) or last == 0):
        raise RuntimeError(f"現在的資料庫是 {here}，不是你平常量測的那個：先跑你的初始化（開資料庫那一格），再跑這一格；或在 database 貼上完整路徑")
    if say:
        print(f"資料庫：{here}\n最後一筆是 run {last}，這次從 run {last + 1} 開始")


# ---------------------------------------------------------------------------
# 一步一步
# ---------------------------------------------------------------------------
def _ramp(target):
    """電流一小步一小步走到 target；超過上限就不走。"""
    top = max(S["I_max"], S["I_wash"] or 0)
    if abs(target) > top * 1.0001:
        raise ValueError(f"{_A(target)} 超過上限 {_A(top)}")
    now = float(S["src"]() or 0.0)
    for v in np.linspace(now, target, max(int(np.ceil(abs(target - now) / (S["I_max"] / 15))), 1) + 1)[1:]:
        S["src"](float(v))
        sleep(0.005)


def _v():
    return float(S["volt"]())


def _rest(rest=None):
    """回 0、停一下，讓樣品變回超導；回傳電壓表的零點。"""
    _ramp(0.0)
    sleep(S["rest"] if rest is None else rest)
    return float(np.median([_v() for _ in range(5)]))


def _read_field():
    return 1e3 * float(S["field"]())


def _check_field(B, say=True):
    now = _read_field()
    if say:
        print(f"　磁場讀到 {now:.2f} mT")
    if abs(now - B) > NEAR_B:
        raise ValueError(f"磁場是 {now:.2f} mT，要的是 {B:g} mT：沒有加電流。確認磁鐵可以動（pause、heater），再跑一次")


def go(B, settle=None, say=True):
    """走到 B (mT)，真的到了、停下來才回來；沒到就停，不會加電流。"""
    NOW.update(B=None, I=None, fresh=False)                                       # 換了磁場，之前定的電流就不算
    _allowed(B)
    _ramp(0.0)
    if S["set_field"]:
        if say:
            print(f"磁場走到 {B:g} mT …", end="", flush=True)
        S["field"](B * 1e-3)
        last, near, still, t0 = _read_field(), 0, 0, monotonic()
        while monotonic() - t0 < 900:                                # 最多等 15 分鐘
            sleep(1)
            now = _read_field()
            near = near + 1 if abs(now - B) < NEAR_B else 0
            still = still + 1 if abs(now - last) < 0.03 and not near else 0
            if near and (abs(now - last) < 0.03 or near > 20) or still > 60:
                break
            last = now
        sleep(S["b_wait"] if settle is None else settle)
    _check_field(B, say)
    NOW["B"] = round(float(B), 4)


def _walk(B):
    """從 B_from 走過去（磁場有磁滯，每次走法要一樣）。"""
    if S["B_from"] is not None and S["set_field"]:
        go(S["B_from"], settle=0)
    go(B)


def _wash(first=+1, say=False, n=41):
    """正、負各掃到 I_wash 一次（n 點），把卡住的磁通洗掉；接下來先量哪一邊就先洗哪一邊。"""
    NOW["fresh"] = False                                             # 磁通狀態換了：fine 定的電流不能再用
    if not S["I_wash"]:
        return
    seen = []
    for s in (first, -first):
        v0, v, grid = _rest(), [], np.linspace(0, S["I_wash"], n)
        try:
            for i in grid:
                S["src"](float(s * i))
                sleep(S["iv_wait"])
                v.append(abs(_v() - v0))
        finally:
            _ramp(0.0)
        d, high = np.diff(v), grid[1:] > S["I_max"]
        if high.any() and d[high].max() > 3 * np.median(d[high]) + K.get("th", 1e-4):
            seen.append(f"{_side(s)} 在 {_A(grid[1:][high][np.argmax(d[high])])} 附近還有一跳")
    if say:
        miss = [_side(s) for s in (first, -first) if not any(t.startswith(_side(s)) for t in seen)]
        print(f"洗過了（±{_A(S['I_wash'])}）" + ("：" + "，".join(seen) if seen else "") + (f"；⚠ {'、'.join(miss)} 沒有看到上面那一跳，可能沒有洗乾淨（樣品能承受的話 I_WASH 再大一點）" if miss else ""))


def _onset(i, v, noise):
    """電壓超過多少算有電阻 → (門檻 V, 轉變有多寬 A；一下子跳的 = 0)。
    一下子跳上去的（低溫）：那一步之前和之後的中間。還沒跳就慢慢長出來的一點電壓不是 I_c。
    慢慢變的（靠近 T_c，熱擾動把跳抹平了）：dV/dI 升到平的那一段的一半的地方；寬 = 從四分之一升到四分之三。這時候 I_c 本來就沒有一個確定的值。
    都不看更上面的另一跳（bulk、引線）：I_max 要比那一跳小。"""
    v, d = np.abs(v), np.diff(np.abs(v))
    for k in np.flatnonzero(d > max(0.05 * float(d.max()), 15 * noise, 1e-9)):
        if k < 3 or len(v) <= k + 2 or d[k] < 8 * float(np.median(np.abs(d[max(k - 8, 0):k]))):      # 和跳之前那幾格比：跳上去之後本來就一格一格變大
            continue
        if d[k] + max(d[k - 1], d[k + 1]) < 0.45 * float(v[min(k + 5, len(v) - 1)] - v[max(k - 4, 0)]):      # 附近的上升大半在這一、兩格裡才是跳；分好幾格慢慢上去的不是
            continue
        before, after = float(np.median(v[max(k - 3, 0):k + 1])), float(np.median(v[k + 1:k + 4]))
        if after > 1.8 * before + 15 * noise:                        # 跳完要留在上面，而且比跳之前大很多（單獨一點突出的不算）
            return before + 0.35 * (after - before), 0.0
    w = max(len(i) // 30, 2)
    at, slope = i[w:-w], (v[2 * w:] - v[:-2 * w]) / np.maximum(np.abs(i[2 * w:] - i[:-2 * w]), 1e-15)
    flat = float(np.percentile(slope, 90))
    if len(at) < 8 or not flat * abs(i[-1]) > 40 * noise + 1e-8:     # 整條都沒有電壓：沒有掃到
        return max(20 * noise, 1e-9), 0.0
    up = [next((k for k in range(len(at) - 1) if slope[k] >= f * flat <= slope[k + 1]), len(at) - 1) for f in (0.25, 0.5, 0.75)]
    wide = float(abs(at[up[2]] - at[up[0]]))
    return float(v[w + up[1]]), wide if wide > 1.5 * float(np.median(np.abs(np.diff(i)))) else 0.0      # 一格左右就上去了：還是算跳


def _level(i, v, noise):
    return _onset(i, v, noise)[0]


def _leak(x):
    """另一邊的電阻是有電阻那邊的幾成 → 一句話；不到一成 → ""。"""
    if not x > 0.1:
        return ""
    return f"另一邊不是 0（有電阻那邊的 {100 * x:.0f} %）：" + ("兩個方向只是電壓不一樣大，不算單向導通；要冷一點才看得到一邊是 0" if x > 0.5 else "還是有方向性，但是不能寫「零電阻」。靠近 T_c 熱擾動會讓超導那一邊也漏一點電壓，冷一點會比較乾淨")


def _first_jump(i, v, th):
    """第一次連續兩點超過門檻的 |電流|；沒有 → nan。"""
    up = np.abs(v) > th
    k = np.flatnonzero(up & np.r_[up[1:], True])
    return abs(i[k[0]]) if len(k) else np.nan


def scout(top=None):
    """粗略找一次這個溫度的 Ic 在哪裡：決定從多少開始試、一格多少、電壓超過多少算有電阻。換溫度、換樣品 Ic 差很多也不用改設定。
    Ic 比 I_max 小很多就縮小範圍再找一次（I_max 只是安全上限，寬一點沒有關係）。"""
    top, got, noise = top or S["I_max"], {}, 0.0
    for s in (+1, -1):
        _wash(s)
        v0, rows, grid = _rest(), [], np.linspace(0, top, 61)
        noise = max(noise, float(np.std([_v() for _ in range(9)])))
        try:
            for i in grid:
                S["src"](float(s * i))
                sleep(S["iv_wait"])
                rows.append(_v() - v0)
        finally:
            _ramp(0.0)
        v = s * np.array(rows)
        got[s] = (grid, v - float(np.median(v[2:10] / grid[2:10])) * grid)      # 一開始就有的小電阻（串聯的）：不算跳
    seen = [_onset(g, v, noise) for g, v in got.values()]
    th, soft = NOW["V_th"] or max(x[0] for x in seen), max(x[1] for x in seen)
    ic = [_first_jump(g, v, th) for g, v in got.values()]
    if not np.isfinite(ic).all():
        raise RuntimeError(f"掃到 {_A(top)}，{'兩邊' if not np.isfinite(ic).any() else '有一邊'}都還沒有跳：I_MAX 調大（先確定樣品能承受），或這個溫度、磁場量不了")
    lo, hi = min(ic), max(ic)
    if lo < 0.35 * top and top > 5e-9:
        return scout(max(1.6 * hi, 0.1 * top))
    seen = np.r_[NOW["map"]["P"], NOW["map"]["N"]] if (NOW["map"] or {}).get("P") is not None else np.array([np.nan])
    if np.isfinite(seen).any() and not 0.6 * np.nanmin(seen) < lo <= hi < 1.6 * np.nanmax(seen):      # 和 2D 讀到的差很多：門檻不對，先停，不要整段磁場白走
        raise RuntimeError(f"粗略看 I_c 是 {_A(lo)} ~ {_A(hi)}，可是這個溫度的 2D 是 {_A(np.nanmin(seen))} ~ {_A(np.nanmax(seen))}，對不起來：多半是「電壓超過 {th * 1e6:.3g} uV 算有電阻」不對。"
                           "V_TH 填跳上去之前、之後的中間（看 2D 的 V），再跑一次；或溫度和量 2D 的時候不一樣")
    K.update(start=0.75 * lo, top=min(S["I_max"], 1.3 * hi), step=float(f"{lo / 65:.2g}"), th=th, soft=soft)
    print(f"粗略看：I_c+ 約 {_A(ic[0])}、|I_c-| 約 {_A(ic[1])}；電壓超過 {th * 1e6:.3g} uV 算有電阻。一格 {_A(K['step'])}")
    if soft:
        print(f"⚠ 這個溫度是慢慢變的，沒有一下子跳（靠近 T_c，熱擾動把跳抹平了）：I_c 用電阻升到一半的地方，轉變寬約 {_A(soft)}，正、負差 {_A(hi - lo)}"
              + ("，比轉變還小：這個溫度分不出來，換冷一點的" if hi - lo < 0.5 * soft else ""))


def _try_wave(amp, cycles, pause, first=+1):
    """+amp、-amp 輪流 cycles 次（first = 先切哪一邊）→ (+ 有電阻幾次, - 有電阻幾次, {1／-1: 最後一次的電壓})。"""
    n, last = {+1: 0, -1: 0}, {}
    for _ in range(cycles):
        for s in (first, -first):
            sleep(pause)
            v0 = _v()
            _ramp(s * amp)
            sleep(max(S["wait"] / 3, 0.05))
            last[s] = float(np.median([_v() for _ in range(3)])) - v0
            _ramp(0.0)
            n[s] += abs(last[s]) > K["th"]
    return n[+1], n[-1], last


def _climb(step, start=None, cycles=2, save=None):
    """電流由小到大，每一個 ±I 各試 cycles 次；兩邊都每次有電阻就停。→ [(電流, 哪一邊)…]：+1／-1 = 只有那一邊，0 = 都沒有，2 = 其他。
    start：從多少開始（省時間）；一開始就有電阻 → 從頭來。"""
    start, out = max(start or 0.0, K["start"]), []
    for amp in np.arange(start, K["top"] + step / 2, step):
        amp = float(min(amp, S["I_max"]))
        p, n, last = _try_wave(amp, cycles, 0.3)
        out.append((amp, 0 if p == n == 0 else 1 if (p, n) == (cycles, 0) else -1 if (p, n) == (0, cycles) else 2))
        if len(out) == 1 and out[0][1] and start > K["start"] * 1.001:
            _wash()
            return _climb(step, None, cycles, save)
        if save:
            save(amp, last)
        if p == n == cycles:
            break
    return out


def _longest(got):
    """「只有一邊有電阻」最長的一段 → (哪一邊, 從多少, 到多少)；沒有 → (0, 0, 0)。"""
    best, k = (0, 0.0, 0.0), 0
    while k < len(got):
        m = k
        while m + 1 < len(got) and got[m + 1][1] == got[k][1]:
            m += 1
        if abs(got[k][1]) == 1 and (best[0] == 0 or got[m][0] - got[k][0] > best[2] - best[1]):
            best = (got[k][1], got[k][0], got[m][0])
        k = m + 1
    return best


def _meters():
    return [S["volt"]] + ([S["lockin"]] if S["lockin"] is not None else [])


def _read():
    """每個電壓表讀一次 → 存進資料庫的那幾項。"""
    return [(p, float(p())) for p in _meters()]


def _measure(kind, name, setpoint, extra=()):
    m = Measurement(exp=load_or_create_experiment(kind, name))
    m.register_parameter(setpoint)
    for p in ([S["src"]] if setpoint is not S["src"] else []) + _meters() + list(extra):
        m.register_parameter(p, setpoints=(setpoint,))
    return m


def _show(fig, kind, run):
    """存圖（sample 的 figures）、顯示。"""
    if S.get("figures"):
        os.makedirs("jde_figures", exist_ok=True)
        where = "" if kind == "table" or NOW["T"] is None else f"_{NOW['T']:g}K" + (f"_{NOW['B']:g}mT" if NOW["B"] is not None and kind != "find" else "")
        fig.savefig(os.path.join("jde_figures", f"run{run}_{kind}{where}.{S['figures']}"), dpi=300, bbox_inches="tight")
    plt.show()


# ---------------------------------------------------------------------------
# 先判斷：這個溫度正、負輪流量的 I_c(B)（DO = 8），或分開掃的兩張 2D（只能參考） → 去哪個磁場、大約多少電流（只讀資料庫，不動儀器）
# ---------------------------------------------------------------------------
def _maps():
    """這個接點、這個溫度的掃場 2D（一個磁場掃一條電流）→ [run…]，新的在前面。"""
    conn = connect(os.path.expanduser(qc.config["core"]["db_location"]))
    rows = conn.execute("SELECT r.run_id, e.name, e.sample_name, r.run_description FROM runs r JOIN experiments e ON r.exp_id = e.exp_id ORDER BY r.run_id DESC").fetchall()
    conn.close()
    pins, out = lambda t: re.findall(r"[IV][+-]_\w+", t), []      # noqa: E731
    for run, kind, name, text in rows:
        T = re.search(r"T_([\d.]+)\s*[kK]", str(name))
        if kind == "switch_map" or not T or abs(float(T.group(1)) - NOW["T"]) > max(0.03 * NOW["T"], 0.005) or pins(str(name)) != pins(S["contacts"]):
            continue
        try:
            deps = json.loads(text)["interdependencies_"]["dependencies"].values()
        except (TypeError, KeyError, ValueError):
            continue
        if any(len(d) == 2 and sum("curr" in x.lower() for x in d) == 1 for d in deps):
            out.append(run)
    return out


def _map_lines(run):
    """一張 2D → [(磁場 mT, 哪一邊, |I| 由小到大, 翻成正的 V)…]：只拿從 0 往外掃的那一段。"""
    for block in load_by_id(run).get_parameter_data().values():
        volt = next((n for n in block if "volt" in n.lower() and "lockin" not in n.lower() and "_AC" not in n), None)
        amps, field = next((n for n in block if "curr" in n.lower()), None), next((n for n in block if "curr" not in n.lower() and "volt" not in n.lower()), None)
        if volt and amps and field:
            break
    else:
        return []
    B, I, V = (np.ravel(np.asarray(block[n], float)) for n in (field, amps, volt))
    ok = np.isfinite(B + I + V)
    B, I, V = 1e3 * B[ok], I[ok], V[ok]
    if len(I) < 30:
        return []
    cut = np.abs(np.diff(B)) > 1e-9 if len(np.unique(B)) < len(B) / 8 else np.abs(np.diff(I)) > 0.4 * np.ptp(I)      # 磁場是讀回來的（每一點都在抖）：看電流跳回去的地方
    out = []
    for one in np.split(np.arange(len(I)), np.flatnonzero(cut) + 1):
        for s in (+1, -1):
            x = s * I[one]
            top = int(np.argmax(x))
            low = np.flatnonzero(x[:top + 1] <= 0.02 * x[top]) if x[top] > 0.1 * np.abs(I).max() else []
            if len(low) and top - low[-1] >= 10:                     # 這一邊有從 0 走到最大
                k = one[low[-1]:top + 1]
                out.append((float(np.median(B[one])), s, s * I[k], s * V[k]))
    return out


def _pick(B, P, N, c, least, most=None):
    """I_c+(B)、|I_c-|(B)、中心 → 兩邊差得最多、而且反過來的那兩個磁場 {"+", "-"}；沒有 → 為什麼（字）。差不多的挑離中心近的。
    和軟體的 core/jdeplan.pick 一樣（自我測試會比）。"""
    D = P - N
    three = np.array([np.nanmedian(D[max(k - 1, 0):k + 2]) if np.isfinite(D[max(k - 1, 0):k + 2]).any() else np.nan for k in range(len(D))])
    ok, db = np.isfinite(three), float(np.median(np.diff(B)))
    b = np.arange(1, int((B[-1] - B[0]) / db) + 1) * 0.5 * db
    at = lambda x: np.interp(x, B[ok], three[ok], left=np.nan, right=np.nan)      # noqa: E731
    up, down = at(c + b), at(c - b)
    has = np.isfinite(up + down)
    both = np.where(has, np.minimum(np.abs(up), np.abs(down)), 0.0)
    turn = np.where(up * down < 0, both, 0.0)
    if not has.any():
        return "range"
    if turn.max() < least:
        return "same" if both.max() >= 1.5 * least else "none"
    turn = np.where((c + b > 0.25 * db) & (c - b < -0.25 * db) & (np.maximum(np.abs(c + b), np.abs(c - b)) <= (most or np.inf)), turn, 0.0)
    if turn.max() < least:                                           # 有，可是兩個都在正的（負的）那一邊、或超過上限
        return "range"
    k = int(np.flatnonzero(turn >= 0.9 * turn.max())[0])
    return {"+": float(c + b[k]), "-": float(c - b[k])}


def _apart(B, P, N, least, most=None):
    """正、負翻過來疊不起來的（找不到中心）：正的磁場、負的磁場各挑一個，差得夠多、而且方向相反；離 0 最近的先。沒有 → 為什麼。和 core/jdeplan.apart 一樣。"""
    D = P - N
    three = np.array([np.nanmedian(D[max(k - 1, 0):k + 2]) if np.isfinite(D[max(k - 1, 0):k + 2]).any() else 0.0 for k in range(len(D))])
    use = np.abs(B) <= (most or np.inf)
    best = {}
    for way in (1, -1):
        up, down = np.where(use & (B > 0), way * three, 0.0), np.where(use & (B < 0), -way * three, 0.0)
        level = min(up.max(), down.max())
        if level >= least and level > best.get("level", 0.0):
            best = {"level": level, "+": up, "-": down}
    if not best:
        return "same" if np.nanmax(np.abs(three)) >= 1.5 * least else "none"
    return {s: float(min(B[best[s] >= 0.8 * best["level"]], key=abs)) for s in "+-"}


def _weak(B, P, N, noise, most=None):
    """差很小、單獨一個磁場分不出來的：和旁邊幾個磁場一起平均（1 2 3 2 1）→ 正的、負的磁場各挑差最多的一個，方向要相反；平均過還是分不出來 → "none"。和 core/jdeplan.weak 一樣。"""
    D, w = P - N, np.array([1.0, 2.0, 3.0, 2.0, 1.0])
    mean = np.zeros(len(D))
    for k in range(2, len(D) - 2):
        ok = np.isfinite(D[k - 2:k + 3])
        mean[k] = float(np.sum((w * D[k - 2:k + 3])[ok]) / w[ok].sum()) if ok.sum() >= 4 else 0.0
    use, best = np.abs(B) <= (most or np.inf), {}
    for way in (1, -1):
        up, down = np.where(use & (B > 0), way * mean, 0.0), np.where(use & (B < 0), -way * mean, 0.0)
        level = min(up.max(), down.max())
        if level >= 3 * noise * np.sqrt(np.sum(w ** 2)) / w.sum() and level > best.get("level", 0.0):
            best = {"level": level, "+": up, "-": down}
    return {s: float(B[int(np.argmax(best[s]))]) for s in "+-"} if best else "none"


def _mirror(B, P, N, step):
    """負的那條對哪個磁場翻過來，和正的疊得最好 → (中心, 真的疊得起來嗎, 還差多少, 隨便翻差多少)。和 core/jdeplan.mirror 一樣。"""
    cs = 0.5 * (B[0] + B[-1]) + np.arange(-0.25, 0.2501, 0.25 * float(np.median(np.diff(B))) / (B[-1] - B[0])) * (B[-1] - B[0])
    ok, cost = np.isfinite(N), np.full(len(cs), np.inf)
    for k, c in enumerate(cs):
        d = np.abs(P - np.interp(2 * c - B, B[ok], N[ok], left=np.nan, right=np.nan))
        if np.isfinite(d).sum() >= 0.5 * len(B):
            cost[k] = float(np.nanmean(d))
    if not np.isfinite(cost).any():
        return 0.0, False, np.nan, np.nan
    least, usual = float(cost.min()), float(np.median(cost[np.isfinite(cost)]))
    return float(np.mean(cs[cost <= least + 0.01 * step])), bool(usual - least > 0.3 * step and least < 0.5 * usual + 0.3 * step), least, usual


def _choose(out, B, P, N, dI):
    """I_c+(B)、|I_c-|(B) → 中心（疊得起來才有）、去哪兩個磁場，寫進 out。dI = 電流一格。"""
    D = P - N
    noise = 1.2 * float(np.nanmedian(np.abs(D[1:-1] - 0.5 * (D[:-2] + D[2:]))))      # 和旁邊兩個磁場的平均差多少：慢慢變的不算
    c, out["sure"], out["rest"], out["usual"] = _mirror(B, P, N, dI)
    least = max(3 * noise, 1.5 * dI)
    at = _pick(B, P, N, c, least, S["B_max"]) if out["sure"] else _apart(B, P, N, least, S["B_max"])
    if at == "none" and not out["pair"]:                             # 同一個狀態量的：單獨一點看不出來，旁邊的一起看
        at = _weak(B, P, N, max(noise, 0.4 * dI), S["B_max"])
        if isinstance(at, dict):
            out.update(weak=True, sure=False)
            c = np.nan
    out.update(c=c, B=B, P=P, N=N, least=least, most=float(np.nanmax(np.abs(P - N))), **({"why": at} if isinstance(at, str) else {"at": at}))
    return out


def judge():
    """這個溫度正、負輪流量過的（DO = 8）、或分開掃的兩張 2D → 去哪兩個磁場 dict；pair = 分開掃的（只能參考）；都沒有 → runs 是空的。"""
    _need(True)
    NOW["map"] = out = dict(T=NOW["T"], runs={}, at=None, c=np.nan, pair=True)
    both = [run for run, kind, name in _runs() if kind == "Ic_B" and _where(name)[2] == "Ic_B_" + S["contacts"] and abs(_where(name)[0] - NOW["T"]) <= max(0.03 * NOW["T"], 0.005)]
    if both:                                                         # DO = 8 量的：每個磁場 +I、-I 輪流，是同一個狀態，最準
        d = load_by_id(both[-1]).get_parameter_data()
        B, P, N = 1e3 * np.ravel(d["Ic_plus"][f"{S['axis']}_field"]), np.ravel(d["Ic_plus"]["Ic_plus"]), np.ravel(d["Ic_minus"]["Ic_minus"])
        k = np.argsort(B)
        out.update(runs={+1: both[-1], -1: both[-1]}, pair=False)
        if np.isfinite(P + N).sum() >= 5:
            return _choose(out, B[k], P[k], N[k], float(np.nanmedian(np.r_[P, N])) / 65)      # 電流一格和 scout 定的一樣：Ic 的 1/65
        out["why"] = "short"
        return out
    got, runs = {}, out["runs"]
    for run in _maps()[:12]:
        lines = _map_lines(run)
        for s in {x[1] for x in lines} - set(got):
            one = sorted((x for x in lines if x[1] == s), key=lambda x: x[0])
            if len({x[0] for x in one}) >= 8:
                got[s], runs[s] = one, run
        if len(got) == 2:
            break
    if len(got) < 2:
        return out
    ic = {}
    for s, lines in got.items():
        rows = []
        cap = S["I_max"] if sum(lines[0][2] <= S["I_max"]) >= 30 else np.inf      # 找 I_c 只看到 I_MAX：更上面那一跳（bulk、引線）不算
        for B, _s, i, v in lines:
            low = (i > 0.03 * i[-1]) & (i < 0.15 * i[-1])            # 2D 常常掃到比 I_c 大很多：只看最小的那一段；用中位數，裡面有一跳也不怕
            v = v - np.median(v[i <= 0.04 * i[-1]])
            rows.append((B, i, v - (float(np.median(v[low] / i[low])) if low.any() else 0.0) * i, 1.5 * float(np.median(np.abs(np.diff(v[low])))) if low.sum() > 3 else 0.0))
        seen = np.array([_onset(i[i <= cap], v[i <= cap], n) for _B, i, v, n in rows])
        th = NOW["V_th"] or float(np.median(seen[:, 0]))
        out["soft"] = max(out.get("soft", 0.0), float(np.median(seen[:, 1])))
        ic[s] = (np.array([r[0] for r in rows]), np.array([_first_jump(i[i <= cap], v[i <= cap], th) for _B, i, v, _n in rows]), rows)
    B, P = ic[+1][:2]
    if np.isfinite(P).sum() < 8 or np.isfinite(ic[-1][1]).sum() < 8:
        out["why"] = "short"
    else:
        ok = np.isfinite(ic[-1][1])
        bn, yn = ic[-1][0][ok], ic[-1][1][ok]
        N, dI = np.interp(B, bn, yn, left=np.nan, right=np.nan), float(np.median(np.diff(ic[+1][2][0][1])))
        _choose(out, B, P, N, dI)
        db = float(np.median(np.diff(B)))
        above = []                                                   # 更上面還有沒有一跳（bulk、引線）：洗磁通要掃過它
        for s in ic:
            for b, i, v, _n in ic[s][2]:
                if out["at"] and min(abs(b - x) for x in out["at"].values()) > 2.1 * db:
                    continue
                m = np.flatnonzero(i > 1.08 * np.nanmax(np.r_[P, N]))
                if len(m) > 5:
                    d = np.diff(v[m])
                    k = int(np.argmax(d))
                    above.append(i[m[k + 1]] if d[k] > max(8 * np.median(np.abs(d)), 0.1 * v.max()) else np.nan)
        out["above"] = float(np.nanmedian(above)) if len(above) and np.isfinite(above).mean() > 0.5 else None
        out["top"] = float(min(ic[s][2][0][1][-1] for s in ic))
    return out


def _use_map():
    """PLUS、MINUS 寫 "auto" 的：照 DO = 8（每個磁場正、負輪流量）決定，上下各兩格讓它找。模擬用編的磁場。"""
    if S["simulate"]:
        NOW["map"] = None
        for k, a, r in zip(("plus", "minus"), NOW["auto"], ((0.6, 1.4), (-1.4, -0.6))):
            NOW[k] = r if a else NOW[k]
        return
    if NOW["map"] is None or NOW["map"]["at"] is None:               # 還沒看過、上次沒有：再看一次（可能剛量完）
        judge()
    at = None if NOW["map"]["pair"] else NOW["map"]["at"]            # +I、-I 分開掃的兩張只能參考，不拿來決定
    for k, a, s in zip(("plus", "minus"), NOW["auto"], "+-"):
        if a and at and NOW["map"].get("weak"):                      # 差很小：直接去那個磁場用細的找法（fine），不要一段一段試
            NOW[k] = round(at[s], 2)
        elif a and at:
            one = [round(round(at[s], 1) + x * NOW["step"], 3) for x in (-2, -1, 0, 1, 2)]      # 0.1 mT 就夠了：名字裡的磁場不會一長串
            one = [b for b in one if b * (1 if s == "+" else -1) > 0.04 and abs(b) <= (S["B_max"] or np.inf)]
            NOW[k] = (one[0], one[-1]) if len(one) > 1 else round(at[s], 2)


def _near(q, s):
    """正（負）的那個磁場附近，正、負差多少（旁邊的一起平均）。"""
    w = np.maximum(3 - np.abs(q["B"] - q["at"][s]) / np.median(np.diff(q["B"])), 0) * np.isfinite(q["P"] - q["N"])
    return float(np.nansum(w * (q["P"] - q["N"])) / w.sum())


def _say_map():
    """2D 看到什麼、是什麼意思、去哪裡量。"""
    q = NOW["map"]
    who = "、".join(f"run {r}（{_side(s)}）" for s, r in sorted(q["runs"].items(), reverse=True))
    print(f"\n━━━ 去哪個磁場：{NOW['T']:g} K ━━━")
    if len(q["runs"]) < 2:
        print("這個接點、這個溫度還沒有正、負都量的（認名字裡的接點、T_…K）" + (f"；只有 {who}" if q["runs"] else ""))
        return
    print(who if q["pair"] else f"run {q['runs'][1]}（DO = 8：每個磁場 +I、-I 輪流量）")
    if q["pair"]:
        print("⚠ +I、-I 是分開掃的兩張，中間磁通卡的位置會變：看到的差可能是磁通狀態不同，不是正、負電流不同。只能當參考，DO = 8 每個磁場輪流量才準")
    if q.get("why") == "short":
        print("✗ 電流沒有掃到 I_c（或只有幾個磁場掃到）：電流掃大一點再量一次 2D")
        return
    if q.get("weak"):
        print(f"⚠ 差很小：單獨一個磁場分不出來，和旁邊幾個磁場一起平均才看得到（約 I_c 的 {100 * abs(_near(q, '+')) / np.nanmedian(np.r_[q['P'], q['N']]):.1f} %）。DO = 1、2 會用細的找法：洗一次之後就不再洗，+I、-I 緊接著掃、相減，方波的電流跟著 I_c 調")
    elif q["sure"]:
        print(f"磁場中心 {q['c']:+.2f} mT：I_c+ 和翻過來的 |I_c-| 疊得最好的地方 = 磁鐵、樣品的殘留磁場。正、負磁場要對它取，不是對 0")
    elif q["usual"] < 1.5 * q["least"]:
        print("磁場中心看不出來：I_c 不太隨磁場變")
    else:
        print(f"⚠ 磁場中心看不出來：I_c+ 和翻過來的 |I_c-| 疊不起來（最好也還差 {_A(q['rest'])}）。意思：掃的途中磁通進進出出、卡在樣品裡，兩張不是同一種狀態；改成正、負磁場各自挑差得夠多、方向相反的")
    if q.get("weak"):
        for s in "+-":
            d = _near(q, s)
            print(f"{q['at'][s]:+.2f} mT 附近：{'I_c+' if d > 0 else '|I_c-|'} 比較大，平均差 {_A(abs(d))} → 只有 {_side(-1 if d > 0 else 1)} 會有電阻的電流範圍就這麼寬")
        print("　意思：磁場換邊，大的那一邊也換 = 超導二極體效應的樣子，可是很弱（靠近 T_c，I_c 和正負差都變小）。方波可能有幾段會切錯，照實寫幾段對")
    elif q["at"] is None:
        print({"none": f"✗ 正、負的 I_c 差不多大：單獨一點差最多 {_A(q['most'])}，要連著幾個磁場都差 {_A(q['least'])} 以上才分得出來（跳動、電流一格算進去）。這個溫度先不用量方波，換一個溫度（通常越冷差越多），或 2D 的電流一格掃細一點",
               "same": "✗ 正、負的 I_c 有差，可是磁場換到中心另一邊沒有對調：不像跟著磁場的二極體，先檢查電流零點、接線，再重掃一次 2D",
               "range": "✗ 中心偏太多，2D 裡沒有「一邊正、一邊負」的磁場：2D 掃寬一點，或先把磁鐵的殘留磁場消掉"}[q["why"]])
    else:
        for s in "+-":
            b = q["at"][s]
            p, n = (float(np.interp(b, q["B"][np.isfinite(y)], y[np.isfinite(y)])) for y in (q["P"], q["N"]))
            on = +1 if p < n else -1
            print(f"{b:+.2f} mT：I_c+ {_A(p)}、|I_c-| {_A(n)} → 中間的電流（約 {_A(0.5 * (p + n))}）只有 {_side(on)} 會有電阻")
        if not q["sure"]:
            print("　意思：這兩個磁場都有單向導通，方向相反。只能說不對稱跟著磁場和磁通變，還不能說是時間反轉那一種對稱的二極體。"
                  + ("要確認：先跑 DO = 8（每個磁場 +I、-I 輪流量）" if q["pair"] else "要確認：SCAN 反過來從 + 掃到 - 再跑一次 DO = 8，和這次翻過來比（磁場的經過也要反過來才算對稱）"))
        else:
            print("　意思：同樣大的電流，一個方向把超導打斷、另一個方向還是 0 電阻，磁場換到中心另一邊就對調 = 超導二極體效應的樣子。每個磁場只掃一次，要用方波、IV 確認")
    if q.get("soft"):
        print(f"⚠ 這個溫度是慢慢變的，沒有一下子跳（靠近 T_c，熱擾動把跳抹平了）：I_c 用電阻升到一半的地方，轉變寬約 {_A(q['soft'])}。正、負差 {_A(q['most'])}" + ("，比轉變還小：分不出來，換冷一點的" if q["most"] < 0.5 * q["soft"] else ""))
    if q.get("above") and q["above"] < 1.05 * S["I_max"]:
        print(f"⚠ I_MAX = {_A(S['I_max'])} 太大，會碰到更上面那一跳（{_A(q['above'])}）：改成 {_A(0.9 * q['above'])} 以下")
    if q.get("above"):
        print(f"{_A(q['above'])} 還有一跳（多半是 bulk、引線）：洗磁通要掃過它，" + (f"現在 I_WASH = {_A(S['I_wash'])}" + ("" if S["I_wash"] > 1.03 * q["above"] else "，⚠ 太小或剛好在上面") if S["I_wash"] else "⚠ 現在沒有洗") )
    fig, ax = plt.subplots(figsize=(5.6, 3.3))
    k, unit = _unit(np.r_[q["P"], q["N"]], "A")
    ax.plot(q["B"], q["P"] * k, "o-", ms=3, lw=1, color=PLUS, label="$I_c^+$")
    ax.plot(q["B"], q["N"] * k, "s-", ms=3, lw=1, color=MINUS, label="$|I_c^-|$")
    ax.axvline(q["c"], color="0.5", lw=0.9, ls=":")
    for r in (NOW["plus"], NOW["minus"]) if q["at"] else ():
        if r is not None:
            lo, hi = (r[0], r[-1]) if np.ndim(r) else (r, r)
            ax.axvspan(lo - 0.02, hi + 0.02, color="#f1c40f", alpha=0.3, lw=0)
    ax.set_xlabel("$B$ (mT)")
    ax.set_ylabel(f"$I_c$ ({unit})")
    ax.set_title(f"$T$ = {NOW['T']:g} K", fontsize=10)
    ax.legend(frameon=False, fontsize=8)
    _show(fig, "map", q["runs"][+1])


# ---------------------------------------------------------------------------
# 找 → 方波 → IV
# ---------------------------------------------------------------------------
def find(r):
    """一段磁場：每個磁場直接用方波試電流，挑範圍寬、旁邊的磁場也可以的，走過去定電流。→ True = 可以量方波。"""
    _need(True)
    Bs = _grid(r)
    if S["B_from"] is not None and S["set_field"]:
        go(S["B_from"], settle=0)
    fld, amp, vp, vn = ManualParameter(f"{S['axis']}_field", unit="T"), ManualParameter("appl_current", unit="A"), ManualParameter("V_plus", unit="V"), ManualParameter("V_minus", unit="V")
    m = Measurement(exp=load_or_create_experiment("switch_map", f"switch_map_{S['contacts']}, T_{NOW['T']:g}K"))
    for p in (fld, amp):
        m.register_parameter(p)
    for p in (vp, vn):
        m.register_parameter(p, setpoints=(fld, amp))
    rows, start = [], None
    with m.run() as ds:
        for B in Bs:
            go(B, settle=2, say=False)
            if not K:
                scout()
            _wash()
            got = _climb(K["step"], start, 1, lambda a, v, B=B: ds.add_result((fld, B * 1e-3), (amp, a), (vp, v[1]), (vn, v[-1])))      # 先各試一次，走過去再仔細試
            rows.append((B, *_longest(got), got))
            first = next((a for a, k in got if k), None)
            start = 0.88 * first if first else None                  # 下一個磁場從這附近開始
            on, lo, hi = rows[-1][1:4]
            print(f"  {B:+.2f} mT　" + (f"只有 {_side(on)} 有電阻：{_A(lo)} ~ {_A(hi)}" if on else "沒有「只有一邊有電阻」的電流"))
    fig, ax = plt.subplots(figsize=(6, 3.4))
    for kind, c, lab in ((+1, PLUS, "only +$I$ resistive"), (-1, MINUS, "only −$I$ resistive"), (2, "0.65", "both / unstable")):
        pts = [(B, a * uA) for B, *_w, got in rows for a, k in got if k == kind]
        if pts:
            ax.plot(*zip(*pts), "s", ms=5, color=c, label=lab)
    ax.set_xlabel("$B$ (mT)")
    ax.set_ylabel(r"$|I|$ ($\mu$A)")
    ax.set_title(f"$T$ = {NOW['T']:g} K" + ("  (SIMULATED)" if S["simulate"] else ""), fontsize=10)
    ax.legend(frameon=False, fontsize=8)
    _show(fig, "find", ds.run_id)
    wide = [w[1] * (w[3] - w[2] + 1e-12) if w[1] else 0.0 for w in rows]      # 正 = 只有 +I、負 = 只有 -I
    near = [min(np.sign(wide[k]) * x for x in wide[max(k - 1, 0):k + 2]) for k in range(len(rows))]
    use = [k for k in range(len(rows)) if abs(wide[k]) >= 1.5 * K["step"]]
    if not use and any(wide):
        k = max(range(len(rows)), key=lambda k: (near[k], -abs(k - (len(rows) - 1) / 2)))
        print(f"這一段磁場正、負最多只差一格（{_A(K['step'])}），這樣分不出來：到 {rows[k][0]:g} mT 換細的找法")
        _walk(rows[k][0])
        return fine()
    for k in sorted(use, key=lambda k: (-max(near[k], 0), -abs(wide[k]), abs(k - np.mean(use))))[:3]:
        print(f"試 {rows[k][0]:g} mT")
        _walk(rows[k][0])
        if settle(rows[k][1], rows[k][2] - 2.5 * K["step"]):
            return True
    if use and not NOW["turned"]:
        k = max(use, key=lambda k: (near[k], abs(wide[k])))
        print(f"找的時候有，走過去再試不是每次都對：到 {rows[k][0]:g} mT 換細的找法")
        _walk(rows[k][0])
        return fine()
    print("✗ 這一段磁場的差是先後順序造成的：換一段磁場" if use else "✗ 這一段磁場都沒有「只有一邊有電阻」的電流：換一段磁場")
    return False


def settle(on=None, start=None):
    """停在現在的磁場：洗掉、細一點再試一次，定方波的電流。先切 +I、先切 -I 都要是同一邊有電阻才算。"""
    _need(True)
    if NOW["B"] is None:
        raise RuntimeError("還沒走磁場：先跑 DO = 1（正的磁場）或 2（負的磁場）")
    if not K:
        scout()
    fine, NOW["turned"] = 0.4 * K["step"], False
    _wash(say=True)
    s, lo, hi = _longest(_climb(fine, start))
    if not s or on not in (None, s):
        print("  ✗ " + ("再試一次的時候沒有了" if on else "這個磁場沒有「只有一邊有電阻」的電流"))
        return False
    want = NOW["I_b"]
    amp = want if want and lo + fine <= want <= hi - fine else 0.5 * (lo + hi)
    for first in (+1, -1):
        _wash(first)
        p, n, last = _try_wave(amp, 3, S["rest"], first)
        if (p, n) != ((3, 0) if s > 0 else (0, 3)):
            turned = NOW["turned"] = (p, n) == ((0, 3) if s > 0 else (3, 0))
            print(f"  ✗ {_A(amp)}，先切 {_side(first)}：+I {p} 次、-I {n} 次有電阻（3 輪）" + ("。換一邊先切，有電阻的就換邊：是先後順序造成的，不是二極體" if turned else "，沒有每次都對"))
            return False
    NOW["I"], NOW["gap"] = amp, hi - lo
    cold = abs(last[-s]) / max(abs(last[s]), 1e-12)
    print(f"✓ {NOW['B']:g} mT：{_A(lo)} ~ {_A(hi)} 只有 {_side(s)} 有電阻，方波用 {_A(amp)}（先切 +I、先切 -I 都一樣）" + ("（填的不在裡面，改用正中間）" if want and amp != want else "") + ("。⚠ 範圍很窄，容易切錯" if hi - lo < 2 * fine else ""))
    if _leak(cold):
        print("⚠ " + _leak(cold))
    return True


def at(B):
    """走到一個磁場 (mT)，只定方波的電流，不量。看到 ✓ 再 square()、iv_loop()。"""
    _need(True)
    _walk(float(B))
    if not (NOW["map"] or {}).get("weak"):
        if settle() and NOW["gap"] > 2.5 * K["step"]:                # 比兩、三格還窄的：重洗一次就跑掉了
            return True
        if NOW["turned"]:                                            # 已經知道是先後順序造成的
            return False
        print("正、負差不多只有一兩格，換細的找法：")
    return fine()


def _ic_here(s, near, step):
    """現在這個狀態的 |I_c|，一格 step；near 記上一次在哪裡，從它下面一點開始（省時間）。"""
    for back in (3, 6, 12, 24):
        x = _quick(s, max(near.get(s, K["start"] / 0.75) - back * K["step"], 0.3 * K["start"]), step)
        if np.isfinite(x):
            near[s] = x
            return x
    return np.nan


def _dwell():
    """差很小的時候，+I、-I 各讀幾次：最多停 1.2 秒左右。停得越久，該是 0 的那一邊越會自己跳，I_c 也飄得越多。"""
    most = max(4, int(1.2 / max(S["read"], 1e-3)))
    return tuple(min(n, most) for n in NOW["n"])


def _round(amp, save=None):
    """差很小的時候切一輪（+amp、-amp）：停得短、回 0 也短 → {+1／-1: 讀到有電阻的比例}。save(電流, 一次讀到的)：要存的時候給。"""
    got = {}
    for s, n in zip((+1, -1), _dwell()):
        _ramp(0.0)
        sleep(min(S["rest"], 0.3))
        v0, hot = float(np.median([_v() for _ in range(3)])), 0
        _ramp(s * amp)
        sleep(S["wait"])
        for _ in range(n):
            row = _read()
            hot += abs(row[0][1] - v0) > K["th"]
            if save:
                save(s * amp, row)
        got[s] = hot / n
    _ramp(0.0)
    return got


def _follow(amp, hot, on, gap):
    """看上一輪，下一輪灌多少：兩邊都有電阻（該是 0 的也跳了）→ 小一點；兩邊都是 0 → 大一點；對的、剛好反過來的 → 不動。只跟著 I_c 整個飄的那一部分，不會做出假的正負差。"""
    off, yes = hot[-on] > 0.2, hot[on] > 0.8
    amp += 0.35 * gap * ((not yes and not off) - (yes and off))
    return float(np.clip(amp, 0.5 * K["start"], S["I_max"]))


def fine(n=5):
    """正、負差很小的（靠近 T_c）：每洗一次磁通，I_c 就整個移一點，放著也會慢慢飄，都比要看的差還大。
    所以洗一次之後就不再洗；+I、-I 緊接著各掃一條，相減（整個飄的部分會消掉），先 +I、先 -I 各做 n 對；差的方向要一樣，不然是先後順序造成的。
    再切幾輪試，電流跟著 I_c 調，連兩輪都對就可以接著量方波。→ True = 接著量，中間不能動磁場。"""
    _need(True)
    if not K:
        scout()
    step, near, d, last = 0.2 * K["step"], {}, [], {}
    for first in (-1, +1):
        _wash(first, say=first > 0)
        one = []
        for k in range(n):
            x = {s: _ic_here(s, near, step) for s in ((-first, first) if k % 2 == 0 else (first, -first))}      # 先掃哪一邊輪流換；洗過之後第一條是哪一邊，兩種洗法要相反
            if np.isfinite([x[+1], x[-1]]).all():
                one.append(x[+1] - x[-1])
                last = x
        d.append(np.array(one))
    if min(len(x) for x in d) < 3:
        print("  ✗ 有一邊常常掃不到 I_c：I_MAX 大一點（樣品能承受的話）")
        return False
    err = [float(np.hypot(np.std(x, ddof=1), 0.4 * step) / np.sqrt(len(x))) for x in d]
    both = np.concatenate(d)
    mean, e = float(both.mean()), float(np.hypot(np.std(both, ddof=1), 0.4 * step) / np.sqrt(len(both)))
    print(f"  同一個狀態、一格 {step * uA:.2g} uA，+I、-I 緊接著掃 {len(both)} 對：I_c+ - |I_c-| = {mean * uA:+.1f} ± {e * uA:.1f} uA（洗過先掃 +I：{d[0].mean() * uA:+.1f} ± {err[0] * uA:.1f}，先掃 -I：{d[1].mean() * uA:+.1f} ± {err[1] * uA:.1f}）；現在 I_c 約 {0.5 * (last[+1] + last[-1]) * uA:.1f} uA")
    if d[0].mean() * d[1].mean() < 0 and min(abs(x.mean()) / y for x, y in zip(d, err)) > 2.5:
        print("  ✗ 先掃哪一邊，差的方向就跟著換：是先後順序造成的，不是二極體。換一個磁場")
        return False
    if abs(mean) < 2.5 * e:
        print("  ✗ 正、負的差在誤差裡：這個磁場、這個溫度分不出來，沒有量。換一個磁場（DO = 8 的圖上差最多的那裡），或冷一點的溫度")
        return False
    on, gap = (-1 if mean > 0 else +1), max(abs(mean), 2 * step)
    amp, right, tried = 0.5 * (last[+1] + last[-1]), 0, []
    for _ in range(10):                                              # 先切幾輪（不存），電流跟到位
        hot = _round(amp)
        ok = hot[on] > 0.8 and hot[-on] < 0.2
        tried.append(ok)
        right = right + 1 if ok else 0
        if right == 2:
            break
        amp = _follow(amp, hot, on, gap)
    NOW.update(I=amp, fresh=True, on=on, gap=gap, close=(amp - 0.5 * gap, amp + 0.5 * gap))
    print(f"✓ {NOW['B']:g} mT：方波從 {_A(amp)} 開始，{_side(on)} 有電阻（先切了 {len(tried)} 輪，{sum(tried)} 輪對）。正、負只差 I_c 的 {100 * abs(mean) / amp:.1f} %，所以電流會跟著 I_c 調；接著量 DO = 3、4，中間不要動磁場、溫度")
    if right < 2:
        print("⚠ 差和每次的跳動差不多大，方波會有幾段切錯（結果會寫幾段對）")
    return True


def square(n_plus=None, n_minus=None, cycles=None, hold=None):
    """方波：+I 讀 n_plus 次、-I 讀 n_minus 次，交替 cycles 輪，連時間一起存。
    找好之後想改次數再量一次，不用重找：jde.square(n_plus=100, n_minus=100, cycles=10)。"""
    _need(True)
    _counts(n_plus, n_minus, cycles, hold)
    if NOW["B"] is None or not NOW["I"]:
        raise RuntimeError("還沒有定電流：先跑 DO = 1（正的磁場）或 2（負的磁場），看到 ✓ 再量方波")
    _check_field(NOW["B"])
    amp = NOW["I"]
    if NOW.get("fresh"):                                             # 差很小的：剛定好的那個磁通狀態直接量，洗了就不是同一個
        print(f"接著剛才的狀態量（不再洗磁通），從 {_A(amp)} 開始，每一輪看結果跟著 I_c 調；+I 讀 {_dwell()[0]} 次、-I 讀 {_dwell()[1]} 次")
    else:
        _wash(say=True)
        p, n, _last = _try_wave(amp, 2, S["rest"])
        if (p, n) not in ((2, 0), (0, 2)):
            print(f"開始之前先切 2 輪，+I {p} 次、-I {n} 次有電阻，不是每次都只有一邊：換細的找法再定一次")
            if not fine():
                return None
            amp = NOW["I"]
        else:
            print(f"先切 2 輪（不算）：+I {p} 次、-I {n} 次有電阻，方波 {_A(amp)}")
    count, clock, k = ManualParameter("count", label="Measurement counts", unit=""), ManualParameter("elapsed_time", label="Time", unit="s"), 0
    with _measure("IV_switch", f"IV_switch_{_tag()}", count, [clock]).run() as ds:
        t0 = monotonic()
        def save(i, row):
            nonlocal k
            ds.add_result((count, k), (S["src"], i), *row, (clock, monotonic() - t0))
            k += 1
        try:
            for c in range(NOW["cycles"]):
                if NOW.get("fresh"):
                    amp = NOW["I"] = _follow(amp, _round(amp, save), NOW["on"], NOW["gap"])
                    print(f"\r方波 第 {c + 1} / {NOW['cycles']} 輪", end="")
                    continue
                for i, n in ((+amp, NOW["n"][0]), (-amp, NOW["n"][1])):
                    _rest()
                    _ramp(i)
                    sleep(S["wait"])
                    for _ in range(n):
                        save(i, _read())
                        sleep(max(NOW["hold"] / n - S["read"], 0.0))
                print(f"\r方波 第 {c + 1} / {NOW['cycles']} 輪", end="")
        finally:
            _ramp(0.0)
    print()
    return draw_square(ds.run_id)


def iv_loop():
    """0 → +I → 0、0 → -I → 0；每一邊之前都先洗過。往外、往回各存一筆。"""
    _need(True)
    if NOW["B"] is None:
        raise RuntimeError("還沒走磁場：先跑 DO = 1（正的磁場）或 2（負的磁場）")
    if not K:
        scout()
    _check_field(NOW["B"])
    top = min(S["I_max"], K["top"])
    grid = np.r_[np.arange(0, K["start"], K["step"]), np.arange(K["start"], top, 0.25 * K["step"]), top]
    if NOW.get("fresh"):                                             # 差很小的：兩個 I_c 附近一格再細一點，而且不再洗（和方波同一個狀態）
        a, b = NOW["close"]
        grid = np.r_[np.arange(0, a - 4 * K["step"], 4 * K["step"]), np.arange(a - 4 * K["step"], min(b + 4 * K["step"], top), 0.2 * K["step"]), np.arange(b + 4 * K["step"], top, 1.5 * K["step"]), top]      # 掃快一點，正、負才隔得近
        print("接著剛才的狀態掃（不再洗磁通）")
    grid = np.unique(grid)
    runs = []
    for s in (+1, -1):
        if not NOW.get("fresh"):
            _wash(s, say=True)
        _rest()
        name = "+" if s > 0 else "-"
        try:
            for x, text in ((grid, f"I_0_I{name}"), (grid[::-1], f"I_I{name}_0")):
                with _measure("IV", f"IV_{_tag()}, {text}", S["src"]).run() as ds:
                    for i in s * x:
                        S["src"](float(i))
                        sleep(S["iv_wait"])
                        ds.add_result((S["src"], float(i)), *_read())
                runs.append(ds.run_id)
        finally:
            _ramp(0.0)
    g = draw_iv(runs)
    lo, hi = sorted(g["Ic"].values())
    if np.isfinite([lo, hi]).all():
        print("這是單獨掃一次的，差很小的時候每次會跳：差多少以上面「緊接著掃幾對」的平均為準" if NOW.get("fresh") else f"方波用的電流要在 {_A(lo)} ~ {_A(hi)} 中間" + (f"；現在定的是 {_A(NOW['I'])}" if NOW["I"] else ""))
    return g


def iv_flip(n=4):
    """正、負 IV 翻過來疊在一起，各掃 n 次：看每次切換差多少。每一條之前都先洗過，正、負的經過剛好鏡像。"""
    _need(True)
    if NOW["B"] is None:
        raise RuntimeError("還沒走磁場：先跑 DO = 1（正的磁場）或 2（負的磁場）")
    if not K:
        scout()
    _check_field(NOW["B"])
    top = min(S["I_max"], K["top"])
    grid = np.unique(np.r_[np.arange(0, K["start"], K["step"]), np.arange(K["start"], top, 0.25 * K["step"]), top])
    got = {+1: [], -1: []}
    for k in range(2 * int(n)):
        s = +1 if k % 2 == 0 else -1
        _wash(s, say=k == 0)
        v0, v = _rest(), []
        try:
            with _measure("IV", f"IV_{_tag()}, I_0_I{'+' if s > 0 else '-'}", S["src"]).run() as ds:
                for i in s * grid:
                    S["src"](float(i))
                    sleep(S["iv_wait"])
                    row = _read()
                    ds.add_result((S["src"], float(i)), *row)
                    v.append(s * (row[0][1] - v0))
        finally:
            _ramp(0.0)
        v = np.array(v)
        low = (grid > 0.05 * grid[-1]) & (grid < 0.25 * grid[-1])
        ic = _first_jump(grid, v - float(np.median(v[low] / grid[low])) * grid, K["th"])
        got[s].append((v, ic))
        print(f"  run {ds.run_id}　{_side(s)}：{_A(ic)}" + (" 開始跳" if np.isfinite(ic) else ""))
    fig, ax = plt.subplots(figsize=(5.2, 3.6))
    (i1, iu), (v1, vu) = _unit(grid, "A"), _unit(np.concatenate([v for w in got.values() for v, _ic in w]), "V")
    for s, c, lab in ((+1, PLUS, "$I$ > 0"), (-1, MINUS, "$I$ < 0 (flipped)")):
        for k, (v, _ic) in enumerate(got[s]):
            ax.plot(grid * i1, v * v1, color=c, lw=1.2, label="_nolegend_" if k else lab)
    ics = {s: np.array([ic for _v_, ic in got[s]]) for s in got}
    if np.isfinite(np.concatenate(list(ics.values()))).all():
        m, d = {s: float(x.mean()) for s, x in ics.items()}, {s: float(x.std(ddof=1)) if len(x) > 1 else 0.0 for s, x in ics.items()}
        print(f"I_c+ = {m[1] * uA:.4g} ± {d[1] * uA:.2g} uA，|I_c-| = {m[-1] * uA:.4g} ± {d[-1] * uA:.2g} uA；差 {(m[1] - m[-1]) * uA:+.3g} uA，效率 {100 * (m[1] - m[-1]) / (m[1] + m[-1]):+.1f} %")
        on = +1 if m[1] < m[-1] else -1
        lo, hi = float(ics[on].max()), float(ics[-on].min())
        if hi > lo:
            ax.axvspan(lo * i1, hi * i1, color="#f1c40f", alpha=0.22, lw=0)
            print(f"黃色 {_A(lo)} ~ {_A(hi)}：每一次都只有 {_side(on)} 有電阻")
        else:
            print("正、負重疊在一起：差別比每次的跳動還小")
    if NOW["I"]:
        ax.axvline(NOW["I"] * i1, color="k", lw=0.9, ls="--", label=rf"$I_b$ = {NOW['I'] * i1:.4g} {iu}")
    ax.set_xlim(0.6 * K["start"] * i1, grid[-1] * i1)
    ax.set_xlabel(f"$|I|$ ({iu})")
    ax.set_ylabel(f"$|V|$ ({vu})")
    ax.set_title(_title(), fontsize=10)
    ax.legend(frameon=False, loc="upper left", fontsize=8)
    fig.tight_layout()
    _show(fig, "flip", ds.run_id)


def _scan_seconds():
    """DO = 8 一個磁場大約幾秒。"""
    one, n = S["iv_wait"] + S["read"], NOW["scan_n"]
    wash = 2 * (S["rest"] + 5 * S["read"] + 15 * one + 0.3) if S["I_wash"] and NOW["scan_wash"] else 0.0
    return wash + 2 * n * (min(S["rest"], 0.3) + 5 * S["read"] + (26 + (NOW["scan_top"] or 0.0) / 1e-5) * one) + 14


def _quick(s, lo, step=None, save=None, past=(), rest=None):
    """0 → lo 很快，再一格一格（step；空白 = 平常的）加到有電阻就停 → |I_c|；掃到 I_max 都沒有 → nan。
    save(電流, 一次讀到的)：每一點都存；past：跳上去之後再多掃哪些電流（看電阻、看更上面的那一跳）。"""
    v0, step, hot, got = _rest(rest), step or K["step"], 0, np.nan

    def point(i):
        S["src"](float(s * i))
        sleep(S["iv_wait"])
        row = _read() if save else None
        if save:
            save(s * i, row)
        return row[0][1] if save else _v()
    try:
        for i in np.r_[np.linspace(0, lo, 6), np.arange(lo + step, S["I_max"] + 1e-15, step)]:
            hot = hot + 1 if abs(point(i) - v0) > K["th"] else 0
            if hot == 2:
                got = float(i - step) if i > lo + step else np.nan   # 一開始就有電阻：起點太高
                break
        if save and hot == 2:
            for i in [i * (1 + 0.02 * k) for k in range(1, 7)] if not len(past) else [x for x in past if x > i]:
                if i <= max(S["I_max"], S["I_wash"] or 0.0):
                    point(i)
    finally:
        _ramp(0.0)
    return got


def _scan_files():
    """掃場要存的：每個磁場的 I_c（Ic_B），和每一條 IV——+I、-I 各 SCAN_N 張，名字、格式和平常的掃場 2D 一樣，軟體直接開。"""
    fld = ManualParameter(f"{S['axis']}_field", label="B", unit="T")
    pars = [ManualParameter(n, label=t, unit="A") for n, t in (("Ic_plus", "I_c+"), ("Ic_minus", "|I_c-|"), ("Ic_plus_sd", "I_c+ sd"), ("Ic_minus_sd", "|I_c-| sd"))]
    m = Measurement(exp=load_or_create_experiment("Ic_B", f"Ic_B_{S['contacts']}, T_{NOW['T']:g}K"))
    m.register_parameter(fld)
    for p in pars:
        m.register_parameter(p, setpoints=(fld,))
    maps = []
    for _ in range(NOW["scan_n"]):
        for s in (+1, -1):
            one = Measurement(exp=load_or_create_experiment(f"IV vs B{S['axis'][0]}", f"IV_{S['contacts']}, T_{NOW['T']:g}K, B{S['axis'][0]}, I_0_I{'+' if s > 0 else '-'}, from {NOW['scan'][0] if S['B_from'] is None else S['B_from']:g}mT"))
            one.register_parameter(fld)
            one.register_parameter(S["src"])
            for p in _meters():
                one.register_parameter(p, setpoints=(fld, S["src"]))
            maps.append(one)
    return fld, pars, m, maps


def scan_field():
    """掃場（DO = 8）：沿著磁場走，每個磁場洗一次磁通（SCAN_WASH），+I、-I 輪流各掃 SCAN_N 次 → 每個磁場的 I_c（中位數）、每次的跳動、正負差。
    跳動是 I_c 自己在跳，平均電壓沒有用，要平均 I_c。電流離 I_c 遠的地方走快，附近一格細一點，跳上去就停（SCAN_TOP 填數字才掃到那麼大）。
    +I、-I 分開掃的兩張 2D 不能這樣比：每掃一次磁場，磁通卡的位置不一樣，相減減出來的可能是磁通狀態的差，不是正、負電流的差。"""
    _need(True)
    lo, hi, step = (float(x) for x in NOW["scan"])
    Bs = [round(lo + k * step, 4) for k in range(int(round((hi - lo) / step)) + 1)]
    for b in (Bs[0], Bs[-1]):
        _allowed(b)
    if len(Bs) < 5:
        raise ValueError("SCAN 至少要 5 個磁場：(從, 到, 一格) mT")
    n, top = NOW["scan_n"], NOW["scan_top"]
    if top and top > max(S["I_max"], S["I_wash"] or 0.0) * 1.0001:
        raise ValueError(f"SCAN_TOP = {_A(top)} 比 I_MAX、I_WASH 都大：沒有加電流")
    if S["B_from"] is not None and S["set_field"]:
        go(S["B_from"], settle=0)
    fld, pars, m, maps = _scan_files()
    open_, t1, last, wide = [m.run()] + [x.run() for x in maps], None, {+1: [], -1: []}, 0
    sets = [x.__enter__() for x in open_]
    try:
        print(f"每個磁場 +I、-I 各 {n} 次；每一條 IV 也存：run {sets[1].run_id}–{sets[-1].run_id}（平常的 2D 格式），I_c 存在 run {sets[0].run_id}")
        for k, B in enumerate(Bs):
            go(B, settle=1, say=False)
            if not K:
                scout()
            if NOW["scan_wash"]:
                _wash(+1 if k % 2 == 0 else -1, n=15)
            got = {+1: [], -1: []}
            for c in range(n):
                for s in ((+1, -1) if (k + c) % 2 == 0 else (-1, +1)):      # 先量哪一邊輪流換：有先後順序的影響會變成一上一下，不會變成假的差
                    old = last[s][-8:]
                    near, room = (float(np.median(old[-3:])), float(np.ptp(old))) if old else (K["start"] / 0.75, 0.0)
                    fine_ = float(np.clip(room / 8, 0.4 * K["step"], K["step"]))      # 跳得多的走粗一點，不然一條要掃很多點
                    for back in (max(4 * K["step"], 0.7 * room), 0.3 * near, 0.6 * near, 0.9 * near):
                        x = _quick(s, max(near - back, 0.05 * near), fine_, lambda i, row, ds=sets[1 + 2 * c + (s < 0)]: ds.add_result((fld, B * 1e-3), (S["src"], i), *row),
                                   np.arange(0, top + 1e-12, 2 * K["step"]) if top else (), min(S["rest"], 0.3))
                        if np.isfinite(x):
                            break
                    got[s].append(x)
                    if np.isfinite(x):
                        last[s].append(x)
            ic, sd = {}, {}
            for s, v in got.items():
                v = np.array(v)[np.isfinite(v)]
                ic[s], sd[s] = float(np.median(v)) if 2 * len(v) > n else np.nan, float(np.std(v, ddof=1)) if len(v) > 1 else np.nan
            sets[0].add_result((fld, B * 1e-3), *zip(pars, (ic[1], ic[-1], sd[1], sd[-1])))
            wide += 1
            t1 = t1 or monotonic()                                   # 第一個磁場還要先找大概在哪裡，比較久：不算進去
            left = ((monotonic() - t1) / k if k else _scan_seconds()) * (len(Bs) - k - 1) / 60
            pm_ = lambda s: f"{ic[s] * uA:.1f}" + (f" ± {sd[s] * uA:.1f}" if np.isfinite(sd[s]) else "")      # noqa: E731
            print(f"  {B:+.2f} mT　I_c+ {pm_(+1)}、|I_c-| {pm_(-1)} uA，差 {(ic[1] - ic[-1]) * uA:+.1f} uA　（還要約 {left:.0f} 分鐘）")
    finally:
        _ramp(0.0)
        for x in open_:
            x.__exit__(None, None, None)
    judge()
    _use_map()
    _say_map()


def side(name):
    """正（"+"）或負（"-"）的磁場：走過去、定方波的電流，不量。→ True = 可以量方波。"""
    _need(True)
    r = NOW["plus" if name == "+" else "minus"]
    if r is None:
        print(f"{'正' if name == '+' else '負'}的磁場" + ("：還沒決定，先跑 DO = 8" if NOW["auto"]["+-".index(name)] else "沒有填，不做"))
        return False
    if np.ndim(r):
        return find(r)
    return at(r)


def run(which="+-"):
    """一鍵量完：正、負磁場各做 找 → 方波 → IV。which="+" 或 "-" = 只量一邊。按 ■ 中斷電流會回 0，已經量到的有存。"""
    _need(True)
    done = []
    try:
        for name, r in (("+", NOW["plus"]), ("-", NOW["minus"])):
            if r is None or name not in which:
                continue
            print(f"\n━━━ {NOW['T']:g} K，{'正' if name == '+' else '負'}的磁場 ━━━")
            ok = find(r) if np.ndim(r) else at(r)
            sq = square() if ok else None
            if sq:
                iv = None
                for _ in range(NOW["ivs"]):
                    iv = iv_loop()
                done.append((sq, iv))
    except KeyboardInterrupt:
        print("\n手動停止：已經量到的有存下來")
    finally:
        _ramp(0.0)
    if done:
        print(f"\n━━━ {NOW['T']:g} K 量完 ━━━")
        for sq, iv in done:
            print((_line(iv) if iv else f"{sq['T']:g} K，{sq['B']:g} mT") + f"；方波 ±{_A(sq['I'])}，{_side(sq['on'])} 有電阻，{sq['good']} / {sq['n']} 段切對（run {sq['run']}）")
    return None


# ---------------------------------------------------------------------------
# 做到哪了、下一步要跑什麼（不動儀器）
# ---------------------------------------------------------------------------
STEPS = {"+": 1, "-": 2, "square": 3, "iv": 4, "flip": 5, "draw": 6, "scan": 8, "all": 9}      # 一格版 notebook 的 DO


def done():
    """這個接點、這個溫度量過的 → {("+"／"-", "square"／"iv"): [[run…], …]}；看資料庫，重開 notebook 也知道。"""
    out = {(s, k): [] for s in "+-" for k in ("square", "iv")}
    names = {r: n for r, _k, n in _runs()}
    rows = [([r], "square", n) for r, k, n in _runs() if k == "IV_switch"] + [(runs, "iv", names[runs[0]]) for runs in _loops()]
    for runs, kind, name in rows:
        T, B, contacts = _where(name)
        if contacts == S["contacts"] and abs(T - NOW["T"]) < 1e-6 and B:
            out["+" if B > 0 else "-", kind].append(runs)
    return out


def _step_minutes(key):
    """一步大約幾分鐘（磁場走的時間另外算）。"""
    rd = S["read"]
    wash = 2 * (S["rest"] + 5 * rd + 41 * (S["iv_wait"] + rd) + 0.3) if S["I_wash"] else 0.0
    one = 0.3 + max(S["wait"] / 3, 0.05) + 4 * rd + 0.3
    weak = (NOW["map"] or {}).get("weak") or NOW.get("fresh")
    turn = 2 * (min(S["rest"], 0.3) + 3 * rd + S["wait"] + _dwell()[0] * rd + 0.6)      # 差很小的切一輪
    if key == "square" and weak:
        sec = NOW["cycles"] * turn
    elif key == "iv" and weak:
        sec = 4 * 85 * (S["iv_wait"] + rd)
    elif key == "square":
        sec = NOW["cycles"] * sum(S["rest"] + 5 * rd + S["wait"] + max(NOW["hold"], n * rd) + 0.3 for n in NOW["n"]) + wash
    elif key == "iv":
        sec = 2 * wash + 4 * 170 * (S["iv_wait"] + rd)
    else:
        r = NOW["plus" if key == "+" else "minus"]
        if (NOW["map"] or {}).get("weak"):                           # 細的找法：緊接著掃 10 對，再切幾輪跟到位
            return ((0 if K else 2 * (S["rest"] + 75 * (S["iv_wait"] + rd)) + 2 * wash) + 2 * wash + 20 * (S["rest"] + 5 * rd + 26 * (S["iv_wait"] + rd)) + 5 * turn + S["b_wait"]) / 60
        n = len(_grid(r)) if np.ndim(r) else 0
        sec = (0 if K else 2 * (S["rest"] + 75 * (S["iv_wait"] + rd)) + 2 * wash) + n * (wash + 28 * one + 3) + 4 * wash + 4 * (18 if n else 60) * one + 16 * (S["rest"] + one) + S["b_wait"]
    return sec / 60


def guide():
    """印出這個溫度做到哪、下一步 DO 要改成多少。"""
    _need(True)
    got, here, q = done(), None if NOW["B"] is None else "+" if NOW["B"] > 0 else "-", NOW["map"]
    want = [s for s in "+-" if NOW["plus" if s == "+" else "minus"] is not None]
    text = lambda g: "✓ run " + (f"{g[-1][0]}" if len(g[-1]) == 1 else f"{g[-1][0]}–{g[-1][-1]}") if g else "□ 還沒"      # noqa: E731
    print(f"\n━━━ 做到哪了：{NOW['T']:g} K ━━━")
    if any(NOW["auto"]) and not S["simulate"]:
        ready = bool(q) and not q["pair"]
        print("去哪個磁場　" + (f"✓ run {q['runs'][1]}（正、負輪流量的）" if ready else "□ 還沒" + (f"（run {'、'.join(str(r) for r in sorted(set(q['runs'].values())))} 是 +I、-I 分開掃的 2D，只能參考）" if q and q["runs"] else "")))
        if not want:
            lo, hi, step = NOW["scan"]
            if ready:
                print("→ 下一步：" + {"none": "這一段磁場看不出正、負差。換一個溫度（改 T_K；通常越冷差越多），或 SCAN 換一段", "range": "SCAN 掃寬一點", "same": "先檢查電流零點、接線", "short": "I_MAX 大一點（樣品能承受的話），或 SCAN 換一段"}[q["why"]] + "，再跑 DO = 8")
            else:
                print(f"→ 下一步：DO = 8　沿著磁場 {lo:g} ~ {hi:g} mT 掃，每個磁場 +I、-I 輪流各掃 {NOW['scan_n']} 次（{int(round((hi - lo) / step)) + 1} 個磁場，約 {(int(round((hi - lo) / step)) + 1) * _scan_seconds() / 60:.0f} 分鐘），決定去哪兩個磁場量")
            print("　 這個溫度還是想量：PLUS、MINUS 各填一個圖上差比較多的磁場，例如 0.8、-0.8，再跑 DO = (1, 3, 4)，會用細的找法" if ready and q.get("why") == "none" else "　 不掃也可以：PLUS、MINUS 自己填一段，例如 (0.2, 1.4)、(-1.4, -0.2)")
            return
    for s in want:
        print(f"{'正' if s == '+' else '負'}的磁場　方波 {text(got[s, 'square'])}　IV {text(got[s, 'iv'])}")
    if NOW.get("fail") in want and not got[NOW["fail"], "square"]:
        s, other = NOW["fail"], {"+": "-", "-": "+"}[NOW["fail"]]
        print(f"→ 下一步：{'正' if s == '+' else '負'}的磁場剛才沒有定成（原因看上面的 ✗）。{'PLUS' if s == '+' else 'MINUS'} 換一段、或 I_WASH 大一點（樣品能承受的話），再跑 DO = {STEPS[s]}"
              + (f"；也可以先做另一邊：DO = {STEPS[other]}" if other in want and not got[other, "square"] else ""))
        return
    for s in want:
        word, set_ = ("正" if s == "+" else "負") + "的磁場", STEPS[s]
        if got[s, "square"] and got[s, "iv"]:
            continue
        if here == s and NOW["I"] and not got[s, "square"]:
            print(f"→ 下一步：DO = {STEPS['square']}　量方波（{NOW['B']:g} mT，±{_A(NOW['I'])}，約 {max(_step_minutes('square'), 1):.0f} 分鐘）")
        elif here == s and NOW["I"]:
            print(f"→ 下一步：DO = {STEPS['iv']}　量 IV（{NOW['B']:g} mT，約 {max(_step_minutes('iv'), 1):.0f} 分鐘）")
        else:
            rest = [STEPS[k] for k in ("square", "iv") if not got[s, k]]
            print(f"→ 下一步：DO = {set_}　走到{word}、定方波的電流（約 {_step_minutes(s):.0f} 分鐘，磁場走的時間另外算），再來 DO = {'、'.join(str(x) for x in rest)}"
                  f"\n　 想一次做完：DO = ({', '.join(str(x) for x in [set_] + rest)})")
        return
    if len(want) == 2:
        seen = {s: _read_square(got[s, "square"][-1][0]) for s in want}
        on, leak = {s: x["on"] for s, x in seen.items()}, max(abs(x["R0"] / x["R"]) for x in seen.values())
        poor = min(x["good"] / x["n"] for x in seen.values()) < 0.75
        odd = bool(q and q["at"] and not q["sure"])                      # 2D 翻過來疊不起來的：不能說是時間反轉那一種對稱
        print("✓ 正、負磁場都量完了，有電阻比較多的那一邊對調：" + (("方向是真的（一輪一輪看都偏同一邊），可是切錯的段不少，不能寫「單向導通」" if all(_luck(x["only"]) < 0.01 for x in seen.values()) else "可是切錯的段太多，還不能說有方向") + "。樣品溫度穩一點再量一次，或冷一點的溫度" if poor else "方向跟著磁場變。⚠ " + _leak(leak) if leak > 0.1 else "有單向導通，方向跟著磁場變。差很小，I_c 每次的跳動就有這麼大：DO = 1 之後 DO = 5 重複掃，確認差不是碰巧" if q and q.get("weak") else "有單向導通，方向跟著磁場變。2D 正、負翻過來疊不起來，是不是對稱的 JDE 還不能說（見上面「要確認」）" if odd else "符合 JDE") if on["+"] == -on["-"] else "⚠ 正、負磁場都量完了，可是有電阻的是同一邊：不像跟著磁場的二極體，先檢查接線、零點")
    else:
        print("✓ 這一邊量完了。另一邊的磁場也要量：有電阻的那一邊要對調，才能說是 JDE")
    print(f"→ 下一步：換溫度（設好、等穩定，改 T_K，從 DO = 0 開始）；要確定每次的跳動多大：DO = {STEPS[want[0]]} 之後 DO = {STEPS['flip']}；只畫圖：DO = {STEPS['draw']}"
          "\n　 在 LowTempAnalysis：方波那一筆開「±I 輪流切換」，四筆 IV 一起選開「超導二極體的 IV」，好幾個溫度也可以一起選")


# ---------------------------------------------------------------------------
# 只讀資料庫：畫圖、總表（不動儀器）
# ---------------------------------------------------------------------------
def _load(run):
    """一筆 run → (名字, {參數: 數字})；補上另外記的電流、電壓的名字 I、V。"""
    ds = load_by_id(run)
    data = ds.get_parameter_data()
    out = {n: np.ravel(np.asarray(v, float)) for block in data.values() for n, v in block.items()}
    amps = next((n for n in out if "curr" in n.lower() and not n.endswith("_AC")), None)
    volt = next((n for n in out if "volt" in n.lower() and "lockin" not in n.lower()), None)
    if amps is None or volt is None:
        raise RuntimeError(f"run {run} 沒有同時記電流和電壓")
    return ds, dict(out, I=out[amps], V=out[volt])


def _where(name):
    """名字裡的溫度、磁場、接點。"""
    T, B = re.search(r"T_([\d.]+)K", name), re.search(r"B[xyz]_(-?[\d.]+)mT", name)
    return float(T.group(1)) if T else np.nan, float(B.group(1)) if B else np.nan, re.sub(r"^(IV_switch|IV)_|, T_.*$", "", name)


def _read_square(run):
    """一筆方波 → 電流、電壓、時間、切成幾段、哪一邊有電阻、幾段切對。"""
    ds, d = _load(run)
    I, V = d["I"], d["V"]
    clock = "elapsed_time" in d                                       # 舊的沒有記時間：平均分
    t = d["elapsed_time"] if clock else np.arange(len(I)) * (ds.completed_timestamp_raw - ds.run_timestamp_raw) / max(len(I), 1)
    seg = np.split(np.arange(len(I)), np.flatnonzero(np.abs(np.diff(I)) > 0.02 * np.nanmax(np.abs(I))) + 1)
    T, B, contacts = _where(ds.sample_name)
    R = np.abs(V / I)
    size = {s: float(np.nanmedian(R[I * s > 0])) for s in (+1, -1)}
    lo, hi = (float(x) for x in np.nanpercentile(R, [2, 98]))
    lo, hi = (lo, hi) if lo < 0.5 * hi or min(size.values()) < 0.8 * max(size.values()) else (0.0, hi)      # 從頭到尾兩邊都有電阻：不能拿雜訊去分
    hot = R > 0.5 * (lo + hi)                                        # 有電阻、沒電阻的中間：沒電阻的不是 0（靠近 T_c）也分得開
    part = [float(np.mean(hot[s])) for s in seg]
    side = [int(np.sign(I[s[0]])) for s in seg]
    share = {s: float(np.mean([p for p, x in zip(part, side) if x == s])) for s in (+1, -1)}
    on = +1 if (share[1], size[1]) > (share[-1], size[-1]) else -1
    good = [p == (1.0 if x == on else 0.0) for p, x in zip(part, side)]
    pair = [(a if x > 0 else b, b if x > 0 else a) for a, b, x in zip(part[::2], part[1::2], side[::2])]      # 每一輪：(+I, -I) 有電阻的比例
    only = {+1: sum(p > 0.8 and m < 0.2 for p, m in pair), -1: sum(m > 0.8 and p < 0.2 for p, m in pair)}
    first = next((k for k, ok in enumerate(good) if not ok), len(good))
    off = np.sign(I) == -on
    return dict(run=run, T=T, B=B, contacts=contacts, x=(t, I, V, seg, clock), I=float(np.nanmax(np.abs(I))), least=float(np.min([abs(I[s[0]]) for s in seg])), on=on, good=sum(good), n=len(good), ok=good, side=side, first=first, only=only, rounds=len(pair),
                R=float(np.median(R[hot])), R0=float(np.median((V / I)[off])))


def _luck(only):
    """「只有 +I 有電阻」「只有 -I 有電阻」各幾輪 → 正、負其實沒有差、碰巧偏成這樣（或更偏）的機會。"""
    a, n = max(only.values()), sum(only.values())
    return min(1.0, 2 * sum(comb(n, k) for k in range(a, n + 1)) / 2 ** n) if n else 1.0


def draw_square(run=None, save="", title=""):
    """方波圖：電流（左軸）、電壓（右軸）畫在同一張。run = None：最後一筆。"""
    q = _read_square(run or _last("IV_switch"))
    t, I, V, seg, clock = q["x"]
    many = len(seg) > 16                                             # 切很多輪：上面放前面幾輪看得清楚，下面每一段一個點
    fig, axes = plt.subplots(2 if many else 1, 1, figsize=(4.6, 5.4) if many else (4.0, 3.2), squeeze=False, gridspec_kw={"height_ratios": [1.5, 1.0]} if many else None)
    a = axes[0, 0]
    show = seg[:12] if many else seg
    last = show[-1][-1]
    b = a.twinx()
    (i1, iu), (v1, vu) = _unit(I, "A"), _unit(V, "V")
    for ax, y, c, z in ((a, I * i1, MINUS, 2), (b, V * v1, PLUS, 3)):
        for k, s in enumerate(show):
            ax.plot(t[s], y[s], color=c, lw=2.6, solid_capstyle="butt", zorder=z + 1)
            if k:
                mid = 0.5 * (t[s[0]] + t[show[k - 1][-1]])
                ax.plot([mid, mid], [y[show[k - 1][-1]], y[s[0]]], color=c, lw=0.7, alpha=0.8, zorder=z)
    a.set_ylim(*(np.array([-1.35, 1.35]) * np.nanmax(np.abs(I)) * i1))
    b.set_ylim(*(np.array([-1.95, 1.95]) * np.nanmax(np.abs(V)) * v1))      # 兩邊的 0 對齊
    a.set_xlim(t[0] - 0.01 * (t[last] - t[0]), t[last] + 0.01 * (t[last] - t[0]))
    a.set_xlabel("Time (s)")
    a.set_ylabel(f"$I$ ({iu})", color=MINUS)
    b.set_ylabel(f"$V$ ({vu})", color=PLUS)
    for ax in (a, b):
        ax.tick_params(direction="in")
        ax.yaxis.set_major_locator(plt.MaxNLocator(4, symmetric=True))
    if many:
        low, mid, r = axes[1, 0], [0.5 * (t[s[0]] + t[s[-1]]) for s in seg], [float(np.median(np.abs(V[s] / I[s]))) for s in seg]
        for s, c, mk, lab in ((+1, PLUS, "o", "+$I$"), (-1, MINUS, "s", "$-I$")):
            low.plot([x for x, k in zip(mid, q["side"]) if k == s], [y for y, k in zip(r, q["side"]) if k == s], mk, ms=3.5, color=c, label=lab)
        low.set_ylim(-0.08 * max(r), 1.35 * max(r))
        low.set_xlabel("Time (s)")
        low.set_ylabel(r"$|V/I|$ ($\Omega$)")
        low.tick_params(direction="in")
        low.legend(frameon=False, fontsize=8, ncol=2, loc="upper right")
    a.set_title(title or f"$T$ = {q['T']:g} K, $B$ = {q['B']:g} mT" + ("  (SIMULATED)" if S.get("simulate") else ""), fontsize=10)
    fig.tight_layout()
    _keep(fig, save, "square", q["run"])
    up, down = (1e3 * float(np.median(V[I * side > 0])) for side in (+1, -1))
    amp = _A(q["I"]) if q["I"] - q["least"] < 1e-3 * q["I"] else f"{_A(q['least'])} ~ {_A(q['I'])}（跟著 I_c 調）"
    leak, only = _leak(abs(q["R0"] / q["R"])), q["only"]
    print(f"run {q['run']}：{q['T']:g} K，{q['B']:g} mT，±{amp}，{q['n']} 段。+I 的時候 V = {up:.3g} mV、-I 的時候 {down:.3g} mV。時間是{'量的時候記的' if clock else '用開始、結束的時刻平均分的'}"
          f"\n{_side(q['on'])} 有電阻，約 {q['R']:.3g} ohm；另一邊約 {q['R0']:.2g} ohm\n{q['n']} 段裡有 {q['good']} 段切對")
    if q["good"] < q["n"]:
        print(f"一輪一輪看：只有 +I 有電阻 {only[1]} 輪、只有 -I 有電阻 {only[-1]} 輪、其他（兩邊一樣或中途才跳）{q['rounds'] - only[1] - only[-1]} 輪。" + (f"正、負沒有差的話前兩個會差不多，碰巧這麼偏的機會 {100 * _luck(only):.2g} %" + ("：方向是真的，切錯是因為 I_c 在飄、差又小" if _luck(only) < 0.01 else "：還不能說有方向") if sum(only.values()) else "")
              + (f"\n⚠ 前面 {q['first']} 段都對，後來兩邊{'都有電阻' if abs(q['R0']) > 0.5 * q['R'] else '常常一樣'}：I_c 飄掉了（溫度或磁通），電流沒有跟上。先看樣品溫度穩不穩，再量一次" if q["first"] >= 3 and q["good"] < 0.75 * q["n"] else ""))
    if leak:
        print("⚠ " + (leak if abs(q["R0"]) < 0.5 * q["R"] else "另一邊大部分的時候也有電阻：這一筆不算單向導通"))
    return q


def draw_iv(runs=None, save="", title=""):
    """IV 圖：負的不翻，紅 = 0 → +I，藍 = 0 → -I，灰 = 往回走。runs = None：最後一組。"""
    if runs is None:
        groups = _loops()
        if not groups:
            raise RuntimeError("這個資料庫裡沒有這種 IV（0 → +I → 0、0 → -I → 0 四筆）")
        runs = groups[-1]
    g = _read_loop(runs)
    fig, ax = plt.subplots(figsize=(4.4, 3.4))
    everything = np.concatenate([v for _i, v in g["data"].values()])
    (i1, iu), (v1, vu) = _unit(np.concatenate([i for i, _v_ in g["data"].values()]), "A"), _unit(everything, "V")
    top = float(np.abs(everything).max()) * v1
    for s in (+1, -1):
        for way, c, w in (("back", BACK, 1.2), ("out", PLUS if s > 0 else MINUS, 2.0)):
            i, v = g["data"][s, way]
            ax.plot(i * i1, v * v1, color=c, lw=w, zorder=3 if way == "out" else 2)
        for x, c, word, up in ((g["Ic"][s], PLUS if s > 0 else MINUS, "c", 0.30), (g["Ir"][s], "0.35", "r", 0.62)):
            if np.isfinite(x):
                ax.annotate(rf"$I_{{{word}{'+' if s > 0 else '-'}}}$", (s * x * i1, s * up * top), xytext=(-6 * s, 0), textcoords="offset points", ha="right" if s > 0 else "left", va="center", color=c, fontsize=11)
    ax.axhline(0, color="0.8", lw=0.6, zorder=0)
    ax.set_ylim(-1.15 * top, 1.15 * top)
    ax.margins(x=0.01)
    ax.tick_params(direction="in", top=True, right=True)
    ax.set_xlabel(f"$I$ ({iu})")
    ax.set_ylabel(f"$V$ ({vu})")
    ax.text(0.97, 0.06, title or f"$B$ = {g['B']:g} mT, {g['T']:g} K" + ("  (SIMULATED)" if S.get("simulate") else ""), transform=ax.transAxes, ha="right", fontsize=9)
    fig.tight_layout()
    _keep(fig, save, "iv", runs[0])
    print(_line(g))
    return g


def table(save="", contacts=None):
    """總表：這個資料庫裡量過的每一組 IV，一列一個溫度、磁場；畫 I_c±、I_r±、效率對溫度。contacts：只看這個接點；None = 全部。"""
    got = [_read_loop(r) for r in _loops()]
    got = [g for g in got if not contacts or g["contacts"] == contacts]
    if not got:
        print("還沒有量過（或接點不一樣）")
        return
    last, side = {(g["T"], g["B"]): g for g in got}, {(g["T"], g["B"] > 0): g for g in got}      # 同樣的溫度、磁場量了好幾次：用最後一次；圖上每個溫度、每一邊的磁場一點
    got = [last[k] for k in sorted(last)]
    print(f"{'T (K)':>7}{'B (mT)':>8}{'I_c+':>10}{'|I_c-|':>10}{'I_r+':>10}{'|I_r-|':>10}{'差':>9}{'效率':>8}　run")
    for g in got:
        c, r = g["Ic"], g["Ir"]
        print(f"{g['T']:>7g}{g['B']:>8g}" + "".join(f"{x * uA:>10.4g}" for x in (c[1], c[-1], r[1], r[-1])) + f"{(c[1] - c[-1]) * uA:>+10.3g}{100 * g['eta']:>+8.1f}%　{g['runs'][0]}–{g['runs'][-1]}")
    print("電流單位 uA；差 = I_c+ − |I_c-|；效率 = 差 ÷ 和")
    if len({g["T"] for g in got}) < 2:
        return
    fig, axes = plt.subplots(2, 2, figsize=(7.4, 5), sharex=True, sharey="row", squeeze=False, gridspec_kw={"hspace": 0.08})
    for col, pos in enumerate((True, False)):
        one = [side[k] for k in sorted(side) if k[1] == pos]
        a, b = axes[0][col], axes[1][col]
        for s, c, mk in ((+1, PLUS, "o"), (-1, MINUS, "s")):
            a.plot([g["T"] for g in one], [g["Ic"][s] * uA for g in one], mk + "-", color=c, label=r"$I_{c+}$" if s > 0 else r"$|I_{c-}|$")
            a.plot([g["T"] for g in one], [g["Ir"][s] * uA for g in one], mk + "--", color=BACK, mfc="none", lw=1, label=r"$I_{r+}$" if s > 0 else r"$|I_{r-}|$")
        b.plot([g["T"] for g in one], [100 * g["eta"] for g in one], "D-", color="#1f2937")
        b.axhline(0, color="0.7", lw=0.7)
        a.set_title("$B$ > 0" if pos else "$B$ < 0", fontsize=10)
        b.set_xlabel("$T$ (K)")
    axes[0][0].set_ylabel(r"$I$ ($\mu$A)")
    axes[1][0].set_ylabel(r"$\eta$ (%)")
    axes[0][0].legend(frameon=False, fontsize=8)
    _keep(fig, save, "table", got[-1]["runs"][-1])


def _keep(fig, save, kind, run):
    if save:
        fig.savefig(save, dpi=300, bbox_inches="tight")
        print(f"存好了：{os.path.abspath(save)}")
        plt.show()
    else:
        _show(fig, kind, run)


def _unit(y, unit):
    top = float(np.nanmax(np.abs(y)))
    return (1e3, "m" + unit) if top >= 1e-3 else (1e6, rf"$\mu${unit}") if top >= 1e-6 else (1e9, "n" + unit)


def _runs():
    """資料庫裡每一筆 (run, 種類, 名字)。"""
    conn = connect(os.path.expanduser(qc.config["core"]["db_location"]))
    got = conn.execute("SELECT r.run_id, e.name, e.sample_name FROM runs r JOIN experiments e ON r.exp_id = e.exp_id ORDER BY r.run_id").fetchall()
    conn.close()
    return [tuple(r) for r in got]


def _last(kind):
    got = [r for r, k, _n in _runs() if k == kind]
    if not got:
        raise RuntimeError(f"這個資料庫裡沒有 {kind}")
    return got[-1]


def _loops():
    """一組一組的 IV：連續四筆 0 → +I、+I → 0、0 → -I、-I → 0，名字前面都一樣。"""
    rows, out = [r for r in _runs() if r[1] == "IV"], []
    ends = [", I_0_I+", ", I_I+_0", ", I_0_I-", ", I_I-_0"]
    for k in range(len(rows) - 3):
        four = rows[k:k + 4]
        heads = {n[:-len(e)] for (_r, _k, n), e in zip(four, ends) if n.endswith(e)}
        if len(heads) == 1 and all(n.endswith(e) for (_r, _k, n), e in zip(four, ends)):
            out.append([r for r, _k, _n in four])
    return out


def _read_loop(runs):
    """四筆 → I_c±、I_r±、效率。扣掉電壓零點、一開始就有的小斜率（串聯的電阻）再看門檻。"""
    data = {}
    for r, key in zip(runs, ((+1, "out"), (+1, "back"), (-1, "out"), (-1, "back"))):
        ds, d = _load(r)
        data[key] = [d["I"], d["V"]]
    T, B, contacts = _where(ds.sample_name)
    Ic, Ir, flat = {}, {}, {}
    for s in (+1, -1):
        i, v = data[s, "out"]
        small, low = np.abs(i) <= 0.05 * np.abs(i).max(), (np.abs(i) > 0.05 * np.abs(i).max()) & (np.abs(i) < 0.25 * np.abs(i).max())
        v0, noise = float(np.median(v[small])), float(np.std(np.diff(v[low]))) if low.sum() > 3 else 0.0
        for way in ("out", "back"):
            data[s, way][1] = data[s, way][1] - v0
        slope = float(np.median(data[s, "out"][1][low] / i[low])) if low.any() else 0.0
        flat[s] = (data[s, "out"][1] - slope * i, data[s, "back"][1] - slope * data[s, "back"][0], noise)
    th = max(_level(data[s, "out"][0], flat[s][0], flat[s][2]) for s in flat)
    for s in (+1, -1):
        Ic[s] = _first_jump(data[s, "out"][0], flat[s][0], th)
        up = np.abs(flat[s][1]) > th
        k = np.flatnonzero(up & np.r_[True, up[:-1]])
        Ir[s] = abs(data[s, "back"][0][k[-1]]) if len(k) else np.nan
    return dict(runs=list(runs), T=T, B=B, contacts=contacts, data=data, Ic=Ic, Ir=Ir, eta=(Ic[1] - Ic[-1]) / (Ic[1] + Ic[-1]))


def _line(g):
    c, r = g["Ic"], g["Ir"]
    return f"{g['T']:g} K，{g['B']:g} mT：I_c+ = {_A(c[1])}，|I_c-| = {_A(c[-1])}，差 {(c[1] - c[-1]) * uA:+.3g} uA，效率 {100 * g['eta']:+.1f} %；往回走 I_r+ = {_A(r[1])}，|I_r-| = {_A(r[-1])}"


def draw(run=None, save="", title=""):
    """只畫圖：run = 方波那一筆、四筆 IV 裡的任何一筆；None = 最後一筆方波和最後一組 IV。"""
    kinds, loops = {r: k for r, k, _n in _runs()}, _loops()
    if run is None:
        squares = [r for r, k in kinds.items() if k == "IV_switch"]
        if squares:
            draw_square(squares[-1], save, title)
        if loops:
            stem, dot, ext = save.rpartition(".")
            draw_iv(loops[-1], f"{stem}_iv{dot}{ext}" if save else "", title)
        if not squares and not loops:
            print("這個資料庫裡還沒有方波，也沒有這種 IV")
        return
    four = next((g for g in loops if run in g), None)
    if kinds.get(run) == "IV_switch":
        draw_square(run, save, title)
    elif four:
        draw_iv(four, save, title)
    else:
        print(f"run {run} 不是方波，也不是 0 → ±I → 0 那四筆 IV")


# ---------------------------------------------------------------------------
# 一格版：DO 是多少就做什麼，做完說下一步
# ---------------------------------------------------------------------------
NAMES = ("CONTACTS I_MAX I_WASH B_FROM B_TOP SRC VOLT FIELD DB T_K PLUS MINUS STEP I_b N_PLUS N_MINUS CYCLES HOLD IVS REPEAT RUN SAVE TITLE "
         "SCAN SCAN_N SCAN_TOP SCAN_WASH SIMULATE SET_FIELD WAIT REST IV_WAIT B_WAIT V_TH USE_LOCKIN LOCKIN I_AC").split()


def main(do, v, world):
    """do：0 ~ 9（或好幾個）；v：最上面填的；world：notebook 裡的變數（用名稱找儀器）。中斷、出錯電流都會回 0。"""
    def real(name):
        first, *rest = str(name).split(".")
        if first not in world:
            raise RuntimeError(f"這個 notebook 裡還沒有 {first}：先跑你平常的初始化（資料庫、儀器），再跑這一格")
        thing = world[first]
        for part in rest:
            thing = getattr(thing, part)
        return thing
    todo = list(do) if isinstance(do, (tuple, list)) else [do]
    if any(x not in range(10) for x in todo) or not todo:
        raise ValueError("DO 只有 0 ~ 9；一次做好幾個寫成 (1, 3, 4)")
    for x in [x for x in todo if x in (6, 7)]:
        draw(v["RUN"], v["SAVE"], v["TITLE"]) if x == 6 else table(v["SAVE"], v["CONTACTS"])
    todo = [x for x in todo if x not in (6, 7)]
    if not todo:
        return
    gear = {} if v["SIMULATE"] else dict(src=real(v["SRC"]), volt=real(v["VOLT"]), field=real(v["FIELD"]), lockin=real(v["LOCKIN"]) if v["USE_LOCKIN"] else None)
    auto = tuple(isinstance(v[k], str) for k in ("PLUS", "MINUS"))
    if any(v[k].strip().lower() not in ("auto", "2d") for k, a in zip(("PLUS", "MINUS"), auto) if a):
        raise ValueError('PLUS、MINUS 寫數字、一段 (0.5, 2.5)、None，或 "auto"（看 DO = 8 掃出來的決定）')
    use(dict(gear, contacts=v["CONTACTS"], I_max=v["I_MAX"], I_wash=v["I_WASH"], B_from=v["B_FROM"], B_max=v["B_TOP"], database=v["DB"], wait=v["WAIT"], rest=v["REST"], iv_wait=v["IV_WAIT"],
             b_wait=v["B_WAIT"], set_field=v["SET_FIELD"], simulate=v["SIMULATE"], I_ac=v["I_AC"] if v["USE_LOCKIN"] else None),
        dict(T=v["T_K"], plus=None if auto[0] else v["PLUS"], minus=None if auto[1] else v["MINUS"], auto=auto, step=v["STEP"], I_b=v["I_b"], V_th=v["V_TH"], n_plus=v["N_PLUS"], n_minus=v["N_MINUS"], cycles=v["CYCLES"], hold=v["HOLD"], ivs=v["IVS"]))
    NOW.update(scan=tuple(v["SCAN"]), scan_n=max(int(v["SCAN_N"]), 1), scan_top=v["SCAN_TOP"], scan_wash=bool(v["SCAN_WASH"]))
    look = 0 in todo or NOW["map"] is None                           # 跑 DO = 0、或這個溫度第一次：把 2D 看到什麼寫出來
    if any(auto):
        _use_map()
        if look and 0 not in todo and not S["simulate"]:
            _say_map()
    elif NOW["map"] is None and not S["simulate"]:                   # 磁場自己填的：還是先讀 2D，粗略看的 I_c 才有得對
        judge()
    skip = False                                                     # 這一邊的電流沒有定成：後面的方波、IV 不做，換邊再開始
    try:
        for x in todo:
            if x == 0:
                check()
                if not S["simulate"]:
                    if not any(auto):                                # 磁場自己填的：有 2D 也看一下，對一對
                        judge()
                    if any(auto) or len(NOW["map"]["runs"]) == 2:
                        _say_map()
            elif x in (1, 2):
                print(f"\n━━━ {NOW['T']:g} K，{'正' if x == 1 else '負'}的磁場 ━━━")
                NOW["fail"] = None
                skip = not side("+" if x == 1 else "-")
                NOW["fail"] = ("+" if x == 1 else "-") if skip and NOW["plus" if x == 1 else "minus"] is not None else None      # 2D 還沒有給出磁場的不算
            elif x == 8:
                print(f"\n━━━ {NOW['T']:g} K，沿著磁場掃，正、負輪流 ━━━")
                scan_field()
            elif x == 9:
                if any(auto) and NOW["map"] is not None and NOW["map"]["pair"] and not S["simulate"]:      # 還沒有正負輪流量的：先掃
                    scan_field()
                run()
            elif not skip:
                {3: square, 4: iv_loop, 5: lambda: iv_flip(v["REPEAT"])}[x]()
    except KeyboardInterrupt:
        print("\n手動停止：電流回 0，已經量到的有存下來")
    finally:
        if todo != [0]:
            _ramp(0.0)
    guide()


# ---------------------------------------------------------------------------
# 模擬（simulate=True）
# ---------------------------------------------------------------------------
def _simulated(top):
    """模擬的接面：有遲滯、有一點串聯電阻；磁場換邊，正負的 Ic 就對調；越熱 Ic 越小。"""
    rng, st = np.random.default_rng(), {"I": 0.0, "hot": False, "B": 0.0}

    def set_i(i):
        x, T = st["B"] / 1.0e-3, NOW["T"] or 2.0
        ic = 0.8 * top * max(1 - (T / 6.0) ** 2, 0.02) * (1 - 0.05 * np.sign(i) * x * np.exp(0.5 - x * x / 2)) + rng.normal(0, 0.002 * top)
        st.update(I=i, hot=abs(i) > ic or (st["hot"] and abs(i) > 0.55 * ic))
    make = lambda name, unit, get, **k: Parameter(name, unit=unit, get_cmd=get, **k)      # noqa: E731
    return (make("appl_current", "A", lambda: st["I"], set_cmd=set_i), make("meas_voltage_K2", "V", lambda: (6.0 * st["hot"] + 0.03) * st["I"] + rng.normal(0, 1e-6 * top / 5e-4) + 5e-6),
            make("y_field", "T", lambda: st["B"], set_cmd=lambda b: st.update(B=b)))
