"""超導二極體（JDE）的方波量測：找電流 → 方波（±I 輪流切換）→ IV（往外掃、往回走），正、負磁場各一次。

放在 notebook 旁邊，平常不用打開；notebook 只要寫樣品、溫度，然後 jde.run()。正本在 LowTempAnalysis 的 lta/measure/notebook/（「方波…」小視窗存 notebook 時一起存出來）。
做法（每一條都是為了不要被騙）：
  · 每個磁場都從 B_from 走過去、讀回來對過才加電流；先掃到 ±I_wash 一次，把卡住的磁通洗掉。先量哪一邊就先洗哪一邊，+I、-I 的經過剛好鏡像。
  · 方波的電流不是從 IV 猜的：直接用方波由小到大試，只有一邊每次都有電阻的才算。先切 +I、先切 -I 都要是同一邊，不然只是先後順序造成的，不是二極體。
  · IV 在方波之後才掃（掃 IV 會改變樣品的狀態）。
電流不會超過 I_max、I_wash 裡大的那個；量完、中斷、出錯，電流都會回到 0，磁場停在原地。
"""
from __future__ import annotations

import os
import re
from time import monotonic, sleep

import matplotlib.pyplot as plt
import numpy as np
import qcodes as qc
from qcodes.dataset import Measurement, connect, initialise_or_create_database_at, load_by_id, load_or_create_experiment
from qcodes.parameters import ManualParameter, Parameter

VERSION = "V9"
PLUS, MINUS, BACK = "#b2182b", "#2166ac", "#7f7f7f"                   # 紅 = +I（電壓）、藍 = -I（電流）、灰 = 往回走：論文最常用的紅藍（ColorBrewer RdBu），和分析軟體同一套
uA = 1e6
NEAR_B = 0.15                                                        # 讀到的磁場差多少以內才加電流 (mT)

S = {}                                                               # 樣品、儀器（sample）
NOW = {"T": None, "B": None, "I": None, "plus": None, "minus": None, "step": None, "n": (50, 50), "cycles": 20, "hold": 8.0, "ivs": 1, "I_b": None, "V_th": None}      # 這次（this）、現在的磁場和定好的電流
K = {}                                                               # 這個溫度找出來的：從多少開始試、一格多少、門檻（scout）


# ---------------------------------------------------------------------------
# 設定
# ---------------------------------------------------------------------------
def sample(src=None, volt=None, field=None, contacts="", I_max=None, I_wash=None, B_from=None, B_max=None, database="",
           wait=0.3, rest=1.0, iv_wait=0.02, b_wait=10.0, set_field=True, figures="png", simulate=False):
    """樣品、儀器：換樣品才改。電流 (A)、磁場 (mT)、時間 (s)。

    src, volt, field：你的初始化裡的名稱，例如 appl_current, meas_voltage_K2, magnet_y.field
    I_max：方波、IV 最大到多少。一定要自己填，樣品能承受的
    I_wash：洗磁通掃到多少（要掃過更上面那一跳才洗得掉）；None = 不洗
    B_from：每次都先走到這裡再走過去，和 2D 一樣；None = 不先走
    """
    if not I_max or not I_max > 0:
        raise ValueError("I_max 要自己填：這個樣品能承受的最大電流 (A)")
    if I_wash is not None and I_wash < I_max:
        raise ValueError("I_wash 要比 I_max 大；不洗就寫 None")
    S.clear()
    K.clear()
    NOW.update(T=None, B=None, I=None, plus=None, minus=None, step=None)
    S.update(contacts=contacts, I_max=float(I_max), I_wash=I_wash, B_from=B_from, B_max=B_max, wait=float(wait),
             rest=float(rest), iv_wait=float(iv_wait), b_wait=float(b_wait), set_field=bool(set_field), figures=figures, simulate=bool(simulate))
    if simulate:
        initialise_or_create_database_at("jde_simulated.db")
        src, volt, field = _simulated(float(I_max))
        print("模擬：存在 jde_simulated.db，不碰儀器。換成真的：simulate=False，先重跑你開資料庫的那一格")
    else:
        if src is None or volt is None or field is None:
            raise ValueError("src、volt、field 要填你的儀器，例如 src=appl_current, volt=meas_voltage_K2, field=magnet_y.field")
        _database(database)
    S.update(src=src, volt=volt, field=field, axis=_axis(field))
    t0 = monotonic()
    for _ in range(5):
        _v()
    S["read"] = (monotonic() - t0) / 5                               # 電壓表讀一次要多久：估時間、方波停多久要用
    top = max(S["I_max"], I_wash or 0)
    if not I_wash:
        print("⚠ 沒有洗磁通（I_wash = None）：樣品會記得前一次掃的方向，量到的正負差可能會變小")
    print(f"磁場現在是 {_read_field():.2f} mT\n電流最大會到 ±{_A(top)}\n✓ {VERSION} 樣品設定好了")


def this(T, plus=None, minus=None, step=0.2, I_b=None, V_th=None, n_plus=50, n_minus=50, cycles=20, hold=8.0, ivs=1):
    """這次：換溫度才改。T (K)；plus、minus：正、負的磁場找哪一段 (mT)，例如 (0.5, 2.5)、(-2.5, -0.5)；只寫一個數字 = 就量那個磁場；None = 那一邊不量。
    I_b：方波想用的電流 (A)，找到的範圍裡有它就用它；None = 用正中間。V_th：電壓超過多少算有電阻 (V)；None = 自己看（先跳一小步的樣品可能要填小一點）。
    方波：+I 讀 n_plus 次、-I 讀 n_minus 次，交替 cycles 輪；每一邊停 hold 秒（0 = 讀完就換）。ivs：方波之後 IV 掃幾次（0 = 不掃）。"""
    _need()
    for name, r in (("plus", plus), ("minus", minus)):
        for b in np.atleast_1d(r) if r is not None else ():
            _allowed(float(b))
    if plus is None and minus is None:
        raise ValueError("plus、minus 至少要填一邊")
    if I_b is not None and not 0 < I_b <= S["I_max"]:
        raise ValueError("I_b 要大於 0，而且不能超過 I_max；不知道就寫 None")
    if int(ivs) < 0:
        raise ValueError("ivs 不能是負的；不掃 IV 就寫 0")
    K.clear()
    NOW.update(T=float(T), B=None, I=None, plus=plus, minus=minus, step=float(step), I_b=I_b, V_th=V_th, ivs=int(ivs))
    _counts(n_plus, n_minus, cycles, hold)
    print(f"T = {T:g} K；" + "、".join(f"{n} {_span(r)}" for n, r in (("正的磁場", plus), ("負的磁場", minus)) if r is not None)
          + f"\n方波：+I 讀 {NOW['n'][0]} 次、-I 讀 {NOW['n'][1]} 次，交替 {NOW['cycles']} 輪；IV 掃 {NOW['ivs']} 次"
          + f"\n大約 {_minutes():.0f} 分鐘（磁場走的時間另外算）\n✓ {VERSION} 可以跑 jde.run()")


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
        raise RuntimeError("先跑 ① 樣品那一格")
    if ready and NOW["T"] is None:
        raise RuntimeError("先跑 ② 這次那一格（溫度、磁場）")


def _A(x):
    """電流寫成 520 uA、4.2 uA、350 nA。"""
    x = float(x)
    if not np.isfinite(x):
        return "掃到 I_max 都沒有跳"
    return f"{x * 1e3:.4g} mA" if abs(x) >= 9.9995e-3 else f"{x * 1e6:.4g} uA" if abs(x) >= 1e-6 or x == 0 else f"{x * 1e9:.4g} nA"


def _side(s):
    return "+I" if s > 0 else "-I"


def _span(r):
    return " ~ ".join(f"{b:g}" for b in np.atleast_1d(r)) + " mT"


def _allowed(B):
    if S["B_max"] is not None and abs(B) > S["B_max"]:
        raise ValueError(f"{B:g} mT 超過 B_max = {S['B_max']:g} mT")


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
    return f"{S['contacts']}, T_{NOW['T']:g}K, B{S['axis']}_{NOW['B']:g}mT"


def _title():
    return f"$T$ = {NOW['T']:g} K, $B$ = {NOW['B']:g} mT" + ("  (SIMULATED)" if S["simulate"] else "")


def _database(path):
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
    if "simulated" in os.path.basename(here) or last == 0:
        raise RuntimeError(f"現在的資料庫是 {here}，不是你平常量測的那個：先跑你的初始化（開資料庫那一格），再跑這一格；或在 database 貼上完整路徑")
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


def _rest():
    """回 0、停一下，讓樣品變回超導；回傳電壓表的零點。"""
    _ramp(0.0)
    sleep(S["rest"])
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
    NOW.update(B=None, I=None)                                       # 換了磁場，之前定的電流就不算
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


def _wash(first=+1, say=False):
    """正、負各掃到 I_wash 一次，把卡住的磁通洗掉；接下來先量哪一邊就先洗哪一邊。"""
    if not S["I_wash"]:
        return
    seen = []
    for s in (first, -first):
        v0, v, grid = _rest(), [], np.linspace(0, S["I_wash"], 41)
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
        print(f"洗過了（±{_A(S['I_wash'])}）" + ("：" + "，".join(seen) if seen else "；沒有看到上面那一跳，可能沒有洗乾淨"))


def _level(i, v, noise):
    """電壓超過多少算有電阻：第一次跳起來之後（電流再大一半以內）最大電壓的 5 %。不看掃到最大電流的電壓：更上面還有大的一跳時會把第一跳蓋掉。"""
    v = np.abs(v)
    first = _first_jump(i, v, max(0.005 * float(v.max()), 10 * noise, 1e-9))
    near = v[np.abs(i) <= 1.5 * first] if np.isfinite(first) else v
    return max(0.05 * float(near.max()), 10 * noise, 1e-9)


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
    th = NOW["V_th"] or max(_level(g, v, noise) for g, v in got.values())
    ic = [_first_jump(g, v, th) for g, v in got.values()]
    if not np.isfinite(ic).all():
        raise RuntimeError(f"掃到 {_A(top)}，{'兩邊' if not np.isfinite(ic).any() else '有一邊'}都還沒有跳：I_max 調大（先確定樣品能承受），或這個溫度、磁場量不了")
    lo, hi = min(ic), max(ic)
    if lo < 0.35 * top and top > 5e-9:
        return scout(max(1.6 * hi, 0.1 * top))
    K.update(start=0.75 * lo, top=min(S["I_max"], 1.3 * hi), step=float(f"{lo / 65:.2g}"), th=th)
    print(f"粗略看：I_c+ 約 {_A(ic[0])}、|I_c-| 約 {_A(ic[1])}；電壓超過 {th * 1e6:.3g} uV 算有電阻。一格 {_A(K['step'])}")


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


def _measure(kind, name, setpoint, extra=()):
    m = Measurement(exp=load_or_create_experiment(kind, name))
    m.register_parameter(setpoint)
    for p in ([S["src"]] if setpoint is not S["src"] else []) + [S["volt"]] + list(extra):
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
    use = [k for k in range(len(rows)) if wide[k]]
    for k in sorted(use, key=lambda k: (-max(near[k], 0), -abs(wide[k]), abs(k - np.mean(use))))[:3]:
        print(f"試 {rows[k][0]:g} mT")
        _walk(rows[k][0])
        if settle(rows[k][1], rows[k][2] - 2.5 * K["step"]):
            return True
    print("✗ " + ("找的時候有，走過去再試就沒有了：再跑一次，或換一段磁場" if use else "這一段磁場都沒有「只有一邊有電阻」的電流：換一段磁場"))
    return False


def settle(on=None, start=None):
    """停在現在的磁場：洗掉、細一點再試一次，定方波的電流。先切 +I、先切 -I 都要是同一邊有電阻才算。"""
    _need(True)
    if NOW["B"] is None:
        raise RuntimeError("還沒走磁場")
    if not K:
        scout()
    fine = 0.4 * K["step"]
    _wash(say=True)
    s, lo, hi = _longest(_climb(fine, start))
    if not s or on not in (None, s):
        print("  ✗ " + ("再試一次的時候沒有了" if on else "這個磁場沒有「只有一邊有電阻」的電流"))
        return False
    want = NOW["I_b"]
    amp = want if want and lo + fine <= want <= hi - fine else 0.5 * (lo + hi)
    for first in (+1, -1):
        _wash(first)
        p, n, _last = _try_wave(amp, 3, S["rest"], first)
        if (p, n) != ((3, 0) if s > 0 else (0, 3)):
            turned = (p, n) == ((0, 3) if s > 0 else (3, 0))
            print(f"  ✗ {_A(amp)}，先切 {_side(first)}：+I {p} 次、-I {n} 次有電阻（3 輪）" + ("。換一邊先切，有電阻的就換邊：是先後順序造成的，不是二極體" if turned else "，沒有每次都對"))
            return False
    NOW["I"] = amp
    print(f"✓ {NOW['B']:g} mT：{_A(lo)} ~ {_A(hi)} 只有 {_side(s)} 有電阻，方波用 {_A(amp)}（先切 +I、先切 -I 都一樣）" + ("（填的不在裡面，改用正中間）" if want and amp != want else "") + ("。⚠ 範圍很窄，容易切錯" if hi - lo < 2 * fine else ""))
    return True


def square(n_plus=None, n_minus=None, cycles=None, hold=None):
    """方波：+I 讀 n_plus 次、-I 讀 n_minus 次，交替 cycles 輪，連時間一起存。
    找好之後想改次數再量一次，不用重找：jde.square(n_plus=100, n_minus=100, cycles=10)。"""
    _need(True)
    _counts(n_plus, n_minus, cycles, hold)
    if NOW["B"] is None or not NOW["I"]:
        raise RuntimeError("還沒有可以用的電流：先找（jde.run() 會自己做）")
    _check_field(NOW["B"], say=False)
    amp = NOW["I"]
    _wash()
    p, n, _last = _try_wave(amp, 2, S["rest"])
    if (p, n) not in ((2, 0), (0, 2)):
        print(f"✗ 開始之前先切 2 輪，+I {p} 次、-I {n} 次有電阻，不是每次都只有一邊：沒有量，再找一次")
        return None
    count, clock, k = ManualParameter("count", label="Measurement counts", unit=""), ManualParameter("elapsed_time", label="Time", unit="s"), 0
    with _measure("IV_switch", f"IV_switch_{_tag()}", count, [clock]).run() as ds:
        t0 = monotonic()
        try:
            for c in range(NOW["cycles"]):
                for i, n in ((+amp, NOW["n"][0]), (-amp, NOW["n"][1])):
                    _rest()
                    _ramp(i)
                    sleep(S["wait"])
                    for _ in range(n):
                        ds.add_result((count, k), (S["src"], i), (S["volt"], _v()), (clock, monotonic() - t0))
                        k += 1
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
        raise RuntimeError("還沒走磁場")
    if not K:
        scout()
    _check_field(NOW["B"], say=False)
    top = min(S["I_max"], K["top"])
    grid = np.unique(np.r_[np.arange(0, K["start"], K["step"]), np.arange(K["start"], top, 0.25 * K["step"]), top])
    runs = []
    for s in (+1, -1):
        _wash(s)
        _rest()
        name = "+" if s > 0 else "-"
        try:
            for x, text in ((grid, f"I_0_I{name}"), (grid[::-1], f"I_I{name}_0")):
                with _measure("IV", f"IV_{_tag()}, {text}", S["src"]).run() as ds:
                    for i in s * x:
                        S["src"](float(i))
                        sleep(S["iv_wait"])
                        ds.add_result((S["src"], float(i)), (S["volt"], _v()))
                runs.append(ds.run_id)
        finally:
            _ramp(0.0)
    return draw_iv(runs)


def run(which="+-"):
    """一鍵量完：正、負磁場各做 找 → 方波 → IV。which="+" 或 "-" = 只量一邊。按 ■ 中斷電流會回 0，已經量到的有存。"""
    _need(True)
    done = []
    try:
        for name, r in (("+", NOW["plus"]), ("-", NOW["minus"])):
            if r is None or name not in which:
                continue
            print(f"\n━━━ {NOW['T']:g} K，{'正' if name == '+' else '負'}的磁場 ━━━")
            if np.ndim(r):
                ok = find(r)
            else:
                _walk(float(r))
                ok = settle()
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
        ons = {np.sign(sq["B"]): sq["on"] for sq, _iv in done}
        if len(ons) == 2:
            print("✓ 磁場換邊，有電阻的那一邊也對調：這就是 JDE 的樣子" if ons[1] == -ons[-1] else "⚠ 磁場換邊，有電阻的還是同一邊：不像跟著磁場的二極體，先檢查接線、零點")
        else:
            print("還差另一邊的磁場：有電阻的那一邊要對調，才能說是 JDE")
    return None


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


def draw_square(run=None, save=""):
    """方波圖：電流（左軸）、電壓（右軸）畫在同一張。run = None：最後一筆。"""
    run = run or _last("IV_switch")
    ds, d = _load(run)
    I, V = d["I"], d["V"]
    t = d["elapsed_time"] if "elapsed_time" in d else np.arange(len(I)) * (ds.completed_timestamp_raw - ds.run_timestamp_raw) / max(len(I), 1)      # 舊的沒有記時間：平均分
    seg = np.split(np.arange(len(I)), np.flatnonzero(np.abs(np.diff(I)) > 0.02 * np.nanmax(np.abs(I))) + 1)
    fig, a = plt.subplots(figsize=(4.0, 3.2))
    b = a.twinx()
    (i1, iu), (v1, vu) = _unit(I, "A"), _unit(V, "V")
    for ax, y, c, z in ((a, I * i1, MINUS, 2), (b, V * v1, PLUS, 3)):
        for k, s in enumerate(seg):
            ax.plot(t[s], y[s], color=c, lw=2.6, solid_capstyle="butt", zorder=z + 1)
            if k:
                mid = 0.5 * (t[s[0]] + t[seg[k - 1][-1]])
                ax.plot([mid, mid], [y[seg[k - 1][-1]], y[s[0]]], color=c, lw=0.7, alpha=0.8, zorder=z)
    a.set_ylim(*(np.array([-1.35, 1.35]) * np.nanmax(np.abs(I)) * i1))
    b.set_ylim(*(np.array([-1.95, 1.95]) * np.nanmax(np.abs(V)) * v1))      # 兩邊的 0 對齊
    a.set_xlim(t[0] - 0.01 * np.ptp(t), t[-1] + 0.01 * np.ptp(t))
    a.set_xlabel("Time (s)")
    a.set_ylabel(f"$I$ ({iu})", color=MINUS)
    b.set_ylabel(f"$V$ ({vu})", color=PLUS)
    for ax in (a, b):
        ax.tick_params(direction="in")
        ax.yaxis.set_major_locator(plt.MaxNLocator(4, symmetric=True))
    T, B, _c = _where(ds.sample_name)
    a.set_title(f"$T$ = {T:g} K, $B$ = {B:g} mT" + ("  (SIMULATED)" if S.get("simulate") else ""), fontsize=10)
    fig.tight_layout()
    hot = np.abs(V) > 0.5 * np.nanmax(np.abs(V))
    on = +1 if hot[I > 0].mean() > hot[I < 0].mean() else -1
    good = [bool(np.all(hot[s] == (np.sign(I[s[0]]) == on))) for s in seg]
    out = dict(run=run, T=T, B=B, I=float(np.nanmax(np.abs(I))), on=on, good=sum(good), n=len(good), R=float(np.median(np.abs(V[hot] / I[hot]))), R0=float(np.median(V[~hot] / I[~hot])))
    _keep(fig, save, "square", run)
    print(f"run {run}　{T:g} K，{B:g} mT：{_side(on)} 有電阻，{out['R']:.3g} ohm；另一邊 {out['R0']:.2g} ohm。{out['n']} 段裡有 {out['good']} 段切對")
    return out


def draw_iv(runs=None, save=""):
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
    ax.text(0.97, 0.06, f"$B$ = {g['B']:g} mT, {g['T']:g} K" + ("  (SIMULATED)" if S.get("simulate") else ""), transform=ax.transAxes, ha="right", fontsize=9)
    fig.tight_layout()
    _keep(fig, save, "iv", runs[0])
    print(_line(g))
    return g


def table(save=""):
    """總表：這個資料庫裡量過的每一組 IV，一列一個溫度、磁場；畫 I_c±、I_r±、效率對溫度。換樣品之後只看現在的接點（① 沒跑過就全部）。"""
    got = [_read_loop(r) for r in _loops()]
    got = [g for g in got if not S.get("contacts") or g["contacts"] == S["contacts"]]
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
