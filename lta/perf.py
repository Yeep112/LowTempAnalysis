"""介面操作的效能量測（真的 Tk 視窗，合成資料）：python -m lta perf [--size 1366x768] [--scale 1.25]

模擬使用者的操作（開檔、選 run、換功能、↓ 換下一筆、改參數、收樣式列、專注模式、拉視窗、打篩選字、開各種視窗、
2D 點切線、選 60 筆大資料…），每個操作量「到畫面穩定為止」的時間，以及這段時間圖重畫了幾次（重畫太多次 = 卡頓的來源）。
只用合成資料，不會碰到使用者的資料。結果印成表格（慢的排前面），CI 會跑一次讓我們看到真實 Windows / Mac 的數字。
"""
from .core.quiet import swallowed as _swallowed
import os
import tempfile
import time
from .core import tmpfiles as TMP


WATCH = ("_build_params", "_help_card", "_example_slot", "_render", "_draw_now", "_layout_plot", "_relayout_panels",
         "_refresh_item_table", "_set_text", "_fill_tree", "_update_conditions", "_fill_rail", "_welcome",
         "_update_feature_compat", "_load_feature_list", "_restore_cuts", "_apply_labels", "_decimate_lines",
         "_collect_draggables", "_bind_general", "_refresh_range_row", "_save_per_run", "_show", "plot",
         "_load_then_plot", "_preload", "_finish_open", "_poll_queue")


class Probe:
    def __init__(self, root, app):
        self.root, self.app = root, app
        self.rows = []
        self.draws = 0
        self.callers = []
        self.spent = {}
        for name in WATCH:                         # 每個方法花了多少時間（找出慢在哪一步）
            fn = getattr(app, name, None)
            if fn is None:
                continue

            def wrap(*a, _fn=fn, _n=name, **k):
                t = time.perf_counter()
                try:
                    return _fn(*a, **k)
                finally:
                    self.spent[_n] = self.spent.get(_n, 0.0) + time.perf_counter() - t
            setattr(app, name, wrap)
        import matplotlib.figure as mfig
        orig_fig_draw = mfig.Figure.draw
        probe = self

        def fig_draw(fig, renderer):
            t = time.perf_counter()
            try:
                return orig_fig_draw(fig, renderer)
            finally:
                probe.spent["Figure.draw（matplotlib 排版＋畫）"] = probe.spent.get(
                    "Figure.draw（matplotlib 排版＋畫）", 0.0) + time.perf_counter() - t
        mfig.Figure.draw = fig_draw
        canvas = app.canvas
        orig_draw = canvas.draw

        def counted(*a, **k):
            self.draws += 1
            import traceback
            st = [f for f in traceback.extract_stack()[:-1] if "lta" in f.filename and "perf.py" not in f.filename]
            self.callers.append(" ← ".join(f"{f.name}" for f in reversed(st[-4:])))
            return orig_draw(*a, **k)
        canvas.draw = counted

    def busy(self):
        a = self.app
        if getattr(a, "_loading", None) is not None and a._loading == a._compute_gen:
            return True                                 # 背景讀檔中
        return any(getattr(a, n, None) is not None for n in ("_plot_job", "_compute_job", "_layout_job", "_restyle_job"))

    def settle(self, timeout=60, quiet=0.12):
        """等到沒有排程中的繪圖 / 計算 / 排版，而且連續 quiet 秒都沒事。"""
        end = time.time() + timeout
        calm = None
        while time.time() < end:
            self.root.update()
            self.app._poll_queue()
            if self.busy():
                calm = None
            else:
                calm = calm or time.time()
                if time.time() - calm >= quiet:
                    return
            time.sleep(0.005)

    def measure(self, name, fn, quiet=0.12, profile=False):
        self.settle()
        d0 = self.draws
        self.spent = {}
        self.callers = []
        pr = None
        if profile:
            import cProfile
            pr = cProfile.Profile()
            pr.enable()
        t = time.perf_counter()
        fn()
        self.settle(quiet=quiet)
        dt = time.perf_counter() - t - quiet           # 扣掉最後確認「沒事」的那段
        if pr is not None:
            pr.disable()
            self.profiles.append((name, pr))
        top = sorted(((v, k) for k, v in self.spent.items() if k not in ("_poll_queue", "plot", "_show")),
                     reverse=True)[:5]
        top = top + ([(0.0, "重畫來源：" + " ｜ ".join(self.callers))] if self.draws - d0 > 1 else [])
        self.rows.append((name, max(dt, 0.0), self.draws - d0, top))
        return dt

    profiles = []

    def report(self, log=print):
        log("\n=== 介面操作效能（到畫面穩定的時間；重畫 = 圖完整重畫幾次）===")
        for name, dt, n, top in sorted(self.rows, key=lambda r: -r[1]):
            flag = "  ◀ 慢" if dt > 0.8 else ""
            log(f"  {dt:6.2f} s  重畫 {n:2d}  {name}{flag}")
            if (dt > 0.45 or n > 1) and top:
                log("             └ " + "，".join(k if k.startswith("重畫來源") else f"{k} {v:.2f}" for v, k in top))
        tot = sum(r[1] for r in self.rows)
        log(f"  合計 {tot:.1f} s，{len(self.rows)} 個操作")
        import io
        import pstats
        for name, pr in self.profiles:
            buf = io.StringIO()
            pstats.Stats(pr, stream=buf).sort_stats("cumulative").print_stats(22)
            log(f"\n--- cProfile：{name} ---")
            for ln in buf.getvalue().splitlines()[6:32]:
                log("  " + ln[:150])


def main(size="1366x768", scale=None, log=print):
    from . import selftest
    tmp = TMP.mkdtemp(prefix="lta_perf_")
    old = os.environ.get("LOCALAPPDATA")
    os.environ["LOCALAPPDATA"] = os.path.join(tmp, "appdata")
    os.environ["LTA_SELFTEST"] = "1"
    try:
        db = os.path.join(tmp, "demo_2026-01-01_01.db")
        runs = selftest.make_db(db)
        big = os.path.join(tmp, "big_2026-01-01_02.db")
        selftest.make_big_db(big)
        import tkinter as tk
        from .gui import app as A
        from .gui import style as ST
        if scale:
            cfg = ST.load_settings()
            cfg["ui_scale"] = scale
            ST.save_settings(cfg)
        t0 = time.perf_counter()
        root = tk.Tk()
        root.geometry(f"{size}+0+0")
        A.prepare(root)
        import cProfile
        prof_start = cProfile.Profile()
        prof_start.enable()
        app = A.App(root, db)
        prof_start.disable()
        t_app = time.perf_counter()
        root.geometry(f"{size}+0+0")
        while app.db is None or not app.tree.get_children():
            root.update()
            app._poll_queue()
            time.sleep(0.005)
        t_list = time.perf_counter()
        p = Probe(root, app)
        p.profiles.append(("啟動：建立 App", prof_start))
        p.settle(quiet=0.3)
        p.rows.append(("啟動：建立視窗 → 資料清單出現", time.perf_counter() - t0 - 0.3, p.draws,
                       [(t_app - t0, "建立 App（介面元件）"), (t_list - t_app, "開檔＋清單"),
                        (time.perf_counter() - t_list - 0.3, "第一次把整個畫面畫完（字型、圖示）")]))
        iv = [str(r) for r in runs["iv"]]

        def select(ids, kind="1D", probe="4"):
            app.probe_bar.select(probe)
            app.kind_bar.select(kind)
            app.tree.selection_set(ids)
            app._on_select()                       # 和點清單一樣：排程重畫
        p.measure("選 7 筆 IV（曲線）", lambda: (app.features.select("曲線（IV / VI）", notify=False),
                                            app._build_params(), select(iv)))
        for a in app._feature_items():
            p.measure(f"換功能：{a.name}", lambda n=a.name: app.features.select(n),
                      profile=a.name.startswith("微分 dV/dI"))
        app.features.select("微分 dV/dI · dI/dV")
        p.settle()
        app.tree.selection_set([iv[0]])
        app._on_select()
        p.settle()
        for k in range(4):
            p.measure(f"↓ 換下一筆（第 {k + 1} 次）", lambda: app._nav_runs(1))
        a = app.current["1D"]
        bools = [q for q in a.params if q.kind == "bool" and q.key in app.param_vars.get(a.store_key, {})]
        if bools:
            v = app.param_vars[a.store_key][bools[0].key]
            p.measure(f"勾選框：{bools[0].label}", lambda: v.set(not v.get()))
            p.measure(f"勾選框改回：{bools[0].label}", lambda: v.set(not v.get()))
        choices = [q for q in a.params if q.kind == "choice" and q.key in app.param_vars.get(a.store_key, {})]
        if choices:
            q = choices[0]
            v = app.param_vars[a.store_key][q.key]
            cur = v.get()
            other = next(c for c in q.choices if str(c) != str(cur))
            p.measure(f"下拉選單：{q.label}", lambda: v.set(other))
            v.set(cur)
            p.settle()
        p.measure("樣式列全部切換", app._toggle_style_rows)
        p.measure("樣式列全部切換回來", app._toggle_style_rows)
        p.measure("專注模式 開", app.toggle_focus)
        p.measure("專注模式 關", app.toggle_focus)
        p.measure("左欄縮成圖示", app.toggle_left_rail)
        p.measure("左欄展開", app.toggle_left_rail)
        p.measure("文字結果 收起", app.toggle_text)
        p.measure("文字結果 展開", app.toggle_text)
        w, h = (int(x) for x in size.split("x"))
        p.measure("拉大視窗（+200 × +100）", lambda: root.geometry(f"{w + 200}x{h + 100}"), quiet=0.4)
        p.measure("視窗縮回", lambda: root.geometry(f"{w}x{h}"), quiet=0.4)
        p.measure("篩選打字「T_1.6K」", lambda: app.filter_var.set("T_1.6K"))
        p.measure("清掉篩選", lambda: app.filter_var.set(""))
        p.measure("Ctrl+Z 復原", app.undo)
        for name, fn in (("開「🧪 資料處理」", app.open_pipeline), ("開「📝 筆記」", app.open_notes),
                         ("開「🤖 AI 連線」", app.open_ai), ("開「⚙ 設定」", app.open_settings),
                         ("開說明中心（F1）", lambda: app._guide().HelpCenter(app, ("feature", app.current["1D"].name))),
                         ("開 Ctrl+K 搜尋", lambda: app._guide().CommandPalette(app))):
            before = set(root.winfo_children())
            p.measure(name, fn, profile=name.startswith("開「⚙"))
            for wdg in set(root.winfo_children()) - before:
                try:
                    if wdg.winfo_class() == "Toplevel":
                        wdg.destroy()
                except tk.TclError:
                    pass
            p.settle()
        from .core import pipeline as PL
        p.measure("資料處理：平滑 → 微分（重畫）",
                  lambda: app.set_pipeline({"on": True, "steps": [PL.new_step("smooth"), PL.new_step("deriv")]}))
        p.measure("資料處理：關掉", lambda: app.set_pipeline({"on": False, "steps": []}))
        info = app.db.info(runs["map"][0])
        p.measure("2D 磁場：微分色圖", profile=True, fn=lambda: (app.features.select("色圖（微分 dZ/dF）+ 點擊切線", notify=False),
                                           select([str(runs["map"][0])], f"2D:{info.condition}")))
        res = app.result
        if res is not None and res.on_click is not None and app.fig.axes:
            from matplotlib.backend_bases import MouseEvent
            ax = app.fig.axes[0]
            bb = ax.bbox
            ev = MouseEvent("button_press_event", app.canvas, bb.x0 + bb.width * .6, bb.y0 + bb.height * .5, button=1)
            h = app._wrap_click(res.on_click, app.toolbar)
            p.measure("2D 點色圖加切線", lambda: h(ev))
        p.measure("2D 切換電流 Ic vs B", lambda: app.features.select("切換電流 Ic vs B（磁場）"))
        p.measure("2D 超電流分布（DF）", lambda: app.features.select("超電流分布 J(x)（Dynes–Fulton）"))
        p.measure("2D 3D 瀑布圖", lambda: app.features.select("3D 瀑布圖（每條掃描一條線）"))
        # 大資料庫：60 筆 × 2001 點、201 × 401 的色圖
        p.measure("開大資料庫（60 筆 IV ＋ 3 張色圖）", lambda: app.open_db(big), quiet=0.5)
        bdb = app.db
        ivb = [str(r.run_id) for r in bdb.runs() if not r.is_2d]
        mapb = [str(r.run_id) for r in bdb.runs() if r.is_2d]
        p.measure("大資料：選 60 筆 IV（曲線）", lambda: (app.features.select("曲線（IV / VI）", notify=False),
                                                 app._build_params(), select(ivb)))
        p.measure("大資料：60 筆 微分", lambda: app.features.select("微分 dV/dI · dI/dV"))
        p.measure("大資料：60 筆 線性化", lambda: app.features.select("線性化 dV/dI（兩側直線取代雜訊）"))
        p.measure("大資料：全選 → 清除", lambda: (app._clear_sel(),))
        p.measure("大資料：色圖 201×401", lambda: (app.features.select("色圖（量測值）+ 點擊切線", notify=False),
                                               select(mapb[:1], "2D:field")))
        p.report(log)
        try:
            app._close()
        except Exception:
            _swallowed()
        return p.rows
    finally:
        if old is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = old
        TMP.remove(tmp)                                   # 合成資料、假的設定用完就刪
