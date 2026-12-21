"""把量到的點寫進 qcodes 格式的 .db（v2.89.0）。

- **真實模式**：`QcodesWriter`，用 qcodes 自己的 Measurement（和實驗室 notebook 的 do1d 一樣的 .db 結構，plottr、notebook、
  LowTempAnalysis 都讀得到）。只在量測電腦的 qcodes 環境跑。
- **模擬模式**：`SimWriter`，沒有 qcodes 也能寫：只寫 LowTempAnalysis 讀得懂的幾個表（同 `lta/selftest.make_db`）。
  **只寫模擬用的 .db**：遇到 qcodes 建的 .db（有 layouts 表）一律不寫，免得把實驗室的資料庫弄壞。
- 檔名照實驗室 `init_database.py` 的規則：放在樣品資料夾（notebook 的資料夾），`<資料夾名稱>_<YYYY-MM-DD>_NN.db`；
  預設接著用資料夾裡最新的那個 .db（notebook 的 reuse），要的話開新的（NN 往上加）。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import time
import uuid

SIM_TAG = "lta_measure_sim"


class WriterError(RuntimeError):
    pass


def latest_db(folder):
    """資料夾裡（含子資料夾，同 init_database.py 的 os.walk）路徑排序最後的 .db；沒有 → None。"""
    found = []
    for base, _dirs, files in os.walk(folder):
        found += [os.path.join(base, f) for f in files if f.lower().endswith(".db")]
    return sorted(found)[-1] if found else None


def new_db_path(folder, today=None):
    """<資料夾名稱>_<日期>_NN.db：NN 從 01 開始，已經有的往上加。"""
    name = os.path.basename(os.path.normpath(folder)) or "measure"
    today = today or time.strftime("%Y-%m-%d")
    pat = re.compile(re.escape(f"{name}_{today}_") + r"(\d+)\.db$", re.I)
    used = [int(m.group(1)) for f in (os.listdir(folder) if os.path.isdir(folder) else []) for m in [pat.match(f)] if m]
    return os.path.join(folder, f"{name}_{today}_{(max(used) + 1 if used else 1):02d}.db")


def pick_db(folder, new=False, today=None):
    if not folder:
        raise WriterError("還沒選樣品資料夾（.db 要放哪）")
    os.makedirs(folder, exist_ok=True)
    if not new:
        got = latest_db(folder)
        if got:
            return got
    return new_db_path(folder, today)


def make(mode, path, params, name, exp_name, meta=None, station=None):
    """params = [(db 名稱, 單位, [依賴的 db 名稱]…)]，第一個是掃描軸。"""
    if mode == "sim":
        return SimWriter(path, params, name, exp_name, meta)
    return QcodesWriter(path, params, name, exp_name, meta, station)


# ---------------------------------------------------------------------------
class SimWriter:
    def __init__(self, path, params, name, exp_name, meta=None):
        self.path, self.params = path, params
        self.cols = [p[0] for p in params]
        new = not os.path.exists(path)
        self.con = sqlite3.connect(path, timeout=10, check_same_thread=False)
        tables = {r[0] for r in self.con.execute("select name from sqlite_master where type='table'")}
        if not new and ("layouts" in tables or SIM_TAG not in tables):
            self.con.close()
            raise WriterError(f"{os.path.basename(path)} 是 qcodes 建的資料庫（或不是模擬用的）：模擬模式不寫進去，"
                              "請選別的資料夾或「開新的 .db」")
        if new:
            self.con.executescript(f"""
                create table {SIM_TAG} (note TEXT);
                create table experiments (exp_id INTEGER PRIMARY KEY, name TEXT, sample_name TEXT, start_time INTEGER,
                                          end_time INTEGER, run_counter INTEGER, format_string TEXT);
                create table runs (run_id INTEGER PRIMARY KEY, exp_id INTEGER, name TEXT, result_table_name TEXT,
                                   result_counter INTEGER, run_timestamp INTEGER, completed_timestamp INTEGER,
                                   is_completed BOOL, parameters TEXT, guid TEXT, run_description TEXT,
                                   snapshot TEXT, captured_run_id INTEGER, captured_counter INTEGER,
                                   parent_datasets TEXT);
            """)
            self.con.execute(f"insert into {SIM_TAG} (note) values (?)", ("LowTempAnalysis 量測的模擬資料（不是真的量測）",))
        cur = self.con.execute("insert into experiments (name, sample_name, start_time, run_counter, format_string) "
                               "values (?, ?, ?, 1, '{}-{}-{}')", (exp_name, name, time.time()))
        exp_id = cur.lastrowid
        self.run_id = (self.con.execute("select max(run_id) from runs").fetchone()[0] or 0) + 1
        self.table = f"results-{self.run_id}-1"
        desc = {"version": 3, "interdependencies": {"paramspecs": [
            {"name": n, "paramtype": "numeric", "label": n, "unit": u, "inferred_from": [], "depends_on": list(d)}
            for n, u, d in params]}}
        self.con.execute(f'create table "{self.table}" (id INTEGER PRIMARY KEY, '
                         + ", ".join(f'"{c}" numeric' for c in self.cols) + ")")
        snap = json.dumps({"station": {}, "lta_measure": meta or {}}, ensure_ascii=False)
        self.con.execute("insert into runs (run_id, exp_id, name, result_table_name, result_counter, run_timestamp, "
                         "is_completed, parameters, run_description, guid, captured_run_id, captured_counter, snapshot) "
                         "values (?,?,?,?,0,?,0,?,?,?,?,?,?)",
                         (self.run_id, exp_id, "results", self.table, time.time(), ",".join(self.cols), json.dumps(desc),
                          str(uuid.uuid4()), self.run_id, self.run_id, snap))
        self.con.commit()
        self.n = 0

    def add(self, row):
        """row = {db 名稱: 值}；每一點馬上寫進去（量測中 LowTempAnalysis 就看得到）。"""
        vals = [None if row.get(c) is None else float(row[c]) for c in self.cols]
        self.con.execute(f'insert into "{self.table}" ({", ".join(chr(34) + c + chr(34) for c in self.cols)}) '
                         f'values ({", ".join("?" * len(self.cols))})', vals)
        self.n += 1
        self.con.execute("update runs set result_counter = ? where run_id = ?", (self.n, self.run_id))
        self.con.commit()

    def finish(self):
        self.con.execute("update runs set is_completed = 1, completed_timestamp = ? where run_id = ?",
                         (time.time(), self.run_id))
        self.con.commit()
        self.con.close()


# ---------------------------------------------------------------------------
class QcodesWriter:
    """qcodes 的 Measurement：在背景執行緒裡一點一點 add_result，最後 flush。"""

    def __init__(self, path, params, name, exp_name, meta=None, station=None):
        try:
            from qcodes import initialise_or_create_database_at, load_or_create_experiment
            from qcodes.dataset.measurements import Measurement
        except ImportError as e:
            raise WriterError(f"這個 Python 沒有 qcodes，真實模式寫不了 .db（{e}）")
        initialise_or_create_database_at(path)
        exp = load_or_create_experiment(experiment_name=exp_name, sample_name=name)
        meas = Measurement(exp=exp, station=station, name="results")
        first = params[0][0]
        for n, u, deps in params:
            meas.register_custom_parameter(n, label=n, unit=u, setpoints=tuple(deps) if deps else None)
        self.path, self.params = path, params
        self._ctx = meas.run(write_in_background=False)
        self.saver = self._ctx.__enter__()
        self.run_id = self.saver.run_id
        self.first = first
        if meta:
            try:
                self.saver.dataset.add_metadata("lta_measure", json.dumps(meta, ensure_ascii=False))
            except Exception:
                pass
        self.n = 0

    def add(self, row):
        self.saver.add_result(*[(n, row.get(n)) for n, _u, _d in self.params if row.get(n) is not None])
        self.n += 1
        if self.n % 20 == 0:
            self.saver.flush_data_to_database()

    def finish(self):
        self._ctx.__exit__(None, None, None)
