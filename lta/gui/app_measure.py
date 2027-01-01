"""🔬 量測（v2.88.0）：主視窗上的入口。量測控制台本身在 `lta/measure/gui.py`，量測引擎是另一個程序。

- 上方的「🔬 量測」按鈕只在量測電腦顯示（`lta/measure/presence.py`）；一般電腦只用分析，上方列和原本一樣。
- 「▾ 工具 → 🔬 量測」每台都有：一般電腦打開的是模擬模式（不碰儀器）。
- 開引擎（最多十幾秒）在背景做，主視窗不卡。v2.89.0：控制台預設是主視窗的一個分頁（「◂ 回到分析」「↗ 另開視窗」），
  同時只開一個；量完「📈 在分析頁打開」切回分析、選那一筆。量測電腦第一次出現 🔬 量測時跳一張說明卡。
- 量測 notebook（Measurement.ipynb）照舊保留：軟體只讀它和 init 檔，不改。
"""
from __future__ import annotations
from ..core.quiet import swallowed as _swallowed

import tkinter as tk
from tkinter import ttk



class MeasureMixin:
    """App 的「🔬 量測」部分。"""

    def measure_mode(self):
        m = (getattr(self, "gui_settings", None) or {}).get("measure_ui", "auto")
        return m if m in ("auto", "on", "off") else "auto"

    def measure_here(self, refresh=False):
        """(上方要不要顯示 🔬 量測, 為什麼)。結果記住，改設定或匯入授權才重算。"""
        if refresh or getattr(self, "_measure_here", None) is None:
            from ..measure import presence
            try:
                self._measure_here = presence.detect(self.measure_mode())
            except Exception as e:                        # 判斷失敗就當一般電腦，不影響分析
                self._measure_here = (False, f"判斷失敗：{e}")
        return self._measure_here

    def _build_measure_btn(self, sub):
        """標題列左邊「低溫量測分析」下面那一行：量測電腦把英文副標換成「🔬 量測」（標題列不會變寬，小螢幕也不會擠掉右邊的按鈕）。"""
        from . import theme as T
        from .widgets import Tooltip
        acc = T.ACCENTS["1D"]
        self.measure_btn = tk.Label(sub, text="🔬 量測", bg=acc["main"], fg=acc.get("on", "white"), font=T.font(9, "bold"),
                                    padx=8, pady=1, cursor="hand2")
        self.measure_btn.bind("<Button-1>", lambda e: self.toggle_measure_view())
        Tooltip(self.measure_btn, lambda: "🔬 量測控制台：儀器、斜坡、安全停止、還缺什麼（只有量測電腦顯示這個按鈕："
                                          f"{self.measure_here()[1]}）。量測 notebook 照舊可以用、拿來核對")
        self._place_measure_btn()
        try:
            self.root.after(1500, self._measure_intro)             # v2.89.0：量測電腦第一次 → 說明卡
        except tk.TclError:
            pass

    def _place_measure_btn(self):
        b = getattr(self, "measure_btn", None)
        if b is None:
            return
        sub_t = getattr(self, "_subtitle", None)
        if self.measure_here()[0]:
            if sub_t is not None:
                sub_t.pack_forget()
            kw = {"before": self.version_badge} if getattr(self, "version_badge", None) is not None else {}
            b.pack(side="left", **kw)
        else:
            b.pack_forget()
            if sub_t is not None and not sub_t.winfo_manager():
                kw = {"before": self.version_badge} if getattr(self, "version_badge", None) is not None else {}
                sub_t.pack(side="left", **kw)

    def set_measure_mode(self, mode):
        from ..measure import presence
        mode = mode if mode in presence.MODES else "auto"
        self.gui_settings["measure_ui"] = mode
        try:
            from . import style as ST
            ST.save_settings(self.gui_settings)
        except Exception:
            _swallowed()
        shown, why = self.measure_here(refresh=True)
        self._place_measure_btn()
        self.status(f"上方的 🔬 量測：{presence.MODE_TEXT[mode]}（{'顯示' if shown else '不顯示'}：{why}）", "info")
        return shown

    def _measure_menu(self, m):
        """「▾ 工具」選單裡的量測項目（每台電腦都有）。"""
        from ..measure import presence
        m.add_command(label="🔬 量測（量測控制台：儀器、斜坡、安全停止、還缺什麼）…", command=self.open_measure)
        sub = tk.Menu(m, tearoff=0)
        var = tk.StringVar(value=self.measure_mode())
        self._measure_mode_var = var
        for k in presence.MODES:
            sub.add_radiobutton(label=presence.MODE_TEXT[k], value=k, variable=var,
                                command=lambda k=k: self.set_measure_mode(k))
        m.add_cascade(label="🔬 上方的量測按鈕：" + presence.MODE_TEXT[self.measure_mode()], menu=sub)
        sub2 = tk.Menu(m, tearoff=0)
        var2 = tk.StringVar(value=self.measure_window_mode())
        self._measure_where_var = var2
        for k, t in (("tab", "主視窗的分頁"), ("window", "另一個視窗")):
            sub2.add_radiobutton(label=t, value=k, variable=var2, command=lambda k=k: self.set_measure_window(k))
        m.add_cascade(label="🔬 量測控制台開在：" + ("主視窗的分頁" if self.measure_window_mode() == "tab" else "另一個視窗"),
                      menu=sub2)

    def set_measure_window(self, where):
        self.gui_settings["measure_window"] = "window" if where == "window" else "tab"
        self._save_measure_settings()
        self.status("🔬 量測控制台下次開在" + ("另一個視窗" if where == "window" else "主視窗的分頁")
                    + "（已經開著的照舊；關掉再開就換）", "info")
        return self.gui_settings["measure_window"]

    # ---------------- 打開：主視窗的分頁（預設）或另一個視窗 ----------------
    def measure_window_mode(self):
        m = (getattr(self, "gui_settings", None) or {}).get("measure_window", "tab")
        return m if m in ("tab", "window") else "tab"

    def _measure_alive(self):
        con = getattr(self, "_measure_console", None)
        try:
            return con if con is not None and con.root.winfo_exists() else None
        except tk.TclError:
            return None

    def remeasure(self, run_id):
        """照這筆 run 的設定再量一次（v2.110.0）：把當時的掃描設定填回 🔬 量測的表單。**只填表單，不會開始量**——
        要自己看過、按「開始」。這筆不是用 🔬 量測量的、或控制台還沒開 → 說明原因，回 False。"""
        if self.db is None:
            return False
        try:
            spec = self.db.measure_spec(int(run_id))
        except Exception:
            spec = None
        if not spec:
            self.status(f"run {run_id} 沒有記錄量測設定（不是用這個軟體的 🔬 量測量的），沒辦法照著再量", "warn")
            return False
        con = self._measure_alive()
        if con is None:
            self.status("先打開 🔬 量測（上方或「▾ 工具」），開好之後再按一次「照這筆再量一次」", "warn")
            return False
        dim = 2 if spec.get("slow") else 1
        panel = con.panels.get(dim)
        if panel is None:
            return False
        if getattr(con, "embedded", False):
            self.show_measure_view()
        try:
            panel.fill_spec(dict(spec, new_db=False))
        except Exception as e:
            self.status(f"設定填不回去：{e}", "warn")
            return False
        con.say(f"已經把 run {run_id} 的設定填回{'2D' if dim == 2 else '1D'} 量測的表單（還沒開始量；檢查過再按開始）")
        self.status(f"🔬 run {run_id} 的設定填回量測表單了（還沒開始量）", "ok")
        return True

    def open_measure(self, mode="sim", info=None, where=None):
        """打開量測控制台。where = "tab"（主視窗裡的分頁，v2.89.0 預設）或 "window"（另一個視窗）。
        已經開著就切過去。引擎在背景開（不讓主視窗卡住）。回傳控制台（測試用）或 None（還在開引擎）。"""
        con = self._measure_alive()
        if con is not None:
            if getattr(con, "embedded", False):
                self.show_measure_view()
            else:
                con.root.deiconify()
                con.root.lift()
            return con
        self._measure_console = None
        where = where or self.measure_window_mode()
        from ..measure import client as CL

        def made(res):
            info_, err = res
            self._measure_console = self._make_console(where, mode, info_ if not err else None, err)
            self.status("🔬 量測控制台開好了（" + ("模擬模式：不碰儀器" if mode == "sim" else "真實儀器") + "）", "info")

        if info is not None:
            made((info, None))
            return self._measure_console
        self.status("🔬 正在開量測引擎（模擬模式，不碰儀器）……", "info")

        def work():
            try:
                return CL.start_engine(mode, python=CL.engine_python(mode)), None
            except Exception as e:
                return None, f"{type(e).__name__}：{e}"
        self.submit(work, made)
        return None

    def _measure_activity(self, state):
        """量測控制台 → 動態島：state = ("量測中 12/200", 0.06) 或 None（沒有在量）。只是顯示。"""
        isl = getattr(self, "island", None)
        if isl is None:
            return
        if state:
            isl.live(state[0], state[1])
        else:
            isl.live(None)

    def _make_console(self, where, mode, info, err):
        from ..measure import client as CL
        from ..measure import gui as MG
        start = (lambda m: CL.start_engine(m, python=CL.engine_python(m))) if not err else self._measure_no_engine(err)
        if where == "window":
            top = tk.Toplevel(self.root)
            con = MG.Console(top, mode=mode, info=info, start=start, on_open=self.measure_open_run,
                             on_telegram=self.open_telegram, on_notebooks=self.open_notebooks)
            con.on_judge = self.measure_judge
            con.on_activity = self._measure_activity     # v2.115.0：動態島顯示量到第幾點
            return con
        view = getattr(self, "_measure_view", None)
        if view is None or not view.winfo_exists():
            from . import theme as T
            view = self._measure_view = tk.Frame(self.root, bg=T.BG)
            view.pack_propagate(False)                   # v2.148.0：量測頁剛好佔標題列和狀態列中間——裡面的東西變高（進度、結果出現）不會把最下面的狀態列擠出視窗
        for c in view.winfo_children():
            c.destroy()
        inner = ttk.Frame(view)
        inner.pack(fill="both", expand=True)
        con = MG.Console(inner, mode=mode, info=info, start=start, on_open=self.measure_open_run,
                         on_telegram=self.open_telegram, on_notebooks=self.open_notebooks, actions=[("◂ 回到分析", self.show_analysis_view, "回到分析頁（量測照常在背景跑）"),
                                  ("↗ 另開視窗", self.measure_pop_out, "量測控制台改成另一個視窗（可以和分析頁並排）")])
        con.on_judge = self.measure_judge
        con.on_activity = self._measure_activity         # v2.115.0：動態島顯示量到第幾點
        self.show_measure_view()
        return con

    def measure_judge(self, T, label, done):
        """「方波…」小視窗的「判斷去哪個磁場」（v2.224.0）：在分析頁現在開的資料庫找這個溫度、這個接點正負輪流量的 Ic(B)（沒有就用分開掃的兩張 2D，只能參考），判斷去哪裡量 → done(analysis2d/where 的結果)。T = None：最近量的那一對。"""
        from ..core import jdeplan as JP
        from ..core.common import fmt_T
        from . import jde_ui as JU
        infos = getattr(self, "all_runs", None) or []
        runs, lack = JP.map_for(infos, T, label)
        if runs and lack is None:
            return JU.judge(self, runs, done)
        want = f"{fmt_T(T)} " if T is not None else ""
        how = "磁場空白直接「存成 notebook…」，跑它的 DO = 8：沿著磁場、每個磁場 +I、−I 輪流量，它會自己決定"
        if runs:
            text = f"{want}只有 run {runs[0]}，還缺 {'+I' if lack > 0 else '−I'} 的那一張。{how}"
        elif infos:
            text = f"現在開的資料庫裡，{want}這個接點還沒有正、負輪流量的 Ic(B)，也沒有成對的掃場 2D。{how}"
        else:
            text = "分析頁還沒有開資料庫：先開你量測的那一個，再按一次"
        done({"lines": ["✗ " + text], "at": None, "code": ""})
        return None

    def show_measure_view(self):
        """主視窗切到 🔬 量測分頁（分析的畫面藏起來，不關掉；量測照常跑）。"""
        view, body = getattr(self, "_measure_view", None), getattr(self, "_body", None)
        if view is None or body is None:
            return False
        anchor = getattr(self, "_header_line", None) or self._header
        body.pack_forget()
        view.pack(fill="both", expand=True, padx=10, pady=(10, 6), after=anchor)
        self._measure_shown = True
        b = getattr(self, "measure_btn", None)
        if b is not None:
            b.configure(text="◂ 分析")
        return True

    def show_analysis_view(self):
        view, body = getattr(self, "_measure_view", None), getattr(self, "_body", None)
        if body is None:
            return False
        if view is not None:
            view.pack_forget()
        anchor = getattr(self, "_header_line", None) or self._header
        body.pack(fill="both", expand=True, padx=10, pady=(10, 6), after=anchor)
        self._measure_shown = False
        b = getattr(self, "measure_btn", None)
        if b is not None:
            b.configure(text="🔬 量測")
        return True

    def toggle_measure_view(self):
        """左上角的 🔬 量測：在分析和量測之間切換。"""
        if getattr(self, "_measure_shown", False):
            return self.show_analysis_view()
        return self.open_measure()

    def measure_pop_out(self):
        """分頁 → 另一個視窗：控制台重開在新視窗（引擎不關，正在量的照常跑）。"""
        from ..measure import engine as E
        con = self._measure_alive()
        if con is not None:
            con.close(shutdown_sim=False)
        self._measure_console = None
        self.show_analysis_view()
        self.gui_settings["measure_window"] = "window"
        self._save_measure_settings()
        return self.open_measure(mode=getattr(con, "mode", "sim"), info=E.running_info(), where="window")

    def _measure_keep(self):
        """換外觀（深色、主題：整個介面重建）之前：記下量測控制台開著的樣子，把它的視窗收掉。**引擎不關**——量測照常在背景跑。
        回傳重建之後要怎麼開回來（_measure_reopen 用）；沒開 → None。
        以前重建完控制台就不見了：量測還在跑，可是看不到進度、也按不到「安全停止」，舊的那個還在背景一直問引擎（v2.148.0）。"""
        con = self._measure_alive()
        if con is None:
            return None
        keep = {"mode": getattr(con, "mode", "sim"), "where": "tab" if getattr(con, "embedded", False) else "window",
                "shown": bool(getattr(self, "_measure_shown", False)), "tab": 0, "geometry": None}
        try:
            keep["tab"] = int(con.tabs.index("current"))
            if keep["where"] == "window":
                keep["geometry"] = con.root.winfo_geometry()
        except (tk.TclError, ValueError):
            _swallowed()
        for p_ in (getattr(con, "panels", None) or {}).values():      # 表單上打到一半的數字留著（開回來讀同一份）
            try:
                p_.save_form()
            except Exception:
                _swallowed()
        try:
            con.close(shutdown_sim=False)                              # 停掉它的輪詢；引擎留著
        except tk.TclError:
            _swallowed()
        self._measure_console = None
        return keep

    def _measure_reopen(self, keep):
        """重建介面之後把量測控制台開回原來的樣子（同一個引擎、同一個分頁；原本在看分析就留在分析）。回傳控制台或 None。"""
        if not keep:
            return None
        from ..measure import engine as E
        info = E.running_info()
        if info is None:                                               # 引擎已經不在了（沒有在量）：不用開
            return None
        con = self.open_measure(mode=keep.get("mode", "sim"), info=info, where=keep.get("where"))
        if con is None:
            return None
        try:
            con.tabs.select(int(keep.get("tab") or 0))
            if keep.get("where") == "window" and keep.get("geometry"):
                con.root.geometry(keep["geometry"])
        except (tk.TclError, ValueError):
            _swallowed()
        if keep.get("where") == "tab" and not keep.get("shown"):
            self.show_analysis_view()
        return con

    def measure_open_run(self, db, run_id):
        """量完的 run → 分析頁打開那個資料庫、選那一筆（同命令列 --db --run）。"""
        self.show_analysis_view()
        runs = [int(r) for r in (run_id if isinstance(run_id, (list, tuple)) else [run_id])]
        self._open_req = {"runs": runs}
        self.open_db(db)
        self.status("📈 打開剛量完的 run " + ", ".join(map(str, runs)), "info")
        try:
            self.root.lift()
        except tk.TclError:
            pass
        return True

    def _save_measure_settings(self):
        try:
            from . import style as ST
            ST.save_settings(self.gui_settings)
        except Exception:
            _swallowed()

    # ---------------- 量測電腦第一次：說明卡 ----------------
    def _measure_intro(self, force=False):
        """量測電腦第一次出現 🔬 量測時跳一張說明卡（看過就不再跳）。回傳卡片視窗（測試用）或 None。"""
        import os
        g = getattr(self, "gui_settings", None) or {}
        if not force and (g.get("measure_intro_seen") or not self.measure_here()[0] or os.environ.get("LTA_SELFTEST")):
            return None
        from . import theme as T
        w = tk.Toplevel(self.root)
        w.title("🔬 這台電腦可以量測")
        w.transient(self.root)
        w.configure(bg=T.CARD)
        w.resizable(False, False)
        txt = ("這台是量測電腦，左上角多了「🔬 量測」。\n\n"
               "・點它切到量測控制台（主視窗的一個分頁；「◂ 回到分析」回來，量測照常在背景跑）。\n"
               "・1D 量測：IV、VI、閘極掃描，有即時曲線；量完按「📈 在分析頁打開」直接分析。\n"
               "・模擬模式不碰儀器，可以先試；真實儀器要先過「⚙ 設定與解鎖」裡的「🔓 解鎖真實模式」（授權＋你確認過的安全數值）。\n"
               "・量測 notebook 照舊可以用、拿來核對；只是真實儀器的時候，notebook 和這裡不要同時連同一台儀器。")
        tk.Label(w, text=txt, bg=T.CARD, fg=T.TEXT, justify="left", font=T.font(10), wraplength=T.px(460),
                 padx=16, pady=12).pack(fill="x")
        bar = tk.Frame(w, bg=T.CARD)
        bar.pack(fill="x", padx=12, pady=(0, 12))

        def done(open_it=False):
            self.gui_settings["measure_intro_seen"] = True
            self._save_measure_settings()
            try:
                w.destroy()
            except tk.TclError:
                pass
            if open_it:
                self.open_measure()
        ttk.Button(bar, style="Accent.TButton", text="🔬 打開量測控制台", command=lambda: done(True)).pack(side="left")
        ttk.Button(bar, style="Ghost.TButton", text="知道了", command=done).pack(side="right")
        w.protocol("WM_DELETE_WINDOW", done)
        w.done = done
        return w

    @staticmethod
    def _measure_no_engine(err):
        def start(_m):
            from ..measure import client as CL
            raise CL.NoEngine(err)
        return start
