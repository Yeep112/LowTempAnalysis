"""方波的 notebook（v2.222.0）：真的儀器現在還鎖著（安全數值沒有填），量方波先用這一份；做法和控制台的方波（square.py）一樣。
SETUP 是「② 準備」那一格，在和量測電腦一樣的 qcodes 0.38.1（Python 3.9）環境用模擬、假儀器試過。要改先在那個環境重跑一次。
程式不執行、也不讀使用者的 notebook；儀器位址、實驗室的程式都不在裡面，只用他初始化之後的變數名稱（appl_current、meas_voltage_…、magnet_y）。
"""
from __future__ import annotations

import json
import re

VERSION = "V7"                                                   # 做法改了就加一號：檔名、每一格第一行、② 印出來的都有，才不會複製到舊的（使用者 2027-01-01）

SETUP = r'''# ② 準備：跑一次就好，不用改。只確認資料庫、儀器，不會動磁場、不會加電流
import os
from time import monotonic, sleep
import numpy as np
import matplotlib.pyplot as plt
import qcodes as qc
from qcodes.dataset import Measurement, connect, initialise_or_create_database_at, load_or_create_experiment
from qcodes.parameters import ManualParameter, Parameter

uA = 1e6
_side = lambda s: "+I" if s > 0 else "-I"
AT = {"B": None, "I": None}   # 現在的磁場 (mT)、定好的方波電流 (A)


def _ramp_to(target):
    """電流一小步一小步走到 target；超過 I_MAX、I_WASH 裡大的那個就不走。"""
    top = max(I_MAX, I_WASH or 0)
    if abs(target) > top * 1.0001:
        raise ValueError(f"{target*uA:.4g} uA 超過上限 {top*uA:.4g} uA")
    now = float(SRC() or 0.0)
    for v in np.linspace(now, target, max(int(np.ceil(abs(target - now) / RAMP)), 1) + 1)[1:]:
        SRC(float(v))
        sleep(0.005)


def _rest():
    """回 0、停一下，讓樣品變回超導；回傳電壓表的零點。"""
    _ramp_to(0.0)
    sleep(REST)
    return float(np.median([V_DC() for _ in range(5)]))


def go(B, settle=None, say=True):
    """走到 B (mT)，等讀到的磁場停下來、真的到了才回來；沒到就停下來，不會加電流。"""
    AT.update(B=None, I=None)                                        # 換了磁場，之前定的電流就不算
    if abs(B) > B_TOP:
        raise ValueError(f"{B} mT 超過 {B_TOP} mT，沒有走")
    _ramp_to(0.0)
    if SET_FIELD:
        if say:
            print(f"磁場走到 {B} mT …", end="", flush=True)
        FIELD(B * 1e-3)
        last, near, still, t0 = 1e3 * float(FIELD()), 0, 0, monotonic()
        while monotonic() - t0 < 900:                                # 最多等 15 分鐘
            sleep(1)
            now = 1e3 * float(FIELD())
            near = near + 1 if abs(now - B) < 0.15 else 0
            still = still + 1 if abs(now - last) < 0.03 and not near else 0
            if near and (abs(now - last) < 0.03 or near > 20) or still > 60:   # 到了而且停下來；或一分鐘都沒有動（下面會說沒到）
                break
            last = now
        sleep(B_WAIT if settle is None else settle)
    _check_field(B, say)
    AT["B"] = B


def _check_field(B, say=True):
    """讀磁場，不是 B 就停下來，不會加電流。"""
    now = 1e3 * float(FIELD())
    if say:
        print(f"　磁場讀到 {now:.2f} mT")
    if abs(now - B) > 0.15:
        raise ValueError(f"磁場是 {now:.2f} mT，要的是 {B} mT：沒有加電流。確認磁鐵可以動（pause、heater），再跑一次這一格")


def _start():
    """量之前：磁場走到了沒有、還在不在那裡。回傳 (磁場, 檔名用的字)。"""
    if AT["B"] is None:
        raise RuntimeError("還沒走磁場：先跑上面「找」那一格")
    _check_field(AT["B"])
    return AT["B"], f"{CONTACTS}, T_{T_K}K, @AXIS@_{AT['B']}mT" + (f", lockin_{I_AC:g}" if USE_LOCKIN else "")


def _measure(kind, name, setpoint, extra=()):
    """開一筆新的 run。"""
    m = Measurement(exp=load_or_create_experiment(kind, name))
    m.register_parameter(setpoint)
    for p in ([SRC] if setpoint is not SRC else []) + METERS + list(extra):
        m.register_parameter(p, setpoints=(setpoint,))
    return m


def _sweep(sign, save=None):
    """0 → sign × I_MAX（前面粗、FINE_FROM 之後細）。save(電流, 讀值) = 要存的話。回傳 [[電流, 扣掉零點的電壓]…]。"""
    grid = np.r_[np.arange(0, FINE_FROM, COARSE), np.arange(FINE_FROM, I_MAX + FINE / 2, FINE)]
    v0, rows = _rest(), []
    try:
        for i in sign * grid[grid <= I_MAX * 1.0001]:
            SRC(float(i))
            sleep(IV_WAIT)
            v = [float(p()) for p in METERS]
            if save:
                save(float(i), v)
            rows.append([i, v[0] - v0])
    finally:
        _ramp_to(0.0)
    return np.array(rows)


def _wash(first=+1, say=True):
    """正、負各掃到 I_WASH 一次，把卡住的磁通洗掉。接下來要先量哪一邊就先洗那一邊：+I、-I 的經過剛好鏡像，比起來才公平。"""
    if not I_WASH:
        return
    seen = []
    for sign in (first, -first):
        v0, v = _rest(), []
        grid = np.linspace(0, I_WASH, 41)
        try:
            for i in grid:
                SRC(float(sign * i))
                sleep(IV_WAIT)
                v.append(abs(V_DC() - v0))
        finally:
            _ramp_to(0.0)
        high = grid[1:] > I_MAX
        d = np.diff(v)
        if high.any() and d[high].max() > 3 * np.median(d[high]) + V_TH:
            seen.append(f"{_side(sign)} 在 {grid[1:][high][np.argmax(d[high])]*uA:.4g} uA 附近還有一跳")
    if say:
        print(f"洗過了（±{I_WASH*uA:.4g} uA）" + ("：" + "，".join(seen) if seen else "；沒有看到上面那一跳，可能沒有洗乾淨"))


def _one_iv(sign, tag):
    """0 → sign × I_MAX，存成一筆。回傳 (電流, 扣掉零點的電壓, 第一次跳的電流, 跳最多的電流)。"""
    with _measure("IV", f"IV_{tag}, I_0_I{'+' if sign > 0 else '-'}", SRC).run() as ds:
        rows = _sweep(sign, lambda i, v: ds.add_result((SRC, i), *zip(METERS, v)))
    i, v = rows.T
    up = np.abs(v) > V_TH
    over = np.flatnonzero(up & np.r_[up[1:], True])                  # 連續兩點都超過才算，不會被一個跳點騙
    first = abs(i[over[0]]) if len(over) else np.nan
    most = abs(i[1 + int(np.argmax(np.diff(np.abs(v))))]) if len(over) else np.nan
    print(f"  run {ds.run_id}　{_side(sign)}：" + (f"{first*uA:.4g} uA 開始跳" if len(over) else "沒有跳") + (f"，{most*uA:.4g} uA 跳最多" if most > first + 2 * FINE else ""))
    return i, v, first, most


def iv():
    """正、負 IV 疊在一起（-I 翻上來）：每一條之前都洗過，正、負的經過剛好鏡像。虛線 = 方波用的電流。"""
    B, tag = _start()
    got = {+1: [], -1: []}
    for k in range(2 * REPEAT):
        s = +1 if k % 2 == 0 else -1
        _wash(s, say=k == 0)
        got[s].append(_one_iv(s, tag))
    fig, ax = plt.subplots(figsize=(6, 3.8))
    for s, c in ((+1, "#c0392b"), (-1, "#2b7bba")):
        for k, (i, v, *_r) in enumerate(got[s]):
            ax.plot(np.abs(i) * uA, np.abs(v) * 1e3, color=c, lw=1.2, label=("$I$ > 0" if s > 0 else "$I$ < 0 (flipped)") if k == 0 else None)
    first = {s: np.array([w[2] for w in got[s]]) for s in got}
    if not all(np.isfinite(first[s]).all() for s in first):
        print("✗ 有一邊掃到 I_MAX 都沒有跳：I_MAX 調大（先確定樣品能承受），或 V_TH 調小")
    else:
        m, d = {s: float(first[s].mean()) for s in first}, {s: float(np.std(first[s], ddof=1)) if REPEAT > 1 else 0.0 for s in first}
        on = +1 if m[+1] < m[-1] else -1
        lo, hi = float(max(w[3] for w in got[on])), float(first[-on].min())
        print(f"I+ = {m[+1]*uA:.4g} ± {d[+1]*uA:.2g} uA，|I-| = {m[-1]*uA:.4g} ± {d[-1]*uA:.2g} uA")
        print(f"I+ - |I-| = {(m[+1]-m[-1])*uA:+.4g} uA，效率 {100*(m[+1]-m[-1])/(m[+1]+m[-1]):+.1f} %")
        if hi > lo:
            ax.axvspan(lo * uA, hi * uA, color="#f1c40f", alpha=0.25, lw=0)
            print(f"黃色 {lo*uA:.4g} ~ {hi*uA:.4g} uA：只有 {_side(on)} 有電阻")
        else:
            print("正、負重疊在一起：IV 看不出差別")
    if AT["I"]:
        ax.axvline(AT["I"] * uA, color="k", lw=0.9, ls="--", label=rf"$I_b$ = {AT['I']*uA:.4g} $\mu$A")
    ax.set_xlim(FINE_FROM * uA, I_MAX * uA)
    ax.set_xlabel(r"$|I|$ ($\mu$A)")
    ax.set_ylabel(r"$|V|$ (mV)")
    ax.set_title(_title(B), fontsize=10)
    ax.legend(frameon=False, loc="upper left")
    plt.show()


def square():
    """0 → +I → 0 → -I … 輪流，用上一格找到的電流；先切 2 輪確認。"""
    B, tag = _start()
    amp = AT["I"]
    if not amp:
        raise RuntimeError("還沒有可以用的電流：先跑上面「找」那一格，看到 ✓ 再跑這一格")
    _wash()
    p, n, *_v = _try_wave(amp, 2, REST)
    print(f"先切 2 輪（不算）：+I {p} 次、-I {n} 次有電阻，方波 {amp*uA:.4g} uA")
    if (p, n) not in ((2, 0), (0, 2)):
        print("✗ 切的時候不是每次都只有一邊有電阻，沒有開始量：上面「找」那一格再跑一次")
        return
    count, clock, k, rows = ManualParameter("count", label="Measurement counts", unit=""), ManualParameter("elapsed_time", label="Time", unit="s"), 0, []
    with _measure("IV_switch", f"IV_switch_{tag}", count, [clock]).run() as ds:
        t0 = monotonic()
        try:
            for c in range(CYCLES):
                for i in (+amp, -amp):
                    _rest()
                    _ramp_to(i)
                    sleep(WAIT)
                    for _ in range(POINTS):
                        v = [float(q()) for q in METERS]
                        ds.add_result((count, k), (SRC, i), *zip(METERS, v), (clock, monotonic() - t0))
                        rows.append([k, i, *v])
                        k += 1
                        sleep(HOLD / POINTS)
                print(f"\r第 {c+1} / {CYCLES} 輪", end="")
        except KeyboardInterrupt:
            print("\n手動停止：已經量到的有存下來")
        finally:
            _ramp_to(0.0)
    print()
    if len(rows) < 2 * POINTS:
        return
    d = np.array(rows, float)
    x, I, R = d[:, 0], d[:, 1], (d[:, 3] / I_AC if USE_LOCKIN else d[:, 2] / d[:, 1])
    paper(ds.run_id, title=_title(B))
    hot = np.abs(R) > 0.5 * np.nanmax(np.abs(R))
    on, seg = (+1 if hot[I > 0].mean() > hot[I < 0].mean() else -1), np.arange(len(x)) // POINTS
    good = [np.all(hot[seg == s] == (np.sign(I[seg == s][0]) == on)) for s in np.unique(seg)]
    print(f"run {ds.run_id}　{_side(on)} 有電阻，約 {np.median(np.abs(R[hot])):.3g} ohm；另一邊約 {np.median(R[~hot]):.2g} ohm")
    print(f"{len(good)} 段裡有 {sum(good)} 段切對" + ("" if all(good) else "：REST 加長再試一次"))


def paper(run=None, save="", title=""):
    """論文那種方波圖：電流（左軸）、電壓（右軸）畫在同一張，橫軸是時間。只讀資料庫，不動儀器。run = None：最後一筆方波。"""
    from qcodes.dataset import connect, load_by_id
    if run is None:
        conn = connect(os.path.expanduser(qc.config["core"]["db_location"]))
        found = conn.execute("SELECT max(r.run_id) FROM runs r JOIN experiments e ON r.exp_id = e.exp_id WHERE e.name = 'IV_switch'").fetchone()[0]
        conn.close()
        if not found:
            raise RuntimeError("這個資料庫裡沒有方波（IV_switch）")
        run = found
    ds = load_by_id(run)
    data = ds.get_parameter_data()
    volt = next((n for n in data if "volt" in n.lower() and "lockin" not in n.lower()), None)
    amps = next((n for n in data if "curr" in n.lower() and not n.endswith("_AC")), None)
    if amps is None or volt is None:
        raise RuntimeError(f"run {run} 不是方波：沒有同時記電流和電壓")
    I, V = (np.ravel(np.asarray(data[n][n], float)) for n in (amps, volt))
    if "elapsed_time" in data:
        t, how = np.ravel(data["elapsed_time"]["elapsed_time"]), "時間是量的時候記的"
    else:                                                            # 舊的沒有記時間：用這一筆的開始、結束時間平均分
        t, how = np.arange(len(I)) * (ds.completed_timestamp_raw - ds.run_timestamp_raw) / max(len(I), 1), "時間是用開始、結束的時刻平均分的"
    seg = np.split(np.arange(len(I)), np.flatnonzero(np.abs(np.diff(I)) > 0.02 * np.nanmax(np.abs(I))) + 1)
    TEAL, RED = "#157a6e", "#d9412f"
    fig, a = plt.subplots(figsize=(4.0, 3.2))
    b = a.twinx()
    vs, vu = (1e3, "mV") if np.nanmax(np.abs(V)) >= 1e-3 else (1e6, r"$\mu$V")
    for ax, y, c, z in ((a, I * 1e6, TEAL, 2), (b, V * vs, RED, 3)):
        for k, s in enumerate(seg):
            ax.plot(t[s], y[s], color=c, lw=2.6, solid_capstyle="butt", zorder=z + 1)      # 量到的點
            if k:
                mid = 0.5 * (t[s[0]] + t[seg[k - 1][-1]])
                ax.plot([mid, mid], [y[seg[k - 1][-1]], y[s[0]]], color=c, lw=0.7, alpha=0.8, zorder=z)      # 換方向
    a.set_ylim(-1.35 * np.nanmax(np.abs(I)) * 1e6, 1.35 * np.nanmax(np.abs(I)) * 1e6)
    b.set_ylim(-1.95 * np.nanmax(np.abs(V)) * vs, 1.95 * np.nanmax(np.abs(V)) * vs)      # 兩邊的 0 對齊
    a.set_xlim(t[0] - 0.01 * np.ptp(t), t[-1] + 0.01 * np.ptp(t))
    a.set_xlabel("Time (s)")
    a.set_ylabel(r"$I$ ($\mu$A)", color=TEAL)
    b.set_ylabel(f"$V$ ({vu})", color=RED)
    a.tick_params(axis="x", direction="in")
    for ax in (a, b):
        ax.tick_params(axis="y", direction="in")
        ax.yaxis.set_major_locator(plt.MaxNLocator(4, symmetric=True))
    if title:
        a.set_title(title, fontsize=10)
    fig.tight_layout()
    if save:
        fig.savefig(save, dpi=300)
        print(f"存好了：{os.path.abspath(save)}")
    plt.show()
    hot = np.abs(V) > 0.5 * np.nanmax(np.abs(V))
    print(f"run {run}：±{np.nanmax(np.abs(I))*1e6:.4g} uA，{len(seg)} 段。V = {np.median(V[hot])*1e3:.3g} mV / {np.median(V[~hot])*1e3:.2g} mV。{how}")


def _pulse(i, wait, v0):
    """從 0 走到 i、等一下、讀電壓，再回 0；回傳扣掉零點的電壓。"""
    _ramp_to(i)
    sleep(wait)
    v = float(np.median([V_DC() for _ in range(3)])) - v0
    _ramp_to(0.0)
    return v


def _try_wave(amp, cycles, pause, first=+1):
    """+amp、-amp 輪流 cycles 次（first = 先切哪一邊）→ (+ 有電阻的次數, - 有電阻的次數, 最後一次的兩個電壓)。"""
    n, last = {+1: 0, -1: 0}, {}
    for _ in range(cycles):
        for s in (first, -first):
            sleep(pause)
            v0 = float(np.median([V_DC() for _ in range(3)]))
            last[s] = _pulse(s * amp, max(WAIT / 3, 0.05), v0)
            n[s] += abs(last[s]) > V_TH
    return n[+1], n[-1], last[+1], last[-1]


def _climb(step, cycles, pause, save=None):
    """電流由小到大，每一個都試方波；到兩邊都有電阻就停。回傳 [(電流, 哪一邊)…]：+1／-1 = 只有那一邊每次都有電阻，0 = 都沒有，2 = 其他。"""
    out = []
    for amp in np.arange(FINE_FROM, I_MAX + step / 2, step):
        amp = float(min(amp, I_MAX))
        p, n, vp, vn = _try_wave(amp, cycles, pause)
        kind = 0 if p == n == 0 else 1 if (p, n) == (cycles, 0) else -1 if (p, n) == (0, cycles) else 2
        out.append((amp, kind))
        if save:
            save(amp, vp, vn)
        if p == n == cycles:
            break
    return out


def _longest(got):
    """climb 的結果裡「只有一邊有電阻」最長的一段 → (哪一邊, 從多少, 到多少)；沒有 → (0, 0, 0)。"""
    best, k = (0, 0.0, 0.0), 0
    while k < len(got):
        m = k
        while m + 1 < len(got) and got[m + 1][1] == got[k][1]:
            m += 1
        if abs(got[k][1]) == 1 and (best[0] == 0 or got[m][0] - got[k][0] > best[2] - best[1]):
            best = (got[k][1], got[k][0], got[m][0])
        k = m + 1
    return best


def find(B1, B2, step=0.2):
    """每個磁場：從 B_FROM 走上來 → 洗掉 → 直接用方波試電流。找「只有一邊有電阻」最寬的，停在那裡，再仔細定一次電流。"""
    if not SET_FIELD:
        raise RuntimeError("SET_FIELD = False：程式不會動磁場，沒辦法自己找")
    Bs = [round(float(b), 3) for b in np.arange(min(B1, B2), max(B1, B2) + step / 2, step)]
    if B_FROM is not None:
        go(B_FROM, settle=0)
    vp, vn = (ManualParameter(n, unit="V") for n in ("V_plus", "V_minus"))
    fld, amp = ManualParameter("@FIELD@", unit="T"), ManualParameter("appl_current", unit="A")
    m = Measurement(exp=load_or_create_experiment("switch_map", f"switch_map_{CONTACTS}, T_{T_K}K"))
    for p in (fld, amp):
        m.register_parameter(p)
    for p in (vp, vn):
        m.register_parameter(p, setpoints=(fld, amp))
    rows = []
    with m.run() as ds:
        for B in Bs:
            go(B, settle=2, say=False)
            _wash(say=False)
            got = _climb(STEP, 2, 0.3, lambda a, x, y: ds.add_result((fld, B * 1e-3), (amp, a), (vp, x), (vn, y)))
            on, lo, hi = _longest(got)
            rows.append((B, on, lo, hi, got))
            print(f"  {B:+.2f} mT　" + (f"只有 {_side(on)} 有電阻：{lo*uA:.4g}～{hi*uA:.4g} uA" if on else "沒有只有一邊有電阻的電流"))
    plt.figure(figsize=(6, 3.4))
    for kind, c, lab in ((+1, "#c0392b", "only +I resistive"), (-1, "#2b7bba", "only -I resistive"), (2, "0.6", "both / unstable")):
        pts = [(B, a * uA) for B, *_w, got in rows for a, k in got if k == kind]
        if pts:
            plt.plot(*zip(*pts), "s", ms=5, color=c, label=lab)
    plt.xlabel("B (mT)")
    plt.ylabel(r"$|I_b|$ ($\mu$A)")
    plt.title(f"T = {T_K} K, square wave test" + ("  (SIMULATED)" if SIMULATE else ""), fontsize=10)
    plt.legend(frameon=False, fontsize=8)
    plt.show()
    wide = [w[1] * (w[3] - w[2] + 1e-9) if w[1] else 0.0 for w in rows]   # 正 = 只有 +I、負 = 只有 -I
    near = [min(np.sign(wide[k]) * x for x in wide[max(k - 1, 0):k + 2]) for k in range(len(rows))]
    mid = np.mean([k for k in range(len(rows)) if wide[k]] or [0])
    order = sorted((k for k in range(len(rows)) if wide[k]), key=lambda k: (-max(near[k], 0), -abs(wide[k]), abs(k - mid)))
    good = [rows[k] for k in order]                                  # 左右的磁場也都可以的排前面：磁場差一點點才不會切錯
    if not good:
        print("✗ 這一段磁場都沒有「只有一邊有電阻」的電流：換一段範圍")
        return
    for B, on, lo, hi, _g in good[:3]:                               # 最寬的三個，一個一個真的試
        print(f"試 {B:g} mT（{lo*uA:.4g}～{hi*uA:.4g} uA）")
        if B_FROM is not None:
            go(B_FROM, settle=0)
        go(B)
        if _settle_on(on):
            return
    print("✗ 找的時候有，走過去再試就沒有了：樣品的狀態不穩，這一格再跑一次或換一段範圍")


def at(B):
    """已經知道要哪一個磁場：從 B_FROM 走上來，直接定電流。"""
    if SET_FIELD and B_FROM is not None:
        go(B_FROM, settle=0)
    go(B)
    _settle_on(None)


def _settle_on(on):
    """停在現在的磁場：洗掉、細一點再試一次，定方波的電流；照方波真的時間切 3 輪都對才算。"""
    _wash()
    s, lo, hi = _longest(_climb(0.4 * STEP, 2, 0.3))
    if not s or on not in (None, s):
        print("  ✗ " + ("再試一次的時候沒有了" if on else "這個磁場沒有「只有一邊有電阻」的電流"))
        return False
    on = s
    if hi - lo < 0.8 * STEP:
        print(f"  ⚠ 只有 {(hi-lo)*uA:.4g} uA 寬，很容易切錯")
    amp = I_b if I_b and lo + 0.4 * STEP <= I_b <= hi - 0.4 * STEP else 0.5 * (lo + hi)
    for first in (+1, -1):                                           # 先切 +I、先切 -I 都要是同一邊有電阻：不然只是先後順序造成的
        _wash(first, say=False)
        p, n, *_v = _try_wave(amp, 3, REST, first)
        if (p, n) != ((3, 0) if on > 0 else (0, 3)):
            turned = (p, n) == ((0, 3) if on > 0 else (3, 0))
            print(f"  ✗ {amp*uA:.4g} uA，先切 {_side(first)}：+I {p} 次、-I {n} 次有電阻（3 輪）" + ("。換一邊先切，有電阻的就換邊：是先後順序造成的，不是二極體" if turned else "，沒有每次都對"))
            return False
    AT["I"] = amp
    print(f"✓ {AT['B']:g} mT：{lo*uA:.4g}～{hi*uA:.4g} uA 只有 {_side(on)} 有電阻，方波用 {amp*uA:.4g} uA（先切 +I、先切 -I 都一樣）\n→ 接著跑下一格：量方波")
    return True


def _use_database():
    """接在你現在用的資料庫後面；不是原本就在用的（模擬的、空的、找不到的）就停下來，不會另外開新的。"""
    if DB:
        if not os.path.isfile(os.path.expanduser(DB)):
            raise FileNotFoundError(f"找不到這個資料庫：{DB}")
        initialise_or_create_database_at(DB)
    path = os.path.expanduser(qc.config["core"]["db_location"])
    last = 0
    if os.path.isfile(path):
        conn = connect(path)
        last = conn.execute("SELECT max(run_id) FROM runs").fetchone()[0] or 0
        conn.close()
    if "simulated" in os.path.basename(path) or last == 0:
        raise RuntimeError(f"現在的資料庫是 {path}，不是你平常量測的那個：先跑你的初始化（開資料庫那一格），再跑這一格；或在 DB 貼上完整路徑")
    print(f"資料庫：{path}\n最後一筆是 run {last}，這次從 run {last + 1} 開始")


def _find_field():
    """你的磁場：@FIELDVAR@；找不到、讀不到就停下來（以前會安靜地跳過）。"""
    if "@MAGNET@" not in globals():
        raise NameError("找不到 @MAGNET@：先跑你的初始化；磁鐵不叫這個名字的話，在軟體的「方波」小視窗改「裡面的名稱」再存一次")
    now = 1e3 * float(@FIELDVAR@())
    print(f"磁場現在是 {now:.2f} mT")
    return @FIELDVAR@


def _simulated():
    """模擬的接面：有遲滯；磁場換邊，正負的 Ic 就對調；0 附近一樣大。"""
    rng, st = np.random.default_rng(), {"I": 0.0, "hot": False, "B": 0.0, "new": True, "last": 0.0, "next": 0.0}

    def set_i(i):
        x = st["B"] / 1.7e-3
        ic = 0.84 * I_MAX * (1 - 0.06 * np.sign(i) * x * np.exp(0.5 - x * x / 2)) + rng.normal(0, 0.003 * I_MAX)
        if i > 0:
            ic += I_MAX * (0.05 * st["new"] + 0.03 * (st["last"] > 0))       # 磁場剛走完的第一次大一點；會記得前一次的方向
        hot = abs(i) > ic or (st["hot"] and abs(i) > 0.3 * ic)
        if hot and not st["hot"]:
            st["next"] = float(np.sign(i))
        if i == 0:
            st["last"] = st["next"]
        st.update(I=i, hot=hot, new=st["new"] and not hot)
    make = lambda name, unit, get, **k: Parameter(name, unit=unit, get_cmd=get, **k)
    return (make("appl_current", "A", lambda: st["I"], set_cmd=set_i),
            make("meas_voltage_K2", "V", lambda: 20 * V_TH / I_MAX * st["I"] * st["hot"] + rng.normal(0, 0.01 * V_TH)),
            make("meas_voltage_Lockin1", "V", lambda: 10 * I_AC * st["hot"] + abs(rng.normal(0, 2e-8))),
            make("@FIELD@", "T", lambda: st["B"], set_cmd=lambda b: st.update(B=b, new=True)))


def iv_loop(save="", title=""):
    """論文那種 IV 圖：0 → +I → 0、0 → -I → 0，負的不翻。紅、綠 = 往外掃，灰 = 往回走。每一邊之前都先洗過；往外、往回各存一筆。"""
    B, tag = _start()
    grid = np.unique(np.r_[np.arange(0, FINE_FROM, COARSE), np.arange(FINE_FROM, I_MAX + FINE / 2, FINE)])
    grid, got = grid[grid <= I_MAX * 1.0001], {}
    for s in (+1, -1):
        _wash(s)
        v0, name = _rest(), "+" if s > 0 else "-"
        try:
            for way, x, text in (("out", grid, f"I_0_I{name}"), ("back", grid[::-1], f"I_I{name}_0")):
                rows = []
                with _measure("IV", f"IV_{tag}, {text}", SRC).run() as ds:
                    for i in s * x:
                        SRC(float(i))
                        sleep(IV_WAIT)
                        v = [float(p()) for p in METERS]
                        ds.add_result((SRC, float(i)), *zip(METERS, v))
                        rows.append([i, v[0] - v0])
                got[s, way] = np.array(rows, float)
        finally:
            _ramp_to(0.0)

    def jump(d, out):
        """往外：第一次連續兩點超過門檻；往回：最後一次還超過門檻的。→ |電流|，沒有就 nan。"""
        up = np.abs(d[:, 1]) > V_TH
        if out:
            k = np.flatnonzero(up & np.r_[up[1:], True])
            return abs(d[k[0], 0]) if len(k) else np.nan
        k = np.flatnonzero(up & np.r_[True, up[:-1]])
        return abs(d[k[-1], 0]) if len(k) else np.nan
    Ic, Ir = {s: jump(got[s, "out"], True) for s in (+1, -1)}, {s: jump(got[s, "back"], False) for s in (+1, -1)}
    TEAL, RED, GREY = "#157a6e", "#d9412f", "0.55"
    fig, ax = plt.subplots(figsize=(4.4, 3.4))
    top = max(float(np.abs(d[:, 1]).max()) for d in got.values()) * 1e3
    for s, c in ((+1, RED), (-1, TEAL)):
        ax.plot(got[s, "back"][:, 0] * 1e6, got[s, "back"][:, 1] * 1e3, color=GREY, lw=1.2, zorder=2)
        ax.plot(got[s, "out"][:, 0] * 1e6, got[s, "out"][:, 1] * 1e3, color=c, lw=2.0, zorder=3)
        for x, c2, word, side_, up in ((Ic[s], c, "c", -1, 0.30), (Ir[s], "0.35", "r", -1, 0.62)):
            if np.isfinite(x):
                ax.annotate(rf"$I_{{{word}{'+' if s > 0 else '-'}}}$", (s * x * 1e6, s * up * top), xytext=(s * side_ * 6, 0), textcoords="offset points",
                            ha="left" if s * side_ > 0 else "right", va="center", color=c2, fontsize=11)
    ax.axhline(0, color="0.8", lw=0.6, zorder=0)
    ax.set_xlim(-I_MAX * 1.02e6, I_MAX * 1.02e6)
    ax.set_ylim(-1.15 * top, 1.15 * top)
    ax.tick_params(direction="in", top=True, right=True)
    ax.set_xlabel(r"$I$ ($\mu$A)")
    ax.set_ylabel(r"$V$ (mV)")
    ax.text(0.97, 0.06, title or rf"$B$ = {B:g} mT, {T_K:g} K" + ("  (SIMULATED)" if SIMULATE else ""), transform=ax.transAxes, ha="right", fontsize=9)
    fig.tight_layout()
    if save:
        fig.savefig(save, dpi=300)
    plt.show()
    word = lambda x: "掃到 I_MAX 都沒有跳" if not np.isfinite(x) else f"{x*1e6:.4g} uA"
    print(f"I_c+ = {word(Ic[+1])}，|I_c-| = {word(Ic[-1])}；往回走：I_r+ = {word(Ir[+1])}，|I_r-| = {word(Ir[-1])}")
    if np.isfinite([Ic[+1], Ic[-1]]).all():
        lo, hi = sorted(Ic.values())
        print(f"方波用的電流要在 {lo*1e6:.4g} ~ {hi*1e6:.4g} uA 中間" + (f"；現在定的是 {AT['I']*1e6:.4g} uA" if AT["I"] else ""))


if I_b is not None and not 0 < I_b <= I_MAX:
    raise ValueError("I_b 要大於 0，而且不能超過 I_MAX；不知道就寫 None")
_title = lambda B: f"T = {T_K} K, B = {B} mT" + ("  (SIMULATED)" if SIMULATE else "")
if SIMULATE:
    initialise_or_create_database_at("switching_simulated.db")
    SRC, V_DC, V_LI, FIELD = _simulated()
    print("模擬：存在 switching_simulated.db。要換成真的：SIMULATE = False、重跑你開資料庫的那一格，再跑 ① ②")
else:
    _use_database()
    SRC, V_DC, FIELD = @SRC@, @VOLT@, _find_field()   # 你的初始化裡的名稱
    V_LI = meas_voltage_Lockin1 if USE_LOCKIN else None
METERS = [V_DC] + ([V_LI] if USE_LOCKIN else [])
CODE = "@VER@"
print("✓ @VER@ 準備好了")
'''


def _num(x):
    """寫進程式的數字：750e-6、0.02。"""
    if x is None:
        return "None"
    x = float(x)
    if x and abs(x) <= 1e-3:
        for e in (-6, -9, -12):
            if abs(x) >= 0.999 * 10.0 ** e:
                return f"{x / 10.0 ** e:.6g}e{e}"
    return f"{x:.6g}"


def _mT(B):
    return f"{1e3 * B:.4g}"


USUAL = "appl_current, meas_voltage_K2, magnet_y.field"          # 實驗室 notebook 的寫法：電流源、電壓表、磁場


def names(text):
    """「電流源, 電壓表, 磁場」在 notebook 裡的名稱 → 要換掉的字；看不懂 → ValueError。"""
    got = [x.strip() for x in str(text or USUAL).replace("，", ",").split(",") if x.strip()]
    if len(got) != 3 or not all(re.fullmatch(r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)*", x) for x in got):
        raise ValueError(f"notebook 裡的名稱要三個，用逗號分開：{USUAL}")
    src, volt, fld = got
    m = re.search(r"(?:^|_)([xyz])(?:$|[._])", fld)
    axis = m.group(1) if m else "y"
    return {"@SRC@": src, "@VOLT@": volt, "@FIELDVAR@": fld, "@MAGNET@": fld.split(".")[0], "@FIELD@": f"{axis}_field", "@AXIS@": f"B{axis}"}


def settings(spec, T=None):
    """「① 設定」那一格。"""
    top, way = spec["top"], spec["from"] is not None
    text = f"""# ① 設定：要改只改這一格，改完 ① ② 都要再跑一次
SIMULATE  = False        # False = 真的量；True = 模擬，不碰儀器
DB        = ""           # 空白 = 你現在在用的資料庫，編號接著往下；要換就貼 .db 的完整路徑
CONTACTS  = {json.dumps(spec['label'] or 'I+_, V+_, V-_, I-_', ensure_ascii=False)}
T_K       = {_num(T) if T is not None else '0.0'}          # 溫度 (K)，只寫進名稱{'' if T is not None else '：記得填'}

I_b       = {_num(spec['amp'])}       # 方波想用的電流 (A)：找到的範圍裡有它就用它，沒有（或 None）就用正中間
I_MAX     = {_num(top)}       # 方波、IV 最大到這裡 (A)
I_WASH    = {_num(spec['wash'])}      # 每個磁場先正、負各掃到這裡一次，洗掉卡住的磁通；None = 不洗。要掃過更上面 bulk 的那一跳才洗得掉
B_FROM    = {_mT(spec['from']) if way else 'None'}          # 每次都先到這裡再走上來 (mT)，和你的 2D 一樣；None = 不先走
B_TOP     = {_mT(max(abs(b) for b in ends(spec)) * 1.05)}          # 磁場超過這個 (mT) 就不走
SET_FIELD = True         # True = 程式用你的 @FIELDVAR@ 走磁場；False = 你自己設好，程式只檢查有沒有到

# 找電流
FINE_FROM = {_num(spec['start'])}       # 從多少開始試 (A)：要比 Ic 小
STEP      = {_num(spec['step'])}        # 一格多少 (A)；定電流的時候再細一點（0.4 格）

# 方波
CYCLES    = {spec['cycles']}           # 切幾輪：論文那種圖 20，要說很可靠就 100
HOLD      = {_num(spec['hold'])}            # 每一邊停多久 (s)
POINTS    = {spec['points']}           # 每一邊讀幾次：+I 讀完、換 -I，一直交替
WAIT      = {_num(spec['wait'])}          # 加電流後等多久才讀 (s)；用 lock-in 要大於時間常數的 5 倍

# 其他，通常不用動
REPEAT    = {spec['ivs'] or 4}            # iv()（負的翻上來、取平均）：正、負各掃幾次（分析軟體至少要 4 對才下結論）
COARSE, FINE = {_num(2 * spec['step'])}, {_num(spec['fine'])}   # IV 前面、後面一格多少 (A)
IV_WAIT   = {_num(spec['iv_wait'])}         # IV、洗磁通每一點等多久 (s)；用 lock-in 要加長
REST      = {_num(spec['rest'])}          # 每次換方向前，在 0 停多久 (s)
B_WAIT    = {_num(spec['b_wait'])}           # 磁場到了之後再等多久 (s)
V_TH      = {_num(spec['v_th'] or 1e-4)}       # 電壓超過多少算有電阻 (V)：要比雜訊大很多、比跳起來的電壓小
RAMP      = {_num(float(f'{top / 15:.3g}'))}        # 電流回 0、換方向時一次走多少 (A)
USE_LOCKIN, I_AC = False, 1e-6   # True = 同時記 meas_voltage_Lockin1；I_AC = 交流電流 (A)
"""
    return re.sub(r"(?m)^(?!CONTACTS)(\w.*?\S) +# ", lambda m: f"{m.group(1):<24} # ", text)      # 說明對齊


def ends(spec):
    """會走到的每一個磁場（上限用）。"""
    return [b for f in spec["fields"] for b in (f if isinstance(f, (tuple, list)) else (f,))] + ([spec["from"]] if spec["from"] is not None else [])


def build(spec, called=USUAL, T=None):
    """整理好的 spec（square.check）→ .ipynb 的文字。"""
    cells, swap, num = [], dict(names(called), **{"@VER@": VERSION}), "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳㉑㉒㉓㉔㉕㉖㉗㉘㉙㉚㉛㉜㉝㉞㉟㊱㊲㊳㊴"
    guard = 'if globals().get("CODE") != "@VER@": raise RuntimeError("Jupyter 裡還是舊的程式：先跑 @VER@ 的 ① ②")\n'

    def put(kind, text):
        cell = {"cell_type": kind, "id": f"c{len(cells)}", "metadata": {}, "source": text.rstrip("\n").splitlines(True)}
        cells.append(cell if kind == "markdown" else dict(cell, execution_count=None, outputs=[]))

    def code(k, text, check=True):
        put("code", f"# ━━━━━ @VER@ ━━━━━ {num[k]}\n" + (guard if check else "") + text)
    put("markdown", "# 方波（±I 輪流切換）　@VER@\n\n先跑你平常的初始化，再從 ① 一格一格往下跑，看到 ✓ 再跑下一格。\n\n"
                    "每一格第一行都有 @VER@，不是 @VER@ 的就是舊的；② 跑完要看到「@VER@ 準備好了」。\n\n"
                    "每個磁場三格：直接用方波找多少電流只有一邊有電阻（寫一段磁場就連磁場一起找）→ 量方波（電流、電壓兩個軸的那種圖）→ IV 圖（負的不翻、有往回走）。③ 之後都會真的動儀器；① ② 不會。\n")
    put("markdown", "## ① 設定")
    code(0, settings(spec, T), False)
    put("markdown", "## ② 準備（不用改）")
    code(1, SETUP, False)
    k, wash = 2, "先洗掉，再" if spec["wash"] else ""
    for n, f in enumerate(spec["fields"], 1):
        find = isinstance(f, (tuple, list))
        where = f"{_mT(f[0])} ~ {_mT(f[1])} mT" if find else f"{_mT(f)} mT"
        put("markdown", f"---\n# 第 {n} 個磁場：{where}\n## {num[k]} {'找磁場和電流' if find else '走磁場、找電流'}")
        code(k, f"# {where}{'，每 ' + _mT(spec['find_step']) + ' mT 一個' if find else ''}：{wash}從小到大試方波。最後要看到 ✓，才跑 {num[k + 1]}\n"
             + (f"find({_mT(f[0])}, {_mT(f[1])}, {_mT(spec['find_step'])})" if find else f"at({_mT(f)})"))
        put("markdown", f"## {num[k + 1]} 量方波")
        code(k + 1, f"# 用 {num[k]} 找到的磁場和電流。量完電流回 0，磁場停在這裡\nsquare()")
        put("markdown", f"## {num[k + 2]} IV 圖")
        code(k + 2, "# 方波量完再跑：掃 IV 會改變樣品的狀態。紅、綠 = 往外掃，灰 = 往回走。想要負的翻上來、正負各掃幾條取平均：iv()\niv_loop()")
        k += 3
    put("markdown", f"---\n## {num[k]} 只畫圖：量過的方波")
    code(k, "# 不動儀器。None = 最後一筆；要畫別筆就寫編號，要存檔：paper(編號, \"square_wave.pdf\")\npaper(None)")
    text = json.dumps({"cells": cells, "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"}, "language_info": {"name": "python"}},
                       "nbformat": 4, "nbformat_minor": 5}, ensure_ascii=False, indent=1)
    for a, b in swap.items():
        text = text.replace(a, b)
    return text
