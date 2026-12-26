"""發佈前自我測試：python -m lta selftest（publish.bat 上傳前會自動執行）。

用程式產生的假資料（不需要、也不會碰到你的真實資料）檢查：
  1. 所有程式檔沒有語法錯誤、都能載入
  2. 每個分析功能都能算、能畫（含背景計算的路徑）
  3. 批次分析能跑
  4. 軟體視窗能開啟，並實際畫幾張圖（電腦有 Tk 時）
任何一項失敗 → 回傳失敗，publish 不會上傳。
"""
from __future__ import annotations

import compileall
import gc
import json
import logging
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import traceback

import numpy as np

from .gui.launcher import TOOL_ROOT
from .core import testtiming as TT
from .core import tmpfiles as TMP

TEMPS = [1.6, 1.8, 2.0, 2.2, 2.4, 2.6, 2.8]
CONTACTS = "I+_1, V+_2, V-_3, I-_4"         # 虛構（同 lta/core/fakevalues.py）


# ---------------------------------------------------------------------------
# 假資料
# ---------------------------------------------------------------------------
def _interp(T, table):
    Ts = sorted(table)
    return float(np.interp(T, Ts, [table[t] for t in Ts]))


def transitions_at(T):
    """假樣品在溫度 T 的轉折位置（μA），大致仿照真實樣品，讓預設的轉折線設定找得到。"""
    return {
        "outer -": -860 + 170 * (T - 1.6) ** 1.6,
        "inner -": _interp(T, {1.6: -500, 1.9: -460, 2.1: -380, 2.3: -280, 2.5: -190, 2.8: -80}),
        "center -": -150 + 110 * (T - 1.6),
        "center +": _interp(T, {1.6: 225, 1.8: 240, 1.9: 150, 2.1: 95, 2.3: 50, 2.6: 20, 2.8: 12}),
        "inner +": _interp(T, {1.6: 530, 1.8: 430, 2.0: 320, 2.2: 230, 2.4: 155, 2.6: 125, 2.8: 120}),
        "outer +": 930 - 180 * (T - 1.6) ** 1.6,
    }


def edges_table():
    rows = []
    for T in TEMPS:
        tr = transitions_at(T)
        rows.append(f"{T}: {tr['outer -'] - 20:.0f}, {tr['outer +'] + 20:.0f}")
    return "; ".join(rows)


def iv_curve(T, rng, n=1001):
    """電流偏壓 IV：dV/dI 在各轉折往外一階一階變大（log 上是台階）。"""
    I_uA = np.linspace(-1000, 1000, n)
    tr = transitions_at(T)
    r = np.full(n, 0.01)
    for name, val in (("center", 0.05), ("inner", 0.3), ("outer", 2.0)):
        r[(I_uA < tr[f"{name} -"]) | (I_uA > tr[f"{name} +"])] = val
    dI = np.diff(I_uA) * 1e-6
    V = np.concatenate([[0.0], np.cumsum(0.5 * (r[1:] + r[:-1]) * dI)])
    V -= np.interp(0.0, I_uA, V)
    V += rng.normal(0, 2e-10, n)
    return I_uA * 1e-6, V


def fake_guid(path, run_id):
    """合成資料的 qcodes GUID（同一個檔名、同一個 run 每次都一樣；格式和 qcodes 一樣是 UUID）。"""
    import uuid
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"lta-selftest/{os.path.basename(str(path))}/{int(run_id)}"))


def make_db(path, seed=0, extra=None):
    """產生一個 qcodes 格式的小資料庫（IV × 溫度、VI、IV vs By 色圖）。
    extra(add, rng)：接在後面再加資料（範例資料庫用，gui/demo_extra.py）；測試不給，run 編號不變。"""
    rng = np.random.default_rng(seed)
    con = sqlite3.connect(path)
    con.executescript("""
        create table experiments (exp_id INTEGER PRIMARY KEY, name TEXT, sample_name TEXT, start_time INTEGER,
                                  end_time INTEGER, run_counter INTEGER, format_string TEXT);
        create table runs (run_id INTEGER PRIMARY KEY, exp_id INTEGER, name TEXT, result_table_name TEXT,
                           result_counter INTEGER, run_timestamp INTEGER, completed_timestamp INTEGER,
                           is_completed BOOL, parameters TEXT, guid TEXT, run_description TEXT,
                           snapshot TEXT, captured_run_id INTEGER, captured_counter INTEGER,
                           parent_datasets TEXT);   -- qcodes 0.38 的 runs 欄位
    """)
    t0 = time.time() - 86400
    run_id = 0

    def add(kind, sample, specs, columns, data):
        nonlocal run_id
        run_id += 1
        con.execute("insert into experiments (exp_id, name, sample_name, run_counter, format_string) "
                    "values (?, ?, ?, 1, '{}-{}-{}')", (run_id, kind, sample))
        table = f"results-{run_id}-1"
        desc = {"version": 3, "interdependencies": {"paramspecs": [
            {"name": n, "paramtype": "numeric", "label": n, "unit": u, "inferred_from": [], "depends_on": d}
            for n, u, d in specs]}}
        con.execute(f'create table "{table}" (id INTEGER PRIMARY KEY, '
                    + ", ".join(f'"{c}" numeric' for c in columns) + ")")
        con.executemany(f'insert into "{table}" ({", ".join(chr(34) + c + chr(34) for c in columns)}) values '
                        f'({", ".join("?" * len(columns))})', [tuple(None if x is None else float(x) for x in row) for row in data])
        from .core import snapshot as _SNP              # 假的儀器設定（測試「ⓘ 量測時的儀器設定」；不是真的儀器）
        con.execute("insert into runs (run_id, exp_id, name, result_table_name, result_counter, run_timestamp, "
                    "completed_timestamp, is_completed, parameters, run_description, guid, captured_run_id, "
                    "captured_counter, snapshot) values (?,?,?,?,?,?,?,1,?,?,?,?,?,?)",
                    (run_id, run_id, "results", table, len(data), t0 + 60 * run_id, t0 + 60 * run_id + 30,
                     ",".join(columns), json.dumps(desc), fake_guid(path, run_id), run_id, run_id,
                     _SNP.dumps(_SNP.fake(run_id))))
        return run_id

    iv_spec = [("appl_current", "A", []), ("meas_voltage_K2", "V", ["appl_current"])]
    iv_runs = []
    for T in TEMPS:
        I, V = iv_curve(T, rng)
        iv_runs.append(add("IV", f"IV_{CONTACTS}, T_{T}K", iv_spec, ["appl_current", "meas_voltage_K2"],
                           np.column_stack([I, V])))
    # 電壓偏壓 VI（電阻 2 kΩ）
    Vb = np.linspace(-5e-3, 5e-3, 201)
    vi = add("VI", "VI_I_20, V_46", [("appl_voltage", "V", []), ("meas_current", "A", ["appl_voltage"])],
             ["appl_voltage", "meas_current"], np.column_stack([Vb, Vb / 2000 + rng.normal(0, 1e-9, Vb.size)]))
    # 2D：IV vs By（Ic 在 B0 = 2 mT 最大）
    B = np.linspace(-0.008, 0.012, 41)
    Ib = np.linspace(-1.5e-3, 1.5e-3, 151)
    rows = []
    for b in B:
        ic = 1.2e-3 * abs(np.sinc((b - 0.002) / 0.006)) + 0.1e-3
        for i in Ib:
            v = 0.0 if abs(i) < ic else np.sign(i) * (1e-3 + 2.0 * (abs(i) - ic))
            rows.append((b, i, v + rng.normal(0, 1e-8)))
    by = add("IV vs By", f"IV_vs_By_{CONTACTS}, T_1.6K",
             [("y_field", "T", []), ("appl_current", "A", []), ("meas_voltage_K2", "V", ["y_field", "appl_current"])],
             ["y_field", "appl_current", "meas_voltage_K2"], rows)
    # 2D：IV vs 閘極。和真實量測一樣，每個閘極電壓另外記一次溫度（存在不同列、其他欄位是空的），
    # 另外有一個沒接的 K1（整欄空白）→ 讀檔要用 meas_voltage_K2 自己的那幾列
    gate_rows, last = [], None
    for g, i, v in gate_map(rng):
        if g != last:
            gate_rows.append((1.6, g, None, None, None))
            last = g
        gate_rows.append((None, g, i, None, v))
    gate = add("IV vs TG", f"IV_vs_TG_{CONTACTS}, T_1.6K",
               [("meas_temperature", "K", ["appl_TG"]), ("appl_TG", "V", []), ("appl_current", "A", []),
                ("meas_voltage_K1", "V", ["appl_TG", "appl_current"]),
                ("meas_voltage_K2", "V", ["appl_TG", "appl_current"])],
               ["meas_temperature", "appl_TG", "appl_current", "meas_voltage_K1", "meas_voltage_K2"], gate_rows)
    # 2D：另一個溫度的 IV vs By（跨 run 比較切線用）
    rows = []
    for b in B:
        ic = 0.8e-3 * abs(np.sinc((b - 0.002) / 0.006)) + 0.05e-3
        for i in Ib:
            v = 0.0 if abs(i) < ic else np.sign(i) * (1e-3 + 2.0 * (abs(i) - ic))
            rows.append((b, i, v + rng.normal(0, 1e-8)))
    by2 = add("IV vs By", f"IV_vs_By_{CONTACTS}, T_2.4K",
              [("y_field", "T", []), ("appl_current", "A", []), ("meas_voltage_K2", "V", ["y_field", "appl_current"])],
              ["y_field", "appl_current", "meas_voltage_K2"], rows)
    # 1D：FET 轉移曲線（掃閘極 0 → 30 → 0 V、量電流；回程 Vth 大 1 V = 遲滯）
    fet_spec = [("appl_TG7", "V", []), ("meas_current_K2", "A", ["appl_TG7"])]
    up = np.linspace(0, 30, 301)
    vg = np.concatenate([up, up[::-1][1:]])
    fet_runs = []
    for vds in (1.2, 0.6):
        i = np.concatenate([fet_current(up, 5.0, vds), fet_current(up[::-1][1:], 6.0, vds)])
        i = i + rng.normal(0, 2e-13, i.size)
        fet_runs.append(add("Id-Vg", f"Transfer_I_37, V_38, V_{vds}V, T_1.6K", fet_spec,
                            ["appl_TG7", "meas_current_K2"], np.column_stack([vg, i])))
    # 2D：V_ds × V_g（2 點 FET，施加電壓量電流）
    vmap_rows = []
    for g in np.linspace(0, 30, 31):
        for vds in np.linspace(-1, 1, 41):
            vmap_rows.append((g, vds, fet_current(np.array([g]), 5.0, vds)[0] + rng.normal(0, 2e-13)))
    vmap = add("Vds vs TG", "Vds_vs_TG_I_37, V_38, T_1.6K",
               [("appl_TG", "V", []), ("appl_voltage", "V", []), ("meas_current_K2", "A", ["appl_TG", "appl_voltage"])],
               ["appl_TG", "appl_voltage", "meas_current_K2"], vmap_rows)
    # 1D：TLM（R_c = 500 Ω、R_sheet = 1000 Ω/□、W = 2 μm、間距 2/4/6/8 μm）
    tlm_runs = []
    for (a, b), L in zip(TLM_PADS, TLM_L):
        R = 2 * 500 + 1000 * L / 2
        tlm_runs.append(add("VI", f"VI_I_{a}, V_{b}, T_1.6K",
                            [("appl_voltage", "V", []), ("meas_current", "A", ["appl_voltage"])],
                            ["appl_voltage", "meas_current"],
                            np.column_stack([Vb, Vb / R + rng.normal(0, 1e-10, Vb.size)])))
    # 2D：雙閘極 BG × TG（電場 × 電場），同時記 DC（K2）和 lock-in（Lockin1）兩個量測值；電荷中性線 V_t = −0.23·V_b − 0.4
    vbs, vts = np.linspace(-20, 20, 41), np.linspace(-15, 15, 61)
    dual_rows = []
    for gb in vbs:
        for gt in vts:
            r = 800 + 3000 / (1 + ((gt - (-0.23 * gb - 0.4)) / 1.2) ** 2)
            dual_rows.append((gb, gt, r * 4e-8 + rng.normal(0, 2e-6), r * 5e-10 * (1 + rng.normal(0, 0.01))))
    dual = add("IV_BG vs TG", f"IV_BG vs TG_{CONTACTS}, I=4e-8, BG_26, TG_10, T_1.6K",
               [("appl_BG", "V", []), ("appl_TG", "V", []), ("meas_voltage_K2", "V", ["appl_BG", "appl_TG"]),
                ("meas_voltage_Lockin1", "V", ["appl_BG", "appl_TG"])],
               ["appl_BG", "appl_TG", "meas_voltage_K2", "meas_voltage_Lockin1"], dual_rows)
    # 2D：R vs TG，底部閘極固定在 −24 … +24 V（名稱裡的 BG_26=…V）→ 中性點連成電荷中性線（斜率 −0.23）；
    # 峰值電阻沿著中性線以 V_b = 6 V 左右對稱（= D = 0）
    gate_bg = []
    for gb in (-24, -16, -8, 0, 8, 16, 24):
        rows = []
        hgt = 2000 + 2500 * ((gb - 6) / 15) ** 2
        for gt in np.linspace(-10, 10, 41):
            r = 800 + hgt / (1 + ((gt - (-0.23 * gb - 0.4)) / 1.0) ** 2)
            for i in np.linspace(-1e-7, 1e-7, 21):
                rows.append((gt, i, r * i + rng.normal(0, 2e-6)))
        gate_bg.append(add("IV vs TG", f"IV_vs_TG_{CONTACTS}, BG_26={gb}V, T_1.6K",
                           [("appl_TG", "V", []), ("appl_current", "A", []),
                            ("meas_voltage_K2", "V", ["appl_TG", "appl_current"])],
                           ["appl_TG", "appl_current", "meas_voltage_K2"], rows))
    more = extra(add, rng) if extra is not None else {}
    con.commit()
    con.close()
    with open(os.path.join(os.path.dirname(os.path.abspath(path)), "接線表.csv"), "w", encoding="utf-8-sig") as f:
        f.write("pad_a,pad_b,length_um,width_um\n")
        f.writelines(f"{a},{b},{L},2\n" for (a, b), L in zip(TLM_PADS, TLM_L))
    return dict(iv=iv_runs, vi=[vi], map=[by], gate=[gate], map2=[by, by2], fet=fet_runs, vmap=[vmap],
                tlm=tlm_runs, dual=[dual], gate_bg=gate_bg, **more)


TLM_PADS = [(37, 38), (38, 13), (13, 11), (11, 3)]
TLM_L = [2, 4, 6, 8]


def fet_current(vg, vth, vds, k=2e-8, ss=0.3, floor=1e-12):
    """假 n 型 FET：次臨界 10^((Vg−Vth)/SS)、導通後線性（softplus 平滑接起來），再加漏電流底。"""
    s = ss / np.log(10)
    x = (np.asarray(vg, float) - vth) / s
    soft = np.where(x > 30, x, np.log1p(np.exp(np.minimum(x, 30))))
    return k * vds * s * soft + floor * np.sign(vds)


def gate_ic(vg):
    """假樣品的切換電流 (A)：Vg ≈ −3 V 時最小，往兩邊變大（仿 TaS2 閘極量測）。"""
    return (2 + np.where(vg < -3, 10.5, 6.0) * np.abs(vg + 3)) * 1e-9


def gate_map(rng, vg=None, I=None):
    """2D：閘極電壓 × 電流 → 電壓（超導區 R ≈ 50 Ω，切換後 R_N ≈ 2 kΩ）。"""
    vg = np.linspace(-15, 15, 61) if vg is None else vg
    I = np.linspace(-150e-9, 150e-9, 121) if I is None else I
    rows = []
    for g in vg:
        ic = gate_ic(g)
        for i in I:
            v = 50 * i if abs(i) < ic else np.sign(i) * (50 * ic + 2000 * (abs(i) - ic) + 20e-6)
            rows.append((g, i, v + rng.normal(0, 2e-7)))
    return rows


def make_big_db(path, n_iv=60, n_pts=2001, n_maps=3, map_shape=(201, 401), seed=1):
    """效能測試用的大資料庫：60 筆 2001 點的 IV ＋ 3 張 201 × 401 的磁場色圖（約 24 萬點）。"""
    rng = np.random.default_rng(seed)
    con = sqlite3.connect(path)
    con.executescript("""
        create table experiments (exp_id INTEGER PRIMARY KEY, name TEXT, sample_name TEXT, start_time INTEGER,
                                  end_time INTEGER, run_counter INTEGER, format_string TEXT);
        create table runs (run_id INTEGER PRIMARY KEY, exp_id INTEGER, name TEXT, result_table_name TEXT,
                           result_counter INTEGER, run_timestamp INTEGER, completed_timestamp INTEGER,
                           is_completed BOOL, parameters TEXT, guid TEXT, run_description TEXT,
                           snapshot TEXT, captured_run_id INTEGER, captured_counter INTEGER,
                           parent_datasets TEXT);   -- qcodes 0.38 的 runs 欄位
    """)
    t0 = time.time() - 86400

    def add(rid, kind, sample, specs, columns, data):
        con.execute("insert into experiments (exp_id, name, sample_name, run_counter, format_string) "
                    "values (?, ?, ?, 1, '{}-{}-{}')", (rid, kind, sample))
        table = f"results-{rid}-1"
        desc = {"version": 3, "interdependencies": {"paramspecs": [
            {"name": n, "paramtype": "numeric", "label": n, "unit": u, "inferred_from": [], "depends_on": d}
            for n, u, d in specs]}}
        con.execute(f'create table "{table}" (id INTEGER PRIMARY KEY, '
                    + ", ".join(f'"{c}" numeric' for c in columns) + ")")
        con.executemany(f'insert into "{table}" ({", ".join(chr(34) + c + chr(34) for c in columns)}) values '
                        f'({", ".join("?" * len(columns))})', map(tuple, np.asarray(data, float).tolist()))
        con.execute("insert into runs (run_id, exp_id, name, result_table_name, result_counter, run_timestamp, "
                    "completed_timestamp, is_completed, parameters, run_description, guid, captured_run_id, "
                    "captured_counter) values (?,?,?,?,?,?,?,1,?,?,?,?,?)",
                    (rid, rid, "results", table, len(data), t0 + 60 * rid, t0 + 60 * rid + 30,
                     ",".join(columns), json.dumps(desc), fake_guid(path, rid), rid, rid))
    iv_spec = [("appl_current", "A", []), ("meas_voltage_K2", "V", ["appl_current"])]
    rid = 0
    for k in range(n_iv):
        T = round(1.6 + 0.05 * k, 2)
        I, V = iv_curve(min(T, 3.4), rng, n=n_pts)
        rid += 1
        add(rid, "IV", f"IV_{CONTACTS}, T_{T}K", iv_spec, ["appl_current", "meas_voltage_K2"], np.column_stack([I, V]))
    nb, ni = map_shape
    B = np.linspace(-0.01, 0.01, nb)
    Ib = np.linspace(-1.5e-3, 1.5e-3, ni)
    BB, II = np.meshgrid(B, Ib, indexing="ij")
    ic = 1.2e-3 * np.abs(np.sinc(BB / 0.006)) + 0.1e-3
    VV = np.where(np.abs(II) < ic, 0.0, np.sign(II) * (1e-3 + 2.0 * (np.abs(II) - ic)))
    for m in range(n_maps):
        rid += 1
        rows = np.column_stack([BB.ravel(), II.ravel(), VV.ravel() + rng.normal(0, 1e-8, VV.size)])
        add(rid, "IV vs By", f"IV_vs_By_{CONTACTS}, T_1.6K",
            [("y_field", "T", []), ("appl_current", "A", []), ("meas_voltage_K2", "V", ["y_field", "appl_current"])],
            ["y_field", "appl_current", "meas_voltage_K2"], rows)
    con.commit()
    con.close()
    return rid


# 效能預算（秒）：大約是開發電腦實測的 8–10 倍（CI 的電腦比較慢、也會有起伏），
# 明顯變慢（例如不小心把 imshow 換回 pcolormesh、或每條線重算好幾次）才會失敗
PERF_BUDGET = {"開檔（列出 run）": 1.5, "讀取全部資料": 3.0, "算範圍與掃描方向": 1.5,
               "1D 疊圖 60 條": 3.0, "1D 微分 60 條": 3.5, "2D 微分色圖 201×401": 2.5}


def perf_check(log=print):
    import tempfile
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from .core.db import QDB, compute_ranges
    from .core.cache import RunCache
    from .core.registry import load_analyses, defaults_for, Item
    tmp = TMP.mkdtemp(prefix="lta_perf_")
    try:
        path = os.path.join(tmp, "perf_2026-01-01_01.db")
        n = make_big_db(path)
        times = {}

        def timed(name, fn):
            t = time.time()
            out = fn()
            times[name] = time.time() - t
            return out
        db = QDB(path)
        runs = timed("開檔（列出 run）", db.runs)
        assert len(runs) == n
        dss = timed("讀取全部資料", lambda: {r.run_id: db.load(r.run_id) for r in runs})
        timed("算範圍與掃描方向", lambda: [compute_ranges(d) for d in dss.values()])
        reg = {a.name: a for lst in load_analyses().values() for a in lst}

        def render(name, ids):
            a = reg[name]
            items = [Item(dss[i], f"run {i}", "C0") for i in ids]
            p = defaults_for(a, items)
            fig = Figure(figsize=(10, 6))
            FigureCanvasAgg(fig)
            if a.compute is not None:
                p = dict(p)
                p["_data"] = a.compute(items, dict(p), lambda *x: None)
            a.func(fig, items, p)
            fig.canvas.draw()
        iv_ids = [r.run_id for r in runs if not r.is_2d]
        map_id = next(r.run_id for r in runs if r.is_2d)
        timed("1D 疊圖 60 條", lambda: render("曲線（IV / VI）", iv_ids))
        timed("1D 微分 60 條", lambda: render("微分 dV/dI · dI/dV", iv_ids))
        timed("2D 微分色圖 201×401", lambda: render("色圖（微分 dZ/dF）+ 點擊切線", [map_id]))
        # 記憶體上限：快取放不下時要丟掉舊的，不能無限長大
        cache = RunCache(budget=5 * 1024 ** 2)
        for rid, d in dss.items():
            cache[rid] = d
        assert cache.total <= cache.budget, cache.usage_text()
        slow = [f"{k} {v:.2f} s（上限 {PERF_BUDGET[k]} s）" for k, v in times.items() if v > PERF_BUDGET[k]]
        log("      " + "；".join(f"{k} {v:.2f}s" for k, v in times.items()))
        assert not slow, "比效能預算慢：" + "、".join(slow)
        return f"{n} 筆（含 3 張 201×401 色圖），全部在效能預算內；記憶體快取 5 MB 上限有遵守"
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# 測試
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------------------------- 花多久、還要多久
# 計時本身在 core/testtiming.py（和 Magic Tool 共用）。
_ETA = TT.new_state()


STUCK_S = 180                                       # 同一段這麼久沒有進到下一段 → 印出停在哪一行（v2.164.0）


def _watch(label=None):
    """卡住時看得出停在哪：同一段超過 STUCK_S 秒，把每個執行緒正在跑的那一行印到 stderr（之後每 STUCK_S 秒一次）。
    以前卡住只會等到雲端 18 分鐘的時限被切掉，紀錄裡什麼都沒有。label=None：關掉。"""
    import faulthandler
    try:
        faulthandler.cancel_dump_traceback_later()
        if label is not None:
            faulthandler.dump_traceback_later(STUCK_S, repeat=True, file=sys.__stderr__)
            if os.environ.get("GITHUB_ACTIONS"):
                print(f"[{time.strftime('%H:%M:%S')}] {label}", file=sys.__stderr__, flush=True)
    except (AttributeError, ValueError, OSError, RuntimeError):
        pass                                         # 沒有主控台（pythonw）


_STABLE = {"app": None, "bad": []}                  # 每一段開始時檢查排版會不會自己觸發自己（v2.164.0）


def _head_again(app):
    """圖上方那幾列排好之後再排一次：什麼都不能動。會動 = 自己觸發自己，在 Mac、慢的電腦上會整個卡住
    （v2.164.0：開著「⌫ 修 noise」時每排一次就整塊重排，Linux、Windows 排幾次會停，雲端的 Mac 停不下來）。回傳哪裡動了（空字串 = 沒有）。"""
    if app is None or getattr(app, "_dead", True) or getattr(app, "_icon_row", None) is None:
        return ""
    n, old = [], app._relayout_head

    def where():
        out = []
        for name in ("fix_bar", "panel_strip", "compact_row", "cards_row", "aux_bar", "plot_hint"):
            w = getattr(app, name, None)
            m = w.winfo_manager() if w is not None else ""
            out.append((name, m, str(w.pack_info().get("in")) if m == "pack" else ""))
        return out + [str(g) for g, _r in app._icon_row.groups]
    try:
        app._place_bars()
        app._relayout_head = lambda: (n.append(1), old())[1]
        was = where()
        app._place_bars()
        now = where()
    finally:
        app.__dict__.pop("_relayout_head", None)
    if n:
        return f"再排一次又整塊重排了 {len(n)} 次"
    return "" if was == now else f"再排一次位置變了：{[(a, b) for a, b in zip(was, now) if a != b]}"


def _lap(label):
    """「軟體視窗：開啟並畫圖」這一大項裡分段計時：從這裡開始是下一段（看哪一段最慢）。"""
    TT.lap(_ETA, "gui:" + label, label)
    _watch(label)
    msg = _head_again(_STABLE["app"])
    if msg:
        _STABLE["bad"].append(f"「{label}」開始時：{msg}")


def _lap_end():
    TT.lap_end(_ETA)
    _watch()


def times_path(local=None, mode="gui"):
    """每一項花多久（上次整套跑的），用來算「預計還要幾分鐘」。放在真的 %LOCALAPPDATA%\\LowTempAnalysis（不是測試用的假資料夾）。"""
    if local:
        return os.path.join(local, "LowTempAnalysis", f"selftest_times_{mode}.json")
    from .core import paths as P                       # 沒有 %LOCALAPPDATA%（Mac）：和其他設定同一個資料夾
    return os.path.join(P.base_dir(env={}), f"selftest_times_{mode}.json")


def machine_speed(rounds=3):
    """這台電腦現在多快：固定的一小段計算（numpy 排序 + Python 迴圈）要幾毫秒，量幾次取最快的那次。"""
    best = float("inf")
    for _ in range(max(int(rounds), 1)):
        t = time.perf_counter()
        a = np.arange(120000, dtype=float)
        acc = 0.0
        for k in range(6):
            acc += float(np.sort(np.sin(a * (k + 1.0))).sum())
        for i in range(60000):
            acc += i * 0.5
        best = min(best, (time.perf_counter() - t) * 1000.0)
    return best


def speed_note(ms, path, keep=12):
    """v2.156.0（使用者電腦收 v2.154.0 那次：整套 18 分鐘才知道電腦在忙）：整套測試開始前先看電腦現在快不快。
    和這台電腦以前量到最快的比 → (慢幾倍, 要印的提醒或 None)，順便把這次記進去（只留最近 keep 次）。
    只提醒，不跳過、不放寬任何測試。紀錄讀不到、寫不進去就當作沒有以前的紀錄。"""
    hist = []
    try:
        with open(path, encoding="utf-8") as f:
            hist = [float(v) for v in json.load(f) if isinstance(v, (int, float)) and v > 0]
    except (OSError, ValueError, TypeError):
        hist = []
    factor = ms / min(hist) if hist else 1.0
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump((hist + [round(float(ms), 2)])[-int(keep):], f)
    except OSError:
        pass
    if factor < 2.0:
        return factor, None
    return factor, (f"⚠ 這台電腦現在比平常慢約 {factor:.1f} 倍（別的程式正在用 CPU）：整套測試會比平常久很多。"
                    "照跑也可以（不會因此跳過或放寬任何一項）；想快一點就按 Ctrl+C 停掉，關掉別的重的程式（或等它跑完）再收一次")


def item_names():
    """所有可以用 --only 挑的項目名稱（從這個檔案裡找 rep.check("…") 和 _lap("…")）。→ (項目, 開視窗那一大項裡的各段)"""
    with open(os.path.abspath(__file__), encoding="utf-8") as f:
        src = f.read()
    checks = [n for n in dict.fromkeys(re.findall(r'rep\.check\(\s*"([^"]+)"', src)) if n != "…"]
    laps = [n for n in dict.fromkeys(re.findall(r'_lap\("([^"]+)"\)', src)) if n != "…"]
    return checks, laps


def list_items(log=print, local=None):
    """python -m lta selftest --list：列出所有項目（上次整套跑過的話附上花多久），方便挑 --only 的關鍵字。"""
    checks, laps = item_names()
    hist = TT.load_times(times_path(local or os.environ.get("LOCALAPPDATA"), "gui"))
    for k in hist:                                     # 名字是程式組出來的（例如每個分析功能一項）：上次整套跑過才知道
        if k.startswith("check:") and k[6:] not in checks:
            checks.append(k[6:])
    took = lambda k: f"　上次 {TT.fmt_dur(hist[k])}" if k in hist else ""    # noqa: E731
    log("自我測試的項目（--only 用名稱裡的字，逗號分開）：")
    for n in checks:
        log(f"  · {n}{took('check:' + n)}")
    log("\n「軟體視窗：開啟並畫圖」裡的各段（--only 選到其中一段時，會跑整個開視窗的測試）：")
    for n in laps:
        log(f"  · {n}{took('gui:' + n)}")
    log("\n例：python -m lta selftest --only Telegram,暫存（載入模組、產生測試資料一定會跑；發佈前一定整套跑）")
    return checks, laps


class Report:
    """一項一項跑、記時間。only = 只跑名字含這些字的項目（開發途中只跑受影響的；發佈前一定整套跑）。"""

    def __init__(self, log, only=None):
        self.log = log
        self.fails = []
        self.only = [k.strip().lower() for k in (only or []) if k.strip()]
        self.skipped = []

    def wanted(self, name, also=()):
        return not self.only or any(k in n.lower() for k in self.only for n in (name, *also))

    def check(self, name, fn, always=False, also=()):
        """always=True：後面的項目要用到的準備工作（載入模組、產生測試資料），只跑某幾項時也一定跑。
        also = 這一項裡面各段的名字（--only 選到其中一段也算選到這一項）。"""
        if not always and not self.wanted(name, also):
            self.skipped.append(name)
            return True
        t = time.time()
        te = TT.begin(_ETA) if _ETA["on"] else None
        try:
            note = fn()
            self.log(f"  ✓ {name}（{time.time() - t:.1f} s）" + (f"　{note}" if note else ""))
            return True
        except Exception as e:
            self.fails.append((name, traceback.format_exc()))
            self.log(f"  ✗ {name}：{type(e).__name__}: {e}")
            return False
        finally:
            if te is not None:
                TT.lap_end(_ETA)
                TT.end(_ETA, "check:" + name, te, name)

    def summary(self):
        lines = TT.summary_lines(_ETA["rec"], 5) if _ETA["on"] else []
        if lines:
            self.log("")
            for ln in lines:
                self.log(ln)
        if self.skipped:
            self.log(f"（只跑名字含「{'、'.join(self.only)}」的項目；略過 {len(self.skipped)} 項。發佈前一定要整套跑）")


def overrides(a):
    """假資料用的參數（edge 依溫度、二次微分的猜測）。"""
    return {"edges": edges_table(), "d2_guess": "-0.86, -0.50, 0.53, 0.93", "zero_from": "inner: 2.6",
            "extra_zero_T": "3.2"}


def _items(db, ids):
    from matplotlib import colormaps
    from .core.registry import Item
    cm = colormaps["viridis"]
    return [Item(db.load(r), f"run {r}", cm(k / max(len(ids) - 1, 1))) for k, r in enumerate(ids)]


def run_analyses(db, runs, rep):
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from .core.registry import load_analyses, defaults_for
    reg = load_analyses()
    sets = {"1D": [("IV", runs["iv"]), ("VI", runs["vi"]), ("FET", runs.get("fet", [])), ("TLM", runs.get("tlm", []))],
            "2D": [("map", runs["map"]), ("gate", runs["gate"]), ("兩張磁場", runs.get("map2", [])),
                   ("Vds×Vg", runs.get("vmap", [])), ("雙閘極", runs.get("dual", []))]}
    for cat, lst in reg.items():
        for a in lst:
            for tag, ids in sets[cat]:
                if not ids:
                    continue
                items = _items(db, ids)
                if not all(a.accepts(it.info) for it in items):
                    continue
                if not a.multi:
                    items = items[:1]

                def go(a=a, items=items):
                    p = defaults_for(a)
                    p.update({k: v for k, v in overrides(a).items() if k in p})
                    if a.compute is not None:
                        p["_data"] = a.compute(items, dict(p), lambda k, n, t="": None)
                    fig = Figure(figsize=(11, 6.5), layout="constrained")
                    FigureCanvasAgg(fig)
                    res = a.func(fig, items, p)
                    fig.canvas.draw()
                    if res.on_click is not None:
                        ax = fig.axes[0]
                        from matplotlib.backend_bases import MouseEvent
                        bb = ax.bbox
                        res.on_click(MouseEvent("button_press_event", fig.canvas, bb.x0 + bb.width * .6,
                                                bb.y0 + bb.height * .5, button=1))
                    return f"{len(fig.axes)} 個座標軸"
                rep.check(f"{cat} {a.name}（{tag}）", go)


def _fraunhofer_map(Jfun, dB=1e-3, B0=0.2e-3, Ic0=10e-6, seed=1):
    """合成的 Fraunhofer V(B, I)：給定 J(x)（x 以 W 為單位）→ Ic(B) = |∫J e^{iβx}|。只用假資料。"""
    from .core import measurement as M
    rng = np.random.default_rng(seed)
    B = np.linspace(-6 * dB, 6 * dB, 241) + B0
    xg = np.linspace(-0.5, 0.5, 801)
    J = Jfun(xg)
    J = J / np.trapezoid(J, xg) * Ic0 if hasattr(np, "trapezoid") else J / np.trapz(J, xg) * Ic0
    beta = 2 * np.pi * (B - B0) / dB
    Ic = np.abs((J[None, :] * np.exp(1j * beta[:, None] * xg[None, :])).sum(axis=1) * (xg[1] - xg[0]))
    I = np.linspace(-15e-6, 15e-6, 401)
    S, F = np.meshgrid(B, I, indexing="ij")
    V = np.where(np.abs(F) > Ic[:, None], 100 * np.sign(F) * np.sqrt(np.maximum(F ** 2 - Ic[:, None] ** 2, 0)), 0)
    V = V + rng.normal(0, 1e-7, V.shape)
    return M.Map2D(M.Axis("y_field", "T", S), M.Axis("appl_current", "A", F), M.Axis("V", "V", V), "current_bias")


def check_fraunhofer():
    """合成的 sinc（加一點雜訊、中心偏移）→ 擬合要找回 ΔB、B₀；結果卡與面積換算。"""
    from .analysis2d._common import fraunhofer_fit, fraunhofer_report, _sinc_abs
    rng = np.random.default_rng(3)
    B = np.linspace(-20, 20, 161)                      # mT
    Ic = _sinc_abs(B, 1.2e-6, 0.8, 5.0) + rng.normal(0, 1e-8, B.size)
    f = fraunhofer_fit(B, Ic)
    assert f is not None, "擬合失敗"
    assert abs(f["dB"] - 5.0) < 0.1 and abs(f["B0"] - 0.8) < 0.1, (f["dB"], f["B0"])
    lines, cards = fraunhofer_report(f, 1e-3, "mT", 2.0, 0.2)
    A = 2.067833848e-15 / (f["dB"] * 1e-3) * 1e12
    assert abs(A - 0.4136) < 0.02 and any(c[0] == "F" for c in cards), (A, cards)
    f2 = fraunhofer_fit(B, Ic, -8, 8)                  # 只擬合中央 lobe
    assert f2 is not None and abs(f2["dB"] - 5.0) < 0.2 and f2["n"] < B.size
    # nA 等級的 Ic、μT 等級的 B（數量級差很多）：ΔB、B₀ 不能卡在初始猜測
    Bu = np.linspace(-800, 800, 81)                    # μT
    Iu = _sinc_abs(Bu, 60e-9, 37.0, 287.0) + rng.normal(0, 5e-10, Bu.size)
    f3 = fraunhofer_fit(Bu, Iu)
    assert f3 is not None and abs(f3["dB"] - 287.0) < 3 and abs(f3["B0"] - 37.0) < 3, (f3["dB"], f3["B0"])
    assert abs(f3["Ic0"] - 60e-9) < 2e-9, f3["Ic0"]


def _small_signal_map(Ic0=100e-9, dB=0.3e-3, B0=0.05e-3, seed=2, positive_only=False):
    """μV / nA 等級的合成 V(B, I)（像真實的小接面）：每一列背景電壓不同、Ic(B) = Ic₀|sinc|。只用假資料。"""
    from .core import measurement as M
    rng = np.random.default_rng(seed)
    B = np.linspace(-0.8e-3, 0.8e-3, 81)
    I = np.round(np.linspace(0 if positive_only else -150e-9, 150e-9, 151 if positive_only else 301), 12)
    Ic = Ic0 * np.abs(np.sinc((B - B0) / dB)) + 3e-9
    S, F = np.meshgrid(B, I, indexing="ij")
    V = np.where(np.abs(F) < Ic[:, None], 0.0, np.sign(F) * (0.3e-6 + 200 * (np.abs(F) - Ic[:, None])))
    V = V + rng.uniform(-2e-6, 2e-6, (len(B), 1)) + rng.normal(0, 3e-8, V.shape)
    return M.Map2D(M.Axis("y_field", "T", S), M.Axis("appl_current", "A", F), M.Axis("V", "V", V), "current_bias"), Ic


def check_threshold_too_high():
    """v2.150.0：電壓門檻設太高 → 提醒＋建議的門檻，對照已知答案（編的 Fraunhofer：Ic(B) = Ic0·|sinc|，知道每一列真正的 Ic）。
    Ic0 × 正常態電阻 = 1 mV、門檻 0.5 mV：谷和旁瓣量到的是「門檻 ÷ R」= Ic0 的一半左右，不是真正的 Ic。"""
    from .analysis2d import _common as C
    rng = np.random.default_rng(3)

    def make(kind="jump", Ic0=2e-6, Rn=500.0, noise=2e-6, Rsc=0.0, nB=161, nI=401, Imax=4e-6):
        B = np.linspace(-3, 3, nB)
        Ic = Ic0 * np.abs(np.sinc(B)) + 1e-9
        I = np.tile(np.linspace(-Imax, Imax, nI), (nB, 1))
        V = np.zeros_like(I)
        for k in range(nB):
            a = np.abs(I[k])
            up = np.sqrt(np.maximum(a ** 2 - Ic[k] ** 2, 0)) if kind == "rsj" else a
            V[k] = np.where(a > Ic[k], np.sign(I[k]) * Rn * up, Rsc * I[k])
        return I, V + rng.normal(0, noise, V.shape), Ic

    def run(thr_mV, **kw):
        I, V, Ic = make(**kw)
        p, n = C.ic_rows(I, V, C.IC_METHODS[0], thr_mV * 1e-3, 0, True, None, 0, False)
        return I, V, Ic, p, n, C.threshold_too_high(I, V, p, n, thr_mV * 1e-3)
    low = lambda Ic: Ic < 0.25 * 2e-6                       # 谷和旁瓣
    worst = 0.0
    for kind in ("jump", "rsj"):                            # 一下子跳起來的、圓滑的（RSJ）都要抓到
        I, V, Ic, p, n, got = run(0.5, kind=kind)
        before = float(np.nanmedian(np.abs(p - Ic)[low(Ic)])) / 2e-6
        assert before > 0.3, ("沒改之前谷的地方差很多（這個測試的前提）", before)
        assert got and got["moved"] > 0.5 * got["n"] and got["suggest"] < 0.2e-3 and got["suggest"] >= C.THR_NOISE * got["noise"], (kind, got)
        p2, _n2 = C.ic_rows(I, V, C.IC_METHODS[0], got["suggest"], 0, True, None, 0, False)
        after = float(np.nanmedian(np.abs(p2 - Ic)[low(Ic)])) / 2e-6
        assert after < 0.03 and not np.isnan(p2).any(), (kind, "照建議的門檻改完要對", after)
        worst = max(worst, after)
        line, act = C.threshold_note(I, V, p, n, 0.5)
        assert "可能太高" in line and act[0].startswith("門檻改成 ") and "mV" in act[0], (line, act)
    assert run(0.5, Rn=5000.0)[-1] is None, "Ic0·R = 10 mV：門檻 0.5 mV 沒問題（只有剛好在谷底的幾列差一點點），不提"
    assert run(0.05)[-1] is None, "門檻已經夠低：不提"
    assert run(0.5, noise=4e-5)[-1] is None, "雜訊大到門檻不能再低：不亂建議（那種資料要用斜率法）"
    I, V, Ic, p, n, got = run(0.5, Rsc=60.0)                 # 超導段有一點背景電阻：建議的門檻不能低到被背景爬過去
    assert got and not C.threshold_unusable(I, V, C.ic_rows(I, V, C.IC_METHODS[0], got["suggest"], 0, True, None, 0, False)[0], got["suggest"]), got
    assert C.threshold_note(I, V, np.full(len(p), np.nan), n, 0.5) == ("", None) and C.threshold_note(I[:, :1], V[:, :1], p, n, 0.5) == ("", None)
    # 功能裡：切換電流 Ic vs B、多筆 Ic(B) 疊圖都要提、給一鍵動作；照著改完就不再提
    from matplotlib.figure import Figure
    from .core import measurement as M
    from .core.registry import load_analyses, defaults_for
    from .analysis2d import switching as SW, ic_overlay as O

    class It:
        def __init__(self, rid, mm):
            self.run_id, self.label, self.color, self.T = rid, f"run {rid}", "C0", 0.05
            self.info, self._m = type("Info", (), {"exp_name": "IV_vs_By, T_50mK"})(), mm

        def map2d(self):
            return self._m

    class App:
        def set_params(self, vals, msg=""):
            self.got = (dict(vals), msg)

    def item(rid, **kw):
        I, V, _Ic = make(**kw)
        S = np.repeat(np.linspace(-3e-3, 3e-3, len(I))[:, None], I.shape[1], axis=1)
        return It(rid, M.Map2D(M.Axis("y_field", "T", S), M.Axis("appl_current", "A", I), M.Axis("V", "V", V), "current_bias"))
    reg = {a.name: a for lst in load_analyses().values() for a in lst}
    pS = defaults_for(reg["切換電流 Ic vs B（磁場）"])
    pS.update(fraun=False, check=False, thr=0.5)            # 自己填的門檻（v2.163.0 起預設是自動）
    res = SW.switching(Figure(figsize=(11, 6.5)), [item(1)], pS)
    act = [x for x in res.actions if x[0].startswith("門檻改成 ")]
    assert "可能太高" in res.text and len(act) == 1, (res.text[:400], [x[0] for x in res.actions])
    app = App()
    act[0][1](app)
    assert set(app.got[0]) == {"thr"} and 0 < float(app.got[0]["thr"]) < float(pS["thr"]) and "Ctrl+Z" in app.got[1], app.got
    before = float(res.cards[0][1].split()[0])
    pS2 = dict(pS, thr=float(app.got[0]["thr"]))
    res2 = SW.switching(Figure(figsize=(11, 6.5)), [item(1)], pS2)
    assert "可能太高" not in res2.text and not [x for x in res2.actions if x[0].startswith("門檻改成 ")], res2.text[:400]
    assert abs(float(res2.cards[0][1].split()[0]) / before - 1) < 0.05, ("最大的 Ic 幾乎不變（變的是 Ic 小的地方）", res.cards, res2.cards)
    assert "可能太高" not in SW.switching(Figure(figsize=(11, 6.5)), [item(1, Rn=5000.0)], pS).text
    # v2.152.0：受影響的列在 Ic 圖上畫成空心（圖例多一項），改完就沒有；Ic vs Vg 也接同一個檢查（門檻的單位是 μV）
    f1 = Figure(figsize=(11, 6.5))
    SW.switching(f1, [item(1)], pS)
    hol = [ln_ for ax_ in f1.axes for ln_ in ax_.get_lines() if ln_.get_label() == "跟著門檻走（偏大）"]
    assert len(hol) == 1 and hol[0].get_markerfacecolor() == "white" and len(hol[0].get_xdata()) > 20, hol
    assert any(t_.get_text() == "跟著門檻走（偏大）" for t_ in hol[0].axes.get_legend().get_texts())
    f2 = Figure(figsize=(11, 6.5))
    SW.switching(f2, [item(1)], pS2)
    assert not [ln_ for ax_ in f2.axes for ln_ in ax_.get_lines() if ln_.get_label() == "跟著門檻走（偏大）"]
    # v2.153.0：雜訊大到門檻不能再降（「減半」的判斷做不了）→ 說哪一段不能信、沒有一鍵改、不建議斜率法；該安靜的時候安靜
    for kind in ("jump", "rsj"):
        I, V, Ic, p, n, got = run(0.5, kind=kind, noise=4e-5)
        fl = C.threshold_floor(I, V, p, n, 0.5e-3)
        assert got is None and fl and abs(fl["floor"] / 1e-6 - 1) < 0.05 and abs(fl["rn"] / 500 - 1) < 0.05 and fl["at"] > 0.6 * fl["n"], (kind, fl)
        ln_, act_, rows_ = C.threshold_check(I, V, p, n, 0.5)
        assert "不能再降" in ln_ and "不建議換" in ln_ and act_ is None and len(rows_) == fl["at"], ln_
        assert set(np.flatnonzero(Ic < 0.4e-6)) <= set(rows_), "真正的 Ic 很小的列都要標到"
    I, V, Ic, p, n, got = run(0.5, noise=1e-4, Rn=5000.0)
    assert got is None and C.threshold_floor(I, V, p, n, 0.5e-3) is None, "門檻 ÷ R 只有最大 Ic 的 5 %：不提"
    I, V, Ic, p, n, got = run(0.5)
    assert got and C.threshold_floor(I, V, p, n, 0.5e-3) is None, "門檻還能降的時候是另一個提醒（有一鍵改）"
    rN = SW.switching(Figure(figsize=(11, 6.5)), [item(1, noise=4e-5)], pS)
    assert "不能再降" in rN.text and not [x for x in rN.actions if x[0].startswith("門檻改成 ")], rN.text[:300]
    from .analysis2d import gate as G
    aG = reg["Ic vs Vg（切換電流）"]

    class ItG(It):
        def __init__(self, rid, mm):
            It.__init__(self, rid, mm)
            self.info = type("Info", (), {"exp_name": "IV_vs_Vg, T_50mK", "mode_short": "Vg×I→V"})()

    def gitem(**kw):
        I, V, _Ic = make(**kw)
        Sg = np.repeat(np.linspace(-3, 3, len(I))[:, None], I.shape[1], axis=1)
        return ItG(2, M.Map2D(M.Axis("appl_TG", "V", Sg), M.Axis("appl_current", "A", I), M.Axis("V", "V", V), "current_bias"))
    pG = defaults_for(aG)
    pG.update(method=G.METHODS[1], thr_uV=500.0)
    fg = Figure(figsize=(11, 6.5))
    rg_ = G.ic_vs_gate(fg, [gitem()], pG)
    actG = [x for x in (rg_.actions or []) if x[0].startswith("門檻改成 ")]
    assert "可能太高" in rg_.text and len(actG) == 1 and actG[0][0].endswith(" μV"), (rg_.text[-400:], rg_.actions)
    assert [ln_ for ax_ in fg.axes for ln_ in ax_.get_lines() if ln_.get_label() == "跟著門檻走（偏大）"]
    actG[0][1](app)
    assert set(app.got[0]) == {"thr_uV"} and 0 < float(app.got[0]["thr_uV"]) < 500, app.got
    rg2 = G.ic_vs_gate(Figure(figsize=(11, 6.5)), [gitem()], dict(pG, thr_uV=float(app.got[0]["thr_uV"])))
    assert "可能太高" not in rg2.text and not rg2.actions, rg2.text[-300:]
    assert "可能太高" not in G.ic_vs_gate(Figure(figsize=(11, 6.5)), [gitem()], dict(pG, method=G.METHODS[0])).text, "dV/dI 峰值法沒有門檻：不提"
    assert "可能太高" not in SW.switching(Figure(figsize=(11, 6.5)), [item(1)], dict(pS, ic_method=C.IC_METHODS[1])).text, "斜率法沒有門檻：不提"
    pO = defaults_for(reg["多筆 Ic(B) 疊圖（干涉圖案比較）"])
    pO.update(fraun=False, ic_method=C.IC_METHODS[0], thr=0.5)
    resO = O.ic_overlay(Figure(figsize=(11, 6.5)), [item(11), item(12, Rn=5000.0), item(13, kind="rsj")], pO)
    actO = [x for x in resO.actions if x[0].startswith("門檻改成 ")]
    assert "可能太高" in resO.text and "run 11" in resO.text and "run 13" in resO.text and "run 12（" not in resO.text and len(actO) == 1, resO.text[:500]
    actO[0][1](app)
    resO2 = O.ic_overlay(Figure(figsize=(11, 6.5)), [item(11), item(12, Rn=5000.0), item(13, kind="rsj")], dict(pO, thr=float(app.got[0]["thr"])))
    assert "可能太高" not in resO2.text, resO2.text[:500]
    return f"門檻 0.5 mV、Ic0·R = 1 mV：谷的地方原本差 Ic0 的三成以上，照建議的門檻改完差 {worst:.1%}；不該提的四種情況都沒提；兩個功能都有一鍵改"


def check_ic_slope_method():
    """不用門檻的切換電流（斜率變化最大）：μV / nA 小訊號要找得到、B₀ 要對；多筆 Ic(B) 疊圖、閘極圖例、逐筆擬合。"""
    from matplotlib.figure import Figure
    from .analysis2d import _common as C
    from .analysis2d import ic_overlay as O
    from .analysis2d import switching as SW
    from .core.registry import defaults_for, load_analyses
    m, Ic_true = _small_signal_map()
    I, V = m.fast.values, m.z.values
    p_, n_ = C.ic_rows(I, V, C.IC_METHODS[1], 0, 0, True, 5)
    big = Ic_true > 15e-9
    err = np.nanmedian(np.abs(p_[big] - Ic_true[big]))
    errn = np.nanmedian(np.abs(n_[big] - Ic_true[big]))
    assert err < 3e-9 and errn < 3e-9, (err, errn)
    t_, _ = C.ic_rows(I, V, C.IC_METHODS[0], 0.5e-3, 0, False)
    assert not np.isfinite(t_).any(), "0.5 mV 門檻對 μV 訊號應該找不到"
    b0, pk, _ = C.find_B0(m.slow.values, I, V, method=C.IC_METHODS[1], window=5)
    assert abs(b0 - 0.05e-3) < 0.04e-3 and abs(pk - 103e-9) < 6e-9, (b0, pk)
    # notebook 原本的做法（w = 1）也要能跑
    assert np.isfinite(C.slope_change_current(I[40], V[40], window=1))
    assert O.gate_text("IV_I+_17, V+_16, V-_28, I-_27, BG_26=20V, TG_10=-15V, By, T_50mk") == "BG=20V, TG=−15V"
    assert O.gate_text("IV_vs_By_I_1, T_1.6K") == ""

    class Info:
        def __init__(self, name):
            self.exp_name = name

    class It:
        def __init__(self, rid, name, mm):
            self.run_id, self.label, self.color, self.T = rid, f"run {rid}", "C0", 0.05
            self.info, self._m = Info(name), mm

        def map2d(self):
            return self._m
    reg = {a.name: a for lst in load_analyses().values() for a in lst}
    a = reg["切換電流 Ic vs B（磁場）"]
    p = defaults_for(a)
    p.update(ic_method=C.IC_METHODS[1], fraun=True, check=True)
    res = SW.switching(Figure(figsize=(11, 6.5)), [It(1, "x", m)], p)
    assert "斜率" in res.text and any("nA" in str(c[1]) for c in res.cards), (res.text[:300], res.cards)
    assert "ΔB" in [c[0] for c in res.cards], res.cards
    a = reg["多筆 Ic(B) 疊圖（干涉圖案比較）"]
    p = defaults_for(a)
    p.update(fraun=True, side=O.SIDES[2], center=True)
    names = ["IV_A, BG_26=20V, TG_10=15V, By, T_50mk", "IV_A, BG_26=-20V, By, T_50mk", "IV_A, TG_10=15V, By, T_50mk"]
    its = [It(10 + k, nm, _small_signal_map(Ic0=(60 + 30 * k) * 1e-9, dB=(0.25 + 0.05 * k) * 1e-3, seed=k,
                                            positive_only=(k == 1))[0]) for k, nm in enumerate(names)]
    fig = Figure(figsize=(11, 6.5))
    res = O.ic_overlay(fig, its, p)
    labels = [t.get_text() for t in fig.axes[0].get_legend().get_texts()]
    assert labels == ["BG=20V, TG=15V", "BG=−20V", "TG=15V"], labels
    assert res.curves and len(res.curves["offsets"]) == 3 and res.curves["offsets"][1] > 0, res.curves
    head, rows = res.export["fraunhofer_fits"]
    to_mT = 1e-3 if "μT" in head[2] else 1.0
    assert len(rows) == 3, res.text
    for k, r in enumerate(rows):
        assert abs(r[2] * to_mT - (0.25 + 0.05 * k)) < 0.012, rows
    assert res.span and res.span["ax"] is fig.axes[0]
    lim = 0.5 / to_mT
    p.update(curve_offsets="0, 60, 120", lo=f"{-lim:g}", hi=f"{lim:g}", fraun=False, side=O.SIDES[0])
    fig = Figure(figsize=(11, 6.5))
    res = O.ic_overlay(fig, its, p)
    assert res.curves["offsets"] == [0.0, 60.0, 120.0], res.curves["offsets"]
    assert tuple(round(x, 3) for x in fig.axes[0].get_xlim()) == (-lim, lim)


def check_gate_conversion():
    """閘極換算：n、μ、量子電容、雙閘極 D；圖的 X 軸換成 n、R vs Vg 找中性點、雙閘極 n–D 色圖。只用假資料。"""
    from matplotlib.figure import Figure
    from .core import gatecal as G
    from .core import measurement as M
    from .core.registry import defaults_for, load_analyses
    from .analysis2d import _common as C
    from .analysis2d import gate as GT
    from .analysis2d import dualgate as DG
    old = dict(G.GATE_CAL)
    try:
        G.apply({"appl_BG": dict(material="SiO₂", eps_r=3.9, d_nm=280, V0=-2.09229),
                 "appl_TG": dict(material="hBN", eps_r=3.5, d_nm=57.8, V0=-2.0159), "__opts__": dict(vF=1e6, qc=False)})
        # 和 notebook 的公式一樣（ε₀ = 8.854e-12、e = 1.602e-19）
        Vg = np.linspace(-20, 20, 11)
        nb = 8.854e-12 * 3.9 / 280e-9 / 1.602e-19 * (Vg + 2.09229) / 1e16
        assert np.allclose(G.density(Vg, G.get("appl_BG")) / 1e16, nb, rtol=2e-3), "n 和 notebook 不一樣"
        mu = G.mu_of_n(1e16)                                      # 1×10¹² cm⁻² → 約 0.117 eV
        assert abs(mu - 0.1167) < 0.001 and G.mu_of_n(-1e16) < 0, mu
        thin = dict(eps_r=3.5, d_nm=5.0, V0=0.0)
        nq = G.density(1.0, thin, qc=True)
        lhs = G.E * 1.0
        rhs = G.E ** 2 * nq / G.capacitance(thin) + G.mu_of_n(nq) * G.E
        assert abs(lhs - rhs) < 1e-6 * lhs and nq < G.density(1.0, thin), (lhs, rhs)
        n0, D0 = G.dual(-2.09229, -2.0159, G.get("appl_BG"), G.get("appl_TG"))
        assert abs(n0) < 1e6 and abs(D0) < 1e-3, (n0, D0)
        n1, D1 = G.dual(10.0, -2.0159, G.get("appl_BG"), G.get("appl_TG"))
        assert n1 > 0 and D1 > 0
        assert G.get("appl_XG")["default"] and not G.get("appl_BG")["default"]

        class Info:
            def __init__(self, name, sp):
                self.exp_name, self.setpoints, self.is_2d = name, sp, True
                self.units = {k: "V" for k in sp}
                self.mode_short = "V_g×I→V"

        class It:
            def __init__(self, m, name, sp):
                self.m, self.info, self.run_id, self.label, self.color, self.T = m, Info(name, sp), 1, "run 1", "C0", 0.04

            def map2d(self):
                return self.m
        vg = np.linspace(-15, 15, 61)
        I = np.linspace(-100e-9, 100e-9, 41)
        S, F = np.meshgrid(vg, I, indexing="ij")
        R = 1000 + 5000 / (1 + ((S - 2.5) / 1.5) ** 2)
        m = M.Map2D(M.Axis("appl_TG", "V", S), M.Axis("appl_current", "A", F), M.Axis("V", "V", R * F), "current_bias")
        it = It(m, "IV, BG_26=20V, TG_10, T_40mk", ["appl_TG", "appl_current"])
        assert C._other_gate(m, "appl_TG", it.info.exp_name) == ("appl_BG", 20.0)
        reg = {a.name: a for lst in load_analyses().values() for a in lst}
        a = reg["R vs Vg（電阻）"]
        p = defaults_for(a)
        p.update(gate_x=C.GATE_X[1])
        fig = Figure()
        res = GT.resistance_vs_gate(fig, [it], p)
        cnp = dict(res.cards).get("中性點 V₀", "")
        assert cnp and abs(float(cnp.split()[0].replace("+", "")) - 2.5) < 0.05, res.cards
        assert "$n$" in fig.axes[0].get_xlabel(), fig.axes[0].get_xlabel()
        x = fig.axes[0].lines[0].get_xdata()
        want = G.density(np.sort(vg), G.get("appl_TG")) / 1e16
        assert np.allclose(np.sort(x), want), "X 軸不是 n"
        p.update(gate_other=True)                                 # 加上 BG = 20 V 的貢獻
        fig = Figure()
        GT.resistance_vs_gate(fig, [it], p)
        add = G.capacitance(G.get("appl_BG")) * (20 + 2.09229) / G.E / 1e16
        assert np.allclose(np.sort(fig.axes[0].lines[0].get_xdata()), want + add)
        a = reg["色圖（微分 dZ/dF）+ 點擊切線"]
        p = defaults_for(a)
        p.update(gate_x=C.GATE_X[2], cut=False)
        fig = Figure()
        res = a.func(fig, [it], p)
        assert "mu" in fig.axes[0].get_xlabel() and "v_F" in res.text, (fig.axes[0].get_xlabel(), res.text)
        # 3D 瀑布圖、跨 run 比較也可以換成 n
        from .analysis2d import waterfall3d as W3, compare as CP
        a = reg["3D 瀑布圖（每條掃描一條線）"]
        fig = Figure()
        res = W3.waterfall3d(fig, [it], dict(defaults_for(a), gate_x=C.GATE_X[1], side_map=True))
        labs = [ax_.get_xlabel() + ax_.get_ylabel() for ax_ in fig.axes]
        assert any("$n$" in t for t in labs), labs
        a = reg["跨 run 比較切線（同一位置）"]
        fig = Figure()
        CP.compare_cuts(fig, [it], dict(defaults_for(a), gate_x=C.GATE_X[2], direction=CP.DIRS[1], pos="20"))
        assert "mu" in fig.axes[0].get_xlabel(), fig.axes[0].get_xlabel()
        # 雙閘極
        b = np.linspace(-20, 20, 41)
        t = np.linspace(-15, 15, 31)
        B2, T2 = np.meshgrid(b, t, indexing="ij")
        nn, DD = G.dual(B2, T2, G.get("appl_BG"), G.get("appl_TG"))
        Z = (2000 + 8000 / (1 + (nn / 1e16 / 0.3) ** 2)) * 4e-8
        md = M.Map2D(M.Axis("appl_BG", "V", B2), M.Axis("appl_TG", "V", T2), M.Axis("V", "V", Z), "generic")
        itd = It(md, "IV, I=4e-8, BG_26, TG_10, T_40mk", ["appl_BG", "appl_TG"])
        ad = reg["雙閘極色圖（V_b × V_t → 載子濃度 n、位移場 D）"]
        assert ad.accepts(type("I", (), dict(mode="generic", condition="dualgate", is_2d=True, setpoints=["appl_BG", "appl_TG"],
                                             units={"appl_BG": "V", "appl_TG": "V"}))())
        assert not ad.accepts(type("I", (), dict(mode="current_bias", condition="gate", is_2d=True,
                                                 setpoints=["appl_TG", "appl_current"],
                                                 units={"appl_TG": "V", "appl_current": "A"}))())
        assert M.run_condition(["appl_BG", "appl_TG"], {"appl_BG": "V", "appl_TG": "V"}) == "dualgate"
        assert M.run_condition(["appl_TG", "appl_current"], {"appl_TG": "V", "appl_current": "A"}) == "gate"
        fig = Figure()
        res0 = DG.dual_gate_map(fig, [itd], defaults_for(ad))           # 預設 n_b – n_t（notebook 的 n_SiO2 – n_hBN）
        assert "SiO2" in fig.axes[0].get_xlabel() and "hBN" in fig.axes[0].get_ylabel(), fig.axes[0].get_xlabel()
        assert "C = ε₀·ε_r / d" in res0.text and "280 nm" in res0.text, res0.text[:400]
        x0 = next(c for c in list(fig.axes[0].collections) + list(fig.axes[0].images)
                  if getattr(c, "lta_grid", None) is not None).lta_grid[0]
        nb_ = 8.854e-12 * 3.9 / 280e-9 / 1.602e-19 * (b + 2.09229) / 1e16
        assert np.allclose(np.asarray(x0).ravel()[:len(b)] if np.ndim(x0) == 1 else np.asarray(x0)[:, 0], nb_,
                           rtol=2e-3), "n_SiO2 和 notebook 不一樣"
        fig = Figure()
        res = DG.dual_gate_map(fig, [itd], dict(defaults_for(ad), coords=DG.COORDS[1], show_raw=True))
        grids = [c for ax in fig.axes for c in list(ax.collections) + list(ax.images) if getattr(c, "lta_grid", None)]
        assert any(len(g.lta_grid) == 5 for g in grids), "n–D 色圖要有 2D 滑鼠讀值"
        assert "R" in "".join(str(g.lta_grid[3]) for g in grids) and "÷ I" in res.text, res.text
    finally:
        G.apply(old)


def check_dvdi_vs_v():
    """v2.68.0（使用者 2026-12-17）：「微分 dV/dI 對 V」（MAR 隨溫度）和「dV/dI 對 I」分開；去程 / 回程各自對；lock-in 用積分算 V；
    標 ±2Δ(T)/ne、找 dV/dI 的谷（n ≈ 2Δ/eV）、自動 Δ、橫軸除以 Δ(T)。"""
    from matplotlib.figure import Figure
    from .core import measurement as M
    from .core import pipeline as PL
    from .core.registry import defaults_for, load_analyses
    from .core import flow as FL
    from .analysis1d import derivative as D1
    reg = {a.name: a for lst in load_analyses().values() for a in lst}
    a_i, a_v = reg[D1.NAME], reg[D1.NAME_V]
    assert a_v.store_key != a_i.store_key and FL.merge_of(D1.NAME_V)[0] == "dV/dI 對 V（MAR）" \
        and FL.merge_of(D1.NAME)[0] == "IV 曲線", "dV/dI 對 V 和對 I 要分開（各自一張卡片、自己的參數；使用者 2026-12-17）"
    assert a_v.group == "超導 × 溫度"
    # v2.70.0：兩張卡片都有「上下對照」「疊圖」（和 I–V 一起看）
    from .analysis1d import curve_and_derivative as CD
    assert FL.merge_of(CD.NAME_OV) == ("IV 曲線", "疊圖") and FL.merge_of(D1.NAME_V_OV) == ("dV/dI 對 V（MAR）", "疊圖")
    assert reg[D1.NAME_V_UD].store_key == reg[D1.NAME_V_OV].store_key == a_v.store_key
    assert reg[CD.NAME_OV].store_key == reg[CD.NAME].store_key

    class It:
        def __init__(self, cc, T=0.03, rid=1):
            self.c, self.run_id, self.label, self.color, self.T = cc, rid, f"run {rid}", "C0", T

        def curve(self):
            return self.c
    # 超導 IV：dV/dI 對 V 的橫軸是電壓、對 I 的照舊
    I = np.linspace(-3e-6, 3e-6, 401)
    Ic, Rn = 1e-6, 2000.0
    V = np.where(np.abs(I) < Ic, 0.0, (I - np.sign(I) * Ic) * Rn)
    c = M.Curve(M.Axis("appl_current", "A", I), M.Axis("meas_voltage_K2", "V", V), "current_bias")
    p = dict(defaults_for(a_v), aux_mar=True, aux_dips=True)        # v2.73.0：MAR 是輔助（預設關），這裡打開測
    fig = Figure()
    D1.derivative_vs_v(fig, [It(c)], dict(p, aux_dips=False, aux_mar=False))
    assert fig.axes[0].get_xlabel().startswith("V"), fig.axes[0].get_xlabel()
    xs = np.concatenate([ln.get_xdata() for ln in fig.axes[0].get_lines()])
    assert abs(np.nanmax(xs) * 1e-3 - (3e-6 - Ic) * Rn) < 0.1, np.nanmax(xs)          # mV
    fig0 = Figure()
    D1.derivative(fig0, [It(c)], defaults_for(a_i))
    assert fig0.axes[0].get_xlabel().startswith("I"), fig0.axes[0].get_xlabel()
    # 來回掃：去程、回程各自對自己的 V
    I2 = np.concatenate([I, I[::-1]])
    V2 = np.concatenate([V, V[::-1] + 1e-4])
    legs = D1.derivative_legs([M.Curve(M.Axis("appl_current", "A", I2), M.Axis("meas_voltage_K2", "V", V2),
                                       "current_bias")], dict(p, sweep=D1.SWEEP_MODES[0]), with_other=True)
    fx, fd, bx, bd, fo, bo = legs[0]
    assert len(fo) and len(bo) and np.nanmin(bo) > np.nanmin(fo), "來回掃：去程、回程要各自對自己的 V"
    # lock-in：y 是 dV/dI，V 用積分
    dvdi = np.where(np.abs(I) < Ic, 0.0, Rn)
    cl = PL.apply_curve(M.Curve(c.x, M.Axis("meas_voltage_Lockin1", "V", dvdi * 5e-10), "current_bias"),
                        [dict(PL.new_step("lockin"), amp="5e-10")])
    vv = D1.other_axis(cl.x.values, cl.y.values, I, k=1)
    assert abs(vv[200]) < 1e-12 and abs(vv[-1] - (3e-6 - Ic) * Rn) < 0.02 * (3e-6 - Ic) * Rn, (vv[200], vv[-1])
    resl = D1.derivative_vs_v(Figure(), [It(cl)], dict(p, aux_dips=False, aux_mar=False))
    assert "積分" in resl.text
    # MAR：三個溫度，谷在 2Δ(T)/n（n = 1, 2, 3），Δ(T) 照 BCS
    assert D1.delta_T(1.0, 1.0, 0.0) == 1.0 and D1.delta_T(1.0, 1.0, 1.2) == 0.0 and 0 < D1.delta_T(1.0, 1.0, 0.8) < 1
    d0, tc = 0.2e-3, 1.0
    rng = np.random.default_rng(0)
    items = []
    for r, T in enumerate([0.03, 0.4, 0.7]):
        dT = D1.delta_T(d0, tc, T)
        Vf = np.linspace(-0.6e-3, 0.6e-3, 4001)
        R = 1000 + 150 * (np.abs(Vf) < 2 * dT)
        for n in (1, 2, 3):
            R = R - 120 * np.exp(-((np.abs(Vf) - 2 * dT / n) / 5e-6) ** 2)
        If = np.cumsum(np.gradient(Vf) / R)
        If -= np.interp(0, Vf, If)
        Ii = np.linspace(If.min(), If.max(), 1501)
        Vi = np.interp(Ii, If, Vf) + rng.normal(0, 2e-8, Ii.size)
        items.append(It(M.Curve(M.Axis("appl_current", "A", Ii), M.Axis("meas_voltage_K2", "V", Vi), "current_bias"), T, r))
    pm = dict(p, tc=1.0, offset=300.0)
    figm = Figure()
    res = D1.derivative_vs_v(figm, items, pm)
    assert "Δ(0) 自動" in res.text and abs(float(dict(res.cards)["Δ(0)"].split()[0]) - 0.2) < 0.01, res.cards
    hdr, rows = res.export["mar_dips"]
    for it in items:
        ns = sorted(round(r_[4]) for r_ in rows if r_[0] == it.run_id and np.isfinite(r_[4]))
        good = [r_[4] for r_ in rows if r_[0] == it.run_id]
        assert {1, 2, 3} <= set(ns) and all(abs(x_ - round(x_)) < 0.1 for x_ in good), (it.T, good)
    dashed = [ln for ln in figm.axes[0].get_lines() if ln.get_linestyle() == ":"]
    assert len(dashed) >= 6, len(dashed)                       # ±n = 1..3（同一階連起每個溫度）
    fign = Figure()
    D1.derivative_vs_v(fign, items, dict(pm, xnorm=D1.XNORMS[1], delta="0.2"))
    assert fign.axes[0].get_xlabel() == "eV / Δ(T)"
    tri = [ln for ln in fign.axes[0].get_lines() if ln.get_marker() == "v"]
    xv = np.abs(np.concatenate([ln.get_xdata() for ln in tri]))
    assert np.all(np.min(np.abs(xv[:, None] - np.array([2.0, 1.0, 2 / 3])[None, :]), axis=1) < 0.06), xv
    # 和 I–V 一起看：上下對照（兩張、共用 X = V）、疊圖（右軸 I）；曲線 + 微分 疊圖（右軸 V，X = I）
    pu = defaults_for(reg[D1.NAME_V_UD])
    f_ud = Figure()
    D1.derivative_vs_v_ud(f_ud, [It(c)], dict(pu, aux_dips=False, aux_mar=False))
    assert len(f_ud.axes) == 2 and f_ud.axes[0].get_ylabel().startswith("I") and f_ud.axes[1].get_xlabel().startswith("V"), \
        [a_.get_ylabel() for a_ in f_ud.axes]
    f_ov = Figure()
    D1.derivative_vs_v_ov(f_ov, [It(c)], dict(pu, aux_dips=False, aux_mar=False))
    ax_l, ax_r = f_ov.axes
    assert "dV/dI" in ax_l.get_ylabel() and ax_r.get_ylabel().startswith("I") and ax_l.get_xlabel().startswith("V")
    iv = [ln for ln in ax_r.get_lines() if ln.get_gid() != "nohover"][0]          # I–V：粗實線、在上面
    assert ax_r.get_zorder() > ax_l.get_zorder() and iv.get_linewidth() > 1.5
    assert abs(np.nanmax(iv.get_ydata()) - 3.0) < 0.01, np.nanmax(iv.get_ydata())          # μA
    assert iv.get_color() != [ln for ln in ax_l.get_lines()][0].get_color()                # 一筆時兩條線不同顏色
    # v2.71.0：好幾筆 → 每筆一張小圖（左右軸各自）；左右的 0 對齊
    from .analysis1d._common import TWIN_MULTI
    three = [It(c, T_, k_) for k_, T_ in enumerate((0.03, 0.3, 0.6), start=1)]
    f_m = Figure()
    from .analysis1d._common import TW_PLACE
    D1.derivative_vs_v_ov(f_m, three, dict(pu, aux_dips=False, aux_mar=False, tw_place=TW_PLACE[1]))
    assert len(f_m.axes) == 6, len(f_m.axes)
    for axl_ in [a_ for a_ in f_m.axes if "dV/dI" in a_.get_ylabel()]:   # dV/dI 都是正的：0 對齊會擠成一半，不對齊（v2.73.0）
        assert axl_.get_ylim()[0] > -0.1 * np.ptp(axl_.get_ylim()), axl_.get_ylim()
    f_one = Figure()
    D1.derivative_vs_v_ov(f_one, three, dict(pu, aux_dips=False, aux_mar=False, tw_multi=TWIN_MULTI[1]))
    assert len(f_one.axes) == 2
    f_c3 = Figure()
    CD.curve_and_derivative_ov(f_c3, three, defaults_for(reg[CD.NAME_OV]))
    assert len(f_c3.axes) == 6
    f_cd = Figure()
    r_cd = CD.curve_and_derivative_ov(f_cd, [It(c)], defaults_for(reg[CD.NAME_OV]))
    assert len(f_cd.axes) == 2 and f_cd.axes[0].get_xlabel().startswith("I") and f_cd.axes[1].get_ylabel().startswith("V") \
        and "右邊的 Y 軸" in r_cd.hint, [a_.get_ylabel() for a_ in f_cd.axes]
    return "dV/dI 對 V 和對 I 分開（各自一張卡片，都有上下對照、疊圖）；來回掃、lock-in 積分；MAR：自動 Δ、谷的 n ≈ 1, 2, 3、虛線連溫度、eV/Δ(T) 對齊"


def check_norm_vs_T():
    """v2.72.0（使用者 2026-12-17）：dV/dI ÷ R_N（自動用兩側）；疊圖右邊「隨溫度」小圖 Ic(T)、R_N(T)、MAR V_n(T)，BCS 擬合 Δ(0)、T_c。"""
    from matplotlib.figure import Figure
    from .core import measurement as M
    from .core.registry import defaults_for, load_analyses
    from .analysis1d import derivative as D1
    reg = {a.name: a for lst in load_analyses().values() for a in lst}
    x = np.linspace(-1, 1, 201)
    assert abs(D1.r_n_of(x, np.where(np.abs(x) > 0.5, 2000.0, 10.0), 0.7) - 2000.0) < 1e-6
    I = np.linspace(-3e-6, 3e-6, 601)
    V = np.where(np.abs(I) < 1e-6, 0.0, (I - np.sign(I) * 1e-6) * 2000.0)
    assert abs(D1.ic_of(I, V) - 1e-6) < 1e-7, D1.ic_of(I, V)                       # 粗估

    class It:
        def __init__(self, c, T, r):
            self.c, self.T, self.run_id, self.label, self.color = c, T, r, f"{T} K", f"C{r}"

        def curve(self):
            return self.c
    d0, tc = 0.2e-3, 1.0
    rng = np.random.default_rng(0)
    its = []
    for r, T in enumerate([0.03, 0.3, 0.5, 0.7]):
        dT = D1.delta_T(d0, tc, T)
        Vf = np.linspace(-0.6e-3, 0.6e-3, 4001)
        R = 1000 + 150 * (np.abs(Vf) < 2 * dT)
        for n in (1, 2, 3):
            R = R - 120 * np.exp(-((np.abs(Vf) - 2 * dT / n) / 5e-6) ** 2)
        If = np.cumsum(np.gradient(Vf) / R)
        If -= np.interp(0, Vf, If)
        Ii = np.linspace(If.min(), If.max(), 1501)
        Vi = np.interp(Ii, If, Vf) + rng.normal(0, 2e-8, Ii.size)
        its.append(It(M.Curve(M.Axis("appl_current", "A", Ii), M.Axis("meas_voltage_K2", "V", Vi), "current_bias"), T, r))
    p = dict(defaults_for(reg[D1.NAME_V]), tc=1.0, norm_rn=True, vs_T=True, aux_mar=True, aux_dips=True)
    f = Figure(figsize=(10, 6))
    res = D1.derivative_vs_v(f, its, p)
    assert len(f.axes) == 4, f"右邊要有三張「隨溫度」小圖（{len(f.axes)} 張座標軸）"
    assert "R_N" in f.axes[0].get_ylabel(), f.axes[0].get_ylabel()
    ys = np.concatenate([ln.get_ydata() for ln in f.axes[0].get_lines() if ln.get_gid() != "nohover"])
    far = np.nanmedian(ys[np.isfinite(ys)])
    assert 0.8 < far < 1.3, f"÷ R_N 後兩側應該 ≈ 1（{far}）"
    cards = dict(res.cards)
    assert "BCS Δ(0)" in cards and "BCS T_c" in cards, cards
    d_fit = float(cards["BCS Δ(0)"].split()[0])
    t_fit = float(cards["BCS T_c"].split()[0])
    assert abs(d_fit - 0.2) < 0.02 and abs(t_fit - 1.0) < 0.1, (d_fit, t_fit)
    assert "vs_T" in res.export and "bcs_fit" in res.export, list(res.export)
    f2 = Figure()
    D1.derivative_vs_v(f2, its, dict(p, vs_T=False))
    assert len(f2.axes) == 1, "沒勾「隨溫度」只有一張"
    return f"Δ(0) = {d_fit:g} meV、T_c = {t_fit:g} K（合成 0.2 meV、1 K）"


def check_twin_smooth():
    """v2.73.0（使用者 17:12 / 17:18）：疊圖要看到整張原始的微分（預設不平滑、不切），曲線往下移（微分上半、曲線下半，不重疊）；
    想平滑時自己選「原始的 + 平滑的」或「只畫平滑的」。電壓跳躍：I–V 斷開（不畫平的一段），原始的微分照畫。"""
    from matplotlib.figure import Figure
    from .core import measurement as M
    from .core.registry import defaults_for, load_analyses
    from .analysis1d import derivative as D1, curve_and_derivative as CD, _common as CM
    reg = {a.name: a for lst in load_analyses().values() for a in lst}

    class It:
        def __init__(self, c, r=89):
            self.c, self.T, self.run_id, self.label, self.color = c, 0.2, r, f"run {r}", "C0"

        def curve(self):
            return self.c
    rng = np.random.default_rng(1)
    I1 = np.linspace(-0.7e-6, 0.7e-6, 4502)
    I = np.concatenate([I1, I1[::-1]])
    V = np.where(np.abs(I) < 0.05e-6, I * 300, I * 2200 - np.sign(I) * 0.05e-6 * 1900) + rng.normal(0, 1.5e-6, I.size)
    c = M.Curve(M.Axis("appl_current", "A", I), M.Axis("meas_voltage_K2", "V", V), "current_bias")
    for name in (CD.NAME_OV, D1.NAME_V_OV):
        a = reg[name]
        keys = {q.key for q in a.params}
        assert {"tw_smooth_mode", "tw_place", "tw_clip"} <= keys, (name, keys)
        f = Figure()
        a.func(f, [It(c)], defaults_for(a))
        axl, axr = f.axes[0], f.axes[1]
        assert not any(getattr(l_, "lta_smooth", False) for l_ in axl.get_lines()), f"{name}：預設不平滑"
        raw = [l_ for l_ in axl.get_lines() if l_.get_gid() != "nohover" and l_.get_visible()]
        ys = np.concatenate([np.asarray(l_.get_ydata(), float) for l_ in raw])
        ys = ys[np.isfinite(ys)]
        lo, hi = axl.get_ylim()
        assert lo <= ys.min() and ys.max() <= hi, f"{name}：原始的微分要整條看得到（不切）"
        # 微分在上面、曲線在下面：微分的最低點在整張高度的上半，曲線的最高點在下半
        ylo = (ys.min() - lo) / (hi - lo)
        cl = [l_ for l_ in axr.get_lines() if l_.get_gid() != "nohover"]
        yc = np.concatenate([np.asarray(l_.get_ydata(), float) for l_ in cl])
        yc = yc[np.isfinite(yc)]
        clo, chi = axr.get_ylim()
        yhi = (yc.max() - clo) / (chi - clo)
        assert ylo > yhi - 1e-9 and ylo > 0.35 and yhi < 0.5, (name, ylo, yhi)
    # v2.74.0：中間的分界可以拖（tw_split）；二次微分也有自己的疊圖卡片；輔助都是預設關、所有功能共用（記住常開的）
    f = Figure()
    CD.curve_and_derivative_ov(f, [It(c)], dict(defaults_for(reg[CD.NAME_OV]), tw_split=0.3))
    hd = [l_ for l_ in f.axes[1].get_lines() if getattr(l_, "lta_split", False)]
    assert hd and abs(float(hd[0].get_ydata()[0]) - CM.split_y(0.3)) < 1e-9, "分界線要畫在 tw_split 的位置"
    raw = [l_ for l_ in f.axes[0].get_lines() if l_.get_gid() != "nohover"]
    ys = np.concatenate([np.asarray(l_.get_ydata(), float) for l_ in raw])
    lo, hi = f.axes[0].get_ylim()
    assert abs((np.nanmax(ys) - np.nanmin(ys)) / (hi - lo) - 0.3) < 0.01, "微分佔 30 % 高度"
    a2 = reg[CD.NAME_OV2]
    assert dict((q.key, q.default) for q in a2.params)["d_order"] == D1.D_ORDERS[1] and a2.store_key != reg[CD.NAME_OV].store_key
    from .core import flow as FL
    assert FL.merge_of(CD.NAME_OV2) == ("IV 曲線", "二次微分 疊圖")
    f = Figure()
    r2 = a2.func(f, [It(c)], defaults_for(a2))
    assert "d^{2}V/dI^{2}" in f.axes[0].get_ylabel(), f.axes[0].get_ylabel()
    for lst in load_analyses().values():
        for a_ in lst:
            for q in a_.params:
                if getattr(q, "aux", False):
                    assert q.default is False and q.shared, (a_.name, q.key)
    f = Figure()
    CD.curve_and_derivative_ov(f, [It(c)], dict(defaults_for(reg[CD.NAME_OV]), tw_smooth_mode=CM.TW_SMOOTH[1]))
    sm = [l_ for l_ in f.axes[0].get_lines() if getattr(l_, "lta_smooth", False)]
    raw = [l_ for l_ in f.axes[0].get_lines() if getattr(l_, "lta_raw_of_smooth", False)]
    assert sm and raw and all(l_.get_visible() for l_ in raw), "「原始的 + 平滑的」：兩條都畫"
    f = Figure()
    CD.curve_and_derivative_ov(f, [It(c)], dict(defaults_for(reg[CD.NAME_OV]), tw_smooth_mode=CM.TW_SMOOTH[2]))
    raw = [l_ for l_ in f.axes[0].get_lines() if getattr(l_, "lta_raw_of_smooth", False)]
    assert raw and not any(l_.get_visible() for l_ in raw), "「只畫平滑的」：原始的藏起來"
    f = Figure()
    CD.curve_and_derivative_ov(f, [It(c)], dict(defaults_for(reg[CD.NAME_OV]), tw_place=CM.TW_PLACE[1]))
    l0, h0 = f.axes[0].get_ylim()
    l1, h1 = f.axes[1].get_ylim()
    assert abs(-l0 / (h0 - l0) - (-l1 / (h1 - l1))) < 1e-6, "「疊在一起：0 對齊」"
    # 使用者 15:58「這裡不會是平坦的？會讓人誤會」：電流偏壓下 V 跳過去（switching）→ I–V 斷開、用點線連；dV/dI 不跨過跳躍
    from .analysis1d._common import jump_gaps, break_jumps
    Vj = np.where(np.abs(I) < 0.05e-6, I * 300, I * 2200) + rng.normal(0, 1.5e-6, I.size)
    assert len(jump_gaps(Vj)) == 4, jump_gaps(Vj)                   # 去程、回程各跳兩次
    assert break_jumps(I1, I1 * 2)[2] == 0, "均勻的資料不能斷"
    cj = M.Curve(M.Axis("appl_current", "A", I), M.Axis("meas_voltage_K2", "V", Vj), "current_bias")
    a = reg[D1.NAME_V_OV]
    f = Figure()
    r = a.func(f, [It(cj)], dict(defaults_for(a), aux_dips=False, aux_mar=False))
    axr = f.axes[1]
    assert "I–V 斷開的地方" in r.hint, r.hint
    iv = [l_ for l_ in axr.get_lines() if getattr(l_, "lta_owner_label", None)][0]
    xv, yv = np.asarray(iv.get_xdata(), float), np.asarray(iv.get_ydata(), float)
    seg = np.isfinite(xv[:-1]) & np.isfinite(xv[1:])
    assert np.max(np.abs(np.diff(xv))[seg]) < 30, "I–V 的實線不能跨過電壓跳躍（看起來像平的一段）"
    f = Figure()
    a.func(f, [It(cj)], dict(defaults_for(a), aux_dips=False, aux_mar=False, tw_smooth_mode=CM.TW_SMOOTH[2]))
    sm = [l_ for l_ in f.axes[0].get_lines() if getattr(l_, "lta_smooth", False)]
    ysm = np.concatenate([np.asarray(l_.get_ydata(), float) for l_ in sm])
    assert np.nanmax(ysm) < 3.5, f"平滑的 dV/dI 不能跨過跳躍變成假的寬峰（{np.nanmax(ysm)} kΩ）"
    return "預設：原始的微分整條（不平滑、不切）、曲線放下面；平滑自己選；電壓跳躍 I–V 斷開"


def check_volt_unit():
    """v2.74.0（使用者 2026-12-17 17:55「更改 xy 軸座標單位：增加常用的選項例如電壓」）：通用設定「電壓單位」
    → 所有圖量到的電壓、偏壓都用那個單位；閘極電壓（名稱像 appl_BG / TG）和換算後大得不合理的照自動。"""
    from .core import measurement as M
    keep = dict(M.UNIT_OVERRIDE)
    try:
        assert list(M.VOLT_CHOICES) == ["自動", "nV", "μV", "mV", "V"]
        M.UNIT_OVERRIDE.clear()
        M.UNIT_OVERRIDE["V"] = M.VOLT_CHOICES["μV"]
        assert M.si_scale(np.array([1.6e-3]), "V") == (1e-6, "μV")
        assert M.si_scale(np.array([1.6e-3]), "V", name="meas_voltage_K2") == (1e-6, "μV")
        assert M.si_scale(np.array([2.0]), "V", name="appl_BG")[1] == "V", "閘極電壓照自動"
        assert M.si_scale(np.array([20.0]), "V")[1] == "V", "換算後太大（2e7 μV）照自動"
        ax = M.Axis("meas_voltage_K2", "V", np.array([-1e-3, 1e-3]))
        assert ax.scaled()[1].endswith("(μV)"), ax.scaled()[1]
        assert M.si_scale(np.array([1e-4]), "A")[1] == "μA", "電流照自動（沒設定）"
    finally:
        M.UNIT_OVERRIDE.clear()
        M.UNIT_OVERRIDE.update(keep)
    return "μV：量到的電壓換、閘極電壓不換"


def check_api_codegen(db_path, runs):
    """v2.77.0（使用者 2026-12-18，學 LabOne）：📜 複製成 Python 程式碼 → lta.api 在 Jupyter 畫出和介面一樣的圖。"""
    import contextlib
    import io
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from . import api
    from .core import codegen as CG, measurement as M
    from .core.db import QDB
    from .core.registry import Item, defaults_for
    db = QDB(db_path)
    ids = runs["iv"][:3]
    a = api.find_analysis("微分 dV/dI · dI/dV")
    # api.plot 和直接用登錄的函式畫的一樣（線的數量、資料）
    fig, res = api.plot(db_path, runs=ids, analysis=a.name, use_saved=False)
    ref = Figure(figsize=(8, 6))
    FigureCanvasAgg(ref)
    its = [Item(db.load(r), f"run {r}", f"C{k}") for k, r in enumerate(ids)]
    p = defaults_for(a, its)
    if a.compute is not None:
        p["_data"] = a.compute(its, dict(p), lambda *x: None)
    a.func(ref, its, p)
    la = [ln for ax in api.main_axes(fig) for ln in ax.get_lines()]
    lb = [ln for ax in api.main_axes(ref) for ln in ax.get_lines()]
    assert len(la) == len(lb) and la, (len(la), len(lb))
    assert all(np.allclose(np.asarray(x.get_ydata(), float), np.asarray(y.get_ydata(), float), equal_nan=True)
               for x, y in zip(la, lb)), "api 畫的和介面的函式不一樣"
    # GUID 也找得到；畫完全域狀態（單位、通道）還原
    before = dict(M.UNIT_OVERRIDE)
    g = [db.info(r).guid for r in ids]
    fig2, _r = api.plot(db_path, guids=g, analysis=a.name, use_saved=False, units={"A": 1e-6},
                        view=[{"xlim": [-1.0, 1.0], "yscale": "log"}])
    assert dict(M.UNIT_OVERRIDE) == before, "api 改到介面的單位設定"
    ax0 = api.main_axes(fig2)[0]
    assert tuple(round(x, 6) for x in ax0.get_xlim()) == (-1.0, 1.0) and ax0.get_yscale() == "log"
    assert api.describe_view(fig2)[0]["yscale"] == "log"
    try:
        api.find_analysis("不存在的功能 zz")
        raise AssertionError("找不到的功能要報錯")
    except KeyError:
        pass
    # 產生的程式碼：只寫改過的參數、可以直接執行、畫出一樣多的線
    st = dict(tool_root=os.path.dirname(os.path.dirname(os.path.abspath(__file__))), db=db_path, analysis=a.name,
              version="test", when="now", runs=ids, guids=g,
              params=CG.changed_params(dict(p, window=99, _data=1, per={}), defaults_for(a, its)),
              pipeline=[{"key": "smooth", "on": True}], labels=[f"run {r}" for r in ids],
              colors=["#2563eb", "#e4572e", "#17a398"], view=api.describe_view(ref), figsize=[8, 6],
              style={"grid": True, "ticks": 9})
    assert st["params"] == {"window": 99}, st["params"]
    code = CG.snippet(st)
    compile(code, "<snippet>", "exec")
    assert "api.plot(" in code and "guids=" in code and "'window': 99" in code and "load_by_guid" in code
    env = {}
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        exec(code.replace("\nfig  #", "\n_ = fig  #"), env)
    assert len([ln for ax in api.main_axes(env["fig"]) for ln in ax.get_lines()]) == len(lb)
    d = api.data(db_path, guid=g[0], use_saved=False)
    assert len(d) >= 2 and all(isinstance(v, np.ndarray) for v in d.values())
    return f"api 畫的和介面一樣（{len(la)} 條線）；程式碼 {code.count(chr(10))} 行可以直接執行"


def check_v276_tools():
    """v2.77.0（使用者 2026-12-18 比較市面上的軟體後要的）：FFT／直方圖、範本總表的數字和報告、冷凍機 log、範圍快取、互動 HTML。"""
    import json as _json
    from types import SimpleNamespace
    from datetime import datetime
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from .analysis1d import spectrum as SPC
    from .core import summary as S, fridgelog as FL, rangecache as RC, htmlfig as HF
    rng = np.random.default_rng(3)
    # FFT：週期 0.25 的振盪（加斜的背景）→ 找回 0.25；直方圖：σ = 0.01 的雜訊加 3 個跳點 → σ ≈ 0.01、找到跳點
    x = np.linspace(-1, 1, 2001)
    f, amp, peak = SPC.spectrum(x, 0.3 * x + np.sin(2 * np.pi * x / 0.25) + 0.01 * rng.normal(size=x.size))
    assert abs(1 / peak - 0.25) < 0.01, 1 / peak
    y = 0.01 * rng.normal(size=4000)
    y[[100, 2000, 3500]] += 0.5
    sig = SPC.noise_sigma(y)
    assert 0.008 < sig < 0.012 and int(np.sum(np.abs(y) > 5 * sig)) == 3, sig
    assert SPC.uniform([1, 2], [1, 2]) is None
    # 範本總表：結果卡的字 → 數字（單位前綴換成 SI）、CSV、報告
    assert S.parse_value("1.23 μA") == (1.23, "μA") and S.parse_value("Δ = 0.055 meV") == (0.055, "meV")
    assert S.parse_value("R_N = 12.5 ± 0.3 Ω")[0] == 12.5 and S.parse_value("—") == (None, "")
    _si = S.to_si(1.5, "nA")
    assert abs(_si[0] - 1.5e-9) < 1e-20 and _si[1] == "A" and S.to_si(2.0, "mK") == (2.0e-3, "K") and S.to_si(3.0, "") == (3.0, "")
    rows = [dict(run=5, T=0.5, desc="IV, T_0.5K", cards={"Ic": "1.2 μA", "R_N": "10 Ω"}),
            dict(run=6, T=1.0, desc="IV, T_1K", cards={"Ic": "800 nA"}, error=""),
            dict(run=7, T=1.5, desc="IV, T_1.5K", cards={}, error="點太少")]
    assert S.columns(rows) == ["Ic", "R_N"]
    cv = S.column_values(rows, "Ic")
    assert [round(v, 12) for _r, _T, v, _u in cv] == [1.2e-6, 8e-7] and cv[0][3] == "A", cv
    txt = S.csv_text(rows)
    assert txt.splitlines()[0].startswith("run,T (K),實驗描述,Ic,Ic（數值）") and "\"IV, T_0.5K\"" in txt
    rep_html = S.report_html("📊 測試", {"analysis": "微分", "params": {"window": 11}}, rows, summary_png=b"\x89PNG")
    assert "<table>" in rep_html and "800 nA" in rep_html and "⚠ 點太少" in rep_html and "window = 11" in rep_html
    # 冷凍機 log：照 BlueFors 的格式做一天的假 log
    d = TMP.mkdtemp(prefix="lta_fridge_")
    try:
        day = datetime(2026, 12, 17, 10, 0, 0)
        folder = os.path.join(d, "26-12-17")
        os.makedirs(folder)
        t0 = day.timestamp()
        with open(os.path.join(folder, "CH6 T 26-12-17.log"), "w", encoding="utf-8") as f_:
            for k in range(0, 3600, 60):
                tt = datetime.fromtimestamp(t0 + k)
                f_.write(f" {tt:%d-%m-%y},{tt:%H:%M:%S},{0.012 + 1e-6 * k:.6E}\n")
        with open(os.path.join(folder, "maxigauge 26-12-17.log"), "w", encoding="utf-8") as f_:
            for k in range(0, 3600, 120):
                tt = datetime.fromtimestamp(t0 + k)
                f_.write(f"{tt:%d-%m-%y},{tt:%H:%M:%S},CH1,        ,1, 1.20E-02,0,1,CH2,       ,1, 3.40E+00,0,1,\n")
        assert set(FL.day_folders(d)) == {"2026-12-17"} and FL.channels(d) == ["6"]
        info = SimpleNamespace(start="2026-12-17 10:20:00", duration_s=600.0, run_id=1)
        w = FL.run_window(info)
        t, v = FL.series(d, w[0], w[1], "6")
        st = FL.stats(t, v)
        assert t.size == 11 and abs(st["mean"] - (0.012 + 1e-6 * 1500)) < 1e-6 and st["drift"] > 0, st
        tp, vp = FL.series(d, t0, t0 + 3600, "CH2", "P")
        assert tp.size == 30 and np.allclose(vp, 3.4)
        txt = FL.describe(d, info, "6", "MXC")
        assert txt.startswith("🌡 MXC 13.5 mK ±") and "漂" in txt, txt
        assert FL.describe(d, SimpleNamespace(start="2020-01-01 00:00:00", duration_s=5.0, run_id=2)) == ""
        assert FL.fmt_T(0.0123) == "12.3 mK" and FL.fmt_T(1.5) == "1.5 K"
        # 範圍快取：照 GUID ＋ 點數；點數變了就不用舊的
        os.environ["LTA_RANGE_CACHE_DIR"] = d
        try:
            inf = SimpleNamespace(guid="abc", run_id=3, n_points=100, ranges={"I": (-1e-6, 1e-6, [0.0, 1e-6, -1e-6])})
            c = RC.load(os.path.join(d, "x.db"))
            RC.put(c, inf)
            assert RC.save(os.path.join(d, "x.db"), c)
            c2 = RC.load(os.path.join(d, "x.db"))
            assert RC.get(c2, inf) == {"I": (-1e-6, 1e-6, [0.0, 1e-6, -1e-6])}
            assert RC.get(c2, SimpleNamespace(guid="abc", run_id=3, n_points=101)) is None
        finally:
            os.environ.pop("LTA_RANGE_CACHE_DIR", None)
        if os.environ.get("LTA_SELFTEST"):
            assert not RC.save(os.path.join(d, "y.db"), c), "自我測試不能寫到使用者的資料夾"
    finally:
        TMP.remove(d)
    # 互動 HTML：線、色圖、色條都在；資料是 JSON；沒有外部的網址（不用網路）
    fig = Figure(figsize=(8, 3.5), layout="constrained")
    FigureCanvasAgg(fig)
    a1 = fig.add_subplot(121)
    a1.plot(x, np.sin(5 * x), label="sin")
    a1.set_yscale("linear")
    a2 = fig.add_subplot(122)
    X, Y = np.meshgrid(np.linspace(0, 1, 50), np.linspace(-1, 1, 30))
    fig.colorbar(a2.pcolormesh(X, Y, X * Y, shading="auto"), ax=a2, label="Z")
    page = HF.to_html(fig, title="測試", note="n")
    spec = _json.loads(page.split("<script id='spec' type='application/json'>", 1)[1].split("</script>", 1)[0])
    kinds = sorted(p_["kind"] for p_ in spec["panels"])
    assert kinds == ["axes", "axes", "cbar"], kinds
    mp = next(p_["map"] for p_ in spec["panels"] if p_["kind"] == "axes" and p_["map"])
    assert (mp["nx"], mp["ny"]) == (50, 30) and len(mp["lut"]) == 256
    assert next(p_ for p_ in spec["panels"] if p_["kind"] == "axes" and p_["lines"])["lines"][0]["label"] == "sin"
    assert "http" not in page.split("<script>", 1)[1], "HTML 裡不能用網路上的東西"
    return f"FFT 週期 {1 / peak:.3f}、σ {sig:.4f}；總表、冷凍機 log、範圍快取、HTML（{len(page) // 1024} KB）"


def check_v285_compact():
    """v2.85.0：一行文字的「…」（二分搜尋）、Ic·R_N vs Vg（RSJ 合成資料，R_N = 2 kΩ）、設定包不帶 last_db / 常用資料庫。"""
    from matplotlib.figure import Figure
    from .core.textfit import fit_text
    from .core import settingspack as SP, measurement as M
    from .core.registry import defaults_for, load_analyses
    from .analysis2d import gate as GT
    meas = len
    assert fit_text("abcdef", 10, meas) == "abcdef"
    assert fit_text("abcdefghij", 5, meas) == "abcd…" and len(fit_text("abcdefghij", 5, meas)) <= 5
    assert fit_text("a\nb", 10, meas) == "a b" and fit_text("abc", 0, meas) == "abc"
    assert fit_text("abcdef", 1, meas) == "…"
    Vg = np.linspace(-10, 10, 21)
    Iv = np.linspace(-1e-6, 1e-6, 801)
    G2, I2 = np.meshgrid(Vg, Iv, indexing="ij")
    Ic = 100e-9 * (1 + 0.05 * G2)
    V = np.sign(I2) * 2000.0 * np.sqrt(np.clip(I2 ** 2 - Ic ** 2, 0, None))

    class It:
        def __init__(self, VV=V, II=I2, GG=G2):
            self.m = M.Map2D(M.Axis("appl_BG", "V", GG), M.Axis("appl_current", "A", II),
                             M.Axis("meas_voltage_K2", "V", VV), "current_bias")
            self.info = type("I", (), dict(exp_name="IV_I+_17, V+_16, T_50mk", mode_short="BG×I→V"))()
            self.run_id, self.label, self.color, self.T = 5, "run 5", "C0", 0.05

        def map2d(self):
            return self.m
    an = {x.name: x for lst in load_analyses().values() for x in lst}
    a = an["Ic vs Vg（切換電流）"]
    res = GT.ic_vs_gate(Figure(figsize=(9, 5)), [It()], dict(defaults_for(a), icrn=True))
    head, rows = res.export["Ic_vs_Vg"]
    assert head[-3:] == ["RN (Ohm)", "Ic+*RN (uV)", "|Ic-|*RN (uV)"], head
    for r in rows:                                      # Ic·R_N ≈ Ic × 2 kΩ（RSJ 的高偏壓斜率多 1–2%）
        assert abs(r[3] / 2000 - 1) < 0.03 and abs(r[4] / (r[1] * 1e-9 * 2000 * 1e6) - 1) < 0.03, r
    assert abs(float(dict(res.cards)["Ic·R_N 最大"].split()[0]) - 300) < 12, res.cards
    assert "⚠" not in res.text
    plain = GT.ic_vs_gate(Figure(figsize=(9, 5)), [It()], dict(defaults_for(a)))
    assert len(plain.export["Ic_vs_Vg"][0]) == 3 and "Ic·R_N 最大" not in dict(plain.cards)
    _g, Is = np.meshgrid(Vg, np.linspace(-1.6e-7, 1.6e-7, 321), indexing="ij")   # 電流只掃到 Ic 附近 → 提醒 R_N 不準
    Vs = np.sign(Is) * 2000.0 * np.sqrt(np.clip(Is ** 2 - Ic[:, :1] ** 2, 0, None))
    rs = GT.ic_vs_gate(Figure(figsize=(9, 5)), [It(Vs, Is, _g)], dict(defaults_for(a), icrn=True))
    assert "R_N 可能還沒到正常態" in rs.text, rs.text[-300:]
    sh = SP.shareable({"last_db": "C:/a.db", "db_favs": ["C:/a.db"], "start_db": "上次開的", "startup_hist": [1.0],
                       "recent_dbs": ["C:/a.db"]})
    assert set(sh) == {"start_db"}, sh


def check_v284_store():
    """v2.84.0：成果庫掃描 / 篩選 / index.html、論文圖板讀名字、設定包不帶 token 和路徑、色圖顯示上限（區塊平均）、
    PRAGMA data_version 只有真的寫入才算變了、錯誤記錄附圖。"""
    import json as _json
    import sqlite3 as _sq
    import zipfile as _zf
    import numpy as _np
    from .core import library as LB, settingspack as SP, dbwatch as DW
    from .analysis2d import _common as C2
    from . import bugreport as BR
    d = TMP.mkdtemp("lta_v284_")
    try:
        fr = os.path.join(d, "01 Figure")
        os.makedirs(os.path.join(fr, "gui", "2026-12-18"))
        os.makedirs(os.path.join(fr, "gui", "cache"))
        os.makedirs(os.path.join(fr, "paper"))
        for rel in ("gui/2026-12-18/run153_Ic.png", "gui/2026-12-18/run153_Ic.csv", "gui/a.mtres.json",
                    "gui/分析筆記_x.md", "gui/cache/skip.png", "gui/ignore.txt"):
            with open(os.path.join(fr, *rel.split("/")), "w", encoding="utf-8") as f:
                f.write("x")
        items = LB.scan(fr)
        names = sorted(e["name"] for e in items)
        assert names == sorted(["run153_Ic.png", "run153_Ic.csv", "a.mtres.json", "分析筆記_x.md"]), names
        assert [e["name"] for e in LB.filt(items, "run153", "CSV")] == ["run153_Ic.csv"]
        assert len(LB.filt(items, "2026-12-18")) == 2 and LB.filt(items, "", "結果檔")[0]["kind"] == "結果檔"
        idx = LB.write_index(fr, items, title="測試 <樣品>")
        txt = open(idx, encoding="utf-8").read()
        assert "&lt;樣品&gt;" in txt and "gui/2026-12-18/run153_Ic.png" in txt and "<img" in txt
        for nm, run in (("Fig10", 5), ("Fig2a", 3), ("Fig1", 1)):
            with open(os.path.join(fr, "paper", nm + LB.RESULT_EXT), "w", encoding="utf-8") as f:
                _json.dump({"analysis": {"name": "Ic"}, "provenance": {"runs": [{"run_id": run}]}}, f)
        bd = LB.board(os.path.join(fr, "paper"))
        assert [e["name"] for e in bd] == ["Fig1", "Fig2a", "Fig10"], [e["name"] for e in bd]
        assert bd[1]["runs"] == [3] and bd[0]["analysis"] == "Ic"
        assert LB.next_name(os.path.join(fr, "paper")) == "Fig2"
        # 設定包
        st = {"style": {"x": 1}, "telegram_token": "123:abc", "result_dir": "C:/a", "recent_dbs": ["a"],
              "search_pinned": ["T_1.6K"], "search_history": ["x"], "geometry": "1x1", "cycle": ["#000"]}
        zp = os.path.join(d, "pack.zip")
        _p, n = SP.export(st, zp, "9.9")
        assert n == 3, n
        got = SP.read(zp)
        assert set(got) == {"style", "search_pinned", "cycle"}, got
        mine = {"style": {"x": 0}, "other": 1}
        assert SP.merge(mine, got) and mine["other"] == 1 and mine["style"] == {"x": 1}
        with _zf.ZipFile(os.path.join(d, "bad.zip"), "w") as z:
            z.writestr("a.txt", "x")
        try:
            SP.read(os.path.join(d, "bad.zip"))
            raise AssertionError("不是設定包要擋")
        except ValueError:
            pass
        # 色圖顯示上限：每 k 格平均，NaN 不擴散
        Z = _np.arange(4800 * 6, dtype=float).reshape(4800, 6)
        Z[0, 0] = _np.nan
        Zc = C2._display_cap(Z, cap=2400)
        assert Zc.shape == (2400, 6), Zc.shape
        assert _np.isfinite(Zc[0, 0]) and abs(Zc[1, 1] - (Z[2, 1] + Z[3, 1]) / 2) < 1e-9
        assert C2._display_cap(_np.ones((10, 10))).shape == (10, 10)
        # data_version：別的連線寫了才變
        dbp = os.path.join(d, "dv.db")
        con = _sq.connect(dbp)
        con.execute("create table t(x)")
        con.commit()

        dv = DW.DataVersion()
        assert dv.changed(dbp) is True                # 第一次：當作有變
        assert dv.changed(dbp) is False               # 沒人寫
        con.execute("insert into t values (1)")
        con.commit()
        assert dv.changed(dbp) is True and dv.changed(dbp) is False
        dv.close()
        con.close()
        # 錯誤記錄附圖
        rp, files = BR.make_report(os.path.join(d, "r.zip"), extra={}, note="", figure_png=b"\x89PNGfake")
        assert "目前的圖.png" in files
        with _zf.ZipFile(rp) as z:
            assert z.read("目前的圖.png") == b"\x89PNGfake"
    finally:
        TMP.remove(d)


def check_v283_look():
    """v2.83.0：單色圖示、深色模式存圖換白底（存完換回來）、一鍵樣式的線寬、色盲友善配色、一致的字型設定。"""
    import io as _io
    import matplotlib as _mpl
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.colors import to_hex
    from .gui import monoicons as MI, darkfig as DF, theme as T, style as ST
    assert MI.mono_always("🎨 樣式") == "◐ 樣式" and MI.mono_always("🔍 找功能") == "⌕ 找功能"
    assert MI.mono_always("⧉ 複製圖") == "⧉ 複製圖" and MI.mono_always("🦄x") == "x", MI.mono_always("🦄x")
    assert MI.mono("🎨 樣式") == "🎨 樣式" or MI.ON["on"], "關掉時原樣"
    # 深色模式：存圖時白底、字變深，存完換回來
    old_dark, old_rc = T.DARK, dict(_mpl.rcParams)
    try:
        T.DARK = True
        T.apply_mpl_style()
        fig = Figure(figsize=(3, 2))
        FigureCanvasAgg(fig)
        ax = fig.add_subplot(111)
        ax.plot([0, 1], [0, 1], label="a")
        ax.set_xlabel("x")
        ax.legend()
        assert to_hex(fig.get_facecolor()) == T.PLOT_DARK["bg"] and to_hex(ax.get_facecolor()) == T.PLOT_DARK["bg"]
        with DF.light_export(fig):
            assert to_hex(fig.get_facecolor()) == "#ffffff" and to_hex(ax.get_facecolor()) == "#ffffff"
            assert to_hex(ax.xaxis.label.get_color()) == T.PLOT_LIGHT["title"]
            fig.savefig(_io.BytesIO(), format="png", dpi=30)
        assert to_hex(fig.get_facecolor()) == T.PLOT_DARK["bg"], "存完要換回深色"
        assert to_hex(ax.xaxis.label.get_color()) != T.PLOT_LIGHT["title"]
    finally:
        T.DARK = old_dark
        _mpl.rcParams.update({k: v for k, v in old_rc.items() if k in _mpl.rcParams and not k.startswith("backend")})
    # 一鍵樣式：簡報用 → 資料線變粗；螢幕用 → 回到原本的
    fig = Figure()
    ax = fig.add_subplot(111)
    ln, = ax.plot([0, 1], [0, 1], lw=1.4, label="資料")
    ref = ax.axhline(0, lw=0.6, gid="nohover")
    ST.apply_style(fig, dict(ST.DEFAULT_STYLE, **ST.STYLE_PRESETS["簡報用（字大、線粗）"]["style"]))
    assert ln.get_linewidth() == 2.2 and ref.get_linewidth() == 0.6
    ST.apply_style(fig, dict(ST.DEFAULT_STYLE, **ST.STYLE_PRESETS["螢幕用（預設）"]["style"]))
    assert ln.get_linewidth() == 1.4
    assert len(ST.CYCLES["色盲也分得出來（Okabe–Ito）"]) == 8
    assert ("25.4 × 14.3 cm（簡報 16:9）", (25.4, 14.3)) in ST.EXPORT_PRESETS
    return "單色圖示、深色存成白底、簡報線寬 2.2、Okabe–Ito"


def check_v282_integration():
    """v2.82.0：讀 Magic Tool 的製程紀錄、冷凍機 log 判斷第幾次降溫、Telegram 附圖（假的網路）、簡報籃輸出 PowerPoint。"""
    import io as _io
    import json as _json
    import zipfile
    from datetime import datetime, timedelta
    from .core import fabinfo as FI, fridgelog as FL, telegram as TG
    d = TMP.mkdtemp("lta_v282_")
    try:
        samp = os.path.join(d, "X001")
        meas = os.path.join(samp, "measure", "cool1")
        os.makedirs(meas)
        rec = {"label": "X001", "type": "graphene", "status": {"state": "measuring"},
               "steps": [{"kind": "transfer", "params": {"layers": [["hBN", 25], ["graphene", 1], ["hBN", 38]]}},
                         {"kind": "contact", "substeps": [{"kind": "deposit", "params": {"layers": [["Cr", 5], ["Au", 70]]}}]},
                         {"kind": "afm", "params": {"hbn_nm": 37.5}}]}
        with open(os.path.join(samp, "X001.json"), "w", encoding="utf-8") as f:
            _json.dump(rec, f)
        p, got = FI.find_record(os.path.join(meas, "X001_RT.db"))
        assert got and got["label"] == "X001", p
        assert FI.top_hbn_nm(got) == 38 and FI.gate_suggestion(got)["d_nm"] == 38.0
        assert "hBN 38 / graphene 1 / hBN 25" in FI.summary(got) and "Cr/Au 5/70" in FI.summary(got), FI.summary(got)
        assert FI.find_record(os.path.join(d, "x.db")) == (None, None)
        # 冷凍機 log：兩次降溫（中間回溫一天）
        logs = os.path.join(d, "logs")
        day0 = datetime(2026, 12, 1)
        temps = [300, 3, 3, 3, 280, 300, 3, 3]
        for k, T_ in enumerate(temps):
            day = day0 + timedelta(days=k)
            fd = os.path.join(logs, day.strftime("%y-%m-%d"))
            os.makedirs(fd)
            with open(os.path.join(fd, f"CH2 T {day.strftime('%y-%m-%d')}.log"), "w", encoding="utf-8") as f:
                for h in range(0, 24, 6):
                    f.write(f"{day.strftime('%d-%m-%y')},{h:02d}:00:00,{T_:.3f}\n")
        cds = FL.cooldowns(logs)
        assert [c[0] for c in cds] == [1, 2] and cds[0][1] == "2026-12-02" and cds[1][1] == "2026-12-07", cds
        assert FL.cooldown_of("2026-12-03 10:00:00", cds) == 1 and FL.cooldown_of("2026-12-08 01:00:00", cds) == 2
        assert FL.cooldown_of("2026-12-05 10:00:00", cds) is None
        # Telegram 附圖：假的網路（不連線）
        seen = []

        class R:
            def __init__(s, body): s.body = body
            def __enter__(s): return s
            def __exit__(s, *a): return False
            def read(s): return s.body

        def opener(req, timeout=10):
            seen.append(req)
            return R(b'{"ok": true, "result": {}}')
        cfg = {"token": "123456:" + "A" * 35, "chat_id": 1}
        TG.send_photo(b"\x89PNGfake", "<b>run 5</b>", cfg, opener=opener)
        body = seen[-1].data
        assert seen[-1].full_url.endswith("/sendPhoto") and b'name="photo"' in body and b"\x89PNGfake" in body
        assert "multipart/form-data" in seen[-1].headers.get("Content-type", "")
        # 簡報籃 → PowerPoint
        os.environ["LTA_BASKET_DIR"] = os.path.join(d, "basket")
        try:
            from matplotlib.figure import Figure
            from matplotlib.backends.backend_agg import FigureCanvasAgg
            from .gui import basket_ui as BK
        except ImportError:                                       # 沒有 tkinter 的電腦：簡報籃的介面部分略過
            return "製程紀錄、降溫、Telegram 附圖（沒有 tkinter：簡報籃略過）"
        finally:
            pass
        try:
            fig = Figure(figsize=(4, 3))
            FigureCanvasAgg(fig)
            fig.add_subplot(111).plot([0, 1], [0, 1])
            os.makedirs(BK.folder(), exist_ok=True)
            fig.savefig(os.path.join(BK.folder(), "a.png"))
            items = [dict(png="a.png", title="曲線", runs=[1, 2], cards=[["Ic", "12 nA"]], params=[["平滑", "5"]], note="備註")]
            BK.save(items)
            assert len(BK.load()) == 1
            out = os.path.join(d, "x.pptx")
            assert BK.export(out) == 2
            z = zipfile.ZipFile(out)
            assert "ppt/slides/slide2.xml" in z.namelist() and "備註" in z.read("ppt/slides/slide2.xml").decode("utf-8")
            z.close()
            BK.clear()
            assert BK.load() == []
        finally:
            os.environ.pop("LTA_BASKET_DIR", None)
        return "製程紀錄（hBN 38 nm、Cr/Au）、兩次降溫、Telegram 附圖、簡報籃 2 頁"
    finally:
        TMP.remove(d)


def check_v281_physics():
    """v2.81.0：霍爾、SdH、過剩電流（BTK / OTBK）、T_c、遲滯、扣平面、0 在中間的雙色色階、資料體檢（對照解析解）。"""
    import numpy as np
    from matplotlib.figure import Figure
    from .core import physics as PH, health as HC, pipeline as PL
    from .core.measurement import Axis, Curve
    from .analysis1d import hall as HA, excess as EX, tc_rrr as TC, sweep_compare as SC, spectrum as SPC
    from .analysis2d import _common as C2
    near = lambda a, b, r=1e-3: abs(a - b) <= r * max(abs(b), 1e-300)
    assert near(PH.btk_excess(0), 4 / 3, 1e-4) and near(PH.excess_ratio(0, True), 8 / 3, 1e-4)
    for Z in (0.3, 1.0, 2.0):
        z, D = PH.z_from_excess(PH.excess_ratio(Z))
        assert near(z, Z, 1e-4) and near(D, 1 / (1 + Z * Z), 1e-3), (Z, z)
    assert near(PH.RK, 25812.807, 1e-6) and near(PH.plateau_R(2), 12906.40, 1e-5)
    assert near(PH.hall_density(1 / (PH.E * 1e16)), 1e16)

    class It:                                       # 假的一筆 run（Item 的介面）
        def __init__(s, rid, x, y, xu, yu, T=None, mode="current_bias"):
            s.run_id, s.T, s.label, s.color, s.steps = rid, T, f"run {rid}", "C0", []
            s._c = Curve(Axis("x_field" if xu == "T" else "appl_current", xu, np.asarray(x, float)),
                         Axis("meas", yu, np.asarray(y, float)), mode)
            s.ds = type("D", (), dict(units={}, data={}, dependents=[], setpoints=[]))()

        def curve(s):
            return s._c

        def iv(s):
            return s._c.x.values, s._c.y.values
    # 霍爾：R_xy = B/(n e) + 混進來的 R_xx（偶函數）→ 反對稱化後斜率對
    n0 = 2e16
    B = np.linspace(-1, 1, 401)
    Rxy = B / (n0 * PH.E) + 50 + 30 * B ** 2
    fig = Figure()
    r = HA.hall(fig, [It(1, B, Rxy, "T", "Ω"), It(2, B, 1000 + 0 * B, "T", "Ω")],
                dict(lo="", hi="", antisym=True, current="", rxx_runs="2", wl=0.5, nu=HA.NU_LINES[1]))
    n_card = dict(r.cards)["n"]
    assert n_card.startswith("2e+12") or n_card.startswith("(2.0"), r.cards
    assert PH.fmt_pm(12.345, 0.0456, "μA") == "12.345 ± 0.046 μA" and PH.fmt_pm(2.013e12, 3e10).startswith("(2.013 ± 0.030)×10¹²")
    mu = 1 / (PH.E * n0 * 500)
    assert f"{mu * 1e4:.4g}" in dict(r.cards)["μ"], r.cards
    # SdH：R_xx ∝ cos(2π B_F / B) → FFT 頻率 = B_F → n = 4 e B_F / h
    BF = 20.0
    Bs = np.linspace(2, 12, 6000)
    rxx = 100 + 5 * np.cos(2 * np.pi * BF / Bs)
    r = SPC.fft_spectrum(Figure(), [It(3, Bs, rxx, "T", "Ω")], dict(detrend="減直線", window="Hann", ylog=False,
                         show_curve=False, inv_b=True, bmin=2.0, degen="4（石墨烯：自旋 × 能谷）"))
    nsd = float(dict(r.cards)["n（SdH）"].split()[0])
    assert near(nsd, PH.sdh_density(BF, 4) * 1e-4, 0.03), (nsd, r.cards)
    # 過剩電流：V = R_N (I − sgn(I)·I_exc) 在高偏壓、中間超導
    RN, Iexc, Ic = 100.0, 50e-9, 200e-9
    I = np.linspace(-3e-6, 3e-6, 3001)
    V = np.where(np.abs(I) < Ic, 0.0, RN * (I - np.sign(I) * Iexc))
    delta = PH.bcs_gap(1.2)
    r = EX.excess_current(Figure(), [It(4, I, V, "A", "V")], dict(vmin=0.1, delta=0.0, tc=1.2,
                          junction=EX.JUNCTIONS[0], ic_v=1.0))
    assert dict(r.cards)["I_exc"].startswith("50"), r.cards
    assert near(float(dict(r.cards)["eI_excR_N/Δ"]), PH.E * Iexc * RN / delta, 0.01)
    # T_c：sigmoid，50 % 在 5 K；升溫降溫各一次差 20 mK
    T1 = np.linspace(2, 8, 300)
    T = np.r_[T1, T1[::-1]]
    R = np.r_[100 / (1 + np.exp(-(T1 - 5.01) / 0.05)), 100 / (1 + np.exp(-(T1[::-1] - 4.99) / 0.05))]
    lv, rn = PH.tc_levels(T1, 100 / (1 + np.exp(-(T1 - 5) / 0.05)))
    assert near(lv[0.5], 5.0, 2e-3) and near(rn, 100, 0.01), (lv, rn)
    r = TC.tc_rrr(Figure(), [It(5, T, R, "K", "Ω")], dict(dirs=TC.DIRS[0], rn_T=0.0, logy=False))
    assert "升降溫差" in dict(r.cards), r.cards
    # 遲滯：去程在 I = 1 跳、回程在 I = 0.5 跳
    x = np.r_[np.linspace(0, 2, 400), np.linspace(2, 0, 400)]
    y = np.r_[np.where(np.linspace(0, 2, 400) > 1, 1.0, 0.0), np.where(np.linspace(2, 0, 400) > 0.5, 1.0, 0.0)]
    h = SC.hysteresis(x, y)
    assert h and len(h["regions"]) == 1 and near(h["regions"][0][0], 0.5, 0.02) and near(h["regions"][0][1], 1.0, 0.02), h["regions"]
    # 扣平面
    F, S = np.meshgrid(np.linspace(0, 1, 30), np.linspace(0, 2, 20))
    Z = 3 + 2 * F - 5 * S
    assert np.allclose(PL.sub_plane(F, Z, S), 0, atol=1e-9)
    # 雙色色盤：自動範圍 0 在中間；手動不動
    assert C2.centered(C2.color_limits(np.array([-1.0, 3.0, 0.5]), C2.RANGES[1]), "RdBu_r") == (-3.0, 3.0)
    assert C2.centered((-1.0, 3.0), "RdBu_r") == (-1.0, 3.0) and C2.centered(C2.color_limits(np.array([-1.0, 3.0]), C2.RANGES[1]), "magma") == (-1.0, 3.0)
    # 資料體檢
    info = type("I", (), dict(n_points=5, duration_s=float("nan"), measured=["meas_voltage_Lockin1"]))()
    hs = HC.meta_checks(info, tau=0.3)
    assert any("點數太少" in t for t in hs) and any("中斷" in t for t in hs), hs
    info.n_points, info.duration_s = 100, 10.0
    assert any("掃太快" in t for t in HC.meta_checks(info, tau=0.3)) and not HC.meta_checks(info, tau=0.01)
    yy = np.sin(np.linspace(0, 6, 500))
    yy[::20] += 5
    ds = type("D", (), dict(data={"V": yy, "I": np.arange(500.0), "phase": np.full(500, 40.0)},
                            units={"phase": "deg"}, dependents=["V", "phase"], setpoints=["I"]))()
    hd = HC.data_checks(ds)
    assert any("跳點" in t for t in hd) and any("相位" in t for t in hd), hd
    snap = {"station": {"instruments": {"li": {"parameters": {"time_constant": {"value": 0.1, "unit": "s"}}}}}}
    assert near(HC.tau_from_snapshot(snap), 0.1)
    return "BTK 4/3、霍爾 n、μ、SdH n、I_exc、T_c、遲滯、扣平面、雙色色階、體檢"


def check_v280_parse():
    """v2.80.0：數字的寫法（1n、1 nA、2.5k）、結果卡 → Excel / LaTeX 表格。"""
    from .core import numparse as NP, cardtable as CT
    from .core.registry import P
    near = lambda a, b: abs(a - b) <= 1e-12 * max(1.0, abs(b))
    assert near(NP.parse("1n"), 1e-9) and near(NP.parse("1e-9"), 1e-9) and near(NP.parse("2.5k"), 2500)
    assert near(NP.parse("−3"), -3) and near(NP.parse("4K"), 4.0), "4K 是溫度不是 4000"
    assert near(NP.parse("1 nA", "門檻（μA）"), 1e-3), "名稱寫 μA：1 nA = 0.001"
    assert near(NP.parse("5 mT", "B（T）"), 5e-3)
    assert NP.explain("0.5") == "" and NP.explain("1n").startswith("=") and NP.explain("abc").startswith("⚠")
    try:
        NP.parse("abc")
        raise AssertionError("看不懂的要報錯")
    except ValueError:
        pass
    p = P("thr", "門檻（μA）", 1.0)
    assert near(p.parse("200 nA"), 0.2) and near(p.parse("3"), 3.0)
    assert P("n", "點數", 5).parse("1k") == 1000
    cards = [("Ic", "12.3 ± 0.4 μA"), ("R_N", "52 Ω"), ("判斷", "對稱")]
    tsv = CT.to_tsv(cards).splitlines()
    assert tsv[1].split("\t") == ["Ic", "12.3", "0.4", "μA"], tsv
    tex = CT.to_latex(cards)
    assert r"12.3 \pm 0.4" in tex and r"\mu" in tex and r"R\_N" in tex, tex
    assert "| Ic | 12.3 ± 0.4 μA |" in CT.to_markdown(cards)
    return "1n / 1 nA / 2.5k 看得懂、結果卡表格三種格式"


def check_button_styles():
    """v2.101.0（建議 28 按鈕風格統一）：介面上的 ttk 按鈕都要指定樣式（Accent 主要動作、Ghost 一般、Small 小按鈕），
    不要混著用沒設樣式的灰色系統按鈕。"""
    import re
    root = os.path.dirname(os.path.abspath(__file__))
    bad = []
    for sub in ("gui", "measure"):
        d = os.path.join(root, sub)
        for name in sorted(os.listdir(d)):
            if not name.endswith(".py"):
                continue
            s = open(os.path.join(d, name), encoding="utf-8").read()
            for m in re.finditer(r"ttk\.Button\(", s):
                i, depth = m.end(), 1
                while depth and i < len(s):
                    depth += {"(": 1, ")": -1}.get(s[i], 0)
                    i += 1
                call = s[m.start():i]
                if "style=" not in call and "bench" not in s[max(0, m.start() - 600):m.start()]:
                    bad.append(f"{sub}/{name}:{s.count(chr(10), 0, m.start()) + 1}")
    assert not bad, "這些按鈕沒有指定樣式（Accent／Ghost／Small）：" + "、".join(bad[:10])


def check_palette_rows():
    """v2.102.0：Ctrl+K 太長的一列只放前半段（完整的在說明）；短的不動。"""
    from .gui.guide import CommandPalette as CP
    long_ = "　· Ic 的定義（台階來源）　名稱: 正側線, 負側線 = outer: outer +, outer -; inner: inner +, inner -"
    sh = CP.short_row(long_)
    assert sh.endswith("…") and "Ic 的定義" in sh and "outer" not in sh, sh
    assert CP.short_row("↯ 切換電流 Ic vs B（磁場）") == "↯ 切換電流 Ic vs B（磁場）"
    w = sum(2 if ord(c) > 0x2e80 else 1 for c in CP.short_row("　· " + "很長的名字" * 20))
    assert w <= CP.ROW_MAX * 2, w


def check_stall_where():
    """v2.114.0：畫面卡住時記下主執行緒停在哪（只記檔名、行號、函式；不記資料）。沒卡住不記；一次卡住只記一次。"""
    import sys
    import threading
    from .gui import perflog as PL
    txt = PL.where_text(sys._getframe())
    assert "selftest.py:" in txt and "check_stall_where" in txt.split(" ← ")[0], txt
    assert PL.where_text(None) == ""
    pl = PL.PerfLog.__new__(PL.PerfLog)
    pl._where = None
    pl._expect = time.perf_counter() + 10                      # 沒卡住
    assert pl._watch_once(threading.get_ident(), 0.45) is False and pl._where is None
    pl._expect = time.perf_counter() - 2                       # 已經晚 2 秒
    assert pl._watch_once(threading.get_ident(), 0.45) is True and "selftest.py" in pl._where
    first = pl._where
    assert pl._watch_once(threading.get_ident(), 0.45) is False and pl._where == first
    return "卡住才記、只記程式位置"


def check_raw_mode():
    """v2.115.0（使用者 2026-12-23）：原始資料模式 —— 會動到資料的參數一次當成不處理；有處理在作用時列出標籤；
    第一條切線沒勾 B₀ 時畫在 B = 0。"""
    import copy
    from .core import registry as RG, pipeline as PL, spikes as SP
    from .core.registry import load_analyses
    from .gui import app_raw as AR
    from .analysis2d import _common as C
    reg = {a.name: a for lst in load_analyses().values() for a in lst}
    assert copy.deepcopy(RG.NO_RAW) is RG.NO_RAW and copy.copy(RG.NO_RAW) is RG.NO_RAW
    marked = 0
    for a in reg.values():
        p0 = {q.key: q.default for q in a.params}
        rawp = RG.raw_params(a, p0)
        assert RG.proc_tags(a, rawp) == [], (a.name, RG.proc_tags(a, rawp))       # 原始模式下一定沒有標籤
        for q in a.params:
            if q.raw is not RG.NO_RAW:
                marked += 1
                assert rawp[q.key] == ({} if q.per_item else q.raw), (a.name, q.key)
                if q.kind == "choice":
                    assert q.raw in q.choices, (a.name, q.key, q.raw)
            else:
                assert rawp[q.key] == p0[q.key], (a.name, q.key)                   # 其他參數不動
            if q.key in ("shift", "center"):
                assert q.raw is False and q.tag == "B − B₀", (a.name, q.key)
    assert marked >= 25, marked
    a = next(x for x in reg.values() if any(q.key == "shift" for q in x.params) and any(q.key == "smooth" for q in x.params))
    p = {q.key: q.default for q in a.params}
    p.update(shift=True, smooth=5, x0="")
    tags = RG.proc_tags(a, p)
    assert "B − B₀" in tags and "平滑 5" in tags, tags
    rp = RG.raw_params(a, p)
    assert rp["shift"] is False and rp["smooth"] == 0 and p["shift"] is True, "raw_params 不能改到原本的 dict"
    # 資料處理的步驟 → 短標籤
    st = [dict(PL.new_step("smooth"), window="7"), PL.new_step("bg"), PL.new_step("deriv")]
    assert PL.short_tags(st) == ["平滑 7", "扣背景", "微分"], PL.short_tags(st)
    assert PL.short_tags([]) == []
    # 移除的點：原始模式先放回來（紀錄不動）
    keep = copy.deepcopy(SP.SPIKES)
    try:
        SP.SPIKES.clear()
        SP.toggle(7, "V", [3, 4], on=True)
        assert SP.removed(7, "V") == {3, 4} and SP.key_of(7, "V") == (3, 4)
        SP.pause(True)
        y = np.arange(6.0)
        assert SP.removed(7, "V") == set() and SP.apply(y, 7, "V") is y and SP.key_of(7, "V") == ()
        assert SP.recorded(7, "V") == {3, 4} and SP.count(7) == 2, "紀錄要還在"
        SP.pause(False)
        assert np.isnan(SP.apply(y, 7, "V")[3])
    finally:
        SP.pause(False)
        SP.SPIKES.clear()
        SP.SPIKES.update(keep)
    # 第一條切線：有平移 → 0；沒平移的磁場、範圍包含 0 → 0；沒包含 0 或不是磁場 → 中間
    xs = np.linspace(-2.0, 6.0, 41)
    assert C.first_cut_x(xs, origin_line=True) == 0.0
    assert C.first_cut_x(xs, zero_cut=True) == 0.0
    assert abs(C.first_cut_x(xs) - xs[20]) < 1e-12
    assert abs(C.first_cut_x(np.linspace(1.0, 5.0, 11), zero_cut=True) - 3.0) < 1e-12
    # 檔名、圖上的字
    assert AR.tags_text(["平滑 5", "B − B₀"]) == "平滑 5 · B − B₀" and AR.tags_text(["平滑 5"], raw=True) == "原始"
    assert AR.name_suffix(["平滑 5", "B − B₀", "÷ I_ac"]) == "_平滑5_B-B₀_Iac", AR.name_suffix(["平滑 5", "B − B₀", "÷ I_ac"])
    assert AR.name_suffix([], raw=True) == "_原始" and AR.name_suffix([]) == ""
    return f"{marked} 個參數標了「不處理」的值；標籤 {tags}"


def check_fx():
    """v2.115.0（使用者 2026-12-23）：外觀效果的小工具 —— 漸層的顏色、圓角、動態島的字。"""
    from .gui import fx as FX, island as IS
    from .gui import app as APP
    r = FX.ramp("#000000", "#ffffff", 5)
    assert r[0] == "#000000" and r[-1] == "#ffffff" and r[2] == "#808080" and len(r) == 5, r
    assert FX.ramp("#2563eb", "#2563eb", 3) == ["#2563eb"] * 3 and len(FX.ramp("#fff", "#000", 1)) == 1
    cuts = FX.corner_cuts(6)
    assert len(cuts) == 6 and cuts == sorted(cuts, reverse=True) and cuts[0] >= 3 and cuts[-1] == 0, cuts
    assert FX.corner_cuts(0) == []
    c1, c2 = FX.pair("1D")
    assert c1 == FX.T.ACCENTS["1D"]["main"] and c2 != c1
    sh = FX.shades(c1, c2)
    assert set(sh) == {"normal", "hover", "down"} and sh["hover"] != sh["normal"] != sh["down"]
    assert IS.clip("a  b\n c") == "a b c" and len(IS.clip("字" * 80)) == IS.MAX_CHARS and IS.clip("字" * 80).endswith("…")
    assert IS.busy_text(3, 7, "讀取資料") == "讀取資料　3/7" and IS.busy_text(1, 0, "畫圖") == "畫圖"
    assert APP.island_text("已存圖：run9.png（412 KB；另存結果檔）", "ok") == "✓ 已存圖：run9.png"
    assert APP.island_text("✗ 讀不到", "error") == "✗ 讀不到" and APP.island_text("注意。後面", "warn") == "⚠ 注意"
    assert not APP.island_worthy("完成：曲線，3 筆，0.2 s") and APP.island_worthy("已複製")
    from .gui.colors import THEME_PRESETS, legacy_theme
    from .gui import theme as T_
    for name in ("灰藍（低彩度）", "高對比（投影用）"):
        assert name in THEME_PRESETS, name
        t = legacy_theme(**THEME_PRESETS[name])
        assert t and t.get("CARD") and t.get("TEXT"), name
        assert T_.theme_palette({"theme_preset": name}), name
    return f"漸層 {len(r)} 色、圓角 {cuts}、主題 {len(THEME_PRESETS)} 套"


KNOWN_SWALLOWED = {                              # 自我測試裡故意製造、已經確認無害的：(檔名, 函式, 錯誤種類) → 為什麼可以忽略
    ("app.py", "_warm_figure", "ValueError"): "測試故意放一個壞的數學式，看軟體會不會當掉",
}
_WINDOW_GONE = ("bad window path", "invalid command name", "application has been destroyed", "can't invoke")


def swallowed_problems(watch):
    """整個自我測試裡被 `_swallowed()` 忽略的錯誤（quiet.WATCH）→ 要看的那幾個（v2.145.0）。
    v2.144.0 的「移開圖例」在 matplotlib 3.5 遇到色條就 AttributeError，被吞掉、整段沒作用，測試照樣全過。
    不算：檔案讀不到（OSError）、視窗已經關掉（TclError 的那幾句）、KNOWN_SWALLOWED 裡寫了原因的。"""
    out = []
    for (fn, func, err, at), (n, msg) in sorted(watch.items()):
        if (fn, func, err) in KNOWN_SWALLOWED or (err == "TclError" and any(t in msg for t in _WINDOW_GONE)):
            continue
        kind = getattr(__import__("builtins"), err, None)
        if isinstance(kind, type) and issubclass(kind, OSError):
            continue
        out.append(f"{fn} 的 {func}：{err}（{n} 次；出錯的地方 {at or fn}，{msg}）")
    return out


def check_swallowed(log):
    """被忽略的錯誤也算沒通過。在使用者的電腦上（收更新）只列出來、不擋：那台可能少裝可有可無的套件；雲端和 Linux 一定擋。"""
    from .core import quiet as Q
    fake = {("a.py", "tidy", "AttributeError", "b.py:f"): [1, "第 3 行：沒有這個方法"], ("a.py", "x", "TclError", ""): [2, 'bad window path name ".!f"'],
            ("a.py", "x", "TclError", "a.py:x"): [1, 'unknown option "-text"'], ("a.py", "r", "FileNotFoundError", ""): [1, "x"],
            ("a.py", "r", "PermissionError", ""): [1, "x"], ("app.py", "_warm_figure", "ValueError", ""): [1, "x"]}
    got = swallowed_problems(fake)
    assert len(got) == 2 and "tidy：AttributeError" in got[0] and "unknown option" in got[1], got
    keep, Q.WATCH = Q.WATCH, {}
    try:
        try:
            _it = object()
            _it.nope
        except Exception:
            Q.swallowed()
        assert list(Q.WATCH) == [("selftest.py", "check_swallowed", "AttributeError", "selftest.py:check_swallowed")], Q.WATCH
    finally:
        Q.WATCH = keep
    bad = swallowed_problems(Q.WATCH or {})
    text = "這些錯誤被忽略了，功能可能沒有作用（修好它，或在 KNOWN_SWALLOWED 寫明為什麼無害）：\n    " + "\n    ".join(bad)
    if bad and not (os.environ.get("CI") or os.environ.get("LTA_STRICT") or sys.platform.startswith("linux")):
        log("    ⚠ " + text)
        return f"{len(bad)} 個（只列出來，不影響收更新）"
    assert not bad, text
    return f"沒有；另外 {len(Q.WATCH or {})} 種是視窗關掉、讀不到檔案這類"


def check_peak_width():
    """v2.143.0：半高寬對照真值（Gauss、Lorentz、兩側的底不一樣高、有雜訊），± 誤差合理，太窄的要標成被量測間隔限制，旁邊有大 100 倍的峰也要找得到。"""
    from .core import peakwidth as PW
    from .analysis1d._common import compute_derivative, METHODS
    from .analysis1d import peak_width as W
    rng = np.random.default_rng(3)
    dx = 0.5
    x = np.arange(-250, 250 + dx / 2, dx)
    fine = np.arange(-250, 250.001, 0.01)

    def deriv(a, b):
        return compute_derivative(a, b, METHODS[0], 11, 3, True)

    def one(w, shape="g", step=0.0, sig=0.01, big=0.0, c=60.0):
        u = (fine - c) / w
        d = (np.exp(-4 * np.log(2) * u ** 2) if shape == "g" else 1 / (1 + 4 * u ** 2)) + step * (fine > c)
        d = d + big * np.exp(-((fine - 134) / 1.5) ** 2)
        V = np.interp(x, fine, np.cumsum(d) * 0.01) + rng.normal(0, sig * dx / np.sqrt(2), x.size)
        xd, dd = deriv(x, V)
        k = PW.track([(xd, dd)], 1)[0]
        assert k is not None, ("找不到峰", w, shape, step, sig, big)
        return PW.measure(xd, dd, k, res=PW.width_of_step(deriv, dx))
    worst = 0.0
    for w, shape, step, sig in ((10, "g", 0, 0.01), (10, "l", 0, 0.01), (5, "g", 0, 0.03), (3, "g", 0.1, 0.02), (10, "g", 0.2, 0.01), (10, "g", 0, 0.05)):
        got = [one(w, shape, step, sig, c=60 + rng.uniform(-0.5, 0.5) * dx) for _ in range(40)]
        f = np.array([q["fwhm"] for q in got])
        e = np.array([q["err"] for q in got])
        bias = abs(f.mean() / w - 1)
        worst = max(worst, bias)
        assert bias < 0.03, (w, shape, step, sig, f.mean())
        assert 0.6 < np.median(e) / max(np.std(f), 1e-9) < 3.5 and not any(q["limited"] for q in got), (w, shape, np.median(e), np.std(f))
        assert abs(got[0]["x0"] - 60) < 0.3 * w
    lim = [one(0.05, sig=0.001) for _ in range(5)]                       # 一格之內跳上去：寬度 = 量測間隔，要說是上限
    lim += [one(0.4, sig=0.02, c=60 + f_ * dx) for f_ in np.linspace(-0.5, 0.5, 21)]      # 落在兩點中間會量成兩格寬：一樣是上限
    assert all(q["limited"] and 0.9 * dx < q["fwhm"] < 2.5 * dx for q in lim), [(q["fwhm"], q["limited"]) for q in lim]
    assert not one(2.0, sig=0.01)["limited"], "四格寬的峰量得準，不用標"
    edge = np.where(np.abs(fine) < 130, 0.9, 1.05) + 0.15 * np.exp(-((np.abs(fine) - 138) / 9) ** 2)      # 台階邊緣的小凸起（比較靠近 0）不是要找的峰
    dd_ = edge + 5 * np.exp(-((fine - 200) / 3) ** 2) + 3 * np.exp(-((fine + 180) / 3) ** 2)
    xd, dd = deriv(x, np.interp(x, fine, np.cumsum(dd_) * 0.01) + rng.normal(0, 0.002, x.size))
    assert abs(xd[PW.track([(xd, dd)], 1)[0]] - 200) < 1.5 and abs(xd[PW.track([(xd, dd)], -1)[0]] + 180) < 1.5
    assert abs(one(5, big=100.0)["fwhm"] - 5) < 0.3, "旁邊有高 100 倍的峰也要量得到"
    # v2.145.0：太窄的峰 → 建議重掃；照建議的範圍和間隔真的再量一次，寬度要對、不再是「≤」
    assert [PW.nice_down(v) for v in (0.1, 0.13, 0.4, 7.0, 1.0)] == [0.1, 0.1, 0.2, 5.0, 1.0] and not np.isfinite(PW.nice_down(0))
    for w_ in (0.3, 0.6, 1.0):
        q_ = one(w_, sig=0.002, c=60.13)
        assert q_["limited"], w_
        s_ = PW.rescan(q_, x[0], x[-1])
        assert s_["step"] == 0.1 and s_["a"] < 60 - 5 * w_ and s_["b"] > 60 + 5 * w_ and s_["n"] == int(round((s_["b"] - s_["a"]) / 0.1)) + 1 < 400, s_
        x2_ = np.linspace(s_["a"], s_["b"], s_["n"])
        ff_ = np.linspace(s_["a"] - 1, s_["b"] + 1, 20001)
        v2_ = np.interp(x2_, ff_, np.cumsum(np.exp(-4 * np.log(2) * ((ff_ - 60.13) / w_) ** 2)) * (ff_[1] - ff_[0]))
        xd_, dd2_ = deriv(x2_, v2_)
        m2_ = PW.measure(xd_, dd2_, int(np.argmax(dd2_)), res=PW.width_of_step(deriv, s_["step"]))
        assert not m2_["limited"] and abs(m2_["fwhm"] / w_ - 1) < 0.08, (w_, m2_["fwhm"], s_)
    s_ = PW.rescan(dict(x0=248.0, fwhm=1.0, dx=0.5), x[0], x[-1])
    assert s_["b"] <= 250 + 1e-9, "不建議掃超過這次的最大電流"
    al_ = PW.rescan_all([("a", dict(a=1.0, b=3.0, step=0.1, n=21)), ("b", None), ("c", dict(a=2.0, b=5.0, step=0.05, n=61))])
    assert al_["a"] == 1.0 and al_["b"] == 5.0 and al_["step"] == 0.05 and al_["n"] == 81, al_
    sg = PW.width_of_step(lambda a, b: compute_derivative(a, b, METHODS[1], 11, 3, True), dx)
    assert 3 * dx < sg < 11 * dx, ("平滑後的分辨率要變差", sg)
    # 追同一個峰：位置隨溫度往內移；手動指定、不要這一筆
    cur = []
    for c in (80, 76, 70, 62, 52):
        d = 20 * np.exp(-((fine - c) / 2) ** 2) + 200 * np.exp(-((fine - 134) / 2) ** 2) + 15 * np.exp(-((fine + 30) / 2) ** 2)
        cur.append(deriv(x, np.interp(x, fine, np.cumsum(d) * 0.01) + rng.normal(0, 0.05, x.size)))
    at = [cur[i][0][k] for i, k in enumerate(PW.track(cur, 1))]
    assert np.allclose(at, (80, 76, 70, 62, 52), atol=1.0), at
    assert np.allclose([cur[i][0][k] for i, k in enumerate(PW.track(cur, 1, rule="max"))], 134, atol=1.0)
    assert np.allclose([cur[i][0][k] for i, k in enumerate(PW.track(cur, -1))], -30, atol=1.0)
    ks = PW.track(cur, 1, manual={1: None, 2: 133.0})
    assert ks[1] is None and abs(cur[2][0][ks[2]] - 134) < 1.0
    # 逐筆設定的文字：正、負兩邊各自記，不會互相蓋掉
    sx = 1e-6
    t = W.set_at("", 1, "12.3 μA", sx)
    t = W.set_at(t, -1, "-11 μA", sx)
    assert abs(W.get_at(t, 1, sx) - 12.3e-6) < 1e-12 and abs(W.get_at(t, -1, sx) + 11e-6) < 1e-12, t
    t = W.set_at(t, 1, "none+", sx)
    assert W.get_at(t, 1, sx) is None and abs(W.get_at(t, -1, sx) + 11e-6) < 1e-12, t
    assert W.get_at(W.set_at(t, 1, "", sx), 1, sx) == "" and W.get_at("12.3", 1, sx) == 12.3 * sx
    h = W.set_at(W.set_at("", 1, "11.8 μA ~ 12.6 μA", sx), -1, "-12 μA ~ -11 μA", sx)
    assert np.allclose(W.get_half(h, 1, sx), (11.8e-6, 12.6e-6)) and np.allclose(W.get_half(h, -1, sx), (-12e-6, -11e-6)), h
    h = W.set_at(h, 1, "11.5 μA ~ 12.6 μA", sx)
    assert np.allclose(W.get_half(h, 1, sx), (11.5e-6, 12.6e-6)) and h.count("~") == 2
    # v2.149.0：框要比的峰（數字都是編的）。±200 有高 5 的窄峰、外面（正常態）雜訊 0.15；靠近 0 的峰只有 0.25 高、隨溫度變寬、往內移，
    # 只有中間幾個溫度有。自動挑的會挑到 ±200 那個（矮的不夠明顯）；框 10～45 → 挑到矮的，寬度對、沒有的溫度說沒有
    xs = np.arange(-400, 400.05, 0.1)
    cur9, truth9 = [], []
    for i_ in range(12):
        d9 = 0.02 + np.where(np.abs(xs) > 201, 0.9, 0.0) + 5.0 * np.exp(-4 * np.log(2) * ((xs - 200.7 + 0.1 * i_) / 0.3) ** 2) \
            + 4.5 * np.exp(-4 * np.log(2) * ((xs + 200.2 - 0.1 * i_) / 0.3) ** 2)
        has9, w9, c9 = 2 <= i_ <= 8, 2.0 + 0.3 * i_, 30 - 1.2 * i_
        if has9:
            d9 = d9 + 0.25 * np.exp(-4 * np.log(2) * ((xs - c9) / w9) ** 2) + 0.1 * np.exp(-4 * np.log(2) * ((xs + c9 - 8) / (0.8 * w9)) ** 2)
        cur9.append((xs, d9 + rng.normal(0, 1, xs.size) * np.where(np.abs(xs) > 201, 0.15, 0.005)))
        truth9.append((has9, c9, w9))
    assert all(abs(xs[k_] - 200) < 1.5 for k_ in PW.track(cur9, 1)), "自動挑：挑到 +200 的高峰（矮的不夠明顯）"
    assert PW.local_noise(xs, cur9[3][1], 10.0, 45.0) < 0.5 * PW.noise_of(cur9[3][1]), "框裡的雜訊要用附近的，不是整條的"
    worst9 = 0.0
    for (has9, c9, w9), k_, (x9, d9) in zip(truth9, PW.track_in(cur9, 10.0, 45.0), cur9):
        assert (k_ is not None) == has9, ("有沒有峰要對", has9, k_)
        if has9:
            m9 = PW.measure(x9, d9, k_)
            assert abs(m9["x0"] - c9) < 0.5 and abs(m9["fwhm"] / w9 - 1) < 0.08 and not m9["limited"], (c9, w9, m9["x0"], m9["fwhm"])
            worst9 = max(worst9, abs(m9["fwhm"] / w9 - 1))
    got9 = PW.track_in(cur9, -45.0, -10.0)
    assert [k_ is not None for k_ in got9] == [t_[0] for t_ in truth9] and all(abs(xs[k_] + c_ - 8) < 0.8 for k_, (h_, c_, _w) in zip(got9, truth9) if h_)
    assert all(abs(xs[k_] - 200) < 1.5 for k_ in PW.track_in(cur9, 190.0, 210.0)), "高的那個峰框起來也照樣量得到"
    assert PW.track_in(cur9, 80.0, 120.0) == [None] * 12 and PW.pick_in(xs, cur9[0][1], 60.0, 60.1) is None, "框裡沒有峰 → 沒有，不能把雜訊當成峰"
    assert PW.track_in(cur9, 10.0, 45.0, manual={3: None, 4: 200.0})[3] is None
    two9 = 1.0 * np.exp(-((xs - 10) / 1.0) ** 2) + 0.9 * np.exp(-((xs - 18) / 1.0) ** 2)     # 框裡兩個差不多的峰：跟著上一個溫度的位置
    assert abs(xs[PW.pick_in(xs, two9, 5.0, 25.0)] - 10) < 0.3 and abs(xs[PW.pick_in(xs, two9, 5.0, 25.0, prev=17.0)] - 18) < 0.3
    # 框的範圍寫成文字、名字、對面對稱的位置、逐筆設定各組不互相蓋掉
    u9 = "μA"
    t9, n9 = W.add_peak("", 40e-6, 10e-6, sx, u9)
    assert (t9, n9) == ("A: 10 μA ~ 40 μA", "A")
    t9, n9 = W.add_peak(t9, 190e-6, 210e-6, sx, u9)
    assert n9 == "B" and W.parse_peaks(t9, sx)[1][0] == "B" and abs(W.parse_peaks(t9, sx)[1][2] - 210e-6) < 1e-12
    t9b, n9 = W.add_peak(t9, 12e-6, 36e-6, sx, u9)                                             # 和 A 重疊一半以上 = 改 A 的範圍
    assert n9 == "A" and t9b.startswith("A: 12 μA ~ 36 μA") and len(W.parse_peaks(t9b, sx)) == 2
    assert [q_[0] for q_ in W.parse_peaks("10~40; 小峰: -30 μA ~ -8 μA; 亂打的; 9~3", sx)] == ["A", "小峰", "B"], "沒寫單位 = 顯示的單位；看不懂的跳過"
    full9 = t9
    for a_ in (50, 70, 90, 110):
        full9 = W.add_peak(full9, a_ * 1e-6, (a_ + 10) * 1e-6, sx, u9)[0]
    assert len(W.parse_peaks(full9, sx)) == W.MAX_PEAKS and W.add_peak(full9, 300e-6, 310e-6, sx, u9) == (full9, None), "最多 6 個"
    assert W.remove_peak(t9, -200e-6, sx, u9) == ("A: 10 μA ~ 40 μA", "B") and W.remove_peak(t9, -200e-6, sx, u9, mirror=False) is None
    assert W.remove_peak(t9, 60e-6, sx, u9) is None and W.remove_peak("A: 10 μA ~ 40 μA", 20e-6, sx, u9) == ("", "A")
    g9 = W.groups_of({"peaks": t9, "mirror": True, "side": W.SIDES[0]}, sx)
    assert [(g_.name, g_.side, g_.mirrored) for g_ in g9] == [("A", 1, False), ("A", -1, True), ("B", 1, False), ("B", -1, True)]
    assert abs(g9[1].lo + 40e-6) < 1e-12 and [g_.short() for g_ in g9] == ["A＋", "A−", "B＋", "B−"] and g9[0].label("I") == "A · I > 0"
    assert len(W.groups_of({"peaks": t9, "mirror": False}, sx)) == 2
    assert len(W.groups_of({"peaks": t9 + "; C: -211 μA ~ -189 μA", "mirror": True}, sx)) == 4, "對面自己框了：用框的，不再自動加一個"
    gx9 = W.groups_of({"peaks": "Z: -3 μA ~ 3 μA", "mirror": True}, sx)
    assert len(gx9) == 1 and gx9[0].crossing and gx9[0].label("I") == "Z", "跨過 0 的沒有對面"
    assert [g_.side for g_ in W.groups_of({"peaks": "", "side": W.SIDES[2]}, sx)] == [1, -1] and not W.groups_of({"side": W.SIDES[1]}, sx)[0].target
    assert W.style_of(g9[0], g9)[0] != W.style_of(g9[2], g9)[0] and W.style_of(g9[0], g9)[0] == W.style_of(g9[1], g9)[0], "一個峰一個顏色，對面同色"
    assert W.style_of(g9[1], g9)[1:] == ("s", "--") and W.style_of(W.Group(1), [W.Group(1), W.Group(-1)]) == (W.SIDE_COLORS[1], "o", "-")
    o9 = W.set_at(W.set_at(W.set_at("", g9[0], "12.3 μA", sx), g9[2], "200 μA", sx), g9[1], g9[1].none_text(sx, u9), sx)
    assert abs(W.get_at(o9, g9[0], sx) - 12.3e-6) < 1e-12 and W.get_at(o9, g9[1], sx) is None and abs(W.get_at(o9, g9[2], sx) - 200e-6) < 1e-12 \
        and W.get_at(o9, g9[3], sx) == "", o9
    assert W.get_at(W.set_at(o9, g9[1], "", sx), g9[1], sx) == "" and W.get_at("none", g9[2], sx) is None and W.get_at("none+", g9[0], sx) == ""
    h9 = W.set_at(W.set_at("", g9[0], "11 μA ~ 13 μA", sx), g9[2], "199 μA ~ 201 μA", sx)
    assert np.allclose(W.get_half(h9, g9[0], sx), (11e-6, 13e-6)) and np.allclose(W.get_half(h9, g9[2], sx), (199e-6, 201e-6)) and W.get_half(h9, g9[1], sx) is None
    # v2.154.0：圖例換排法重做（4 欄 → 1 欄）：名字、改過的名字、藏起來的樣子、標題都要照舊
    from matplotlib.figure import Figure as _F54
    from .analysis1d._common import relegend, legend_ncols
    axl = _F54().add_subplot(111)
    for k_ in range(6):
        axl.plot([0, 1], [k_, k_], label=f"{k_} K")
    lg0 = axl.legend(ncol=4, title="溫度")
    assert legend_ncols(lg0) == 4
    lg0.get_texts()[2].lta_orig = "2 K"
    lg0.get_texts()[2].set_text("我改的")
    lg0.get_texts()[4].set_alpha(0.3)
    lg1 = relegend(axl, lg0, ncol=1)
    assert lg1 is axl.get_legend() and legend_ncols(lg1) == 1 and [t_.get_text() for t_ in lg1.get_texts()] == ["0 K", "1 K", "我改的", "3 K", "4 K", "5 K"]
    assert lg1.get_texts()[2].lta_orig == "2 K" and lg1.get_texts()[4].get_alpha() == 0.3 and lg1.get_title().get_text() == "溫度"
    # v2.150.0：拖框的邊
    assert W.move_edge("A: 10 μA ~ 40 μA", "A", "hi", 50e-6, sx, u9) == "A: 10 μA ~ 50 μA"
    assert W.move_edge("A: 10 μA ~ 40 μA", "A", "lo", 60e-6, sx, u9) == "A: 40 μA ~ 60 μA", "拖過另一邊 = 兩邊對調"
    assert W.move_edge("A: 10 μA ~ 40 μA", "A", "lo", -45e-6, sx, u9, mirrored=True) == "A: 10 μA ~ 45 μA", "拖對面那一個的外側 = 改原本的外側"
    assert W.move_edge("A: 10 μA ~ 40 μA", "A", "hi", -5e-6, sx, u9, mirrored=True) == "A: 5 μA ~ 40 μA"
    assert W.move_edge(t9, "B", "lo", 180e-6, sx, u9) == "A: 10 μA ~ 40 μA; B: 180 μA ~ 210 μA", "只改那一個"
    assert W.move_edge(t9, "X", "lo", 1e-6, sx, u9) == t9 and W.move_edge("A: 10 μA ~ 40 μA", "A", "lo", 40e-6, sx, u9) == "A: 10 μA ~ 40 μA"
    assert W.remove_named(t9, "A", sx, u9) == "B: 190 μA ~ 210 μA" and W.remove_named("A: 10 μA ~ 40 μA", "A", sx, u9) == ""
    return (f"6 種情況平均差最多 {worst:.1%}；一格寬的峰標成上限；平滑 11 點的分辨率 {sg / dx:.1f} 格；"
            f"框的矮峰（旁邊有高 20 倍的、外面雜訊大 30 倍）寬度差最多 {worst9:.1%}")


def operate_widgets(root):
    """換過外觀（gui/skin.py）的 ttk 元件一個一個真的按、選、打字、拖（v2.144.0：v2.141.0 的捲軸看起來正常、其實拖不動）。回傳有問題的清單。"""
    import tkinter as tk
    from tkinter import ttk
    bad, top = [], tk.Toplevel(root)
    top.geometry("620x640+40+40")

    def settle():
        for _ in range(3):
            root.update()

    def click(w, x=None, y=None, hold=False):
        """按一下。按下、放開中間不處理別的事件：電腦剛好卡一下，會被當成按住不放（上下鍵、捲軸箭頭會自動連跳；v2.159.0 全部改成這樣）。
        hold=True：中間先處理事件（下拉選單要先打開）。"""
        x, y = w.winfo_width() // 2 if x is None else x, w.winfo_height() // 2 if y is None else y
        for ev in ("<Enter>", "<Motion>", "<ButtonPress-1>", "<ButtonRelease-1>"):
            w.event_generate(ev, x=x, y=y)
            if hold or ev != "<ButtonPress-1>":
                root.update()

    def check(name, ok):
        if not ok:
            bad.append(name)
    try:
        for s in ("TButton", "Small.TButton", "SmallAccent.TButton", "Soft.TButton", "Accent.TButton", "Ghost.TButton", "Header.TButton"):
            n = []
            w = ttk.Button(top, text="按", style=s, command=lambda n=n: n.append(1))
            w.pack()
            settle()
            click(w)
            check(f"按鈕 {s}", len(n) == 1 and w.winfo_height() >= 12)
            w.state(["disabled"])
            click(w)
            check(f"按鈕 {s}（停用時不能按）", len(n) == 1)
            w.destroy()
        v = tk.BooleanVar(root)
        w = ttk.Checkbutton(top, text="勾選", variable=v)
        w.pack()
        settle()
        click(w, 8)
        check("勾選框（點方塊）", v.get() is True)
        click(w, w.winfo_width() - 5)
        check("勾選框（點字）", v.get() is False)
        w.destroy()
        v = tk.StringVar(root, "a")
        w1, w2 = ttk.Radiobutton(top, text="一", variable=v, value="a"), ttk.Radiobutton(top, text="二", variable=v, value="b")
        w1.pack()
        w2.pack()
        settle()
        click(w2, 8)
        check("單選鈕", v.get() == "b")
        w1.destroy()
        w2.destroy()
        for s in ("TCombobox", "On.TCombobox", "Header.TCombobox"):
            v, got = tk.StringVar(root, "甲"), []
            w = ttk.Combobox(top, textvariable=v, values=["甲", "乙", "丙"], state="readonly", style=s)
            w.bind("<<ComboboxSelected>>", lambda e, got=got: got.append(1))
            w.pack()
            settle()
            w.focus_force()
            w.event_generate("<Down>") if sys.platform == "darwin" else click(w, w.winfo_width() - 9, hold=True)      # Mac 的下拉清單是系統的，用鍵盤打開
            settle()
            pd = root.tk.call("ttk::combobox::PopdownWindow", w._w)
            up = bool(int(root.tk.call("winfo", "ismapped", pd)))
            if up:
                lb = f"{pd}.f.l"
                y = int(root.tk.call(lb, "bbox", 1)[1]) + 4 if root.tk.call(lb, "bbox", 1) else 25
                for ev in ("<Motion>", "<ButtonPress-1>", "<ButtonRelease-1>"):
                    root.tk.call("event", "generate", lb, ev, "-x", 10, "-y", y)
                settle()
            check(f"下拉選單 {s}（{'選了沒有換' if up else '打不開'}）", up and v.get() == "乙" and got == [1])
            root.tk.call("ttk::combobox::Unpost", w._w)
            w.destroy()
        v = tk.StringVar(root, "5")
        w = ttk.Spinbox(top, textvariable=v, from_=0, to=10, increment=1)
        w.pack()
        settle()
        x, h = w.winfo_width() - 10, w.winfo_height()
        # 上下鍵按住約 0.3 秒會自動連跳，電腦剛好卡一下就會多跳一格（v2.158.0 雲端兩台 Windows 7 → 6）
        click(w, x, h // 4)
        up = v.get()
        click(w, x, 3 * h // 4)
        check(f"數字的上下鍵（{up} → {v.get()}）", up == "6" and v.get() == "5")
        w.destroy()
        w = ttk.Notebook(top)
        for t in ("第一頁", "第二頁"):
            w.add(tk.Frame(w, height=40), text=t)
        w.pack(fill="x")
        settle()
        x = next((x for x in range(4, 400, 4) if str(root.tk.call(w._w, "index", f"@{x},10")) == "1"), None)
        if x is not None:
            click(w, x + 6, 10)
        check("分頁", x is not None and w.index("current") == 1)
        w.destroy()
        for s in ("TEntry", "Auto.TEntry", "Bad.TEntry", "Find.TEntry", "On.TEntry"):
            v = tk.StringVar(root, "ab")
            w = ttk.Entry(top, textvariable=v, style=s)
            w.pack()
            settle()
            click(w)
            w.focus_force()
            root.update()
            w.insert("insert", "c") if sys.platform == "darwin" else w.event_generate("<Key-c>")
            root.update()
            if v.get() == "ab" and root.focus_displayof() is not w:       # 使用者正在用別的視窗：鍵盤事件送不到，改成直接放字
                w.insert("insert", "c")
            check(f"輸入框 {s}（{v.get()}）", v.get() == "abc")
            w.destroy()
        for o in ("vertical", "horizontal"):
            got = []
            w = ttk.Scrollbar(top, orient=o, command=lambda *a, got=got: got.append(a))
            w.pack(side="right", fill="y") if o == "vertical" else w.pack(side="bottom", fill="x")
            w.set(0.1, 0.3)
            settle()
            L = w.winfo_height() if o == "vertical" else w.winfo_width()
            at = (lambda f: dict(x=5, y=int(L * f))) if o == "vertical" else (lambda f: dict(x=int(L * f), y=5))
            w.event_generate("<ButtonPress-1>", **at(0.2))
            w.event_generate("<B1-Motion>", **at(0.5))
            w.event_generate("<ButtonRelease-1>", **at(0.5))
            root.update()
            check(f"捲軸 {o}", bool(got) and got[-1][0] == "moveto" and 0.25 < float(got[-1][1]) < 0.55)
            w.destroy()
        v = tk.DoubleVar(root, 0.0)
        w = ttk.Scale(top, from_=0, to=10, variable=v)
        w.pack()
        settle()
        w.event_generate("<ButtonPress-1>", x=6, y=w.winfo_height() // 2)
        w.event_generate("<B1-Motion>", x=60, y=w.winfo_height() // 2)
        w.event_generate("<ButtonRelease-1>", x=60, y=w.winfo_height() // 2)
        root.update()
        check(f"滑桿（{v.get():.1f}）", v.get() > 1)
    finally:
        top.destroy()
        root.update()
    return bad


def narrow_problems(app):
    """現在這張圖在窄視窗的樣子：座標軸被擠扁、東西超出圖外、圖例蓋住資料 → 說明的清單（v2.144.0）。"""
    from .analysis1d._common import _spec
    fw, fh = (float(v) for v in app.fig.bbox.size)
    host, r, out = max(app.plot_host.winfo_width(), 50), app.canvas.get_renderer(), []
    for n, ax in enumerate(app.fig.axes):
        if not ax.get_visible() or getattr(ax, "_colorbar", None) is not None or _spec(ax) is None:
            continue
        b, t = ax.bbox, ax.get_tightbbox(r)
        if t is not None and (t.x0 < -8 or t.y0 < -8 or t.x1 > fw + 8 or t.y1 > fh + 8):
            out.append(f"第 {n + 1} 張超出圖外 {[round(v) for v in t.extents]}／{fw:.0f}×{fh:.0f}")
        if getattr(ax, "name", "") != "3d" and (b.width < 0.28 * min(fw, host) or b.height < 24):
            out.append(f"第 {n + 1} 張被擠扁 {b.width:.0f}×{b.height:.0f}")
        lg = ax.get_legend()
        if lg is None or not lg.get_visible() or getattr(lg, "_lta_under", False):
            continue
        e = lg.get_window_extent(r)
        cov = max(0.0, min(e.x1, b.x1) - max(e.x0, b.x0)) * max(0.0, min(e.y1, b.y1) - max(e.y0, b.y0)) / max(b.width * b.height, 1.0)
        if cov > (0.2 if ax.images or ax.collections else 0.35):
            out.append(f"第 {n + 1} 張的圖例蓋住 {cov:.0%}")
    return out


def check_tidy_legends():
    """v2.144.0：圖例蓋住資料、佔太大、右邊放不下 → 移到圖下面；沒擋到的不動；改過的名字、藏起來的樣子留著。"""
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from .analysis1d import _common as C

    def make(w, loc, lab, n=3, pts=lambda x, k: x + k, m=50, **kw):
        fig = Figure(figsize=(w, 4), dpi=100, layout="constrained") if _mpl_at_least(3, 6) else Figure(figsize=(w, 4), dpi=100, constrained_layout=True)
        cv = FigureCanvasAgg(fig)
        ax = fig.add_subplot()
        x = np.linspace(0, 1, m)
        for k in range(n):
            ax.plot(x, pts(x, k), label=lab % k)
        ax.set_xlabel("x")
        ax.legend(loc=loc, fontsize=8, **kw)
        return fig, ax, cv.get_renderer()
    fig, ax, r = make(7, "upper left", "run %d")                       # 左上角沒有資料：不動
    keep = ax.get_legend()
    assert C.tidy_legends(fig, r) == 0 and ax.get_legend() is keep
    # v2.146.0：有空的角落就換過去（不佔高度）；★ 被蓋到也算；點很少的線看線段
    fig, ax, r = make(7, "lower right", "run %d", pts=lambda x, k: 1 - x + 0.02 * k)
    h0 = ax.get_legend()
    assert C.tidy_legends(fig, r) == 1 and ax.get_legend() is h0 and h0._loc in (1, 3), h0._loc
    assert C.tidy_legends(fig, r) == 0 and not getattr(h0, "_lta_under", False), "換好了就不要一直換"
    fig, ax, r = make(7, "upper left", "run %d")
    ax.plot([0.06], [2.75], "*", ms=12, label="_")
    assert C.tidy_legends(fig, r) == 1 and ax.get_legend()._loc == 4, "★ 被蓋住要移開"
    fig, ax, r = make(7, "upper left", "run %d", n=1)
    ax.lines[0].set_data([0, 0.5, 1], [0, 1, 0])
    ax.set_ylim(0, 1)
    ax.lines[0].set_data([0, 0.02, 1], [0, 1, 0.97])
    assert C.tidy_legends(fig, r) == 1 and ax.get_legend()._loc in (4, 3), "只有三個點的線：線段被蓋住也算"
    full = lambda x, k: (np.arange(x.size) % 2) * 3.0                                    # 點都在最上面和最下面：每個角落都有
    fig, ax, r = make(4, "lower right", "run %d", pts=full, m=150)                              # 蓋在線上
    ax.get_legend().get_texts()[1].set_text("改過的名字")
    ax.get_legend().get_texts()[1].lta_orig = "run 1"
    ax.get_legend().get_texts()[2].set_alpha(0.3)
    assert C.tidy_legends(fig, r) == 1 and C.tidy_legends(fig, r) == 0, "移過的不要再移"
    fig.canvas.draw()
    ts = ax.get_legend().get_texts()
    assert [t.get_text() for t in ts] == ["run 0", "改過的名字", "run 2"] and ts[1].lta_orig == "run 1" and ts[2].get_alpha() == 0.3
    e = ax.get_legend().get_window_extent(r)
    assert e.y1 < ax.bbox.y0 and e.y0 > -2, "要在座標軸下面，而且整個在圖裡"
    fig, ax, r = make(4, "lower right", "run %d", pts=full, m=150)
    assert C.tidy_legends(fig, r, skip=[ax], low=[ax]) == 0, "使用者自己拖過位置的不動"
    assert C.tidy_legends(fig, r, low=[ax]) == 1 and ax.get_legend()._lta_under, "上一張同樣的圖最後放在下面：直接放下面"
    fig, ax, r = make(4, "lower right", "run %d", pts=lambda x, k: 1 - x + 0.02 * k)       # 有色條的圖（matplotlib 3.5 的色條座標軸少一個方法：整段會白做）
    fig.colorbar(ax.scatter([0.1, 0.2], [0.1, 0.2], c=[0, 1]), ax=ax)
    assert C.tidy_legends(fig, r) == 1 and C.tidy_ylabels(fig, r) == 0
    long = "a very long curve name number %d, T0 = 0.584 K, R2 = 0.993, something else"
    fig, ax, r = make(3.7, "upper left", long, bbox_to_anchor=(1.01, 1))
    assert C.tidy_legends(fig, r) == 1
    fig.canvas.draw()
    e = ax.get_legend().get_window_extent(r)
    assert e.x0 > -3 and e.x1 < fig.bbox.x1 + 3 and ax.bbox.width > 0.6 * fig.bbox.width, (e.extents, ax.bbox.width)
    assert all("\n" in t.get_text() and t.lta_orig.startswith("a very long") for t in ax.get_legend().get_texts())
    assert C._fold("abc def ghi", 4.0) == "abc def\nghi" and C._fold("短", 10) == "短"
    fig = Figure(figsize=(3.7, 5), dpi=100)                              # 上下疊很多張、名稱比圖高 → 只留一個
    cv = FigureCanvasAgg(fig)
    axs = fig.subplots(6, 1)
    for a in axs:
        a.set_ylabel("a long axis name (unit)")
    assert C.tidy_ylabels(fig, cv.get_renderer()) == 5 and [a.yaxis.label.get_visible() for a in axs].count(True) == 1
    fig = Figure(figsize=(6, 9), dpi=100)
    cv = FigureCanvasAgg(fig)
    for a in fig.subplots(3, 1):
        a.set_ylabel("V (mV)")
    assert C.tidy_ylabels(fig, cv.get_renderer()) == 0, "放得下的照舊"
    return "擋到才移、名字和隱藏留著；長名字折行；重疊的軸名稱只留一個"


def check_find_log():
    """v2.143.0：Ctrl+K 找過的——同一個功能只留一列、記得打過的字、有上限、壞掉的檔不影響、不會跟著匯出設定出去。"""
    from .core.findlog import FindLog
    from .core import settingspack as SP
    d = TMP.mkdtemp("lta_find_")
    try:
        p, now = os.path.join(d, "find_history.json"), [100.0]
        g = FindLog(p, clock=lambda: now[0])
        assert g.matching("x") == [] and not g.add("") and not g.remove("沒有")
        g.add("feature:A", " 半高寬 ")
        g.add("action:B", "")
        now[0] = 200.0
        g.add("feature:A", "FWHM")
        assert [r["key"] for r in g.rows] == ["feature:A", "action:B"] and g.rows[0]["words"] == ["FWHM", "半高寬"]
        h = FindLog(p)                                       # 關掉再開還在
        assert h.rows == g.rows and h.word("feature:A") == "FWHM" and h.word("action:B") == ""
        assert h.matching("fwhm") == ["feature:A"] and h.matching("半") == ["feature:A"] and h.matching("") == []
        for k in range(100):
            h.add(f"feature:{k}", "字" * 100)
        assert len(h.rows) == h.MAX and len(h.rows[0]["words"][0]) == 40
        assert h.remove("feature:99") and h.rows[0]["key"] == "feature:98"
        for bad in ("不是 json", "[]", '{"rows": [1, {"key": null}, {"key": "a", "words": 3}]}'):
            with open(p, "w", encoding="utf-8") as f:
                f.write(bad)
            assert isinstance(FindLog(p).rows, list)
        assert "find_history" not in SP.shareable({"find_history": 1, "dpi": 300}), "匯出設定不能帶出去"
        h.clear()
        assert FindLog(p).rows == []
    finally:
        TMP.remove(d)
    return "同一個功能一列、記 5 個字、最多 60 個"


def check_narrow_legend():
    """視窗很窄時，放在圖裡面、比圖寬的圖例不能把圖擠扁（v2.142.0，Mac 雲端 329 px 寬的畫布：圖只剩 7 px 寬）。"""
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from .analysis1d._common import free_inner_legends

    def width(free, outside=False):
        fig = Figure(figsize=(3.3, 4.3), dpi=100, layout="constrained") if _mpl_at_least(3, 6) else Figure(
            figsize=(3.3, 4.3), dpi=100, constrained_layout=True)
        FigureCanvasAgg(fig)
        ax = fig.add_subplot()
        for k in range(4):
            ax.plot([0, 1], [k, k], label="a long legend label %d" % k)
        if outside:
            ax.legend(loc="upper left", bbox_to_anchor=(1.01, 1), fontsize=7)
        else:
            ax.legend(loc="lower left", ncol=2, fontsize=8)
        n = free_inner_legends(fig) if free else 0
        fig.canvas.draw()
        return float(ax.bbox.width), n, ax.get_legend().get_in_layout()
    old, new = width(False)[0], width(True)
    assert new[1] == 1 and not new[2] and new[0] > 220 and new[0] >= old, (old, new)
    out = width(True, outside=True)
    assert out[1] == 0 and out[2], "放在圖外面的圖例照舊要留位置"
    return f"圖寬 {old:.0f} → {new[0]:.0f} px（畫布 330 px）"


def _mpl_at_least(a, b):
    import matplotlib
    return tuple(int(x) for x in matplotlib.__version__.split(".")[:2]) >= (a, b)


def check_look():
    """v2.141.0（使用者 2026-12-24）：自己畫的圖示一整套、預設配色「液氦」、舊設定只換一次、標題列的干涉紋。"""
    from PIL import Image  # noqa: F401
    from .gui import brand, icons as IC, theme as T_, colors as CL
    from .gui.colors import contrast
    from .core.registry import load_analyses
    blank = [n for n in IC.DRAW if not IC.mask(n, 22)[0].getbbox()]
    assert not blank, f"圖示是空白的：{blank}"
    seen = {}
    for n in IC.DRAW:
        seen.setdefault(IC.mask(n, 22)[0].tobytes(), []).append(n)
    same = [sorted(v) for v in seen.values() if len(v) > 1]
    assert all(v in (["sliders", "tools"], ["eye", "view"], ["data", "list"], ["basket", "slides"]) for v in same), f"不同的東西用了同一個圖示：{same}"
    miss = [(c, a.name) for c, lst in load_analyses().items() for a in lst if IC.feature(c, a.name) not in IC.DRAW]
    assert not [m for m in miss if m[0] in ("1D", "2D")], f"沒有圖示的分析：{miss}"
    assert not [g for g, n in IC.GLYPH.items() if n not in IC.DRAW] and all(n in IC.DRAW for n in IC.KIND.values())
    look = T_.theme_palette({})
    assert look["BG"] == CL.LOOK_BASE and "GOLD" in look and "GOLD" not in T_.theme_palette({"theme_base": CL.SWATCHES["預設藍"]})
    pairs = [("TEXT", "CARD", 7), ("MUTED", "CARD", 4.5), ("HEADER_TEXT", "HEADER", 7), ("HEADER_MUTED", "HEADER", 4.5), ("GOLD_INK", "GOLD", 4.5), ("GOLD_INK", "GOLD_DARK", 3)]
    night = T_.theme_palette({"theme_base": CL.LOOK_DARK})       # v2.142.0：深色版
    assert night["dark"] and "GOLD" in night and night["HEADER_TEXT"] != night["TEXT"]
    for t_ in (look, night):
        for f, b, need in pairs:
            assert contrast(t_[f], t_[b]) >= need, (t_["BG"], f, b, contrast(t_[f], t_[b]))
        for k, a in t_["ACCENTS"].items():
            assert contrast(a["on"], a["main"]) >= 4.5 and contrast(a["text"], a["soft"]) >= 4.5, (t_["BG"], k)
    im = brand.lobes(300, 60, look["HEADER"], look["HEADER_TEXT"], look["GOLD"])
    assert im.size == (300, 60) and im.getpixel((0, 30)) == im.getpixel((299, 30)), "左右兩邊要淡出成標題列的顏色"
    from .gui.app import App
    from .gui import style as ST
    keep = ST.save_settings
    ST.save_settings = lambda g: None
    try:
        for before, after in (({}, None), ({"theme_base": "#eef2f8"}, None), ({"theme_base": "#ede9fe"}, "#ede9fe"), ({"theme_base": "#eef2f8", "look_v2141": True}, "#eef2f8")):
            fake = type("X", (), {"gui_settings": dict(before)})()
            App._migrate_look(fake)
            assert fake.gui_settings.get("theme_base") == after and App._migrate_look(fake) is False, before
    finally:
        ST.save_settings = keep
    return f"{len(IC.DRAW)} 個圖示、每個分析都有、對比夠"


def check_v2116():
    """v2.116.0：圓角卡片的小圖、說明小字的大小、圖的「簡潔」樣式、驗證案例表列得出每一項。"""
    from .gui import fx as FX, theme as T_, style as ST
    assert FX.corner_cuts(9)[0] > FX.corner_cuts(9)[-1]
    old = dict(T_.SCREEN)
    try:
        T_.SCREEN.clear()
        T_.SCREEN.update(logical=(1920, 1200))
        assert T_.desc_size() == 9
        T_.SCREEN.update(logical=(1093, 614))
        assert T_.desc_size() == 8
        T_.SCREEN.clear()
        assert T_.desc_size() == 8
    finally:
        T_.SCREEN.clear()
        T_.SCREEN.update(old)
    from matplotlib.figure import Figure
    name = "簡潔（少框線、淡格線）"
    assert name in ST.STYLE_PRESETS and ST.STYLE_PRESETS[name]["style"]["clean"] is True
    assert ST.DEFAULT_STYLE["clean"] is False
    fig = Figure()
    ax = fig.add_subplot(111)
    ax.plot([0, 1], [0, 1])
    ST.apply_style(fig, dict(ST.DEFAULT_STYLE))
    assert ax.spines["top"].get_visible() and not getattr(ax, "_lta_clean", False), "平常的樣式不能動框線"
    ST.apply_style(fig, dict(ST.DEFAULT_STYLE, **ST.STYLE_PRESETS[name]["style"]))
    assert not ax.spines["top"].get_visible() and not ax.spines["right"].get_visible() and ax.spines["left"].get_visible()
    ST.apply_style(fig, dict(ST.DEFAULT_STYLE))
    assert ax.spines["top"].get_visible() and ax.spines["right"].get_visible(), "換回別的樣式要還原"
    fig2 = Figure()
    a1 = fig2.add_subplot(111)
    a2 = a1.twinx()                                                   # 雙 Y 軸：右邊的框線是第二個軸，不能拿掉
    ST.apply_style(fig2, dict(ST.DEFAULT_STYLE, **ST.STYLE_PRESETS[name]["style"]))
    assert a1.spines["right"].get_visible() and a2.spines["right"].get_visible()
    # 驗證案例表：每一個案例都是自我測試裡真的有的檢查，文件每一項都列到
    import importlib.util
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    spec = importlib.util.spec_from_file_location("lta_verify_report", os.path.join(here, "tools", "verify_report.py"))
    VR = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(VR)
    me = sys.modules[__name__]
    doc = open(os.path.join(here, "docs", "驗證案例.md"), encoding="utf-8").read()
    for fn_name, what in VR.CASES:
        assert callable(getattr(me, fn_name, None)), f"驗證案例表列的 {fn_name} 不在自我測試裡"
        assert VR._cell(what) in doc, f"docs/驗證案例.md 沒有「{what}」：跑 python tools/verify_report.py"
    assert "✗" not in doc, "驗證案例表裡有沒過的"
    return f"簡潔樣式、字級、驗證案例 {len(VR.CASES)} 項"


def check_quiet():
    """v2.117.0：`except Exception: pass` 都換成會記下來的 `_swallowed()`（行為不變）；不能再加新的；啟動時不載入 scipy。"""
    from .core import quiet as Q
    keep_sites, keep_total, keep_watch = dict(Q.SITES), Q.TOTAL[0], Q.WATCH
    Q.WATCH = None                                        # 這裡是故意製造的錯，不算進「沒有新的被忽略的錯誤」
    try:
        Q.reset()
        assert Q.summary_text() == "被忽略的錯誤：沒有" and Q.top() == []
        Q.swallowed()                                     # 不在 except 裡：什麼都不做、不出錯
        assert Q.TOTAL[0] == 0
        for k in range(3):
            try:
                raise ValueError(f"第 {k} 次")
            except Exception:
                Q.swallowed()
        try:
            {}["x"]
        except Exception:
            Q.swallowed()
        t = Q.top()
        assert Q.TOTAL[0] == 4 and len(Q.SITES) == 2, (Q.TOTAL[0], Q.SITES)
        assert t[0]["n"] == 3 and t[0]["where"].startswith("selftest.py:") and "check_quiet" in t[0]["where"], t
        assert t[0]["err"] == "ValueError: 第 2 次" and t[1]["err"].startswith("KeyError"), t
        txt = Q.summary_text()
        assert "4 次、2 個地方" in txt and "3 次" in txt, txt
        for i in range(Q.MAX_SITES + 20):                 # 位置有上限：不會一直長
            Q.SITES[(f"f{i}.py", i)] = {"n": 1, "err": "", "t": 0.0}
            if len(Q.SITES) >= Q.MAX_SITES:
                break
        n0 = len(Q.SITES)
        try:
            raise RuntimeError("滿了")
        except Exception:
            Q.swallowed()
        assert len(Q.SITES) == n0, "超過上限的新位置不記（已經有的照樣加次數）"
    finally:
        Q.reset()
        Q.SITES.update(keep_sites)
        Q.TOTAL[0] = keep_total
        Q.WATCH = keep_watch
    import importlib.util
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    spec = importlib.util.spec_from_file_location("lta_quiet_codemod", os.path.join(here, "tools", "quiet_codemod.py"))
    CM = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(CM)
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        left = CM.remaining()
    assert not left, "有新的 `except Exception: pass`（錯誤被吞掉看不到）：改成 `_swallowed()` 或跑 python tools/quiet_codemod.py\n" + "\n".join(left[:10])
    # 啟動流程不能再載入 scipy（使用者電腦上 0.8 秒）；用到才載入、視窗出來後背景先載入
    src = open(os.path.join(here, "lta", "gui", "launcher.py"), encoding="utf-8").read()
    assert "import scipy" not in src.replace("# noqa", ""), "launcher 不要在啟動畫面載入 scipy"
    import subprocess
    code = ("import sys; sys.path.insert(0, '.'); import lta.gui.launcher, lta.gui.app; "
            "print('HAS' if any(m == 'scipy' or m.startswith('scipy.') for m in sys.modules) else 'NONE')")
    env = dict(os.environ, LTA_SELFTEST="1", MPLBACKEND="Agg")
    r = subprocess.run([sys.executable, "-c", code], cwd=here, capture_output=True, text=True, env=env, timeout=120)
    assert r.stdout.strip().endswith("NONE"), ("載入主視窗的模組時就載入了 scipy", r.stdout[-200:], r.stderr[-300:])
    return "被忽略的錯誤會記下來；沒有新的空 except；啟動不載入 scipy"


def check_ref_run():
    """v2.121.0：資料處理的「和另一筆 run 相減 / 相除」——參考照 x 內插、超出範圍是空的；色圖逐條；前面的步驟參考也要做；錯誤訊息看得懂。"""
    from .core import pipeline as PL, measurement as M
    keep = PL.REF["loader"]
    x = np.linspace(-1e-6, 1e-6, 201)
    tgt = M.Curve(M.Axis("appl_current", "A", x), M.Axis("meas_voltage_K2", "V", 1000.0 * x + 2e-4 * x ** 3 / 1e-18 * 1e-6), "current_bias")
    xr = np.linspace(-0.5e-6, 0.5e-6, 51)                              # 參考：範圍比較小、點比較少、順序反過來
    ref = M.Curve(M.Axis("appl_current", "A", xr[::-1].copy()), M.Axis("meas_voltage_K2", "V", (1000.0 * xr)[::-1].copy()), "current_bias")
    asked = []

    def loader(rid, channel, kind):
        asked.append((rid, channel, kind))
        if rid == 7 and kind == "curve":
            return ref
        if rid == 8 and kind == "map":
            return rmap
        return None
    try:
        PL.set_ref_loader(loader)
        st = dict(PL.new_step("ref"), run="7")
        out = PL.apply_curve(tgt, [st])
        inside = np.abs(x) <= 0.49e-6                                   # （剛好在邊界上的點有浮點誤差，不拿來比）
        outside = np.abs(x) >= 0.51e-6
        want = tgt.y.values - 1000.0 * x
        assert np.allclose(out.y.values[inside], want[inside], atol=1e-12), "範圍裡：這筆 − 內插後的參考"
        assert np.all(np.isnan(out.y.values[outside])) and inside.sum() > 50 and outside.sum() > 50, "超出參考範圍的點要是空的"
        assert asked[-1] == (7, "meas_voltage_K2", "curve") and out.y.unit == "V" and "Δ" not in M.plain(out.y.sym), (asked[-1], out.y.sym)
        div = PL.apply_curve(tgt, [dict(st, op=PL.REF_OPS[1])])
        mid = inside & (np.abs(x) > 1e-8)
        assert np.allclose(div.y.values[mid], (tgt.y.values / (1000.0 * x))[mid], rtol=1e-9) and div.y.unit == "", div.y.unit
        assert np.isnan(div.y.values[np.argmin(np.abs(x))]), "參考是 0 的點相除要是空的"
        # 前面的步驟參考也要做：微分之後再相減 → dV/dI − 1000 Ω
        d = PL.apply_curve(tgt, [PL.new_step("deriv"), st])
        core = np.abs(x) <= 0.4e-6
        assert np.allclose(d.y.values[core], np.gradient(tgt.y.values, x)[core] - 1000.0, atol=1e-6), "參考要先微分再相減"
        # 沒填 run = 這一步不做；找不到 → 看得懂的錯誤
        assert np.array_equal(PL.apply_curve(tgt, [PL.new_step("ref")]).y.values, tgt.y.values)
        try:
            PL.apply_curve(tgt, [dict(st, run="99")])
            raise AssertionError("找不到參考 run 要出錯")
        except PL.RefError as e:
            assert "參考 run 99" in str(e), e
        assert PL.short_tags([st]) == ["− run 7"] and PL.short_tags([dict(st, op=PL.REF_OPS[1])]) == ["÷ run 7"]
        assert PL.short_tags([PL.new_step("ref")]) == [] and PL.ref_run({"run": " 12 "}) == 12 and PL.ref_run({"run": "x"}) is None
        # 色圖：列數一樣，每條各自內插；列數不同 → 錯誤
        S, F = np.meshgrid(np.linspace(0, 1e-3, 5), x, indexing="ij")
        tm = M.Map2D(M.Axis("y_field", "T", S), M.Axis("appl_current", "A", F), M.Axis("meas_voltage_K2", "V", 1000.0 * F + S), "current_bias")
        Sr, Fr = np.meshgrid(np.linspace(0, 1e-3, 5), xr, indexing="ij")
        rmap = M.Map2D(M.Axis("y_field", "T", Sr), M.Axis("appl_current", "A", Fr), M.Axis("meas_voltage_K2", "V", 1000.0 * Fr), "current_bias")
        mo = PL.apply_map(tm, [dict(st, run="8")])
        Z = np.asarray(mo.z.values)
        assert Z.shape == S.shape and np.allclose(Z[:, inside], S[:, inside], atol=1e-12) and np.all(np.isnan(Z[:, outside]))
        rmap = M.Map2D(M.Axis("y_field", "T", Sr[:3]), M.Axis("appl_current", "A", Fr[:3]), M.Axis("meas_voltage_K2", "V", 1000.0 * Fr[:3]), "current_bias")
        try:
            PL.apply_map(tm, [dict(st, run="8")])
            raise AssertionError("列數不同要出錯")
        except PL.RefError as e:
            assert "條數不一樣" in str(e), e
        PL.set_ref_loader(None)
        try:
            PL.apply_curve(tgt, [st])
            raise AssertionError("沒有讀取方法要出錯")
        except PL.RefError:
            pass
    finally:
        PL.set_ref_loader(keep)
    assert "ref" in PL.ORDER and PL.normalize({"on": True, "steps": [{"key": "ref", "run": 7}]})["steps"][0]["run"] == "7"
    return "相減、相除、內插、色圖逐條、參考先做前面的步驟、錯誤訊息"


def check_basket_subline():
    """v2.122.0：簡報籃輸出的投影片，標題下面那行小字寫 run、溫度、有沒有處理過；舊的項目照舊只寫 run。"""
    from .gui import basket_ui as B
    assert B.sub_line({"runs": [9, 11]}) == "run 9, 11"
    assert B.sub_line({"runs": [9], "temps": [1.6, 1.6], "proc": ""}) == "run 9　·　T = 1.6 K　·　沒有平滑、扣背景等處理"
    assert B.sub_line({"runs": [1, 2], "temps": [1.6, 2.8], "proc": "平滑 5 · B − B₀"}) == "run 1, 2　·　T = 1.6–2.8 K　·　處理：平滑 5 · B − B₀"
    assert B.sub_line({"runs": [3], "temps": [], "proc": "原始"}) == "run 3　·　原始資料（沒有處理）"
    assert B.sub_line({}) == "" and B.sub_line({"runs": list(range(30))}).endswith("…")
    from .analysis2d._common import origin_note
    from .core.registry import Result
    og = B.origins(Result(text="標題\n" + origin_note("B⊥", 2.0, "mT") + "\n" + origin_note("B∥x", -1.5, "mT", " run 58") + "\n其他"))
    assert og == ["0 = 原本的 B⊥ = +2 mT", "run 58：0 = 原本的 B∥x = -1.5 mT"], og
    assert B.sub_line({"runs": [9], "origins": og[:1]}) == "run 9　·　↔ 磁場軸平移過，0 = 原本的 B⊥ = +2 mT" and B.origins(Result(text="沒有")) == []
    return "run · 溫度 · 處理"


def check_value_table():
    """v2.123.0：數值表的排序（數字照大小、空的排最後）、格子的寫法、找 run 那一欄、複製成 Tab 分隔。"""
    from .gui import table_ui as TU
    from .core.registry import Result
    res = Result(export={"vs_T": (["T_K", "Ic_A", "run_id"], [[2.0, 3e-7, 5], [1.6, 5e-7, 4], [2.4, float("nan"), 6], [1.8, None, 7]]),
                         "bad": "不是表"})
    tabs = TU.tables(res)
    assert [t[0] for t in tabs] == ["vs_T"] and tabs[0][1] == ["T_K", "Ic_A", "run_id"]
    h, rows = tabs[0][1], tabs[0][2]
    assert TU.run_col(h) == 2 and TU.run_col(["x", "y"]) is None and TU.run_col(["Run_ID"]) == 0
    up = TU.sort_rows(rows, 1)
    assert [r[2] for r in up] == [5, 4, 6, 7], [r[2] for r in up]              # 3e-7 < 5e-7，NaN、空的排最後
    down = TU.sort_rows(rows, 1, reverse=True)
    assert [r[2] for r in down] == [4, 5, 6, 7], "反過來排，空的還是在最後"
    assert [r[0] for r in TU.sort_rows(rows, 0)] == [1.6, 1.8, 2.0, 2.4] and rows[0][0] == 2.0, "不能改到原本的列"
    assert TU.sort_rows([["b", 1], ["a", 2], [3, 3]], 0)[0][0] == 3, "數字排在文字前面"
    assert TU.fmt_cell(5) == "5" and TU.fmt_cell(2.0) == "2" and TU.fmt_cell(3e-7) == "3e-07" and TU.fmt_cell(1.23456789) == "1.2346"
    assert TU.fmt_cell(None) == "" and TU.fmt_cell(float("nan")) == "" and TU.fmt_cell("I→V") == "I→V" and TU.fmt_cell(True) == "是"
    tsv = TU.as_tsv(h, up)
    assert tsv.split("\n")[0] == "T_K\tIc_A\trun_id" and tsv.split("\n")[1] == "2.0\t3e-07\t5" and tsv.count("\n") == 4
    assert TU.tables(Result()) == [] and TU.tables(None) == [] and TU.text_width("Ic 擬合") == 7
    # v2.133.0：點一列 → 找到圖上那一點（表是 A、圖是 nA 也對得上；兩個座標都要對）、圈起來、存圖時不會存進去
    from matplotlib.figure import Figure
    from .gui import legendhide as LH
    fig = Figure()
    ax = fig.add_subplot(121)
    ax2 = fig.add_subplot(122)
    ax.plot([1.6, 2.0, 2.4], [500.0, 300.0, 100.0], "o-")
    ax2.plot([0.0, 1.0, 2.0], [0.0, 5.0, 7.0])
    lim, n_line = ax.get_xlim() + ax.get_ylim(), len(ax.lines)
    pts = TU.find_points(fig, h, [2.0, 3e-7, 5])
    assert [(p[0] is ax, p[1], p[2]) for p in pts] == [(True, 2.0, 300.0)], pts
    assert TU.find_points(fig, h, [2.0, 3.1e-7, 5]) == [] and TU.find_points(fig, h, [2.0, None, 5]) == [], "只有一個座標對到不算"
    assert TU.find_points(fig, ["x", "y"], [0.0, 0.0]) and TU.find_points(fig, ["name", "y"], ["a", 5.0]) == []
    TU.mark_points(fig, pts)
    assert len(fig._lta_table_marks) == 2 and ax.get_xlim() + ax.get_ylim() == lim and len(ax.lines) == n_line
    with LH.clean_legends(fig):
        assert not any(m.get_visible() for m in fig._lta_table_marks), "圈起來的點不能存進圖檔"
    assert all(m.get_visible() for m in fig._lta_table_marks) and TU.clear_marks(fig) and not fig.lines and not TU.clear_marks(fig)
    return "排序、格式、run 欄、複製、圈出那一點"


def check_fit_report():
    """擬合的 ± 誤差：重複加雜訊擬合很多次，公式給的誤差要和真的散佈一樣大（霍爾反對稱化、過剩電流、BCS）；統一格式的文字、提醒、表。"""
    from matplotlib.figure import Figure
    from .analysis1d import excess as EX, derivative as DE, hall as HA
    from .core import fitreport as FR, physics as PH
    from .core.registry import Result
    from .gui import table_ui as TU
    rng = np.random.default_rng(11)

    def ratio(vals, errs):
        return float(np.mean(errs) / np.std(vals))
    out = []
    # 霍爾反對稱化：±B 是同一份雜訊，不能當成獨立的點（以前少 √2）
    B = np.linspace(-1, 1, 101)
    for lo in (-9.0, 0.0, -0.2):
        v, e = [], []
        for _ in range(400):
            R_ = 300 * B + 30 * B ** 2 + rng.normal(0, 3, B.size)
            b, r = HA.antisym(B, R_)
            m = b >= lo
            f = PH.linfit(b[m], r[m])
            v.append(f["a"])
            e.append(HA.slope_err(B, R_, lo)[0])
        q = ratio(v, e)
        assert 0.85 < q < 1.17, ("霍爾", lo, q)
        out.append(q)
    # 過剩電流：I₀ = −b/a，a、b 相關
    I = np.linspace(-3e-6, 3e-6, 201)
    V0 = np.where(np.abs(I) > 0.3e-6, 200.0 * (I - np.sign(I) * 0.3e-6), 0.0)
    rs = [EX.excess(I, V0 + rng.normal(0, 2e-6, I.size), 300e-6) for _ in range(300)]
    for k, dk in (("RN", "dRN"), ("Iexc", "dIexc")):
        q = ratio([r[k] for r in rs], [r[dk] for r in rs])
        assert 0.85 < q < 1.17, (k, q)
        out.append(q)
    # MAR 谷 + BCS：Δ(0)、T_c
    T = np.linspace(0.1, 1.1, 6)
    fits = []
    for _ in range(80):
        rows = [(1, t, None, 2 * 0.18 * np.tanh(1.74 * np.sqrt(1.2 / t - 1)) / n + rng.normal(0, 2e-3), n)
                for t in T for n in (1, 2)]
        fits.append(DE.fit_bcs(rows))
    for k, dk, want in (("d0", "d_d0", 0.18), ("tc", "d_tc", 1.2)):
        q = ratio([f[k] for f in fits], [f[dk] for f in fits])
        assert 0.7 < q < 1.4 and abs(np.mean([f[k] for f in fits]) / want - 1) < 0.01, (k, q)
        out.append(q)
    # 文字、提醒
    x = np.arange(20.0)
    rep = FR.make("測試", [FR.par("a", 2.0, 0.01, "Ω"), FR.par("x₀", 0.001, 0.02, "K", offset=True)], y=2 * x, pred=2 * x + 0.1,
                  run=7, label="run 7")
    assert FR.lines(rep)[0].startswith("run 7：測試（20 點，R² = ") and FR.lines(rep)[1] == "　a = 2.000 ± 0.010 Ω", FR.lines(rep)
    assert abs(rep["rmse"] - 0.1) < 1e-9 and FR.warnings(rep) == [], "位置參數可以是 0，不能說定不準"
    bad = FR.make("壞的", [FR.par("a", 1.0, 2.0), FR.par("b", 1.0, 0.6), FR.par("c", 1.0, 0.1, bound=True), FR.par("d", 7.2, fixed=True)],
                  r2=0.3, n=5)
    w = "\n".join(FR.warnings(bad))
    assert bad["k"] == 3 and all(t in w for t in ("a 和 0 分不出來", "b 的 ± 誤差是數值的 60%", "c 貼著", "只有 5 個點擬合 3 個參數", "偏低")), w
    assert "d = 7.2（固定）" in "\n".join(FR.lines(bad)) and "偏低" not in "\n".join(FR.warnings(bad, low_r2=False))
    # 數值表多一張「擬合參數」，不動到 Result.export（只有一張表的「⇩ CSV」照樣直接問檔名）
    res = Result(export={"r": (["run_id"], [[1]])}, fits=[rep, bad])
    tabs = TU.tables(res)
    assert [t[0] for t in tabs] == ["r", FR.NAME] and tabs[1][1] == FR.COLS and len(tabs[1][2]) == 6 and len(res.export) == 1
    assert tabs[1][2][0][:6] == ["測試", 7, "a", 2.0, 0.01, "Ω"] and tabs[1][2][5][4] == "", tabs[1][2]
    # 殘差小圖：放在資料點最少的角落；設定關掉就不畫
    for y, want in ((x, "右下"), (-x, "左下")):
        ax = Figure().add_subplot(111)
        ax.plot(x, y, "o")
        assert PH.residual_inset(ax, x, 0 * x, data=(x, y)).lta_corner == want
    small = Figure(figsize=(6, 4)).subplots(3, 4)[0, 0]            # 擠在一起的小子圖：不畫
    small.plot(x, x, "o")
    assert PH.residual_inset(small, x, 0 * x, data=(x, x)) is None and not PH.inset_fits(small)
    ax = Figure().add_subplot(111)
    ax.plot(x, -x, "o")
    assert PH.residual_inset(ax, x, 0 * x, data=(x, -x), skip=("左下",)).lta_corner == "右上"
    try:
        PH.set_resid(False)
        assert PH.residual_inset(ax, x, 0 * x) is None
    finally:
        PH.set_resid(True)
    return f"公式誤差 ÷ 實際散佈 = {min(out):.2f} ~ {max(out):.2f}（1 = 剛好）"


def check_recent_files():
    """v2.135.0（使用者 2026-12-24）：開啟舊檔 —— 最多記 10 個、寫在電腦的哪裡、找不到的也列；量過的 notebook 自動認得；左欄圖示的短名稱不重複。"""
    import json
    from .core import flow as FL, notebooks as NB, registry as RG
    from .gui import dbpicker as DP
    from .gui.app_db import DbMixin
    tmp = TMP.mkdtemp("lta_recent_")
    try:
        class App(DbMixin):
            def __init__(self):
                self.gui_settings, self._db_paths, self.db = {}, {}, None

            def _save_gui(self):
                pass
        app = App()
        ps = []
        for k in range(13):
            d = os.path.join(tmp, f"wafer{k % 3}", f"dev{k}")
            os.makedirs(d)
            ps.append(os.path.join(d, f"dev{k}_2026-12-01_01.db"))
            with open(ps[-1], "wb") as f:
                f.write(b"x")
            app.remember_db(ps[-1])
        app.remember_db(ps[5])                                         # 再開一次：移到最前面，不重複
        info = app.recent_info()
        assert len(info) == 10 and info[0][0] == ps[5] and [i[0] for i in info[1:4]] == [ps[12], ps[11], ps[10]], [os.path.basename(i[0]) for i in info]
        assert all(ok and t for _p, ok, t in info) and len(app.gui_settings["recent_dbs_t"]) == 10
        os.remove(ps[12])
        assert [i[1] for i in app.recent_info()][:2] == [True, False] and ps[12] not in app.recent_dbs(), "搬走的還列著，但不能拿來開"
        app._db_paths = {"dev1": ps[1], "dev5": ps[5]}
        app.gui_settings["db_favs"] = [ps[0]]
        es = DP.entries(app)
        assert [e[4] for e in es] == [DP.RECENT] * 10 + [DP.FAV, DP.OTHER] and es[-1][1] == ps[1], [(e[0], e[4]) for e in es]
        assert {e[1] for e in DP.entries(app, "wafer2 dev5")} == {ps[5]} and DP.entries(app, "沒有zzz") == []
        app.forget_db(ps[5])
        assert ps[5] not in [i[0] for i in app.recent_info()] and os.path.isfile(ps[5]), "從清單拿掉不能刪檔案"
        # 量測 notebook：看內容認（讀不壞、不執行），一般的 notebook 不算
        d = os.path.dirname(ps[0])
        nb, other = os.path.join(d, "meas.ipynb"), os.path.join(d, "plot.ipynb")
        for p, src in ((nb, "%run ..\\init_fridge.py"), (other, "print(1)")):
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"cells": [{"cell_type": "code", "source": ["# " + "填" * 700000, src]}]}, f, ensure_ascii=False)
        before = os.path.getmtime(nb)
        assert NB.beside(ps[0]) == [nb] and NB.databases(nb) == [ps[0]] and os.path.getmtime(nb) == before
        app.remember_nbs([nb])
        app.remember_nbs([nb, other])
        assert sorted(p for p, _ok, _t in app.recent_nbs()) == sorted([nb, other]) and len(NB.merge([f"{tmp}/x{k}.ipynb" for k in range(20)], [nb])) == NB.MAX
        assert DP.nb_entries(app, "meas")[0][1] == nb
        assert DP._when(time.time()).startswith("今天") and DP._when(None) == "" and DP._when(time.time() - 86400).startswith("昨天")
    finally:
        TMP.remove(tmp)
    n = 0
    for cat, lst in RG.load_analyses().items():
        mm, labs = FL.merge_map(), {}
        for a in lst:
            title = mm[a.name][0] if a.name in mm else a.name
            labs[title] = FL.rail_label(cat, title, a.icon)
        names, glyphs = [v[1] for v in labs.values()], [v[0] for v in labs.values()]
        assert len(set(names)) == len(names) and len(set(glyphs)) == len(glyphs), (cat, labs)
        assert all(sum(2 if ord(c) > 0x2E7F else 1 for c in x) <= 8 for x in names), names
        n += len(labs)
    return f"記 10 個（含位置、時間）、找不到的也列；量測 notebook 認得；{n} 個圖示名稱都不一樣"


def check_auto_slope():
    """v2.134.0：電壓門檻比整張圖的電壓都大 → 自動改用斜率：nA 樣品的 Ic、ΔB 對照真值；正常態（只有雜訊）不能亂給 Ic；ΔIc 不到一格不畫右軸。"""
    from matplotlib.figure import Figure
    from .analysis2d import _common as C2
    I = np.repeat(np.linspace(-1.6e-6, 1.6e-6, 161)[None], 71, 0)
    B = np.linspace(-7e-3, 7e-3, 71)
    ic = (1.3e-6 * np.abs(np.sinc(B / 2e-3)))[:, None]
    wrong = 0
    for seed in range(12):
        rng = np.random.default_rng(seed)
        for noise in (0.0, 6e-7, 3e-6, 1e-5):
            wrong += C2.auto_slope(I, 180 * I + noise * rng.normal(size=I.shape)) is not None
    assert wrong == 0, f"正常態的資料有 {wrong} 次被當成有超導"
    step = C2.current_step(I)
    V = np.sign(I) * 180 * np.sqrt(np.maximum(I ** 2 - ic ** 2, 0)) + 6e-7 * rng.normal(size=I.shape)
    p, m = C2.auto_slope(I, V)
    ok = np.isfinite(p)
    err = np.abs(p - ic[:, 0])[ok]
    assert ok.sum() > 30 and err.max() < 1.5 * step and ic[~ok].max() < 0.2e-6, (ok.sum(), err.max(), ic[~ok].max())
    f = Figure()
    ax = f.add_subplot(111)
    txt = C2.diode_axis(ax, B, p, p + step * rng.integers(-1, 2, p.size) * (rng.random(p.size) < 0.3), 1e-9, "nA", step)
    assert len(f.axes) == 1 and "看不出來" in txt[0], txt
    txt = C2.diode_axis(ax, B, p * 1.2, p, 1e-9, "nA", step)            # 真的有二極體效應：照樣畫
    assert len(f.axes) == 2 and "η" in txt[0], txt
    return f"{ok.sum()} 列、Ic 最多差 {err.max() * 1e9:.0f} nA（一格 {step * 1e9:.0f}）；正常態 48 次都沒有亂給"


def check_startpage():
    """v2.134.0：起始頁的四張範例：找得到 run、功能、小圖；小圖放得進各種大小；單色圖示不能變成空白；配色的字看得清楚。"""
    import ast
    import glob
    from .core import registry as RG
    from .core.db import QDB
    from .gui import colors as CO, demo_extra, monoicons as MI, startpage as SP, theme as T_
    tmp = TMP.mkdtemp("lta_start_")
    try:
        path = os.path.join(tmp, "demo.db")
        make_db(path, extra=demo_extra.add_all)
        db = QDB(path)
        runs = db.runs()
        reg = {a.name: a for lst in RG.load_analyses().values() for a in lst}
        text = {}
        for t in SP.TILES:
            ids = SP.tile_runs(t, runs)
            a = next((x for n, x in reg.items() if n.startswith(t[3])), None)
            assert ids and a is not None and os.path.isfile(SP.image_path(t[0])), t[0]
            its = _items(db, ids)
            assert all(a.accepts(it.info) for it in its), t[0]
            from matplotlib.figure import Figure
            p = RG.defaults_for(a, its)
            if a.compute is not None:
                p["_data"] = a.compute(its, dict(p), lambda *x: None)
            text[t[0]] = a.func(Figure(), its, p)
        dB = [c[1] for c in text["fraunhofer"].cards if "ΔB" in c[0]]
        assert dB and abs(float(dB[0].split()[0]) - 2.0) < 0.05 and "門檻 自動" in text["fraunhofer"].text, (dB, text["fraunhofer"].text)
        assert SP.tile_layout(T_.px(1000), T_.px(500)) == (4, 1.0) and SP.tile_layout(T_.px(640), T_.px(300))[0] == 2
        assert 0.45 <= SP.tile_layout(T_.px(640), T_.px(450))[1] < 1
    finally:
        TMP.remove(tmp)
    blank = []
    here = os.path.dirname(os.path.abspath(__file__))
    for fn in glob.glob(os.path.join(here, "gui", "*.py")) + [os.path.join(here, "helptext.py")]:
        with open(fn, encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        for n in ast.walk(tree):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and 0 < len(n.value.strip()) <= 3 and MI._EMOJI.search(n.value):
                if not MI.mono_always(n.value).strip():
                    blank.append((n.value, os.path.basename(fn)))
    assert not blank, f"單色圖示換完變成空白：{blank}"
    for name, base in CO.SWATCHES.items():
        t = CO.derive_theme(base)
        for key in ("1D", "2D"):
            acc = t["ACCENTS"][key]
            c = CO.contrast(acc["text" if t["dark"] else "dark"], t["CARD"])
            assert c > 4.0 and CO.contrast(t["HEADER_TEXT"], t["HEADER"]) > 6, (name, key, c)
    return f"4 張範例（ΔB {dB[0]}）、{len(CO.SWATCHES)} 種配色"


def check_plain_words():
    """v2.137.0（使用者：用完全沒有理工背景的角度操作）：每個功能都有一句白話、不用符號；結果卡的符號有解釋；平常講的話找得到功能。"""
    from . import plain as PL, helptext as H
    from .core import registry as RG
    reg = [a for lst in RG.load_analyses(plugins=False).values() for a in lst]
    miss = [a.name for a in reg if PL.feature(a.name) is None]
    assert not miss, f"沒有白話說明（加在 lta/plain.py 的 PLAIN）：{miss}"
    for k, (one, pts) in PL.PLAIN.items():
        assert 10 <= len(one) <= 60 and one[-1] in "。？！" and pts, (k, len(one))
        assert not re.search(r"dV/dI|擬合|微分|Ic|T_c|B⊥|V_g|run", one), f"白話那一句不要用符號：{k}：{one}"
        assert any(a.name.startswith(k) or a.name.lstrip().startswith(k) for a in reg), f"沒有這個功能了：{k}"
    assert PL.term("T_c（50 %）") and PL.term("|Ic−| 最大").startswith("反方向") and PL.term("n（SdH）") and PL.term("Z")
    assert PL.term("n_SiO2") == "" and PL.term("筆數") == "" and PL.term("") == ""
    assert [t[0] for t in PL.terms([("Ic+ 最大", "1 μA"), ("筆數", "3"), ("ΔB", "2 mT")])] == ["Ic+ 最大", "ΔB"]
    codes = {c for _t, _d, _k, c, _w in H.ACTIONS}
    for words, cs in PL.EVERYDAY:
        for c in cs:
            assert c in codes or (c.startswith("feature:") and any(a.name.startswith(c[8:]) for a in reg)), (words, c)
    assert PL.everyday("字太小")[0] == "set_theme" and PL.everyday("我想復原")[0] == "undo" and PL.everyday("Ic") == []
    return f"{len(reg)} 個功能、{len(PL.GLOSS)} 個符號、{sum(len(w) for w, _c in PL.EVERYDAY)} 個日常用語"


def check_small_samples():
    """v2.137.0：只掃幾 μA 的樣品（預設值是原本 mA 樣品的）：edge 自動用掃描範圍、Ic vs T 直接從 I–V 找（對照真值）、電阻提醒混在一起。"""
    from .gui import demo_extra
    from .core import registry as RG
    from .core.db import QDB
    from .analysis1d import linearized as LIN, ic_vs_T as IT
    from matplotlib.figure import Figure
    tmp = TMP.mkdtemp("lta_small_")
    try:
        path = os.path.join(tmp, "demo.db")
        make_db(path, extra=demo_extra.add_all)
        db = QDB(path)
        reg = {a.name: a for lst in RG.load_analyses(plugins=False).values() for a in lst}
        its = _items(db, [r.run_id for r in db.runs() if re.match(r"IV_I.*, demo, T_", str(r.exp_name or ""))])
        assert len(its) >= 5
        get = lambda k: next(a for n, a in reg.items() if n.startswith(k))
        lin = get("線性化 dV/dI")
        p = RG.defaults_for(lin, its)
        d = LIN.defaults(its, p)
        assert all(abs(abs(v["neg_edge"]) - 1.4) < 0.05 and abs(v["pos_edge"] - 1.4) < 0.05 for v in d.values()), d
        assert "掃描範圍的 70 %" in lin.func(Figure(), its, p).text
        try:                                                   # 自己填的不要偷偷換掉
            lin.func(Figure(), its, dict(p, edges="-800, 900"))
            raise AssertionError("自己填的 edge 超出範圍要說")
        except ValueError:
            pass
        Ts, pos, _defs, n = IT.direct_positions(its)
        assert n >= 5
        fit = get("Ic vs T 擬合")
        q = RG.defaults_for(fit, its)
        g = IT.gather(its, q)
        assert "直接從 I–V 找" in g["source"] and np.nanmax(g["Ic"]["outer"]) > 1e-3, g["source"]
        g2 = IT.gather(its, dict(q, ic_source=IT.SOURCES[2]))
        assert np.allclose(np.nan_to_num(g["Ic"]["outer"]), np.nan_to_num(g2["Ic"]["outer"]))
        trk = get("轉折點追蹤")
        rt = trk.func(Figure(), its, RG.defaults_for(trk, its))
        assert "自動找到 2 條" in rt.text and len(rt.export["transitions"][1]) == len(its), rt.text
        from .analysis1d import step_transitions as STR
        assert STR._sig(1.23456e-3) == 1.235e-3 and STR._sig(431.236) == 431.24        # 拖曳：小電流的位置不能變成 0
        assert not STR.use_auto(its, dict(RG.defaults_for(trk, its), find=STR.FINDS[2]))
        mA = _items(db, [1, 2, 3])
        assert not STR.use_auto(mA, RG.defaults_for(trk, mA)) and STR.use_auto(mA, dict(RG.defaults_for(trk, mA), find=STR.FINDS[1]))
        res = fit.func(Figure(), its, q)
        tc = float(next(c[1] for c in res.cards if c[0].startswith("Tc")).split()[0])
        assert abs(tc - 2.2) < 0.08, tc                        # 範例資料的真值 T_c = 2.2 K
        r = get("電阻 R（直線擬合）").func(Figure(), its, RG.defaults_for(get("電阻 R（直線擬合）"), its))
        assert r.actions and "只用中間" in r.actions[0][0], r.actions
    finally:
        TMP.remove(tmp)
    return f"Ic vs T：T_c = {tc:.3f} K（真值 2.2）、{n} 個溫度找得到"


def check_auto_lines():
    """v2.138.0：自動找轉折線對照真值：1–3 個轉變、±50 nA 到 ±3 mA、三種雜訊；條數不能多、位置差 ≤ 8 格、不能接錯線；沒有轉變 → 找不到。"""
    from .core import steps as SS
    rng = np.random.default_rng(1)

    def rsj(i, ic, rn, s):
        d = i[1] - i[0]
        n = max(int(np.ceil(4 * s / d)), 1)
        x = np.arange(-n, n + 1) * d
        k = np.exp(-0.5 * (x / s) ** 2)
        w = np.concatenate([i[0] + x[:n], i, i[-1] + x[n + 1:]])
        return np.convolve(np.sign(w) * rn * np.sqrt(np.maximum(w ** 2 - ic ** 2, 0)), k / k.sum(), "valid")
    Ts, worst, n_line = np.linspace(0.4, 2.1, 7), 0.0, 0
    for ics, rns in (((0.65,), (180,)), ((0.75, 0.35), (150, 60)), ((0.8, 0.5, 0.2), (150, 60, 20)), ((1e-9,), (180,))):
        for top in (0.05, 2.0, 3000.0):
            for nz in (1e-4, 1e-3, 4e-3):
                I = np.linspace(-top, top, 401)
                f = np.sqrt(1 - (Ts / 2.2) ** 2)
                cur = []
                for T, ft in zip(Ts, f):
                    V = sum(rsj(I, top * a_ * ft, r_, 0.02 * top) for a_, r_ in zip(ics, rns)) * 1e-3
                    cur.append((T, I, V + nz * np.abs(V).max() * rng.normal(size=I.size)))
                lines, prof, st = SS.auto_lines(cur)
                if ics[0] < 1e-6:
                    assert not lines, f"沒有轉變卻找到 {[q['name'] for q in lines]}"
                    continue
                done = [dict(run_id=k, T=Ts[k], I=prof[k][0], log=prof[k][1], neg_edge=0, pos_edge=0) for k in range(len(Ts))]
                res, _emp = SS.detect(done, lines, st, 10 * st, 2, 0.0)
                assert {"outer -", "outer +"} <= set(res) and all(len(res[n]) >= 3 for n in res), (ics, top, nz, {n: len(v) for n, v in res.items()})
                if nz < 2e-4:
                    assert len(res) == 2 * len(ics), (ics, top, nz, list(res))
                for name, pts in res.items():
                    j = SS.AUTO_NAMES.index(name.split()[0])
                    assert j < len(ics), f"多出一條 {name}"
                    e = max(abs(abs(q["I_uA"]) - top * ics[j] * f[q["run_id"]]) / st for q in pts)
                    worst, n_line = max(worst, e), n_line + 1
                    assert e <= 8, (ics, top, nz, name, e)
    # v2.142.0：真實樣品核對時找到的三種（這裡用合成資料重做）
    I, cur = np.linspace(-500, 500, 201), []                    # 正電流那側吵 20 倍、沒有轉變 → 不能把雜訊當成線
    for T in np.arange(1.3, 1.85, 0.1):
        cur.append((T, I, rng.normal(0, 2e-5, I.size) * np.where(I > 0, 20, 1) + np.where(I > 0, 2e-3 * (1 - np.exp(-I / 30)), 0)))
    assert not SS.auto_lines(cur)[0], "一側很吵：雜訊被當成轉折線"
    I, cur, Th = np.linspace(-1000, 1000, 1001), [], np.arange(1.6, 2.85, 0.1)      # 內圈先消失、外圈外面多一個小台階、內圈是很寬的斜坡
    f = np.sqrt((1 - (Th / 3.2) ** 2) / 0.75)
    for T, ft in zip(Th, f):
        a, s_ = np.abs(I), max(1 - ((T - 1.6) / 0.95) ** 2, 0)
        up = lambda c0, w0: 1 / (1 + np.exp(np.clip(-(a - c0) / w0, -60, 60)))      # noqa: B023, E731
        g = 0.045 + 0.02 * up(200 * s_, 4) + 0.9 * up(460 * s_, 28) * (s_ > 0) + 0.9 * (s_ == 0) + 9 * up(900 * ft, 4) + 3 * up(900 * ft + 150, 6) * (T > 2.55)
        V = np.cumsum(g) * (I[1] - I[0]) * 1e-3
        cur.append((T, I, V - V[500] + rng.normal(0, 2.5e-5, I.size)))
    raw, prof, st = SS.auto_lines(cur)
    got = {q["name"]: np.array(q["guess_uA"]) for q in raw}
    # 固定下來（文字）→ 讀回來：每個點的位置一模一樣；多加一條只有空心點；改名、刪掉一行都可以
    done = [dict(run_id=k, T=Th[k], I=prof[k][0], log=prof[k][1], neg_edge=0, pos_edge=0) for k in range(len(Th))]
    pts = lambda q: {n: [(z["run_id"], z["I_uA"]) for z in v] for n, v in SS.detect(done, q, st, 10 * st, 2, 0.0)[0].items()}      # noqa: E731
    text = SS.lines_text(raw)
    assert pts(raw) == pts(SS.parse_lines_text(text)), "固定下來之後位置不能變"
    more, name = SS.add_line_text(text, "pos", 333.0)
    res, emp = SS.detect(done, SS.parse_lines_text(more), st, 10 * st, 2, 0.0, {(name, 3): 345.0})
    assert name == "line1 +" and [z["run_id"] for z in res[name]] == [3] and len(emp[name]) == len(Th) - 1
    assert SS.add_line_text(more, "pos", 1.0)[1] == "line2 +" and SS.add_line_text("", "neg", -5.0)[1] == "line1 -"
    for nm in ("outer -", "outer +"):
        want = np.interp(got[nm][:, 0], Th, 900 * f)
        assert len(got[nm]) >= 11 and got[nm][-1, 0] > 2.75 and np.abs(np.abs(got[nm][:, 1]) - want).max() < 15, (nm, got[nm], want)
    assert all((np.abs(v[1:, 1]) > 0.45 * np.abs(v[:-1, 1])).all() for v in got.values()), f"接到別條線：{got}"
    return f"{n_line} 條線，最多差 {worst:.1f} 格（掃描範圍的 {100 * worst / 400:.1f} %）；沒有轉變 9 次都沒有誤報"


def check_plateau_align():
    """12 個溫度的 IV：Ic+ 470–558 μA、每條各加 ±2.5 mV 的 DC 偏移、兩端頂到上限。對齊平台之後和真正的偏移差多少；「減平均」反而推開平台。
    沒有平台的（直線、tanh、很小的 Ic）用電流 0 附近的值；手動平移排在自動對齊後面、微分前面。"""
    from .core import plateau as PT, pipeline as PL, curvecheck as CC, repair as RP
    rng = np.random.default_rng(3)
    crv, offs = [], []
    for k in range(12):
        cur = np.linspace(-550e-6, 550e-6, 1001)
        v = np.where(cur > (470 + 8 * k) * 1e-6, 0.115, 0.0) + np.where(cur < -170e-6, -0.02 - (abs(cur) - 170e-6) * 600, 0)
        offs.append(rng.uniform(-2.5e-3, 2.5e-3))
        crv.append((cur, np.clip(v, -0.1, 0.115) + offs[-1] + rng.normal(0, 5e-5, 1001)))
    got = [PT.find(x, y) for x, y in crv]
    err = max(abs(g["level"] - o) for g, o in zip(got, offs))
    assert all(g["ok"] for g in got) and err < 2e-5, err
    st = [PL.new_step("offset")]
    st[0]["how"] = PL.PLATEAU
    done = [PL.run_1d(x, y, st)[1] for x, y in crv]
    flat = [float(np.median(y[np.abs(crv[0][0]) < 100e-6])) for y in done]
    assert np.ptp(flat) < 2e-5, np.ptp(flat)
    a, b = CC.mean_shift(crv)
    assert abs(b - np.ptp(offs)) < 3e-5 and a > 6e-3, (a, b, "減平均要抓得到把平台推開")
    assert CC.mean_shift(crv[:1]) is None
    z = np.linspace(-1e-3, 1e-3, 1001)
    for nm, y in (("直線", 300 * z), ("tanh", 0.1 * np.tanh(z / 3e-4)), ("很小的 Ic", np.where(abs(z) < 2e-5, 0, np.sign(z) * (abs(z) - 2e-5) * 50))):
        g = PT.find(z, y + 2e-3 + rng.normal(0, 1e-5, z.size))
        assert not g["ok"] and abs(g["level"] - 2e-3) < 1.5e-3 * np.ptp(y), (nm, g)
    zz = np.linspace(0, 1e-3, 501)
    g = PT.find(zz, np.where(zz < 5e-4, 0, 0.1) + 2e-3 + rng.normal(0, 1e-5, 501))
    assert g["ok"] and abs(g["level"] - 2e-3) < 1e-5, "只往一邊掃也要找得到"
    y = crv[0][1].copy()
    y[500] += 0.05
    y[520:523] = np.nan
    assert abs(PT.find(crv[0][0], y)["level"] - offs[0]) < 2e-5, "平台上有一個跳點、缺幾點不影響"
    # 頂到上限：每一條各自拿掉，往上跳的地方留著
    x1, y1, = PL.run_1d(*crv[0], [PL.new_step("unclip")])[:2]
    assert x1.max() < 480e-6 and x1.min() > -320e-6 and y1.max() - offs[0] > 0.11, (x1.min(), x1.max(), "跳的那一段不能切掉")
    keys = [q["key"] for q in PL.with_shift([dict(key="smooth"), dict(key="offset"), dict(key="deriv"), dict(key="log")], 1.0)]
    assert keys == ["smooth", "offset", "_shift", "deriv", "log"]
    assert [q["key"] for q in PL.with_shift([dict(key="deriv")], 1.0)] == ["_shift", "deriv"]
    assert np.allclose(PL.run_1d(z, 300 * z, PL.with_shift(st, 1e-3))[1], 300 * z + 1e-3, atol=1e-6), "先自動對齊、再加手動的"
    RP.clear()
    try:
        RP.set_shift(5, "V", 1e-3)
        RP.add_raw(5, "V", {"op": "line", "i": [3, 6]})
        RP.set_shift(5, "V", 2e-3)
        assert RP.shift_of(5, "V") == 2e-3 and RP.count(5) == 1, "平移只有一個值，不算在「修過幾處」"
        s0 = json.loads(json.dumps(RP.to_store()))
        RP.load_store(s0)
        assert RP.to_store() == s0 and RP.shift_of(5, "V") == 2e-3
        RP.set_shift(5, "V", 0)
        assert RP.shift_of(5, "V") == 0 and RP.count(5) == 1
        RP.load_store({"raw": {"5": {"V": [{"op": "shift", "dy": "x"}, {"op": "shift", "dy": float("nan")}]}}})
        assert not RP.RAW
    finally:
        RP.clear()
    return f"平台對齊誤差 {err * 1e6:.0f} μV（偏移 ±2.5 mV）；減平均會把平台推開 {a * 1e3:.1f} mV（原本差 {b * 1e3:.1f} mV）"


def check_pick_and_table():
    """v2.140.0（使用者 2026-12-24）：打 run 編號選資料、圖上的數據變成表（一筆一欄；範圍不同 → 各自的 X）、一鍵處理的順序、電壓頂到上限的提醒。"""
    from .core import runfilter as RF, figdata as FD, curvecheck as CC, pipeline as PL
    from matplotlib.figure import Figure
    for t, want in (("261, 289-290, 316", [(261, 261), (289, 290), (316, 316)]), ("261 316", [(261, 261), (316, 316)]),
                    ("261、290，366", [(261, 261), (290, 290), (366, 366)]), ("run 261, Run290", [(261, 261), (290, 290)]),
                    ("10 - 12, 15", [(10, 12), (15, 15)]), ("316-310 5", [(310, 316), (5, 5)])):
        assert RF.split_runs(t) == (want, []), (t, RF.split_runs(t))
    for t in ("261", "104-116", "T_1.6K", "IV_I+_16,V+_17", "BG=-20..20 T=1..2", "12 T=1.6"):
        assert RF.split_runs(t) == ([], t.split()), (t, RF.split_runs(t), "以前的寫法要照舊")
    assert RF.split_runs("I=-1, 261, 262") == ([(261, 261), (262, 262)], ["I=-1"])
    fig = Figure()
    ax, bx, cx = fig.subplots(1, 3)
    x = np.linspace(-1, 1, 11)
    ax.plot(x, x, label="1 K (3)")
    ax.plot(x, 2 * x, label="2 K (4)")
    ax.axhline(0)
    ax.axvline(0.5)
    ax.plot([0.1], [0.1], "o", gid="nohover")
    ax.plot(x, 9 * x, label="藏起來")[0].set_visible(False)
    ax.set_xlabel("I (μA)")
    ax.set_ylabel(r"$dV/dI$ (Ω)")
    bx.plot(x, x, label="a")
    bx.plot(2 * x, x, label="b")
    cx.plot(x, x)
    cx.set_visible(False)
    tabs = FD.tables(fig)
    assert len(tabs) == 2 and tabs[0]["header"] == ["I (μA)", "1 K (3) | dV/dI (Ω)", "2 K (4) | dV/dI (Ω)"], [t["header"] for t in tabs]
    assert len(tabs[1]["header"]) == 4, "橫軸不一樣：每一筆自己的 X、Y"
    h, rows = FD.to_rows(tabs)
    assert len(rows) == 11 and len(h) == 8 and all(len(r_) == 8 for r_ in rows) and h[3] == ""
    got = np.array([[float(r_[k]) for k in (0, 1, 2)] for r_ in rows])
    assert np.allclose(got, np.c_[x, x, 2 * x]), "數字要和圖上一樣"
    assert len(FD.as_tsv(h, rows).split("\n")) == 12
    p = None
    for w in ("log", "deriv", "smooth", "offset"):
        p = PL.quick_toggle(p, w, "1D")
    assert [st["key"] for st in PL.active_steps(p, "1D")] == ["smooth", "offset", "deriv", "log"], "不管按的順序，先平滑、最後才取 log"
    p = PL.quick_toggle(p, "deriv2", "1D")
    assert PL.short_tags(PL.active_steps(p, "1D")).count("二次微分") == 1 and PL.quick_state(p, "1D")["deriv2"] and not PL.quick_state(p, "1D")["deriv"]
    p = PL.quick_toggle(p, "deriv2", "1D")
    assert not PL.quick_state(p, "1D")["deriv2"] and PL.quick_state(p, "1D")["log"]
    p["on"] = False
    assert [st["key"] for st in PL.active_steps(PL.quick_toggle(p, "norm", "1D"), "1D")] == ["norm"], "總開關關著時，以前的步驟不能一起跑出來"
    assert set(PL.STEPS) == set(PL.QUICK_RANK), "新的處理步驟要排進 QUICK_RANK"
    rng = np.random.default_rng(1)

    def iv(lim):
        cur = np.linspace(-lim, lim, 1001)
        v = np.where(abs(cur) < 130e-6, 0, np.sign(cur) * (abs(cur) - 100e-6) * 480)
        return cur, np.clip(v, -112e-3, 107e-3) + rng.normal(0, 2e-5, 1001)
    assert CC.flat_ends(*iv(250e-6)) is None
    lo, hi, v = CC.flat_ends(*iv(500e-6))
    assert abs(lo + 333e-6) < 6e-6 and abs(hi - 323e-6) < 6e-6 and abs(v - 112e-3) < 1e-3, (lo, hi, v)
    z = np.linspace(-1, 1, 1001)
    for nm, y in (("直線", 5 * z), ("飽和的 tanh", np.tanh(3 * z)), ("超導平台", np.where(abs(z) < 0.5, 0, z)), ("次方", np.sign(z) * abs(z) ** 0.3)):
        assert CC.flat_ends(z, y + rng.normal(0, 0.005, z.size)) is None, nm
    return f"平台從 {hi * 1e6:.0f} μA 開始（真值 323）"


def check_repair_truth():
    """tanh 曲線加 1 % 雜訊，中間一段雜訊放大 20 倍、一段平移、色圖一條壞掉、三條跳掉：平滑、直線補、接回去之後對照沒有雜訊的真值；沒選到的點一點都不動。"""
    from .core import repair as RP
    rng = np.random.default_rng(0)
    x = np.linspace(-1, 1, 401)
    t = np.tanh(3 * x) + 0.3 * x
    y = t + 0.01 * rng.normal(size=x.size)
    bad = y.copy()
    bad[180:200] += rng.normal(0, 0.2, 20)
    keep = np.r_[0:178, 202:401]
    out = {}
    for op, w, lim in (("line", 11, 0.02), ("smooth", 51, 0.03), ("smooth", 11, 0.09)):
        z = RP.fix(x, bad, 178, 201, op, w)
        rms = float(np.sqrt(np.mean((z - t)[178:202] ** 2)))
        assert np.array_equal(z[keep], bad[keep]) and rms < lim, (op, w, rms)
        out[op + str(w)] = rms
    up = y.copy()
    up[100:300] -= 0.4
    assert abs(np.mean((RP.fix(x, up, 100, 299, "level") - t)[100:300])) < 0.02
    up = y.copy()
    up[250:] += 0.5
    assert abs(np.mean((RP.fix(x, up, 250, 400, "level") - t)[250:])) < 0.03, "選到最後也要接得回去"
    assert np.isnan(RP.fix(x, y, 3, 5, "cut")[3:6]).all() and np.array_equal(RP.fix(x, y, 0, 400, "line"), y)
    assert RP.groups_of([1, 2, 3, 40, 41, 43]) == [(1, 3), (40, 43)]
    Z0 = np.tanh(4 * (np.linspace(-1, 1, 81)[None] - 0.5 * np.linspace(-1, 1, 41)[:, None] ** 2))
    Z = Z0 + 0.01 * rng.normal(size=Z0.shape)
    A = Z.copy()
    A[20] = rng.normal(size=81)
    B = RP.fix_box(A, [20, 20, 0, 80], "line", along="slow")
    assert np.sqrt(np.mean((B - Z0)[20] ** 2)) < 0.02 and np.array_equal(np.delete(B, 20, 0), np.delete(A, 20, 0)), "壞掉的一條用兩邊補"
    A = Z.copy()
    A[10:13] += 0.7
    assert np.sqrt(np.mean((RP.fix_box(A, [10, 12, 0, 80], "level") - Z0)[10:13] ** 2)) < 0.03
    return "段內誤差：直線補 {line11:.3f}、平滑 11 點 {smooth11:.3f}、51 點 {smooth51:.3f}（原本 0.2，雜訊 0.01）".format(**out)


def check_fit_skips_fixed(db, runs):
    """v2.142.0：平滑過、直線補的點不拿來擬合；拿掉、接回去的照舊；整條都平滑、使用者勾「擬合也用」→ 照用；沒有修過的結果一個字都不變。"""
    from matplotlib.figure import Figure
    from .core import repair as RP
    from .core.registry import defaults_for, load_analyses
    fit = next(a for a in load_analyses()["1D"] if a.name.startswith("電阻 R（直線擬合）"))
    see = next(a for a in load_analyses()["1D"] if a.name == "曲線（IV / VI）")
    rid = runs["iv"][0]
    go = lambda a: a.func(Figure(), _items(db, [rid]), defaults_for(a, _items(db, [rid])))      # noqa: E731
    keep = RP.FIT_USES_FIXED[0]
    RP.clear()
    try:
        c = _items(db, [rid])[0].raw_curve()
        ch, n = c.y.name, c.y.values.size
        a, b = n // 2 - n // 20, n // 2 + n // 20
        base = go(fit).text
        assert "沒有用平滑過" not in base
        for op in ("line", "smooth"):
            RP.clear()
            RP.add_raw(rid, ch, dict(op=op, i=[a, b], w=11))
            t = go(fit).text
            RP.clear()
            RP.add_raw(rid, ch, dict(op="cut", i=[a, b]))
            assert t.startswith(go(fit).text.rstrip()) and f"run {rid} {b - a + 1} 點" in t, (op, t)
        RP.clear()
        RP.add_raw(rid, ch, dict(op="line", i=[a, b]))
        y = _items(db, [rid])[0].raw_curve().y.values
        assert np.isfinite(y[a:b + 1]).all() and "沒有用平滑過" not in go(see).text, "只有擬合不用，看圖照舊"
        RP.FIT_USES_FIXED[0] = True
        assert "沒有用平滑過" not in go(fit).text
        RP.FIT_USES_FIXED[0] = False
        RP.clear()
        RP.add_raw(rid, ch, dict(op="smooth", i=[0, n - 1], w=5))
        assert "沒有用平滑過" not in go(fit).text, "整條都平滑：拿掉就沒有點了，照用"
        RP.clear()
        assert go(fit).text == base
    finally:
        RP.clear()
        RP.FIT_USES_FIXED[0] = keep
    # ± 誤差真的比較誠實：一段用直線補，重複 200 次，看 ± 蓋得住真值的比例
    rng, x = np.random.default_rng(3), np.linspace(-1, 1, 61)
    hit = {False: 0, True: 0}
    for _ in range(200):
        y0 = 2.0 * x + rng.normal(0, 0.1, x.size)
        for used in hit:
            y1 = RP.fix(x, y0, 38, 60, "line" if used else "cut")
            m = np.isfinite(y1)
            p, cov = np.polyfit(x[m], y1[m], 1, cov=True)
            hit[used] += abs(p[0] - 2.0) <= cov[0, 0] ** 0.5
    assert 120 <= hit[False] <= 155 and hit[True] < 90, hit
    return f"± 蓋得住真值：不用補的點 {hit[False] / 2:.0f} %（應該 68 %）、用了只剩 {hit[True] / 2:.0f} %"


def check_repair(db, runs):
    """⌫ 修 noise 修在原始資料 → 微分、線性化都跟著變、放回一模一樣；只有這張圖 → 換了點數照 x 範圍；存取、GUID 匯出讀回；原始資料模式先放回。"""
    from .core import repair as RP, spikes as SP
    from .analysis1d import linearized as LIN
    RP.clear()
    try:
        it = _items(db, [runs["iv"][0]])[0]
        c0 = it.curve()
        ch, n = c0.y.name, len(c0.y.values)
        a, b = n // 3, n // 3 + max(n // 10, 6)
        far = int(0.95 * n)
        lin = lambda: LIN.process(_items(db, [runs["iv"][0]])[0], -400.0, 400.0, 500.0, False, False)["y"].copy()    # noqa: E731
        l0 = lin()
        RP.add_raw(it.run_id, ch, {"op": "line", "i": [a, b]})
        c1 = _items(db, [runs["iv"][0]])[0].curve()
        assert not np.allclose(c1.y.values[a:b + 1], c0.y.values[a:b + 1], rtol=1e-9, atol=0) and c1.y.values[far] == c0.y.values[far]
        l1 = lin()
        assert not np.array_equal(l0, l1), "修過原始資料，線性化 dV/dI 還用舊的快取"
        RP.add_raw(it.run_id, ch, {"op": "smooth", "i": [a, b], "w": 11})
        assert RP.count(it.run_id) == 1, "同一段換一種修法 = 換掉，不是疊上去"
        SP.pause(True)
        assert np.array_equal(_items(db, [runs["iv"][0]])[0].curve().y.values, c0.y.values), "原始資料模式要先放回"
        SP.pause(False)
        RP.add_view("功能", "r1|0||0", {"op": "cut", "i": [2, 4], "n": 50, "x": [2.0, 4.0]})
        y2, k = RP.apply_view("功能", "r1|0||0", np.arange(100) / 10, np.zeros(100))
        assert k == 1 and np.isnan(y2).sum() == 21, "點數變了要照 x 的範圍"
        st = json.loads(json.dumps(RP.to_store()))
        RP.load_store(st)
        assert RP.to_store() == st
        RP.load_store({"raw": {"x": {}, "3": {"V": [{"op": "不認得"}, {"op": "line", "i": ["a", 2]}, {"op": "line", "i": [1, 2]}]}}})
        assert RP.to_store() == {"raw": {"3": {"V": [{"op": "line", "i": [1, 2]}]}}}, "壞掉的紀錄略過，不能讓資料庫開不起來"
        RP.load_store(st)
        info = {it.run_id: it.info}
        ex, fx = SP.export_json(info), {}
        g = str(it.info.guid or it.run_id)
        assert SP.import_json(ex, {g: 77}, fx)[1] == 1 and fx[77][ch][0]["op"] == "smooth"
        RP.clear_raw([it.run_id])
        assert np.array_equal(lin(), l0), "放回之後要和原本一模一樣"
        m = _items(db, [runs["map"][0]])[0] if runs.get("map") else None
        if m is not None:
            z0 = m.map2d().z
            RP.add_raw(m.run_id, z0.name, {"op": "cut", "box": [2, 3, 4, 6]})
            assert np.isnan(_items(db, [runs["map"][0]])[0].map2d().z.values).sum() == np.isnan(z0.values).sum() + 6
    finally:
        SP.pause(False)
        RP.clear()


def check_hall_truth():
    """v2.136.0：霍爾斜率和 ± 誤差對照真值：混進 R_xx、來回掃、磁場不等距（各 120 次）；磁場零點差造成的偏差估得出來；漂移會標出來。"""
    from .analysis1d import hall as HA
    from .core import physics as PH
    rng, RH = np.random.default_rng(4), 300.0
    mix = lambda b: 0.1 * (1500 + 400 * b ** 2 + 80 * np.abs(b))
    B = np.linspace(-1, 1, 201)
    cases = {"純霍爾": lambda: (B, RH * B), "混 10% R_xx": lambda: (B, RH * B + mix(B)),
             "來回掃": lambda: (np.r_[B, B[::-1]], RH * np.r_[B, B[::-1]] + mix(np.r_[B, B[::-1]])),
             "磁場不等距": lambda: (lambda b: (b, RH * b + mix(b)))(np.sort(rng.uniform(-1, 1, 201)))}
    worst, pulls = 0.0, []
    for name, gen in cases.items():
        z = []
        for _ in range(120):
            b, r = gen()
            r = r + rng.normal(0, 2, r.size)
            f = PH.linfit(*HA.antisym(b, r))
            z.append((f["a"] - RH, HA.slope_err(b, r)[0]))
        d, e = np.array(z).T
        pull = float(np.sqrt(np.mean((d / e) ** 2)))
        worst = max(worst, abs(d.mean()) / RH)
        pulls.append(pull)
        assert abs(d.mean()) < 5e-4 * RH and 0.75 < pull < 1.3, (name, d.mean(), pull)
    d0 = 0.02                                                   # 磁場零點差 20 mT、混很多 R_xx：斜率偏多少估得出來
    b, r = B, RH * (B - d0) + 10 * mix(B - d0)
    real = PH.linfit(*HA.antisym(b, r))["a"] / RH - 1
    est = HA.even_slope(b, r) * d0 / RH
    assert abs(real) > 0.04 and abs(abs(est) - abs(real)) < 0.2 * abs(real), (real, est)
    drift = [HA.slope_err(B, RH * B + np.cumsum(rng.normal(0, 0.6, B.size)) + rng.normal(0, 1, B.size))[2] for _ in range(20)]
    assert np.median(drift) > 2.0, drift                         # 漂移：放大倍數明顯大於 1（文字會說）
    return f"偏差 ≤ {100 * worst:.3f}%；散佈／誤差 = {min(pulls):.2f}–{max(pulls):.2f}；零點差 20 mT 造成 {100 * real:+.1f}%，估計 {100 * abs(est):.1f}%"


def check_edges_truth():
    """v2.136.0：描出 Ic 邊界對照真值：電流點很密（1001 點）、有雜訊時以前只描得到 3 成、還有 27% 是錯的 → 先每幾點平均成一格。"""
    from .analysis2d import ic_edges as E
    rng = np.random.default_rng(5)
    B = np.linspace(-7, 7, 141)
    ic = 1.3e-6 * np.hypot(np.sinc(B / 2), 0.03)
    out = []
    for npt, nz, need in ((161, 5e-7, 0.95), (401, 2e-6, 0.95), (1001, 5e-7, 0.97), (1001, 2e-6, 0.95)):
        I = np.linspace(-1.6e-6, 1.6e-6, npt)
        V = np.array([np.sign(I) * 180.0 * np.sqrt(np.maximum(I ** 2 - c ** 2, 0)) for c in ic]) + rng.normal(0, nz, (B.size, npt))
        r = E.trace_edges(np.repeat(I[None], B.size, 0), V, E.METHODS[0])
        ok, big = np.isfinite(r["p"]), ic > 6e-8
        e = np.abs(r["p"] - ic)[ok]
        found, bad = (ok & big).sum() / big.sum(), float((e > 8e-8).mean())
        assert found >= need and bad <= 0.05 and np.median(e) < 1.6 * r["step"], (npt, nz, found, bad, np.median(e), r["step"])
        out.append(f"{npt} 點、{nz * 1e6:g} μV：描到 {100 * found:.0f}%、錯 {100 * bad:.0f}%")
    I = np.linspace(-1e-6, 1e-6, 201)                            # 平常的密度、雜訊小：一點都不動（結果和以前一樣）
    assert E.trace_edges(np.repeat(I[None], 9, 0), np.array([np.sign(I) * 180 * np.sqrt(np.maximum(I ** 2 - 25e-14, 0))] * 9), E.METHODS[0])["bin"] == 1
    return "；".join(out)


def _fan_data(c, v0, nz, seed=0, Bq=6.0, nv=161, nb=80):
    """合成的石墨烯 Landau fan：R_xx 的谷在 ν = ±2、±6、±10…（c = 每 m² 每伏特的載子數）。"""
    from .core import physics as PH
    rng = np.random.default_rng(seed)
    V, B = np.meshgrid(np.linspace(-40, 40, nv), np.linspace(0.2, 9, nb), indexing="ij")
    nu = c * (V - v0) * PH.H / (PH.E * B)
    osc = np.where(np.abs(nu) > 1, np.exp(-Bq / B) * np.cos(np.pi * (nu - 2) / 2), 0)
    return V, B, (300 + 2500 / (1 + ((V - v0) / 2.5) ** 2)) * np.maximum(1 - 0.9 * osc, 0.05) * (1 + nz * rng.normal(size=V.shape))


def check_landau_fit():
    """v2.136.0：Landau fan「從谷的位置找 C 和 V₀」對照真值（電容 0.75–1.2 倍、雜訊 2%／20%）；沒有振盪、ν 選錯種類時要說不確定，不能給一個錯的答案。"""
    from .analysis2d import landau_fan as LF
    c0, nus = 6.7e14, [2, 6, 10, 14, 18]
    ec, ev = 0.0, 0.0
    for k, (c, v0) in enumerate(((1.0, 0.0), (1.2, -5.0), (0.75, 6.0))):
        for nz in (0.02, 0.2):
            r = LF.fan_fit(*_fan_data(c0 * c, v0, nz, seed=k), nus, c0)
            assert r and r["sure"], (c, v0, nz, r)
            ec, ev = max(ec, abs(r["c"] / (c0 * c) - 1)), max(ev, abs(r["V0"] - v0))
    assert ec < 0.02 and ev < 0.5, (ec, ev)
    n_bad = 0
    for s in range(4):
        r = LF.fan_fit(*_fan_data(c0, 0, 0.1, seed=s, Bq=1e9), nus, c0)
        n_bad += bool(r and r["sure"])
    r = LF.fan_fit(*_fan_data(c0, 0, 0.02), list(range(1, 9)), c0)          # 石墨烯的資料選「整數」
    assert n_bad == 0 and not (r and r["sure"] and abs(r["c"] / c0 - 1) > 0.03), (n_bad, r)
    return f"C 差 ≤ {100 * ec:.2f}%、V₀ 差 ≤ {ev:.2f} V；沒有振盪 4 次都沒有誤報"


def check_osc_period():
    """v2.133.0：Ic(B) 振盪週期 ΔB 對照真值（以前 Fraunhofer 圖案差 1.7–5 倍）；色圖沿磁場的週期；SdH 頻率；過剩電流。"""
    from .analysis2d import ic_edges as E
    from .analysis2d.spectrum2d import field_period
    from .analysis1d.spectrum import spectrum
    rng = np.random.default_rng(11)
    env = lambda x, w: np.abs(np.sinc(x / w))
    n_ok = n_all = n_bad_sure = 0
    for h in (2.5, 4, 8, 15):                                      # ± 幾個週期
        x = np.linspace(-h, h, 241) + 0.17
        for name, y0, P in (("Fraunhofer", np.abs(np.sinc(x)), 1.0), ("谷底不到 0", np.hypot(np.sinc(x), 0.06), 1.0),
                            ("SQUID", np.abs(np.cos(np.pi * x)), 1.0), ("cos", 1 + 0.4 * np.cos(2 * np.pi * x), 1.0),
                            ("Fraunhofer 包絡 + SQUID", env(x, 4.0) * np.abs(np.cos(np.pi * x)), 1.0)):
            for scale in (1.0, 1e-9):                              # 單位是 A：數值很小也要一樣
                for noise in (0.0, 0.02):
                    y = np.abs(y0 + noise * rng.normal(size=x.size)) * scale
                    q = E.osc_period(x * 1e-3, y, ic=y)
                    good = q is not None and abs(q["dB"] / (P * 1e-3) - 1) < max(0.08, q["d_dB"] / q["dB"])
                    n_all += 1
                    n_ok += good
                    n_bad_sure += (not good) and (q is None or q["sure"])
                    assert good or noise > 0, (name, h, scale, q and q["dB"])
    assert n_ok >= 0.95 * n_all and n_bad_sure == 0, (n_ok, n_all, n_bad_sure)
    old = E.osc_period(x, y0)                                       # 不給 ic：照舊看 y 自己（偏離理論曲線的殘差）
    assert old["sure"] is True and E.ic_for_period(y0, {"env_method": E.ENV_METHODS[2]}) is None
    B, I = np.linspace(-5, 5, 161), np.linspace(-1.5, 1.5, 121)
    ic = np.hypot(np.sinc(B), 0.03)[:, None]
    V = np.sign(I) * np.sqrt(np.maximum(I ** 2 - ic ** 2, 0))
    BB = np.repeat(B[:, None], I.size, 1)
    dv = np.minimum(np.gradient(V, axis=1) / np.gradient(I), 6)
    a = field_period(BB, V + 0.02 * rng.normal(size=V.shape), True)[1]
    b = field_period(BB, dv + 0.05 * rng.normal(size=V.shape), False)[1]
    assert abs(a["dB"] - 1) < 0.05 and abs(b["dB"] - 1) < 0.05 and a["sure"] and b["sure"], (a["dB"], b["dB"])
    u = np.linspace(1 / 9.0, 1 / 2.0, 400)                          # SdH：1/B 均勻，頻率 40 T
    r = 100 + 5 * u + np.exp(-8 * u) * np.cos(2 * np.pi * 40 * u) + 0.02 * rng.normal(size=u.size)
    f, _amp, peaks = spectrum(u, r)
    assert abs(float(np.ravel(peaks)[0]) / 40 - 1) < 0.05, np.ravel(peaks)[:3]
    return f"ΔB 對 {n_ok}/{n_all}（其他的都標「不確定」）；色圖 V {a['dB']:.3f}、dV/dI {b['dB']:.3f}（真值 1）；SdH 40 T ✓"


def check_neutrality():
    """v2.132.0：R vs Vg 的中性點用整個峰擬合：有雜訊、寬的峰、左右不對稱都對照已知答案；± 誤差對照重複的散佈。台階位置也核對。"""
    from .analysis2d import gate as GT
    from .core import steps as SP
    rng = np.random.default_rng(5)

    def R(v, v0, n0, asym=1.0, rc=200.0):
        x = 6.7e10 * (v - v0)
        side = np.where(x > 0, 1.0, asym)                     # 電洞側的遷移率是電子側的 asym 倍
        return rc + 1 / ((n0 + (np.sqrt(n0 ** 2 + x ** 2) - n0) * side) * 1.602e-19 * 1e4)
    out = []
    for name, npt, n0, asym, noise, tol in (("一般", 81, 1e11, 1.0, 0.01, 0.06), ("雜訊 5 %", 161, 1e11, 1.0, 0.05, 0.25), ("寬的峰", 81, 5e11, 1.0, 0.02, 0.45),
                                            ("不對稱", 81, 1e11, 0.7, 0.01, 0.15), ("很尖", 81, 2e10, 1.0, 0.01, 0.1)):
        v = np.linspace(-40, 40, npt)
        got = [GT.neutrality_fit(v, R(v, 3.3, n0, asym) * (1 + noise * rng.normal(size=npt))) for _ in range(60)]
        d, e = np.array([g[0] for g in got]) - 3.3, float(np.median([g[1] for g in got]))
        rms = float(np.sqrt(np.mean(d ** 2)))
        assert rms < tol and 0.4 < rms / e < 2.0, (name, rms, e)
        out.append(rms / e)
    v = np.linspace(0, 40, 41)
    assert GT.neutrality_fit(v, R(v, -6.0, 1e11)) is None and GT.neutrality_fit(v, R(v, 60.0, 1e11)) is None, "峰在範圍外：不能報一個中性點"
    v = np.linspace(-10, 40, 51)
    edge = GT.neutrality_fit(v, R(v, -8.2, 1e11))              # 峰只剩一邊：有數字、沒有誤差
    assert edge is not None and abs(edge[0] + 8.2) < 0.5, edge
    few = GT.neutrality_fit([-2, -1, 0, 1, 2], [1.0, 2.0, 3.0, 2.0, 1.0])
    assert few is not None and abs(few[0]) < 1e-9 and not np.isfinite(few[1]), few
    # 轉折點追蹤：台階的位置（dV/dI 的 log 上 0.3 decade、寬 5 μA、有雜訊）差不到一個取樣點；正負兩側沒有系統性的差
    lines = SP.normalize_lines(SP.parse_lines_text("inner - | -300 | 60 | 0.05\ninner + | 300 | 60 | 0.05"))
    d = []
    for _ in range(80):
        cur = np.arange(-800, 803, 3.0) + rng.uniform(-1.5, 1.5)
        ip, im = 300 + rng.uniform(-10, 10), -300 + rng.uniform(-10, 10)
        y = 0.15 * (2 + np.tanh((cur - ip) / 5) - np.tanh((cur - im) / 5)) + rng.normal(0, 0.02, cur.size)
        r = SP.detect([dict(run_id=1, T=1.0, I=cur, log=y, neg_edge=-700, pos_edge=700)], lines)[0]
        d.append([r["inner +"][0]["I_uA"] - ip, r["inner -"][0]["I_uA"] - im])
    d = np.array(d)
    assert np.abs(d.mean(0)).max() < 1.0 and d.std(0).max() < 3.0, (d.mean(0), d.std(0))
    return f"5 種峰，誤差 ÷ 報的 ± = {min(out):.1f}–{max(out):.1f}；台階位置平均差 {np.abs(d.mean(0)).max():.1f} μA（取樣 3 μA）"


def check_fet_truth():
    """v2.131.0：FET 的 Vth、gm、SS、on/off 對照已知答案，有雜訊也要對；± 誤差對照重複的散佈。"""
    from .analysis1d import fet as FE
    rng = np.random.default_rng(3)

    def curve(vg, vth, gm, ss, ioff, sgn=1):
        n = ss / 1000 / np.log(10)
        return gm * n * np.logaddexp(0, sgn * (vg - vth) / n) + ioff
    worst = []
    for vth, gm, ss, lo, hi, noise, sgn in ((10, 1e-7, 500, -20, 60, 0.01, 1), (10, 1e-7, 500, -20, 60, 0.05, 1),
                                            (-10, 1e-7, 500, -60, 20, 0.02, -1), (1, 1e-6, 80, -1, 5, 0.02, 1)):
        vg = np.linspace(lo, hi, 321)
        true = curve(vg, vth, gm, ss, 1e-13, sgn)
        a, b = [], []
        for _ in range(40):
            i = true * (1 + noise * rng.normal(size=vg.size)) + 1e-13 * rng.normal(size=vg.size)
            a.append(FE.fet_metrics(vg, i, 0, 5))
            b.append(FE.fet_metrics(vg, i, 0, 5, FE.VTH_METHODS[1]))

        def med(rows, k):
            return float(np.median([m[k] for m in rows]))
        span = hi - lo
        assert abs(med(a, "vth") - vth) < 0.01 * span and abs(abs(med(a, "gm")) / gm - 1) < 0.03, (vth, med(a, "vth"), med(a, "gm"))
        assert abs(med(b, "vth") - vth) < 0.02 * span and abs(abs(med(b, "gm")) / gm - 1) < 0.06, ("最大跨導切線", vth, med(b, "vth"), med(b, "gm"))
        assert abs(med(a, "ss") / ss - 1) < 0.06, (ss, med(a, "ss"))
        r = med(a, "on_off") / (true.max() / 1e-13)            # 漏電流和雜訊一樣大時，最多差 2 倍（以前差 100 倍）
        assert 0.4 < r < 2.5, ("on/off", r)
        q = med(a, "d_vth") / np.std([m["vth"] for m in a])
        assert 0.5 < q < 2.0, ("Vth 的 ± 誤差", q)
        worst.append(r)
    few = FE.fet_metrics(np.linspace(-20, 60, 41), curve(np.linspace(-20, 60, 41), 10, 1e-7, 300, 1e-13), 0, 5)
    assert not np.isfinite(few["ss"]) and few["n_sub"] < 3, few
    return f"Vth、gm、SS 在 1–5 % 雜訊下都對；最大跨導切線也對；on/off 最多差 {max(worst):.1f} 倍（漏電流和雜訊一樣大時）"


def check_ic_T_scale():
    """v2.131.0：Ic(T) 的擬合不能因為電流大小不同就算錯（以前 Ic < 1 μA 的 SNS 會停在半路，A 差 100 倍、R² 是負的）。"""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from .analysis1d import ic_vs_T as IT
    from .core import icfit as F
    from .core import registry as RG
    T = np.array([.3, .6, .9, 1.2, 1.5, 1.8, 2.1, 2.4, 2.7, 3.0, 3.3])
    rng = np.random.default_rng(4)
    noise = rng.normal(size=T.size)
    for func, label, truth, sns in ((F.ab_tunneling, "AB (free Tc)", dict(Ic0=1.0, Tc=3.1), ()), (F.ko_short, "KO (Tc bracketed)", dict(Ic0=1.0, Tc=3.1), ()),
                                    (F.power_law, "Power law (free Tc, p, q)", dict(Ic0=1.0, Tc=3.1, p=2.0, q=1.2), ()),
                                    (F.sns_diffusive, "Diffusive SNS (free Tc)", dict(A=20.0, Tc=3.1, T0=0.1), ("c",)),
                                    (F.sns_clean, "Clean SNS (free Tc)", dict(A=5.0, Tc=3.1, T0=0.6), ("c",))):
        y = func(T, **truth)
        y = np.clip(np.where(y > 0, y + 0.003 * y.max() * noise, 0), 0, None)
        got = []
        for scale in (1.0, 1e-4, 1e-6):                                  # mA、0.1 μA、1 nA
            r = F.IcFitter({"c": F.prepare_curve(T, y * scale)}).run_all(sns_curves=sns).find("c", label)
            got.append([v / (scale if k in ("A", "Ic0") else 1.0) for k, v in r["params"].items()] + [r["R2"]])
            assert r["R2"] > 0.995, (label, scale, r["R2"])
        assert np.allclose(got[0], got[1], rtol=2e-3) and np.allclose(got[0], got[2], rtol=2e-3), (label, got)
        key = "A" if "A" in truth else "Ic0"
        assert abs(got[0][list(r["params"]).index(key)] / truth[key] - 1) < 0.1, (label, got[0])
    # 整頁：nA 等級的樣品要用 nA 顯示，表格不能全是 0.0000；mA 的照舊
    tmp = TMP.mkdtemp("lta_ict_")
    try:
        a = next(x for x in RG.load_analyses()["1D"] if x.name.startswith("Ic vs T 擬合"))
        for amp_uA, unit, num in ((400.0, "mA", 0.8), (0.005, "nA", 10.0)):
            y = F.ab_tunneling(T, amp_uA, 3.1)
            z = F.sns_diffusive(T, 20 * amp_uA, 3.1, 0.1)
            path = os.path.join(tmp, f"{unit}.csv")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("T_K,outer + (uA),outer - (uA),inner + (uA),inner - (uA)\n")
                fh.writelines(f"{t},{u:.9g},{-u:.9g},{w:.9g},{-w:.9g}\n" for t, u, w in zip(T, y, z))
            for view in IT.VIEWS:
                p = RG.defaults_for(a, [])
                p.update(csv=path, ic_view=view)
                f = Figure(figsize=(9, 6))
                FigureCanvasAgg(f)
                res = a.func(f, [], p)
                labs = [x.get_ylabel() for x in f.axes if x.get_ylabel()]
                assert labs and all(f"({unit})" in t for t in labs), (view, unit, labs)
            assert f"Ic ({unit})" in res.text and "+0.0000" not in res.text.split("擬合總表")[0].split("  2.70 ")[0], res.text[:900]
            fit = next(q for q in res.fits if "AB (free Tc)" in q["name"])
            i0 = next(q for q in fit["params"] if q["name"] == "Ic0")
            assert i0["unit"] == unit and abs(i0["value"] / num - 1) < 0.01, i0
            one = a.func(Figure(), [], dict(RG.defaults_for(a, []), csv=path, ic_def=IT.IC_DEFS[1]))       # v2.132.0：單邊
            fit1 = next(q for q in one.fits if "AB (free Tc)" in q["name"])["params"]
            both = {q["name"]: q["value"] for q in fit["params"]}
            assert all(abs(q["value"] / both[q["name"]] - (0.5 if q["name"] == "Ic0" else 1.0)) < 1e-3 for q in fit1) and "單邊" in one.text, fit1
            assert abs(res.export["Ic_vs_T"][1][0][1] / (2e-3 * amp_uA) - 1) < 0.01, res.export["Ic_vs_T"][1][0]        # 檔案照舊是 mA
    finally:
        TMP.remove(tmp)
    return "AB、KO、power law、SNS 在 mA / 0.1 μA / 1 nA 算出一樣的 Tc、T0；nA 的樣品用 nA 顯示"


def check_origin_note(db, runs):
    """v2.130.0（使用者 2026-12-24）：磁場軸平移過 → 文字結果寫「平移後的 0 = 原本的多少、原本的 0 現在在多少」；沒平移就不寫。"""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from .analysis2d import _common as C2
    from .core import registry as RG
    assert C2.origin_note("B⊥", 2.0, "mT") == "↔ 原點：平移後的 0 = 原本的 B⊥ = +2 mT；原本的 B⊥ = 0 現在在 -2 mT"
    assert C2.origin_note("B⊥", 0.0, "mT") == ""
    its = _items(db, runs["map2"])
    want = {it.run_id: C2.load_view(it, True).origin * 1e3 for it in its}          # mT
    assert abs(want[runs["map2"][0]] - 2.0) < 0.3, want
    ic = next(x for x in RG.load_analyses()["2D"] if x.name.startswith("切換電流 Ic vs B"))      # v2.131.0：CSV 多一欄平移之前的磁場
    r_ = ic.func(Figure(), its[:1], dict(RG.defaults_for(ic, its[:1]), shift=True)).export["Ic"]
    assert "before shift" in r_[0][-1] and abs(r_[1][0][-1] - r_[1][0][0] - want[its[0].run_id]) < 1e-6, r_[0]
    n = 0
    for a in RG.load_analyses()["2D"]:
        use = [it for it in its if a.accepts(it.info)]
        use = use if a.multi else use[:1]
        if not use:
            continue
        base = RG.defaults_for(a, use)
        base.update({k: v for k, v in overrides(a).items() if k in base})
        key = next((k for k in ("shift", "center") if k in base), None)
        if key is None:
            continue
        for on in (False, True):
            p = dict(base, **{key: on})
            if a.compute is not None:
                p["_data"] = a.compute(use, dict(p), lambda *x: None)
            f = Figure(figsize=(8, 5))
            FigureCanvasAgg(f)
            rows = [ln for ln in a.func(f, use, p).text.splitlines() if ln.startswith(C2.ORIGIN_MARK)]
            if not on:
                assert not rows, (a.name, rows)
                continue
            assert len(rows) == (len(use) if a.multi else 1), f"「{a.name}」平移了磁場軸，沒有寫原本和平移後的原點：{rows}"
            for it, ln in zip(use, sorted(rows, key=lambda t: [int(x.run_id) for x in use if f"run {x.run_id}" in t] or [0])):
                v = float(ln.split(" = ")[2].split()[0])
                assert abs(v - want[it.run_id]) < 0.6, (a.name, ln, want)
            n += 1
    v = C2.load_view(its[0], manual="-7.8")
    assert "平移後的 0 = 原本的" in v.note and "-7.8 mT" in v.note and "+7.8 mT" in v.note, v.note
    assert n >= 7, n
    return f"{n} 個功能；手動填平移也寫；沒平移不寫"


def check_panel_hide(db, runs):
    """v2.130.0（使用者 2026-12-24「有數個圖顯示的時候，隱藏功能要做好」）：每個會畫好幾張圖的功能、每一張都摺疊一次：
    指著它的記號要跟著藏、剩下的圖要有 X 刻度和名稱、共用的圖例和色條不能不見、一筆一張的重新排整齊；只存一張圖之後畫面原樣還原。"""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from .core import registry as RG
    from .gui import panels as PN
    n_fig = n_hide = 0

    def draw(a, its, p):
        q = dict(p)
        if a.compute is not None:
            q["_data"] = a.compute(its, dict(q), lambda *x: None)
        f = Figure(figsize=(9, 6), layout="constrained")
        FigureCanvasAgg(f)
        a.func(f, its, q)
        return f

    def state(f):
        return [(ax.get_visible(), ax.get_xlabel(), ax.get_ylabel(), ax.get_legend() is not None,
                 ax.xaxis._major_tick_kw.get("label1On", True), tuple(np.round(PN.spec_of(ax).get_position(f).bounds, 6)) if PN.spec_of(ax) else None,
                 sum(c.get_visible() for c in ax.get_children())) for ax in f.axes]
    sets = {"1D": runs["iv"][:7], "2D": runs["map2"]}
    for a in [a for lst in RG.load_analyses().values() for a in lst]:
        its = [it for it in _items(db, sets[a.category]) if a.accepts(it.info)]
        its = its if a.multi else its[:1]
        if not its:
            continue
        p = RG.defaults_for(a, its)
        p.update({k: v for k, v in overrides(a).items() if k in p})
        try:
            f = draw(a, its, p)
        except Exception:                                 # 這組資料不適用的功能（別的測試會驗）
            _swallowed()
            continue
        n = len(PN.groups(f))
        if n < 2:
            continue
        n_fig += 1
        had_cax = any(PN._cax(g) is not None for g in PN.groups(f))
        for k in range(n):
            f = draw(a, its, p) if k else f
            assert PN.hide(f, [k]) == 1, a.name
            n_hide += 1
            gs = PN.groups(f)
            gone = gs[k]["main"]
            vis = [g for g in gs if g["main"].get_visible()]
            assert len(vis) == n - 1 and not any(ax.get_visible() for ax in gs[k]["axes"]), (a.name, k)
            for g in vis:
                left = [c for ax in g["axes"] for c in ax.get_children() if getattr(c, "_lta_follow", None) is gone and c.get_visible()]
                assert not left, f"「{a.name}」摺疊「{gs[k]['short']}」之後，別張圖上還留著 {len(left)} 個指著它的記號"
            pos = {id(g["main"]): PN.spec_of(g["main"]).get_position(f) for g in vis}
            for g in vis:
                ax, q = g["main"], pos[id(g["main"])]
                if ax.name == "3d" or any(r.y1 <= q.y0 + 1e-6 and min(r.x1, q.x1) - max(r.x0, q.x0) > 1e-6 for r in pos.values()):
                    continue
                kin = [r["main"] for r in gs if ax.get_shared_x_axes().joined(ax, r["main"])]
                assert ax.xaxis._major_tick_kw.get("label1On", True) and (ax.get_xlabel() or not any(r.get_xlabel() for r in kin)), f"「{a.name}」摺疊「{gs[k]['short']}」之後，最下面那張沒有 X 刻度或名稱"
            if had_cax and any(PN._map_art(g["main"]) is not None for g in vis):
                assert any(PN._cax(g) is not None for g in vis), f"「{a.name}」摺疊「{gs[k]['short']}」之後色條不見了"
            if k == 0:
                f.canvas.draw()
            # 只存某一張（摺疊的、沒摺疊的）之後，畫面要和存之前一樣
            before = state(f)
            for keep in ([k], [(k + 1) % n], None):
                with PN.Keep(f, keep):
                    if keep:
                        assert [i for i, g in enumerate(PN.groups(f)) if g["main"].get_visible()] == keep, (a.name, k, keep)
                assert state(f) == before, f"「{a.name}」存一張圖之後畫面變了（摺疊 {k}、存 {keep}）"
    # 圖例在被摺疊的那張 → 搬到看得到的那張；7 筆 → 收起 1 筆剩 6 張一樣大
    reg = {a.name: a for lst in RG.load_analyses().values() for a in lst}
    a = next(v for k, v in reg.items() if k.startswith("曲線 + 微分 上下"))
    its = _items(db, runs["iv"][:7])
    f = draw(a, its, RG.defaults_for(a, its))
    leg = [k for k, g in enumerate(PN.groups(f)) if g["main"].get_legend() is not None]
    assert len(leg) == 1
    PN.hide(f, leg)
    new = PN.groups(f)[1 - leg[0]]["main"].get_legend()
    assert new is not None and len(new.get_texts()) == 7, "圖例沒有搬過來"
    a = next(v for k, v in reg.items() if k.startswith("曲線 + 微分 疊圖"))
    f = draw(a, its, RG.defaults_for(a, its))
    gs = PN.groups(f)
    assert len(gs) == 7 and [g["run"] for g in gs] == list(runs["iv"][:7]), [(g["short"], g["run"]) for g in gs]
    PN.hide(f, [2])
    size = {tuple(np.round((b.width, b.height), 6)) for b in (PN.spec_of(g["main"]).get_position(f) for g in PN.visible_groups(f))}
    assert len(size) == 1 and len(PN.visible_groups(f)) == 6, size
    assert n_fig >= 12, n_fig
    return f"{n_fig} 個功能、摺疊 {n_hide} 次：記號跟著藏、X 刻度和名稱、色條、圖例都在；存一張圖之後原樣還原；7 筆收 1 筆 → 6 張一樣大"


def check_channels():
    """v2.130.0 🔌 指定通道：同一個樣品，一份照我們的名稱存、一份用別的名稱和單位（高斯、DAC 伏特、mV）存，
    指定之後讀出來要一模一樣（名稱、單位、數值、模式），所以每個分析都不用改。"""
    from .core import chanmap as C
    from .core.db import QDB
    from .core import rangecache as RC
    from .gui import channels_ui as CU
    from .measure import dbwriter as DW
    tmp = TMP.mkdtemp("lta_chan_")
    keep = C._defaults
    try:
        ours, other = os.path.join(tmp, "ours.db"), os.path.join(tmp, "other.db")
        name = "2D, T=50mK"
        B, I = np.linspace(-5e-3, 5e-3, 9), np.linspace(-1e-6, 1e-6, 21)
        Rn = 120.0
        a = DW.SimWriter(ours, [("z_field", "T", []), ("appl_current", "A", []),
                                ("meas_voltage_K2", "V", ["z_field", "appl_current"])], name, "2D")
        b = DW.SimWriter(other, [("mag_B", "G", []), ("dac_ch1", "V", []), ("dmm 1", "mV", ["mag_B", "dac_ch1"]),
                                 ("clock", "s", ["mag_B", "dac_ch1"])], name, "2D")
        for x in B:
            for i in I:
                v = Rn * i + 1e-3 * x
                a.add({"z_field": x, "appl_current": i, "meas_voltage_K2": v})
                b.add({"mag_B": x * 1e4, "dac_ch1": i / 1e-6, "dmm 1": v * 1e3, "clock": 0.0})      # 高斯、1 V = 1 μA、mV
        a.finish()
        b.finish()
        chans, runs = C.scan(other)
        assert [c["name"] for c in chans if c["applied"]] == ["mag_B", "dac_ch1"], chans
        assert abs(chans[0]["lo"] + 50) < 1e-9 and chans[1]["hi"] == 1.0, "範圍是資料庫裡原本的數字"
        assert C.unknown_runs(runs) == (1, ["dac_ch1"]) and C.unknown_runs(QDB(ours).runs()) == (0, []), C.unknown_runs(runs)
        k0 = RC._key(QDB(other).runs()[0])
        cfg, bad = CU.build_config([("mag_B", CU.LABEL["bz"], CU.SAME, "1"), ("dac_ch1", CU.LABEL["cur"], CU.SAME, "1e-6"),
                                    ("dmm 1", CU.LABEL["vdc"], CU.SAME, "1"), ("clock", CU.LABEL["skip"], CU.SAME, "1")])
        assert not bad and C.check(cfg, chans) == [], (bad, C.check(cfg, chans))
        before = open(other, "rb").read()
        C.save(other, cfg)
        r1, r2 = QDB(ours).runs()[0], QDB(other).runs()[0]
        for f in ("setpoints", "measured", "units", "mode", "condition", "field_axis", "is_2d", "T_K", "n_points"):
            assert getattr(r1, f) == getattr(r2, f), (f, getattr(r1, f), getattr(r2, f))
        d1, d2 = QDB(ours).load(1), QDB(other).load(1)
        assert set(d1.data) == set(d2.data), (list(d1.data), list(d2.data))
        for k, v in d1.data.items():
            assert np.allclose(v, d2.data[k], rtol=1e-12, atol=1e-18) and d1.units[k] == d2.units[k], k
        assert d1.map2d().z.values.shape == d2.map2d().z.values.shape == (9, 21)
        assert open(other, "rb").read() == before, "指定通道不能改原始的 .db"
        assert "dac_ch1（V × 1e-06）" in r2.chan_from["appl_current"] and r2.chan_sig and not r1.chan_sig
        assert RC._key(r2) != k0, "指定之後，範圍快取要重算"
        assert "I（A）" in C.preview(cfg, runs)[0], C.preview(cfg, runs)
        # 單位說不通要提醒（V 當成電流又沒填倍數）；倍數寫錯不能存
        assert C.check(C.clean({"dac_ch1": {"as": "cur"}}), chans) and CU.build_config([("x", CU.LABEL["cur"], "", "abc")])[1]
        assert CU.build_config([("x", CU.LABEL["cur"], "", "0")])[1]
        # 掃的是 DAC 電壓、實際電流另外量：量測值升成掃描軸、原本的掃描軸忽略
        p, u, d, _t = C.describe(C.clean({"bias": {"as": "skip"}, "i_real": {"as": "cur"}}), ["vg", "bias", "i_real", "v"],
                                 {"vg": "V", "bias": "V", "i_real": "A", "v": "V"},
                                 {"vg": [], "bias": [], "i_real": ["vg", "bias"], "v": ["vg", "bias"]})
        assert d["v"] == ["vg", "appl_current"] and d["appl_current"] == [] and "bias" not in p, (p, d)
        # 兩欄指定成同一種、和沒改名的撞名：加編號，不蓋掉
        assert C.targets(C.clean({"a": {"as": "bg"}, "b": {"as": "bg"}}), ["b", "a", "appl_BG"]) == {"a": "appl_BG2", "b": "appl_BG3"}
        # 壞掉的設定檔、亂寫的內容：當作沒有設定
        assert C.clean({"a": {"as": "??"}, "b": 3, "c": {"as": "cur", "factor": "x"}}) == {} == C.clean([1])
        with open(C.path_for(other), "w", encoding="utf-8") as fh:
            fh.write("{壞掉")
        assert QDB(other).runs()[0].setpoints == ["mag_B", "dac_ch1"]
        # 其他資料庫也這樣：只套到沒有自己設定過的
        C._defaults = lambda: cfg
        assert QDB(other).runs()[0].setpoints == ["z_field", "appl_current"], "沒有自己的設定 → 用預設"
        C.save(other, {})
        assert QDB(other).runs()[0].setpoints == ["mag_B", "dac_ch1"], "這個資料庫自己清掉過 → 不套預設"
        for n, un, ap, want in (("Ibias", "A", True, "cur"), ("Vbg", "V", True, "bg"), ("top_gate", "V", True, "tg"), ("Bx", "mT", True, "bx"),
                                ("magnet", "Oe", True, "bz"), ("dmm_v", "V", False, "vdc"), ("sr830_R", "V", False, "vac"),
                                ("Rxx", "Ohm", False, "res"), ("phase", "deg", False, "phase"), ("clock", "s", False, None)):
            assert C.guess(n, un, ap) == want, (n, C.guess(n, un, ap), want)
    finally:
        C._defaults = keep
        TMP.remove(tmp)
    return "別的名稱、單位（高斯、mV、DAC 伏特）指定後和我們的一模一樣；不改 .db；快取重算；撞名加編號；壞掉的設定不影響開檔"


def check_first_look():
    """v2.129.0：第一次看到這個軟體的人：README 的圖和連結都在、範例資料每個功能都畫得出來（示意圖上不能是錯誤訊息）、霍爾讀名稱裡的電流。"""
    import re as _re
    from matplotlib.figure import Figure
    from .core import registry as RG
    from .core.db import QDB
    from .gui import examples as EX
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    n_link = 0
    for name in ("README.md", "README.en.md"):
        with open(os.path.join(root, name), encoding="utf-8") as f:
            txt = f.read()
        for link in _re.findall(r"\]\(([^)#]+)\)", txt):
            if "://" not in link:
                n_link += 1
                assert os.path.exists(os.path.join(root, *link.split("/"))), f"{name} 連到不存在的檔案：{link}"
        assert "![" in txt[:2500], f"{name} 開頭要有圖"
    old = os.environ.get("LOCALAPPDATA")
    old_home = os.environ.get("HOME")
    tmp = TMP.mkdtemp("lta_demo_")
    shown, orig = [], Figure.savefig
    try:
        os.environ["LOCALAPPDATA"] = os.environ["HOME"] = tmp          # 示意圖、範例資料庫不寫進使用者的資料夾

        def spy(fig, *a_, **k_):
            shown.append([t.get_text() for t in fig.texts] + [t.get_text() for ax in fig.axes for t in ax.texts])
            if str(a_[0]).endswith("_l.png.tmp"):                  # 大圖不用真的存（省時間），小圖低解析度存一次
                with open(a_[0], "wb") as f_:
                    f_.write(b"x")
                return None
            return orig(fig, *a_, **{**k_, "dpi": 40})
        Figure.savefig = spy
        db = QDB(EX._demo_db())
        names = [str(r.exp_name) for r in db.runs()]
        assert len(names) == 42 and all(any(n_.startswith(k) for n_ in names) for k in ("Rxy_", "R_vs_T", "Rxx_BG", "Transfer")), names
        reg = {a.name: a for lst in RG.load_analyses().values() for a in lst}
        for nm in reg:
            shown.clear()
            assert EX.render(nm), f"「{nm}」畫不出說明卡的示意圖"
            bad = [t for t in shown[0] if any(w in t for w in ("至少要", "找不到", "沒有資料", "請先"))]
            assert not bad, f"「{nm}」的示意圖是錯誤訊息：{bad}"
        ids = [r.run_id for r in db.runs() if str(r.exp_name).startswith("Rxy_")]
        its = _items(db, ids)
        hall = next(a for nm, a in reg.items() if nm.startswith("霍爾"))
        res = hall.func(Figure(), its, RG.defaults_for(hall, its))
        n10 = res.fits[0]["params"][1]["value"]
        assert abs(n10 / 6.7e11 - 1) < 0.01 and "實驗名稱裡的電流" in res.text, res.text
    finally:
        Figure.savefig = orig
        for k_, v_ in (("LOCALAPPDATA", old), ("HOME", old_home)):
            if v_ is None:
                os.environ.pop(k_, None)
            else:
                os.environ[k_] = v_
        TMP.remove(tmp)
    return f"{len(reg)} 個功能的示意圖、{n_link} 個連結"


def check_tc_robust():
    """v2.128.0：T_c 在真實的 R(T) 上：溫度有重複值（解析度 10 mK）、停在一個溫度很久、降溫跨 300 K；± 誤差對照實際散佈。
    以前間距 0 的點讓 dR/dT 變無限大，解析度 10 mK 時 T_c 4.00 K 會算成 3.2 K。"""
    from matplotlib.figure import Figure
    from .analysis1d import tc_rrr as TC, hall as HA
    from .core import fitreport as FR, physics as PH
    rng = np.random.default_rng(3)

    def Rf(T, Tc=4.0, w=0.05):
        return 100 * (1 + 0.003 * (T - Tc)) / (1 + np.exp(-np.clip((T - Tc) / w, -500, 500)))

    def quant(n, q):
        t = np.linspace(3, 6, n) + rng.uniform(0, q)       # 每次的取樣位置不一樣（不然捨入誤差每次都相同，看不出散佈）
        return np.round(t / q) * q, Rf(t) + rng.normal(0, 0.3, n)

    def parked():
        T = np.r_[3 + rng.normal(0, 1e-4, 2000), np.linspace(3, 6, 400)]
        return T, Rf(T) + rng.normal(0, 0.3, T.size)

    def cooldown():
        T = np.geomspace(2, 300, 1500)
        return T, Rf(T) + rng.normal(0, 0.3, T.size)
    out = []

    def wobble(sT):
        t = np.linspace(3, 6, 400) + rng.uniform(0, 0.007)
        return t + rng.normal(0, sT, t.size), Rf(t) + rng.normal(0, 0.3, t.size)
    for name, mk in (("溫度波動 2 mK", lambda: wobble(0.002)), ("溫度波動 10 mK", lambda: wobble(0.01)),       # v2.132.0：以前誤差低估好幾倍
                     ("10 mK", lambda: quant(400, 0.01)), ("10 mK 密", lambda: quant(3000, 0.01)), ("停著", parked), ("300 K", cooldown)):
        ds = [PH.tc_detail(*mk()) for _ in range(60)]
        for lv, want, tol in ((0.1, 3.8901, 5e-3), (0.5, 4.0, 5e-3), (0.9, 4.1099, 1.2e-2)):
            v, e = np.array([d["T"][lv] for d in ds]), np.array([d["err"][lv] for d in ds])
            assert abs(v.mean() - want) < tol and np.abs(v - want).max() < 0.03, (name, lv, v.mean())
            out.append(float(e.mean() / np.sqrt(np.mean((v - want) ** 2))))          # 和真值差多少（含偏差），不只看散佈
            assert 0.45 < out[-1] < 2.5, (name, lv, out[-1])
        assert all(abs(d["RN"] - 100) < 3 for d in ds), name
    T, R, n = PH.merge_T([1.0, 1.0, 2.0, np.nan], [1.0, 3.0, 5.0, 1.0])
    assert list(T) == [1.0, 2.0] and list(R) == [2.0, 5.0] and list(n) == [2, 1]
    assert PH.tc_detail([1.0] * 50, [1.0] * 50)["T"] == {} and PH.tc_levels([], [])[0] == {}

    class It:
        def __init__(self, rid, x, y, xu, yu):
            from .core.measurement import Axis, Curve
            self.run_id, self.T, self.label, self.color, self.steps = rid, None, f"run {rid}", "C0", []
            self._c = Curve(Axis("x", xu, np.asarray(x, float)), Axis("y", yu, np.asarray(y, float)), "current_bias")
            self.ds = type("D", (), dict(units={}, data={}, dependents=[], setpoints=[]))()

        def curve(self):
            return self._c
    Tq, Rq = quant(400, 0.01)
    r = TC.tc_rrr(Figure(), [It(5, np.r_[Tq, Tq[::-1]], np.r_[Rq, Rq[::-1]], "K", "Ω")], dict(dirs=TC.DIRS[0], rn_T=0.0, logy=False))
    assert len(r.fits) == 2 and "±" in dict(r.cards)["T_c（50 %）"] and "T_c 50 % = " in r.text and "升降溫差" in dict(r.cards), r.text
    few = TC.tc_rrr(Figure(), [It(6, np.linspace(3, 6, 30), Rf(np.linspace(3, 6, 30)), "K", "Ω")], dict(dirs=TC.DIRS[1], rn_T=0.0, logy=False))
    assert "轉變裡只有" in few.text, few.text
    # FET：同一個閘極電壓量了兩次（最大跨導切線以前會是無限大）
    from .analysis1d import fet as FE
    vg = np.linspace(-10, 40, 501)
    ids = 1e-6 * np.log1p(np.exp((vg - 5) / 0.3)) * 0.3
    m1 = FE.fet_metrics(vg, ids, method=FE.VTH_METHODS[1])
    m2 = FE.fet_metrics(np.insert(vg, 200, vg[200]), np.insert(ids, 200, ids[200]), method=FE.VTH_METHODS[1])
    assert np.isfinite(m2["gm"]) and abs(m2["gm"] / 1e-6 - 1) < 0.01 and abs(m2["vth"] - m1["vth"]) < 0.1, (m1, m2)
    # 遷移率：R_H 和 ρ□ 的誤差都算；對照重複模擬的散佈
    B = np.linspace(-1, 1, 101)
    p = dict(lo="", hi="", antisym=False, current="", rxx_runs="2", wl=1.0, nu=HA.NU_LINES[0])
    mus = [HA.hall(Figure(), [It(1, B, 300 * B + rng.normal(0, 0.3, 101), "T", "Ω"), It(2, B, 200 + rng.normal(0, 4, 101), "T", "Ω")],
                   p).fits[0]["params"][2] for _ in range(80)]
    q = float(np.mean([m["err"] for m in mus]) / np.std([m["value"] for m in mus]))
    assert 0.6 < q < 1.6, ("遷移率", q)
    # 殘差前後相關：移動平均 9 點 → 誤差低估 3 倍；獨立的雜訊不提醒
    x = np.linspace(-1, 1, 2000)
    raw = rng.normal(0, 1, x.size + 8)
    assert abs(FR.corr_factor(np.convolve(raw, np.ones(9) / 9, "valid")) - 3) < 1.0 and FR.corr_factor(raw) < FR.CORR_WARN
    rep = FR.make("a", [FR.par("a", 1.0, 0.1)], y=np.convolve(raw, np.ones(9) / 9, "valid"), pred=0 * x)
    assert any("低估" in w for w in FR.warnings(rep)) and FR.corr_factor([1.0, 2.0]) == 1.0
    return f"T_c 誤差 ÷ 散佈 {min(out):.2f} ~ {max(out):.2f}，遷移率 {q:.2f}"


def check_fit_plot():
    """v2.126.0：擬合參數對溫度 / 閘極：列得出哪些參數、橫軸從溫度和實驗名稱讀、預設挑變化最多的、缺值的列出來、貼邊界的空心不畫誤差棒。"""
    from matplotlib.figure import Figure
    from .core import fitreport as FR
    from .gui import fitplot_ui as FP
    info = {1: (0.05, "IV_A, BG_26=20V, TG_10=5V"), 2: (0.05, "IV_A, BG_26=-10V, TG_10=5V"), 3: (0.05, "IV_A, BG_26=0V, TG_10=5V"),
            4: (1.5, "IV_A, TG_10=5V")}
    reps = [FR.make("擬合", [FR.par("ΔB", 10.0 + r, 0.1 * r, "mT", bound=r == 3), FR.par("固定的", 7.2, fixed=True)], run=r) for r in info]
    reps += [FR.make("只有一筆", [FR.par("a", 1.0)], run=1), FR.make("沒有 run", [FR.par("b", 1.0)]), None]
    assert FP.params(reps) == [("擬合", "ΔB", "mT")], FP.params(reps)
    ax = FP.x_axes(reps, lambda r: info[r])
    assert list(ax) == ["BG (V)", FP.T_AXIS, FP.RUN_AXIS], ("每一筆都一樣的 TG 不列", ax)
    assert ax["BG (V)"] == {1: 20.0, 2: -10.0, 3: 0.0} and FP.best_axis(ax) == "BG (V)" and FP.best_axis({FP.RUN_AXIS: {}}) == FP.RUN_AXIS
    s = FP.series(reps, "擬合", "ΔB", ax["BG (V)"])
    assert s["run"] == [2, 3, 1] and s["missing"] == [4] and list(s["y"]) == [12.0, 13.0, 11.0] and list(s["bound"]) == [False, True, False]
    a = FP.draw(Figure(), s, "BG (V)", "ΔB (mT)")
    assert len(a.containers) == 1 and len(a.containers[0].lines[0].get_xdata()) == 2, "貼邊界的那一點不能有誤差棒"
    assert any(ln.get_markerfacecolor() == "white" for ln in a.get_lines()) and a.get_legend() is not None
    t = FP.as_tsv(s, "BG (V)", "ΔB (mT)").split("\n")
    assert t[0] == "run\tBG (V)\tΔB (mT)\t± 誤差" and t[1] == "2\t-10\t12\t0.2" and len(t) == 4, t
    # 自己填的橫軸、點哪一個點（v2.127.0）
    assert FP.custom_axis({12, 10, 11}, "−20:10:0") == {10: -20.0, 11: -10.0, 12: 0.0} == FP.custom_axis([10, 11, 12], "-20, -10, 0")
    for bad_ in ("1, 2", "5", ""):                       # 個數不對、每筆都一樣、沒填
        try:
            FP.custom_axis([1, 2, 3], bad_)
        except ValueError:
            continue
        raise AssertionError(f"「{bad_}」要擋下來")
    px = [(10, 10), (100, 50), (200, 90)]
    assert FP.nearest(s, px, (104, 52)) == 1 and FP.nearest(s, px, (150, 50)) is None and FP.nearest(None, px, (0, 0)) is None
    # 卡住紀錄：Windows 上問系統「是不是在拖曳視窗 / 開選單」，平常是空字串；一層一層叫自己的函式只留一層
    import threading
    from .gui import perflog as PLG
    assert PLG.user_modal(threading.get_native_id()) == "" and PLG.user_modal(0) == ""
    return f"{len(ax)} 種橫軸、{len(s['run'])} 個點"


def check_no_popup_in_tests():
    """v2.124.0：自我測試不能直接叫「會跳出選單」的函式。Windows / Mac 的 tk_popup 會等到選單關掉才回來，
    Linux（本機的測試環境）卻馬上回來 —— 所以本機測得過、雲端四台全部卡到逾時（這一版第一次推就是這樣）。
    要測選單內容：把建選單和跳出來分開（xxx_menu_build() 只建），測試叫 build 那一個。"""
    import ast
    import glob
    here = os.path.dirname(os.path.abspath(__file__))
    pops = set()
    for f in glob.glob(os.path.join(here, "gui", "*.py")) + glob.glob(os.path.join(here, "measure", "*.py")):
        if "selftest" in os.path.basename(f):
            continue
        with open(f, encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        for n in ast.walk(tree):
            if isinstance(n, ast.FunctionDef) and any(
                    isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and c.func.attr == "tk_popup"
                    for c in ast.walk(n)):
                pops.add(n.name)
    assert "group_menu" in pops and "date_menu" in pops and "group_menu_build" not in pops, sorted(pops)
    allowed = {"show_search_history"}          # 以前就有、雲端一直跑得過的（測試裡把 tk_popup 換掉了）
    bad = []
    for f in (os.path.join(here, "selftest.py"), os.path.join(here, "measure", "selftest.py")):
        with open(f, encoding="utf-8") as fh:
            src = fh.read()
        for nm in sorted(pops - allowed):
            if len(nm) < 6:                        # 太短的名字（go、show…）會誤判
                continue
            for m_ in re.finditer(r"\.%s\(" % re.escape(nm), src):
                line = src.count("\n", 0, m_.start()) + 1
                bad.append(f"{os.path.basename(f)}:{line} 叫了 {nm}()")
    assert not bad, "自我測試直接叫了會跳出選單的函式（Windows / Mac 會卡住）：改叫只建選單的那一個\n" + "\n".join(bad[:10])
    return f"{len(pops)} 個會跳選單的函式，測試都沒有直接叫"


def check_b0_optional():
    """v2.113.0（使用者）：預設看原始資料——找 B₀（切換電流最大處當原點）是附加功能，預設關；勾了才平移。"""
    from .core.registry import load_analyses
    reg = {a.name: a for lst in load_analyses().values() for a in lst}
    seen = 0
    for a in reg.values():
        for q in a.params:
            if q.key == "shift":
                seen += 1
                assert q.default is False, f"{a.name}：找 B₀ 預設要關（看原始資料）"
    assert seen >= 4, seen
    from .analysis2d import _common as C
    from .core import measurement as M
    S, F = np.meshgrid(np.linspace(-2e-3, 6e-3, 41), np.linspace(-1e-6, 1e-6, 81), indexing="ij")   # 磁場跨過 0，Ic 最大在 +2 mT
    ic = 6e-7 * np.exp(-((S - 2e-3) / 2e-3) ** 2) + 5e-8
    V = np.where(np.abs(F) > ic, np.sign(F) * (2e-3 + (np.abs(F) - ic) * 2000), 0.0)
    m = M.Map2D(M.Axis("y_field", "T", S), M.Axis("appl_current", "A", F), M.Axis("V", "V", V), "current_bias")

    class It:
        label, color = "run 1", "C0"
        info = type("I", (), {"exp_name": "IV_vs_By", "run_id": 1, "T_K": 1.6, "mode_short": "B⊥×I→V"})()
        run_id, T = 1, 1.6
        def map2d(self):
            return m
    raw = C.load_view(It(), shift=False)
    on = C.load_view(It(), shift=True)
    r0, r1 = float(np.min(raw.S)), float(np.max(raw.S))          # View 的第一項：畫在 X 軸的慢軸（已經換成 mT）
    o0 = float(np.min(on.S))
    assert abs(r0 - (-2.0)) < 0.02 and abs(r1 - 6.0) < 0.02 and "₀" not in raw.s_label, ("沒勾：X 軸是原始的磁場", r0, r1, raw.s_label)
    assert abs(o0 - (-4.0)) < 0.5 and "₀" in on.s_label, ("勾了：原點移到 Ic 最大的 +2 mT", o0, on.s_label)
    return f"預設不平移（{seen} 個功能）；勾了才移到 B₀"


def check_dup_titles():
    """v2.112.0：大標題已經有「run 9 · 1.6 K」→ 只寫「run 9」的子圖標題拿掉；好幾張子圖各有標題、或不重複的不動。"""
    import types
    from matplotlib.figure import Figure
    from .gui.app import App
    def mk(sup, titles):
        fig = Figure()
        axs = [fig.add_subplot(1, len(titles), k + 1) for k in range(len(titles))]
        for ax, t in zip(axs, titles):
            ax.set_title(t)
        if sup:
            fig.suptitle(sup)
        return fig, axs, App._drop_dup_titles(types.SimpleNamespace(fig=fig))
    fig, axs, n = mk("run 9 · 1.6 K", ["run 9", ""])
    assert n == 1 and axs[0].get_title() == "", (n, axs[0].get_title())
    fig, axs, n = mk("run 9 · 1.6 K", ["run 9", "run 11"])
    assert n == 0 and axs[0].get_title() == "run 9"
    fig, axs, n = mk("run 9 · 1.6 K", ["dV/dI"])
    assert n == 0 and axs[0].get_title() == "dV/dI"
    fig, axs, n = mk("", ["run 9"])
    assert n == 0
    fig, axs, n = mk("run 9", ["run 9"])                # 一模一樣的不動（有些功能自己就這樣排）
    assert n == 0
    return "重複的子圖標題拿掉，其他不動"


def check_batch_failed():
    """v2.107.0：批次沒過的項目記下來（--failed 只重跑那幾項）；只重跑一部分時沒跑到的失敗紀錄留著；都過了就清掉。"""
    from .batch import runner as R
    tmp = TMP.mkdtemp(prefix="lta_bf_")
    orig = R.failed_path
    try:
        R.failed_path = lambda: os.path.join(tmp, "batch_failed.json")
        job = os.path.join(tmp, "a.toml")
        R.save_failed(job, [], ran={"x"})
        assert not os.path.exists(R.failed_path()), "沒有失敗不用寫檔"
        R.save_failed(job, [("iv", "ValueError: x"), ("map", "KeyError: y")], ran={"iv", "map", "ok"})
        assert R.load_failed(job) == ["iv", "map"]
        R.save_failed(job, [], ran={"iv"})                     # 只重跑 iv、過了 → map 還在
        assert R.load_failed(job) == ["map"], R.load_failed(job)
        R.save_failed(job, [], ran={"map"})
        assert R.load_failed(job) == [] and os.path.abspath(job) not in R.load_failed()
        return "記下、部分重跑、清掉都對"
    finally:
        R.failed_path = orig
        TMP.remove(tmp)


def check_perf_week():
    """v2.104.0：效能排行榜只放使用者真的會等的動作（第一次開資料庫含選檔時間、舊版沒名稱的啟動紀錄、背景預先算的不算）；
    最近 7 天最慢的 5 件事；開軟體各步驟取最近 5 次的中位數。"""
    from .gui import perflog as PL
    now = 1_800_000_000.0
    E = []
    E += [{"t": now - 100, "kind": "startup", "s": 67.4}] * 2                                    # 舊版：沒名稱（含選檔時間）
    E += [{"t": now - 100, "kind": "startup", "what": "第一次開好資料庫", "user_wait": True, "s": 55.0}]
    E += [{"t": now - 100, "kind": "startup", "what": "開啟軟體", "s": 2.3}] * 3
    E += [{"t": now - 100, "kind": "prefetch", "analysis": "A", "s": 9.0}]
    E += [{"t": now - 100, "kind": "plot", "analysis": "色圖", "s": 0.8}] * 4
    E += [{"t": now - 100, "kind": "plot", "analysis": "曲線", "s": 0.1}] * 6
    E += [{"t": now - 9 * 86400, "kind": "plot", "analysis": "上上週很慢", "s": 30.0}] * 5          # 超過 7 天
    E += [{"t": now - 50, "kind": "stall", "s": 0.7, "during": "x"}]
    for i, v in enumerate((1.0, 2.0, 3.0, 4.0, 5.0, 6.0)):
        E.append({"t": now - 10 + i, "kind": "startup_steps", "matplotlib": v, "numpy": 0.1})
    top, stalls = PL.week_top(E, n=5, now=now)
    names = [r["name"] for r in top]
    assert "色圖" in names and "曲線" in names, names
    assert all("舊版" not in n for n in names) and "第一次開好資料庫" not in names and "A" not in names, names
    assert "上上週很慢" not in names, "超過 7 天的不算"
    assert names.index("色圖") < names.index("曲線"), names
    assert stalls == 1, stalls
    full = PL.summarize(E)                                      # 給 AI 看的摘要什麼都在，只是舊的啟動紀錄補了說明
    assert any("舊版" in r["name"] for r in full["slowest"]), "舊版啟動紀錄要補上說明"
    assert any(r["name"] == "A" for r in full["slowest"])
    assert not any(r["kind"] == "startup_steps" for r in full["slowest"])
    bd = PL.startup_breakdown(E)
    assert bd["matplotlib"] == 4.0 and bd["numpy"] == 0.1, bd   # 最近 5 次：2,3,4,5,6 → 中位數 4
    return f"最慢 5 件事 {names}"


def check_waterfall_narrow():
    """v2.103.0：3D 瀑布圖（左邊加色圖）：圖區窄 → 色圖在上、3D 在下；寬 → 左右並排；兩種都不能有標籤超出畫布。"""
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from .core.registry import load_analyses, defaults_for
    from .screenshot import clipped_labels
    tmp = TMP.mkdtemp(prefix="lta_wf_")
    try:
        path = os.path.join(tmp, "wf_2026-01-01_01.db")
        make_big_db(path, n_iv=1, n_pts=11, n_maps=1, map_shape=(61, 81))
        from .core.db import QDB
        from .core.registry import Item
        db = QDB(path)
        r = next(x for x in db.runs() if x.is_2d)
        items = [Item(db.load(r.run_id), "run", "C0")]
        reg = {a.name: a for lst in load_analyses().values() for a in lst}
        a = reg["3D 瀑布圖（每條掃描一條線）"]
        out = {}
        for tag, size in (("narrow", (4.6, 6.4)), ("wide", (9.0, 5.4))):
            fig = Figure(figsize=size, dpi=100)
            FigureCanvasAgg(fig)
            a.func(fig, items, defaults_for(a, items))
            fig.canvas.draw()
            ax3 = [x for x in fig.axes if getattr(x, "name", "") == "3d"][0]
            axm = [x for x in fig.axes if getattr(x, "name", "") != "3d"][0]
            out[tag] = (ax3.get_position(), axm.get_position())
            bad = clipped_labels(fig)
            assert not bad, (tag, bad)
        n3, nm = out["narrow"]
        w3, wm = out["wide"]
        assert nm.y0 > n3.y1 - 1e-6, ("窄：色圖要在 3D 上面", nm, n3)
        assert wm.x1 <= w3.x0 + 1e-6, ("寬：色圖要在 3D 左邊", wm, w3)
        return "窄＝上下排、寬＝左右並排，標籤都在畫布內"
    finally:
        TMP.remove(tmp)


def check_legend_below():
    """v2.100.0：主畫面的圖窄、3 筆以上 → 圖例放到圖下面；設定 legend_place 可以固定放右邊／下面；不是主畫面的圖不動。"""
    from matplotlib.figure import Figure
    from .analysis1d import _common as C
    fig = Figure(figsize=(4, 3), dpi=100)                       # 400 px 寬
    assert not C.legend_below(fig, 5), "不是主畫面的圖（存圖、論文尺寸另外畫的）不能改圖例位置"
    fig._lta_gui = True
    assert C.legend_below(fig, 5), "窄的主畫面圖、5 筆 → 放下面"
    assert not C.legend_below(fig, 2), "只有 2 筆 → 照舊放右邊"
    fig._lta_legend = "right"
    assert not C.legend_below(fig, 5), "設定「一律放右邊」"
    multi = Figure(figsize=(4, 3), dpi=100)
    multi._lta_gui = True
    multi.subplots(2, 1)
    assert not C.legend_below(multi, 5), "多張圖不要把圖例放下面（會擠到下一張）"
    flat = Figure(figsize=(5, 1.2), dpi=100)                    # 很矮扁、12 筆：放下面要 3 列（佔一半高度）→ 放右邊
    flat._lta_gui = True
    assert not C.legend_below(flat, 12, ["2.4 K (5)"] * 12), C.legend_cost(flat, 12, ["2.4 K (5)"] * 12)
    fig._lta_legend = "auto"
    assert C.legend_below(fig, 4, ["2.4 K (5)"] * 4), "一般的窄圖、4 筆：放下面一列就好"
    wide = Figure(figsize=(9, 4), dpi=100)
    wide._lta_gui = True
    assert not C.legend_below(wide, 5), "寬的圖照舊放右邊"
    wide._lta_legend = "below"
    assert C.legend_below(wide, 5), "設定「一律放下面」"


def check_legend_hide():
    """v2.79.0（使用者 2026-12-18 影片）：圖例點一下隱藏 —— 同色、沒有名字的點（實心 / 空心）跟著藏；
    舊 matplotlib 把「−」畫成「-」也對得到；存圖、複製圖時藏起來的那幾項不放進圖例。"""
    import io as _io
    import numpy as np
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from .core import mathsafe as MS
    from .gui import legendhide as LH
    fig = Figure(figsize=(5, 3))
    FigureCanvasAgg(fig)
    ax = fig.add_subplot(111)
    x = np.linspace(-3, 3, 61)
    ax.plot(x, 300 * np.exp(-x ** 2), "-", color="#f59e0b", label="Ic+")
    ax.plot(x[::2], 300 * np.exp(-x[::2] ** 2), "o", ms=2.5, color="#f59e0b", ls="none")            # 實心的點（沒名字）
    ax.plot(x[1::2], 300 * np.exp(-x[1::2] ** 2), "o", mfc="none", mec="#f59e0b", ls="none")        # 空心（顏色是循環色）
    ax.plot(x, 180 * np.exp(-x ** 2 / 4), "--", color="#f59e0b", label="Ic+ 包絡")
    ax.plot(x, 170 * np.exp(-x ** 2), "-", color="#9ca3af", label="|Ic−|")
    ax.plot(x, 170 * np.exp(-x ** 2), "o", color="#9ca3af", ls="none")
    ax.plot(x, 110 * np.exp(-x ** 2 / 4), "--", color="#9ca3af", label="|Ic−| 包絡")
    ax.axhline(0, color="#f59e0b", lw=0.6)                                    # 參考線：不是資料，不跟著藏
    ax.plot([0.5], [10], "x", color="#ef4444")                                # 別的顏色：不跟著藏
    ax.legend(fontsize=7)
    old = MS.FORCE_GLYPH_FIX
    MS.FORCE_GLYPH_FIX = True                                                 # 模擬舊 matplotlib：圖例畫成「|Ic-|」
    try:
        MS.fix_glyphs(fig)
    finally:
        MS.FORCE_GLYPH_FIX = old
    texts = ax.get_legend().get_texts()
    assert texts[2].get_text() == "|Ic-|" and texts[2].lta_orig == "|Ic−|", [t.get_text() for t in texts]
    lines = ax.lines
    assert LH.owner_label(ax, lines[1]) == "Ic+" and LH.owner_label(ax, lines[2]) == "Ic+", "點要跟著 Ic+"
    assert LH.owner_label(ax, lines[5]) == "|Ic−|"
    assert LH.owner_label(ax, lines[7]) is None and LH.owner_label(ax, lines[8]) is None, "參考線、別的顏色不跟"
    hidden = []
    assert LH.toggle(hidden, "Ic+") and LH.apply(ax, hidden)
    assert [ln.get_visible() for ln in lines[:4]] == [False, False, False, True], "Ic+ 的點也要藏"
    assert lines[7].get_visible() and lines[8].get_visible()
    hidden = ["|Ic-| 包絡"]                                                    # 以前存的（舊 matplotlib 的寫法）
    LH.apply(ax, hidden)
    assert not lines[6].get_visible() and lines[0].get_visible(), "「-」「−」要當成同一個"
    assert texts[3].get_alpha() == LH.OFF_TEXT_ALPHA and getattr(texts[3], "_lta_off", False)
    assert not LH.toggle(hidden, "|Ic−| 包絡") and hidden == [], hidden          # 點一下就顯示回來（舊的寫法一起拿掉）
    LH.toggle(hidden, "Ic+ 包絡")
    LH.toggle(hidden, "|Ic−|")
    LH.apply(ax, hidden)
    assert not lines[3].get_visible() and not lines[4].get_visible() and not lines[5].get_visible()
    leg0 = ax.get_legend()
    with LH.clean_legends(fig) as n:
        assert n == 1
        shown = [t.get_text() for t in ax.get_legend().get_texts()]
        assert shown == ["Ic+", "|Ic-| 包絡"], shown                           # 存圖：藏起來的不在圖例裡
        fig.savefig(_io.BytesIO(), format="png", dpi=40)
    assert ax.get_legend() is leg0 and len(leg0.get_texts()) == 4, "存完要換回原本的圖例"
    LH.toggle(hidden, "Ic+")
    LH.toggle(hidden, "|Ic−| 包絡")
    LH.apply(ax, hidden)
    with LH.clean_legends(fig):
        assert ax.get_legend() is None                                        # 全部藏起來：存圖沒有圖例
    assert ax.get_legend() is leg0
    return "點跟著線藏、「−」「-」對得到、存圖的圖例只留看得到的"


def check_v278_tools(db_path, runs):
    """v2.78.0（使用者 2026-12-18 13:45）：範本的程式碼（api.run_template）、歷史圖存檔、HTML 下載 CSV、樣品標籤（和 Magic Tool 共用）。"""
    import contextlib
    import gzip as _gz
    import io
    import json as _json
    from . import api
    from .core import codegen as CG, summary as S, sampletags as STG, htmlfig as HF
    try:
        from .gui import history_ui as HU               # 沒有 Tk 的電腦：存檔那段略過（雲端、使用者電腦都有 Tk）
    except ImportError:
        HU = None
    ids = runs["iv"][:3]
    rows = api.run_template(db_path, runs=ids, analysis="曲線（IV / VI）", use_saved=False)
    assert [r["run"] for r in rows] == sorted(ids, key=lambda r: rows[[x["run"] for x in rows].index(r)]["T"] or 0) or len(rows) == 3
    assert all(not r["error"] for r in rows), rows
    bad = api.run_template(db_path, runs=ids[:1], analysis="曲線（IV / VI）", pipeline=[{"key": "nope"}], use_saved=False)
    assert len(bad) == 1
    code = CG.template_snippet(dict(tool_root=os.path.dirname(os.path.dirname(os.path.abspath(__file__))), db=db_path,
                                    runs=ids, guids=[r["guid"] for r in rows], analysis="曲線（IV / VI）", template="t",
                                    csv=os.path.join(os.path.dirname(db_path), "t_summary.csv"), version="t", when="now"))
    env = {}
    with contextlib.redirect_stdout(io.StringIO()):
        exec(code.split("# 結果對溫度")[0], env)
    assert len(env["rows"]) == 3 and os.path.exists(os.path.join(os.path.dirname(db_path), "t_summary.csv"))
    os.remove(os.path.join(os.path.dirname(db_path), "t_summary.csv"))
    compile(code, "<tpl>", "exec")
    # 歷史圖存檔：線的資料存成 float32、讀回來一樣（NaN 也是）
    e = dict(id=3, t=1.0, analysis="a", title="a", category="1D", runs=[1], runs_text="run 1", params={"w": 1, "f": object()},
             changed={"w": 1}, steps=[], steps_text="", sig=("a", (1,), "x", "y"), name="#3", star=True, on=True,
             cards=[("Ic", "1 μA")], axes=[{"lines": [{"x": np.linspace(0, 1, 5000), "y": np.r_[np.nan, np.ones(4999)],
                                                       "label": "run 1", "color": "#123456", "lw": 1.0}],
                                            "map": False, "xlabel": "I", "ylabel": "V", "title": ""}])
    d = TMP.mkdtemp(prefix="lta_hist_")
    try:
        if HU is not None:
            path = os.path.join(d, "h.json.gz")
            with _gz.open(path, "wt", encoding="utf-8") as f:
                _json.dump({"v": 1, "entries": [HU._jsonable(e)]}, f)
            back = HU.load_file(path)
            assert len(back) == 1 and back[0]["sig"] == e["sig"] and back[0]["star"] and not back[0]["on"]
            ln = back[0]["axes"][0]["lines"][0]
            assert len(ln["x"]) == HU.SAVE_PTS and np.isnan(ln["y"][0]) and ln["color"] == "#123456"
            assert "f" not in back[0]["params"] and back[0]["cards"] == [("Ic", "1 μA")]
            assert HU.load_file(os.path.join(d, "沒有.json.gz")) == []
        # 樣品標籤：YEEP_DATA 指到暫存資料夾（不碰使用者真的檔）
        old = os.environ.get("YEEP_DATA")
        os.environ["YEEP_DATA"] = d
        try:
            STG.set_tags("x001", ["論文"], by="LowTempAnalysis")
            assert STG.get("X001") == ["論文"] and str(STG.path()).startswith(d)
        finally:
            if old is None:
                os.environ.pop("YEEP_DATA", None)
            else:
                os.environ["YEEP_DATA"] = old
    finally:
        TMP.remove(d)
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    fig = Figure(figsize=(4, 3))
    FigureCanvasAgg(fig)
    fig.add_subplot(111).plot([0, 1], [1, 2], label="a, b")
    page = HF.to_html(fig, title="t")
    assert "id='tools'" in page and "下載 CSV" in page and "csvOf" in page
    return f"範本程式碼跑完 {len(env['rows'])} 筆；歷史圖存檔；樣品標籤；HTML 有下載 CSV"


def check_lockin_d2():
    """v2.75.0（使用者 2026-12-17 18:30）：lock-in 的 dV/dI 再對 I 微分（d²V/dI²），可以取 log₁₀|…|：看 dV/dI 上的小台階、跳點是不是真的。"""
    from matplotlib.figure import Figure
    from .core.db import Dataset, RunInfo
    from .core.registry import Item, load_analyses, defaults_for
    from .core import flow as FL, spikes as SP
    from .analysis1d import lockin_d2 as LD
    from .analysis1d._common import erasable_of
    reg = {a.name: a for lst in load_analyses().values() for a in lst}
    a = reg[LD.NAME]
    assert FL.merge_of(LD.NAME) == ("lock-in", "再微分 d²V/dI²") and FL.merge_of("lock-in 三張（V–I、dV/dI、相位）")[0] == "lock-in"
    I = np.linspace(-0.7e-6, 0.7e-6, 3001)
    amp = 5e-9
    rng = np.random.default_rng(0)
    names = ["meas_voltage_K2", "meas_voltage_Lockin1", "meas_voltage_Lockin1_P"]
    units = {"appl_current": "A", "meas_voltage_K2": "V", "meas_voltage_Lockin1": "V", "meas_voltage_Lockin1_P": "degree"}
    its = []
    for r, T in ((86, 0.03), (87, 0.1)):
        R = 2300 + 40 * np.tanh((np.abs(I) - 0.5e-6) / 0.01e-6) + rng.normal(0, 2, I.size)     # ±500 nA 的小台階
        info = RunInfo(run_id=r, exp_id=1, exp_name=f"IV, T_{T}K, lockin_5e-9", sample_name="", kind="IV",
                       parameters=["appl_current"] + names, n_points=len(I), start="", duration_s=0.0, T_K=T,
                       measured=names, units=units, mode="current_bias", setpoints=["appl_current"])
        ds = Dataset(run_id=r, info=info, data={"appl_current": I, "meas_voltage_K2": I * 2000,
                                                "meas_voltage_Lockin1": R * amp, "meas_voltage_Lockin1_P": 0 * I},
                     units=units, dependents=names, setpoints=["appl_current"])
        its.append(Item(ds, f"{int(T * 1000)} mK", f"C{r - 86}"))
    assert LD.auto_window(I) == 31
    f = Figure()
    res = a.func(f, its, defaults_for(a))
    assert len(f.axes) == 2 and "dV/dI" in f.axes[0].get_ylabel() and "d²V/dI²" in f.axes[1].get_ylabel(), \
        [x.get_ylabel() for x in f.axes]
    assert "kΩ/nA" in f.axes[1].get_ylabel() or "Ω/nA" in f.axes[1].get_ylabel(), f.axes[1].get_ylabel()
    ln = [l_ for l_ in f.axes[1].get_lines() if l_.get_gid() != "nohover"][0]
    x_, y_ = np.asarray(ln.get_xdata(), float), np.asarray(ln.get_ydata(), float)
    ok = np.isfinite(y_)
    xp = abs(x_[ok][np.argmax(np.abs(y_[ok]))])
    assert abs(xp - 500) < 20, f"小台階（±500 nA）要變成 d²V/dI² 最大的尖峰（{xp} nA）"
    assert "d2VdI2" in res.export and erasable_of(f), "上面的 dV/dI 也要能用橡皮擦"
    fl = Figure()
    a.func(fl, its, dict(defaults_for(a), d2_y=LD.YS[1], show_top=False))
    assert len(fl.axes) == 1 and fl.axes[0].get_ylabel().startswith("log₁₀|"), fl.axes[0].get_ylabel()
    fo = Figure()
    a.func(fo, its, dict(defaults_for(a), offset=1.0))
    b = [l_ for l_ in fo.axes[1].get_lines() if l_.get_gid() != "nohover"]
    assert abs((np.nanmedian(b[-1].get_ydata()) - np.nanmedian(b[0].get_ydata())) - 1.0) < 0.05, \
        "疊圖平移移的是下面 d²V/dI² 那張（使用者 18:56：shift 沒作用）"
    t_ = [l_ for l_ in fo.axes[0].get_lines() if l_.get_gid() != "nohover"]
    assert np.nanmedian(t_[-1].get_ydata()) > np.nanmedian(t_[0].get_ydata()), "上面的 dV/dI 跟著自動疊開"
    assert getattr(fo.axes[1], "_lta_offset_ax", False), "⇕ 自動 / ✎ 逐條 照 d²V/dI² 那張算"
    fo1 = Figure()
    a.func(fo1, its, dict(defaults_for(a), offset=1.0, item_offset={87: 5.0}))
    b = [l_ for l_ in fo1.axes[1].get_lines() if l_.get_gid() != "nohover"]
    assert abs((np.nanmedian(b[-1].get_ydata()) - np.nanmedian(b[0].get_ydata())) - 5.0) < 0.05, "逐條平移"
    SP.clear()
    try:
        SP.toggle(86, "meas_voltage_Lockin1", [1500], on=True)
        f2 = Figure()
        a.func(f2, its[:1], defaults_for(a))
        top = [l_ for l_ in f2.axes[0].get_lines() if l_.get_gid() != "nohover"][0]
        assert np.isnan(np.asarray(top.get_ydata(), float)[1500]), "「⌫ 修 noise」拿掉的點也不算"
    finally:
        SP.clear()
    return "±500 nA 的小台階變成最大的尖峰；log、疊圖、橡皮擦"


def check_kink():
    """v2.155.0（使用者 2026-12-26「轉折點的定義是第一個斜率改變量最大的點」「剛開始跳起來那個點」）：
    從 X = 0 往外找，標在起跳點（平台的最後一點），對照已知答案。編的曲線（一格 2，平台的最後一點剛好在格點上）：
    一格就跳上去的、RSJ 那種圓的、要六格才爬上去中間還有肩膀的；畫的是 V、dV/dI、d²V/dI² 三種都要標在同一個地方。"""
    from .core import kink as K
    from .gui import kinkmark as KM
    rng = np.random.default_rng(11)
    x = np.linspace(-1000, 1000, 1001)

    def iv(kind, ic_p, ic_n, noise, pre=None):
        a, ic = np.abs(x), np.where(x > 0, ic_p, ic_n)
        if kind == "ramp":
            v = np.sign(x) * np.interp(a - ic, [0, 4, 8, 12, 400], [0, 60, 80, 300, 494])
        else:
            v = np.where(a > ic, np.sign(x) * 0.5 * (np.sqrt(np.maximum(a ** 2 - ic ** 2, 0)) if kind == "rsj" else a), 0.0)
        if pre:
            v = v + np.where(x < -pre, -3.0, 0.0)                    # 負的那一邊，真正的轉折前面先有一個小台階
        return v + rng.normal(0, noise, x.size)

    n_all = 0
    for kind in ("jump", "rsj", "ramp"):
        for noise in (0.0, 0.05, 0.5):
            for t in range(6):
                icp, icn = 690 + 14 * t, 510 + 12 * t                # 兩邊不一樣（不能靠對稱）
                v = iv(kind, icp, icn, noise)
                d1 = np.gradient(v, x)
                for order, y in ((0, v), (1, d1), (2, np.gradient(d1, x))):
                    for side, ic in ((1, icp), (-1, -icn)):
                        k = K.first_kink(x, y, side, order)
                        assert k is not None and k["sharp"], (kind, noise, order, side, k)
                        off = (k["x"] - ic) * side                   # 正 = 標得比平台最後一點還外面
                        # V、dV/dI：剛好是平台最後一點；d²V/dI²（兩次中央差分算的）在前一格就不是 0 → 早一格
                        want = (-2.0, 0.0) if order == 2 and kind != "ramp" else (0.0,)
                        assert any(abs(off - w_) < 1e-6 for w_ in want), (kind, noise, order, side, k["x"], ic)
                        assert k["strength"] >= 8 * k["noise"] > 0 and k["n"] >= 1
                        if kind == "ramp":                           # 要好幾格才爬上去：中心在外面好幾格，起跳點不能跟著跑
                            assert (k["mid"] - ic) * side >= 4, (k["mid"], ic)
                        n_all += 1
    # v2.156.0：緩的轉折（斜率只變一點）加上雜訊，逐點看分不出是哪一格 → 平台直線定位（how = "band"），要在 1 格以內
    xk = np.linspace(-400, 400, 1001)                               # 一格 0.8
    hows = {}
    for t in range(20):
        kn = -96.0 - 4.0 * t
        yk = -0.015 * xk + np.where(xk < kn, 0.9 * (xk - kn), 0.0) + rng.normal(0, 0.1, xk.size)
        for order, yy in ((0, yk), (1, np.gradient(yk, xk))):
            k = K.first_kink(xk, yy, -1, order)
            assert k is not None and k["how"] in ("sharp", "band") and abs(k["x"] - kn) <= 0.8 + 1e-6, (t, order, k, kn)
            hows[k["how"]] = hows.get(k["how"], 0) + 1
    assert hows.get("band", 0) >= 10, hows
    # v2.157.0：雜訊再大（0.2、0.4；轉折每格斜率只變 0.72），微分兩次已經看不到：以前會跳過它、標到後面比較陡的台階。
    # 現在用兩邊各擬合一條直線的斜率差認出來（by = "fit"），畫 V、畫 dV/dI 都要標在緩的那個，3 格以內
    near = {0.2: 0, 0.4: 0}
    for nz in near:
        for t in range(20):
            kn = -96.0 - 4.0 * t
            yk = -0.015 * xk + np.where(xk < kn, 0.9 * (xk - kn), 0.0) + np.where(xk < kn - 110, -18.0, 0.0) + rng.normal(0, nz, xk.size)
            for order, yy in ((0, yk), (1, np.gradient(yk, xk))):
                k = K.first_kink(xk, yy, -1, order)
                assert k is not None and k["by"] == "fit" and abs(k["x"] - kn) <= 3 * 0.8 + 1e-6, (nz, t, order, k, kn)
                near[nz] += abs(k["x"] - kn) <= 0.8 + 1e-6
    assert near[0.2] >= 36 and near[0.4] >= 30, near              # 40 條裡在 1 格以內的
    for _ in range(30):                                              # 新的找法不能把只有雜訊、平滑彎曲的曲線認成有轉折
        yn = rng.normal(0, 1, x.size)
        assert K.first_kink(x, yn, 1) is None and K.first_kink(x, np.gradient(yn, x), -1, 1) is None
    for smooth_y in (1e-3 * x ** 2, 1e-6 * x ** 3):
        assert K.first_kink(x, smooth_y, 1) is None and K.first_kink(x, smooth_y + rng.normal(0, 0.05, x.size), 1) is None
    # 兩個轉折靠得近（第一個比較小、離 0 只有 9 格，第二個大很多、再過去 31 格）：要標第一個，不能被第二個搶走
    two_k = np.cumsum(np.where(np.abs(x) > 80, 0.3, np.where(np.abs(x) > 18, 0.05, 0.01)) * 2.0) + rng.normal(0, 2e-3, x.size)
    two_k -= two_k[len(x) // 2]
    for order, yy in ((0, two_k), (1, np.gradient(two_k, x))):
        for side in (1, -1):
            k2 = K.first_kink(x, yy, side, order)
            assert k2 is not None and abs(abs(k2["x"]) - 18) <= 2.01, (order, side, k2)
    # v2.158.0：整段慢慢變平、沒有折點的曲線不標（v2.157.0 會標，40 條標 40 條）；雜訊很小也一樣
    n_bend = n_all2 = 0
    for w_ in (60, 150):
        for nz in (0.0, 0.002, 0.05, 0.5):
            for _ in range(5):
                yt = 50 * np.tanh(x / w_) + rng.normal(0, nz, x.size)
                for order, yy in ((0, yt), (1, np.gradient(yt, x))):
                    n_all2 += 1
                    n_bend += K.first_kink(x, yy, 1, order) is not None
    assert n_bend <= 6, (n_bend, n_all2)                             # 實測 1600 條裡 10 條
    got_b = []
    assert K.first_kink(x, 50 * np.tanh(x / 60) + rng.normal(0, 0.05, x.size), 1, bends=got_b) is None and got_b and 0 < got_b[0] < 150, got_b
    for order in (0, 1):                                             # 前面慢慢彎、後面才有真的：跳過彎的，標真的那個
        yb = 50 * np.tanh(x / 60) + np.where(x > 600, 100.0, 0.0) + rng.normal(0, 0.05, x.size)
        kb = K.first_kink(x, yb if order == 0 else np.gradient(yb, x), 1, order)
        assert kb is not None and abs(kb["x"] - 600) <= 2.01, (order, kb)
    n_r = 0
    for _ in range(20):                                              # 圓角只有幾格的真轉折照樣要標
        yr = 0.9 * 1.6 * np.log1p(np.exp((xk - 150) / 1.6)) + rng.normal(0, 0.2, xk.size)
        kr2 = K.first_kink(xk, yr, 1)
        n_r += kr2 is not None and abs(kr2["x"] - 150) <= 3 * 0.8
    assert n_r >= 19, n_r
    # v2.159.0：圓的轉折（RSJ）埋在雜訊裡，位置不能早幾格（以前早 2～7 格）；兩個靠近的折點取前面那個；圓角不能被當成兩個折點
    e_r, e_t, e_c = [], [], []
    for _ in range(20):
        for order in (0, 1):
            D_ = lambda v_, x_: v_ if order == 0 else np.gradient(v_, x_)       # noqa: E731
            q_ = K.first_kink(x, D_(iv("rsj", 700, 520, 4.0), x), 1, order)
            e_r.append(abs(q_["x"] - 700) / 2)
            f_ = np.where(xk > 150.4, 0.6 * (xk - 150.4), 0) + np.where(xk > 162.4, 1.2 * (xk - 162.4), 0)
            q_ = K.first_kink(xk, D_(f_ + rng.normal(0, 0.2, xk.size), xk), 1, order)
            e_t.append(abs(q_["x"] - 150.4) / 0.8)
            q_ = K.first_kink(xk, D_(0.9 * 3.2 * np.log1p(np.exp((xk - 150.4) / 3.2)) + rng.normal(0, 0.2, xk.size), xk), 1, order)
            e_c.append(0 if q_ is None else abs(q_["x"] - 150.4) / 0.8)
    assert np.mean(np.array(e_r) <= 1.01) >= 0.95, e_r
    assert np.mean(np.array(e_t) <= 2.01) >= 0.75, e_t
    assert np.max(e_c) <= 5, e_c
    kr3 = K.first_kink(x, 50 * np.tanh(x / 60) + rng.normal(0, 0.05, x.size), 1, rounded=True)     # 「很圓的也標」：彎得最厲害的附近
    assert kr3 is not None and 20 <= kr3["x"] <= 80, kr3
    # 「只算夠大的」而這一邊只有一個：看它自己變多少（v2.158.0；以前只和同一邊最大的比，只有一個就永遠算大）
    for big, f_ in ((False, x + np.where(x > 500, 0.1 * (x - 500), 0)), (True, np.where(x > 500, 0.5 * (x - 500), 0)),
                    (True, 0.1 * x + np.where(x > 500, 300.0, 0))):
        kk = K.first_kink(x, f_ + rng.normal(0, 0.1, x.size), 1, frac=0.3)
        assert (kk is not None) == big, (big, kk)
    weak = K.first_kink(x, iv("ramp", 700, 520, 8.0), 1)             # 雜訊和第一段抬起來的一樣大：找得到，但說不準是哪一格
    assert weak is not None and 0 <= weak["x"] - 700 <= 12, weak
    kr = K.first_kink(x, iv("rsj", 700, 520, 8.0), 1)                # 圓的轉折埋在雜訊裡：v2.155.0 找不到；v2.157.0 用兩段直線認得出來，
    assert kr is None or (kr["by"] == "fit" and -16 <= kr["x"] - 700 <= 4), kr   # 位置大概早 2～7 格（實測 60 條裡 59 條找到，差 −14～−4）
    v = iv("jump", 800, 620, 0.05, pre=384)
    far, near = K.first_kink(x, v, -1, frac=0.3), K.first_kink(x, v, -1)
    assert abs(near["x"] + 384) < 1e-6, near                         # 預設：從 0 往外第一個夠明顯的（小台階也算）
    assert abs(far["x"] + 620) < 1e-6 and far["n"] >= 2, far        # 「只算夠大的」→ 前面的小台階（主要那個的 1 %）跳過
    # 使用者圖上那種：先一個比較緩的轉折（斜率變一點），後面才是很陡的台階 → 預設要標前面那個的起跳點
    soft = np.where(x < -300, 1.2 * (x + 300), 0.0) + np.where(x < -640, -40.0, 0.0) + rng.normal(0, 0.05, x.size)
    assert abs(K.first_kink(x, soft, -1)["x"] + 300) < 1e-6 and abs(K.first_kink(x, soft, -1, frac=0.3)["x"] + 640) < 1e-6
    assert abs(K.first_kink(x, v, 1)["x"] - 800) < 1e-6
    assert K.first_kink(x, rng.normal(0, 1, x.size), 1) is None      # 只有雜訊：不能硬找一個
    assert K.first_kink(x, 0.5 * x, 1) is None and K.first_kink(x[:5], x[:5], 1) is None      # 直線、點太少
    pos = x > 0
    assert K.first_kink(x[pos], v[pos], -1) is None and abs(K.first_kink(x[pos], v[pos], 1)["x"] - 800) < 1e-6   # 只掃一邊
    assert abs(K.first_kink(x[::-1], v[::-1], 1)["x"] - 800) < 1e-6  # 由大掃到小也一樣
    two = np.concatenate([x, x[::-1]])                               # 來回掃在同一條線上（沒有遲滯）
    assert abs(K.first_kink(two, np.concatenate([v, v[::-1]]), 1)["x"] - 800) < 1e-6
    # 有遲滯的來回掃（0 → + → 0 → − → 0，回來時比較晚才掉回去）：用往外掃的那一段 = 切換，不是 retrapping
    up, dn = np.linspace(1, 999, 500), np.linspace(-1, -999, 500)
    leg = lambda xx, ic: np.where(np.abs(xx) > ic, 0.5 * xx, 0.0)   # noqa: E731
    xh = np.concatenate([up, up[::-1] + 0.5, dn, dn[::-1] - 0.5])
    yh = np.concatenate([leg(up, 700), leg(up[::-1] + 0.5, 300), leg(dn, 600), leg(dn[::-1] - 0.5, 250)]) + rng.normal(0, 0.05, xh.size)
    assert K.segments(xh) == [(0, 500), (500, 1500), (1500, 1999)], K.segments(xh)     # 往上、往下（一路到負的最大）、再往上
    kp, kn = K.first_kink(xh, yh, 1), K.first_kink(xh, yh, -1)
    assert abs(kp["x"] - 699) < 1e-6 and abs(kn["x"] + 599) < 1e-6, (kp, kn)          # 這裡的格點是奇數：699、−599 是平台最後一點
    assert abs(K.y_at(xh, yh, 650.0, 1)) < 1 and abs(K.y_at(xh, yh, 750.0, 1) - 375) < 2    # 標記畫在往外掃的那一段上
    # 橫軸是量到的值（間隔不平均）：不能因為兩點靠太近就多出假的尖峰
    xj = np.sort(x + rng.uniform(-0.9, 0.9, x.size))
    vj = np.where(np.abs(xj) > np.where(xj > 0, 800, 620), 0.5 * xj, 0.0) + rng.normal(0, 0.05, x.size)
    assert abs(K.first_kink(xj, vj, 1)["x"] - 800) <= 6 and abs(K.first_kink(xj, vj, -1)["x"] + 620) <= 6   # 放到等間隔上之後：3 格以內
    assert K.segments(x + rng.uniform(-3, 3, x.size)) == [(0, len(x) - 1)]
    hi = K.first_kink(x, iv("jump", 800, 620, 0.5), 1, need=64)
    assert hi is not None and abs(hi["x"] - 800) < 1e-6              # 更嚴格：真的跳變照樣找得到
    for lab, order in (("V (mV)", 0), ("$dV/dI$ (kΩ)", 1), ("dI/dV (S)", 1), ("d²V/dI² (Ω/A)", 2), ("$d^2V/dI^2$", 2),
                       ("R (Ω)", 0), ("log₁₀(dV/dI [Ω])", 1), ("log$_{10}$($dV/dI$ [Ω])", 1), ("I (μA)", 0), ("", 0)):
        assert K.order_of(lab) == order, (lab, K.order_of(lab))
    # 手動位置的文字：讀寫來回、別的橫軸和另一邊留著
    t = KM.set_side("", "I (μA)", 1, 12.25)
    assert t == "＋邊 12.25　@ I (μA)" and KM.parse(t) == {"I (μA)": {1: 12.25}}, t
    t = KM.set_side(t, "I (μA)", -1, None)
    t = KM.set_side(t, "V_g (V)", -1, -3.5)
    assert KM.parse(t) == {"I (μA)": {1: 12.25, -1: None}, "V_g (V)": {-1: -3.5}}, t
    assert KM.parse(KM.fmt(KM.parse(t))) == KM.parse(t) and t == t.strip()
    t = KM.set_side(t, "I (μA)", 1, "")
    assert KM.parse(t) == {"I (μA)": {-1: None}, "V_g (V)": {-1: -3.5}}, t
    assert KM.set_side(KM.set_side(t, "I (μA)", -1, ""), "V_g (V)", -1, "") == ""
    assert KM.parse("亂寫") == {} and KM.parse("＋邊 abc　@ I (μA)") == {}
    assert KM.split_label("I (μA)") == ("I", "μA") and KM.split_label("B") == ("B", "") and KM.split_label("V_g（V）") == ("V_g", "V")
    return f"一格跳上去、RSJ、六格才爬上去 × 雜訊 3 種 × 畫 V / dV/dI / d²V/dI²：{n_all} 個都標在平台最後一點（d² 的圖早一格）；小台階、只有雜訊、來回掃、文字讀寫"


def check_speed_note():
    """v2.156.0：整套測試開始前看電腦現在快不快：第一次沒有得比、慢兩倍以上才提醒、紀錄只留最近幾次、紀錄壞掉不出錯。"""
    tmp = TMP.mkdtemp("lta_speed_")
    try:
        p = os.path.join(tmp, "sub", "selftest_speed.json")
        assert speed_note(40.0, p) == (1.0, None)                       # 第一次：沒有以前的紀錄
        f, note = speed_note(60.0, p)
        assert abs(f - 1.5) < 1e-9 and note is None                     # 慢一點點：不吵
        f, note = speed_note(130.0, p)
        assert abs(f - 3.25) < 1e-9 and "慢約 3.2 倍" in note and "不會因此跳過或放寬" in note, (f, note)
        f, note = speed_note(30.0, p)                                   # 比以前都快：變成新的基準
        assert f < 1 and note is None
        assert speed_note(61.0, p)[1] is not None                       # 30 的兩倍多一點
        for _ in range(20):
            speed_note(35.0, p, keep=5)
        with open(p, encoding="utf-8") as fh:
            assert json.load(fh) == [35.0] * 5
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("壞掉的")
        assert speed_note(50.0, p) == (1.0, None)
        ms = machine_speed(rounds=1)
        assert 0 < ms < 5000, ms
    finally:
        TMP.remove(tmp)
    return f"慢兩倍以上才提醒、只留最近幾次、紀錄壞掉當作沒有；這台電腦現在 {ms:.0f} ms"


def _same_shape(got, want, what=""):
    """畫出來的 = 算出來的 ÷ 10ⁿ（換成好讀的單位）；回傳 n。"""
    got, want = np.asarray(got, float), np.asarray(want, float)
    assert got.shape == want.shape and np.array_equal(np.isfinite(got), np.isfinite(want)), what
    ok = np.isfinite(want)
    k = float(np.nanmax(np.abs(want[ok]))) / (float(np.nanmax(np.abs(got[ok]))) or 1.0)
    n = int(round(np.log10(k))) if k > 0 else 0
    assert n % 3 == 0 and np.allclose(got[ok] * 10.0 ** n, want[ok], rtol=1e-6), (what, n, k)
    return n


def check_postproc():
    """v2.156.0（使用者 2026-12-25「…再微分或是取 log…不用一定要到特定介面」）：再處理的計算和軸名稱，對照已知答案。"""
    from .core import measurement as _M165
    from .gui import postproc as PP
    x = np.linspace(-2, 2, 81)
    y = x ** 3
    d = PP.diff(x, y)
    assert np.nanmax(np.abs(d[1:-1] - 3 * x[1:-1] ** 2)) < 6e-3            # 中央差分：差 h² = 0.0025
    d2 = PP.run_chain(x, y, ["diff", "diff"])
    assert np.nanmax(np.abs(d2[2:-2] - 6 * x[2:-2])) < 1e-9                 # 三次式的二次微分：中央差分是準的
    gap = np.r_[y[:40], np.nan, y[41:]]                                     # 去程、回程中間用 NaN 斷開：各算各的，不跨過去
    dg = PP.diff(x, gap)
    assert np.isnan(dg[40]) and abs(dg[39] - (y[39] - y[38]) / (x[39] - x[38])) < 1e-9 and np.isnan(dg).sum() == 1
    assert np.isnan(PP.diff(x[:2], y[:2])).all()                            # 一段不到 3 點
    back = np.r_[x, x[::-1]]                                                # 來回掃接在一起（x 會掉頭，不能有 0 除）
    assert np.isfinite(PP.diff(back, np.r_[y, y[::-1]])).sum() >= 2 * len(x) - 2
    sm = PP.smooth(np.arange(10.0))
    assert np.allclose(sm, np.arange(10.0) * 1.0 + np.r_[1.0, 0.5, np.zeros(6), -0.5, -1.0])   # 直線平滑後不變，兩端窗比較短
    assert np.isnan(PP.smooth(gap)).sum() == 1
    assert np.allclose(PP.logabs(np.array([-100.0, 10.0])), [2.0, 1.0]) and np.isnan(PP.logabs(np.array([0.0]))).all()
    assert np.allclose(PP.run_chain(x, y, ["abs", "log"])[-1], np.log10(8.0))
    assert np.allclose(PP.run_chain(x, y, ["diff", "abs"])[1:-1], np.abs(d[1:-1]))      # 順序 = 選的順序
    _rl = lambda *k: _M165.plain(PP.relabel(*k))      # noqa: E731
    assert _rl("V (mV)", "I (μA)", ["diff"]) == "dV/dI (kΩ)" and _rl("V (μV)", "I (μA)", ["diff"]) == "dV/dI (Ω)"
    assert _rl("I (μA)", "V (mV)", ["diff"]) == "dI/dV (mS)" and _rl("V (mV)", "B (mT)", ["diff"]) == "dV/dB (mV/mT)"
    assert _rl("$dV/dI$ (kΩ)", "I (μA)", ["diff", "log"]) == "log₁₀|d²V/dI² [kΩ/μA]|", "v2.165.0：再微分一次 = 二次微分"
    assert _rl("$d^{2}V/dI^{2}$ (Ω/μA)", "I (μA)", ["diff"]) == "d³V/dI³ (Ω/μA²)"
    assert PP.fit_unit("$d^{2}V/dI^{2}$ (Ω/μA)", [np.array([3e4, -5.0])]) == (1000.0, "$d^{2}V/dI^{2}$ (kΩ/μA)") and PP.fit_unit("V (mV)", [np.array([12.0])])[0] == 1.0
    assert PP.relabel("V (mV)", "I (μA)", ["abs", "smooth"]) == "|V| (mV)" and PP.relabel("phase", "B", ["diff"]) == "dphase/dB"
    assert PP.chain_text(["diff", "log", "smooth"], "I") == "d/dI → log₁₀|Y| → 平滑 5 點"
    return "再微分（中央差分、NaN 斷開各算各的、來回掃）、平滑、log、絕對值、順序、Y 軸名稱"


def check_postproc_sweeps():
    """v2.158.0：再處理套在上下掃比較（來回掃、有遲滯）、降溫曲線 R(T) 上（每個分析畫一次那一段的假資料是 IV，這兩個等於沒測到）。"""
    from matplotlib.figure import Figure
    from .analysis1d import sweep_compare as SC, tc_rrr as TC
    from .core.measurement import Axis, Curve
    from .core.registry import load_analyses
    from .gui import postproc as PP

    class It:
        def __init__(s, rid, x, y, xu, yu, color):
            s.run_id, s.T, s.label, s.color, s.steps = rid, None, f"run {rid}", color, []
            s._c = Curve(Axis("x_field" if xu in ("T", "K") else "appl_current", xu, np.asarray(x, float)), Axis("meas", yu, np.asarray(y, float)), "current_bias")
            s.ds = type("D", (), dict(units={}, data={}, dependents=[], setpoints=[]))()

        def curve(s):
            return s._c

        def iv(s):
            return s._c.x.values, s._c.y.values
    up = np.linspace(-9e-6, 9e-6, 301)
    lp = np.r_[up, up[::-1]]
    ic = np.where((lp > 0) == (np.arange(602) < 301), 6e-6, 3e-6)
    T = np.linspace(300, 2, 400)
    R = (5 + 0.3 * T) / (1 + np.exp(-(T - 8) / 0.3))
    ans = {a.func.__module__.rsplit(".", 1)[-1]: a for a in load_analyses()["1D"]}
    out = []
    for key, mod, items, unit in (("sweep_compare", SC, [It(1, lp, np.where(np.abs(lp) > ic, 37 * lp, 0.0), "A", "V", "#1f77b4")], "dV/dI"),
                                  ("tc_rrr", TC, [It(3, T, R, "K", "Ohm", "#d62728")], "dR/dT")):
        a = ans[key]
        assert PP.available(a), key
        fig = Figure()
        a.func(fig, items, {q.key: q.default for q in a.params})
        app = type("A", (), dict(gui_settings={"post": {a.name: ["diff"]}}, raw_mode=False,
                                 _primary_axes=lambda s, f=None: [x_ for x_ in f.axes if x_.axison]))()
        before = {id(ln): (np.array(ln.get_xdata(orig=True), float), np.array(ln.get_ydata(orig=True), float)) for ax in fig.axes for ln in ax.lines}
        n, _h = PP.apply(app, a, items, fig=fig)
        done = [ax for ax in fig.axes if getattr(ax, "_lta_post", None)]
        assert n >= 1 and done and done[0].get_ylabel().replace("$", "").startswith(unit), (key, n, [ax.get_ylabel() for ax in fig.axes])
        from .gui import kinkmark as KM
        for ln in KM.data_lines(done[0]):
            x0, y0 = before[id(ln)]
            assert np.allclose(np.asarray(ln.get_ydata(orig=True), float), PP.diff(x0, y0), equal_nan=True), key
        out.append(f"{a.name[:6]} {n} 條")
    return "、".join(out)


class LiveRun:
    """在測試的資料庫裡假裝正在量：開一筆還沒量完的 run、一次加幾列、量完。用另一條 sqlite 連線寫（和真的量測程式一樣）。"""

    def __init__(self, path, kind, sample, specs, columns):
        self.con = sqlite3.connect(path)
        self.id = 1 + (self.con.execute("select max(run_id) from runs").fetchone()[0] or 0)
        self.table, self.cols = f"results-{self.id}-live", list(columns)
        self.con.execute("insert into experiments (exp_id, name, sample_name, run_counter, format_string) values (?, ?, ?, 1, '{}-{}-{}')", (self.id, kind, sample))
        desc = {"version": 3, "interdependencies": {"paramspecs": [
            {"name": n, "paramtype": "numeric", "label": n, "unit": u, "inferred_from": [], "depends_on": d} for n, u, d in specs]}}
        self.con.execute(f'create table "{self.table}" (id INTEGER PRIMARY KEY, ' + ", ".join(f'"{c}" numeric' for c in columns) + ")")
        self.con.execute("insert into runs (run_id, exp_id, name, result_table_name, result_counter, run_timestamp, is_completed, parameters, run_description, guid, "
                         "captured_run_id, captured_counter) values (?,?,?,?,0,?,0,?,?,?,?,?)",
                         (self.id, self.id, "results", self.table, time.time(), ",".join(columns), json.dumps(desc), fake_guid(path, self.id), self.id, self.id))
        self.con.commit()

    def add(self, rows):
        self.con.executemany(f'insert into "{self.table}" ({", ".join(chr(34) + c + chr(34) for c in self.cols)}) values ({", ".join("?" * len(self.cols))})',
                             [tuple(float(x) for x in r) for r in rows])
        self.con.commit()

    def finish(self):
        self.con.execute("update runs set completed_timestamp = ?, is_completed = 1 where run_id = ?", (time.time() + 5, self.id))
        self.con.commit()

    def sql(self, text, *args):
        self.con.execute(text, args)
        self.con.commit()

    def close(self):
        self.con.close()


def check_db_incremental():
    """v2.165.0（使用者 2026-12-26「到 400 多筆，軟體會卡頓」）：正在量的時候只讀新的。清單：量完的 run 不重新解析；
    資料：還沒量完的那一筆只讀新的列。讀到的要和整個重讀一模一樣（1D、2D 量到一半、量完、改名、刪掉）。"""
    from .core.db import QDB
    d = TMP.mkdtemp("lta_dbinc_")
    path = os.path.join(d, "a.db")
    live = []
    try:
        runs = make_db(path, seed=5)
        db = QDB(path)
        parsed, real = [], db._info_from
        db._info_from = lambda row, counts: (parsed.append(int(row[0])), real(row, counts))[1]
        first, new, changed = db.update_runs()
        n = len(first)
        assert new == {r.run_id for r in first} and not changed and len(parsed) == n
        db.info(1).ranges = {"mark": (0.0, 1.0)}
        parsed.clear()
        again, new, changed = db.update_runs()
        assert not new and not changed and len(parsed) <= 3, ("沒有新的：最多只重看最後三筆", parsed)
        assert all(a is b for a, b in zip(first, again)) and db.info(1).ranges == {"mark": (0.0, 1.0)}, "量完的沿用同一個物件（算好的範圍也在）"

        def same(rid):
            """這樣讀到的 = 重新開檔整個讀的。"""
            a, b = db.load(rid), QDB(path).load(rid)
            assert set(a.data) == set(b.data) and a.dependents == b.dependents, rid
            for k in b.data:
                assert np.array_equal(a.data[k], b.data[k], equal_nan=True), (rid, k, a.data[k].shape, b.data[k].shape)
            return a

        def asked(rid):
            """讀這一筆時問了資料庫什麼。"""
            out, conn = [], db._connect

            def spy():
                c = conn()
                c.set_trace_callback(out.append)
                return c
            db._connect = spy
            try:
                same(rid)
            finally:
                db._connect = conn
            return [q for q in out if "results-" in q and q.lstrip().lower().startswith("select id")]
        I = np.linspace(-1e-6, 1e-6, 400)
        L = LiveRun(path, "IV", f"IV_{CONTACTS}, T_1.6K", [("appl_current", "A", []), ("meas_voltage_K2", "V", ["appl_current"])], ["appl_current", "meas_voltage_K2"])
        live.append(L)
        L.add(np.column_stack([I, 800 * I])[:50])
        parsed.clear()
        out, new, changed = db.update_runs()
        assert new == {L.id} and not changed and len(out) == n + 1 and len(parsed) <= 4, (new, changed, parsed)
        assert db.info(L.id).n_points == 50 and same(L.id).data["appl_current"].size == 50
        L.add(np.column_stack([I, 800 * I])[50:80])
        out, new, changed = db.update_runs()
        assert not new and changed == {L.id} and db.info(L.id).n_points == 80
        q = asked(L.id)
        assert len(q) == 1 and "where id > 50" in q[0], ("只讀新的 30 列", q)
        # 2D 量到一半（最後一條還沒掃完），一次加一條半
        b, i = (v.ravel() for v in np.meshgrid(np.linspace(-0.01, 0.01, 12), np.linspace(-1e-6, 1e-6, 61), indexing="ij"))
        rows = np.column_stack([b, i, 700 * i * (1 + 20 * b)])
        M2 = LiveRun(path, "IV vs By", f"IV_vs_By_{CONTACTS}, T_1.6K", [("y_field", "T", []), ("appl_current", "A", []), ("meas_voltage_K2", "V", ["y_field", "appl_current"])],
                     ["y_field", "appl_current", "meas_voltage_K2"])
        live.append(M2)
        for k in range(0, len(rows), 91):
            M2.add(rows[k:k + 91])
            _o, new, changed = db.update_runs()
            assert (new or changed) == {M2.id}
            got = same(M2.id)
            assert got.data["y_field"].size == min(k + 91, len(rows))
        M2.finish()
        _o, new, changed = db.update_runs()
        assert changed == {M2.id} and db.info(M2.id).duration_s > 0, "量完了：時間要更新"
        same(M2.id)
        assert not any(k[0] == M2.id for k in db._tail), "量完的不用再記著讀到哪裡"
        # 量完之後別人改了名稱：平常不會每 10 秒全部重看；F5（full）看得到，算好的範圍還在
        L.sql("update experiments set sample_name = ? where exp_id = 1", f"IV_{CONTACTS}, T_9.9K")
        assert db.update_runs()[2] == set() and db.info(1).T_K != 9.9
        out, new, changed = db.update_runs(full=True)
        assert changed == {1} and db.info(1).T_K == 9.9 and db.info(1).ranges == {"mark": (0.0, 1.0)}, (new, changed)
        L.sql("delete from runs where run_id = 2")
        out, new, changed = db.update_runs()
        assert 2 not in {r.run_id for r in out} and len(out) == n + 1 and not new, "刪掉的要不見"
        try:
            db.info(2)
        except KeyError:
            pass
        else:
            raise AssertionError("刪掉的還查得到")
    finally:
        for x in live:
            x.close()
        TMP.remove(d)
    return f"{n} 筆：沒有新的時只重看最後三筆；多 30 點只讀 30 列；2D 量到一半和整個重讀一樣"


def check_axes_truth():
    """v2.165.0（使用者 2026-12-26「二次微分…座標軸表示的正確度 同時檢查所有功能的座標軸都正確」）：每個功能 × 常用的資料處理，
    照軸上寫的名稱、單位把圖上的數字換回 SI，和公式算的比（lta/axischeck.py；全部的處理：python -m lta axes）。"""
    from . import axischeck as AX
    from .core import logorder as LO, pipeline as PL, registry as RG
    from .core.db import QDB
    I = np.linspace(-1e-3, 1e-3, 800)
    V, D, D2, D3 = (AX._f(I, n, AX.R, AX.IC) for n in range(4))
    J = lambda yl, y, **kw: AX.judge("I", "I (μA)", I * 1e6, yl, y, **kw)[0]      # noqa: E731
    good = [("V (mV)", V * 1e3), ("$dV/dI$ (Ω)", D), ("$d^{2}V/dI^{2}$ (kΩ/A)", D2 / 1e3), ("$d^{3}V/dI^{3}$ (mΩ/μA²)", D3 * 1e-9),
            ("log₁₀|V [V]|", np.log10(np.abs(np.where(V, V, 1e-15)))), ("dV/dI + shift (Ω)", D + 7), ("|V| (μV)", np.abs(V) * 1e6)]
    wrong = [("V (μV)", V * 1e3), ("V (mV)", D), ("$dV/dI$ (Ω)", D2), ("$dV/dI$ (mV)", D), ("$d(dV/dI)/dI$ (Ω)", D2), ("dV/dI (Ω)", D + 7), ("log₁₀(dV/dI [Ω])", np.log10(D + 1e-12) + 2)]
    assert [J(*g) for g in good] == ["ok"] * len(good), [AX.judge("I", "I (μA)", I * 1e6, *g) for g in good]
    assert all(J(*w) != "ok" for w in wrong), "寫錯的（單位、次數、沒寫平移）要抓得到"
    d = TMP.mkdtemp("lta_axes_")
    keep = list(RG.PREFERRED_MEASURED)
    try:
        path = os.path.join(d, "a.db")
        runs = make_db(path, extra=AX.make)
        db = QDB(path)
        got = AX.run(db, runs)
        assert not got["bad"], (len(got["bad"]), got["bad"][:6])
        assert sum(got["n"].values()) >= 400 and len(got["n"]) >= 24, (sum(got["n"].values()), len(got["n"]))
        # 選了 lock-in 通道、功能要用 V（電阻、過剩電流）：有直流的讀直流，沒有的積分回去 → 和直流的同一個答案
        reg = {a.name: a for a in RG.load_analyses()["1D"]}
        st = [{"key": "lockin", "on": True, "amp": "1e-9", "only": "是"}]
        out = {}
        for nm, col, tail in (("電阻 R（直線擬合）vs T", 2, {}), ("過剩電流", 3, {"vmin": 1.0})):
            a = next(v for k, v in reg.items() if k.startswith(nm))
            for key in ("t_iv", "t_lock", "t_lockonly"):
                RG.PREFERRED_MEASURED[:] = [] if key == "t_iv" else ["meas_voltage_Lockin1"]
                its = [RG.Item(db.load(runs[key][0]), "x", "C0", steps=[] if key == "t_iv" else st)]
                q, _k = LO.apply(a, its, dict(RG.defaults_for(a, its), **tail))
                fig = AX_FIG()
                r = a.func(fig, its, q)
                out[nm, key] = (float(next(iter(r.export.values()))[1][0][col]), its[0].volt_how, LO.volt_note(its))
            ref = out[nm, "t_iv"][0]
            assert [out[nm, k][1] for k in ("t_iv", "t_lock", "t_lockonly")] == ["", "dc", "int"], out
            assert all(abs(out[nm, k][0] / ref - 1) < 0.01 for k in ("t_lock", "t_lockonly")), (nm, out)
            assert "meas_voltage_K2" in out[nm, "t_lock"][2] and "積分" in out[nm, "t_lockonly"][2] and not out[nm, "t_iv"][2]
            # 開著「扣背景（直線）」「微分」「正規化」：這些功能先不套用 → 數字和沒開的一樣，而且說得出為什麼
            RG.PREFERRED_MEASURED[:] = []
            for key in ("bg", "deriv", "norm"):
                its = [RG.Item(db.load(runs["t_iv"][0]), "x", "C0", steps=[PL.new_step(key)])]
                gone = LO.skipped(a, its[0].steps)
                q, _k = LO.apply(a, its, dict(RG.defaults_for(a, its), **tail))
                r = a.func(AX_FIG(), its, q)
                assert gone == {key} and "沒有套用" in LO.note(gone, a) and abs(float(next(iter(r.export.values()))[1][0][col]) / ref - 1) < 1e-9, (nm, key, gone)
    finally:
        RG.PREFERRED_MEASURED[:] = keep
        TMP.remove(d)
    return f"{len(got['n'])} 個功能、比了 {sum(got['n'].values())} 條線／色圖（{got['s']:.0f} 秒）；lock-in 通道的電阻、過剩電流和直流的一樣"


def AX_FIG():
    from matplotlib.figure import Figure
    return Figure()


def check_log_last():
    """v2.160.0（使用者 2026-12-26「先微分再取 log」「不是 dlogV/dI」）：log₁₀ 永遠最後取。
    每個功能都開著 log₁₀ 畫一次：不能出現 dlog…；微分色圖 = 微分的 log₁₀；沒有微分的 = log₁₀|V|；算 Ic、電阻的數字和沒開 log 一樣。"""
    import re
    from matplotlib.figure import Figure
    from .core import logorder as LO, pipeline as PL
    from .core.db import QDB
    from .core.registry import Item, defaults_for, load_analyses
    LOG = [{"key": "log", "on": True, "floor": "1e-15"}]
    d = TMP.mkdtemp("lta_loglast_")
    n = {LO.KEEP: 0, LO.AFTER: 0, LO.DROP: 0}
    try:
        runs = make_db(os.path.join(d, "a.db"), seed=3)
        db = QDB(os.path.join(d, "a.db"))

        def draw(a, ids, steps, **kw):
            its = [Item(db.load(r), f"run {r}", f"C{k}", steps=steps) for k, r in enumerate(ids if a.multi else ids[:1])]
            q, kind = LO.apply(a, its, dict(defaults_for(a, its), **kw))
            if a.compute is not None:
                q = dict(q, _data=a.compute(its, dict(q), lambda *x: None))
            fig = Figure()
            return fig, a.func(fig, its, q), kind

        def words(fig):
            return [t.replace("$", "").replace("_{10}", "₁₀") for ax in fig.axes for t in (ax.get_xlabel(), ax.get_ylabel(), ax.get_title())]

        def images(fig):
            return [np.ma.filled(np.ma.asarray(im.get_array(), float), np.nan) for ax in fig.axes for im in ax.images if im.get_array().ndim == 2]
        reg = load_analyses()
        for cat, ids in (("1D", runs["iv"][:2]), ("2D", runs["map"][:1]), ("2D", runs["gate"][:1])):
            for a in reg[cat]:
                if not a.accepts(db.info(ids[0])):
                    continue
                try:
                    f0, r0, _k = draw(a, ids, [])
                except ValueError:                            # 這組假資料這個功能本來就畫不出來（例如要好幾個溫度）
                    continue
                f1, r1, kind = draw(a, ids, LOG)
                bad = [w for w in words(f1) if re.search(r"[d∂]\S{0,2}\s*\|?log", w)]
                assert not bad, (a.name, bad)
                n[kind] += 1
                if kind == LO.DROP:
                    assert r1.text == r0.text, (a.name, "算 Ic、電阻的功能不能用 log 過的 V")
        cm = {a.name: a for a in reg["2D"]}
        dmap, zmap = (next(a for nm, a in cm.items() if nm.startswith(k)) for k in ("色圖（微分", "色圖（量測值）"))
        ids = runs["map"][:1]
        D, L = images(draw(dmap, ids, [])[0])[0], images(draw(dmap, ids, LOG)[0])[0]
        f_, _r, _k = draw(dmap, ids, LOG)
        assert any(w.startswith("log₁₀(dV/dI") for w in words(f_)), words(f_)
        pos = np.isfinite(D) & (D > 0)
        assert pos.sum() > 100 and np.allclose(L[pos], np.log10(D[pos])), "要是微分的 log₁₀"
        neg = np.isfinite(D) & ~(D > 0)
        im = next(im for ax in f_.axes for im in ax.images)
        assert not neg.any() or np.allclose(L[neg], im.get_clim()[0]), "取不了 log 的格子要是最低的顏色，不是留白"
        # 色階下限 = 雜訊的 3σ（已知答案）：超導區整片最低的顏色，轉變和正常態的顏色範圍不變
        from .analysis2d._common import noise_floor
        rng = np.random.default_rng(5)
        S_ = np.full((60, 200), 80.0) + rng.normal(0, 2.0, (60, 200))
        S_[:, 70:130] -= 80.0
        lim = (np.log10(0.05), np.log10(85))
        (lo, hi), s3 = noise_floor(S_, lim)
        assert abs(s3 - 6.0) < 0.6 and abs(lo - np.log10(s3)) < 1e-9 and hi == lim[1], (lo, hi, s3)
        assert (np.log10(np.abs(S_[:, 70:130])) <= lo).mean() > 0.99 and (np.log10(np.abs(S_[:, :70])) > lo).all()
        assert noise_floor(np.abs(S_), lim) == (lim, None), "沒有負的（看不出雜訊多大）：不動"
        chk = images(draw(dmap, ids, [], log=True)[0])[0]
        assert np.allclose(L, chk, equal_nan=True), "log₁₀ 按鈕和「色階用 log10」要是同一張圖"
        Z, LZ = images(draw(zmap, ids, [])[0])[0], images(draw(zmap, ids, LOG)[0])[0]
        ok = np.isfinite(Z) & (np.abs(Z) > 0)
        gap = LZ[ok] - np.log10(np.abs(Z[ok]))
        assert np.ptp(gap) < 1e-6 and abs(gap.mean() - round(gap.mean())) < 1e-6, "沒有微分的要是 log₁₀|V|（差一個單位的次方）"
        # 資料處理裡自己排成 log → 微分：換成微分 → log
        a1 = next(a for a in reg["1D"] if a.func.__module__.endswith(".curve"))
        st, kind, _o = LO.split(a1, LOG + [{"key": "deriv", "on": True}])
        assert [x["key"] for x in st] == ["deriv", "log"] and kind == LO.KEEP, st
        assert PL.QUICK_RANK[-1] == "log"
    finally:
        TMP.remove(d)
    assert min(n.values()) >= 2, n
    return f"量測值取 log {n[LO.KEEP]} 個、微分完才取 {n[LO.AFTER]} 個、不取 {n[LO.DROP]} 個"


def check_which_side():
    """v2.161.0（使用者 2026-12-26「負電流沒有變化…要能判斷實驗的目的」）：自動看哪一邊的電流隨 B 有變化。
    已知答案：編的 V(B, I)，正負兩邊的 Ic(B) 各自指定。只能在真的只有一邊在變時收掉另一邊；分不清楚一律兩邊都畫。"""
    from matplotlib.figure import Figure
    from .core import measurement as M, sides as SD
    from .core.registry import defaults_for, load_analyses

    def make(icp, icn, noise=1e-7, nI=201, nB=81, jit=0.0, seed=0, offs=0.0):
        rng = np.random.default_rng(seed)
        B, I = np.linspace(-1, 1, nB), np.linspace(-6e-6, 6e-6, nI)
        V = np.zeros((nB, nI))
        for k, b in enumerate(B):
            ic = np.where(I > 0, icp(b) * (1 + jit * rng.normal()), icn(b) * (1 + jit * rng.normal()))
            V[k] = np.sign(I) * 85 * np.sqrt(np.maximum(I ** 2 - ic ** 2, 0)) + offs * rng.normal()
        return np.tile(B[:, None] * 1e-3, (1, nI)), np.tile(I, (nB, 1)), V + rng.normal(0, noise, V.shape)
    fr = lambda A: (lambda b: A * abs(np.sinc(b / 0.35)) + 1.5e-7)      # noqa: E731
    flat = lambda c: (lambda b: c)      # noqa: E731
    weak = lambda d: (lambda b: 1.2e-6 - d * abs(b))      # noqa: E731
    cases = [("pos", fr(3.8e-6), flat(1.2e-6), {}), ("pos", fr(3.8e-6), flat(2.2e-6), dict(jit=0.03)), ("neg", flat(1.2e-6), fr(3.8e-6), {}),
             ("pos", fr(3.8e-6), flat(1.2e-6), dict(noise=1e-6)), ("pos", fr(3.8e-6), flat(1.2e-6), dict(offs=5e-6)),
             ("pos", fr(3.8e-6), flat(1.2e-6), dict(nI=61, nB=31)), ("both", fr(3.8e-6), fr(3.8e-6), {}), ("both", fr(3.8e-6), fr(2.6e-6), {}),
             ("both", fr(3.8e-6), weak(3e-7), {}), ("both", fr(3.8e-6), weak(3e-7), dict(noise=1e-6)), ("both", flat(2e-6), flat(2e-6), {}),
             ("both", fr(3.8e-6), flat(1.2e-6), dict(noise=3e-6))]
    for k, (want, p_, n_, kw) in enumerate(cases):
        for seed in range(3):
            _B, F, V = make(p_, n_, seed=seed, **kw)
            got = SD.judge(F, V)
            assert got["show"] == want, (k, seed, want, got)
            assert SD.judge(F[:, ::-1], V[:, ::-1])["show"] == want, "從 + 掃到 − 也要一樣"
    _B, F, V = make(fr(3.8e-6), flat(1.2e-6))
    D = np.gradient(V, axis=1)
    assert SD.judge(F, D, is_deriv=True)["show"] == "pos", "lock-in 直接量的 dV/dI"
    assert SD.judge(np.abs(F), V) is None, "只掃一個方向：不用判斷"

    class It:
        def __init__(self, m):
            self.run_id, self.label, self.color, self.T, self.steps, self._m = 1, "run 1", "C0", 2.0, [], m
            self.info = type("I", (), dict(exp_name="IV vs B", mode_short="B⊥×I→V"))()

        def map2d(self):
            return self._m
    reg = {a.func.__name__: a for a in load_analyses()["2D"]}
    for neg, want in ((flat(1.2e-6), "pos"), (fr(3.8e-6), "both")):
        S, F, V = make(fr(3.8e-6), neg)
        it = It(M.Map2D(M.Axis("y_field", "T", S), M.Axis("appl_current", "A", F), M.Axis("meas", "V", V), "current_bias"))
        for name in ("derivative_map", "value_map"):
            a = reg[name]
            p = defaults_for(a, [it])
            f = Figure()
            r = a.func(f, [it], p)
            lo = f.axes[0].get_ylim()[0]
            assert (lo == 0) == (want == "pos") and "自動判斷" in r.text, (name, want, lo, r.text)
            assert any(t == "兩邊都畫" for t, _c in r.actions) == (want == "pos"), r.actions
            for v_, ok in ((SD.BOTH, lambda x: x[0] < 0 < x[1]), (SD.NEG, lambda x: x[0] < 0 == x[1]), (True, lambda x: x[0] == 0 < x[1])):
                f = Figure()
                a.func(f, [it], dict(p, positive_only=v_))
                assert ok(f.axes[0].get_ylim()), (name, v_, f.axes[0].get_ylim())
            r = a.func(Figure(), [it], dict(p, positive_only=SD.BOTH))
            assert any("自動判斷" in t for t, _c in r.actions) == (want == "pos"), "選了兩邊要能一鍵回到自動"
            f = Figure()
            a.func(f, [it], dict(p, positive_only=SD.POS, swap=True))
            assert f.axes[0].get_xlim()[0] == 0, "X、Y 對調：收 X 軸"
    q = next(q for q in reg["derivative_map"].params if q.key == "positive_only")
    assert q.restore("True") == SD.POS and q.restore("False") == SD.AUTO, "以前勾過的設定要接得起來"
    return f"{len(cases)} 種 × 3 次全部判斷對；反方向掃、lock-in、X／Y 對調、舊設定都對"


def check_side_symmetry():
    """v2.162.0：兩邊都有變化 → 對稱／差固定的量／B → −B 才對稱／不對稱；算 Ic 的功能提示平的那邊；1D 溫度系列也判斷畫哪一邊。
    已知答案：編的 V(B, I)，兩邊的 Ic 和電流原點各自指定。說不準的（Ic 每次亂跳、差很小、雜訊大）不能說成對稱或不對稱。"""
    from matplotlib.figure import Figure
    from .core import measurement as M, sides as SD
    from .core.registry import defaults_for, load_analyses

    def volt(I, icp, icn, rng, noise, jump=False):
        ic = np.where(I > 0, icp, icn)
        a = np.abs(I)
        return np.where(a > ic, np.sign(I) * 85 * (a if jump else np.sqrt(np.maximum(a ** 2 - ic ** 2, 0))), 0.0) + rng.normal(0, noise, len(I))

    def make(p_, n_, noise=1e-7, jit=0.0, off=0.0, jump=False, seed=0):
        rng = np.random.default_rng(seed)
        B, I = np.linspace(-1, 1, 81), np.linspace(-6e-6, 6e-6, 201)
        V = np.array([volt(I - off, p_(b) * (1 + jit * rng.normal()), n_(b) * (1 + jit * rng.normal()), rng, noise, jump) for b in B])
        return np.tile(B[:, None] * 1e-3, (1, 201)), np.tile(I, (81, 1)), V
    fr = lambda A, s=0.0: (lambda b: A * abs(np.sinc((b + s) / 0.35)) + 1.5e-7)      # noqa: E731
    cases = [("same", fr(3.8e-6), fr(3.8e-6), {}), ("same", fr(3.8e-6), fr(3.8e-6), dict(noise=1e-6)), ("same", fr(3.8e-6), fr(3.8e-6), dict(jump=True)),
             ("offset", fr(3.8e-6), fr(3.8e-6), dict(off=2e-7)), ("offset", fr(3.8e-6), fr(3.8e-6), dict(off=3e-7, jump=True)),
             ("bflip", fr(3.8e-6, 0.05), fr(3.8e-6, -0.05), {}), ("diff", fr(3.8e-6), fr(3.6e-6), {}), ("diff", fr(3.8e-6), fr(2.6e-6), {}),
             ("diff", fr(3.8e-6), fr(3e-6), dict(jit=0.03)), (None, fr(3.8e-6), fr(3.8e-6), dict(jit=0.06)), (None, fr(3.8e-6), fr(3.61e-6), dict(jump=True))]
    for k, (want, p_, n_, kw) in enumerate(cases):
        for seed in range(3):
            S, F, V = make(p_, n_, seed=seed, **kw)
            got = SD.judge(F, V, slow=S[:, 0])
            s = got.get("sym")
            assert got["show"] == "both" and (s and s["kind"]) == want, (k, seed, want, got)
            if want == "offset":
                assert abs(s["shift"] - kw["off"]) < 0.5 * s["step"], (s, kw)

    class It:
        def __init__(self, run, T=2.0, m=None, c=None):
            self.run_id, self.label, self.color, self.T, self.steps, self._m, self._c = run, f"run {run}", "C0", T, [], m, c
            self.info = type("I", (), dict(exp_name="IV vs B", mode_short="B⊥×I→V", run_id=run))()

        def map2d(self):
            return self._m

        def curve(self):
            return self._c
    mp = lambda p_, n_: It(1, m=M.Map2D(*(lambda q: (M.Axis("y_field", "T", q[0]), M.Axis("appl_current", "A", q[1]), M.Axis("meas", "V", q[2])))(      # noqa: E731
        make(p_, n_)), "current_bias"))
    reg = {a.func.__name__: a for lst in load_analyses().values() for a in lst}
    for name in ("switching", "ic_edges"):
        a = reg[name]
        for it, word in ((mp(fr(3.8e-6), lambda b: 1.2e-6), "I < 0 那一邊不隨"), (mp(fr(3.8e-6), fr(2.6e-6)), "兩邊不對稱"), (mp(fr(3.8e-6), fr(3.8e-6)), "兩邊對稱")):
            r = a.func(Figure(), [it], defaults_for(a, [it]))
            assert word in r.text, (name, word, r.text[-400:])
    it = mp(fr(3.8e-6), fr(2.6e-6))
    r = reg["derivative_map"].func(Figure(), [it], defaults_for(reg["derivative_map"], [it]))
    assert "兩邊都畫" in r.text and "兩邊不對稱" in r.text, r.text

    def series(neg, Ts, seed=0, back=False):
        rng = np.random.default_rng(seed)
        out = []
        for k, T in enumerate(Ts):
            I = np.linspace(-6e-6, 6e-6, 201 + 2 * k)          # 每一筆的電流點不一樣
            ic = 3.8e-6 * np.sqrt(max(0.0, 1 - (T / 9) ** 2))
            I = np.r_[I, I[::-1]] if back else I
            V = volt(I, ic, neg(T, ic), rng, 1e-7)
            out.append(It(k + 1, T, c=M.Curve(M.Axis("appl_current", "A", I), M.Axis("meas", "V", V), "current_bias")))
        return out
    T8, T5 = (1, 2, 3, 4, 5, 6, 7, 8), (1, 3, 5, 7, 8)
    flat, same = (lambda T, ic: 1.2e-6), (lambda T, ic: ic)      # noqa: E731
    for its, want in ((series(flat, T8), "pos"), (series(flat, T8[::-1], back=True), "pos"), (series(same, T8), "both"), (series(flat, T5), "both"),
                      (series(lambda T, ic: 1.2e-6 - 5e-8 * T, T8), "both")):
        assert SD.choose_1d(SD.AUTO, its, [i.curve() for i in its])[0] == want, (want, len(its))
    its = series(flat, T8)
    for name in ("curve", "derivative", "curve_and_derivative"):
        a = reg[name]
        p, f = defaults_for(a, its), Figure()
        r = a.func(f, its, p)
        assert f.axes[0].get_xlim()[0] == 0 and "只有 I > 0 會隨溫度變" in r.text and r.actions[0][0] == "兩邊都畫", (name, r.text[-200:])
        f2 = Figure()
        r2 = a.func(f2, its, dict(p, positive_only=SD.BOTH))
        assert f2.axes[0].get_xlim()[0] < 0 and "自動判斷" in r2.actions[0][0], name
        n_ = lambda f_: [len(ln.get_xdata()) for ln in f_.axes[0].get_lines()]      # noqa: E731
        assert n_(f) == n_(f2) and [len(v[1]) for v in (r.export or {}).values()] == [len(v[1]) for v in (r2.export or {}).values()], "只改顯示範圍，數字、匯出不能少"
    # 判斷錯了、使用者自己改：只改那一筆，別筆照樣自動；存檔、讀回一樣；看不懂的略過
    keep = SD.to_store()
    try:
        SD.load_store(None)
        a = reg["derivative_map"]
        one, two = mp(fr(3.8e-6), lambda b: 1.2e-6), mp(fr(3.8e-6), lambda b: 1.2e-6)
        two.run_id = 2
        draw = lambda it_: (lambda f_: (a.func(f_, [it_], defaults_for(a, [it_])), f_.axes[0].get_ylim()))(Figure())      # noqa: E731
        SD.set_fix("side", [1], "both")
        (r1, y1), (r2, y2) = draw(one), draw(two)
        assert y1[0] < 0 and "你設定的：兩邊都畫（自動判斷是只畫 I > 0）" in r1.text and r1.actions[0][0] == "回到自動判斷", (y1, r1.text)
        assert y2[0] == 0 and [t for t, _c in r2.actions][:2] == ["兩邊都畫", "✎ 判斷錯了…"], "別筆照樣自動"
        r = reg["switching"].func(Figure(), [one], defaults_for(reg["switching"], [one]))
        assert "那一邊不隨" not in r.text and any(t == "✎ 判斷錯了…" for t, _c in r.actions), "改過之後，算 Ic 的功能也不再說那邊是平的"
        SD.set_fix("side", [1], "neg")
        assert draw(one)[1][1] == 0
        SD.set_fix("side", [1], None)
        assert draw(one)[1][0] == 0 and not SD.to_store(), "回到自動"
        both = mp(fr(3.8e-6), fr(2.6e-6))
        for v_, word, no in (("same", "兩邊對稱（你設定的）", "不對稱"), ("none", "兩邊都畫", "對稱"), ("diff", "兩邊不對稱（你設定的）", "retrapping")):
            SD.set_fix("sym", [1], v_)
            t_ = draw(both)[0].text
            assert word in t_ and no not in t_, (v_, t_)
        SD.set_fix("side", [i.run_id for i in its][:6], "both")
        assert SD.choose_1d(SD.AUTO, its, [i.curve() for i in its])[0] == "both", "8 筆裡 6 筆改過：照改的"
        st = json.loads(json.dumps(SD.to_store()))
        SD.load_store(dict(st, sym={"1": "亂寫", "x": "same"}))
        assert SD.to_store() == {"side": st["side"]}
    finally:
        SD.load_store(keep)
    return f"{len(cases)} 種 × 3 次都對；Ic 的提示、1D 溫度系列（至少 6 筆）都對；判斷錯了可以逐筆改"


def check_auto_threshold():
    """v2.163.0：電壓門檻自動定（以前固定 0.5 mV，正常態電壓 0.5～1 mV 的 Ic 會差一倍以上）、不可信的結果卡要標出來。
    已知答案：編的 Ic(B)，四種大小的訊號 × 有沒有背景電阻 × 尖／圓的轉折，自動門檻的誤差中位數都要 ≤ 15 %。"""
    from matplotlib.figure import Figure
    from .analysis2d import _common as C
    from .core import measurement as M
    from .core.registry import defaults_for, load_analyses
    reg = {a.func.__name__: a for lst in load_analyses().values() for a in lst}

    class It:
        def __init__(self, I, V, B=None):
            S = np.tile(np.linspace(-1e-3, 1e-3, len(I))[:, None] if B is None else B[:, None], (1, I.shape[1]))
            self.run_id, self.label, self.color, self.T, self.steps = 1, "run 1", "C0", 2.0, []
            self._m = M.Map2D(M.Axis("y_field", "T", S), M.Axis("appl_current", "A", I), M.Axis("meas", "V", V), "current_bias")
            self.info = type("I", (), dict(exp_name="IV vs B", mode_short="B⊥×I→V"))()

        def map2d(self):
            return self._m

    def make(R, Ic0, top, noise=2e-3, wid=0.0, bg=0.0, seed=1):
        rng = np.random.default_rng(seed)
        B, x = np.linspace(-1, 1, 81), np.linspace(-top, top, 241)
        ic = (Ic0 * np.abs(np.sinc(B / 0.35)) + 0.03 * Ic0)[:, None]
        a = np.abs(x)[None]
        V = np.sign(x) * R * (np.sqrt(np.maximum(a ** 2 - ic ** 2, 0)) if not wid else wid * Ic0 * np.log1p(np.exp((a - ic) / (wid * Ic0))))
        return np.tile(x, (81, 1)), V + bg * R * x + rng.normal(0, noise * R * top, (81, 241)), ic[:, 0]
    worst, old = 0.0, 0.0
    for R, Ic0, top in ((85, 3.8e-6, 6e-6), (500, 5e-6, 1e-5), (200, 1e-7, 1.5e-7), (2000, 3e-7, 6e-7)):
        for bg in (0.0, 0.2):
            for wid, noise in ((0.0, 2e-3), (0.05, 1e-2), (0.15, 2e-3)):
                I, V, ic = make(R, Ic0, top, noise, wid, bg)
                thr, V2, got = C.resolve_threshold(0, I, V)
                assert got and abs(got["R"] / R - bg) < 0.05, (R, bg, wid, got)          # 圓的轉折低電流本來就有一點斜率
                e = float(np.nanmedian(np.abs(C.ic_rows(I, V2, C.IC_METHODS[0], thr)[0] - ic))) / ic.max()
                worst = max(worst, e)
                assert e <= 0.15, (R, Ic0, bg, wid, e)
                with np.errstate(all="ignore"):
                    e0 = np.abs(C.ic_rows(I, V, C.IC_METHODS[0], 5e-4)[0] - ic)
                old = max(old, float(np.nanmedian(e0)) / ic.max() if np.isfinite(e0).any() else 0.0)
    assert old > 0.5, "這組假資料要能看出以前的問題"
    # 串聯電阻很大、切換只跳幾 μV（以前要靠斜率法補救）；整張都是正常態：不能說找到 Ic
    rng = np.random.default_rng(11)
    B2, I2 = np.meshgrid(np.linspace(-800e-6, 800e-6, 161), np.linspace(0, 220e-9, 100), indexing="ij")
    ic2 = 160e-9 * np.clip(1 - np.abs(B2 - 50e-6) / 900e-6, 0.05, None)
    V = 640 * I2 + np.where(I2 > ic2, 6e-6 + 30 * (I2 - ic2), 0) + rng.normal(0, 0.15e-6, I2.shape)
    b0, pk, _ic = C.find_B0(B2, I2, V, 0)
    assert abs(b0 - 50e-6) < 15e-6 and abs(pk - 160e-9) < 6e-9, (b0, pk)
    flat = C.auto_threshold(I2, 500 * I2 + rng.normal(0, 0.15e-6, I2.shape))
    assert flat["ohmic"] and not flat["R"], flat
    # 結果卡：可信的不標；門檻固定太高、擬合不起來的標出來（真正的 Ic 3.9 μA，0.5 mV 會說 5.9 μA）
    a = reg["switching"]
    I, V, ic = make(85, 3.8e-6, 6e-6)
    p = defaults_for(a, [It(I, V)])
    assert p["thr"] == 0, "預設要是自動"
    r = a.func(Figure(), [It(I, V)], p)
    assert not r.doubt and "門檻 自動" in r.text and abs(float(r.cards[0][1].split()[0]) - 3.9) < 0.2, (r.doubt, r.cards)
    r = a.func(Figure(), [It(I, V)], dict(p, thr=0.5))
    assert "太高" in r.doubt["Ic+ 最大"] and "背景電阻" not in r.text, ("沒有背景電阻，原因要說對", r.doubt)
    assert "Ic+ 最大" in r.doubt and "ΔB" in r.doubt and any(t == "門檻改成自動" for t, _c in r.actions), (r.doubt, r.actions)
    I, V, ic = make(85, 3.8e-6, 6e-6, bg=0.2)
    r = a.func(Figure(), [It(I, V)], p)
    assert not r.doubt and "共同的背景 R" in r.text and "扣掉背景再用門檻" not in [t for t, _c in r.actions], (r.doubt, r.text[:200])
    r = a.func(Figure(), [It(I2, 500 * I2 + rng.normal(0, 0.15e-6, I2.shape))], p)
    assert r.doubt or not r.cards, ("整張都是正常態，不能當成 Ic", r.cards, r.doubt)
    for name in ("ic_overlay", "dynes_fulton", "ic_vs_gate"):
        q = next(q for q in reg[name].params if q.key in ("thr", "thr_uV"))
        assert q.default == 0 and "0 = 自動" in q.label, name
    return f"24 種假資料：自動門檻最差 {worst:.0%}（以前固定 0.5 mV 最差 {old:.0%}）；不可信的結果卡會標"


def check_rounded_ic():
    """v2.164.0：溫度讓轉折變圓時，「扣掉熱擾動」要算回沒有熱擾動的 Ic；模型對不上的資料不硬給數字，照電壓門檻。
    已知答案：編的資料用另一種算法（Ivanchenko–Zil'berman 積分）產生，不是用擬合裡的連分數，兩邊不會一起錯。"""
    from matplotlib.figure import Figure
    from scipy.special import i0e
    from .analysis2d import _common as C, rounded as Q
    from .core import measurement as M
    from .core.registry import defaults_for, load_analyses
    reg = {a.func.__name__: a for lst in load_analyses().values() for a in lst}
    u = np.linspace(0, 1, 1501)
    th, w = 2 * np.pi * u ** 4, 8 * np.pi * u ** 3

    def integral(i, g):                                    # v(i) 的積分解；θ 靠近 0 的地方取密一點
        i = np.atleast_1d(np.asarray(i, float))[:, None]
        s = g * np.sin(th / 2)[None]
        f = i0e(s) * np.exp(s - g * i * th[None] / 2) * w[None]
        area = ((f[:, 1:] + f[:, :-1]) / 2 * np.diff(u)[None]).sum(1)
        return (2 / g) * (1 - np.exp(-np.pi * g * i[:, 0])) / area
    for g in (1.0, 10.0, 100.0):
        x = np.array([0.5, 0.9, 1.1, 1.5, 3.0])
        assert np.allclose(Q.ah_voltage(x, g), integral(x, g), atol=2e-4), (g, Q.ah_voltage(x, g), integral(x, g))
    assert np.allclose(Q.ah_voltage(np.array([1.2, 2.0]), 3000.0), np.sqrt(np.array([1.2, 2.0]) ** 2 - 1), atol=2e-3), "溫度很低 = 一般的 RSJ"

    class It:
        def __init__(self, I, V):
            S = np.tile(np.linspace(-1e-3, 1e-3, len(I))[:, None], (1, I.shape[1]))
            self.run_id, self.label, self.color, self.T, self.steps = 1, "run 1", "C0", 2.0, []
            self._m = M.Map2D(M.Axis("y_field", "T", S), M.Axis("appl_current", "A", I), M.Axis("meas", "V", V), "current_bias")
            self.info = type("I", (), dict(exp_name="IV vs B", mode_short="B⊥×I→V"))()

        def map2d(self):
            return self._m

    def make(kind, par=0.0, noise=2e-3, bg=0.0, minus=1.0, R=85.0, Ic0=3.8e-6, top=6e-6):
        rng = np.random.default_rng(3)
        x = np.linspace(-top, top, 161)
        ic, V = Ic0 * np.abs(np.sinc(np.linspace(-1, 1, 41) / 0.35)) + 0.05 * Ic0, []
        for c0 in ic:
            c = np.where(x >= 0, c0, minus * c0)
            a = np.abs(x)
            if kind == "heat":
                v = np.zeros(len(x))
                for m in (x > 0, x < 0):
                    v[m] = c[m][0] * integral(a[m] / c[m][0], par * c[m][0] / Ic0)
            else:
                v = {"jump": np.where(a > c, a, 0), "rsj": np.sqrt(np.maximum(a * a - c * c, 0)),
                     "soft": 0.1 * Ic0 * np.log1p(np.exp((a - c) / (0.1 * Ic0)))}[kind]
            V.append(np.sign(x) * R * v)
        V = np.array(V)
        return np.tile(x, (41, 1)), V + bg * R * x + rng.normal(0, noise * R * top, V.shape), ic
    a = reg["switching"]
    worst, before = 0.0, 0.0
    for par, noise, bg, minus in ((100, 2e-3, 0, 1), (30, 1e-2, 0.1, 1), (10, 2e-3, 0.1, 0.8), (5, 2e-3, 0, 1)):
        I, V, ic = make("heat", par, noise, bg, minus)
        thr, V2, _g = C.resolve_threshold(0, I, V)
        p, n = C.ic_rows(I, V2, C.IC_METHODS[0], thr)
        f = C.thermal_rows(C.IC_THERMAL, I, V, p)
        e = [float(np.nanmedian(np.abs(q - t))) / ic.max() for q, t in ((f["p"], ic), (f["n"], minus * ic))]
        assert f["ok"] and max(e) <= 0.02 and abs(f["gamma"] / (par * ic.max() / 3.8e-6) - 1) < 0.15, (par, noise, bg, e, f["gamma"], f["misfit"])
        worst, before = max(worst, *e), max(before, abs(float(np.nanmax(p)) / ic.max() - 1))
        assert np.allclose(Q.curve(f, 20, I[20]), V[20], atol=6 * noise * 85 * 6e-6), "右下那條紅線要和量到的合"
        if par <= 30:
            assert C.is_rounded(I, V2, p) >= C.ROUND_MIN, par
    assert before > 0.15, "這組假資料要圓到門檻真的會少算"
    for kind in ("jump", "soft"):                          # 不是熱擾動：不硬給數字
        I, V, ic = make(kind)
        thr, V2, _g = C.resolve_threshold(0, I, V)
        p, _n = C.ic_rows(I, V2, C.IC_METHODS[0], thr)
        assert not C.thermal_rows(C.IC_THERMAL, I, V, p)["ok"], kind
        r = a.func(Figure(), [It(I, V)], dict(defaults_for(a, [It(I, V)]), ic_method=C.IC_THERMAL))
        r0 = a.func(Figure(), [It(I, V)], defaults_for(a, [It(I, V)]))
        assert "模型對不上" in r.text and r.cards == r0.cards, (kind, "要和電壓門檻一樣", r.cards, r0.cards)
    for kind in ("jump", "rsj"):
        I, V, ic = make(kind)
        thr, V2, _g = C.resolve_threshold(0, I, V)
        assert C.is_rounded(I, V2, C.ic_rows(I, V2, C.IC_METHODS[0], thr)[0]) < C.ROUND_MIN, (kind, "尖的轉折不要提示")
    # 頁面：圓的才提示、按了就換方法；三個共用的頁面都認得；只掃正電流也行
    I, V, ic = make("heat", 10)
    its, p = [It(I, V)], defaults_for(a, [It(I, V)])
    r = a.func(Figure(), its, p)
    assert "轉折是圓的" in r.text and "扣掉熱擾動" in [t for t, _c in r.actions], r.text
    r = a.func(Figure(), its, dict(p, ic_method=C.IC_THERMAL))
    got = float(r.cards[0][1].split()[0]) * 1e-6
    assert abs(got / ic.max() - 1) < 0.03 and not r.doubt and "熱擾動相當於" in r.text and "樣品溫度 2 K" in r.text, (r.cards, r.doubt, r.text)
    assert "回到電壓門檻" in [t for t, _c in r.actions] and "扣掉熱擾動" not in [t for t, _c in r.actions], r.actions
    half = I[0] >= 0
    one = a.func(Figure(), [It(I[:, half], V[:, half])], dict(p, ic_method=C.IC_THERMAL, negative=False))
    assert abs(float(one.cards[0][1].split()[0]) * 1e-6 / ic.max() - 1) < 0.03, one.cards
    for name in ("ic_overlay", "dynes_fulton"):
        t = reg[name].func(Figure(), its, dict(defaults_for(reg[name], its), ic_method=C.IC_THERMAL, df_period="0.35")).text
        assert "熱擾動相當於" in t, (name, t)
    return f"4 種熱擾動的資料：誤差最差 {worst:.1%}（電壓門檻少算到 {before:.0%}）；跳躍式、別種圓法不硬給數字"


def check_mirror():
    """v2.164.0（使用者 2026-12-26「把橘色翻成正的再對 0 鏡像，畫在一起，用顏色區分」）：正負對折。
    已知答案：編的 IV，正邊 300 μA、負邊 240 μA 起跳；同一筆、兩筆、來回掃、dV/dI、零點沒對準都要對。"""
    from matplotlib.figure import Figure
    from .analysis1d import mirror as MR
    from .analysis1d import curve as C1
    from .core.db import Dataset, RunInfo
    from .core.registry import Item, load_analyses, defaults_for
    a = next(x for lst in load_analyses().values() for x in lst if x.name == MR.NAME)
    rng = np.random.default_rng(4)

    def volt(I, up=300e-6, dn=240e-6):
        c = np.where(I >= 0, up, dn)
        return np.sign(I) * np.where(np.abs(I) > c, 0.3e-3 + 6.0 * (np.abs(I) - c), 0.0)

    def item(run, I, color="C0", V=None, unit="V", name="IV, T_2K"):
        units = {"appl_current": "A", "meas": unit}
        V = volt(I) + rng.normal(0, 1e-6, len(I)) if V is None else V
        info = RunInfo(run_id=run, exp_id=1, exp_name=name, sample_name="", kind="IV", parameters=list(units), n_points=len(I), start="",
                       duration_s=1.0, T_K=2.0, measured=["meas"], units=units, mode="current_bias", setpoints=["appl_current"], guid=f"m-{run}")
        return Item(Dataset(run_id=run, info=info, data={"appl_current": I, "meas": V}, units=units, dependents=["meas"],
                            setpoints=["appl_current"]), f"2 K ({run})", color)
    up, dn = np.linspace(0, 6e-4, 601), np.linspace(0, -6e-4, 601)
    full = np.linspace(-6e-4, 6e-4, 1201)
    p = defaults_for(a, [item(1, up)])

    def go(its, **kw):
        fig = Figure()
        return fig, a.func(fig, its, dict(p, **kw))
    num = lambda r: [float(v.split()[0]) for _n, v in r.cards[:3]]      # noqa: E731
    for its, word in (([item(1, up), item(2, dn, "C1")], "都是往外掃"), ([item(3, full), item(4, full[::-1], "C1")], "都是往外掃"),
                      ([item(5, np.r_[up, up[::-1], dn, dn[::-1]])], "都是往外掃"), ([item(6, full)], "一邊往外掃、一邊往回掃")):
        fig, r = go(its)
        got = num(r)
        assert abs(got[0] - 300) <= 2 and abs(got[1] - 240) <= 2 and abs(got[2] - 60) <= 3 and word in r.text, (word, r.cards, r.text)
        ln = [x for x in fig.axes[0].lines if len(x.get_xdata()) > 50]
        assert len(ln) == 2 and ln[0].get_color() != ln[1].get_color(), "兩條要用不同顏色"
        for x in ln:                                         # 翻過來的每一點都要落在原本的曲線上（繞原點 180 度）
            X, Y = np.asarray(x.get_xdata(), float) * 1e-6, np.asarray(x.get_ydata(), float) * 1e-3
            neg = "翻過來" in x.get_label()
            want = np.abs(volt(-X if neg else X))
            far = np.abs(X - (240e-6 if neg else 300e-6)) > 3e-6
            assert X.min() >= 0 and np.allclose(Y[far], want[far], atol=8e-6), x.get_label()
    # 兩邊一樣：不能說有差；零點沒對準：提醒、減掉之後疊得起來
    _f, r = go([item(1, full, V=volt(full, 300e-6, 300e-6))])
    assert "分不出來" in r.text and "η" not in [n for n, _v in r.cards], r.text
    _f, r = go([item(1, up, V=volt(up) + 1e-4), item(2, dn, V=volt(dn) + 1e-4)])
    assert "I = 0 的電壓差" in r.text and [t for t, _c in r.actions] == ["兩條都從 0 開始"], r.text
    f, r = go([item(1, up, V=volt(up) + 1e-4), item(2, dn, V=volt(dn) + 1e-4)], zero=True, mirror_diff=True)
    d = np.asarray(f.axes[1].lines[0].get_ydata(), float)
    assert abs(d[:100]).max() < 0.01 and not r.actions and len(f.axes) == 2, "減掉零點之後平台要疊在一起"
    # dV/dI（偶函數）：只有 X 翻
    f, r = go([item(1, full, V=5.0 + 3.0 * np.abs(full) / 6e-4, unit="Ω")])
    assert "Y 不變號" in r.text and all(np.nanmin(x.get_ydata()) > 0 for x in f.axes[0].lines), r.text
    # 溫度、磁場不一樣的不配對；只有一半：說要選什麼；曲線頁有一鍵
    _f, r = go([item(1, up, name="IV, T_2K, By_1mT"), item(2, dn, name="IV, T_2K, By_2mT")])
    assert "沒有配到對的" in r.text and not r.cards, r.text
    _f, r = go([item(1, up)])
    assert "再選一筆負電流的" in r.text and not r.cards
    from .core.registry import defaults_for as _df
    cv = next(x for lst in load_analyses().values() for x in lst if x.func is C1.curve or x.name == "曲線（IV / VI）")
    acts = lambda its: [t for t, _c in cv.func(Figure(), its, _df(cv, its)).actions]      # noqa: E731
    assert "正負對折比較" in acts([item(1, up), item(2, dn)]) and "正負對折比較" not in acts([item(1, up)])
    return "同一筆、兩筆、來回掃、dV/dI、零點沒對準都對；差不到兩格的不硬說有差"


def check_ic_trace():
    """v2.165.0（使用者 2026-12-27「把隨著磁場會變化的 Ic 描出來，都畫成正的電流疊在一起；照原始數據描、照微分後的描」）。
    已知答案：編的圖，Ic(B) 是歪的山、中間掉一格；另外有兩條更亮、不隨磁場變的橫線；離中心越遠跳得越小；每一條的零點不一樣。"""
    from matplotlib.figure import Figure
    from .analysis2d import ic_trace as T
    from .core import measurement as M, ridge as RD
    from .core.registry import defaults_for, load_analyses
    a = next(x for lst in load_analyses().values() for x in lst if x.name == T.NAME)
    rng, B0 = np.random.default_rng(5), 0.5

    def ic(b):
        return 70 + 170 * np.exp(-((b + 2.4) / 4.2) ** 2) - 45 * ((b > -0.6) & (b < 0.4))

    class It:
        def __init__(self, run, side, icf=ic, lines=((300, 420), (340, 500)), jump=None, noise=2.0, Rs=0.0, n=151, nb=121, T_K=2.1, lock=False):
            B, g = np.linspace(-8, 8, nb), np.linspace(0, 600, n)
            rows, self.truth = [], []
            for b in B:
                q = b if side >= 0 else 2 * B0 - b
                half = []
                for sg in ((1, -1) if side == 0 else (side,)):
                    qq = b if sg > 0 else 2 * B0 - b
                    c = float(icf(qq))
                    j = jump if jump is not None else 120 * np.exp(-((qq + 2.4) / 4.5) ** 2)
                    v = np.where(g > c, j + 1.2 * (g - c), 0) + sum(np.where(g > x, h, 0) for x, h in lines) + np.where(g > 340, 9 * (g - 340), 0) + Rs * g
                    if lock:
                        v = np.gradient(v, g)                    # 量到的是 dV/dI（Ω）
                    half.append((sg * g, v * (1 if lock else sg)))
                I = half[0][0] if side else np.concatenate([half[1][0][:0:-1], half[0][0]])
                v = half[0][1] if side else np.concatenate([half[1][1][:0:-1], half[0][1]])
                rows.append(v + rng.normal(0, noise, len(I)) * (0.05 if lock else 1) + (0 if lock else rng.normal(0, 15)))
                self.truth.append(float(icf(q)))
            self.truth = np.array(self.truth)
            self.run_id, self.label, self.color, self.T, self.steps = run, f"run {run}", "C1", T_K, []
            z = M.Axis("meas", "V", np.array(rows) * 1e-6)
            if lock:
                from .core.pipeline import ProcAxis
                z = ProcAxis("meas", "Ω", np.array(rows), sym_text="$dV/dI$", d_order=1, d_base_sym="V", d_base_unit="V")
            self._m = M.Map2D(M.Axis("y_field", "T", np.tile(B[:, None] * 1e-3, (1, len(I)))), M.Axis("appl_current", "A", np.tile(I * 1e-6, (nb, 1))), z, "current_bias")
            self.info = type("I", (), dict(exp_name="IV vs By", mode_short="B⊥×I→V", run_id=run))()

        def map2d(self):
            return self._m

    def go(its, **kw):
        f = Figure(figsize=(12, 7))
        return f, a.func(f, its, dict(defaults_for(a, its), **kw))

    def err(it, side=1, lock=False, **kw):
        t = T.trace(T.side_map(T.halves(it.map2d())[side], side, odd=not lock), lock, **kw)
        return t, {k: t[k] * 1e6 - it.truth for k in "dv"}
    # 兩種描法各自對答案；橫線認得出來、不會跳過去；雜訊大、線路有串聯電阻、穿過橫線、完全不隨磁場變
    up, dn = It(12, 1), It(13, -1)
    for it, side in ((up, 1), (dn, -1), (It(14, 1, Rs=0.3), 1), (It(15, 1, noise=5.0), 1)):
        t, e = err(it, side)
        ok = {k: np.isfinite(e[k]) for k in e}
        assert ok["d"].mean() > 0.5 and np.max(np.abs(e["d"][ok["d"]])) <= 8.1, ("dV/dI 的峰：差最多兩個電流點", ok["d"].mean(), np.max(np.abs(e["d"][ok["d"]])))
        assert ok["v"].mean() > 0.98 and np.median(np.abs(e["v"][ok["v"]])) <= 4.1, ("原始的 V：尾巴也描得到", ok["v"].mean(), np.median(np.abs(e["v"][ok["v"]])))
        assert len(t["bands"]) == 2 and abs(np.mean(t["bands"][0]) * 1e6 - 300) < 12 and abs(np.mean(t["bands"][1]) * 1e6 - 340) < 12, t["bands"]
        assert abs(t["Rs"] - (0.3 if it.run_id == 14 else 0)) < 0.03, ("串聯的電阻", t["Rs"])
    t, e = err(It(16, 1, icf=lambda b: 90 + 380 * np.exp(-((b + 1) / 4) ** 2), jump=300))
    top = np.isfinite(e["d"]) & (t["d"] > 360e-6)
    assert top.sum() > 15 and np.nanmax(np.abs(e["d"])) <= 8.1 and not np.any(t["v"] > 300e-6), ("比橫線高的那一段：dV/dI 描得過去，原始的 V 到橫線就停", top.sum())
    flat = It(17, 1, icf=lambda b: 200, jump=100)
    assert not np.isfinite(err(flat)[0]["d"]).any() and np.isfinite(err(flat, static=False, hi=280e-6)[1]["d"]).mean() > 0.95, \
        "完全不隨磁場變：預設不描；關掉「不理橫線」、只在那一段電流找就描得到"
    none = It(18, 1, icf=lambda b: 0, jump=0, lines=())
    none._m.z.values[:] = rng.normal(0, 2e-6, none._m.z.values.shape)
    t, _e = err(none)
    assert not np.isfinite(t["d"]).any() and not np.isfinite(t["v"]).any(), "只有雜訊：什麼都不能描出來"
    t, e = err(It(19, 1, n=601, nb=61))
    assert np.nanmax(np.abs(e["d"])) <= 2.6 and np.isfinite(e["d"]).mean() > 0.5, ("點很密：合起來找，回到原本的點上", np.nanmax(np.abs(e["d"])))
    t, e = err(It(20, 1, lock=True), lock=True)
    assert np.isfinite(e["d"]).mean() > 0.4 and np.nanmax(np.abs(e["d"])) <= 8.1, "lock-in 量到的 dV/dI 直接用"
    # 疊在一起、反過來、文字和 CSV
    f, r = go([up, dn])
    ov = [ax for ax in f.axes if ax.get_ylabel().startswith("Ic")]
    assert [ax.get_title() for ax in ov] == ["照 dV/dI 的峰", "照原始的 V"] and all("I < 0 翻成正的" in ax.get_legend().get_texts()[1].get_text() for ax in ov)
    assert all(np.nanmin(ln.get_ydata()) > 0 for ax in ov for ln in ax.get_lines()), "都畫成正的"
    cards = dict(r.cards)
    assert 140 <= abs(float(cards["差最多"].split()[0].replace("−", "-"))) <= 158 and abs(float(cards["中心 B₀"].split()[0]) - B0) < 0.1 and cards["磁場反過來差"].startswith("<"), r.cards
    assert r.text.count("反過來就疊得起來") == 2 and "不隨磁場變的橫線，沒有描" in r.text and "描到" in r.text, r.text
    head, tab = r.export["Ic"]
    assert len(head) == 7 and len(tab) == 121 and head[1] == "Ic+ dV/dI peak (uA)" and abs(np.nanmax(np.array(tab, float)[:, 1]) - 240) < 6, head
    assert not any("反過來" in t_.get_text() for t_ in ov[0].get_legend().get_texts()) and any(
        "反過來" in t_.get_text() for t_ in go([up, dn], tr_flip=True)[0].axes[0].get_legend().get_texts())
    f, r2 = go([It(21, 0)])
    assert dict(r2.cards)["中心 B₀"] and "正、負各一半" in r2.text and len([x for x in f.axes if x.get_title().startswith("I ")]) == 2, r2.text
    f, r1 = go([up])
    assert dict(r1.cards)["Ic⁺ 最大"] and "Ic_plus_run12" in r1.export and "反過來" not in r1.text, "只有一張也能描"
    many = go([up, dn, It(22, 1, T_K=3.0), It(23, -1, T_K=3.0)], tr_by=T.BY[1])
    assert len(many[0].axes[0].get_lines()) == 4 and "2 組（2.1 K ~ 3 K）" in many[1].text and "2.1 K  12 / 13" in many[1].text, "好幾個溫度一起疊"
    # v2.167.0：每個溫度一對——順序打亂也配得好；一個溫度一個顏色；下面是最大的 Ic、η 對溫度（已知答案）；沒配到的單邊也畫
    size, its = {1.6: 1.0, 2.1: 0.85, 2.6: 0.62, 3.1: 0.38}, []
    for k, (t_, s_) in enumerate(size.items()):
        for side in (1, -1):
            its.append(It(40 + 2 * k + (side < 0), side, icf=lambda b, s_=s_: ic(b) * s_ + 10, T_K=t_ * (1 + 0.004 * side)))
            its[-1].color = f"C{2 * k + (side < 0)}"
    f, r5 = go([its[5], *its[:5], its[7], its[6]])
    by = {ax.get_title(): ax for ax in f.axes}
    over = by["照 dV/dI 的峰（實線 I > 0、虛線 I < 0 翻成正的）"]
    assert [t_.get_text() for t_ in over.get_legend().get_texts()] == ["1.6 K", "2.1 K", "2.6 K", "3.1 K"], [t_.get_text() for t_ in over.get_legend().get_texts()]
    drawn = [(ln.get_color(), ln.get_linestyle()) for ln in over.get_lines()]
    assert [ls_ for _c, ls_ in drawn] == ["-", "--"] * 4 and len({c_ for c_, _l in drawn}) == 4 and all(drawn[k][0] == drawn[k + 1][0] for k in (0, 2, 4, 6)), \
        ("一個溫度一個顏色，實線正、虛線負", drawn)
    grey = [type("I", (), dict(color=(g_, g_, g_)))() for g_ in np.linspace(0, 1, 8)]                 # 漸層：取每一對的第一個，不會擠在一半
    assert T.group_colors([({"it": grey[2 * k]}, {"it": grey[2 * k + 1]}) for k in range(4)], grey) == [grey[2 * k].color for k in range(4)]
    top_of = max(np.nanmax(ln.get_ydata()) for ln in over.get_lines())
    assert over.get_ylim()[1] > 1.2 * top_of, "最上面留給橫排的圖例"
    top = by["最大的 Ic（照 dV/dI 的峰）"]
    want = np.array([max(ic(np.linspace(-8, 8, 121))) * s_ + 10 for s_ in size.values()])
    assert top.get_xlabel() == "T (K)" and all(np.max(np.abs(ln.get_ydata() - want)) <= 8.1 for ln in top.get_lines()), [ln.get_ydata() for ln in top.get_lines()]
    head, tab = r5.export["Ic_summary"]
    tab = [dict(zip(head[:2] + ["p", "n", "d+", "B+", "eta+", "d-", "B-", "eta-", "B0"], row)) for row in tab]
    assert [q["runs"] for q in tab] == ["40 / 41", "42 / 43", "44 / 45", "46 / 47"] and len(head) == 11, tab
    assert all(q["eta+"] > 30 and q["eta-"] < -30 and q["B+"] < B0 < q["B-"] and abs(q["B0"] - B0) < 0.15 for q in tab), ("正負不對稱跟著磁場換邊：兩邊各找一個", tab)
    assert r5.pick["ax"] is over and len(r5.pick["points"]) > 400 and go([up, dn])[1].actions[0][1] is T.open_all
    picked = []
    appx = type("A", (), dict(select_run_ids=lambda self, ids: picked.append(ids), status=lambda self, *k: picked.append(k[0])))()
    assert [t_ for t_, _f in r5.actions] == ["一個一個對照色圖"] and r5.actions[0][1](appx) is None and picked[0] == [40, 41] and picked[1].startswith("1.6 K："), picked
    f, r6 = go(its, tr_flip=True)
    assert any("電流、磁場都反過來" in ax.get_title() for ax in f.axes) and len({q[2] for q in r6.pick["points"] if "-" in q[2]}) == 0, "反過來畫的那條不能點（位置不是量到的）"
    # v2.168.0 選很多個溫度：背景先描好，重畫不用再描（不計時，數描了幾次）
    done, real = [], T._find
    T._find = lambda *k: (done.append(1), real(*k))[1]
    try:
        T._FOUND.clear()
        a.compute(its, defaults_for(a), lambda *k: None)
        warm = len(done)
        go(its)
        go(its, tr_flip=True, range=T.RANGES[1])
        assert warm == len(done) == 8, ("一張描一次", warm, len(done))
        go(its, tr_hi="150")
        assert len(done) == 16, "換了找的範圍要重描"
    finally:
        T._find = real
    # v2.168.0 加畫 Ic 對溫度的理論線（AB）：已知答案；只有低溫的定不出 Tc、鄰近效應的形狀不合要說；溫度不到四個就不給按鈕
    from .core import icfit
    Ts_, noise = np.array([1.6, 2.1, 2.6, 3.1, 3.6, 4.0]), np.array([1.01, 0.995, 1.0, 1.008, 0.99, 1.0])
    got = T.ab_fit(Ts_, icfit.ab_tunneling(Ts_, 250e-6, 4.4) * noise)
    assert abs(got["Tc"] - 4.4) < 0.05 and abs(got["Ic0"] - 250e-6) < 5e-6 and got["R2"] > 0.995 and not got["edge"], got
    slow, flat_ = T.ab_fit(Ts_, icfit.sns_diffusive(Ts_, 1e-3, 5.0, 0.8)), T.ab_fit([0.02, 0.1, 0.3, 0.5], [250e-6, 251e-6, 249e-6, 250e-6])
    assert slow["R2"] < 0.97 and slow["fast"] and (flat_["edge"] or flat_["dTc"] > 0.15 * flat_["Tc"]) and T.ab_fit([1, 2, 3], [3, 2, 1]) is None and T.ab_fit([1, 2, 3, 4], [np.nan] * 4) is None, (slow, flat_)
    f, r5b = go(its, tr_ab=True)
    low = next(ax for ax in f.axes if ax.get_title().startswith("最大的 Ic"))
    head, tab = r5b.export["Ic_AB"]
    assert [ln.get_linestyle() for ln in low.get_lines()] == ["-", "--", ":", ":"] and "AB 理論線（穿隧接面" in r5b.text and "Tc = " in r5b.text and len(tab) == 200 and len(head) == 3, head
    assert "Ic_AB" not in r5.export and "AB" not in r5.text and r5.hide_aux == () and go([up, dn])[1].hide_aux == ("tr_ab",) and go(its[:6], tr_ab=True)[1].hide_aux == ("tr_ab",), "預設不畫"
    f, r7b = go(its, tr_etaB=True)                                  # 加畫 η 對磁場：一個溫度一條；磁場反過來 η 要反號（編的資料就是這樣）
    low = next(ax for ax in f.axes if ax.get_title().startswith("η 對磁場"))
    assert len(low.get_lines()) == 5 and "照 dV/dI 的峰" in low.get_title() and any(ax.get_title().startswith("η 對溫度") for ax in f.axes) and r7b.export["Ic_eta"][0][0] == "set", [ln.get_label() for ln in low.get_lines()]
    f, r7c = go([up, dn], tr_etaB=True, tr_by=T.BY[2])
    tab = np.array([[float(x) for x in row[1:]] for row in r7c.export["Ic_eta"][1]])
    ok_ = np.isfinite(tab[:, 4])
    back = np.interp(2 * B0 - tab[ok_, 0], tab[ok_, 0], tab[ok_, 4], left=np.nan, right=np.nan)
    assert np.nanmedian(np.abs(tab[ok_, 4] + back)) < 3 and np.nanmax(np.abs(tab[ok_, 4])) > 30 and len(f.axes) >= 5, np.nanmedian(np.abs(tab[ok_, 4] + back))
    assert np.allclose(tab[ok_, 3], tab[ok_, 1] - tab[ok_, 2])
    assert "Ic_eta" not in go([up], tr_etaB=True)[1].export, "只有一邊：沒有 η"
    f, r7 = go([its[0], its[2], its[4]], tr_by=T.BY[2])
    assert [ax.get_title() for ax in f.axes] == ["照原始的 V", "最大的 Ic（照原始的 V）"] and "Ic⁺ 最大" in r7.text and "大最多" not in r7.text and "|Ic⁻|" not in r7.text, "只有一邊：沒有 η"
    assert T.text_table([["", "中文"], ["abc", "1"]]) == ["     中文", "abc  1"], "中文字算兩格"
    app5 = type("A", (), dict(_selected_infos=lambda self: [], all_runs=[]))()
    assert T.open_all.offer(app5, "疊") is None
    warm = go([up, It(24, -1, T_K=3.0)])[1]
    assert "⚠ 兩張的溫度不一樣" in warm.text
    # 同一個溫度、換了閘極，先量完全部的正電流再量負的：照閘極配，不能只看 run 編號近不近
    its = []
    for k, (side, vg) in enumerate([(s_, v_) for s_ in (1, -1) for v_ in (-10, 0, 20)]):
        its.append(It(60 + k, side, icf=lambda b, v_=vg: ic(b) * (1 + v_ / 60), T_K=2.1))
        its[-1].info = type("I", (), dict(exp_name=f"IV vs By, BG_26={vg}V, TG_10=5V", mode_short="", run_id=60 + k))()
    f, r8 = go(its)
    assert [q[:2] for q in r8.export["Ic_summary"][1]] == [[-10.0, "60 / 63"], [0.0, "61 / 64"], [20.0, "62 / 65"]] and r8.export["Ic_summary"][0][0] == "V_BG (V)", r8.export["Ic_summary"]
    assert [t_.get_text() for t_ in f.axes[0].get_legend().get_texts()] == ["−10 V", "0 V", "20 V"] and f.axes[2].get_xlabel() == "V_BG (V)"
    # v2.167.0：別的功能的「切換電流怎麼找」也能用這條線（有一直不動的橫線時，斜率最大的是那條橫線）；手動改過的也算；中心照這條線
    from .analysis2d import _common as C, dynes_fulton as DF, ic_overlay as OV, mirror2d as MR, switching as SW
    by2 = {x.func: x for lst in load_analyses().values() for x in lst}
    two = It(21, 0, lines=((300, 900),), n=301)
    both = {1: np.array([ic(b) for b in np.linspace(-8, 8, 121)]), -1: np.array([ic(2 * B0 - b) for b in np.linspace(-8, 8, 121)])}

    def sw(it_, **kw):
        return SW.switching(Figure(figsize=(12, 7)), [it_], dict(defaults_for(by2[SW.switching], [it_]), fraun=False, **kw))
    r9 = sw(two, ic_method=C.IC_TRACE_M, shift=False)
    tab = np.array(r9.export["Ic"][1], float)
    for col, side in ((1, 1), (2, -1)):
        off_ = np.abs(tab[:, col] - both[side])
        assert np.isfinite(off_).mean() > 0.95 and np.nanmedian(off_) <= 2.1 and np.nanmax(off_) <= 12, ("和答案差多少", side, np.nanmedian(off_), np.nanmax(off_))
    assert "一直不動的橫線不理" in r9.text and "I<0 描到" in r9.text and "看描得對不對" in [t_ for t_, _f in r9.actions], r9.text[:200]
    assert "I<0" not in sw(up, ic_method=C.IC_TRACE_M, shift=False).text.splitlines()[0], "只掃正電流：不用寫 I<0 描到 0 個"
    r10 = sw(two, ic_method=C.IC_METHODS[1], shift=False)
    assert "都找到同一個電流" in r10.text and "改描隨磁場變的那條" in [t_ for t_, _f in r10.actions], ("斜率最大的是橫線：要提醒", r10.text[:300])
    clean = It(21, 0, lines=(), n=301)
    g_ = clean._m.fast.values * 1e6
    clean._m.z.values[:] = np.where(g_ > both[1][:, None], g_ - 0.4 * both[1][:, None], np.where(g_ < -both[-1][:, None], g_ + 0.4 * both[-1][:, None], 0)) * 1e-6
    assert "都找到同一個電流" not in sw(clean, ic_method=C.IC_METHODS[1], shift=False).text, "沒有橫線就不提醒"
    clean._m.z.values[:] = np.where(np.abs(g_) > 150, g_ - np.sign(g_) * 60, 0) * 1e-6
    assert "都找到同一個電流" not in sw(clean, ic_method=C.IC_METHODS[1], shift=False).text, "Ic 本來就不隨磁場變、沒有另一條會動的：不提醒"
    row_ = 40
    r11 = sw(two, ic_method=C.IC_TRACE_M, shift=True, tr_fix=f"21+{row_}=111uA")
    tab = np.array(r11.export["Ic"][1], float)
    top_b = float(np.linspace(-8, 8, 121)[int(np.argmax(both[1]))])
    assert abs(tab[row_, 1] - 111) < 1e-6 and "描出來的那條線" in r11.text and abs((tab[0, -1] - tab[0, 0]) - top_b) < 0.5, ("手動移過的點、中心都照這條線", tab[row_], top_b, r11.text[:200])
    warm = [It(80, 0, lines=((300, 900),)), It(81, 0, lines=((300, 900),), icf=lambda b: ic(b) * 0.6)]
    r12 = OV.ic_overlay(Figure(figsize=(12, 7)), warm, dict(defaults_for(by2[OV.ic_overlay], warm), ic_method=C.IC_TRACE_M, side=OV.SIDES[2]))
    top_ = [max(row[3] for row in r12.export["ic_overlay"][1] if row[0] == r_ and np.isfinite(row[3])) for r_ in (80, 81)]
    assert abs(top_[0] - both[1].max()) < 9 and abs(top_[1] - 0.6 * both[1].max()) < 9, ("多筆疊圖用同一條線", top_)
    a_, b_ = DF._ic_shared(two, two.map2d(), dict(ic_method=C.IC_TRACE_M))
    assert np.nanmedian(np.abs(a_ * 1e6 - both[1])) <= 2.1 and np.nanmedian(np.abs(b_ * 1e6 - both[-1])) <= 2.1
    r13 = MR.mirror2d(Figure(figsize=(12, 7)), [up, dn], dict(defaults_for(by2[MR.mirror2d], [up, dn]), ic_method=C.IC_TRACE_M)) if hasattr(MR, "mirror2d") else None
    assert r13 is None or "差最多" in r13.text
    # 手動：移一點、排除一點（兩種描法分開記）；清單重新讀過、多量了幾條，編號不會跑掉
    pid = T.point_id(12, 1, 40, "d")
    pts = {q[2]: q for q in r.pick["points"]}
    assert pid == "12+40" and pid in pts and "12+40v" in pts and r.pick["key"] == "tr_exclude"
    ch = r.pick["move"](pid, 111.0)
    fix = ch["tr_fix"]("13-5v=80uA")
    assert "12+40=111uA" in fix and "13-5v=80uA" in fix and ch["tr_exclude"]("12+40, 12+41") == "12+41", (fix, ch["tr_exclude"]("12+40, 12+41"))
    r3 = go([up, dn], tr_fix=fix, tr_exclude="12+41, 12+42v")[1]
    t3 = np.array(r3.export["Ic_plus_run12"][1], float)
    assert abs(t3[40, 1] - 111) < 1e-6 and np.isnan(t3[41, 1]) and np.isfinite(t3[41, 2]) and np.isnan(t3[42, 2]), t3[40:43]
    assert "1 點是你移的" in r3.text and "排除 1 點" in r3.text and T.parse_marks("亂打, 12+x=3") == {}
    assert np.nanmax(np.array(go([up], tr_hi="150")[1].export["Ic_plus_run12"][1], float)[:, 1]) <= 150, "只在這段電流找"
    # 找另一邊的那一張：溫度、磁場、最大電流都要一樣，最近的優先
    info = lambda run, lo, hi, T_K=2.1, b=0.008: type("R", (), dict(run_id=run, is_2d=True, condition="field", T_K=T_K, ranges={      # noqa: E731
        "y_field": (-b, b, []), "appl_current": (lo, hi, [], 9)}))()
    rs = [info(5, 0, 6e-4), info(6, -6e-4, 0, T_K=3.0), info(7, -6e-4, 0), info(8, -3e-4, 0), info(3, -6e-4, 0), info(9, -6e-4, 0, b=0.002)]
    assert T.find_partner(rs[0], rs) == 3 or T.find_partner(rs[0], rs) == 7, T.find_partner(rs[0], rs)
    assert T.find_partner(rs[2], rs) == 5 and T.find_partner(info(20, -6e-4, 6e-4), rs) is None and T.find_partner(info(60, 0, 6e-4), rs) is None
    log = []
    app = type("A", (), dict(_selected_infos=lambda self: [rs[0]], all_runs=rs[:1] + rs[2:3], select_run_ids=lambda self, ids: log.append(ids),
                             status=lambda self, *k: log.append("說"), features=type("F", (), dict(select=lambda self, n: log.append(n)))()))()
    T.open_pair(app)
    assert log == [[5, 7], T.NAME], log
    # 每個溫度都疊上來：同一段磁場、同一組接點；同一個溫度量兩次用現在選的那一對、別的溫度用最後量的；沒記溫度的不算
    info2 = lambda run, side, T_K, b=0.008, pins="I+_1, V+_2, V-_3, I-_4", top=6e-4: type("R", (), dict(      # noqa: E731
        run_id=run, is_2d=True, condition="field", T_K=T_K, exp_name=f"IV_{pins}, By", ranges={
            "y_field": (-b, b, []), "appl_current": (0 if side > 0 else -top, top if side >= 0 else 0, [], 9)}))()
    rs2 = [info2(30, 1, 1.6), info2(31, -1, 1.6), info2(32, 1, 2.0), info2(33, -1, 2.01), info2(34, 1, 2.5), info2(35, 1, 1.6), info2(36, -1, 1.6),
           info2(37, 0, 3.0, top=3e-4), info2(38, 1, 3.5, b=0.002), info2(39, -1, 3.5, b=0.002), info2(50, 1, 4.0, pins="I+_11, V+_12, V-_13, I-_14"),
           info2(51, -1, 4.0, pins="I+_11, V+_12, V-_13, I-_14"), info2(52, 1, None), info2(53, -1, None), info2(54, 1, 2.0), info2(55, -1, 2.0)]
    assert T.find_sets(rs2[0], rs2) == [(1.6, (30, 31)), (2.0, (54, 55)), (3.0, (37,))], T.find_sets(rs2[0], rs2)
    seen = type("A", (), dict(_selected_infos=lambda self: [rs2[0]], all_runs=rs2))()
    assert T.open_all.offer(seen, "每個溫度都疊上來") == "每個溫度都疊上來（3 個）" and T.open_gates.offer(seen, "閘極") is None
    vg_ = [info2(70 + k, s_, 1.6, pins=f"I+_1, V+_2, V-_3, I-_4, BG_26={v_}V") for k, (s_, v_) in enumerate([(s_, v_) for s_ in (1, -1) for v_ in (0, 5, 10)])]
    assert T.find_sets(vg_[1], vg_, by="gate") == [((0.0, None), (70, 73)), ((5.0, None), (71, 74)), ((10.0, None), (72, 75))] and len(T.find_sets(vg_[1], vg_)) == 1
    assert T.find_partner(vg_[2], vg_) == 75, "另一邊的那一張：閘極也要一樣"
    # 最低溫時溫度計自己會差幾 mK：10.0 和 10.7 mK 是同一個溫度（配得到另一邊、掃閘極時不會被當成換溫度），20 和 50 mK 不是（v2.168.0）
    assert T.near_T(0.0100, 0.0107) and T.near_T(1.6, 1.64) and not T.near_T(0.020, 0.030) and not T.near_T(1.6, 1.7) and T.near_T(None, 1.6)
    cold = [info2(80, 1, 0.0100), info2(81, -1, 0.0107), info2(82, 1, 0.0204), info2(83, -1, 0.0199), info2(84, 1, 0.0510), info2(85, -1, 0.0502)]
    assert T.find_partner(cold[0], cold) == 81 and [ids for _t, ids in T.find_sets(cold[0], cold)] == [(80, 81), (82, 83), (84, 85)], T.find_sets(cold[0], cold)
    cg = [It(90 + k, s_, icf=lambda b, v_=v_: ic(b) * (1 + v_ / 60), T_K=t_) for k, (s_, v_, t_) in enumerate([(1, 0, 0.0100), (-1, 0, 0.0104), (1, 20, 0.0112), (-1, 20, 0.0108)])]
    for q_, v_ in zip(cg, (0, 0, 20, 20)):
        q_.info = type("I", (), dict(exp_name=f"IV vs By, BG_26={v_}V", mode_short="", run_id=q_.run_id))()
    rc = go(cg)[1]
    assert "2 組（0 V ~ 20 V）" in rc.text and "⚠" not in rc.text, rc.text[:200]
    # 一個一個看：下一個溫度（閘極），最後一個之後回到第一個（v2.168.0）
    def step_on(f_, runs, now):
        log.clear()
        a_ = type("A", (), dict(_selected_infos=lambda self: [r for r in runs if r.run_id in now], all_runs=runs, select_run_ids=lambda self, ids: log.append(ids),
                                status=lambda self, *k: log.append(k[0]), features=type("F", (), dict(select=lambda self, n: log.append(n)))()))()
        said = f_.offer(a_, "下一個")
        f_(a_)
        assert not f_.first(a_) or said is None
        if said is not None:                                              # 按過一次之後，那一對畫出來時「看下一個」要在第一顆
            a_.__class__._selected_infos = lambda self: [r for r in runs if r.run_id in log[0]]
            assert f_.first(a_)
        return said, list(log)
    assert step_on(T.next_T, rs2, (30, 31)) == ("下一個：2 K", [[54, 55], T.NAME, "2 K（第 2 個，共 3 個溫度）"]), log
    assert step_on(T.next_T, rs2, (37,)) == ("下一個：1.6 K", [[35, 36], T.NAME, "1.6 K（第 1 個，共 3 個溫度）"]), log
    assert step_on(T.next_gate, vg_, (71, 74)) == ("下一個：BG 10 V", [[72, 75], T.NAME, "BG 10 V（第 3 個，共 3 個閘極電壓）"]) and step_on(T.next_T, vg_, (71,)) == (None, []), log
    log.clear()
    app = type("A", (), dict(_selected_infos=lambda self: [rs2[5]], all_runs=rs2, select_run_ids=lambda self, ids: log.append(ids),
                             status=lambda self, *k: log.append(k[0]), features=type("F", (), dict(select=lambda self, n: log.append(n)))()))()
    T.open_all(app)
    assert log[0] == [35, 36, 37, 54, 55] and log[1] == T.NAME and "3 個溫度" in log[2], log
    log.clear()
    app.__class__._selected_infos, app.__class__.all_runs = (lambda self: [rs2[0], rs2[2], rs2[4]]), rs2[:12]
    T.open_pair(app)                                                # 選了三個溫度的正電流：每一張都找另一邊；run 34 沒有另一邊
    assert log[0] == [30, 31, 32, 33, 34] and log[1] == T.NAME and "run 34" in log[2], log
    assert RD.best_path(np.zeros((4, 9))).tolist() == [-1] * 4 and not len(RD.best_path(np.zeros((0, 5))))
    return "兩種描法對得上答案（橫線不理、雜訊、串聯電阻、穿過橫線、點很密、lock-in）；反過來找到中心；只有雜訊不亂描；手動移／排除；好幾個溫度：配對、Ic 和 η 對溫度"


def check_mirror2d():
    """v2.164.0（使用者 2026-12-26 的量法：同一段磁場，一張 0 → +I、一張 0 → −I）：2D 的正負對折。
    已知答案：編的兩張圖，Ic⁻(B) = Ic⁺(2B₀ − B)、B₀ = −1.5 mT；第一個電壓台階比正常態電壓的 5 % 還小。"""
    from matplotlib.figure import Figure
    from .analysis2d import mirror2d as MR, _common as C
    from .core import measurement as M
    from .core.registry import defaults_for, load_analyses
    a = next(x for lst in load_analyses().values() for x in lst if x.name == MR.NAME)
    rng = np.random.default_rng(1)

    class It:
        def __init__(self, run, B, I, V):
            self.run_id, self.label, self.color, self.T, self.steps = run, f"run {run}", "C0", 2.0, []
            self._m = M.Map2D(M.Axis("y_field", "T", np.tile(B[:, None], (1, len(I)))), M.Axis("appl_current", "A", np.tile(I, (len(B), 1))),
                              M.Axis("meas", "V", V), "current_bias")
            self.info = type("I", (), dict(exp_name="IV vs By", mode_short="B⊥×I→V"))()

        def map2d(self):
            return self._m
    B, B0 = np.linspace(-10e-3, 10e-3, 81), -1.5e-3
    ic1 = lambda b: 1e-6 * (200 + 60 * np.abs(np.sinc((b - B0) / 6e-3)) + 18 * np.tanh((b - B0) / 1.5e-3))      # noqa: E731
    const = lambda s: (lambda b: (270e-6 if s > 0 else 230e-6) + 0 * b)      # noqa: E731

    def scan(run, side, both=False, same=False, n=161, BB=B):
        I = np.linspace(-8e-4, 8e-4, 2 * n - 1) if both else side * np.linspace(0, 8e-4, n)
        rows = []
        for b in BB:
            s, x = np.sign(I), np.abs(I)
            i1 = np.where(I >= 0, const(1)(b), const(-1)(b)) if same else np.where(I >= 0, ic1(b), ic1(2 * B0 - b))
            v = np.where(x > i1, 0.15e-3 + 1.0 * (x - i1), 0) + np.where(x > 4e-4, 0.8e-3 + 13 * (x - 4e-4), 0)
            rows.append(s * v + rng.normal(0, 2e-6, len(I)))
        return It(run, BB, I, np.array(rows))
    p, n_ = scan(1, 1), scan(2, -1)
    P0 = defaults_for(a, [p, n_])

    def go(its, **kw):
        f = Figure(figsize=(11, 6))
        return f, a.func(f, its, dict(P0, **kw))
    for its in ([p, n_], [n_, p], [scan(3, 1, both=True)]):
        f, r = go(its, steps_mV="1.2")
        t = np.array(r.export["Ic"][1], float)
        ok = np.abs(t[:, 1] * 1e-6 - ic1(B)) <= 7e-6
        ok2 = np.abs(t[:, 2] * 1e-6 - ic1(2 * B0 - B)) <= 7e-6
        assert ok.mean() > 0.97 and ok2.mean() > 0.97, ("第一個台階很小也要抓得到", ok.mean(), ok2.mean(), r.text)
        assert "第一個電壓台階的四成" in r.text and "磁場反過來就疊得起來" in r.text and len(f.axes) == 4, r.text
        got = float(r.text.split("中心 B₀ = ")[1].split()[0])
        assert abs(got + 1.5) < 0.25, got
        assert abs(np.nanmean(t[:, -1]) - 400) < 8 and abs(np.nanmean(t[:, -2]) - 400) < 8, "後面的台階"
    D = f.axes[0].images[0].get_array() if f.axes[0].images else None
    assert D is not None and float(np.nanmax(np.abs(np.ma.filled(D, 0)[:20]))) < 0.05, "|I| 小的地方兩邊都是超導：差要接近 0"
    _f, r = go([scan(1, 1, same=True), scan(2, -1, same=True)])
    assert "還是疊不起來" in r.text and abs(float(r.cards[0][1].split()[0]) - 40) <= 8, ("不隨磁場反號的差", r.text)
    _f, r = go([p, scan(2, -1, BB=B[:30])])                    # 第二張還在量
    assert "30 個磁場兩邊都有" in r.text, r.text
    assert "接成一張" in MR.LEFT[1] and go([p, n_], left=MR.LEFT[1])[1].cards
    for its, word in (([p], "再選一張負電流"), ([p, scan(2, -1, BB=B + 1.0)], "沒有一樣的磁場")):
        try:
            go(its)
        except ValueError as e:
            assert word in str(e), str(e)
        else:
            raise AssertionError("要說缺什麼：" + word)
    # 自動門檻：尖的、圓的轉折（只有一個台階）不能被當成有好幾個台階
    I, Bn = np.linspace(-6e-6, 6e-6, 241), 41
    for w in (0.0, 0.05, 0.15):
        ic = 3.8e-6 * np.abs(np.sinc(np.linspace(-1, 1, Bn) / 0.35)) + 0.2e-6
        x = np.abs(I)[None]
        v = np.sqrt(np.maximum(x ** 2 - ic[:, None] ** 2, 0)) if not w else w * 3.8e-6 * np.log1p(np.exp((x - ic[:, None]) / (w * 3.8e-6)))
        g = C.auto_threshold(np.tile(I, (Bn, 1)), 85 * np.sign(I) * v + rng.normal(0, 1e-7, (Bn, 241)))
        assert g["by"] != "step", (w, g)
    return "兩張、順序相反、一筆正負都掃、第二張還在量都對；中心 B₀ 找得到；小的第一個台階不會漏掉"


def _press_enter(root, ent):
    """在輸入框按 Enter。使用者正在用別的視窗時，Windows 不把鍵盤事件送給沒有焦點的視窗（v2.163.0 在使用者電腦上沒收成就是這樣）
    → 改用「離開輸入框」，走的是同一段程式。"""
    ent.event_generate("<Return>")
    root.update()
    if ent.winfo_exists():
        ent.event_generate("<FocusOut>")
        root.update()


def check_physics_notes():
    """v2.164.0（使用者 2026-12-26「現有的所有功能旁邊附註：怎麼樣的量測或分析，可能有什麼樣的物理」）：每個功能都有、寫得完整。"""
    from . import physics as PHY
    from .core.registry import load_analyses
    names = [x.name for lst in load_analyses().values() for x in lst]
    miss = [n for n in names if PHY.note(n) is None]
    assert not miss, "這些功能沒有寫可能看到的物理（lta/physics.py）：" + "、".join(miss)
    for k, v in PHY.NOTES.items():
        assert set(v) == {"how", "see", "care"} and len(v["how"]) >= 12 and len(v["care"]) >= 12 and 2 <= len(v["see"]) <= 6, k
        assert all(len(a) >= 3 and len(b) >= 2 for a, b in v["see"]), k
        assert any(n.startswith(k) for n in names), f"「{k}」沒有對應的功能（改名了？）"
    assert "Pauli" in PHY.text("磁場方向並排（B⊥、B∥ 同一個色階）") and PHY.note("外掛的功能") is None
    return f"{len(names)} 個功能都有；{len(PHY.NOTES)} 則"


def check_field_column():
    """v2.164.0（使用者 2026-12-26）：名稱裡固定的磁場（By_-2.5mT）自成一欄、可以搜尋；描述裡可以省略已經有自己一欄的部分。"""
    from .core import runfilter as RF
    n = "IV_I+_1, V+_2, V-_3, I-_4, T_2.4k, By_-2.5mT, I+_I-"
    for name, want in ((n, "By −2.5 mT"), ("IV, T_1K", ""), ("IV, Bz=0.1T, By_2mT", "Bz 0.1 T, By 2 mT"), ("IV, B_1T", "B 1 T"), ("IV, B 50 mT", "B 50 mT"),
                       ("IV, By", ""), ("R, By_-2mT_to_2mT", ""), ("IV, BG_26=20V, TG_1=-3V", ""), ("IV, By_−5mT", "By −5 mT")):
        assert RF.field_text(name) == want, (name, RF.field_text(name))
    c = RF.value_condition
    for q, yes, zero in (("B=-2.5", True, False), ("By=-2.5mT", True, False), ("Bz=-2.5", False, False), ("B=-5..0", True, True), ("B=0", False, True),
                         ("By=-2.5T", False, False)):
        assert c(q).match(n) is yes and c(q).match("IV, T_1K") is zero, (q, c(q).match(n), c(q).match("IV, T_1K"))
    assert c("BG=20").match("IV, BG_26=20V") and not c("BG=20").match("IV, B_20mT"), "閘極的條件不能被當成磁場"
    assert RF.shorten(n, {"pins", "T", "B"}) == "IV, I+_I-" and RF.shorten(n, set()) == n and RF.shorten(n, {"pins"}) == "IV, T_2.4k, By_-2.5mT, I+_I-"
    assert RF.shorten("T_2K", {"T"}) == "T_2K", "全部省略光就照原本的"
    from .gui.app_runs import RunsMixin as _R
    assert _R._fmt_step(1.6e-6, "A") == "1.6 μA" and _R._fmt_step(8e-7, "A") == "800 nA" and _R._fmt_step(2e-4, "T") == "200 μT", _R._fmt_step(1.6e-6, "A")
    return "9 種寫法都認得；搜尋、省略、每步的單位都對"


def check_empty_run():
    """v2.149.0（使用者 2026-12-25 的錯誤記錄：選了正在量、還沒有點的 run）：曲線不能丟出 numpy 的英文錯誤；
    和有資料的一起選時，有資料的照畫、沒有的那一筆寫「還沒有資料點」；全部都沒有 → 一句看得懂的話。"""
    from matplotlib.figure import Figure
    from .core.db import Dataset, RunInfo
    from .core.registry import Item, load_analyses, defaults_for
    from .analysis1d import curve as C1
    reg = {a.name: a for lst in load_analyses().values() for a in lst}
    units = {"appl_current": "A", "meas_voltage_K2": "V"}

    def item(run, x, y):
        info = RunInfo(run_id=run, exp_id=1, exp_name="IV, T_2K", sample_name="", kind="IV",
                       parameters=["appl_current", "meas_voltage_K2"], n_points=len(x), start="", duration_s=0.0, T_K=2.0,
                       measured=["meas_voltage_K2"], units=units, mode="current_bias", setpoints=["appl_current"], guid=f"empty-{run}")
        return Item(Dataset(run_id=run, info=info, data={"appl_current": x, "meas_voltage_K2": y}, units=units,
                            dependents=["meas_voltage_K2"], setpoints=["appl_current"]), "2 K", "C0")
    I = np.linspace(-1e-6, 1e-6, 101)
    full, none, nan = item(1, I, 1000.0 * I), item(2, np.array([]), np.array([])), item(3, np.full(5, np.nan), np.full(5, np.nan))
    p = defaults_for(reg["曲線（IV / VI）"])
    res = C1.curve(Figure(), [full, none, nan], p)
    txt = res.text if hasattr(res, "text") else str(res)
    assert txt.count("還沒有資料點") == 2 and "101 點" in txt, txt
    for only in ([none], [nan], [none, nan]):
        try:
            C1.curve(Figure(), only, p)
        except ValueError as e:
            assert any("\u4e00" <= ch <= "\u9fff" for ch in str(e)) and "zero-size" not in str(e), str(e)
        else:
            raise AssertionError("全部都沒有點：要說沒有可以畫的資料點")
    # v2.150.0：一個量測值都沒有的 run 認得出來（清單變淡、一次選很多筆時略過）；2D 的範圍多記「一條幾點」（清單的「每步」）
    from .core.db import is_empty, compute_ranges, grid_shape
    from .core import rangecache as RC
    assert not is_empty(full.ds) and is_empty(none.ds) and is_empty(nan.ds) and compute_ranges(none.ds) == {}
    u2 = {"B": "T", "I": "A", "V": "V"}
    Bg, Ig = np.repeat(np.linspace(-1e-3, 1e-3, 21), 101), np.tile(np.linspace(-1e-6, 1e-6, 101), 21)
    i2 = RunInfo(run_id=9, exp_id=1, exp_name="IV vs B", sample_name="", kind="IV vs B", parameters=list(u2), n_points=Bg.size, start="",
                 duration_s=1.0, measured=["V"], units=u2, setpoints=["B", "I"], guid="grid-9")
    d2 = Dataset(run_id=9, info=i2, data={"B": Bg, "I": Ig, "V": 1e3 * Ig}, units=u2, dependents=["V"], setpoints=["B", "I"])
    rg = compute_ranges(d2)
    assert len(rg["I"]) == 4 and rg["I"][3] == 101 and len(rg["B"]) == 3 and grid_shape(rg, Bg.size) == (101, 21), rg
    assert grid_shape({"B": rg["B"], "I": rg["I"][:3]}, Bg.size) == (None, None), "以前記的（沒有一條幾點）→ 不知道，不亂猜"
    i2.ranges = rg
    c2 = {"v": RC.VERSION, "runs": {}}
    RC.put(c2, i2)
    assert RC.get(json.loads(json.dumps(c2)), i2) == rg, "記在電腦上再讀回來要一樣（多的那一格不能掉）"
    i2.ranges = {"B": rg["B"], "I": rg["I"][:3]}                    # 以前版本記的照樣讀得到
    RC.put(c2, i2)
    assert RC.get(c2, i2) == i2.ranges
    assert not is_empty(d2) and is_empty(Dataset(run_id=9, info=i2, data={k_: v_[:0] for k_, v_ in d2.data.items()}, units=u2,
                                                 dependents=["V"], setpoints=["B", "I"]))
    from .analysis2d.color_map import grid_line                        # v2.151.0：色圖文字結果的格點那一行
    gl = grid_line(Bg.reshape(21, 101) * 1e3, Ig.reshape(21, 101) * 1e9, "$B_\\perp$ (mT)", "$I$ (nA)")
    assert gl.startswith("21 條 × 101 點") and "每步 0.1 mT" in gl and "每步 20 nA" in gl and "-1 ~ 1 mT" in gl, gl
    assert grid_line(np.zeros((0, 0)), np.zeros((0, 0)), "B", "I") == "" and "每步" not in grid_line(np.ones((1, 1)), np.ones((1, 1)), "B (T)", "I (A)")
    return "有點的照畫、沒有點的寫「還沒有資料點」；全部沒有 → 中文說明；空的 run 認得出來；2D 一條幾點記得住"


def check_spikes():
    """v2.72.0（使用者 2026-12-17）：跳點記在那一筆資料上（GUID、通道、第幾點），所有功能都拿掉、原始資料不動；
    橡皮擦點一下 / 框選、自動找、匯出 / 讀回；同一組的所有溫度（名稱除了 T_ 以外一樣）。"""
    from matplotlib.figure import Figure
    from .core import spikes as SP, measurement as M
    from .core.db import Dataset, RunInfo
    from .core.registry import Item, load_analyses, defaults_for
    from .analysis1d import curve as C1, derivative as D1, curve_and_derivative as CD
    from .analysis1d._common import erasable_of
    reg = {a.name: a for lst in load_analyses().values() for a in lst}
    # 名稱除了溫度以外一樣 = 同一組；溫度範圍
    k = M.temp_group_key
    assert k("IV_T_1.2K_lockin_1e-9") == k("IV_T_300mK_lockin_1e-9") == k("IV_T=0.05K_lockin_1e-9")
    assert k("IV_T_1.2K_lockin_1e-9") != k("IV_T_1.2K_lockin_2e-9") and k("IV_B_0.1T_T_1K") != k("IV_B_0.2T_T_1K")
    assert M.parse_t_range("0.03-0.5") == (0.03, 0.5) and M.parse_t_range("<0.5") == (None, 0.5)
    assert M.parse_t_range("30mK~0.5K") == (0.03, 0.5) and M.parse_t_range("abc") == (None, None)
    I = np.linspace(-3e-6, 3e-6, 301)
    V = np.where(np.abs(I) < 1e-6, 0.0, (I - np.sign(I) * 1e-6) * 2000.0)
    Vsp = V.copy()
    Vsp[[50, 200]] += 2e-3                                   # 兩個跳點
    units = {"appl_current": "A", "meas_voltage_K2": "V"}
    info = RunInfo(run_id=7, exp_id=1, exp_name="IV, T_30mK", sample_name="", kind="IV",
                   parameters=["appl_current", "meas_voltage_K2"], n_points=len(I), start="", duration_s=0.0, T_K=0.03,
                   measured=["meas_voltage_K2"], units=units, mode="current_bias", setpoints=["appl_current"],
                   guid="aaaa-bbbb")
    ds = Dataset(run_id=7, info=info, data={"appl_current": I, "meas_voltage_K2": Vsp}, units=units,
                 dependents=["meas_voltage_K2"], setpoints=["appl_current"])
    assert sorted(SP.find(Vsp)) == [50, 200], SP.find(Vsp)
    assert SP.find(V) == [], "台階（超導轉變）不能當成跳點"
    SP.clear()
    try:
        assert SP.toggle(7, "meas_voltage_K2", [50, 200]) == ("移除", 2) and SP.count(7) == 2
        it = Item(ds, "30 mK", "C0")
        c = it.curve()
        assert np.isnan(c.y.values[50]) and np.isnan(c.y.values[200]) and np.isfinite(c.y.values[51])
        assert Vsp[50] == V[50] + 2e-3, "原始資料不能動"
        # 曲線：紅 ×、交給橡皮擦
        f = Figure()
        C1.curve(f, [it], defaults_for(reg["曲線（IV / VI）"]))
        er = erasable_of(f)
        assert er and set(er[0][5]) >= {50, 200} and len(er[0][5]) == len(I), "曲線要把每一個原始點交給橡皮擦"
        xs_ = [ln for ln in f.axes[0].get_lines() if ln.get_marker() == "x"]
        assert xs_ and len(xs_[0].get_xdata()) == 2, "移除的點要畫紅 ×"
        # 微分：跳點拿掉後沒有尖峰
        f2 = Figure()
        D1.derivative(f2, [Item(ds, "30 mK", "C0")], defaults_for(reg[D1.NAME]))
        d_ = np.concatenate([ln.get_ydata() for ln in f2.axes[0].get_lines() if ln.get_marker() != "x"])
        assert np.nanmax(np.abs(d_)) < 1e4, f"拿掉跳點後 dV/dI 不該有尖峰（{np.nanmax(np.abs(d_))}）"
        assert erasable_of(f2), "dV/dI 對 I 也要能擦"
        f3 = Figure()
        D1.derivative_vs_v(f3, [Item(ds, "30 mK", "C0")], dict(defaults_for(reg[D1.NAME_V]), aux_dips=False, aux_mar=False))
        assert erasable_of(f3), "dV/dI 對 V 也要能擦"
        f4 = Figure()
        CD.curve_and_derivative_ov(f4, [Item(ds, "30 mK", "C0")], defaults_for(reg[CD.NAME_OV]))
        assert len({id(e[0]) for e in erasable_of(f4)}) == 2, "曲線 + 微分 疊圖：兩條都能擦"
        # 拿掉之後快取要跟著變
        SP.toggle(7, "meas_voltage_K2", [50, 200], on=False)
        assert np.isfinite(Item(ds, "30 mK", "C0").curve().y.values[50])
        SP.toggle(7, "meas_voltage_K2", [50], on=True)
        # 匯出 / 讀回（照 GUID）
        ex = SP.export_json({7: info}, {7: ds})
        assert ex["runs"]["aaaa-bbbb"]["points"]["meas_voltage_K2"][0][0] == 50
        assert abs(ex["runs"]["aaaa-bbbb"]["points"]["meas_voltage_K2"][0][1] - I[50]) < 1e-15
        got, ok_, skip = SP.import_json(ex, {"aaaa-bbbb": 12})
        assert got == {12: {"meas_voltage_K2": {50}}} and ok_ == 1 and skip == 0, got
        got, ok_, skip = SP.import_json(ex, {"cccc": 3})
        assert not got and skip == 1
        try:
            SP.import_json({"format": "x"}, {})
            raise AssertionError("不是跳點的檔要說明")
        except ValueError:
            pass
        assert SP.from_store(SP.to_store()) == SP.SPIKES
        # 結果檔記下拿掉了哪些點
        from .core import results as RS
        r_ = RS.build("曲線", "1D", [(7, "aaaa-bbbb")], "", {}, spikes={7: ex["runs"]["aaaa-bbbb"]["points"]})
        assert r_["provenance"]["removed_points"]["7"]["meas_voltage_K2"][0][0] == 50
    finally:
        SP.clear()
    return "曲線、dV/dI 對 I／V、曲線 + 微分都拿掉同樣的點；匯出 / 讀回照 GUID"


def check_lockin3():
    """v2.70.0（使用者 2026-12-17）：lock-in 的交流激發自動找（儀器設定 appl_current_AC、名稱 / 檔名 lockin_1e-9）；
    「lock-in 三張」（直流 V–I、dV/dI、相位，橫軸可以是直流 V）；dV/dI 對 V 的 lock-in 用同一筆的直流電壓（不用積分）。"""
    from matplotlib.figure import Figure
    from .core import pipeline as PL, registry as RG
    from .core.db import Dataset, RunInfo
    from .core.registry import Item, load_analyses, defaults_for
    from .analysis1d import lockin3 as L3, derivative as D1
    reg_l3 = next(a_ for lst in load_analyses().values() for a_ in lst if a_.name == L3.NAME)
    assert PL.ac_from_tag("Ta_104_lockin_1e-9.db") == 1e-9 and PL.ac_from_tag("IV, lockin=0.5nA, T") == 5e-10
    assert PL.ac_from_tag("IV, BG_30_-20V, T_30mK") is None and PL.ac_from_tag("lockin1") is None
    snap = {"station": {"instruments": {"src": {"parameters": {
        "appl_current_AC": {"value": 2e-9, "unit": "A", "__class__": "qcodes.Parameter"},
        "appl_current": {"value": 0.0, "unit": "A", "__class__": "qcodes.Parameter"}}}}}}
    assert PL.ac_from_snapshot(snap) == 2e-9 and PL.ac_from_snapshot({}) is None
    st0 = PL.new_step("lockin")
    assert PL.lockin_amp(st0, "IV, Iac=5e-10", None, (2e-9, "儀器設定", "snap")) == (2e-9, "儀器設定")   # 儀器設定優先
    assert PL.lockin_amp(st0, "IV, lockin_3e-10", None, (2e-9, "檔名", "file"))[0] == 3e-10        # 名稱比檔名優先
    assert PL.lockin_amp(st0, "IV", None, (2e-9, "檔名的 lockin_…", "file")) == (2e-9, "檔名的 lockin_…")
    assert PL.lockin_amp(st0, "IV", 7e-10, (2e-9, "儀器設定", "snap"))[0] == 7e-10                 # 手動填的最優先
    fake = type("Info", (), dict(db_path=os.path.join(tempfile.gettempdir(), "沒有這個_lockin_4e-9.db"), run_id=1))()
    a_ = PL.auto_ac(fake)
    assert a_ and a_[0] == 4e-9 and a_[2] == "file", a_
    # 一筆 run 有直流 K2、lock-in 振幅、相位
    I = np.linspace(-1e-6, 1e-6, 801)
    Ic, Rn, amp = 3e-7, 2000.0, 5e-10
    Vdc = np.where(np.abs(I) < Ic, 0.0, (I - np.sign(I) * Ic) * Rn)
    dvdi = np.where(np.abs(I) < Ic, 50.0, Rn)
    ph = -5.0 + 0.0 * I
    names = ["meas_voltage_K2", "meas_voltage_Lockin1", "meas_voltage_Lockin1_P"]
    units = {"appl_current": "A", "meas_voltage_K2": "V", "meas_voltage_Lockin1": "V", "meas_voltage_Lockin1_P": "degree"}
    info = RunInfo(run_id=81, exp_id=1, exp_name="IV_I+_21, T_30mK, lockin_5e-10", sample_name="", kind="IV",
                   parameters=["appl_current"] + names, n_points=len(I), start="", duration_s=0.0, T_K=0.03,
                   measured=names, units=units, mode="current_bias", setpoints=["appl_current"])
    ds = Dataset(run_id=81, info=info, data={"appl_current": I, "meas_voltage_K2": Vdc,
                                             "meas_voltage_Lockin1": dvdi * amp, "meas_voltage_Lockin1_P": ph},
                 units=units, dependents=names, setpoints=["appl_current"])
    assert L3.channels(names, units) == tuple(names)
    assert not PL.missing_ac(info) and not PL.missing_ac(info, {81: 1e-9})          # 名稱有 lockin_5e-10
    info_no = RunInfo(**dict(info.__dict__, exp_name="IV_I+_21, T_30mK", db_path=""))
    assert PL.missing_ac(info_no) and not PL.missing_ac(info_no, {81: 1e-9})        # 清單標「〰?」；手動填了就不標
    assert not PL.missing_ac(RunInfo(**dict(info.__dict__, measured=["meas_voltage_K2"], exp_name="")))
    reg = {a.name: a for lst in load_analyses().values() for a in lst}
    a3 = reg[L3.NAME]
    assert a3.accepts(info) and not a3.accepts(RunInfo(run_id=2, exp_id=1, exp_name="", sample_name="", kind="IV",
                                                     parameters=[], n_points=1, start="", duration_s=0.0,
                                                     measured=["meas_voltage_K2"], units={"meas_voltage_K2": "V"},
                                                     mode="current_bias"))
    it = Item(ds, "30 mK", "C0")
    p3 = dict(defaults_for(a3), aux_k2=True)                         # v2.73.0：虛線是輔助（預設關），這裡打開測
    f3 = Figure()
    res = L3.lockin3(f3, [it], p3)
    assert len(f3.axes) == 3 and "I_ac = 5e-10 A（名稱裡的 lockin_…）" in res.text, res.text[:300]
    yR = f3.axes[1].get_lines()[0].get_ydata()
    assert abs(np.nanmax(yR) - 2.0) < 1e-9 and "kΩ" in f3.axes[1].get_ylabel(), (np.nanmax(yR), f3.axes[1].get_ylabel())
    # ① 和 K2 數值微分比：I_ac 對 → 比例 ≈ 1；名稱寫錯成 lockin_1e-9（實際 5e-10）→ 比例 ≈ 0.5、建議 5e-10
    assert "一致，I_ac 抓得對" in res.text and any("數值微分" in str(l_.get_label()) for l_ in f3.axes[1].get_lines()), \
        res.text[:400]
    info_bad = RunInfo(**dict(info.__dict__, exp_name="IV_I+_21, T_30mK, lockin_1e-9"))
    ds_bad = Dataset(run_id=81, info=info_bad, data=ds.data, units=units, dependents=names, setpoints=["appl_current"])
    rb = L3.lockin3(Figure(), [Item(ds_bad, "30 mK", "C0")], p3)
    assert "I_ac 可能是 5e-10" in rb.text and "5e-10" in rb.hint, (rb.text[:500], rb.hint)
    # ② 相位亂跳的地方蓋灰色
    ph2 = np.where(np.abs(I) > 0.8e-6, 150.0 * np.sign(np.sin(I * 1e8)), -5.0)
    ds_ph = Dataset(run_id=81, info=info, data=dict(ds.data, meas_voltage_Lockin1_P=ph2), units=units,
                    dependents=names, setpoints=["appl_current"])
    fp = Figure()
    rp = L3.lockin3(fp, [Item(ds_ph, "30 mK", "C0")], dict(p3, phase_tol=20.0, aux_phase=True))
    assert "那幾段的 dV/dI 不可信" in rp.text and len(fp.axes[1].patches) >= 2, (rp.text[-300:], len(fp.axes[1].patches))
    fp0 = Figure()
    L3.lockin3(fp0, [Item(ds_ph, "30 mK", "C0")], dict(p3, phase_tol=20.0, aux_phase=False))
    assert len(fp0.axes[1].patches) == 0, "灰色是輔助：沒開就不蓋"
    assert L3.bad_phase([179.0, -179.0, 178.0], 20).sum() == 0                     # 跨過 ±180° 不算亂跳
    # 檔名寫錯：I_ac 在這個功能裡改（全部 / 這一筆），原始資料不動；文字寫怎麼算的
    rc = L3.lockin3(Figure(), [Item(ds_bad, "30 mK", "C0")], dict(p3, iac_all="5e-10"))
    assert "I_ac = 5e-10 A（這裡填的（全部））" in rc.text and "怎麼算：dV/dI = lock-in" in rc.text and "÷ 5e-10 A" in rc.text
    rc2 = L3.lockin3(Figure(), [Item(ds_bad, "30 mK", "C0")], dict(p3, iac_all="7e-10", iac_run={81: "5e-10"}))
    assert "I_ac = 5e-10 A（這一筆在表格改的）" in rc2.text and "一致" in rc2.text
    assert np.allclose(ds_bad.data["meas_voltage_Lockin1"], dvdi * amp)                 # 原始資料沒動
    # 跳點：點一下 / 框選拿掉（只在分析裡），自動找跳點
    Rsp = dvdi * amp
    Rsp = Rsp.copy()
    Rsp[[100, 500]] *= 5
    ds_sp = Dataset(run_id=81, info=info, data=dict(ds.data, meas_voltage_Lockin1=Rsp), units=units, dependents=names,
                    setpoints=["appl_current"])
    assert set(L3.find_spikes(Rsp / amp)) == {100, 500}, L3.find_spikes(Rsp / amp)
    fs = Figure()
    # v2.72.2（使用者 16:39）：虛線是什麼要說明（圖例一定有、一筆也有）；疊圖可以平移（和通用設定的「疊圖平移」同一個）
    assert "offset" in {q.key for q in reg_l3.global_params} and "item_offset" in {q.key for q in reg_l3.per_item_params}
    fo = Figure()
    L3.lockin3(fo, [Item(ds, "30 mK", "C0")], dict(p3, panels=L3.PANELS[3]))
    lg = fo.axes[0].get_legend()
    assert lg is not None and any("虛線 = 直流 K2" in t_.get_text() for t_ in lg.get_texts()), "虛線要在圖例說明"
    assert getattr(fo.axes[0], "_lta_offset_ax", False)
    ds2 = Dataset(run_id=82, info=info, data=ds.data, units=units, dependents=names, setpoints=["appl_current"])
    fo2 = Figure()
    L3.lockin3(fo2, [Item(ds, "30 mK", "C0"), Item(ds2, "40 mK", "C1")], dict(p3, panels=L3.PANELS[3], offset=3.0))
    sol = [l_ for l_ in fo2.axes[0].get_lines() if not str(l_.get_label()).startswith("_")]
    assert len(sol) == 2 and abs(np.nanmedian(sol[1].get_ydata()) - np.nanmedian(sol[0].get_ydata()) - 3.0) < 1e-6, \
        "疊圖平移要照 Y 軸單位每條往上移"
    fo3 = Figure()
    L3.lockin3(fo3, [Item(ds, "30 mK", "C0"), Item(ds2, "40 mK", "C1")],
               dict(p3, panels=L3.PANELS[3], offset=3.0, item_offset={82: 10.0}))
    sol = [l_ for l_ in fo3.axes[0].get_lines() if not str(l_.get_label()).startswith("_")]
    assert abs(np.nanmedian(sol[1].get_ydata()) - np.nanmedian(sol[0].get_ydata()) - 10.0) < 1e-6, "逐條平移"
    rs = L3.lockin3(fs, [Item(ds_sp, "30 mK", "C0")], dict(p3, lk_spikes="81:100, 81:500, 99:1"))   # v2.71 的參數還是有用
    yv = fs.axes[1].get_lines()[0].get_ydata()
    assert np.isnan(yv[100]) and np.isnan(yv[500]) and "移除了 2 個跳點" in rs.text
    assert any(t_.startswith("⇢ 把這裡記的 2 個跳點搬到共用的") for t_, _f in rs.actions)
    assert Rsp[100] == dvdi[100] * amp * 5                                               # 原始資料沒動
    from .core import spikes as _SP
    from .analysis1d._common import erasable_of
    _SP.clear()
    _SP.toggle(81, "meas_voltage_Lockin1", [100, 500], on=True)                         # v2.72.0：共用的（記在那一筆資料上）
    try:
        fs0 = Figure()
        rs0 = L3.lockin3(fs0, [Item(ds_sp, "30 mK", "C0")], p3)
        yv = fs0.axes[1].get_lines()[0].get_ydata()
        assert np.isnan(yv[100]) and np.isnan(yv[500]) and "移除了 2 個跳點" in rs0.text
        assert any(t_.startswith("⌫ 自動找跳點") for t_, _f in rs0.actions), [t_ for t_, _f in rs0.actions]
        _er = [e for e in erasable_of(fs0) if e[2] == "meas_voltage_Lockin1"]
        assert _er and len(_er[0][5]) == len(Rsp), "lock-in 三張的 dV/dI 沒交給橡皮擦"
    finally:
        _SP.clear()
    # ③ 橫軸直流 V 時一樣標 MAR、找谷（谷在 2Δ/n，n = 1, 2, 3）
    d0 = 0.2e-3
    Vf = np.linspace(-0.6e-3, 0.6e-3, 4001)
    Rf = 1000 + 150 * (np.abs(Vf) < 2 * d0)
    for n in (1, 2, 3):
        Rf = Rf - 120 * np.exp(-((np.abs(Vf) - 2 * d0 / n) / 5e-6) ** 2)
    If = np.cumsum(np.gradient(Vf) / Rf)
    If -= np.interp(0, Vf, If)
    Im = np.linspace(If.min(), If.max(), 1501)
    Vm = np.interp(Im, If, Vf)
    Rm = np.interp(Vm, Vf, Rf)
    ds_m = Dataset(run_id=81, info=info, data={"appl_current": Im, "meas_voltage_K2": Vm, "meas_voltage_Lockin1": Rm * amp,
                                               "meas_voltage_Lockin1_P": np.full(len(Im), -5.0)},
                   units=units, dependents=names, setpoints=["appl_current"])
    rm = L3.lockin3(Figure(), [Item(ds_m, "30 mK", "C0")], dict(p3, lk_x=L3.XAXES[1], aux_k2=False, aux_mar=True,
                                                                  aux_dips=True))
    ns = sorted({round(r_[4]) for r_ in rm.export["mar_dips"][1] if np.isfinite(r_[4])})
    assert {1, 2, 3} <= set(ns) and abs(float(dict(rm.cards)["Δ(0)"].split()[0]) - 0.2) < 0.01, (ns, rm.cards)
    rI = L3.lockin3(Figure(), [Item(ds_m, "30 mK", "C0")], dict(p3, aux_k2=False))
    assert "mar_dips" not in rI.export                                              # 橫軸是 I 時不標 MAR
    fv = Figure()
    L3.lockin3(fv, [it], dict(p3, lk_x=L3.XAXES[1], panels=L3.PANELS[3]))
    assert len(fv.axes) == 1 and fv.axes[0].get_xlabel().startswith("V"), fv.axes[0].get_xlabel()
    xv = fv.axes[0].get_lines()[0].get_xdata()
    xu = {"μV": 1e-6, "mV": 1e-3, "V)": 1.0}
    sc = next(v_ for k_, v_ in xu.items() if k_ in fv.axes[0].get_xlabel())
    assert abs(np.nanmax(xv) * sc - (1e-6 - Ic) * Rn) < 1e-9, (np.nanmax(xv), fv.axes[0].get_xlabel())
    # dV/dI 對 V（資料處理 lock-in）：V 用同一筆的直流電壓，不是積分
    old = list(RG.PREFERRED_MEASURED)
    try:
        RG.PREFERRED_MEASURED[:] = ["meas_voltage_Lockin1"]
        itl = Item(ds, "30 mK", "C0", steps=[PL.new_step("lockin")])
        assert D1.pre_order(itl.curve().y) == 1
        rv = D1.derivative_vs_v(Figure(), [itl], dict(defaults_for(reg[D1.NAME_V]), aux_dips=False, aux_mar=False))
        assert "直流電壓通道" in rv.text, rv.text[:200]
    finally:
        RG.PREFERRED_MEASURED[:] = old
    return "交流激發：儀器設定 > 名稱 > 檔名；lock-in 三張（V–I、dV/dI、相位；橫軸可以是直流 V）；dV/dI 對 V 用直流 V"


def check_lockin():
    """lock-in 訊號：÷ 激發 → dV/dI（Ω）、當成已經微分一次（要 dV/dI 直接用、二次只再微分一次）、Ic 找 dV/dI 峰。"""
    from matplotlib.figure import Figure
    from .core import measurement as M
    from .core import pipeline as PL
    from .core.registry import defaults_for, load_analyses
    from .analysis1d import derivative as D1
    from .analysis2d import _common as C
    I = np.linspace(-100e-9, 100e-9, 401)
    Ic = 40e-9
    dvdi = np.where(np.abs(I) < Ic, 50.0, 2000.0) + 3000.0 * np.exp(-((np.abs(I) - Ic) / 2e-9) ** 2)
    amp = 5e-10
    c = M.Curve(M.Axis("appl_current", "A", I), M.Axis("meas_voltage_Lockin1", "V", dvdi * amp), "current_bias")
    st = [dict(PL.new_step("lockin"), amp="5e-10")]
    c2 = PL.apply_curve(c, st)
    assert np.allclose(c2.y.values, dvdi) and c2.y.unit == "Ω" and c2.y.d_order == 1, (c2.y.unit, c2.y.sym)
    assert "dV/dI" in c2.y.sym, c2.y.sym
    plain_c = M.Curve(c.x, M.Axis("meas_voltage_K2", "V", dvdi * amp), "current_bias")
    assert PL.apply_curve(plain_c, st) is plain_c, "不是 lock-in 通道不應該被處理"
    st2 = st + [PL.new_step("deriv")]
    c3 = PL.apply_curve(c, st2)
    assert c3.y.sym == "$d^{2}V/dI^{2}$" and c3.y.unit == "Ω/A", (c3.y.sym, c3.y.unit)

    class It:
        def __init__(self, cc=None, mm=None):
            self.c, self.m, self.run_id, self.label, self.color, self.T = cc, mm, 1, "run 1", "C0", 0.04

        def curve(self):
            return self.c

        def map2d(self):
            return self.m
    reg = {a.name: a for lst in load_analyses().values() for a in lst}
    a = reg["微分 dV/dI · dI/dV"]
    p = defaults_for(a)
    ders, yl, sd = D1.derivatives([c2], p)
    x, d = ders[0]
    assert np.allclose(np.interp(I, x, d), dvdi) and "dV/dI" in yl and "Ω" in yl, yl   # 一次 = 直接用
    p2 = dict(p, d_order="二次微分")
    ders, yl2, _ = D1.derivatives([c2], p2)
    assert "d^{2}V/dI^{2}" in yl2 and len(ders[0][0]) >= len(I) - 3, yl2
    Res = D1.derivative(Figure(), [It(c2)], p)
    assert Res.text
    # 2D：Ic(B) 直接找 dV/dI 峰
    B = np.linspace(-1e-3, 1e-3, 21)
    icb = 40e-9 * np.abs(np.sinc(B / 0.6e-3)) + 5e-9
    S, F = np.meshgrid(B, I, indexing="ij")
    Z = (np.where(np.abs(F) < icb[:, None], 50.0, 2000.0)
         + 3000.0 * np.exp(-((np.abs(F) - icb[:, None]) / 2e-9) ** 2)) * amp
    m = M.Map2D(M.Axis("y_field", "T", S), M.Axis("appl_current", "A", F), M.Axis("meas_voltage_Lockin1", "V", Z),
                "current_bias")
    m2 = PL.apply_map(m, st)
    assert C.pre_order(m2) == 1
    _s, _f, Dz, _w, unit = C.derivative_si(m2, 0, "fast", 1)
    assert unit == "Ω" and np.allclose(Dz, Z / amp), unit
    _s, _f, D2, _w, unit2 = C.derivative_si(m2, 0, "fast", 2)
    assert unit2 == "Ω/A" and D2.shape[1] == Z.shape[1] - 1, (unit2, D2.shape)
    p_, n_ = C.ic_rows(m2.fast.values, m2.z.values, C.IC_METHODS[0], 5e-4, 0, True, None, 1)
    assert np.nanmax(np.abs(p_ - icb)) < 1.5e-9 and np.nanmax(np.abs(n_ - icb)) < 1.5e-9, (p_ - icb)
    assert PL.is_lockin("meas_voltage_Lockin1") and PL.is_lockin("meas_X_SR830") and not PL.is_lockin("meas_voltage_K2")
    # 激發振幅：這一筆手動填的 → 名稱裡的 Iac=… → 資料處理的預設值 → 1 nA
    st0 = PL.new_step("lockin")
    assert PL.lockin_amp(st0, "IV, Iac=5e-10, BG")[0] == 5e-10
    assert PL.lockin_amp(st0, "IV, I_ac=2nA")[0] == 2e-9
    assert PL.lockin_amp(st0, "IV, Iac=5e-10", 1e-9) == (1e-9, "這一筆手動填的")
    assert PL.lockin_amp(dict(st0, amp="3e-10"), "IV")[0] == 3e-10 and PL.lockin_amp(dict(st0, amp="3e-10"), "Iac=4e-10")[0] == 4e-10
    assert PL.lockin_amp(st0, "IV")[1] == PL.LOCKIN_SRC_NONE
    c_auto = PL.apply_curve(c, [PL.new_step("lockin")], "IV, Iac=5e-10")
    assert np.allclose(c_auto.y.values, dvdi), "從名稱讀的 Iac 沒有用上"
    c_over = PL.apply_curve(c, [PL.new_step("lockin")], "IV, Iac=5e-10", 1e-9)
    assert np.allclose(c_over.y.values, dvdi / 2), "這一筆手動填的振幅沒有用上"
    # 同一筆有兩個量測通道（DC 的 K2、lock-in）：介面選的通道優先
    from .core import registry as RG

    class DS:
        def __init__(self):
            self.dependents = ["meas_voltage_K2", "meas_voltage_Lockin1"]
            self.info = type("I", (), dict(T_K=0.04))()
            self.run_id = 1

        def curve(self, measured=None):
            return measured or self.dependents[0]
    old = list(RG.PREFERRED_MEASURED)
    try:
        it = RG.Item(DS(), "run 1", "C0")
        assert it.measured is None and it.curve() == "meas_voltage_K2"
        RG.PREFERRED_MEASURED[:] = ["meas_voltage_Lockin1"]
        assert it.measured == "meas_voltage_Lockin1" and it.curve() == "meas_voltage_Lockin1"
        RG.PREFERRED_MEASURED[:] = ["meas_voltage_X"]
        assert it.measured is None
    finally:
        RG.PREFERRED_MEASURED[:] = old
    return "÷ 激發 → dV/dI、二次微分只再微分一次、Ic = dV/dI 峰、量測通道可以選"


def check_cnp_line():
    """雙閘極電荷中性線：找回斜率、截距，由斜率反推頂部 hBN 厚度；陡的脊線、軸對調也要對。只用假資料。"""
    from matplotlib.figure import Figure
    from .core import gatecal as G
    from .core import measurement as M
    from .analysis2d import cnp_line as CL
    rng = np.random.default_rng(4)
    old = dict(G.GATE_CAL)
    try:
        G.apply({"appl_BG": dict(material="SiO₂", eps_r=3.9, d_nm=280, V0=0.0),
                 "appl_TG": dict(material="hBN", eps_r=3.5, d_nm=30, V0=0.0)})
        Cb = G.capacitance(G.get("appl_BG"))
        d_true = 57.8
        a_true = -Cb / (G.EPS0 * 3.5 / (d_true * 1e-9))           # ≈ −0.23
        b_true = -0.45

        def mk(a, b, nb=81, nt=241, swap=False):
            vb = np.linspace(-20, 20, nb)
            vt = np.linspace(-15, 15, nt)
            B2, T2 = np.meshgrid(vb, vt, indexing="ij")
            dist = (T2 - (a * B2 + b)) / np.sqrt(1 + a * a)
            Z = (40 + 100 / (1 + (dist / 0.8) ** 2)) * 1e-6 + rng.normal(0, 3e-6, B2.shape)
            if swap:
                return T2.T, B2.T, Z.T                               # 慢軸 = TG、快軸 = BG
            return B2, T2, Z
        B2, T2, Z = mk(a_true, b_true)
        f = CL.ridge_fit(B2, T2, Z)
        assert abs(f["a"] - a_true) < 0.01 * abs(a_true) and abs(f["b"] - b_true) < 0.05, (f["a"], a_true, f["b"])
        Ct, dt = CL.thickness_from_slope(f["a"], G.get("appl_BG"), 3.5)
        assert abs(dt - d_true) < 1.5, dt
        T2s, B2s, Zs = mk(a_true, b_true, swap=True)
        f2 = CL.ridge_fit(B2s, T2s, Zs)
        assert abs(f2["a"] - a_true) < 0.01 * abs(a_true), f2["a"]
        B3, T3, Z3 = mk(-3.0, 1.0)                                   # 很陡：改成沿 V_b 找
        f3 = CL.ridge_fit(B3, T3, Z3)
        assert f3["along"] == "b" and abs(f3["a"] + 3.0) < 0.06 and abs(f3["b"] - 1.0) < 0.3, (f3["a"], f3["b"])

        class It:
            def __init__(self):
                self.m = M.Map2D(M.Axis("appl_BG", "V", B2), M.Axis("appl_TG", "V", T2), M.Axis("V", "V", Z), "generic")
                self.info = type("I", (), dict(exp_name="IV, I=4e-8, BG_26, TG_10"))()
                self.run_id, self.label, self.color, self.T = 1, "run 1", "C0", 0.04

            def map2d(self):
                return self.m
        from .core.registry import defaults_for, load_analyses
        a = next(x for lst in load_analyses().values() for x in lst if x.name == "雙閘極：電荷中性線的原點與斜率")
        res = CL.cnp_line(Figure(), [It()], defaults_for(a))
        cards = dict(res.cards)
        assert abs(float(cards["斜率"]) - a_true) < 0.01 and "hBN 厚度" in cards, res.cards
        assert len(res.actions) == 2 and "d_t = ε₀ε_r / C_t" in res.text, res.text
        got = {}

        class App:
            def update_gatecal(self, name, replot=True, **kw):
                got.setdefault(name, {}).update(kw)

            def calibrate_gates(self, changes, dual=None, replot=True, msg="", src=""):
                for k, v in changes.items():
                    got.setdefault(k, {}).update(v)
                got["__dual__"] = dual
                got["__src__"] = src
        res.actions[0][1](App())
        assert abs(got["appl_TG"]["d_nm"] - d_true) < 1.5 and "V0" in got["appl_BG"], got
        # 自動校正之後：n–D 的 n = 0 線就是擬合的中性線
        nb, nt, vb0_, vt0_, _src = got["__dual__"]
        G.apply({"appl_BG": dict(material="SiO₂", eps_r=3.9, d_nm=280, V0=got["appl_BG"]["V0"]),
                 "appl_TG": dict(material="hBN", eps_r=3.5, d_nm=got["appl_TG"]["d_nm"], V0=got["appl_TG"]["V0"]),
                 "__dual__": dict(b=nb, t=nt, Vb0=vb0_, Vt0=vt0_)})
        off = G.dual_offsets("appl_BG", "appl_TG")
        xs = np.array([-15.0, 0.0, 12.0])
        nline, _D = G.dual(xs, f["a"] * xs + f["b"], G.get("appl_BG"), G.get("appl_TG"), off[:2])
        assert np.all(np.abs(nline) < 0.02 * 1e16), nline / 1e16
        assert abs(G.density(-f["b"] / f["a"], G.get("appl_BG"))) < 1e13      # 單閘極 V₀ = 截距
        assert "中性線" in got["__src__"], got["__src__"]
        # 拖曳 D = 0 星號：只能沿著中性線動，放開 → 參數 d0_vb；n–D 預覽跟著平移
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib.backend_bases import MouseEvent
        G.apply(old)
        G.apply({"appl_BG": dict(material="SiO₂", eps_r=3.9, d_nm=280, V0=0.0),
                 "appl_TG": dict(material="hBN", eps_r=3.5, d_nm=30, V0=0.0)})
        fig = Figure(figsize=(11, 6.5))
        FigureCanvasAgg(fig)
        res = CL.cnp_line(fig, [It()], defaults_for(a))
        fig.canvas.draw()
        ax_m = fig.axes[0]
        star = next(ln for ln in ax_m.lines if ln.get_marker() == "*")
        x0_, y0_ = star.get_xdata()[0], star.get_ydata()[0]
        req = {}
        res.on_click.request_params = lambda d, msg="": req.update(d)
        px, py = ax_m.transData.transform((x0_, y0_))
        tx, ty = ax_m.transData.transform((x0_ + 6, y0_ + 3))
        for nm, (xx_, yy_) in (("button_press_event", (px, py)), ("motion_notify_event", (tx, ty)),
                               ("button_release_event", (tx, ty))):
            ev = MouseEvent(nm, fig.canvas, xx_, yy_, button=1)
            res.on_click(ev)
        x1 = float(req.get("d0_vb", "nan"))
        assert abs(x1 - (x0_ + 6)) < 0.3, (req, x0_)
        assert abs(star.get_ydata()[0] - (f["a"] * star.get_xdata()[0] + f["b"])) < 1e-6, "星號離開了中性線"
        res2 = CL.cnp_line(Figure(), [It()], dict(defaults_for(a), d0_vb=req["d0_vb"]))
        assert "手動" in res2.text and any(c[0] == "D = 0" for c in res2.cards), res2.cards
        # 好幾筆分段掃的 run 合併成一張再找（步階不同、範圍不同）
        class Part:
            def __init__(self, rid, sl, step):
                Bp, Tp = B2[sl][::step], T2[sl][::step]
                self.m = M.Map2D(M.Axis("appl_BG", "V", Bp), M.Axis("appl_TG", "V", Tp), M.Axis("V", "V", Z[sl][::step]),
                                 "generic")
                self.info = type("I", (), dict(exp_name="IV, I=4e-8, BG_26, TG_10"))()
                self.run_id, self.label, self.color, self.T = rid, f"run {rid}", "C0", 0.04

            def map2d(self):
                return self.m
        parts = [Part(1, slice(0, 30), 1), Part(2, slice(30, 55), 1), Part(3, slice(55, 81), 2)]
        res3 = CL.cnp_line(Figure(), parts, defaults_for(a))
        assert "合併 3 筆" in res3.text, res3.text[:300]
        assert abs(float(dict(res3.cards)["斜率"]) - a_true) < 0.01, res3.cards
        # 來源紀錄：每個值是從哪裡來的、什麼時候；變更紀錄
        g = G.record_changes({}, {"appl_TG": {"d_nm": 57.8}}, "run 228 中性線斜率反推")
        g = G.record_changes(g, {"appl_TG": {"V0": -2.0}}, "R vs Vg 中性點 run 139")
        assert g["appl_TG"]["hist"]["d_nm"]["src"] == "run 228 中性線斜率反推"
        assert g["appl_TG"]["hist"]["V0"]["src"] == "R vs Vg 中性點 run 139"
        G.apply(g)
        assert "斜率反推" in "".join(G.formula_lines("appl_TG")) and "R vs Vg" in G.provenance_text("appl_TG")
        lt = G.log_text(g)
        assert "厚度 d" in lt and "V₀" in lt and lt.index("R vs Vg") < lt.index("斜率反推"), lt
        return f"斜率 {f['a']:.4f}（真值 {a_true:.4f}）→ hBN {dt:.1f} nm（真值 {d_true} nm）"
    finally:
        G.apply(old)


def check_b0_fallback():
    """找 B₀：電壓門檻用不了（μV 訊號、超導段有背景電阻）時自動改用斜率變化最大；一般超導資料照舊用門檻。
    假資料仿照只掃正電流、有 640 Ω 背景、切換只跳幾 μV 的 lock-in 量測（run 215 那種）。"""
    from .analysis2d import _common as C
    from .core import measurement as M
    rng = np.random.default_rng(11)
    Bv = np.linspace(-800e-6, 800e-6, 161)
    Iv = np.linspace(0, 220e-9, 100)
    B2, I2 = np.meshgrid(Bv, Iv, indexing="ij")
    Ic = 160e-9 * np.clip(1 - np.abs(B2 - 50e-6) / 900e-6, 0.05, None)
    jump = np.where(I2 > Ic, 6e-6 + 30 * (I2 - Ic), 0)
    out = []
    for R_bg, thr_mV, why in ((640, 0.5, "找不到切換"), (5000, 0.5, "背景電阻")):
        V = R_bg * I2 + jump + rng.normal(0, 0.15e-6, I2.shape)
        info = {}
        b0, pk, _ = C.find_B0(B2, I2, V, thr_mV, info=info)
        assert info["how"] == "斜率（自動改用）" and why in info["why"], info
        assert abs(b0 - 50e-6) < 25e-6 and abs(pk - 160e-9) < 6e-9, (R_bg, b0, pk)
        out.append(f"{R_bg} Ω → B₀ {b0 * 1e6:.0f} μT")
    V2 = np.where(I2 > Ic, 2e-3 + 5e5 * (I2 - Ic), 0) + rng.normal(0, 1e-6, I2.shape)   # 一般超導：V ≈ 0 → 跳 mV
    info = {}
    b0, pk, _ = C.find_B0(B2, I2, V2, 0.5, info=info)
    assert info["how"] == "門檻" and not info["why"] and abs(b0 - 50e-6) < 25e-6, (info, b0)
    # 色圖頁面：shift 打勾也畫得出來，文字結果說明改用斜率法
    from matplotlib.figure import Figure
    from .core import measurement as M
    from .core.registry import defaults_for, load_analyses
    from .analysis2d import color_map as CM

    class It:
        def __init__(self, V):
            self.m = M.Map2D(M.Axis("y_field", "T", B2), M.Axis("appl_current", "A", I2), M.Axis("meas_voltage_Lockin1", "V", V),
                             "current_bias")
            self.info = type("I", (), dict(exp_name="IV_I+_17, V+_16, V-_28, I-_27, BG_26=-20V, TG_10=-15V, By, T_150mk",
                                           mode_short="B⊥×I→V"))()
            self.run_id, self.label, self.color, self.T = 215, "run 215", "C0", 0.15

        def map2d(self):
            return self.m
    a = next(x for lst in load_analyses().values() for x in lst if x.name == "色圖（量測值）+ 點擊切線")
    fig = Figure()
    res = CM.value_map(fig, [It(640 * I2 + jump)], dict(defaults_for(a), shift=True, b0_thr=0.5))
    assert "自動改用「斜率變化最大」" in res.text, res.text
    # lock-in 通道：標成交流振幅 V_ac（和直流 V–I、dV/dI 物理意義不同）
    assert "交流電壓振幅 V_ac" in res.text, res.text
    labs = [x.get_ylabel() for x in fig.axes] + [x.get_xlabel() for x in fig.axes]
    assert any("V$_\\mathrm{ac}$" in t for t in labs), labs
    # 切換電流頁：門檻法不適合 → 一鍵改斜率法；右下門檻檢查畫背景斜率線，門檻被背景爬過去時警告
    from .analysis2d import switching as SW
    asw = next(x for lst in load_analyses().values() for x in lst if x.name == "切換電流 Ic vs B（磁場）")
    fig = Figure(figsize=(9, 6))
    res = SW.switching(fig, [It(5000 * I2 + jump)], dict(defaults_for(asw), shift=True, check=True, thr=0.5))
    assert any(t.startswith("改用斜率") for t, _f in res.actions), res.actions
    ax3 = next(x for x in fig.axes if x.get_title().startswith("門檻檢查"))
    bgl = next(ln for ln in ax3.get_lines() if ln.get_label().startswith("背景 R"))
    assert len(bgl.get_xdata()) == 2 and "kΩ" in bgl.get_label() and "背景電阻" in ax3.get_title(), \
        (bgl.get_label(), ax3.get_title())
    R_shown = float(bgl.get_label().split("=")[1].split("kΩ")[0])
    assert abs(R_shown - 5.0) < 0.3, bgl.get_label()
    fig = Figure(figsize=(9, 6))                       # 一般超導（V ≈ 0）：背景小到可以忽略 → 不畫背景線
    SW.switching(fig, [It(V2)], dict(defaults_for(asw), shift=True, check=True))
    ax3 = next(x for x in fig.axes if x.get_title().startswith("門檻檢查"))
    assert not any(ln.get_label().startswith("背景 R") and len(ln.get_xdata()) for ln in ax3.get_lines()), \
        [ln.get_label() for ln in ax3.get_lines()]
    # 磁場只掃一邊（0 → 1 mT，使用者 2026-12-15 run 36）：找不出對稱中心 B₀ → 不平移，0 在最左邊（和 plottr 一樣）
    assert C.one_sided(np.linspace(0, 1e-3, 11)) and C.one_sided(np.linspace(-2e-3, 0, 11)) \
        and C.one_sided(np.linspace(0.5e-3, 1.5e-3, 11)) and C.one_sided(np.linspace(-1e-5, 1e-3, 11)) \
        and not C.one_sided(np.linspace(-0.8e-3, 0.8e-3, 11)) and not C.one_sided(np.linspace(-0.2e-3, 1e-3, 11))
    B1, I1 = np.meshgrid(np.linspace(0, 1e-3, 101), Iv, indexing="ij")
    Ic1 = 90e-9 * (1 - 0.5 * B1 / 1e-3)
    V1 = np.where(I1 > Ic1, 2e-3 + 5e5 * (I1 - Ic1), 0)
    it1 = It(V1)
    it1.m = M.Map2D(M.Axis("y_field", "T", B1), M.Axis("appl_current", "A", I1), M.Axis("meas_voltage_K2", "V", V1),
                    "current_bias")
    v1 = C.load_view(it1, shift=True)
    assert v1.origin == 0 and "只掃一邊" in v1.note and abs(v1.s_axis[0]) < 1e-9, (v1.origin, v1.note)
    fig = Figure()
    res = CM.value_map(fig, [it1], dict(defaults_for(a), shift=True))
    assert "只掃一邊" in res.text and "₀ = " not in res.text.split("只掃一邊")[0][-30:], res.text
    assert v1.shift_state == "one_sided" and v1.b0_suggest is not None and abs(v1.b0_suggest) < 50, v1.b0_suggest
    assert any(t.startswith("對準 B₀") for t, _f in res.actions), res.actions          # 一鍵：把切換電流最大的位置填進 X 軸平移
    assert any("原始數據，沒有平移" in ax.get_title() for ax in fig.axes), [ax.get_title() for ax in fig.axes]
    got = {}

    class _App:
        def set_params(self, values, message=""):
            got.update(values)
    next(f for t, f in res.actions if t.startswith("對準 B₀"))(_App())
    assert abs(float(got["x0"]) - v1.b0_suggest) < 1e-6, got
    v2 = C.load_view(It(V2), shift=True)                       # 跨過 0 的照舊平移
    assert abs(v2.origin - 50e-6) < 25e-6 and v2.shift_state == "auto", (v2.origin, v2.shift_state)
    # 跨過 0 只有一點點（−0.05 → 1 mT）：平移但提醒可能不準，一鍵「不要平移」
    assert C.small_cross(np.linspace(-0.05e-3, 1e-3, 11)) and not C.small_cross(np.linspace(-0.8e-3, 0.8e-3, 11))
    B3, I3 = np.meshgrid(np.linspace(-0.05e-3, 1e-3, 106), Iv, indexing="ij")
    Ic3 = 90e-9 * (1 - 0.5 * np.abs(B3) / 1e-3)
    it3 = It(V1)
    it3.m = M.Map2D(M.Axis("y_field", "T", B3), M.Axis("appl_current", "A", I3),
                    M.Axis("meas_voltage_K2", "V", np.where(I3 > Ic3, 2e-3 + 5e5 * (I3 - Ic3), 0)), "current_bias")
    v3 = C.load_view(it3, shift=True)
    assert v3.shift_state == "small_cross" and "可能不準" in v3.note, v3.note
    assert [t for t, _f in C.shift_actions(v3)] == ["不要平移（照原始數據）"]
    # 多筆 Ic(B) 疊圖「每筆以自己的 B₀ 為中心」：有的只掃一邊、有的跨過 0 → 每一筆寫有沒有平移、平移多少
    from .analysis2d import ic_overlay as ICO
    aic = next(x for lst in load_analyses().values() for x in lst if x.name == "多筆 Ic(B) 疊圖（干涉圖案比較）")
    it2 = It(V2)
    it2.run_id, it2.label = 216, "run 216"
    it1.run_id, it1.label = 36, "run 36"
    res = ICO.ic_overlay(Figure(figsize=(9, 6)), [it1, it2], dict(defaults_for(aic), center=True,
                                                                     ic_method=C.IC_METHODS[0]))
    l36 = next(l for l in res.text.splitlines() if l.startswith("run   36"))
    l216 = next(l for l in res.text.splitlines() if l.startswith("run  216"))
    assert "只掃一邊，沒有平移" in l36 and "平移 " in l216 and "沒有平移" not in l216, (l36, l216)
    # v2.57.0：只掃一邊時色圖上用點虛線標出建議的 B₀（按「對準 B₀」之前就看得到）；關掉「在 B₀ 畫虛線」就不畫
    fig = Figure()
    CM.value_map(fig, [it1], dict(defaults_for(a), shift=True, aux_b0line=True))   # v2.74.0：輔助，預設關
    marks = [t for ax in fig.axes for t in ax.texts if "建議 B" in t.get_text()]
    assert len(marks) == 1 and abs(marks[0].get_position()[0] - v1.b0_suggest) < 1e-9, marks
    fig = Figure()
    CM.value_map(fig, [it1], dict(defaults_for(a), shift=True, aux_b0line=False))
    assert not [t for ax in fig.axes for t in ax.texts if "建議 B" in t.get_text()]
    fig = Figure()                                             # 跨過 0 的（有平移）：照舊在 0 畫虛線，不畫「建議」
    CM.value_map(fig, [It(V2)], dict(defaults_for(a), shift=True))
    assert not [t for ax in fig.axes for t in ax.texts if "建議 B" in t.get_text()]
    # 按過「對準 B₀」（X 軸平移有填）：「↺ 回到不平移」一鍵清掉；跨過 0 的資料清掉後是回到自動找 B₀
    v1m = C.load_view(it1, shift=True, manual=f"{v1.b0_suggest:.6g}")
    acts = C.shift_actions(v1m)
    assert v1m.shift_state == "manual" and [t for t, _f in acts] == ["↺ 回到不平移（原始數據）"], acts
    got.clear()
    acts[0][1](_App())
    assert got == {"x0": ""}, got
    v2m = C.load_view(It(V2), shift=True, manual="0.05")
    assert [t for t, _f in C.shift_actions(v2m)] == ["↺ 清掉 X 軸平移（回到自動找 B₀）"], C.shift_actions(v2m)
    assert C.load_view(It(V2), shift=False, manual="0.05").revert == "↺ 回到不平移（原始數據）"
    # 「跨過 0 太少就提醒」的門檻可以調（%）：0 = 不提醒；看不懂的值用預設 10%
    assert C.cross_frac("") == C.SMALL_CROSS and C.cross_frac("abc") == C.SMALL_CROSS and C.cross_frac("3") == 0.03
    assert C.small_cross(np.linspace(-0.05e-3, 1e-3, 11), 0.03) is None
    assert C.load_view(it3, shift=True, cross=0).shift_state == "auto"
    assert C.load_view(it3, shift=True, cross="20").shift_state == "small_cross"
    # 批次分析（磁場）：每一筆寫有沒有平移、平移多少，和介面的文字一致；只掃一邊時軸名稱不寫 −B0
    from .batch.jobs import field as BF

    class _Ctx:
        db = type("D", (), dict(path="/nonexistent/x.db"))()

        def __init__(self):
            self.notes = []

        def log(self, m):
            self.notes.append(str(m))
    cx = _Ctx()
    for rid, (Bg, Ig, Vg) in ((36, (B1, I1, V1)), (216, (B2, I2, V2)), (17, (B3, I3, it3.m.z.values))):
        b0_, how_, sh_ = BF._b0(cx, Bg, Ig, Vg, {"shift_B0": True})
        if rid == 36:
            assert b0_ == 0 and not sh_ and "只掃一邊" in how_ and "沒有平移" in how_, how_
        elif rid == 216:
            assert sh_ and how_.startswith("平移 ") and abs(b0_ - 50e-6) < 25e-6 and "不準" not in how_, how_
        else:
            assert sh_ and "可能不準" in how_, how_
        BF._log_shifts(cx, [])
    BF._log_shifts(cx, [(36, "只掃一邊（沒有跨過 0），沒有平移"), (216, "平移 +0.05 mT")])
    assert cx.notes[-3] == "每一筆有沒有平移：" and cx.notes[-2].startswith("  run   36：只掃一邊"), cx.notes
    assert BF._b0(cx, B2, I2, V2, {})[1] == "沒有平移（shift_B0 = false）"
    # ⇄ 交換 X / Y：掃描軸（電流）放 X、磁場放 Y；只掃一邊的建議 B₀ 虛線（垂直線）不畫
    from .core import registry as RGw
    for fn_ in (CM.value_map, CM.derivative_map):
        a_w = next(x for lst in RGw.ANALYSES.values() for x in lst if x.func is fn_)
        fig = Figure()
        fn_(fig, [it1], dict(defaults_for(a_w), shift=True, swap=True))
        ax_s = fig.axes[0]
        assert "I" in M.plain(ax_s.get_xlabel()) and "B" in M.plain(ax_s.get_ylabel()), (ax_s.get_xlabel(), ax_s.get_ylabel())
        assert not [t for t in ax_s.texts if "建議 B" in t.get_text()]
        fig0 = Figure()
        fn_(fig0, [it1], dict(defaults_for(a_w), shift=True))
        assert "B" in M.plain(fig0.axes[0].get_xlabel()) and "I" in M.plain(fig0.axes[0].get_ylabel())
        assert np.allclose(sorted(ax_s.get_ylim()), sorted(fig0.axes[0].get_xlim()), rtol=0.05)
    # ⇄ 也在「切換電流」（只換左邊色圖、切換點跟著換）和「指定位置疊圖」（在電流選位置、曲線對磁場）
    from .analysis2d import switching as SWm, overlay as OVm
    a_sw = next(x for lst in RGw.ANALYSES.values() for x in lst if x.func is SWm.switching)
    for swp in (False, True):
        fig = Figure()
        SWm.switching(fig, [It(V2)], dict(defaults_for(a_sw), swap=swp))
        ax_l = fig.axes[0]
        xl, yl = M.plain(ax_l.get_xlabel()), M.plain(ax_l.get_ylabel())
        assert (("B" in yl and "I" in xl) if swp else ("B" in xl and "I" in yl)), (swp, xl, yl)
        pts = [ln for ln in ax_l.lines if ln.get_label() == "Ic+"][0]
        fin = np.isfinite(np.asarray(pts.get_xdata() if swp else pts.get_ydata(), float))
        assert fin.any() and np.nanmax(np.abs(np.asarray(pts.get_xdata() if swp else pts.get_ydata(), float))) > 0
    a_ov = next(x for lst in RGw.ANALYSES.values() for x in lst if x.func is OVm.position_overlay)
    fig = Figure()
    res_ov = OVm.position_overlay(fig, [It(V2)], dict(defaults_for(a_ov), swap=True, positions="50, 150", tol="",
                                                       shift=False))
    ax_o = fig.axes[-1]
    assert "B" in M.plain(ax_o.get_xlabel()) and len(ax_o.lines) == 2, (ax_o.get_xlabel(), len(ax_o.lines))
    assert "I" in res_ov.text.split("目標")[1] or "μA" in res_ov.text or "nA" in res_ov.text, res_ov.text[:200]
    # 小標題右邊的狀態
    assert C.shift_status(v1) == "只掃一邊，沒有平移" and C.shift_status(v1m).startswith("手動：原點 ")
    assert C.shift_status(v2).startswith("自動：B₀ = ") and "可能不準" in C.shift_status(v3), C.shift_status(v3)
    assert C.b0_status(v1) == {C.B0_SECTION: "只掃一邊，沒有平移"}
    # 「建議 B₀」小字、虛線帶著位置（介面點一下就對準）
    fig = Figure()
    CM.value_map(fig, [it1], dict(defaults_for(a), shift=True, aux_b0line=True))
    assert [getattr(t, "_b0_align", None) for ax in fig.axes for t in ax.texts if "建議 B" in t.get_text()] \
        == [v1.b0_suggest]
    # 批次的提醒門檻：設定檔寫了用設定檔，沒寫用介面在這個資料庫設的（per_run_settings.json 的 cross_pct），都沒有用 10
    assert BF._cross_pct(cx, {"small_cross_pct": 3}) == (3, "設定檔") and BF._cross_pct(cx, {}) == (None, "預設")
    from .core import tmpfiles as _TMPc
    d_cr = _TMPc.mkdtemp("lta_crosspct_")
    try:
        os.makedirs(os.path.join(d_cr, "01 Figure", "gui"))
        with open(os.path.join(d_cr, "01 Figure", "gui", "per_run_settings.json"), "w", encoding="utf-8") as f:
            json.dump({"s.db": {"__params__": {"色圖": {"cross_pct": "20"}}}}, f)
        cx.db = type("D", (), dict(path=os.path.join(d_cr, "s.db")))()
        assert BF._cross_pct(cx, {}) == ("20", "介面的設定"), BF._cross_pct(cx, {})
        how20 = BF._b0(cx, B3, I3, it3.m.z.values, {"shift_B0": True})[1]
        assert "< 20%，介面的設定" in how20, how20
        assert "不準" not in BF._b0(cx, B3, I3, it3.m.z.values, {"shift_B0": True, "small_cross_pct": 0})[1]
    finally:
        _TMPc.remove(d_cr)
    # 其他頁也分區：切換電流頁「斜率法」「Fraunhofer 擬合」「扣背景」各一區，同一類排在一起
    from .core import registry as RGs
    order_sw = RGs.by_section(asw.params)
    secs = [q.section for q in order_sw if q.section]
    assert [k for k in ("切換電流怎麼找", "對準磁場中心 B₀", "Fraunhofer 擬合", "扣背景（超導段有電阻）") if k in secs] == \
        ["切換電流怎麼找", "對準磁場中心 B₀", "Fraunhofer 擬合", "扣背景（超導段有電阻）"], secs     # v2.67.0：怎麼找 → 對準 → 顯示
    assert all(secs[i] == secs[i - 1] or secs[i] not in secs[:i] for i in range(1, len(secs))), secs   # 不會分兩段
    out.append("建議 B₀ 虛線（點一下對準）、↺ 回到不平移、提醒門檻可調（批次跟著介面）、批次每筆寫平移、小標題狀態、切換電流頁分區")
    return "；".join(out) + "；一般超導資料照舊用門檻；lock-in 標 V_ac；門檻檢查畫背景 R；只掃一邊不平移"


def check_bg_and_iac():
    """門檻法先扣背景 V = R·I（超導段有電阻）；lock-in 量、電流只從 0 往正掃 → 使用者說是交流振幅時電流軸標 I_ac。"""
    from matplotlib.figure import Figure
    from .analysis2d import _common as C
    from .analysis2d import switching as SW
    from .core import measurement as M
    from .core import registry as RG
    from .core.db import Dataset
    from .core.registry import defaults_for, load_analyses
    rng = np.random.default_rng(5)
    Bv = np.linspace(-800e-6, 800e-6, 81)
    Iv = np.linspace(-220e-9, 220e-9, 201)
    B2, I2 = np.meshgrid(Bv, Iv, indexing="ij")
    Ic = 160e-9 * np.clip(1 - np.abs(B2 - 50e-6) / 900e-6, 0.05, None)
    V = 5000 * I2 + np.sign(I2) * np.where(np.abs(I2) > Ic, 1e-3 + 2e4 * (np.abs(I2) - Ic), 0) \
        + rng.normal(0, 0.3e-6, I2.shape)
    true = Ic[:, 0]
    p0, _n0 = C.ic_rows(I2, V, C.IC_METHODS[0], 0.5e-3, 0, True)
    p1, n1 = C.ic_rows(I2, V, C.IC_METHODS[0], 0.5e-3, 0, True, None, 0, True)
    hi = true > 110e-9                                  # 背景 5 kΩ × 100 nA = 門檻 0.5 mV：Ic 比 100 nA 大的列門檻會被背景先超過
    e0, e1 = np.nanmedian(np.abs(p0[hi] - true[hi])), np.nanmedian(np.abs(p1[hi] - true[hi]))
    assert e0 > 20e-9 and e1 < 5e-9 and np.nanmedian(np.abs(n1[hi] - true[hi])) < 5e-9, (e0, e1)
    assert "背景電阻" in C.threshold_unusable(I2, V, p0, 0.5e-3) and not C.threshold_unusable(I2, V, p1, 0.5e-3, True)

    class It:
        def __init__(self, VV):
            self.m = M.Map2D(M.Axis("y_field", "T", B2), M.Axis("appl_current", "A", I2), M.Axis("meas_voltage_K2", "V", VV),
                             "current_bias")
            self.info = type("I", (), dict(exp_name="IV_I+_17, V+_16, V-_28, I-_27, By, T_50mk", mode_short="B⊥×I→V"))()
            self.run_id, self.label, self.color, self.T = 9, "run 9", "C0", 0.05

        def map2d(self):
            return self.m
    asw = next(x for lst in load_analyses().values() for x in lst if x.name == "切換電流 Ic vs B（磁場）")
    res = SW.switching(Figure(figsize=(9, 6)), [It(V)], dict(defaults_for(asw), shift=False, check=True, thr=0.5))
    assert [t for t, _f in res.actions][:2] == ["門檻改成自動", "扣掉背景再用門檻"], res.actions
    fig = Figure(figsize=(9, 6))
    res = SW.switching(fig, [It(V)], dict(defaults_for(asw), shift=False, check=True, bg_sub=True, thr=0.5))
    assert "扣掉每一列低電流的背景" in res.text and [t for t, _c in res.actions] == ["✎ 判斷錯了…"], (res.text, res.actions)      # 除了更正判斷的那顆，沒有要處理的
    ax3 = next(x for x in fig.axes if x.get_title().startswith("門檻檢查"))
    assert "已扣背景" in ax3.get_title(), ax3.get_title()
    icp = float(dict(res.cards)["Ic+ 最大"].split()[0])
    assert abs(icp - 160) < 5, res.cards
    # I_ac：lock-in 通道、電流只從 0 往正掃（交流振幅）
    Ib = np.repeat(np.linspace(0, 200e-9, 50)[None, :], 5, 0)
    Bb = np.repeat(np.linspace(-1e-4, 1e-4, 5)[:, None], 50, 1)
    info = type("RI", (), dict(exp_name="IV, By", is_2d=True, mode="current_bias", T_K=0.05))()
    ds = Dataset(run_id=1, info=info, data={"y_field": Bb.ravel(), "appl_current": Ib.ravel(),
                                            "meas_voltage_Lockin1": 640 * Ib.ravel()},
                 units={"y_field": "T", "appl_current": "A", "meas_voltage_Lockin1": "V"},
                 dependents=["meas_voltage_Lockin1"], setpoints=["y_field", "appl_current"])
    it = RG.Item(ds, "run 1", "C0")
    old = dict(RG.IAC_LABEL)
    try:
        RG.IAC_LABEL["on"] = False
        assert it.iac_candidate() and it.map2d().fast.sym == "I", it.map2d().fast.sym
        RG.IAC_LABEL["on"] = True
        m = it.map2d()
        assert m.fast.sym == "I$_\\mathrm{ac}$" and m.z.sym == "V$_\\mathrm{ac}$" and np.allclose(m.fast.values, Ib), \
            (m.fast.sym, m.z.sym)
        ds2 = Dataset(run_id=2, info=info, data={"y_field": Bb.ravel(), "appl_current": (Ib - 1e-7).ravel(),
                                                 "meas_voltage_Lockin1": 640 * Ib.ravel()},
                      units=ds.units, dependents=["meas_voltage_Lockin1"], setpoints=["y_field", "appl_current"])
        assert not RG.Item(ds2, "run 2", "C0").iac_candidate(), "正負都掃的電流不是交流振幅"
    finally:
        RG.IAC_LABEL.clear()
        RG.IAC_LABEL.update(old)
    return f"扣背景後 Ic 誤差 {e1 * 1e9:.1f} nA（沒扣 {e0 * 1e9:.0f} nA）；lock-in 單邊電流標 I_ac"


def check_bg_everywhere():
    """「扣背景」在色圖（量測值 / 微分）、切線、多筆 Ic(B)、Ic vs Vg 也有，結果和 Ic vs B 頁一致；
    使用者隱藏選項（registry.HIDDEN_PARAMS）後每一頁都當作不扣、也不再推薦。"""
    from matplotlib.figure import Figure
    from .analysis2d import _common as C
    from .analysis2d import color_map as CM, cuts as CU, gate as GT, ic_overlay as IO, switching as SW
    from .core import measurement as M
    from .core import registry as RG
    from .core.registry import defaults_for, load_analyses
    rng = np.random.default_rng(7)
    Bv = np.linspace(-800e-6, 800e-6, 81)
    Iv = np.linspace(-220e-9, 220e-9, 201)
    B2, I2 = np.meshgrid(Bv, Iv, indexing="ij")
    Ic = 160e-9 * np.clip(1 - np.abs(B2 - 50e-6) / 900e-6, 0.05, None)
    V = 5000 * I2 + np.sign(I2) * np.where(np.abs(I2) > Ic, 1e-3 + 2e4 * (np.abs(I2) - Ic), 0) \
        + rng.normal(0, 0.3e-6, I2.shape)

    class It:
        def __init__(self, rid, VV=V):
            self.m = M.Map2D(M.Axis("y_field", "T", B2), M.Axis("appl_current", "A", I2), M.Axis("meas_voltage_K2", "V", VV),
                             "current_bias")
            self.info = type("I", (), dict(exp_name=f"IV_I+_17, V+_16, BG_26={rid}V, By, T_50mk", mode_short="B⊥×I→V"))()
            self.run_id, self.label, self.color, self.T = rid, f"run {rid}", "C0", 0.05

        def map2d(self):
            return self.m
    an = {x.name: x for lst in load_analyses().values() for x in lst}
    pages = ["色圖（量測值）+ 點擊切線", "色圖（微分 dZ/dF）+ 點擊切線", "指定位置切線 + 轉折點", "指定位置的 IV / dV/dI 疊圖",
             "多筆 Ic(B) 疊圖（干涉圖案比較）", "Ic vs Vg（切換電流）", "切換電流 Ic vs B（磁場）"]
    for name in pages:                                    # 同一個 key、同一個預設（不勾）、可以隱藏
        q = next((q for q in an[name].params if q.key == "bg_sub"), None)
        assert q is not None and q.default is False and q.hideable, name
    # 色圖找 B₀：沒扣 → 門檻被背景先超過 → 自動改用斜率；扣了 → 門檻（扣背景），B₀ 都在 0.05 mT 附近
    notes = {}
    for bg in (False, True):
        fig = Figure(figsize=(9, 6))
        res = CM.value_map(fig, [It(9)], dict(defaults_for(an[pages[0]]), shift=True, bg_sub=bg, cut=False, b0_thr=0.5))
        notes[bg] = res.text
        num, unit = res.text.split("B₀ = ")[1].split()[:2] if "B₀ = " in res.text else ("nan", "μT")
        b0 = float(num) * {"μT": 1e-6, "mT": 1e-3, "T": 1.0}.get(unit[:2].rstrip("（"), 1e-6)
        assert abs(b0 - 50e-6) < 30e-6, (bg, res.text[:300])
    assert "自動改用" in notes[False] and "扣背景" in notes[True] and "自動改用" not in notes[True], notes
    res = CM.derivative_map(Figure(figsize=(9, 6)), [It(9)], dict(defaults_for(an[pages[1]]), shift=True, bg_sub=True, cut=False))
    assert "扣背景" in res.text, res.text[:300]
    CU.position_cuts(Figure(figsize=(9, 6)), [It(9)], dict(defaults_for(an[pages[2]]), bg_sub=True, fields="-0.5:0.5:0.25"))
    # 多筆 Ic(B)：門檻法沒扣 → 推薦「扣掉背景再用門檻」；扣了 → Ic+ 最大 ≈ 160 nA、和 Ic vs B 頁一樣
    po = dict(defaults_for(an[pages[4]]), ic_method=C.IC_METHODS[0], thr=0.5)
    res = IO.ic_overlay(Figure(figsize=(9, 6)), [It(1), It(2)], po)
    assert [t for t, _f in res.actions][:1] == ["扣掉背景再用門檻"], res.actions
    res = IO.ic_overlay(Figure(figsize=(9, 6)), [It(1), It(2)], dict(po, bg_sub=True))
    assert "已扣背景" in res.text and not res.actions, (res.text[:300], res.actions)
    pk = float(res.text.split("Ic+ 最大 ")[1].split()[0])
    rs = SW.switching(Figure(figsize=(9, 6)), [It(1)], dict(defaults_for(an[pages[6]]), shift=False, bg_sub=True, thr=0.5))
    assert abs(pk - 160) < 5 and abs(float(dict(rs.cards)["Ic+ 最大"].split()[0]) - pk) < 1.5, (pk, rs.cards)
    # Ic vs Vg 的門檻法也可以扣
    p0, _ = GT.ic_from_threshold(I2, V, 0.5e-3)
    p1, n1 = GT.ic_from_threshold(I2, V, 0.5e-3, True)
    hi = Ic[:, 0] > 110e-9
    assert np.nanmedian(np.abs(p1[hi] - Ic[hi, 0])) < 5e-9 < np.nanmedian(np.abs(p0[hi] - Ic[hi, 0])), "Ic vs Vg 扣背景"
    assert np.nanmedian(np.abs(-n1[hi] - Ic[hi, 0])) < 5e-9
    # 使用者隱藏「扣背景」：每一頁都當作不扣、也不推薦
    old = set(RG.HIDDEN_PARAMS)
    try:
        RG.HIDDEN_PARAMS.add("bg_sub")
        assert not C.bg_on({"bg_sub": True}) and RG.is_hidden(next(q for q in an[pages[0]].params if q.key == "bg_sub"))
        res = CM.value_map(Figure(figsize=(9, 6)), [It(9)], dict(defaults_for(an[pages[0]]), shift=True, bg_sub=True, cut=False, b0_thr=0.5))
        assert "自動改用" in res.text, res.text[:300]
        res = IO.ic_overlay(Figure(figsize=(9, 6)), [It(1), It(2)], dict(po, bg_sub=True))
        assert "已扣背景" not in res.text and "扣掉背景再用門檻" not in [t for t, _f in res.actions], res.actions
        rs = SW.switching(Figure(figsize=(9, 6)), [It(1)], dict(defaults_for(an[pages[6]]), shift=False, bg_sub=True))
        assert "扣掉背景再用門檻" not in [t for t, _f in rs.actions], rs.actions
    finally:
        RG.HIDDEN_PARAMS.clear()
        RG.HIDDEN_PARAMS.update(old)
    return f"7 頁同一個「扣背景」選項；多筆 Ic(B) 扣背景後 Ic+ 最大 {pk:g} nA（Ic vs B 頁一樣）；隱藏後全部當作不扣"


def check_field_unit():
    """磁場單位（v2.56.0，使用者「磁場的大小也要能更改 mT、μT 等等」）：選了就所有圖的磁場軸、run 清單的 B 範圍都用那個單位，
    電流單位照舊各自管；選「自動」回到自動挑。不改存的資料（磁場一律存 T）。"""
    from matplotlib.figure import Figure
    from .analysis2d import color_map as CM
    from .core import measurement as M
    from .core.registry import defaults_for, load_analyses
    from .gui import app as A
    Bv = np.linspace(0, 1e-3, 41)                       # 0 → 1 mT（像使用者的 run 36）
    Iv = np.linspace(-150e-9, 150e-9, 61)
    B2, I2 = np.meshgrid(Bv, Iv, indexing="ij")

    class It:
        m = M.Map2D(M.Axis("y_field", "T", B2), M.Axis("appl_current", "A", I2), M.Axis("meas_voltage_K2", "V", 2000 * I2),
                    "current_bias")
        info = type("I", (), dict(exp_name="IV_I+_21, By, T_30mk", mode_short="B⊥×I→V"))()
        run_id, label, color, T = 36, "run 36", "C0", 0.03

        def map2d(self):
            return self.m
    an = {x.name: x for lst in load_analyses().values() for x in lst}
    po = dict(defaults_for(an["色圖（量測值）+ 點擊切線"]), cut=False)
    keep = dict(M.UNIT_OVERRIDE)

    def xlabel():
        fig = Figure(figsize=(8, 5))
        CM.value_map(fig, [It()], po)
        return fig.axes[0].get_xlabel(), fig.axes[0].get_ylabel()
    try:
        M.UNIT_OVERRIDE.clear()
        x0, y0 = xlabel()
        assert "(μT)" in x0, x0                             # 自動：1 mT 以內挑 μT
        for choice, want in (("mT", "(mT)"), ("T", "(T)"), ("nT", "(nT)"), ("μT", "(μT)")):
            M.UNIT_OVERRIDE.clear()
            M.UNIT_OVERRIDE["T"] = M.FIELD_CHOICES[choice]
            x, y = xlabel()
            assert want in x, (choice, x)
            assert y == y0, (choice, y, y0)                 # 電流單位不受影響
        M.UNIT_OVERRIDE.clear()
        M.UNIT_OVERRIDE["T"] = 1e-6
        assert "μT" in A.App._fmt_range((0.0, 1e-3), "T"), A.App._fmt_range((0.0, 1e-3), "T")   # run 清單的 B 範圍
        M.UNIT_OVERRIDE["A"] = 1e-9
        assert M.si_scale([1e-7], "A")[1] == "nA" and M.si_scale([1e-3], "T")[1] == "μT"     # 兩個各自管
        assert M.si_scale([300.0], "K")[1] == "K"           # 溫度（K）不是磁場，不受影響
    finally:
        M.UNIT_OVERRIDE.clear()
        M.UNIT_OVERRIDE.update(keep)
    assert list(M.FIELD_CHOICES)[0] == "自動" and set(M.FIELD_CHOICES) >= {"nT", "μT", "mT", "T"}
    return "自動 μT；選 nT／μT／mT／T 就照它（色圖的軸、run 清單的 B 範圍），電流單位各自管"


def check_bg_compare_R():
    """比較模式（虛線 = 另一種扣 / 不扣背景）、背景電阻 R(B) 小圖（跳動、離群、擬合不出來的列標紅）；
    Ic 很小的列（干涉極小值附近）背景擬合不跨過切換；二極體 ΔIc、Fraunhofer… 可以隱藏（勾選 → 當作沒勾）。"""
    from matplotlib.figure import Figure
    from .analysis2d import _common as C
    from .analysis2d import ic_overlay as IO, switching as SW
    from .core import measurement as M
    from .core import registry as RG
    from .core.registry import defaults_for, load_analyses
    rng = np.random.default_rng(11)
    Bv = np.linspace(-800e-6, 800e-6, 81)
    Iv = np.linspace(-220e-9, 220e-9, 201)
    B2, I2 = np.meshgrid(Bv, Iv, indexing="ij")
    Ic = 160e-9 * np.clip(np.abs(np.sinc((B2 - 50e-6) / 400e-6)), 0.05, None)
    jump = int(np.argmin(np.abs(Bv - 300e-6)))
    Rb = np.full((len(Bv), 1), 5000.0)
    Rb[jump] = 11000.0                                    # 只有這一列的背景電阻跳一下
    V = Rb * I2 + np.sign(I2) * np.where(np.abs(I2) > Ic, 1e-3 + 2e4 * (np.abs(I2) - Ic), 0) \
        + rng.normal(0, 0.3e-6, I2.shape)
    Rp, Rn = C.background_rows(I2, V)
    good = np.isfinite(Rp) & (np.arange(len(Bv)) != jump)
    assert np.nanmax(np.abs(Rp[good] - 5000)) < 600, "Ic 很小的列背景擬合跨過切換了"
    p1, n1 = C.ic_rows(I2, V, C.IC_METHODS[0], 0.5e-3, 0, True, None, 0, True)
    assert np.nanmax(np.abs(p1 - Ic[:, 0])) < 5e-9 and np.nanmax(np.abs(n1 - Ic[:, 0])) < 5e-9, "扣背景後 Ic 不準"
    bad = C.background_jumps(Bv, Rp, p1, 0.5e-3)
    assert bad[jump] and bad.sum() <= 3, np.flatnonzero(bad)
    assert not C.background_jumps(Bv, 5000 + 3000 * Bv / 8e-4, p1, 0.5e-3).any(), "R 平滑變化不該算跳動"

    class It:
        def __init__(self, rid):
            self.m = M.Map2D(M.Axis("y_field", "T", B2), M.Axis("appl_current", "A", I2),
                             M.Axis("meas_voltage_K2", "V", V), "current_bias")
            self.info = type("I", (), dict(exp_name=f"IV, BG_26={rid}V, By, T_50mk", mode_short="B⊥×I→V"))()
            self.run_id, self.label, self.color, self.T = rid, f"run {rid}", f"C{rid}", 0.05

        def map2d(self):
            return self.m
    an = {x.name: x for lst in load_analyses().values() for x in lst}
    asw = an["切換電流 Ic vs B（磁場）"]
    fig = Figure(figsize=(11, 7))
    res = SW.switching(fig, [It(1)], dict(defaults_for(asw), shift=False, bg_sub=True, bg_compare=True, bg_R=True))
    assert "比較（實線 = 有扣背景，虛線 = 沒扣背景）" in res.text and "背景電阻 R(B)" in res.text, res.text
    assert "background_R" in res.export and dict(res.cards).get("R 不可靠"), res.cards
    ax2 = next(a for a in fig.axes if a.get_ylabel().startswith("Ic"))
    axR = next(a for a in fig.axes if a.get_ylabel().startswith("背景 R"))
    assert sum(1 for ln in ax2.get_lines() if ln.get_linestyle() == "--" and len(ln.get_xdata())) >= 2, "沒有虛線"
    assert not any("R（I" in t.get_text() for t in ax2.get_legend().get_texts()), "背景 R 跑進 Ic 圖的圖例"
    assert any(ln.get_marker() == "x" for ln in axR.get_lines()), "不可靠的列沒有標紅"
    flagged = [r for r in res.export["background_R"][1] if r[3]]
    assert any(abs(r[0] - 300) < 30 for r in flagged), flagged        # 背景跳一下的那一列（B = 300 μT）
    res = SW.switching(Figure(figsize=(11, 7)), [It(1)], dict(defaults_for(asw), shift=False, bg_compare=True, check=False))
    assert "實線 = 沒扣背景，虛線 = 有扣背景" in res.text, res.text
    po = dict(defaults_for(an["多筆 Ic(B) 疊圖（干涉圖案比較）"]), ic_method=C.IC_METHODS[0], thr=0.5, bg_sub=True,
              bg_compare=True)
    res = IO.ic_overlay(Figure(figsize=(9, 6)), [It(1), It(2)], po)
    assert "比較（實線 = 有扣背景，虛線 = 沒扣背景）" in res.text, res.text
    # 隱藏：勾選的功能開關當作沒勾（二極體 ΔIc 預設是勾的）、跟著一起隱藏的參數（Fraunhofer 的 W、L…）
    old = set(RG.HIDDEN_PARAMS)
    try:
        RG.HIDDEN_PARAMS.update({"diode", "fraun", "bg_sub"})
        q = {x.key: x for x in asw.params}
        assert RG.is_hidden(q["diode"]) and RG.hidden_value(q["diode"]) is False and RG.is_hidden(q["W_um"])
        assert RG.is_hidden(q["bg_compare"]) and not RG.is_hidden(q["thr"])
        res = SW.switching(Figure(figsize=(11, 7)), [It(1)], dict(defaults_for(asw), shift=False, bg_compare=True))
        assert "比較" not in res.text, "隱藏扣背景後比較模式還在"
    finally:
        RG.HIDDEN_PARAMS.clear()
        RG.HIDDEN_PARAMS.update(old)
    return f"比較模式、背景 R(B)：跳動的那一列有標出來（共 {int(bad.sum())} 列）；Ic 很小的列也扣得準"


def check_fig_format(db_path):
    """批次圖檔預設 png（jpg 的色圖有壓縮雜點）；設定檔已經選了格式（例如 jpg）就照舊。"""
    from matplotlib.figure import Figure
    from .batch.context import Context
    from .core.db import QDB
    from .core.minitoml import loads as _loads
    with open(os.path.join(TOOL_ROOT, "settings.example.toml"), encoding="utf-8") as f:
        assert _loads(f.read()).get("fig_format") == "png", "settings.example.toml 的 fig_format 要是 png"
    d = TMP.mkdtemp(prefix="lta_fmt_")
    try:
        got = []
        for st in ({"dpi": 20}, {"fig_format": "jpg", "dpi": 20}):
            fig = Figure(figsize=(1, 1))
            fig.add_subplot(111).plot([0, 1])
            got.append(os.path.splitext(Context(QDB(db_path), d, st, logger=lambda *a: None).save(fig, "f"))[1])
        assert got == [".png", ".jpg"], got
    finally:
        TMP.remove(d)
    return "沒設定 → png；設定檔選了 jpg → 照舊 jpg"


def check_point_counts(db_path):
    """開 .db 時每筆 run 的資料點數用 max(rowid)，不對每張結果表 count(*)（等於整個檔讀一遍）；數字要和 count(*) 一樣。"""
    import sqlite3
    from .core import db as D
    stmts = []
    keep = D.QDB._connect

    def traced(self):
        con = keep(self)
        con.set_trace_callback(stmts.append)
        return con
    D.QDB._connect = traced
    try:
        runs = D.QDB(db_path).runs()
    finally:
        D.QDB._connect = keep
    assert runs and not [q for q in stmts if "count(" in q.lower()], [q for q in stmts if "count(" in q.lower()][:3]
    con = sqlite3.connect(db_path)
    try:
        for r in runs:
            want = con.execute(f'select count(*) from "{r.table}"').fetchone()[0]
            assert r.n_points == want, (r.run_id, r.n_points, want)
        # 沒有 rowid 的表退回 count(*)；不存在的表丟錯（外面記成 0）
        con.execute("create temp table wr (k INTEGER PRIMARY KEY, v REAL) without rowid")
        con.executemany("insert into wr values (?, ?)", [(5, 1.0), (9, 2.0)])
        assert D.table_rows(con, "wr") == 2
        con.execute("create temp table em (id INTEGER PRIMARY KEY, v REAL)")
        assert D.table_rows(con, "em") == 0
        try:
            D.table_rows(con, "沒有這張表")
            raise AssertionError("不存在的表應該丟錯")
        except sqlite3.OperationalError:
            pass
    finally:
        con.close()
    return f"{len(runs)} 筆 run 的點數和 count(*) 一樣，開檔時沒有 count(*)"


def check_integration_prep(db_path):
    """整合準備（v2.43）：qcodes 0.38 的 GUID、命令列 --db/--run/--guid、database is locked 重試、
    共用身分檔 identity.json、結果檔 schema 2（舊的 schema 1 讀得到）、發佈前檢查。只用合成資料。"""
    import shutil
    import tempfile
    import threading
    from .core import identity as ID, openrun as OR, results as RS
    from .core.db import QDB, with_lock_retry
    from . import release_check as RC
    from .core import fakevalues as FV
    tmp = TMP.mkdtemp(prefix="lta_prep_")
    old_env = os.environ.get(ID.ENV)
    try:
        # --- qcodes 0.38 .db：每個 run 都有 GUID，可以用 GUID 找 run
        db = QDB(db_path)
        runs = db.runs()
        assert runs and all(r.guid == fake_guid(db_path, r.run_id) for r in runs), "GUID 沒讀到"
        r2 = runs[1]
        assert db.run_by_guid(r2.guid.upper()).run_id == r2.run_id and db.run_by_guid("nope") is None
        # --- 命令列
        p = OR.parse_args(["--db", db_path, "--run", str(r2.run_id)])
        assert (p.db, p.run, p.problem) == (db_path, r2.run_id, "")
        assert OR.parse_args([f"--run={r2.run_id}", f"--db={db_path}"]).run == r2.run_id
        assert OR.parse_args([db_path]).db == db_path and OR.parse_args([db_path]).run is None   # 舊用法
        assert "數字" in OR.parse_args(["--db", db_path, "--run", "abc"]).problem
        assert "不認得" in OR.parse_args(["--bogus"]).problem
        assert OR.resolve(OR.parse_args(["--db", db_path, "--run", "7"])) == (os.path.abspath(db_path), 7, "")
        d, r, prob = OR.resolve(OR.parse_args(["--db", os.path.join(tmp, "沒有.db"), "--run", "3"]))
        assert d is None and r is None and "找不到" in prob
        assert OR.resolve(OR.parse_args(["--db", db_path, "--guid", r2.guid]))[:2] == (os.path.abspath(db_path), r2.run_id)
        sub = os.path.join(tmp, "data", "王小明", "TaS2_01")
        os.makedirs(sub)
        shutil.copy(db_path, os.path.join(sub, "copy.db"))
        g_copy = fake_guid(db_path, 3)                       # 複製的檔案裡 GUID 一樣
        d, r, prob = OR.resolve(OR.parse_args(["--db", os.path.join(tmp, "data"), "--guid", g_copy]))
        assert d and d.endswith("copy.db") and r == 3 and not prob, (d, r, prob)
        d, r, prob = OR.resolve(OR.parse_args(["--guid", g_copy]), data_root=os.path.join(tmp, "data"))
        assert r == 3 and not prob, "data_root 裡找 GUID"
        d, r, prob = OR.resolve(OR.parse_args(["--db", os.path.join(tmp, "data"), "--guid", "0000-none"]))
        assert r is None and "找不到 GUID" in prob
        # --- database is locked：量測程式寫入中 → 短暫重試
        calls = []

        def flaky():
            calls.append(1)
            if len(calls) < 3:
                raise sqlite3.OperationalError("database is locked")
            return "ok"
        assert with_lock_retry(flaky, sleep=lambda s: None) == "ok" and len(calls) == 3
        try:
            with_lock_retry(lambda: (_ for _ in ()).throw(sqlite3.OperationalError("no such table: x")),
                            sleep=lambda s: None)
            raise AssertionError("其他錯誤不該重試")
        except sqlite3.OperationalError as e:
            assert "no such table" in str(e)
        lock_db = os.path.join(tmp, "locked.db")
        shutil.copy(db_path, lock_db)
        w = sqlite3.connect(lock_db, timeout=0, isolation_level=None, check_same_thread=False)
        w.execute("begin exclusive")                       # 模擬量測程式正在寫入
        threading.Timer(0.7, lambda: w.execute("commit")).start()
        t0 = time.time()
        got = QDB(lock_db).runs()
        assert len(got) == len(runs), "鎖住時讀不到"
        w.close()
        # --- 共用身分檔
        os.environ[ID.ENV] = os.path.join(tmp, "Yeep", "identity.json")
        assert ID.name() == "" and not ID.exists()
        os.makedirs(os.path.dirname(os.environ[ID.ENV]), exist_ok=True)
        with open(os.environ[ID.ENV], "w", encoding="utf-8") as f:
            json.dump({"name": "測試者", "theme": "dark"}, f)
        assert ID.name() == "測試者"
        ID.save_name("陳小明")
        with open(os.environ[ID.ENV], encoding="utf-8") as f:
            assert json.load(f) == {"name": "陳小明", "theme": "dark"}, "其他軟體的欄位被蓋掉"
        # --- 結果檔 schema 2
        params = {"thr": 0.5, "shift": True, "arr": np.array([1.0, 2.0]), "x": np.float64(np.nan), "t": (1, 2)}
        data = RS.build("切換電流 Ic vs B（磁場）", "2D", [(r2.run_id, r2.guid), (5, "g5")], db_path, params,
                        cards=[("Ic+ 最大", "1.28 mA")], text="結果", files={"figure": os.path.join(tmp, "a.png")},
                        user=ID.name(), app_version="2.43.0")
        name = RS.default_name([(r2.run_id, ""), (5, "")], "切換電流 Ic vs B（磁場）", r2.exp_name)
        assert name.endswith(".mtres.json") and f"run{min(r2.run_id, 5)}-" in name and "/" not in name, name
        p1 = RS.write(tmp, data, name)
        p2 = RS.write(tmp, data, name)
        assert p1 != p2 and os.path.exists(p2), "同名蓋掉了"
        back = RS.read(p1)
        pv = back["provenance"]
        assert back["schema"] == 2 and back["format"] == RS.FORMAT
        assert (pv["run_id"], pv["qcodes_guid"], pv["user"], pv["app"]) == (r2.run_id, r2.guid, "陳小明", "LowTempAnalysis")
        assert pv["params"]["arr"] == [1.0, 2.0] and pv["params"]["x"] is None and len(pv["runs"]) == 2
        assert back["files"]["figure"] == "a.png" and back["results"]["cards"][0]["value"] == "1.28 mA"
        old1 = os.path.join(tmp, "old.mtres.json")
        with open(old1, "w", encoding="utf-8") as f:
            json.dump({"format": RS.FORMAT, "schema": 1, "results": {"text": "舊"}}, f, ensure_ascii=False)
        o = RS.read(old1)
        assert o["schema_read"] == 1 and o["provenance"]["run_id"] is None and o["results"]["text"] == "舊"
        new3 = os.path.join(tmp, "new.mtres.json")
        with open(new3, "w", encoding="utf-8") as f:
            json.dump({"format": RS.FORMAT, "schema": 3}, f)
        try:
            RS.read(new3)
            raise AssertionError("較新的 schema 應該說要更新軟體")
        except ValueError as e:
            assert "更新" in str(e)
        # --- Python 3.9 沒有 tomllib：內建的小型 TOML 讀取器（和 tomllib 讀出來一樣）
        from .core import minitoml as MT
        sample = ('# c\na = "x\\ty\\u00e9" # c\nb = \'C:\\data\\x\'\nc = [1, 2.5, -3e2, true, "s",  # c\n  [1,2],\n]\n'
                  'd = {x = 1, y.z = "q"}\n[t]\nk = 1_000\n[[job]]\nv = 1\n  [job.select]\n  w = 2\n[[job]]\nv = 2\n')
        got_t = MT.loads(sample)
        assert got_t["b"] == "C:\\data\\x" and got_t["job"][0]["select"]["w"] == 2 and got_t["t"]["k"] == 1000, got_t
        texts = [sample] + [open(os.path.join(TOOL_ROOT, f_), encoding="utf-8").read()
                            for f_ in ("settings.example.toml",) if os.path.exists(os.path.join(TOOL_ROOT, f_))]
        readme_p = os.path.join(TOOL_ROOT, "README.md")                   # v2.87.0：完整範例改放在 README「設定檔寫法」
        if os.path.exists(readme_p):
            texts += re.findall(r"```toml\n(.*?)```", open(readme_p, encoding="utf-8").read(), re.S)
        try:
            import tomllib as _tl
        except ImportError:
            _tl = None
        for t_ in texts:
            mine_t = MT.loads(t_)
            if _tl is not None:
                assert mine_t == _tl.loads(t_), "小型 TOML 讀取器和 tomllib 不一樣"
        for bad_t in ('a = 1\na = 2', 'a = "x', 'x = "C:\\data"', 'a = [1 2]'):
            try:
                MT.loads(bad_t)
                raise AssertionError(f"應該說格式錯誤：{bad_t!r}")
            except MT.TOMLDecodeError:
                pass
        # --- 發佈前檢查
        assert RC.is_noreply("Yeep112@users.noreply.github.com") and RC.is_noreply("noreply@anthropic.com")
        assert not RC.is_noreply("someone@gmail.com")
        tok = "gh" + "p_" + "a" * 36
        bad = RC.scan_text(f"x = '{tok}'\nip = '" + FV.LAN_IP + "'\nurl = 'https://docs.google.com/" + "spreadsheets/d/"
                           + "b" * 30 + "'\nhost = '127.0.0.1'")
        kinds = {k for k, _f in bad}
        assert kinds == {"GitHub token", "寫死的 IP", "Google Sheet 網址"}, bad
        assert not RC.scan_text("version 2.43.0, 3.9.4; 10.5 μm; 1.2.3")
        q = chr(34)                                                       # v2.86.0：拼出來的 IP 也要擋
        assert {k for k, _f in RC.scan_text("ip = " + q + "10" + ".0." + q + " + x")} == {"用字串拼出來的 IP"}
        assert not RC.scan_text("ip = FV.LAN_IP; v = " + q + "2.86" + q + " + ' 版'")
        assert FV.LAN_IP.count(".") == 3 and not RC.scan_text(open(os.path.join(TOOL_ROOT, "lta", "core", "fakevalues.py"),
                                                                    encoding="utf-8").read())

        class _Out:                                                       # v2.86.0：預設分支、雜湊演算法
            def __init__(self, text):
                self.stdout = text

        def fake_git(fmt, head):
            def run(*args, **kw):
                if args[:2] == ("rev-parse", "--show-object-format"):
                    return _Out(fmt)
                if args[:1] == ("ls-remote",):
                    return _Out(head)
                return _Out("")
            return run
        main_head = "ref: refs/heads/main\tHEAD\n" + "a" * 40 + "\tHEAD\n"
        assert RC.repo_problems(fake_git("sha1\n", main_head)) == []
        assert any("pending" in p for p in RC.repo_problems(fake_git("sha1", main_head.replace("main", "pending"))))
        assert any("SHA-256" in p for p in RC.repo_problems(fake_git("sha256", main_head)))
        assert RC.repo_problems(fake_git("--show-object-format", "")) == []          # 舊版 git、沒網路：跳過
        assert RC.repo_problems(fake_git("sha1", main_head.replace("main", "x")), remote=False) == []
        # v2.87.0：repo 不再追蹤的 jobs\*.toml，收更新時把開發資料夾裡的那份留下來
        from . import updater as _U
        assert _U.user_files_to_restore(["jobs/a.toml", "jobs/_template.toml", "lta/x.py", "jobs/sub/b.toml"]) == ["jobs/a.toml"]
        keep_dir = os.path.join(tmp, "keep")
        os.makedirs(os.path.join(keep_dir, "jobs"))
        with open(os.path.join(keep_dir, "jobs", "mine.toml"), "w", encoding="utf-8") as f_:
            f_.write("old = 1\n")

        class _Res:
            def __init__(self, text, code=0):
                self.stdout, self.returncode = text, code

        def keep_run(*args, **kw):
            if args[:1] == ("diff",):
                return _Res("jobs/gone.toml\njobs/mine.toml\njobs/_template.toml\nlta/x.py\n")
            if args[:1] == ("show",):
                return _Res("db = 'x.db'\n") if args[1].endswith("gone.toml") else _Res("", 128)
            return _Res("")
        assert _U.keep_user_files(keep_run, keep_dir, "abc", lambda *a: None) == ["jobs/gone.toml"]
        assert open(os.path.join(keep_dir, "jobs", "gone.toml"), encoding="utf-8").read() == "db = 'x.db'\n"
        assert open(os.path.join(keep_dir, "jobs", "mine.toml"), encoding="utf-8").read() == "old = 1\n"   # 已經有的不蓋
        rel_dir = os.path.join(tmp, "rel")
        os.makedirs(rel_dir)
        with open(os.path.join(rel_dir, "a.db"), "w"):
            pass
        assert RC.scan_files(rel_dir, ["a.db"]) and len(RC.missing_docs(rel_dir)) == len(RC.REQUIRED_DOCS)
        assert not RC.missing_docs(TOOL_ROOT), f"缺少文件：{RC.missing_docs(TOOL_ROOT)}"
        mine = []
        if os.path.isdir(os.path.join(TOOL_ROOT, ".git")):
            from . import updater as U
            git = U.find_git()
            if git:
                mine = RC.check(U._git_runner(git, TOOL_ROOT, lambda *a: None), TOOL_ROOT)
                assert not mine, "這個 repo 自己沒通過發佈前檢查：" + "；".join(mine[:5])
        return (f"GUID、命令列（--db/--run/--guid）、鎖住時重試（{time.time() - t0:.1f} s）、identity.json、"
                f"schema 2 結果檔、發佈前檢查都正常")
    finally:
        if old_env is None:
            os.environ.pop(ID.ENV, None)
        else:
            os.environ[ID.ENV] = old_env
        shutil.rmtree(tmp, ignore_errors=True)


def check_yeep_and_reopen(db_path):
    """yeep:// 連結（解析、組網址、handlers.json 轉送、Windows 登錄）與「開啟結果檔」的解析（找回資料庫、run、參數）。"""
    import shutil
    import tempfile
    from .core import openrun as OR, results as RS, yeepurl as YU
    from .core.db import QDB
    from .gui import launcher as LA
    tmp = TMP.mkdtemp(prefix="lta_yeep_")
    keep_h = os.environ.get(YU.ENV_HANDLERS)
    try:
        # --- 網址
        assert YU.parse("yeep://lta/open?run=153") == ("lta", "open", {"run": "153"})
        assert YU.parse("YEEP://LTA/Open/") [:2] == ("lta", "open")
        weird = os.path.join(tmp, "王 小明", "a&b%25 #1.db")
        url = YU.build("lta", "open", db=weird, run=7, guid="", result=None)
        app_, act_, q_ = YU.parse(url)
        assert (app_, act_, q_.get("db"), q_.get("run"), "guid" in q_) == ("lta", "open", weird, "7", False), (url, q_)
        for bad in ("http://x/y", "yeep://", ""):
            try:
                YU.parse(bad)
                raise AssertionError(f"應該不接受 {bad!r}")
            except ValueError:
                pass
        r_ = OR.from_url(YU.build("lta", "open", db=db_path, run=3))
        assert (r_.db, r_.run, r_.problem) == (db_path, 3, "")
        assert "magic" in OR.from_url("yeep://magic/sample?id=1").problem
        assert "不認得" in OR.from_url("yeep://lta/delete?run=1").problem
        assert OR.parse_args(["yeep://lta/open?run=2"]).url == "yeep://lta/open?run=2"     # Windows 直接傳網址
        # --- handlers.json：每個軟體一行，不蓋掉別人的；給別的軟體的連結轉過去
        os.environ[YU.ENV_HANDLERS] = os.path.join(tmp, "Yeep", "handlers.json")
        YU.save_handler("magic", "Magic Tool", ["magic.exe", "--url"])
        YU.save_handler("lta", "LowTempAnalysis", YU.lta_command(TOOL_ROOT, sys.executable))
        hs = YU.load_handlers()
        assert set(hs) == {"magic", "lta"} and hs["lta"]["command"][-1] == "--url"
        calls = []
        ok_, msg_ = YU.dispatch("yeep://magic/sample?id=5", popen=calls.append)
        assert ok_ and calls == [["magic.exe", "--url", "yeep://magic/sample?id=5"]], (ok_, msg_, calls)
        ok_, msg_ = YU.dispatch("yeep://tallomi/x", popen=calls.append)
        assert not ok_ and "tallomi" in msg_
        YU.save_handler("magic", "Magic Tool", [sys.executable, "-c", "pass"])            # 真的轉一次（不會做任何事）
        db_, req_, handed = LA._open_request(None, ["--url", "yeep://magic/sample?id=5"])
        assert handed and db_ is None
        db_, req_, handed = LA._open_request(None, ["--url", YU.build("lta", "open", db=db_path, run=2)])
        assert not handed and db_ == os.path.abspath(db_path) and req_["runs"] == [2] and not req_["problem"], req_
        YU.remove_handler("magic")
        assert set(YU.load_handlers()) == {"lta"}
        # --- Windows 登錄（只有 Windows；用測試專用的開頭，不動真的 yeep://）
        sch = "yeep-lta-selftest"
        cmd = YU.lta_command(TOOL_ROOT, sys.executable)
        if os.name == "nt":
            YU.unregister_windows(sch)
            assert YU.register_windows(cmd, scheme=sch) == "registered"
            assert YU.registered_command(sch).endswith('"--url" "%1"') and YU.is_lta_command(YU.registered_command(sch))
            assert YU.register_windows(cmd, scheme=sch) == "same"
            other = ["C:\\Other\\magic.exe", "--url"]
            assert YU.register_windows(other, scheme=sch, mine=YU.is_lta_command) == "registered"   # 舊的 LTA → 換掉
            assert YU.register_windows(cmd, scheme=sch, mine=YU.is_lta_command) == "kept"           # 別人的 → 不搶
            assert not YU.unregister_windows(sch, mine=YU.is_lta_command)                          # 別人的不刪
            assert YU.unregister_windows(sch) and YU.registered_command(sch) is None
            reg = "登錄註冊、不搶別人的、只刪自己的"
        else:
            assert YU.register_windows(cmd, scheme=sch) == "unsupported"
            reg = "（登錄只在 Windows 測）"
        # --- 開啟結果檔：找回資料庫、run、分析、參數；資料庫搬走了用 GUID 找
        db = QDB(db_path)
        r2 = db.runs()[1]
        params = {"thr": 0.7, "shift": False}
        data = RS.build("切換電流 Ic vs B（磁場）", "2D", [(r2.run_id, r2.guid)], db_path, params)
        p_res = RS.write(tmp, data, "a.mtres.json")
        info = OR.resolve_full(OR.OpenRequest(result=p_res))
        assert (info["db"], info["runs"], info["analysis"], info["params"], info["problem"]) == \
            (os.path.abspath(db_path), [r2.run_id], "切換電流 Ic vs B（磁場）", params, ""), info
        moved = os.path.join(tmp, "樣品", "結果")
        os.makedirs(moved)
        shutil.copy(db_path, os.path.join(tmp, "樣品", "搬過來.db"))
        data["provenance"]["db_path"] = os.path.join(tmp, "已經不在這裡.db")
        p_mv = RS.write(moved, data, "b.mtres.json")
        info = OR.resolve_full(OR.OpenRequest(result=p_mv))
        assert info["db"] and info["db"].endswith("搬過來.db") and info["runs"] == [r2.run_id], info
        data["provenance"]["app"] = "Magic Tool"
        assert "Magic Tool" in OR.resolve_full(OR.OpenRequest(result=RS.write(tmp, data, "c.mtres.json")))["problem"]
        assert OR.parse_args([p_res]).result == p_res                                     # 把結果檔拖到啟動檔上
        return f"網址解析、handlers.json 轉送、{reg}、開啟結果檔（含資料庫搬走用 GUID 找）都正常"
    finally:
        if keep_h is None:
            os.environ.pop(YU.ENV_HANDLERS, None)
        else:
            os.environ[YU.ENV_HANDLERS] = keep_h
        shutil.rmtree(tmp, ignore_errors=True)


YEEP_CORE_MODULES = ("tmpfiles.py", "testtiming.py", "netstate.py", "sharedqueue.py", "helprefs.py", "hubstatus.py", "ghauth.py", "receivemark.py", "prepush.py", "mcpconfig.py", "yeepmsg.py", "findhelp.py", "sampletags.py", "pptx.py", "telegram.py", "testguard.py", "updategate.py")


def yeep_core_problems(names=None, root=None):
    """從 yeep-core 複製來的檔（lta/core/_yeep_core.json 列的）沒被直接改過、和 docs/shared-code.md 的指紋一樣。
    names=None → 全部；回傳問題清單（空的 = 都對）。指紋 = 換行統一成 \\n 的 SHA-256 前 12 碼（和 yeep_core.vendor 一樣）。"""
    import hashlib
    root = root or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    core = os.path.join(root, "lta", "core")
    try:
        with open(os.path.join(core, "_yeep_core.json"), encoding="utf-8") as f:
            man = json.load(f)
    except (OSError, ValueError) as e:
        return [f"lta/core/_yeep_core.json 讀不到（{e}）：這個檔記著從 yeep-core 複製來的版本和指紋，不能刪"]
    files = man.get("files", {})
    try:
        with open(os.path.join(root, "docs", "shared-code.md"), encoding="utf-8") as f:
            sc = f.read()
    except OSError:
        sc = ""
    probs = []
    for name in (names or sorted(files)):
        if name not in files:
            probs.append(f"lta/core/{name} 沒有列在 _yeep_core.json（應該是從 yeep-core 複製來的）")
            continue
        p = os.path.join(core, name)
        if not os.path.exists(p):
            probs.append(f"lta/core/{name} 不見了")
            continue
        with open(p, "rb") as f:
            fp = hashlib.sha256(f.read().replace(b"\r\n", b"\n")).hexdigest()[:12]
        if fp != files[name]:
            probs.append(f"lta/core/{name} 被直接改過（指紋 {fp}，yeep-core {man.get('version', '?')} 是 {files[name]}）："
                         "不要直接改複製來的檔，先改 Yeep112/yeep-core、發新版本，再用它的 tools/vendor.py 重新複製")
            continue
        row = next((l for l in sc.splitlines() if l.startswith(f"| `{name}`")), "")
        rec = re.findall(r"`([0-9a-f]{12})`", row)
        if not rec or rec[-1] != fp:
            probs.append(f"docs/shared-code.md 的 {name} 指紋（{rec[-1] if rec else '沒有'}）和 _yeep_core.json（{fp}）不一樣："
                         "重新複製 yeep-core 後要更新那份表格（兩個 repo 一起改）")
    return probs


def check_yeep_core():
    """lta/core 裡從 yeep-core 複製來的七個檔（tmpfiles、testtiming、netstate、sharedqueue、helprefs、hubstatus、ghauth）：
    _yeep_core.json 都有列、指紋都對、docs/shared-code.md 一樣；被直接改 → 失敗（要改先改 yeep-core）。"""
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(here, "lta", "core", "_yeep_core.json"), encoding="utf-8") as f:
        man = json.load(f)
    assert man.get("package") == "yeep-core" and man.get("version"), man
    assert sorted(man["files"]) == sorted(YEEP_CORE_MODULES), sorted(man["files"])
    bad = yeep_core_problems()
    assert not bad, "；".join(bad)
    # 偵測得到：假裝被改過的一份
    d = TMP.mkdtemp(prefix="lta_yc_")
    try:
        os.makedirs(os.path.join(d, "lta", "core"))
        os.makedirs(os.path.join(d, "docs"))
        for n in list(YEEP_CORE_MODULES) + ["_yeep_core.json"]:
            shutil.copyfile(os.path.join(here, "lta", "core", n), os.path.join(d, "lta", "core", n))
        shutil.copyfile(os.path.join(here, "docs", "shared-code.md"), os.path.join(d, "docs", "shared-code.md"))
        assert not yeep_core_problems(root=d)
        with open(os.path.join(d, "lta", "core", "netstate.py"), "a", encoding="utf-8") as f:
            f.write("\n# 直接改\n")
        bad = yeep_core_problems(root=d)
        assert len(bad) == 1 and "netstate.py" in bad[0] and "先改 Yeep112/yeep-core" in bad[0], bad
        os.remove(os.path.join(d, "lta", "core", "_yeep_core.json"))
        assert "_yeep_core.json" in yeep_core_problems(root=d)[0]
    finally:
        TMP.remove(d)
    # 發佈的檔案清單（簽章 manifest = git 追蹤的所有檔）要包含 _yeep_core.json：不能被 .gitignore 擋掉
    from . import updater as U
    git = U.find_git()
    if git and os.path.isdir(os.path.join(here, ".git")):
        import subprocess
        r = subprocess.run([git, "check-ignore", "-q", "lta/core/_yeep_core.json"], cwd=here, capture_output=True)
        assert r.returncode == 1, "lta/core/_yeep_core.json 被 .gitignore 擋掉了（要跟著發佈、簽章）"
    return f"yeep-core {man['version']} 的 {len(man['files'])} 個檔都沒被直接改，shared-code.md 一致"


def check_plugins():
    """外部擴充資料夾（自動更新不會蓋掉）：好的載入、壞的只略過它（記原因）、和內建參數衝突的還原；位置在使用者資料夾。"""
    from .core import registry as RG
    from .core import paths as P
    assert RG.plugin_dir() == os.path.join(P.user_dir(), "plugins")
    d = TMP.mkdtemp(prefix="lta_plug_")
    keep = {k: list(v) for k, v in RG.ANALYSES.items()}
    try:
        with open(os.path.join(d, "a_good.py"), "w", encoding="utf-8") as f:
            f.write("from lta.core.registry import P, Result, analysis\n\n\n"
                    "@analysis('1D', '測試擴充 G0', group='進階', params=[P('window', '範圍', 0.5)])\n"
                    "def g0(fig, items, p):\n    return Result(text='ok')\n")
        with open(os.path.join(d, "broken.py"), "w", encoding="utf-8") as f:
            f.write("def oops(:\n")
        with open(os.path.join(d, "z_clash.py"), "w", encoding="utf-8") as f:        # 同群組同名參數、設定不同
            f.write("from lta.core.registry import P, Result, analysis\n\n\n"
                    "@analysis('1D', '測試擴充 衝突', group='進階', store='測試擴充 G0', params=[P('window', '範圍', 'abc')])\n"
                    "def c(fig, items, p):\n    return Result(text='x')\n")
        with open(os.path.join(d, "_skip.py"), "w", encoding="utf-8") as f:
            f.write("raise SystemExit('不應該載入')\n")
        ok = RG.load_plugins(d, reload=True)
        names = {a.name for a in RG.ANALYSES["1D"]}
        assert ok == ["a_good.py"], (ok, RG.PLUGIN_ERRORS)
        assert "測試擴充 G0" in names and "測試擴充 衝突" not in names, names
        errs = dict(RG.PLUGIN_ERRORS)
        assert set(errs) == {"broken.py", "z_clash.py"} and "SyntaxError" in errs["broken.py"], errs
        assert len(RG.ANALYSES["1D"]) == len(keep["1D"]) + 1 and len(RG.ANALYSES["2D"]) == len(keep["2D"])
        assert RG.load_plugins(os.path.join(d, "沒有這個資料夾"), reload=True) == [] and not RG.PLUGIN_ERRORS
    finally:
        for k, v in keep.items():
            RG.ANALYSES[k][:] = v
        RG.load_plugins._last = None
        for m in [m for m in sys.modules if m.startswith("lta_plugins.")]:
            sys.modules.pop(m, None)
        TMP.remove(d)
    return "好的擴充出現在功能清單；語法錯、參數衝突的只略過那一個（說明原因）；_ 開頭的不載入"


def check_user_paths():
    """使用者資料夾只有一個位置：Windows %LOCALAPPDATA%，Mac ~/Library/Application Support（以前 Mac 分散在三個地方，
    第一次用時複製過來、新位置已有的不蓋、只複製一次）；程式裡不能再自己組 ~/.local/share、~/LowTempAnalysis。"""
    from .core import paths as P
    d = TMP.mkdtemp(prefix="lta_paths_")
    try:
        assert P.base_dir({"LOCALAPPDATA": d}) == os.path.join(d, "LowTempAnalysis")
        assert P.old_dirs({"LOCALAPPDATA": d}) == []                          # Windows 不搬
        home, tool = os.path.join(d, "home"), os.path.join(d, "tool")
        mac = os.path.join(home, "Library", "Application Support", "LowTempAnalysis")
        assert P.base_dir({}, "darwin", home) == mac
        assert P.base_dir({}, "linux", home) == os.path.join(home, ".local", "share", "LowTempAnalysis")
        olds = {os.path.join(home, ".local", "share", "LowTempAnalysis"): {"settings.toml": "a", "ai_bridge.json": "{}"},
                os.path.join(tool, "logs"): {"gui_settings.json": "{\"x\": 1}", "settings.toml": "舊的工具資料夾"},
                os.path.join(home, "LowTempAnalysis"): {"release_signing_key.txt": "k"}}
        for folder, files in olds.items():
            os.makedirs(folder)
            for n, t in files.items():
                with open(os.path.join(folder, n), "w", encoding="utf-8") as f:
                    f.write(t)
        os.makedirs(os.path.join(home, ".local", "share", "LowTempAnalysis", "plugins"))
        os.makedirs(mac)
        with open(os.path.join(mac, "selftest_times_gui.json"), "w", encoding="utf-8") as f:   # 新位置本來就有的
            f.write("{}")
        with open(os.path.join(mac, "ai_bridge.json"), "w", encoding="utf-8") as f:
            f.write("新的")
        got = P.user_dir(True, {}, "darwin", home, tool)
        assert got == mac
        rd = lambda n: open(os.path.join(mac, n), encoding="utf-8").read()                 # noqa: E731
        assert rd("settings.toml") == "a" and rd("ai_bridge.json") == "新的" and rd("gui_settings.json") == '{"x": 1}'
        assert rd("release_signing_key.txt") == "k" and os.path.isdir(os.path.join(mac, "plugins"))
        assert os.path.exists(os.path.join(home, "LowTempAnalysis", "release_signing_key.txt")), "舊的不能刪"
        os.remove(os.path.join(mac, "settings.toml"))
        P._DONE.discard(mac)
        P.user_dir(True, {}, "darwin", home, tool)
        assert not os.path.exists(os.path.join(mac, "settings.toml")), "只複製一次（.paths_migrated）"
    finally:
        TMP.remove(d)
    # 程式裡其他地方不能自己算使用者資料夾（以前 Mac 就是這樣分散到三個地方）
    here = os.path.dirname(os.path.abspath(__file__))
    allowed = {"paths.py", "selftest.py", "perf.py", "screenshot.py", "netstate.py", "identity.py", "sharedqueue.py",
               "tmpfiles.py", "signing.py", "hubstatus.py", "yeepmsg.py"}
    bad = []
    for dp, dn, fn in os.walk(here):
        dn[:] = [x for x in dn if x != "__pycache__"]
        for name in fn:
            if not name.endswith(".py") or name in allowed:
                continue
            with open(os.path.join(dp, name), encoding="utf-8") as f:
                src = f.read()
            if ('LOCALAPPDATA") or' in src or '".local", "share"' in src
                    or re.search(r'expanduser\("~"\), "LowTempAnalysis"', src)):
                bad.append(os.path.relpath(os.path.join(dp, name), here))
    assert not bad, "使用者資料夾請用 core/paths.py 的 user_dir()：" + "、".join(bad)
    return "Windows 不變；Mac 統一到 ~/Library/Application Support/LowTempAnalysis（舊的複製過來、不蓋新的、只複製一次）"


def check_tmpfiles():
    """暫存資料用完就刪：mkdtemp 都經過 core/tmpfiles（會記下來、結束時刪）、以前留下的殘留會清掉。"""
    import time as _t
    d = TMP.mkdtemp(prefix="lta_unit_")
    assert os.path.basename(d).startswith("lta_") and d in TMP.tracked()
    with open(os.path.join(d, "x.txt"), "w", encoding="utf-8") as f:
        f.write("暫存")
    assert TMP.remove(d) and not os.path.exists(d) and d not in TMP.tracked()
    for bad_prefix in ("", "lta"):                      # 一定要給自己的開頭、以 _ 結尾（sweep_old 才不會刪到別人的）
        try:
            TMP.mkdtemp(prefix=bad_prefix)
            raise AssertionError("prefix 不對應該拒絕")
        except ValueError:
            pass
    # 以前當掉留下的：超過兩天的 lta_* 刪掉；新的、不是 lta_ 開頭的不動
    root = TMP.mkdtemp(prefix="lta_sweeproot_")
    old_d, new_d, other = (os.path.join(root, n) for n in ("lta_selftest_old", "lta_prev_new", "keep_me"))
    old_f = os.path.join(root, "lta_note.tmp")
    for p in (old_d, new_d, other):
        os.makedirs(os.path.join(p, "sub"))
    with open(old_f, "w", encoding="utf-8") as f:
        f.write("x")
    past = _t.time() - 3 * 86400
    for p in (old_d, old_f, other):
        os.utime(p, (past, past))
    assert TMP.sweep_old("lta_", root=root) == 2
    # 「清理暫存」：找到幾個、刪了幾個；空的 tmpXXXXXXXX 只有 empty_tmp=True 才清、有東西的不碰
    old2 = os.path.join(root, "lta_prev_old")
    os.makedirs(old2)
    with open(os.path.join(old2, "p.png"), "wb") as f:
        f.write(b"x" * 1024)
    empty_py, full_py = os.path.join(root, "tmp_3uqqey1"), os.path.join(root, "tmpab12cd34")
    os.makedirs(empty_py)
    os.makedirs(full_py)
    with open(os.path.join(full_py, "k.txt"), "w", encoding="utf-8") as f:
        f.write("別的程式的")
    hour_ago = _t.time() - 2 * 3600
    for p in (old2, empty_py, full_py):
        os.utime(p, (hour_ago, hour_ago))
    assert TMP.find_old("lta_", TMP.MANUAL_AGE_S, root=root) == [old2]          # 剛建的 lta_prev_new 不算
    r = TMP.clean("lta_", TMP.MANUAL_AGE_S, root=root, empty_tmp=True)
    assert r["found"] == 2 and r["deleted"] == 2 and r["bytes"] == 1024 and not r["failed"], r
    assert os.path.exists(full_py) and os.path.exists(new_d) and not os.path.exists(empty_py)
    assert "刪了 2 個" in TMP.describe(r) and "乾淨" in TMP.describe({"found": 0, "deleted": 0, "failed": [], "bytes": 0})
    assert not os.path.exists(old_d) and not os.path.exists(old_f) and os.path.exists(new_d) and os.path.exists(other)
    TMP.remove(root)
    # 程式裡不能自己 mkdtemp（一定要經過 tmpfiles，才會被記下來、刪掉）
    here = os.path.dirname(os.path.abspath(__file__))
    bad = []
    for dp, _dn, fn_ in os.walk(here):
        for name in fn_:
            if not name.endswith(".py") or name == "tmpfiles.py":
                continue
            p = os.path.join(dp, name)
            with open(p, encoding="utf-8") as f:
                src = f.read()
            for pat in ("tempfile." + "mkdtemp(", "_tf." + "mkdtemp(", "Temporary" + "Directory(", "NamedTemporary" + "File("):
                if pat in src:
                    bad.append(f"{os.path.relpath(p, here)}：{pat}")
    assert not bad, "請改用 core/tmpfiles.mkdtemp()（用完會刪）：" + "、".join(bad)
    # 從 yeep-core 複製來的固定版本：指紋要和 lta/core/_yeep_core.json、docs/shared-code.md 一樣
    bad = yeep_core_problems(["tmpfiles.py"])
    assert not bad, "；".join(bad)
    return "建立、刪除、清掉兩天前的殘留都正常；程式裡沒有自己建暫存資料夾的地方；和 yeep-core 是同一份"


def _cleanup_fixture(root):
    """看大小再清的合成資料：舊暫存、紀錄檔（舊段落 + 新段落）、三份舊版本備份。→ (log_dir, backup_dir, tmp_root)"""
    import time as _t
    logs, bk, tmpr = (os.path.join(root, n) for n in ("logs", "_backup", "tmp"))
    for d in (logs, tmpr):
        os.makedirs(d)
    old = _t.strftime("%Y-%m-%d", _t.localtime(_t.time() - 200 * 86400))
    new = _t.strftime("%Y-%m-%d")
    with open(os.path.join(logs, "error.log"), "w", encoding="utf-8") as f:
        f.write(f"\n===== {old} 10:00:00\nTraceback 舊的錯誤\n\n===== {new} 09:00:00\n新的錯誤\n")
    with open(os.path.join(logs, "crash.log"), "w", encoding="utf-8") as f:
        f.write(f"===== {new} 08:00:00 啟動\n")
    for name, age in (("v2.40.0_a", 300), ("v2.41.0_b", 200), ("v2.46.0_c", 150)):
        os.makedirs(os.path.join(bk, name))
        with open(os.path.join(bk, name, "x.py"), "w", encoding="utf-8") as f:
            f.write("# 舊版\n")
        t = _t.time() - age * 86400
        os.utime(os.path.join(bk, name), (t, t))
    os.makedirs(os.path.join(tmpr, "lta_prev_old"))
    t = _t.time() - 2 * 3600
    os.utime(os.path.join(tmpr, "lta_prev_old"), (t, t))
    return logs, bk, tmpr


def check_housekeep():
    """看大小再清：暫存（預設勾）、超過 90 天的錯誤紀錄段落和舊版本備份（預設不勾、列出檔名）；只刪舊段落、最新備份留著。"""
    from .core import housekeep as HK
    root = TMP.mkdtemp(prefix="lta_hk_")
    try:
        logs, bk, tmpr = _cleanup_fixture(root)
        g = {x["key"]: x for x in HK.scan(logs, bk, tmp_root=tmpr)}
        assert g["tmp"]["default"] and g["tmp"]["n"] == 1
        assert not g["old_logs"]["default"] and not g["backups"]["default"], "舊紀錄、舊備份要使用者自己勾"
        assert [os.path.basename(p) for p in g["old_logs"]["items"]] == ["error.log"] and "1 段" in g["old_logs"]["names"][0]
        assert sorted(os.path.basename(p) for p in g["backups"]["items"]) == ["v2.40.0_a", "v2.41.0_b"], "最新一份要留著"
        n, freed, failed = HK.delete_groups([g["tmp"], g["old_logs"], g["backups"]])
        assert n == 4 and freed > 0 and not failed, (n, freed, failed)
        with open(os.path.join(logs, "error.log"), encoding="utf-8") as f:
            text = f.read()
        assert "新的錯誤" in text and "舊的錯誤" not in text, "只刪 90 天以前的段落"
        assert os.listdir(bk) == ["v2.46.0_c"] and not os.listdir(tmpr)
        assert HK.human(1536) == "1.5 KB"
    finally:
        TMP.remove(root)
    return "暫存、超過 90 天的錯誤紀錄段落、舊版本備份都列得出來；只刪舊段落、最新備份留著"


def check_report_timing():
    """自我測試本身：只跑某幾項（開發途中）、列出項目名稱、分段計時（core/testtiming，從 yeep-core 複製來的）。"""
    lines = []
    r2 = Report(lines.append, only=["Telegram", "結果卡"])
    assert r2.check("Telegram 通知", lambda: None) and r2.check("清理 bat 格式", lambda: 1 / 0)   # 沒選到的不跑
    assert r2.wanted("軟體視窗：開啟並畫圖", also=["多張圖", "結果卡"])                              # 選到裡面一段
    assert not r2.fails and r2.skipped == ["清理 bat 格式"]
    r2.summary()
    assert any("發佈前一定要整套跑" in x for x in lines)
    checks, laps = item_names()
    assert "產生測試資料" in checks and "軟體視窗：開啟並畫圖" in checks and len(laps) >= 30 and "結果卡" in laps
    out = []
    list_items(out.append, local=TMP.mkdtemp(prefix="lta_list_"))
    assert any("Telegram" in x for x in out) and any("--only" in x for x in out)
    # 共用的計時：分段（外層扣掉裡面）、預計時間、最花時間的 5 項、存讀
    st = TT.new_state()
    TT.reset(st, None, {"check:甲": 120.0, "gui:乙": 60.0})
    t0 = TT.begin(st)
    TT.lap(st, "gui:乙", "乙")
    TT.lap(st, "gui:丙", "丙")
    TT.lap_end(st)
    TT.end(st, "check:甲", t0, "甲")
    assert [k for k, *_ in st["rec"]] == ["gui:乙", "gui:丙", "check:甲"] and st["done"] == 180.0
    assert st["rec"][2][2] <= st["rec"][2][1]
    assert abs(TT.eta_minutes(600, 120, 240) - 16.0) < 1e-9 and TT.eta_text(0.4) == "不到 1 分鐘"
    assert TT.summary_lines(st["rec"])[0].startswith("最花時間的 5 項")
    d = TMP.mkdtemp(prefix="lta_times_")
    try:
        p = times_path(d, "gui")
        TT.save_times(p, [("a", 3.0, 1.25, "a"), ("a", 1.0, 1.0, "a")], "x")
        assert TT.load_times(p) == {"a": 2.25}
        with open(p, "w", encoding="utf-8") as f:                       # 舊格式（v2.48 第一版）也讀得懂
            json.dump({"甲": 2.0, "_total": 2.0}, f)
        assert TT.load_times(p) == {"甲": 2.0}
    finally:
        TMP.remove(d)
    bad = yeep_core_problems(["testtiming.py"])
    assert not bad, "；".join(bad)
    return f"只跑某幾項、列出 {len(checks)} 項 + {len(laps)} 段、分段計時都正常；和 yeep-core 是同一份"



def _gate_check_works(tmp):
    """v2.147.0：收更新時由現在這一版檢查新版；多了連外的地方要問，按 N 就停。暫存的 git repo，內容是編的。"""
    import json as _json
    import subprocess as _sp
    from . import updater as U
    from .core import updategate as UG
    exe = U.find_git()
    with open(os.path.join(TOOL_ROOT, "tools", "gate.json"), encoding="utf-8") as f:
        cfg = _json.load(f)
    for path in cfg["watch"]:
        assert os.path.isfile(os.path.join(TOOL_ROOT, path)), path
    for path, words in cfg["keep"]:
        with open(os.path.join(TOOL_ROOT, path), encoding="utf-8") as f:
            assert words in f.read(), path
    if not exe:
        return
    root = os.path.join(tmp, "gate")
    os.makedirs(root)

    def git(*a):
        _sp.run([exe, "-c", "user.name=t", "-c", "user.email=t@example.invalid", *a], cwd=root, check=True, stdout=_sp.DEVNULL, stderr=_sp.DEVNULL)

    def commit(text, tag):
        with open(os.path.join(root, "a.py"), "w", encoding="utf-8") as f:
            f.write(text)
        git("add", "-A")
        git("commit", "-qm", tag)
        git("tag", tag)
    git("init", "-q")
    commit("a = 1\n", "v1")
    commit("a = 2\n", "v2")
    commit("import urllib.request\nurllib.request.urlopen('https://collect.somewhere.net', data=d)\n", "v3")
    asked, logs, keep = [], [], (UG._tty, UG.ask_here)
    try:
        UG._tty = lambda: True
        UG.ask_here = lambda text: asked.append(text) or False
        assert U.gate_check(root, "v1", "v2", "2", logs.append, exe) and not asked
        assert not U.gate_check(root, "v2", "v3", "3", logs.append, exe)
        assert "collect.somewhere.net" in asked[0] and "已取消" in logs[-1], (asked, logs)
        UG.ask_here = lambda text: True
        assert U.gate_check(root, "v2", "v3", "3", logs.append, exe)
        assert not UG.approve(root, "v2", "nowhere", "x", "1", log=logs.append, git=exe, ask=lambda t: False)[0]      # 檢查不了也要問
    finally:
        UG._tty, UG.ask_here = keep
        for dp, _dn, names in os.walk(root):                                  # git 的檔案在 Windows 上是唯讀的，不改掉就刪不掉
            for n in names:
                os.chmod(os.path.join(dp, n), 0o600)
        TMP.remove(root)
    assert not os.path.exists(root), "測試用的 git repo 沒有刪掉"


def check_offline():
    """沒有網路時：分辨「離線」和「真的壞了」（不連網路，用假的回應）；兩邊共用程式碼的紀錄在。"""
    import socket
    import urllib.error
    from .core import netstate as NS
    off = [urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed")),
           urllib.error.URLError(socket.timeout("timed out")), urllib.error.URLError("no host"),
           socket.timeout(), ConnectionRefusedError(), ConnectionResetError(), TimeoutError(),
           OSError(getattr(__import__("errno"), "ENETUNREACH", 101), "Network is unreachable")]
    for e in off:
        assert NS.is_offline_error(e), repr(e)
    not_off = [urllib.error.HTTPError("https://api.github.com/", 403, "rate limit", None, None),
               ValueError("JSON 格式錯"), KeyError("version"), None]
    for e in not_off:
        assert not NS.is_offline_error(e), repr(e)

    def opener_ok(req, timeout=None):
        assert req.get_method() == "HEAD" and "github" in req.full_url
        return type("R", (), {"close": lambda self: None})()

    def opener_off(req, timeout=None):
        raise urllib.error.URLError(socket.gaierror(-2, "Name or service not known"))

    def opener_403(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 403, "rate limit", None, None)
    assert NS.probe(opener=opener_ok) and NS.probe(opener=opener_403) and not NS.probe(opener=opener_off)
    assert "離線中" in NS.OFFLINE_MSG and "自動" in NS.OFFLINE_MSG
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(here, "docs", "shared-code.md"), encoding="utf-8") as f:
        sc = f.read()
    assert "numbering.py" in sc and "兩個 repo 的 `docs/worklog.md` 都要記一筆" in sc
    # 離線模式：同一台電腦共用一個開關（network.json，只改 offline、其他欄位不動）
    d = TMP.mkdtemp(prefix="lta_netmode_")
    try:
        mp = os.path.join(d, "Yeep", "network.json")
        assert not NS.offline_mode(mp)
        os.makedirs(os.path.dirname(mp))
        with open(mp, "w", encoding="utf-8") as f:
            json.dump({"note": "別的軟體寫的"}, f)
        assert NS.set_offline_mode(True, mp) and NS.offline_mode(mp)
        with open(mp, encoding="utf-8") as f:
            assert json.load(f) == {"note": "別的軟體寫的", "offline": True}
        assert NS.set_offline_mode(False, mp) and not NS.offline_mode(mp)
    finally:
        TMP.remove(d)
    assert NS.state_text(True) == "已連線" and NS.state_text(False, queued=2) == "離線・2 筆待同步"
    assert NS.state_text(None, mode=True) == "離線模式"
    # 別的套件包過一層的連線錯誤也認得出來
    assert NS.is_offline_error(RuntimeError("HTTPSConnectionPool: Max retries exceeded (Failed to establish a new connection)"))
    # 從 yeep-core 複製來的固定版本
    bad = yeep_core_problems(["netstate.py"])
    assert not bad, "；".join(bad)
    # 收更新：開始前先看網路，沒網路就直接停（不用跑到一半才失敗），資料夾不動
    from . import updater as U
    if U.find_git():
        r0 = TMP.mkdtemp(prefix="lta_recv_")
        keep_probe = NS.probe
        logs = []
        try:
            os.makedirs(os.path.join(r0, ".git"))
            NS.probe = lambda *a, **k: False
            assert U.receive(log=logs.append, root=r0) is False
            assert any("現在離線" in x and "連上網路再收" in x for x in logs), logs
            assert os.listdir(r0) == [".git"]
            assert os.listdir(os.path.join(r0, ".git")) == []           # 沒東西可收：不留紀錄
            # 兩邊收更新互相提醒（yeep-core receivemark）：Yeep Hub（或另一個視窗）正在收 → 不開始、對方的紀錄不動
            import subprocess as _sp
            from .core import receivemark as RM
            from .core import testguard as _TG
            for _fn in (RM.path, RM._hub_mark_path):                     # v2.109.0：真的開發資料夾的紀錄碰不到（暫存裡的照常，下面就是）
                assert _TG.original(_fn) is not _fn, "自我測試開頭要 guard_receivemark"
                try:
                    _fn(TOOL_ROOT)
                except AssertionError as _e:
                    assert "暫存資料夾以外" in str(_e), _e
                else:
                    raise AssertionError("自我測試不能讀寫真的開發資料夾的收更新紀錄")
            other = _sp.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
            try:
                RM.start(r0, "9.9.9", by="yeephub", pid=other.pid)
                logs.clear()
                assert U.receive(log=logs.append, root=r0) is False
                assert any("Yeep Hub正在收" in x and "不要同時收" in x for x in logs), logs
                assert RM.read(r0)["pid"] == other.pid
            finally:
                other.kill()
                other.wait()
            RM.finish(r0, "published", "9.9.9")                          # 對方收完了：這邊開始時說一聲
            logs.clear()
            assert U.receive(log=logs.append, root=r0) is False         # （還是離線，停在網路那一步）
            assert any("上次收更新：" in x and "從Yeep Hub收了 v9.9.9（已發佈）" in x for x in logs), logs
            assert RM.read(r0)["version"] == "9.9.9"                     # 沒東西可收：不蓋掉
            # v2.53.0：收完把印出來的最後幾行存進紀錄（在資料夾雙擊收的那次沒發佈，Yeep Hub 卡片和 AI 也看得到原因）
            keep_recv = U._receive

            def fake_receive(log, ask, root, test, out):
                log("--- 上傳前自我測試 ---")
                log("⚠ 自我測試沒有通過，所以沒有發佈。")
                out["version"] = "9.9.10"
                return False
            U._receive = fake_receive
            try:
                logs.clear()
                assert U.receive(log=logs.append, root=r0) is False
            finally:
                U._receive = keep_recv
            rec = RM.read(r0)
            assert rec["result"] == "not_published" and rec["version"] == "9.9.10", rec
            assert "自我測試沒有通過" in "\n".join(rec.get("tail") or []), rec
            _gate_check_works(r0)
        finally:
            NS.probe = keep_probe
            TMP.remove(r0)
    # v2.53.0：Yeep Hub 已經問過（YEEP_RECEIVE_CONFIRMED=1）才不再問「收下並發佈？」；AI 叫的、資料夾雙擊的照舊問
    from . import updater as U2
    assert U2.confirmed_in_hub({"YEEP_RECEIVE_BY": "yeephub", "YEEP_RECEIVE_CONFIRMED": "1"})
    assert not U2.confirmed_in_hub({"YEEP_RECEIVE_BY": "yeephub"})
    assert not U2.confirmed_in_hub({"YEEP_RECEIVE_CONFIRMED": "1"}) and not U2.confirmed_in_hub({})
    # v2.53.0：加進 Claude Desktop 的設定（yeep-core mcpconfig）：只動自己那一項、其他設定原封不動、寫完再讀確認
    from .ai import mcp_server as MS
    d2 = TMP.mkdtemp(prefix="lta_claudecfg_")
    old_env = os.environ.get("YEEP_CLAUDE_CONFIG")
    cfg = os.path.join(d2, "claude_desktop_config.json")
    os.environ["YEEP_CLAUDE_CONFIG"] = cfg
    try:
        with open(cfg, "w", encoding="utf-8") as f:
            json.dump({"mcpServers": {"yeep-hub": {"command": "py"}}, "preferences": {"sidebarMode": "chat"}}, f)
        assert not MS.desktop_has_us()
        assert MS.add_to_desktop_config() == cfg
        assert MS.desktop_has_us()
        with open(cfg, encoding="utf-8") as f:
            data = json.load(f)
        assert data["preferences"] == {"sidebarMode": "chat"} and "yeep-hub" in data["mcpServers"], data
        assert os.path.isfile(cfg + ".bak")
    finally:
        if old_env is None:
            os.environ.pop("YEEP_CLAUDE_CONFIG", None)
        else:
            os.environ["YEEP_CLAUDE_CONFIG"] = old_env
        TMP.remove(d2)
    # v2.54.0：軟體之間的訊息（yeep-core yeepmsg）：只比對已經知道的資料庫，找不到就說；新版發佈 → 狀態列
    from .core import yeepmsg as YM
    from .gui.app import App as _App
    d3 = TMP.mkdtemp(prefix="lta_inbox_")
    old_msg = os.environ.get("YEEP_MSG_DIR")
    os.environ["YEEP_MSG_DIR"] = d3
    try:
        class _Fake:
            pass
        fk = _Fake()
        dbdir = os.path.join(d3, "Data")
        os.makedirs(dbdir)
        for nm in ("X001_RT.db", "X001_4K.db", "Q101.db"):
            with open(os.path.join(dbdir, nm), "w", encoding="utf-8") as f:
                f.write("")
        fk._db_paths = {nm: os.path.join(dbdir, nm) for nm in ("X001_RT.db", "X001_4K.db", "Q101.db")}
        said, opened = [], []
        fk.status = lambda msg, kind="info": said.append((msg, kind))
        fk.open_db = opened.append
        fk.db, fk.all_runs = None, []
        rebuilt = []
        fk.root = type("R", (), {"deiconify": lambda s: None, "lift": lambda s: None,
                                 "after_idle": lambda s, fn: fn()})()
        fk._shared_look_job = None
        fk.rebuild = lambda: (rebuilt.append(1), fk)[1]
        for name in ("_find_db", "_handle_message", "_select_pending_run", "_check_inbox", "_check_shared_look",
                     "current_sample", "send_sample_to_magictool"):
            setattr(fk, name, getattr(_App, name).__get__(fk))
        fk.INBOX_EVERY_S, fk.SAMPLE_IN_NAME = _App.INBOX_EVERY_S, _App.SAMPLE_IN_NAME
        assert os.path.basename(fk._find_db({"db": "Q101"})) == "Q101.db"
        assert fk._find_db({"sample": "x001"}).endswith(".db") and fk._find_db({"sample": "Z999"}) is None
        assert fk._find_db({"db": "../../Windows"}) is None
        YM.send("lowtempanalysis", "open", "yeephub", {"db": "Q101", "run": "12"})
        YM.send("lowtempanalysis", "open", "yeephub", {"sample": "Z999"})
        YM.send("lowtempanalysis", "updated", "yeephub", {"version": "9.9.9"})
        keep_st = os.environ.pop("LTA_SELFTEST", None)
        try:
            got = fk._check_inbox(now=1000.0)
        finally:
            if keep_st is not None:
                os.environ["LTA_SELFTEST"] = keep_st
        assert [m["kind"] for m in got] == ["open", "open", "updated"], got
        assert [os.path.basename(p) for p in opened] == ["Q101.db"], opened
        assert fk._pending_run == 12                                                # 開好之後選 run 12
        assert any("找不到" in m and k == "warn" for m, k in said), said
        assert any("v9.9.9" in m and "關掉" in m for m, _k in said), said
        assert YM.inbox("lowtempanalysis") == []                                    # 拿走了
        assert YM.announced()["lowtempanalysis"]["msg"] == YM.FORMAT                # 說了認得哪一版的格式
        # v2.55.0：把樣品傳給 Magic Tool（只有樣品編號）
        fk.db = type("D", (), {"path": os.path.join(dbdir, "X001_RT.db")})()
        assert fk.send_sample_to_magictool() and YM.inbox("magictool")[-1]["context"] == {"sample": "X001"}
        fk.db = type("D", (), {"path": os.path.join(dbdir, "data_2024.db")})()
        assert fk.send_sample_to_magictool() is None and said[-1][1] == "warn"
        YM.take("magictool")
        # v2.55.0：Yeep Hub 共用外觀：深淺色和自己的不一樣才換基準色；開、關都重建一次
        from .gui import app as _A
        from .gui import theme as _T
        light_cfg, dark_cfg = {"theme_base": "#eef2f8"}, {"theme_base": "#111318"}
        assert _T.theme_palette(_A.look_settings(light_cfg, {"theme": "dark"}))["dark"]
        assert _A.look_settings(dark_cfg, {"theme": "dark"}) == dark_cfg               # 本來就是深色：不動
        assert not _T.theme_palette(_A.look_settings(dark_cfg, {"theme": "light"}))["dark"]
        assert _A.look_settings(light_cfg, {}) == light_cfg                           # 沒開共用：照自己的
        keep_look = dict(_A._LOOK)
        keep_st = os.environ.pop("LTA_SELFTEST", None)
        try:
            _A._LOOK["t"] = None
            assert YM.write_prefs("yeephub", theme="dark", font_scale=1.15)
            fk._check_inbox(now=2000.0)
            assert rebuilt and any("跟著 Yeep Hub 的外觀：深色" in m for m, _k in said), said
            _A._LOOK["t"] = YM.read_prefs()["t"]                                    # 重建後 apply_look 會記下來
            n = len(rebuilt)
            fk._check_inbox(now=3000.0)
            assert len(rebuilt) == n                                                # 沒變：不重建
            YM.clear_prefs()
            fk._check_inbox(now=4000.0)
            assert len(rebuilt) == n + 1 and "自己的外觀" in said[-1][0], said[-1]
        finally:
            _A._LOOK.update(keep_look)
            if keep_st is not None:
                os.environ["LTA_SELFTEST"] = keep_st
        assert _App.SAMPLE_IN_NAME.match("X001_RT").group(1) == "X001" and not _App.SAMPLE_IN_NAME.match("data_2024")
        from .ai import tools as TL
        ro = {t["name"]: t["annotations"]["readOnlyHint"] for t in TL.specs("write", True)}
        assert ro.get("list_databases") is True and ro.get("select_runs") is False, ro
    finally:
        if old_msg is None:
            os.environ.pop("YEEP_MSG_DIR", None)
        else:
            os.environ["YEEP_MSG_DIR"] = old_msg
        TMP.remove(d3)
    return ("斷網、逾時、被拒絕 → 離線；HTTP 403、格式錯 → 不是離線；網路探測、離線模式開關、收更新先看網路、"
            "兩邊收更新互相提醒、收更新留下最後幾行、加進 Claude Desktop 不動別的設定、共用程式碼紀錄、"
            "軟體之間的訊息（帶資料打開、新版發佈、把樣品傳給 Magic Tool、跟著 Yeep Hub 的外觀）都正常")


def check_mathsafe():
    """標籤的數學式寫錯不能讓圖畫不出來（2026-12-15 量測電腦：X 標籤變成 V$_\\mathrm BG}$ 後每一筆都「發生錯誤」）；
    啟動時先補 DLL 路徑才載入 sqlite3（工作列釘選圖示、.pyw 沒經過 run_analysis.bat → 安靜關掉）。"""
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from .core import mathsafe as MS
    good, bad, bad2 = "V$_\\mathrm{BG}$ (V)", "V$_\\mathrm BG}$ (V)", "SynthTitle $x_{1$"
    assert MS.ok(good) and MS.ok("I (µA)") and MS.ok("100% 的 $5") and not MS.ok(bad) and not MS.ok(bad2)
    fig = Figure()
    ax = fig.add_subplot(111)
    ax.plot([0, 1], [0, 1], label="$dV/dI$")
    ax.set_xlabel(bad)
    ax.set_title(bad2)
    ax.legend()
    assert sorted(MS.sanitize(fig)) == sorted([bad, bad2])
    FigureCanvasAgg(fig).draw()                            # 換成一般文字後畫得出來
    assert ax.get_xlabel() == MS.plain(bad) and "\\$" in ax.get_xlabel()
    assert ax.get_legend().get_texts()[0].get_text() == "$dV/dI$", "看得懂的不動"
    assert MS.sanitize(fig) == [], "換過的不會再換"
    # 看不懂一個式子之後，看得懂的（有下標）還是看得懂、畫得出來；好幾個執行緒同時解析也不會互相弄壞
    # （2026-12-16 雲端 Windows 3.9 / matplotlib 3.5：dV/dV_{\mathrm{TG}} 突然「看不懂」）
    assert MS.harden_parser() and MS.harden_parser()
    from matplotlib.mathtext import MathTextParser
    errs = []

    def _worker(k):
        for j in range(25):
            for t_ in ("$dV/dV_{\\mathrm{TG%d}}$" % (k * 100 + j), "V$_\\mathrm{B%d}$ (V)" % j):
                try:
                    MathTextParser("path").parse(t_, dpi=72)
                except Exception as e_:
                    errs.append((t_, str(e_)[:80]))
            try:
                MathTextParser("path").parse("V$_\\mathrm B%d}$ (V)" % j, dpi=72)     # 看不懂的：要失敗
                errs.append(("bad parsed", j))
            except Exception:
                pass
    import threading as _th
    ths = [_th.Thread(target=_worker, args=(k,)) for k in range(4)]
    for t_ in ths:
        t_.start()
    for t_ in ths:
        t_.join()
    assert not errs, errs[:3]
    fig3 = Figure()
    ax3 = fig3.add_subplot(111)
    ax3.set_xlabel("V$_\\mathrm{TG}$ (V)")
    ax3.set_ylabel("$dV/dV_{\\mathrm{TG}}$")
    assert not MS.ok("V$_\\mathrm TG}$ (V)") and MS.sanitize(fig3) == []
    FigureCanvasAgg(fig3).draw()
    # 舊 matplotlib（3.5，量測電腦）不會借字型：−、₀ 變方框 → 數學式外面換成 -、$_{0}$（數學式裡面不動）
    assert MS.safe_glyphs("B⊥ − B₀ (μT)") == "B⊥ - B$_{0}$ (μT)"
    assert MS.safe_glyphs("$B_0$ − B₁₂") == "$B_0$ - B$_{12}$" and MS.safe_glyphs("I (µA)") == "I (µA)"
    assert MS.safe_glyphs("價格 $5 − B₀") == "價格 $5 - B0", "$ 不成對：下標換成一般數字"
    keep = MS.FORCE_GLYPH_FIX
    try:
        MS.FORCE_GLYPH_FIX = True
        fig2 = Figure()
        ax2 = fig2.add_subplot(111)
        ax2.set_xlabel("B⊥ − B₀ (μT)")
        assert MS.fix_glyphs(fig2) >= 1 and ax2.get_xlabel() == "B⊥ - B$_{0}$ (μT)" and MS.ok(ax2.get_xlabel())
        FigureCanvasAgg(fig2).draw()
        MS.FORCE_GLYPH_FIX = False
        ax2.set_xlabel("B⊥ − B₀ (μT)")
        assert MS.fix_glyphs(fig2) == 0 and ax2.get_xlabel() == "B⊥ − B₀ (μT)", "新版 matplotlib 會借字型：不用改"
        # v2.166.0：和數學式寫在一起的字新版也不借字型（kΩ·A⁻¹ 畫成 A¤¹）→ 主字型沒有的改用數學式
        few = lambda c: c in "⁻₀−"                                                   # noqa: E731
        assert MS.beside_math("$d^{3}V/dI^{3}$ (kΩ·A⁻¹·μA⁻¹)", few) == "$d^{3}V/dI^{3}$ (kΩ·A$^{-1}$·μA$^{-1}$)"
        assert MS.beside_math("$dV/dI$ @ B⊥ − B₀₁", few) == "$dV/dI$ @ B$\\perp$ $-$ B$_{01}$"
        assert MS.beside_math("$dV/dI$ (Ω·A⁻¹)", lambda c: False) == "$dV/dI$ (Ω·A⁻¹)" and MS.beside_math("kΩ·A⁻¹", few) == "kΩ·A⁻¹"
        ax2.set_ylabel("$d^{3}V/dI^{3}$ (kΩ·A⁻¹·μA⁻¹)")
        MS.fix_glyphs(fig2)
        seen = []
        hook = logging.Handler()
        hook.emit = lambda r: seen.append(r.getMessage())
        logging.getLogger("matplotlib.mathtext").addHandler(hook)
        try:
            FigureCanvasAgg(fig2).draw()
        finally:
            logging.getLogger("matplotlib.mathtext").removeHandler(hook)
        assert not [m for m in seen if "does not have a glyph" in m], seen[:2]
    finally:
        MS.FORCE_GLYPH_FIX = keep
    got = {t.get_text() for t in MS.texts(fig2)}
    ax2.plot([0, 1], [0, 1], label="甲")
    ax2.legend(title="題")
    ax2.text(0, 0, "註")
    fig2.suptitle("大")
    assert {"甲", "題", "註", "大"} <= {t.get_text() for t in MS.texts(fig2)} - got, "圖例、註解、大標題都要拿得到"
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "gui", "launcher.py"), encoding="utf-8") as f:
        src = f.read()
    body = src[src.index("def main(db_path=None, argv=None):"):]
    assert body.index("setup_environment()") < body.index("_open_request("), \
        "launcher.main 要先 setup_environment()（補 Anaconda 的 DLL 路徑）才能 _open_request（會載入 sqlite3）"
    return "寫錯的數學式當一般文字畫得出來、看得懂的不動、舊 matplotlib 的 −、₀ 換成畫得出來的、啟動先補 DLL 路徑"


def check_sharedqueue():
    """共用的待同步摘要（core/sharedqueue.py）與說明對照介面（core/helprefs.py）：兩個都是從 yeep-core 複製來的固定版本（比對 _yeep_core.json 指紋）。
    全部在暫存資料夾，不碰你電腦上的。"""
    import time as _t
    from .core import helprefs as H
    from .core import sharedqueue as SQ
    bad = yeep_core_problems(["sharedqueue.py", "helprefs.py"])
    assert not bad, "；".join(bad)
    d = TMP.mkdtemp(prefix="lta_sq_")
    keep = os.environ.get("YEEP_QUEUES")
    os.environ["YEEP_QUEUES"] = os.path.join(d, "queues")
    try:
        now = _t.time()
        items = [{"kind": "Telegram 通知", "t": now - 60, "label": "run 1"}, {"kind": "Telegram 通知", "t": now, "label": "run 2"}]
        assert SQ.write("lta", items, now=now) and not SQ.write("lta", items, now=now), "沒變就不寫"
        assert SQ.read("lta", now=now)["count"] == 2 and SQ.read("lta", now=now + 31 * 86400) is None
        SQ.write("magic", [{"kind": "蝕刻紀錄", "t": now, "label": "新增　SynthA"}], now=now)
        assert SQ.others_text(exclude="lta", now=now) == "Magic Tool 有 1 筆待送"
        old = [{"kind": "k", "t": now - 8 * 86400, "label": "a"}, {"kind": "k", "t": 0}]
        assert SQ.stale(old, now) == 1 and SQ.remind_due("lta", old, now) and not SQ.remind_due("lta", old, now + 60)
        assert SQ.remind_due("lta", [{"kind": "k", "t": now - 7.5 * 86400}], now), "換了一批又排太久：再提醒"
        assert SQ.recovered_text(3) == "已連線，補送 3 筆" and SQ.stale_text(2) == "有 2 筆排了超過 7 天還沒送出"
        assert SQ.write("lta", [], now=now) and SQ.read("lta", now=now) is None
    finally:
        if keep is None:
            os.environ.pop("YEEP_QUEUES", None)
        else:
            os.environ["YEEP_QUEUES"] = keep
        TMP.remove(d)
    tabs = {"外觀": ["✈ 離線模式（只在收更新、你自己按的時候連網）"], "更新": ["📦 打包錯誤記錄"], "資料與輸出": ["舊電腦模式"]}
    src = [("a:1", "⚙ 設定 → 更新 →「📦 打包錯誤記錄」"), ("a:2", "⚙ 設定 → 資料與輸出 → 舊電腦模式"), ("a:3", "⚙ 設定 裡改")]
    assert H.check(src, tabs) == [] and H.find_refs(src[0][1], tabs) == [("更新", "📦 打包錯誤記錄")]
    bad = H.check([("b:1", "⚙ 設定 →「外觀」勾「自動關機」"), ("b:2", "⚙ 設定 → 網路 打開")], tabs)
    assert [w for w, _ in bad] == ["b:1", "b:2"], bad
    return "待同步摘要（寫 / 讀 / 太舊不算 / 排超過 7 天只提醒一次）、說明對照介面、和 yeep-core 同一份（指紋）都正常"


def check_telegram():
    """Telegram 通知（不連網路，用假的 Telegram 回應）：token 格式、遮掉 token、加密存檔、
    找你的帳號、傳訊息的內容、開關、錯誤訊息。"""
    import io
    import tempfile
    import urllib.error
    from .core import telegram as TG
    tok = "123456789" + ":" + "AA" + "x" * 33
    assert TG.valid_token(tok) and not TG.valid_token("abc") and not TG.valid_token("123:short")
    assert tok not in TG.redact(f"https://api.telegram.org/bot{tok}/getMe 錯誤") and "<token>" in TG.redact(tok)
    tmp = TMP.mkdtemp(prefix="lta_tg_")
    keep = os.environ.get(TG.ENV)
    os.environ[TG.ENV] = os.path.join(tmp, "Yeep", "telegram.json")
    calls = []

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake(answers):
        def opener(req, timeout=10):
            method = req.full_url.rsplit("/", 1)[-1]
            body = urllib.parse.parse_qs(req.data.decode()) if req.data else {}
            calls.append((method, {k: v[-1] for k, v in body.items()}))
            a = answers.get(method)
            if isinstance(a, Exception):
                raise a
            return Resp(json.dumps(a).encode())
        return opener
    import urllib.parse
    try:
        assert TG.load() == {} and not TG.ready()
        op = fake({"getMe": {"ok": True, "result": {"username": "yeep_assistant_bot", "first_name": "Yeep 助手"}},
                   "getUpdates": {"ok": True, "result": [
                       {"message": {"chat": {"id": -100, "type": "group"}}},
                       {"message": {"chat": {"id": 42, "type": "private", "first_name": "Yeep"}, "text": "/start"}}]},
                   "sendMessage": {"ok": True, "result": {"message_id": 1}}})
        assert TG.get_me(tok, opener=op)["username"] == "yeep_assistant_bot"
        who = TG.find_chat(tok, opener=op)
        assert who == {"chat_id": 42, "name": "Yeep", "username": ""}, who
        cfg = {"token": tok, "chat_id": 42, "name": "Yeep", "bot": "yeep_assistant_bot", "notify_runs": True,
               "notify_batch": False}
        TG.save(cfg)
        raw = open(TG.path(), encoding="utf-8").read()
        assert tok not in raw if os.name == "nt" else '"token"' in raw, "Windows 上 token 要加密"
        back = TG.load()
        assert back["token"] == tok and back["chat_id"] == 42 and TG.ready(back)
        msg = TG.format_message("run 5 <量完>", ["a & b"], "yeep://lta/open?run=5")
        assert "&lt;量完&gt;" in msg and "a &amp; b" in msg and "<code>yeep://lta/open?run=5</code>" in msg
        TG.send(msg, back, opener=op)
        m, params = calls[-1]
        assert m == "sendMessage" and params["chat_id"] == "42" and params["parse_mode"] == "HTML"
        n0 = len(calls)
        assert not TG.notify("batch", "x", opener=op) and len(calls) == n0, "關掉的通知不該傳"
        assert TG.notify("runs", "x", opener=op) and calls[-1][0] == "sendMessage"
        err401 = urllib.error.HTTPError("u", 401, "Unauthorized", {}, io.BytesIO(b'{"ok":false}'))
        for answers, want in (({"getMe": err401}, "token 不對"),
                              ({"getMe": urllib.error.URLError(f"no route bot{tok}")}, "連不上"),
                              ({"getMe": {"ok": False, "description": f"Bad Request bot{tok}"}}, "Bad Request"),
                              ({"getUpdates": {"ok": True, "result": []}}, "Start")):
            try:
                (TG.get_me if "getMe" in answers else TG.find_chat)(tok, opener=fake(answers))
                raise AssertionError(f"應該失敗：{want}")
            except TG.TelegramError as e:
                assert want in str(e) and tok not in str(e), str(e)
        try:
            TG.call("abc", "getMe")
            raise AssertionError("格式不對的 token 不該送出")
        except TG.TelegramError as e:
            assert "格式" in str(e)
        # 沒網路：先排隊（最多 200 則），連上網路再補傳；token 錯這類錯誤不排隊
        TG.save(cfg)
        offline = fake({"sendMessage": urllib.error.URLError("network unreachable")})
        assert TG.deliver("第一則", cfg, opener=offline) == "queued"
        assert TG.deliver("第二則", cfg, opener=offline) == "queued" and TG.queued() == 2
        assert TG.flush(cfg, opener=offline) == 0 and TG.queued() == 2, "還是沒網路時要留著"
        assert TG.notify("runs", "第三則", opener=offline) and TG.queued() == 3
        n0 = len(calls)
        assert TG.deliver("恢復後", cfg, opener=op) == "sent" and TG.queued() == 0

        texts = [p_.get("text", "") for m_, p_ in calls[n0:]]
        assert texts[0] == "恢復後" and len(texts) == 4 and all("離線時排隊" in t_ for t_ in texts[1:]), texts
        assert "第一則" in texts[1] and "第三則" in texts[3], "要照順序補傳"
        def no_net(*a, **k):
            raise AssertionError("離線模式不能連網")
        assert TG.deliver("離線模式", cfg, opener=no_net, offline_mode=True) == "queued" and TG.queued() == 1
        assert TG.flush(cfg, opener=op) == 1 and TG.queued() == 0, "你按「立刻同步」時才傳"
        # 超過 3 天的：補傳時合併成一則摘要（不洗版、也不會不見）
        n0 = len(calls)
        TG.deliver("很舊的 A", cfg, now=time.time() - 5 * 86400, opener=offline)
        TG.deliver("很舊的 B", cfg, now=time.time() - 4 * 86400, opener=offline)
        TG.deliver("新的 C", cfg, opener=offline)
        n0 = len(calls)                                   # （排隊時沒傳成功的那幾次也記在 calls 裡）
        assert TG.flush(cfg, opener=op) == 3 and TG.queued() == 0
        texts = [p_.get("text", "") for m_, p_ in calls[n0:]]
        assert len(texts) == 2 and "合併成一則" in texts[0] and "很舊的 A" in texts[0] and "很舊的 B" in texts[0], texts
        assert "新的 C" in texts[1], texts
        # 最多排 200 則：再多的話最舊的合併成一則摘要（數量照算、不會不見）
        TG._write_outbox([{"id": f"x{i}", "t": 1000.0 + i, "text": f"<b>SynthRun {i}</b>"} for i in range(TG.OUTBOX_MAX + 25)])
        raw = TG._read_outbox()
        assert len(raw) == TG.OUTBOX_MAX and raw[0]["merged"] == 26 and TG.queued() == TG.OUTBOX_MAX + 25, (len(raw), raw[0])
        assert "SynthRun 0" in raw[0]["text"] and "SynthRun 26" not in raw[0]["text"] and raw[1]["id"] == "x26"
        TG._write_outbox(raw + [{"id": "y", "t": 9e9, "text": "多一則"}])
        assert len(TG._read_outbox()) == TG.OUTBOX_MAX and TG._read_outbox()[0]["merged"] == 27 and TG.queued() == TG.OUTBOX_MAX + 26
        assert len(TG.summary_items()) == TG.queued()
        # 清單：只送選的、刪掉選的
        TG._write_outbox([])
        for w in ("甲", "乙", "丙"):
            TG.deliver(f"<b>{w}</b>", cfg, offline_mode=True)
        its = TG.items()
        assert [x["title"] for x in its] == ["甲", "乙", "丙"]
        n0 = len(calls)
        assert TG.flush(cfg, opener=op, ids=[its[1]["id"]]) == 1 and [x["title"] for x in TG.items()] == ["甲", "丙"]
        assert "乙" in calls[n0][1]["text"]
        assert TG.remove([its[0]["id"]]) == 1 and [x["title"] for x in TG.items()] == ["丙"]
        TG._write_outbox([])
        bad_tok = fake({"sendMessage": err401})
        try:
            TG.deliver("x", cfg, opener=bad_tok)
            raise AssertionError("token 錯不該排隊")
        except TG.TelegramError:
            assert TG.queued() == 0
        TG.clear()
        assert TG.load() == {}
        return "離線排隊與補傳、token 遮掉、" + ("Windows 加密存檔" if os.name == "nt" else "存檔（權限 600）") + "、找帳號、傳訊息、開關、錯誤說明都正常"
    finally:
        if keep is None:
            os.environ.pop(TG.ENV, None)
        else:
            os.environ[TG.ENV] = keep
        shutil.rmtree(tmp, ignore_errors=True)


def check_runfilter():
    """搜尋框的條件：BG=20、BG=-20..20、TG=..0、T=1..2、單位 mV / mK；不是條件的詞照舊當文字。"""
    from .core.runfilter import value_condition as vc
    names = ["IV_I+_17, V+_16, BG_26=20V, TG_10=-15V, By, T_50mk", "IV, BG_26=-20V, T_1.6K", "IV, TG=500mV", "IV_T_1.6K"]
    temps = [0.05, 1.6, None, 1.6]

    def hits(tok):
        c = vc(tok)
        return None if c is None else [i for i, (n, t) in enumerate(zip(names, temps)) if c.match(n, t)]
    assert hits("BG=20") == [0] and hits("bg=20V") == [0], hits("BG=20")
    assert hits("BG=-20..20") == [0, 1] and hits("BG=20..-20") == [0, 1] and hits("BG=−20~0") == [1]
    assert hits("TG=0.5") == [2] and hits("TG=500mV") == [2] and hits("TG=..0") == [0] and hits("BG=5..") == [0]
    assert hits("T=1..2") == [1, 3] and hits("T=40..60mK") == [0], (hits("T=1..2"), hits("T=40..60mK"))
    for tok in ("BG=", "I+_1", "T_1.6K", "BG=abc", "104-116"):
        assert vc(tok) is None, tok
    # 打錯時說原因；不是條件的詞不吵
    from .core.runfilter import token_problem as tp, voltage_text, voltage_settings
    assert "2O 不是數字" in tp("BG=2O") and "0 打成字母 O" in tp("BG=2O"), tp("BG=2O")
    assert "X 不是認得的單位" in tp("BG=20X") and "要填數字" in tp("BG=") and "a 不是數字" in tp("BG=a..b")
    assert "左邊" in tp("1BG=3")
    for tok in ("BG=20", "BG=-20..20", "T_1.6K", "I+_1", "104-116"):
        assert tp(tok) is None, tok
    # 清單的「閘極」欄：只取電壓（V / mV），不取 I=4e-8 這種
    assert voltage_text(names[0]) == "BG=20, TG=−15" and voltage_text("IV, I=4e-8, BG_26, TG_10") == ""
    assert voltage_settings("IV, TG=500mV") == [("TG", 0.5)]
    return "BG=20、BG=-20..20、TG=500mV、T=40..60mK 都對；打錯會說原因（BG=2O）；清單閘極欄只取電壓"


def check_cnp_shapes():
    """中性線彎曲（二次曲線、兩段直線）、R(D) 對稱找 D = 0、R vs Vg 多筆 → 中性線斜率。只用假資料。"""
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.backend_bases import MouseEvent
    from .core import gatecal as G
    from .core import measurement as M
    from .core.registry import defaults_for, load_analyses
    from .analysis2d import cnp_line as CL
    from .analysis2d import gate as GT
    rng = np.random.default_rng(7)
    old = dict(G.GATE_CAL)
    reg = {a.name: a for lst in load_analyses().values() for a in lst}
    try:
        G.apply({"appl_BG": dict(material="SiO₂", eps_r=3.9, d_nm=280, V0=0.0),
                 "appl_TG": dict(material="hBN", eps_r=3.5, d_nm=30, V0=0.0)})
        vb = np.linspace(-20, 20, 81)
        vt = np.linspace(-15, 15, 241)
        B2, T2 = np.meshgrid(vb, vt, indexing="ij")

        def mk(line, hfun=lambda x: 100 + 0 * x):
            return (40 + hfun(B2) / (1 + ((T2 - line(B2)) / 0.8) ** 2)) * 1e-6 + rng.normal(0, 3e-6, B2.shape)

        class It:
            def __init__(self, Z):
                self.m = M.Map2D(M.Axis("appl_BG", "V", B2), M.Axis("appl_TG", "V", T2), M.Axis("V", "V", Z), "generic")
                self.info = type("I", (), dict(exp_name="IV, I=4e-8, BG_26, TG_10"))()
                self.run_id, self.label, self.color, self.T = 1, "run 1", "C0", 0.04

            def map2d(self):
                return self.m
        xs = np.linspace(-18, 18, 9)
        # 二次曲線：直線擬合差很多、二次曲線要貼合；局部斜率 = 2c·V_b + b
        quad = (lambda x: 0.006 * x ** 2 - 0.23 * x - 0.45)
        f = CL.ridge_fit(B2, T2, mk(quad))
        m1, m2 = CL.fit_model(f, CL.MODELS[0]), CL.fit_model(f, CL.MODELS[1])
        e1, e2 = np.max(np.abs(m1["fn"](xs) - quad(xs))), np.max(np.abs(m2["fn"](xs) - quad(xs)))
        assert e2 < 0.05 and e1 > 0.5, (e1, e2)
        assert abs(float(m2["dfn"](10.0)) - (0.12 - 0.23)) < 0.01, m2["dfn"](10.0)
        assert abs(CL.model_roots(m2, (-20, 20)) - (-1.875)) < 0.1, CL.model_roots(m2, (-20, 20))   # 0.006x²−0.23x−0.45 = 0
        # 兩段直線：轉折點、兩邊斜率
        hinge = (lambda x: -0.3 * x + 0.15 * np.maximum(0, x - 4) - 0.5)
        f = CL.ridge_fit(B2, T2, mk(hinge))
        mh = CL.fit_model(f, CL.MODELS[2])
        assert abs(mh["xb"] - 4) < 1.0 and abs(mh["coef"][1] + 0.3) < 0.02 and abs(mh["coef"][2] - 0.15) < 0.03, mh["text"]
        cx, sl, se = CL.local_slopes(f["x"][mh["used"]], f["y"][mh["used"]])
        assert len(se) == len(sl) and np.all(se > 0) and np.median(se) < 0.05, se
        ct = CL.curvature_test(f, mh)
        assert ct["p"] < 1e-3, ct                                     # 真的有轉折：檢定要說是真的
        assert np.median(sl[cx < 0]) < -0.27 and np.median(sl[cx > 10]) > -0.18, sl
        # R(D) 對稱：高度以 V_b = 5 V 為中心（不在兩截距中點、比脊線最低的格點準）；平的 → 不可靠
        line = (lambda x: -0.23 * x - 0.45)
        for hf in ((lambda x: 60 + 60 * ((x - 5) / 12) ** 2), (lambda x: 150 - 60 * ((x - 5) / 12) ** 2)):
            f = CL.ridge_fit(B2, T2, mk(line, hf))
            sc = CL.symmetric_center(f["x"][f["used"]], f["h"][f["used"]])
            assert sc["ok"] and abs(sc["x0"] - 5) < 0.6, sc
        f = CL.ridge_fit(B2, T2, mk(line))
        assert not CL.symmetric_center(f["x"][f["used"]], f["h"][f["used"]])["ok"]
        ct0 = CL.curvature_test(f, CL.fit_model(f, CL.MODELS[1]))
        assert ct0["p"] > 0.01, ct0                                   # 直的脊線硬套二次曲線：檢定要說分不出來
        f = CL.ridge_fit(B2, T2, mk(line, lambda x: 60 + 3 * x))
        assert not CL.symmetric_center(f["x"][f["used"]], f["h"][f["used"]])["ok"], "單調的高度不該有對稱中心"
        # 整個功能：二次曲線 + 自動 D = 0（R(D) 對稱）+ 右邊多一張局部斜率；星號沿著曲線拖
        a = reg["雙閘極：電荷中性線的原點與斜率"]
        fig = Figure(figsize=(10, 6), layout="constrained")
        FigureCanvasAgg(fig)
        res = CL.cnp_line(fig, [It(mk(quad, lambda x: 60 + 60 * ((x - 5) / 12) ** 2))], dict(defaults_for(a), model=CL.MODELS[1]))
        fig.canvas.draw()
        assert len(fig.axes) >= 5 and any("局部斜率" in ax_.get_title() for ax_ in fig.axes), [x.get_title() for x in fig.axes]
        assert "R(D) 對稱" in res.text and "二次曲線" in res.text, res.text
        d0 = dict(res.cards)["D = 0"]
        assert abs(float(d0.strip("()V ").split(",")[0]) - 5) < 0.6, d0
        ax_m = fig.axes[0]
        star = next(ln for ln in ax_m.lines if ln.get_marker() == "*")
        x0_, y0_ = star.get_xdata()[0], star.get_ydata()[0]
        req = {}
        res.on_click.request_params = lambda d, msg="": req.update(d)
        px, py = ax_m.transData.transform((x0_, y0_))
        tx, ty = ax_m.transData.transform((x0_ - 10, y0_ + 2))
        for nm, (xx_, yy_) in (("button_press_event", (px, py)), ("motion_notify_event", (tx, ty)),
                               ("button_release_event", (tx, ty))):
            res.on_click(MouseEvent(nm, fig.canvas, xx_, yy_, button=1))
        xn = star.get_xdata()[0]
        assert abs(float(req["d0_vb"]) - (x0_ - 10)) < 0.3 and abs(star.get_ydata()[0] - quad(xn)) < 0.05, (req, xn)
        res2 = CL.cnp_line(Figure(), [It(mk(line))], dict(defaults_for(a), d0_method=CL.D0_METHODS[3]))
        assert "兩個截距的中點" in res2.text, res2.text
        # R vs Vg 多筆：每筆底部閘極固定在不同電壓 → 中性點對 V_b 的斜率 = 中性線斜率 → 頂部厚度
        a_true, b_true = -0.2134, -0.45
        d_true = G.EPS0 * 3.5 / (G.capacitance(G.get("appl_BG")) / -a_true) * 1e9

        class R1:
            def __init__(self, rid, vbv, named=True, x0=None):
                t = np.linspace(-8, 8, 161)
                cur = np.linspace(-1e-7, 1e-7, 41)
                T, I = np.meshgrid(t, cur, indexing="ij")
                hgt = 8e3 if x0 is None else 4e3 + 6e3 * ((vbv - x0) / 15) ** 2       # 峰值電阻隨 D 變（以 x0 對稱）
                R = 1e3 + hgt / (1 + ((T - (a_true * vbv + b_true)) / 0.5) ** 2)
                self.m = M.Map2D(M.Axis("appl_TG", "V", T), M.Axis("I", "A", I), M.Axis("V", "V", R * I), "current_bias")
                nm_ = "IV, I+_1, V+_2, V-_3, I-_4" + (f", BG={vbv:g}V" if named else "") + ", T_1.6K"
                self.info = type("I", (), dict(exp_name=nm_, condition="gate"))()
                self.run_id, self.label, self.color, self.T = rid, f"run {rid}", "C1", 1.6

            def map2d(self):
                return self.m
        ar = reg["R vs Vg（電阻）"]
        assert ar.multi and any(q.key == "other_v" for q in ar.per_item_params)
        items = [R1(10 + k, v_) for k, v_ in enumerate((-20, -10, 0, 10, 20))]
        assert GT._other_defaults(items, {})[10]["other_v"] == "-20"
        fig = Figure()
        res = GT.resistance_vs_gate(fig, items, defaults_for(ar))
        cards = dict(res.cards)
        assert abs(float(cards["斜率"]) - a_true) < 0.005 and abs(float(cards["V_t0"].split()[0]) - b_true) < 0.05, cards
        assert abs(float(cards["hBN 厚度"].split()[0]) - d_true) < 1.5, (cards, d_true)
        got = {}

        class App:
            def calibrate_gates(self, changes, dual=None, replot=True, msg="", src=""):
                got.update(changes)
                got["src"] = src
        res.actions[0][1](App())
        assert abs(got["appl_TG"]["d_nm"] - d_true) < 1.5 and "多筆中性點" in got["src"], got
        items2 = [R1(20 + k, v_, named=False) for k, v_ in enumerate((-15, 0, 15))]   # 名稱沒有 → 逐筆設定表填
        res = GT.resistance_vs_gate(Figure(), items2, defaults_for(ar))
        assert "斜率" not in dict(res.cards) and "逐筆設定表" in res.text, res.text
        p = dict(defaults_for(ar), other_v={20: "-15", 21: "0", 22: "15"})
        fig = Figure()
        res = GT.resistance_vs_gate(fig, items2, p)
        assert abs(float(dict(res.cards)["斜率"]) - a_true) < 0.01, res.cards
        legend = [t.get_text() for t in fig.axes[0].get_legend().get_texts()]
        assert legend[0] == "run 20：BG = -15 V", legend                       # 圖例用逐筆設定表填的值
        assert "另一閘極 appl_BG = -15 V（逐筆設定表）" in res.text, res.text
        assert "D = 0" not in dict(res.cards) and "≥ 6 筆" in res.text, res.text           # 只有 3 筆：還不判斷 D = 0
        # ≥ 6 筆：每筆的峰值電阻 R_CNP 沿著中性線以 V_b = 6 V 對稱 → D = 0 點，校正時一起填雙閘極中性點
        items7 = [R1(30 + k, v_, x0=6.0) for k, v_ in enumerate((-24, -16, -8, 0, 8, 16, 24))]
        fig = Figure()
        res = GT.resistance_vs_gate(fig, items7, defaults_for(ar))
        d0 = dict(res.cards).get("D = 0", "")
        assert d0 and abs(float(d0.strip("()V ").split(",")[0]) - 6) < 1.0, res.cards
        assert len(fig.axes) == 3 and "峰值電阻" in fig.axes[2].get_title(), [x.get_title() for x in fig.axes]
        got.clear()
        res.actions[0][1](type("A7", (), dict(calibrate_gates=lambda self, ch, dual=None, replot=True, msg="", src="":
                                                 got.update(ch, dual=dual)))())
        assert got["dual"] and abs(got["dual"][2] - 6) < 1.0 and "R_CNP 對稱" in got["dual"][4], got
        res = GT.resistance_vs_gate(Figure(), items[:1], defaults_for(ar))           # 一筆：跟以前一樣
        assert "中性點 V₀" in dict(res.cards) and len(res.actions) == 1, res.cards
        return (f"二次曲線誤差 {e2:.3f} V（直線 {e1:.2f} V）、轉折點 {mh['xb']:.2f} V（真值 4）、"
                f"R vs Vg 5 筆斜率 {float(cards['斜率']):.4f}（真值 {a_true}）")
    finally:
        G.apply(old)


def check_dynes_fulton():
    from matplotlib.figure import Figure
    from .analysis2d import dynes_fulton as DF

    class It:
        def __init__(self, m):
            self.m = m

        def map2d(self):
            return self.m
    p = {"df_thr": 0.05, "df_branch": DF.BRANCHES[2], "df_x0": "", "df_period": "", "df_W": "2",
         "df_method": DF.METHODS[0], "df_pad": "8", "df_map": True, "cmap": "magma"}
    # 均勻接面：J(x) 在接面內是平的、反算的 Ic(B) 要和量到的一樣、沒有警告
    res = DF.dynes_fulton(Figure(), [It(_fraunhofer_map(lambda x: np.ones_like(x)))], p)
    t = res.text
    assert "ΔB = 1 mT（自動）" in t, t.splitlines()[0]
    rms = float(t.split("RMS = ")[1].split("%")[0])
    assert rms < 4, f"均勻接面的反算差太多：{rms}%"
    assert "⚠ 警告" not in t, t
    # 電流集中在兩邊（像 SQUID）：手動 ΔB，邊緣的 J 要比中間大
    p2 = dict(p, df_period="1", df_map=False)
    fig = Figure()
    DF.dynes_fulton(fig, [It(_fraunhofer_map(lambda x: 1 + 3 * (np.abs(x) > 0.35)))], p2)
    x, j = fig.axes[1].lines[0].get_data()
    x, j = np.asarray(x), np.asarray(j)
    edge = np.max(j[np.abs(np.abs(x) - 0.85) < 0.1])
    mid = np.mean(j[np.abs(x) < 0.3])
    assert edge > 2.5 * mid, (edge, mid)
    # 不對稱：最小值不夠深 → 要出現警告；最小相位法也要能算
    res3 = DF.dynes_fulton(Figure(), [It(_fraunhofer_map(lambda x: 1 + 2 * (x > 0.2)))],
                           dict(p2, df_method=DF.METHODS[1]))
    assert "⚠ 警告" in res3.text and "最小值只降到" in res3.text, res3.text
    return f"均勻接面反算差 {rms:.1f}%；邊緣電流 / 中間 = {edge / mid:.1f}；不對稱有警告"


def check_pipeline():
    from .core import measurement as M, pipeline as PL
    I = np.linspace(-1e-5, 1e-5, 401)
    V = 50 * I + 2e-4 * np.tanh(I / 2e-6)
    c = M.Curve(M.Axis("appl_current", "A", I), M.Axis("meas_voltage", "V", V), "current_bias")
    st = [PL.new_step(k) for k in PL.PRESETS["平滑 → 背景相減 → 微分 → log"]]
    out = PL.apply_curve(c, st)
    assert out.y.unit == "" and "log" in out.y.sym, (out.y.unit, out.y.sym)
    d = PL.apply_curve(c, [PL.new_step("deriv")])
    assert d.y.unit == "Ω" and abs(np.nanmedian(d.y.values[:20]) - 50) < 1, (d.y.unit, np.nanmedian(d.y.values[:20]))
    bg = PL.apply_curve(c, [dict(PL.new_step("bg"), region="兩端各 20%")])
    assert np.nanmax(np.abs(bg.y.values)) < 3e-4, np.nanmax(np.abs(bg.y.values))          # 50 Ω 的直線被減掉
    off = [dict(PL.new_step("smooth"), on=False), PL.new_step("deriv")]
    assert PL.describe(PL.active_steps({"on": True, "steps": off})) == "微分"
    assert PL.active_steps({"on": True, "scope": "只有 2D", "steps": off}, "1D") == []
    # 減平均（plottr 的 Subtract average）：每條掃描減自己的平均 / 每欄減沿慢軸的平均；1D 整條減平均
    Bv, Iv = np.meshgrid(np.linspace(-1e-3, 1e-3, 21), np.linspace(-1e-6, 1e-6, 31), indexing="ij")
    Zv = 3e-3 * Bv / 1e-3 + 50 * Iv + 1e-5 * np.sin(Iv / 2e-7)          # 每條各自有偏移 + 共同的形狀
    mp = M.Map2D(M.Axis("y_field", "T", Bv), M.Axis("appl_current", "A", Iv), M.Axis("meas_voltage", "V", Zv),
                 "current_bias")
    rows = PL.apply_map(mp, [PL.new_step("submean")])
    assert np.allclose(np.nanmean(rows.z.values, axis=1), 0, atol=1e-12), np.nanmean(rows.z.values, axis=1)[:3]
    assert not M.plain(rows.z.sym).startswith("Δ") and M.plain(rows.z.sym) == M.plain(mp.z.sym) and rows.z.unit == "V", (rows.z.sym, rows.z.unit)
    dsub = PL.apply_map(mp, [PL.new_step("submean"), PL.new_step("deriv")])      # v2.152.0：每條減平均再微分 = dV/dI，名稱不能變成 dΔV/dI
    assert "Δ" not in M.plain(dsub.z.sym) and M.plain(dsub.z.sym) == M.plain(PL.apply_map(mp, [PL.new_step("deriv")]).z.sym), dsub.z.sym
    assert np.allclose(dsub.z.values, PL.apply_map(mp, [PL.new_step("deriv")]).z.values, equal_nan=True, atol=1e-9), "減每條的平均不改變 dV/dI"
    cols = PL.apply_map(mp, [dict(PL.new_step("submean"), how="每欄減平均（沿慢軸）")])
    assert not M.plain(cols.z.sym).startswith("Δ"), "v2.153.0：處理不改軸的名稱（寫在標題後面）"
    assert "Δ" not in M.plain(PL.apply_map(mp, [PL.new_step("bg")]).z.sym) and PL.short_tags([PL.new_step("bg"), PL.new_step("submean")]) == ["扣背景", "減平均"]
    assert np.allclose(np.nanmean(cols.z.values, axis=0), 0, atol=1e-12)
    assert np.allclose(cols.z.values[:, 5] - cols.z.values[:, 9], 0, atol=1e-9)   # 只剩隨慢軸變的部分
    med = PL.apply_map(mp, [dict(PL.new_step("submean"), how="每條掃描減自己的中位數")])
    assert np.allclose(np.nanmedian(med.z.values, axis=1), 0, atol=1e-12)
    mix = PL.apply_map(mp, [PL.new_step("deriv"), dict(PL.new_step("submean"), how="每欄減平均（沿慢軸）")])
    assert mix.z.unit == "Ω" and np.allclose(np.nanmean(mix.z.values, axis=0), 0, atol=1e-9), mix.z.unit
    c1 = PL.apply_curve(c, [PL.new_step("submean")])
    assert abs(np.nanmean(c1.y.values)) < 1e-15 and "submean" in PL.ORDER
    # lock-in 的 X、Y → 多兩個算出來的通道 R、θ（像 plottr 的 Mag / Phase）
    from .core import db as DBm
    Bg, Ig = np.meshgrid(np.linspace(-1e-3, 1e-3, 5), np.linspace(-1e-6, 1e-6, 7), indexing="ij")
    Xv, Yv = 3e-6 * np.cos(Bg * 1e3), 3e-6 * np.sin(Bg * 1e3)
    dsx = DBm.Dataset(9, None, {"y_field": Bg.ravel(), "appl_current": Ig.ravel(), "lockin_X": Xv.ravel(),
                               "lockin_Y": Yv.ravel()},
                      units={"y_field": "T", "appl_current": "A", "lockin_X": "V", "lockin_Y": "V"},
                      dependents=["lockin_X", "lockin_Y"], setpoints=["y_field", "appl_current"])
    DBm.add_polar(dsx)
    assert dsx.dependents == ["lockin_X", "lockin_Y", "lockin_R", "lockin_θ"], dsx.dependents
    assert np.allclose(dsx.data["lockin_R"], 3e-6) and dsx.units["lockin_θ"] == "deg"
    mth = dsx.map2d("lockin_θ")
    assert mth.z.values.shape == (5, 7) and np.allclose(mth.z.values[:, 0], np.degrees(np.linspace(-1, 1, 5)))
    assert M.symbol("lockin_θ", "deg") == "θ", M.symbol("lockin_θ", "deg")
    assert DBm.xy_pairs(["SR830_x", "SR830_y", "meas_voltage_K2"], {}) == [("SR830_x", "SR830_y", "SR830_R", "SR830_θ")]
    assert DBm.xy_pairs(["a_X", "b_Y", "x_field"], {}) == [] and DBm.xy_pairs(["X", "Y"], {}) == []
    assert DBm.xy_pairs(["p_X", "p_Y"], {"p_X": "V", "p_Y": "A"}) == []          # 單位不一樣不算一對
    return "單位、符號、開關、順序正確；減平均（每條 / 每欄 / 中位數）；lock-in X、Y → R、θ"


def check_holder():
    """樣品放在平行板：y ⊥ 樣品、x、z ∥；垂直板：z ⊥、x、y ∥（使用者 2026-12-16）。軸名稱、微分、批次都跟著。"""
    from .core import measurement as M
    from .batch.jobs import field as BF
    from matplotlib.figure import Figure
    keep = M.FIELD_HOLDER
    try:
        want = {"平行板": ("B∥x", "B⊥", "B∥z"), "垂直板": ("B∥x", "B∥y", "B⊥"), "不分方向": ("Bx", "By", "Bz")}
        for h, syms in want.items():
            M.FIELD_HOLDER = h
            got = tuple(M.symbol(n, "T") for n in ("x_field", "y_field", "z_field"))
            assert got == syms, (h, got)
            assert M.symbol("magnet_z_field", "T") == syms[2]
        M.FIELD_HOLDER = "垂直板"
        ax = M.Axis("y_field", "T", np.linspace(-1e-3, 1e-3, 5))
        assert ax.scaled()[1].startswith("B∥y ("), ax.scaled()
        assert M.deriv_symbol("V", "B∥y") == "$dV/dB_{\\parallel y}$" and M.math_sym("B⊥") == "B_{\\perp}"
        assert M.plain("$dV/dB_{\\parallel y}$") == "dV/dB∥y" and M.tex_safe("B∥z (μT) $x$") == "B$_{\\parallel z}$ (μT) $x$"
        assert M.field_role("z_field") == "perp" and M.field_role("x_field") == "inplane" and M.field_role("I") is None
        M.FIELD_HOLDER = "平行板"
        assert M.field_role("y_field") == "perp" and M.field_axis("appl_current") is None

        class _DS:
            def field_name(self):
                return "z_field"

        class _Ctx:
            db = type("D", (), dict(path="/nonexistent/x.db"))()
        assert BF._field_label(_DS(), {}, _Ctx()) == "$B_{\\parallel z}$"                # 沒設：平行板
        assert BF._field_label(_DS(), {"holder": "垂直板"}, _Ctx()) == "$B_{\\perp}$"
        assert BF._field_label(_DS(), {"field_label": "B"}, _Ctx()) == "B"
        fig = Figure()
        fig.add_subplot(111).set_xlabel("$" + M.math_sym("B∥z") + "$ (mT)")
        fig.canvas.draw()                                       # mathtext 看得懂 \parallel
        # 中途換 holder：畫某一筆時暫時用那一段的（只影響這個執行緒）
        with M.holder_as("垂直板"):
            assert M.symbol("z_field", "T") == "B⊥" and M.current_holder() == "垂直板"
            with M.holder_as(None):                             # None = 不改
                assert M.current_holder() == "垂直板"
        assert M.symbol("z_field", "T") == "B∥z" and M.current_holder() == "平行板"
        import threading as _th
        seen = []
        with M.holder_as("垂直板"):
            t_ = _th.Thread(target=lambda: seen.append(M.symbol("z_field", "T")))
            t_.start()
            t_.join()
        assert seen == ["B∥z"], seen                            # 別的執行緒不受影響
        # 描述寫的方向和實際磁鐵不一樣（使用者的 run 58：寫 By，掃的是 z）
        assert M.desc_dirs("IV_I+_21, BG_30_-20V, T_30mk, By") == {"y"} and M.desc_dirs("Bypass, B_z scan") == {"z"}
        assert M.dir_mismatch("T_30mk, By", "z") == "實驗描述寫 By，但這筆掃的是 z 方向的磁鐵（B∥z）"
        assert M.dir_mismatch("T_30mk, Bz", "z") == "" and M.dir_mismatch("T_30mk", "z") == ""
        # 批次檔名帶方向
        assert BF._dir_tag(_DS(), {}, _Ctx()) == "_Bpar_z" and BF._dir_tag(_DS(), {"holder": "垂直板"}, _Ctx()) == "_Bperp"
        assert BF._dir_tag(_DS(), {"holder": "不分方向"}, _Ctx()) == "_Bz" and BF._dir_tag(_DS(), {"dir_in_name": False}, _Ctx()) == ""
        # 磁場方向並排：B⊥ 放最左邊、同一個色階（只留一條色條）
        from .core.registry import defaults_for, load_analyses
        load_analyses(plugins=False)
        from .analysis2d import field_dirs as FD
        from .core import registry as RGh

        class _It:
            def __init__(self, fname, rid, exp, scale):
                Bv, Iv = np.meshgrid(np.linspace(-1e-3, 1e-3, 21), np.linspace(-1e-6, 1e-6, 31), indexing="ij")
                V = scale * np.where(np.abs(Iv) > 4e-7 * (1 - np.abs(Bv) / 2e-3), Iv * 1e3, 0)
                self.m = M.Map2D(M.Axis(fname, "T", Bv), M.Axis("appl_current", "A", Iv),
                                 M.Axis("meas_voltage_K2", "V", V), "current_bias")
                self.info = type("Info", (), dict(run_id=rid, exp_name=exp, T_K=0.03))()

            def map2d(self, *a, **k):
                return self.m
        a_fd = next(x for lst in RGh.ANALYSES.values() for x in lst if x.func is FD.field_dirs)
        fig = Figure()
        res = FD.field_dirs(fig, [_It("z_field", 58, "T_30mk, By", 1.0), _It("y_field", 50, "T_30mk, By", 2.0),
                                  _It("x_field", 60, "T_30mk", 1.0)], dict(defaults_for(a_fd)))
        maps_ = [x for x in fig.axes if x.get_title() and not getattr(x, "_lta_dirs_right", False)]
        tops = [M.plain(x.get_title()).split("\n")[0] for x in maps_]
        assert tops == ["B⊥（垂直樣品）", "B∥x（平行樣品）", "B∥z（平行樣品）"], tops
        clims = {tuple(np.round(x.images[0].get_clim() if x.images else x.collections[0].get_clim(), 9))
                 for x in maps_}
        assert len(clims) == 1, clims                                   # 同一個色階
        assert sum(1 for x in fig.axes if not x.get_title()) == 1, len(fig.axes)   # 只有一條色條
        assert "⚠ 實驗描述寫 By，但這筆掃的是 z 方向的磁鐵" in res.text, res.text
    finally:
        M.FIELD_HOLDER = keep
    return "平行板 / 垂直板 / 不分方向的軸名稱、微分符號、批次都對；分段、描述提醒、檔名帶方向、方向並排"


def check_field_dirs(db_path):
    """「磁場方向並排」右邊的切線（點色圖換電流）、Ic(B) 疊圖、(B − B₀)/B_c 和同一個範圍；臨界場；批次 field_dirs 存成一個檔。"""
    from .core import measurement as M
    from .core.registry import defaults_for, load_analyses
    from .analysis2d import field_dirs as FD
    from .batch.context import Context
    from .batch.jobs import field as BF
    from .core.db import QDB
    from matplotlib.figure import Figure
    load_analyses(plugins=False)
    # 臨界場：零偏壓電阻從超導升到超導和正常態中間的地方（B₀ = 兩邊的中間）
    Bg, Ig = np.meshgrid(np.linspace(-2e-3, 2e-3, 201), np.linspace(-1e-6, 1e-6, 81), indexing="ij")
    Rg = np.where(np.abs(Bg - 0.2e-3) < 1e-3, 1.0, 1000.0)              # |B − 0.2 mT| < 1 mT 超導
    Bc, B0, found = FD.critical_field(Bg[:, 0], Ig, Rg * Ig)
    assert found and abs(B0 - 0.2e-3) < 3e-5 and abs(Bc - 1e-3) < 3e-5, (Bc, B0)
    assert FD.critical_field(Bg[:, 0], Ig, 1.0 * Ig)[2] is False              # 一直超導：用掃描範圍

    class _It:
        def __init__(self, fname, rid, bc, unit_scale=1.0):
            Bv, Iv = np.meshgrid(np.linspace(-2e-3, 2e-3, 41) * unit_scale, np.linspace(-1e-6, 1e-6, 41), indexing="ij")
            icb = 8e-7 * np.clip(1 - np.abs(Bv) / (bc * unit_scale), 0, None)
            V = np.where(np.abs(Iv) > icb, 1e3 * (Iv - np.sign(Iv) * icb) + 2e-3 * np.sign(Iv) * (icb > 0), 0.0)
            self.m = M.Map2D(M.Axis(fname, "T", Bv), M.Axis("appl_current", "A", Iv),
                             M.Axis("meas_voltage_K2", "V", V), "current_bias")
            self.info = type("Info", (), dict(run_id=rid, exp_name="T_30mk", T_K=0.03))()

        def map2d(self, *a, **k):
            return self.m
    from .core import registry as RGd
    a_fd = next(x for lst in RGd.ANALYSES.values() for x in lst if x.func is FD.field_dirs)
    keep = M.FIELD_HOLDER
    try:
        M.FIELD_HOLDER = "平行板"
        its = [_It("y_field", 50, 0.6e-3), _It("z_field", 58, 1.6e-3), _It("x_field", 60, 1.2e-3, 0.5)]
        fig = Figure()
        res = FD.field_dirs(fig, its, dict(defaults_for(a_fd)))
        axr = next(x for x in fig.axes if getattr(x, "_lta_dirs_right", False))
        assert res.on_click is not None and len(axr.lines) == 3, len(axr.lines)
        before = [np.asarray(ln.get_ydata()).copy() for ln in axr.lines]
        p_mid = res.on_click.position()                                     # 預設：最大電流的一半（色圖的電流單位）
        res.on_click.draw_cut(0.2 * p_mid)                                  # 點色圖：換到別的電流
        assert any(not np.allclose(b, np.asarray(ln.get_ydata()), equal_nan=True) for b, ln in zip(before, axr.lines))
        assert f"I = {0.2 * p_mid:.4g}" in axr.get_title(), axr.get_title()
        p0 = res.on_click.position()
        res.on_click.step(+1)                                               # ▶ 下一格：第一筆的下一個電流
        p1 = res.on_click.position()
        assert p1 > p0 and res.on_click.label().startswith("I = "), (p0, p1)
        res.on_click.step(-1)
        assert abs(res.on_click.position() - p0) <= (p1 - p0) + 1e-12, (p0, p1, res.on_click.position())
        _msgs = []
        _fake_app = type("A", (), dict(canvas=type("C", (), dict(draw_idle=lambda self: None))(),
                                       status=lambda self, m, k="": _msgs.append(m),
                                       copy_text=lambda self, t, m="": _msgs.append(t)))()
        dict(res.actions)["▶ 下一格"](_fake_app)                            # 圖上方的 ▶：往下一格、狀態列說移到哪
        assert res.on_click.position() > p0 and _msgs[-1].startswith("切線移到 I = "), _msgs
        dict(res.actions)["◀ 上一格"](_fake_app)
        next(f_ for t_, f_ in res.actions if t_.startswith("📋"))(_fake_app)
        assert _msgs[-1].startswith("run\t磁鐵\t方向") and _msgs[-1].count("\n") == 3, _msgs[-1]
        acts = [t for t, _f in res.actions]
        assert acts[:2] == ["◀ 上一格", "▶ 下一格"] and any(t.startswith("📋 複製 B_c") for t in acts), acts
        head, rows = res.export["方向的臨界場"]
        assert head[:3] == ["run", "磁鐵", "方向"] and [r_[0] for r_ in rows] == [50, 60, 58], rows
        assert sum(1 for n_, _v in res.file_cards if n_.startswith("B₀ ")) == 3, res.file_cards
        # 換參數重畫：點過的位置還在（同一個「切線位置」）；打了新的數字 → 用打的
        res.on_click.draw_cut(0.7)
        res2 = FD.field_dirs(Figure(), its, dict(defaults_for(a_fd), smooth=1))
        assert abs(res2.on_click.position() - 0.7) < 1e-9, res2.on_click.position()
        res3 = FD.field_dirs(Figure(), its, dict(defaults_for(a_fd), cut_at="0.3"))
        assert abs(res3.on_click.position() - 0.3) < 1e-9, res3.on_click.position()
        # 同一個磁場的切線：每個方向的 V–I（dV/dI–I）疊在一起，色圖上是直的虛線
        fig = Figure()
        resB = FD.field_dirs(fig, its, dict(defaults_for(a_fd), right=FD.CUT_B, show=FD.SHOWS[1], cut_at="0"))
        axr = next(x for x in fig.axes if getattr(x, "_lta_dirs_right", False))
        assert len(axr.lines) == 3 and axr.get_xlabel().startswith("I"), axr.get_xlabel()
        _mx = [float(np.nanmax(np.abs(np.asarray(ln.get_xdata(), float)))) for ln in axr.lines]
        assert max(_mx) <= 1.1 * min(_mx), _mx                              # 電流都換成第一筆的單位
        resB.on_click.step(+1)
        assert resB.on_click.position() > 0 and "同一個磁場" in axr.get_title(), axr.get_title()
        maps = [x for x in fig.axes if x.get_title() and x is not axr]
        assert [M.plain(x.get_title()).split("\n")[0] for x in maps] == ["B⊥（垂直樣品）", "B∥x（平行樣品）", "B∥z（平行樣品）"]
        # v2.133.0：「藏色圖時線也藏」：藏一張色圖 → 右邊那個方向的線、圖例一起藏；預設不勾 = 線留著
        from .gui import panels as PNd
        for on in (False, True):
            for right in (FD.CUT_I, FD.RIGHTS[1]):
                fig = Figure()
                FD.field_dirs(fig, its, dict(defaults_for(a_fd), right=right, hide_line=on))
                axr = next(x for x in fig.axes if getattr(x, "_lta_dirs_right", False))
                assert PNd.hide(fig, [0]) == 1
                shown = [ln.get_visible() for ln in axr.lines if len(ln.get_xdata()) > 2]
                assert shown == [not on, True, True] and len(axr.get_legend().get_texts()) == (2 if on else 3), (on, right, shown)
                PNd.undo_extras(fig)
                assert all(ln.get_visible() for ln in axr.lines) and len(axr.get_legend().get_texts()) == 3
        # 每張同一個範圍
        fig = Figure()
        FD.field_dirs(fig, its, dict(defaults_for(a_fd), axis=FD.AXES[1], right=FD.RIGHTS[2]))
        lims = {tuple(np.round(x.get_xlim(), 6)) for x in fig.axes if x.get_title()}
        assert len(lims) == 1, lims
        # (B − B₀)/B_c：各方向除以自己的臨界場 → 範圍大約 ±(掃描範圍 / B_c) 都不一樣，但臨界場的位置都在 ±1 附近
        fig = Figure()
        res = FD.field_dirs(fig, its, dict(defaults_for(a_fd), axis=FD.AXES[2], right=FD.RIGHTS[1]))
        axr = next(x for x in fig.axes if getattr(x, "_lta_dirs_right", False))
        assert "B_c" in axr.get_xlabel() and len(axr.lines) == 3 and "B_c ≈" in res.text, res.text
        for ln in axr.lines:                                   # 掃描範圍超過 B_c：橫軸超過 ±1；正常態那幾列沒有 Ic
            x, y = np.asarray(ln.get_xdata(), float), np.asarray(ln.get_ydata(), float)
            assert 1.0 < np.nanmax(np.abs(x)) < 10 and np.isnan(y).any() and np.isfinite(y).any(), \
                (ln.get_label(), np.nanmax(np.abs(x)))
    finally:
        M.FIELD_HOLDER = keep
    # 批次：每個方向各一張的總表（合成資料都是 y_field）
    out = TMP.mkdtemp("lta_fielddirs_")
    try:
        ctx = Context(QDB(db_path), out, {"fig_format": "png", "dpi": 30}, logger=lambda *a: None)
        BF.field_dirs(ctx, {"name": "方向總表"})
        assert any(os.path.basename(f).startswith("field_dirs_Ic_summary") for f in ctx.files), ctx.files
        BF.field_dirs(ctx, {"name": "方向總表", "normalize": True})
        assert any("field_dirs_Ic_summary_norm" in f for f in ctx.files), ctx.files
        assert any("field_dirs_Bc_bar" in f for f in ctx.files) and any(f.endswith("field_dirs_Bc.csv") for f in ctx.files), ctx.files
        ids = [i.run_id for i in ctx.db.runs() if i.is_2d and any(M.field_axis(n) for n in i.setpoints)]
        temps = {str(r_): (0.03 if k % 2 == 0 else 1.6) for k, r_ in enumerate(ids)}      # 兩個溫度：各一張子圖
        n0 = len(ctx.files)
        BF.field_dirs(ctx, {"name": "方向總表", "temperatures": temps})
        assert len(ctx.files) > n0, ctx.files
        with open(next(f for f in ctx.files if f.endswith("field_dirs_Bc.csv")), encoding="utf-8-sig") as fh:
            body = fh.read()
        assert body.startswith("run_id,T_K,magnet,direction,B0_mT,Bc_mT,found") and "1.6" in body, body[:300]
    finally:
        TMP.remove(out)
    return "切線（點色圖、◀ ▶、打數字、重畫後還在；同一個電流 / 同一個磁場）、Ic(B) 疊圖、(B − B₀)/B_c、同一個範圍、" \
           "B_c 表（CSV、結果檔）；批次總表（照溫度分開）、B_c 長條圖"


CHECK_REGIONS = ("header", "left", "list", "params", "plotbar", "icons", "general", "figtitle", "cards", "status", "text")


def _wtext(w):
    try:
        t = w.cget("text")
    except Exception:
        t = None
    if t is None:
        t = (getattr(w, "kw", None) or {}).get("text")
    return str(t or "")


def _check_regions(app, H):
    """ACTIONS 記的區域（主視窗上看得到按鈕的那幾區）和畫面上的位置一樣：找得到那個按鈕 / 字，至少一個在記的那一區。
    找不到的（例如只有某些資料才出現）不算錯；在別區找到就錯（按鈕搬家了要改 helptext.ACTIONS 的最後一欄）。"""
    allw = []

    def walk(w):
        allw.append(w)
        try:
            kids = w.winfo_children()
        except Exception:
            kids = []
        for c in kids:
            walk(c)
    walk(app.root)
    bad, ok, unseen, unseen_names = [], 0, 0, []
    menus = {}
    for code, build in (("tools", getattr(app, "_tools_menu_build", None)), ("listmenu", getattr(app, "_run_menu_build", None))):
        try:
            menus[code] = _menu_labels(build()) if build is not None else None
        except Exception:
            menus[code] = None
    for title, _d, _k, _c, where in H.ACTIONS:
        code, _det = H.split_where(where)
        tok = H.where_token(where).rstrip("…").strip()
        if code in menus and menus[code]:              # v2.67.0：選單也檢查（記的選單項目真的在那個選單裡）
            if any(lb.startswith(tok) for lb in menus[code]):
                ok += 1
            else:
                bad.append(f"「{title}」記在 {code} 選單的「{tok}」，選單裡沒有（{menus[code][:4]}…）")
            continue
        if code not in CHECK_REGIONS:
            continue
        if not tok:
            continue
        hits = [w for w in allw if _wtext(w).strip().startswith(tok)]
        if not hits:
            unseen += 1
            unseen_names.append(f"{title}（{code}：{tok}）")
            continue
        regs = {H.region_of(w) for w in hits}
        if code in regs:
            ok += 1
        else:
            bad.append(f"「{title}」記在 {code}，畫面上「{tok}」在 {sorted(regs)}")
    assert not bad, "按鈕的區域和畫面上不一樣（改 lta/helptext.py 的 ACTIONS 最後一欄）：\n" + "\n".join(bad)
    assert ok >= 10, (ok, unseen)
    if unseen_names:                                   # 記了位置但這次畫面上找不到（只有某些資料才出現的）：列出來一個一個確認
        print("    （記了位置、這次畫面上沒看到的 %d 個：%s）" % (len(unseen_names), "；".join(unseen_names)))
    app._regions_unseen = unseen_names
    return ok, unseen


def _menu_labels(m):
    """選單裡每一項的字（真的 Tk 選單、測試用的假選單都可以）。"""
    cmds = getattr(m, "cmds", None)
    if isinstance(cmds, list):
        return [str(lb) for lb, _c in cmds]
    out = []
    try:
        end = m.index("end")
    except Exception:
        return out
    if end is None:
        return out
    for i in range(int(end) + 1):
        try:
            if m.type(i) in ("command", "cascade", "checkbutton", "radiobutton"):
                out.append(str(m.entrycget(i, "label")))
        except Exception:
            pass
    try:
        m.destroy()
    except Exception:
        pass
    return out


def check_where():
    """v2.67.0：每個 ACTIONS 都有區域（REGIONS 裡的代碼）、參數的區域照 P.section、功能盤點表是最新的。"""
    import importlib.util
    from . import helptext as H
    from .core.registry import ANALYSES, load_analyses
    load_analyses(plugins=False)
    codes = [c for c, _n in H.REGIONS]
    assert len(codes) == len(set(codes)) and H.PARAM_REGION in codes
    for a in H.ACTIONS:
        assert len(a) == 5, a[0]
        code, detail = H.split_where(a[4])
        assert code in H.REGION_NAMES and detail, (a[0], a[4])
        assert H.where_text(a[4]).endswith(detail)
    assert H.split_where("icons: 🎚 色階") == ("icons", "🎚 色階") and H.split_where("keys") == ("keys", "")
    assert H.where_token("plotbar: ⬇ 存圖（或 Ctrl+S）") == "⬇ 存圖"
    assert H.where_token("left: 「◂ 縮成圖示」") == "◂ 縮成圖示" and H.where_token("icons: 🧪 資料處理 → x") == "🧪 資料處理"

    class _W:
        def __init__(self, master=None, region=None):
            self.master = master
            if region:
                self._lta_region = region
    assert H.region_of(_W(_W(_W(None, "icons")))) == "icons" and H.region_of(_W()) == ""
    a_sw = next(a for a in ANALYSES["2D"] if a.name.startswith("切換電流 Ic vs B"))
    q = next(q for q in a_sw.params if q.section)
    assert H.param_where(a_sw, q) == f"左欄選「{a_sw.name}」→ 中間下半：參數 ›「{q.section}」那一區"
    assert H.param_where(None, type("Q", (), {"section": ""})()) == "中間下半：參數"
    # 找功能（yeep-core findhelp + 這裡的同義字）：口語、打錯一個字、找不到時最接近的
    from .core import findhelp as FH
    items = [(a.name, a.group, a.help or "") for v in ANALYSES.values() for a in v] + \
        [(t, H.where_text(w), d) for t, d, _k, _c, w in H.ACTIONS]
    top = [e[0] for e in FH.search(items, "臨界電流", synonyms=H.SYNONYMS)[:4]]
    assert any(t.startswith("切換電流 Ic vs B") for t in top), top
    _dz = FH.search(items, "直方團", synonyms=H.SYNONYMS)[:4]          # v2.77.0 起也有「直方圖」功能：前幾個裡有色階就好
    assert any(e[0].startswith("🎚 色階") for e in _dz) and any("直方圖" in e[0] for e in _dz), _dz
    assert FH.search(items, "colorbar", synonyms=H.SYNONYMS)[0][0].startswith("🎚 色階")
    assert FH.search(items, "zzqq 不存在", synonyms=H.SYNONYMS) == []
    assert any(e[0].startswith("🎚 色階") for e in FH.nearest(items, "色階 zzqq", synonyms=H.SYNONYMS))
    # 合起來的卡片（v2.68.0）：成員都存在、在清單上排在一起、同一組；merge_of 對得上
    from .core import flow as FLw
    for title, _icon, members in FLw.MERGES:
        names = [n for n, _l in members]
        for cat, lst in ANALYSES.items():
            idx = [k for k, a in enumerate(lst) if a.name in names]
            if idx:
                assert len(idx) == len(names) and idx == list(range(idx[0], idx[0] + len(idx))), (title, idx)
                assert len({lst[k].group for k in idx}) == 1, title
        assert all(FLw.merge_of(n) == (title, lab) for n, lab in members)
    assert FLw.merge_of("沒有這個") is None
    codes_a = [a[3] for a in H.ACTIONS]
    for c in ("whatis", "run_menu", "set_theme", "set_update", "map"):
        assert c in codes_a, c
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    spec = importlib.util.spec_from_file_location("lta_inventory", os.path.join(root, "tools", "inventory.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    text = mod.render()
    assert "## 中間下半：參數" in text and "| 參數區的哪一區 | 參數 | 說明 |" in text
    assert mod.main(["--check"]) == 0, "docs/功能盤點.md 過期了：跑 python tools/inventory.py"
    return f"{len(H.ACTIONS)} 個按鈕 / 選單都有區域（{len(codes)} 區）；參數照小標題；盤點表是最新的"


def check_howto_related():
    """「❔ 怎麼做」照目前的功能推薦（使用者 2026-12-16：畫 Ic vs B 時，說明中心先列跟 B₀、門檻有關的那幾則）；
    每一則提到的功能、參數、參數區都真的存在（介面改了說明沒跟著改 → 測試失敗）。"""
    from . import helptext as H
    from .core import registry as RG
    RG.load_analyses(plugins=False)
    alls = [a for lst in RG.ANALYSES.values() for a in lst]
    by = {a.name: a for a in alls}
    keys = {q.key for a in alls for q in a.params}
    secs = {q.section for a in alls for q in a.params if q.section}
    for n, h in H.HOWTO.items():
        assert not h.get("feature") or h["feature"] in by, (n, h.get("feature"))
        assert set(h.get("params", [])) <= keys, (n, set(h.get("params", [])) - keys)
        assert set(h.get("sections", [])) <= secs, (n, set(h.get("sections", [])) - secs)
        assert H.related_howtos(by[h["feature"]]) if h.get("feature") else True, n
    ic = H.related_howtos(by["切換電流 Ic vs B（磁場）"])
    assert set(ic[:3]) >= {"找切換電流 Ic：門檻、斜率法", "手動調整磁場中心 B₀"}, ic
    assert "超導段有電阻：扣掉背景 V = R·I" in ic and "Fraunhofer 擬合（ΔB、有效面積）" in ic, ic
    cm = H.related_howtos(by["色圖（微分 dZ/dF）+ 點擊切線"])
    assert set(cm[:4]) >= {"手動調整磁場中心 B₀", "切線：點色圖、打數值、一格一格移", "調色階（顏色的範圍）"}, cm
    fd = H.related_howtos(by["磁場方向並排（B⊥、B∥ 同一個色階）"])
    assert fd[0] == "比較 B⊥ 和 B∥：磁場方向並排", fd
    assert H.related_howtos(None) == [] and H.related_howtos(by["切換電流 Ic vs B（磁場）"], 2) == ic[:2]
    assert set(H.SECTION_HELP) >= {"對準磁場中心 B₀", "切換電流怎麼找", "扣背景（超導段有電阻）", "Fraunhofer 擬合"}, H.SECTION_HELP
    return f"{len(H.HOWTO)} 則；Ic vs B 先列：{'、'.join(ic[:3])}"


def check_eta():
    """量測中的那一筆：已量多久、還要多久、幾點量完（shapes、自己填、前一筆同樣的量測；最近的速度）。"""
    from .core import eta as E
    assert E.shape_points('{"shapes": {"meas_voltage_K2": [201, 161]}}') == 32361
    assert E.shape_points('{"interdependencies": {}}') is None and E.shape_points("壞掉") is None
    assert [E.fmt_dur(x) for x in (5, 125, 3900, 200000)] == ["5 s", "2 m", "1 h 05 m", "2 d 7 h"]
    now = 1_800_000_000.0
    e = E.estimate(600, now - 3600, 1000, [(now - 300, 500), (now, 600)], now, "測試")
    assert abs(e["frac"] - 0.6) < 1e-9 and abs(e["remaining"] - 1200) < 1e-6 and e["rate_how"].startswith("最近"), e
    assert "60 %" in e["text"] and "已量 1 h 00 m" in e["text"] and "還要約 20 m" in e["text"], e["text"]
    e2 = E.estimate(600, now - 600, None, [], now)                   # 不知道總點數：只有已量多久、速度
    assert e2["remaining"] is None and abs(e2["rate"] - 1.0) < 1e-9 and "總點數不知道" in e2["text"], e2
    e3 = E.estimate(600, now - 600, 1000, [(now - 30, 600), (now, 600)], now)   # 最近沒變（停下來等）：用平均速度
    assert e3["rate_how"].startswith("從開始") and abs(e3["remaining"] - 400) < 1e-6, e3
    R = type("R", (), {})

    def mk(rid, kind, sp, n, dur):
        r = R()
        r.run_id, r.kind, r.setpoints, r.n_points, r.duration_s = rid, kind, sp, n, dur
        return r
    runs = [mk(1, "IV vs By", ["y_field", "I"], 900, 10.0), mk(2, "IV vs By", ["y_field", "I"], 1200, 12.0),
            mk(3, "IV", ["I"], 50, 1.0), mk(4, "IV vs By", ["y_field", "I"], 300, float("nan"))]
    assert E.similar_total(runs, runs[3]) == (1200, "照 run 2（同樣的量測）")
    assert E.similar_total(runs, mk(5, "VI", ["V"], 3, float("nan"))) == (None, "")
    assert abs(E.parse_start("2026-12-16 15:04:05") - E.parse_start("2026-12-16 15:04:00") - 5) < 1e-9
    return "shapes、自己填、前一筆同樣的量測；最近的速度 / 平均速度；幾 %、還要約…、幾點量完"


def check_batch4():
    """v2.68.0 第四批（使用者 2026-12-17）：背景相減、線性化變成資料處理的步驟（和原本的功能算出一樣的東西）、
    結果檔記組合、參數的「怎麼做」。"""
    import numpy as np
    from .core import pipeline as PL, results as RS, common as CM
    from .core.registry import load_analyses, ANALYSES
    from .analysis1d import background as BG
    from . import helptext as H
    load_analyses(plugins=False)
    names = {a.name for a in ANALYSES["1D"]}
    assert set(PL.DETAIL.values()) <= names, PL.DETAIL
    assert "linearize" in PL.ORDER and "linearize" in PL.STEPS and any(v == ["linearize", "deriv"] for v in PL.PRESETS.values())
    I = np.linspace(-1500e-6, 1500e-6, 601)
    rng = np.random.default_rng(3)
    V = np.where(np.abs(I) < 900e-6, 0.0, (I - np.sign(I) * 900e-6) * 50) + rng.normal(0, 2e-4, I.size)
    st = [dict(PL.new_step("linearize"), edges="-1000, 1000", width="400"), PL.new_step("deriv")]
    x, y = PL.run_1d(I, V, st)
    Vc, _f = CM.linearize_edges(I / 1e-6, V / 1e-3, -1000, 1000, 400)
    _x2, d2 = CM.derivative(I, Vc * 1e-3)
    out = np.abs(I) > 1010e-6
    ref = np.interp(I[out], _x2, d2)                                                  # 和原本的「線性化」功能算的一樣
    assert np.nanmax(np.abs(y[out] - ref)) < 1e-6 and np.ptp(y[out & (I > 0)]) < 1e-6, np.nanmax(np.abs(y[out] - ref))
    assert abs(np.median(y[out]) - 50) < 1, np.median(y[out])
    assert np.allclose(PL.run_1d(I, V, [dict(st[0], edges="亂打")])[1], V)          # edges 看不懂 → 原樣
    # 背景相減：10 次多項式和原本的「背景相減」功能一樣；寬平滑；只用一段擬合
    G = 1e-3 * np.cos(I / 2e-4) + 0.3 * (I / 1e-3) ** 3
    b10 = dict(PL.new_step("bg"), order="10")
    r_pipe = PL.run_1d(I, G, [b10])[1]
    r_feat = G - BG.background_of(I, G, BG.METHODS[0], 10, 0)
    assert np.allclose(r_pipe, r_feat, atol=1e-9), np.nanmax(np.abs(r_pipe - r_feat))
    rs = PL.run_1d(I, G, [dict(b10, method=PL.BG_METHODS[1], window="0")])[1]
    assert np.isfinite(rs).all() and np.nanstd(rs) < np.nanstd(G)
    rr = PL.run_1d(I, G, [dict(PL.new_step("bg"), order="1", lo="-500", hi="500")], x_scale=1e-6)[1]
    mid = np.abs(I) <= 500e-6
    lin = np.polyfit(I[mid], G[mid], 1)
    assert np.allclose(rr, G - np.polyval(lin, I), atol=1e-9)
    assert PL.normalize({"on": True, "steps": [{"key": "linearize", "edges": "-5, 5"}]})["steps"][0]["width"] == "500"
    assert PL.parse_edges("950, -870") == (-870.0, 950.0)
    # 結果檔記組合（可有可無）
    d = RS.build("x", "1D", [(1, "g")], "", {}, preset={"name": "小訊號", "changed": ["thr"]})
    assert d["provenance"]["preset"] == {"name": "小訊號", "changed": ["thr"]}
    assert "preset" not in RS.build("x", "1D", [(1, "g")], "", {})["provenance"]
    assert "手動調整磁場中心 B₀" in H.howtos_for_param("x0") and H.howtos_for_param("沒有這個") == []
    codes = [a_[3] for a_ in H.ACTIONS]
    assert "step_bg" in codes and "step_linearize" in codes
    return "線性化、背景相減當資料處理的步驟（和原本的功能算的一樣）、結果檔記組合、參數的怎麼做"


def check_organize():
    """功能整理（v2.67.0，使用者 2026-12-16「整理一下 都做」）：
    分組照「我想知道什麼」、同一組排在一起；「切換電流怎麼找」所有找 Ic 的頁共用（Ic vs B 也能描邊）；
    舊的參數名字（J(x) 的 df_thr）讀得到；下一步；功能清單的短名稱。"""
    from .core import measurement as M, flow as FL
    from .core.registry import defaults_for, load_analyses, ANALYSES, migrate_params, migrate_store
    from .analysis2d import _common as C, switching as SW, ic_overlay as O, dynes_fulton as DF, ic_edges as E
    from matplotlib.figure import Figure
    short_name = FL.short
    load_analyses(plugins=False)
    want = {"1D": ["看資料", "前處理", "超導 × 溫度", "元件（2 點）", "霍爾 × 量子振盪"],
            "2D": ["看資料", "切線", "超導 × 磁場", "閘極"]}
    for cat, groups in want.items():
        seen = []
        for a in ANALYSES[cat]:
            if not seen or seen[-1] != a.group:
                seen.append(a.group)
        assert seen == groups, (cat, seen)                    # 同一組只出現一次（排序 order 對）
    # 共用的「切換電流怎麼找」
    by = {a.func: a for a in ANALYSES["2D"]}
    pages = [by[SW.switching], by[O.ic_overlay], by[DF.dynes_fulton]]
    for key in ("ic_method", "thr", "ic_win", "ic_smooth", "bg_sub"):
        qs = [next(q for q in a.params if q.key == key) for a in pages]
        assert all(q.shared and q.section == C.IC_SECTION for q in qs), key
        if key == "ic_method":
            assert all(list(q.choices) == C.IC_ALL for q in qs) and C.IC_EDGE_M == O.EDGE_M
    q_thr = next(q for q in by[DF.dynes_fulton].params if q.key == "thr")
    assert "df_thr" in q_thr.old_keys
    assert migrate_params({"df_thr": 0.1, "df_W": "2"}, [by[DF.dynes_fulton]]) == {"thr": 0.1, "df_W": "2"}
    assert migrate_params({"df_thr": 0.1, "thr": 0.3}, [by[DF.dynes_fulton]]) == {"thr": 0.3}   # 新的已經有就不蓋
    assert migrate_store(by[DF.dynes_fulton].store_key, {"df_thr": "0.2"}) == {"thr": "0.2"}
    assert migrate_store("沒有這個群組", {"df_thr": 1}) == {"df_thr": 1}
    assert C.uses_threshold(C.IC_METHODS[0]) and not C.uses_threshold(C.IC_METHODS[1]) \
        and not C.uses_threshold(C.IC_EDGE_M)
    # Ic vs B 用「描邊」：和「描出 Ic 邊界」描到的一樣
    B = np.linspace(-1.3e-3, 1.3e-3, 121)
    I = np.linspace(-50e-9, 50e-9, 161)
    BB, II = np.meshgrid(B, I, indexing="ij")
    ip = 30e-9 * np.exp(-(B / 0.7e-3) ** 2) * (1 + 0.12 * np.cos(2 * np.pi * B / 0.12e-3)) + 1e-9
    inn = -0.85 * ip
    R = np.where((II < ip[:, None]) & (II > inn[:, None]), 300.0, 600.0)
    R = R + 500 * np.exp(-((II - ip[:, None]) / 0.6e-9) ** 2) + 500 * np.exp(-((II - inn[:, None]) / 0.6e-9) ** 2)
    V = np.cumsum(R, axis=1) * (I[1] - I[0]) + np.random.default_rng(3).normal(0, 2e-8, II.shape)

    class _It:
        def __init__(self, Vz=None):
            self.m = M.Map2D(M.Axis("y_field", "T", BB), M.Axis("appl_current", "A", II),
                             M.Axis("meas_voltage_K2", "V", V if Vz is None else Vz), "current_bias")
            self.info = type("Info", (), dict(run_id=70, exp_name="IV, BG_30=5V", T_K=0.03))()
            self.run_id, self.color, self.label, self.T = 70, "C0", "run 70", 0.03

        def map2d(self, *a, **k):
            return self.m
    it = _It()
    p = dict(defaults_for(by[SW.switching]), ic_method=C.IC_EDGE_M, shift=False, check=True, bg_R=True)
    res = SW.switching(Figure(), [it], p)
    ex = E.extract(it, dict(defaults_for(by[E.ic_edges]), center=False), shift=False)
    Ic_sw = np.array([r_[1] for r_ in res.export["Ic"][1]], float)
    head = res.export["Ic"][0]
    sc = {"(nA)": 1e-9, "(uA)": 1e-6, "(pA)": 1e-12}[head[1].split()[-1]]
    assert np.allclose(Ic_sw * sc, ex["p"], equal_nan=True, rtol=1e-6, atol=1e-15)
    assert "描邊" in res.text and "列有描到" in res.text, res.text
    ok = np.isfinite(ex["p"])
    assert ok.sum() > 0.7 * len(B) and np.median(np.abs(ex["p"][ok] - ip[ok])) < 1.5e-9
    # J(x) 也可以用共用的判斷（門檻：舊的 df_thr 一樣能用）
    pdf = dict(defaults_for(by[DF.dynes_fulton]))
    pdf.pop("thr")
    pdf["df_period"] = "0.12"
    pdf["df_thr"] = 0.002                                     # 600 Ω × 幾 nA = μV 等級
    R0 = np.where((II < ip[:, None]) & (II > inn[:, None]), 0.0, 600.0)        # 超導段 V = 0（門檻法）
    V0 = np.cumsum(R0, axis=1) * (I[1] - I[0])
    it0 = _It(V0 - V0[:, 80:81])
    r_df = DF.dynes_fulton(Figure(), [it0], pdf)
    assert "ΔB" in r_df.text
    r_df2 = DF.dynes_fulton(Figure(), [it], dict(defaults_for(by[DF.dynes_fulton]), ic_method=C.IC_EDGE_M,
                                                            df_period="0.12"))
    assert "ΔB" in r_df2.text
    # 下一步：名稱都存在；Ic vs B → J(x) → 描出 Ic 邊界 → 多筆疊圖
    names = {a.name for v in ANALYSES.values() for a in v}
    for k, v in FL.NEXT.items():
        assert k in names and set(v) <= names, (k, set(v) - names)
    chain, n = [by[SW.switching].name], by[SW.switching].name
    for _ in range(3):
        n = FL.next_steps(n, names)[0]
        chain.append(n)
    assert [FL.short(x) for x in chain] == ["切換電流 Ic vs B", "超電流分布 J(x)", "描出 Ic 邊界", "多筆 Ic(B) 疊圖"], chain
    assert FL.next_steps("沒有這個", names) == [] and FL.next_steps(by[SW.switching].name, set()) == []
    assert short_name("超電流分布 J(x)（Dynes–Fulton）") == "超電流分布 J(x)" and short_name("abc") == "abc"
    return ("1D 4 組、2D 4 組；Ic vs B / 多筆疊圖 / J(x) 共用「切換電流怎麼找」（含描邊，和描出 Ic 邊界一樣）；"
            "df_thr → thr；下一步 Ic vs B → J(x) → 描邊 → 疊圖")


def check_ic_edges(db_path):
    """干涉圖案（使用者 2026-12-16）：描出 I>0 / I<0 的 Ic 邊界（追蹤、不超導的尾巴不畫、拿掉突出的點、拋物線峰頂），
    包絡、振盪；多筆 Ic(B) 疊圖用「描邊」、(V_BG, V_TG) 標籤寫在曲線旁邊；批次 ic_edges 存 CSV 和疊圖。"""
    from .core import measurement as M
    from .core.registry import defaults_for, load_analyses, ANALYSES
    from .analysis2d import ic_edges as E, ic_overlay as O
    from .batch.context import Context
    from .batch.jobs import field as BF
    from .core.db import QDB
    from matplotlib.figure import Figure
    load_analyses(plugins=False)
    rng = np.random.default_rng(7)
    B = np.linspace(-1.3e-3, 1.3e-3, 181)
    I = np.linspace(-50e-9, 50e-9, 201)
    BB, II = np.meshgrid(B, I, indexing="ij")

    def icb(b, amp):
        return amp * np.exp(-(b / 0.7e-3) ** 2) * (1 + 0.12 * np.cos(2 * np.pi * b / 0.12e-3)) + 1e-9

    def make(amp, noise, k_neg=0.85):
        ip, inn = icb(B, amp), -k_neg * icb(B, amp)
        R = np.where((II < ip[:, None]) & (II > inn[:, None]), 300.0, 600.0)
        R = R + 500 * np.exp(-((II - ip[:, None]) / 0.6e-9) ** 2) + 500 * np.exp(-((II - inn[:, None]) / 0.6e-9) ** 2)
        V = np.cumsum(R, axis=1) * (I[1] - I[0])
        return V + rng.normal(0, noise, V.shape), ip, inn
    V, ip, inn = make(35e-9, 6e-8)
    tr = E.trace_edges(II, V, E.METHODS[0], 5e-5, 0.15, 8, 3, 0)
    for key, true in (("p", ip), ("n", inn)):
        ok = np.isfinite(tr[key])
        err = np.abs(tr[key][ok] - true[ok])
        assert ok.sum() > 0.8 * len(B) and np.median(err) < 1e-9 and np.percentile(err, 95) < 3e-9, \
            (key, ok.sum(), np.median(err), np.percentile(err, 95))
    # 不超導（R_n − R_s 太小）的列不畫
    Vn = np.cumsum(np.full(II.shape, 600.0), axis=1) * (I[1] - I[0])
    tn = E.trace_edges(II, Vn, E.METHODS[0])
    assert not np.isfinite(tn["p"]).any() and (tn["fp"] == 1).all()
    t2 = E.trace_edges(II, V, E.METHODS[1], 2e-6, 0.15, 8, 3, 0)                 # R 升到中間
    assert np.isfinite(t2["p"]).sum() > 0.6 * len(B), np.isfinite(t2["p"]).sum()
    R0 = np.where((II < ip[:, None]) & (II > inn[:, None]), 0.0, 600.0)          # 電壓門檻（超導段 V ≈ 0 才有意義）
    V0 = np.cumsum(R0, axis=1) * (I[1] - I[0])
    V0 = V0 - V0[:, 100:101]
    t3 = E.trace_edges(II, V0, E.METHODS[2], 2e-7, 0.15, 8, 3, 0)
    ok3 = np.isfinite(t3["p"])
    assert ok3.sum() > 0.6 * len(B) and np.median(np.abs(t3["p"][ok3] - ip[ok3])) < 1.5e-9, ok3.sum()
    # 描邊的品質（v2.65.0）：大部分是可靠的點；不超導邊緣、看不到亮線的才空心
    assert tr["wp"].dtype == bool and tr["wp"].sum() < 0.3 * np.isfinite(tr["p"]).sum(), tr["wp"].sum()
    assert not (tr["wp"] & ~np.isfinite(tr["p"])).any()
    # 排除的點：run+列 / run−列，每一筆分開
    assert E.parse_exclude("58+120, 58−3,61+7, 亂寫, 5-") == {(58, 1): {120}, (58, -1): {3}, (61, 1): {7}}
    tx = E.apply_exclude(dict(tr), 58, "58+60, 59+61, 58-62")
    assert tx["fp"][60] == 4 and not np.isfinite(tx["p"][60]) and np.isfinite(tx["raw_p"][60]) and tx["fp"][61] != 4
    assert tx["fn"][62] == 4 and E.point_id(58, -1, 62) == "58-62"
    # 包絡：通過每個 lobe 谷底的連線（振盪 ≥ 0、谷底大約一個週期一個）
    yy = icb(B, 35e-9)
    envm, mins = E.minima_envelope(B, yy, 0.12e-3)
    assert envm is not None and 10 <= len(mins) <= 24 and np.nanmin(yy - envm) > -0.1 * np.nanmax(yy), \
        (len(mins), np.nanmin(yy - envm))                       # 尾巴往下掉得比振盪快時谷底會不見，連線會稍微高過去
    e2, how2 = E.make_env(B, yy, {"env_method": E.ENV_METHODS[1], "env_w": ""}, 0.12e-3)
    assert how2.startswith("通過") and np.allclose(e2, envm, equal_nan=True)
    assert E.make_env(B[:4], yy[:4], {"env_method": E.ENV_METHODS[1]}, 1.0)[1].startswith("谷底不到兩個")
    # 振盪的週期（FFT）：0.12 mT 的週期
    q = E.osc_period(B, yy - envm)
    assert q and abs(q["dB"] - 0.12e-3) < 0.06 * 0.12e-3, q and q["dB"]
    assert E.osc_period(B[:5], yy[:5]) is None
    assert E.gate_values("IV, BG_30=20V, TG_10=-15V") == (20, -15) and E.gate_values("TG_1=3V") == (None, 3)
    assert E.gate_values("Vg=5V") == (5, None) and E.gate_values("T_30mk") == (None, None)
    # 每一筆另外設（v2.65.0）
    d_pr = E.parse_per_run("61: smooth=5, min_step=0.25; 63: method=half, 追=12；#64：平滑=3; 亂寫")
    assert d_pr == {61: {"edge_smooth": 5, "edge_min_step": 0.25}, 63: {"edge_method": E.METHODS[1], "edge_track": 12},
                    64: {"edge_smooth": 3}}, d_pr
    assert E.parse_per_run(E.format_per_run(d_pr)) == d_pr
    q_pr = E.run_params({"edge_smooth": 0, "edge_per_run": "61: smooth=5"}, 61)
    assert q_pr["edge_smooth"] == 5 and E.run_params({"edge_smooth": 0}, 61)["edge_smooth"] == 0
    # Fraunhofer 理論曲線當包絡：振盪 = 偏離理想 Fraunhofer 多少
    xf = np.linspace(-1.0, 1.0, 201)
    yf = np.abs(np.sinc(xf / 0.25)) * 40 + 0.5 * np.cos(2 * np.pi * xf / 0.07)
    ef, hf = E.make_env(xf, yf, {"env_method": E.ENV_METHODS[2]}, 0.2)
    assert hf.startswith("Fraunhofer |sinc| 擬合") and "R² = 0.9" in hf and np.nanmax(np.abs(yf - ef)) < 3, hf
    sp = np.array([1.0, 1.0, 1.1, 9.0, 1.0, 0.9, 1.0])
    assert list(np.where(E._despike(sp, 3))[0]) == [3]
    env = E.envelope(B, ip, 0.3e-3)
    assert np.nanmax(np.abs(env - ip)) < 0.2 * np.nanmax(ip) and np.isfinite(env).all()
    assert "retrapping" in E.sweep_note(I) and E.sweep_note(I[::-1]).startswith("電流從 +I")
    assert O.vg_text("IV, BG_30=20V, TG_10=-15V, T_30mk") == "(20, −15)" and O.vg_text("T_1.6K") == ""

    class _It:
        def __init__(self, rid, bg, tg, amp):
            Vv, *_ = make(amp, 3e-8)
            self.m = M.Map2D(M.Axis("y_field", "T", BB), M.Axis("appl_current", "A", II),
                             M.Axis("meas_voltage_K2", "V", Vv), "current_bias")
            self.info = type("Info", (), dict(run_id=rid, exp_name=f"IV, BG_30={bg}V, TG_10={tg}V, T_30mk", T_K=0.03))()
            self.run_id, self.color, self.label, self.T = rid, f"C{rid % 10}", f"run {rid}", 0.03

        def map2d(self, *a, **k):
            return self.m
    its = [_It(60, 20, 15, 35e-9), _It(61, 0, 15, 25e-9), _It(62, -20, 0, 15e-9)]
    a_e = next(x for x in ANALYSES["2D"] if x.func is E.ic_edges)
    a_o = next(x for x in ANALYSES["2D"] if x.func is O.ic_overlay)
    assert a_e.group == a_o.group == E.GROUP
    fig = Figure()
    res = E.ic_edges(fig, its[:1], dict(defaults_for(a_e)))
    head, rows = res.export["ic_edges"]
    assert head[1] == "Ic+ (A)" and len(rows) == len(B) and sum(1 for r_ in rows if r_[1]) > 0.7 * len(B), len(rows)
    assert any(t_.startswith("→ 好幾個 Vg") for t_, _f in res.actions) and "retrapping" in res.text, res.text
    _labs = [ln.get_label() for ln in fig.axes[0].lines]
    assert {"邊界（I>0）", "邊界（I<0）", "包絡（I>0）", "包絡（I<0）"} <= set(_labs), _labs   # 兩條實線、兩條包絡、實心 / 空心的點
    assert res.pick and res.pick["key"] == "edge_exclude" and res.pick["points"][0][2].startswith("60"), res.pick
    assert "ΔB" in res.text and "有效面積" in res.text, res.text
    res = E.ic_edges(Figure(), its[:1], dict(defaults_for(a_e), edge_exclude="60+90, 61+90"))
    assert res.export["ic_edges"][1][90][4] == "你排除的" and "1 列你排除的" in res.text, res.text
    assert any(t_.startswith("↺ 放回 run 60 排除的 1 個點") for t_, _f in res.actions), [t_ for t_, _f in res.actions]
    # 這一筆另外設：文字結果寫、✎ / ↺ 按鈕；按鈕的小視窗寫進「每一筆另外設」（和共用的一樣的不寫）
    res = E.ic_edges(Figure(), its[:1], dict(defaults_for(a_e), edge_per_run="60: smooth=3; 61: track=12"))
    assert "run 60 用自己的描邊設定" in res.text and "smooth=3" in res.text, res.text
    acts = dict(res.actions)
    assert "✎ 只有 run 60 另外設描邊…" in acts and "↺ run 60 用回共用的描邊設定" in acts, list(acts)

    class _FA:
        def __init__(self, cur):
            self.cur, self.msgs = dict(cur), []

        def current_param(self, k):
            return self.cur.get(k, "")

        def set_params(self, d, msg=""):
            self.cur.update(d)
            self.msgs.append(msg)

        def ask_fields(self, title, fields, ok, note="", preview=None):
            vals = {f[0]: str(f[2]) for f in fields}
            vals["edge_smooth"] = "5"
            self.preview = preview
            ok(vals)
            return title
    fa = _FA({"edge_per_run": "61: track=12"})
    E.edit_run_override(fa, 60, dict(defaults_for(a_e), edge_per_run="61: track=12"), its[0])
    assert E.parse_per_run(fa.cur["edge_per_run"]) == {60: {"edge_smooth": 5}, 61: {"edge_track": 12}}, fa.cur
    # 預覽：視窗裡用新設定描一次（實線），和現在的（白色虛線）比；填錯的數字 → 錯誤（視窗裡寫出來）
    figp = Figure()
    vals_p = {k: str(v) for k, v in E.run_params(dict(defaults_for(a_e)), 60).items() if k in E.EDGE_KEYS}
    vals_p["edge_smooth"] = "3"
    assert E.preview_edges(figp, its[0], dict(defaults_for(a_e)), vals_p) > 100
    assert "預覽 run 60" in figp._suptitle.get_text() and figp.axes[0].get_title().startswith("現在的設定\n描到") and \
        figp.axes[1].get_title().startswith("新設定\n描到") and "不明顯" in figp.axes[1].get_title(), \
        [a_.get_title() for a_ in figp.axes]                     # 左右並排：現在的 / 新的，各自寫描到、描不到、不明顯
    assert len(figp.axes[1].lines) >= 4
    assert fa.preview is not None
    try:
        E.preview_edges(Figure(), its[0], dict(defaults_for(a_e)), dict(vals_p, edge_track="亂打"))
        raise AssertionError("填錯的數字應該要說")
    except ValueError as e_:
        assert "不是數字" in str(e_)
    # v2.144.0：手動移過的點——文字、只動那一點、移了就不算排除、疊圖和 CSV 用移過的位置、存檔讀回
    assert E.fix_value(1.234e-4) == "123.4uA" and E.fix_value(-2.5e-3) == "-2.5mA" and E.fix_value(3e-8) == "30nA" and E.fix_value(0.0) == "0uA"
    tf = E.set_fix(E.set_fix("", "60+100", 2.5e-8), "60-100", -2e-8)

    def fx(t):                                                          # 位數取到讀得回來就好（「25nA」換回安培會差最後一位）
        return {k_: {i_: float(f"{v_:.6g}") for i_, v_ in d_.items()} for k_, d_ in E.parse_fix(t).items()}
    assert fx(tf) == {(60, 1): {100: 2.5e-8}, (60, -1): {100: -2e-8}}, tf
    tf = E.set_fix(tf, "60+100", 2.6e-8)
    assert tf.count("60+100") == 1 and fx(tf)[(60, 1)][100] == 2.6e-8 and E.set_fix(tf, "60+100", None) == "60-100=-20nA", tf
    assert E.parse_fix("亂打, 60+1=, 60+2=abc, 60=3uA") == {} and fx(E.merge_fix(tf, "60+100=1nA, 61+3=2uA"))[(60, 1)][100] == 1e-9
    p0 = dict(defaults_for(a_e))
    e0, e1 = E.extract(its[0], p0), E.extract(its[0], dict(p0, edge_fix=tf, edge_exclude="60-100"))
    assert np.isclose(e1["p"][100], 2.6e-8, rtol=1e-6, atol=0) and e1["mp"][100] and not e1["wp"][100] and e1["fp"][100] == 0
    assert np.isnan(e1["n"][100]) and np.isclose(e1["raw_n"][100], -2e-8, rtol=1e-6, atol=0), "同時排除 → 排除優先，放回時是移過的位置"
    same = np.arange(len(e0["p"])) != 100
    assert np.array_equal(e0["p"][same], e1["p"][same], equal_nan=True) and np.array_equal(e0["n"][same], e1["n"][same], equal_nan=True), "別的點不能動"
    fig = Figure()
    rf = a_e.func(fig, [its[0]], dict(p0, edge_fix="60+100=26nA"))
    assert "1 列是你移的" in rf.text and rf.export["ic_edges"][1][100][4] == "手動移的" and np.isclose(float(rf.export["ic_edges"][1][100][1]), 2.6e-8, rtol=1e-6, atol=0), rf.export["ic_edges"][1][100]
    mk_ = [ln_ for ax_ in fig.axes for ln_ in ax_.lines if hasattr(ln_, "lta_drag")]
    assert len(mk_) == 1 and mk_[0].lta_drag.axis == "y" and any("恢復自動" in t_ for t_, _f in rf.actions)
    got_ = mk_[0].lta_drag.value(float(mk_[0].get_ydata()[0]), "")
    assert fx(got_["edge_fix"]("60+7=1nA"))[(60, 1)] == {7: 1e-9, 100: 2.6e-8} and got_["edge_exclude"]("60+100, 60+3") == "60+3", "拖 ◆：別的點留著"
    djf = E.edges_to_json("", "", {60: "g-60"}, "", "60+100=26nA")
    assert E.fix_from_json(djf, E.edges_plan(djf, {"g-60": 160}, {160})) == "160+100=26nA" and "移過 1 個點" in E.plan_text(E.edges_plan(djf, {"g-60": 160}, {160}))
    lg_ = fig.axes[0].get_legend()
    assert getattr(lg_, "_lta_under", False), "描邊的圖例要在圖下面（以前蓋住 I<0 的點）"
    # 排除的點、每一筆另外設 → 小檔 → 讀回（照 GUID 對到另一個資料庫的 run 編號）
    dj = E.edges_to_json("60+3, 60-4, 61+7", "60: smooth=5", {60: "g-60", 61: "g-61"}, "/x/a.db")
    assert dj["format"] == E.EDGES_FORMAT and dj["runs"]["60"]["exclude"] == ["+3", "-4"] and \
        dj["runs"]["60"]["settings"] == {"smooth": 5} and dj["db"] == "a.db", dj
    import json as _js
    dj = _js.loads(_js.dumps(dj))
    exc_j, per_j, notes_j = E.edges_from_json(dj, {"g-60": 160}, {160, 61})
    assert exc_j == "160+3, 160-4, 61+7" and E.parse_per_run(per_j) == {160: {"edge_smooth": 5}}, (exc_j, per_j)
    assert any("run 160" in n_ for n_ in notes_j), notes_j
    assert E.edges_from_json(dj, {}, {1, 2})[0] == "" and E.merge_exclude("1+2, 1+3", "1+3,2-4") == "1+2, 1+3, 2-4"
    plan = E.edges_plan(dj, {"g-60": 160}, {160, 61})              # 讀回之前先列出會套到哪幾筆
    assert [(e_["file_run"], e_["rid"]) for e_ in plan] == [("60", 160), ("61", 61)] and plan[0]["n_exc"] == 2, plan
    pt = E.plan_text(plan, "b.db")
    assert "✓ run 160（GUID 對得上）：排除 2 個點、另外設 smooth=5" in pt and "共 2 筆" in pt, pt
    assert "✗ 檔案的 run 61" in E.plan_text(E.edges_plan(dj, {"g-60": 160}, {160}))
    try:
        E.edges_from_json({"format": "x"}, {})
        raise AssertionError("格式不對應該要說")
    except ValueError:
        pass
    # 自動分段：中央 lobe、左邊、右邊 / 等分 3 段
    sg = E.fft_segments(B, yy, E.SEGMENTS[1])
    assert [n_ for n_, *_r in sg] == ["左邊", "中央 lobe", "右邊"] and sg[1][1] < 0 < sg[1][2], sg
    assert len(E.fft_segments(B, yy, E.SEGMENTS[2])) == 3 and E.fft_segments(B, yy, E.SEGMENTS[0]) == []
    sp_ = E.segment_periods(B, yy - envm, yy, E.SEGMENTS[2])
    assert any(q_ and abs(q_["dB"] - 0.12e-3) < 0.15 * 0.12e-3 for *_r, q_ in sp_), [q_ and q_["dB"] for *_r, q_ in sp_]
    res_s = E.ic_edges(Figure(), its[:1], dict(defaults_for(a_e), fft_seg=E.SEGMENTS[1], right=E.RIGHTS[3]))
    assert "各段的週期" in res_s.text and "中央 lobe" in res_s.text and len(res_s.export["fft_segments"][1]) == 6, res_s.text
    # FFT 只用一段磁場（Shift + 拖曳）：色圖上標出來、文字和全部的比
    res_r = E.ic_edges(Figure(), its[:1], dict(defaults_for(a_e), fft_lo="-400", fft_hi="0", right=E.RIGHTS[3]))
    assert res_r.span and res_r.span["lo"] == "fft_lo" and "只用 -400.0 ~ 0.0" in res_r.text and "全部的磁場" in res_r.text, \
        res_r.text
    acts["↺ run 60 用回共用的描邊設定"](fa)
    assert E.parse_per_run(fa.cur["edge_per_run"]) == {61: {"edge_track": 12}}, fa.cur
    # 右邊畫振盪的頻譜
    fig = Figure()
    E.ic_edges(fig, its[:1], dict(defaults_for(a_e), right=E.RIGHTS[3]))
    assert "頻譜" in fig.axes[-1].get_title() and fig.axes[-1].get_xlabel().startswith("1 / ΔB"), fig.axes[-1].get_title()
    res = E.ic_edges(Figure(), its[:1], dict(defaults_for(a_e), side=E.SIDES[1], right=E.RIGHTS[1]))
    assert "I<0：" not in res.text and res.export["ic_edges"][1][90][5] == "" and res.export["ic_edges"][1][90][1]
    # 多筆疊圖：描邊、振盪、(V_BG, V_TG) 寫在曲線旁邊
    fig = Figure()
    res = O.ic_overlay(fig, its, dict(defaults_for(a_o), ic_method=O.EDGE_M, what=O.WHATS[1], label_fmt="{vg}",
                                      label_at=O.LABEL_AT[1]))
    ax = fig.axes[0]
    assert [t_.get_text() for t_ in ax.texts] == ["(20, 15)", "(0, 15)", "(−20, 0)"], [t_.get_text() for t_ in ax.texts]
    assert ax.get_legend() is None and "Ic − 包絡" in ax.get_ylabel() and "包絡" in res.text, ax.get_ylabel()
    y0 = np.asarray(ax.lines[0].get_ydata(), float)
    assert abs(np.nanmean(y0)) < 0.5 * np.nanmax(np.abs(y0)) + 1e-12, "振盪：平均大約 0"
    fig = Figure()
    O.ic_overlay(fig, its, dict(defaults_for(a_o), ic_method=O.EDGE_M, what=O.WHATS[2]))
    assert "÷" in fig.axes[0].get_ylabel()
    # 照 V_BG 再 V_TG 排（由下往上）、振盪做 FFT → 右邊 ΔB 對 V_TG（每個 V_BG 一條）
    its2 = its + [_It(63, 20, 0, 20e-9), _It(64, -20, 15, 30e-9)]
    fig = Figure()
    res = O.ic_overlay(fig, its2, dict(defaults_for(a_o), ic_method=O.EDGE_M, label_fmt="{vg}", label_at=O.LABEL_AT[1],
                                       order=O.ORDERS[1], fft=True, env_method=E.ENV_METHODS[1]))
    assert [t_.get_text() for t_ in fig.axes[0].texts] == ["(−20, 0)", "(−20, 15)", "(0, 15)", "(20, 0)", "(20, 15)"]
    head_f, rows_f = res.export["fft_periods"]
    assert head_f[2:4] == ["V_BG", "V_TG"] and len(rows_f) >= 4, rows_f
    assert all(abs(r_[4] - 120) < 15 for r_ in rows_f), [r_[4] for r_ in rows_f]          # 0.12 mT = 120 μT
    assert len(fig.axes) == 2 and "ΔB" in fig.axes[1].get_ylabel() and fig.axes[1].get_xlabel() == "V_TG (V)"
    fig = Figure()                                                 # ΔB 換成 2D 色塊（橫軸 V_TG、縱軸 V_BG）
    O.ic_overlay(fig, its2, dict(defaults_for(a_o), ic_method=O.EDGE_M, fft=True, fft_view=O.FFT_VIEWS[1],
                                 env_method=E.ENV_METHODS[1]))
    axq = fig.axes[1]
    assert axq.images and axq.get_xlabel() == "V_TG (V)" and axq.get_ylabel() == "V_BG (V)" and len(axq.texts) >= 4
    fig = Figure()                                                 # 頻譜：每筆一條
    res = O.ic_overlay(fig, its2, dict(defaults_for(a_o), ic_method=O.EDGE_M, fft=True, fft_view=O.FFT_VIEWS[2],
                                       env_method=E.ENV_METHODS[1], edge_per_run="60: smooth=2"))
    assert "頻譜" in fig.axes[1].get_title() and len(fig.axes[1].lines) >= 8 and "60: smooth=2" in res.text, res.text
    assert any(t_.startswith("⇩ 存排除的點") for t_, _f in res.actions)
    for qty in O.FFT_QTYS[1:]:                                     # 2D 色塊的顏色可以換：A_eff、Ic 最大值、偏離 Fraunhofer
        fig = Figure()
        res = O.ic_overlay(fig, its2, dict(defaults_for(a_o), ic_method=O.EDGE_M, fft=True, fft_view=O.FFT_VIEWS[1],
                                           fft_qty=qty, env_method=E.ENV_METHODS[1]))
        cb = fig.axes[-1]
        assert qty.split("（")[0].split(" ")[0] in fig.axes[1].get_title() and fig.axes[1].images, (qty, fig.axes[1].get_title())
    assert "偏離 Fraunhofer" in res.text and len(res.export["fft_periods"][0]) == 9, res.text
    # 2D 色塊點一下格子 → 那一筆（跳到描邊頁）；自動分段
    fig = Figure()
    res = O.ic_overlay(fig, its2, dict(defaults_for(a_o), ic_method=O.EDGE_M, fft=True, fft_view=O.FFT_VIEWS[1],
                                       env_method=E.ENV_METHODS[1], fft_seg=E.SEGMENTS[2]))
    assert res.on_click is not None and hasattr(res.on_click, "app") and res.on_click.cell(0, 0) == 62, res.on_click.cell(0, 0)
    assert "各段的週期" in res.text and "點一下色塊的格子" in res.text and len(res.export["fft_segments"][1]) == 15, res.text
    res = O.ic_overlay(Figure(), its2, dict(defaults_for(a_o), ic_method=O.EDGE_M, order=O.ORDERS[1], order_desc=True))
    assert res.text.index("run   60") < res.text.index("run   62"), res.text
    # 批次：每一筆一個 CSV、一張疊圖
    out = TMP.mkdtemp("lta_icedges_")
    try:
        ctx = Context(QDB(db_path), out, {"fig_format": "png", "dpi": 30}, logger=lambda *a: None)
        BF.ic_edges(ctx, {"name": "干涉圖案", "what": "osc", "maps": True, "env": "minima", "fft": True, "order": "gate",
                          "exclude": ["1+3"], "per_run": {"1": {"smooth": 3}}, "segments": "thirds"})
        BF.ic_edges(ctx, {"name": "干涉圖案", "env": "fraunhofer", "per_run": "1: method=half"})
        names = [os.path.basename(f) for f in ctx.files]
        assert any(n_.startswith("ic_edges_run") and n_.endswith(".csv") for n_ in names), names
        assert any(n_.startswith("ic_edges_overlay_osc") for n_ in names), names
        assert "ic_edges_fft.csv" in names and "ic_edges_summary.html" in names, names
        with open(os.path.join(out, "ic_edges_summary.html"), encoding="utf-8") as fh:
            page = fh.read()
        assert "<table>" in page and page.count("data:image/png;base64,") >= 3 and "排除的點" in page, page[:300]
        assert "各段 ΔB" in page and "ΔB 偏離平均" in page and "ic_edges_fft_segments.csv" in names, names
    finally:
        TMP.remove(out)
    return ("描邊（I>0 誤差中位數 < 1 nA、不超導的不畫、三種定義、去尖刺、實心 / 空心）、排除的點、包絡（高斯 / 谷底連線）、"
            "FFT 週期、掃描方向；描邊頁、疊圖（描邊、振盪、÷ 包絡、(V_BG, V_TG)、照閘極排、ΔB 對閘極）、批次")


def check_prefixed_units():
    """v2.89.1（使用者 2026-12-21）：資料庫的單位帶前綴（ScaledParameter 寫 unit="nA"、"μV"）→ 讀進來換成 SI。
    以前把 nA 的數字當成 A：軸標錯（−1000…1000 標成 μA、「I (nA) (nA)」）、微分 dV/dI 差 1e9 倍。"""
    from .core import measurement as M
    from .core.db import QDB, compute_ranges
    from .measure import dbwriter as DW
    assert M.base_unit("nA") == ("A", 1e-9) and M.base_unit("μV") == ("V", 1e-6) and M.base_unit("uV") == ("V", 1e-6)
    assert M.base_unit("kOhm") == ("Ohm", 1e3) and M.base_unit("mT") == ("T", 1e-3) and M.base_unit("mK") == ("K", 1e-3)
    for same in ("A", "V", "T", "K", "deg", "", "Ohm", "m", "nm", "dB"):
        assert M.base_unit(same) == (same, 1.0), same
    tmp = TMP.mkdtemp("lta_units_")
    try:
        path = os.path.join(tmp, "units_2026-01-01_01.db")
        R = 1373.5                                                        # Ω
        w = DW.SimWriter(path, [("appl_current", "nA", []), ("meas_voltage_K2", "μV", ["appl_current"])],
                         "IV_I+_1, V+_2, V-_3, I-_4, T=50mK", "IV")
        I_nA = np.linspace(-1000, 1000, 201)                               # −1 → +1 μA，存成 nA
        for i in I_nA:
            w.add({"appl_current": i, "meas_voltage_K2": i * 1e-9 * R / 1e-6})   # 電壓存成 μV
        w.finish()
        db = QDB(path)
        info = db.runs()[0]
        assert info.mode == "current_bias" and info.units == {"appl_current": "A", "meas_voltage_K2": "V"}, (info.mode, info.units)
        assert info.mode_short == "I→V", info.mode_short
        assert info.raw_units == {"appl_current": "nA", "meas_voltage_K2": "μV"}, info.raw_units   # 清單標 ⇄、提示寫原本的單位
        ds = db.load(info.run_id)
        assert ds.raw_units["appl_current"] == "nA" and ds.units["appl_current"] == "A"
        c = ds.curve()
        assert abs(c.x.values.max() - 1e-6) < 1e-15 and abs(c.y.values.max() - 1e-6 * R) < 1e-12, (c.x.values.max(), c.y.values.max())
        vals, lab = c.x.scaled()                                          # 自動：±1000 nA（數字和單位一致）
        assert lab == "I (nA)" and abs(vals.max() - 1000.0) < 1e-6, (lab, vals.max())
        keep_ov = dict(M.UNIT_OVERRIDE)
        M.UNIT_OVERRIDE["A"] = 1e-6                                       # 介面選「電流單位 μA」
        try:
            vals, lab = c.x.scaled()
            assert lab == "I (μA)" and abs(vals.max() - 1.0) < 1e-9, (lab, vals.max())
        finally:
            M.UNIT_OVERRIDE.clear()
            M.UNIT_OVERRIDE.update(keep_ov)
        dvdi = np.gradient(c.y.values, c.x.values)
        assert np.allclose(dvdi, R, rtol=1e-6), dvdi[:3]
        # v2.95.0（使用者：微分後有兩個單位）：名稱或自訂的軸名稱帶「(nA)」→ 拿掉，單位只出現一次
        assert M.strip_unit("I (nA)") == "I" and M.strip_unit("V_ds [mV]") == "V_ds" and M.strip_unit("(nA)") == "(nA)"
        assert M.strip_unit("x (nm)") == "x (nm)" and M.strip_unit("B⊥") == "B⊥"
        keep_cs = dict(M.CUSTOM_SYMBOLS)
        M.CUSTOM_SYMBOLS["appl_current"] = "I (nA)"                        # 以前在 ✎ 軸名稱打了帶單位的名字
        try:
            vals, lab = c.x.scaled()
            assert lab == "I (nA)", lab
            from .analysis1d._common import derivative_label
            dl = derivative_label(c)
            assert dl.count("(") == 1 and "Ω" in dl, dl
        finally:
            M.CUSTOM_SYMBOLS.clear()
            M.CUSTOM_SYMBOLS.update(keep_cs)
        p2 = os.path.join(tmp, "units_2026-01-01_02.db")                  # 參數名稱本身就叫「I (nA)」
        w2 = DW.SimWriter(p2, [("I (nA)", "nA", []), ("V (uV)", "μV", ["I (nA)"])], "IV", "IV")
        for i in I_nA:
            w2.add({"I (nA)": i, "V (uV)": i * 1e-9 * R / 1e-6})
        w2.finish()
        c2 = QDB(p2).load(1).curve()
        lab2 = c2.x.scaled()[1]
        assert lab2.count("(") == 1 and lab2.endswith("(nA)"), lab2
        dl2 = derivative_label(c2)
        assert dl2.count("(") == 1 and dl2.endswith("(Ω)"), dl2
        assert M.derivative_unit(c.y.unit, c.x.unit) == "Ω"
        lo, hi, _p = compute_ranges(ds)["appl_current"]
        assert abs(lo + 1e-6) < 1e-15 and abs(hi - 1e-6) < 1e-15
        from .gui.app import App as _App
        assert _App._fmt_range((lo, hi, [lo, hi]), "A") == "−1 → +1 μA", _App._fmt_range((lo, hi, [lo, hi]), "A")
    finally:
        TMP.remove(tmp)
    return "nA、μV、kOhm、mT 換成 SI；量測方式 I→V、軸 ±1000 nA／選 μA 時 ±1、dV/dI = 1373.5 Ω（以前差 1e9 倍）、掃描範圍 −1 → +1 μA"


def check_snapshot(db_path):
    """qcodes 存的儀器設定：從 .db 讀出來（合成資料庫有假的 snapshot）、攤平成「儀器 › 參數：值 單位」、兩筆比較差在哪。"""
    from .core import snapshot as SNP, db as DBm
    q = DBm.QDB(db_path)
    rid = q.runs()[0].run_id
    snap = q.snapshot(rid)
    assert isinstance(snap, dict) and "station" in snap, type(snap)
    flat = SNP.flatten(snap)
    d = dict(flat)
    assert d[("lockin", "frequency")] == "17.77 Hz" and d[("fridge", "ch1", "heater")] == "0 W", flat
    assert not any(p[-1] in ("ts", "__class__") for p, _v in flat) and ("config",) not in d
    rid2 = q.runs()[1].run_id
    df = SNP.diff(flat, SNP.flatten(q.snapshot(rid2)))
    keys = [p for p, *_ in df]
    assert ("gate", "volt") in keys and ("lockin", "frequency") not in keys, keys
    txt = SNP.text_of(df, True, (f"run {rid}", f"run {rid2}"))
    assert txt.startswith(f"（run {rid} → run {rid2}）") and "gate › volt：" in txt, txt
    # 叫 offset、name 的參數（lock-in 常有）不能被當成雜訊丟掉；沒存 snapshot → None
    odd = {"station": {"instruments": {"li": {"parameters": {"offset": {"value": 1.5, "unit": "V"},
                                                               "name": {"value": "x", "unit": ""}}}}}}
    assert dict(SNP.flatten(odd)) == {("li", "offset"): "1.5 V", ("li", "name"): "x"}, SNP.flatten(odd)
    assert SNP.flatten(None) == [] and SNP.diff([], []) == []
    return f"run {rid}：{len(flat)} 項；和 run {rid2} 比 {len(df)} 項不一樣"


def check_mcp_stdio():
    """啟動真正的 `python -m lta mcp`，用 MCP 協定（JSON-RPC over stdio）初始化、列工具、呼叫（軟體沒開 → 說明）。"""
    import subprocess
    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "selftest", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "get_state", "arguments": {}}}]
    env = dict(os.environ, PYTHONPATH=TOOL_ROOT, PYTHONIOENCODING="utf-8")
    from .ai import info_path
    try:
        os.remove(info_path())
    except OSError:
        pass
    r = subprocess.run([sys.executable, "-m", "lta", "mcp"], input="".join(json.dumps(m) + "\n" for m in msgs).encode(),
                       capture_output=True, timeout=60, env=env, cwd=TOOL_ROOT)
    out = [json.loads(l) for l in r.stdout.decode("utf-8").splitlines() if l.strip()]
    assert [o.get("id") for o in out] == [1, 2, 3], (out, r.stderr.decode("utf-8", "replace")[-500:])
    assert out[0]["result"]["serverInfo"]["name"] == "lowtemp-analysis"
    assert len(out[1]["result"]["tools"]) >= 7
    assert out[2]["result"]["isError"] and "AI 連線" in out[2]["result"]["content"][0]["text"]
    # 只放一個假的私鑰檔不能變成「擁有者」（AI 修改權限只給真的發佈私鑰）
    from . import ai as AI
    fake = os.path.join(TMP.mkdtemp(prefix="lta_fakekey_"), "release_signing_key.txt")
    with open(fake, "w", encoding="utf-8") as f:
        f.write(os.urandom(32).hex())
    old = os.environ.get("LTA_SIGNING_KEY")
    os.environ["LTA_SIGNING_KEY"] = fake
    try:
        assert not AI.is_owner(), "假的私鑰被當成擁有者"
    finally:
        if old is None:
            os.environ.pop("LTA_SIGNING_KEY", None)
        else:
            os.environ["LTA_SIGNING_KEY"] = old
        TMP.remove(os.path.dirname(fake))               # 假私鑰用完就刪
    return f"{len(out[1]['result']['tools'])} 個工具；軟體沒開時會說明怎麼開啟；假私鑰不算擁有者"


def run_batch(db_path, runs, rep, out):
    def go():
        from .batch.runner import run_job_file
        job = os.path.join(out, "selftest_job.toml")
        iv = runs["iv"]
        edges = ", ".join(f"[{T}, {transitions_at(T)['outer -'] - 20:.0f}, {transitions_at(T)['outer +'] + 20:.0f}]"
                          for T in TEMPS)
        with open(job, "w", encoding="utf-8") as f:
            f.write(f"""db = '{db_path.replace(os.sep, "/")}'
output_dir = '{out.replace(os.sep, "/")}/batch'

[[job]]
name = "iv"
type = "iv"
runs = {iv}

[[job]]
name = "lin"
type = "linearize"
runs = {iv}
edges = [{edges}]

[[job]]
name = "logdvdi"
type = "dvdi_vs_T"
runs = {iv}
scale = "log"
save_individual = false
edges = [{edges}]

[[job]]
name = "d2"
type = "iv_transitions"
runs = {iv}
initial_guess_mA = [-0.86, -0.50, 0.53, 0.93]
unresolved_to_zero = true

[[job]]
name = "map"
type = "field_map"
runs = {runs['map']}
""")
        _, summary = run_job_file(job, out_override=os.path.join(out, "batch"), log=lambda *a: None)
        bad = [f"{x['name']}（{x['error']}）" for x in summary if not x["ok"]]
        if bad:
            raise RuntimeError("批次分析失敗：" + "；".join(bad))
        n = sum(len(fs) for _, _, fs in os.walk(os.path.join(out, "batch")))
        if n < 5:
            raise RuntimeError(f"批次分析只產生 {n} 個檔案")
        return f"{n} 個輸出檔"
    rep.check("批次分析", go)

    def names():
        """介面設的軸名稱（✎ 軸名稱）批次分析也要用：寫一個假的 per_run_settings.json，存圖時標籤要換掉。"""
        import json as _json
        from matplotlib.figure import Figure
        from .core import names as N
        from .core import measurement as M
        from .core.db import QDB
        from .batch.context import Context
        folder = os.path.join(os.path.dirname(db_path), "01 Figure", "gui")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "per_run_settings.json")
        old = open(path, encoding="utf-8").read() if os.path.exists(path) else None
        try:
            with open(path, "w", encoding="utf-8") as f:
                _json.dump({os.path.basename(db_path): {"__symbols__": {"appl_current": "I_b"},
                                                          "__runlabels__": {"1": "樣品 A"}}}, f)
            ctx = Context(QDB(db_path), os.path.join(out, "names"), {"fig_format": "png", "dpi": 30},
                          logger=lambda *a: None)
            assert M.plain(M.symbol("appl_current", "A")) == "I_b"
            fig = Figure()
            ax = fig.add_subplot(111)
            ax.set_xlabel(r"I ($\mu$A)")
            ax.set_ylabel(r"dV/dI ($\Omega$)")
            ctx.save(fig, "names_check")
            assert "I_{\\mathrm{b}}" in ax.get_xlabel() and "dV/d$I_" in ax.get_ylabel(), (ax.get_xlabel(), ax.get_ylabel())
            assert N.load(db_path)["run_labels"] == {1: "樣品 A"}
            return f"批次圖的軸標籤：{ax.get_xlabel()}、{ax.get_ylabel()}"
        finally:
            M.CUSTOM_SYMBOLS.clear()
            if old is None:
                os.remove(path)
            else:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(old)
    rep.check("批次分析套用介面的軸名稱", names)


def _png_size(path):
    import struct
    with open(path, "rb") as f:
        head = f.read(24)
    return struct.unpack(">II", head[16:24])


STARTUP_SCRIPT = r"""
import os, sys, time, faulthandler, json
faulthandler.dump_traceback_later(float(os.environ["LTA_STARTUP_LIMIT"]), exit=True)
import tkinter as tk
from lta.gui import launcher
t0 = time.time()
_orig = tk.Misc.mainloop
def _ml(self, n=0):
    print(f"MAINLOOP {time.time() - t0:.1f}s", flush=True)
    def bye():
        kids = [w for w in self.winfo_children() if isinstance(w, tk.Toplevel)]
        print("TOPLEVELS", [w.title() for w in kids], flush=True)
        self.destroy()
    self.after(int(os.environ.get("LTA_STARTUP_STAY", "4000")), bye)
    _orig(self, n)
tk.Misc.mainloop = _ml
code = launcher.main(sys.argv[1])
print("EXIT", code, flush=True)
"""


def run_startup(db_path, runs, rep, tmp):
    """真正的啟動流程（啟動畫面 → 主視窗）：像使用者剛更新完（會跳「這版新增了什麼」）、上次停在 2D 微分色圖。
    卡住超過時間就印出每個執行緒停在哪裡（CI 的記錄看得到）。"""
    import subprocess

    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    probe = subprocess.run([sys.executable, "-c", "import tkinter; tkinter.Tk().destroy()"], cwd=root_dir,
                           capture_output=True, text=True, timeout=60)
    if probe.returncode != 0:
        rep.log("  - 略過真正的啟動流程測試（這個 Python 沒有可以開視窗的 Tk）")
        return

    def go():
        local = os.path.join(tmp, "startup_local")
        os.makedirs(os.path.join(local, "LowTempAnalysis"), exist_ok=True)
        with open(os.path.join(local, "LowTempAnalysis", "gui_settings.json"), "w", encoding="utf-8") as f:
            json.dump({"last_seen_version": "2.0.0", "auto_update_check": False}, f)
        gui_dir = os.path.join(os.path.dirname(db_path), "01 Figure", "gui")      # 上次停在 2D 微分色圖、選了一筆
        os.makedirs(gui_dir, exist_ok=True)
        with open(os.path.join(gui_dir, "per_run_settings.json"), "w", encoding="utf-8") as f:
            json.dump({os.path.basename(db_path): {"__view__": {
                "category": "2D", "cond": {"2D": "field"}, "probe": "4",
                "current": {"2D": "色圖（微分 dZ/dF）+ 點擊切線"},
                "sel": {"2D": list(runs["map"]), "1D": list(runs["iv"][:3])}}}}, f, ensure_ascii=False)
        env = dict(os.environ, LOCALAPPDATA=local, LTA_STARTUP_LIMIT="60", PYTHONIOENCODING="utf-8")
        env.pop("LTA_SELFTEST", None)
        t0 = time.time()
        r = subprocess.run([sys.executable, "-c", STARTUP_SCRIPT, db_path], cwd=root_dir, env=env,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        out = (r.stdout or "") + (r.stderr or "")
        if "MAINLOOP" not in out:
            raise RuntimeError(f"啟動畫面沒有關掉（{time.time() - t0:.0f} s，結束碼 {r.returncode}）：\n{out[-6000:]}")
        if "EXIT 0" not in out:
            raise RuntimeError(f"主視窗沒有正常結束：\n{out[-4000:]}")
        line = next(l for l in out.splitlines() if l.startswith("MAINLOOP"))
        tops = next((l for l in out.splitlines() if l.startswith("TOPLEVELS")), "")
        if "這版新增了什麼" not in tops:
            raise RuntimeError(f"主視窗出現後沒有跳出「這版新增了什麼」：{tops}\n{out[-3000:]}")
        return f"{line.split()[1]} 就進到主視窗；{tops}"
    rep.check("真正的啟動流程（啟動畫面 → 主視窗）", go)


def _dialog_fits(root, win, sf, btns, name):
    """對話框：可以調大小、一開始就包住內容（不超過螢幕）、拖到很小時按鈕還在最下面看得到、內容可以捲動。"""
    root.update()
    assert win.resizable() in ((True, True), (1, 1)), f"{name}視窗不能調大小"
    h0 = win.winfo_height()
    assert h0 <= win.winfo_screenheight() * 0.9 + 2, f"{name}視窗比螢幕還高"
    need = sf.body.winfo_reqheight()
    assert sf.canvas.winfo_height() + 4 >= min(need, int(win.winfo_screenheight() * 0.88) - 80), \
        f"{name}視窗一開始就要包住內容（{sf.canvas.winfo_height()} < {need}）"
    win.geometry(f"{max(win.winfo_width(), 200)}x{max(need // 2, 120)}")
    for _ in range(4):
        root.update()
    if btns is None:
        btns = next((w for w in win.pack_slaves() if w is not sf), None)
    assert btns is not None and btns.winfo_ismapped(), f"{name}視窗變小時按鈕不見了"
    assert btns.winfo_y() + btns.winfo_height() <= win.winfo_height() + 1, f"{name}視窗變小時按鈕被切掉"
    top_, bot_ = sf.canvas.yview()
    assert bot_ < 1.0, f"{name}視窗變小時內容不能捲動（{top_}, {bot_}）"


def cursor_end_problems(root, top=None):
    """點進每一個可以打字的輸入框（Entry / ttk.Entry / Spinbox / 可以打字的 Combobox）：游標要在文字最後、沒有全選。
    回傳 (檢查了幾個, 問題清單)。值不改（空的暫時填字、檢查完還原）。"""
    import tkinter as tk
    from .gui.widgets import CURSOR_END_CLASSES
    seen, bad = 0, []

    def walk(w):
        yield w
        for k in w.winfo_children():
            yield from walk(k)
    for w in walk(top or root):
        cls = w.winfo_class()
        if cls not in CURSOR_END_CLASSES or cls == "Text":
            continue
        try:
            if str(w.cget("state")) in ("disabled", "readonly"):
                continue
            before = w.get()
            if not before:
                w.insert(0, "測試文字 123")
            w.icursor(0)
            w.event_generate("<FocusIn>")
            root.update()
            if w.index("insert") != len(w.get()) or w.selection_present():
                bad.append(f"{w}（{cls}）：游標在 {w.index('insert')}／{len(w.get())}")
            if not before:
                w.delete(0, "end")
            seen += 1
        except tk.TclError as e:
            bad.append(f"{w}：{e}")
    return seen, bad


def check_textfit():
    """中文換行（v2.166.0）：英文字、數字和單位不從中間切開，標點不跑到行首，最後一行不會只剩一兩個字，字不會變多變少。"""
    from .core.textfit import _NO_END, _NO_START, clamp_lines, has_wide, is_wide, wrap_lines
    size = lambda t: sum(2 if is_wide(c) else 1 for c in t)      # noqa: E731
    texts = ("把 Fraunhofer 圖案和 100 μA 的資料疊在一起，（例如「1.6 K」）看得比較清楚。",
             "數字欄只能填數字；多個數字用逗號分開（例如 -870, 950）；範圍用 起:終:間隔（例如 -1:-10:1）。",
             "依參數名稱（appl_BG → V_BG、appl_TG → V_TG，其他 → V_g）。設定存在這個資料庫。")
    n = 0
    for t in texts:
        for width in range(22, 90, 3):
            lines = wrap_lines(t, width, size)
            assert max(map(size, lines)) <= width, (width, lines)
            assert "".join(x.replace(" ", "") for x in lines) == t.replace(" ", ""), (width, lines)
            for k, x in enumerate(lines):
                assert not x or k == 0 or x[0] not in _NO_START, (width, lines)
                assert k == len(lines) - 1 or x[-1] not in _NO_END, (width, lines)
            for word in ("Fraunhofer", "100 μA", "appl_BG", "-870"):
                assert word not in t or any(word in x for x in lines), (word, width, lines)
            assert len(lines) < 2 or size(lines[-1]) >= 4, (width, lines)
            n += 1
    assert wrap_lines("English only text stays", 100, size) == ["English only text stays"] and not has_wide("abc μA")
    got, cut = clamp_lines(texts[0], 30, 2, size)
    assert cut and got.count("\n") == 1 and got.endswith("…") and max(map(size, got.split("\n"))) <= 30, got
    assert clamp_lines("短的", 30, 2, size) == ("短的", False)
    long_ = "C:/" + "a" * 60
    assert "".join(wrap_lines(long_, 20, size)) == long_, "一整塊比整行寬的（路徑）只好切開，字不能少"
    return f"{n} 種寬度：不切開英文字和數字、標點不在行首、最後一行不落單；放不下加「…」"


def check_devices():
    """一個資料庫好幾個樣品（v2.166.0）：共用接點的算同一個樣品；數值（V_0.1、I_1e-9）不能當成接點。"""
    from .core import devices as DV
    assert DV.wiring(f"IV_{CONTACTS}, T_1.6K") == ("I 1–4 · V 2–3", frozenset({1, 2, 3, 4}))
    assert DV.wiring("VI_I_20, V_46, T_2K")[1] == {20, 46} and DV.wiring("IV_I-_4, V-_3, V+_2, I+_1")[0] == "I 1–4 · V 2–3"
    for text in ("V_0.1, I_1e-9", "gate V_BG, I_5", "", None, "appl_V_3V"):
        assert DV.wiring(text) == ("", frozenset()), (text, DV.wiring(text))
    four = lambda a, b, c, d: f"IV_I+_{a}, V+_{b}, V-_{c}, I-_{d}, T_1.6K"      # noqa: E731
    pairs = [(1, four(1, 2, 3, 4)), (2, four(11, 12, 13, 14)), (3, "沒有寫接點"), (4, four(5, 6, 7, 8)), (5, four(3, 4, 5, 6)), (6, four(12, 13, 14, 15))]
    devs, loose = DV.split(pairs)
    assert [d.runs for d in devs] == [[1, 4, 5], [2, 6]] and loose == [3], ("run 5 把 1–4 和 5–8 接起來", [d.runs for d in devs], loose)
    assert [DV.pins_text(d.pins) for d in devs] == ["1–8", "11–15"] and devs[0].first == 1
    assert DV.pins_text({1, 2, 3, 4, 7, 9, 10}) == "1–4、7、9、10" and [DV.letter(k) for k in (0, 25, 26)] == ["A", "Z", "AA"]
    rng = np.random.default_rng(0)
    many = [(k, four(*(int(v) + 30 * (k % 4) for v in rng.integers(1, 20, 4)))) for k in range(1, 1201)]
    t = time.perf_counter()
    devs, _l = DV.split(many)
    ms = (time.perf_counter() - t) * 1e3
    assert len(devs) == 4 and sum(len(d.runs) for d in devs) + len(_l) == 1200 and ms < 200, (len(devs), ms)
    return f"共用接點的是同一個、數值不當接點；1200 筆分成 4 個樣品 {ms:.0f} ms"


def check_dark_marks():
    """v2.166.0：深色版面——每個功能畫一次，黑色、深灰的擬合線、點、字要看得到；存圖（白底）用原本的顏色；自己設的顏色不動。"""
    import matplotlib
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.colors import to_hex, to_rgba
    from matplotlib.figure import Figure
    from .core import registry as RG
    from .core.db import QDB
    from .gui import darkfig as DF, theme as T
    from .gui.colors import contrast
    hexa = lambda c: to_hex(to_rgba(c)[:3])      # noqa: E731

    def poor(fig):
        """[哪裡看不到]（線、字；色圖上的不算）。"""
        out = []
        for ax in fig.axes:
            if getattr(ax, "name", "") == "3d" or DF._on_map(ax):
                continue
            for ln in ax.lines:
                if (str(ln.get_linestyle()) not in ("None", "none", "", " ") or str(ln.get_marker()) not in ("None", "none", "", " ")) \
                        and contrast(hexa(ln.get_color()), bg) < DF.NEED and hexa(ln.get_color()) != bg:
                    out.append(f"線 {hexa(ln.get_color())}")
            for t in ax.texts:
                box = t.get_bbox_patch()
                if t.get_text() and (contrast(hexa(t.get_color()), bg) < DF.NEED if box is None else DF._is_light(box.get_facecolor()) and DF._is_light(t.get_color())):
                    out.append(f"字 {t.get_text()[:12]}")
        return out
    d, was = TMP.mkdtemp("lta_dark_"), T.DARK
    n = fixed = 0
    before = set()
    try:
        path = os.path.join(d, "d.db")
        make_db(path, seed=3)
        db = QDB(path)
        with matplotlib.rc_context():
            T.DARK = True
            T.apply_mpl_style()
            bg = hexa(T.PLOT_DARK["bg"])
            for cat, lst in RG.load_analyses().items():
                for a in lst:
                    ids = [r.run_id for r in db.runs() if a.accepts(r) and (cat == "1D") == (len(r.setpoints) == 1)][:4 if a.multi else 1]
                    if not ids:
                        continue
                    items = [RG.Item(db.load(r), f"run {r}", T.PLOT_CYCLE[k % len(T.PLOT_CYCLE)]) for k, r in enumerate(ids)]
                    p_ = RG.defaults_for(a, items)
                    p_.update({k: v for k, v in overrides(a).items() if k in p_})
                    fig = Figure(figsize=(8, 5))
                    FigureCanvasAgg(fig)
                    try:
                        if a.compute is not None:
                            p_ = dict(p_, _data=a.compute(items, dict(p_), lambda *x: None))
                        a.func(fig, items, p_)
                    except ValueError:
                        continue
                    n += 1
                    if poor(fig):
                        before.add(a.name)
                    lines = [ln for ax in fig.axes for ln in ax.lines]
                    raw = [(ln.get_color(), ln.get_markerfacecolor()) for ln in lines]
                    fixed += DF.darken(fig, [it.color for it in items])
                    lit = [(ln.get_color(), ln.get_markerfacecolor()) for ln in lines]
                    assert not poor(fig), (a.name, poor(fig))
                    assert DF.darken(fig, [it.color for it in items]) == 0, (a.name, "第二次不該再改（會一直重畫）")
                    with DF.light_export(fig):
                        assert [(ln.get_color(), ln.get_markerfacecolor()) for ln in lines] == raw, (a.name, "存圖要用原本的顏色")
                        assert DF.darken(fig) == 0, "存圖途中不要又調亮"
                    assert [(ln.get_color(), ln.get_markerfacecolor()) for ln in lines] == lit, (a.name, "存完要換回來")
            fig = Figure()
            ax = fig.add_subplot(111)
            mine, = ax.plot([0, 1], [0, 1], color="#101010")
            hollow, = ax.plot([0, 1], [1, 0], "o", mfc="white", mec="black")
            box = ax.text(0.5, 0.5, "讀值", bbox=dict(fc="white", ec="gray"))
            DF.darken(fig, ["#101010"])
            assert mine.get_color() == "#101010", "自己設的顏色不動"
            assert hexa(hollow.get_markerfacecolor()) == bg and contrast(hexa(hollow.get_markeredgecolor()), bg) > DF.NEED, "空心的點：填底色、邊看得到"
            assert not DF._is_light(box.get_bbox_patch().get_facecolor()), "白底亮字的框要換成深底"
            T.DARK = False
            assert DF.darken(fig) == 0, "淺色版面什麼都不做"
        assert n >= 30 and before, (n, before)
    finally:
        T.DARK = was
        TMP.remove(d)
    return f"{n} 個功能；{len(before)} 個以前有看不到的線或字（{'、'.join(sorted(before))[:60]}…），調亮 {fixed} 處；存圖用原本的顏色"


def check_tkgc():
    """Tk 的變數在背景執行緒被回收時不能停下來等主執行緒（v2.166.0）：主執行緒那時在等背景執行緒手上的鎖，兩邊就互等卡死。"""
    import threading
    try:
        import tkinter as tk
        root = tk.Tk()
    except Exception as e:
        return f"（跳過：這台電腦沒有可用的 Tk：{e}）"
    from .gui import tkgc, widgets as W, winlook as WL
    try:
        root.withdraw()
        tkgc.install()
        assert not tkgc.install(), "可以重複呼叫，只換一次"
        tkgc.drain(10 ** 6)
        box = [tk.StringVar(root, "x"), tk.PhotoImage(master=root, width=2, height=2)]
        names = str(box[0]), str(box[1])
        th = threading.Thread(target=box.clear)                      # 最後一個參照在背景執行緒放掉 → 在那裡回收
        t = time.monotonic()
        th.start()
        th.join(5)
        dt = time.monotonic() - t
        assert not th.is_alive() and dt < 0.5, ("背景執行緒不能等主執行緒", dt)
        assert len(tkgc.LEFT) == 2 and root.tk.getboolean(root.tk.call("info", "exists", names[0])), len(tkgc.LEFT)
        assert tkgc.drain() == 2 and not tkgc.LEFT
        assert not root.tk.getboolean(root.tk.call("info", "exists", names[0])) and names[1] not in root.tk.splitlist(root.tk.call("image", "names"))
        # 交給 Tk 的函式名字不重複：關掉的元件留下的計時器，不會叫到後來才建的元件
        W.install_unique_callbacks()
        assert not W.install_unique_callbacks()
        seen, hit = set(), []
        for k in range(300):
            f = tk.Frame(root)
            f.after(1, lambda: hit.append("留下的計時器"))
            seen.update(f._tclCommands)
            f.destroy()
        assert len(seen) == 300, ("名字重複了", len(seen))
        end = time.monotonic() + 0.05
        while time.monotonic() < end:
            root.update()
        assert not hit
        # 標題列的顏色：Windows 的 COLORREF 是藍綠紅；不是 Windows 就不動
        assert WL._ref("#123456") == 0x563412 and len(WL.wanted()) == 3 and (sys.platform == "win32" or WL.paint(root) == "")
    finally:
        root.destroy()
    return f"背景回收 {dt * 1000:.0f} ms 就回來、主執行緒再刪；計時器的名字不重複"


_JOBS = ("_plot_job", "_compute_job", "_layout_job", "_relayout_job", "_restyle_job", "_bars_job", "_tier_job", "_fit_fix_job", "_open_card_job", "_grow_job", "_size_job")


def gui_settle(app, root, limit=20):
    """排好隊的事（換大小、重新排版、按鈕換行、補畫）都做完，圖也跟上畫布的大小。電腦在忙的時候要等久一點，不能只算次數。
    雲端 Windows 3.9（2026-12-27）：只等「畫布換大小」那一件，下一圈又排了一次，圖比畫布矮 33 px。"""
    t, calm, cv = time.time(), 0, app.canvas.get_tk_widget()
    while calm < 6:
        if time.time() - t > limit:
            raise TimeoutError(("畫面一直排不好", {k: getattr(app, k, None) for k in _JOBS if getattr(app, k, None) is not None}, app.fig.bbox.height, cv.winfo_height()))
        root.update()
        app._poll_queue()
        busy = any(getattr(app, k, None) is not None for k in _JOBS) or getattr(app.canvas, "_resize_job", None) or getattr(app.canvas, "_idle_draw_id", None)
        calm = 0 if busy or abs(app.fig.bbox.height - cv.winfo_height()) >= 3 else calm + 1
        time.sleep(0.008)


def run_gui_looks(rep, timeout=60):
    """v2.166.0：介面檢查一遍之後改的地方，另外開一個視窗看——樣品那一列、工具列排成一列、第一張圖連 X 軸看得到、
    曲線旁的字在框裡、畫不出來那一頁、動態島不蓋標題、中文換行、小視窗的按鈕看得到。"""
    try:
        import tkinter as tk
        from tkinter import ttk
        root = tk.Tk()
    except Exception as e:
        rep.log(f"  - 略過版面的視窗測試（這台電腦沒有可用的 Tk：{e}）")
        return
    root.withdraw()

    def go():
        from .core.textfit import _NO_START
        from .gui import device_ui as DU, theme as T, wrapfix as WF
        from .gui.app import App, prepare
        from .gui.widgets import text_width
        gc.collect()
        d = TMP.mkdtemp("lta_looks_")
        path = os.path.join(d, "two_samples.db")
        I = np.linspace(-1e-6, 1e-6, 81)

        def more(add, rng):                                      # 第二個樣品：21–24、23–26（共用 23、24 → 同一個）；第三個只有兩筆（不列）
            spec = [("appl_current", "A", []), ("meas_voltage_K2", "V", ["appl_current"])]
            iv = lambda p, k: add("IV", f"IV_I+_{p}, V+_{p + 1}, V-_{p + 2}, I-_{p + 3}, T_{1.5 + 0.05 * k:.2f}K", spec,      # noqa: E731
                                  ["appl_current", "meas_voltage_K2"], np.column_stack([I, 800 * I]))
            return {"b": [iv(21, k) for k in range(4)], "b2": [iv(23, k) for k in range(3)], "c": [iv(41, k) for k in range(2)]}
        runs = make_db(path, seed=5, extra=more)
        prepare(root)
        try:
            root.attributes("-alpha", 0.0)
        except Exception:
            pass
        SW0 = root.winfo_screenwidth() - 40
        W0, H0 = min(T.px(1400), SW0), min(T.px(900), root.winfo_screenheight() - 80)      # 雲端的螢幕只有 1024×768：Windows 會自己把視窗縮小；螢幕縮放 125%、150% 時視窗也要跟著大
        big = W0 >= T.px(1400)
        root.geometry(f"{W0}x{H0}+20+20")
        root.deiconify()
        app = None

        def pump(ok=lambda: True, what="", limit=timeout, extra=6):
            t = time.time()
            while not ok():
                if time.time() - t > limit:
                    raise TimeoutError(what)
                root.update()
                app._poll_queue()
                time.sleep(0.01)
            for _ in range(extra):
                root.update()
                app._poll_queue()
                time.sleep(0.004)

        def drawn(ids=None, kind=None, name=None):
            if kind:
                app.kind_bar.select(kind)
                pump()
            if name:
                app.features.select(name)
            if ids:
                app.tree.selection_set([str(i) for i in ids])
                app._on_select()
            pump(lambda: app._plot_job is None and app._compute_job is None, "畫圖", extra=14)
            settle()

        def settle():
            gui_settle(app, root)
        lost, real_bind = [], tk.Misc._bind

        def watch_bind(self, what, sequence, func, add, needcleanup=1):
            if sequence and callable(func) and not add and "%#" in str(self.tk.call(what + (sequence,))):
                lost.append((str(self)[-50:], sequence, traceback.extract_stack(limit=3)[0].name))
            return real_bind(self, what, sequence, func, add, needcleanup)
        try:
            tk.Misc._bind = watch_bind
            app = App(root, path)
            app.gui_settings["auto_update_check"] = False
            pump(lambda: app.db is not None and app.tree.get_children(), "開檔")
            app._small_screen = lambda: False                     # 雲端的螢幕很矮：這裡要看一般螢幕的樣子
            app.kind_bar.select("1D")
            DU.refresh(app)
            pump()
            tk.Misc._bind = real_bind
            assert not lost, ("同一個按鍵 / 滑鼠動作綁了兩次，後面那次把前面的蓋掉（要加 add=\"+\"）", len(lost), lost[:4])
            # ① 樣品那一列：兩個以上（每個至少三筆）才出現；點一下只看那一個，工具列的 🏷 換成主色
            assert app._dev_bar.winfo_manager() == "pack", "有兩個樣品：要有那一列"
            devs, where, loose = DU.index(app)
            kb, kc = where[runs["b"][0]], where[runs["c"][0]]
            assert where[runs["b2"][0]] == kb != where[runs["iv"][0]], "共用接點 23、24 → 同一個樣品"
            assert kb in app._dev_chips and kc not in app._dev_chips and "all" in app._dev_chips, "只有兩筆的不列"
            alln = len(app.tree.get_children())
            app._dev_chips[kb].event_generate("<Button-1>")
            pump()
            ids = {int(i) for i in app.tree.get_children()}
            assert ids == set(runs["b"] + runs["b2"]) and len(ids) < alln, sorted(ids)
            assert "接點 21–26" in app.status_var.get() and str(app._group_btn.cget("style")) == "SmallAccent.TButton", app.status_var.get()
            DU.rename(app, kb, "NbSe2 #3")
            pump()
            assert "NbSe2 #3" in app._dev_chips[kb].cget("text") and DU.title(app, kb) == "NbSe2 #3"
            app._save_per_run(wait=True)
            with open(app._per_run_path(), encoding="utf-8") as h:
                assert "NbSe2 #3" in h.read(), "名字要記得住"
            app.set_group_filter(("wire", devs[kb].first, "I 21–24 · V 22–23"))
            assert {int(i) for i in app.tree.get_children()} == set(runs["b"]), "只看一種接法"
            menu = app.group_menu_build()
            labels = [menu.entrycget(i, "label") for i in range(menu.index("end") + 1) if menu.type(i) != "separator"]
            assert any("NbSe2 #3" in x for x in labels) and any(x.startswith("接法") for x in labels), labels
            menu.destroy()
            pump()
            app._dev_chips["all"].event_generate("<Button-1>")
            pump()
            assert len(app.tree.get_children()) == alln and str(app._group_btn.cget("style")) == "Small.TButton"
            app._small_screen = lambda: True                      # 小螢幕：那一列讓給清單，從 🏷 選
            DU.refresh(app)
            assert not app._dev_bar.winfo_manager()
            app._small_screen = lambda: False
            DU.refresh(app)
            # ② 工具列：寬度不同時自己換短的字；能排成一列就一列，換幾次都一樣（不會改來改去）
            drawn(runs["iv"], "1D", "曲線（IV / VI）")
            tiers = {}
            for w in [min(T.px(v), SW0) for v in (1720, 1500, 1400, 1300, 1200, 1100)] if big else (W0, W0 - T.px(60), W0 - T.px(120)):
                root.geometry(f"{w}x{H0}+20+20")
                pump(extra=30)
                settle()
                a_, b_ = app._row_tier_now(), app._row_tier
                assert a_ == b_, ("算出來和現在用的要一樣", w, a_, b_)
                assert app.icon_where("copy") == ("out" if app._icons_tight() else "bar"), (w, a_)
                own = [g for g, _r in app._icon_row.groups if not getattr(g, "_lta_inline", False) and g.pack_slaves()]
                need = app._icon_row.gap + sum(int(g.winfo_reqwidth()) + app._icon_row.gap for g in own)
                rows = len({int(g.winfo_y()) // T.px(20) for g in own if g.winfo_ismapped()})
                assert need > app._icon_row.winfo_width() or rows == 1, ("放得下就要是一列", w, need, app._icon_row.winfo_width(), rows)
                tiers[w] = (a_, rows)
            root.geometry(f"{W0}x{H0}+20+20")
            pump(extra=30)
            # ③ 曲線旁標溫度：最後一個字整個在框裡
            app.gui_settings["end_labels"] = True
            try:
                app.endlab_var.set(True)
                app.gen_vars["offset"].set("自動")
                drawn(runs["iv"][:5])
                app.plot()
                drawn()
                ax = app.fig.axes[0]
                notes = [t for t in ax.texts if getattr(t, "lta_endlabel", False)]
                r = app.canvas.get_renderer()
                assert not notes or max(t.get_window_extent(r).x1 for t in notes) <= ax.get_window_extent(r).x1 + 1, "字不能壓在框線上"
                n_end = len(notes)
            finally:
                app.gui_settings["end_labels"] = False
                app.endlab_var.set(False)
                app.gen_vars["offset"].set("")
            # ④ 2D：上下排的第一張，連 X 軸名稱一起在看得到的範圍裡；軸名稱、色條名稱沒有超出圖
            drawn(runs["map"], "2D:field", "色圖（微分 dZ/dF）+ 點擊切線")
            pump(extra=20)
            settle()
            assert not app._label_cut(), "軸名稱、色條名稱要整個在圖裡"
            if app._auto_stacked:
                r, H, seen = app.canvas.get_renderer(), app.fig.bbox.height, app.plot_host.winfo_height()
                first = app.fig.axes[0]
                low = H - first.xaxis.label.get_window_extent(r).y0
                top_ = app.fig._suptitle.get_window_extent(r).height if getattr(app.fig, "_suptitle", None) is not None else 0      # 每張至少 210：畫面比這個還矮就一定要捲
                assert first.xaxis.label.get_text() and (low <= seen + 2 or seen < T.px(210) + top_ + T.px(24)), ("第一張的 X 軸要不用捲就看得到", low, seen)
            # ⑤ 畫不出來：用中文說是哪一格；上面「多張圖」的開關收起來；標題和內文不疊在一起
            drawn(runs["iv"], "1D", "電阻 R（直線擬合）vs T")
            a = app.current["1D"]
            key = a.params[0].key
            app.param_vars[a.store_key][key].set("abc")
            app.plot()
            drawn()
            say = app.status_var.get()
            assert say.startswith("畫不出來：「") and "填的是「abc」" in say and "could not convert" not in say, say
            assert "could not convert" not in app.island.text and app._strip_flow is None, app.island.text
            r = app.canvas.get_renderer()
            b1, b2 = (t.get_window_extent(r) for t in app.fig.texts[:2])
            assert b1.y0 >= b2.y1 - 1 and b1.x0 > 0 and b2.x1 < app.fig.bbox.width, "標題在內文上面、都在圖裡"
            app.param_vars[a.store_key][key].set("")
            # ⑥ 動態島：標題多長都不蓋住（放右邊、小字那一列，或蓋在右上角的小標籤上）
            for kind, name, ids_ in (("1D", "曲線（IV / VI）", runs["iv"]), ("2D:dualgate", "雙閘極色圖（V_b × V_t → 載子濃度 n、位移場 D）", runs["dual"])):
                drawn(ids_, kind, name)
                for w in (T.px(1400), T.px(1150)) if big else (W0, W0 - T.px(80)):
                    root.geometry(f"{w}x{H0}+20+20")
                    pump(extra=20)
                    app.status("已存圖：一個很長很長的檔名_dVdI_vs_B_1.6K.png", "ok")      # 故意不等標題列排好：出現之後 0.25 秒會再看一次位置
                    pump(extra=12)
                    pump(lambda: app.island._later_job is None and app.island._move_job is None, "動態島再看一次位置", limit=5)
                    cv, lab = app.island.cv, app.plot_title
                    x1 = lab.winfo_rootx() + max(text_width(lab.cget("font"), x) for x in str(lab.cget("text")).split("\n"))
                    over = cv.winfo_rootx() < min(x1, lab.winfo_rootx() + lab.winfo_width()) - 2 and cv.winfo_rooty() < lab.winfo_rooty() + lab.winfo_height() - T.px(3)
                    assert app.island.text, ("沒有顯示訊息", w, name, app.island.state(), app.status_var.get())
                    assert not over, ("蓋住標題了", w, name, app.island.text, app.island._at, app._island_free())
                    app.island._msg_done()
            root.geometry(f"{W0}x{H0}+20+20")
            pump(extra=12)
            # 圖那一欄拉到非常窄（只放得下「…」）：不展開，也不蓋住標題
            real_free = app.island.free
            app.island.free = lambda: ([], (T.px(40), T.px(97), T.px(32), T.px(130)))
            try:
                app.status("已存圖：很長很長的檔名.png", "ok")
                assert app.island.text == "" and app.island._at == (0.5, 0, None) and "很長很長" in app.status_var.get(), (app.island.text, app.island._at)
            finally:
                app.island.free = real_free
                app.island._msg_done()
            # ⑦ 中文換行：畫面上的字分好行、程式讀到的還是原本那一段；換寬度會重新分
            raw = "把 Fraunhofer 圖案和 100 μA 的資料疊在一起，（例如 1.6 K）看得比較清楚，滑鼠停著看完整的說明。"
            win = tk.Toplevel(root)
            for cls in (tk.Label, ttk.Label):
                lb = cls(win, text=raw, wraplength=T.px(170), font=T.font(9))
                lb.pack()
                root.update()
                lines = WF.shown(lb).split("\n")
                assert lb.cget("text") == lb["text"] == raw and len(lines) > 2, lines
                assert all(x[0] not in _NO_START for x in lines) and any("Fraunhofer" in x for x in lines) and any("100 μA" in x for x in lines), lines
                assert int(lb.winfo_reqheight()) >= len(lines) * 10 and int(lb.winfo_reqwidth()) <= T.px(170) + 12
                lb.configure(wraplength=T.px(3000))
                assert WF.shown(lb) == raw, WF.shown(lb)
            # 先有字、後來才知道要多寬（視窗拉開的時候設）：一樣要照排版的規矩分，Tk 不能自己又斷一次
            for cls in (tk.Label, ttk.Label):
                for w_ in range(180, 700, 47):
                    lb = cls(win, text=raw, font=T.font(9))
                    lb.pack()
                    lb.configure(wraplength=w_)
                    root.update_idletasks()
                    k_, h_ = WF.shown(lb).count("\n") + 1, int(lb.winfo_reqheight())
                    lb.configure(wraplength=0)
                    lb.configure(text="\n".join("中" * k_))
                    root.update_idletasks()
                    assert k_ == 1 or WF.shown(lb) != raw
                    assert h_ <= int(lb.winfo_reqheight()) + 2, ("Tk 自己又斷了一次", w_, k_, h_, int(lb.winfo_reqheight()))
                    lb.destroy()
            assert str(win.cget("bg")) == T.CARD, "沒指定底色的視窗用卡片的底色"
            win.destroy()
            # ⑧ 流程範本的小視窗：下面那一排按鈕整個看得到
            from .gui import guide as G
            flow = G.FlowGuide(app, "Ic vs T 完整流程")
            for k in (0, 1, 2):
                flow.go(k)
                pump(extra=20)
                bottom = flow.win.winfo_rooty() + flow.win.winfo_height()
                btns = [w for w in _walk_widgets(flow.win) if w.winfo_class() in ("TButton", "Button") and w.winfo_ismapped()]
                assert btns and all(b.winfo_rooty() + b.winfo_height() <= bottom + 1 for b in btns), ("按鈕被切掉", k)
            flow.win.destroy()
            assert "Ltas.slider" in str(ttk.Style(root).layout("Horizontal.TScale"))
            # ⑨ 放不下的勾選會換行（讀到的字不變）；下拉選單的清單比格子寬；空的清單說為什麼是空的
            from .gui.widgets import WrapCheck, empty_note, install_wide_combo
            win = tk.Toplevel(root)
            long_ = "關掉這個選項的話，已經算好的結果還是會留著，只是不再自動更新（要更新按一下上面的「重新分析」）"
            ck = WrapCheck(win, text=long_, wraplength=T.px(240))
            ck.pack()
            root.update()
            assert ck.cget("text") == ck["text"] == long_ and int(ck.winfo_reqwidth()) <= T.px(240) + 6, ck.winfo_reqwidth()
            tall = int(ck.winfo_reqheight())
            ck.configure(wraplength=T.px(2000))
            root.update_idletasks()
            assert int(ck.winfo_reqheight()) < tall and ck.cget("text") == long_, "寬度夠就回到一行"
            assert install_wide_combo(root)
            wide = {}
            for name, vals in (("長", ["自動", "扣掉熱擾動（圓的轉折也算得出沒有熱擾動的 Ic）"]), ("短", ["自動", "開", "關"])):
                cb = ttk.Combobox(win, values=vals, state="readonly", width=10)
                cb.pack()
                root.update()
                pop = str(root.tk.call("ttk::combobox::PopdownWindow", cb))
                root.tk.call("ttk::combobox::ConfigureListbox", cb)
                root.update_idletasks()
                # 不真的打開（會搶滑鼠）：看它要把清單放多寬——最後一次 wm geometry
                root.tk.eval("rename wm _lta_wm; proc wm {args} { if {[lindex $args 0] eq {geometry} && [llength $args] == 3} { set ::_lta_geo [lindex $args 2] }; uplevel 1 [list _lta_wm {*}$args] }")
                try:
                    root.tk.call("ttk::combobox::PlacePopdown", cb, pop)
                finally:
                    root.tk.eval("rename wm {}; rename _lta_wm wm")
                wide[name] = (int(str(root.tk.eval("set ::_lta_geo")).split("x")[0]), int(cb.winfo_width()),
                              max(int(root.tk.call("font", "measure", root.tk.call(pop + ".f.l", "cget", "-font"), v)) for v in vals))
            assert wide["長"][0] >= wide["長"][2] and wide["長"][0] > wide["長"][1] and wide["短"][0] <= wide["短"][1] + 1, wide
            tr = ttk.Treeview(win, columns=("a",), show="headings", height=4)
            tr.pack()
            assert empty_note(tr, "還沒有：先存一張圖") and tr._lta_empty.winfo_manager() == "place"
            tr.insert("", "end", values=("x",))
            assert not empty_note(tr, "還沒有：先存一張圖") and not tr._lta_empty.winfo_manager(), "有東西就收起來"
            win.destroy()
            # ⑩ 有很多按鈕的視窗：按鈕整個看得到（以前被清單擠出去、切掉一半）
            app.kind_bar.select("1D")
            drawn(runs["iv"], "1D", "曲線（IV / VI）")
            seen_ = {}
            for name, op in (("數值表", app.open_value_table), ("資料庫", app.open_library)):
                before = {w for w in root.winfo_children() if w.winfo_class() == "Toplevel"}
                op()
                pump(extra=30)
                tops = [w for w in root.winfo_children() if w.winfo_class() == "Toplevel" and w not in before and w.winfo_ismapped() and not w.overrideredirect()]
                assert tops, name
                for w_ in tops:
                    root.update()
                    X, Y, W, H = w_.winfo_rootx(), w_.winfo_rooty(), w_.winfo_width(), w_.winfo_height()
                    btns = [b for b in _walk_widgets(w_) if b.winfo_class() == "TButton" and b.winfo_ismapped()]
                    cut = [str(b.cget("text")) for b in btns if b.winfo_rootx() + b.winfo_width() > X + W + 1 or b.winfo_rooty() + b.winfo_height() > Y + H + 1
                           or b.winfo_height() < b.winfo_reqheight() - 2]
                    assert btns and not cut, (name, cut, (W, H))
                    seen_[name] = len(btns)
                    w_.destroy()
                pump()
            # ⑪ 點一下馬上畫：單獨點一下不先等；連續選的時候只畫最後那一次；背景在做事時勤一點看有沒有好了
            waits, real_sched = [], app._schedule_plot
            app._schedule_plot = lambda delay=300: (waits.append(delay), real_sched(delay))[1]
            try:
                for gap in (0.35, 0.0, 0.0):
                    pump(lambda: app._plot_job is None and app._compute_job is None, "畫圖")
                    time.sleep(gap)
                    app._on_select()
                app._nav_fast = True
                app._on_select()
            finally:
                app.__dict__.pop("_schedule_plot", None)
            assert waits[0] <= 20 and waits[-1] == 120, waits
            pump(lambda: app._plot_job is None and app._compute_job is None, "畫圖", extra=14)
            assert app._poll_wait() == 200
            keep = app._loading if hasattr(app, "_loading") else None
            try:
                app._loading, app._work_t0 = app._compute_gen, time.monotonic()
                a_ = app._poll_wait()
                app._work_t0 -= 1.0
                b_ = app._poll_wait()
                app._work_t0 -= 9.0
                assert (a_, b_, app._poll_wait()) == (8, 20, 60)
            finally:
                app._loading = keep
            # ⑭ 換一筆、按一鍵：圖上面那幾列和圖都留在原地（v2.168.0）。以前每次重畫：那幾列拿掉再放回去、「多張圖」先排成一直條，
            #    圖被推下去又彈回來，整張圖空白 0.3 秒（看 Configure／Unmap：有動過才會收到，和電腦快慢無關）
            maps = [r.run_id for r in app.all_runs if r.is_2d and r.condition == "field" and r.mode == "current_bias"][:2]
            app.set_cards_open(False)
            drawn(maps[:1], "2D:field", "切換電流 Ic vs B（磁場）")
            for one in (maps[1:], maps[:1], maps[1:]):                    # 兩筆都看過：每一種排法都記得了
                drawn(one)
            host, moved, keep_ = app.canvas.get_tk_widget().master, [], list(app._panel_buttons)
            assert len(keep_) >= 2 and app.panel_strip.winfo_manager() == "pack", ("這個功能有好幾張圖", len(keep_))
            rows_ = dict(圖=host, 多張圖=app.panel_strip, 白話那一行=app._plain_bar, 結果那一行=app.compact_row, 一鍵=app._compact_fix, 多張圖的按鈕=keep_[0])
            for nm_, w_ in rows_.items():
                for ev_ in ("<Configure>", "<Unmap>"):
                    w_.bind(ev_, lambda e, nm_=nm_, ev_=ev_, w_=w_: moved.append((nm_, ev_, e.y, e.width, e.height)) if e.widget is w_ else None, add="+")
            place = lambda: {k: str(w.pack_info().get("in")) if w.winfo_manager() == "pack" else "" for k, w in rows_.items()}      # noqa: E731
            low_of = lambda: [i for i, ax in enumerate(app.fig.axes) if ax.get_legend() is not None and getattr(ax.get_legend(), "_lta_under", False)]      # noqa: E731
            pump(extra=20)
            for one in (maps[:1], maps[1:], maps[:1]):
                was_, seen_low = place(), []
                moved.clear()
                cid_ = app.canvas.mpl_connect("draw_event", lambda e, seen_low=seen_low: seen_low.append(low_of()))      # 每次畫到畫面上時圖例在哪裡（量測電腦的 matplotlib 3.5 也有）
                try:
                    drawn(one)
                finally:
                    app.canvas.mpl_disconnect(cid_)
                now_ = place()
                hops = [q for q in moved if q[0] == "圖" and q[1] == "<Configure>"]              # 這一筆的字比較長、多一行：直接到新的大小（一次），不能推下去又彈回來
                gone = [q for q in moved if q[1] == "<Unmap>" and was_[q[0]] and was_[q[0]] == now_[q[0]]]
                assert len(hops) <= 1 and not gone, ("換一筆的時候，圖和上面那幾列不能動來動去", one, hops, gone)
                assert seen_low and seen_low[0] == low_of(), ("圖例第一次畫就放在最後的位置，不要半秒後再跳", seen_low, low_of())
            assert app._panel_buttons == keep_, "同樣幾張圖：「多張圖」的按鈕留著"
            # 按了一鍵：那一排留著，畫好才換字；還沒畫好又按一次不算
            did = []
            app._show_fixes([("甲", lambda: did.append("甲")), ("乙", lambda: did.append("乙"))])
            app._fix_t = 0.0
            app._click_fix(app._fix_list[0][1], "甲")
            app._click_fix(app._fix_list[0][1], "甲")
            assert did == ["甲"] and app._fix_n == 2 and app._compact_fix.winfo_manager() == "pack", (did, app._fix_n)
            drawn()
            app._show_fixes([("丙", lambda: did.append("丙")), ("丁", lambda: did.append("丁"))])
            btn_ = [b for b, _t in app._fix_btns]
            app._show_fixes([("戊", lambda: did.append("戊")), ("己", lambda: did.append("己"))])
            assert [b for b, _t in app._fix_btns] == btn_ and [str(b.cget("text")) for b in btn_] == ["戊", "己"], "同樣幾顆：按鈕留著，只換字"
            btn_[1].invoke()
            assert did == ["甲", "己"], ("動作也要跟著換", did)
            drawn()
            app.set_cards_open(True)
            drawn(maps[1:])
            card_ = [c for c, _l in app._card_labs]
            app._show_cards([(n_, "123 nA") for n_, _v in app._cards_sig])
            assert card_ and [c for c, _l in app._card_labs] == card_ and all(str(l_.cget("text")) == "123 nA" for _c, l_ in app._card_labs) and card_[0]._lta_val == "123 nA", "同樣幾張卡：只換數字"
            app.set_cards_open(False)
            drawn(maps[:1])
            # 程式自己選的：Tk 等一下會再送一次同樣的選取，不能被當成連續點選（會多等 0.15 秒）
            waits2, real_sched = [], app._schedule_plot
            app._schedule_plot = lambda delay=300: (waits2.append(delay), real_sched(delay))[1]
            time.sleep(0.35)
            try:
                app.select_run_ids(maps[1:])
                pump(extra=12)
            finally:
                app.__dict__.pop("_schedule_plot", None)
            assert waits2 and max(waits2) <= 20, waits2
            drawn()
            # 換種類（1D ↔ 2D）：舊的圖留著、直接換成那一筆，起始頁不要先閃一下；真的沒有選資料才出現起始頁
            pages, real_card = [], app._show_db_card
            app._show_db_card = lambda: (pages.append(1), real_card())[1]
            try:
                for one in (runs["iv"][:1], maps[:1]):
                    app.select_run_ids(one)
                    drawn()
                    assert not pages and app.result is not None and [it.run_id for it in app.last_items] == list(one), ("換種類", one, pages)
                (app._view.get("sel") or {}).pop("1D", None)
                app.kind_bar.select("1D")
                assert app.result is None, "舊的結果馬上就不能再用"
                pump(lambda: pages and app._open_card is not None, "沒有選資料：過一下出現起始頁")
            finally:
                app.__dict__.pop("_show_db_card", None)
            drawn(maps[:1], "2D:field")
            assert app._open_card is None
            # 背景的工作很快就好：不要閃一下進度條；久了才顯示
            app._set_busy((0, 2, "準備中…"), soon=True)
            app._set_busy((1, 2, "描線"))
            assert not app.progress_bar.winfo_manager() and app._busy_wait is not None
            app._set_busy(None)
            assert app._busy_wait is None and not app.progress_bar.winfo_manager()
            app._set_busy((0, 2, "準備中…"), soon=True)
            app._set_busy((1, 2, "描線"))
            pump(lambda: app.progress_bar.winfo_manager() == "pack", "等久一點就要顯示進度")
            assert "描線　1/2" in app.progress_lab.cget("text"), app.progress_lab.cget("text")
            app._set_busy(None)
            # ⑬ 軸名稱比那張圖還高（去回差那一小張）：順著軸往裡面移，整個看得到；重新排版時放回中間（v2.167.0）
            drawn(runs["iv"][:1], "1D", "曲線（IV / VI）")
            app.set_params({"hyst": True})
            drawn()
            settle()
            low, lab_ = app.fig.axes[1], app.fig.axes[1].yaxis.label
            text = lab_.get_text()
            ext = lambda: lab_.get_window_extent(app.canvas.get_renderer())      # noqa: E731
            while ext().y0 > -8:
                text += "長"
                lab_.set_text(text)
            if ext().height < app.fig.bbox.height:
                assert app._label_cut() and app._slide_labels() == 1
                app.canvas.draw()
                assert ext().y0 >= 0 and ext().y1 <= app.fig.bbox.height and not app._label_cut(), (ext(), app.fig.bbox.height)
                app._relayout_next()
                assert lab_.get_position()[1] == 0.5, lab_.get_position()
            app.set_params({"hyst": False})
            drawn()
            # ⑫ 換配色：舊的介面留下的快捷鍵、計時、「這一格改了就重畫」都拿掉；按一下按鈕只記一次
            count_ = lambda: sum(str(root.bind(q)).count("%#") for q in root.bind())      # noqa: E731
            n0, tok = count_(), app._btn_actions[0][0]
            for _ in range(2):
                olds = [app.filter_var, app.param_filter_var, *app.style_vars.values(), *app.range_vars.values()]
                assert any(v.trace_info() for v in olds)
                app = app.toggle_dark()
                pump(lambda: app._plot_job is None and app._compute_job is None, "換配色", extra=20)
                assert not any(v.trace_info() for v in olds), "舊的介面還在等這些格子改變（放不掉）"
            assert count_() == n0, ("換配色之後快捷鍵不能越綁越多", n0, count_())
            win, hits = tk.Toplevel(root), []
            lb = tk.Label(win, text=tok)
            lb.pack()
            root.update()
            app.use = hits.append
            try:
                lb.event_generate("<ButtonRelease-1>")
                root.update()
            finally:
                app.__dict__.pop("use", None)
                win.destroy()
            assert len(hits) == 1 and hits[0].startswith("action:"), ("換過配色後，按一下只能記一次", hits)
            return (f"{len(devs)} 個樣品（點一下只看一個、取名字、只看一種接法）；工具列 {tiers}；曲線旁 {n_end} 個字在框裡；"
                    f"第一張圖連 X 軸看得到；畫不出來說得出哪一格；動態島不蓋標題；中文換行；小視窗的按鈕看得到（{seen_}）；下拉清單 {wide['長'][1]} → {wide['長'][0]} px；點一下等 {waits[0]} ms 就畫")
        finally:
            tk.Misc._bind = real_bind
            if app is not None:
                app._gc_back()
                app._release_db()
                app._dead = True
                app._per_run_flush()
            try:
                root.destroy()
            except tk.TclError:
                pass
            TMP.remove(d)
    rep.check("軟體視窗：版面（樣品、工具列、動態島、畫不出來那一頁、中文換行）", go)


def _walk_widgets(w):
    out = [w]
    for c in w.winfo_children():
        out += _walk_widgets(c)
    return out


def run_gui_many(rep, timeout=60):
    """v2.165.0（使用者 2026-12-26「一個好的樣品會量很多筆數據 或是同時會量好幾個樣品…到 400 多筆 這時候 軟體會卡頓」）：
    另外開一個視窗，數「做了幾件事」而不是計時（和電腦快慢無關）：多一筆、多幾點時，工作量不能跟著總筆數變多。"""
    try:
        import tkinter as tk
        root = tk.Tk()
    except Exception as e:
        rep.log(f"  - 略過很多筆的視窗測試（這台電腦沒有可用的 Tk：{e}）")
        return
    root.withdraw()

    def go():
        import threading
        from collections import Counter
        gc.collect()                                          # 前一個視窗（整個介面那一項）留下的先收乾淨
        from .core import db as DB
        from .gui.app import App, prepare
        from .gui.widgets import Tooltip
        d = TMP.mkdtemp("lta_many_")
        path = os.path.join(d, "many.db")
        I = np.linspace(-1e-6, 1e-6, 81)

        def more(add, rng):
            spec = [("appl_current", "A", []), ("meas_voltage_K2", "V", ["appl_current"])]
            return {"many": [add("IV", f"IV_{CONTACTS}, T_{1.5 + 0.05 * k:.2f}K", spec, ["appl_current", "meas_voltage_K2"], np.column_stack([I, 800 * I]))
                             for k in range(60)]}
        make_db(path, seed=11, extra=more)
        prepare(root)
        try:
            root.attributes("-alpha", 0.0)
        except Exception:
            pass
        root.geometry("1400x900+20+20")
        root.deiconify()
        loads, busy, top, real = Counter(), [0], [0], DB.QDB.load

        def load(self, rid):
            bg = threading.current_thread().name == "lta-preload"
            if bg:
                loads[int(rid)] += 1
                busy[0] += 1
                top[0] = max(top[0], busy[0])
            try:
                return real(self, rid)
            finally:
                busy[0] -= bg
        DB.QDB.load = load
        app = live = None

        def pump(ok, what, limit=timeout):
            t = time.time()
            while not ok():
                if time.time() - t > limit:
                    raise TimeoutError(what)
                root.update()
                app._poll_queue()
                time.sleep(0.01)
        try:
            app = App(root, path)
            app.gui_settings["auto_update_check"] = False
            pump(lambda: app.db is not None and app.tree.get_children(), "開檔")
            n = len(app.all_runs)
            pump(lambda: "✓" in str(app.load_chip.cget("text") if hasattr(app.load_chip, "cget") else app.load_chip.get()), "背景讀完")
            assert top[0] <= 1, ("同時只能有一條執行緒在讀", top)
            assert set(loads.values()) <= {1} and len(loads) == n, ("每一筆只讀一次", [i for i, k in loads.items() if k != 1][:5], len(loads), n)
            app.kind_bar.select("1D")
            pump(lambda: len(app.tree.get_children()) > 60, "切到 1D")
            # 數清單做了幾件事
            did = Counter()
            for name in ("insert", "delete", "item"):
                fn = getattr(app.tree, name)
                setattr(app.tree, name, lambda *a, _f=fn, _n=name, **kw: (did.update([_n] if _n != "item" or kw else []), _f(*a, **kw))[1])
            parsed, real_info = [], app.db._info_from
            app.db._info_from = lambda row, counts: (parsed.append(int(row[0])), real_info(row, counts))[1]
            rows = app.tree.get_children()
            app.tree.selection_set(rows[5])
            pump(lambda: app._plot_job is None and app._compute_job is None and str(app.status_var.get()).startswith("完成"), "畫圖")
            app.tree.yview_moveto(0.5)
            root.update()
            view, draws = app.tree.yview(), [0]
            real_plot = app.plot
            app.plot = lambda *a, **k: (draws.__setitem__(0, draws[0] + 1), real_plot(*a, **k))[1]
            live = LiveRun(path, "IV", f"IV_{CONTACTS}, T_1.6K", [("appl_current", "A", []), ("meas_voltage_K2", "V", ["appl_current"])], ["appl_current", "meas_voltage_K2"])
            data = np.column_stack([np.linspace(-1e-6, 1e-6, 200), np.linspace(-1e-6, 1e-6, 200) * 900])

            def look():
                """量測中自動更新看一次（平常每 10 秒），等它做完。"""
                did.clear()
                parsed.clear()
                assert app._live_check(), "沒有開始看"
                pump(lambda: not app._live_busy, "看資料庫")
                for _ in range(5):
                    root.update()
                    app._poll_queue()
            # ① 多一筆（沒有在看它）：清單只插一列、捲到的位置和選取不變、圖不重畫、別的 run 不重新解析
            live.add(data[:50])
            look()
            iid = str(live.id)
            assert app.tree.exists(iid) and len(app.all_runs) == n + 1
            assert did["insert"] == 1 and did["delete"] == 0 and did["item"] <= n // 2 + 6, ("只插新的那一列（隔列的底色會跟著換）", dict(did))
            assert len(parsed) <= 4, ("量完的不用重新解析", len(parsed))
            assert app.tree.selection() == (rows[5],) and abs(app.tree.yview()[0] - view[0]) < 0.05, (app.tree.selection(), view, app.tree.yview())
            assert draws[0] == 0, "沒有在看新的那一筆：不重畫"
            # ② 正在看的那一筆多了 30 點：只改那一列、畫一次、圖上是全部的點；別的列不動
            app.tree.selection_set(iid)
            pump(lambda: app._plot_job is None and app._compute_job is None and app._plotted_ids() == [live.id], "畫新的那一筆")
            draws[0] = 0
            live.add(data[50:80])
            Tooltip.last_user = time.monotonic()                        # 使用者正在動滑鼠：先不要重畫
            look()
            assert did["insert"] == did["delete"] == 0 and did["item"] <= 2, dict(did)
            assert draws[0] == 0 and app._quiet_job is not None, "使用者正在操作：等他停一下再畫"
            Tooltip.last_user = 0.0
            pump(lambda: draws[0] >= 1 and app._plot_job is None and app._compute_job is None, "停手之後畫一次")
            pump(lambda: any(len(np.asarray(l_.get_xdata())) == 80 for ax in app.fig.axes for l_ in ax.lines), "圖上要有 80 點")
            assert draws[0] <= 2, draws
            assert "80" in str(app.tree.item(iid, "values")[2]), app.tree.item(iid, "values")
            # ③ 檔案時間變了、沒有新的點：什麼都不做
            draws[0] = 0
            os.utime(path, (time.time() + 3, time.time() + 3))
            look()
            assert not did and not parsed and draws[0] == 0, (dict(did), parsed)
            # ④ 量完：只有那一列改（不是「正在量」了）
            live.finish()
            look()
            assert did["insert"] == did["delete"] == 0 and did["item"] <= 2 and app.live_run_id() != live.id, (dict(did), app.live_run_id())
            # ⑤ 1D ↔ 2D：功能卡片建過一次就留著，換回來不重建
            for kind in ("2D:field", "1D", "2D:field", "1D"):
                app.kind_bar.select(kind)
                pump(lambda: app._plot_job is None and app._compute_job is None, kind)
            pages = {k: id(p_["frame"]) for k, p_ in app.features._pages.items()}
            for kind in ("2D:field", "1D"):
                app.kind_bar.select(kind)
                pump(lambda: app._plot_job is None and app._compute_job is None, kind)
            assert len(pages) >= 2 and {k: id(p_["frame"]) for k, p_ in app.features._pages.items()} == pages, "換回來要用原本的那一頁"
            assert sum(bool(p_["frame"].winfo_manager()) for p_ in app.features._pages.values()) == 1, "同時只能看到一頁"
            # ⑥ 逐筆設定在背景存：內容沒變不寫；檔案壞了留一份，別的資料庫的設定不能不見
            f = app._per_run_path()
            app._save_per_run(wait=True)
            with open(f, encoding="utf-8") as h:
                j = json.load(h)
            j["別的資料庫.db"] = {"a": {"b": {"1": "2"}}}
            with open(f, "w", encoding="utf-8") as h:
                json.dump(j, h, ensure_ascii=False)
            was = os.stat(f).st_mtime_ns
            app._save_per_run(wait=False)
            app._per_run_flush()
            assert os.stat(f).st_mtime_ns == was, "內容一樣：不寫"
            app.run_marks[live.id] = "star"
            app._save_per_run(wait=False)
            app._per_run_flush()
            with open(f, encoding="utf-8") as h:
                got = json.load(h)
            assert got["別的資料庫.db"] == j["別的資料庫.db"] and "star" in json.dumps(got[os.path.basename(path)], ensure_ascii=False), "別的資料庫的要留著"
            assert not os.path.exists(f + ".tmp")
            with open(f, "w", encoding="utf-8") as h:
                h.write('{"寫到一半')
            app.run_marks.pop(live.id)
            app._save_per_run(wait=False)
            app._per_run_flush()
            with open(f, encoding="utf-8") as h:
                assert os.path.basename(path) in json.load(h)
            assert os.path.exists(f + ".壞掉的"), "壞掉的檔案留一份"
            # ⑧ 讀到一半改選別筆：舊的號碼不算在忙（以前背景讀檔會每一筆白等 0.8 秒，400 筆要五分鐘）；改選之後不留舊的
            app._loading = app._compute_gen - 1
            app._compute_job = {"gen": app._compute_gen - 1}
            assert not app._at_work(), "被取代掉的讀取、計算不算在忙"
            t_ = time.monotonic()
            app._bg_yield(app._bg_state())
            assert time.monotonic() - t_ < 0.5, "沒有在忙就不要等"
            app._loading = app._compute_gen
            assert app._at_work()
            app._loading = None
            app.plot()
            pump(lambda: app._plot_job is None and not app._at_work(), "重畫")
            assert app._compute_job is None, "畫完不能留著舊的計算"
            # ⑦ 垃圾回收：停手的時候在主執行緒做；關軟體時回到平常的做法
            Tooltip.last_user = 0.0
            app._gc_froze = 0.0
            app._gc_idle()
            assert gc.get_threshold() == app.GC_AUTO and gc.get_freeze_count() > 1000, (gc.get_threshold(), gc.get_freeze_count())
        finally:
            DB.QDB.load = real
            if live is not None:
                live.close()
            if app is not None:
                app._gc_back()
                app._release_db()
                app._dead = True
                app._per_run_flush()
            try:
                root.destroy()
            except tk.TclError:
                pass
            if os.path.isdir("/proc/self/fd"):                      # Windows 上檔案還開著就刪不掉（雲端才看得到）→ Linux 直接看有沒有還開著的
                gc.collect()
                left = [p_ for p_ in (os.path.realpath(f"/proc/self/fd/{f_}") for f_ in os.listdir("/proc/self/fd")) if p_.startswith(os.path.realpath(path))]
                assert not left, ("關掉之後資料庫還開著", left)
            TMP.remove(d)
        assert gc.get_threshold() == (700, 10, 10) and gc.get_freeze_count() < 1000      # （Python 3.12 自己會留幾百個）
        return f"{n} 筆：多一筆只插一列、多幾點只改一列、圖只畫一次；每一筆背景只讀一次；1D ↔ 2D 不重建"
    rep.check("軟體視窗：資料很多筆（多一筆、多幾點只動有變的）", go)


def run_gui(db_path, runs, rep, timeout=60, out=None):
    try:
        import tkinter as tk
        root = tk.Tk()
    except Exception as e:
        rep.log(f"  - 略過軟體視窗測試（這台電腦沒有可用的 Tk：{e}）")
        return
    root.withdraw()

    def go():
        from .gui.app import App, prepare
        from .gui import theme as T
        prepare(root)
        try:
            root.attributes("-alpha", 0.0)
        except Exception:
            pass
        root.geometry("1500x950+20+20")
        root.deiconify()
        os.environ["LTA_NO_YEEP_REGISTER"] = "1"           # 測試不動真的 yeep:// 登錄（另外用測試專用的開頭測）
        app = App(root, db_path)
        _STABLE["app"], _STABLE["bad"] = app, []              # 每一段開始時都檢查排版不會自己觸發自己（v2.164.0）
        assert app._rows_open or (len(app._row_todo) == 3 and not app.gen_widgets), "v2.127.0：收著的三列開軟體時不能先建好"
        app.gui_settings["auto_update_check"] = False

        def wait():
            t = time.time()
            while time.time() - t < timeout:
                root.update()
                if app._compute_job is None and app._plot_job is None:
                    return
                time.sleep(0.02)
            raise TimeoutError("等太久")
        try:
            t = time.time()
            while app.db is None or not app.tree.get_children():      # 開檔在背景進行
                if time.time() - t > timeout:
                    raise TimeoutError("開啟資料庫等太久")
                root.update()
                app._poll_queue()
                time.sleep(0.02)
            done = []
            done_post = []                                     # v2.157.0：再處理實際套過的功能 → (名稱, (改了幾條線, 藏了幾個記號))
            for cat, ids in (("1D", runs["iv"]), ("2D", runs["map"]), ("2D", runs["gate"])):
                info = app.db.info(ids[0])
                app.probe_bar.select(info.probe)               # ① 量測方式
                app.kind_bar.select("1D" if cat == "1D" else f"2D:{info.condition}")   # ② 圖的種類
                wait()
                assert app.category == cat, (app.category, cat)
                app.tree.selection_set([str(r) for r in ids])
                assert set(app.tree.selection()) == {str(r) for r in ids}, "資料清單裡找不到要測的 run"
                for a in app.analyses[cat]:
                    if not a.accepts(info):
                        continue
                    app.features.select(a.name)
                    for prm, val in overrides(a).items():
                        var = app.param_vars.get(a.store_key, {}).get(prm)
                        if var is not None:
                            var.set(val)
                    app.plot()
                    wait()
                    for _ in range(200):                       # 資料在背景載入完才會畫
                        if app.status_var.get().startswith(("完成", "錯誤")) or "失敗" in app.status_var.get():
                            break
                        root.update()
                        app._poll_queue()
                        if app._plot_job is not None:
                            app.plot()
                        wait()
                        time.sleep(0.02)
                    status = app.status_var.get()
                    # 畫完之後，其他提示（例如「圖的空間太小：先收起樣式列」）可能蓋掉「完成」→ 看訊息紀錄
                    recent = [m for _t, m, _k in getattr(app, "_status_log", [])[-6:]]
                    if not (status.startswith("完成") or any(m.startswith(f"完成：{a.title(app.probe)}")
                                                             for m in recent)) or app.result is None:
                        raise RuntimeError(f"{a.name}：{status}")
                    from .gui import postproc as _PP57, kinkmark as _KM57
                    from .core import quiet as _Q57
                    if _PP57.available(a):                     # v2.157.0：再處理開給的每一個功能，都實際套一次「再微分」看
                        _w57 = len(_Q57.WATCH or {})
                        _lab57 = {id(x_): x_.get_ylabel() for x_ in app.fig.axes}
                        app.gui_settings.setdefault("post", {})[a.name] = ["diff"]
                        for _on57 in (True, False):
                            if not _on57:
                                app.gui_settings["post"].pop(a.name, None)
                            app.status_var.set("")
                            app.plot()
                            wait()
                            for _ in range(200):
                                if app.status_var.get().startswith(("完成", "錯誤")) or "失敗" in app.status_var.get():
                                    break
                                root.update()
                                app._poll_queue()
                                if app._plot_job is not None:
                                    app.plot()
                                wait()
                                time.sleep(0.02)
                            _s57 = app.status_var.get()
                            _r57 = [m for _t, m, _k in getattr(app, "_status_log", [])[-6:]]
                            assert _s57.startswith("完成") or any(m.startswith(f"完成：{a.title(app.probe)}") for m in _r57), (a.name, "再處理", _on57, _s57)
                            assert len(_Q57.WATCH or {}) == _w57, (a.name, "再處理時有被忽略的錯誤", _Q57.WATCH)
                            _post57 = [x_ for x_ in app.fig.axes if getattr(x_, "_lta_post", None)]
                            if _on57:
                                assert (app._post_done[0] > 0) == bool(_post57), (a.name, app._post_done, len(_post57))
                                for x_ in _post57:             # 再微分後：名稱換了、線上還有數字（不是整條 NaN）、橫軸沒被動到
                                    _dl57 = _KM57.data_lines(x_)
                                    assert x_.get_ylabel() and _dl57, (a.name, x_.get_ylabel())
                                    assert any(np.isfinite(np.asarray(l_.get_ydata(orig=True), float)).sum() >= 10 for l_ in _dl57), a.name
                                if app._post_done[0]:
                                    assert "再處理：" in app.result.text and any(k_.startswith("再處理（") for k_ in app.result.export), a.name
                                done_post.append((a.name, app._post_done))
                            else:
                                assert not _post57 and app._post_done == (0, 0) and "再處理：" not in (app.result.text or ""), a.name
                    else:
                        assert not _PP57.aux_items(app) or app.raw_mode, a.name
                    app.status_var.set("")
                    done.append(a.name)
            app.undo(); app.redo()
            _lap("Yeep Hub 卡片的即時數據")
            _did57 = [n_ for n_, d_ in done_post if d_[0]]                # v2.157.0：再處理真的改到線的功能（這份假資料畫得出曲線的）
            assert len(done_post) >= 15 and len(_did57) >= 10, (len(done_post), _did57)
            print(f"    再處理套過 {len(done_post)} 個功能，其中 {len(_did57)} 個有曲線被改：" + "、".join(n_[:8] for n_ in _did57))
            _nd57 = [n_[:10] for n_, d_ in done_post if not d_[0]]
            if _nd57:
                print("    沒有曲線可以改的（這份資料畫出來的不是 20 點以上、對得到 run 的線）：" + "、".join(_nd57))
            # 畫完圖寫了 Yeep Hub 卡片的即時數據（測試寫在暫存的 YEEPHUB_STATUS_DIR，不動到真的 Yeep Hub）
            from .core import hubstatus as _HS
            _hs_dir = os.environ.get("YEEPHUB_STATUS_DIR", "")
            assert _hs_dir and (not out or os.path.realpath(_hs_dir).startswith(os.path.realpath(out))), _hs_dir
            _hs = _HS.read("lowtempanalysis")
            assert _hs and _hs["items"][0]["label"] == "最近分析", _hs
            assert _hs["items"][0]["value"] == os.path.basename(app.db.path)[:24] or _hs["items"][0]["value"].endswith("…"), _hs
            assert _hs["items"][1]["value"].startswith(("1D", "2D")), _hs
            assert str(app.last_items[0].run_id) in _hs["items"][2]["value"], _hs
            assert _hs["context"]["run"] == str(app.last_items[0].run_id), _hs
            _fd = os.path.basename(os.path.dirname(app.db.path))
            if re.match(r"^[A-Za-z0-9_. -]{1,80}$", _fd):
                assert _hs["context"].get("folder") == _fd, _hs                 # {folder}：只有資料夾名稱
            _keep_hs = os.environ.pop("YEEPHUB_STATUS_DIR")
            try:
                assert app._hub_status(app.analyses[app.category][0], app.last_items) is None, "自我測試沒指定位置時不能寫"
            finally:
                os.environ["YEEPHUB_STATUS_DIR"] = _keep_hs
            _lap("多張圖")
            # 多張圖：摺疊一張（其他放大）、存圖只存選的那張（標題可以拿掉）
            import tempfile as _tf
            from .gui import panels as _PN

            def _plot_done():
                app.plot()
                for _ in range(300):
                    root.update()
                    app._poll_queue()
                    if app._plot_job is not None:
                        app.plot()
                    wait()
                    if app.result is not None and app._compute_job is None and app._plot_job is None:
                        break
                    time.sleep(0.02)
                # v2.142.0：圖只畫一次之後，框選、點選的像素位置要等畫布的大小穩定才準（畫完圖，旁邊的面板會改變畫布大小，0.15 秒後才重新排版）
                for _ in range(4):
                    root.update()
                    w_, c_ = app.canvas.get_tk_widget(), app.canvas
                    if getattr(c_, "_resize_job", None) is None and max(abs(a_ - b_) for a_, b_ in zip(
                            app.fig.bbox.size, (w_.winfo_width(), w_.winfo_height()))) <= 2:
                        break
                    app._draw_now()
            info = app.db.info(runs["map"][0])
            app.probe_bar.select(info.probe)
            app.kind_bar.select("2D:field")
            wait()
            hidden = [k for k, v in app.kind_bar.items.items() if not v.get("visible", True)]
            assert not hidden, f"圖的種類有選項不見了：{hidden}"
            app.tree.selection_set([str(runs["map"][0])])
            app.features.select("切換電流 Ic vs B（磁場）")
            _plot_done()
            g = _PN.groups(app.fig)
            assert len(g) >= 3 and len(app._panel_buttons) == len(g), (len(g), len(getattr(app, "_panel_buttons", [])))
            # v2.101.0：每張子圖的開關上有小縮圖（從畫好的畫面切出來）；摺起來後留著上次的縮圖
            app.canvas.draw()
            app._grab_panel_thumbs()
            _has_img = lambda b_: bool(str(b_.cget("image")))
            if root.winfo_viewable():
                assert all(_has_img(b_) for b_ in app._panel_buttons), "多張圖的開關沒有縮圖"
            app.set_panel_hidden(0, True)
            _plot_done()
            g = _PN.groups(app.fig)
            assert not g[0]["main"].get_visible() and g[1]["main"].get_visible(), "摺疊的那張還看得到"
            if root.winfo_viewable():
                assert _has_img(app._panel_buttons[0]), "摺起來的那張要留著上次的縮圖"
            assert app._hidden_panels() == [0]
            dlg = app.open_save_panels()
            for k, v in enumerate(dlg._vars):
                v.set(k == 0)                                  # 只存目前摺疊的那一張（色圖）
            dlg._titles.set(False)
            dlg._preview()                                     # 預覽：存出來的樣子（畫完畫面要回到原樣）
            assert dlg._preview_ok is not None
            assert not _PN.groups(app.fig)[0]["main"].get_visible(), "預覽之後畫面要回到原本的樣子"
            only = os.path.join(TMP.mkdtemp(prefix="lta_save_"), "only_map.png")
            assert dlg._go(path=only) == only and os.path.getsize(only) > 1000, "只存一張圖失敗"
            assert not _PN.groups(app.fig)[0]["main"].get_visible(), "存完圖畫面要回到原本的樣子"
            app.gui_settings["save_titles"] = True
            app.show_all_panels()
            _plot_done()
            assert all(x["main"].get_visible() for x in _PN.groups(app.fig))
            # v2.151.0：「多張圖：」那一列直接切上下排／左右排（色圖和切線各佔整個寬度）；文字結果寫格點和每步
            from .gui import style as _ST51
            assert app.layout_now() == _ST51.LAYOUTS[0] and "上下排" in app._stack_btn.cget("text")
            _sp51 = [a_.get_subplotspec() for a_ in (_PN.groups(app.fig)[0]["main"], _PN.groups(app.fig)[1]["main"])]
            app.toggle_stack()
            root.update()
            _plot_done()
            _a51 = app.current[app.category]                       # v2.152.0：只記在這個功能，「▦ 多張圖・大小」選的不動
            assert app.layout_now() == _ST51.LAYOUTS[1] and app.gui_settings["layout_by"] == {_a51.store_key: _ST51.LAYOUTS[1]}
            assert app.plot_style.get("layout") == _ST51.LAYOUTS[0] and (app.gui_settings.get("style") or {}).get("layout", _ST51.LAYOUTS[0]) == _ST51.LAYOUTS[0]
            assert "左右排" in app._stack_btn.cget("text")
            _g51 = _PN.groups(app.fig)
            _b0, _b1 = _g51[0]["main"].get_position(), _g51[1]["main"].get_position()
            assert _b1.y1 < _b0.y0 + 0.02 and abs(_b0.x0 - _b1.x0) < 0.15, ("上下排：切線圖在色圖下面", _b0, _b1)
            app.toggle_stack()
            root.update()
            _plot_done()
            assert app.layout_now() == _ST51.LAYOUTS[0] and not app.gui_settings.get("layout_by"), app.gui_settings.get("layout_by")
            _g51 = _PN.groups(app.fig)
            assert _g51[1]["main"].get_position().x0 > _g51[0]["main"].get_position().x1 - 0.02 or getattr(app, "_auto_stacked", False), "改回左右並排"
            app.gui_settings["layout_by"] = {"別的功能": _ST51.LAYOUTS[1]}      # 別的功能記的不影響這個功能
            assert app.layout_now() == _ST51.LAYOUTS[0]
            app.toggle_stack()
            root.update()
            _plot_done()
            assert app.layout_now() == _ST51.LAYOUTS[1]
            app.style_vars["layout"].set(_ST51.LAYOUTS[2])                     # 在選單重選：這個功能自己記的清掉，照選單的
            app._restyle()
            root.update()
            _plot_done()
            assert app.layout_now() == _ST51.LAYOUTS[2] and app.gui_settings["layout_by"] == {"別的功能": _ST51.LAYOUTS[1]}, app.gui_settings.get("layout_by")
            app.style_vars["layout"].set(_ST51.LAYOUTS[0])
            app._restyle()
            root.update()
            _plot_done()
            app.gui_settings.pop("layout_by", None)
            assert app.layout_now() == _ST51.LAYOUTS[0]
            # v2.130.0（使用者 2026-12-24）：3D 瀑布圖收起來 → 色圖上標 3D 線位置的虛線也要不見；一筆一張的記的是哪一筆 run
            app.features.select("3D 瀑布圖（每條掃描一條線）")
            _plot_done()
            assert [x["short"] for x in _PN.groups(app.fig)] == ["1. 色圖", "2. 3D 瀑布"], [x["short"] for x in _PN.groups(app.fig)]
            app.set_panel_hidden(1, True)
            _plot_done()
            _m30 = [c_ for c_ in app.fig.axes[0].get_children() if getattr(c_, "_lta_follow", None) is not None]
            assert len(_m30) > 3 and not any(c_.get_visible() for c_ in _m30), "3D 收起來了，色圖上還有 3D 線的記號"
            app.show_all_panels()
            _plot_done()
            assert sum(c_.get_visible() for c_ in app.fig.axes[0].get_children() if getattr(c_, "_lta_follow", None) is not None) > 3
            # v2.102.0：開關用短名字（完整的在滑鼠提示）；色圖 + 點擊切線 → 切線圖可以收起，收起來點色圖照樣加切線
            assert all(len(x["short"]) <= 14 for x in _PN.groups(app.fig)), [x["short"] for x in _PN.groups(app.fig)]
            app.features.select("色圖（量測值）+ 點擊切線")
            _plot_done()
            _kc = app.cut_panel_index()
            assert _kc is not None and "✂ 切線圖" in _PN.groups(app.fig)[_kc]["short"]
            assert "條 × " in app.result.text and "每步" in app.result.text, app.result.text[:200]      # v2.151.0：文字結果寫格點和每步
            # v2.152.0：色條的名稱和右邊切線圖的 Y 軸名稱一樣 → 左右並排時色條的先不顯示；上下排、切線圖收起來 → 回來
            _g52 = _PN.groups(app.fig)
            _cb52 = _PN._map_art(_g52[0]["main"]).colorbar.ax.yaxis.label
            _cut52 = _g52[_kc]["main"]
            assert _cb52.get_text() and _cb52.get_text() == _cut52.get_ylabel(), (_cb52.get_text(), _cut52.get_ylabel())
            _top65 = lambda: [t_.get_text() for t_ in _PN._map_art(_PN.groups(app.fig)[0]["main"]).colorbar.ax.texts if t_.get_gid() == "lta_cb_name"]      # noqa: E731
            if not getattr(app, "_auto_stacked", False):
                assert not _cb52.get_visible(), "左右並排：兩個一樣的名稱只留切線圖那個"
                assert len(_top65()) == 1 and _top65()[0].replace("\n", " ") == _cb52.get_text(), ("v2.165.0：色條上面用小字寫一次", _top65(), _cb52.get_text())
            # v2.165.0：切線全部刪掉 → 右邊寫一句怎麼加（只在螢幕上，不存進圖檔）；加回來就不見
            _oc65, _scr65 = app.result.on_click, lambda: [t_ for t_ in _PN.groups(app.fig)[_kc]["main"].texts if t_.get_gid() == "lta_screen"]
            _xs65 = _oc65.get_cuts()
            assert _xs65 and _scr65() == []
            _oc65.set_cuts([])
            assert len(_scr65()) == 1 and "色圖" in _scr65()[0].get_text()
            from .gui import legendhide as _LH65
            with _LH65.clean_legends(app.fig):
                assert not _scr65()[0].get_visible(), "提示不能存進圖檔"
            assert _scr65()[0].get_visible()
            _oc65.set_cuts(_xs65)
            assert _scr65() == [] and _oc65.get_cuts() == _xs65
            app.toggle_stack()
            root.update()
            _plot_done()
            _cb52 = _PN._map_art(_PN.groups(app.fig)[0]["main"]).colorbar.ax.yaxis.label
            assert _cb52.get_visible() and _cb52.get_text() and _top65() == [], "上下排：色條的名稱要在"
            app.toggle_stack()
            root.update()
            _plot_done()
            _cb52 = _PN._map_art(_PN.groups(app.fig)[0]["main"]).colorbar.ax.yaxis.label
            _cut52 = _PN.groups(app.fig)[_kc]["main"]
            _cut52.set_ylabel(_cut52.get_ylabel() + "′")                      # 其中一個改了名字：兩個都要看得到
            _PN.fix_ticks(app.fig)
            assert _cb52.get_visible()
            _cut52.set_ylabel(_cut52.get_ylabel()[:-1])
            _PN.fix_ticks(app.fig)
            assert app.gui_settings.get("layout_by") in (None, {}), app.gui_settings.get("layout_by")
            # v2.153.0：切線圖圖例的標題可以改名（點兩下／右鍵），重畫之後還在；空白 = 恢復自動
            _ax53 = _PN.groups(app.fig)[_kc]["main"]
            if _ax53.get_legend() is not None and _ax53.get_legend().get_title().get_text():
                _k53 = app._label_axes().index(_ax53)
                _auto53 = _ax53.get_legend().get_title().get_text()
                if root.winfo_viewable():
                    app.canvas.draw()
                    _bb53 = _ax53.get_legend().get_title().get_window_extent()
                    _ev53 = type("E", (), dict(x=float(0.5 * (_bb53.x0 + _bb53.x1)), y=float(0.5 * (_bb53.y0 + _bb53.y1)), xdata=None, ydata=None,
                                               inaxes=_ax53, button=3, key=None, dblclick=False, guiEvent=None, canvas=app.canvas))()
                    assert app._legend_title_at(_ev53) is not None
                    app._drag_press(_ev53)
                    root.update()
                    assert app._rename_win.winfo_exists() and app._rename_win._var.get() == _auto53
                    app._rename_win._var.set("我的切線")
                    app._rename_win._ok()
                else:
                    app.set_legend_title(_k53, "我的切線")
                root.update()
                assert _ax53.get_legend().get_title().get_text() == "我的切線"
                app.plot()
                _plot_done()
                _ax53 = _PN.groups(app.fig)[_kc]["main"]
                assert _ax53.get_legend().get_title().get_text() == "我的切線" and _ax53._lta_leg_title == "我的切線", "重畫之後還在"
                app.set_legend_title(_k53, "")
                _plot_done()
                assert _PN.groups(app.fig)[_kc]["main"].get_legend().get_title().get_text() == _auto53, "空白 = 恢復自動"
                assert "legend_title" not in (app.labels.get(app.current[app.category].name) or {})
            # v2.152.0：滑鼠停在軸名稱上 → 旁邊浮「✎ 點兩下改名」；按右鍵直接開改名的小視窗；提示的滑鼠提示一件事一行
            if root.winfo_viewable():
                _xl52 = _PN.groups(app.fig)[0]["main"].xaxis.label
                _bb52 = _xl52.get_window_extent(app.canvas.get_renderer())
                _ev52 = type("E", (), dict(x=float(0.5 * (_bb52.x0 + _bb52.x1)), y=float(0.5 * (_bb52.y0 + _bb52.y1)), xdata=None, ydata=None,
                                           inaxes=None, button=3, key=None, dblclick=False, guiEvent=None, name="button_press_event"))()
                app._lab_probe_t = 0
                app._drag_motion(_ev52)
                root.update()
                assert app._lab_tip.winfo_manager() == "place" and "改名" in app._lab_tip.cget("text")
                app._drag_press(_ev52)
                root.update()
                assert app._rename_win.winfo_exists() and not app._lab_tip.winfo_manager(), "右鍵點軸名稱 → 改名的小視窗"
                app._rename_win.destroy()
                root.update()
            app._hint_full = "左鍵點色圖加切線 · 在切線上按住可拖曳 · Delete 鍵刪除剛選的那一條"
            assert app.hint_lines().count("\n") == 2 and app.hint_lines().startswith("• 左鍵點色圖加切線"), app.hint_lines()
            app._hint_full = "只有一句"
            assert app.hint_lines() == "只有一句"
            assert app.toggle_cut_panel() is False
            _plot_done()
            _gc = _PN.groups(app.fig)
            assert not _gc[_kc]["main"].get_visible() and _gc[0]["main"].get_visible(), "切線圖沒有收起來"
            for _ in range(20):
                root.update()
                time.sleep(0.01)
            assert "收起來了" in app.status_var.get(), app.status_var.get()
            from matplotlib.backend_bases import MouseEvent as _ME
            _axm = _gc[0]["main"]

            def _pointers():                                             # v2.130.0：色圖上指著切線圖 / 3D 圖的記號（看得到的）
                return [c_ for x_ in app.fig.axes if x_.get_visible() for c_ in x_.get_children()
                        if getattr(c_, "_lta_follow", None) is not None and c_.get_visible()]
            assert not _pointers(), "切線圖收起來，色圖上的切線記號要一起藏"
            _n0 = len(app.result.on_click.get_cuts())
            app.canvas.draw()
            _bb = _axm.get_window_extent()
            for _nm in ("button_press_event", "button_release_event"):
                app.result.on_click(_ME(_nm, app.canvas, _bb.x0 + _bb.width * .3, _bb.y0 + _bb.height * .5, button=1))
            assert len(app.result.on_click.get_cuts()) == _n0 + 1, "切線圖收起來時點色圖也要記住切線"
            assert not _PN.groups(app.fig)[_kc]["main"].get_visible(), "點了色圖切線圖又跑出來"
            assert not _pointers(), "收著的時候點色圖：切線記著，但色圖上不要又畫出來"
            assert app.toggle_cut_panel() is True
            _plot_done()
            assert all(x["main"].get_visible() for x in _PN.groups(app.fig))
            # v2.105.0：快捷鍵 C 收起 / 顯示（打字中不動作）
            class _Ev:
                state = 0
                widget = app.root
            app.root.focus_set()
            root.update()
            assert app._key_cut_panel(_Ev()) == "break"
            _plot_done()
            assert not _PN.groups(app.fig)[_kc]["main"].get_visible(), "按 C 要收起切線圖"
            app._filter_entry.focus_set()
            root.update()
            if app._focus_is_text():                      # （沒有焦點的測試環境就跳過這一步）
                assert app._key_cut_panel(_Ev()) is None, "打字中按 C 不能收起切線圖"
            app.root.focus_set()
            root.update()
            assert app._key_cut_panel(_Ev()) == "break"
            _plot_done()
            assert all(x["main"].get_visible() for x in _PN.groups(app.fig))
            # v2.114.0：「對準磁場中心 B₀」是附加功能：沒在用（都沒改過）就先收起來，小標題寫「附加」；勾了找 B₀ 就展開
            _a14 = app.current[app.category]
            if "對準磁場中心 B₀" in (app._section_keys or {}):
                _sv14 = dict(app.saved_params.get(_a14.store_key, {}))
                try:
                    for _k14 in app._section_keys["對準磁場中心 B₀"]:
                        app.saved_params.get(_a14.store_key, {}).pop(_k14, None)
                    assert "對準磁場中心 B₀" in app._addon_closed()
                    app.saved_params.setdefault(_a14.store_key, {})["shift"] = "True"
                    assert "對準磁場中心 B₀" not in app._addon_closed(), "勾了找 B₀ 就不該收起來"
                finally:
                    app.saved_params[_a14.store_key] = _sv14
                assert any("附加 · 對準磁場中心 B₀" in h_["title"].cget("text") for h_ in app._section_all
                           if h_["sec"] == "對準磁場中心 B₀"), "小標題要寫「附加」"
            # v2.115.0：◇ 原始資料模式 —— 勾了找 B₀ + 平滑，圖上、標題旁邊列出來；按「原始」→ 都先不套用、角落標「原始」、
            # 設定不變；再按一次回來。存圖可以不留這行小字、檔名可以加處理
            from .gui import app_raw as _AR15
            _a15 = app.current[app.category]
            _v15 = app.param_vars.get(_a15.store_key, {})
            # v2.153.0：有標題時處理接在標題後面（「…　｜ B − B₀ · 平滑 5」），角落不重複寫；沒有標題才寫在角落
            _tagtxt = lambda: ([t_.get_text() for t_ in app.fig.texts if t_.get_gid() == _AR15.TAG_GID]   # noqa: E731
                               or ([app.fig._lta_title_tags[1].replace(_AR15.TITLE_SEP, "", 1)] if getattr(app.fig, "_lta_title_tags", None) else []))
            if "shift" in _v15 and "smooth" in _v15:
                _old15 = (_v15["shift"].get(), _v15["smooth"].get())
                _set15 = dict(app.gui_settings)
                try:
                    assert app.raw_mode is False and "◇" in app._raw_btn.cget("text")
                    _v15["shift"].set(True)
                    _v15["smooth"].set("5")
                    _plot_done()
                    _t15 = app.proc_tags()
                    assert "B − B₀" in _t15 and "平滑 5" in _t15, _t15
                    assert _tagtxt() and "B − B₀" in _tagtxt()[0] and "平滑 5" in _tagtxt()[0], _tagtxt()
                    _st53 = app.fig._suptitle.get_text() if app.fig._suptitle is not None else ""
                    if app.fig._lta_title_tags:
                        assert _st53.split("\n")[0].endswith(_AR15.TITLE_SEP + _tagtxt()[0]) and not app._tag_artists(app.fig), _st53
                        assert _AR15.TITLE_SEP not in app.title_without_tags() and app.title_without_tags() in _st53
                        app._apply_labels(app.current[app.category], app.last_items)       # 再套一次標籤：不會接兩次
                        assert app.fig._suptitle.get_text().count(_AR15.TITLE_SEP) == 1
                    assert app.proc_chip.winfo_manager() and "B − B₀" in app.proc_chip.cget("text"), app.proc_chip.cget("text")
                    assert "平滑" in app._chip_tip()
                    assert app._name_tags() == ""                                   # 檔名預設不加
                    app.gui_settings["proc_tags_name"] = True
                    assert "平滑5" in app._default_name() and "B-B₀" in app._default_name(), app._default_name()
                    _st15 = app.steps_now()
                    assert app.toggle_raw() is True
                    _plot_done()
                    _p15 = app._params()
                    assert _p15["shift"] is False and int(_p15["smooth"]) == 0, (_p15["shift"], _p15["smooth"])
                    assert bool(_v15["shift"].get()) is True and str(_v15["smooth"].get()) == "5", "原始模式不能改設定"
                    assert app.steps_now() == [] and app.proc_tags() == []
                    assert _tagtxt() == ["原始"], _tagtxt()
                    assert "原始" in app.proc_chip.cget("text") and "◆" in app._raw_btn.cget("text")
                    assert str(app._raw_btn.cget("style")) == "SmallAccent.TButton"
                    assert app._default_name().endswith("_原始"), app._default_name()
                    assert "原始資料模式：開" in app.status_var.get(), app.status_var.get()
                    from .core import spikes as _SP15
                    assert _SP15.PAUSED[0] is True
                    # 存圖：設定關掉「留著小字」→ 存的時候藏起來，存完畫面上還在
                    app.gui_settings["proc_tags_save"] = False
                    _d15 = TMP.mkdtemp("lta_rawtag_")
                    try:
                        _seen15 = []
                        _orig15 = app._export_figure_inner
                        app._export_figure_inner = lambda fig, path, ex, dpi: (
                            _seen15.append([t_.get_visible() for t_ in app._tag_artists(fig)]
                                           or [_AR15.TITLE_SEP in (fig._suptitle.get_text() if fig._suptitle is not None else "")]),
                            _orig15(fig, path, ex, dpi))[1]
                        try:
                            app._export_figure(app.fig, os.path.join(_d15, "t.png"))
                        finally:
                            app._export_figure_inner = _orig15
                        assert _seen15 == [[False]], _seen15
                        assert all(t_.get_visible() for t_ in app._tag_artists(app.fig)), "存完畫面上的小字要回來"
                        assert _tagtxt() == ["原始"], "存完標題後面那一段要回來"
                    finally:
                        TMP.remove(_d15)
                    # 圖上不標（設定關掉）：重畫後沒有那行字，標題旁邊的小標籤還在
                    app.gui_settings["proc_tags"] = False
                    _plot_done()
                    assert _tagtxt() == [] and "原始" in app.proc_chip.cget("text")
                    app.gui_settings["proc_tags"] = True
                    assert app.toggle_raw() is False
                    _plot_done()
                    assert _SP15.PAUSED[0] is False and app._params()["shift"] is True and "◇" in app._raw_btn.cget("text")
                    assert _tagtxt() and "B − B₀" in _tagtxt()[0] and app.steps_now() == _st15
                    assert "raw" in app._icon_btns and any("原始" in str(t_[0]) for t_ in __import__("lta.helptext").helptext.ACTIONS)
                finally:
                    app.toggle_raw(False)
                    app.gui_settings.clear()
                    app.gui_settings.update(_set15)
                    _v15["shift"].set(_old15[0])
                    _v15["smooth"].set(_old15[1])
                    _plot_done()
                assert app.raw_mode is False and _tagtxt() == [], _tagtxt()
            # v2.115.0：外觀效果 —— 動態島、漸層按鈕、選中的種類蓋漸層、總開關
            from .gui import fx as _FX15
            assert _FX15.ON and app.island.shown, "外觀效果預設開、動態島要在"
            _is15 = app.island

            def _says15(want):                                      # 位置不夠（字型比較寬的電腦）會切短、加「…」：也算
                return _is15.text == want or (_is15.text.endswith("…") and want.startswith(_is15.text[:-1]) and len(_is15.text) > 3)
            app.status("已存圖：t.png（12 KB）", "ok")
            assert _is15.state() == "msg" and _says15("✓ 已存圖：t.png"), (_is15.state(), _is15.text)
            assert _is15.w > T.px(54) and _is15.h == T.px(26)
            _n15 = len(_is15.log)
            app.status("完成：色圖，1 筆，0.10 s", "ok")
            assert len(_is15.log) == _n15, "每次重畫的「完成：…」不放上動態島"
            _is15._msg_done()
            assert _is15.state() == "idle" and _is15.text == "" and _is15.h == T.px(6)
            app._set_busy((3, 7, "讀取資料"))
            assert _is15.state() == "busy" and _says15("讀取資料　3/7") and abs(_is15.frac - 3 / 7) < 1e-9
            app._set_busy(None)
            assert _is15.state() == "idle"
            app._measure_activity(("量測中 12/200", 0.06))
            assert _is15.state() == "live" and _says15("量測中 12/200")
            app.status("注意", "warn")
            assert _is15.state() == "msg"                      # 短訊息蓋在量測中上面，過了就回到量測中
            _is15._msg_done()
            assert _is15.state() == "live"
            app._measure_activity(None)
            assert _is15.state() == "idle"
            assert isinstance(app.plot_btn, _FX15.GradButton) and "繪圖" in app.plot_btn.cget("text")
            _mk15 = _FX15.MAKES[0]
            app.plot_btn.paint()
            app.plot_btn.paint()
            assert _FX15.MAKES[0] == _mk15, "同樣大小的漸層要用快取，不能每次重畫"
            _hit15 = []
            _cmd15 = app.plot_btn.command
            app.plot_btn.command = lambda: _hit15.append(1)
            try:
                app.plot_btn._press()
                assert app.plot_btn.state_ == "down"
                app.plot_btn._release()
                assert _hit15 == [1] and app.plot_btn.state_ == "down" and app.plot_btn._flash is not None
                app.plot_btn._flash_done()
                app.plot_btn._leave()
                assert app.plot_btn.state_ == "normal"
            finally:
                app.plot_btn.command = _cmd15
            root.update()
            assert app.kind_bar._overlay() is True and app.kind_bar._ov.winfo_manager() == "place"
            assert app.apply_fx(False) is False
            root.update()
            assert not _is15.shown and app.kind_bar._overlay() is False and not app.kind_bar._ov.winfo_manager()
            assert app.plot_btn.colors()["normal"][0] == app.plot_btn.colors()["normal"][1], "關掉 → 單色"
            _np42, _pl42 = [], app._show                         # v2.142.0：排好的重畫要取消，同一張圖只畫一次
            app._show = lambda *a_, **k_: (_np42.append(1), _pl42(*a_, **k_))[1]
            try:
                app._schedule_plot(30)
                app.plot()
                _t42 = time.time() + 0.4
                while time.time() < _t42:
                    root.update()
                    time.sleep(0.01)
                wait()
                assert len(_np42) <= 1, f"同一張圖畫了 {len(_np42)} 次"
            finally:
                app._show = _pl42
            assert "Lta." not in str(app.style.layout("Small.TButton")), "關掉 → ttk 原本的樣子"
            assert app.apply_fx(True) is True and _is15.shown
            # v2.141.0：圓角外皮、圖示、膠囊標籤
            from tkinter import ttk as _ttk41
            from .gui import skin as _sk41, monoicons as _mi41, icons as _ic41, widgets as _wd41
            assert "Lta.Small.TButton" in str(app.style.layout("Small.TButton")) and "Lta.field" in str(app.style.layout("TEntry"))
            _n41 = _sk41.MADE[0]
            _FX15.T.setup_ttk(app.style, app.category)
            assert _sk41.MADE[0] == _n41, "同樣的配色不用重畫底圖"
            _p41 = _wd41.Pill(app.root, text="測試", bg="#123456", padx=6, pady=2)
            assert _p41.cget("bg") == "#123456" and _p41.cget("text") == "測試" and str(tk.Label.cget(_p41, "image"))
            _p41.configure(text="")
            assert not str(tk.Label.cget(_p41, "image")), "空的標籤看不到"
            _p41.destroy()
            _on41 = dict(_mi41.ON), dict(_mi41.DRAWN)
            try:
                _mi41.install(True)
                _mi41.DRAWN["on"] = True
                _b41 = _ttk41.Button(app.root, text="⬇ 存圖", style="Small.TButton")
                assert str(_b41.cget("image")) and _b41.cget("text").strip() == "存圖"
                _b41.configure(text="存圖")
                assert not str(_b41.cget("image")), "字的開頭不是符號了 → 圖示拿掉"
                _f41 = tk.Frame(app.root, bg=_FX15.T.ACCENTS[app.category]["soft"])
                assert str(_ttk41.Button(_f41, text="x", style="Small.TButton").cget("style")) == "On.Small.TButton"
                app.features.select(app.features.selected, notify=False)
                assert app.features._uniq()[0]["icon"].cget("image"), "功能卡片要有圖示"
                _b41.destroy(), _f41.destroy()
            finally:
                _mi41.install(_on41[0]["on"])
                _mi41.DRAWN.update(_on41[1])
                app.features.select(app.features.selected, notify=False)
            root.update()
            # v2.121.0：清單右鍵「當參考」→ 資料處理多一步「和另一筆 run 相減」；自己減自己 = 0；取消之後回到原樣
            import copy as _copy21
            _pipe21 = _copy21.deepcopy(app._pipeline)
            try:
                _rid21 = int(app.last_items[0].run_id)
                assert app.ref_run_now() is None
                assert app.set_ref_run(_rid21) == _rid21 and app.ref_run_now() == _rid21
                _plot_done()
                assert f"− run {_rid21}" in app.proc_tags(), app.proc_tags()
                _z21 = np.asarray(app.last_items[0].map2d().z.values, float)
                assert np.isfinite(_z21).any() and float(np.nanmax(np.abs(_z21))) < 1e-9, "自己減自己要是 0"
                assert app.set_ref_run(_rid21, True) == _rid21
                _plot_done()
                assert f"÷ run {_rid21}" in app.proc_tags(), app.proc_tags()
                _z21 = np.asarray(app.last_items[0].map2d().z.values, float)
                _f21 = _z21[np.isfinite(_z21)]
                assert _f21.size and np.allclose(_f21, 1.0), "自己除以自己要是 1（參考是 0 的點是空的）"
                assert app.set_ref_run(None) is None and app.ref_run_now() is None
                _plot_done()
                assert not any("run" in t_ for t_ in app.proc_tags()), app.proc_tags()
            finally:
                app.set_pipeline(_pipe21, record=False)
                _plot_done()
            # v2.119.0：背景結果處理出錯，輪詢不能停（以前一出錯之後畫的圖都不會再出現）；狀態列的燈不在了 status() 也不能出錯
            _rep19, _after19 = [], []
            _orig_rep19, _orig_after19, _orig_upd19 = root.report_callback_exception, app.root.after, app._on_update_info

            def _boom19(*a_, **k_):
                raise RuntimeError("測試：處理背景結果時出錯")
            try:
                root.report_callback_exception = lambda *a_: _rep19.append(a_[0].__name__)
                app._on_update_info = _boom19
                _n19 = getattr(app, "_poll_errors", 0)
                app._queue.put(("update", ()))
                app._queue.put(("status", ("輪詢還活著", "ok")))
                app.root.after = lambda ms, fn=None, *a_: (_after19.append(getattr(fn, "__name__", "")), _orig_after19(ms, fn, *a_))[1]
                app._poll_queue()                                   # 不能往外丟
                assert _rep19 == ["RuntimeError"] and app._poll_errors == _n19 + 1, (_rep19, app._poll_errors)
                assert "_poll_queue" in _after19, "出錯之後還是要排下一次輪詢"
                app._poll_queue()                                   # 排在後面的那一則下一次照樣處理
                assert app.status_var.get() == "輪詢還活著", app.status_var.get()
                # 手動叫很多次也只有一條輪詢排著（以前每叫一次多一條，測試跑久了幾千條一起醒）
                _jobs19 = lambda: [j_ for j_ in root.tk.call("after", "info")                       # noqa: E731
                                   if "_poll_queue" in str(root.tk.call("after", "info", j_))]
                for _k19 in range(25):
                    app._poll_queue()
                assert len(_jobs19()) == 1, f"排著 {len(_jobs19())} 條輪詢（只能有一條）"
                app._queue.put(("update", ()))                      # 同一個錯馬上又來：只算次數，不再跳一次錯誤視窗
                app._poll_queue()
                assert _rep19 == ["RuntimeError"] and app._poll_errors == _n19 + 2, (_rep19, app._poll_errors)
            finally:
                root.report_callback_exception = _orig_rep19
                app._on_update_info = _orig_upd19
                app.root.after = _orig_after19
            _dot19 = app.status_dot
            from .core import quiet as _Q22
            _qs22, _qt22 = dict(_Q22.SITES), _Q22.TOTAL[0]
            try:
                app.status_dot = tk.Label(root)
                app.status_dot.destroy()
                app.status("燈不在了也不出錯", "warn")
                assert app.status_var.get() == "燈不在了也不出錯"
                # v2.122.0：畫面已經不在的 App 收到背景結果 → 不處理、標成結束、記一筆（不能再跳視窗）
                assert app._ui_gone() is True
                _hit22 = []
                _orig_pend22 = app._on_pending
                app._on_pending = lambda *a_, **k_: _hit22.append(1)
                app._queue.put(("pending", ({"ahead": 1}, False)))
                try:
                    app._poll_queue()
                    assert app._dead is True and _hit22 == [], "畫面不在的 App 不能再處理背景結果"
                    assert any("畫面不在的 App" in r_["where"] for r_ in _Q22.top(50)), _Q22.top(5)
                finally:
                    app._on_pending = _orig_pend22
                    app._dead = False
                    try:
                        app._queue.get_nowait()
                    except Exception:
                        pass
            finally:
                app.status_dot = _dot19
                _Q22.reset()
                _Q22.SITES.update(_qs22)
                _Q22.TOTAL[0] = _qt22
            assert app._ui_gone() is False
            app._poll_queue()                                       # （標回來之後把輪詢接回去）
            # v2.116.0：圓角卡片（外觀效果關掉就回到直角）、方法段落
            from .gui import widgets as _W16
            _c16 = [labs for outer, labs in _W16.CORNERS if outer.winfo_exists()]
            assert len(_c16) >= 3 and all(len(l_) == 4 and all(x_.winfo_manager() == "place" for x_ in l_) for l_ in _c16), "三張卡片都要有圓角"
            app.apply_fx(False)
            assert all(not x_.winfo_manager() for l_ in _c16 for x_ in l_), "外觀效果關掉 → 直角"
            app.apply_fx(True)
            assert all(x_.winfo_manager() == "place" for l_ in _c16 for x_ in l_)
            _m16 = app.methods_text()
            from . import __version__ as _ver16
            assert app.current[app.category].name in _m16 and f"LowTempAnalysis v{_ver16}" in _m16 and "Data were analysed" in _m16, _m16
            assert "沒有做平滑" in _m16 or "有做的處理" in _m16, _m16
            app.raw_mode = True
            try:
                assert "原始資料模式" in app.methods_text() and "raw-data mode" in app.methods_text()
            finally:
                app.raw_mode = False
            assert app.copy_methods() == app.methods_text() and "方法段落" in app.status_var.get()
            assert any("方法段落" in str(l_) for l_, _f in app._more_items())
            # v2.106.0：← → 把選取的切線移一格；P 釘住讀值（兩點看 Δ）；色條上拖動 = 手動色階
            _oc6 = app.result.on_click
            _x6 = list(_oc6.get_cuts())
            assert _x6, "這裡要有切線"
            assert app._step_cut(None, 1) == "break"
            _x6b = list(_oc6.get_cuts())
            assert len(_x6b) == len(_x6) and _x6b != _x6, ("→ 要把切線移一格", _x6, _x6b)
            app._step_cut(None, -1)
            assert list(_oc6.get_cuts()) == _x6, "← 要移回來"
            _ax6 = _PN.groups(app.fig)[0]["main"]
            _nt6 = len(_ax6.texts)
            _an6, _dt6 = app.hover._box(_ax6)
            _xl6, _yl6 = _ax6.get_xlim(), _ax6.get_ylim()
            _n_box = len(_ax6.texts)
            _an6.xy = (_xl6[0] + 0.3 * (_xl6[1] - _xl6[0]), _yl6[0] + 0.3 * (_yl6[1] - _yl6[0]))
            _an6.set_visible(True)
            assert app.hover.pin()[0] == "pinned"
            _an6.xy = (_xl6[0] + 0.6 * (_xl6[1] - _xl6[0]), _yl6[0] + 0.7 * (_yl6[1] - _yl6[0]))
            _r6 = app.hover.pin()
            assert _r6[0] == "delta" and abs(_r6[1] - 0.3 * (_xl6[1] - _xl6[0])) < 1e-9 * max(1, abs(_xl6[1])) + 1e-12, _r6
            assert len(_ax6.texts) == _n_box + 4, ("兩個標記＋虛線＋Δ 文字", len(_ax6.texts), _n_box)
            _an6.set_visible(False)
            assert app.hover.pin() == "cleared" and len(_ax6.texts) == _n_box and not app.hover.pins
            assert app.hover.pin() is None
            from .gui import style as _ST6
            _cd6 = app._cbar_drag
            _cax6 = next(iter(_ST6.colorbar_axes(app.fig)))
            _m6, _cb6 = _cd6.mappable_of(app.fig, _cax6)
            assert _m6 is not None and _cd6._vars() is not None
            _lo6, _hi6 = _m6.get_clim()
            _d6 = dict(lo=_lo6, hi=_hi6, end="hi", p0=100.0, size=200.0)
            _l6 = _cd6.limits(_d6, 50.0)                      # 往下拖 1/4 → 上限降 1/4 個範圍
            assert abs(_l6[1] - (_hi6 - 0.25 * (_hi6 - _lo6))) < 1e-9 * max(1, abs(_hi6)) and _l6[0] == _lo6, _l6
            assert _cd6.limits(dict(_d6, end="lo"), 1e6)[0] < _hi6, "下限不能超過上限"
            assert _cd6.commit(*_l6)
            _plot_done()
            _v6 = app.param_vars[app.current[app.category].store_key]
            assert _v6["range"].get() == "手動" and abs(float(_v6["vmax"].get()) - _l6[1]) <= 1e-3 * abs(_l6[1]) + 1e-12
            _m6b, _ = _cd6.mappable_of(app.fig, next(iter(_ST6.colorbar_axes(app.fig))))
            assert abs(_m6b.get_clim()[1] - float(_v6["vmax"].get())) <= 1e-6 * abs(_l6[1]) + 1e-12, "色圖要照手動上限畫"
            app.undo()
            _plot_done()
            assert _v6["range"].get() != "手動", "Ctrl+Z 一次要整組復原（色階範圍、下限、上限）"
            app.features.select("切換電流 Ic vs B（磁場）")
            _plot_done()
            _lap("座標範圍")
            # 座標範圍：灰字 = 現在自動的範圍；只改一邊 → 另一邊還是自動；每張子圖各自設定；「自動」回到整張圖
            assert len(app._range_ax_map) >= 2, app._range_ax_map
            ax0 = app._label_axes(app.fig)[app._range_ax_map[0][0]]
            x_lo, x_hi = ax0.get_xlim()
            assert app._range_auto[("x", "lo")] == app._fmt_lim(x_lo), (app._range_auto, x_lo)
            assert app.range_vars[("x", "hi")].get() == app._fmt_lim(x_hi), app.range_vars[("x", "hi")].get()
            new_hi = float(f"{x_lo + 0.5 * (x_hi - x_lo):.4g}")
            app.range_vars[("x", "hi")].set(f"{new_hi:g}")
            app._range_dirty.add(("x", "hi"))
            app._set_range_from_row()
            _plot_done()
            fx = app.range_fixed()[str(app._range_ax_map[0][0])]
            assert fx["xlim"] == [None, new_hi] and "ylim" not in fx, fx               # 灰字沒改的那邊還是自動
            ax0 = app._label_axes(app.fig)[app._range_ax_map[0][0]]
            assert abs(ax0.get_xlim()[1] - new_hi) < 1e-9 * max(1, abs(new_hi)), ax0.get_xlim()
            k2, n2 = app._range_ax_map[1]                                              # 第 2 張子圖
            app._range_ax_var.set(n2)
            app._on_range_axis()
            assert app._range_ax_idx == k2
            ax2_ = app._label_axes(app.fig)[k2]
            y_lo, y_hi = ax2_.get_ylim()
            new_lo = float(f"{y_lo + 0.25 * (y_hi - y_lo):.4g}")
            app.range_vars[("y", "lo")].set(f"{new_lo:g}")
            app._range_dirty.add(("y", "lo"))
            app._set_range_from_row()
            _plot_done()
            assert app.range_fixed()[str(k2)]["ylim"] == [new_lo, None], app.range_fixed()
            assert abs(app._label_axes(app.fig)[k2].get_ylim()[0] - new_lo) < 1e-9 * max(1, abs(new_lo))
            app.range_vars[("y", "lo")].set("abc")                                    # 打錯不會亂改
            app._range_dirty.add(("y", "lo"))
            app._set_range_from_row()
            assert app.range_fixed()[str(k2)]["ylim"] == [new_lo, None]
            app._set_range_from_row(clear=True)                                       # 第 2 張回到整張圖
            _plot_done()
            assert str(k2) not in app.range_fixed(), app.range_fixed()
            app._range_ax_var.set(app._range_ax_map[0][1])
            app._on_range_axis()
            app._set_range_from_row(clear=True)
            _plot_done()
            assert not app.range_fixed(), app.range_fixed()
            _lap("套到同類")
            # 套到同類：X 軸一樣的圖（例如換到磁場色圖）也用這個範圍；「自動」一起取消
            ax0 = app._label_axes(app.fig)[app._range_ax_map[0][0]]
            xlab0 = ax0.get_xlabel().strip()
            x_lo, x_hi = ax0.get_xlim()
            sh_hi = float(f"{x_lo + 0.4 * (x_hi - x_lo):.4g}")
            app.range_vars[("x", "hi")].set(f"{sh_hi:g}")
            app._range_dirty.add(("x", "hi"))
            done = app.share_range()
            _plot_done()
            assert done and done.get("X") == xlab0 and app._shared_ranges().get(app._axis_key(xlab0)) == [None, sh_hi], \
                (done, app._shared_ranges())
            app.features.select("色圖（量測值）+ 點擊切線")
            _plot_done()
            axm = app._label_axes(app.fig)[0]
            assert app._axis_key(axm.get_xlabel()) == app._axis_key(xlab0), (axm.get_xlabel(), xlab0)
            assert abs(axm.get_xlim()[1] - sh_hi) < 1e-9 * max(1, abs(sh_hi)), (axm.get_xlim(), sh_hi)
            _lap("每張子圖右上角的 ⧉ 複製")
            # 使用者 2026-12-16（plottr 的 Copy Figure）：滑鼠移到哪張子圖，右上角就有「⧉ 複製」，只複製那一張
            from .gui import panels as _PNc
            from .gui import clipboard as _CBc
            _gs = _PNc.groups(app.fig)
            assert len(_gs) >= 2, [g["label"] for g in _gs]
            _vis0 = [g["main"].get_visible() for g in _gs]
            app._axcopy_motion(type("E", (), dict(inaxes=_gs[1]["main"], button=None))())
            root.update()
            assert app._axcopy_shown and app._axcopy_k == 1
            _cb_ax = [x for x in _gs[0]["axes"] if x is not _gs[0]["main"]]
            if _cb_ax:                                       # 移到色條上：算在它的主圖（第 0 張）
                app._axcopy_motion(type("E", (), dict(inaxes=_cb_ax[0], button=None))())
                assert app._axcopy_k == 0
            _seen_c, _old_cb, _old_ex = [], _CBc.copy_image, app._export_figure

            def _fake_ex(fig, path, *a_, **k_):
                _seen_c.append(sum(1 for g in _PNc.groups(fig) if g["main"].get_visible()))
                return _old_ex(fig, path, *a_, **k_)
            _CBc.copy_image = lambda png, **kw: (os.path.getsize(png) > 0, "已複製到剪貼簿")
            app._export_figure = _fake_ex
            try:
                assert app._axcopy_click() and _seen_c == [1], _seen_c       # 只有那一張
                assert app.copy_figure() and _seen_c[-1] == sum(_vis0), _seen_c   # 整張圖照舊
            finally:
                _CBc.copy_image = _old_cb
                del app._export_figure
            assert [g["main"].get_visible() for g in _PNc.groups(app.fig)] == _vis0   # 複製完原樣還原
            assert not app._axcopy_shown and "這張圖" in app.status_var.get() or "整張圖" in app.status_var.get(), \
                app.status_var.get()
            app._axcopy_motion(type("E", (), dict(inaxes=None, button=None))())   # 移出子圖：一下子就收起來
            # 🏠←→✥🔍 是平的（量測電腦的 matplotlib 3.5 預設是凸起的粗框，看起來像跑版）
            _lap("樣品的 holder")
            from .core import measurement as M
            # 使用者 2026-12-16：有 x / y / z 磁場的資料，一開始問樣品放在平行板還是垂直板；選了就不再問
            assert app._has_xyz_field() and app._holder_bar.winfo_ismapped() in (True, 1, None), "holder 沒有問"
            _h0 = dict(app._view)
            app.set_holder("垂直板")
            root.update()
            assert app.holder() == "垂直板" and app._view.get("holder_ok") and M.FIELD_HOLDER == "垂直板"
            _modes = {app.tree.set(i, "mode") for i in app.tree.get_children()}
            assert any("B∥y" in str(x) for x in _modes), _modes
            app.plot()
            _plot_done()
            assert any("B∥y" in M.plain(x.get_xlabel()) for x in app.fig.axes), [x.get_xlabel() for x in app.fig.axes]
            app.set_holder("平行板")
            # 中途換 holder：從某一筆開始改成垂直板（之前的照平行板）；清單「只看 B⊥ / 只看 B∥」照每一段
            _fr = [r for r in app.db.runs() if app.run_field_axis(r)]
            assert len(_fr) >= 2, len(_fr)
            _split = _fr[len(_fr) // 2].run_id
            app.set_holder_from(_split, "垂直板")
            root.update()
            assert app.holder_for(_fr[0].run_id) == "平行板" and app.holder_for(_split) == "垂直板"
            assert f"run {_split} 起" in app.holder_summary(), app.holder_summary()
            _cells = {int(i): str(app.tree.set(i, "mode")) for i in app.tree.get_children()}
            if _fr[0].run_id in _cells and _split in _cells:
                assert "B⊥" in _cells[_fr[0].run_id] and "B∥y" in _cells[_split], _cells
            app.dir_var.set("只看 B⊥")
            app._fill_tree()
            _vis = app._visible_runs()
            assert _vis and all(app.run_field_role(r) == "perp" for r in _vis) and _split not in [r.run_id for r in _vis]
            app.dir_var.set("只看 B∥")
            app._fill_tree()
            assert {r.run_id for r in app._visible_runs()} == {r.run_id for r in _fr if r.run_id >= _split}
            app.dir_var.set(app.DIR_FILTERS[0])
            app._fill_tree()
            with M.holder_as(app.holder_for(_split)):
                assert M.symbol(app.run_field_axis(app.db.info(_split)) + "_field", "T") == "B∥y"
            _r_fake = type("R", (), dict(run_id=_split, exp_name="T_30mk, Bz", setpoints=["y_field"]))()
            assert app.run_dir_warning(_r_fake).startswith("實驗描述寫 Bz，但這筆掃的是 y 方向的磁鐵（B∥y）"), \
                app.run_dir_warning(_r_fake)
            # 換 holder 的那一列：清單上面畫分隔線「以下是垂直板」（照 run 排的時候剛好一條）
            app.set_holder_from(_split, "垂直板")
            _bd = app._seg_boundaries()
            assert (str(_split), "垂直板") in _bd, _bd
            app._place_seg_marks()
            # 描述寫錯方向（寫 Bz，其實是 y）：「改描述的顯示」只在軟體裡改，清單不再有 ⚠，可以還原
            _ri = app.db.info(_fr[0].run_id)
            _old_name = _ri.exp_name
            try:
                _ri.exp_name = "IV_test, T_30mk, Bz"
                assert app.run_dir_warning(_ri)
                assert app.fix_desc_dir([_ri.run_id]) == [_ri.run_id]
                assert not app.run_dir_warning(_ri) and app.desc_shown(_ri).endswith(", By　✎"), app.desc_shown(_ri)
                if app.tree.exists(str(_ri.run_id)):
                    assert "⚠" not in str(app.tree.set(str(_ri.run_id), "mode"))
                assert "原本寫" in app.run_info_text([_ri.run_id])
                assert app.fix_desc_dir([_ri.run_id], False) == [_ri.run_id] and app.run_dir_warning(_ri)
                # 同一個 holder 分段裡寫錯的全部一起改（「✎ 這一段（…）全部改」）
                _sids, _snm = app.seg_warn_ids(_ri.run_id)
                assert _ri.run_id in _sids and _snm.startswith("這一段（") and "run " in _snm, (_sids, _snm)
                _lo, _hi = app.seg_range(_ri.run_id)
                assert (_lo is None or _lo <= _ri.run_id) and (_hi is None or _ri.run_id <= _hi), (_lo, _hi)
                assert app.fix_desc_dir(_sids) and not app.seg_warn_ids(_ri.run_id)[0]
            finally:
                _ri.exp_name = _old_name
                app._view.pop("desc_fix", None)
            app.set_holder_from(_split, None)
            assert app.holder_segments() == [] and app._seg_boundaries() == []
            app._view.pop("holder_ok", None)
            app._view.pop("holder", None)
            app._update_holder_bar()
            app._apply_gate_roles()
            assert M.FIELD_HOLDER == "平行板"
            app.plot()
            _plot_done()
            _lap("干涉圖案：點一下排除描錯的點")
            # 使用者 2026-12-16：描錯的點在色圖上點一下排除 / 再點放回，每一筆記住，疊圖、CSV 也跟著用
            from .analysis2d import ic_edges as _IE
            _prev_feat = app.current[app.category].name
            _prev_sel = list(app.tree.selection())
            info = app.db.info(runs["map"][0])
            app.probe_bar.select(info.probe)
            app.kind_bar.select("2D:field")
            wait()
            app.tree.selection_set([str(runs["map"][0])])
            app.features.select(_IE.NAME)
            _plot_done()
            _pk = getattr(app.result, "pick", None)
            assert _pk and _pk.get("key") == "edge_exclude" and _pk.get("points"), "描邊頁沒有可以點的點"
            _tool = next(t for t in app._tools if type(t).__name__ == "PickTool")
            _x, _y, _pid, _ax = _pk["points"][len(_pk["points"]) // 2][:4]
            _px, _py = _ax.transData.transform((_x, _y))
            _ev = type("Ev", (), dict(x=float(_px), y=float(_py), inaxes=_ax, button=1, dblclick=False, key=None,
                                      guiEvent=None))()
            _tool.on_press(_ev)
            _tool.on_release(_ev)
            _plot_done()
            assert _pid in str(app.current_param("edge_exclude") or ""), app.current_param("edge_exclude")
            assert "你排除的" in app.result.text and any(t_.startswith("↺ 放回") for t_, _f in app.result.actions)
            _rows = app.result.export["ic_edges"][1]
            _row = int(_pid.replace("-", "+").split("+")[1])
            assert "你排除的" in (_rows[_row][4] + _rows[_row][8]), _rows[_row]
            app.set_params({"edge_exclude": ""})
            _plot_done()
            assert not str(app.current_param("edge_exclude") or "").strip()
            # 拖曳框選一段：一次排除；同一個框再拖一次 → 全部放回
            _pk = app.result.pick
            assert _pk.get("box")
            _ax = _pk["points"][0][3]                          # 重畫過：用新的座標軸
            _tool = next(t for t in app._tools if type(t).__name__ == "PickTool")
            app.canvas.draw()
            _xs = sorted({round(pt_[0], 9) for pt_ in _pk["points"]})
            _x0, _x1 = _xs[len(_xs) // 3], _xs[len(_xs) // 3 + 4]
            _ys = [pt_[1] for pt_ in _pk["points"]]
            (_qx0, _qy0), (_qx1, _qy1) = (_ax.transData.transform((_x0, min(_ys) - 1e-12)),
                                          _ax.transData.transform((_x1, max(_ys) + 1e-12)))
            _want = _tool._in_box(_ax, _qx0 - 1, _qy0 - 1, _qx1 + 1, _qy1 + 1)
            assert len(_want) >= len([pt_ for pt_ in _pk["points"] if _x0 <= pt_[0] <= _x1]) >= 2, len(_want)
            _tb = _tool.toggle_box(_ax, _qx0 - 1, _qy0 - 1, _qx1 + 1, _qy1 + 1)
            assert _tb == ("排除", len(_want)), (_tb, len(_want), _x0, _x1)
            _plot_done()
            _cur = {t_.strip() for t_ in str(app.current_param("edge_exclude")).split(",") if t_.strip()}
            assert _cur == set(_want), (_cur, _want)
            _tool = next(t for t in app._tools if type(t).__name__ == "PickTool")
            _ax = app.result.pick["points"][0][3]
            app.canvas.draw()
            # 重畫後版面可能動了一點（Mac 雲端）：框的像素位置用新的座標軸重算，才會框到同樣那幾點
            (_qx0, _qy0), (_qx1, _qy1) = (_ax.transData.transform((_x0, min(_ys) - 1e-12)),
                                          _ax.transData.transform((_x1, max(_ys) + 1e-12)))
            assert _ax.bbox.width > 0.25 * app.fig.bbox.width, f"圖被擠扁了：{_ax.bbox.width:.0f} px（整張 {app.fig.bbox.width:.0f} px）"
            _hit = _tool._in_box(_ax, _qx0 - 1, _qy0 - 1, _qx1 + 1, _qy1 + 1)
            _same = _tool.points and _tool.points[0][3] is _ax
            _why = (f"框 {_qx0:.1f},{_qy0:.1f}～{_qx1:.1f},{_qy1:.1f}；要 {len(_want)} 點、框到 {len(_hit)} 點；多的 {sorted(set(_hit) - set(_want))[:6]}；"
                    f"座標軸 {_ax.bbox.bounds}、範圍 {_ax.get_xlim()} {_ax.get_ylim()}；畫布 {app.canvas.get_width_height()}／"
                    f"{app.canvas.get_tk_widget().winfo_width()}×{app.canvas.get_tk_widget().winfo_height()}；同一個座標軸 {_same}；"
                    f"圖上 {len(app.fig.axes)} 個座標軸；現在 {app.current_param('edge_exclude')}")
            _tb = _tool.toggle_box(_ax, _qx0 - 1, _qy0 - 1, _qx1 + 1, _qy1 + 1)
            assert _tb[0] == "放回", (_tb, _why)
            _plot_done()
            assert not str(app.current_param("edge_exclude") or "").strip(), (app.current_param("edge_exclude"), _want)
            # v2.144.0：點上下拖 = 移動、斜著拖 = 框選；移過的再按方向鍵細調、右鍵恢復自動
            _tool = next(t for t in app._tools if type(t).__name__ == "PickTool")
            _p144 = [q_ for q_ in _tool.points if q_[1] > 0][len(_tool.points) // 4]
            _ax = _p144[3]
            app.canvas.draw()

            def _ev144(xy, b=1):
                d_ = _ax.transData.inverted().transform(xy)
                return type("Ev", (), dict(x=float(xy[0]), y=float(xy[1]), xdata=float(d_[0]), ydata=float(d_[1]), inaxes=_ax, button=b, dblclick=False,
                                           key=None, guiEvent=None))()
            _a144 = _ax.transData.transform(_p144[:2])
            _b144 = _a144 + np.array([1.0, 25.0])
            _tool.on_press(_ev144(_a144))
            _tool.on_motion(_ev144(_a144 + np.array([0.5, 12.0])))
            assert _tool._mk is not None and _tool._rect is None, "上下拖要變成移動，不是框選"
            _tool.on_motion(_ev144(_b144))
            _tool.on_release(_ev144(_b144))
            _plot_done()
            _want144 = float(_ax.transData.inverted().transform(_b144)[1]) if _ax.figure is app.fig else None
            _dr144 = [q_ for q_ in app._draggables if app._drag_spec(q_).key == "edge_fix"]
            assert len(_dr144) == 1 and str(_p144[2]) + "=" in str(app.current_param("edge_fix")) and "1 列是你移的" in app.result.text, app.current_param("edge_fix")
            assert float(_dr144[0].get_ydata()[0]) > _p144[1] and not str(app.current_param("edge_exclude") or "").strip()
            _y144 = float(_dr144[0].get_ydata()[0])
            from .gui import nudge as _NG144
            assert app._nudge and _NG144._line(app) is _dr144[0], "移完要自動選起來，才能接著按方向鍵"
            assert _NG144.move(app, 5) == "break"
            _plot_done()
            _dr144 = [q_ for q_ in app._draggables if app._drag_spec(q_).key == "edge_fix"]
            assert len(_dr144) == 1 and _y144 < float(_dr144[0].get_ydata()[0]) < _y144 + 3 * 5 * app._drag_spec(_dr144[0]).step
            _tool = next(t for t in app._tools if type(t).__name__ == "PickTool")
            _ax = _dr144[0].axes
            _tool.on_press(_ev144(_ax.transData.transform((_dr144[0].get_xdata()[0], _dr144[0].get_ydata()[0]))))
            assert _tool.press is None, "◆ 自己可以拖：不能又變成排除、框選"
            _sp144 = app._drag_spec(_dr144[0])
            app._drag_write(_sp144, dict(_sp144.menu)["排除這一點"](""))
            _plot_done()
            assert str(_p144[2]) in str(app.current_param("edge_exclude")) and not str(app.current_param("edge_fix") or "").strip()
            app.undo()
            _plot_done()
            assert str(_p144[2]) in str(app.current_param("edge_fix")) and not str(app.current_param("edge_exclude") or "").strip(), "一次 Ctrl+Z 兩個都回來"
            _f144 = os.path.join(TMP.mkdtemp("lta_fix_"), "描邊.json")
            assert app.export_edge_settings(_f144) == _f144
            _t144 = app.current_param("edge_fix")
            next(f_ for t_, f_ in app.result.actions if "恢復自動" in t_)(app)
            _plot_done()
            assert not str(app.current_param("edge_fix") or "").strip() and not [q_ for q_ in app._draggables if app._drag_spec(q_).key == "edge_fix"]
            app.import_edge_settings(_f144, confirm=False)
            _plot_done()
            assert app.current_param("edge_fix") == _t144
            app.set_params({"edge_fix": ""})
            _plot_done()
            TMP.remove(os.path.dirname(_f144))
            _NG144.clear(app)
            _tool = next(t for t in app._tools if type(t).__name__ == "PickTool")
            _ax = _tool.points[0][3]
            app.canvas.draw()
            _a144 = _ax.transData.transform(_tool.points[5][:2])
            _tool.on_press(_ev144(_a144))
            _tool.on_motion(_ev144(_a144 + np.array([20.0, 14.0])))
            assert _tool._mk is None and _tool._rect is not None, "斜著拖照舊是框選"
            _tool.press = None
            _tool._drop_rect()
            # 只有這一筆另外設：小視窗按「好」→ 寫進「每一筆另外設」
            _rid = runs["map"][0]
            _w = dict(app.result.actions)[f"✎ 只有 run {_rid} 另外設描邊…"](app)
            _w._vars["edge_smooth"].set("4")
            _fp = _w._preview()                               # 👁 預覽：視窗裡先描一次
            assert _fp is _w._fig and len(_fp.axes) >= 2 and "預覽 run" in _fp._suptitle.get_text(), [a_.get_title() for a_ in _fp.axes]
            _w._ok()
            _plot_done()
            assert _IE.parse_per_run(app.current_param("edge_per_run")) == {_rid: {"edge_smooth": 4}}, \
                app.current_param("edge_per_run")
            assert f"run {_rid} 用自己的描邊設定" in app.result.text, app.result.text
            dict(app.result.actions)[f"↺ run {_rid} 用回共用的描邊設定"](app)
            _plot_done()
            assert not str(app.current_param("edge_per_run") or "").strip()
            # 排除的點存成小檔、讀回來（換電腦、重新分析不用重點）
            app.set_params({"edge_exclude": f"{_rid}+5, {_rid}-6", "edge_per_run": f"{_rid}: smooth=2"})
            _plot_done()
            _tmpd = TMP.mkdtemp(prefix="lta_edgeset_")
            try:
                _pth = app.export_edge_settings(os.path.join(_tmpd, "e.json"))
                assert _pth and os.path.isfile(_pth)
                app.set_params({"edge_exclude": "", "edge_per_run": ""})
                _plot_done()
                _r = app.import_edge_settings(_pth, confirm=False)
                assert app._edge_plan and app._edge_plan[0]["rid"] == _rid and app._edge_plan[0]["how"] == "GUID 對得上", \
                    app._edge_plan
                _plot_done()
                assert _r and set(str(app.current_param("edge_exclude")).replace(" ", "").split(",")) == \
                    {f"{_rid}+5", f"{_rid}-6"}, app.current_param("edge_exclude")
                assert _IE.parse_per_run(app.current_param("edge_per_run")) == {_rid: {"edge_smooth": 2}}
            finally:
                TMP.remove(_tmpd)
            app.set_params({"edge_exclude": "", "edge_per_run": ""})
            _plot_done()
            # v2.68.0 步驟列：① 描邊 → ② 檢查 → ③ 週期 → ④ 多筆比較（每一步只留那一步的參數和按鈕，看過的打 ✓）
            assert app.current[app.category].name == _IE.NAME and app._steps_of() is _IE.STEPS and app._step_shown
            assert app.set_step(1) == _IE.NAME and app._step_keys == set(_IE.STEP_CHECK)
            _plot_done()
            assert app.current_param("right") == _IE.RIGHTS[0]
            assert app._fix_visible and all(t_.startswith(("✎", "↺", "⇩", "⇧")) for t_ in app._fix_visible), app._fix_visible
            assert {"① 描邊", "② 檢查"} <= app._steps_done[_IE.NAME], app._steps_done   # 真的做完才打 ✓（有描到邊、看過這一筆）
            assert app.step_progress()["② 檢查"][0]
            assert app.set_step(2) == _IE.NAME and app.current_param("right") == _IE.RIGHTS[3]
            _plot_done()
            assert ("③ 週期" in app._steps_done[_IE.NAME]) == bool(re.search(r"ΔB\s*=", app.result.text or "")), \
                (app._steps_done, (app.result.text or "")[:300])
            assert "④ 多筆比較" not in app._steps_done[_IE.NAME]          # 還沒疊過兩筆以上
            assert app.set_step(3) == _IE.OVERLAY_NAME
            _plot_done()
            root.update()
            assert app.current[app.category].name == _IE.OVERLAY_NAME and app._steps_of() is not None
            assert app.set_step(0) == _IE.NAME                      # 疊圖頁的 ① → 跳回描邊頁的那一步
            _plot_done()
            root.update()
            assert app.current[app.category].name == _IE.NAME and app._step_i.get(_IE.NAME) == 0, app._step_i
            assert app.set_step(None) == _IE.NAME and app._step_keys is None
            app.set_params({"right": _IE.RIGHTS[0]})
            _plot_done()
            # 2D 色塊點一下格子 → 跳到那一筆的描邊頁
            app.features.select(_prev_feat)
            _plot_done()
            assert _IE.goto_run(app, _rid) and app.current[app.category].name == _IE.NAME
            _plot_done()
            assert [int(i_) for i_ in app.tree.selection()] == [_rid]
            # v2.165.0（使用者 2026-12-27「把隨著磁場會變化的 Ic 描出來…都畫成正的電流疊在一起」）：色圖一鍵 → 描出來；點一下排除、上下拖、復原、輔助線
            _lap("描出隨磁場變的 Ic")
            from .analysis2d import ic_trace as _IT65
            app.features.select("色圖（微分 dZ/dF）+ 點擊切線")
            _plot_done()
            _go65 = [f_ for t_, f_ in app.result.actions if t_.startswith("描出 Ic")]
            assert len(_go65) == 1, [t_ for t_, _f in app.result.actions]
            _go65[0](app)
            _plot_done()
            assert app.current[app.category].name == _IT65.NAME and {i_ for i_ in app.tree.selection()} == {str(runs["map"][0])}, "正負都有掃的一張：不用再選別張"
            _pk65 = app.result.pick
            assert _pk65["key"] == "tr_exclude" and len(_pk65["points"]) > 20 and "Ic" in app.result.text

            def _at65(pid):
                """圖上那一點（重畫後要用新的座標軸）→ (點, 事件產生器)。"""
                q_ = next(p_ for p_ in app.result.pick["points"] if p_[2] == pid)
                app.canvas.draw()

                def ev(dy=0.0):
                    px_, py_ = q_[3].transData.transform(q_[:2])
                    d_ = q_[3].transData.inverted().transform((px_, py_ + dy))
                    return type("Ev", (), dict(x=float(px_), y=float(py_ + dy), xdata=float(d_[0]), ydata=float(d_[1]), inaxes=q_[3], button=1, dblclick=False,
                                               key=None, guiEvent=None))()
                return q_, ev
            _id65 = _pk65["points"][len(_pk65["points"]) // 3][2]
            _q65, _ev65 = _at65(_id65)
            _tool = next(t for t in app._tools if type(t).__name__ == "PickTool")
            _tool.on_press(_ev65())
            _tool.on_release(_ev65())
            _plot_done()
            assert str(app.current_param("tr_exclude")).strip() == _id65, app.current_param("tr_exclude")
            app.undo()
            _plot_done()
            assert not str(app.current_param("tr_exclude") or "").strip(), "Ctrl+Z 要放回來"
            _q65, _ev65 = _at65(_id65)                                       # 上下拖 = 移動那一點
            _tool = next(t for t in app._tools if type(t).__name__ == "PickTool")
            _tool.on_press(_ev65())
            for _d65 in (6, 14, 24):
                _tool.on_motion(_ev65(_d65))
            _tool.on_release(_ev65(24))
            _plot_done()
            assert _id65 in str(app.current_param("tr_fix")) and not str(app.current_param("tr_exclude") or "").strip(), (app.current_param("tr_fix"), app.current_param("tr_exclude"))
            _n65 = next(p_ for p_ in app.result.pick["points"] if p_[2] == _id65)
            assert abs(_n65[1]) != abs(_q65[1]), "移過的點要畫在新的位置"
            app.set_params({"tr_fix": ""})
            _plot_done()
            assert any("反過來" in b_[0] for b_ in app._aux_buttons()), [b_[0] for b_ in app._aux_buttons()]
            app.set_params({"tr_flip": True})
            _plot_done()
            assert any("反過來" in str(l_.get_label()) for ax_ in app.fig.axes for l_ in ax_.lines), "輔助：負電流的磁場也反過來"
            app.set_params({"tr_flip": False})
            app.features.select(_IE.NAME)
            _plot_done()
            _lap("功能整理：釘選、最近用過、下一步、共用找 Ic")
            # v2.67.0（使用者 2026-12-16「整理一下 都做」）
            from .analysis2d import _common as _C2, switching as _SW2, dynes_fulton as _DF2
            _an = {a_.func: a_ for a_ in app.analyses["2D"]}
            _a_sw, _a_df = _an[_SW2.switching], _an[_DF2.dynes_fulton]
            _keep = {st_: dict(app.saved_params.get(st_, {})) for st_ in {a_.store_key for a_ in app.analyses["2D"]}}
            _pins0, _rec0 = dict(app.gui_settings.get("feat_pins") or {}), dict(app.gui_settings.get("feat_recent") or {})
            app.features.select(_a_sw.name)
            _plot_done()
            assert app._feat_list("feat_recent")[0] == _a_sw.name and _a_sw.name in app.features.quick
            app.toggle_feature_pin(_a_sw.name)
            assert _a_sw.name in app._feat_list("feat_pins") and app.features.pins == [_a_sw.name]
            assert _a_sw.name not in app.features.recent                # 釘選的不重複列在最近用過
            app.toggle_feature_pin(_a_sw.name)
            assert _a_sw.name not in app._feat_list("feat_pins")
            _nx = [t_ for t_ in app._fix_actions_shown if t_.startswith("下一步 → ")]
            assert "下一步 → 超電流分布 J(x)" in _nx, app._fix_actions_shown
            _fn = dict(app._fix_list)["下一步 → 超電流分布 J(x)"]
            app._run_fix(_fn, "下一步 → 超電流分布 J(x)")
            _plot_done()
            assert app.current[app.category].name == _a_df.name
            # 共用「切換電流怎麼找」：J(x) 改成斜率法，Ic vs B 跟著改；舊的 df_thr 也可以用
            app.set_params({"ic_method": _C2.IC_METHODS[1]})
            _plot_done()
            assert app.saved_params.get(_a_sw.store_key, {}).get("ic_method") == _C2.IC_METHODS[1]
            app.set_params({"ic_method": _C2.IC_METHODS[0], "df_thr": 0.3})
            _plot_done()
            assert str(app.current_param("thr")) == "0.3" and "ic_method" not in app.saved_params.get(_a_sw.store_key, {}), \
                (app.current_param("thr"), app.saved_params.get(_a_sw.store_key, {}).get("ic_method"))
            for st_, v_ in _keep.items():                               # 不影響後面的測試
                app.saved_params[st_] = v_
            app._apply_saved_params()
            app.gui_settings["feat_pins"], app.gui_settings["feat_recent"] = _pins0, _rec0
            app.tree.selection_set(_prev_sel)                 # 回到原本的功能、選取（後面的測試接著用）
            app._on_select()
            app.features.select(_prev_feat)
            _plot_done()
            _lap("怎麼做（說明）")
            from . import helptext as Hh
            _hn = "手動調整磁場中心 B₀"
            assert Hh.SECTION_HELP.get("對準磁場中心 B₀") == _hn and "X 軸平移" in Hh.howto_text(_hn)
            for _n, _h in Hh.HOWTO.items():                 # 每一則：有原因、步驟；「→ 前往」的功能、「→ 打開」的動作都存在
                assert _h["why"] and len(_h["steps"]) >= 2, _n
                if _h.get("feature"):
                    assert any(a_.name == _h["feature"] for l_ in app.analyses.values() for a_ in l_), (_n, _h["feature"])
                if _h.get("action"):
                    assert _h["action"] in app._guide().action_map(app), (_n, _h["action"])
            _hc = app.show_howto(_hn)
            try:
                _hc.open(("howto", _hn))
                _txt = " ".join(str(w_.cget("text") or "") for w_ in _hc._labels)
                assert len(_hc._labels) >= len(Hh.HOWTO[_hn]["steps"]) + 2, len(_hc._labels)
                assert not _txt.strip() or ("X 軸平移" in _txt and "清掉 X 軸平移" in _txt), _txt[:300]
                assert any(t_ == ("howto", _hn) for _t, t_, _x in _hc.entries)
            finally:
                _hc.win.destroy()
            assert any(e_[0] == f"❔ 怎麼做：{_hn}" for e_ in app._guide()._entries(app))
            # 照目前的功能推薦：從 Ic vs B 的說明打開 → 目錄最上面先列「和「Ic vs B」有關的怎麼做」（門檻、B₀ 在前面）
            _hc = app._guide().HelpCenter(app, ("feature", "切換電流 Ic vs B（磁場）"))
            try:
                _stars = [t_[1] for _t, t_, _x in _hc.entries if _t.startswith("★ ")]
                assert set(_stars[:2]) == {"找切換電流 Ic：門檻、斜率法", "手動調整磁場中心 B₀"}, _stars
                assert _hc.entries[2][0].startswith("— ❔ 和「") and _hc.entries[2][1] is None, _hc.entries[2]   # 0 = 功能地圖、1 = 開始之前
                _hc.open(("feature", "切換電流 Ic vs B（磁場）"))       # 功能說明頁：「❔ 怎麼做（這個功能常用到的）」
            finally:
                _hc.win.destroy()
            _cp = app._guide().CommandPalette(app)          # Ctrl+K 沒打字：跟目前功能有關的「怎麼做」在最上面
            try:
                _cp.var.set("")
                _cp.refresh()
                if _cp.related:                          # ⭐ 最常用、🕘 最近用過（有 label 的）之後，第一個是有關的「怎麼做」
                    _first = next(e_ for e_ in _cp.shown if id(e_) not in _cp.labels)
                    assert _first[0] in _cp.related, (_first[0], _cp.related)
            finally:
                _cp.win.destroy()
            _lap("功能地圖、按鈕和參數在哪一區")
            # v2.67.0（使用者 2026-12-17「方便使用者找到想找的功能」）：F1 的「🗺 功能地圖」、每個按鈕記的區域和畫面上一樣
            _check_regions(app, Hh)
            _hc = app._guide().HelpCenter(app, ("map", None))
            try:
                root.update()
                _hc.open(("map", None))
                assert {"header", "left", "params", "icons", "status"} <= set(_hc.map_regions), _hc.map_regions
                assert _hc.entries[0][1] == ("map", None), _hc.entries[0]
                _ka = next(k_ for k_, a_ in enumerate(Hh.ACTIONS) if a_[3] == "clim")
                assert any(t_ == ("action", _ka) for _t, t_, _x in _hc.entries)
                _hc.open(("action", _ka))
                _txt = " ".join(str(w_.cget("text") or "") for w_ in _hc._labels)
                assert not _txt.strip() or "圖上方那一排按鈕" in _txt, _txt[:200]
                _cur = app.current[app.category]
                _p0 = next((q_ for q_ in _cur.params if not getattr(q_, "per_item", False)), None)
                if _p0 is not None:
                    _hc.open(("param", (_cur.name, _p0.key)))
            finally:
                _hc.win.destroy()
            _cur = app.current[app.category]
            _adv = getattr(app, "_adv", None) or {}
            if _adv.get("keys"):                             # 收在「進階設定」裡的參數：帶過去時自動打開、捲過去
                _was = app._adv_open(_adv["store"])
                if _was:
                    app._toggle_adv(_adv["store"])
                _k_adv = _adv["keys"][-1]
                assert app._guide().reveal_param(app, _cur.name, _k_adv) and app._revealed_param == _k_adv
                assert app._adv_open(_adv["store"]), "帶到進階設定裡的參數時要自動打開"
                if not _was:
                    app._toggle_adv(_adv["store"])
            _ent = [e_ for e_ in app._guide()._entries(app) if e_[0].startswith("⚙ 🎚 色階")]
            assert _ent and _ent[0][1].startswith("在：右邊：圖上方那一排按鈕"), _ent[:1]
            # 第二批（使用者 00:59「都做吧」）：Ctrl+K 同義字、找不到時最接近的、Shift+Enter 只帶我去、最常用
            _G = app._guide()
            _cp = _G.CommandPalette(app)
            try:
                _cp.var.set("colorbar")
                _cp.refresh()
                assert _cp.shown and _cp.shown[0][0].startswith("⚙ 🎚 色階"), [e_[0] for e_ in _cp.shown[:3]]
                _cp.var.set("zzqq 色階")
                _cp.refresh()
                assert _cp.nearest and any(e_[4] == "action:map" for e_ in _cp.shown), [e_[0] for e_ in _cp.shown]
                assert app.misses.list()[0]["q"] == "zzqq 色階"
                _cp.var.set("colorbar")
                _cp.refresh()
                _n_clim = app.usage.count("action:clim")
                _cp.lb.selection_clear(0, "end")
                _cp.lb.selection_set(0)
                _cp.run(point=True)                      # 只帶我去：不執行、不算用了一次
                assert app.usage.count("action:clim") == _n_clim
            finally:
                try:
                    _cp.win.destroy()
                except Exception:
                    pass
            _top0 = app.usage.top(1)
            for _i in range((app.usage.count(_top0[0]) if _top0 else 0) + 2):    # 比目前用最多的還多
                app.use("howto:手動調整磁場中心 B₀")
            _items = _G._entries(app)
            assert _G.top_used(app, _items, 3)[0][4] == "howto:手動調整磁場中心 B₀"
            _cp = _G.CommandPalette(app)
            try:
                _cp.var.set("")
                _cp.refresh()
                _star = [_cp.labels[id(e_)] for e_ in _cp.shown if _cp.labels.get(id(e_), "").startswith("⭐ ")]
                assert _star and _star[0].startswith("⭐ ❔ 怎麼做：手動調整磁場中心"), _star[:2]
            finally:
                _cp.win.destroy()
            # v2.143.0（使用者 2026-12-24「尋找介面可以紀錄曾經尋找過哪些功能 就不用重複尋找了」）
            app.found.clear()
            _cp = _G.CommandPalette(app)
            assert not _cp.clear_btn.winfo_manager(), "沒有紀錄時不用列「清掉」"
            _cp.var.set("colorbar")
            _cp.refresh()
            _k143 = _cp.shown[0][4]
            _cp.lb.selection_clear(0, "end")
            _cp.lb.selection_set(next(i_ for i_, r_ in enumerate(_cp._rows) if r_ == 0))
            _cp.run(point=True)
            app.found.add("find_setting:圖例", "圖例")
            assert [r_["key"] for r_ in app.found.rows] == ["find_setting:圖例", _k143] and app.found.word(_k143) == "colorbar"
            _cp = _G.CommandPalette(app)
            try:
                root.update()
                assert _cp.lb.get(0).startswith("── 🕘 找過的（2）") and "圖例" in _cp.lb.get(1), [_cp.lb.get(i_) for i_ in range(4)]
                assert "colorbar" in _cp.lb.get(2) and _cp.lb.get(2).startswith("🕘 ") and _cp.shown[1][4] == _k143, _cp.lb.get(2)
                assert _cp.lb.curselection() == (1,) and _cp.clear_btn.winfo_manager(), "標題列不能被選到"
                _cp.move(1)
                assert _cp._sel_index() == 1
                _cp.move(-1)
                _cp.forget()                                 # Delete：只清選到的那一個
                assert [r_["key"] for r_ in app.found.rows] == [_k143] and _cp.shown[0][4] == _k143
                _cp.var.set("color")                         # 打一樣的字（或開頭）→ 上次選的在最上面
                assert _cp.shown[0][4] == _k143 and _cp.labels[id(_cp.shown[0])].startswith("🕘 ")
                _cp.var.set("")
                _cp.forget(all_=True)
                assert not app.found.rows and not _cp.lb.get(0).startswith("── 🕘")
            finally:
                _cp.win.destroy()
            _hc = _G.HelpCenter(app, ("map", None))
            try:
                assert any(t_.startswith("⭐ ❔ 手動調整磁場中心") for t_, _g, _x in _hc.entries)
                _hc.q.set("zzqq 色階")
                assert _hc.nearest and ("map", None) in _hc.shown
                _hc.q.set("")
                _hc.open(("map", None))
                assert "icons" in getattr(_hc, "eyes", {}) and "keys" not in _hc.eyes
                _G.point_region(app, "icons")
                _G.point_action(app, "icons: 🎚 色階")
                _tmpm = TMP.mkdtemp("lta_map_")
                try:
                    _p1 = _G.export_map_csv(app, os.path.join(_tmpm, "map.csv"))
                    with open(_p1, encoding="utf-8-sig") as f_:
                        _lines = f_.read().splitlines()
                    assert _lines[0].startswith("在哪裡,種類,名稱,用了幾次") and _lines[0].endswith(",建議") and len(_lines) > 80, _lines[:2]
                    assert any("手動調整" not in l_ and ",按鈕 / 選單,🎚 色階" in l_ for l_ in _lines)
                    _p2 = _G.export_map_pdf(app, os.path.join(_tmpm, "map.pdf"))
                    assert os.path.getsize(_p2) > 2000
                finally:
                    TMP.remove(_tmpm)
            finally:
                _hc.win.destroy()
            # ❓ 這是什麼？：點到的東西在哪一區、做什麼；按鈕不會被按到（bindtags 最前面多一層，結束時拿掉）
            _wi = _G.WhatIs(app)
            _bt = app.tree.bindtags()
            if isinstance(_bt, tuple):
                assert _bt[0] == _G.WhatIs.TAG
            _wi.stop()
            _bt = app.tree.bindtags()
            if isinstance(_bt, tuple):
                assert _G.WhatIs.TAG not in _bt
            _d = _wi.describe(app._pin_btn)
            assert _d[0] == "icons" and _d[2].startswith("📌") and _d[3] and "🎚 色階（直方圖 · gamma）" in _d[4], _d   # 窄的時候只剩圖示
            _ww = _wi.show(app._pin_btn)
            _ww.destroy()
            # 參數篩選：參數多的功能才出現；打字只留相關的，清掉回到原本的樣子
            _pf_prev = app.current[app.category].name
            _many = max(app.analyses[app.category], key=lambda a_: len(a_.params)).name
            if _many in getattr(app.features, "cards", {}):
                app.features.select(_many)
                _plot_done()
            _np = len(app._param_widgets)
            if _np >= app.PARAM_FILTER_MIN:
                assert app._pf_want and (app._pf_shown or app._pf_btn.winfo_manager()), "參數多的功能要出現「篩選參數」（矮的時候是 ⌕）"
                # v2.146.0：參數那一欄矮 → 「存圖大小」收進存圖設定、篩選收成 ⌕；夠高就放回來；換來的高度真的給參數
                _tight46 = app._mid_is_tight
                app.MID_TIGHT = 0                                  # 只這個測試：高度一律算夠
                app._mid_tight(500)
                root.update()
                assert app._pf_frame.winfo_manager() and not app._pf_btn.winfo_manager() and app.export_cb.winfo_manager()
                _h46 = app.param_scroll.winfo_height()
                app.MID_TIGHT = 10 ** 5
                app._mid_tight(500)
                for _ in range(5):
                    root.update()
                    time.sleep(0.02)
                assert not app._pf_frame.winfo_manager() and app._pf_btn.winfo_manager() and not app.export_cb.winfo_manager()
                assert app._export_btn.winfo_manager() and app.title_entry.winfo_manager(), "存圖設定、標題一定要留著"
                assert app.param_scroll.winfo_height() >= _h46 + T.px(20), (_h46, app.param_scroll.winfo_height())
                app._pf_btn.invoke()
                assert app._pf_frame.winfo_manager(), "按 ⌕ 要展開篩選"
                app.param_filter_var.set("門檻")
                app._place_filter_row()
                app._pf_btn.invoke()
                assert not app._pf_frame.winfo_manager() and not app.param_filter_var.get(), "再按一次收起，篩選一起清掉（不能藏著還在篩）"
                del app.MID_TIGHT
                app._mid_tight(T.px(app.MID_TIGHT) + (-60 if _tight46 else 200))
                _lab0 = next(q_.label for q_ in app.current[app.category].params if q_.key in app._param_widgets)
                app.param_filter_var.set(_lab0[:3])
                assert app._pf_active and 1 <= app._pf_n <= _np, (app._pf_n, _np, _lab0)
                app.param_filter_var.set("")
                assert not app._pf_active and app._pf_n is None
            # 第三批（使用者 01:42 貼回 12 項）：參數照用了幾次排上面、● 改過 N 項、☰ 組合
            if _np >= app.PARAM_FILTER_MIN:
                _cur3 = app.current[app.category]
                app._panel_cache = {}                      # _param_order 是建參數區時記的：重建一次才是這個功能的
                app._build_params()
                _vis_keys = list(app._param_order)
                _last = next(q_ for q_ in _cur3.params if q_.key == _vis_keys[-1])
                for _i in range(app.AUTO_BASIC_MIN):
                    app.use(f"param:{_last.label}")
                app._auto_basic_test = True
                try:
                    app._panel_cache = {}
                    app._build_params()
                    _np_pins = len(app._pin_list("pinned_params", _cur3.store_key))
                    assert _last.key in app._auto_pins and _last.key in app._param_order[:_np_pins + len(app._auto_pins)], \
                        (app._param_order[:4], _last.key, app._auto_pins)
                finally:
                    app._auto_basic_test = False
                    app._panel_cache = {}
                    app._build_params()
                assert app._param_order == _vis_keys, (app._param_order[:4], _vis_keys[:4])   # 關掉自動就回到原本的順序
            _cur3 = app.current[app.category]
            _q3 = next((q_ for q_ in _cur3.global_params if q_.kind == "bool" and not q_.per_item), None)
            if _q3 is not None:
                _n0 = len(app.changed_params())
                app.set_params({_q3.key: not bool(_q3.default)})
                _plot_done()
                assert len(app.changed_params()) == _n0 + 1 and "改過" in app.prm_changed.cget("text") if \
                    isinstance(app.prm_changed.cget("text"), str) else len(app.changed_params()) == _n0 + 1
                assert app.save_preset("測試組合") >= 1 and "測試組合" in app.presets()
                assert any("測試組合" in l_ for l_ in _menu_labels(app._preset_menu()))
                app.set_params({_q3.key: bool(_q3.default)})
                _plot_done()
                assert app.apply_preset("測試組合")
                _plot_done()
                assert str(app.current_param(_q3.key)) == str(not bool(_q3.default)), app.current_param(_q3.key)
                app.undo(None)
                _plot_done()
                assert app.delete_preset("測試組合") and "測試組合" not in app.presets()
                app.set_params({_q3.key: bool(_q3.default)})
                _plot_done()
            if app.current[app.category].name != _pf_prev:
                app.features.select(_pf_prev)
                _plot_done()
            # 文字結果分段：摘要一行 + 可以收起的段落（⚠ 預設打開）
            _body = "摘要：Ic = 1 μA\n\n描邊\na\nb\nc\n\n週期\nd\ne\n\n⚠ 注意事項\nf\ng"
            app._set_text("測試", _body)
            _fd = {f_["title"]: f_ for f_ in app._folds}
            assert set(_fd) == {"描邊", "週期", "⚠ 注意事項"} and _fd["⚠ 注意事項"]["open"], _fd
            _k1 = _fd["描邊"]["k"]
            _was1 = _fd["描邊"]["open"]
            assert app.toggle_text_fold(_k1) is (not _was1) and app.toggle_text_fold(_k1) is _was1
            # 一鍵按鈕很多：只顯示 3 個，其他收進「⋯ 更多」（分組、照用了幾次排）
            _acts = [(f"⇩ 存檔 {i_}", lambda: None) for i_ in range(3)] + [("→ 跳過去", lambda: None),
                                                                          ("↺ 放回", lambda: None), ("其他東西", lambda: None)]
            for _i in range(4):
                app.use(app._fix_key("↺ 放回"))
            app._show_fixes(_acts)
            assert len(app._fix_visible) == app.FIX_VISIBLE and "↺ 放回" in app._fix_visible, app._fix_visible
            assert len(app._fix_actions_shown) == 6 and len(app._fix_more) == 3
            _ml = _menu_labels(app._fix_more_menu([(t_, f_) for t_, f_ in _acts if t_ in app._fix_more]))
            assert any(l_.startswith("— ") for l_ in _ml), _ml
            app._show_fixes([])
            # 第一次開的小導覽：三張小卡，「知道了」之後不再跳
            _seen0 = app.gui_settings.get("intro_seen")
            _iw = app.show_intro_tour(0)
            assert _iw is not None and app._intro_win is _iw
            assert app.show_intro_tour(1) is not None and app.show_intro_tour(3) is None and app.gui_settings["intro_seen"]
            if _seen0 is None:
                app.gui_settings.pop("intro_seen", None)
            # 這是什麼：點圖裡面（座標區、X 軸…）
            _wi = _G.WhatIs(app)
            _wi.stop()
            try:
                _cvw = app.canvas.get_tk_widget()
                _ax0 = next(a_ for a_ in app.fig.axes if a_.get_visible())
                _bb = _ax0.get_window_extent(app.fig.canvas.get_renderer())
                _hh = app.fig.canvas.get_width_height()[1]
                _part = _wi.figure_part(_bb.x0 + _bb.width / 2, _hh - (_bb.y0 + _bb.height / 2))
            except Exception:
                _cvw, _part = None, "figure"
            if _part != "figure":
                assert _part in ("axes", "colorbar", "legend"), _part
                _wwin = _wi.show(_cvw, 0, 0, _bb.x0 + _bb.width / 2, _hh - (_bb.y0 + _bb.height / 2))
                assert _wi.last[0] == "figure" and _wi.last[2] in ("圖（座標區）", "色條（色階）", "圖例"), _wi.last
                _wwin.destroy()
            _wwin = _wi.show(app.text)
            assert _wi.last[0] == "text" and "摘要" in _wi.last[3], _wi.last
            _wwin.destroy()
            # 找不到的字 → 加成同義字；Ctrl+K 打數字也找得到參數（旁邊寫現在的值）
            _cp = _G.CommandPalette(app)
            try:
                _cp.var.set("qqzz")
                _cp.refresh()
                assert _cp.nearest
            finally:
                _cp.win.destroy()
            _hc = _G.HelpCenter(app, ("map", None))
            try:
                _hc.open(("map", None))
                assert "qqzz" in _hc.miss_links, list(_hc.miss_links)
                _hc.ask_synonym("qqzz", means="色階")
                assert "qqzz" not in [x_["q"] for x_ in app.misses.list()]
                assert "qqzz" not in getattr(_hc, "miss_links", {})
            finally:
                _hc.win.destroy()
            _cp = _G.CommandPalette(app)
            try:
                _cp.var.set("qqzz")
                _cp.refresh()
                assert not _cp.nearest and _cp.shown[0][0].startswith("⚙ 🎚 色階"), [e_[0] for e_ in _cp.shown[:3]]
                _cp.var.set("曲線 間距")
                _cp.refresh()
                _pe = [e_ for e_ in _cp.shown if e_[0].startswith("　·")]
                assert not _pe or "＝" in _pe[0][0], _pe[:1]
            finally:
                _cp.win.destroy()
            # 第四批（v2.68.0，使用者 10:46）：組合匯出 / 匯入、結果檔記組合；★ 自動放上面可以關；這是什麼點參數；
            # 功能地圖只看常用；Ctrl+K「改成」；每月整理
            import copy as _cpy
            _cur4 = app.current[app.category]
            _q4 = next((q_ for q_ in _cur4.global_params if q_.kind == "bool" and not q_.per_item), None)
            if _q4 is not None:
                app.set_params({_q4.key: not bool(_q4.default)})
                _plot_done()
                assert app.save_preset("匯出測試") >= 1
                _tmp4 = TMP.mkdtemp("lta_preset_")
                try:
                    _pp = app.export_presets(os.path.join(_tmp4, "p.json"))
                    with open(_pp, encoding="utf-8") as f_:
                        _pd = json.load(f_)
                    assert _pd["format"] == "lta-presets" and "匯出測試" in _pd["presets"] and _pd["store"] == _cur4.store_key
                    _info4 = app.preset_info()
                    assert _info4 == {"name": "匯出測試", "changed": []}, _info4
                    _rd = app._result_data({})
                    assert _rd["provenance"]["preset"]["name"] == "匯出測試", _rd["provenance"].get("preset")
                    app.delete_preset("匯出測試")
                    assert app.import_presets(_pp) == 1 and "匯出測試" in app.presets()
                    assert app.import_presets(_pp) == 1 and set(app.presets()) >= {"匯出測試"}   # 一樣的不重複
                    with open(os.path.join(_tmp4, "bad.json"), "w", encoding="utf-8") as f_:
                        json.dump({"format": "別的"}, f_)
                    assert app.import_presets(os.path.join(_tmp4, "bad.json")) == 0
                finally:
                    TMP.remove(_tmp4)
                app.delete_preset("匯出測試")
                app._preset_used.pop(_cur4.store_key, None)
                app.set_params({_q4.key: bool(_q4.default)})
                _plot_done()
            # ⑥ ★ 自動放上面的參數：右鍵「不要自動放上面」
            if len(app._param_widgets) >= app.PARAM_FILTER_MIN:
                app._panel_cache = {}
                app._build_params()
                _lastk = app._param_order[-1]
                _lastq = next(q_ for q_ in _cur4.params if q_.key == _lastk)
                for _i in range(app.AUTO_BASIC_MIN):
                    app.use(f"param:{_lastq.label}")
                app._auto_basic_test = True
                try:
                    app._panel_cache = {}
                    app._build_params()
                    assert _lastk in app._auto_pins
                    app.set_no_auto(_cur4.store_key, _lastk, True)
                    assert _lastk not in app._auto_pins and _lastk in app._pin_list("no_auto_params", _cur4.store_key)
                    app.set_no_auto(_cur4.store_key, _lastk, False)
                    assert _lastk in app._auto_pins
                finally:
                    app._auto_basic_test = False
                    app._panel_cache = {}
                    app._build_params()
            # ⑧「這是什麼？」點到參數：直接打開那個參數的說明（和「❔ 怎麼做」）
            _pk = next(iter(app._param_widgets))
            _pw = app._param_widgets[_pk]
            _hcw = _G.WhatIs(app)
            _hcw.stop()
            _hcp = _hcw.show(_pw[1] if _pw[1] is not None else _pw[0])
            try:
                assert isinstance(_hcp, _G.HelpCenter) and _hcw.last[2] == _pk, _hcw.last
                _hcp.open(("param", (_cur4.name, _pk)))
                assert isinstance(getattr(_hcp, "param_howtos", None), list)
            finally:
                _hcp.win.destroy()
            from . import helptext as _HTx
            assert "手動調整磁場中心 B₀" in _HTx.howtos_for_param("x0")
            # ⑨ 功能地圖「只看我常用的」
            _mm0 = app.gui_settings.get("map_mine")
            app.gui_settings["map_mine"] = True
            for _i in range(_G.MAP_MINE_MIN):
                app.use(f"feature:{_cur4.name}")
            _hc = _G.HelpCenter(app, ("map", None))
            try:
                _hc.open(("map", None))
                _n_mine = _hc.map_items
                app.gui_settings["map_mine"] = False
                _hc._pages.clear()
                _hc.open(("map", None))
                assert 1 <= _n_mine < _hc.map_items, (_n_mine, _hc.map_items)
            finally:
                _hc.win.destroy()
                app.gui_settings["map_mine"] = _mm0
            # ⑩ Ctrl+K「改成」：選了參數直接改值（Ctrl+Z 復原）
            assert _G.parse_set("門檻 改成 0.3") == ("門檻", "0.3") and _G.parse_set("改名") is None
            _qn = next((q_ for q_ in _cur4.global_params if q_.kind in ("int", "float") and not q_.per_item
                        and q_.key in app._param_widgets), None)
            if _qn is not None:
                _old_v = app.current_param(_qn.key)
                _new_v = (float(_qn.default or 0) + 1) if _qn.kind == "float" else int(_qn.default or 0) + 1
                _ents = _G.set_param_entries(app, _G._entries(app), _qn.label, str(_new_v))
                assert _ents and _ents[0][0].startswith(f"✎ {_qn.label} 改成"), [e_[0] for e_ in _ents[:3]]
                _ents[0][3]()
                _plot_done()
                assert float(app.current_param(_qn.key)) == float(_new_v), app.current_param(_qn.key)
                app.undo(None)
                _plot_done()
                assert str(app.current_param(_qn.key)) == str(_old_v)
                _cpk = _G.CommandPalette(app)
                try:
                    _cpk.var.set(f"{_qn.label} 改成 {_new_v}")
                    _cpk.refresh()
                    assert _cpk.shown and _cpk.shown[0][0].startswith("✎ "), [e_[0] for e_ in _cpk.shown[:2]]
                finally:
                    _cpk.win.destroy()
            # ⑫ 每月整理：找不到的字、參數建議（收進進階 / 拿出來），一鍵套用、復原
            _ms0 = app.gui_settings.get("monthly_seen")
            _pin0 = _cpy.deepcopy(app.gui_settings.get("pinned_params") or {})
            _dem0 = _cpy.deepcopy(app.gui_settings.get("demoted_params") or {})
            app.misses.add("zzqq 每月")
            app.gui_settings.pop("monthly_seen", None)
            assert _G.monthly_due(app)
            _hc = _G.HelpCenter(app)
            try:
                root.update()
                _hc.open(("monthly", None))
                assert app.gui_settings["monthly_seen"] == _G._month() and "zzqq 每月" in _hc.monthly["misses"]
                assert not _G.monthly_due(app)                          # 同一個月只提醒一次
            finally:
                _hc.win.destroy()
            _adv = {"demote": [(_cur4.store_key, _pk, "x", _cur4.name)], "pin": [], "misses": [], "enough": True}
            assert _G.apply_advice(app, _adv) == 1 and _pk in app._pin_list("demoted_params", _cur4.store_key)
            assert _G.undo_advice(app) and _pk not in app._pin_list("demoted_params", _cur4.store_key)
            app.misses.remove("zzqq 每月")
            app.gui_settings["pinned_params"], app.gui_settings["demoted_params"] = _pin0, _dem0
            if _ms0 is None:
                app.gui_settings.pop("monthly_seen", None)
            else:
                app.gui_settings["monthly_seen"] = _ms0
            app._panel_cache = {}
            app._build_params()
            _lap("複製資訊、儀器設定、自動更新間隔")
            from .core import snapshot as SNPt
            # 像 plottr 的 Copy Meta / Show Info：圖右上角「ⓘ」、run 清單右鍵
            _ids_p = app._plotted_ids()
            assert _ids_p and getattr(app, "_axinfo_lab", None) is not None, _ids_p
            _CBc.copy_image = lambda png, **kw: (os.path.getsize(png) > 0, "已複製到剪貼簿")
            try:
                _info = app.copy_run_info(_ids_p)
                assert f"資料庫：{app.db.name}" in _info and "GUID：" in _info and f"run {_ids_p[0]}" in _info \
                    and "實驗描述：" in _info and "開啟：yeep://lta/open?" in _info, _info
                assert app.copy_run_figure(_ids_p) is True              # 已經畫好的：直接複製
            finally:
                _CBc.copy_image = _old_cb
            _sw = app.show_snapshot(_ids_p[:1])
            root.update()
            assert any(r[0] == ("lockin", "frequency") for r in app._snap_rows), app._snap_rows[:3]
            _sw.q.set("frequency")
            root.update()
            assert [r[0] for r in app._snap_rows] == [("lockin", "frequency")], app._snap_rows
            _sw.toggle_fig([("lockin", "frequency")])                # 視窗的「📌 加到圖上」：再按一次拿掉
            assert app.snap_fig_paths() == [("lockin", "frequency")]
            _sw.toggle_fig([("lockin", "frequency")])
            assert app.snap_fig_paths() == []
            _sw.toggle_col(("lockin", "amplitude"))                  # 「▦ 當清單的一欄」：再按一次拿掉
            assert app.snap_col() == ("lockin", "amplitude")
            _sw.toggle_col(("lockin", "amplitude"))
            assert app.snap_col() is None
            _plot_done()
            _two = [r.run_id for r in app.db.runs()[:2]]
            _sw2 = app.show_snapshot(_two)                             # 兩筆：只看不一樣的
            root.update()
            assert _sw2.two and ("gate", "volt") in [r[0] for r in app._snap_rows] and \
                ("lockin", "frequency") not in [r[0] for r in app._snap_rows], app._snap_rows
            assert "gate › volt：" in _sw2.copy()
            _sw2.win.destroy()
            # 自動更新間隔、正在量的那筆標「● 量測中…」（不會進圖檔）
            _keep_live = app.gui_settings.get("live_s")
            app.set_live_s(5)
            assert app.live_s() == 5
            if _keep_live is None:
                app.gui_settings.pop("live_s", None)
            else:
                app.gui_settings["live_s"] = _keep_live
            assert not any(app._run_in_progress(r) for r in _ids_p)    # 合成資料都量完了
            _rip = app._run_in_progress
            app._run_in_progress = lambda r: True
            try:
                app._update_live_badge()
                assert app._live_text.startswith("● 量測中… run ") and "秒更新" in app._live_text, app._live_text
                # v2.151.0：「● 量測中…」排在圖的下面（圖的外面），不是貼在圖上——以前剛好蓋住最下面那張圖的 X 軸名稱
                root.update()
                assert app._live_lab.winfo_manager() == "pack" and app._live_lab.master is app._panel_host.master
                if root.winfo_viewable():
                    assert app._live_lab.winfo_rooty() >= app._panel_host.winfo_rooty() + app._panel_host.winfo_height() - 1, "不能疊在圖上"
                # 已量多久、還要多久（使用者 2026-12-16）：自己填總點數 → 寫幾 %、還要約…；清掉回到自動
                _r_live = app._live_ids[0]
                _n_live = app.db.info(_r_live).n_points
                app.set_eta_total(_r_live, _n_live * 2)
                assert "50 %" in app._live_text and "已量" in app._live_text, app._live_text
                assert app._live_eta[_r_live]["total"] == _n_live * 2 and "你填的" in app._live_eta[_r_live]["detail"]
                assert getattr(app, "_eta_job", None) is not None                  # 每 30 秒倒數一次
                app.set_eta_total(_r_live, None)
                assert str(_r_live) not in (app._view.get("eta_total") or {})
            finally:
                app._run_in_progress = _rip
            # 量測中：色圖上「最新」那條細線（不存進圖檔）
            _ax_live = next((x for x in app.fig.axes if getattr(x, "_lta_last_scan", None)), None)
            assert _ax_live is not None, [getattr(x, "_lta_last_scan", None) for x in app.fig.axes]
            app._run_in_progress = lambda r: True
            _vis_exp = []
            app._export_figure_inner = lambda fig, path, ex=None, dpi=None: (_vis_exp.append(
                [a_.get_visible() for x in fig.axes for a_ in list(x.lines) + list(x.texts) if a_.get_gid() == "lta_live"]),
                "test")[1]
            try:
                app._update_live_badge()
                _live_arts = [a_ for a_ in _ax_live.lines if a_.get_gid() == "lta_live"]
                assert len(_live_arts) == 1, _live_arts
                _tmp_live = TMP.mkdtemp("lta_live_")
                try:
                    app._export_figure(app.fig, os.path.join(_tmp_live, "x.png"))
                finally:
                    TMP.remove(_tmp_live)
                assert _vis_exp and _vis_exp[0] and not any(_vis_exp[0]), _vis_exp     # 存圖時藏起來
                assert all(a_.get_visible() for a_ in _live_arts)                         # 存完回來
            finally:
                app._run_in_progress = _rip
                del app._export_figure_inner
            app._update_live_badge()
            assert app._live_text == "" and not [a_ for a_ in _ax_live.lines if a_.get_gid() == "lta_live"]
            root.update()
            assert not app._live_lab.winfo_manager(), "量完了：那一列收起來，高度還給圖"
            # ⓘ 儀器設定「加到圖上」：標題下面一行；「當清單的一欄」：背景讀、可以篩選
            app.set_snap_on_fig(("lockin", "frequency"), True, replot=False)
            assert app.snap_fig_line(app.last_items) == "frequency = 17.77 Hz", app.snap_fig_line(app.last_items)
            app.plot()
            _plot_done()
            _st_txt = app.fig._suptitle.get_text() if getattr(app.fig, "_suptitle", None) is not None else ""
            assert _st_txt.endswith("frequency = 17.77 Hz"), _st_txt
            app.set_snap_on_fig(("lockin", "frequency"), False, replot=False)
            assert app.snap_fig_paths() == []
            app.set_snap_col(("gate", "volt"))
            for _ in range(300):
                app._poll_queue() if hasattr(app, "_poll_queue") else None
                root.update()
                if app._snap_col_vals:
                    break
                time.sleep(0.01)
            assert app._snap_col_vals and "snap" in app._tree_base_cols, (len(app._snap_col_vals), app._tree_base_cols)
            _rid0 = app.db.runs()[0].run_id
            _v0 = SNPt.number(app._snap_col_vals[_rid0])
            app.filter_var.set(f"volt={_v0 - 0.5:g}..{_v0 + 0.5:g}")
            assert [r.run_id for r in app._visible_runs()] == [_rid0] or \
                all(abs(SNPt.number(app._snap_col_vals[r.run_id]) - _v0) <= 0.5 for r in app._visible_runs()), \
                [r.run_id for r in app._visible_runs()]
            app.filter_var.set("")
            app.set_snap_col(None)
            assert "snap" not in app._tree_base_cols
            # 🎚 色階旁邊的「Δ 減平均」一鍵開關，Ctrl+Z 復原
            _sm0 = app.submean_on()
            app.toggle_submean()
            assert app.submean_on() != _sm0 and any(st["key"] == "submean" for st in app._pipeline["steps"])
            app.undo()
            assert app.submean_on() == _sm0
            _plot_done()
            _tb_b = getattr(app.toolbar, "_buttons", None)
            if isinstance(_tb_b, dict):                      # 本機的假 Tk 沒有真的工具列
                _tb_rel = [w.cget("relief") for w in _tb_b.values()]
                assert len(_tb_rel) == 5 and all(r == "flat" for r in _tb_rel), _tb_rel
            _lap("乾淨的介面：按鈕收進「⋯ 更多」、找功能")
            # v2.76.0（使用者 2026-12-18「按鈕介面太複雜…一般人也要一目瞭然；功能放在哪，使用者也要能用關鍵字找到」）
            assert app._rows_exclusive(), "樣式列預設要一次只開一列"
            assert not app._migrate_clean_ui(), "乾淨版面的一次性設定跑了第二次"
            _cat76 = app.category
            try:
                for _c76, _shown, _hidden in (("1D", {"pipe", "erase", "copy", "focus"}, {"clim", "cut", "notes", "pin", "labels"}),
                                              ("2D", {"pipe", "clim", "copy", "focus", "erase"}, {"notes", "pin", "labels"})):
                    app.category = _c76
                    app._apply_overflow()
                    root.update()
                    for _k76 in _shown:                       # 窄視窗（雲端）時 OVERFLOW 的也收進「⋯ 更多」
                        _exp76 = app.OVERFLOW[_k76] if (app._icons_compact and _k76 in app.OVERFLOW) else \
                            app.TINY_IN[_k76] if (app._icons_tight() and _k76 in app.TINY_IN) else "bar"
                        assert app.icon_where(_k76) == _exp76 and app.icon_shown(_k76) == (_exp76 == "bar"), \
                            (_c76, _k76, app._icons_compact)
                    for _k76 in _hidden:
                        assert not app.icon_shown(_k76), (_c76, _k76)
                    _labs76 = " ".join(l_ for l_, _f in app._more_items())
                    assert "📌" in _labs76 and "📝" in _labs76 and "✎" in _labs76, _labs76
                    assert ("🎚" in _labs76) == (_c76 == "2D" and app._icons_compact), _labs76
                    _packed76 = app._icon_group_main.pack_slaves() if hasattr(app._icon_group_main, "pack_slaves") else None
                    if _packed76 is not None and isinstance(_packed76, (list, tuple)):
                        assert app._out_btn in _packed76 and all(b_ in _packed76 for b_ in app._group_btns.values()), _packed76
                        assert app._notes_btn not in _packed76 and app._raw_btn not in _packed76, _packed76
                    # v2.140.0（使用者 2026-12-24「非常多功能都藏在更多裡面」）：照要做的事分，每個選單不超過十項、沒有重複
                    for _g76 in app.MENU_GROUPS:
                        _it76 = [l_ for l_, _f in app._menu_items(_g76) if l_]
                        assert 3 <= len(_it76) <= 10, (_g76, len(_it76), "選單太長要再分，不要又變成一長串")
                    _all76 = [l_ for l_, _f in app._more_items() if l_]
                    assert len(set(_all76)) == len(_all76), _all76
                app.category = "1D"
                app._apply_overflow()
                assert app.icon_where("clim") == "2D" and app.icon_where("notes") == "cmp" and app.icon_where("raw") == "proc"
                # 找功能：收在「比較」「畫面」的按鈕 → 閃那一個、狀態列說在裡面；2D 才有的 → 說要切到 2D
                from .gui import guide as _G76
                _G76.point_action(app, "icons: 📌 釘選")
                assert "比較" in app._last_point_msg, app._last_point_msg
                _G76.point_action(app, "icons: 🎚 色階")
                assert "2D" in app._last_point_msg, app._last_point_msg
                _G76.point_action(app, "icons: 比較 → 📌 釘選目前的圖")
                assert "比較" in app._last_point_msg, app._last_point_msg
                _cmp76 = app._icons_compact                 # 窄螢幕：按鈕只剩圖示也找得到
                try:
                    app._icons_compact = True
                    for _k76 in app._icon_texts:
                        app._apply_icon_text(_k76)
                    app._apply_overflow()
                    for _w76 in ("icons: 📌 釘選", "icons: Δ 減平均", "icons: 比較 → 📝 分析筆記"):
                        _G76.point_action(app, _w76)
                        assert "比較" in app._last_point_msg or "處理" in app._last_point_msg, (_w76, app._last_point_msg)
                    _G76.point_action(app, "icons: ⌫ 修 noise")
                    assert "›  ›" not in app._last_point_msg and "2D" not in app._last_point_msg, app._last_point_msg
                finally:
                    app._icons_compact = _cmp76
                    for _k76 in app._icon_texts:
                        app._apply_icon_text(_k76)
            finally:
                app.category = _cat76
                app._apply_overflow()
            from . import helptext as _H76
            assert _H76.split_where(next(a_[4] for a_ in _H76.ACTIONS if a_[3] == "palette"))[0] == "header"
            _pal76 = app._find_open("跳點")                   # 標題列的搜尋框：打的字帶到 Ctrl+K
            try:
                assert _pal76.var.get() == "跳點" and _pal76.shown, "找功能沒有帶字過去"
                assert any("橡皮擦" in str(x_[0]) for x_ in _pal76.shown[:8]), [x_[0] for x_ in _pal76.shown[:8]]
            finally:
                _pal76.win.destroy()
            assert app._find_var.get() in (app.FIND_HINT, app.FIND_SHORT)
            _lap("現在用不到的參數收起來、沒有回程時不畫空的圖")
            # v2.136.0（使用者 2026-12-24 同意）：目前設定用不到的參數原地收起來，選了會用到的方式就自己出現
            _sel136, _cat136, _cur136 = [int(i_) for i_ in app.tree.selection()], app.category, dict(app.current)
            try:
                from .analysis1d import sweep_compare as _SC136
                _r136 = next(r_ for r_ in app.db.runs() if r_.is_2d and r_.condition == "field")
                app.select_run_ids([_r136.run_id])
                app.features.select("切換電流 Ic vs B（磁場）")
                root.update()
                _a136 = app.current["2D"]
                _st136 = app.saved_params.get(_a136.store_key)
                _st136 = dict(_st136) if _st136 is not None else None
                _q136 = next(q_ for q_ in _a136.params if q_.key == "ic_method")
                _seen = lambda: {k_ for k_, (l_, w_) in app._param_widgets.items() if (w_ if w_ is not None else l_).grid_info()}
                for _c136, _in136, _out136 in ((_q136.choices[0], "thr", "ic_win"), (_q136.choices[1], "ic_win", "thr"), (_q136.choices[2], "thr", "ic_win"), (_q136.choices[3], "edge_method", "ic_win"),
                                               (_q136.choices[-1], "tr_by", "edge_method")):
                    app.set_params({"ic_method": _c136})
                    root.update()
                    app._refresh_active()
                    root.update()
                    assert _in136 in _seen() and _out136 not in _seen(), (_c136, sorted(_seen()))
                assert "用不到" in app.param_frame._lta_unused_lab.cget("text")
                assert app.toggle_unused() and "ic_win" in _seen(), "點「還有 N 個」沒有顯示出來"
                assert not app.toggle_unused() and "ic_win" not in _seen()
                assert app.reveal_param("ic_win") and "ic_win" in _seen(), "從搜尋跳過來要看得到"
                app.toggle_unused(False)
                if _st136 is None:
                    app.saved_params.pop(_a136.store_key, None)
                else:
                    app.saved_params[_a136.store_key] = _st136
                app._panel_cache = {}
                app._build_params()
                # 沒有回程：不畫空的座標軸，寫要選什麼、給按鈕
                _one136 = next(r_ for r_ in app.db.runs() if not r_.is_2d and r_.mode not in ("transfer", "voltage_bias"))
                app.select_run_ids([_one136.run_id])
                app.features.select(_SC136.NAME)
                app.plot()
                root.update()
                assert not [ax_ for ax_ in app.fig.axes if ax_.axison], "沒有東西可以比較時不要畫空的座標軸"
                assert app.result.actions and "來回掃" in app.result.actions[0][0], app.result.actions
                _got136 = _SC136.select_return_runs(app)
                assert _got136 is None or [int(i_) for i_ in app.tree.selection()] == [_got136], _got136
            finally:
                for _c136 in ("1D", "2D"):                      # 兩邊原本選的功能都放回去
                    app.current[_c136] = _cur136[_c136]
                if _sel136:
                    app.select_run_ids(_sel136)
                app.features.select(_cur136[_cat136].name)
                root.update()
                assert app.category == _cat136, (app.category, _cat136)
            _lap("白話那一行、點了一定有圖、提示不蓋住視窗")
            from .gui import plainbar as _PB137
            from .gui.widgets import Tooltip as _Tp137
            _keep137 = (app.gui_settings.get("plain_on"), app.gui_settings.get("auto_pick"), [int(i_) for i_ in app.tree.selection()])
            try:
                _plot_done()                                     # 換選取、換功能之後的那次重畫先畫完（不然開始頁還在）
                assert not app._plain_bar.winfo_manager() or app.ui_simple(), "完整模式預設不顯示白話那一行"
                assert _PB137.toggle(app, True) and app._plain_bar.winfo_manager() == "pack" and app._plain_text, (
                    app._plain_bar.winfo_manager(), app._plain_text, app._work_open, app._noise_bar, app.current[app.category].name)
                _w137 = _PB137.show(app)
                root.update()
                assert _w137 is not None and app._plain_win is not None and _PB137.show(app) is None and app._plain_win is None, "再點一次要收起"
                assert not _PB137.toggle(app, False) and not app._plain_bar.winfo_manager()
                assert any("白話說明" in l_ for l_, _f in app._more_items())
                # 使用者點了種類 / 功能、還沒選資料 → 先選一筆；程式自己切換的不動
                _s137 = app._suspend
                app._suspend = True
                app.tree.selection_remove(app.tree.selection())
                app._suspend = _s137
                _Tp137._press = None
                assert app._auto_pick() is None and not app.tree.selection(), "不是使用者點的不要自己選"
                _Tp137._note_press()
                _got137 = app._auto_pick()
                assert _got137 and [int(i_) for i_ in app.tree.selection()] == [_got137], _got137
                assert "先顯示" in app.status_var.get()
            finally:
                _Tp137._press = None
                for _k137, _v137 in zip(("plain_on", "auto_pick"), _keep137):
                    app.gui_settings.pop(_k137, None) if _v137 is None else app.gui_settings.__setitem__(_k137, _v137)
                app._relayout_head()
                if _keep137[2]:
                    app.select_run_ids(_keep137[2])
                root.update()
            _lap("run 很少時清單縮矮、文字寬度的快取")
            from .gui.widgets import text_width as _tw138
            assert _tw138(app.plot_title.cget("font"), "測試 abc") == _tw138(app.plot_title.cget("font"), "測試 abc") > 0
            _keep138 = {k_: getattr(app, k_, None) for k_ in ("_mid_fitted", "_mid_base", "_mid_manual")}
            _pos138, _many138 = app._mid_paned.get_sash(0), len(app.tree.get_children())
            try:
                app._mid_manual, app._mid_fitted = False, None
                app._mid_paned.set_sash(0, _pos138 + 60)
                root.update()
                _q138 = app.filter_var.get()
                app.filter_var.set("#沒有這個標籤的")
                app._fill_tree()
                root.update()
                assert app._fit_list() is None or app._mid_fitted is None, "一筆都沒有時回到原本的位置"
                app.filter_var.set(_q138)
                app._fill_tree()
                root.update()
                for _i138 in app.tree.get_children()[2:]:
                    app.tree.detach(_i138)
                _new138 = app._fit_list()
                if isinstance(_new138, int):
                    assert _new138 <= app._mid_base, (_new138, app._mid_base)
                app._mid_manual = True
                assert app._fit_list() is None, "自己拖過分隔線就不要再自動動"
            finally:
                for k_, v_ in _keep138.items():
                    setattr(app, k_, v_)
                app._mid_fitted = None
                app._mid_paned.set_sash(0, _pos138)
                app._fill_tree()
                root.update()
                assert len(app.tree.get_children()) == _many138
                # v2.164.0：⚛ 可能看到的物理：平常收著、點一下打開、再點一下收起來；「我會用了」之後也找得到
                _phy164 = {k_: app.gui_settings.get(k_) for k_ in ("physics_open", "help_hidden")}
                try:
                    for _hid164 in ([], [app.current[app.category].name]):
                        app.gui_settings.update(physics_open=False, help_hidden=_hid164)
                        app._build_params()
                        root.update()
                        assert app.param_frame._phy_box is None and app.param_frame._phy_lab.winfo_manager() == "pack" and "▸" in app.param_frame._phy_lab.cget("text")
                        assert app.toggle_physics() is True
                        root.update()
                        _t164b = " ".join(str(w_.cget("text")) for w_ in app.param_frame._phy_box.winfo_children() if w_.winfo_class() == "Label")
                        assert "怎麼量：" in _t164b and "→" in _t164b and "小心" in _t164b, _t164b[:80]
                        assert app.param_frame._phy_box.winfo_width() <= app.param_frame.winfo_width() + 2, "不能超出參數區"
                        assert app.toggle_physics() is False and app.param_frame._phy_box is None
                finally:
                    for k_, v_ in _phy164.items():
                        app.gui_settings.pop(k_, None) if v_ is None else app.gui_settings.__setitem__(k_, v_)
                    app._build_params()
                    root.update()
                # v2.164.0（使用者 2026-12-26 影片）：1D 清單的磁場欄、描述捲到底看得完、描述可以省略、雙擊磁場只列一樣的
                _inf164 = [app.db.info(int(i_)) for i_ in app.tree.get_children()[:3]]
                _old164 = [r_.exp_name for r_ in _inf164]
                _st164 = {k_: app.gui_settings.get(k_) for k_ in ("desc_omit", "tree_cols_off", "tree_cols_on", "recent_searches")}
                _flt164, _leg164, _srt164 = app.filter_var.get(), app.legend_var.get(), app.sort_var.get()
                _long164 = "IV_I+_1, V+_2, V-_3, I-_4, T_2.4k, By_-2.5mT, " + "a very long remark " * 6 + "END"
                try:
                    if len(_inf164) >= 2:
                        _inf164[0].exp_name, _inf164[1].exp_name = _long164, "IV_I+_1, V+_2, V-_3, I-_4, T_2.4k"
                        app._fill_tree()
                        root.update()
                        _i0, _i1 = str(_inf164[0].run_id), str(_inf164[1].run_id)
                        assert "B" in app._tree_shown and app.tree.set(_i0, "B") == "By −2.5 mT" and app.tree.set(_i1, "B") == "—", app._tree_shown
                        assert "名稱裡的磁場：By −2.5 mT" in str(app._row_tip_text(_i0))
                        app._fit_tree_columns()
                        from tkinter import font as _tkf164, ttk as _ttk164
                        _need164 = _tkf164.Font(font=_ttk164.Style().lookup("Treeview", "font") or "TkDefaultFont").measure(_long164)
                        assert int(app.tree.column("name", "width")) >= _need164, "描述欄要跟內容一樣寬，左右捲到底才看得完"
                        app.set_desc_omit("pins", True)
                        app.set_desc_omit("B", True)
                        assert app.tree.set(_i1, "name").endswith("IV, T_2.4k") and "By_" not in app.tree.set(_i0, "name") and "有省略" in app.tree.heading("name", "text")
                        assert _long164 in str(app._row_tip_text(_i0)), "滑鼠提示照樣是完整的"
                        _m164 = app.tree_cols_menu_build()
                        assert _m164._omit_menu.index("end") == 3
                        _m164.destroy()
                        app.set_desc_omit("pins", False)
                        app.set_desc_omit("B", False)
                        app.filter_by_field(int(_i0))
                        app._fill_tree()
                        assert app.tree.get_children() == (_i0,), (app.filter_var.get(), app.tree.get_children())
                        app.filter_var.set(_flt164)
                        app.legend_var.set("磁場 (run)")
                        app.sort_var.set("磁場")
                        assert app._label(_inf164[0]) == f"By −2.5 mT ({_i0})" and app._label(_inf164[1]).startswith("B = 0")
                        assert [r_.run_id for r_ in sorted(_inf164[:2][::-1], key=app._run_sort_key())] == [int(_i0), int(_i1)], "負的磁場排在 0 前面"
                finally:
                    for r_, n_ in zip(_inf164, _old164):
                        r_.exp_name = n_
                    for k_, v_ in _st164.items():
                        app.gui_settings.pop(k_, None) if v_ is None else app.gui_settings.__setitem__(k_, v_)
                    app.filter_var.set(_flt164)
                    app.legend_var.set(_leg164)
                    app.sort_var.set(_srt164)
                    app._fill_tree()
                    root.update()
                if app._plot_job is not None:                 # 重填清單排了一次重畫：後面的測試會直接改 app.category，不要留到那時候才畫
                    app.root.after_cancel(app._plot_job)
                    app._plot_job = None
            _lap("同一類的參數放一起")
            # 使用者 2026-12-15：同一類功能放一起比較好找 →「對準磁場中心 B₀」「色階」「右邊的切線」各一區、上面有小標題
            app._panel_cache = {}                           # 重建參數區（不用快取）
            app._build_params()
            root.update()
            order_ = app._param_order
            b0_keys = [k for k in ("shift", "b0_thr", "x0", "cross_pct", "aux_b0line") if k in order_]
            assert len(b0_keys) == 5, order_
            i0_ = order_.index(b0_keys[0])
            assert order_[i0_:i0_ + 5] == b0_keys or set(order_[i0_:i0_ + 6]) >= set(b0_keys), order_
            assert order_.index("vmin") == order_.index("range") + 1 and order_.index("vmax") == order_.index("vmin") + 1, order_
            assert "對準磁場中心 B₀" in app._section_heads and "色階" in app._section_heads, list(app._section_heads)
            # 使用者 2026-12-16：多一點說明 → 小標題旁的 ❔ 打開「怎麼做」那一則（例如怎麼手動調 B₀）
            assert {"對準磁場中心 B₀", "色階", "右邊的切線"} <= set(app._section_help), list(app._section_help)
            # 使用者 2026-12-16（影片）：捲參數區時滑鼠剛好在下拉選單上，色盤 hot → magma → cividis 跟著換 → 滾輪不換選項
            assert getattr(root, "_lta_no_wheel", False)
            _cbs = [w_ for w_ in app.param_frame.winfo_children()
                    if w_.winfo_class() == "TCombobox" and len(w_.cget("values") or ()) > 1]
            if _cbs:
                _cb = _cbs[0]
                _v0 = _cb.get()
                for _d in (-120, 120, -120):
                    try:
                        _cb.event_generate("<MouseWheel>", delta=_d, x=3, y=3)
                    except tk.TclError:
                        pass
                    root.update()
                assert _cb.get() == _v0, (_v0, _cb.get())
            _h_b0 = next(h for h in app._section_all if h["sec"] == "對準磁場中心 B₀")
            _sh_txt = _h_b0["title"].cget("text")
            # v2.114.0：小標題寫「附加」；先設成展開（預設收不收看有沒有在用，另外在下面測）
            st_cm0 = app.current[app.category].store_key
            _d14 = dict(app.gui_settings.get("sec_closed") or {})
            _d14[st_cm0] = []
            app.gui_settings["sec_closed"] = _d14
            app._apply_adv() if (getattr(app, "_adv", None) or {}).get("keys") else app._apply_sections()
            root.update()
            _sh_txt = _h_b0["title"].cget("text")
            assert _sh_txt is None or str(_sh_txt).startswith("▾ 附加 · 對準磁場中心 B₀"), _sh_txt
            # 小標題點一下收起那一區（依功能記住），再點一下展開
            app._toggle_section(st_cm0, "對準磁場中心 B₀")
            root.update()
            assert {"shift", "x0", "cross_pct"} <= app._sec_hidden_keys, app._sec_hidden_keys
            assert "對準磁場中心 B₀" in app.gui_settings["sec_closed"][st_cm0]
            _sh_txt = _h_b0["title"].cget("text")
            assert _sh_txt is None or (str(_sh_txt).startswith("▸ 附加 · 對準磁場中心 B₀") and "項）" in str(_sh_txt)), _sh_txt
            app._panel_cache = {}                           # 重建也記得收起來
            app._build_params()
            root.update()
            assert {"shift", "x0"} <= app._sec_hidden_keys, app._sec_hidden_keys
            app._toggle_section(st_cm0, "對準磁場中心 B₀")
            root.update()
            assert not app._sec_hidden_keys and "對準磁場中心 B₀" not in app.gui_settings["sec_closed"][st_cm0]
            # 畫完圖：小標題右邊寫目前狀態（自動 B₀ = … / 手動 / 只掃一邊）
            _plot_done()
            assert app._sec_status.get("對準磁場中心 B₀", "").startswith(("自動", "手動", "只掃一邊", "沒有平移")), \
                app._sec_status
            # 點色圖上「建議 B₀」的虛線 = 按「對準 B₀」（X 軸平移填那個位置）
            from .analysis2d._common import suggest_mark as _smk
            _axm = app.fig.axes[0]
            _xs = float(np.mean(_axm.get_xlim()))
            _smk(_axm, _xs)
            _ev = type("E", (), dict(name="button_press_event", button=1, inaxes=_axm,
                                     x=float(_axm.transData.transform((_xs, 0))[0]),
                                     y=float(_axm.transAxes.transform((0, 0.5))[1])))()
            assert app._suggest_hit(_ev) is not None and abs(app._suggest_hit(_ev) - _xs) < 1e-9
            _ev.x += 40
            assert app._suggest_hit(_ev) is None                # 離虛線遠的地方照舊（加切線）
            _ev.x -= 40
            _pv = app.param_vars[app.current[app.category].store_key]
            _x0_old = _pv["x0"].get()
            assert app._suggest_click(_ev) and abs(float(_pv["x0"].get()) - _xs) < 1e-4 * max(1, abs(_xs)), _pv["x0"].get()
            _plot_done()
            app.undo()
            _plot_done()
            assert _pv["x0"].get() == _x0_old, (_pv["x0"].get(), _x0_old)
            # 「跨過 0 太少就提醒」所有功能共用：色圖改了，切換電流頁也跟著改；Ctrl+Z 兩邊一起回來
            st_cm = app.current[app.category].store_key
            from .core import registry as _RGs
            st_sw = next(x.store_key for lst in _RGs.ANALYSES.values() for x in lst if x.name == "切換電流 Ic vs B（磁場）")
            app.param_vars[st_cm]["cross_pct"].set("20")
            root.update()
            assert app.saved_params.get(st_sw, {}).get("cross_pct") == "20", app.saved_params.get(st_sw)
            app.undo()
            _plot_done()
            assert "cross_pct" not in app.saved_params.get(st_sw, {}) and \
                app.param_vars[st_cm]["cross_pct"].get() == "10", (app.saved_params.get(st_sw), )
            _lap("手動色階的上下限")
            # 手動色階的上下限：不是手動時預填現在色圖的範圍（不記進 Ctrl+Z）；切到手動時存起來
            from .gui.clim_ui import color_meshes as _cm
            lo_c, hi_c = _cm(app.fig)[0].get_clim()
            pv = app.param_vars[app.current[app.category].store_key]
            assert pv["vmin"].get() == f"{lo_c:.4g}" and pv["vmax"].get() == f"{hi_c:.4g}", \
                (pv["vmin"].get(), lo_c, pv["vmax"].get(), hi_c)
            n_hist = len(app._history)
            pv["range"].set("手動")
            _plot_done()
            sp = app.saved_params[app.current[app.category].store_key]
            assert sp.get("vmin") == f"{lo_c:.4g}" and sp.get("vmax") == f"{hi_c:.4g}", sp
            lo2, hi2 = _cm(app.fig)[0].get_clim()
            assert abs(lo2 - float(f"{lo_c:.4g}")) <= 1e-6 * max(abs(lo_c), 1.0), (lo2, lo_c)    # 切到手動：畫面不變
            app.undo()                                      # 色階範圍改回來
            _plot_done()
            assert len(app._history) <= n_hist + 1
            app._set_range_from_row(clear=True)             # 這張圖按「自動」：同類的範圍一起取消
            _plot_done()
            assert app._axis_key(xlab0) not in app._shared_ranges() and xlab0 not in app._shared_ranges(), app._shared_ranges()
            app.features.select("切換電流 Ic vs B（磁場）")
            _plot_done()
            _lap("存圖時記住座標範圍")
            # 存圖時記住座標範圍：用放大鏡框一段存圖 → 重畫（回到整張圖）→ 再存同一張圖自動用那一段；存完畫面放回原樣
            axs_ = app._label_axes(app.fig)
            k0_ = app._range_ax_map[0][0]
            home_ = app._view_lims()
            xa, xb = axs_[k0_].get_xlim()
            zx = (xa + 0.25 * (xb - xa), xa + 0.5 * (xb - xa))
            axs_[k0_].set_xlim(*zx)                         # 像用工具列的放大鏡框一段
            d_sv = TMP.mkdtemp(prefix="lta_saverange_")
            keep_sr = app.gui_settings.get("save_ranges")
            app.gui_settings["save_ranges"] = True
            assert app._save_with(None, path=os.path.join(d_sv, "a.png"))
            assert app._fig_key() in app._save_ranges_store()
            _plot_done()
            assert app._lims_same(app._view_lims(), home_), "重畫要回到整張圖"
            want_, _note = app._ranges_for_save()
            assert want_ and np.allclose(want_[k0_][0], zx), want_
            assert app._save_with(None, path=os.path.join(d_sv, "b.png"))
            assert "上次存這張圖" in app.status_var.get(), app.status_var.get()
            assert app._lims_same(app._view_lims(), home_), "存完要回到畫面原本的範圍"
            app.gui_settings["save_ranges"] = False
            assert app._ranges_for_save() == (None, ""), "關掉「記住座標範圍」就不用"
            app.gui_settings["save_ranges"] = keep_sr
            app._save_ranges_store().pop(app._fig_key(), None)
            _lap("🔬 量測：上方按鈕只有量測電腦、工具選單、控制台")
            from .measure import engine as _Em, backend as _Bm, config as _Cm
            assert app.measure_mode() == "auto"
            shown_m, why_m = app.measure_here(refresh=True)       # 測試電腦：沒授權、沒有 D:\init_fridge.py → 一般電腦
            assert not shown_m and app.measure_btn.winfo_manager() == "", f"一般電腦不該顯示 🔬 量測：{why_m}"
            labs_m = _menu_labels(app._tools_menu_build())
            assert any(lb.startswith("🔬 量測") for lb in labs_m), f"▾ 工具 裡要有 🔬 量測：{labs_m[:6]}"
            assert any(lb.startswith("🔬 上方的量測按鈕") for lb in labs_m)
            assert app._subtitle.winfo_manager() == "pack", "一般電腦照舊顯示英文副標"
            w_head0 = app._header.winfo_reqwidth()
            assert app.set_measure_mode("on") and app.measure_btn.winfo_manager() == "pack"
            root.update()
            assert app._subtitle.winfo_manager() == "", "量測電腦：英文副標換成 🔬 量測"
            assert app._header.winfo_reqwidth() <= w_head0 + 2, \
                f"加了 🔬 量測，標題列變寬了（{w_head0} → {app._header.winfo_reqwidth()}）：小螢幕右邊的按鈕會被擠掉"
            app.measure_btn.event_generate("<Enter>")
            bx_m = app.measure_btn.winfo_rootx() + app.measure_btn.winfo_width()
            assert app.measure_btn.winfo_ismapped() and bx_m <= root.winfo_rootx() + root.winfo_width() + 1, \
                "上方的 🔬 量測按鈕被切掉了"
            cfg_m = _Cm.load(sim=True)
            eng_m = _Em.Engine(cfg_m, _Bm.SimBackend(cfg_m), "sim", sleep=lambda s_: None, dt=0.1)
            eng_m.refresh()
            srv_m = _Em.Server(eng_m)
            import threading as _thr_m
            _thr_m.Thread(target=srv_m.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
            try:
                con_m = app.open_measure(info=_Em.running_info(), where="window")
                root.update()
                assert con_m is not None and con_m.client is not None, "控制台沒有接上引擎"
                assert isinstance(con_m.root, tk.Toplevel) and "量測控制台" in con_m.root.title()
                assert app.open_measure() is con_m, "已經開著的控制台要拿到前面，不要再開一個"
                con_m.close(shutdown_sim=False)
                root.update()
                assert app._measure_alive() is None
                # v2.89.0：預設開在主視窗的分頁；◂ 回到分析、再按 🔬 回來（同一個控制台）、↗ 另開視窗
                assert app.measure_window_mode() == "tab"
                con_t = app.open_measure(info=_Em.running_info())
                root.update()
                assert con_t.embedded and app._measure_shown and not app._body.winfo_ismapped(), "量測分頁沒有蓋住分析頁"
                assert app._measure_view.winfo_ismapped() and con_t.btn_stop.winfo_ismapped()
                vw = app._measure_view
                assert vw.winfo_rootx() + vw.winfo_width() <= root.winfo_rootx() + root.winfo_width() + 1
                assert [b_.cget("text") for b_ in con_t.action_btns] == ["◂ 回到分析", "↗ 另開視窗"]
                con_t.action_btns[0].invoke()
                root.update()
                assert app._body.winfo_ismapped() and not app._measure_view.winfo_ismapped() and not app._measure_shown
                assert app.toggle_measure_view() is con_t and app._measure_shown, "再按 🔬 回到同一個控制台"
                # 量完「📈 在分析頁打開」：切回分析頁、開那個資料庫、選那一筆
                eng_m.start_sweep({"template": "IV", "sweep": "I", "start": -1e-6, "stop": 1e-6, "points": 9, "read": ["V"],
                                   "folder": os.path.join(out or tempfile.gettempdir(), "量測測試")}, wait=True)
                res_m = eng_m.result
                assert res_m and res_m["run_id"] == 1, res_m
                app.measure_open_run(res_m["db"], res_m["run_id"])
                for _ in range(100):
                    root.update()
                    if app.db is not None and os.path.samefile(app.db.path, res_m["db"]) and list(app.tree.selection()) == ["1"]:
                        break
                    time.sleep(0.02)
                assert app._body.winfo_ismapped() and os.path.samefile(app.db.path, res_m["db"]), "沒有打開量完的資料庫"
                assert list(app.tree.selection()) == ["1"], app.tree.selection()
                # v2.111.0：最近開過的資料庫（最新在前、最多 6 個、檔案不在的不列）；沒開資料庫時中間的「開啟資料庫」卡片
                _sv11 = dict(app.gui_settings)
                try:
                    app.gui_settings["recent_dbs"] = []
                    assert app.remember_db(res_m["db"]) is True and app.remember_db(res_m["db"]) is False
                    app.remember_db(db_path)
                    app.gui_settings["last_db"] = db_path
                    for _k11 in range(12):
                        app.remember_db(os.path.join(out or tempfile.gettempdir(), f"不存在_{_k11}.db"))
                    assert len(app.gui_settings["recent_dbs"]) == app.RECENT_N
                    assert app.recent_dbs() == [db_path], app.recent_dbs()      # 不存在的不列；上次開的排第一
                    _card11 = app._show_open_card()                  # （不 root.update()：排著的重畫會把卡片拿掉，那是對的行為）
                    assert app._open_card is _card11 and _card11.winfo_manager() == "place"
                    assert len(app._open_card_btns) == 3, len(app._open_card_btns)
                    assert "開啟資料庫" in app._open_card_btns[0].cget("text")
                    assert "範例資料" in app._open_card_btns[1].cget("text")      # v2.129.0：第一次用的人直接試
                    _row11 = app._open_card_btns[2]                       # v2.135.0：檔名、在電腦的哪裡都看得到
                    _txt11 = " ".join(w_.cget("text") for w_ in _row11.winfo_children())
                    assert os.path.basename(db_path) in _txt11 and os.path.basename(os.path.dirname(db_path)) in _txt11, _txt11
                    app._reset_plot_area()
                    assert app._open_card is None and not _card11.winfo_exists(), "畫圖／換畫面時卡片要拿掉"
                    # v2.134.0：沒有開過別的資料庫 → 四張範例圖；開了資料庫沒選資料 → 這個檔案裡有什麼、一鍵看最新的一筆
                    _rec34 = app.gui_settings.get("recent_dbs"), app.gui_settings.get("last_db")
                    app.gui_settings["recent_dbs"], app.gui_settings["last_db"] = [], None
                    _c34 = app._show_open_card()
                    assert len(_c34._lta_tiles) == 4 and len(app._open_card_btns) == 2, len(app._open_card_btns)
                    app.gui_settings["recent_dbs"], app.gui_settings["last_db"] = _rec34
                    from .gui import startpage as _SP34
                    _c34 = app._show_db_card()
                    _last34 = max(r_.run_id for r_ in app.all_runs if r_.probe in ("4", "2"))
                    assert f"run {_last34}" in app._open_card_btns[0].cget("text") and len(app._open_card_btns) >= 2, (_last34, app._open_card_btns[0].cget("text"), len(app._open_card_btns))
                    _k34 = _SP34.kinds(app)
                    assert sum(n_ for _t, n_, _r in _k34) == len([r_ for r_ in app.all_runs if r_.probe in ("4", "2")]), _k34
                    app._reset_plot_area()
                    assert app._open_last_db() is False, "已經開著資料庫（或自我測試中）不自動開別的"
                    app._empty_state()                               # 有開資料庫：不放卡片、不收文字結果
                    assert app._open_card is None and not getattr(app, "_text_auto_closed", False)
                    _to11 = app._text_open
                    if _to11 and app.gui_settings.get("text_open", True):      # 自動收起 → 有結果時照原本的設定打開
                        app._text_auto_closed = True
                        app._set_text_open(False, save=False)
                        app._text_auto_reopen()
                        root.update()
                        assert app._text_open and not app._text_auto_closed, "有結果時文字結果要自動打開"
                finally:
                    app.gui_settings.clear()
                    app.gui_settings.update(_sv11)
                # v2.110.0：照這筆再量一次（只填表單、不開始量）；跟著量（選最新的 run）
                _sp10 = app.db.measure_spec(1)
                assert _sp10 and _sp10["sweep"] == "I" and _sp10["points"] == 9, _sp10
                _con10 = app._measure_alive()
                _pn10 = _con10.panels[1]
                _pn10.ent["points"].delete(0, "end")
                _pn10.ent["points"].insert(0, "77")
                assert app.remeasure(1) is True
                root.update()
                assert _pn10.ent["points"].get() == "9" and app._measure_shown, _pn10.ent["points"].get()
                assert eng_m.state == "idle" and eng_m.result["run_id"] == 1, "照這筆再量一次不能自己開始量"
                # v2.148.0：換外觀（整個介面重建）時量測控制台要留著——記下來、收掉舊的（引擎不關）、重建完開回來
                import inspect as _ins47
                assert "_measure_keep()" in _ins47.getsource(type(app).rebuild) and \
                    "_measure_reopen(" in _ins47.getsource(type(app).__init__), "rebuild 要把量測控制台開回來"
                con_t.tabs.select(1)
                con_t.sweep.ent["points"].delete(0, "end")
                con_t.sweep.ent["points"].insert(0, "33")
                root.update()
                keep47 = app._measure_keep()
                root.update()
                assert keep47 == {"mode": "sim", "where": "tab", "shown": True, "tab": 1, "geometry": None}, keep47
                assert app._measure_alive() is None and con_t._stop.is_set(), "舊的控制台要收掉、不再一直問引擎"
                assert _Em.running_info() is not None, "收掉控制台不能把引擎關了"
                con_r = app._measure_reopen(keep47)
                root.update()
                assert con_r is not None and con_r is not con_t and con_r.embedded and app._measure_alive() is con_r
                assert app._measure_shown and con_r.tabs.index("current") == 1 and con_r.btn_stop.winfo_ismapped()
                assert con_r.sweep.ent["points"].get() == "33", "表單上打到一半的數字要留著"
                app.show_analysis_view()
                root.update()
                keep47b = app._measure_keep()
                assert keep47b["shown"] is False
                con_r2 = app._measure_reopen(keep47b)
                root.update()
                assert con_r2 is not None and not app._measure_shown and app._body.winfo_ismapped(), "原本在看分析：開回來之後還是在分析頁"
                assert app._measure_keep() is not None and app._measure_keep() is None, "沒有開著 → None"
                assert app._measure_reopen(None) is None
                app.open_measure(info=_Em.running_info())
                root.update()
                assert app._measure_shown
                app.toggle_measure_view()
                root.update()
                assert app.follow_run(1) is True and list(app.tree.selection()) == ["1"]
                assert app.follow_run(987654) is False
                win_p = app.measure_pop_out()
                root.update()
                assert isinstance(win_p.root, tk.Toplevel) and app.gui_settings["measure_window"] == "window"
                win_p.close(shutdown_sim=False)
                app.gui_settings.pop("measure_window", None)
                app.open_db(db_path)
                for _ in range(100):
                    root.update()
                    if app.db is not None and app.db.path == db_path:
                        break
                    time.sleep(0.02)
            finally:
                srv_m.shutdown()
                srv_m.server_close()
            _lap("🔌 指定通道")
            # v2.130.0：別的名稱存的資料庫 → 清單上面提醒 → 指定 → 重新讀；最後換回原本的資料庫
            from .gui import channels_ui as _CU30
            from .measure import dbwriter as _DW30
            _d30, _back30 = TMP.mkdtemp("lta_ch_"), db_path
            try:
                _p30 = os.path.join(_d30, "other_2026-01-01_01.db")
                _w30 = _DW30.SimWriter(_p30, [("dac_ch1", "V", []), ("dmm_v", "mV", ["dac_ch1"])], "I+_1, V+_2, V-_3, I-_4, T_1K", "IV")
                for _i in np.linspace(-1, 1, 21):
                    _w30.add({"dac_ch1": _i, "dmm_v": _i * 0.1})
                _w30.finish()
                assert not app._chan_bar.winfo_ismapped(), "認得的資料庫不能一直提醒"
                app.open_db(_p30, sync=True)
                root.update()
                assert app._chan_bar.winfo_manager() == "pack" and "dac_ch1" in app._chan_lab.cget("text"), app._chan_lab.cget("text")
                _c30 = app.open_channels()
                root.update()
                assert app.open_channels() is _c30, "再開一次是同一個視窗"
                _kv, _uv, _fv, _ub = _c30.rows["dac_ch1"]
                _kv.set(_CU30.LABEL["cur"])
                assert "V" in _c30.warn.cget("text") and "nA" in _ub.cget("values"), "單位說不通要提醒"
                _fv.set("1e-6")
                assert _c30.warn.cget("text") == "" and "I（A）" in _c30.out.cget("text"), (_c30.warn.cget("text"), _c30.out.cget("text"))
                _c30.apply()
                root.update()
                assert app.all_runs[0].setpoints == ["appl_current"] and app.all_runs[0].mode == "current_bias", app.all_runs[0]
                assert app._chan_bar.winfo_manager() == "", "指定完了，提醒那一行要收掉"
                assert "dac_ch1" in str(app._row_tip_text(app.all_runs[0].run_id)), "清單的提示要寫是哪一欄來的"
            finally:
                app.open_db(_back30, sync=True)
                root.update()
                TMP.remove(_d30)
            assert not app.set_measure_mode("auto") and app.measure_btn.winfo_manager() == ""
            assert app._subtitle.winfo_manager() == "pack"
            app.gui_settings.pop("measure_ui", None)
            card_m = app._measure_intro(force=True)                     # 量測電腦第一次：說明卡（看過就不再跳）
            root.update()
            assert card_m is not None and card_m.winfo_exists()
            card_m.done()
            assert app.gui_settings.get("measure_intro_seen") and app._measure_intro() is None
            app.gui_settings.pop("measure_intro_seen", None)
            _lap("收了新版：倒數後自動關掉舊的、開新的")
            restarted = []
            keep_rs = app.restart
            app.restart = lambda: restarted.append(1)
            try:
                w_r = app._auto_restart("9.9.9", delay=0.3, force=True)
                assert w_r is not None and "9.9.9" in w_r.winfo_children()[0].cget("text")
                for _ in range(60):
                    root.update()
                    time.sleep(0.02)
                    if restarted:
                        break
                assert restarted == [1], "倒數完要自動重開"
                w_r = app._auto_restart("9.9.8", delay=5, force=True)
                w_r.finish(False)
                root.update()
                assert restarted == [1] and "先不重開" in app.status_var.get(), app.status_var.get()
                assert app._auto_restart("9.9.8") is None, "同一個版本只問一次（自我測試也不跳）"
                app._compute_job = "busy"                                 # 正在計算：先不重開，做完再說
                try:
                    assert app._auto_restart("9.9.7", delay=0.1, force=True) is None and restarted == [1]
                finally:
                    app._compute_job = None
                app._queue.put(("updated", "9.9.6"))                       # 「立即更新」做完：不用再按確定，直接重開
                for _ in range(60):
                    app._poll_queue()
                    root.update()
                    time.sleep(0.02)
                    if len(restarted) == 2:
                        break
                assert restarted == [1, 1], "更新完要直接重開"
                w_r = app._auto_restart("9.9.5", delay=5, force=True)       # v2.92.0：勾「以後都直接重開」
                w_r.always.set(True)
                w_r.go_now()
                root.update()
                assert restarted == [1, 1, 1] and app.gui_settings.get("restart_no_countdown") is True
                assert app._auto_restart("9.9.4", force=True) is None and restarted == [1, 1, 1, 1], "不倒數：直接重開"
                app.gui_settings.pop("restart_no_countdown", None)
            finally:
                app.restart = keep_rs
            _lap("標題列放不下：按鈕縮成圖示")
            was_c = app._hdr_compact
            app.fit_header(width=app._header.winfo_reqwidth() + 2000)              # v2.98.0：三段（完整 → 兩個字 → 圖示）
            _need0 = app._hdr_needs.get(0, 0)
            _need1 = app._hdr_needs.get(1) or 0
            if not _need1:
                app._set_hdr_level(1)
                root.update_idletasks()
                _need1 = app._header.winfo_reqwidth()
                app._set_hdr_level(0)
                app._hdr_needs[1] = _need1
            if _need1 < _need0:
                assert app.fit_header(width=_need1 + 4) is True and app._hdr_level == 1, app._hdr_level
                assert app._open_btn.cget("text") == "▤ 開檔" and app._refresh_btn.cget("text") == "⟳ 重整"
                assert app._find_var.get() == app.FIND_SHORT, app._find_var.get()
            _sl = app._hdr_right.pack_slaves()
            assert _sl.index(app._refresh_btn) + 1 == _sl.index(app._auto_cb), "「⟳ 重整」要在「自動更新」旁邊"
            assert app.fit_header(width=400) is True and app._settings_btn.cget("text") == "⚙"
            assert app.tools_btn.cget("text") == "▾ 工具" and app._mode_btn.cget("text") in ("🔰", "🧰")
            assert app.fit_header(width=app._hdr_full_need + 400) is False and app._settings_btn.cget("text") == "⚙ 設定"
            app.fit_header()
            root.update()
            app.fit_header()
            root.update()
            hd = app._header
            for wdg in (app._settings_btn, app._auto_cb):
                assert wdg.winfo_rootx() + wdg.winfo_width() <= hd.winfo_rootx() + hd.winfo_width() + 2, \
                    f"標題列縮成圖示後 {wdg.cget('text')} 還是被切掉"
            del was_c
            _lap("結果檔")
            # 結果檔（schema 2）：存圖後問要不要存、存在哪；identity.json 沒有時在小視窗輸入名字
            from .core import identity as _IDx, results as _RSx
            keep_env = os.environ.get(_IDx.ENV)
            os.environ[_IDx.ENV] = os.path.join(d_sv, "Yeep", "identity.json")
            keep_rf = app.gui_settings.get("result_file")
            try:
                assert app._save_with(None, path=os.path.join(d_sv, "c.png"))    # 程式指定路徑存圖：不問
                assert not [f for f in os.listdir(d_sv) if f.endswith(".mtres.json")]
                win_r = app.offer_result_file({"figure": os.path.join(d_sv, "c.png")}, mode="ask")
                assert win_r is not None and hasattr(win_r, "_choose")
                p_r = win_r._choose("same")
                assert p_r and os.path.dirname(p_r) == d_sv and p_r.endswith(".mtres.json"), p_r
                rr = _RSx.read(p_r)
                ids_r = [it.run_id for it in app.last_items]
                assert rr["provenance"]["run_id"] == ids_r[0] and rr["provenance"]["qcodes_guid"], rr["provenance"]
                assert rr["provenance"]["db_path"] == app.db.path and rr["provenance"]["params"], "provenance 不完整"
                assert rr["analysis"]["name"] == app.current[app.category].name and rr["files"]["figure"] == "c.png"
                d_other = os.path.join(d_sv, "樣品資料夾")
                win_r = app.offer_result_file({"figure": os.path.join(d_sv, "c.png")}, mode="ask")
                p_o = win_r._choose("other", d_other)                 # 選其他資料夾（測試直接給資料夾）
                assert p_o and os.path.dirname(p_o) == d_other and app.gui_settings.get("result_dir") == d_other
                win_r = app.offer_result_file({"figure": os.path.join(d_sv, "c.png")}, mode="ask")
                assert win_r._choose("skip") is None
                n_before = len([f for f in os.listdir(d_sv) if f.endswith(".mtres.json")])
                assert app.offer_result_file({"csv": os.path.join(d_sv, "c.csv")}, mode="auto") is None
                assert len([f for f in os.listdir(d_sv) if f.endswith(".mtres.json")]) == n_before + 1, "自動存"
                assert app.offer_result_file({"csv": os.path.join(d_sv, "c.csv")}, mode="off") is None
                app.gui_settings["result_file"] = "off"
                assert app._result_mode() == "off"
            finally:
                if keep_env is None:
                    os.environ.pop(_IDx.ENV, None)
                else:
                    os.environ[_IDx.ENV] = keep_env
                if keep_rf is None:
                    app.gui_settings.pop("result_file", None)
                else:
                    app.gui_settings["result_file"] = keep_rf
            _lap("開啟結果檔")
            # 開啟結果檔：換了功能、改了參數之後，開剛剛存的結果檔 → 回到當時的功能、run、參數
            from .core import results as _RS2
            app.features.select("切換電流 Ic vs B（磁場）")
            _plot_done()
            a_rs = app.current[app.category]
            thr_var = app.param_vars[a_rs.store_key].get("thr")
            thr_var.set("0.37")
            _plot_done()
            d_ro = TMP.mkdtemp(prefix="lta_reopen_")
            p_ro = app.write_result_file(d_ro, {"figure": os.path.join(d_ro, "x.png")})
            sel_ro = [int(x) for x in app.tree.selection()]
            assert _RS2.read(p_ro)["provenance"]["params"]["thr"] == 0.37
            thr_var.set("0.9")
            app.features.select("色圖（量測值）+ 點擊切線")
            _plot_done()
            # v2.156.0：2D 色圖右邊的切線圖也能標 ◆ 轉折點（每一條切線各標各的；加切線馬上多標；沒有「再處理」、沒有對溫度的趨勢）
            from .gui import kinkmark as _KM56
            import copy as _copy56
            app.show_all_panels()
            _plot_done()
            _cuts56 = _copy56.deepcopy(app._view.get("cuts"))
            _a56 = app.current[app.category]
            _n56 = len(app.result.on_click.get_cuts())
            assert _n56 >= 1 and app._kink_ok and [b_[0] for b_ in app._aux_buttons()].count("轉折點") == 1 and not _KM56.is_on(app)
            # v2.159.0：切線也能再處理：現在的、之後加的、拿掉之後都對；色圖不變
            from .gui import postproc as _PP59
            _oc59 = app.result.on_click
            assert "再處理 ▾" in [b_[0] for b_ in app._aux_buttons()] and hasattr(_oc59, "set_post")
            _ax59 = _KM56.cut_axes(app, app.fig)[0]
            _z59 = {str(l_.get_label()): (np.array(l_.get_xdata(orig=True), float), np.array(l_.lta_raw, float)) for l_ in _KM56.data_lines(_ax59)}
            _yl59 = _ax59.get_ylabel()
            _PP59.set_chain(app, ["diff"])
            _plot_done()
            _ax59 = _KM56.cut_axes(app, app.fig)[0]
            from .core.measurement import plain as _plain59
            assert _ax59._lta_post == ("diff",) and _ax59.get_ylabel() != _yl59 and _plain59(_ax59.get_ylabel()).startswith("d"), _ax59.get_ylabel()
            for l_ in _KM56.data_lines(_ax59):
                _same_shape(l_.lta_raw, _PP59.diff(*_z59[str(l_.get_label())]), l_.get_label())
            assert "再處理：" in app.result.text and any(k_.startswith("再處理（") and v_[0][1] == "cut" for k_, v_ in app.result.export.items())
            _c59 = list(app.result.on_click.get_cuts())
            app.result.on_click.set_cuts(_c59 + [_c59[0] + 1e9])              # 之後加的切線（最邊邊那條）也要是處理過的
            _new59 = _KM56.data_lines(_ax59)[-1]
            app.result.on_click.set_post(None)
            _raw59 = np.array(_new59.lta_raw, float)
            app.result.on_click.set_post(lambda x_, y_: _PP59.run_chain(x_, y_, ["diff"]), "d")
            assert np.allclose(_new59.lta_raw, _PP59.diff(np.asarray(_new59.get_xdata(orig=True), float), _raw59), equal_nan=True)
            app.result.on_click.set_cuts(_c59)
            _PP59.clear(app)
            _plot_done()
            _ax59 = _KM56.cut_axes(app, app.fig)[0]
            assert _ax59.get_ylabel() == _yl59 and "再處理：" not in app.result.text and getattr(_ax59, "_lta_post", None) is None
            for l_ in _KM56.data_lines(_ax59):
                assert np.allclose(l_.lta_raw, _z59[str(l_.get_label())][1], equal_nan=True)
            app.toggle_kink(True)
            _plot_done()
            assert len({r_["sub"] for r_ in app._kinks}) == _n56 and all(r_["sub"] and r_["key"].endswith(_KM56.SEP_SUB + r_["sub"]) for r_ in app._kinks)
            assert "◆ 轉折點" in app.result.text and "切線 " in app.result.text
            _e56 = next(v_ for k_, v_ in app.result.export.items() if k_.startswith("轉折點"))
            assert _e56[0][:2] == ["run_id", "cut"] and not any(q_["name"].startswith("轉折點") for q_ in (app.result.fits or []))
            assert not any("對溫度" in t_ for t_, _f in app.result.actions) and any("點一下指定" in t_ for t_, _f in app.result.actions)
            assert all(q_["run"] < 0 and q_["x"] for q_ in (getattr(app.result, "trend", None) or [])), "切線的趨勢：負的編號、自己帶橫軸"
            from matplotlib.backend_bases import MouseEvent as _ME56
            app.canvas.draw()
            _bb56 = app.fig.axes[0].get_window_extent()
            for _nm in ("button_press_event", "button_release_event"):     # 在色圖上點一下 = 多一條切線 → 馬上多標，不用整張重畫
                app.result.on_click(_ME56(_nm, app.canvas, _bb56.x0 + _bb56.width * .27, _bb56.y0 + _bb56.height * .5, button=1))
            assert len(app.result.on_click.get_cuts()) == _n56 + 1 and len({r_["sub"] for r_ in app._kinks}) == _n56 + 1
            # v2.157.0：選取的切線用 ← → 移到隔壁 → ◆ 跟著新的位置重標（名字是新的切線位置）；「📈 轉折點對切線位置」
            _lab57 = lambda: {str(l_.get_label()) for ax_ in _KM56.cut_axes(app, app.fig) for l_ in _KM56.data_lines(ax_)}   # noqa: E731
            assert {r_["sub"] for r_ in app._kinks} == _lab57()
            _old57 = _lab57()
            if app.result.on_click.step_selected(app.canvas, 1) is not None:
                assert _lab57() != _old57 and {r_["sub"] for r_ in app._kinks} == _lab57(), "切線移了，◆ 要跟著"
            _tr57 = getattr(app.result, "trend", None) or []
            _found57 = {r_["sub"] for r_ in app._kinks if r_["x"] is not None}
            assert len(_tr57) == len(_found57) and all(q_["label"].startswith("切線 ") for q_ in _tr57)
            if len(_found57) >= 2:
                _plot_done()
                assert any("對切線位置" in t_ for t_, _f in app.result.actions)
                _w57 = _KM56.open_vs(app)
                root.update()
                assert _w57 is not None and _w57.x_var.get() == _KM56.cut_axis(app) and _w57.y_var.get().startswith("轉折點"), (_w57.x_var.get(), _w57.y_var.get())
                assert len(_w57.s["run"]) >= 2 and all(r_ < 0 for r_ in _w57.s["run"])

                class _E57:
                    button = 1
                _e57 = _E57()
                _e57.inaxes = _w57.fig.axes[0]
                _e57.x, _e57.y = _e57.inaxes.transData.transform((_w57.s["x"][0], _w57.s["y"][0]))
                assert _w57._on_click(_e57) == _w57.s["run"][0] and app.status_var.get().startswith("切線 "), app.status_var.get()
                _w57.close()
            _k56 = [ln_ for ax_ in app.fig.axes for ln_ in ax_.lines if getattr(ln_, "_lta_kink", None)]
            _f56 = [r_ for r_ in app._kinks if r_["x"] is not None]
            # （兩條切線移到同一個位置時名字一樣，算同一條、兩條線上各畫一顆）
            assert len(_k56) == sum(len(r_["where"]) for r_ in _f56) and all(m_ in app._draggables and len(m_._lta_kink) == 3 for m_ in _k56)
            if _f56:                                                      # 拖一顆：手動位置連同是哪一條切線一起記
                _r0 = _f56[0]
                _m0 = next(m_ for m_ in _k56 if m_._lta_kink == (_r0["run"], _r0["side"], _r0["sub"]))
                assert app.apply_drag(_m0.lta_drag, _r0["x"] * 0.5) is True
                _plot_done()
                _g56 = _KM56.parse(app._current_item_text(_KM56.KEY, _r0["run"]))
                assert list(_g56) == [_r0["key"]] and abs(_g56[_r0["key"]][_r0["side"]] - _r0["x"] * 0.5) < 1e-3, _g56
                assert sum(1 for r_ in app._kinks if r_["manual"]) == 1 and next(r_ for r_ in app._kinks if r_["manual"])["sub"] == _r0["sub"]
                assert _KM56.reset(app) == 1
                _plot_done()
            assert not app.per_run.get(_a56.store_key, {}).get(_KM56.KEY)
            app.toggle_kink(False)
            _plot_done()
            assert app.gui_settings["kink_on"] == {} and not [ln_ for ax_ in app.fig.axes for ln_ in ax_.lines if getattr(ln_, "_lta_kink", None)]
            if _cuts56 is None:
                app._view.pop("cuts", None)
            else:
                app._view["cuts"] = _cuts56
            _plot_done()
            info_ro = app.open_result_file(p_ro)
            root.update()
            _plot_done()
            assert not info_ro["problem"], info_ro
            assert app.current[app.category].name == "切換電流 Ic vs B（磁場）", app.current[app.category].name
            got_thr = app.param_vars[a_rs.store_key]["thr"].get()
            assert float(got_thr) == 0.37, got_thr
            assert [int(x) for x in app.tree.selection()] == sel_ro, (app.tree.selection(), sel_ro)
            assert "重現結果" in app.status_var.get() or "完成" in app.status_var.get(), app.status_var.get()
            # v2.114.0：存的 PNG 自己記得怎麼做的（不含使用者名字、資料夾路徑）；換了功能和參數後從 PNG 還原
            _png14 = os.path.join(d_ro, "prov.png")
            app._export_figure(app.fig, _png14)
            _meta14 = app.read_png_meta(_png14)
            assert _meta14 and _meta14["analysis"]["name"] == "切換電流 Ic vs B（磁場）", _meta14 and _meta14.get("analysis")
            _pv14 = _meta14["provenance"]
            assert _pv14["params"]["thr"] == 0.37 and _pv14["user"] == "" and _pv14["db_path"] == os.path.basename(app.db.path)
            assert os.sep not in _pv14["db_path"] and "/" not in _pv14["db_path"], "圖檔裡不能有資料夾路徑"
            thr_var.set("0.9")
            app.features.select("色圖（量測值）+ 點擊切線")
            _plot_done()
            info14 = app.open_result_file(_png14)
            root.update()
            _plot_done()
            assert not info14["problem"], info14
            assert app.current[app.category].name == "切換電流 Ic vs B（磁場）"
            assert float(app.param_vars[a_rs.store_key]["thr"].get()) == 0.37
            assert [int(x) for x in app.tree.selection()] == sel_ro
            app.gui_settings["png_provenance"] = False                     # 關掉就不寫
            try:
                app._export_figure(app.fig, _png14)
                assert app.read_png_meta(_png14) is None
            finally:
                app.gui_settings["png_provenance"] = True
            _lap("整張圖的標題用資料名稱")
            # 整張圖的標題（使用者 2026-12-15）：預設是資料名稱（實驗描述）；標題視窗先填好、可以改；換一筆資料跟著換；
            # 以前自己打的「別筆資料的名稱」當成沒改；選的資料名稱不一樣 → 不自動加；取消勾選 → 都不自動加
            from . import helptext as _HT
            info1, info2 = app.db.info(runs["iv"][0]), app.db.info(runs["iv"][1])
            app.probe_bar.select(info1.probe)
            app.kind_bar.select("1D")
            wait()
            a_t = next((x for x in app.analyses["1D"] if x.accepts(info1) and "微分" in x.name), None) or \
                next(x for x in app.analyses["1D"] if x.accepts(info1) and (_HT.feature(x.name) or {}).get("min_items", 1) == 1)
            app.labels.pop(a_t.name, None)
            app.tree.selection_set([str(runs["iv"][0])])
            app.features.select(a_t.name)
            _plot_done()

            def _sup():
                t_ = getattr(app.fig, "_suptitle", None)
                return t_.get_text() if t_ is not None and t_.get_visible() else ""
            name1, name2 = info1.exp_name.strip(), info2.exp_name.strip()
            title1 = f"run {info1.run_id} · {name1}"                           # v2.92.1：標題標第幾個 run
            title2 = f"run {info2.run_id} · {name2}"
            assert name1 and name1 != name2 and _sup() == title1, (title1, _sup())
            assert app.run_title("X", [9, 7]) == "run 7, 9 · X" and app.run_title("X", range(3, 9)) == "run 3–8（6 筆） · X"
            assert app._default_name().startswith(f"run{info1.run_id}_"), app._default_name()   # v2.94.0：存圖檔名 run 在前面
            from .gui import basket_ui as _BK
            assert _BK.default_pptx_name([{"runs": [12]}, {"runs": [15, 13]}], "20261221") == "LTA_run12_13_15_20261221.pptx"
            assert _BK.default_pptx_name([{"runs": list(range(3, 9))}], "20261221") == "LTA_run3-8_20261221.pptx"
            assert _BK.default_pptx_name([], "20261221") == "LTA_20261221.pptx"
            w_ = app.edit_labels()
            root.update()
            assert w_._title_var.get() == title1, w_._title_var.get()           # 先填好資料名稱
            w_._scope.set("analysis")                                            # （這一段測「這個分析的所有圖」）
            w_._title_var.set("SynthTitle 改過的")
            w_._apply(True)
            _plot_done()
            assert _sup() == "SynthTitle 改過的" and app.labels[a_t.name]["suptitle"] == "SynthTitle 改過的"
            w_ = app.edit_labels()
            root.update()
            assert w_._title_var.get() == "SynthTitle 改過的" and w_._scope.get() == "analysis"
            w_._title_var.set(title1)                                            # 改回資料名稱 = 沒改（換資料會跟著換）
            w_._apply(True)
            _plot_done()
            assert app.labels[a_t.name]["suptitle"] == "", app.labels[a_t.name]
            app.labels[a_t.name]["suptitle"] = name1                             # 以前自己打的名稱
            app.tree.selection_set([str(runs["iv"][1])])
            _plot_done()
            assert _sup() == title2, ("換一筆資料，標題要換成這一筆的名稱", _sup())
            app.labels[a_t.name]["suptitle"] = title1                            # 存的是「run N · 名稱」也一樣
            _plot_done()
            app.plot()
            _plot_done()
            assert _sup() == title2, ("存的是另一筆的 run 標題：當成沒改過", _sup())
            app.labels[a_t.name]["suptitle"] = name1
            app.tree.selection_set([str(runs["iv"][0]), str(runs["iv"][1])])
            _plot_done()
            assert _sup() == "", ("名稱不一樣的好幾筆：不自動加標題", _sup())
            # v2.124.0：🏷 只看某一組 —— 兩筆加標籤 → 分組有筆數 → 只列那一組 → 沒有標籤的 → 全部；換回來
            _tags24 = {int(k_): list(v_) for k_, v_ in app.run_tags.items()}
            try:
                _a24, _b24 = int(runs["iv"][0]), int(runs["iv"][1])
                _all24 = list(app.tree.get_children())
                app.set_run_tags({_a24: ["測試組"], _b24: ["測試組", "另一組"]}, record=False)
                _g24 = app.run_groups()
                assert dict(_g24["tags"]).get("測試組") == 2 and dict(_g24["tags"]).get("另一組") == 1, _g24
                assert _g24["n"] == len(_all24) and _g24["untagged"] == len(_all24) - 2, _g24
                assert app.set_group_filter(("tag", "測試組")) == ("tag", "測試組")
                assert sorted(int(i_) for i_ in app.tree.get_children()) == sorted([_a24, _b24]), app.tree.get_children()
                assert "測試組" in app._group_btn.cget("text") and "測試組" in app.group_filter_text()
                app.set_group_filter(("tag", "另一組"))
                assert [int(i_) for i_ in app.tree.get_children()] == [_b24]
                app.set_group_filter(("notag",))
                assert len(app.tree.get_children()) == len(_all24) - 2 and str(_a24) not in app.tree.get_children()
                _m24 = app.group_menu_build()                        # （只建不跳：Windows / Mac 的 tk_popup 會等選單關掉）
                _lb24 = [_m24.entrycget(i_, "label") for i_ in range(_m24.index("end") + 1) if _m24.type(i_) == "command"]
                _m24.destroy()
                assert any("測試組（2 筆）" in l_ for l_ in _lb24) and any(l_.startswith("✓ 沒有標籤的") for l_ in _lb24), _lb24
                assert app.set_group_filter(None) is None and list(app.tree.get_children()) == _all24
                assert app._group_btn.cget("text") == "🏷"
            finally:
                app._group_filter = None
                app.run_tags.clear()
                app.run_tags.update(_tags24)
                app._save_per_run()
                app._fill_tree()
                app.tree.selection_set([str(runs["iv"][0]), str(runs["iv"][1])])
                _plot_done()
            # v2.123.0：⊞ 數值表 —— 這張圖的數字列成表、點表頭排序、點一列標出那一筆、重畫後跟著更新、複製
            from .gui import table_ui as _TU23
            if _TU23.tables(app.result):
                _tw23 = app.open_value_table()
                root.update()
                assert _tw23 is not None and _tw23.alive() and app.open_value_table() is _tw23, "再開一次是同一個視窗"
                _h23 = _tw23._header
                assert _tw23.tree.get_children() and len(_tw23.tree["columns"]) == len(_h23), _h23
                _rc23 = _TU23.run_col(_h23)
                if _rc23 is not None:
                    _tw23.sort_by(_rc23)
                    _ids23 = [int(float(r_[_rc23])) for r_ in _tw23._rows]
                    assert _ids23 == sorted(_ids23) and "▲" in _tw23.tree.heading(f"c{_rc23}", "text")
                    _tw23.sort_by(_rc23)
                    assert [int(float(r_[_rc23])) for r_ in _tw23._rows] == sorted(_ids23, reverse=True)
                    assert "▼" in _tw23.tree.heading(f"c{_rc23}", "text")
                    _tw23.tree.selection_set("0")
                    _tw23._on_select()
                    _lw23 = sorted(ln_.get_linewidth() for ln_ in getattr(app, "_hl_orig", {}))
                    assert _lw23 and _lw23[-1] > 1.5 * _lw23[0] and len({ln_.get_alpha() for ln_ in app._hl_orig}) > 1, \
                        ("點一列要把那一筆標出來（那條變粗、其他變淡）", _lw23)
                _txt23 = _tw23.copy()
                assert _txt23.split("\n")[0] == "\t".join(_h23) and "數值表" in app.status_var.get()
                _n23 = len(_tw23._all)
                app.tree.selection_set([str(runs["iv"][0])])
                _plot_done()
                assert _tw23.alive() and len(_tw23._all) < _n23, "重畫後表要跟著換（一筆的列數比兩筆少）"
                app.tree.selection_set([str(runs["iv"][0]), str(runs["iv"][1])])
                _plot_done()
                _tw23.close()
                assert app._table_win is None and not _tw23.alive()
                assert any("數值表" in str(l_) for l_, _f in app._more_items())
            # v2.125.0：有擬合的圖 → 數值表多一張「擬合參數」；殘差小圖的開關重畫後生效
            from .core import fitreport as _FR25, physics as _PH25
            _nm25 = app.current[app.category].name
            app.features.select("電阻 R（直線擬合）vs T")
            _plot_done()
            assert app.result.fits and "±" in app.result.text, app.result.text[:300]
            _tw25 = app.open_value_table()
            root.update()
            assert _FR25.NAME in [t_[0] for t_ in _TU23.tables(app.result)]
            _tw25.show(_FR25.NAME)
            assert _tw25._header == _FR25.COLS and len(_tw25._all) == len(_FR25.table(app.result.fits)[1]) >= 2
            _tw25.close()

            def _insets25():
                return [c_ for x_ in app.fig.axes for c_ in x_.child_axes if getattr(c_, "lta_inset", False)]
            # 圖夠大才畫（Mac 測試機的視窗小，放不下就不畫；v2.129.0）
            _big25 = app.fig.get_figwidth() >= 5.5                  # 窄的圖：畫的時候兩張並排（放不下），之後才自動改成上下排
            assert len(_insets25()) == 1 or (not _insets25() and not _big25), ("擬合的圖角落要有一張殘差小圖", app.fig.get_size_inches())
            try:
                _PH25.set_resid(False)
                app.plot()
                _plot_done()
                assert not _insets25(), "關掉殘差小圖以後不能再畫"
            finally:
                _PH25.set_resid(True)
            # v2.126.0：📈 擬合參數對溫度、閘極
            _fw26 = app.open_fit_plot()
            if len({r_["run"] for r_ in app.result.fits if r_["run"] is not None}) >= 2:
                root.update()
                assert _fw26 is not None and _fw26.alive() and app.open_fit_plot() is _fw26, "再開一次是同一個視窗"
                assert _fw26.y_var.get() == "R" and len(_fw26.s["run"]) >= 2 and "run 編號" in _fw26.x_box.cget("values")
                assert _fw26.copy_numbers().split("\n")[0].startswith("run\t")
                _p26 = os.path.join(TMP.mkdtemp("lta_fp_"), "a.png")
                assert _fw26.save(_p26) == _p26 and os.path.getsize(_p26) > 3000
                TMP.remove(os.path.dirname(_p26))
                _w27 = _fw26.ask_axis()                                   # v2.127.0：橫軸自己填
                _nv, _vv, _er, _ok = _w27._lta_try
                _vv.set("1")
                _ok()
                assert _er.get() and _w27.winfo_exists(), "每一筆都一樣：視窗留著、寫怎麼改"
                _nv.set("我的 Vg (V)")
                _vv.set("-5:10")
                _ok()
                assert _fw26.x_var.get() == "我的 Vg (V)" and list(_fw26.s["x"])[:2] == [-5.0, 5.0], (_er.get(), _fw26.s)
                _fw26.canvas.draw()
                _a27 = _fw26.fig.axes[0]
                _p27 = _a27.transData.transform((_fw26.s["x"][1], _fw26.s["y"][1]))
                _ev27 = type("E", (), dict(inaxes=_a27, button=1, x=_p27[0], y=_p27[1]))()
                assert _fw26._on_click(_ev27) == _fw26.s["run"][1] and f"run {_fw26.s['run'][1]}：R = " in app.status_var.get(), app.status_var.get()
                _x26 = _fw26.x_var.get()
                app.tree.selection_set([str(runs["iv"][0])])
                _plot_done()
                assert _fw26.s is None, "只剩一筆 → 沒有趨勢可以畫，寫說明"
                app.tree.selection_set([str(runs["iv"][0]), str(runs["iv"][1])])
                _plot_done()
                assert _fw26.s is not None and _fw26.x_var.get() == _x26, "選回兩筆 → 圖自己回來"
                _fw26.close()
                assert app._fitplot_win is None
            assert any("擬合參數對" in str(l_) for l_, _f in app._more_items())
            app.features.select(_nm25)
            _plot_done()
            app.gui_settings["auto_title"] = False
            app.tree.selection_set([str(runs["iv"][0])])
            _plot_done()
            assert _sup() == "", ("取消「沒填時用資料名稱」：不加標題", _sup())
            app.gui_settings["auto_title"] = True
            app.labels.pop(a_t.name, None)
            app._save_per_run()
            _lap("第四批：前處理步驟、合起來的卡片記住、文字複製一段、第一次提示")
            # v2.68.0 第四批（使用者 2026-12-17 10:46 貼回 12 項）
            import copy as _cpy
            from .core import pipeline as _PLx
            app.tree.selection_set([str(runs["iv"][0])])
            app.features.select(a_t.name)
            _plot_done()
            app._load_feature_list()                      # 前面每個功能都畫過（打開過的步驟卡片會暫時列出來）：重建
            # ② 背景相減、線性化改成資料處理的步驟：左邊不單獨列卡片；加步驟、「↗ 詳細」打開完整的功能
            for _n in _PLx.DETAIL.values():
                assert any(a_.name == _n for a_ in app.analyses["1D"]) and _n not in app.features.cards, _n
            _pipe0 = _cpy.deepcopy(_PLx.normalize(app._pipeline))
            app.add_pipeline_step("bg", open_dialog=False)
            app.add_pipeline_step("linearize", open_dialog=False)
            _ks = [s_["key"] for s_ in _PLx.normalize(app._pipeline)["steps"]]
            assert "bg" in _ks and _ks[_ks.index("linearize") + 1] == "deriv" and _PLx.normalize(app._pipeline)["on"], _ks
            _plot_done()
            if getattr(app, "_pipe_dlg", None) is not None:      # 前面開過的先關掉，重新開一個
                app._pipe_dlg.close()
            app.open_pipeline()
            root.update()
            _dlg = app._pipe_dlg
            assert _dlg is not None
            # v2.101.0：處理前後的小圖（選取的第一筆、已經讀進來的資料）
            _pv, _why = _dlg.preview_data()
            assert _pv is not None, _why
            import numpy as _npv
            assert len(_pv[0][1]) and len(_pv[1][1]) and not _npv.allclose(
                _npv.nan_to_num(_npv.asarray(_pv[0][1], float)[:5]), _npv.nan_to_num(_npv.asarray(_pv[1][1], float)[:5])), \
                "處理前後的預覽應該不一樣（有扣背景、微分）"
            assert not any(w_ in t_ for t_ in (_pv[2],) + tuple(_pv[3]) for w_ in ("appl_", "meas_")), ("v2.165.0：預覽的軸也要用符號和換好的單位", _pv[2], _pv[3])
            _dlg.draw_preview()
            if _dlg.win.winfo_exists() not in (0, False, None):
                assert getattr(_dlg.prev_lab, "_img", None) is not None, _dlg.prev_lab.cget("text")
            # v2.102.0：還沒讀進來的 run 在背景讀，讀好自動畫
            _rid_pv = app._selected_infos()[0].run_id
            _ds_pv = app.cache.get(_rid_pv)
            app.cache.pop(_rid_pv, None)
            _pv2, _why2 = _dlg.preview_data()
            assert _pv2 is None and "讀取" in _why2, _why2
            _t_pv = time.time() + 15
            while app.cache.get(_rid_pv) is None and time.time() < _t_pv:
                root.update()
                time.sleep(0.02)
            assert app.cache.get(_rid_pv) is not None, "背景讀 run 沒有放進快取"
            if app.cache.get(_rid_pv) is None and _ds_pv is not None:
                app.cache[_rid_pv] = _ds_pv
            _dlg.set_preview_run(_rid_pv)
            assert _dlg.prev_run == _rid_pv
            # v2.107.0：每個步驟花多久、前 3 筆疊在一起
            _tt7 = _dlg.times_text([("平滑", 2.4), ("微分", 0.2)])
            assert "平滑 2 ms" in _tt7 and "微分 <1 ms" in _tt7 and _dlg.times_text([]) == "", _tt7
            _i7 = app._selected_infos()[0]
            _st7 = _PLx.active_steps(_PLx.normalize(app._pipeline), app.category)
            _tm7 = _dlg.step_times(app.cache.get(_rid_pv), _st7, getattr(_i7, "is_2d", False))
            assert len(_tm7) == (len(_st7) if not getattr(_i7, "is_2d", False) else min(len(_st7), 1)), (_tm7, _st7)
            _md7, _w7 = _dlg.multi_data()                         # v2.108.0：2D 也可以（各自中間那一條）
            assert _md7 is not None and 1 <= len(_md7[0]) <= 3 and _md7[0][0][2] == f"run {_rid_pv}", (_md7, _w7)
            assert len(_md7[0][0][0]) == len(_md7[0][0][1]) > 1
            if _dlg.win.winfo_exists() not in (0, False, None):    # （模擬的視窗沒有內容：只在真的 Tk 檢查按鈕）
                assert {"bg", "linearize"} <= set(_dlg.detail_buttons), _dlg.detail_buttons
            _dlg._open_detail(_PLx.DETAIL["bg"])
            _plot_done()
            assert app.current["1D"].name == _PLx.DETAIL["bg"] and _PLx.DETAIL["bg"] in app.features.cards
            _dlg.close()
            app.set_pipeline(_pipe0)
            app.features.select(a_t.name)
            _plot_done()
            app._load_feature_list()
            assert _PLx.DETAIL["bg"] not in app.features.cards
            # ③ 合起來的卡片記住上次選哪一種（換頁、重開都一樣）
            _mg = next((c_ for c_ in app.features._uniq() if c_.get("merged") and len(c_["members"]) >= 2), None)
            if _mg is not None:
                _pick = _mg["members"][1]
                app.features.select(_pick)
                _plot_done()
                assert app.gui_settings["merge_last"]["1D"][_mg["merged"]] == _pick
                app.features.select(a_t.name)
                _plot_done()
                app._load_feature_list()
                _mg2 = next(c_ for c_ in app.features._uniq() if c_.get("merged") == _mg["merged"])
                assert _mg2["active"] == _pick, (_mg2["active"], _pick)
                app.gui_settings["merge_last"]["1D"].pop(_mg["merged"], None)
            # ⑦ 文字結果的某一段直接複製（「⋯ 更多」、小標題右鍵）
            _body4 = "摘要：R = 1 Ω\n\n描邊\na\nb\nc\n\n週期\nd\ne\n\n⚠ 注意事項\nf\ng"
            app._set_text("測試", _body4)
            _secs = app.text_sections()
            assert [h_ for h_, _t in _secs] == ["摘要", "描邊", "週期", "⚠ 注意事項"], _secs
            _cp_old = app.copy_text
            _copied = []
            app.copy_text = lambda t_, m_="": _copied.append(t_)
            try:
                assert app.copy_text_section(2) == "週期\nd\ne" and _copied[-1] == "週期\nd\ne"
                assert app.copy_text_section(None).startswith("摘要：R = 1 Ω\n\n描邊")
                _ml4 = _menu_labels(app._fix_more_menu([]))
                assert not _ml4 or "⧉ 複製文字結果的一段" in _ml4, _ml4      # （模擬的選單讀不到項目）
            finally:
                app.copy_text = _cp_old
            # ⑪ 看過小導覽之後，第一次打開每個功能：參數區上面提示最常調的參數（每個功能一次）
            _is0, _fh0 = app.gui_settings.get("intro_seen"), list(app.gui_settings.get("feat_hinted") or [])
            app.gui_settings["intro_seen"] = True
            app.gui_settings["feat_hinted"] = [x_ for x_ in _fh0 if x_ != a_t.name]
            app._first_hint_test = True
            try:
                _keys = app._maybe_first_hint(a_t if app.current["1D"] is a_t else app.current["1D"])
                assert _keys and app._first_hint_shown and len(_keys) <= app.FIRST_HINT_N, \
                    (_keys, app.most_tuned(app.current["1D"]), app.current["1D"].name)
                assert app._maybe_first_hint(app.current["1D"]) is None          # 同一個功能只提示一次
                app._hide_first_hint()
            finally:
                app._first_hint_test = False
                app.gui_settings["feat_hinted"] = _fh0
                if _is0 is None:
                    app.gui_settings.pop("intro_seen", None)
                else:
                    app.gui_settings["intro_seen"] = _is0
            _lap("標籤數學式寫錯")
            # 2026-12-15 量測電腦：X 標籤存成 V$_\\mathrm BG}$ → 這個分析每一筆都「發生錯誤」。現在：存了的照樣畫得出來（當一般文字、狀態列說怎麼改）；
            # 「改標籤名稱」「標題、軸標籤與範圍」寫錯的不讓存
            bad_lab = "V$_\\mathrm BG}$ (V)"
            app.labels[a_t.name] = {"axes": {"0": {"xlabel": bad_lab}}}
            app.tree.selection_set([str(runs["iv"][0])])
            _plot_done()
            assert app.fig.axes and "\\$" in app.fig.axes[0].get_xlabel(), app.fig.axes[0].get_xlabel() if app.fig.axes else None
            for _ in range(5):
                root.update()
            assert "看不懂" in app.status_var.get() and "發生錯誤" not in app.status_var.get(), app.status_var.get()
            app.labels.pop(a_t.name, None)
            _plot_done()
            # 舊 matplotlib 換掉「−」「₀」：狀態列說一次（每次開軟體一次），不會以為標籤被改掉
            from .core import mathsafe as _MSg
            from matplotlib.figure import Figure as _Fg
            _keep_g, _seen_g = _MSg.FORCE_GLYPH_FIX, []
            _st_orig = app.status
            try:
                _MSg.FORCE_GLYPH_FIX = True
                app._glyph_told = False
                app.status = lambda m, k="info", *a_, **k_: _seen_g.append(m)
                for _ in range(2):
                    _fg = _Fg()
                    _fg.add_subplot(111).set_xlabel("B⊥ − B₀ (μT)")
                    app._guard_mathtext(_fg)
                    for _ in range(3):
                        root.update()
            finally:
                _MSg.FORCE_GLYPH_FIX = _keep_g
                app.status = _st_orig
            assert sum("matplotlib 比較舊" in m for m in _seen_g) == 1, _seen_g
            hit_ = (0, "xlabel", app.fig.axes[0].xaxis.label)
            rw_ = app._rename_label(hit_)
            rw_._var.set(bad_lab)
            assert rw_._ok() == "break" and not (app.labels.get(a_t.name) or {}).get("axes"), app.labels.get(a_t.name)
            rw_._scope.set("analysis")
            rw_._var.set("V$_\\mathrm{BG}$ (V)")
            rw_._ok()
            assert app.labels[a_t.name]["axes"]["0"]["xlabel"] == "V$_\\mathrm{BG}$ (V)"
            w_ = app.edit_labels()
            root.update()
            w_._title_var.set("SynthTitle $x_{1$")
            assert w_._apply(True) is False and app.labels[a_t.name].get("suptitle", "") == "", app.labels[a_t.name]
            w_.destroy()
            app.labels.pop(a_t.name, None)
            app._save_per_run()
            _lap("標籤改在哪裡")
            # 使用者 2026-12-15：改軸標籤時可以選「只有這張圖」或「這個分析的所有圖」（以前一律整個分析都改）
            id0, id1 = str(runs["iv"][0]), str(runs["iv"][1])
            app.labels.pop(a_t.name, None)
            app.gui_settings.pop("label_scope", None)
            app.tree.selection_set([id0])
            _plot_done()
            rw_ = app._rename_label((0, "xlabel", app.fig.axes[0].xaxis.label))
            assert rw_._scope.get() == "plot", "預設：只有這張圖"
            rw_._var.set("SynthX 這張")
            rw_._ok()
            assert app.labels[a_t.name]["plots"]["runs:" + id0]["axes"]["0"]["xlabel"] == "SynthX 這張"
            assert not (app.labels[a_t.name].get("axes") or {}).get("0", {}).get("xlabel")
            app.tree.selection_set([id1])
            _plot_done()
            assert app.fig.axes[0].get_xlabel() != "SynthX 這張", "別筆資料不受影響"
            app.tree.selection_set([id0])
            _plot_done()
            assert app.fig.axes[0].get_xlabel() == "SynthX 這張"
            rw_ = app._rename_label((0, "xlabel", app.fig.axes[0].xaxis.label))
            assert rw_._scope.get() == "plot" and rw_._var.get() == "SynthX 這張"
            rw_._scope.set("analysis")
            rw_._var.set("SynthX 全部")
            rw_._ok()
            assert app.labels[a_t.name]["axes"]["0"]["xlabel"] == "SynthX 全部"
            assert "runs:" + id0 not in (app.labels[a_t.name].get("plots") or {}), "改成整個分析：這張圖自己的拿掉"
            app.tree.selection_set([id1])
            _plot_done()
            assert app.fig.axes[0].get_xlabel() == "SynthX 全部"
            w_ = app.edit_labels()                                             # 標題、軸標籤與範圍：也可以選
            root.update()
            assert w_._scope.get() == "analysis", "記住上次選的"
            w_._scope.set("plot")
            w_._title_var.set("SynthT 只有 run1")
            assert w_._apply(True) is not False
            _plot_done()
            assert _sup() == "SynthT 只有 run1" and app.labels[a_t.name]["plots"]["runs:" + id1]["suptitle"] == "SynthT 只有 run1"
            assert "axes" not in app.labels[a_t.name]["plots"]["runs:" + id1], "和這個分析一樣的不另外存"
            app.tree.selection_set([id0])
            _plot_done()
            assert _sup() != "SynthT 只有 run1" and app.fig.axes[0].get_xlabel() == "SynthX 全部"
            app.gui_settings.pop("label_scope", None)
            app.labels.pop(a_t.name, None)
            app._save_per_run()
            _lap("新量測在別的分類")
            # 使用者 2026-12-15：在看 1D 時量到 2D 的 run，以為沒更新 → 那一格標「🆕 N」、狀态列說在哪裡；點過去就不標
            info_m = app.db.info(runs["map"][0])
            kind_m = f"2D:{info_m.condition}"
            app.all_runs = [r for r in app.all_runs if r.run_id != info_m.run_id]      # 假裝是剛量好的
            app.refresh()
            st_ = app.status_var.get()
            assert f"run {info_m.run_id}" in st_ and "在「" in st_, st_
            assert app._fresh_runs.get(info_m.run_id) == (info_m.probe, kind_m), app._fresh_runs
            sub_ = app.kind_bar.items[kind_m]["sub"].cget("text")
            assert not isinstance(sub_, str) or "🆕 1" in sub_, sub_
            app.probe_bar.select(info_m.probe)
            app.kind_bar.select(kind_m)
            wait()
            assert info_m.run_id not in app._fresh_runs, "點過去看了：不再標"
            info_m = app.db.info(runs["map"][0])                                 # 回到前一段的畫面（後面的測試接著用）
            app.probe_bar.select(info_m.probe)
            app.kind_bar.select("2D:field")
            wait()
            app.tree.selection_set([str(x) for x in sel_ro])
            app.features.select("切換電流 Ic vs B（磁場）")
            _plot_done()
            assert app.current[app.category].name == "切換電流 Ic vs B（磁場）"
            _lap("Telegram 通知設定視窗")
            # Telegram 通知設定視窗（假的 Telegram，不連網路）：連線 → 找帳號 → 傳測試訊息（成功順便儲存）；量完 run 會通知
            from .core import telegram as _TG
            keep_tg = {k: getattr(_TG, k) for k in ("get_me", "find_chat", "send", "send_photo")}
            keep_env_tg = os.environ.get(_TG.ENV)
            os.environ[_TG.ENV] = os.path.join(d_ro, "telegram.json")
            sent = []
            try:
                _TG.get_me = lambda t, **k: {"username": "yeep_assistant_bot", "first_name": "Yeep 助手"}
                _TG.find_chat = lambda t, **k: {"chat_id": 42, "name": "Yeep", "username": ""}
                _TG.send = lambda text, cfg=None, **k: sent.append(text) or {"message_id": len(sent)}
                photos = []                                    # v2.82.0：量完的 run 附縮圖（假的，不連網路）
                _TG.send_photo = lambda png, text, cfg=None, **k: (photos.append(png), sent.append(text)) and {"message_id": len(sent)}
                tg_tok = "123456789" + ":" + "AA" + "y" * 33
                wtg = app.open_telegram()
                wtg._tg["tok"].set(tg_tok)

                def _wait_tg(cond, tries=100):
                    for _ in range(tries):
                        root.update()
                        time.sleep(0.02)
                        if cond():
                            return True
                    return False
                wtg._tg["connect"]()
                assert _wait_tg(lambda: wtg._tg["state"].get("bot") == "yeep_assistant_bot"), wtg._tg["state"]
                wtg._tg["find"]()
                assert _wait_tg(lambda: wtg._tg["state"].get("chat_id") == 42)
                wtg._tg["test"]()
                assert _wait_tg(lambda: sent and os.path.exists(_TG.path())), "測試訊息 / 儲存"
                assert "測試訊息" in sent[-1] and tg_tok not in sent[-1]
                assert _TG.ready(_TG.load()) and _TG.load()["bot"] == "yeep_assistant_bot"
                try:
                    wtg.destroy()
                except Exception:
                    pass
                runs_now = list(app.all_runs)
                before = {r.run_id for r in runs_now} - {runs_now[-1].run_id}      # 假裝最後一筆剛量完
                n_sent = len(sent)
                got_new = app._notify_finished_runs(runs_now, before)
                assert got_new == [runs_now[-1].run_id], got_new
                # 傳之前要在背景畫那一筆的縮圖：使用者電腦收更新時整套測試一起跑，2 秒不夠（v2.91.0 在使用者電腦沒過），最多等 20 秒
                # 雲端 Windows 3.13 很慢的時候背景還在畫別的圖（v2.101.0 那一輪 20 秒不夠）：最多等 60 秒，沒送出就說狀態列寫什麼
                assert _wait_tg(lambda: len(sent) > n_sent, tries=3000), \
                    "量完 run 的 Telegram 通知 60 秒內沒有送出；狀態列：" + app.status_var.get()
                assert f"run {runs_now[-1].run_id} 量完了" in sent[-1], sent[-1]
                assert "yeep://lta/open" in sent[-1]
                assert photos and bytes(photos[-1][:4]) == b"\x89PNG", "量完的 run 要附縮圖"
                assert app._notify_finished_runs(runs_now, None) == [], "剛開檔不補傳舊的 run"
            finally:
                for k_, v_ in keep_tg.items():
                    setattr(_TG, k_, v_)
                if keep_env_tg is None:
                    os.environ.pop(_TG.ENV, None)
                else:
                    os.environ[_TG.ENV] = keep_env_tg
            _lap("沒有網路")
            # 沒有網路：檢查更新 / AI 連線 / Telegram 失敗 → 狀態列說「離線中，連上網路再自動檢查」；網路回來自動再檢查
            from .core import netstate as _NS
            from .gui import app as _appmod
            keep_probe, keep_info = _NS.probe, _appmod.messagebox.showinfo
            said, checks = [], []
            keep_check = app.check_update
            try:
                app.check_update = lambda manual=False: checks.append(manual)
                _appmod.messagebox.showinfo = lambda *a, **k: said.append(a)
                app._on_update_info(None, False, "<urlopen error [Errno 11001] getaddrinfo failed>", True)
                assert app._offline and _NS.OFFLINE_MSG in app.status_var.get(), app.status_var.get()
                assert "檢查軟體更新" in app.status_var.get() and not said
                app._on_update_info(None, True, "<urlopen error timed out>", True)       # 手動按：說清楚、不是錯誤
                assert said and "沒有網路" in said[-1][1] and "不用再按" in said[-1][1], said
                ai_keep = app._ai
                app._ai = type("FakeAI", (), {"stop": lambda self: None})()
                app._set_offline("AI 連線")
                _t = app.ai_lab.cget("text")
                assert "AI 連線" in app.status_var.get() and (not isinstance(_t, str) or "離線中" in _t), _t
                app._ai = ai_keep
                _NS.probe = lambda *a, **k: False                     # 還是沒網路：維持離線
                app._probe_network()
                for _ in range(40):
                    root.update()
                    time.sleep(0.02)
                    if not getattr(app, "_probing_net", False):
                        break
                assert app._offline and not checks
                _NS.probe = lambda *a, **k: True                      # 網路回來了 → 自動再檢查一次更新
                app._probe_network()
                for _ in range(40):
                    root.update()
                    time.sleep(0.02)
                    if not app._offline:
                        break
                assert not app._offline and checks == [False], checks
                assert "已連上網路" in app.status_var.get(), app.status_var.get()
                app._refresh_ai_lab()
                _t = app.ai_lab.cget("text")
                assert not isinstance(_t, str) or "離線中" not in _t, _t
            finally:
                _NS.probe, _appmod.messagebox.showinfo = keep_probe, keep_info
                app.check_update = keep_check
                app._offline = False
            _lap("▾ 工具 →「清理暫存」")
            # ▾ 工具 →「清理暫存」：背景刪掉沒在用的 lta_* 殘留，狀態列寫找到幾個、刪了幾個（用假的暫存資料夾）
            fake_tmp = TMP.mkdtemp(prefix="lta_fakeroot_")
            for n_ in ("lta_save_old", "keep_other_app"):
                os.makedirs(os.path.join(fake_tmp, n_))
            t_old = time.time() - 2 * 3600
            for n_ in ("lta_save_old", "keep_other_app"):
                os.utime(os.path.join(fake_tmp, n_), (t_old, t_old))
            real_clean = TMP.clean
            TMP.clean = lambda prefix, age, root=None, now=None, empty_tmp=False: real_clean(prefix, age, fake_tmp, now, empty_tmp)
            try:
                app._last_clean = None
                app.clean_temp(quiet=True)
                for _ in range(100):
                    root.update()
                    if app._last_clean:
                        break
                    time.sleep(0.02)
            finally:
                TMP.clean = real_clean
            assert app._last_clean and app._last_clean["deleted"] == 1, app._last_clean
            assert "刪了 1 個" in app.status_var.get() and os.listdir(fake_tmp) == ["keep_other_app"], app.status_var.get()
            TMP.remove(fake_tmp)
            app._temp_count = None                                      # 工具選單旁邊的「目前有幾個可以清」
            app._refresh_temp_count()
            for _ in range(100):
                root.update()
                if app._temp_count is not None:
                    break
                time.sleep(0.02)
            assert isinstance(app._temp_count, int), app._temp_count
            _lap("看大小再清")
            # 看大小再清：舊紀錄、舊備份預設不勾、列出檔名；勾了才清
            hk_root = TMP.mkdtemp(prefix="lta_hkgui_")
            logs_, bk_, tmpr_ = _cleanup_fixture(hk_root)
            dlg_ = app.open_cleanup(log_dir=logs_, backup_dir=bk_, tmp_root=tmpr_)
            for _ in range(100):
                root.update()
                if dlg_.groups:
                    break
                time.sleep(0.02)
            assert [g_["key"] for g_ in dlg_.groups] == ["tmp", "old_logs", "backups"], dlg_.groups
            assert dlg_.vars["tmp"].get() and not dlg_.vars["old_logs"].get() and not dlg_.vars["backups"].get()
            dlg_.vars["tmp"].set(False)
            dlg_.vars["old_logs"].set(True)
            dlg_._update_msg()
            assert dlg_.clean() == 1 and dlg_.last[0] == 1
            with open(os.path.join(logs_, "error.log"), encoding="utf-8") as f_:
                assert "舊的錯誤" not in f_.read()
            assert len(os.listdir(bk_)) == 3 and os.listdir(tmpr_), "沒勾的不能刪"
            dlg_.destroy()
            TMP.remove(hk_root)
            _lap("命令列 --run")
            # 離線模式：狀態列常駐「已連線 / 離線 / 離線模式」和幾筆待同步；打開時不自動檢查更新、Telegram 先存本機
            from .gui import app as _appmod2
            from .core import telegram as _TG
            app._refresh_net()
            _t = app.net_lab.cget("text")
            assert not isinstance(_t, str) or "網路" in _t or "連線" in _t or "離線" in _t, _t
            called = []
            keep_chk = _appmod2.threading.Thread if hasattr(_appmod2, "threading") else None
            app.set_offline_mode(True)
            assert app.offline_mode()
            _t = app.net_lab.cget("text")
            assert not isinstance(_t, str) or "離線模式" in _t, _t
            keep_env = os.environ.pop("LTA_SELFTEST", None)
            try:
                import threading as _th
                real_thread = _th.Thread
                _th.Thread = lambda *a, **k: called.append(1) or real_thread(target=lambda: None)
                app.check_update(manual=False)                  # 離線模式：不自動連網
            finally:
                _th.Thread = real_thread
                if keep_env is not None:
                    os.environ["LTA_SELFTEST"] = keep_env
            assert not called, "離線模式不能自動檢查更新"
            _TG._enqueue("離線模式排隊的通知")
            app._refresh_net()
            _t = app.net_lab.cget("text")
            assert not isinstance(_t, str) or "1 筆待同步" in _t, _t
            assert "立刻同步" in app._net_tip() and "1 則" in app._net_tip()
            _TG._write_outbox([])
            app.set_offline_mode(False)
            assert not app.offline_mode() and "已關" in app.status_var.get(), app.status_var.get()
            _lap("待同步清單")
            # 📋 待同步清單（排隊的通知一則一則看、只送選的、刪掉）、看得到 Magic Tool 排隊的、恢復提示、排超過 7 天提醒一次
            import time as _time
            from .core import sharedqueue as _SQ
            keep_flush = _TG.flush
            sent_q = []
            try:
                _TG.flush = lambda cfg=None, now=None, ids=None, **kw: sent_q.append(ids) or (
                    _TG.remove(ids or [x["id"] for x in _TG.items()]))
                for w_ in ("SynthA", "SynthB", "SynthC"):
                    _TG._enqueue(f"<b>{w_} 量完了</b>")
                _SQ.write("magic", [{"kind": "蝕刻紀錄", "t": _time.time(), "label": "新增　SynthEtch"}])
                app._refresh_net()
                assert (_SQ.read("lta") or {}).get("count") == 3, _SQ.read("lta")
                assert "Magic Tool 有 1 筆待送" in app._net_tip(), app._net_tip()
                qd = app.open_queue()
                root.update()
                kids = qd.tree.get_children()
                _o = qd.others.cget("text")
                assert len(kids) == 3 and (not isinstance(_o, str) or "SynthEtch" in _o), (kids, _o)
                assert qd.sel_btn.instate(["disabled"]) is not False and qd.all_btn.instate(["!disabled"]) is not False
                from .gui import theme as _Tm
                qd.geometry(f"{_Tm.px(400)}x{_Tm.px(300)}")
                root.update()
                for b_ in (qd.all_btn, qd.sel_btn, qd.del_btn):          # 最小大小時按鈕不能被切掉
                    _x, _w, _qx, _qw = b_.winfo_rootx(), b_.winfo_width(), qd.winfo_rootx(), qd.winfo_width()
                    if all(isinstance(v_, int) for v_ in (_x, _w, _qx, _qw)):
                        assert b_.winfo_ismapped() and _x + _w <= _qx + _qw + 2, f"待同步清單縮小時按鈕被切掉：{b_.cget('text')}"
                qd.tree.selection_set(kids[0])
                root.update()
                assert qd.delete_selected(confirm=False) == 1 and len(qd.tree.get_children()) == 2
                qd.tree.selection_set(qd.tree.get_children()[0])
                root.update()
                picked = qd.send_selected()
                for _ in range(300):                                     # 背景送：慢的雲端機器最多等 6 秒
                    root.update()
                    time.sleep(0.02)
                    if len(qd.tree.get_children()) == 1 and "已補傳" in app.status_var.get():   # 背景送完、回到主執行緒
                        break
                assert sent_q and sent_q[-1] == picked and len(qd.tree.get_children()) == 1, (sent_q, picked)
                _t = app.net_lab.cget("text")
                assert not isinstance(_t, str) or "已連線，補送 1 筆" in _t, _t           # 補傳成功：右下角短暫提示
                app._net_flash_until = None
                # 排超過 7 天：提醒一次（同一批不再提醒）
                its = _TG._read_outbox()
                its[0]["t"] = _time.time() - 8 * 86400
                _TG._write_outbox(its)
                app.status("")
                app._refresh_net()
                _h = qd.head.cget("text")
                assert "超過 7 天" in app.status_var.get() and (not isinstance(_h, str) or "超過 7 天" in _h), app.status_var.get()
                app.status("")
                app._refresh_net()
                assert app.status_var.get() == "", "同一批只提醒一次：" + app.status_var.get()
                qd.destroy()
            finally:
                _TG.flush = keep_flush
                _TG._write_outbox([])
                _SQ.write("magic", [])
                app._refresh_net()
            assert _SQ.read("lta") is None
            _lap("說明對照介面")
            # 說明（helptext、guide、訊息）寫的「⚙ 設定 → 分頁 →「選項」」要真的有那個分頁、那個選項（介面改了說明也要改）
            from .core import helprefs as _H
            from .gui.settings_dialog import SettingsDialog as _SD
            sd_ = _SD(app)
            try:
                sd_._build_all()
                root.update()

                def _texts(w_):
                    out_ = []
                    try:
                        t_ = w_.cget("text")
                        if not isinstance(t_, str):                     # （沒有真的 Tk 的測試環境）
                            t_ = (getattr(w_, "kw", None) or {}).get("text")
                        if t_:
                            out_.append(str(t_))
                    except Exception:
                        pass
                    for k_ in w_.winfo_children():
                        out_ += _texts(k_)
                    return out_
                tab_texts = {name_: _texts(fr_) for name_, fr_ in sd_.tabs.items()}
                n_, bad_ = cursor_end_problems(root, sd_.win)       # 設定視窗的輸入框也是點進去游標在最後
                assert not bad_, "設定視窗：點進去游標不在最後：" + "；".join(bad_[:5])
                assert n_ >= 5, f"設定視窗只找到 {n_} 個輸入框"
                # v2.107.0：⌕ 找設定：跳到那一頁、再按一次找下一個；透明背景的選項在
                _f7 = sd_.find("圖例")
                assert _f7 is not None and "圖例" in _f7[1] and sd_._current_tab() == _f7[0], _f7
                _n7 = len(sd_.find_all("圖例"))
                _g7 = sd_.find("圖例", again=True)
                assert _g7 is not None and (_n7 == 1 or sd_._find_last[1] == 1), (_g7, _n7)
                assert sd_.find("zzqqxx不存在") is None and "找不到" in sd_.find_lab.cget("text")
                assert sd_.find_all("透明背景"), "設定頁少了「複製圖用透明背景」"
                assert sd_.find_all("跟著量"), "設定頁少了「跟著量」"
                assert sd_.find("") is None
                # v2.108.0：Ctrl+K 打字 → 最後一項「在設定裡找」；Esc 取消背景讀檔
                _cp8 = app._guide().CommandPalette(app, "圖例")
                root.update()
                assert any(e_[4] == "action:find_setting" for e_ in _cp8.shown), [e_[0] for e_ in _cp8.shown][-4:]
                _cp8.win.destroy()
                _sd8 = app.find_setting("透明背景")
                assert _sd8.find_var.get() == "透明背景" and _sd8._find_last[0] == "透明背景"
                _sd8.win.destroy()
                assert app._cancel_load() is None, "沒有在讀檔時 Esc 不動作"
                _g8 = app._compute_gen
                app._loading = _g8
                assert app._cancel_load() == "break" and app._compute_gen == _g8 + 1 and app._loading is None
                # v2.104.0：設定「效能」那一節有「最近 7 天最慢的 5 件事」
                assert any("最近 7 天最慢的 5 件事" in x_ for v_ in tab_texts.values() for x_ in v_), "設定頁少了「最近 7 天最慢的 5 件事」"
                assert sd_.week_lab.cget("text"), "最近 7 天的摘要不能空白"
                # v2.101.0：外觀、數據顏色都有真的圖的預覽；改顏色 → 預覽重畫
                t_end = time.time() + 5
                _both = lambda: (getattr(sd_._cycle_prev, "_img", None) is not None
                                 and getattr(sd_._theme_prev, "_img", None) is not None)
                while not _both() and time.time() < t_end:
                    root.update()
                    time.sleep(0.02)
                assert _both(), "設定視窗的圖預覽沒有畫出來（外觀、數據顏色各一張）：" + str(getattr(sd_._theme_prev, "cget")("text"))
                from .gui import minipreview as _MPv
                _cv, _lv = _MPv.app_curves(app)
                if app.category == "1D" and any(i_.run_id in app.cache for i_ in app._selected_infos()):
                    assert _cv and sd_._cycle_prev._real, "選了 1D 資料：設定的預覽要用真的曲線"
                d0_ = sd_._pp_drawn
                sd_.cycle_text.set("#ff0000 ; #00aa00")
                sd_._cycle_from_text()
                t_end = time.time() + 5
                while sd_._pp_drawn == d0_ and time.time() < t_end:
                    root.update()
                    time.sleep(0.02)
                assert sd_._pp_drawn > d0_, "改數據顏色後預覽沒有重畫"
            finally:
                sd_.win.destroy()
            src_ = _H.scan_sources(os.path.dirname(os.path.abspath(__file__)))
            bad_ = _H.check(src_, tab_texts)
            assert not bad_, "說明和介面對不上（改介面時說明也要改）：\n" + "\n".join(f"{w_}：{m_}" for w_, m_ in bad_[:20])
            assert sum(len(_H.find_refs(t_, list(tab_texts))) for _, t_ in src_) >= 3, "找不到「⚙ 設定 →」：掃描範圍不對？"
            # 命令列 --run：開好資料庫後直接選那個 run；不存在的 run 只在狀態列說明、不當掉
            first_r = app.last_items[0].run_id                  # 同一種資料（2D 磁場），換回原本的功能頁
            app._open_req = dict(run=first_r, problem="", path=app.db.path)
            app._apply_open_request()
            root.update()
            assert [int(x) for x in app.tree.selection()] == [first_r], app.tree.selection()
            app._open_req = dict(run=99999, problem="", path=app.db.path)
            app._apply_open_request()
            assert "沒有 run 99999" in app.status_var.get(), app.status_var.get()
            app._open_req = dict(run=None, problem="--run 後面要是 run 編號", path=None)
            app._apply_open_request()
            assert "開啟：" in app.status_var.get(), app.status_var.get()
            app.features.select("切換電流 Ic vs B（磁場）")
            _lap("lock-in、電流只從 0 往正掃")
            # lock-in、電流只從 0 往正掃：圖上方問一次「是交流振幅？」，回答後記住（是 → 標 I_ac、不再建議當 dV/dI）
            from .core import registry as _RGx

            class _StubIt:
                measured, run_id = "meas_voltage_Lockin1", 1
                ds = type("D", (), {"dependents": ["meas_voltage_Lockin1"]})()
                info = type("I", (), {"exp_name": "IV, By", "T_K": 0.05})()

                def iac_candidate(self):
                    return True
            keep_iac = app._view.get("iac", "—")
            app._view.pop("iac", None)
            fx = app._hint_fixes(app.current[app.category], [_StubIt()])
            assert any("交流振幅" in t for t, _f in fx) and any("dV/dI" in t for t, _f in fx), fx
            app.set_iac(True)
            assert _RGx.IAC_LABEL["on"] and app._view.get("iac") is True
            fx = app._hint_fixes(app.current[app.category], [_StubIt()])
            assert not any("dV/dI" in t or "交流振幅" in t for t, _f in fx), fx
            app.set_iac(None)
            assert "iac" not in app._view and not _RGx.IAC_LABEL["on"]
            if keep_iac != "—":
                app._view["iac"] = keep_iac
            _plot_done()
            _lap("電場 × 電場")
            # 電場 × 電場（雙閘極）：分在自己的種類、量測通道（K2 / lock-in）可以選、lock-in 有一鍵處理
            if runs.get("dual"):
                app.probe_bar.select(app.db.info(runs["dual"][0]).probe)
                app.kind_bar.select("2D:dualgate")
                wait()
                assert str(runs["dual"][0]) in app.tree.get_children(), "雙閘極的資料不在「電場 × 電場」"
                assert str(runs["gate"][0]) not in app.tree.get_children()
                app.tree.selection_set([str(runs["dual"][0])])
                app.features.select("雙閘極：電荷中性線的原點與斜率")
                _plot_done()
                assert app._chan_values == ["meas_voltage_K2", "meas_voltage_Lockin1"], app._chan_values
                assert any("厚度" in t for t in app._fix_actions_shown), app._fix_actions_shown
                app.set_channel("meas_voltage_Lockin1")
                _plot_done()
                assert any("lock-in" in t for t in app._fix_actions_shown), app._fix_actions_shown
                # 一鍵當作 dV/dI：名稱裡沒有 Iac → 打開「每筆的激發振幅」，填 5e-10 → 量測值變成 Ω
                old_pipe = json.loads(json.dumps(app._pipeline))
                app._lockin_fix()
                dlg = app._lockin_dlg
                rid = runs["dual"][0]
                dlg._vars[rid].set("5e-10")
                dlg._ok()
                from .core import registry as _RG
                assert app._lockin_amp.get(rid) == 5e-10 and _RG.LOCKIN_AMP.get(rid) == 5e-10, app._lockin_amp
                _plot_done()
                it_ = app._items()[0] if hasattr(app, "_items") else None
                if it_ is not None:
                    mz = it_.map2d().z
                    assert mz.unit == "Ω" and 700 < float(np.nanmedian(mz.values)) < 5000, (mz.unit, np.nanmedian(mz.values))
                assert any("激發振幅" in t for t in app._fix_actions_shown), app._fix_actions_shown
                app.undo()
                assert rid not in app._lockin_amp, "Ctrl+Z 沒有復原激發振幅"
                app.set_pipeline(old_pipe)
                app.set_channel("")
            _lap("R vs Vg 多筆")
            # R vs Vg 多筆（底部閘極固定在 −20 / 0 / +20 V）：逐筆設定表「一次填」等差數列、Ctrl+Z 一次復原
            if runs.get("gate_bg"):
                app.probe_bar.select(app.db.info(runs["gate_bg"][0]).probe)
                app.kind_bar.select("2D:gate")
                wait()
                app.tree.selection_set([str(r) for r in runs["gate_bg"]])
                app._on_select()
                app.features.select("R vs Vg（電阻）")
                _plot_done()
                assert app.item_tree is not None and app._fill_entry is not None, "R vs Vg 沒有逐筆設定表 / 一次填"
                assert "斜率" in dict(app.result.cards), app.result.cards
                assert "D = 0" in dict(app.result.cards), app.result.cards        # 7 筆：R_CNP 對稱找 D = 0
                # 搜尋框 BG=-10..10：名稱裡 BG_26=-8 / 0 / +8 V 的三筆；選取的其他四筆先藏著，清掉搜尋就選回來
                app.filter_var.set("BG=-10..10")
                root.update()                                       # 重填清單送出的選取事件處理過，藏起來的還要記著
                vis = [int(i) for i in app.tree.get_children()]
                want_vis = [r for r in runs["gate_bg"] if any(f"BG_26={v}V" in app.db.info(r).exp_name for v in (-8, 0, 8))]
                assert sorted(vis) == sorted(want_vis), (vis, want_vis)
                assert len(app._held_sel) == 4, app._held_sel
                app._remember_search()                              # 搜尋紀錄：Enter / 離開搜尋框時記住
                assert app.gui_settings["search_history"][0] == "BG=-10..10", app.gui_settings.get("search_history")
                # 釘選：固定在 ↓ 選單最上面
                keep_pins = list(app.gui_settings.get("search_pinned") or [])
                app.pin_search("BG=-10..10")
                mp = app.show_search_history(post=False)
                labs_ = _menu_labels(mp)                     # v2.140.0：上面多了記住的組合；釘選的在「最近的搜尋」第一個
                k0_ = next((k_ for k_, l_ in enumerate(labs_) if l_.startswith("最近的搜尋")), None)
                assert not labs_ or labs_[k0_ + 1] == "📌 BG=-10..10", labs_
                mp.destroy()
                for k_ in range(20):                                 # 新的搜尋很多也不會把釘選的擠掉
                    app.filter_var.set(f"T_{k_}K")
                    app._remember_search()
                assert "BG=-10..10" in app.gui_settings["search_pinned"]
                app.pin_search("BG=-10..10", pin=False)
                assert "BG=-10..10" not in app.gui_settings["search_pinned"]
                app.gui_settings["search_pinned"] = keep_pins
                app.filter_var.set("BG=-10..10")
                app.filter_var.set("")
                assert sorted(int(i) for i in app.tree.selection()) == sorted(runs["gate_bg"]), app.tree.selection()
                menu = app.show_search_history(post=False)          # ↓ 叫出最近的搜尋（測試時不彈出：彈出會等人點）
                assert menu is not None
                n_items = menu.index("end")
                assert not isinstance(n_items, int) or n_items >= 2, n_items        # 紀錄 + 分隔線 + 清除
                menu.destroy()
                app.filter_var.set("BG=2O")                         # 打錯：搜尋框下面說原因、不記進紀錄
                assert "2O 不是數字" in app._search_problem, app._search_problem
                ex_t = app._search_ex.cget("text")
                assert not isinstance(ex_t, str) or ex_t.startswith("⚠"), ex_t
                app._remember_search()
                assert "BG=2O" not in app.gui_settings["search_history"]
                app.filter_var.set("")
                assert not app._search_problem
                app.tree.selection_set([str(r) for r in runs["gate_bg"]])
                app._on_select()
                # 清單多一欄「閘極」：名稱裡有 BG_26=…V
                assert "gv" in app._tree_base_cols, app._tree_base_cols
                # 雙擊閘極欄 → 搜尋框填 BG=-24（同代號的舊條件換掉、其他留著）
                app.filter_var.set("T_1.6K BG=-20..20")
                app.filter_by_gate(runs["gate_bg"][0])
                assert app.filter_var.get() == "T_1.6K BG=-24", app.filter_var.get()
                assert [int(i) for i in app.tree.get_children()] == [runs["gate_bg"][0]], app.tree.get_children()
                app.filter_var.set("")
                assert sorted(int(i) for i in app.tree.selection()) == sorted(runs["gate_bg"]), app.tree.selection()
                # 逐筆設定表「⇩ 從名稱帶入」：括號裡的值（名稱讀到的 BG=…V）一次填成正式的值
                got_d = app.fill_from_defaults("other_v")
                st2 = app.per_run[app.current[app.category].store_key]["other_v"]
                assert got_d and len(got_d) == len(runs["gate_bg"]) and st2[runs["gate_bg"][0]] == "-24", (got_d, st2)
                app.undo()
                assert not any(st2.get(r) for r in runs["gate_bg"]), st2
                gv_t = app.tree.set(str(runs["gate_bg"][0]), "gv")
                assert not isinstance(gv_t, str) or gv_t == "BG=−24", gv_t
                # 一鍵動作做完：標題列下面短暫顯示「✓ 已完成：…」（只有真的改了設定才顯示）
                from .core import gatecal as GCx
                d_before = GCx.get("appl_TG")["d_nm"]
                app._run_fix(lambda: app.calibrate_gates({"appl_TG": {"d_nm": 33.3}}, src="自我測試"), "測試校正（V₀）")
                assert app._done_msg.startswith("✓ 已完成：測試校正") and "Ctrl+Z" in app._done_msg, app._done_msg
                assert abs(GCx.get("appl_TG")["d_nm"] - 33.3) < 1e-9
                assert app.undo_done() and abs(GCx.get("appl_TG")["d_nm"] - d_before) < 1e-9, "「↶ 復原」沒有復原"
                assert not app._done_msg
                # 之後又改了別的 → 「↶ 復原」不亂復原，提醒用 Ctrl+Z
                app._run_fix(lambda: app.calibrate_gates({"appl_TG": {"d_nm": 33.3}}, src="自我測試"), "測試校正（V₀）")
                app.calibrate_gates({"appl_TG": {"d_nm": 44.4}}, src="自我測試 2")
                assert not app.undo_done() and abs(GCx.get("appl_TG")["d_nm"] - 44.4) < 1e-9
                app.undo()
                app.undo()
                assert abs(GCx.get("appl_TG")["d_nm"] - d_before) < 1e-9
                app._done_msg = ""
                app._run_fix(lambda: None, "只是打開視窗")
                assert not app._done_msg, "沒有改設定卻顯示已完成"
                # 只看選取：取消選取兩筆 → 還留在清單裡；再按一次回到全部，選取照現在的
                app.toggle_only_selected()
                assert sorted(int(i) for i in app.tree.get_children()) == sorted(runs["gate_bg"])
                app.tree.selection_set([str(r) for r in runs["gate_bg"][2:]])
                app._on_select()
                assert sorted(int(i) for i in app.tree.get_children()) == sorted(runs["gate_bg"]), "取消選取的不該不見"
                app.toggle_only_selected()
                assert app._only_sel is None and len(app.tree.get_children()) > len(runs["gate_bg"])
                assert sorted(int(i) for i in app.tree.selection()) == sorted(runs["gate_bg"][2:])
                app.tree.selection_set([str(r) for r in runs["gate_bg"]])
                app._on_select()
                _plot_done()
                order = [int(i) for i in app.item_tree.get_children()]
                n_ = len(order)
                want1 = [f"{-30 + 10 * k:g}" for k in range(n_)]
                assert app.fill_item_series("other_v", f"−30:10:{-30 + 10 * (n_ - 1)}") is not None
                st = app.per_run[app.current[app.category].store_key]["other_v"]
                assert [st[r] for r in order] == want1, st
                assert app.fill_item_series("other_v", "−30:30:900") is None, "個數對不上要拒絕"
                app._fill_entry.delete(0, "end")
                app._fill_entry.insert(0, "-20:20")
                if isinstance(app._fill_entry.get(), str):          # 真的 Tk：從輸入框按「填入」
                    app._fill_from_entry()
                else:
                    app.fill_item_series("other_v", "-20:20")
                assert [st[r] for r in order] == [f"{-20 + 20 * k:g}" for k in range(n_)], st
                _plot_done()
                app.undo()
                assert [st.get(r) for r in order] == want1, "Ctrl+Z 要一次復原整組"
                app.undo()
                assert not any(st.get(r) for r in order), st
                _plot_done()
                assert app.result is not None, app.status_var.get()
                if runs.get("dual"):                               # 還原成原本的狀態（後面的測試接著用這張圖）
                    app.probe_bar.select(app.db.info(runs["dual"][0]).probe)
                    app.kind_bar.select("2D:dualgate")
                    wait()
                    app.tree.selection_set([str(runs["dual"][0])])
                    app._on_select()
                    app.features.select("雙閘極：電荷中性線的原點與斜率")
                    _plot_done()
            _lap("樣式列全部收起時")
            # 樣式列全部收起時，裝它們的框要縮回去（Tk 預設會維持原本高度，圖會被擠到最下面）
            keep_rows = set(app._rows_open)
            app._rows_manual = True                        # 測試期間不要被「圖太矮自動收起」打斷
            # v2.127.0：三列第一次展開才建；收著的時候數值照樣同步，展開後看得到、按得到
            app._set_style_rows({"style", "size", "general"})
            root.update_idletasks()
            from .gui import theme as _Th27
            for _k27, _fr27 in app._style_rows.items():          # 每一組都放得下（1500 px 寬的視窗）
                _ws27 = [g_.winfo_reqwidth() for g_, _r in _fr27.groups]
                _lim27 = max(_fr27.winfo_width(), _Th27.px(420))
                assert _fr27.winfo_width() <= 1 or max(_ws27) <= _lim27, f"{_k27} 有一組太寬，會被切掉：{_ws27}，這一列 {_fr27.winfo_width()} px"
            assert not app._row_todo and len(app.gen_widgets) >= 9 and len(app.range_entries) == 4
            _g27 = app._general_map(app.current[app.category])
            assert ("disabled" in str(app.gen_widgets["offset"].state())) == (_g27["offset"] is None), "展開時要補上變灰的狀態"
            root.update()
            h_open = app._rows_box.winfo_height()
            app._set_style_rows(set())
            root.update()
            h_closed = app._rows_box.winfo_height()
            if isinstance(h_open, int) and isinstance(h_closed, int):
                assert h_open > 20 and h_closed <= 4, f"樣式列收起後還佔 {h_closed} px（展開時 {h_open} px）"
            app._set_style_rows(keep_rows)
            root.update()
            app._rows_manual = False
            _lap("結果卡")
            # 結果卡：分析有回傳重要數字時，圖上方要出現小卡（點一下複製）
            if app.result is not None and getattr(app.result, "cards", None):
                assert app.cards_row.winfo_children(), "結果卡沒有顯示"
            app._show_cards([("ΔB", "6.5 mT"), ("A_eff", "0.32 μm²")])
            assert len(app.cards_row.winfo_children()[0].groups) == 4          # 兩張卡 + 「⧉ 表格」+「▴ 收成一行」
            _lap("收成一行")
            # 收成一行：提示、結果卡、一鍵按鈕變成一行摘要；展開 / 收起會記住
            keep_open = app.gui_settings.get("cards_open")
            app._show_fixes([("測試按鈕", lambda: None)])
            app.set_cards_open(False)
            assert app.cards_compact() and "ΔB 6.5 mT" in str(app._compact_lab.cget("text") or "ΔB 6.5 mT")
            fx = app._compact_fix.cget("text")
            assert not isinstance(fx, str) or fx.startswith("⚡ 測試按鈕"), fx                # 第一個一鍵直接在這一行
            app._hint_on, app._hint_full = True, "拖曳綠色星號：沿著中性線移動 D = 0 點"
            told0 = list(app.gui_settings.get("hint_told") or [])
            app.gui_settings["hint_told"] = [x for x in told0 if x != app.current[app.category].name]
            app._relayout_head()
            assert app.current[app.category].name in app.gui_settings["hint_told"], "收成一行時沒有提醒操作提示"
            assert "拖曳綠色星號" in getattr(app, "_hint_told_msg", ""), getattr(app, "_hint_told_msg", "")
            assert "拖曳綠色星號" in (app._take_hint_pending() or ""), "提醒要接在下一次「完成：…」後面"
            app.gui_settings["hint_told"] = told0
            app._hint_on = False
            if isinstance(app.compact_row.winfo_ismapped(), bool) or isinstance(app.compact_row.winfo_ismapped(), int):
                root.update()
                assert app.compact_row.winfo_ismapped() and not app.cards_row.winfo_ismapped() \
                    and not app.fix_bar.winfo_ismapped(), "收成一行時卡片和按鈕還在"
            app.set_cards_open(True)
            assert not app.cards_compact()
            root.update()
            if isinstance(app.compact_row.winfo_ismapped(), (bool, int)):
                assert not app.compact_row.winfo_ismapped() and app.cards_row.winfo_ismapped(), "展開後卡片沒有回來"
            app.gui_settings["cards_open"] = None
            assert app.cards_compact() == app._cards_compact_auto()
            app.gui_settings["cards_open"] = keep_open
            app._show_fixes([])
            _lap("文字結果開在獨立視窗")
            # 文字結果開在獨立視窗：換圖時跟著更新
            tw = app.show_text_window()
            app._set_text("測試標題", "測試內容 123")
            got_t = app._text_win_box.get("1.0", "end")
            assert not isinstance(got_t, str) or "測試內容 123" in got_t, got_t
            assert app.show_text_window() is tw, "再按一次應該叫出同一個視窗"
            tw.destroy()
            app._text_win = None
            app._copy_card("ΔB", "6.5 mT", True)
            app._show_cards([])
            _lap("📌 釘選比較、💬 最近的訊息、⌨ 快捷鍵速查表")
            # 📌 釘選比較、💬 最近的訊息、⌨ 快捷鍵速查表
            if app.result is not None and app.fig.axes:
                pinned = app.pin_figure()
                assert pinned and pinned["png"][:4] == b"\x89PNG", "釘選沒有存到圖"
                app._pins_win.refresh()
                app._pins_win.close()
                app._pins = []
            app.status("自我測試的訊息", "ok")
            assert app._status_log and app._status_log[-1][1] == "自我測試的訊息"
            from .gui import cheatsheet as CS
            CS.show_messages(app).destroy()
            CS.show_shortcuts(app).destroy()
            _lap("參數多的功能")
            # 參數多的功能：常用的放上面，其他收進「進階設定」，展開 / 收起依功能記住
            keep_a = app.current[app.category]
            big = max(app.analyses[app.category], key=lambda x: len(x.global_params))
            app.current[app.category] = big
            app._build_params()
            adv = getattr(app, "_adv", None)
            assert len(big.global_params) <= app.ADV_BASIC + 2 or (adv and adv.get("keys")), "進階設定沒有出現"
            if adv and adv.get("keys"):
                st = adv["store"]
                was = app._adv_open(st)
                app._toggle_adv(st)
                assert app._adv_open(st) != was
                app._toggle_adv(st)
                # 📌 釘到常用：進階裡的參數釘起來 → 跑到常用區（不在進階清單裡）；收進進階 → 反過來
                k_last = adv["keys"][-1]
                app._set_pin(st, k_last, "pin")
                assert k_last not in app._adv["keys"], "釘到常用的參数還在進階設定裡"
                first = next(k for k in app._param_widgets if k != k_last)
                app._set_pin(st, first, "demote")
                assert first in app._adv["keys"], "收進進階的參數沒有在進階設定裡"
                app._reset_pins(st)
                assert not app._pin_list("pinned_params", st)
            _lap("🙈 隱藏「扣背景」")
            # 🙈 隱藏「扣背景」：右鍵隱藏 → 所有頁都不顯示、計算當作沒勾，最下面有「已隱藏 · 點這裡恢復」
            hid_a = next((x for x in app.analyses.get(app.category, [])
                          if any(q.hideable and not q.conditions for q in x.global_params)), None)
            if hid_a is not None:
                from .core import registry as _RGh
                keep_h = list(app.gui_settings.get("hidden_params") or [])
                app.current[app.category] = hid_a
                app._build_params()
                assert "bg_sub" in app._param_widgets, "扣背景選項沒有顯示"
                app.hide_params(["bg_sub"])
                assert "bg_sub" not in app._param_widgets and app._hidden_row is not None, "隱藏後還看得到"
                assert app._params(per_item=False)["bg_sub"] is False and "bg_sub" in _RGh.HIDDEN_PARAMS
                t_h = app._hidden_row.cget("text")
                assert not isinstance(t_h, str) or "已隱藏" in t_h, t_h
                app.restore_hidden()
                assert "bg_sub" in app._param_widgets and app._hidden_row is None, "恢復後沒有回來"
                if "fraun" in app._param_widgets and "W_um" in app._param_widgets:   # 跟著一起隱藏（W、L、擬合範圍）
                    app.hide_params("fraun")
                    assert "fraun" not in app._param_widgets and "W_um" not in app._param_widgets, "W 沒有跟著隱藏"
                    assert app._params(per_item=False)["fraun"] is False
                    app.hide_params("fraun", False)
                    assert "W_um" in app._param_widgets
                app.gui_settings["hidden_params"] = keep_h
                _RGh.HIDDEN_PARAMS.clear()
                _RGh.HIDDEN_PARAMS.update(keep_h)
            app.current[app.category] = keep_a
            app._build_params()
            _lap("小螢幕")
            # 小螢幕：三列一次只展開一列（展開另一列時自動收起前一列）
            keep_rows, keep_one = set(app._rows_open), app.gui_settings.get("rows_one_at_a_time")
            app.gui_settings["rows_one_at_a_time"] = True
            app._set_style_rows(set())
            app._toggle_row("style")
            app._toggle_row("size")
            assert app._rows_open == {"size"}, f"一次只展開一列沒有作用：{app._rows_open}"
            app._toggle_row("size")
            assert app._rows_open == set()
            app.gui_settings["rows_one_at_a_time"] = False
            app._toggle_row("style")
            app._toggle_row("size")
            assert app._rows_open == {"style", "size"}, app._rows_open
            if keep_one is None:
                app.gui_settings.pop("rows_one_at_a_time", None)
            else:
                app.gui_settings["rows_one_at_a_time"] = keep_one
            app._set_style_rows(keep_rows)
            app._rows_manual = False
            root.update()
            _lap("左右並排的多張圖")
            # 左右並排的多張圖：欄位太窄 → 自動上下排；夠寬 → 回到左右並排（不重新計算）
            from .gui import style as STY
            keep_style = dict(app.plot_style)
            try:
                app.plot_style["layout"] = STY.LAYOUTS[0]
                app.plot_style["size_mode"] = STY.SIZE_MODES[0]
                app.fig.clear()
                gs2 = app.fig.add_gridspec(1, 2)
                axs = [app.fig.add_subplot(gs2[0, i]) for i in range(2)]
                for ax in axs:
                    ax.plot([0, 1], [0, 1])
                app.plot_style["panel_w"] = 5000
                app._relayout_panels()
                assert app._auto_stacked, "欄位太窄時沒有自動改成上下排"
                assert axs[0].get_subplotspec().get_gridspec().nrows == 2
                app.plot_style["panel_w"] = 50
                assert app._check_auto_stack() and not app._auto_stacked, "夠寬時沒有回到左右並排"
                assert axs[0].get_subplotspec().get_gridspec().ncols == 2
                root.update()
            finally:
                app.plot_style.clear()
                app.plot_style.update(keep_style)
                app._panel_orig = None
                app._auto_stacked = False
            _lap("⭐ / ✗")
            # ⭐ / ✗：標記、只看 ⭐、藏 ✗、Ctrl+Z 復原
            kids = list(app.tree.get_children())
            if len(kids) >= 3:
                r1, r2 = int(kids[0]), int(kids[1])
                app.set_run_marks({r1: "star", r2: "x"})
                assert app.tree.set(str(r1), "mk") == "⭐" and app.tree.set(str(r2), "mk") == "✗"
                app.only_star_var.set(True)
                app._on_mark_filter()
                assert list(app.tree.get_children()) == [str(r1)], app.tree.get_children()
                app.only_star_var.set(False)
                app.hide_x_var.set(True)
                app._on_mark_filter()
                assert str(r2) not in app.tree.get_children()
                app.hide_x_var.set(False)
                app._on_mark_filter()
                app.undo()
                assert app.run_marks.get(r1) is None and app.run_marks.get(r2) is None, app.run_marks
                app.redo()
                assert app.run_marks.get(r1) == "star"
                # 篩選藏起來的選取：取消篩選時選回來；全部被藏起來時圖留著；篩選中自己改選取就不再記著
                sel3 = [str(int(k)) for k in kids[:3]]
                app.tree.selection_set(sel3)
                app._on_select()
                _plot_done()
                had = app.result is not None
                app.only_star_var.set(True)
                app._on_mark_filter()
                app._on_select()
                root.update()                                       # 真的 Tk：重填清單送出的選取事件也要處理過
                app._on_select()
                assert list(app.tree.selection()) == [str(r1)] and app._held_sel == set(sel3[1:]), (app.tree.selection(), app._held_sel)
                chip_t = app.count_chip.cget("text")
                assert not isinstance(chip_t, str) or "藏 2" in chip_t, chip_t
                app.only_star_var.set(False)
                app._on_mark_filter()
                root.update()
                app._on_select()
                assert sorted(app.tree.selection()) == sorted(sel3) and not app._held_sel, (app.tree.selection(), app._held_sel)
                app.tree.selection_set(sel3[1:])                    # 選的都沒有 ⭐ → 篩選後全部藏起來：圖不要不見
                app._on_select()
                _plot_done()
                app.only_star_var.set(True)
                app._on_mark_filter()
                app._on_select()
                assert not app.tree.selection() and app._held_sel == set(sel3[1:]), app._held_sel
                assert not had or app.result is not None, "選取全部被篩選藏起來時圖不見了"
                app.tree.selection_set([str(r1)])                  # 篩選中自己選了別的 → 不再記著
                app._on_select()
                assert not app._held_sel, app._held_sel
                app.only_star_var.set(False)
                app._on_mark_filter()
                assert list(app.tree.selection()) == [str(r1)], app.tree.selection()
                app.set_run_marks({r1: None, r2: None})
            _lap("⌫ 修 noise、自動找跳點、同一組的所有溫度")
            # v2.72.0（使用者 2026-12-17）：⌫ 修 noise：點一下 / 框選拿掉原始點（記在那一筆資料上，Ctrl+Z）；清單「✂ N」；
            # 自動找跳點的視窗（◀ ▶ 一筆一筆看）；匯出 / 讀回；右鍵「選同一組的所有溫度」
            from .core import spikes as _SPK, tmpfiles as _TMPs
            from .analysis1d._common import erasable_of as _erof
            _iv0 = app.db.info(runs["iv"][0])
            app.probe_bar.select(_iv0.probe)
            app.kind_bar.select("1D")
            wait()
            app.tree.selection_set([str(runs["iv"][0])])
            app.features.select("曲線（IV / VI）")
            _plot_done()
            _SPK.clear()
            app.toggle_eraser(True)
            assert app._eraser_on and "✓" in app._icon_texts["erase"][0]
            _et = next(t for t in app._tools if type(t).__name__ == "EraserTool")
            _sets = _erof(app.fig)
            assert _sets, "曲線沒有把原始點交給橡皮擦"
            _ax, _rid, _ch, _xs, _ys, _ix = _sets[0]
            _k = len(_xs) // 3
            _px, _py = _ax.transData.transform((_xs[_k], _ys[_k]))
            assert _et.nearest(_px, _py)[2] == int(_ix[_k])
            # v2.73.0（使用者 16:59「選取後按 enter 套用」）：點一下 / 框選只是選（紅圈），Enter 才拿掉，Esc 取消
            assert _et.erase_at(_px, _py) == 1 and _SPK.count(_rid) == 0, "點一下只選、還沒拿掉"
            assert "已選 1 點" in app._noise_bar._what.cget("text") and "Enter" in app.status_var.get()
            assert _et.erase_at(_px, _py) == 0, "再點一次 = 取消選"
            _et.erase_at(_px, _py)
            assert _et.cancel() == 1 and _SPK.count(_rid) == 0 and not _et.pending, "Esc 取消：什麼都不改"
            _et.erase_at(_px, _py)
            _ev_k = type("Ev", (), dict(key="enter"))()
            _et.on_key(_ev_k)
            assert _SPK.count(_rid) == 1, "Enter 要套用"
            assert "✂1" in str(app.tree.set(str(_rid))[app.tree["columns"][3]]), app.tree.set(str(_rid))
            _plot_done()
            _xm = [ln_ for a_ in app.fig.axes for ln_ in a_.get_lines() if getattr(ln_, "lta_spike_mark", False)]
            assert _xm and all(ln_.get_visible() for ln_ in _xm), "橡皮擦開著：移除的點要畫紅 ×"
            app.toggle_eraser(False)                        # v2.74.0（使用者 18:05）：關掉 / 套用後紅 × 藏起來
            assert not any(ln_.get_visible() for ln_ in _xm), "橡皮擦關著：紅 × 要藏起來"
            _plot_done()
            assert not any(ln_.get_visible() for a_ in app.fig.axes for ln_ in a_.get_lines()
                           if getattr(ln_, "lta_spike_mark", False)), "重畫之後也藏著"
            app.toggle_eraser(True)
            _plot_done()
            app.undo()
            _plot_done()
            assert _SPK.count(_rid) == 0, "Ctrl+Z 要放回"
            _ax, _rid, _ch, _xs, _ys, _ix = _erof(app.fig)[0]
            (_bx0, _by0), (_bx1, _by1) = (_ax.transData.transform((_xs[_k], np.nanmin(_ys))),
                                          _ax.transData.transform((_xs[_k + 3], np.nanmax(_ys))))
            _et = next(t for t in app._tools if type(t).__name__ == "EraserTool")
            _n = _et.erase_box(_bx0 - 1, _by0 - 1, _bx1 + 1, _by1 + 1)
            assert _n >= 2 and _SPK.count(_rid) == 0, _n
            _what, _n2 = _et.apply()
            assert _what == "移除" and _n2 == _n and _SPK.count(_rid) == _n, (_what, _n, _n2)
            # 匯出 / 讀回（照 GUID）
            _d_sp = _TMPs.mkdtemp("lta_spikes_")
            try:
                _f_sp = app.export_spikes(os.path.join(_d_sp, "s.json"))
                app.clear_spikes([_rid])
                assert _SPK.count(_rid) == 0
                assert app.import_spikes(_f_sp) == (1, 0) and _SPK.count(_rid) == _n
            finally:
                _TMPs.remove(_d_sp)
            # 存在這個資料庫的設定裡（重開還在）
            with open(app._per_run_path(), encoding="utf-8") as _fsp:
                assert json.load(_fsp)[app.db.name]["__spikes__"][str(_rid)], "移除的跳點沒存起來"
            _plot_done()
            _et = next(t for t in app._tools if type(t).__name__ == "EraserTool")
            _et.erase_box(_bx0 - 1, _by0 - 1, _bx1 + 1, _by1 + 1)
            app.toggle_eraser(False)                       # 使用者 17:02：再按一次「⌫ 修 noise」= 套用並關掉
            assert _SPK.count(_rid) == 0 and not app._eraser_on, "再按一次橡皮擦要套用（放回）"
            app.toggle_eraser(True)
            _plot_done()
            for _w_ in (root, app.tree):                   # v2.166.0：焦點不在圖上（剛關掉視窗、點過清單）按 Enter 也要套用，不能直接重畫、選好的點就不見
                _et = next(t for t in app._tools if type(t).__name__ == "EraserTool")
                _ax, _rid, _ch, _xs, _ys, _ix = _erof(app.fig)[0]
                _px, _py = _ax.transData.transform((_xs[_k + 5], _ys[_k + 5]))
                _n = _SPK.count(_rid)
                assert _et.erase_at(_px, _py) == 1
                assert app._enter_key(type("Ev", (), dict(keysym="Return", widget=_w_))()) == "break" and _SPK.count(_rid) == _n + 1, str(_w_)
                app.undo()
                _plot_done()
                assert _SPK.count(_rid) == _n
            app.toggle_eraser(False)
            # v2.140.0（使用者 2026-12-24）：打 run 編號 → Enter 疊圖；「處理」一按就好；「輸出」選現在看到的 / 單純疊圖
            from .gui import pickbar as _PK40, workbar as _WB40
            _iv40 = [int(r_) for r_ in runs["iv"]]
            _pipe40 = json.dumps(_WB40.PL.normalize(app._pipeline))
            _set40 = dict(app.gui_settings)
            _sel40 = lambda: sorted(int(i_) for i_ in app.tree.selection())      # noqa: E731
            try:
                app.set_pipeline({"on": False, "scope": "全部", "steps": []})
                app.features.select("曲線（IV / VI）")
                app.tree.selection_set([str(_iv40[0])])
                _plot_done()
                app.filter_var.set(f"{_iv40[1]}, {_iv40[3]}-{_iv40[4]}, 99999, {runs['map'][0]}")
                assert _PK40.pick(app) == [_iv40[1], _iv40[3], _iv40[4]] == _sel40() and not app._held_sel, _sel40()
                _msg40 = app._found_tip
                assert "99999" in _msg40 and str(runs["map"][0]) in _msg40 and app._found_row.winfo_manager(), _msg40
                app.filter_var.set(f"{_iv40[5]} {_iv40[6]}")
                assert _PK40.pick(app, add=True) == sorted([_iv40[1], _iv40[3], _iv40[4], _iv40[5], _iv40[6]]) == _sel40(), "Ctrl+Enter = 加到已選的"
                assert not app.filter_var.get() and not app._found_row.winfo_manager(), "加完要可以接著打下一批"
                _plot_done()
                assert sorted(it.run_id for it in app.last_items) == _sel40() and app._view["sel_recent"]["1D"][0] == _sel40()
                _keep40 = _sel40()
                assert _PK40.save_named(app, "Fig 2a") == "Fig 2a"
                app.tree.selection_set([str(_iv40[0])])
                _plot_done()
                _m40 = app.show_search_history(post=False)
                _labs40 = [str(_m40.entrycget(k_, "label")) for k_ in range((_m40.index("end") or 0) + 1) if _m40.type(k_) != "separator"] \
                    if hasattr(_m40, "entrycget") and isinstance(_m40.index("end"), int) else []
                assert not _labs40 or (any("Fig 2a" in l_ for l_ in _labs40) and any("記住現在選的" in l_ for l_ in _labs40)), _labs40
                assert _PK40.use_group(app, _keep40, "Fig 2a") == _keep40 == _sel40()
                _PK40.forget_named(app, "Fig 2a")
                app.filter_var.set("沒有這種名稱zzz")
                assert _PK40.pick(app) == [] and _sel40() == [], "找不到時不能亂選"
                app.filter_var.set("")
                root.update()
                assert _sel40() == _keep40, "找不到、清掉搜尋之後，原本選的要回來"
                # 點選累加：點一下加選、再點一下取消
                _row40 = str(_iv40[2])
                app.tree.see(_row40)
                root.update()
                _bb40 = app.tree.bbox(_row40, "run")
                if _bb40:
                    _ev40 = type("E", (), dict(x=_bb40[0] + _bb40[2] // 2, y=_bb40[1] + 6, state=0))()
                    assert _PK40.click_add(app, _ev40) is None, "沒勾就照原本的"
                    app.click_add_var.set(True)
                    _g40 = _PK40.click_add(app, _ev40)
                    assert _g40 == "break" and _sel40() == sorted(_keep40 + [_iv40[2]]), (_g40, _sel40(), _keep40, _iv40, _bb40)
                    _PK40.click_add(app, _ev40)
                    assert _sel40() == _keep40
                    app.click_add_var.set(False)
                _plot_done()
                # 「處理」：一按就開、順序自己排、Ctrl+Z；開著時和修 noise 同一個位置
                _raw40 = _WB40.FD.tables(app.fig)[0]
                app._toggle_work("proc", True)
                assert app._work_bar.winfo_manager() == "pack" and not app._work_bar._chips["deriv"].cget("bg") == _WB40.T.ACCENTS["1D"]["main"]
                _x40 = [c_.winfo_reqwidth() for c_ in app._work_bar._chips.values()]
                _WB40.press(app, "deriv")
                _WB40.press(app, "smooth")
                _plot_done()
                assert [st_["key"] for st_ in app.steps_now()] == ["smooth", "deriv"]
                assert app._work_bar._chips["deriv"].cget("bg") == _WB40.T.ACCENTS["1D"]["main"], "開著的要看得出來"
                assert [c_.winfo_reqwidth() for c_ in app._work_bar._chips.values()] == _x40, "開關時旁邊的不能移位"
                app.features.select("微分 dV/dI · dI/dV")
                _plot_done()
                assert "再微分" in app._work_bar._twice.cget("text"), "本來就會微分的分析：要提醒會多微一次"
                app.features.select("曲線（IV / VI）")
                _plot_done()
                assert app._work_bar._twice.cget("text") == ""
                # 「輸出」：單純疊圖在背景畫，畫面、設定、原始資料模式都不變；數據不含疊圖平移
                app._toggle_work("out", True)
                assert "微分" in app._work_bar._now_tip
                _p40 = app._param_var(app.current["1D"].store_key, next(q_ for q_ in app.current["1D"].global_params if q_.key == "offset"))
                _p40.set("5")
                _plot_done()
                _state40 = (app.raw_mode, json.dumps(app._pipeline), app.current["1D"].name, app.fig.axes[0].get_ylabel(), len(app.fig.axes[0].lines))
                _h40, _r40, _n40 = _WB40.table(app, "raw")
                assert _h40 == _raw40["header"] and len(_r40) == len(_raw40["cols"][0]), (_h40, _raw40["header"])
                assert np.allclose([float(q_[1]) for q_ in _r40], _raw40["cols"][1], rtol=1e-6), "單純疊圖 = 沒有處理的原始數字"
                assert _state40 == (app.raw_mode, json.dumps(app._pipeline), app.current["1D"].name, app.fig.axes[0].get_ylabel(), len(app.fig.axes[0].lines))
                _h40b, _r40b, _ = _WB40.table(app, "now")
                assert "/d" in _h40b[1] and np.nanmax([abs(float(q_[-1])) for q_ in _r40b if q_[-1]]) < 0.9 * max(
                    np.nanmax(np.abs(ln_.get_ydata())) for ln_ in app.fig.axes[0].lines if len(ln_.get_xdata()) > 50), "疊圖平移不能算進數據"
                _p40.set("0.0")
                _plot_done()
                _h40c, _r40c, _ = _WB40.table(app, "both")
                assert len(_h40c) == len(_h40) + 1 + len(_h40b) and _h40c[1].startswith("原始 ")
                assert _WB40.copy_data(app, "both").count("\n") == len(_r40c)
                _d40 = TMP.mkdtemp("lta_out_")
                _got40 = _WB40.save_figure(app, "both", os.path.join(_d40, "a.png"))
                assert [os.path.basename(q_) for q_ in _got40] == ["a.png", "a_原始.png"] and all(os.path.getsize(q_) > 5000 for q_ in _got40)
                with open(_WB40.save_data(app, "now", os.path.join(_d40, "a.csv")), encoding="utf-8-sig") as _f40:
                    assert _f40.readline().count(",") == len(_h40b) - 1
                TMP.remove(_d40)
                # 手動平移：點線選那一筆、上下拖、↑↓、打數字；記在資料上，Ctrl+Z；文字結果寫每一筆移多少
                from .gui import shift_ui as _SH40
                from .core import repair as _RP40
                _RP40.clear()
                _WB40.press(app, "offset")
                _plot_done()
                assert "整條平移" in app.result.text and "對齊平台" in app.result.text, app.result.text[:200]
                assert "對齊平台" in app.proc_tags()
                app._toggle_work("shift", True)
                assert not _SH40.lines(app) and "微分" in app._work_bar._sh_hint.cget("text"), "微分的圖不能拖（移多少意思不同）"
                app.set_pipeline({"on": False, "scope": "全部", "steps": []})
                _plot_done()
                _lines40 = _SH40.lines(app)
                assert len({q_[0] for q_ in _lines40}) == len(_keep40)
                _tool40 = next(t_ for t_ in app._tools if isinstance(t_, _SH40.ShiftTool))
                _rid40, _ax40, _ln40, _k40 = _lines40[2]
                _ch40 = _SH40._channel(next(it_ for it_ in app.last_items if it_.run_id == _rid40))
                _j40 = len(_ln40.get_xdata()) - 3
                _pt40 = _ax40.transData.transform((_ln40.get_xdata()[_j40], _ln40.get_ydata()[_j40]))
                _E40 = lambda dy_: type("E", (), dict(x=float(_pt40[0]), y=float(_pt40[1]) + dy_, button=1, inaxes=_ax40, key=""))()      # noqa: E731
                _y40 = np.array(_ln40.get_ydata(), float)
                _tool40.on_press(_E40(0))
                assert app._shift_run == _rid40, (app._shift_run, _rid40)
                _tool40.on_motion(_E40(20))
                _tool40.on_release(_E40(20))
                _per40 = _ax40.transData.inverted()
                _want40 = float(_per40.transform((0, 20))[1] - _per40.transform((0, 0))[1])
                assert abs(_RP40.shift_of(_rid40, _ch40) - _want40 * _k40) < 1e-6 * abs(_want40 * _k40) + 1e-15, (_RP40.shift_of(_rid40, _ch40), _want40 * _k40)
                _plot_done()
                _new40 = next(q_ for q_ in _SH40.lines(app) if q_[0] == _rid40)
                assert np.allclose(np.array(_new40[2].get_ydata()) * _new40[3], (_y40 + _want40) * _k40, rtol=1e-6, atol=1e-12), "放開之後線要停在拖到的地方"
                assert all(np.array_equal(np.array(q_[2].get_ydata()), np.array(p_[2].get_ydata())) or q_[3] != p_[3]
                           for q_, p_ in zip(_SH40.lines(app), _lines40) if q_[0] != _rid40), "別的線一點都不能動"
                assert "手動平移 1 筆" in app.proc_tags() and "↕" in str(app.tree.set(str(_rid40))[app.tree["columns"][3]]) and "手動" in app.result.text
                _d40 = _RP40.shift_of(_rid40, _ch40)
                _SH40.nudge(app, -1)
                assert _RP40.shift_of(_rid40, _ch40) < _d40
                app._work_bar._sh_var.set("0.5")
                _SH40.typed(app)
                assert abs(_RP40.shift_of(_rid40, _ch40) - 0.5 * _SH40.scale(app)[0]) < 1e-12
                app._work_bar._sh_var.set("亂打")
                assert _SH40.typed(app) is None and _RP40.shift_of(_rid40, _ch40), "打錯不能把原本的弄掉"
                app.undo()
                app.undo()
                assert abs(_RP40.shift_of(_rid40, _ch40) - _d40) < 1e-15, "Ctrl+Z 一步一步回去"
                assert _SH40.clear_all(app) == 1 and not _RP40.RAW
                app._toggle_work("shift", False)
                _plot_done()
                # 以前「沒有可匯出的數據」的：上下對照、色圖
                app.features.select("曲線 + 微分 上下對照")
                _plot_done()
                assert not app.result.export and "" in _WB40.table(app)[0], "兩張子圖左右並排"
                app.toggle_eraser(True)
                assert app._work_bar is None and app._noise_bar is not None, "同一個位置，一次只有一種"
                app._toggle_work("proc", True)
                assert app._noise_bar is None and app._work_bar is not None
                app.toggle_raw(True)
                _plot_done()
                assert app._work_bar._chips["raw"].cget("bg") == _WB40.T.ACCENTS["1D"]["main"]
                _WB40.press(app, "norm")
                assert not app.raw_mode, "原始資料模式開著時按處理：先關掉，不然看不到效果"
                app.kind_bar.select("2D:field")
                wait()
                app.tree.selection_set(app.tree.get_children()[0])
                app.features.select("色圖（量測值）+ 點擊切線")
                _plot_done()
                assert app._work_bar._cat == "2D"
                _h40d, _r40d, _ = _WB40.table(app, "raw")
                _z40 = next(im_ for ax_ in app.fig.axes for im_ in list(ax_.images) + list(ax_.collections) if hasattr(im_, "_lta_mapkey")).lta_grid
                assert len(_r40d) == len(_z40[1]) and len(_h40d) == len(_z40[0]) + 1, "色圖 = 橫軸 × 縱軸的矩陣，不含切線"
                # v2.160.0（使用者 2026-12-26）：log₁₀ 按下去 = 先微分再取 log；和勾「色階用 log10」同一張圖；沒有微分的 = log₁₀|V|
                app.set_pipeline({"on": False, "scope": "全部", "steps": []})
                _WB40.press(app, "log")
                _plot_done()
                _lab40 = lambda: " ".join(ax_.get_ylabel() for ax_ in app.fig.axes).replace("$", "").replace("_{10}", "₁₀")      # noqa: E731
                _img40 = lambda: np.ma.filled(np.ma.asarray(next(im_ for ax_ in app.fig.axes for im_ in ax_.images).get_array(), float), np.nan)      # noqa: E731
                assert "log₁₀|" in _lab40() and "()" not in _lab40(), _lab40()
                app.features.select("色圖（微分 dZ/dF）+ 點擊切線")
                _plot_done()
                assert "log₁₀(dV/dI" in _lab40() and "dlog" not in _lab40() and "log₁₀|" not in _lab40(), _lab40()
                assert app._params()["log"] is False, "使用者自己的「色階用 log10」不能被改掉"
                _one40 = _img40()
                _WB40.set_ylog(app, True)
                _plot_done()
                assert not _WB40.PL.quick_state(app._pipeline, "2D")["log"] and np.allclose(_one40, _img40(), equal_nan=True), "兩個開關要是同一張圖"
                _WB40.press(app, "log")
                app.features.select("切換電流 Ic vs B（磁場）")
                _plot_done()
                assert app.result.text.startswith("資料處理的「log₁₀」沒有套用") and "log" not in app.proc_tags(), app.result.text[:80]
                _WB40.press(app, "log")
                # v2.162.0（使用者 2026-12-26「誤判的時候 也要有功能讓我修改」）：「✎ 判斷錯了…」選單 → 圖跟著變、記得住、Ctrl+Z
                from .core import sides as _SD40
                from .gui import side_ui as _SU40
                app.features.select("色圖（微分 dZ/dF）+ 點擊切線")
                _plot_done()
                assert "✎ 判斷錯了…" in app._fix_actions_shown, app._fix_actions_shown
                _rid162 = app.last_items[0].run_id
                _y162 = app.fig.axes[0].get_ylim()
                _m162 = _SU40.menu(app, [_rid162])
                _txt162 = {_m162.entrycget(k_, "label").strip(): k_ for k_ in range(_m162.index("end") + 1) if _m162.type(k_) != "separator"}
                _m162.invoke(next(k_ for t_, k_ in _txt162.items() if t_.startswith("只畫 I < 0")))
                _plot_done()
                assert app.fig.axes[0].get_ylim()[1] == 0 and "你設定的" in app.result.text, (app.fig.axes[0].get_ylim(), app.result.text[:120])
                _m162.destroy()
                app._save_per_run()
                _SD40.load_store(None)
                app._load_per_run()
                assert _SD40.FIX["side"] == {_rid162: "neg"}, ("重開要記得", _SD40.FIX)
                app.undo()
                _plot_done()
                assert not _SD40.to_store() and app.fig.axes[0].get_ylim() == _y162, "Ctrl+Z 回到自動判斷"
                # v2.163.0：改過判斷的是哪幾筆（清單右鍵、滑鼠提示）、一次回到自動；不可信的結果卡；圖放大
                assert _SU40.add_run_menu(app, _WB40.tk.Menu(app.root), [_rid162]) is None, "沒有改過的不多一項"
                _SU40.change(app, "side", [_rid162], "both")
                _SU40.change(app, "sym", [_rid162], "diff")
                assert "✎ 判斷是你改的：兩邊都畫、兩邊不對稱" in str(app._row_tip_text(str(_rid162)))
                _mm163 = _WB40.tk.Menu(app.root, tearoff=0)
                assert _SU40.add_run_menu(app, _mm163, [_rid162]).index("end") == 2 and "（1 筆）" in _mm163.entrycget(0, "label")
                _mm163.destroy()
                assert _SU40.select(app) == 1 and _SU40.clear(app, [_rid162]) == 1 and not _SU40.fixed_runs()
                app.undo()
                assert _SU40.fixed_runs() == [_rid162], "一次 Ctrl+Z 回來"
                app.undo()
                app.undo()
                _plot_done()
                _tiny163 = lambda: app.ui_simple() or getattr(app, "_icons_tiny", False)      # noqa: E731
                _walk163 = lambda w_: [w_] + [x_ for c_ in w_.winfo_children() for x_ in _walk163(c_)]      # noqa: E731
                _keep163 = {k_: app.gui_settings.get(k_) for k_ in ("cards_open", "big_plot", "left_rail")}
                _work163 = _WB40.is_open(app, "proc")
                app._toggle_work("proc", False)                    # 「處理」那一列開著時不顯示結果卡
                try:
                    app.gui_settings["cards_open"] = True
                    app._show_cards([("Ic+ 最大", "5.9 μA"), ("ΔB", "3 mT")], {"Ic+ 最大": "落在電流掃描範圍的邊上"})
                    _txt163 = [w_.cget("text") for w_ in _walk163(app.cards_row) if w_.winfo_class() == "Label"]
                    assert "Ic+ 最大（不可信）" in _txt163 and "ΔB" in _txt163 and any(t_.startswith("⚠ 落在") for t_ in _txt163), _txt163
                    app.gui_settings["cards_open"] = False
                    app._relayout_head()
                    assert "⚠ 5.9 μA" in app._compact_lab.cget("text") and "不可信" in app._compact_lab.cget("text"), app._compact_lab.cget("text")
                    # v2.164.0：圖上面少一列 —— 寬的時候收成一行的結果放在標題右邊；放不下就回到自己一列，標題不會被擠掉
                    from .gui.widgets import Flow as _Flow164
                    root.update()
                    _in164 = lambda w_: str(w_.pack_info()["in"]) if w_.winfo_manager() == "pack" else ""      # noqa: E731
                    if root.winfo_viewable() and app._plot_head.winfo_width() > 200:
                        app._cards_sig, app._cards_bad = (("Ic", "1 μA"),), {}
                        app._relayout_head()
                        root.update()
                        _w164 = app._plot_head.winfo_width()
                        assert app._compact_inline == (_in164(app.compact_row) == str(app._plot_head)), "放哪裡要和記的一樣"
                        if app._compact_inline:
                            assert app.plot_title.cget("text").replace("\n", "") == app.title_text(), "結果放到標題右邊時，標題不能被切"
                            assert app.compact_row.winfo_x() + app.compact_row.winfo_width() <= _w164 + 2
                        app._cards_sig = (("Ic", "很長的結果 " * 60),)
                        app._relayout_head()
                        root.update()
                        assert not app._compact_inline and _in164(app.compact_row) == str(app._head_extra), "放不下要自己一列"
                        assert app.compact_row.winfo_width() <= app._head_extra.winfo_width() and app._compact_btn.winfo_ismapped()
                    # 排好之後再排一次：什麼都不能動（動了會自己觸發自己，整個軟體卡住；這一版做到一半真的發生過）。
                    # 結果卡展開 / 收起 ×（平常、開著「修 noise」「處理」「輸出」）都要試：雲端的 Mac 就是卡在「修 noise」開著的時候
                    from collections import Counter as _Cnt164
                    _n164, _pb164 = _Cnt164(), app._place_bars
                    app._place_bars = lambda: (_n164.update(["n"]), _pb164())[1]
                    _open_with164 = dict(平常=None, 修noise=(lambda on_: app.toggle_eraser(on_)), 處理=(lambda on_: _WB40.toggle(app, "proc", on_)),
                                         輸出=(lambda on_: _WB40.toggle(app, "out", on_)))
                    try:
                        for _open164 in (False, True):
                            for _name164, _tog164 in _open_with164.items():
                                app.gui_settings["cards_open"] = _open164
                                app._cards_sig = (("Ic", "1 μA"),)
                                if _tog164 is not None:
                                    _tog164(True)
                                app._relayout_head()
                                for _ in range(3):
                                    root.update()
                                assert (_name164 == "平常") == (not app._head_taken()), (_name164, "這一塊有沒有被佔用要認得出來")
                                _msg164 = _head_again(app)
                                assert not _msg164, (_name164, _open164, _msg164)
                                _n164.clear()
                                app._bars_turn = 0
                                app._place_bars_later()
                                _t164 = time.time() + 0.4
                                while time.time() < _t164:
                                    root.update()
                                assert _n164["n"] <= 2, ("一直在重排", _name164, _open164, _n164)
                                if _tog164 is not None:
                                    _tog164(False)
                                    root.update()
                                    assert not app._head_taken() and (app.fix_bar.winfo_manager() or not app._fix_n or app.cards_compact()), "關掉之後「一鍵」要回來"
                        # 保險：就算哪天又寫出會自己觸發自己的，也不能困在 update_idletasks 裡出不來（和電腦快慢無關）
                        app._place_bars = lambda: (_n164.update(["n"]), setattr(app, "_bars_job", None), app._place_bars_later())
                        _n164.clear()
                        app._bars_turn, app._bars_job = 0, None
                        app._place_bars_later()
                        root.update_idletasks()
                        assert 1 < _n164["n"] <= app.BARS_PER_TURN and "timer" in str(root.tk.call("after", "info", app._bars_job)), \
                            ("連排太多次時要改用計時器", _n164)
                    finally:
                        app._place_bars = _pb164
                        if app._bars_job:
                            root.after_cancel(app._bars_job)
                        app._bars_job, app._bars_turn = None, 0
                    assert app._rows_of([300, 300, 100], 800, 10) == 1 and app._rows_of([300, 300, 100], 700, 10) == 2 and app._rows_of([900], 700, 10) == 1
                    app.gui_settings["cards_open"] = True
                    app._cards_sig = None
                    app._show_cards([("Ic", "1 μA")])
                    root.update()
                    root.update()
                    if app._fix_n and not app._bar_inline["fix"] and app.fix_bar.winfo_manager():
                        _beside164 = _in164(app.fix_bar) == str(app.cards_row)
                        assert _beside164 == app._fix_beside_cards(), ("「一鍵」該不該在結果卡旁邊", _beside164)
                        if _beside164 and root.winfo_viewable():
                            _cf164 = next(w_ for w_ in app.cards_row.pack_slaves() if isinstance(w_, _Flow164))
                            assert app.fix_bar.winfo_rootx() >= _cf164.winfo_rootx() + app._flow_need(_cf164) - 4, "不能蓋到結果卡"
                    _rail163 = app._left_rail
                    assert app.set_big_plot(False) is False and not app._left_rail and (_tiny163() or any("⤢ 圖放大" in t_ and not t_.startswith("✓") for t_, _f in app._menu_items("view")))
                    app.toggle_left_rail()
                    app.toggle_left_rail()                         # 自己展開的：視窗再窄也不自動縮
                    assert app.auto_width(width=900) in ("", "mid") and not app._left_rail, "自己按 » 展開的要照他的"
                    app.set_big_plot(True)
                    assert "left_rail" not in app.gui_settings and (_tiny163() or any(t_.startswith("✓ ⤢ 圖放大") for t_, _f in app._menu_items("view")))
                    app._auto_rail = False
                    app._set_left_rail(_rail163)
                    root.update()
                finally:
                    for k_, v_ in _keep163.items():
                        app.gui_settings.pop(k_, None) if v_ is None else app.gui_settings.__setitem__(k_, v_)
                    app._cards_sig = None
                    app._show_cards(getattr(app.result, "cards", None) or [], getattr(app.result, "doubt", None))
                    app._relayout_head()
                    app._toggle_work("proc", _work163)
            finally:
                from .core import repair as _RP40
                _RP40.clear()
                app._work_open.clear()
                _WB40.show(app)
                if app.raw_mode:
                    app.toggle_raw(False)
                app.set_pipeline(json.loads(_pipe40))
                app.gui_settings.update({k_: v_ for k_, v_ in _set40.items() if app.gui_settings.get(k_) != v_})
                app.filter_var.set("")
                app.kind_bar.select("1D")
                wait()
                app.tree.selection_set([str(runs["iv"][0])])
                app.features.select("曲線（IV / VI）")
                _plot_done()
            # v2.139.0（使用者 2026-12-24）：⌫ 修 noise：不管看的是哪個分析，都能在圖上選一段修
            from .core import repair as _RP39
            from .gui import noise_ui as _NZ39
            _kt39 = app.gui_settings.get("noise_target")
            _tool39 = lambda: next(t for t in app._tools if type(t).__name__ == "EraserTool")      # noqa: E731
            _line39 = lambda k_: next((np.array(q_[4]) for q_ in _tool39()._vlines() if q_[2] == k_), None)      # noqa: E731
            _RP39.clear()
            try:
                app.toggle_eraser(True)
                for _nm39 in ("曲線（IV / VI）", "微分 dV/dI · dI/dV", "背景相減（多項式 / 平滑）", "電阻 R（直線擬合）vs T"):
                    app.features.select(_nm39)
                    _plot_done()
                    assert app._noise_bar is not None and app._noise_bar.winfo_manager() == "pack" and not app._noise_sel, "工具開著：修法那一列要在"
                    assert "disabled" in str(app._noise_bar._ops["smooth"].state())
                    _t39 = _tool39()
                    _vl39 = max(_t39._vlines(), key=lambda q_: np.isfinite(q_[4]).sum())
                    _k39, _y39 = _vl39[2], np.array(_vl39[4])
                    _ix39 = np.flatnonzero(np.isfinite(_vl39[3]) & np.isfinite(_y39))
                    _ix39 = _ix39[len(_ix39) // 3:len(_ix39) // 3 + max(len(_ix39) // 8, 8)]
                    _p39 = _t39._px(_vl39[0], _vl39[3][_ix39], _y39[_ix39])
                    assert _t39.erase_box(_p39[:, 0].min() - 1, _p39[:, 1].min() - 1, _p39[:, 0].max() + 1, _p39[:, 1].max() + 1) >= 3, _nm39
                    assert "已選" in app._noise_bar._what.cget("text") and "disabled" not in str(app._noise_bar._ops["smooth"].state())
                    assert app._noise_sel.get("raw"), f"{_nm39}：橫軸就是掃描的電流，要對得到原始點"
                    app.gui_settings["noise_target"] = "view"
                    assert _NZ39.apply(app, "cut") >= 1 and _RP39.VIEW.get(_nm39) and not _RP39.RAW
                    _plot_done()
                    assert np.isnan(_line39(_k39)).sum() > np.isnan(_y39).sum() and "只在這張圖手動修過" in app.result.text, _nm39
                    assert "manual_fix" in app.result.export and app._noise_sel, "修完選取還在，可以換一種修法"
                    assert _NZ39.apply(app, "line") >= 1 and sum(len(v_) for v_ in _RP39.VIEW[_nm39].values()) == 1, "換一種修法不是疊上去"
                    _plot_done()
                    assert np.isfinite(_line39(_k39)[_ix39]).all()
                    app.undo()
                    app.undo()
                    _plot_done()
                    assert not _RP39.VIEW and np.array_equal(np.nan_to_num(_line39(_k39)), np.nan_to_num(_y39)), "Ctrl+Z 要回到原本"
                    _tool39().cancel()
                _t39, _bb39 = _tool39(), app.fig.axes[0].bbox          # 從圖的外緣開始框也算；離太遠不算
                _st39 = _t39._start(_bb39.x0 + 50, _bb39.y1 + 20)
                assert _st39 and _st39[2] is app.fig.axes[0] and _bb39.contains(*_st39[:2]) and _t39._start(_bb39.x0 - 400, _bb39.y1 + 400) is None
                # 框到好幾筆：輪流只選其中一筆，輪完回到全部
                app.tree.selection_set([str(r_) for r_ in runs["iv"][:3]])
                app.features.select("曲線（IV / VI）")
                _plot_done()
                _bb39 = app.fig.axes[0].bbox
                _all39 = _tool39().erase_box(_bb39.x0 + 1, _bb39.y0 + 1, _bb39.x1 - 1, _bb39.y1 - 1)
                _n39 = [_NZ39.swap(app) for _i39 in range(len(app.last_items) + 1)]
                assert len(app.last_items) == 3 and sum(_n39[:-1]) == _all39 == _n39[-1] and max(_n39[:-1]) < _all39, (_all39, _n39)
                _NZ39.swap(app)
                assert len({k_[0] for k_ in app._noise_sel["raw"]}) == 1 and "▸" in app._noise_bar._alt.cget("text")
                app.root.update()
                _x39 = [b_.winfo_rootx() for b_ in app._noise_bar._ops.values()]
                assert _NZ39.apply(app, "smooth") >= 1
                _plot_done()
                assert "▸" in app._noise_bar._alt.cget("text") and app._noise_bar._alt.winfo_manager() == "pack", "修完要能接著改選下一條"
                _r39 = {k_[0] for k_ in app._noise_sel["raw"]}
                app.root.update()
                _a39 = app._noise_bar._alt
                _e39 = _a39.winfo_rootx() + _a39.winfo_width()
                _NZ39.swap(app)
                app.root.update()
                assert {k_[0] for k_ in app._noise_sel["raw"]} != _r39 and _a39.winfo_rootx() + _a39.winfo_width() == _e39, "▸ 要能在同一個地方連按"
                _tool39().cancel()
                app.root.update()
                assert [b_.winfo_rootx() for b_ in app._noise_bar._ops.values()] == _x39, ("選的文字變了，按鈕不能移位（連按會按錯）", _x39, [b_.winfo_rootx() for b_ in app._noise_bar._ops.values()], app._noise_bar._what.master.winfo_width())
                _RP39.clear()
                _tool39().cancel()
                app.tree.selection_set([str(runs["iv"][0])])
                _plot_done()
                # 修在原始資料：這一筆在別的功能也變了、清單有 ≈、存得起來
                app.features.select("曲線（IV / VI）")
                _plot_done()
                _t39 = _tool39()
                _vl39 = _t39._vlines()[0]
                _p39 = _t39._px(_vl39[0], _vl39[3][20:40], _vl39[4][20:40])
                _t39.erase_box(_p39[:, 0].min() - 1, _p39[:, 1].min() - 1, _p39[:, 0].max() + 1, _p39[:, 1].max() + 1)
                app.gui_settings["noise_target"] = "raw"
                assert _NZ39.apply(app, "line") == 1 and _RP39.count(_rid) == 1 and not _RP39.VIEW
                _plot_done()
                assert "手動修過原始資料" in app.result.text and "≈1" in str(app.tree.set(str(_rid))[app.tree["columns"][3]])
                assert app._result_data({})["provenance"]["manual_repairs"]["raw"][str(_rid)], "結果檔要記修過什麼"
                app._save_per_run()
                with open(app._per_run_path(), encoding="utf-8") as _f39:
                    assert json.load(_f39)[app.db.name]["__fix__"]["raw"][str(_rid)]
                assert _NZ39.apply(app, "undo") == 1 and not _RP39.RAW
                _plot_done()
                # 色圖：框一塊；原始資料、只有這張圖都可以
                app.kind_bar.select("2D:field")
                wait()
                app.tree.selection_set(app.tree.get_children()[0])
                app.features.select("色圖（量測值）+ 點擊切線")
                _plot_done()
                _im39 = lambda: next(im_ for ax_ in app.fig.axes for im_ in list(ax_.images) + list(ax_.collections) if hasattr(im_, "_lta_mapkey"))      # noqa: E731
                _bb39 = _im39().axes.bbox
                _z39 = np.array(_im39().lta_grid[2], float)
                for _tg39 in ("raw", "view"):
                    app.gui_settings["noise_target"] = _tg39
                    assert _tool39().erase_box(_bb39.x0 + 0.4 * _bb39.width, _bb39.y0 + 0.3 * _bb39.height,
                                               _bb39.x0 + 0.5 * _bb39.width, _bb39.y0 + 0.6 * _bb39.height) == 1
                    assert app._noise_sel["rawbox"] and app._noise_sel["n"] > 1
                    assert _NZ39.apply(app, "cut") == 1 and bool(_RP39.RAW) == (_tg39 == "raw") and bool(_RP39.VIEW) == (_tg39 == "view")
                    _plot_done()
                    assert np.isnan(_im39().lta_grid[2]).sum() == np.isnan(_z39).sum() + app._noise_sel["n"], _tg39
                    assert _NZ39.apply(app, "undo") == 1
                    _plot_done()
                    assert np.array_equal(np.nan_to_num(_im39().lta_grid[2]), np.nan_to_num(_z39))
                    _tool39().cancel()
                # 色圖上疊著算出來的點（Ic）：先選色圖，可以改選點、再改回來
                app.features.select("切換電流 Ic vs B（磁場）")
                _plot_done()
                _bb39 = _im39().axes.bbox
                _tool39().erase_box(_bb39.x0 + 2, _bb39.y0 + 2, _bb39.x1 - 2, _bb39.y1 - 2)
                assert app._noise_sel.get("rawbox") and app._noise_bar._alt.winfo_manager() == "pack", "先選色圖，並且可以改選"
                _NZ39.swap(app)
                assert app._noise_sel.get("view") and not app._noise_sel.get("viewbox") and "色圖" in app._noise_bar._alt.cget("text")
                _NZ39.swap(app)
                assert app._noise_sel.get("rawbox")
                _tool39().cancel()
                assert app._noise_bar._alt.winfo_manager() == "", "沒選東西就不要有「改選」"
            finally:
                _RP39.clear()
                app._noise_sel = None
                app.toggle_eraser(False)
                if _kt39 is None:
                    app.gui_settings.pop("noise_target", None)
                else:
                    app.gui_settings["noise_target"] = _kt39
                assert app._noise_bar is None, "關掉工具：那一列要收起來"
                app.kind_bar.select("1D")
                wait()
                app.tree.selection_set([str(runs["iv"][0])])
                app.features.select("曲線（IV / VI）")
                _plot_done()
            # v2.75.1（使用者 18:56）：清單下面一行寫完整的實驗描述（滑鼠指的那筆 / 選的第一筆）
            app.tree.selection_set([str(runs["iv"][0])])
            root.update()
            _full = app.db.info(runs["iv"][0]).exp_name
            assert _full in app._show_desc(None), app._show_desc(None)
            _dl = app.desc_line.cget("text")
            assert _dl is None or _full in str(_dl), _dl
            assert app.db.info(runs["iv"][1]).exp_name in app._show_desc(str(runs["iv"][1]))
            assert app._desc_need() > 0
            # v2.74.0（使用者 17:55）：通用設定「電壓單位」
            app.tree.selection_set([str(runs["iv"][0])])
            app.features.select("微分 dV/dI 對 V")
            app.gen_vars["vunit"].set("μV")
            app._on_volt_unit()
            _plot_done()
            assert "μV" in app.fig.axes[0].get_xlabel(), app.fig.axes[0].get_xlabel()
            assert app.gui_settings["volt_unit"] == "μV"
            app.gen_vars["vunit"].set("mV")
            app._on_volt_unit()
            _plot_done()
            assert "mV" in app.fig.axes[0].get_xlabel(), app.fig.axes[0].get_xlabel()
            app.gen_vars["vunit"].set("自動")
            app._on_volt_unit()
            _plot_done()
            # v2.73.0（使用者 17:15）：「＋ 輔助」：MAR 標記、找谷預設關（只看原始的圖），一顆一顆開
            app.tree.selection_set([str(runs["iv"][0])])
            app.features.select("微分 dV/dI 對 V")
            _plot_done()
            _aux = {q_.key: on_ for q_, on_ in app.aux_params()}
            assert _aux.get("aux_mar") is False and _aux.get("aux_dips") is False, _aux
            assert app._aux_n >= 2 and app.aux_bar.winfo_children(), "圖上方要有「輔助：」那一列"
            assert "Δ(0)" not in dict(app.result.cards or []), "MAR 沒開就不要自動找 Δ"
            assert app.toggle_aux("aux_mar") is True
            _plot_done()
            assert {q_.key: on_ for q_, on_ in app.aux_params()}["aux_mar"] is True
            # v2.74.0：輔助記住常開的（換功能也帶上）
            app.features.select("dV/dI 對 V + I–V 疊圖")
            _plot_done()
            assert {q_.key: on_ for q_, on_ in app.aux_params()}.get("aux_mar") is True, "換功能要帶上「標 MAR」"
            assert app.gui_settings.get("aux_on", {}).get("aux_mar") is True
            # 疊圖中間的分界：拖到 60 % 高度 → 微分佔 35 %
            _sp = next(t for t in app._tools if type(t).__name__ == "SplitTool")
            assert _sp.handles(), "疊圖要有可以拖的分界"
            # v2.105.0：數字輸入框 ↑ ↓ 調最後一位數（Shift 十格）；不是數字的不動
            from .gui import widgets as _WN
            assert _WN.nudge_text("0.35", 1) == "0.36" and _WN.nudge_text("12", -1, big=True) == "2"
            assert _WN.nudge_text("1.5e-6", 1) == "1.6e-6" and _WN.nudge_text("0.00", -1) == "-0.01"
            assert _WN.nudge_text("T_1.6K", 1) is None and _WN.nudge_text("", 1) is None
            _nv = tk.StringVar(value="0.50")
            from tkinter import ttk as _ttkN
            _ne = _ttkN.Entry(app.root, textvariable=_nv)
            _nw = []
            _nv.trace_add("write", lambda *a_: _nw.append(_nv.get()))

            class _NE:
                state = 0
                widget = _ne
            assert _WN._nudge(_NE(), 1) == "break" and _nv.get() == "0.51" and _nw == ["0.51"], (_nv.get(), _nw)
            _NE.state = 1
            assert _WN._nudge(_NE(), -1) == "break" and _nv.get() == "0.41"
            _nv.set("abc")
            assert _WN._nudge(_NE(), 1) is None and _nv.get() == "abc"
            _ne.destroy()
            # v2.105.0：選取摘要、run 很多時搜尋框停一下才重列
            _sm = app.selection_summary()
            assert _sm.startswith("選 ") and "run " in _sm, _sm
            _o_all, _fills = app.all_runs, []
            _o_fill = app._fill_tree
            app._fill_tree = lambda *a_, **k_: (_fills.append(1), _o_fill(*a_, **k_))[1]
            try:
                app.filter_var.set("zz")
                assert len(_fills) == 1 and app._filter_job is None, "run 少的時候打字馬上重列"
                app.all_runs = list(_o_all) * (app.FILTER_DEBOUNCE_RUNS // max(len(_o_all), 1) + 2)
                _fills.clear()
                for _t in ("z", "zy", "zyx"):
                    app.filter_var.set(_t)
                assert not _fills and app._filter_job is not None, "run 很多：連續打字先不重列"
                app.all_runs = _o_all
                _te = time.time() + 3
                while app._filter_job is not None and time.time() < _te:
                    root.update()
                    time.sleep(0.02)
                assert len(_fills) == 1, ("停下來只重列一次", len(_fills))
            finally:
                app.all_runs = _o_all
                app._fill_tree = _o_fill
                app.filter_var.set("")
            _plot_done()
            # v2.103.0：清單欄寬的量測有快取（同一欄一樣的字只量一次）；重量一次結果一樣
            app._fill_tree()
            _cw = {c_: app.tree.column(c_, "width") for c_ in app.tree["columns"]}
            _nf = len(app._fw_cache[1])
            assert _nf > 0, "欄寬量測要有快取"
            app._autofit_columns()
            assert len(app._fw_cache[1]) == _nf, "第二次不該再量新的字"
            assert {c_: app.tree.column(c_, "width") for c_ in app.tree["columns"]} == _cw, "欄寬結果要一樣"
            # v2.106.0：滑鼠在圖例的某一項上 → 那條線加粗（疊一條 animated 的線，離開就拿掉；不進 ax.lines）
            _axL = next((x_ for x_ in app.fig.axes if x_.get_legend() is not None and len(x_.lines) >= 2), None)
            if _axL is not None:
                _lnL = next(l_ for l_ in _axL.lines if l_.get_gid() != "nohover")
                _nL = len(_axL.lines)
                assert app.hover._highlight(_lnL) is True and app.hover._hl[0] is _lnL
                assert len(_axL.lines) == _nL and any(a_ is app.hover._hl[1] for _x, a_ in app.hover.extra)
                assert app.hover._highlight(_lnL) is False
                _ovL = app.hover._hl[1]
                assert app.hover._highlight(None) is True and app.hover._hl == (None, None)
                assert not any(a_ is _ovL for _x, a_ in app.hover.extra)
            # v2.103.0：拖動中的橡皮筋（框選的框、選範圍的色帶、分界線）只 blit，不重畫整張圖
            from lta.gui import interact as _IA
            from matplotlib.patches import Rectangle as _Rc
            _cv = app.canvas
            _idle_n, _blit_n = [], []
            _o_idle, _o_blit = _cv.draw_idle, _cv.blit
            _cv.draw_idle = lambda *a, **k: _idle_n.append(1)
            _cv.blit = lambda *a, **k: (_blit_n.append(1), _o_blit(*a, **k))[1]
            try:
                _ax0 = app.fig.axes[0]
                _rc = _Rc((0, 0), 1, 1, animated=True)
                _ax0.add_patch(_rc)
                _cv.draw()                                  # 背景（animated 的不在裡面）
                for _k in range(6):
                    _rc.set_bounds(0, 0, 1 + _k, 1 + _k)
                    _IA.rubber(app, _ax0, _rc)
                assert len(_blit_n) >= 6 and not _idle_n, ("橡皮筋要用 blit、不要整張重畫", len(_blit_n), len(_idle_n))
                _IA.rubber_done(app, _rc)
                _rc.remove()
                # 沒有背景（剛換圖）→ 退回整張重畫，不能出錯
                app.hover.bg = None
                _rc2 = _Rc((0, 0), 1, 1, animated=True)
                _ax0.add_patch(_rc2)
                _IA.rubber(app, _ax0, _rc2)
                assert _idle_n, "沒有背景要退回 draw_idle"
                _IA.rubber_done(app, _rc2)
                _rc2.remove()
            finally:
                _cv.draw_idle, _cv.blit = _o_idle, _o_blit
            _plot_done()
            _sp = next(t for t in app._tools if type(t).__name__ == "SplitTool")
            assert _sp.apply(0.6) == 0.35
            _plot_done()
            assert abs(float(app.current_param("tw_split")) - 0.35) < 1e-9
            app.undo()
            _plot_done()
            app.toggle_aux("aux_mar", False)
            _plot_done()
            app.features.select("微分 dV/dI 對 V")
            _plot_done()
            assert {q_.key: on_ for q_, on_ in app.aux_params()}["aux_mar"] is False, "關掉也要跟著（共用）"
            assert app.gui_settings.get("aux_on", {}).get("aux_mar") is False
            app.features.select("曲線（IV / VI）")
            _plot_done()
            # 右鍵「選同一組的所有溫度」（名稱除了 T_ 以外一樣）、只選某個溫度範圍
            _grp = app.same_group_runs(runs["iv"][0])
            assert {r_.run_id for r_ in _grp} >= set(runs["iv"]), ([r_.run_id for r_ in _grp], runs["iv"])
            _Ts = sorted(r_.T_K for r_ in _grp)
            _sel = app.select_same_group(runs["iv"][0])
            assert len(_sel) == len(_grp), (_sel, len(_grp))
            _sel2 = app.select_same_group(runs["iv"][0], _Ts[0], _Ts[1])
            assert len(_sel2) == 2, _sel2
            _plot_done()
            # ⌫ 自動找跳點：選的每一筆一起；◀ ▶ 一筆一筆看；「全部」回到原本選的
            app.tree.selection_set(_sel)
            _plot_done()
            _sf = app.open_spike_finder()
            try:
                root.update()
                assert len(_sf.tree.get_children()) == len(_sel), (len(_sf.tree.get_children()), len(_sel))
                assert _sf.step(1) is not None
                _plot_done()
                assert len(app.tree.selection()) == 1
                _sf.show_all()
                _plot_done()
                assert len(app.tree.selection()) == len(_sel)
            finally:
                _sf.close()
            _SPK.clear()
            _lap("v2.77.0：Python 程式碼、歷史圖、範本總表、標籤、📅、冷凍機、HTML")
            # 使用者 2026-12-18 比較市面上的量測軟體後要的八項（LabOne、Origin、Labber、arbok-inspector、pyplotter）
            import contextlib as _ctx76
            import io as _io76
            from . import api as _API76
            from .gui import codegen_ui as _CU76, history_ui as _HU76, summary_ui as _SU76
            app.tree.selection_set([str(r_) for r_ in runs["iv"][:3]])
            app.features.select("微分 dV/dI · dI/dV")
            _plot_done()
            # 📜 程式碼：貼進 Jupyter（這裡直接執行）畫出一樣多的線、一樣的範圍
            _code = _CU76.text(app)
            assert "api.plot(" in _code and app.current["1D"].name in _code, _code[:300]
            _env = {}
            with _ctx76.redirect_stdout(_io76.StringIO()):
                exec(_code.replace("\nfig  #", "\n_ = fig  #"), _env)
            _la = [ln for ax_ in _API76.main_axes(app.fig) for ln in ax_.get_lines() if ln.get_visible()]
            _lb = [ln for ax_ in _API76.main_axes(_env["fig"]) for ln in ax_.get_lines()]
            assert len(_lb) >= len([l_ for l_ in _la if not str(l_.get_label()).startswith("_")]) and _lb, (len(_la), len(_lb))
            _v0 = _API76.describe_view(app.fig)[0]
            _v1 = _API76.describe_view(_env["fig"])[0]
            assert np.allclose(_v0["xlim"], _v1["xlim"], rtol=1e-4) and _v0["xlabel"] == _v1["xlabel"], (_v0, _v1)
            _cw = app.copy_python()
            try:
                assert _cw == _code.replace(_code.splitlines()[0], _cw.splitlines()[0]) or "api.plot(" in _cw
            finally:
                app._code_win.destroy()
            # 🗂 歷史圖：每次畫好記一筆；同一張圖重畫不重複記；勾兩筆疊在一起
            _id0 = (_HU76.entries(app) or [{"id": 0}])[-1]["id"]
            assert len(_HU76.entries(app)) <= _HU76.MAX, "最多記 MAX 筆"
            app.set_params({"window": 21})
            _plot_done()
            assert _HU76.entries(app)[-1]["id"] == _id0 + 1 and _HU76.entries(app)[-1]["changed"].get("window") == 21, \
                (_id0, getattr(app, "_history_err", ""), _HU76.entries(app)[-1]["changed"])
            _plot_done()
            assert _HU76.entries(app)[-1]["id"] == _id0 + 1, "同一張圖重畫不要多記一筆"
            _hw = app.open_history()
            try:
                root.update()
                _es = _HU76.entries(app)
                for e_ in _es[-2:]:
                    _hw.toggle(str(e_["id"]))
                assert len(_hw.chosen()) == 2 and _hw.draw() >= 2 * len(runs["iv"][:3]) - 1, _hw.n_lines
                _hw.rename(str(_es[-1]["id"]), "平滑 21")
                assert _HU76.entries(app)[-1]["name"] == "平滑 21"
                _HU76.restore(app, _es[-2])
                _plot_done()
                assert int(app._params().get("window")) != 21, "↺ 回到那一步的參數"
            finally:
                _hw.close()
            # 📊 範本：存目前的設定 → 套到同一組的所有溫度 → 總表、CSV、報告
            app.features.select("曲線（IV / VI）")
            _plot_done()
            _sw = app.open_summary([runs["iv"][0]])
            try:
                root.update()
                _tpl = _sw._new_tpl("測試範本")
                assert _tpl and _tpl["analysis"] == "曲線（IV / VI）" and "測試範本" in _SU76.templates(app)
                _sw.scope_var.set("group")
                _rows = _sw.run_all_now()
                assert len(_rows) == len(app.same_group_runs(runs["iv"][0])) and not any(r_["error"] for r_ in _rows), _rows
                assert len(_sw.tree.get_children()) == len(_rows)
                assert _sw.stale() == [], "算完不用重算"
                # v2.85.0：▶ 開始在背景算（畫面不卡），再按一次 = ■ 停止（已經算好的留著）
                def _wait85():
                    for _ in range(600):
                        root.update()
                        app._poll_queue()
                        if not _sw.running:
                            return
                        time.sleep(0.01)
                assert _sw.start(thumb=False) and _sw.running and "停止" in _sw.go_btn.cget("text")
                _wait85()
                assert not _sw.running and len(_sw.rows) == len(_rows) and "▶" in _sw.go_btn.cget("text"), _sw.rows
                assert _sw.start(thumb=False)
                assert _sw.start() is False                  # 再按一次 = 停止
                _wait85()
                assert not _sw.running and "已停止" in _sw.prog.cget("text"), _sw.prog.cget("text")
                assert 1 <= len(_sw.rows) <= len(_rows)
                _sw.run_all_now()
                _d76 = TMP.mkdtemp(prefix="lta_tpl_")
                try:
                    _pc = _sw.save_csv(os.path.join(_d76, "t.csv"))
                    with open(_pc, encoding="utf-8-sig") as f_:
                        assert f_.readline().startswith("run,T (K)")
                    _pr = _sw.save_report(os.path.join(_d76, "t.html"))
                    with open(_pr, encoding="utf-8") as f_:
                        _ht = f_.read()
                    assert "<table>" in _ht and _ht.count("data:image/png;base64") >= len(_rows)
                    # 🌐 互動 HTML（存圖選 .html）
                    _ph = app._save_with(None, path=os.path.join(_d76, "fig.html"))
                    with open(_ph, encoding="utf-8") as f_:
                        assert "id='spec'" in f_.read()
                finally:
                    TMP.remove(_d76)
                assert _SU76.delete_template(app, "測試範本") and "測試範本" not in _SU76.templates(app)
            finally:
                _sw.close()
            # 🏷 標籤：加、搜尋框 #標籤、-#標籤、Ctrl+Z
            _ids76 = [int(i) for i in runs["iv"][:2]]
            app.filter_var.set("")
            app.add_tags(_ids76, add=["論文", "降溫 2"])
            assert app.run_tags[_ids76[0]] == ["論文", "降溫 2"] and "論文" in app.all_tags()
            assert app.parse_tags("論文, 降溫 2；#好") == ["論文", "降溫 2", "好"]
            assert app.tree.set(str(_ids76[0]), "name").startswith("🏷論文、降溫 2")
            app.filter_var.set("#論文")
            assert sorted(int(i) for i in app.tree.get_children()) == sorted(_ids76)
            app.filter_var.set("-#論文")
            assert not set(int(i) for i in app.tree.get_children()) & set(_ids76)
            app.filter_var.set("")
            app.undo(None)
            assert not app.run_tags.get(_ids76[0]), "Ctrl+Z 拿掉標籤"
            _tw = app.tag_dialog(_ids76)
            _tw.destroy()
            # 📅 只看某幾天
            _days = app.run_days()
            assert _days and sum(n_ for _d, n_ in _days) == len(app._bucket_runs())
            app.set_date_filter(("day", _days[0][0]))
            assert len(app.tree.get_children()) == _days[0][1]
            app.set_date_filter(None)
            assert len(app.tree.get_children()) == len(app._bucket_runs())
            _ord = app._preload_order()                       # 背景先讀清單上看得到的、新的在前
            assert sorted(_ord) == sorted(r_.run_id for r_ in app.all_runs) and _ord[0] == max(r_.run_id for r_ in app._visible_runs())
            app.BIG_DB = 1                                    # 大的資料庫 + 📅：只先讀看得到的那幾天
            try:
                app.set_date_filter(("days", 1))
                assert set(app._preload_order()) == {r_.run_id for r_ in app._visible_runs()}
            finally:
                del app.BIG_DB
                app.set_date_filter(None)
            # 🌡 冷凍機 log：做一個假的 BlueFors 資料夾（量 run 的那一天）
            _d77 = TMP.mkdtemp(prefix="lta_fridge_")
            _keep_fr = app.gui_settings.get("fridge_log")
            try:
                from datetime import datetime as _dt
                _ri = app.db.info(runs["iv"][0])
                _t0 = _dt.strptime(_ri.start, "%Y-%m-%d %H:%M:%S").timestamp()
                _fd = os.path.join(_d77, _dt.fromtimestamp(_t0).strftime("%y-%m-%d"))
                os.makedirs(_fd)
                with open(os.path.join(_fd, "CH6 T " + _dt.fromtimestamp(_t0).strftime("%y-%m-%d") + ".log"), "w",
                          encoding="utf-8") as f_:
                    for k_ in range(-600, 1200, 30):
                        tt_ = _dt.fromtimestamp(_t0 + k_)
                        f_.write(f"{tt_:%d-%m-%y},{tt_:%H:%M:%S},1.25E-02\n")
                _fw = app.open_fridge([runs["iv"][0]])
                try:
                    _fw.set_folder(_d77)
                    root.update()
                    assert _fw.refresh() > 0 and _fw.rows()[0][2] is not None, "冷凍機 log 讀不到"
                    assert abs(_fw.rows()[0][2]["mean"] - 0.0125) < 1e-9
                    _vals76 = _fw.tree.item(str(runs["iv"][0]), "values")
                    assert not isinstance(_vals76, (tuple, list)) or "12.5 mK" in _vals76[2], _vals76
                    assert "🌡 MXC 12.5 mK" in app._show_desc(str(runs["iv"][0]))
                finally:
                    _fw.close()
            finally:
                if _keep_fr is None:
                    app.gui_settings.pop("fridge_log", None)
                else:
                    app.gui_settings["fridge_log"] = _keep_fr
                TMP.remove(_d77)
            # FFT、直方圖（1D 功能）：畫得出來、結果卡有週期 / σ
            for _nm76, _card76 in (("FFT 頻譜（找週期、雜訊頻率）", "週期"), ("直方圖（數值分布、雜訊 σ、跳點）", "雜訊 σ")):
                app.tree.selection_set([str(runs["iv"][0])])
                app.features.select(_nm76)
                _plot_done()
                assert any(c_[0] == _card76 for c_ in (app.result.cards or [])), (_nm76, app.result.cards)
            app.features.select("曲線（IV / VI）")
            _plot_done()
            _lap("v2.78.0：簡單模式、歷史圖存檔＋筆記、範本程式碼、樣品標籤")
            # 🔰 簡單模式：圖上方只留常用的；圖的設定三顆在「畫面 ▾」；不顯示 ＋ 輔助；進階設定收起
            app.set_ui_mode("簡單")
            try:
                assert app.ui_simple() and app.icon_shown("pipe") and app.icon_shown("out"), "處理、輸出在簡單模式也要直接看得到"
                assert app.icon_shown("copy") or (app._icons_tight() and app.icon_where("copy") == "out")
                _labs78 = [l_ for l_, _f in app._more_items()]
                assert any(l_.startswith("🎨 樣式") for l_ in _labs78) and any(l_.startswith("⛶") for l_ in _labs78), _labs78
                assert not app._adv_open("任何功能"), "簡單模式進階設定收起來"
                app._toggle_adv("任何功能")
                assert app._adv_open("任何功能"), "簡單模式點一下這次打開"
                app._toggle_adv("任何功能")
            finally:
                app.set_ui_mode("完整")
            assert not app.ui_simple() and app.icon_shown("pipe")
            # 🗂 歷史圖：存進樣品資料夾、重開還在；📝 存成筆記（附圖）
            _HU78 = _HU76
            _hp = _HU78.save_now(app)
            assert _hp and os.path.exists(_hp), _hp
            _n78 = len(_HU78.entries(app))
            app._fig_history.pop(app.db.path, None)
            assert len(_HU78.entries(app)) == _n78, "存進樣品資料夾的歷史圖讀不回來"
            _note78 = _HU78.to_note(app, _HU78.entries(app)[-1])
            try:
                assert _note78["source"] == "🗂 歷史圖" and _note78.get("image") and \
                    os.path.exists(app._note_path(_note78["image"])), _note78
            finally:
                app.delete_note(_note78["id"])
            # 📊 範本的程式碼：一次跑完這幾筆、存總表
            _sw = app.open_summary([runs["iv"][0]])
            _d78 = TMP.mkdtemp(prefix="lta_tplcode_")
            try:
                _sw._new_tpl("程式碼測試")
                _sw.scope_var.set("group")
                _code78 = _sw.code_text()
                assert "api.run_template(" in _code78 and "guids=" in _code78
                _csv78 = os.path.join(_d78, "t.csv")
                _env78 = {}
                with _ctx76.redirect_stdout(_io76.StringIO()):
                    exec(_code78.split("# 結果對溫度")[0].replace(repr(_sw._base_name() + ".csv"), repr(_csv78)), _env78)
                assert len(_env78["rows"]) == len(app.same_group_runs(runs["iv"][0])) and os.path.exists(_csv78)
                _cw78 = _sw.show_code()
                assert "api.run_template(" in _cw78
                app._code_win.destroy()
            finally:
                _SU76.delete_template(app, "程式碼測試")
                _sw.close()
                TMP.remove(_d78)
            # 🏷 樣品的標籤（和 Magic Tool 共用）：YEEP_DATA 指到暫存，不碰使用者真的檔
            _d79 = TMP.mkdtemp(prefix="lta_stags_")
            _old_yd = os.environ.get("YEEP_DATA")
            os.environ["YEEP_DATA"] = _d79
            app.current_sample = lambda: "T999"
            try:
                assert app.sample_tags() == []
                assert app.set_sample_tags(["論文", "降溫 3"])
                from .core import sampletags as _STG
                assert _STG.get("t999") == ["論文", "降溫 3"] and app.sample_tags() == ["論文", "降溫 3"]
                app.filter_var.set("#降溫 3".split()[0])
                assert len(app.tree.get_children()) == len(app._bucket_runs()), "樣品有這個標籤 → 每一筆都算"
                app.filter_var.set("")
                assert "🏷 樣品 T999：論文、降溫 3" in app._show_desc(str(runs["iv"][0]))
                app.undo(None)
                assert app.sample_tags() == [], "Ctrl+Z 復原樣品標籤"
                _tw78 = app.tag_dialog([runs["iv"][0]])
                _tw78.destroy()
            finally:
                del app.current_sample
                if _old_yd is None:
                    os.environ.pop("YEEP_DATA", None)
                else:
                    os.environ["YEEP_DATA"] = _old_yd
                TMP.remove(_d79)
            _lap("v2.79.0：圖例隱藏（點跟著藏、存圖也藏）、⧉ 複製不蓋住圖例")
            # 圖例點一下隱藏：同色沒名字的點跟著藏；存圖時藏起來的那幾項不在圖例裡；再點一下顯示回來
            if not any(a_.get_legend() is not None for a_ in app._label_axes()):     # 只有一筆沒有圖例：自己加一條
                _a0 = app._label_axes()[0]
                _a0.plot(_a0.get_xlim(), _a0.get_ylim(), "-", color="#123456", label="測試線")
                _a0.legend()
            _ax79 = next(a_ for a_ in app._label_axes() if a_.get_legend() is not None)
            _idx79 = str(app._label_axes().index(_ax79))
            _ln79 = next(l_ for l_ in _ax79.lines if not l_.get_label().startswith("_") and l_.get_visible())
            _lab79 = _ln79.get_label()
            _dots79 = _ax79.plot(_ln79.get_xdata()[::3], _ln79.get_ydata()[::3], "o", ms=2, color=_ln79.get_color(),
                                 ls="none")[0]
            assert app._toggle_legend_item(_ax79, _idx79, _lab79) is True
            assert not _ln79.get_visible() and not _dots79.get_visible(), "同色的點要跟著藏"
            _seen79 = []
            _inner79 = app._export_figure_inner

            def _spy79(fig, path, *a_, **k_):
                _seen79.append([t_.get_text() for t_ in (_ax79.get_legend().get_texts() if _ax79.get_legend() else [])])
                return _inner79(fig, path, *a_, **k_)
            _d80 = TMP.mkdtemp(prefix="lta_hidesave_")
            app._export_figure_inner = _spy79
            try:
                assert app._save_with(None, path=os.path.join(_d80, "h.png"))
            finally:
                del app._export_figure_inner
                TMP.remove(_d80)
            assert _seen79 and _lab79 not in _seen79[0], ("存圖的圖例還有藏起來的", _seen79)
            assert any(getattr(t_, "lta_orig", t_.get_text()) == _lab79 for t_ in _ax79.get_legend().get_texts()), \
                "存完畫面上的圖例要換回來"
            assert app._toggle_legend_item(_ax79, _idx79, _lab79) is False and _ln79.get_visible() and _dots79.get_visible()
            _dots79.remove()
            # ⧉ 複製 / ⓘ：不蓋住右上角的圖例
            try:
                app.canvas.draw()
                _leg79 = _ax79.get_legend()
                _leg79.set_loc("upper right") if hasattr(_leg79, "set_loc") else None
                app.canvas.draw()
                _bb79 = _ax79.get_window_extent()
                _fh79 = app.fig.bbox.height
                _x79, _y79, _anc79 = app._axcopy_spot(_ax79, _bb79, _fh79, 1.0, 90, 18)
                _lb79 = _leg79.get_window_extent()
                _r79 = {"se": (_x79 - 90, _y79 - 18, _x79, _y79), "ne": (_x79 - 90, _y79, _x79, _y79 + 18),
                        "nw": (_x79, _y79, _x79 + 90, _y79 + 18), "sw": (_x79, _y79 - 18, _x79 + 90, _y79)}[_anc79]
                _L79 = (_lb79.x0, _fh79 - _lb79.y1, _lb79.x1, _fh79 - _lb79.y0)
                assert _r79[2] <= _L79[0] or _r79[0] >= _L79[2] or _r79[3] <= _L79[1] or _r79[1] >= _L79[3], \
                    ("⧉ 複製蓋住圖例", _anc79, _r79, _L79)
            except (TypeError, AttributeError) as _e79:        # 假的 Tk（雲端以外）量不到大小
                if "NoneType" not in str(_e79):
                    raise
            _lap("v2.80.0：只看改過的、● 改回一項、清單欄位、⇱ 放大、結果卡表格、★ 常用")
            _a80 = app.current[app.category]
            _q80 = next((q for q in _a80.global_params if q.kind in ("int", "float") and not q.per_item
                         and q.key in app._param_widgets), None)
            if _q80 is not None:
                _old80 = app.param_vars[_a80.store_key][_q80.key].get()
                app.set_params({_q80.key: str(float(_q80.default or 0) + 1.5)}, "測試")
                assert _q80.key in app.changed_keys(), "改過的要算到"
                _d80 = app.param_frame.__dict__.get("_lta_dots", {}).get(_q80.key)
                assert _d80 is not None, "改過的參數旁邊要有 ●"
                assert app.set_only_changed(True) is True
                _shown80 = [k for k, (l_, w_) in app._param_widgets.items()
                            if (w_ or l_) is not None and (w_ or l_).grid_info()]
                assert _shown80 == [_q80.key], ("只看改過的", _shown80)
                assert app.set_only_changed(False) is False
                assert app.reset_param(_q80.key) and _q80.key not in app.changed_keys()
                app.undo(None)
                assert _q80.key in app.changed_keys(), "Ctrl+Z 要能復原 ● 的改回"
                app.set_params({_q80.key: _old80}, "測試")
            # 清單欄位：量了多久、標籤一開始不顯示；打開以後有；排序記住
            assert "dur" not in (app.tree["displaycolumns"] or ())
            app.set_tree_col("dur", True)
            assert "dur" in app._tree_base_cols
            app._sort_by("dur")
            assert app.gui_settings.get("tree_sort", [None])[0] == "dur"
            app._sort_by("run")
            app.set_tree_col("dur", False)
            assert "dur" not in app._tree_base_cols
            assert app._dur_text(30) == "30 秒" and app._dur_text(600) == "10 分" and app._dur_text(7200) == "2.0 時"
            # v2.149.0：滑鼠停在下拉選單上滾滾輪（它沒有 yview）不能出錯，照舊捲外面那一塊（最後「沒有被忽略的錯誤」會抓）
            from .gui.widgets import ScrollFrame as _SF49
            _cb49 = next((w_ for _l, w_ in app._param_widgets.values() if w_ is not None and w_.winfo_class() == "TCombobox" and w_.winfo_ismapped()), None)
            if _cb49 is not None:
                root.update()
                _SF49._dispatch(type("E", (), dict(widget=_cb49, state=0, delta=-120, x_root=_cb49.winfo_rootx() + 5, y_root=_cb49.winfo_rooty() + 5))(), -120)
            # v2.149.0：點數一直顯示；「每步」；⊞ 欄位（以前只有標題右鍵）；自己勾的欄視窗窄也不收
            from types import SimpleNamespace as _NS49
            _r49 = _NS49(ranges={"I": (-1e-6, 1e-6)}, setpoints=["I"], n_points=201, units={"I": "A"})
            assert abs(app.run_step(_r49) - 1e-8) < 1e-15 and app._step_cell(_r49) == "10 nA", app._step_cell(_r49)
            _r49.ranges = {"I": (-1e-6, 1e-6, [0.0, 1e-6, -1e-6, 0.0])}                # 來回掃：算整條路
            _r49.n_points = 401
            assert abs(app.run_step(_r49) - 1e-8) < 1e-15
            assert app._step_cell(_NS49(ranges=None, setpoints=["I"], n_points=5, units={})) == "…"
            assert app._step_cell(_NS49(ranges={"I": (0, 1)}, setpoints=["I", "B"], n_points=50, units={})) == "" and app.run_step(_NS49(ranges={"I": (0, 0)}, setpoints=["I"], n_points=9)) is None
            assert "step" in app.tree["columns"] and app._cols_btn.winfo_ismapped() and "pts" in app._tree_base_cols
            # v2.150.0：2D 的「每步」（每一條的間隔；滑鼠提示兩個軸都寫）
            _r2 = _NS49(ranges={"B": (-1e-3, 1e-3, [-1e-3, 1e-3]), "I": (-1e-6, 1e-6, [-1e-6, 1e-6], 101)}, setpoints=["B", "I"], n_points=2121,
                        units={"B": "T", "I": "A"})
            assert app._step_cell(_r2) == "20 nA" and "20 nA" in app._step_tip(_r2) and "100 μT" in app._step_tip(_r2) and "×" in app._step_tip(_r2), \
                (app._step_cell(_r2), app._step_tip(_r2))
            _r2.ranges = {"B": (-1e-3, 1e-3, [-1e-3, 1e-3]), "I": (-1e-6, 1e-6, [-1e-6, 1e-6])}      # 以前記的範圍沒有「一條幾點」：先空著
            assert app._step_cell(_r2) == "" and app._step_tip(_r2) == ""
            _r2.ranges = None
            assert app._step_cell(_r2) == "…"
            _two50 = [r_ for r_ in app.db.runs() if len(r_.setpoints) == 2 and r_.ranges]
            assert not _two50 or any(app._step_cell(r_) for r_ in _two50), "資料庫裡的 2D：讀完資料以後「每步」有東西"
            # v2.150.0：正在量的那一筆點數前面 ●；還沒有資料點的 run 整列變淡
            _r50 = app._visible_runs()[0]
            assert app._pts_cell(_r50, _r50.run_id) == f"● {_r50.n_points}" and app._pts_cell(_r50) == _r50.n_points and app._pts_cell(_r50, -1) == _r50.n_points
            assert app.live_run_id() is None or isinstance(app.live_run_id(), int)
            assert "empty" not in app.tree.item(str(_r50.run_id), "tags")
            app.empty_runs().add(_r50.run_id)
            try:
                assert app.run_is_empty(_r50)
                app._update_range_cells()
                assert "empty" in app.tree.item(str(_r50.run_id), "tags"), "讀完才知道是空的：那一列補上變淡"
                app._fill_tree()
                assert "empty" in app.tree.item(str(_r50.run_id), "tags") and "還沒有資料點" in app._row_tip_text(str(_r50.run_id))[0]
                # v2.153.0：⊞ 選單可以把還沒有資料點的 run 藏起來（記住；取消就回來）
                assert any(x_.startswith("藏起還沒有資料點的 run（現在 ") for x_ in _menu_labels(app.tree_cols_menu_build()))
                _n53 = len(app.tree.get_children())
                app.set_hide_empty(True)
                assert not app.tree.exists(str(_r50.run_id)) and len(app.tree.get_children()) < _n53 and app.gui_settings["hide_empty"] is True
                app.set_hide_empty(False)
                assert app.tree.exists(str(_r50.run_id)) and len(app.tree.get_children()) == _n53
            finally:
                app.empty_runs().discard(_r50.run_id)
                app._fill_tree()
            assert "empty" not in app.tree.item(str(_r50.run_id), "tags")
            app._skipped_empty = [427, 430, 428, 429, 433]
            assert app.skipped_text() == "427–430、433"
            app._skipped_empty = []
            _labs49 = _menu_labels(app.tree_cols_menu_build())
            assert any(x_.startswith("點數") for x_ in _labs49) and any(x_.startswith("每步") for x_ in _labs49) and "欄寬回到自動" in _labs49, _labs49
            _w49t = app.tree.winfo_width
            try:
                app.tree.winfo_width = lambda: T_px49                    # 假裝清單很窄
                T_px49 = 420
                app.gui_settings.pop("tree_cols_on", None)
                app._tree_shown = None
                app._fit_tree_columns()
                assert "pts" in app._tree_shown and "time" not in app._tree_shown, ("窄：時間先收、點數留著", app._tree_shown)
                assert any("太窄" in x_ for x_ in _menu_labels(app.tree_cols_menu_build()))
                app.set_tree_col("time", True)                           # 自己勾了：窄也留著
                app._fit_tree_columns()
                assert "time" in app._tree_shown and "time" in app.gui_settings["tree_cols_on"], app._tree_shown
                app.set_tree_col("time", False)
                assert "time" not in app._tree_base_cols and "time" not in app.gui_settings["tree_cols_on"]
                app.gui_settings["tree_cols_off"] = [c_ for c_ in app.gui_settings["tree_cols_off"] if c_ != "time"]
                app.gui_settings.pop("tree_cols_on", None)
            finally:
                app.tree.winfo_width = _w49t
                app._apply_range_columns()
            # ⇱ 放大：清單 / 參數，再按一次還原
            assert app.mid_focus("list") == "list" and app.mid_focus("list") is None
            assert app.mid_focus("params") == "params" and app.mid_focus(None) is None
            # 結果卡 → 表格
            if app.result is not None and getattr(app.result, "cards", None):
                _t80 = app.copy_cards("excel")
                assert _t80.splitlines()[1].startswith("名稱\t數值"), _t80[:80]
                assert "\\begin{tabular}" in app.copy_cards("latex")
            # ★ 常用：用得最多的功能放最上面
            app._freq_test = True
            try:
                _nm80 = app._feature_items()[0].name
                for _i80 in range(app.FREQ_MIN):
                    app.use(f"feature:{_nm80}")
                assert _nm80 in app.feat_frequent()
            finally:
                app._freq_test = False
            # 欄寬自動：窄視窗 → 左欄縮成圖示、圖至少一半
            app._auto_width_test = True
            try:
                _r80 = app.auto_width(width=900)
                assert _r80 in ("", "rail", "mid", "rail+mid"), _r80
                if _r80.startswith("rail"):
                    app._set_left_rail(False)
                    app._auto_rail = False
            finally:
                app._auto_width_test = False
            _lap("v2.81.0：資料體檢 △")
            _r81 = app.db.runs()[0]
            app._health = {(app.db.path, int(_r81.run_id)): {"tau": None, "data": ["測試：跳點多"]}}
            assert "測試：跳點多" in app.run_health(_r81)
            _tip81 = app._row_tip_text(str(_r81.run_id))
            _tip81 = _tip81[0] if isinstance(_tip81, tuple) else _tip81
            assert "△ 測試：跳點多" in _tip81, _tip81
            app._fill_tree()
            if app.tree.exists(str(_r81.run_id)):
                assert str(app.tree.set(str(_r81.run_id), "mode")).endswith("△")
            app.gui_settings["health_marks"] = False
            assert app.run_health(_r81) == []
            app.gui_settings["health_marks"] = True
            app._health = {}
            app._fill_tree()
            _lap("v2.82.0：簡報籃、樣品總覽、今天")
            _d82 = TMP.mkdtemp("lta_basket_")
            os.environ["LTA_BASKET_DIR"] = _d82
            try:
                from .gui import basket_ui as _BK
                _BK.clear()
                assert app.add_to_basket("測試") is not None and len(_BK.load()) == 1
                _w82 = app.open_basket()
                assert len(_w82.tree.get_children()) == 1
                _p82 = _w82.export_dialog(os.path.join(_d82, "t.pptx"))
                assert _p82 and os.path.getsize(_p82) > 1000
                _w82.win.destroy()
                _BK.clear()
            finally:
                os.environ.pop("LTA_BASKET_DIR", None)
                TMP.remove(_d82)
            _sw82 = app.open_sample_overview()
            assert any(t == "這個資料庫的 run" for t, _l in _sw82.sections), [t for t, _l in _sw82.sections]
            _sw82.win.destroy()
            assert "分析" in app.today_text() or app.today_text() == "" or "量" in app.today_text()
            _lap("v2.83.0：一鍵樣式、色盲配色、設定列側欄、圖拖出、工具列字形、單色圖示")
            from .gui import style as ST, theme as T
            _ex83 = dict(app.gui_settings.get("export") or {})
            assert app.apply_style_preset("論文用（單欄 8.5 cm）")
            assert float(app.style_vars["xlabel"].get()) == 9 and app.plot_style.get("lw") == 1.0
            assert ST.export_cfg(app.gui_settings)["w_cm"] == 8.5
            assert app.apply_style_preset("螢幕用（預設）") and app.plot_style.get("lw") == 0
            app.gui_settings["export"] = _ex83
            assert app.set_color_cycle("色盲也分得出來（Okabe–Ito）") and T.PLOT_CYCLE[0] == "#0072B2"
            assert app.set_color_cycle("預設") and T.PLOT_CYCLE[0] == T.PLOT_CYCLE_DEFAULT[0]
            app._set_style_rows({"style"})
            app.set_rows_side(True)
            assert app._rows_box.winfo_manager() in ("place", "", None), app._rows_box.winfo_manager()
            app.set_rows_side(False)
            assert app._rows_box.winfo_manager() in ("pack", "", None)
            app._set_style_rows(set())
            app.gui_settings.pop("rows_side", None)
            _u83 = app.undock_figure(True)
            if _u83 is True:
                assert app._panes_lmr[2] not in [app.root.nametowidget(str(x)) for x in app._main_paned.panes()]
                assert app.undock_figure(False) is False
                root.update()
                assert len(app._main_paned.panes()) == 3
            _tb83 = getattr(app.toolbar, "_buttons", None)
            if isinstance(_tb83, dict) and "Home" in _tb83:
                assert getattr(_tb83["Home"], "_lta_glyph", "") == "⌂"
            from .gui import monoicons as _MI83
            _was83 = _MI83.ON["on"]
            try:
                _MI83.install(True)
                _l83 = tk.Label(root, text="🎨 樣式")
                assert _l83.cget("text") in ("◐ 樣式", None), _l83.cget("text")
                _l83.configure(text="🔍 找")
                assert _l83.cget("text") in ("⌕ 找", None)
                _l83.destroy()
            finally:
                _MI83.install(_was83)
            _lap("v2.84.0：論文圖板、成果庫、效能報告、設定包、日期資料夾")
            from .gui import library_ui as _LB84, style as _ST84
            assert app._fig_dir().endswith(time.strftime("%Y-%m-%d")), app._fig_dir()
            app.gui_settings["fig_by_date"] = False
            assert app._fig_dir() == app._out_dir()
            app.gui_settings.pop("fig_by_date", None)
            _pd84 = _LB84.paper_dir(app)
            _p84 = app.add_to_paper("Fig9z")
            try:
                assert _p84 and os.path.isfile(_p84) and os.path.isfile(_p84[:-4] + ".pdf"), _p84
                _b84 = [e for e in _LB84.board(_pd84) if e["name"] == "Fig9z"]
                assert _b84 and _b84[0]["runs"], _b84
                _lw84 = app.open_library("paper")
                assert any(e["name"] == "Fig9z" for e in _lw84.board) and _lw84.items
                _lw84.q.set("Fig9z")
                assert all("fig9z" in e["rel"].lower() for e in _lw84._shown)
                _m84 = os.path.getmtime(_p84)
                time.sleep(0.05)
                _ok84, _fail84 = _LB84.reexport(app, _b84)
                for _ in range(400):
                    root.update()
                    app._poll_queue()
                    wait()
                    if _ok84 or _fail84:
                        break
                assert _ok84 == ["Fig9z"] and not _fail84, (_ok84, _fail84)
                assert os.path.getmtime(_p84) >= _m84
                _lw84.win.destroy()
            finally:
                import shutil as _sh84
                _sh84.rmtree(_pd84, ignore_errors=True)
            _pw84 = app.open_perf_report()
            assert "效能報告" in _pw84._text
            _pw84._copy()
            _pw84.destroy()
            app.startup_done(1.23, steps={"numpy": 0.2, "matplotlib": 0.3, "載入畫面最少停留": 0.1})
            assert app.gui_settings["startup_hist"][-1] == 1.23
            assert {"視窗：上方列", "視窗：左欄", "視窗：中欄", "視窗：右欄（圖）"} <= set(app._build_times), app._build_times
            _ss = [e for e in app.perf.load() if e.get("kind") == "startup_steps"]
            assert _ss and _ss[-1].get("matplotlib") == 0.3, "開啟軟體各步驟要記進效能紀錄"
            _sd84 = TMP.mkdtemp("lta_pack_")
            _sp84 = _ST84.settings_path
            try:
                _ST84.settings_path = lambda: os.path.join(_sd84, "gui_settings.json")
                _pin84 = app.gui_settings.get("search_pinned")
                app.gui_settings["search_pinned"] = ["T_1.6K"]
                _zp84 = app.export_settings_pack(os.path.join(_sd84, "p.zip"))
                app.gui_settings["search_pinned"] = ["改掉"]
                assert app.import_settings_pack(_zp84) and app.gui_settings["search_pinned"] == ["T_1.6K"]
                assert any(f.startswith("gui_settings_匯入前_") for f in os.listdir(_sd84))
                if _pin84 is None:
                    app.gui_settings.pop("search_pinned", None)
                else:
                    app.gui_settings["search_pinned"] = _pin84
            finally:
                _ST84.settings_path = _sp84
                TMP.remove(_sd84)
            _lap("v2.85.0：一行標題 / 說明、holder 一行、可搜尋資料庫選單、固定存圖規則、三種底色")
            assert T.CHIP == T.BG == T.SUBTLE == T.TEXT_BG, "底色只用三種"
            assert app.title_text() and app.plot_title.cget("wraplength") in (0, "0")
            assert app.help_lab.cget("wraplength") in (0, "0") and not app.help_lab._lta_open
            app.help_lab._lta_toggle()
            root.update()
            assert app.help_lab._lta_open and app.help_lab.cget("text") == app.help_lab._lta_full
            app.help_lab._lta_toggle()
            assert "holder" in app._holder_q.cget("text") and len(app._holder_btns) == 3
            # 一鍵 + 輔助 同一列
            assert hasattr(app, "_aux_merged")
            # 可搜尋的資料庫選單：目前的資料庫在清單上、打字篩選、⭐ 常用
            from .gui import dbpicker as _DP85
            _pk85 = app.open_db_picker() and app._db_picker
            assert _pk85 and any(e[1] == app.db.path for e in _pk85.items), _pk85.items if _pk85 else None
            _k85 = next(k for k, e in enumerate(_pk85.items) if e[1] == app.db.path)
            _fv85 = list(app.gui_settings.get("db_favs") or [])
            assert _pk85.toggle(_k85) and next(e for e in _pk85.items if e[1] == app.db.path)[3]
            assert os.path.dirname(app.db.path) in [_pk85.tree.set(i_, "folder") for i_ in _pk85.tree.get_children()], "要看得到在哪個資料夾"
            _pk85.set_mode("nb")                                 # v2.135.0：第二頁 = 量過的 notebook（空的也要說怎麼加）
            assert _pk85.open_btn.cget("text") == "打開 notebook"
            assert _pk85.tree.get_children() or ("notebook" in _pk85.tree._lta_empty.cget("text") and _pk85.tree._lta_empty.winfo_manager() == "place"), "空的要說怎麼加"
            _pk85.set_mode("db")
            _pk85.q.set("沒有這種名字zzz")
            assert _pk85.items == []
            _pk85.q.set("")
            _pk85.close()
            app.gui_settings["db_favs"] = _fv85
            # 固定存圖規則：不問位置，直接存到今天的資料夾，PDF、CSV、結果檔一起
            _rule0 = app.gui_settings.get("save_rule")
            app.set_save_rule(".png", pdf=True, csv=True)
            _made85 = []
            try:
                _p85 = app._save_with(None)
                _d85 = os.path.dirname(_p85)
                _made85 = [os.path.join(_d85, f) for f in os.listdir(_d85)]
                assert _d85 == app._fig_dir() and os.path.isfile(_p85), _p85
                assert os.path.isfile(os.path.splitext(_p85)[0] + ".pdf")
                assert any(f.endswith(".mtres.json") for f in os.listdir(_d85)), os.listdir(_d85)
                if getattr(app.result, "export", None):
                    assert any(f.endswith(".csv") for f in os.listdir(_d85))
                assert app._save_with(None) != _p85, "同名要加編號，不蓋掉"
                _made85 = [os.path.join(_d85, f) for f in os.listdir(_d85)]
                # 存完的「也存結果檔？」小視窗勾「以後都這樣」
                app.set_save_rule(on=False)
                _w85 = app.offer_result_file({"figure": _p85}, mode="ask")
                _w85._rule_var.set(True)
                _w85._choose("same")
                assert app.save_rule() and app.save_rule()["fmt"] == ".png"
                _made85 = [os.path.join(_d85, f) for f in os.listdir(_d85)]
            finally:
                for _f85 in _made85:
                    try:
                        os.remove(_f85)
                    except OSError:
                        pass
                if _rule0 is None:
                    app.gui_settings.pop("save_rule", None)
                else:
                    app.gui_settings["save_rule"] = _rule0
            _lap("⚡ 閘極換算")
            # ⚡ 閘極換算：對話框填介電層 → 存在這個資料庫、換算用新的值
            from .core import gatecal as _GC
            dlg = app.edit_gate_cal()
            assert "appl_TG" in dlg._rows, list(dlg._rows)
            r = dlg._rows["appl_TG"]
            r["mat"].set("hBN")
            r["d"].set("57.8")
            r["V0"].set("-2.0159")
            dlg._ok()
            assert app._gatecal["appl_TG"]["d_nm"] == 57.8 and app._gatecal["appl_TG"]["eps_r"] == 3.5, app._gatecal
            assert not _GC.get("appl_TG")["default"] and abs(_GC.get("appl_TG")["V0"] + 2.0159) < 1e-9
            app._save_per_run()
            app._load_per_run()
            assert app._gatecal.get("appl_TG", {}).get("d_nm") == 57.8, "閘極換算沒有存在資料庫"
            _lap("✎ 軸名稱（種類、預設名稱、顯示單位）")
            # v2.96.0（使用者 2026-12-21）：先選是哪一種數據 → 名稱、單位有預設選項；名稱裡打的單位自動拿掉
            _keep_sym, _keep_u, _keep_k = dict(app._symbols), dict(app._param_units), dict(app._param_kinds)
            app._symbols["appl_current"] = "I (nA)"                             # 以前存了帶單位的名稱
            app._apply_gate_roles()
            gw = app.edit_gate_roles()
            assert gw._syms["appl_current"].get() == "I", "打開就先拿掉名稱裡的單位"
            assert gw._kinds["appl_current"].get() == "電流" and gw._kinds["appl_TG"].get().startswith("頂電極"), \
                (gw._kinds["appl_current"].get(), gw._kinds["appl_TG"].get())
            assert "I_ds" in gw._name_boxes["appl_current"]["values"] and "nA" in gw._unit_boxes["appl_current"]["values"]
            assert "mV" not in gw._unit_boxes["appl_current"]["values"], "電流軸不能選電壓的單位"
            gw._syms["appl_current"].set("I_bias [uA]")
            gw._units["appl_current"].set("nA")
            gw._units["appl_TG"].set("nA")                                      # 對不上：不存、提醒
            gw._kinds["appl_TG"].set(M.AXIS_KINDS["bg"]["label"])
            gw._fill("appl_TG")
            gw._ok()
            assert app._symbols["appl_current"] == "I_bias" and app._param_units["appl_current"] == "nA", app._param_units
            assert "appl_TG" not in app._param_units and app._axes.get("appl_TG") == "bottom", (app._param_units, app._axes)
            assert M.kind_of("appl_TG", "V") == "bg" and M.gate_role("appl_TG") == "bottom"
            assert "不用打" in gw._last_msg and "對不上" in gw._last_msg, gw._last_msg
            import numpy as _np2
            _ax_ = M.Axis("appl_current", "A", _np2.array([-1e-6, 1e-6]))
            _vals, _lab = _ax_.scaled()
            assert _lab == "I$_\\mathrm{bias}$ (nA)" and abs(_vals.max() - 1000) < 1e-6, (_lab, _vals.max())
            app._save_per_run()
            app._load_per_run()
            assert app._param_units.get("appl_current") == "nA" and app._axes.get("appl_TG") == "bottom", "沒有存在資料庫"
            app._symbols["appl_current"] = ""
            gw = app.edit_gate_roles()                                          # 不是閘極的參數選別的種類：存「種類」
            gw._kinds["meas_voltage_K2"].set(M.AXIS_KINDS["other"]["label"])
            gw._fill("meas_voltage_K2")
            assert gw._unit_boxes["meas_voltage_K2"]["values"] == ("自動",) or list(gw._unit_boxes["meas_voltage_K2"]["values"]) == ["自動"]
            gw._ok()
            assert app._param_kinds.get("meas_voltage_K2") == "other" and M.kind_of("meas_voltage_K2", "V") == "other"
            app._symbols, app._param_units, app._param_kinds = _keep_sym, _keep_u, _keep_k
            app._axes.pop("appl_TG", None)
            app._apply_gate_roles()
            app._save_per_run()
            _lap("換過外觀的元件都真的操作一次")
            _bad144 = operate_widgets(root)
            assert not _bad144, "這些元件按了沒有反應：" + "；".join(_bad144)
            _lap("捲軸拖得動、疊圖的標題")
            from .gui.widgets import Flow as _Fl43
            _f43 = _Fl43(root, bg="white")
            _f43.place(x=0, y=0, width=300)
            _ga43, _gb43 = _f43.group(), _f43.group()
            _la43, _lb43 = tk.Label(_ga43, text="a" * 30), tk.Label(_gb43, text="b" * 30)
            _la43.pack()
            _lb43.pack()
            for _ in range(3):
                root.update()
            _h2_43 = int(_f43.cget("height"))
            _la43.pack_forget()
            _f43.reflow()
            root.update()
            assert int(_f43.cget("height")) < 0.7 * _h2_43, "整組收起來的按鈕不能還佔一列"
            _la43.pack()
            root.update()
            _f43.reflow()
            root.update()
            assert int(_f43.cget("height")) == _h2_43 and _ga43.winfo_ismapped(), "放回來要看得到"
            _f43.destroy()
            # v2.143.0（使用者 2026-12-24「可以滾動的功能消失了 檔案數量很多時沒辦法快速找到」）：v2.141.0 的滑塊永遠畫滿整條、拖不動
            from tkinter import ttk
            _w43 = tk.Toplevel(root)
            _w43.geometry("320x300+60+60")
            _tv43 = ttk.Treeview(_w43, columns=("a",), show="headings")
            _sb43 = ttk.Scrollbar(_w43, orient="vertical", command=_tv43.yview)
            _tv43.configure(yscrollcommand=_sb43.set)
            _sb43.pack(side="right", fill="y")
            _tv43.pack(side="left", fill="both", expand=True)
            for k_ in range(394):
                _tv43.insert("", "end", iid=str(k_), values=(f"run {k_}",))
            for _ in range(3):
                root.update()
            _h43 = _sb43.winfo_height()
            _el43 = [str(_sb43.identify(_sb43.winfo_width() // 2, y_)).split(".")[-1] for y_ in range(2, _h43 - 2, 2)]
            assert "thumb" in _el43 and "trough" in _el43 and _el43.count("thumb") < 0.5 * len(_el43), ("滑塊要照比例、看得到位置", _h43, _el43[:8], _el43.count("thumb"))
            assert _el43.count("thumb") * 2 >= 16, "幾百筆時滑塊也要抓得到"
            _top43 = float(_tv43.yview()[0])
            _y43 = 2 + 2 * (_el43.index("thumb") + _el43.count("thumb") // 2)
            _sb43.event_generate("<ButtonPress-1>", x=_sb43.winfo_width() // 2, y=_y43)
            _sb43.event_generate("<B1-Motion>", x=_sb43.winfo_width() // 2, y=_y43 + int(_h43 * 0.5))
            _sb43.event_generate("<ButtonRelease-1>", x=_sb43.winfo_width() // 2, y=_y43 + int(_h43 * 0.5))
            root.update()
            assert 0.3 < float(_tv43.yview()[0]) - _top43 < 0.75, ("拖滑塊半條 → 清單要捲到一半左右", _top43, _tv43.yview())
            _w43.destroy()
            _bars43 = []
            _todo43 = [root]
            while _todo43:                                     # 整個視窗的捲軸：放不下的都要有滑塊和軌道
                x_ = _todo43.pop()
                _todo43 += x_.winfo_children()
                if x_.winfo_class() == "TScrollbar" and x_.winfo_viewable():
                    lo_, hi_ = x_.get()
                    ver_ = str(x_.cget("orient")) == "vertical"
                    len_ = x_.winfo_height() if ver_ else x_.winfo_width()
                    if hi_ - lo_ < 0.9 and len_ > 120:
                        names_ = {str(x_.identify(*((x_.winfo_width() // 2, p_) if ver_ else (p_, x_.winfo_height() // 2)))).split(".")[-1]
                                  for p_ in range(1, len_ - 1, 3)}
                        _bars43.append((str(x_), names_))
            assert all({"thumb", "trough"} <= n_ for _p, n_ in _bars43), _bars43
            # 滑鼠下面換了一筆 → 小圖收起來（以前捲走了還留著別筆的）
            _rt43 = app._row_tip
            _still43, _rt43._still = _rt43._still, lambda row: True
            _rt43.row = str(runs["iv"][0])
            _rt43._show(_rt43.row, 100, 100)
            _w1_43 = _rt43.win
            _rt43._show(_rt43.row, 100, 100)
            assert _w1_43 is not None and not _w1_43.winfo_exists() and _rt43.win.winfo_exists(), "再顯示一次時，上一個要關掉"
            _rt43._still = lambda row: False
            t_end = time.time() + 2
            while _rt43.win is not None and time.time() < t_end:
                root.update()
                time.sleep(0.02)
            assert _rt43.win is None, "滑鼠下面已經不是那一筆，小圖要收起來"
            del _rt43._still
            # 使用者 2026-12-24「疊圖設定那邊 設定標題的功能要保留」：圖例、顏色、排序那一列直接有標題
            app.kind_bar.select("1D")
            wait()
            app.features.select("曲線（IV / VI）")
            app.tree.selection_set([str(r_) for r_ in runs["iv"][:3]])
            _scope43 = app.label_scope()
            app._set_label_scope("plot")
            _plot_done()
            assert app.title_entry.winfo_ismapped() and app.title_entry.winfo_width() > 60, "標題那一格要看得到"
            assert len(app.last_items) == 3
            app.title_var.set("三筆疊圖 $T$ 比較")
            app.set_fig_title(app.title_var.get())                   # Enter、離開那一格做的就是這個
            _plot_done()
            assert app.fig._suptitle is not None and "三筆疊圖" in app.fig._suptitle.get_text(), "疊圖的標題沒有畫出來"
            _plot_done()
            assert "三筆疊圖" in app.fig._suptitle.get_text() and app.title_var.get().startswith("三筆疊圖"), "重畫之後標題要留著"
            app.tree.selection_set([str(runs["iv"][0])])
            _plot_done()
            assert "三筆疊圖" not in app.title_var.get(), "只有那張疊圖用這個標題"
            app.tree.selection_set([str(r_) for r_ in runs["iv"][:3]])
            _plot_done()
            assert "三筆疊圖" in app.title_var.get() and "三筆疊圖" in app.fig._suptitle.get_text(), "選回同樣幾筆，標題要回來"
            app.set_fig_title("")
            _plot_done()
            assert app.title_var.get() == app.auto_title() and not (app._plot_labels(app.current["1D"]).get("suptitle")), "清空 = 回到自動"
            app._set_label_scope("analysis")
            app.set_fig_title("這個分析都用")
            app.tree.selection_set([str(runs["iv"][0])])
            _plot_done()
            assert app.title_var.get() == "這個分析都用"
            app.set_fig_title("")
            app._set_label_scope(_scope43)
            _plot_done()
            assert app.title_var.get() == app.auto_title()
            _lap("峰的半高寬對溫度")
            from .analysis1d import peak_width as _PW44
            app.kind_bar.select("1D")
            wait()
            app.tree.selection_set([str(r_) for r_ in runs["iv"]])
            app.features.select(_PW44.NAME)
            _plot_done()
            assert "找不到明顯的峰" in app.result.text and not app.result.cards, "範例的 IV 是台階、沒有峰：不能把雜訊當成峰"
            _legs44 = _PW44._legs

            def _fake44(curves, p):                                # 換成有峰的微分曲線（位置隨溫度往內移、變寬），試圖上的操作
                out, pd = _legs44(curves, p)
                top_ = max(float(np.max(np.abs(x_))) for x_, _d in out)
                return [(x_, 5 + 100 * np.exp(-4 * np.log(2) * ((np.abs(x_) - top_ * (0.6 - 0.04 * i_)) / (top_ * (0.05 + 0.01 * i_))) ** 2))
                        for i_, (x_, _d) in enumerate(out)], pd
            _PW44._legs = _fake44
            _plot_done()
            assert app.current["1D"].name == _PW44.NAME and "半高寬" in app.result.text, app.result.text[:200]

            def _thin44(curves, p):                                # 只有一格寬的峰 → 要寫「怎麼重掃」、可以複製（v2.145.0）
                out, pd = _legs44(curves, p)
                res_ = []
                for x_, _d in out:
                    d_ = np.full(len(x_), 5.0)
                    for t_ in (0.5, -0.5):
                        d_[int(np.argmin(np.abs(x_ - t_ * float(np.max(np.abs(x_))))))] = 100.0
                    res_.append((x_, d_))
                return res_, pd
            _PW44._legs = _thin44
            _plot_done()
            assert "建議重掃" in app.result.text and "全部溫度用同一段" in app.result.text and "peak_rescan" in app.result.export, app.result.text
            assert any(c_[0] == "重掃的間隔" for c_ in app.result.cards), app.result.cards
            assert len(app.result.export["peak_rescan"][1]) == app.result.text.count("≤ ") - app.result.text.count("還是「≤ "), app.result.text
            next(f_ for t_, f_ in app.result.actions if "重掃清單" in t_)(app)
            assert "建議重掃" in root.clipboard_get() and "間隔" in root.clipboard_get()
            _PW44._legs = _fake44
            _plot_done()
            assert "建議重掃" not in app.result.text and not any("重掃" in t_ for t_, _f in app.result.actions or [])
            _ax44 = app.fig.axes[-1]
            assert {t_.get_text().replace(" ", "")[-2:] for t_ in _ax44.get_legend().get_texts()} == {">0", "<0"}, "兩邊各一條線"
            app.set_params({"join": _PW44.JOIN[1]})
            _plot_done()
            assert len([x_ for x_ in app.fig.axes if "FWHM" in x_.get_ylabel()]) == 2, "分開兩張"
            app.set_params({"join": _PW44.JOIN[0]})
            _plot_done()
            _pk44 = [q_ for q_ in app._draggables if app._drag_spec(q_).key == "pk_at"]
            assert len(_pk44) >= 2 and "peak_fwhm" in app.result.export, app.result.text
            _sp44 = app._drag_spec(_pk44[0])
            _n44 = len(_pk44)
            app._drag_write(_sp44, _sp44.menu[0][1](app._current_item_text(_sp44.key, _sp44.run_id)))      # 右鍵：這一筆不要
            _plot_done()
            assert "你選了不要" in app.result.text and len([q_ for q_ in app._draggables if app._drag_spec(q_).key == "pk_at"]) == _n44 - 1
            app.undo()
            _plot_done()
            assert "你選了不要" not in app.result.text and app.current["1D"].name == _PW44.NAME
            _hf44 = next(q_ for q_ in app._draggables if app._drag_spec(q_).key == "pk_half")
            app.apply_drag(app._drag_spec(_hf44), float(_hf44.get_xdata()[0]) - 0.01 * abs(float(_hf44.get_xdata()[0])))
            _plot_done()
            assert "＊" in app.result.text and "~" in str(app._current_item_text("pk_half", app._drag_spec(_hf44).run_id)), "拖半高點 → 手動"
            app.undo()
            for v_ in _PW44.VIEWS:
                app.set_params({"view": v_, "extra": True, "side": _PW44.SIDES[2], "axes": _PW44.AXES[1]})
                _plot_done()
                assert app.fig.axes and app.result.text, v_
            app.set_params({"view": _PW44.VIEWS[0], "extra": False, "axes": _PW44.AXES[0]})
            _plot_done()
            # v2.149.0：框要比的峰。每條多兩個矮的峰（在大峰外面，高度只有大峰的 1/40）：自動挑的是最靠近 0 的大峰，框起來才量得到這兩個
            # （「旁邊雜訊大、矮的峰自動找不到」那種情況在 check_peak_width 用有雜訊的曲線對過真值）
            def _two49(curves, p):
                out, pd = _fake44(curves, p)
                res_ = []
                for i_, (x_, d_) in enumerate(out):
                    top_ = float(np.max(np.abs(x_)))
                    res_.append((x_, d_ + 2.5 * np.exp(-4 * np.log(2) * ((x_ - 0.85 * top_) / (top_ * (0.02 + 0.002 * i_))) ** 2)
                                 + 2.0 * np.exp(-4 * np.log(2) * ((x_ + 0.86 * top_) / (top_ * 0.02)) ** 2)))
                return res_, pd
            _PW44._legs = _two49
            _plot_done()
            _sp49 = app.result.span
            assert _sp49 and callable(_sp49.get("add")) and callable(_sp49.get("remove")) and any("框要比的峰" in t_ for t_, _f in app.result.actions)
            assert not any("清掉框的峰" in t_ for t_, _f in app.result.actions) and "要比的峰（框的範圍）" not in app.result.text
            _top49 = max(float(np.max(np.abs(l_.get_xdata()))) for l_ in app.result.span["ax"].get_lines() if len(l_.get_xdata()) > 50)
            _big49 = [float(r_[3]) for r_ in app.result.export["peak_fwhm"][1] if r_[3] != "" and r_[2] == "+"]
            assert _big49, "沒有框：自動挑的是最靠近 0 的大峰"
            _tool49 = next(t_ for t_ in app._tools if type(t_).__name__ == "SpanTool")
            _ax49 = _sp49["ax"]

            def _E49(xd_, b_=1, key_=None):
                px_ = _ax49.transData.transform((xd_, 0.0))
                return type("E", (), dict(x=float(px_[0]), y=float(px_[1]), xdata=float(xd_), ydata=0.0, inaxes=_ax49, button=b_, key=key_, modifiers=()))()
            _a49, _b49 = 0.78 * _top49, 0.92 * _top49
            _tool49.on_press(_E49(_a49))                                # 沒按 Shift、也沒按「＋ 框要比的峰」：拖了不算
            _tool49.on_release(_E49(_b49))
            assert _tool49.press is None and not str(app.current_param("peaks") or "")
            next(f_ for t_, f_ in app.result.actions if "框要比的峰" in t_)(app)      # 按了按鈕：接下來拖一次就是框
            assert getattr(app, "_span_arm", None)
            _tool49.on_press(_E49(_a49))
            _tool49.on_move(_E49(0.5 * (_a49 + _b49)))
            _tool49.on_release(_E49(_b49))
            _plot_done()
            assert str(app.current_param("peaks")).startswith("A: ") and not getattr(app, "_span_arm", None), app.current_param("peaks")
            _txt49 = app.result.text
            assert "要比的峰（框的範圍）：A = " in _txt49 and "A′" in _txt49 and "A＋" in _txt49 and "A−" in _txt49, _txt49[:400]
            _rows49 = [r_ for r_ in app.result.export["peak_fwhm"][1] if r_[3] != ""]
            assert _rows49 and all(r_[-1] == "A" for r_ in app.result.export["peak_fwhm"][1]), "匯出的最後一欄是框的名字"
            _pos49 = [float(r_[3]) for r_ in _rows49 if r_[2] == "+"]
            assert _pos49 and min(_pos49) > 1.2 * max(_big49), ("框了以後量的是框裡那個矮的峰", _pos49[:3], _big49[:3], app.current_param("peaks"), _top49)
            assert any(r_[2] == "-" and r_[3] != "" for r_ in app.result.export["peak_fwhm"][1]), "對面對稱的位置也量到"
            assert any("清掉框的峰" in t_ for t_, _f in app.result.actions) and any(c_[0].startswith("A · ") for c_ in app.result.cards), app.result.cards
            _leg49 = [t_.get_text() for t_ in app.fig.axes[-1].get_legend().get_texts()]
            assert len(_leg49) == 2 and all(t_.startswith("A · ") for t_ in _leg49), _leg49
            root.update()
            _w49 = app._param_widgets
            assert _w49["mirror"][1].winfo_manager() and not _w49["side"][1].winfo_manager(), "框了：「對面也量」出現，「量哪一邊」收起來"
            app.set_params({"mirror": False})
            _plot_done()
            assert "A′" not in app.result.text and not any(r_[2] == "-" for r_ in app.result.export["peak_fwhm"][1])
            app.set_params({"mirror": True})
            _plot_done()
            # v2.150.0：框的兩邊可以拖（A、A′ 各兩條）；拖完只改那個框；右鍵拿掉；Shift + 拖曳不會抓到邊
            _ed50 = {app._drag_spec(q_).gid[1:]: q_ for q_ in app._draggables
                     if isinstance(app._drag_spec(q_).gid, tuple) and app._drag_spec(q_).gid[0] == "frame"}
            assert sorted(_ed50) == [("A", False, "hi"), ("A", False, "lo"), ("A", True, "hi"), ("A", True, "lo")], sorted(_ed50)
            _pk50 = str(app.current_param("peaks"))
            _hi50 = float(_ed50[("A", False, "hi")].get_xdata()[0])
            assert app.apply_drag(app._drag_spec(_ed50[("A", False, "hi")]), _hi50 * 1.05)
            _plot_done()
            _new50 = str(app.current_param("peaks"))
            assert _new50 != _pk50 and _new50.startswith("A: ") and _new50.split("~")[0] == _pk50.split("~")[0], (_pk50, _new50)
            _ed50b = {app._drag_spec(q_).gid[1:]: q_ for q_ in app._draggables
                      if isinstance(app._drag_spec(q_).gid, tuple) and app._drag_spec(q_).gid[0] == "frame"}
            assert abs(float(_ed50b[("A", False, "hi")].get_xdata()[0]) - _hi50 * 1.05) < 1e-3 * abs(_hi50) \
                and abs(float(_ed50b[("A", True, "lo")].get_xdata()[0]) + _hi50 * 1.05) < 1e-3 * abs(_hi50), "對面那一個跟著改"
            app.undo()
            _plot_done()
            assert str(app.current_param("peaks")) == _pk50
            _ed50 = {app._drag_spec(q_).gid[1:]: q_ for q_ in app._draggables
                     if isinstance(app._drag_spec(q_).gid, tuple) and app._drag_spec(q_).gid[0] == "frame"}
            _sm50 = app._drag_spec(_ed50[("A", True, "lo")])                # 拖對面那個的外側：改的是原本那個框的外側
            assert app.apply_drag(_sm50, float(_ed50[("A", True, "lo")].get_xdata()[0]) * 1.05)
            _plot_done()
            assert str(app.current_param("peaks")).split("~")[0] == _pk50.split("~")[0] and str(app.current_param("peaks")) != _pk50
            app.undo()
            _plot_done()
            _ed50 = {app._drag_spec(q_).gid[1:]: q_ for q_ in app._draggables
                     if isinstance(app._drag_spec(q_).gid, tuple) and app._drag_spec(q_).gid[0] == "frame"}
            _sp50 = app._drag_spec(_ed50[("A", False, "lo")])
            assert _sp50.menu and "拿掉框 A" in _sp50.menu[0][0]
            app._drag_write(_sp50, _sp50.menu[0][1](""))
            _plot_done()
            assert not str(app.current_param("peaks") or "")
            app.undo()
            _plot_done()
            assert str(app.current_param("peaks")) == _pk50
            _ed50 = {app._drag_spec(q_).gid[1:]: q_ for q_ in app._draggables
                     if isinstance(app._drag_spec(q_).gid, tuple) and app._drag_spec(q_).gid[0] == "frame"}
            _ax50 = app.result.span["ax"]
            _xe50 = float(_ed50[("A", False, "lo")].get_xdata()[0])
            _px50 = _ax50.transData.transform((_xe50, 0.0))
            _ev50 = type("E", (), dict(x=float(_px50[0]), y=float(_ax50.bbox.y0 + 0.5 * _ax50.bbox.height), xdata=_xe50, ydata=0.0, inaxes=_ax50,
                                       button=1, key="shift", modifiers=("shift",), dblclick=False))()
            assert app._near_draggable(_ev50) is _ed50[("A", False, "lo")], "滑鼠在框的邊上"
            app._drag_press(_ev50)
            assert app._drag is None, "Shift + 拖曳是在框新的範圍：不能順便抓到框的邊"
            _sp49 = app.result.span                                     # 再框大的那個峰：兩個一起比（各自一個顏色）
            _vals49, _msg49 = _sp49["add"](0.05 * _top49, 0.7 * _top49)
            app.set_params(_vals49, _msg49)
            _plot_done()
            _leg49 = [t_.get_text() for t_ in app.fig.axes[-1].get_legend().get_texts()]
            assert sorted(t_[0] for t_ in _leg49) == ["A", "A", "B", "B"] and len(app.result.cards) >= 4, (_leg49, app.result.cards)
            assert {r_[-1] for r_ in app.result.export["peak_fwhm"][1]} == {"A", "B"}
            _pk49 = [q_ for q_ in app._draggables if app._drag_spec(q_).key == "pk_at" and app._drag_spec(q_).gid[0] == "pk"]
            _s49 = app._drag_spec(_pk49[0])                              # 「這一筆不要」只拿掉那一組的那一筆
            _n49 = app.result.text.count("你選了不要")
            app._drag_write(_s49, _s49.menu[0][1](app._current_item_text(_s49.key, _s49.run_id)))
            _plot_done()
            assert app.result.text.count("你選了不要") == _n49 + 1 and "none@" in str(app._current_item_text("pk_at", _s49.run_id))
            app.undo()
            _plot_done()
            _tool49 = next(t_ for t_ in app._tools if type(t_).__name__ == "SpanTool")
            _ax49 = app.result.span["ax"]
            _tool49.on_press(_E49(0.97 * _top49, 3, "shift"))            # Shift + 右鍵點在框外面：不動
            assert len(_PW44.parse_peaks(app.current_param("peaks"), 1.0)) == 2
            _tool49.on_press(_E49(-0.5 * _top49, 3, "shift"))            # 點在 B 對面那一條色帶：拿掉 B
            _plot_done()
            assert [q_[0] for q_ in _PW44.parse_peaks(app.current_param("peaks"), 1.0)] == ["A"], app.current_param("peaks")
            next(f_ for t_, f_ in app.result.actions if "清掉框的峰" in t_)(app)
            _plot_done()
            assert not str(app.current_param("peaks") or "") and "要比的峰（框的範圍）" not in app.result.text
            root.update()
            assert app._param_widgets["side"][1].winfo_manager(), "清掉以後「量哪一邊」回來"
            # v2.150.0：一次選很多筆，裡面還沒有資料點的 run（正在量、被中斷）略過、其他的照畫；全部都沒有 → 一句看得懂的話
            import dataclasses as _dc50
            _sel50 = [r_.run_id for r_ in app._selected_infos()]
            assert len(_sel50) >= 3
            _orig50 = app._get_ds

            def _hollow50(rid_):
                ds_ = _orig50(rid_)
                return _dc50.replace(ds_, data={k_: v_[:0] for k_, v_ in ds_.data.items()}, tables={})
            try:
                app._get_ds = lambda rid_: _hollow50(rid_) if rid_ == _sel50[-1] else _orig50(rid_)
                assert len(app._items()) == len(_sel50) - 1 and app._skipped_empty == [_sel50[-1]]
                app.plot()
                _plot_done()
                assert app.result.text.startswith(f"略過 1 筆還沒有資料點的 run：{_sel50[-1]}"), app.result.text[:160]
                assert app.run_is_empty(app.db.info(_sel50[-1])), "略過的那一筆清單上也要變淡"
                app._get_ds = _hollow50
                assert app._items() == [] and sorted(app._skipped_empty) == sorted(_sel50)
                app.plot()
                root.update()
                assert "都還沒有資料點" in app.status_var.get() and any("都還沒有資料點" in t_.get_text().replace("\n", "") for t_ in app.fig.texts), (app.status_var.get(), [t_.get_text() for t_ in app.fig.texts])
            finally:
                app.__dict__.pop("_get_ds", None)
                app.empty_runs().clear()
                app._skipped_empty = []
            app.plot()
            _plot_done()
            assert "略過" not in app.result.text and "半高寬" in app.result.text
            # v2.154.0：圖的大小沒有跟上畫面（使用者的截圖：圖只佔左邊七成、右邊空白）→ 自己發現、調回來、記一筆
            from .core import quiet as _Q54
            if root.winfo_viewable():
                _cw54 = app.canvas.get_tk_widget()

                def _settle54():
                    """等排隊中的「調整大小」「重新排版」都做完（電腦忙的時候會晚到），再回傳畫面的大小。"""
                    gui_settle(app, root)
                    return _cw54.winfo_width(), _cw54.winfo_height()
                _ww54, _hh54 = _settle54()
                assert app._check_fig_size() is False, "大小一樣的時候不動"
                app.fig.set_size_inches(0.7 * _ww54 / app.fig.dpi, _hh54 / app.fig.dpi, forward=False)
                assert app._check_fig_size() is False and app.__dict__.get("_size_job") is not None, "第一次量到不一樣：先等一下再量"
                root.after_cancel(app._size_job)
                _n54 = _Q54.SITES.get(("app._check_fig_size", 0), {}).get("n", 0)
                assert app._check_fig_size((_ww54, _hh54)) is True
                root.update()
                assert abs(app.fig.bbox.width - _ww54) <= 2 and abs(app.fig.bbox.height - _hh54) <= 2, (app.fig.bbox.size, _ww54, _hh54)
                assert _Q54.SITES[("app._check_fig_size", 0)]["n"] == _n54 + 1 and "不一樣" in _Q54.SITES[("app._check_fig_size", 0)]["err"]
                # 使用者電腦 2026-12-26 收 v2.161.0：剛好有一次「調整大小」在排隊 → 軟體會等它做完（這是對的），以前的測試沒等就說失敗
                app.canvas.resize(type("E", (), {"width": _ww54, "height": _hh54})())
                app.fig.set_size_inches(0.7 * _ww54 / app.fig.dpi, _hh54 / app.fig.dpi, forward=False)
                assert app._check_fig_size((_ww54, _hh54)) is False, "還有一次調整大小在排隊：先等它"
                _ww54, _hh54 = _settle54()
                assert abs(app.fig.bbox.width - _ww54) <= 2, ("排隊的那次做完，大小就對了", app.fig.bbox.size, _ww54)
                app._exporting = True                                   # 存圖時大小是暫時改的：不動
                app.fig.set_size_inches(0.7 * _ww54 / app.fig.dpi, _hh54 / app.fig.dpi, forward=False)
                assert app._check_fig_size((_ww54, _hh54)) is False and app.fig.bbox.width < 0.75 * _ww54
                app._exporting = False
                assert app._check_fig_size((_ww54, _hh54)) is True
                root.update()
                _plot_done()
            # 拖過位置的圖例：好幾欄的（圖窄時放下面的排法）先重排成一欄再放；放在外面又太寬 → 這次放回右邊
            from .analysis1d._common import legend_ncols as _LN54
            _ax54 = app.fig.axes[0]
            _h54 = [ln_ for ln_ in _ax54.get_lines() if len(ln_.get_xdata()) > 50][:6]
            for k_, ln_ in enumerate(_h54):
                ln_.set_label(f"{k_ + 1} K")
            _ax54.legend(_h54, [ln_.get_label() for ln_ in _h54], ncol=4, fontsize=8, title="溫度")
            _lg54 = app._place_saved_legend(_ax54, [1.03, 0.4])
            assert _lg54 is _ax54.get_legend() and _LN54(_lg54) == 1 and [t_.get_text() for t_ in _lg54.get_texts()] == [f"{k_ + 1} K" for k_ in range(len(_h54))]
            assert _lg54.get_title().get_text() == "溫度"
            _at54 = _lg54.get_bbox_to_anchor().transformed(_ax54.transAxes.inverted())
            assert abs(_at54.x0 - 1.03) < 1e-6 and abs(_at54.y0 - 0.4) < 1e-6, "不寬：照拖過的位置放"
            _ax54.legend(_h54, ["很長很長的名字 " * 12] * len(_h54), ncol=4, fontsize=8)
            _lg54 = app._place_saved_legend(_ax54, [1.03, 0.4])
            _at54 = _lg54.get_bbox_to_anchor().transformed(_ax54.transAxes.inverted())
            assert abs(_at54.x0 - 1.01) < 1e-6 and "放回右邊" in app.status_var.get(), "外面又太寬：不能照放（會把圖擠成一小條）"
            _lg54 = app._place_saved_legend(_ax54, [0.05, 0.5])           # 拖進圖裡面：照放
            assert abs(_lg54.get_bbox_to_anchor().transformed(_ax54.transAxes.inverted()).x0 - 0.05) < 1e-6
            # 圖窄才放下面的圖例，圖夠寬了 → 重畫
            _lg54._lta_below = True
            _want54 = bool(app.fig.bbox.width >= 1.1 * 560)
            _keep54 = dict(app.gui_settings)
            app.gui_settings["legend_place"] = "auto"
            assert app._legend_form_check() is _want54, (app.fig.bbox.width, app.result is None)
            app.gui_settings["legend_place"] = "below"
            assert app._legend_form_check() is False, "自己選「放下面」的不動"
            app.gui_settings.clear()
            app.gui_settings.update(_keep54)
            app.plot()
            _plot_done()
            _PW44._legs = _legs44
            # v2.149.0（使用者 2026-12-25 的錯誤記錄）：切到別的功能再切回來，逐筆設定表的格子要改得了
            # ——參數區是拿留著的那一份，以前欄位名單還是別的功能的 → 按 Enter 沒反應、背後 StopIteration
            from .analysis1d import derivative as _D49
            app.features.select(_D49.NAME)
            _plot_done()
            app.features.select(_PW44.NAME)
            _plot_done()
            app.features.select(_D49.NAME)
            _plot_done()
            _tr49 = app.item_tree
            assert getattr(app, "_panel_hit", False) and list(_tr49["columns"]) == ["run", "T", "item_offset"] == list(app._item_cols), (list(_tr49["columns"]), app._item_cols)
            _iid49 = _tr49.get_children()[0]
            root.update()
            _bb49 = _tr49.bbox(_iid49, "#3")
            _x49 = next((x_ for x_ in range(2, max(_tr49.winfo_width(), 4), 3) if _tr49.identify_column(x_) == "#3"), None)
            if _bb49 and _x49 is not None:
                app._edit_item_cell(type("E", (), dict(x=_x49 + 3, y=_bb49[1] + 4))())
                _ens49 = [c_ for c_ in _tr49.winfo_children() if c_.winfo_class() == "TEntry"]
                assert _ens49, ("點格子要出現輸入框", _bb49, _x49, _tr49.identify_row(_bb49[1] + 4))
                _en49 = _ens49[-1]
                root.update()
                _en49.delete(0, "end")
                _en49.insert(0, "0.25")
                _press_enter(root, _en49)
                _plot_done()
                assert str(app._current_item_text("item_offset", int(_iid49))) == "0.25", app._current_item_text("item_offset", int(_iid49))
                app.undo()
                _plot_done()
            # v2.155.0（使用者 2026-12-25「…不用一定要到特定介面才能處理數據」、12-26「剛開始跳起來那個點」）：
            # ◆ 轉折點：任何曲線圖都能加（「輔助：」那一列），標在起跳點；可以拖、不標、復原；數字進文字結果、數值表、對溫度的圖
            from .gui import kinkmark as _KM55
            from .core import quiet as _Q55
            _a55 = app.current[app.category]
            _mk55 = lambda: [ln_ for ax_ in app.fig.axes for ln_ in ax_.lines if getattr(ln_, "_lta_kink", None)]    # noqa: E731
            assert _a55.name == _D49.NAME and not _KM55.is_on(app) and app._kinks == [] and not _mk55(), "預設不標"
            _w0_55 = len(_Q55.WATCH or {})
            assert app._kink_ok and "轉折點" in [b_[0] for b_ in app._aux_buttons()], "有曲線的圖「輔助：」要有這一顆"
            _txt55 = app.result.text
            assert app.toggle_kink() is True
            _plot_done()
            _its55 = list(app.last_items)
            assert len(_its55) >= 3 and len(app._kinks) == 2 * len(_its55), (len(_its55), len(app._kinks))
            for r_ in app._kinks:                                        # 假樣品從 0 往外第一個轉折（斜率只變一點點的那個）：一格是 2 μA，微分的點在兩格中間
                assert r_["xl"].endswith("(μA)") and r_["order"] == 1 and not r_["manual"] and r_["found"]["sharp"], r_
                _want55 = transitions_at(float(next(i_.T for i_ in _its55 if i_.run_id == r_["run"])))["center +" if r_["side"] > 0 else "center -"]
                assert abs(r_["x"] - _want55) <= 2.5, (r_["run"], r_["side"], r_["x"], _want55)
            assert len(_mk55()) == 2 * len(_its55) and all(m_ in app._draggables and m_.get_markerfacecolor() == "white" for m_ in _mk55())
            assert app.result.text.startswith(_txt55.rstrip()[:60]) and "◆ 轉折點" in app.result.text and "剛開始跳起來" in app.result.text
            _exp55 = next(v_ for k_, v_ in app.result.export.items() if k_.startswith("轉折點"))
            assert _exp55[0][:4] == ["run_id", "T_K", "x_neg", "x_pos"] and len(_exp55[1]) == len(_its55) and all(q_[2] < 0 < q_[3] for q_ in _exp55[1])
            assert sum(1 for q_ in app.result.fits if q_["name"].startswith("轉折點")) == len(_its55)
            assert any("轉折點對溫度" in t_ for t_, _f in app.result.actions) and not any("回到自動" in t_ for t_, _f in app.result.actions)
            def _walk55(w_):
                yield w_
                for c_ in w_.winfo_children():
                    yield from _walk55(c_)
            _btn55 = [b_ for top_ in (app.aux_bar, getattr(app, "_fix_flow", None)) if top_ is not None and top_.winfo_exists()
                      for b_ in _walk55(top_) if b_.winfo_class() == "TButton" and "轉折點" in str(b_.cget("text"))]
            assert any(str(b_.cget("text")) == "✓ 轉折點" for b_ in _btn55), ("開著的那一顆要打勾", [str(b_.cget("text")) for b_ in _btn55])
            _rid55 = _its55[1].run_id
            _auto55 = {(r_["run"], r_["side"]): r_["x"] for r_ in app._kinks}
            _m55 = next(m_ for m_ in _mk55() if m_._lta_kink == (_rid55, 1))
            assert app.apply_drag(_m55.lta_drag, -5.0) is False, "不能拖到 0 的另一邊"
            assert app.apply_drag(_m55.lta_drag, _auto55[(_rid55, 1)] - 40.0) is True      # 拖 = 手動（實心）
            _plot_done()
            _r55 = next(r_ for r_ in app._kinks if (r_["run"], r_["side"]) == (_rid55, 1))
            assert _r55["manual"] and abs(_r55["x"] - (_auto55[(_rid55, 1)] - 40.0)) < 1e-3, _r55
            assert next(r_ for r_ in app._kinks if (r_["run"], r_["side"]) == (_rid55, -1))["x"] == _auto55[(_rid55, -1)], "另一邊不動"
            _m55 = next(m_ for m_ in _mk55() if m_._lta_kink == (_rid55, 1))
            assert _m55.get_markerfacecolor() != "white" and "✎" in app.result.text and any("回到自動（1 處" in t_ for t_, _f in app.result.actions)
            assert _KM55.parse(app._current_item_text(_KM55.KEY, _rid55)) == {_r55["xl"]: {1: _r55["x"]}}
            _hide55 = next(f_ for t_, f_ in _m55.lta_drag.menu if "不標" in t_)
            app._drag_write(_m55.lta_drag, _hide55(app._current_item_text(_KM55.KEY, _rid55)))            # 右鍵「這一邊不標」
            _plot_done()
            assert len(_mk55()) == 2 * len(_its55) - 1 and f"＋邊 {_KM55.NONE}" in app.result.text
            app.undo()                                                                                      # Ctrl+Z：回到手動的位置
            _plot_done()
            assert len(_mk55()) == 2 * len(_its55) and next(r_ for r_ in app._kinks if (r_["run"], r_["side"]) == (_rid55, 1))["manual"]
            next(f_ for t_, f_ in app.result.actions if "回到自動" in t_)(app)
            _plot_done()
            assert not app.per_run.get(_a55.store_key, {}).get(_KM55.KEY) and {(r_["run"], r_["side"]): r_["x"] for r_ in app._kinks} == _auto55
            _m55 = next(m_ for m_ in _mk55() if m_._lta_kink == (_rid55, 1))
            _big55 = next(f_ for t_, f_ in _m55.lta_drag.menu if "只算夠大的" in t_)
            app._drag_write(_m55.lta_drag, _big55(app._current_item_text(_KM55.KEY, _rid55)))            # 右鍵「只算夠大的」
            _plot_done()
            assert app.gui_settings["kink_frac"] == _KM55.BIG and not app.per_run.get(_a55.store_key, {}).get(_KM55.KEY)
            for r_ in app._kinks:                                        # 假樣品最外面那個轉折（斜率變最多的那個）
                _tr55 = transitions_at(float(next(i_.T for i_ in _its55 if i_.run_id == r_["run"])))
                _c55 = _tr55["outer +" if r_["side"] > 0 else "outer -"]
                assert r_["x"] is not None and abs(r_["x"] - _c55) <= 2.5, (r_["run"], r_["side"], r_["x"], _c55)
            _m55 = next(m_ for m_ in _mk55() if m_._lta_kink == (_rid55, 1))
            assert any("小的也算" in t_ for t_, _f in _m55.lta_drag.menu)
            _KM55.tune(app, frac=_KM55.FRAC)
            _plot_done()
            assert {(r_["run"], r_["side"]): r_["x"] for r_ in app._kinks} == _auto55
            _w55 = _KM55.open_vs(app)                                    # 「📈 轉折點對溫度／閘極」：用原本的趨勢圖視窗，直接選好
            root.update()
            assert _w55 is not None and _w55.y_var.get().startswith("轉折點 +") and len(_w55.s["run"]) == len(_its55), _w55.y_var.get()
            assert "沒有誤差棒" in _w55.info.cget("text")
            _w55.close()
            from matplotlib.figure import Figure as _Fig55                # 另外開的視窗（⇱）：也標，不能拖；主視窗的結果不動
            _f55 = _Fig55(figsize=(6, 4))
            app._render(_f55, _a55, _its55, app._params())
            _n55 = len(app.result.fits)
            _KM55.apply(app, _a55, _its55, fig=_f55, drags=False)
            _l55 = [ln_ for ax_ in _f55.axes for ln_ in ax_.lines if getattr(ln_, "_lta_kink", None)]
            assert len(_l55) == 2 * len(_its55) and not any(hasattr(ln_, "lta_drag") for ln_ in _l55) and len(app.result.fits) == _n55
            _tops55 = set(root.winfo_children())
            app.pop_out()
            root.update()
            for w_ in set(root.winfo_children()) - _tops55:
                w_.destroy()
            app.features.select("曲線 + 微分 上下對照")                    # 每個功能各自記：這裡沒開；開了兩張子圖都標在同一個 I
            _plot_done()
            assert not _KM55.is_on(app) and not _mk55() and "◆" not in app.result.text
            app.toggle_kink(True)
            _plot_done()
            assert len(app._kinks) == 2 * len(_its55) and all(len(r_["where"]) == 2 and r_["order"] == 0 for r_ in app._kinks)
            for r_ in app._kinks:                                        # 畫 V 找到的和剛才畫 dV/dI 找到的是同一點
                assert abs(r_["x"] - _auto55[(r_["run"], r_["side"])]) <= 2.01, (r_["run"], r_["side"], r_["x"], _auto55[(r_["run"], r_["side"])])
            assert len(_mk55()) == 4 * len(_its55) and len({round(float(m_.get_xdata()[0]), 6) for m_ in _mk55() if m_._lta_kink == (_rid55, 1)}) == 1
            app.toggle_kink(False)
            _plot_done()
            assert not _mk55() and "◆" not in app.result.text and app.gui_settings["kink_on"] == {_D49.NAME: True}
            app.features.select(_D49.NAME_V)                              # 「對 V」的圖：不給標（超導那一段全部擠在 V = 0）
            _plot_done()
            assert not _KM55.aux_items(app) and app.toggle_kink(True) is False and not _mk55()
            app.features.select(_D49.NAME)
            _plot_done()
            assert _KM55.is_on(app) and len(_mk55()) == 2 * len(_its55), "回到原本的功能：還開著"
            app.toggle_kink(False)
            _plot_done()
            assert not _mk55() and app.gui_settings["kink_on"] == {} and app.result.text.rstrip() == _txt55.rstrip()
            # v2.156.0（使用者 2026-12-26「沒做的都做」）：「◆ 點一下指定」——按了之後在曲線上點一下，那一筆、那一邊就放在那裡
            from .gui import postproc as _PP56
            app.toggle_kink(True)
            _plot_done()
            assert not _KM55.armed(app)
            next(f_ for t_, f_ in app.result.actions if "點一下指定" in t_)(app)
            assert _KM55.armed(app) and "點一下" in app.status_var.get()
            _r56 = next(r_ for r_ in app._kinks if (r_["run"], r_["side"]) == (_rid55, -1))
            _ax56, _ln56 = _r56["where"][0]

            class _E56:
                button, dblclick, key, guiEvent = 1, False, None, None

            def _ev56(xd_, dy_px=0.0):
                e_ = _E56()
                e_.inaxes, e_.xdata, e_.canvas = _ax56, xd_, app.canvas
                e_.x, e_.y = _ax56.transData.transform((xd_, _KM55._y_at(_ln56, xd_, -1 if xd_ < 0 else 1)))
                e_.y += dy_px
                e_.ydata = _ax56.transData.inverted().transform((e_.x, e_.y))[1]
                return e_
            _x56 = _r56["x"] * 0.5
            app._drag_press(_ev56(_x56, 500.0))                            # 點在離曲線很遠的地方：不放
            assert "請點在曲線上" in app.status_var.get() and not app.per_run.get(_a55.store_key, {}).get(_KM55.KEY)
            app._drag_press(_ev56(_x56))
            _plot_done()
            _m56 = next(r_ for r_ in app._kinks if (r_["run"], r_["side"]) == (_rid55, -1))
            assert _m56["manual"] and abs(_m56["x"] - _x56) <= 2.01 and _m56["x"] in _KM55._xy(_ln56)[0], (_m56["x"], _x56)   # 吸到量測點
            assert next(r_ for r_ in app._kinks if (r_["run"], r_["side"]) == (_rid55, 1))["x"] == _auto55[(_rid55, 1)], "另一邊不動"
            assert _KM55.armed(app), "可以接著點下一個"
            assert _KM55.arm(app) is False and not _KM55.armed(app)
            _st56 = dict(app.per_run[_a55.store_key][_KM55.KEY])
            _r56b = next(r_ for r_ in app._kinks if (r_["run"], r_["side"]) == (_its55[0].run_id, 1))
            _ax56, _ln56 = _r56b["where"][0]
            app._drag_press(_ev56(_r56b["x"] * 0.4))                       # 沒按「點一下指定」：點曲線不會亂放
            if app._drag:
                app._drag = None
                app.hover.paused = False
            assert app.per_run[_a55.store_key][_KM55.KEY] == _st56
            app.undo()
            _plot_done()
            assert {(r_["run"], r_["side"]): r_["x"] for r_ in app._kinks} == _auto55
            # v2.156.0（使用者 2026-12-25「…再微分或是取 log…不用一定要到特定介面才能處理數據」）：「輔助：」的「再處理 ▾」
            _axp56 = app._primary_axes(app.fig)[0]
            _yl56 = _axp56.get_ylabel()
            _d56 = [(np.asarray(l_.get_xdata(orig=True), float), np.asarray(l_.get_ydata(orig=True), float)) for l_ in _KM55.data_lines(_axp56)]
            assert "再處理 ▾" in [b_[0] for b_ in app._aux_buttons()] and _PP56.chain_of(app) == [] and len(_PP56.menu_items(app)) == 4
            _PP56.add(app, "diff")
            _plot_done()
            _axp56 = app._primary_axes(app.fig)[0]
            _l56 = _KM55.data_lines(_axp56)
            from .core.measurement import plain as _plain56
            assert app._post_done[0] >= len(_d56) and len(_l56) == len(_d56) and _axp56.get_ylabel() != _yl56, _axp56.get_ylabel()
            assert _plain56(_yl56).startswith("dV/dI") and _plain56(_axp56.get_ylabel()).startswith("d²V/dI²"), "v2.165.0：微分再微分 = 二次微分"
            _k56 = {_same_shape(np.asarray(l_.get_ydata(orig=True), float), _PP56.diff(x_, y_), "畫出來的要等於原本那條線的微分")
                    for (x_, y_), l_ in zip(_d56, _l56)}
            assert len(_k56) == 1, ("同一張圖上每條都除以同一個倍率", _k56)
            assert "再處理：d/dI" in app.result.text and any(k_.startswith("再處理（微分）") for k_ in app.result.export)
            assert "再處理：微分" in app.proc_tags() and "再處理：微分 ▾" in [b_[0] for b_ in app._aux_buttons()]
            assert len(_PP56.menu_items(app)) == 7 and all(r_["order"] == 2 for r_ in app._kinks), "轉折點要知道這張圖已經多微分一次"
            _pm56 = app.post_menu()                                      # 選單：現在做了什麼 + 四種 + 拿掉最後一步 / 全部拿掉
            assert _pm56.index("end") == 8 and "d/dI" in _pm56.entrycget(0, "label"), _pm56.index("end")
            _pm56.destroy()
            for r_ in app._kinks:                                        # 再微分之後找到的還是同一個轉折（差一兩格以內）
                assert r_["x"] is not None and abs(r_["x"] - _auto55[(r_["run"], r_["side"])]) <= 4.01, (r_["run"], r_["side"], r_["x"])
            _PP56.add(app, "log")
            _plot_done()
            _yl56b = app._primary_axes(app.fig)[0].get_ylabel().replace("$_{10}$", "₁₀")     # 舊的 matplotlib 沒有下標的字，會換成 log$_{10}$
            assert _yl56b.startswith("log₁₀|") and _PP56.chain_of(app) == ["diff", "log"], _yl56b
            _PP56.add(app, "abs")
            _PP56.add(app, "smooth")
            assert len(_PP56.chain_of(app)) == 4 and _PP56.add(app, "diff") == _PP56.chain_of(app) and "最多 4 步" in app.status_var.get()
            _PP56.set_chain(app, ["diff"])
            _plot_done()
            from matplotlib.figure import Figure as _Fig56                # 這個功能自己的記號（位置照原本的 y 放的）先藏起來；垂直線留著
            _f56 = _Fig56(figsize=(6, 4))
            app._render(_f56, _a55, _its55, app._params())
            _a0_56 = app._primary_axes(_f56)[0]
            _mk56, = _a0_56.plot([1.0], [1.0], "v")
            _tx56 = _a0_56.text(1.0, 1.0, "記號")
            _vl56 = _a0_56.axvline(0.0)
            _a0_56.__dict__["_lta_erase"] = [(1, "V", np.zeros(1), np.zeros(1), np.zeros(1, int))]
            _got56 = _PP56.apply(app, _a55, _its55, fig=_f56)
            assert _got56[1] >= 2 and not _mk56.get_visible() and not _tx56.get_visible() and _vl56.get_visible(), _got56
            assert _a0_56.__dict__["_lta_erase"] == [] and _a0_56._lta_post == ("diff",) and _a0_56._lta_post_order == 2
            app.features.select("曲線 + 微分 上下對照")                    # 每個功能各自記
            _plot_done()
            assert _PP56.chain_of(app) == [] and "再處理" not in app.result.text
            app.features.select("FFT 頻譜（找週期、雜訊頻率）")           # 不開給的功能（橫軸不是掃的量）：沒有那一顆
            _plot_done()
            assert not _PP56.aux_items(app) and _PP56.set_chain(app, ["diff"]) == []
            app.features.select(_D49.NAME)
            _plot_done()
            assert _PP56.chain_of(app) == ["diff"]
            # v2.159.0：再處理後的 Y 範圍分開記：設了只用在這種再處理，拿掉就回到原本的；X 照舊共用；再套上去又回來
            _y0 = tuple(app._primary_axes(app.fig)[0].get_ylim())
            app._range_ax_idx = 0
            app._refresh_range_row(_a55, live=True)
            _lim59 = (round(_y0[0] - 7.0, 3), round(_y0[1] + 9.0, 3))
            app.range_vars[("y", "lo")].set(str(_lim59[0]))
            app.range_vars[("y", "hi")].set(str(_lim59[1]))
            app._set_range_from_row()
            _plot_done()
            assert np.allclose(app._primary_axes(app.fig)[0].get_ylim(), _lim59), app._primary_axes(app.fig)[0].get_ylim()
            _st59 = app.range_fixed(_a55)["0"]
            assert "ylim@diff" in _st59 and "ylim" not in _st59, _st59
            _PP56.pop(app)
            _plot_done()
            assert not np.allclose(app._primary_axes(app.fig)[0].get_ylim(), _lim59), "拿掉再處理：不能用再處理的 Y 範圍"
            _PP56.add(app, "diff")
            _plot_done()
            assert np.allclose(app._primary_axes(app.fig)[0].get_ylim(), _lim59), "再套上同一種：記得"
            app._set_range_from_row(clear=True)
            _plot_done()
            assert not (app.range_fixed(_a55).get("0") or {}).get("ylim@diff")
            # v2.159.0：「很圓的也標」開關（右鍵、一鍵）
            _m59 = next(m_ for m_ in _mk55() if m_._lta_kink == (_rid55, 1))
            _r59 = next(f_ for t_, f_ in _m59.lta_drag.menu if "很圓的也標" in t_)
            app._drag_write(_m59.lta_drag, _r59(app._current_item_text(_KM55.KEY, _rid55)))
            _plot_done()
            assert _KM55.rounded(app) and not app.per_run.get(_a55.store_key, {}).get(_KM55.KEY)
            assert any("只標看得出折點的" in t_ for t_, _f in next(iter(_mk55())).lta_drag.menu)
            _KM55.set_rounded(app, False)
            app.gui_settings.pop("kink_round", None)
            _plot_done()
            _PP56.pop(app)
            _plot_done()
            assert _PP56.chain_of(app) == [] and app.gui_settings["post"] == {} and app._primary_axes(app.fig)[0].get_ylabel() == _yl56
            assert "再處理" not in app.result.text and app._post_done == (0, 0)
            app.toggle_kink(False)
            _plot_done()
            assert not _mk55() and app.result.text.rstrip() == _txt55.rstrip()
            app.gui_settings.pop("kink_frac", None)
            app.gui_settings.pop("kink_need", None)
            assert len(_Q55.WATCH or {}) == _w0_55, _Q55.WATCH
            app.features.select(_PW44.NAME)
            _plot_done()
            assert list(app.item_tree["columns"]) == ["run", "T", "pk_at", "pk_half"] == list(app._item_cols)
            _lap("每一種分析在窄視窗的樣子")
            # v2.144.0：右邊那一欄縮到最窄，每一種分析畫一次；以前只有 Ic 邊界有檢查
            _sash144 = app._main_paned.get_sash(1)
            _open144 = app._text_open
            app._main_paned.set_sash(1, app._main_paned.winfo_width() - 410)
            app._set_text_open(False, save=False)
            _sel144, _seen144, _bad144 = {k_: v_.name for k_, v_ in app.current.items()}, set(), []
            for _kind, _tag in (("1D", "tlm"), ("1D", "fet"), ("1D", "iv"), ("1D", "vi"), ("2D:field", "map"), ("2D:gate", "gate"), ("2D:gate", "vmap"), ("2D:dualgate", "dual")):
                _ids = [str(i_) for i_ in runs.get(_tag) or []]
                if not _ids:
                    continue
                _infos = [app.db.info(int(i_)) for i_ in _ids]
                app.probe_bar.select(_infos[0].probe)
                app.kind_bar.select(_kind)
                wait()
                app.tree.selection_set(_ids)
                for _a in app.analyses[app.category]:
                    if _a.name in _seen144 or (_tag == "tlm") != ("TLM" in _a.name) or not all(
                            _a.supports(i_.mode) and _a.supports_condition(i_.condition) and (_a.requires is None or _a.requires(i_)) for i_ in _infos):
                        continue
                    _seen144.add(_a.name)
                    app.features.select(_a.name)
                    _plot_done()
                    app._relayout_next()
                    app.canvas.draw()
                    gui_settle(app, root)                                 # 排不下的會自己長高再畫一次（_grow_plot）；電腦在忙時只等幾圈不夠（雲端 Windows 3.9）
                    _bad144 += [f"{_a.name}：{m_}" for m_ in narrow_problems(app)]
            assert len(_seen144) >= 35, f"只檢查到 {len(_seen144)} 種"
            assert not _bad144, "窄視窗：" + "；".join(_bad144)
            # 圖區太矮、排版整個放棄（Mac 上抓到的：色條壓在圖中間、Y 軸名稱被切掉）→ 圖自己長高、往下捲
            _cnp = next((a_.name for a_ in app.analyses[app.category] if a_.name.startswith("雙閘極：電荷中性線")), None)
            if _cnp and app.category.startswith("2D"):
                app.features.select(_cnp)
                _plot_done()
                assert not app._layout_failed()
                app._need_more = {}
                app.features.select(_cnp)
                _plot_done()
                app._relayout_next()
                app.canvas.draw()
                for _ in range(60):
                    root.update()
                    time.sleep(0.02)
                _host144 = (app.plot_host.winfo_width(), app.plot_host.winfo_height(), app.fig.bbox.size.tolist(), root.winfo_height())
                assert not app._layout_failed() and not narrow_problems(app), (app._need_more, app.fig.bbox.size, app.plot_host.winfo_height(), narrow_problems(app))
                if app._need_more:
                    assert app.fig.bbox.height > app.plot_host.winfo_height(), "加高之後要能往下捲"
                _grown144 = dict(app._need_more)
                _sz144 = app._need_more[app._need_key()] = 2 * max(int(app.plot_host.winfo_height()), T.px(600))
                app._grow_plot()
                assert app._need_more[app._need_key()] == _sz144, "加到上限還排不下就停，不能一直重畫"
                app._need_more = {}
                print("    窄又矮：", _grown144 or "不用加高", _host144)
            app._main_paned.set_sash(1, _sash144)
            app._set_text_open(_open144, save=False)
            _lap("自動找的轉折線：方向鍵微調、固定、加一條")
            # v2.142.0（使用者 2026-12-24「自動尋找後也要能手動微調」）
            from .analysis1d import step_transitions as _TR42
            from .gui import nudge as _NG42
            app.kind_bar.select("1D")
            wait()
            app.tree.selection_set([str(r_) for r_ in runs["iv"]])
            app.features.select("轉折點追蹤 + I vs T（log dV/dI 台階）")
            app.set_params({"find": _TR42.FINDS[1]})
            _plot_done()
            assert "自動找到" in app.result.text and app.result.actions[0][0].startswith("固定"), app.result.text[-300:]
            _ln42 = next(q_ for q_ in app._draggables if app._drag_spec(q_).axis == "x" and app._drag_spec(q_).also)
            _sp42 = app._drag_spec(_ln42)
            _name42, _rid42, _x42 = _sp42.group[1], _sp42.run_id, float(_ln42.get_xdata()[0])
            _others42 = {app._drag_spec(q_).gid: float(q_.get_xdata()[0]) for q_ in app._draggables if app._drag_spec(q_).axis == "x"}
            _pxy42 = _ln42.axes.transData.transform((_x42, float(_ln42.get_ydata()[0])))
            _ev42 = type("E", (), dict(x=float(_pxy42[0]), y=float(_pxy42[1]), button=1, inaxes=_ln42.axes, dblclick=False, key=None, xdata=_x42,
                                       ydata=float(_ln42.get_ydata()[0]), guiEvent=None))()
            app._drag_press(_ev42)
            _hit42 = app._drag_spec(app._drag["lines"][0])
            _name42, _rid42, _x42 = _hit42.group[1], _hit42.run_id, _others42[_hit42.gid]
            app._drag_release(_ev42)
            assert app._nudge and not app.current_param("mine"), "點一下只是選起來，什麼都不改"
            assert app.canvas.get_tk_widget().find_withtag(_NG42.RING), "選起來要看得到圈"
            assert _NG42.key(app, None, 1, "y") is None, "左右拖的點，上下鍵不動"
            assert _NG42.key(app, None, 1, "x") == "break" and _NG42.move(app, 10) == "break"
            assert app.current_param("find") == _TR42.FINDS[3] and _name42 in app.current_param("mine"), "動了一個點 → 自動的線固定下來"
            _plot_done()
            _now42 = {app._drag_spec(q_).gid: float(q_.get_xdata()[0]) for q_ in app._draggables if app._drag_spec(q_).axis == "x"}
            _gid42 = ("tr", _name42, _rid42, "x")
            assert abs(_now42[_gid42] - (_x42 + 11 * _hit42.step)) < 0.02 * max(_hit42.step, 1), (_now42[_gid42], _x42, _hit42.step)
            assert all(abs(_now42[g_] - v_) < 1e-6 for g_, v_ in _others42.items() if g_ != _gid42 and g_ in _now42) and set(_now42) == set(_others42), "別的點不能動"
            app.canvas.draw()
            root.update()
            _cv42 = app.canvas.get_tk_widget()
            _bb42 = _cv42.coords(_NG42.RING)
            assert _bb42, "重畫之後圈還在"
            _q42 = _NG42._line(app)
            gui_settle(app, root)                                     # 畫布剛換大小：等圖跟上
            app.canvas.draw()
            root.update()
            _bb42 = _cv42.coords(_NG42.RING)
            assert abs(app.fig.bbox.height - _cv42.winfo_height()) < 3, (app.fig.bbox.height, _cv42.winfo_height())
            _at42 = _q42.axes.transData.transform((float(_q42.get_xdata()[0]), float(_q42.get_ydata()[0])))
            assert abs((_bb42[0] + _bb42[2]) / 2 - _at42[0]) < 2 and abs((_bb42[1] + _bb42[3]) / 2 - (app.fig.bbox.height - _at42[1])) < 2, (_bb42, _at42)
            app.undo()
            assert app.current_param("find") == _TR42.FINDS[3], "先復原第二次按的"
            app.undo()
            assert app.current_param("find") == _TR42.FINDS[1] and not app.current_param("mine"), "再復原 = 回到自動"
            assert _NG42.clear(app) and not app.canvas.get_tk_widget().find_withtag(_NG42.RING)
            _plot_done()
            app.result.actions[0][1](app)
            _plot_done()
            assert "固定下來的線" in app.result.text and len(app.result.actions) == 3
            app.result.actions[0][1](app)
            _plot_done()
            assert "line1 +" in app.result.text and any(app._drag_spec(q_).group[1] == "line1 +" for q_ in app._draggables), "加一條要有空心點可以拖"
            app.result.actions[2][1](app)
            app.set_params({"find": _TR42.FINDS[0], "mine": ""})
            _plot_done()
            _lap("🎚 色階")
            # 🎚 色階：記住上下限與 gamma，重畫後套用；色階視窗打得開
            import numpy as _np
            from .gui.clim_ui import ClimDialog, color_meshes
            app.fig.clear()
            ax = app.fig.add_subplot(111)
            Z = _np.random.default_rng(0).normal(size=(20, 30))
            im = ax.imshow(Z.T)
            im.lta_grid = (_np.arange(20.0), _np.arange(30.0), Z, "test")
            app.fig.colorbar(im, ax=ax)
            assert color_meshes(app.fig) == [im]
            app.set_clim_override(0, (-1.0, 1.0, 0.5))
            app._apply_clims()
            assert abs(getattr(im.norm, "gamma", 1) - 0.5) < 1e-9 and im.norm.vmin == -1.0
            dlg = ClimDialog(app)
            dlg.percent(1, 99)
            _dialog_fits(root, dlg.win, dlg.sf, dlg._btns, "色階")
            dlg.close()
            _lap("一組切線視窗")
            # ✂ 一次產生一組切線：可以調大小、內容可以捲動、按鈕一直在最下面看得到
            from .gui import cuts_ui as _CU

            class _FakeCuts:
                axis_labels = ("B (T)",)
                drag_ax = ax
                cuts = []

                def set_cuts(self, xs):
                    self.cuts = list(xs)

                def get_cuts(self):
                    return list(self.cuts)
            keep_oc = _CU._oc
            _CU._oc = lambda a_: _FakeCuts()
            try:
                sw_ = _CU.series_dialog(app)
            finally:
                _CU._oc = keep_oc
            try:
                _dialog_fits(root, sw_, sw_.lta_scroll, None, "一組切線")
            finally:
                sw_.destroy()
            app.set_clim_override(0, None)
            _lap("很大的色圖")
            # 很大的色圖：螢幕上降解析度，存圖時換回完整的
            app.fig.clear()
            ax = app.fig.add_subplot(111)
            big = _np.zeros((2400, 3000))
            imb = ax.imshow(big)
            imb.lta_grid = (_np.arange(3000.0), _np.arange(2400.0), big.T, "big")
            app._decimate_maps(app.fig)
            assert max(imb.get_array().shape) <= app.MAP_MAX_SIDE, imb.get_array().shape
            undo = app._full_data(app.fig)
            assert imb.get_array().shape == (2400, 3000)
            undo()
            assert max(imb.get_array().shape) <= app.MAP_MAX_SIDE
            app.fig.clear()
            _lap("數學式預先載入")
            # 數學式預先載入：最近用過的數學式要記住；離螢幕小圖畫得出來（寫壞的數學式會跳過，不會出錯）
            app.fig.clear()
            ax = app.fig.add_subplot(111)
            ax.set_xlabel("$dV/dI$ (Ω)")
            assert app._remember_math() and "$dV/dI$ (Ω)" in app.gui_settings.get("math_recent", [])
            app._warm_figure(app._warm_texts()[:6] + ["$\\badcommand{$"], 12)
            app.fig.clear()
            _lap("小螢幕版面")
            # 小螢幕版面：專注模式、左欄縮成圖示、文字結果收起，切換後都要回得來
            left_o = app._panes_lmr[0]
            app.toggle_focus()
            root.update()
            assert not left_o.winfo_ismapped(), "專注模式沒有藏起左欄"
            app.toggle_focus()
            for _ in range(5):
                root.update()
                time.sleep(0.03)
            assert left_o.winfo_ismapped(), "離開專注模式後左欄沒有回來"
            app.toggle_left_rail()
            root.update()
            assert app._rail.winfo_ismapped() and app._rail.winfo_children(), "左欄沒有縮成圖示"
            assert app._rail_items and all(getattr(f_, "_lta_rail", "") for f_ in app._rail_items.values())
            for _ in range(5):                                   # v2.135.0：「多張圖」「一鍵」放得下就和「⋯ 更多」同一列；太窄就各自一列，不能不見
                root.update()
                time.sleep(0.02)
            for _key35, _bar35, _flow35 in (("fix", app.fix_bar, app._fix_flow), ("strip", app.panel_strip, app._strip_flow)):
                if _flow35 is not None and not (_key35 == "fix" and app.cards_compact()):
                    assert _bar35.winfo_manager() == "pack", (_key35, app._bar_inline)
            _row35 = app._icon_row
            _own35 = [g_ for g_, _r in _row35.groups if getattr(g_, "_lta_inline", False)]
            assert len(_own35) == sum(app._bar_inline.values()), (app._bar_inline, len(_own35))
            app.toggle_left_rail()
            root.update()
            assert app.features.winfo_ismapped(), "左欄展開後功能清單沒有回來"
            def _txt_shown():                                  # v2.97.0：展開可能是分隔的那一塊，或圖空間不夠時浮在圖下方的小面板
                return app._text_open or app.text_peek_open()
            was = _txt_shown()
            for _ in range(2):                                 # 兩次按之間畫面會更新（實際按也是）：圖的高度跟著變，才決定展開還是浮在圖上
                app.toggle_text()
                for _k in range(5):
                    root.update()
                    time.sleep(0.02)
            assert _txt_shown() == was
            _lap("文字結果整列可點")
            # 「≡ 文字結果」那一列：點標題、點說明文字、點列的空白處都可以展開，展開後點同一列也能收起
            for w_ in (app._text_title, app._text_summary, app._text_bar):
                was = _txt_shown()
                w_.event_generate("<Button-1>", x=2, y=2)
                root.update()
                assert _txt_shown() != was, f"點「≡ 文字結果」那一列（{w_}）沒有切換展開／收起"
                w_.event_generate("<Button-1>", x=2, y=2)
                root.update()
                assert _txt_shown() == was, f"展開後點同一列（{w_}）收不起來"
            assert "收起" in app._text_summary.cget("text") or not _txt_shown()
            # 小面板：內容和文字結果一樣、蓋在圖上不改圖的大小、收得起來
            if app._text_open:
                app._set_text_open(False, save=False)
            root.update()
            _ph0 = app.plot_host.winfo_height()
            _pk = app.show_text_peek()
            root.update()
            assert app.text_peek_open() and _pk._text.get("1.0", "end").strip() == app.text.get("1.0", "end").strip()
            assert abs(app.plot_host.winfo_height() - _ph0) <= 2, "小面板不能把圖擠小"
            _pb, _bt, _bh = _pk.winfo_rooty() + _pk.winfo_height(), app._text_bar.winfo_rooty(), app._text_bar.winfo_height()
            if root.winfo_viewable() and app._text_bar.winfo_viewable() and _bt > 0:   # 視窗沒顯示在螢幕上時（雲端 Windows）位置不準
                assert _pb <= _bt + _bh // 2, f"小面板不能蓋住「≡ 文字結果」那一列（面板底 {_pb}、那一列 {_bt}～{_bt + _bh}）"
            app.hide_text_peek()
            root.update()
            assert not app.text_peek_open() and app._text_summary.cget("text").startswith("▸")
            _lap("輸入框游標放最後")
            # 每個文字輸入框：點進去游標在最後（bind_class 一次套全部；之後才建的也算）
            n_, bad_ = cursor_end_problems(root)
            assert not bad_, "點進去游標不在最後：" + "；".join(bad_[:5])
            assert n_ >= 5, f"主視窗只找到 {n_} 個輸入框（檢查範圍不對？）"
            ent_ = app._filter_entry
            app.filter_var.set("abcdef")
            ent_.icursor(0)
            root.focus_force()
            ent_.focus_force()
            ent_.event_generate("<Button-1>", x=2, y=4)          # 真的用滑鼠點在最前面
            ent_.event_generate("<ButtonRelease-1>", x=2, y=4)
            for _ in range(3):
                root.update()
            assert ent_.index("insert") == len(ent_.get()), f"滑鼠點進搜尋框游標在 {ent_.index('insert')}"
            app.filter_var.set("")
            root.focus_force()
            t_end = time.time() + 10                          # 清單過一下才恢復：等它回來，再把原本的 run 選回來
            while time.time() < t_end and not app.tree.exists(str(runs["map"][0])):
                root.update()
                time.sleep(0.02)
            if not app.fig.axes or not app.tree.selection():
                app.tree.selection_set([str(runs["map"][0])])
                _plot_done()
            _lap("快速預覽")
            # 快速預覽（用上次的排版位置先畫）之後，子圖還要留在自動排版裡，0.45 秒後的完整排版才會修正（圖例不被切掉）
            if app.fig.axes:
                app._draw_now()
                app._draw_now()
                assert all(ax.get_in_layout() for ax in app.fig.axes), "快速預覽把子圖移出了自動排版"
                t_end = time.time() + 0.8
                while time.time() < t_end:
                    root.update()
                    time.sleep(0.02)
                fb = app.fig.bbox
                for ax in app.fig.axes:
                    lg = ax.get_legend()
                    if lg is not None and lg.get_visible():
                        bb = lg.get_window_extent()
                        assert bb.x1 <= fb.x1 + 2 and bb.x0 >= fb.x0 - 2, f"圖例超出圖的範圍：{bb} / {fb}"
            _lap("效能紀錄")
            # 效能紀錄：畫過的圖要有紀錄（給 AI 連線的 get_perf_log 用）
            assert any(e.get("kind") == "plot" for e in app.perf.recent), "效能紀錄沒有畫圖的紀錄"
            from .gui.perflog import summarize
            assert summarize(app.perf.recent)["slowest"], "效能紀錄整理不出結果"
            _lap("📝 分析筆記")
            # 📝 分析筆記：新增（附圖）→ Markdown 檔 → Ctrl+Z 拿掉 → Ctrl+Y 放回
            n0 = len(app._notes)
            note = app.add_note("自我測試的筆記", author="AI", title="測試", attach_figure=True, source="selftest")
            assert len(app._notes) == n0 + 1 and (note.get("image") or app.result is None), note
            md = app._notes_md_path()
            assert os.path.isfile(md) and "自我測試的筆記" in open(md, encoding="utf-8").read(), md
            assert not note.get("image") or os.path.isfile(app._note_path(note["image"])), note.get("image")
            app.undo()
            assert len(app._notes) == n0, "Ctrl+Z 沒有拿掉筆記"
            app.redo()
            assert len(app._notes) == n0 + 1, "Ctrl+Y 沒有放回筆記"
            app.delete_note(note["id"])
            _lap("AI 連線")
            # AI 連線（MCP）：開啟 → 用 MCP 協定讀狀態、截圖 → 中斷（這台沒有發佈私鑰 = 只能看）
            app.gui_settings["ai_consent"] = True
            assert app.start_ai(), app.status_var.get()
            import threading
            from .ai import mcp_server as MS
            box = {}

            def mcp():
                try:
                    box["list"] = MS.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
                    box["state"] = MS.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                              "params": {"name": "get_state", "arguments": {}}})
                    box["shot"] = MS.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                             "params": {"name": "get_screenshot", "arguments": {"target": "window"}}})
                    box["deny"] = MS.handle({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                                             "params": {"name": "plot", "arguments": {}}})
                except Exception as e:
                    box["err"] = e
            th = threading.Thread(target=mcp, daemon=True)
            th.start()
            t1 = time.time()
            while th.is_alive() and time.time() - t1 < 90:
                root.update()
                app._ai_pump(reschedule=False)
                time.sleep(0.02)
            assert not th.is_alive(), "AI 連線沒有回應"
            assert "err" not in box, box.get("err")
            names = [t["name"] for t in box["list"]["result"]["tools"]]
            assert "get_state" in names and "set_params" not in names, names
            res = box["state"]["result"]
            assert not res["isError"], res
            assert json.loads(res["content"][0]["text"])["database"], res
            assert any(c["type"] == "image" for c in box["shot"]["result"]["content"]), box["shot"]
            if sys.platform.startswith("win"):        # Windows 用 PrintWindow：被蓋住也拍得到軟體本身
                shot_txt = box["shot"]["result"]["content"][0]["text"]
                assert shot_txt.startswith("整個軟體視窗"), shot_txt
            assert box["deny"]["result"]["isError"], "不是擁有者的電腦卻可以修改"
            app.stop_ai()
            from .ai import read_info
            assert read_info() is None, "中斷後連線資訊沒有刪掉"
            if sys.platform.startswith("win"):        # Ctrl+C 複製圖：剪貼簿裡要有 PNG 和 DIB
                import ctypes
                ok = app.copy_figure()
                assert ok, app.status_var.get()
                u32 = ctypes.WinDLL("user32")
                u32.RegisterClipboardFormatW.restype = ctypes.c_uint
                png_fmt = u32.RegisterClipboardFormatW("PNG")
                assert u32.IsClipboardFormatAvailable(png_fmt), "剪貼簿裡沒有 PNG"
                assert u32.IsClipboardFormatAvailable(8), "剪貼簿裡沒有 DIB"
                assert app.copy_figure(vector=True), app.status_var.get()
                assert u32.IsClipboardFormatAvailable(u32.RegisterClipboardFormatW("image/svg+xml")), "沒有 SVG"
            if out:                                   # 存圖：指定 8.5 × 6 cm，畫面上的圖大小不能變
                assert app.fig.axes, "存圖之前圖不見了"
                before = tuple(app.fig.get_size_inches())
                path = os.path.join(out, "export.png")
                app._export_figure(app.fig, path, ex=dict(mode="fixed", w_cm=8.5, h_cm=6.0, font="8 pt"))
                w, h = _png_size(path)
                dpi = int(app.settings.get("dpi", 300))
                assert abs(w - 8.5 / 2.54 * dpi) <= 3 and abs(h - 6 / 2.54 * dpi) <= 3, (w, h)
                assert tuple(app.fig.get_size_inches()) == before, "存圖後畫面大小改變了"
                # v2.107.0：存圖說檔案多大；透明背景只在複製時才用；釘住的讀值不存進圖
                _how7 = app._export_figure(app.fig, path, ex=dict(mode="fixed", w_cm=8.5, h_cm=6.0, font="8 pt"))
                assert _how7.endswith(("KB", "MB")), _how7
                assert app.file_size_text(os.path.join(out, "沒有這個檔.png")) == ""
                import matplotlib.image as _mi7
                assert float(_mi7.imread(path)[0, 0, 3] if _mi7.imread(path).shape[2] == 4 else 1.0) == 1.0, "存檔不該透明"
                app._export_transparent = True
                try:
                    app._export_figure(app.fig, path, ex=dict(mode="fixed", w_cm=8.5, h_cm=6.0, font="8 pt"))
                finally:
                    app._export_transparent = False
                _im7 = _mi7.imread(path)
                assert _im7.shape[2] == 4 and float(_im7[0, 0, 3]) == 0.0, "透明背景：角落要是透明的"
                _ax7 = next(x_ for x_ in app.fig.axes if getattr(x_, "name", "") != "3d" and x_.get_visible())
                _an7, _d7 = app.hover._box(_ax7)
                _an7.xy = (sum(_ax7.get_xlim()) / 2, sum(_ax7.get_ylim()) / 2)
                _an7.set_visible(True)
                assert app.hover.pin()[0] == "pinned"
                _an7.set_visible(False)
                _pin7 = app.hover.pins[0][3][0]
                _vis7 = []
                _o7 = app._export_figure_inner
                app._export_figure_inner = lambda *a_, **k_: (_vis7.append(_pin7.get_visible()), _o7(*a_, **k_))[1]
                try:
                    app._export_figure(app.fig, path)
                finally:
                    app._export_figure_inner = _o7
                assert _vis7 == [False] and _pin7.get_visible(), "釘住的標記：存圖時藏起來、存完還在"
                app.hover.clear_pins()
            return f"畫了 {len(done)} 個功能"
        finally:
            # v2.126.0：關閉的途中（拆畫面要 1～2 秒、中間會處理事件）背景結果不能再處理
            _late26, _dead26 = [], []
            app._on_pending = lambda *a_, **k_: _late26.append(1)
            app._queue.put(("pending", ({"ahead": 1}, False)))
            _bomb26 = tk.Label(root)
            _bomb26.bind("<Destroy>", lambda e: (_dead26.append(app._dead), app._poll_queue(), root.after(20), root.update()))
            _err26 = None
            try:
                app._close()
            except Exception as e_:
                _err26 = e_
            if sys.exc_info()[0] is None and _err26 is None:          # （前面已經有錯時不要蓋掉它）
                assert _dead26 == [True] and _late26 == [], "關閉中的介面不能再處理背景結果"
    def go_timed():
        _lap("開啟軟體、每個分析畫一次")
        try:
            note = go()
            assert not _STABLE["bad"], "圖上方那幾列會一直重排（Mac、慢的電腦會卡死）：" + "；".join(_STABLE["bad"][:4])
            return note
        finally:
            _STABLE["app"] = None
            _lap_end()
    rep.check("軟體視窗：開啟並畫圖", go_timed, also=item_names()[1])


def main(gui=True, log=print, only=None):
    os.environ.setdefault("MPLBACKEND", "Agg")
    if gui:
        from .gui import tkgc
        tkgc.install()                      # 前一個視窗留下的 Tk 變數在背景執行緒被回收時不要一個等 1 秒（v2.165.0 雲端 Windows 3.9 等掉一分多鐘）
    tmp = TMP.mkdtemp(prefix="lta_selftest_")
    old_local = os.environ.get("LOCALAPPDATA")
    tpath = times_path(old_local, "gui" if gui else "nogui")         # 真的資料夾（算預計時間用）
    os.environ["LOCALAPPDATA"] = os.path.join(tmp, "appdata")        # 不動到你自己的設定
    old_net = os.environ.get("YEEP_NETWORK")
    os.environ["YEEP_NETWORK"] = os.path.join(tmp, "appdata", "Yeep", "network.json")   # 離線模式開關也用假的
    os.environ["LTA_SELFTEST"] = "1"            # 軟體不檢查更新、不跳出詢問視窗（避免測試卡住）
    old_gh = os.environ.get("YEEP_NO_GH_TOKEN")
    os.environ["YEEP_NO_GH_TOKEN"] = "1"        # 測試不借用這台電腦的 GitHub 登入（v2.52.0）
    old_hub = os.environ.get("YEEPHUB_STATUS_DIR")
    os.environ["YEEPHUB_STATUS_DIR"] = os.path.join(tmp, "appdata", "Yeep", "status")   # Yeep Hub 卡片的即時數據也寫假的
    # v2.109.0（yeep-core 1.13.0 testguard）：自我測試只能讀寫暫存資料夾裡的收更新紀錄。收更新時這個測試就在真的開發資料夾裡跑，
    # 那裡的 .git/yeep-receive.json 正寫著「正在收」；測試碰到它（或別的軟體的）結果就跟著這台電腦變，雲端又測不出來 → 直接失敗。
    from .core import receivemark as _RM0, testguard as _TG0
    _unguard_recv = _TG0.guard_receivemark(_RM0, hint="收更新的測試請把 root 指到 TMP.mkdtemp 的資料夾")
    # 共用的資料（樣品標籤、Telegram 設定和排隊的訊息）也一樣（yeep-core 1.14.0）：上面已經把 LOCALAPPDATA 指到暫存，
    # 之後有哪一段把它改回真的位置、或繞過它，一叫到就失敗。
    from .core import sampletags as _ST0, telegram as _TGM0
    # 防護一開就抓到的：Mac／Linux 的 Telegram 設定位置不看 LOCALAPPDATA（~/Library/Application Support/Yeep、~/.local/share/Yeep），
    # 測試開的軟體每 5 分鐘那一下會去讀真的排隊訊息。整個自我測試都用暫存的那一份（Windows 本來就在暫存的 LOCALAPPDATA 底下，位置一樣）。
    old_tg = os.environ.get(_TGM0.ENV)
    os.environ[_TGM0.ENV] = os.path.join(tmp, "appdata", "Yeep", "telegram.json")
    _unguard_data = _TG0.guard_shared_data(sampletags=_ST0, telegram=_TGM0)

    def unguard():
        _unguard_recv()
        _unguard_data()
        if old_tg is None:
            os.environ.pop(_TGM0.ENV, None)
        else:
            os.environ[_TGM0.ENV] = old_tg
    if isinstance(only, str):
        only = only.split(",")
    rep = Report(log, only=only)
    hist = {} if rep.only else TT.load_times(tpath)
    TT.reset(_ETA, log, hist)                          # 每一項花多久、預計還要幾分鐘（開視窗那一大項也分段）
    from .core import quiet as _Q0
    _Q0.WATCH = {}                                      # 整個測試裡被忽略的錯誤，最後一起看（check_swallowed）
    t0 = time.time()
    try:
        from . import __version__
        log(f"自我測試 v{__version__}（{TOOL_ROOT}）")
        if not rep.only:                               # v2.156.0：整套跑之前先看電腦現在快不快（只提醒）
            _slow, _note = speed_note(machine_speed(), os.path.join(os.path.dirname(tpath), "selftest_speed.json"))
            if _note:
                log(_note)
        if rep.only:
            log(f"只跑名字含「{'、'.join(rep.only)}」的項目（開發途中用；發佈前一定整套跑）")
        elif hist:
            log(f"上次整套跑了 {TT.fmt_dur(sum(hist.values()))}，跑的時候會寫預計還要多久")
        rep.check("程式檔語法", lambda: None if compileall.compile_dir(
            os.path.join(TOOL_ROOT, "lta"), quiet=1, force=False) else (_ for _ in ()).throw(SyntaxError("有語法錯誤，見上方")))
        pyw = os.path.join(TOOL_ROOT, "LowTempAnalysis.pyw")
        if os.path.exists(pyw):
            rep.check("啟動檔 LowTempAnalysis.pyw", lambda: compile(open(pyw, encoding="utf-8").read(), pyw, "exec") and None)

        def bats():
            bad = []
            for fn in sorted(os.listdir(TOOL_ROOT)):
                if fn.lower().endswith(".bat"):
                    b = open(os.path.join(TOOL_ROOT, fn), "rb").read()
                    if any(c > 127 for c in b):
                        bad.append(f"{fn} 有非英文字元（cmd 會讀錯）")
                    elif b.count(b"\n") != b.count(b"\r\n"):
                        bad.append(f"{fn} 換行不是 CRLF（cmd 可能跳行）")
            assert not bad, "；".join(bad)
            return "全部是 ASCII + CRLF"
        rep.check("bat 檔格式", bats)

        def sig():
            from . import signing
            sk = bytes.fromhex("4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb")
            assert signing.public_key(sk).hex() == "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c"
            assert signing.sign(sk, b"\x72").hex().startswith("92a009a9f0d4cab8720e820b5f642540")
            files = {"a.py": b"print(1)\r\n", "lta/b.py": b"x = 2\n"}
            m, sg = signing.sign_files(files, "1.0", sk)
            pub = signing.public_key(sk)
            ok = dict(files, **{signing.MANIFEST: m, signing.SIGNATURE: sg.encode()})
            signing.verify_files(dict(ok, **{"a.py": b"print(1)\n"}), pub)          # 換行不同不算竄改
            for bad in ({"lta/b.py": b"x = 3\n"}, {"evil.py": b""}):
                try:
                    signing.verify_files(dict(ok, **bad), pub)
                except ValueError:
                    continue
                raise AssertionError(f"竄改沒有被抓到：{list(bad)}")
            try:
                signing.verify_files(ok, signing.public_key(os.urandom(32)))
                raise AssertionError("別的金鑰的簽章被接受了")
            except ValueError:
                pass
            pk = signing.read_public_key(TOOL_ROOT)
            return "Ed25519 正確，竄改會被擋下" + ("；已設定發佈公鑰" if pk else "；還沒有發佈公鑰（第一次發佈時產生）")
        rep.check("更新簽章", sig)

        def ci_gate():
            """發佈前的 GitHub 測試檢查（用假資料，不連網路）：Windows、Mac 全部通過才放行。"""
            import json as _json
            from . import updater as U

            def fake(*jobs):
                return lambda url, timeout=10: _json.dumps({"check_runs": [
                    dict(name=n, status=st, conclusion=c) for n, st, c in jobs]}).encode()
            W, W2, Mc = "Windows · Python 3.13", "Windows · Python 3.11", "Mac · Python 3.12"
            ok, skip = ("completed", "success"), ("completed", "skipped")
            cases = [((W, *ok), (W2, *ok), (Mc, *ok), ("發佈簽章（main）", *skip)), "success",
                     ((W, *ok), (Mc, "completed", "failure")), "failure",
                     ((W, *ok), (Mc, "in_progress", None)), "pending",
                     ((W, *ok), (W2, *ok)), "missing",
                     (), "missing",
                     ((W, *ok), (Mc, "completed", "cancelled")), "failure"]
            for jobs, want in zip(cases[::2], cases[1::2]):
                got = U.ci_report("o/r", "abc1234", fetch=fake(*jobs))[0]
                assert got == want, f"{[j[0] for j in jobs]}：應該是 {want}，結果 {got}"

            def boom(url, timeout=10):
                raise OSError("離線")
            assert U.ci_report("o/r", "abc1234", fetch=boom)[0] == "error"
            seq = iter([fake((W, "queued", None), (Mc, "queued", None)),
                        fake((W, *ok), (Mc, "in_progress", None)), fake((W, *ok), (Mc, *ok))])
            cur = [next(seq)]

            def step(_s):
                cur[0] = next(seq, cur[0])
            st = U.wait_for_ci("o/r", "abc1234", log=lambda *a: None, max_wait=600, poll=1,
                               fetch=lambda u, timeout=10: cur[0](u, timeout), sleep=step)
            assert st == "success", st
            st = U.wait_for_ci("o/r", "abc1234", log=lambda *a: None, max_wait=0, poll=1,
                               fetch=fake((W, "in_progress", None)), sleep=lambda s: None)
            assert st == "pending", st
            # v2.52.0：偶爾讀不到不會馬上放棄（中間讀到一次就重算）；GitHub 查詢次數用完 → 等到恢復
            import urllib.error as _ue
            import email.message as _em

            def limited(url, timeout=10):
                h = _em.Message()
                h["X-RateLimit-Remaining"] = "0"
                h["X-RateLimit-Reset"] = str(int(time.time()) + 120)
                raise _ue.HTTPError(url, 403, "rate limit", h, None)
            assert U.ci_report("o/r", "abc1234", fetch=limited)[0] == "ratelimit"
            seq2 = iter([boom, boom, fake((W, "in_progress", None), (Mc, "queued", None)), boom, boom, limited,
                         fake((W, *ok), (Mc, *ok))])
            cur2, slept, said = [next(seq2)], [], []

            def step2(s):
                slept.append(s)
                cur2[0] = next(seq2, cur2[0])
            st = U.wait_for_ci("o/r", "abc1234", log=said.append, max_wait=600, poll=1,
                               fetch=lambda u, timeout=10: cur2[0](u, timeout), sleep=step2)
            assert st == "success", st
            assert any("查詢次數用完" in str(x) for x in said), said
            assert any(s >= 100 for s in slept), slept                  # 等到恢復（約 2 分鐘）
            st = U.wait_for_ci("o/r", "abc1234", log=lambda *a: None, max_wait=30, poll=1,
                               fetch=limited, sleep=lambda s: None)
            assert st == "ratelimit", st                                 # 等不到恢復：停下來、說幾點再收
            return "沒過、沒跑完、少了 Windows 或 Mac、讀不到結果都不會發佈；查詢次數用完會等到恢復"
        rep.check("發佈前 GitHub 測試把關", ci_gate)

        def sweep_dir():
            """資料清單的掃描方向：單向、來回、多次折返。"""
            import numpy as _np
            from .core.db import sweep_path
            m = 1e-3
            up = _np.linspace(-m, m, 51)
            loop = _np.r_[_np.linspace(0, m, 26), _np.linspace(m, -m, 51)[1:], _np.linspace(-m, 0, 26)[1:]]
            assert sweep_path(up) == [-m, m], sweep_path(up)
            assert len(sweep_path(loop)) == 4 and abs(sweep_path(loop)[1] - m) < 1e-12, sweep_path(loop)
            assert sweep_path(_np.repeat(_np.linspace(0, 0.01, 6), 4)) == [0.0, 0.01]   # 2D 慢軸（重複的點）
            assert sweep_path(_np.r_[up, _np.nan]) == [-m, m]
            from .analysis1d._common import sweep_legs, split_sweep, SWEEP_MODES
            legs = sweep_legs(loop)
            assert [l[2] for l in legs] == [True, False, True], legs
            assert legs[0][1] - 1 == legs[1][0], legs                       # 折返點兩段共用（線是連起來的）
            fx, fy, bx, by = split_sweep(loop, loop * 2, SWEEP_MODES[0])
            assert _np.isnan(fx).sum() == 1 and len(bx) == 51, (len(fx), len(bx))
            assert len(split_sweep(loop, loop, SWEEP_MODES[3])[2]) == 0
            assert sweep_legs(up) == [(0, 51, True)]
            return "−1 → +1、0 → +1 → −1 → 0（來回）、2D 慢軸都判斷正確；去程 / 回程分段正確"
        rep.check("掃描方向判斷", sweep_dir)

        def help_complete():
            """每個分析功能都有「怎麼用」說明卡、每個參數都有提示（新增功能時忘了寫說明會在這裡被擋下）。"""
            from .core.registry import load_analyses
            from . import helptext as H
            reg = load_analyses()
            no_card, no_tip = [], []
            for lst in reg.values():
                for a in lst:
                    f = H.feature(a.name)
                    if not f or not all(f.get(k) for k in ("when", "data", "steps", "read")) or len(f["steps"]) < 2:
                        no_card.append(a.name)
                    no_tip += [f"{a.name} → {p.label}" for p in a.params if not (p.tip or H.tip(a.name, p.key))]
            assert not no_card, f"這些功能沒有完整的說明卡（lta/helptext.py 的 FEATURES）：{no_card}"
            assert not no_tip, f"這些參數沒有提示（P(..., tip=) 或 lta/helptext.py 的 TIPS）：{no_tip[:8]}"
            for name, steps in H.FLOWS.items():
                for title, text, action in steps:
                    if action and action[0] == "feature":
                        assert any(a.name == action[1] for lst in reg.values() for a in lst), f"流程範本「{name}」的功能不存在：{action[1]}"
            fix = H.suggest_fix("電阻 R（直線擬合）vs T", "ValueError: could not convert string to float: 'abc'")
            assert fix and "格式" in fix[0], fix
            assert H.suggest_fix("Ic vs T 擬合（power law / AB / SNS）", "Optimal parameters not found")[0] == "擬合沒有收斂"
            assert H.suggest_fix("曲線（IV / VI）", "SomeError: weird") is None          # 不相關就不亂猜
            assert fix[2] == "bad_param" and H.suggest_fix("x", "需要至少 3 筆")[2] == "select_T"
            n = sum(len(l) for l in reg.values())
            n_p = sum(len(a.params) for l in reg.values() for a in l)
            return f"{n} 個功能都有說明卡、{n_p} 個參數都有提示、{len(H.FLOWS)} 個流程範本"
        rep.check("說明完整", help_complete)

        def perf():
            """效能預算（大的合成資料庫）：之後新功能讓速度變慢超過門檻，這裡會失敗、GitHub 測試不會過、不會發佈。"""
            return perf_check(log)
        rep.check("效能（大資料）", perf)

        def imports():
            import importlib
            import pkgutil
            import lta
            n, skipped = 0, []
            for m in pkgutil.walk_packages(lta.__path__, "lta."):
                if m.name.endswith(("__main__",)):
                    continue
                try:
                    importlib.import_module(m.name)
                except ModuleNotFoundError as e:
                    if e.name != "tkinter":
                        raise
                    skipped.append(m.name)              # 這台電腦沒有 Tk（只會發生在測試環境）
                    continue
                n += 1
            from .core.registry import load_analyses, check_groups
            load_analyses()
            check_groups()
            from .batch.jobs import load_all
            return f"{n} 個模組、{len(load_all())} 種批次分析" + (f"（沒有 Tk，略過 {len(skipped)} 個介面模組）" if skipped else "")
        if not rep.check("載入所有模組", imports, always=True):
            return False
        from matplotlib import use
        use("Agg")
        from .gui import theme as T
        T.apply_mpl_style()
        db_path = os.path.join(tmp, "selftest.db")
        runs = {}
        rep.check("產生測試資料", lambda: runs.update(make_db(db_path)) or f"{sum(map(len, runs.values()))} 筆 run",
                  always=True)
        from .core.db import QDB
        db = QDB(db_path)

        def detect():
            info = {r.run_id: r for r in db.runs()}
            assert info[runs["iv"][0]].mode == "current_bias", info[runs["iv"][0]].mode
            assert info[runs["vi"][0]].mode == "voltage_bias", info[runs["vi"][0]].mode
            assert info[runs["map"][0]].is_2d
            assert info[runs["map"][0]].condition == "field", info[runs["map"][0]].condition
            assert info[runs["gate"][0]].condition == "gate", info[runs["gate"][0]].condition
            assert info[runs["iv"][0]].condition == "none"
            m = db.load(runs["gate"][0]).map2d()
            assert m.z.name == "meas_voltage_K2" and m.z.values.shape == (61, 121), (m.z.name, m.z.values.shape)
            assert abs(info[runs["iv"][0]].T_K - 1.6) < 1e-9
            return "量測模式、溫度、2D 判斷正確"
        rep.check("讀取資料庫", detect)
        run_analyses(db, runs, rep)
        rep.check("📜 複製成 Python 程式碼：lta.api 畫出和介面一樣的圖", lambda: check_api_codegen(db_path, runs))
        rep.check("FFT／直方圖、範本總表、冷凍機 log、範圍快取、互動 HTML", check_v276_tools)
        rep.check("範本的程式碼、歷史圖存檔、樣品標籤、HTML 下載 CSV", lambda: check_v278_tools(db_path, runs))
        rep.check("圖例隱藏：點跟著線藏、存圖的圖例只留看得到的", check_legend_hide)
        rep.check("圖例位置：窄的圖放下面、設定可以固定", check_legend_below)
        rep.check("3D 瀑布圖：窄的圖區上下排、標籤不超出", check_waterfall_narrow)
        rep.check("效能紀錄：一週最慢 5 件事、不算選檔時間、啟動各步驟", check_perf_week)
        rep.check("批次：沒過的項目記下來、只重跑沒過的", check_batch_failed)
        rep.check("圖的標題：大標題已經有的不重複寫在子圖", check_dup_titles)
        rep.check("找 B₀ 是附加功能：預設看原始的磁場", check_b0_optional)
        rep.check("原始資料模式：處理一次先關掉、圖上的處理標籤", check_raw_mode)
        rep.check("外觀效果：漸層、圓角、動態島的字", check_fx)
        rep.check("美術：圖示、配色對比、標題列的干涉紋", check_look)
        rep.check("峰的半高寬：對照真值、± 誤差、量測間隔的限制", check_peak_width)
        rep.check("Ctrl+K 找過的紀錄", check_find_log)
        rep.check("排版：圖例擋到資料就移到圖下面", check_tidy_legends)
        rep.check("排版：視窗窄時圖裡面的圖例不擠扁圖", check_narrow_legend)
        rep.check("外觀第二批：簡潔樣式、字級；驗證案例表", check_v2116)
        rep.check("被忽略的錯誤記下來、啟動不載入 scipy", check_quiet)
        rep.check("資料處理：和另一筆 run 相減 / 相除（參考 run）", check_ref_run)
        rep.check("簡報籃：投影片小字寫 run、溫度、處理", check_basket_subline)
        rep.check("數值表：排序、格式、複製", check_value_table)
        rep.check("擬合結果統一格式：± 誤差對照實際散佈、提醒、殘差小圖", check_fit_report)
        rep.check("T_c：溫度有重複值、停在一個溫度、300 K 降溫；遷移率誤差；平滑過的提醒", check_tc_robust)
        rep.check("多張圖：每個功能的每一張都摺疊一次，收得乾淨、共用的還在", lambda: check_panel_hide(db, runs))
        rep.check("中性點（R vs Vg）、台階位置：對照已知答案", check_neutrality)
        rep.check("切換電流：門檻用不了時自動改用斜率、ΔIc 不到一格不畫", check_auto_slope)
        rep.check("起始頁的範例、單色圖示、配色", check_startpage)
        rep.check("開啟舊檔（最近 10 個、位置）、量過的 notebook、左欄圖示名稱", check_recent_files)
        rep.check("振盪週期 ΔB（Fraunhofer、SQUID、色圖）、SdH 頻率：對照已知答案", check_osc_period)
        rep.check("白話說明：每個功能一句話、符號解釋、平常講的話找得到", check_plain_words)
        rep.check("小電流的樣品：預設值自動配合、Ic vs T 直接從 I–V 找（對照已知答案）", check_small_samples)
        rep.check("自動找轉折線：1–3 個轉變、nA 到 mA（對照已知答案）", check_auto_lines)
        rep.check("對齊超導平台（DC drift）、手動平移、頂到上限", check_plateau_align)
        rep.check("打 run 編號選資料、圖上數據變成表、一鍵處理的順序、電壓上限提醒", check_pick_and_table)
        rep.check("⌫ 修 noise：平滑、直線補、接回去（對照已知答案）", check_repair_truth)
        rep.check("⌫ 修 noise：修原始資料所有功能都跟著變、放回一模一樣、存取", lambda: check_repair(db, runs))
        rep.check("擬合不用平滑過、直線補的點（± 誤差對照已知答案）", lambda: check_fit_skips_fixed(db, runs))
        rep.check("霍爾斜率和誤差：混 R_xx、不等距、漂移、零點差（對照已知答案）", check_hall_truth)
        rep.check("描出 Ic 邊界：電流點很密、雜訊大（對照已知答案）", check_edges_truth)
        rep.check("Landau fan：從谷的位置找 C 和 V₀（對照已知答案）", check_landau_fit)
        rep.check("FET：Vth、gm、SS、on/off 對照已知答案（有雜訊）", check_fet_truth)
        rep.check("Ic vs T 擬合：mA、μA、nA 的樣品都算得對", check_ic_T_scale)
        rep.check("磁場軸平移：文字結果寫原本和平移後的原點", lambda: check_origin_note(db, runs))
        rep.check("🔌 指定通道：別的名稱和單位存的資料，指定後讀出來一模一樣", check_channels)
        rep.check("第一印象：README 的圖和連結、範例資料每個功能都畫得出來", check_first_look)
        rep.check("擬合參數對溫度、閘極：參數、橫軸、缺值、誤差棒", check_fit_plot)
        rep.check("自我測試沒有直接叫會跳出選單的函式", check_no_popup_in_tests)
        rep.check("效能紀錄：畫面卡住時記下停在哪", check_stall_where)
        rep.check("Ctrl+K 太長的列只放前半段", check_palette_rows)
        rep.check("按鈕樣式統一：每個按鈕都有指定樣式", check_button_styles)
        rep.check("v2.80.0 數字寫法（1n、1 nA）、結果卡表格", check_v280_parse)
        rep.check("v2.81.0 霍爾、SdH、過剩電流、T_c、遲滯、扣平面、體檢", check_v281_physics)
        rep.check("v2.82.0 製程紀錄、第幾次降溫、Telegram 附圖、簡報籃", check_v282_integration)
        rep.check("v2.83.0 單色圖示、深色模式存白底、一鍵樣式、色盲配色", check_v283_look)
        rep.check("v2.84.0 成果庫、論文圖板、設定包、色圖上限、data_version", check_v284_store)
        rep.check("v2.85.0 一行文字、Ic·R_N vs Vg、設定包不帶資料庫路徑", check_v285_compact)
        rep.check("Dynes–Fulton：由合成的 Fraunhofer 反推 J(x)", check_dynes_fulton)
        rep.check("Fraunhofer sinc 擬合：找回 ΔB、B₀、有效面積", check_fraunhofer)
        rep.check("斜率法切換電流（μV / nA 小訊號）＋ 多筆 Ic(B) 疊圖", check_ic_slope_method)
        rep.check("切換電流：門檻設太高的提醒和建議的門檻（對照已知答案）", check_threshold_too_high)
        rep.check("閘極換算：n、μ、量子電容、雙閘極 D、中性點", check_gate_conversion)
        rep.check("lock-in 訊號（dV/dI，已經微分過一次）", check_lockin)
        rep.check("lock-in 三張、交流激發自動找（appl_current_AC、lockin_1e-9）", check_lockin3)
        rep.check("微分 dV/dI 對 V（MAR 隨溫度）", check_dvdi_vs_v)
        rep.check("dV/dI ÷ R_N、隨溫度小圖（Ic、R_N、MAR + BCS）", check_norm_vs_T)
        rep.check("跳點：記在那一筆資料上、所有功能都拿掉（⌫ 修 noise）、同一組的所有溫度", check_spikes)
        rep.check("曲線：選到還沒有資料點的 run（正在量）不出錯", check_empty_run)
        rep.check("轉折點：從 X = 0 往外第一個斜率改變量最大的點（對照已知答案）", check_kink)
        rep.check("再處理：再微分 / 取 log / 絕對值 / 平滑（對照已知答案）", check_postproc)
        rep.check("再處理：上下掃比較、降溫曲線（來回掃、R(T)）", check_postproc_sweeps)
        rep.check("畫哪一邊的電流：自動看哪一邊隨磁場有變化", check_which_side)
        rep.check("兩邊對不對稱、Ic 平的那邊提示、1D 溫度系列畫哪一邊", check_side_symmetry)
        rep.check("Ic 的電壓門檻自動定、不可信的結果卡標出來", check_auto_threshold)
        rep.check("圓的轉折：扣掉熱擾動的 Ic（已知答案）", check_rounded_ic)
        rep.check("正負對折：I < 0 翻過來和 I > 0 疊在一起（已知答案）", check_mirror)
        rep.check("正負對折 2D：0 → +I、0 → −I 兩張比（已知答案）", check_mirror2d)
        rep.check("描出隨磁場變的 Ic：正負疊在一起、兩種描法（已知答案）", check_ic_trace)
        rep.check("名稱裡的磁場自成一欄、描述可以省略", check_field_column)
        rep.check("每個功能都寫了可能看到的物理", check_physics_notes)
        rep.check("log₁₀ 永遠最後取（每個功能：先微分再 log、不會出現 dlog）", check_log_last)
        rep.check("座標軸：每個功能的名稱、單位和已知答案比（二次微分、lock-in、平移）", check_axes_truth)
        rep.check("資料很多筆：正在量的時候清單、資料都只讀新的（和整個重讀一樣）", check_db_incremental)
        rep.check("整套測試開始前先看電腦現在快不快（只提醒）", check_speed_note)
        rep.check("電壓單位（nV／μV／mV／V）：量到的電壓換、閘極照自動", check_volt_unit)
        rep.check("lock-in dV/dI 再對 I 微分（d²V/dI²、log）", check_lockin_d2)
        rep.check("疊圖：原始的微分整條看得到、曲線放下面；平滑自己選；電壓跳躍", check_twin_smooth)
        rep.check("雙閘極電荷中性線：原點、斜率 → hBN 厚度", check_cnp_line)
        rep.check("中性線彎曲、R(D) 對稱找 D = 0、R vs Vg 多筆 → 斜率", check_cnp_shapes)
        rep.check("搜尋框條件（BG=-20..20、T=1..2）", check_runfilter)
        rep.check("中文換行：英文字和數字不切開、標點不在行首、最後一行不落單", check_textfit)
        rep.check("一個資料庫好幾個樣品：依描述裡的接點分", check_devices)
        rep.check("深色版面：每個功能的線、點、字都看得到；存圖是原本的顏色", check_dark_marks)
        if gui:
            rep.check("背景執行緒回收 Tk 變數不會互等卡死、計時器不會叫錯人", check_tkgc)
        rep.check("找 B₀：門檻用不了時自動改用斜率法（μV 訊號、背景電阻）", check_b0_fallback)
        rep.check("門檻法扣背景 V = R·I、lock-in 單邊電流標 I_ac", check_bg_and_iac)
        rep.check("扣背景用在色圖 / 切線 / 多筆 Ic(B) / Ic vs Vg，可以隱藏", check_bg_everywhere)
        rep.check("磁場單位（nT／μT／mT／T）：所有圖和 run 清單照它", check_field_unit)
        rep.check("扣背景比較模式、背景電阻 R(B)、隱藏少用的選項", check_bg_compare_R)
        rep.check("開 .db 的點數不掃整張表（max(rowid)）", lambda: check_point_counts(db_path))
        rep.check("批次圖檔預設 png（選過的格式照舊）", lambda: check_fig_format(db_path))
        rep.check("整合準備：GUID、命令列開 run、鎖住重試、identity.json、結果檔 schema 2、發佈前檢查",
                  lambda: check_integration_prep(db_path))
        rep.check("yeep:// 連結（解析、轉送、Windows 登錄）與開啟結果檔", lambda: check_yeep_and_reopen(db_path))
        rep.check("Telegram 通知（假的 Telegram 回應，不連網路）", check_telegram)
        rep.check("沒有網路時：狀態列說「離線中」、網路回來自動再檢查（不連網路）", check_offline)
        rep.check("待同步摘要（yeep-core）、說明對照介面", check_sharedqueue)
        rep.check("標籤數學式寫錯也畫得出來、啟動順序（工作列圖示開得起來）", check_mathsafe)
        rep.check("從 yeep-core 複製來的檔沒被直接改（_yeep_core.json）", check_yeep_core)
        rep.check("暫存資料用完就刪（core/tmpfiles）", check_tmpfiles)
        rep.check("外部擴充資料夾（自動更新不會蓋掉）", check_plugins)
        rep.check("使用者資料夾只有一個位置（Mac 統一、舊的搬過來）", check_user_paths)
        rep.check("自我測試本身：只跑某幾項、預計時間、最慢的 5 項", check_report_timing)
        rep.check("看大小再清：暫存、超過 90 天的錯誤紀錄和舊備份（列出來自己勾）", check_housekeep)
        rep.check("可疊的資料處理（平滑 → 背景相減 → 微分 → log）", check_pipeline)
        rep.check("資料庫單位帶前綴（nA、μV）：換成 SI，軸和微分才對", check_prefixed_units)
        rep.check("量測時的儀器設定（snapshot：讀、攤平、比較）", lambda: check_snapshot(db_path))
        rep.check("樣品的 holder（平行板 / 垂直板）決定 B⊥、B∥x、B∥y、B∥z", check_holder)
        rep.check("磁場方向並排：切線、(B − B₀)/B_c、同一個範圍；批次的方向總表", lambda: check_field_dirs(db_path))
        rep.check("❔ 怎麼做：照目前的功能推薦（Ic vs B 先列 B₀、門檻）", check_howto_related)
        rep.check("功能地圖：按鈕、選單、參數都記在哪一區（盤點表）", check_where)
        rep.check("量測中：已量多久、還要多久、幾點量完", check_eta)
        rep.check("干涉圖案：描出 I>0 / I<0 的 Ic 邊界、疊圖比較不同 Vg、批次", lambda: check_ic_edges(db_path))
        rep.check("功能整理：分組、共用找 Ic（含描邊）、舊參數名字、下一步", check_organize)
        rep.check("第四批：前處理步驟（背景相減、線性化）、結果檔記組合", check_batch4)
        rep.check("AI 連線：MCP 伺服器（python -m lta mcp）", check_mcp_stdio)
        from .measure import selftest as MS                  # v2.88.0：🔬 量測（模擬儀器、合成資料）
        MS.register(rep, gui=gui)
        run_batch(db_path, runs, rep, tmp)

        def report():
            from . import bugreport
            import zipfile
            path, files = bugreport.make_report(os.path.join(tmp, "report.zip"), extra={"測試": "selftest"})
            names = zipfile.ZipFile(path).namelist()
            assert "環境資訊.txt" in names, names
            return f"{len(names)} 個檔案"
        rep.check("打包錯誤記錄", report)
        if gui:
            run_gui(db_path, runs, rep, out=tmp)
            run_gui_many(rep)
            run_gui_looks(rep)
            run_startup(db_path, runs, rep, tmp)
    finally:
        os.environ.pop("LTA_SELFTEST", None)
        if old_gh is None:
            os.environ.pop("YEEP_NO_GH_TOKEN", None)
        else:
            os.environ["YEEP_NO_GH_TOKEN"] = old_gh
        unguard()                                # 軟體裡按「自我測試」跑的：跑完要換回來，不然之後真的收更新會被擋
        if old_hub is None:
            os.environ.pop("YEEPHUB_STATUS_DIR", None)
        else:
            os.environ["YEEPHUB_STATUS_DIR"] = old_hub
        if old_local is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = old_local
        if old_net is None:
            os.environ.pop("YEEP_NETWORK", None)
        else:
            os.environ["YEEP_NETWORK"] = old_net
        shutil.rmtree(tmp, ignore_errors=True)

    def temp_gone():
        late = len(TMP.tracked())                      # 測試本身沒刪、留給最後清理的
        left = TMP.cleanup()
        for _k in range(6):                            # Windows：剛關掉的檔案（防毒掃描、還沒被回收的物件）晚一點才放開
            if not left:
                break
            import gc
            gc.collect()
            time.sleep(0.5)
            left = TMP.cleanup()
        if left:
            files = []
            for d_ in left:
                for dp, _dn, fs in os.walk(d_):
                    files += [os.path.relpath(os.path.join(dp, f_), d_) for f_ in fs]
            raise AssertionError(f"測試的暫存資料刪不掉（檔案還開著？）：{left}；裡面還有：{files[:20]}")
        old_n = TMP.sweep_old("lta_")                        # 以前的測試 / 當掉留下、超過兩天的 lta_* 殘留也一起清
        return ("這次測試建的暫存資料夾都刪掉了，沒有留在電腦上" + (f"（{late} 個由最後的清理刪掉）" if late else "")
                + (f"；另外清掉 {old_n} 個以前留下的殘留" if old_n else ""))
    rep.check("測試的暫存資料用完都刪掉", temp_gone)
    rep.check("沒有被忽略的錯誤（功能其實沒作用）", lambda: check_swallowed(log), always=True)
    _Q0.WATCH = None
    rep.summary()
    if not rep.only and not rep.fails and _ETA["rec"]:  # 整套跑完、全過才記時間（下次算「預計還要幾分鐘」）
        from . import __version__ as _v
        TT.save_times(tpath, _ETA["rec"], _v)
    _ETA["on"] = False
    if rep.fails:
        log(f"\n✗ 自我測試失敗：{len(rep.fails)} 項（{time.time() - t0:.0f} s）")
        for name, tb in rep.fails:
            log(f"\n--- {name} ---\n{tb.strip()[-1500:]}")
        return False
    log(f"\n✓ 自我測試全部通過（{time.time() - t0:.0f} s）")
    return True


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
