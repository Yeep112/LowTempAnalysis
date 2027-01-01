"""主視窗的「資料庫」那一區（v2.118.0 從 gui/app.py 搬出來，只搬不改行為）。

裡面是：掃描／開啟資料庫、最近開過的、讀回設定和結果檔、背景預先載入、舊電腦模式（抽點）、重新整理、量測中自動更新、
儀器設定欄（snapshot）、預計量完時間、背景工作的佇列（`_poll_queue`）。

為什麼搬：gui/app.py 太大（一萬四千多行），改一個地方容易牽動別處。照 app_output.py、app_measure.py、app_raw.py 的做法，
一次搬一區成 mixin。`App` 繼承時 `DbMixin` 排最前面：這些方法原本是 App 自己的（優先於其他 mixin），搬出來之後順序要一樣。
"""
from __future__ import annotations

import gc
import numpy as np
import os
import queue
import re
import sqlite3
import sys
import threading
import time
import tkinter as tk
import traceback
from collections import deque

from ..core.quiet import swallowed as _swallowed
from tkinter import filedialog, messagebox
from ..core.db import QDB, compute_ranges, is_empty
from ..core.cache import RunCache
from ..core import sysinfo
from ..core import snapshot as SNP
from ..core.registry import group_params
from ..core.runfilter import run_span
from ..batch.runner import TOOL_ROOT
from ..catalog import find_dbs, db_mtime
from . import theme as T
from . import style as ST
from . import channels_ui
from ..core import tkgc
from .widgets import Tooltip
from ..core import tmpfiles as TMP

CATS = ["1D", "2D"]


class DbMixin:
    # ================================================================== 資料庫
    def _scan_dbs(self, open_newest=False):
        root_dir = self.settings.get("data_root")
        if not root_dir or not os.path.isdir(root_dir):
            if open_newest and self._open_last_db():       # v2.111.0：資料夾不在也開上次看的資料庫
                return
            if root_dir:                                     # 設定過、但資料夾現在找不到（換電腦、硬碟沒接）
                self.status(f"找不到放資料的資料夾：{root_dir}（換電腦或硬碟沒接？）。按「開啟資料庫…」選檔，或到 ⚙ 設定 → 資料與輸出 改", "warn")
            else:                                            # v2.129.0：第一次用的人看到的第一句話
                self.status("歡迎：按「開啟資料庫…」選一個 qcodes 的 .db，或先用範例資料試試看", "info")
            return
        gen = self._gen

        def work():
            try:
                dbs = sorted(find_dbs(root_dir), key=db_mtime, reverse=True)
            except Exception as e:
                dbs = []
                self._queue.put(("status", (f"掃描資料夾失敗：{e}", "error")))
            self._queue.put(("dblist", (dbs, open_newest and gen == self._gen and self.db is None)))
        threading.Thread(target=work, daemon=True).start()
        if self.db is None:
            self.status(f"正在搜尋 {root_dir} 底下的 .db …", "busy")

    def _watch_new_dbs(self):
        """追蹤資料夾：量測中新產生的 .db 自動加進資料庫清單（背景掃描，不卡畫面）。"""
        root_dir = self.settings.get("data_root")
        if not root_dir or not os.path.isdir(root_dir) or getattr(self, "_watching", False):
            return
        self._watching = True
        known = set((getattr(self, "_db_paths", None) or {}).values())

        def work():
            t0 = time.monotonic()
            try:
                dbs = find_dbs(root_dir)
                new = [p for p in dbs if p not in known]
                if new and known:                            # 有新的才需要看每個檔案的時間來排順序
                    self._queue.put(("dblist_new", (sorted(dbs, key=db_mtime, reverse=True), new)))
            except Exception:
                _swallowed()
            finally:
                self._walk_s = time.monotonic() - t0         # 資料夾很大、在網路磁碟：掃一次要很久 → 隔久一點再掃（_auto_update）
                self._watching = False
        threading.Thread(target=work, name="lta-watch-dbs", daemon=True).start()

    _DB_NAME_RE = re.compile(r"^(?P<s>.+?)_(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})_(?P<n>\d+)$")

    @classmethod
    def db_label(cls, path):
        """v2.98.0（使用者建議 2）：資料庫選單只顯示樣品名＋日期·編號（「Ann_19__21_winnie_003　12-20·01」），
        不是整個檔名（被切掉）；完整路徑在滑鼠提示。名稱不是 <樣品>_<日期>_NN.db 的照原本的檔名。"""
        stem = os.path.splitext(os.path.basename(str(path)))[0]
        m = cls._DB_NAME_RE.match(stem)
        if not m:
            return os.path.basename(str(path))
        return f"{m.group('s')}　{m.group('m')}-{m.group('d')}·{m.group('n')}"

    def _set_db_list(self, dbs):
        names = {}
        base = [self.db_label(p) for p in dbs]
        for p, b in zip(dbs, base):              # 只顯示樣品名＋日期；同名的才加資料夾名稱（完整路徑在滑鼠提示）
            label = b if base.count(b) == 1 else f"{b}（{os.path.basename(os.path.dirname(p))}）"
            names[label if label not in names else p] = p
        if self.db and self.db.path not in names.values():
            lab = self.db_label(self.db.path)
            names[lab if lab not in names else self.db.path] = self.db.path
        self._db_paths = names
        self.db_combo["values"] = list(names)
        if self.db:                                  # 名稱的寫法可能變了 → 目前的資料庫跟著換成新名稱
            cur = next((k for k, v in names.items() if v == self.db.path), None)
            if cur:
                self.db_var.set(cur)

    def _browse_db(self):
        init = self.db.folder if self.db else (self.settings.get("data_root") or os.getcwd())
        path = filedialog.askopenfilename(title="選擇 qcodes 資料庫", initialdir=init,
                                          filetypes=[("qcodes database", "*.db"), ("all", "*.*")])
        if path:
            self.open_db(path)

    RECENT_N = 10                                       # 使用者 2026-12-24：最多記 10 個，連同在電腦的哪裡

    def remember_db(self, path):
        """記進「最近開過的資料庫」（最新的在前面，最多 10 個；v2.111.0）和這次打開的時間。回傳清單有沒有變。"""
        norm = lambda p_: os.path.normcase(os.path.normpath(str(p_)))      # noqa: E731（D:/a.db、D:\\A.db 是同一個）
        old_ = list(self.gui_settings.get("recent_dbs") or [])
        new_ = ([path] + [p_ for p_ in old_ if norm(p_) != norm(path)])[:self.RECENT_N]
        t = dict(self.gui_settings.get("recent_dbs_t") or {})
        t[path] = time.time()
        self.gui_settings["recent_dbs"] = new_
        self.gui_settings["recent_dbs_t"] = {k: v for k, v in t.items() if k in new_}
        return new_ != old_

    def recent_info(self):
        """[(完整路徑, 檔案還在不在, 上次打開的時間或 None)]，最近的在前。找不到的也列（v2.135.0：看得到以前在哪裡）；範例資料不列。"""
        from .examples import demo_path
        skip = os.path.normcase(os.path.normpath(demo_path()))
        t, out, seen = self.gui_settings.get("recent_dbs_t") or {}, [], {skip}
        rec, last = list(self.gui_settings.get("recent_dbs") or []), self.gui_settings.get("last_db")
        for p_ in ([last] if last and last not in rec else []) + rec:
            k = os.path.normcase(os.path.normpath(p_)) if p_ else None
            if k and k not in seen:
                seen.add(k)
                out.append((p_, os.path.isfile(p_), t.get(p_)))
        return out[:self.RECENT_N]

    def forget_db(self, path):
        """從「最近開過」拿掉（不動檔案）。"""
        self.gui_settings["recent_dbs"] = [p_ for p_ in self.gui_settings.get("recent_dbs") or [] if p_ != path]
        (self.gui_settings.get("recent_dbs_t") or {}).pop(path, None)
        if self.gui_settings.get("last_db") == path and (self.db is None or self.db.path != path):
            self.gui_settings["last_db"] = None
        self._save_gui()

    def recent_nbs(self):
        """[(notebook 的完整位置, 檔案還在不在, 最後修改 = 上次量測)]，最近的在前，最多 10 個。"""
        from ..core import notebooks as NB
        return [(p, os.path.isfile(p), NB.mtime(p) or None) for p in NB.merge(self.gui_settings.get("recent_nbs"), [])]

    def remember_nbs(self, paths):
        from ..core import notebooks as NB
        new = NB.merge(self.gui_settings.get("recent_nbs"), paths)
        if new != self.gui_settings.get("recent_nbs"):
            self.gui_settings["recent_nbs"] = new
            self._save_gui()
        return new

    def forget_nb(self, path):
        self.gui_settings["recent_nbs"] = [p_ for p_ in self.gui_settings.get("recent_nbs") or [] if p_ != path]
        self._save_gui()

    def _find_nbs(self, db_path):
        """開好資料庫之後在背景看：同一個資料夾有沒有量測 notebook → 記住（只讀，不改、不執行）。"""
        if os.environ.get("LTA_SELFTEST"):
            return
        from ..core import notebooks as NB
        from .examples import demo_path
        if NB.norm(db_path) != NB.norm(demo_path()):
            self.submit(lambda: NB.beside(db_path), lambda found: self.remember_nbs(found) if found else None)

    def open_notebook(self, path):
        """用這台電腦平常開 .ipynb 的程式打開（Jupyter、Notebook Launcher…）。"""
        if not os.path.isfile(path):
            self.status(f"找不到：{path}", "warn")
            return False
        self.remember_nbs([path])
        self._open_path(path)
        self.status(f"已用預設的程式打開 {os.path.basename(path)}", "ok")
        return True

    def open_nb_data(self, path):
        """打開這個 notebook 量的資料庫（最新的一個）。"""
        from ..core import notebooks as NB
        dbs = NB.databases(path)
        if not dbs:
            self.status(f"{os.path.basename(path)} 的資料夾裡沒有 .db（還沒量，或資料放在別的地方）", "warn")
            return None
        if hasattr(self, "show_analysis_view"):
            self.show_analysis_view()
        self.open_db(dbs[0])
        return dbs[0]

    def open_folder(self, folder):
        if os.path.isdir(folder):
            self._open_path(folder)
            return True
        self.status(f"找不到資料夾：{folder}", "warn")
        return False

    def nb_menu(self, path, x, y, after=None, opened=None):
        """「量過的 notebook」某一個的右鍵選單。"""
        m = tk.Menu(self.root, tearoff=0)
        ok, folder = os.path.isfile(path), os.path.dirname(path)
        st = lambda on: "normal" if on else "disabled"      # noqa: E731
        m.add_command(label="打開 notebook", state=st(ok), command=lambda: (opened() if opened else None, self.open_notebook(path)))
        m.add_command(label="看它量的資料（最新的 .db）", state=st(ok), command=lambda: (opened() if opened else None, self.open_nb_data(path)))
        m.add_command(label="打開所在的資料夾", state=st(os.path.isdir(folder)), command=lambda: self.open_folder(folder))
        m.add_command(label="複製完整位置", command=lambda: self.copy_text(path, f"已複製：{path}"))
        m.add_separator()
        m.add_command(label="從清單拿掉（不會刪檔案）", command=lambda: (self.forget_nb(path), after() if after else None))
        try:
            m.tk_popup(x, y)
        finally:
            m.grab_release()
        return m

    def recent_menu(self, path, x, y, after=None, opened=None):
        """「最近開過」某一個的右鍵選單：打開、在檔案總管看、複製位置、從清單拿掉。"""
        m = tk.Menu(self.root, tearoff=0)
        ok = os.path.isfile(path)
        folder = os.path.dirname(path)
        m.add_command(label="打開", state="normal" if ok else "disabled", command=lambda: (opened() if opened else None, self.open_db(path)))
        m.add_command(label="打開所在的資料夾", state="normal" if os.path.isdir(folder) else "disabled", command=lambda: self.open_folder(folder))
        m.add_command(label="複製完整位置", command=lambda: self.copy_text(path, f"已複製：{path}"))
        m.add_separator()
        m.add_command(label="從「最近開過」拿掉（不會刪檔案）", command=lambda: (self.forget_db(path), after() if after else None))
        try:
            m.tk_popup(x, y)
        finally:
            m.grab_release()
        return m

    def recent_dbs(self):
        """最近開過、檔案還在的資料庫（上次開的也算）。"""
        out = []
        for p_ in [self.gui_settings.get("last_db")] + list(self.gui_settings.get("recent_dbs") or []):
            if p_ and p_ not in out and os.path.isfile(p_):
                out.append(p_)
        return out[:self.RECENT_N]

    def _open_last_db(self):
        """資料夾（data_root）不在、或裡面沒有 .db：開上次看的那個資料庫（檔案還在才開）。回傳有沒有開。"""
        if self.db is not None or os.environ.get("LTA_SELFTEST"):
            return False
        rec = self.recent_dbs()
        if not rec:
            return False
        self._set_db_list(rec)
        self.open_db(rec[0])
        return True

    def _start_db(self, dbs):
        """v2.85.0（第二份清單）：開軟體時開哪一個資料庫 —— 設定 start_db「上次開的」（預設）：上次關掉時看的那個
        （還在才用）；比它新的資料庫（例如剛開始量）在狀態列說一聲。「最新的」：最後修改的那個（以前的做法）。"""
        newest = dbs[0]
        last = self.gui_settings.get("last_db")
        if self.gui_settings.get("start_db", "上次開的") != "上次開的" or not last or last not in dbs:
            return newest
        if newest != last:
            self.root.after(2500, lambda: self.status(
                f"開了上次看的資料庫；比較新的是 {os.path.basename(newest)}（點上方資料庫選單切換）", "info"))
        return last

    def open_db(self, path, cache=None, sync=False):
        """開啟資料庫：讀 run 清單在背景執行（大檔、雲端同步資料夾也不會卡住畫面）。"""
        if not path:
            return
        if not os.environ.get("LTA_SELFTEST"):             # （自我測試不記）
            rec = self.remember_db(path)
            if self.gui_settings.get("last_db") != path or rec:
                self.gui_settings["last_db"] = path        # v2.85.0：下次開軟體先開這個
                self._save_gui()
        self._open_gen = getattr(self, "_open_gen", 0) + 1
        og = self._open_gen
        self._open_t = time.time()
        self.perf.action = "開資料庫"
        if sync or cache is not None:
            try:
                db = QDB(path)
                runs = db.runs()
            except Exception as e:
                self._open_failed(path, e)
                return
            self._finish_open(db, runs, cache)
            return
        self.status(f"正在讀取 {os.path.basename(path)}…", "busy")
        self._set_busy((0, 0, f"讀取 {os.path.basename(path)}"))
        self.root.config(cursor="watch")

        def work():
            for attempt in range(3):                 # 同步中的檔案可能暫時被鎖住 → 稍等再試
                try:
                    db = QDB(path)
                    runs = db.runs()
                    self._queue.put(("opened", (og, db, runs)))
                    return
                except sqlite3.OperationalError as e:
                    err = e
                    time.sleep(0.8)
                except Exception as e:
                    err = e
                    break
            self._queue.put(("open_failed", (og, path, err)))
        threading.Thread(target=work, daemon=True).start()

    def _open_failed(self, path, e):
        self.root.config(cursor="")
        self._set_busy(None)
        hint = ""
        if isinstance(e, sqlite3.OperationalError):
            hint = "\n\n檔案可能正在被量測程式寫入或雲端同步中，請稍後按「重新整理」再試。"
        messagebox.showerror("無法開啟", f"{path}\n\n{e}{hint}", parent=self.root)
        self.status(f"無法開啟：{e}", "error")

    def _finish_open(self, db, runs, cache=None):
        self.root.config(cursor="")
        self._set_busy(None)
        try:
            if not getattr(self, "_startup_logged", False):
                self._startup_logged = True
                self.perf.record("startup", what="第一次開好資料庫", user_wait=True,        # 含自己選檔的時間，不算慢
                                  s=time.time() - self._t_init, runs=len(runs))
            self.perf.record("open_db", s=time.time() - getattr(self, "_open_t", time.time()), runs=len(runs))
        except Exception:
            _swallowed()
        if self.db is not None:                          # 換資料庫前先把舊的存好（含 Ctrl+Z 紀錄）
            if self._save_job is not None:
                self.root.after_cancel(self._save_job)
            self._save_per_run()
        self._gen += 1
        if isinstance(cache, dict):                     # 舊版留下的 dict
            rc = RunCache(self._cache_budget())
            for k, v in cache.items():
                rc[k] = v
            cache = rc
        self.db, self.cache, self.all_runs = db, (cache if cache is not None else RunCache(self._cache_budget())), runs
        if getattr(self, "_pending_run", None) is not None:   # 別的軟體叫我開這個資料庫的某個 run（v2.54.0）
            self.root.after(300, self._select_pending_run)
        self._tg_done = {r.run_id for r in runs if r.duration_s == r.duration_s}   # 已經量完的不通知
        self._thumb_png = {}
        self._empty_runs = set()                             # v2.150.0：讀過、一個量測值都沒有的 run（清單變淡、一次選很多筆時略過）
        self.__dict__.pop("_thumbs", None)
        self._mtime = db_mtime(db.path)
        self._load_per_run()
        self._snap_col_vals = {}
        self.__dict__.pop("_snap_cache", None)
        self._load_snap_col()                          # 這個資料庫選過清單的「ⓘ 儀器設定」欄：背景讀
        try:
            self._holder_var.set(self.holder())
        except (AttributeError, tk.TclError):
            pass
        channels_ui.update_bar(self)                   # 主要的軸認不出來 → 清單上面提醒（v2.130.0）
        self._update_holder_bar()                      # 有 x / y / z 磁場、還沒選過 holder → 清單上面問
        self._apply_saved_params()
        keep_view = cache is None and self.gui_settings.get("restore_view", True)
        saved_cond = (self._view.get("cond") or {}) if keep_view else {}
        self.cond = {c: saved_cond.get(c, "all") if cache is None else self.cond.get(c, "all") for c in CATS}
        self.cond["1D"] = "all"
        if cache is None:
            have = {r.probe for r in self.all_runs}
            saved_probe = self._view.get("probe") if keep_view else None
            self.probe = saved_probe if saved_probe in have else ("4" if "4" in have or not have else "2")
        if self.category == "2D" and self.cond.get("2D", "all") == "all":
            self.cond["2D"] = self._default_2d_cond()
        self.cond_bar.select(self.cond.get(self.category, "all"), notify=False)
        label = next((k for k, v in self._db_paths.items() if v == db.path), None)
        if label is None:
            label = self.db_label(db.path)
            if label in self._db_paths:
                label = f"{label}（{os.path.basename(os.path.dirname(db.path))}）"
            if label in self._db_paths:
                label = db.path
            self._db_paths[label] = db.path
            self.db_combo["values"] = list(self._db_paths)
        self.db_var.set(label)
        self.root.title(f"低溫量測分析 — {db.name}")
        if cache is None:                                  # 換資料庫：上一個資料庫藏起來的選取、只看選取不帶過來
            self._held_sel = set()
            self._only_sel = None
            big = len(runs) > self.BIG_DB                  # v2.77.0：大的資料庫一開只列最近 7 天（📅 改）
            self._date_filter, self._date_auto = ("days", 7) if big else None, big
            self._group_filter = None                      # v2.124.0：換資料庫 → 🏷 分組的篩選歸零
            self._filter_btn(self._group_btn, "🏷", None)
            self._filter_btn(self._date_btn, "📅", big, "7 天")
        self._bg_known()                                 # 記得的範圍、體檢：清單一出來就是完整的（不是先「…」再一筆一筆補）
        self._fill_tree()
        n2 = sum(r.is_2d for r in runs)
        self.status(f"已開啟 {db.name}：{len(runs)} 筆（1D {len(runs) - n2}、2D {n2}），背景載入中…"
                    + ("　大的資料庫：清單先列最近 7 天（📅 改成全部）" if self._date_filter else ""), "busy")
        self._preload()
        self._find_nbs(db.path)                          # 是哪個 notebook 量的 → 記住（v2.135.0）
        self._welcome()
        if getattr(self, "_start_tile", None):           # 起始頁點了一張範例圖：開好就直接選、直接畫（v2.134.0）
            from . import startpage as _SP
            self.root.after(200, lambda: _SP.run_pending(self))
            keep_view = False
        if cache is None and keep_view:
            self._restore_view()
        if cache is None:
            self._ensure_nonempty_kind()
        if cache is None and self._open_req:
            self.root.after(50, self._apply_open_request)

    def _sweep_temp(self):
        if os.environ.get("LTA_SELFTEST") or self._dead:
            return
        self._bg(lambda: TMP.sweep_old("lta_"), lambda n, err: self._refresh_temp_count())

    def _setup_yeep_links(self):
        """yeep:// 連結（Telegram、其他自製軟體一鍵開啟）：背景註冊到 HKCU，不需要系統管理員；只有 Windows。"""
        if os.name != "nt" or os.environ.get("LTA_NO_YEEP_REGISTER"):
            return
        from ..core import yeepurl

        def work():
            self._yeep_status = yeepurl.setup_lta(TOOL_ROOT)
        threading.Thread(target=work, daemon=True).start()

    def _apply_open_request(self):
        """命令列 --run / --guid / --result、yeep:// 連結、「開啟結果檔」：資料庫開好之後選 run、
        切到當時的分析功能、套回參數；找不到就在狀態列說明（不當掉）。"""
        req, self._open_req = self._open_req, None
        if not req or self.db is None:
            return
        if req.get("problem"):
            self.status(f"⚠ 開啟：{req['problem']}", "error")
            return
        rids = list(req.get("runs") or ([req["run"]] if req.get("run") is not None else []))
        if not rids:
            return
        ids = {r.run_id for r in self.all_runs}
        bad = [r for r in rids if r not in ids]
        if bad:
            rng = f"（這個資料庫有 run {min(ids)}–{max(ids)}）" if ids else "（這個資料庫沒有任何 run）"
            self.status(f"⚠ {self.db.name} 裡沒有 run {'、'.join(map(str, bad))}{rng}", "error")
            rids = [r for r in rids if r in ids]
            if not rids:
                return
        try:
            self.select_run_ids(rids)
        except Exception as e:
            self.status(f"⚠ 選不到 run {rids[0]}：{e}", "error")
            return
        tag = run_span(rids)
        name = req.get("analysis")
        if not name:
            if not bad:
                self.status(f"已開啟 {self.db.name} 的 {tag}", "ok")
            return
        cat = "1D" if not self.db.info(rids[0]).is_2d else "2D"
        a = next((x for x in self.analyses.get(cat, []) if x.name == name), None)
        if a is None:
            self.status(f"已選 {tag}；這一版沒有「{name}」這個功能（可能改名了），請自己選功能", "error")
            return
        try:
            from .guide import goto_feature
            goto_feature(self, a.name)
            n = self.restore_params(req.get("params") or {})
            say = self.restore_steps(req.get("steps"))
            self.status(f"已重現結果：{self.db.name} 的 {tag} ·「{a.name}」，套回 {n} 個參數" + say, "ok")
        except Exception as e:
            traceback.print_exc()
            self.status(f"⚠ 重現結果時出錯：{e}", "error")

    def restore_steps(self, steps):
        """把結果檔裡記的「資料處理」套回來（v2.195.0；以前的結果檔沒有記 → 不動）。回傳要接在狀態列後面的話。"""
        from ..core import pipeline as PL
        if steps is None or getattr(self, "raw_mode", False) or getattr(self, "_keep_steps", False):
            return ""
        old, now = PL.normalize({"on": True, "steps": steps})["steps"], self.steps_now()
        if old == now:
            return ""
        self.set_pipeline({"on": bool(old), "steps": old or PL.normalize(getattr(self, "_pipeline", None))["steps"]})
        return "；資料處理也換成當時的（" + ("、".join(PL.short_tags(old)) or "不處理") + "），Ctrl+Z 可以換回來"

    def restore_params(self, params):
        """把結果檔裡的參數套回目前的功能（不認得的參數略過；逐筆參數依 run 套回）。回傳套用的數量。"""
        a = self.current[self.category]
        glob, per = group_params(a)
        gkeys = {q.key: q for q in glob}
        vals = {}
        from ..core.registry import migrate_store as _mig
        params = _mig(a.store_key, params or {}, whole=True)      # 舊版結果檔的參數名字 → 現在的；那時還沒有的找法選項 → 照那時的
        for k, v in (params or {}).items():
            q = gkeys.get(k)
            if q is None or isinstance(v, dict):
                continue
            v = q.default if v is None else q.restore(v)       # 選項改過文字的換成現在的
            vals[k] = bool(v) if q.kind == "bool" else ("" if v == "" else str(v) if not isinstance(v, str) else v)
        n = len(vals)
        pkeys = {q.key for q in per}
        per_done = False
        for k, mapping in (params or {}).items():
            if k in pkeys and isinstance(mapping, dict) and mapping:
                for rid, v in mapping.items():
                    try:
                        self._set_raw(a.store_key, k, int(rid), "" if v is None else str(v))
                        per_done = True
                    except (TypeError, ValueError):
                        continue
                n += 1
        if vals:
            self.set_params(vals)
        if per_done:
            self._save_per_run()
            self._refresh_item_table()
            self._schedule_plot(delay=50)
        return n

    def open_png_provenance(self, path):
        """從軟體存的 PNG 還原：回到當時的 run、分析功能、參數（圖檔裡只記資料庫檔名和 GUID，所以資料庫要找得到：
        現在開著的、最近開過的資料夾、圖檔旁邊、設定的資料夾）。回傳 info（problem 有字 = 沒還原）。"""
        from ..core import openrun as OR
        data = self.read_png_meta(path)
        out = dict(db=None, runs=[], analysis=None, params=None, problem="")
        if not data:
            out["problem"] = "這張 PNG 裡沒有記錄（不是這個軟體 v2.114.0 之後存的圖，或被別的軟體另存過）"
        else:
            prov = data.get("provenance") or {}
            runs = [int(r["run_id"]) for r in prov.get("runs") or [] if r.get("run_id") is not None]
            if not runs and prov.get("run_id") is not None:
                runs = [int(prov["run_id"])]
            out.update(runs=runs, analysis=(data.get("analysis") or {}).get("name"), params=prov.get("params") or {}, steps=prov.get("steps"))
            guid = prov.get("qcodes_guid") or ""
            name = os.path.basename(str(prov.get("db_path") or ""))
            here = os.path.dirname(os.path.abspath(path))
            cands = ([self.db.path] if self.db else []) + self.recent_dbs()
            hit = next((p_ for p_ in cands if name and os.path.basename(p_) == name
                        and (not guid or OR._guid_in(p_, guid) is not None)), None)
            if hit is None and guid:
                folders = [os.path.dirname(p_) for p_ in cands] + [here, os.path.dirname(here), self.settings.get("data_root")]
                hit, _rid = OR.find_guid(guid, folders)
            if hit:
                out["db"] = os.path.abspath(hit)
            else:
                out["problem"] = f"找不到這張圖用的資料庫 {name or '（沒有記錄）'}：先用「開啟檔案」開那個資料庫，再選一次這張圖"
        if out["problem"]:
            messagebox.showerror("從圖檔還原", out["problem"], parent=self.root)
            self.status(f"⚠ {out['problem']}", "error")
            return out
        self._open_req = dict(runs=out["runs"], analysis=out["analysis"], params=out["params"], steps=out.get("steps"))
        same = self.db is not None and os.path.normcase(os.path.abspath(self.db.path)) == os.path.normcase(out["db"])
        if same:
            self._apply_open_request()
        else:
            self.status(f"從圖檔還原：讀取 {os.path.basename(out['db'])}…", "busy")
            self.open_db(out["db"])
        return out

    def open_result_file(self, path=None):
        """▾ 工具 →「開啟結果檔」：讀 .mtres.json，回到當時的資料庫、run、分析功能和參數，重畫那張圖。"""
        from ..core import openrun as OR
        if path is None:
            path = filedialog.askopenfilename(
                parent=self.root, title="開啟結果檔（重現當時的圖）",
                initialdir=self.gui_settings.get("result_dir") or (self.db.folder if self.db else None),
                filetypes=[("結果檔或軟體存的圖", "*.mtres.json *.png"), ("結果檔", "*.mtres.json"), ("PNG 圖", "*.png"),
                           ("JSON", "*.json")])
        if not path:
            return None
        if str(path).lower().endswith(".png"):                # v2.114.0：軟體存的 PNG 自己記得是怎麼做的
            return self.open_png_provenance(path)
        info = OR.resolve_full(OR.OpenRequest(result=path), self.settings.get("data_root"))
        if info["problem"]:
            messagebox.showerror("開啟結果檔", info["problem"], parent=self.root)
            self.status(f"⚠ {info['problem']}", "error")
            return info
        self._open_req = dict(runs=info["runs"], analysis=info["analysis"], params=info["params"], steps=info.get("steps"))
        from . import paper_ui as PU
        spec = PU.spec_in(path)
        if spec and not getattr(self, "_after_plot_once", None):         # v2.194.0：「論文圖」存的結果檔 → 畫好之後，論文圖視窗照當時的設定打開
            self._after_plot_once = lambda: self.open_paper(spec)
        same = self.db is not None and os.path.normcase(os.path.abspath(self.db.path)) == os.path.normcase(info["db"])
        if same:
            self._apply_open_request()
        else:
            self.status(f"開啟結果檔：讀取 {os.path.basename(info['db'])}…", "busy")
            self.open_db(info["db"])
        return info

    def select_run_ids(self, ids):
        """切到這幾筆 run 的量測方式、種類並選取（篩選把它藏起來時先回到全部）。分成好幾筆量的（beside.Runs）整組選。"""
        ids = list(dict.fromkeys(j for i in ids for j in getattr(i, "ids", (i,))))
        infos = [self.db.info(r) for r in ids]
        first = infos[0]
        self.probe_bar.select(first.probe)
        self.kind_bar.select("1D" if not first.is_2d else f"2D:{first.condition}")
        from .listfilter import clear
        clear(self, ids)
        shown = set(self.tree.get_children())
        missing = [str(r) for r in ids if str(r) not in shown]
        if missing:
            raise ValueError(f"清單裡找不到 run {', '.join(missing)}（可能量測方式或種類不同，請分開選）")
        self.tree.selection_set([str(r) for r in ids])
        self.tree.see(str(ids[0]))
        self._on_select()

    def _preload_order(self):
        """背景先讀哪些：清單上看得到的（新的在前）→ 其他的；大的資料庫（📅 只看幾天）只讀看得到的，其他的要畫才讀。"""
        try:
            shown = [r.run_id for r in sorted(self._visible_runs(), key=lambda r: -r.run_id)]
        except Exception:
            shown = []
        if getattr(self, "_date_filter", None) and len(self.all_runs) > self.BIG_DB:
            return shown
        seen = set(shown)
        return shown + [r.run_id for r in sorted(self.all_runs, key=lambda r: -r.run_id) if r.run_id not in seen]

    WARM = 24                   # 開檔之後先讀進記憶體的筆數（清單上看得到、最新的）：點下去馬上畫

    def _bg_state(self):
        """這個資料庫的背景工作：還有哪幾筆要讀、記在電腦上的範圍和體檢。換資料庫就換一份新的。"""
        st = self.__dict__.get("_preload_st")
        if st is None or st["gen"] != self._gen or st["db"] is not self.db:
            from ..core import rangecache as RC
            st = self._preload_st = dict(gen=self._gen, db=self.db, lock=threading.Lock(), todo=deque(), warm=deque(), shift=deque(), run=False,
                                 changed=set(), told=False, dirty=0, tried=set(), busy=None, disk=RC.load(self.db.path))
        return st

    def _bg_known(self):
        """記得的範圍、體檢先放上去（不用讀資料）。在填清單之前叫，清單一出來就是完整的。"""
        from ..core import rangecache as RC
        st, hd = self._bg_state(), self.__dict__.setdefault("_health", {})
        for r in self.all_runs:
            if r.ranges is None:
                got = RC.get(st["disk"], r)
                if got is not None:
                    r.ranges = got
            key = (self.db.path, int(r.run_id))
            if key not in hd:
                ex = RC.get_extra(st["disk"], r)
                if ex is not None:
                    hd[key] = {"tau": ex["tau"], "data": ex["data"]}
                    if ex["empty"]:
                        self.empty_runs().add(r.run_id)
                        r.ranges = r.ranges or {}
        return st

    def _bg_need(self, st, r, step_on, lite):
        """這一筆還要不要讀：範圍不知道、沒做過體檢、2D 不知道一條幾點（清單有顯示「每步」才需要）。"""
        if r.ranges is None:
            return True
        if self._bg_regrid(st, r) and step_on:
            return True
        return not lite and self.gui_settings.get("health_marks", True) and (self.db.path, int(r.run_id)) not in self._health

    @staticmethod
    def _bg_regrid(st, r):
        """v2.150.0 以前記的 2D 範圍沒有「一條幾點」：讀一次補上（讀了還是看不出來的不要一直讀）。"""
        return bool(r.ranges and len(r.setpoints) == 2 and not any(len(v) > 3 for v in r.ranges.values()) and (r.run_id, r.n_points) not in st["tried"])

    def _preload(self, ids=None):
        """背景讀每一筆還不知道的東西：掃描範圍、資料體檢（清單的「△」）、是不是空的。ids = 只看這幾筆（新的、有變的）。

        v2.165.0（使用者 2026-12-26：「到 400 多筆，軟體會卡頓」）重寫：
        - 讀過一次就記在這台電腦（core/rangecache，照 GUID ＋ 點數），下次開同一個資料庫不用再讀；
          以前每次開檔都為了滑鼠提示的小縮圖把每一筆重讀一遍（400 筆約 25 秒）→ 縮圖改成滑鼠停在那一列時才畫（_thumb_ahead）；
        - 正在量的時候只補新的、有變的那幾筆，不再每 10 秒從頭跑一遍；同一個資料庫同時只有一條執行緒；
        - 主執行緒只改有變的那幾列（以前每讀 10 筆就把整張清單檢查一遍：400 筆 = 40 次）；
        - 使用者正在操作、正在算圖時先讓路。"""
        if not self.db:
            return
        st = self._bg_known()
        by = {r.run_id: r for r in self.all_runs}
        step_on, lite = "step" in (getattr(self, "_tree_shown", None) or ()), self.lite
        order = [i for i in (self._preload_order() if ids is None else sorted(ids, reverse=True)) if i in by]
        todo = [i for i in order if self._bg_need(st, by[i], step_on, lite)]
        with st["lock"]:
            if ids is None:
                st["todo"] = deque(todo)
                st["warm"] = deque(i for i in order[:self.WARM if not lite else 6] if i not in self.cache)
            else:                                            # 新的排前面；還在排隊的不要排兩次
                left = set(st["todo"])
                st["todo"].extendleft(i for i in reversed(todo) if i not in left)
        self._bg_show(st)
        self._bg_start(st)

    def _bg_warm(self, ids):
        """等一下可能會看的（選到的上一筆、下一筆）先讀進記憶體：↑ ↓ 換 2D 色圖時不用等讀檔。"""
        st = self.__dict__.get("_preload_st")
        if st is None or st["gen"] != self._gen:
            return
        ids = [int(i) for i in ids if int(i) not in self.cache]
        if ids:
            with st["lock"]:
                st["warm"] = deque(ids + [i for i in st["warm"] if i not in ids][:self.WARM])
            self._bg_start(st)

    def _bg_start(self, st):
        with st["lock"]:
            if st["run"] or not (st["todo"] or st["warm"] or st["shift"]):
                return
            st["run"] = True
        threading.Thread(target=self._bg_work, args=(st,), daemon=True, name="lta-preload").start()

    def _at_work(self):
        """現在有沒有正在讀要畫的資料、正在算圖。被後來的取代掉的不算：讀到一半又選了別筆時，_loading／_compute_job 會留著舊的號碼，
        只看「是不是 None」的話背景讀檔會以為一直在忙，每一筆都白等 0.8 秒（雲端 Windows 3.9 抓到的）。"""
        gen, job, load = self._compute_gen, self._compute_job, getattr(self, "_loading", None)
        return (job is not None and job.get("gen") == gen) or (load is not None and load == gen)

    def _bg_yield(self, st):
        """讀下一筆之前：使用者正在操作（0.4 秒內有動滑鼠、按鍵）或正在算圖就先等，最多等 0.8 秒（一直動也不會完全不做）。"""
        end = time.monotonic() + 0.8
        while time.monotonic() < end and st["gen"] == self._gen and not self._dead:
            if not self._at_work() and time.monotonic() - Tooltip.last_user > 0.4:
                break
            time.sleep(0.03)
        time.sleep(0.002)

    def _bg_work(self, st):
        from ..core import rangecache as RC
        while True:
            with st["lock"]:
                over = st["gen"] != self._gen or self._dead
                full = bool(st["todo"])
                line = st["todo"] or st["warm"] or st["shift"]                # 先範圍、體檢，再預先讀，最後才算每張磁場圖的偏移（v2.185.0）
                shift = not full and not st["warm"]
                rid = None if over or not line else line.popleft()
                st["busy"] = rid if full else None
                if rid is None and (over or not st["dirty"]):
                    st["run"] = False
            if rid is None:
                if st["dirty"]:                              # 做完了（或換資料庫了）：記到電腦上，再看一次有沒有新的
                    st["dirty"] = 0
                    RC.save(st["db"].path, st["disk"])
                    if not over:
                        continue
                self._bg_tell(st)
                return
            self._bg_yield(st)
            try:
                if shift:
                    from . import offset_ui as SH
                    SH.work(self, st, rid)
                else:
                    self._bg_one(st, rid, full)
            except MemoryError:
                self.cache.clear()
                self._queue.put(("status", ("記憶體不足：已清空資料快取，停止背景預讀（要畫的資料還是會讀）", "warn")))
                with st["lock"]:
                    st["todo"].clear()
                    st["warm"].clear()
            except Exception:
                _swallowed()
            if st["dirty"] >= 100:
                st["dirty"] = 0
                RC.save(st["db"].path, st["disk"])

    def _bg_one(self, st, rid, full):
        """讀一筆。full = 補範圍、體檢；不是的話只是先放進記憶體。"""
        from ..core import rangecache as RC
        db, cache = st["db"], self.cache
        try:
            info = db.info(rid)
        except KeyError:
            return
        ds = cache.get(rid)
        if ds is None:
            if not full and cache.total >= cache.budget * 0.6:
                return
            ds = db.load(rid)
            if st["gen"] != self._gen:
                return
            if cache.fits(ds, 0.6):
                cache[rid] = ds
        if not full:
            return
        over = info.duration_s == info.duration_s                 # 量完的才記在電腦上（還在量的會變）
        if is_empty(ds):
            # v2.150.0：一個點都沒有的 run（正在量、被中斷）：記下來就好，不要去畫、去檢查
            self.empty_runs().add(rid)
            info.ranges = info.ranges or {}
            self.__dict__.setdefault("_health", {}).setdefault((db.path, int(rid)), {"tau": None, "data": []})
            if over:
                RC.put_extra(st["disk"], info, empty=True)
        else:
            self.empty_runs().discard(rid)
            if info.ranges is None or self._bg_regrid(st, info):
                st["tried"].add((rid, info.n_points))
                info.ranges = compute_ranges(ds)
            self._health_from(db, rid, ds)                        # v2.81.0：資料體檢
            if over:
                h = self._health.get((db.path, int(rid))) or {}
                RC.put(st["disk"], info)
                RC.put_extra(st["disk"], info, h.get("tau"), h.get("data") or ())
        st["dirty"] += 1 if over else 0
        with st["lock"]:
            st["changed"].add(rid)
        self._bg_tell(st)

    def _bg_tell(self, st):
        """請主執行緒更新畫面：還沒處理上一次的通知就不再送（好幾筆一起更新）。"""
        with st["lock"]:
            if st["told"]:
                return
            st["told"] = True
        self._queue.put(("loaded", st))

    def _bg_show(self, st):
        """主執行緒：把背景讀到的補到清單上（只動那幾列）、更新「已載入」。"""
        if st is not self.__dict__.get("_preload_st") or st["gen"] != self._gen:
            return
        with st["lock"]:
            ids, st["changed"], st["told"] = st["changed"], set(), False
            left = len(st["todo"]) + (st["busy"] is not None)
        n = len(self.all_runs)
        self.load_chip.set(f"已載入 {n - left}/{n}" if left else f"✓ 已載入 {n}/{n}", fg=T.WARNING if left else T.SUCCESS)
        self._load_tip_text = f"{self.cache.usage_text()}；其餘的 run 要畫時再從檔案讀" + ("（舊電腦模式）" if self.lite else "")
        from . import offset_ui as SH
        SH.show(self, st)                                    # 每張磁場圖的偏移（v2.185.0）
        if ids:
            self._update_range_cells(ids)
            if not left:
                self._set_rail.fill()                        # 範圍讀完了才知道哪幾趟是同一次（v2.224.0）
        if not left:
            SH.queue(self)
        if not left and self.status_var.get().endswith("背景載入中…"):
            self.status(self.status_var.get().replace("背景載入中…", "全部載入完成"), "ok")

    # ---------------------------------------------------------------- 記憶體上限、舊電腦模式
    LITE_CHOICES = ["自動", "開", "關"]

    @property
    def lite(self):
        """舊電腦模式：設定「自動」時，記憶體 < 8 GB 或 CPU ≤ 4 核就開。"""
        mode = self.gui_settings.get("lite_mode", "自動")
        if mode == "開":
            return True
        if mode == "關":
            return False
        from .app import App                             # （在這裡才拿：app.py 載入時會先載入這個檔）
        if not hasattr(App, "_old_pc"):
            App._old_pc = sysinfo.is_old_pc()
        return App._old_pc

    def _cache_budget(self):
        mb = self.gui_settings.get("cache_mb")
        try:
            if mb not in (None, "", "自動"):
                return max(int(float(mb)), 64) * 1024 ** 2
        except (TypeError, ValueError):
            pass
        return sysinfo.cache_budget(self.lite)

    def _apply_lite_rc(self):
        import matplotlib as mpl
        mpl.rcParams["agg.path.chunksize"] = 10000          # 非常多點的線分段畫，避免 Agg 溢位而出錯
        mpl.rcParams["path.simplify"] = True
        mpl.rcParams["path.simplify_threshold"] = 0.5 if self.lite else 1 / 9

    LITE_MAX_POINTS = 4000

    def _decimate_lines(self, fig):
        """舊電腦模式：螢幕上一條線超過 4000 點時先抽點（每一段保留最大、最小值，尖峰不會不見）。
        存圖時會換回全部的點（見 _full_data）。"""
        if not self.lite:
            return
        n_max = self.LITE_MAX_POINTS
        axes = list(fig.axes)
        for ax in axes:                                      # 只看資料線（以前 findobj 連每一根刻度都翻一遍，每張圖多約 20 ms）
            axes += [c for c in getattr(ax, "child_axes", ()) if c not in axes]
        for ln in [ln_ for ax in axes for ln_ in getattr(ax, "lines", ())]:
            if getattr(ln, "lta_full", None) is not None:
                continue
            x, y = ln.get_xdata(orig=True), ln.get_ydata(orig=True)
            try:
                x, y = np.asarray(x, float), np.asarray(y, float)
            except (TypeError, ValueError):
                continue
            if x.ndim != 1 or len(x) <= n_max or len(x) != len(y):
                continue
            bins = n_max // 2
            edges = np.linspace(0, len(x), bins + 1).astype(int)
            idx = []
            for a, b in zip(edges[:-1], edges[1:]):
                if b <= a:
                    continue
                seg = y[a:b]
                if not np.isfinite(seg).any():
                    idx.append(a)
                    continue
                i1, i2 = a + int(np.nanargmin(seg)), a + int(np.nanargmax(seg))
                idx.extend(sorted((i1, i2)))
            idx = np.unique(np.r_[0, idx, len(x) - 1])
            ln.lta_full = (x, y)
            ln.set_data(x[idx], y[idx])

    MAP_MAX_SIDE = 1400          # 螢幕上的色圖每邊最多幾格（再多螢幕也顯示不出來，只會變慢）

    def _decimate_maps(self, fig):
        """很大的色圖（例如 3000 × 2000）：螢幕上先用每隔幾格取一格的版本畫（快很多），
        存圖、複製圖時換回完整解析度（見 _full_data）；滑鼠讀值、色階直方圖一律用完整的資料。"""
        lim = int(self.gui_settings.get("map_max_side", self.MAP_MAX_SIDE) or 0)
        if lim <= 0:
            return
        for ax in fig.axes:
            for im in ax.images:
                if getattr(im, "lta_grid", None) is None or getattr(im, "lta_fullimg", None) is not None:
                    continue
                A = im.get_array()
                if A is None or A.ndim != 2 or max(A.shape) <= lim:
                    continue
                ky, kx = (max(1, int(np.ceil(n / lim))) for n in A.shape)
                im.lta_fullimg = A
                im.set_data(A[::ky, ::kx])

    def _full_data(self, fig):
        """存圖前：把抽點的線、降解析度的色圖換回全部的資料。回傳還原用的函式。"""
        import matplotlib.lines as mlines
        swapped, imgs = [], []
        for ln in fig.findobj(mlines.Line2D):
            full = getattr(ln, "lta_full", None)
            if full is not None:
                swapped.append((ln, ln.get_xdata(orig=True), ln.get_ydata(orig=True)))
                ln.set_data(*full)
        for ax in fig.axes:
            for im in ax.images:
                full = getattr(im, "lta_fullimg", None)
                if full is not None:
                    imgs.append((im, im.get_array()))
                    im.set_data(full)

        def undo():
            for ln, x, y in swapped:
                ln.set_data(x, y)
            for im, small in imgs:
                im.set_data(small)
        return undo

    def _cancel_busy(self):
        """✕ 取消：丟掉正在讀的資料 / 正在算的分析（畫面維持原樣）。"""
        self._compute_gen += 1
        self._compute_job = None
        self._set_busy(None)
        self.root.config(cursor="")
        self.status("已取消", "warn")

    def _memory_error(self, where=""):
        import gc
        self.cache.clear()
        self._thumb_png.clear()
        self.__dict__.pop("_thumbs", None)
        gc.collect()
        self._set_busy(None)
        self.root.config(cursor="")
        msg = ("電腦記憶體不夠了，已經清空資料快取。\n"
               "建議：少選幾筆、到 ⚙ 設定 打開「舊電腦模式」，或把快取上限調小。")
        self._message("記憶體不足" + (f"（{where}）" if where else ""), msg, error=True)
        self.status("記憶體不足：已清空資料快取", "error")

    def refresh(self):
        """F5：現在就重新讀一次（全部）。正在量的時候自動更新走 _live_check（在背景讀，只讀新的）。"""
        if not self.db:
            self._scan_dbs()
            return
        try:
            m = db_mtime(self.db.path)
            runs, _new, changed = self.db.update_runs(full=True)
        except Exception as e:
            self.status(f"重新整理失敗：{e}", "error")
            return
        self._apply_runs(runs, changed, m, say=True)

    def _apply_runs(self, runs, changed, mtime, say=False):
        """新讀到的 run 清單 → 畫面。只動有變的：新的列插進去、有變的列改字；畫著的 run 沒有變就不重畫
        （v2.165.0：以前每次都整張清單重建、整張圖重畫、400 筆重讀，正在量的時候每 10 秒停一次）。"""
        old = {r.run_id: r.n_points for r in self.all_runs}
        new = [r.run_id for r in runs if r.run_id not in old]
        changed = {i for i in changed if i in old} | {r.run_id for r in runs if r.run_id in old and old[r.run_id] != r.n_points}
        gone = set(old) - {r.run_id for r in runs}
        for rid in changed | gone:
            self.cache.pop(rid, None)
            self.empty_runs().discard(rid)               # 有新的點了：重新看
            (self.__dict__.get("_health") or {}).pop((self.db.path, int(rid)), None)
        self.all_runs = runs
        self._mtime = mtime
        try:
            self._notify_finished_runs(runs, getattr(self, "_tg_done", None))
        except Exception:
            traceback.print_exc()
        fresh = getattr(self, "_fresh_runs", None)
        if fresh is None:
            fresh = self._fresh_runs = {}
        elsewhere, is_new = {}, set(new)
        for r in runs:                         # 新量測放在別的分類：那一格標「🆕 N」，狀態列說在哪裡（使用者 2026-12-15：以為沒更新）
            if r.run_id in is_new:
                kind = "1D" if not r.is_2d else f"2D:{r.condition}"
                if kind != self._current_kind() or r.probe != self.probe:
                    fresh[r.run_id] = (r.probe, kind)
                    title = dict((k, t) for k, t, _a in self.KINDS).get(kind, kind)
                    if r.probe != self.probe:
                        title = ("4 點量測" if r.probe == "4" else "2 點量測") + " · " + title
                    elsewhere.setdefault(title, []).append(r.run_id)
        self._bg_known()
        if new or gone or say or not self._refresh_rows(changed):
            self._fill_tree()
        elif changed:                                        # 開始的時間晚一點才寫進資料庫的、多了幾點的：左邊的日期、括號跟著改（v2.224.0：以前日期一直是「—」）
            self._day_rail.fill()
            self._set_rail.fill()
        if new and self.snap_col():                    # 新的 run：清單的「ⓘ 儀器設定」欄也讀一下
            self._load_snap_col()
        if new:
            self._update_holder_bar()
        self._preload(None if say else is_new | changed)
        if new or say:                                 # 同一筆多了幾點：圖下面的「● 量測中…」會寫，不用每次都說
            where = "；".join(f"run {', '.join(map(str, ids))} 在「{t}」" for t, ids in elsewhere.items())
            where += "，點左邊那一格看" if where else ""
            gf = getattr(self, "_group_filter", None)
            if gf and gf[0] in ("dev", "wire"):         # v2.166.0：清單只看一個樣品時，新的 run 是別的樣品的 → 說一聲（不然以為沒更新）
                from . import device_ui
                ok_, (_d, at, _l) = device_ui.predicate(self, gf), device_ui.index(self)
                other = [r.run_id for r in runs if r.run_id in is_new and not ok_(r)]
                if other:
                    names = sorted({device_ui.title(self, at[i]) if i in at else "沒寫接點" for i in other})
                    where += ("；" if where else "") + f"run {', '.join(map(str, other))} 是「{'、'.join(names)}」，清單現在只看{self.group_filter_text()}"
            self.status(f"已重新整理：{len(runs)} 筆" + (f"，新增 run {', '.join(map(str, new))}" if new else "")
                        + (f"（{where}）" if where else ""), "ok")
        shown = {int(i) for i in self.tree.selection()} | set(self._plotted_ids())
        if new and self.gui_settings.get("follow_new", False):     # v2.110.0：跟著量——有新的 run 就選它、畫它
            self.follow_run(max(new))
        elif self.autoplot_var.get() and self.tree.selection() and (say or shown & (changed | gone)):
            self._schedule_plot() if say else self._plot_when_quiet()

    def _plot_when_quiet(self, until=None):
        """正在看的那一筆有新的點、要重畫：使用者正在操作（0.6 秒內有動滑鼠、按鍵）就等他停一下再畫，最多等 5 秒。
        大的 2D 色圖重畫一次要 0.2～0.3 秒，剛好在打字、拖曳時就會頓一下（v2.165.0）。"""
        now = time.monotonic()
        until = until or now + 5.0
        self._cancel_quiet()
        if now < until and now - Tooltip.last_user < 0.6:
            self._quiet_job = self.root.after(200, lambda: self._plot_when_quiet(until))
            return False
        self._schedule_plot()
        return True

    def _cancel_quiet(self):
        job, self._quiet_job = getattr(self, "_quiet_job", None), None
        if job is not None:
            try:
                self.root.after_cancel(job)
            except tk.TclError:
                pass

    def follow_run(self, rid):
        """選最新的那筆 run 並畫出來（「跟著量」；清單裡看不到它——在別的分類、被篩掉——就不動）。回傳有沒有選。"""
        iid = str(rid)
        if not self.tree.exists(iid):
            return False
        self.tree.selection_set(iid)
        self.tree.see(iid)
        self.tree.focus(iid)
        self._schedule_plot()
        return True

    def _auto_update(self):
        if self._dead:
            return
        try:
            pending = self._restart_pending()
            if pending != getattr(self, "_last_pending", None):
                self._last_pending = pending
                self._set_version_badge(self._update_info["latest"] if self._update_info else None)
                if pending:
                    self.status(f"資料夾裡已經是 v{pending}，重新開啟軟體就會套用（點左上角版本標籤）", "warn")
                    self._auto_restart(pending)
        except Exception:
            _swallowed()
        try:
            self._watch_tick = getattr(self, "_watch_tick", 0) + 1
            # 每分鐘看一次資料夾有沒有新的 .db；掃一次要 3 秒以上的，隔 20 倍的時間再掃（v2.165.0：不要一直佔著硬碟）
            every = max(6, int(getattr(self, "_walk_s", 0.0) * 20 / 10))
            if self.auto_var.get() and self._watch_tick % every == 0:
                self._watch_new_dbs()
            if self._watch_tick % 30 == 1:                                 # 每 5 分鐘補傳離線時排隊的通知
                self._flush_telegram()
            elif self._watch_tick % 3 == 2:
                self._refresh_net()                                          # 排隊幾則、離線模式（別的軟體可能改了開關）
            if getattr(self, "_offline", False) and self._watch_tick % 6 == 3:   # 離線中：每分鐘看網路回來了沒
                self._probe_network()
        finally:
            self.root.after(10000, self._auto_update)

    # ------------------------------------------------------------------ ⓘ 儀器設定：加到圖上、清單的一欄
    def _snap_flat(self, rid):
        """這一筆的儀器設定（{路徑: 值文字}），讀過就記著（量測中的那筆每次重新讀）。"""
        cache = self.__dict__.setdefault("_snap_cache", {})
        key = (getattr(self.db, "path", ""), int(rid))
        if key in cache and not self._run_in_progress(rid):
            return cache[key]
        try:
            d = dict(SNP.flatten(self.db.snapshot(int(rid)) or {}))
        except Exception:
            d = {}
        cache[key] = d
        return d

    def snap_fig_paths(self):
        return [tuple(p) for p in (self._view.get("snap_fig") or []) if p]

    def set_snap_on_fig(self, path, on=True, replot=True):
        """ⓘ 儀器設定的某一項加到圖上（標題下面一行）／拿掉；依資料庫記住。"""
        path = list(path)
        cur = [list(p) for p in (self._view.get("snap_fig") or [])]
        if on and path not in cur:
            cur.append(path)
        elif not on:
            cur = [p for p in cur if p != path]
        self._view["snap_fig"] = cur
        self._save_per_run()
        self.status(("加到圖上：" if on else "從圖上拿掉：") + SNP.short_name(path) + "（標題下面那一行）", "ok")
        if replot and self.result is not None and self.tree.selection():
            self.plot()

    def snap_fig_line(self, items):
        paths = self.snap_fig_paths()
        if not paths or self.db is None:
            return ""
        ids = []
        for it in items or []:
            rid = getattr(getattr(it, "info", None), "run_id", None)
            if rid is not None and rid not in ids:
                ids.append(rid)
        flats = [self._snap_flat(r) for r in ids]
        return SNP.fig_line([(p, [f.get(p, "") for f in flats]) for p in paths], paths)

    def snap_col(self):
        p = self._view.get("snap_col") if isinstance(getattr(self, "_view", None), dict) else None
        return tuple(p) if p else None

    def set_snap_col(self, path):
        """run 清單多一欄「ⓘ 儀器設定的某一項」（None = 拿掉）；背景讀每一筆的值，可以排序、搜尋框篩選。"""
        self._view["snap_col"] = list(path) if path else None
        self._snap_col_vals = {}
        self._save_per_run()
        self._apply_range_columns()
        self._fill_tree()
        if path:
            self._load_snap_col()
            self.status(f"清單多一欄「ⓘ {SNP.short_name(path)}」：點欄名排序；搜尋框打 {SNP.short_name(path)}=-20..-10 篩選", "ok")
        else:
            self.status("拿掉清單的儀器設定欄", "ok")

    def _load_snap_col(self):
        """背景讀每一筆的那一項（讀完一次更新清單）；資料庫很大時不會卡住畫面。"""
        path, db = self.snap_col(), self.db
        if not path or db is None:
            return
        gen = self.__dict__["_snap_gen"] = getattr(self, "_snap_gen", 0) + 1
        runs = [r.run_id for r in db.runs()]

        def work():
            out = {}
            for rid in runs:
                try:
                    out[rid] = dict(SNP.flatten(db.snapshot(rid) or {})).get(path, "—")
                except Exception:
                    out[rid] = "—"
            return out

        def done(vals):
            if gen != getattr(self, "_snap_gen", 0) or db is not self.db:
                return
            self._snap_col_vals = vals
            self._fill_tree()
        self.submit(work, done)

    def submit(self, work, done):
        """背景執行 work()，做完在主執行緒呼叫 done(結果)（Tk 只能在主執行緒碰）。"""
        def run():
            try:
                res = work()
            except Exception:
                traceback.print_exc()
                return
            self._queue.put(("call", (done, res)))
        threading.Thread(target=run, daemon=True).start()

    def _snap_key(self, rid):
        v = self._snap_col_vals.get(rid, "")
        n = SNP.number(v)
        return (n is None, n if n is not None else 0.0, str(v), rid)

    def _snap_filter(self, tok):
        """搜尋框的「名稱=值」「名稱=a..b」「名稱>a」對儀器設定那一欄（名稱 = 欄名，或打「儀器」）；不是 → None。"""
        path = self.snap_col()
        if not path:
            return None
        m = re.fullmatch(r"([^=<>]+)(=|>=|<=|>|<)(.+)", tok)
        if not m:
            return None
        key = m.group(1).strip().lower()
        if key not in (SNP.short_name(path).lower(), path[-1].lower(), "儀器"):
            return None
        op, rhs = m.group(2), m.group(3).strip()
        vals = self._snap_col_vals

        def num(x):
            try:
                return float(x)
            except ValueError:
                return None
        if op == "=" and ".." in rhs:
            a_, b_ = (num(x) for x in rhs.split("..", 1))
            return lambda rid: (SNP.number(vals.get(rid)) is not None and (a_ is None or SNP.number(vals.get(rid)) >= a_)
                                and (b_ is None or SNP.number(vals.get(rid)) <= b_))
        target = num(rhs)
        if target is None:
            return lambda rid: rhs.lower() in str(vals.get(rid, "")).lower()
        cmp = {"=": lambda v: abs(v - target) <= 1e-9 * max(1.0, abs(target)), ">": lambda v: v > target,
               "<": lambda v: v < target, ">=": lambda v: v >= target, "<=": lambda v: v <= target}[op]
        return lambda rid: SNP.number(vals.get(rid)) is not None and cmp(SNP.number(vals.get(rid)))

    # ------------------------------------------------------------------ 量測中自動更新（間隔可以改）
    LIVE_CHOICES = (2, 5, 10, 30, 60)

    # ---------------------------------------------------------------- 垃圾回收（v2.165.0）
    GC_AUTO = (50000, 20, 100)      # 平常不讓 Python 自己挑時間（預設 700）；一直沒有空閒時（一次存幾百張圖）的保險

    def _gc_idle(self):
        """Python 的垃圾回收改成使用者停手的時候、在主執行緒做。

        以前 Python 自己挑時間：做到一半整個停 0.08 秒以上（量到每十幾個動作一次），有時候還在背景執行緒做，
        碰到介面的物件就出錯（main thread is not in main loop）。介面本身十幾萬個固定的物件用 gc.freeze 先記下來，不用每次重看。"""
        if self._dead:
            return
        try:
            now = time.monotonic()
            quiet = now - Tooltip.last_user
            if quiet > 0.5 and self._plot_job is None and not self._at_work():
                if not getattr(self, "_gc_froze", 0.0) or (getattr(self, "_gc_slow", False) and quiet > 5 and now - self._gc_froze > 60):
                    gc.unfreeze()                            # 第一次，或後來又多了很多一直在用的物件
                    gc.collect()
                    gc.freeze()
                    gc.set_threshold(*self.GC_AUTO)
                    self._gc_froze, self._gc_slow, self._gc_draws = now, False, getattr(self, "_draw_n", 0)
                elif getattr(self, "_draw_n", 0) != self._gc_draws:       # 畫過新的圖：舊的那張（色圖的陣列很大）收掉
                    self._gc_draws = self._draw_n
                    gc.collect()
                    self._gc_slow = time.monotonic() - now > 0.03
                else:
                    gc.collect(1)
        except Exception:
            _swallowed()
        finally:
            try:
                self.root.after(1500, self._gc_idle)
            except tk.TclError:
                pass

    @staticmethod
    def _gc_back():
        """關軟體、換配色重建介面：回到 Python 平常的做法（舊介面的物件才收得掉）。"""
        gc.unfreeze()
        gc.set_threshold(700, 10, 10)

    def _release_db(self):
        """關軟體、重建介面：看資料庫有沒有新資料用的那條連線關掉（開著的話 Windows 上那個 .db 搬不動、刪不掉）。"""
        dv = getattr(self, "_dv", None)
        if dv is not None:
            dv.close()

    def live_s(self):
        """量測中自動更新：每幾秒看一次資料庫（⚙ 設定、右鍵「量測中自動更新」可以改；預設 10）。"""
        try:
            v = int(float(self.gui_settings.get("live_s", 10)))
        except (TypeError, ValueError, AttributeError):
            v = 10
        return min(max(v, 1), 600)

    def set_live_s(self, sec):
        self.gui_settings["live_s"] = int(sec)
        try:
            ST.save_settings(self.gui_settings)
        except Exception:
            _swallowed()
        self.status(f"量測中自動更新：每 {int(sec)} 秒看一次資料庫", "ok")
        self._update_live_badge()

    def _live_menu(self, x, y):
        m = tk.Menu(self.root, tearoff=0)
        cur = self.live_s()
        m.add_command(label="量測中自動更新：每幾秒看一次", state="disabled")
        for sec in self.LIVE_CHOICES:
            m.add_command(label=("● " if sec == cur else "　 ") + f"{sec} 秒" + ("（預設）" if sec == 10 else ""),
                          command=lambda s_=sec: self.set_live_s(s_))
        try:
            m.tk_popup(x, y)
        finally:
            try:
                m.grab_release()
            except tk.TclError:
                pass

    def _live_loop(self):
        """每 live_s 秒：資料庫有變（量測程式寫了新的點）就重新讀、重畫。"""
        if self._dead:
            return
        try:
            if self.auto_var.get() and self.db:
                self._live_check()
        except Exception:
            _swallowed()
        finally:
            try:
                self.root.after(self.live_s() * 1000, self._live_loop)
            except tk.TclError:
                pass

    def _live_check(self):
        """看資料庫有沒有新的點，有就讀（都在背景：檔案在同步、被量測程式鎖住時以前畫面會跟著停住；v2.165.0）。
        上一次還沒看完就不重複看。回傳有沒有開始看。"""
        if getattr(self, "_live_busy", False) or self._mtime is None:
            return False
        db, gen, last = self.db, self._gen, self._mtime
        self._live_busy = True

        def work():
            try:
                if not os.path.exists(db.path):
                    return None
                m = db_mtime(db.path)
                if m == last:
                    return None
                if not self._db_really_changed():            # 檔案時間變了但沒有新資料（checkpoint）：不重讀
                    return m, None
                return m, db.update_runs()
            except Exception:
                _swallowed()
                return None

        def done(res):
            self._live_busy = False
            if res is None or self._dead or gen != self._gen or db is not self.db:
                return
            m, got = res
            if got is None:
                self._mtime = m
                return
            self._apply_runs(got[0], got[2], m)
        self.submit(work, done)
        return True

    def _db_really_changed(self):
        """v2.84.0（改進清單第 41 項）：PRAGMA data_version —— 量測程式寫了新資料才重讀；
        只是檔案時間變了（WAL checkpoint）不重讀，舊電腦也不會變慢（core/dbwatch.py）。"""
        from ..core.dbwatch import DataVersion
        if getattr(self, "_dv", None) is None:
            self._dv = DataVersion()
        return self._dv.changed(getattr(self.db, "path", None))

    def _warn_dirs(self, quiet=False):
        """畫好的 run 裡，實驗描述寫的磁場方向（By、Bz）和實際磁鐵不一樣 → 狀態列提醒（等「完成」那行之後），
        圖上方的一鍵按鈕多一顆「改描述的顯示」。"""
        msgs, bad = [], []
        for rid in self._plotted_ids():
            try:
                w = self.run_dir_warning(self.db.info(rid))
            except Exception:
                w = ""
            if w:
                msgs.append(f"run {rid}：{w}")
                bad.append(rid)
        self._dir_warn_text = "；".join(msgs)
        acts = [a_ for a_ in (getattr(self, "_fix_list", None) or []) if not str(a_[0]).startswith("✎ 改描述的顯示")]
        if bad:
            acts.append(("✎ 改描述的顯示（照實際的磁鐵方向，資料庫不動）", lambda b_=tuple(bad): self.fix_desc_dir(b_)))
            seg_ids, seg_name = self.seg_warn_ids(bad[0])
            if len(set(seg_ids) - set(bad)) > 0:              # 同一段還有別筆也寫錯：一次改完
                acts.append((f"✎ {seg_name}全部改（{len(seg_ids)} 筆）", lambda s_=tuple(seg_ids): self.fix_desc_dir(s_)))
        if [t for t, _f in acts] != [t for t, _f in (getattr(self, "_fix_list", None) or [])]:
            self._show_fixes(acts)
        if msgs and not quiet:
            text = "⚠ " + "；".join(msgs[:2]) + ("…" if len(msgs) > 2 else "") + "（描述寫錯就不用管；磁鐵接錯要檢查）"
            try:
                self.root.after(1, lambda: self.status(text, "warn"))
            except tk.TclError:
                pass

    def _draw_live_scan(self, on):
        """量測中：色圖上用細線標出最新量到的那一條掃描（不會存進圖檔、不會被複製）。"""
        changed = False
        for ax in list(getattr(self.fig, "axes", []) or []):
            for art in list(ax.lines) + list(ax.texts):
                if art.get_gid() == "lta_live":
                    art.remove()
                    changed = True
            last = getattr(ax, "_lta_last_scan", None) if on else None
            if not last:
                continue
            how, x = last
            kw = dict(color="#f97316", lw=0.9, alpha=0.6, ls=(0, (4, 3)), gid="lta_live")   # 虛線、半透明：底下的資料看得到
            if how == "h":
                ax.axhline(x, **kw)
                ax.text(0.995, x, "最新 ", transform=ax.get_yaxis_transform(), ha="right", va="bottom",
                        color="#f97316", fontsize=7, gid="lta_live", clip_on=True)
            else:
                ax.axvline(x, **kw)
                ax.text(x, 0.01, " 最新", transform=ax.get_xaxis_transform(), ha="left", va="bottom",
                        color="#f97316", fontsize=7, gid="lta_live", clip_on=True)
            changed = True
        if changed:
            try:
                self.canvas.draw_idle()
            except Exception:
                _swallowed()

    def empty_runs(self):
        return self.__dict__.setdefault("_empty_runs", set())

    def run_is_empty(self, r):
        """這筆還沒有資料點（清單上變淡；一次選很多筆時略過）：點數是 0，或讀過、量測值全部是空的。"""
        return r.n_points == 0 or r.run_id in self.empty_runs()

    def live_run_id(self):
        """正在量的那一筆的 run 編號（沒有 → None）：資料庫最後一筆、沒有完成時間、15 分鐘內有寫入。整張清單只問一次。"""
        try:
            runs = self.db.runs()
            if not runs:
                return None
            last = max(runs, key=lambda r: r.run_id)
            if last.duration_s == last.duration_s or time.time() - db_mtime(self.db.path) >= 900:
                return None
            return last.run_id
        except Exception:
            return None

    def _run_in_progress(self, rid):
        """這筆還在量：沒有完成時間、是資料庫最後一筆、資料庫 15 分鐘內有寫入（量到一半中斷的舊資料不算）。"""
        try:
            info = self.db.info(int(rid))
            if info.duration_s == info.duration_s:                  # 有完成時間 = 量完了
                return False
            last = max(r.run_id for r in self.db.runs())
            return info.run_id == last and time.time() - db_mtime(self.db.path) < 900
        except Exception:
            return False

    def run_eta(self, rid, record=False):
        """量測中的那一筆：已量多久、還要多久（core/eta.py）。record=True：記下這次的點數（算最近的速度用）。"""
        from ..core import eta as E
        info = self.db.info(int(rid))
        hist = self.__dict__.setdefault("_eta_hist", {}).setdefault(int(rid), [])
        now = time.time()
        if record and (not hist or hist[-1][1] != info.n_points or now - hist[-1][0] > 60):
            hist.append((now, info.n_points))
            del hist[:-60]
        manual = ((getattr(self, "_view", None) or {}).get("eta_total") or {}).get(str(rid))
        if manual:
            total, how = int(manual), "你填的"
        elif info.shape_total:
            total, how = int(info.shape_total), "量測程式存的 shapes"
        else:
            total, how = E.similar_total(self.db.runs(), info)
        return E.estimate(info.n_points, E.parse_start(info.start), total, hist, now, how)

    def set_eta_total(self, rid, n):
        """量測中那一筆的總點數（自己填；None / 0 = 清掉，回到自動）。存在這個資料庫的設定裡。"""
        d = dict((self._view.get("eta_total") or {}))
        if n:
            d[str(int(rid))] = int(n)
        else:
            d.pop(str(int(rid)), None)
        self._view["eta_total"] = d
        self._save_per_run()
        self._update_live_badge()
        self.status((f"run {rid} 總共 {int(n)} 點：" + (self._live_eta.get(int(rid), {}).get("text") or "")) if n
                    else f"run {rid} 的總點數回到自動估計", "ok")

    def _eta_menu(self, e):
        ids = list(getattr(self, "_live_ids", []) or [])
        if not ids:
            return
        m = tk.Menu(self.root, tearoff=0)
        for rid in ids:
            m.add_command(label=f"⏱ run {rid} 總共幾點…（估計剩餘時間用）", command=lambda r=rid: self._ask_eta_total(r))
            if str(rid) in ((self._view.get("eta_total") or {})):
                m.add_command(label=f"↺ run {rid} 回到自動估計", command=lambda r=rid: self.set_eta_total(r, None))
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()

    def _ask_eta_total(self, rid):
        from tkinter import simpledialog
        e = self.run_eta(rid)
        n = simpledialog.askinteger("這筆總共幾點", f"run {rid} 總共要量幾點？（2D = 掃描點 × 條數，例如 201 × 161 = 32361）\n"
                                    f"目前 {self.db.info(rid).n_points} 點" + (f"，現在估計總共 {e['total']} 點" if e.get("total") else ""),
                                    parent=self.root, minvalue=1)
        if n:
            self.set_eta_total(rid, n)

    def _eta_schedule(self):
        """量測中：每 30 秒更新一次「還要約…」（資料庫沒變也要倒數）。"""
        if getattr(self, "_eta_job", None) is not None:
            return

        def tick():
            self._eta_job = None
            if self._dead or not getattr(self, "_live_ids", None):
                return
            try:
                self._update_live_badge()
            except Exception:
                _swallowed()
        try:
            self._eta_job = self.root.after(30000, tick)
        except tk.TclError:
            self._eta_job = None

    def _update_live_badge(self):
        """圖的正下方（圖的外面）：正在量的那筆標「● 量測中…」（不會存進圖檔、不會被複製）。
        v2.151.0：以前貼在圖的左下角 → 剛好蓋住最下面那張圖的 X 軸名稱（使用者 2026-12-25 的截圖：色圖下面的「B⊥ (mT)」看不到）。"""
        ids = [r for r in self._plotted_ids() if self._run_in_progress(r)] if self.db is not None else []
        self._draw_live_scan(bool(ids))
        lab = getattr(self, "_live_lab", None)
        if not ids:
            if lab is not None:
                try:
                    lab.pack_forget()
                except tk.TclError:
                    pass
            self._live_text = ""
            self._live_ids = []
            return
        if lab is None:
            lab = self._live_lab = tk.Label(self._panel_host.master, text="", bg="#fff7ed", fg="#c2410c",
                                            font=T.font(8, "bold"), padx=T.px(6), pady=T.px(1), bd=0, highlightthickness=1, highlightbackground="#fdba74")
            self._live_tip = Tooltip(lab, "")
            lab.bind("<Button-3>", lambda e: self._eta_menu(e))
        self._live_ids = list(ids)
        how = f"每 {self.live_s()} 秒更新" if self.auto_var.get() else "自動更新已關，按 F5 重新整理"
        etas = {r: self.run_eta(r, record=True) for r in ids}
        eta_txt = "；".join(e["text"] for e in etas.values() if e.get("text"))
        self._live_text = f"● 量測中… run {', '.join(map(str, ids))}" + (f"　{eta_txt}" if eta_txt else "") + f"（{how}）"
        self._live_eta = etas
        try:
            self._live_tip.text = ("這筆還在量：勾著「量測中自動更新」時，資料庫一有新的點就自動重畫（右鍵「量測中自動更新」改間隔）。\n"
                                   + "\n".join(f"run {r}：\n" + e["detail"] for r, e in etas.items())
                                   + "\n右鍵：⏱ 這筆總共幾點…（不知道總點數、或估錯時自己填）")
        except Exception:
            _swallowed()
        self._eta_schedule()
        try:
            lab.configure(text=self._live_text)
            if not lab.winfo_manager():                    # 排在圖的前面 = 先拿到位置，圖讓出這一列的高度（不蓋住任何東西）
                lab.pack(side="bottom", anchor="w", padx=T.px(4), pady=(T.px(1), T.px(2)), before=self._panel_host)
        except tk.TclError:
            pass

    def _ui_gone(self):
        """這個 App 的畫面是不是已經不在了（狀態列的燈被拿掉 = 整個介面被重建或關掉了）。"""
        try:
            return not self.status_dot.winfo_exists()
        except Exception:
            return True

    def _poll_wait(self):
        """多久之後再看一次佇列（ms）：背景正在讀、正在算就勤一點（剛開始 8，久了放慢），平常 200。
        v2.166.0：以前交給背景之後要等平常那 200 ms 的下一次才看，讀檔、算圖只要 20 ms 的也平均多等 0.1 秒。"""
        if not self._at_work():
            return 200
        sec = time.monotonic() - self.__dict__.get("_work_t0", 0.0)
        return 8 if sec < 0.4 else 20 if sec < 1.5 else 60

    def _poll_soon(self):
        """剛交給背景做：馬上開始勤一點看。"""
        self._work_t0 = time.monotonic()
        job = getattr(self, "_poll_job", None)
        try:
            if job is not None:
                self.root.after_cancel(job)
                self._poll_job = self.root.after(8, self._poll_queue)
        except tk.TclError:
            _swallowed()

    def _poll_queue(self):
        if self._dead:
            return
        if self._ui_gone():
            # v2.122.0：使用者電腦 2026-12-23 12:57、14:23 有「畫面已經不在、卻沒有標成結束」的 App 收到「有新版本待發佈」然後出錯。
            # v2.126.0 查到了：那是正在關掉的舊程式（更新後自動重開：新的先開、舊的還在拆畫面），_close() 沒有標成結束；已經修了。
            # 這一段留著當保險（還有別的路徑的話會記下來，從診斷看得到）。
            self._dead = True
            try:
                from ..core import quiet as _Q
                kids = [str(w) for w in self.root.winfo_children()][:8]
                _Q.note("畫面不在的 App 還在輪詢", f"已停止；第 {getattr(self, '_made_no', '?')} 個 App（總共建過 {getattr(type(self), '_made', '?')} 個）、"
                        f"建好後 {time.time() - getattr(self, '_born', time.time()):.1f} s、"
                        f"rebuild 過={getattr(self, '_rebuilt_at', None) is not None}、gen={getattr(self, '_gen', '?')}、"
                        f"佇列裡還有 {self._queue.qsize()} 則、視窗現在的子元件 {kids}")
            except Exception:
                _swallowed()
            return
        if tkgc.LEFT:
            tkgc.drain(note=_swallowed)                                 # 背景執行緒回收的 Tk 變數、圖：輪到主執行緒了，在這裡刪
        try:
            while not self._dead:                        # v2.126.0：處理某一則的途中介面被重建 / 關掉 → 後面的不再處理
                kind, data = self._queue.get_nowait()
                if kind == "dblist":
                    dbs, open_newest = data
                    self._set_db_list(dbs)
                    if open_newest and dbs and self.db is None:
                        self.open_db(self._start_db(dbs))
                    elif not dbs:
                        if not (open_newest and self._open_last_db()):
                            self.status("data_root 底下沒有找到 .db，請用「開啟檔案」", "warn")
                elif kind == "call":                     # submit()：背景做完，回到主執行緒更新畫面
                    fn, arg = data
                    try:
                        fn(arg)
                    except Exception:
                        traceback.print_exc()
                elif kind == "dblist_new":
                    dbs, new = data
                    self._set_db_list(dbs)
                    names = "、".join(os.path.basename(p) for p in new[:3]) + ("…" if len(new) > 3 else "")
                    self.status(f"資料夾裡有新的資料庫：{names}（已加進上面的資料庫選單）", "ok")
                elif kind == "opened":
                    og, db, runs = data
                    if og == getattr(self, "_open_gen", 0):
                        self._finish_open(db, runs)
                elif kind == "open_failed":
                    og, path, err = data
                    if og == getattr(self, "_open_gen", 0):
                        self._open_failed(path, err)
                elif kind == "ready_for_plot":
                    if data == getattr(self, "_loading", None):
                        self._loading = None
                    if data == self._compute_gen and not self._dead:
                        self.plot()
                elif kind == "loaded":
                    self._bg_show(data)
                elif kind == "warm_main":
                    self.root.after(300, data)
                elif kind == "ai_event":
                    self._ai_on_event(*data)
                elif kind == "status":
                    self.status(*data)
                elif kind == "memory_error":
                    self._memory_error(data)
                elif kind == "thumb":
                    self._thumb_ready(data)
                elif kind == "example":
                    self._on_example(*data)
                elif kind == "progress_load":
                    gen, k, n = data
                    if gen == self._compute_gen:
                        self._set_busy((k, n, "讀取資料"))
                elif kind == "progress":
                    self._on_progress(*data)
                elif kind == "computed":
                    self._on_computed(*data)
                elif kind == "compute_error":
                    self._on_compute_error(*data)
                elif kind == "update":
                    self._on_update_info(*data)
                elif kind == "pending":
                    self._on_pending(*data)
                elif kind == "updated":                  # v2.89.1：更新完直接關掉舊的、開新的（不用再按一次確定）
                    self.status(f"已更新到 v{data}：正在重新開啟…", "ok")
                    self.root.after(300, self.restart)
                elif kind == "update_error":
                    self.status(f"更新失敗：{data}", "error")
                    messagebox.showerror("更新失敗", f"{data}\n\n可以在 ⚙ 設定 → 更新 裡還原上一版。", parent=self.root)
        except queue.Empty:
            pass
        except Exception:
            # v2.119.0：處理某一則背景結果時出錯，以前整個輪詢就停了（之後畫的圖、讀的資料都不會再出現，要重開軟體）。
            # 使用者電腦 2026-12-23 12:57 的 error.log 就是這樣：status() 碰到已經不在的元件。現在照樣記錯誤，然後繼續。
            self._poll_errors = getattr(self, "_poll_errors", 0) + 1
            et, ev, tb = sys.exc_info()
            sig = (et.__name__, str(ev)[:200])
            last = getattr(self, "_poll_err_last", None)
            now = time.time()
            if last is None or last[0] != sig or now - last[1] > 30:     # 同一個錯一直來：30 秒內只報一次（不然錯誤視窗會一直跳）
                self._poll_err_last = (sig, now)
                try:
                    self.root.report_callback_exception(et, ev, tb)
                except Exception:
                    _swallowed()
            et = ev = tb = None
        if self._dead:
            return
        # v2.119.0：只留一條輪詢。以前每叫一次就多排一個 after —— 軟體自己只有一條所以沒事，但測試、截圖、效能量測的程式
        # 會手動叫 _poll_queue()（每 5 ms 一次），排程越疊越多（幾千條、每條每 0.2 秒醒一次），慢的機器上會像卡住一樣。
        try:
            job = getattr(self, "_poll_job", None)
            if job is not None:
                self.root.after_cancel(job)
            self._poll_job = self.root.after(self._poll_wait(), self._poll_queue)
        except tk.TclError:                              # 視窗已經關了
            _swallowed()
