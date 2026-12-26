"""資料很多筆時的效能（v2.165.0，使用者 2026-12-26：「現在的 data 已經到 400 多筆，這時候軟體會卡頓」）：
python -m lta perf --runs 400 [--size 1600x900] [--lite 開|關]

自己做一個 qcodes 格式的合成資料庫（七成 1D、兩成 2D 色圖、每筆都帶儀器設定快照），照平常的用法操作一遍，記兩個數字：
  時間    從按下去到畫面穩定
  停住    這段時間裡畫面「完全沒反應」最久的一次（主執行緒一次做太久；這才是卡頓的感覺，超過 0.1 秒就感覺得到）
只用合成資料，不會碰到使用者的資料；做完就刪掉。
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time

import numpy as np

from .core import tmpfiles as TMP
from .core.quiet import swallowed as _swallowed

DAY = 86400.0


def _snapshot(k, kb):
    """qcodes 的儀器設定快照：真的一筆常常有幾十～幾百 KB（每台儀器的每個參數都存）。"""
    from .core import snapshot as SNP
    snap = SNP.fake(k)
    pad = {f"p{j:04d}": {"value": round(j * 0.37 + k, 4), "ts": "2026-12-15 10:00:00", "raw_value": j, "unit": "V", "label": f"demo parameter {j}",
                         "inter_delay": 0, "post_delay": 0, "vals": "<Numbers>"} for j in range(int(kb * 6))}
    snap["station"]["instruments"]["demo_rack"] = {"__class__": "demo.Rack", "parameters": pad}
    return SNP.dumps(snap)


class ManyDB:
    """一直可以往後加 run 的合成資料庫（也用來模擬「正在量、一直有新的一筆」）。"""

    def __init__(self, path, seed=0, snap_kb=60, points=801, shape=(101, 401), days=12, total=400):
        from . import selftest as S
        self.path, self.S = path, S
        self.rng = np.random.default_rng(seed)
        self.snap_kb, self.points, self.shape = snap_kb, points, shape
        self.t0 = time.time() - days * DAY
        self.step = days * DAY / max(total, 1)
        self.n = 0
        con = sqlite3.connect(path)
        con.executescript("""
            create table experiments (exp_id INTEGER PRIMARY KEY, name TEXT, sample_name TEXT, start_time INTEGER,
                                      end_time INTEGER, run_counter INTEGER, format_string TEXT);
            create table runs (run_id INTEGER PRIMARY KEY, exp_id INTEGER, name TEXT, result_table_name TEXT,
                               result_counter INTEGER, run_timestamp INTEGER, completed_timestamp INTEGER,
                               is_completed BOOL, parameters TEXT, guid TEXT, run_description TEXT,
                               snapshot TEXT, captured_run_id INTEGER, captured_counter INTEGER,
                               parent_datasets TEXT);
        """)
        con.commit()
        con.close()
        nb, ni = shape
        B, I = np.linspace(-0.01, 0.01, nb), np.linspace(-1.5e-3, 1.5e-3, ni)
        self.BB, self.II = np.meshgrid(B, I, indexing="ij")
        ic = 1.2e-3 * np.abs(np.sinc(self.BB / 0.006)) + 0.1e-3
        self.VV = np.where(np.abs(self.II) < ic, 0.0, np.sign(self.II) * (1e-3 + 2.0 * (np.abs(self.II) - ic)))
        self._snap = _snapshot(1, snap_kb)

    def _add(self, con, kind, sample, specs, columns, data, done=True):
        self.n += 1
        rid = self.n
        con.execute("insert into experiments (exp_id, name, sample_name, run_counter, format_string) values (?, ?, ?, 1, '{}-{}-{}')",
                    (rid, kind, sample))
        table = f"results-{rid}-1"
        desc = {"version": 3, "interdependencies": {"paramspecs": [
            {"name": n, "paramtype": "numeric", "label": n, "unit": u, "inferred_from": [], "depends_on": d} for n, u, d in specs]}}
        con.execute(f'create table "{table}" (id INTEGER PRIMARY KEY, ' + ", ".join(f'"{c}" numeric' for c in columns) + ")")
        con.executemany(f'insert into "{table}" ({", ".join(chr(34) + c + chr(34) for c in columns)}) values ({", ".join("?" * len(columns))})',
                        map(tuple, np.asarray(data, float).tolist()))
        t = self.t0 + self.step * rid
        con.execute("insert into runs (run_id, exp_id, name, result_table_name, result_counter, run_timestamp, completed_timestamp, "
                    "is_completed, parameters, run_description, guid, captured_run_id, captured_counter, snapshot) values (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (rid, rid, "results", table, len(data), t, t + 30 if done else None, int(done), ",".join(columns), json.dumps(desc),
                     self.S.fake_guid(self.path, rid), rid, rid, self._snap))
        return rid

    def add(self, count=1, con=None):
        """再加 count 筆（種類輪流：10 筆裡 7 筆 IV、2 張磁場色圖、1 筆 2 點 VI）。"""
        own = con is None
        con = con or sqlite3.connect(self.path)
        try:
            for _ in range(count):
                k = self.n + 1
                T = round(1.6 + 0.05 * (k % 40), 2)
                c = ("I+_1, V+_2, V-_3, I-_4", "I+_5, V+_6, V-_7, I-_8", "I+_1, V+_9, V-_10, I-_4")[(k // 30) % 3]
                if k % 10 in (4, 8):
                    self._add(con, "IV vs By", f"IV_vs_By_{c}, T_{T}K",
                              [("y_field", "T", []), ("appl_current", "A", []), ("meas_voltage_K2", "V", ["y_field", "appl_current"])],
                              ["y_field", "appl_current", "meas_voltage_K2"],
                              np.column_stack([self.BB.ravel(), self.II.ravel(), self.VV.ravel() + self.rng.normal(0, 1e-7, self.VV.size)]))
                elif k % 10 == 0:
                    V = np.linspace(-5e-3, 5e-3, 201)
                    self._add(con, "VI", f"VI_I_20, V_46, T_{T}K", [("appl_voltage", "V", []), ("meas_current", "A", ["appl_voltage"])],
                              ["appl_voltage", "meas_current"], np.column_stack([V, V / 2000 + self.rng.normal(0, 1e-9, V.size)]))
                else:
                    I, V = self.S.iv_curve(min(T, 3.4), self.rng, n=self.points)
                    extra = f", By={(k % 7) * 5}mT" if k % 3 == 0 else ""
                    self._add(con, "IV", f"IV_{c}, T_{T}K{extra}", [("appl_current", "A", []), ("meas_voltage_K2", "V", ["appl_current"])],
                              ["appl_current", "meas_voltage_K2"], np.column_stack([I, V]))
            con.commit()
        finally:
            if own:
                con.close()
        return self.n

    def start_map(self, shape=(201, 801), lines=60, T=1.5):
        """開始量一張大的 2D（還沒量完，先有 lines 條）；之後 grow_map(幾條) 一直往後加。"""
        nb, ni = shape
        B, I = np.linspace(-0.01, 0.01, nb), np.linspace(-1.5e-3, 1.5e-3, ni)
        BB, II = np.meshgrid(B, I, indexing="ij")
        ic = 1.2e-3 * np.abs(np.sinc(BB / 0.006)) + 0.1e-3
        VV = np.where(np.abs(II) < ic, 0.0, np.sign(II) * (1e-3 + 2.0 * (np.abs(II) - ic))) + self.rng.normal(0, 1e-7, BB.shape)
        self._map, self._line = np.stack([BB, II, VV], axis=-1), lines
        con = sqlite3.connect(self.path)
        try:
            cols = ["y_field", "appl_current", "meas_voltage_K2"]
            self._add(con, "IV vs By", f"IV_vs_By_I+_1, V+_2, V-_3, I-_4, T_{T}K",
                      [("y_field", "T", []), ("appl_current", "A", []), ("meas_voltage_K2", "V", ["y_field", "appl_current"])],
                      cols, self._map[:lines].reshape(-1, 3), done=False)
            con.execute("update runs set run_timestamp = ? where run_id = ?", (time.time() - 60, self.n))
            con.commit()
        finally:
            con.close()
        return self.n

    def grow_map(self, lines=2):
        a, self._line = self._line, min(self._line + lines, len(self._map))
        con = sqlite3.connect(self.path)
        try:
            con.executemany(f'insert into "results-{self.n}-1" ("y_field", "appl_current", "meas_voltage_K2") values (?, ?, ?)',
                            map(tuple, self._map[a:self._line].reshape(-1, 3).tolist()))
            con.commit()
        finally:
            con.close()

    def grow(self, points=40):
        """最後一筆再多幾個點（量到一半）。"""
        con = sqlite3.connect(self.path)
        try:
            t = f"results-{self.n}-1"
            cols = [c[1] for c in con.execute(f'pragma table_info("{t}")') if c[1] != "id"]
            con.executemany(f'insert into "{t}" ({", ".join(chr(34) + c + chr(34) for c in cols)}) values ({", ".join("?" * len(cols))})',
                            [tuple(1e-3 + 1e-6 * k + j * 1e-7 for j in range(len(cols))) for k in range(points)])
            con.commit()
        finally:
            con.close()


class Sampler(threading.Thread):
    """每 2 毫秒看一次主執行緒在做什麼（只記這個軟體自己的函式）：知道畫面停住時時間花在哪。"""

    def __init__(self):
        super().__init__(daemon=True)
        self.main, self.on, self.hits, self.leaf = threading.get_ident(), False, {}, {}
        self.dead = False

    def run(self):
        import sys
        while not self.dead:
            time.sleep(0.002)
            if not self.on:
                continue
            f, seen, first = sys._current_frames().get(self.main), set(), True
            while f is not None:
                c = f.f_code
                if (os.sep + "lta" + os.sep) in c.co_filename and "perf_many" not in c.co_filename:
                    k = f"{os.path.basename(c.co_filename)}:{c.co_name}"
                    if k not in seen:
                        seen.add(k)
                        self.hits[k] = self.hits.get(k, 0) + 1
                        if first:
                            self.leaf[k] = self.leaf.get(k, 0) + 1
                            first = False
                f = f.f_back

    def take(self):
        a, b, self.hits, self.leaf = self.hits, self.leaf, {}, {}
        return a, b


class Watch:
    """跑主迴圈，記每一圈花多久（最久的那一圈 = 畫面停住多久）。"""

    LAG = 0.05

    def __init__(self, root, app, sample=False):
        self.root, self.app, self.rows = root, app, []
        self.worst = self.lag = 0.0
        self.sampler = Sampler() if sample else None
        if sample:
            self.sampler.start()

    def turn(self):
        t = time.perf_counter()
        self.root.update()
        self.app._poll_queue()
        dt = time.perf_counter() - t
        self.worst = max(self.worst, dt)
        if dt > self.LAG:
            self.lag += dt

    def busy(self):
        a = self.app
        if getattr(a, "_loading", None) is not None and a._loading == a._compute_gen:
            return True
        return any(getattr(a, n, None) is not None for n in ("_plot_job", "_compute_job", "_layout_job", "_restyle_job", "_filter_job", "_fitlist_job"))

    def until(self, fn=None, quiet=0.15, timeout=240):
        end, calm = time.time() + timeout, None
        while time.time() < end:
            self.turn()
            if self.busy() or (fn is not None and not fn()):
                calm = None
            else:
                calm = calm or time.time()
                if time.time() - calm >= quiet:
                    return True
            time.sleep(0.002)
        return False

    def run(self, name, act, fn=None, quiet=0.15, settle=True, timeout=240):
        if settle:
            self.until()
        self.worst = self.lag = 0.0
        if self.sampler:
            self.sampler.take()
            self.sampler.on = True
        t = time.perf_counter()
        act()
        first = time.perf_counter() - t                     # 按下去那一下本身做了多久（也是停住）
        self.worst = max(self.worst, first)
        if first > self.LAG:
            self.lag += first
        ok = self.until(fn, quiet, timeout)
        dt = time.perf_counter() - t
        top = []
        if self.sampler:
            self.sampler.on = False
            a, b = self.sampler.take()
            n = max(sum(b.values()), 1)
            ms = dt * 1000 * min(1.0, n * 0.002 / max(dt, 1e-3)) / n        # 一次取樣 ≈ 幾毫秒
            top = [f"{k} {v * ms:.0f}" for k, v in sorted(a.items(), key=lambda q: -q[1])[:26]]
        self.rows.append(dict(name=name, s=max(dt - quiet, 0.0), worst=self.worst, lag=self.lag, ok=ok, top=top))
        return self.rows[-1]


def preloaders():
    """正在背景讀每一筆的執行緒（應該最多一條）。"""
    return [t for t in threading.enumerate() if t.name == "lta-preload"
            or getattr(getattr(t, "_target", None), "__qualname__", "").endswith("_preload.<locals>.work")]       # 後面這個 = v2.164 以前


def loaded(app):
    """背景讀完了，而且結果都處理完了。"""
    return lambda: not preloaders() and app._queue.empty()


def main(n=400, size="1600x900", scale=None, lite="關", log=print, live=5, snap_kb=60, profile=None, sample=False):
    old = os.environ.get("LOCALAPPDATA")
    tmp = TMP.mkdtemp(prefix="lta_perf_many_")
    os.environ["LOCALAPPDATA"] = os.path.join(tmp, "appdata")
    os.environ["LTA_SELFTEST"] = "1"
    rc_ = os.environ.get("LTA_RANGE_CACHE_DIR")
    os.environ["LTA_RANGE_CACHE_DIR"] = os.path.join(tmp, "range_cache")      # 算好的範圍照平常那樣記下來（寫在這次的暫存資料夾）
    try:
        db = os.path.join(tmp, "many_2026-01-01_01.db")
        t = time.perf_counter()
        many = ManyDB(db, snap_kb=snap_kb, total=n)
        con = sqlite3.connect(db)
        many.add(n, con)
        con.close()
        log(f"合成資料庫：{n} 筆，{os.path.getsize(db) / 1e6:.0f} MB（{time.perf_counter() - t:.0f} 秒做好）")
        import tkinter as tk
        from .gui import app as A
        from .gui import style as ST
        small = os.path.join(tmp, "demo_2026-01-01_02.db")
        from . import selftest as S
        S.make_db(small)
        cfg = ST.load_settings()
        if scale:
            cfg["ui_scale"] = scale
        cfg.update(lite_mode=lite, live_s=600)
        ST.save_settings(cfg)
        root = tk.Tk()
        root.geometry(f"{size}+0+0")
        A.prepare(root)
        app = A.App(root, small)
        root.geometry(f"{size}+0+0")
        w = Watch(root, app, sample)
        w.until(lambda: app.db is not None and app.tree.get_children(), quiet=0.6)
        iv = "曲線（IV / VI）"
        if profile:
            import cProfile
            pr = cProfile.Profile()

        def do(name, act, *a, **k):
            if profile and profile in name:
                pr.enable()
            r = w.run(name, act, *a, **k)
            if profile and profile in name:
                pr.disable()
            if r["top"]:
                log("           " + "｜".join(r["top"]))
            log(f"  {r['s']:7.2f} s   停住 {r['worst'] * 1000:6.0f} ms   卡的時間合計 {r['lag']:6.2f} s   {name}" + ("" if r["ok"] else "　（等太久，沒等完）"))
            return r

        def pick(ids):
            app.tree.selection_set([str(i) for i in ids])
            app._on_select()
        app._date_filter = None
        do("開檔到清單出現", lambda: app.open_db(db), lambda: app.db.path == db and app.tree.get_children(), quiet=0.02)
        if app._date_filter:
            app.set_date_filter(None)
        ones = [r.run_id for r in app.all_runs if not r.is_2d and r.probe == "4"]
        app.probe_bar.select("4")
        app.kind_bar.select("1D")
        do("剛開檔、背景還在讀：點一筆", lambda: (app.features.select(iv), pick(ones[-1:])), settle=False)
        do("背景讀完全部", lambda: None, loaded(app), settle=False, timeout=900)
        do("點一筆", lambda: pick(ones[5:6]))
        do("↓ 換下一筆 × 10", lambda: [(app._nav_runs(1), w.until(quiet=0.02)) for _ in range(10)])
        do("搜尋打字「T_2.1K」", lambda: app.filter_var.set("T_2.1K"))
        do("清掉搜尋", lambda: app.filter_var.set(""))
        do("照溫度排序", lambda: app._sort_by("T"))
        do("排回 run 編號", lambda: app._sort_by("run"))
        do("一筆打 ⭐", lambda: app.set_run_marks({ones[6]: "star"}))
        do("換到 2D 磁場", lambda: app.kind_bar.select("2D:field"))
        maps = [r.run_id for r in app.all_runs if r.is_2d]
        do("點一張色圖", lambda: (app.features.select("色圖（微分 dZ/dF）+ 點擊切線"), pick(maps[-1:])))
        do("換回 1D", lambda: app.kind_bar.select("1D"))
        do("再換到 2D 磁場", lambda: app.kind_bar.select("2D:field"))
        do("再換回 1D", lambda: app.kind_bar.select("1D"))
        do("選 60 筆（曲線）", lambda: pick(ones[:60]))
        do("改一個參數", lambda: app.param_vars[app.current["1D"].store_key]["layout"].set("上下排開")
           if "layout" in app.param_vars.get(app.current["1D"].store_key, {}) else app.plot())
        do("Ctrl+Z", app.undo)
        pick(ones[5:6])
        w.until(loaded(app))
        look = getattr(app, "_live_check", None) or app.refresh       # 自動更新走的那條路（v2.164 以前 = refresh）
        seen_all = lambda: app.all_runs[-1].run_id == many.n          # noqa: E731
        for k in range(live):
            many.add(1)
            r = do(f"正在量：多一筆（第 {k + 1} 次）", look, seen_all, quiet=0.3)
            r["threads"] = len(preloaders())
        do("正在量：多的都讀完", lambda: None, loaded(app), settle=False, timeout=900)
        many.grow()
        do("正在量：同一筆多 40 點", look, loaded(app), quiet=0.3, timeout=900)
        do(f"全選 {len(ones)} 筆（曲線）", lambda: pick(ones), timeout=600)
        pick(ones[5:6])
        w.until()
        mid = many.start_map()
        do("正在量一張 201×801 的 2D：出現在清單", look, lambda: app.all_runs[-1].run_id == mid)
        app.kind_bar.select("2D:field")
        w.until()
        do("看著它：第一次畫", lambda: (app.features.select("色圖（微分 dZ/dF）+ 點擊切線"), pick([mid])))
        for k in range(3):
            many.grow_map(3)
            do(f"看著它：多量 3 條（第 {k + 1} 次）", look, lambda: app.db.info(mid).n_points == app.cache.get(mid).data["y_field"].size
               if app.cache.get(mid) is not None else False, quiet=0.4)
        do("換到另一個資料庫", lambda: app.open_db(small), lambda: app.db.path == small and app.tree.get_children())
        do("換回來到清單出現", lambda: app.open_db(db), lambda: app.db.path == db and app.tree.get_children(), quiet=0.02)
        do("換回來：背景讀完", lambda: None, loaded(app), settle=False, timeout=900)
        log(f"  同時在背景讀的執行緒最多 {max(r.get('threads', 0) for r in w.rows)} 條")
        if profile:
            import io
            import pstats
            buf = io.StringIO()
            pstats.Stats(pr, stream=buf).sort_stats("cumulative").print_stats(45)
            log("\n".join(x[:170] for x in buf.getvalue().splitlines()[4:]))
        try:
            app._close()
        except Exception:
            _swallowed()
        return w.rows
    finally:
        if old is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = old
        if rc_ is None:
            os.environ.pop("LTA_RANGE_CACHE_DIR", None)
        else:
            os.environ["LTA_RANGE_CACHE_DIR"] = rc_
        TMP.remove(tmp)
