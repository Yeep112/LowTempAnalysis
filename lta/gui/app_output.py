"""App 的「輸出」那一段（存圖、複製圖、CSV、結果檔、筆記附圖、HTML、Telegram、離線、關閉…）—— v2.84.0 從 app.py 搬出來
（使用者 18:40：app.py 太大，好幾個對話同時改容易衝突）。方法原封不動，App 繼承 OutputMixin，用法和以前一樣（app.save_figure()…）。"""
from __future__ import annotations
from ..core.quiet import swallowed as _swallowed
from contextlib import contextmanager
import csv
import os
import queue
import re
import sqlite3
import threading
import time
import traceback
import numpy as np
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from matplotlib.figure import Figure
from matplotlib import colormaps
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from ..core.db import QDB, compute_ranges
from ..core.cache import RunCache
from ..core import sysinfo
from ..core.common import fmt_T, safe_name, ensure_dir
from ..core import measurement as M
from ..core import pipeline as PL
from ..core import snapshot as SNP
from ..core.measurement import MODES, CONDITIONS
from ..core.registry import load_analyses, Item, Drag, P, group_params
from ..batch.runner import load_settings, TOOL_ROOT
from ..catalog import find_dbs, db_mtime
from .hover import Hover
from . import theme as T
from . import style as ST
from .colors import parse_color, mix, rgb_text
import json
import subprocess
import sys
from .widgets import card, section_title, Chip, ChipBar, ChoiceBar, ScrollFrame, Segmented, FeatureList, Paned, Tooltip, Flow, notes_dialog, RowTip, scroll_dialog
from ..core import tmpfiles as TMP


class OutputMixin:
    # ================================================================== 輸出
    def _out_dir(self):
        base = self.db.folder if self.db else os.getcwd()
        return ensure_dir(os.path.join(base, "01 Figure", "gui"))

    def _fig_dir(self):
        """v2.84.0（改進清單第 18 項）：存圖、CSV、HTML 預設放在 01 Figure\\gui\\<日期>\\（一天一個資料夾，不會越堆越亂）；
        設定 fig_by_date 關掉 → 跟以前一樣直接放在 gui。筆記、每筆的設定、歷史圖照舊在 gui 裡（位置不變，連結不會斷）。"""
        if not self.gui_settings.get("fig_by_date", True):
            return self._out_dir()
        return ensure_dir(os.path.join(self._out_dir(), time.strftime("%Y-%m-%d")))

    def _default_name(self):
        a = self.current[self.category]
        ids = [it.run_id for it in self.last_items]
        tag = (f"run{ids[0]}" if len(ids) == 1 else
               f"run{min(ids)}-{max(ids)}_{len(ids)}runs" if ids else "plot")
        return safe_name(f"{tag}_{a.name.split('（')[0].split(' ')[0]}" + self._name_tags())   # v2.94.0：run 編號放前面；v2.115.0：可以加處理

    def _save_opts(self):
        """存圖的標題選項（記住上次的）：titles = 保留圖上的標題、suptitle = 另外加的大標題（空白 = 不加）。"""
        return dict(titles=bool(self.gui_settings.get("save_titles", True)),
                    suptitle=str(self.gui_settings.get("save_suptitle") or ""))

    def save_figure(self, ask=True):
        """⬇ 存圖：有 2 張以上的子圖時先問要存哪幾張、標題要不要留；只有一張就直接存。"""
        if self.result is None:
            messagebox.showinfo("存圖", "目前沒有圖可以存")
            return
        from . import panels as PN
        if ask and len(PN.groups(self.fig)) >= 2:
            return self.open_save_panels()
        return self._save_with(None, **self._save_opts())

    # ---------------------------------------------------------------- 存圖時記住座標範圍（同一張圖下次存直接用）
    def _view_lims(self, fig=None):
        """每張可以調範圍的子圖現在的 (xlim, ylim)：{子圖編號: ((x0, x1), (y0, y1))}。"""
        fig = fig or self.fig
        axes = self._label_axes(fig)
        out = {}
        try:
            for k, _n in self._range_axes_list(fig):
                ax = axes[k]
                out[k] = (tuple(float(v) for v in ax.get_xlim()), tuple(float(v) for v in ax.get_ylim()))
        except Exception:
            _swallowed()
        return out

    @staticmethod
    def _lims_same(a, b):
        if set(a) != set(b):
            return False
        for k in a:
            if not np.allclose(np.ravel(a[k]), np.ravel(b[k]), rtol=1e-6, atol=0):
                return False
        return True

    def _fig_key(self):
        """「同一張圖」= 同一個功能、同樣選的 run。"""
        a = self.current.get(self.category)
        ids = sorted(int(it.run_id) for it in (getattr(self, "last_items", None) or []))
        return f"{a.name if a else ''}|{','.join(map(str, ids))}"

    def _save_ranges_store(self):
        return self._view.setdefault("save_ranges", {})

    def _ranges_for_save(self):
        """存圖前：這張圖上次存的時候用的範圍；畫面上沒有自己縮放過（還是剛畫好的範圍）才用。
        回傳 (要套的範圍 or None, 說明)。"""
        if not self.gui_settings.get("save_ranges", True):
            return None, ""
        saved = self._save_ranges_store().get(self._fig_key())
        if not saved:
            return None, ""
        try:
            want = {int(k): (tuple(v[0]), tuple(v[1])) for k, v in (saved.get("lims") or {}).items()}
        except (TypeError, ValueError, IndexError, AttributeError):
            return None, ""
        cur = self._view_lims()
        home = getattr(self, "_home_lims", None) or {}
        if not want or set(want) - set(cur) or self._lims_same(want, cur):
            return None, ""
        if home and not self._lims_same(cur, home):
            return None, ""                              # 畫面上自己縮放過：用現在看到的
        return want, f"用了上次存這張圖時的座標範圍（{saved.get('time', '')}）"

    def _remember_save_ranges(self, lims):
        if not self.gui_settings.get("save_ranges", True) or not lims:
            return
        st = self._save_ranges_store()
        key = self._fig_key()
        st.pop(key, None)
        st[key] = {"lims": {str(k): [list(v[0]), list(v[1])] for k, v in lims.items()},
                   "time": time.strftime("%m/%d %H:%M")}
        while len(st) > 200:
            st.pop(next(iter(st)))
        self._schedule_save()

    def _save_with(self, keep, titles=True, suptitle="", path=None):
        """keep：要存的子圖編號（None = 畫面上看得到的）；titles=False 把圖上的標題拿掉；suptitle：加一個大標題。"""
        from . import panels as PN
        asked = path is None                        # 使用者自己選位置存的才問要不要存結果檔（AI、程式存圖不問）
        rule = self.save_rule() if path is None else None
        if path is None:
            name = self._default_name()
            if keep is not None and len(keep) == 1:
                name += f"_圖{int(list(keep)[0]) + 1}"
        if rule:                                     # v2.85.0「以後都這樣」：不問位置，直接存到今天的資料夾
            path = self._rule_path(name, rule["fmt"])
        elif path is None:
            path = filedialog.asksaveasfilename(
                title="存圖", initialdir=self._fig_dir(), initialfile=name + ".png",
                defaultextension=".png", filetypes=[("PNG", "*.png"), ("JPEG", "*.jpg"), ("PDF", "*.pdf"),
                                                    ("SVG", "*.svg"), ("HTML（可以互動：縮放、看數值）", "*.html")])
        if not path:
            return None
        self.hover._hide_all()
        want, used_note = self._ranges_for_save()
        before = self._view_lims()
        axes = self._label_axes(self.fig)
        try:
            if want:                                     # 暫時套上次存圖的範圍（存完放回畫面原本的範圍）
                for k, (xl, yl) in want.items():
                    axes[k].set_xlim(*xl)
                    axes[k].set_ylim(*yl)
            used = self._view_lims()
            with PN.Keep(self.fig, keep, titles=titles, suptitle=suptitle or None):
                how = self._export_figure(self.fig, path)
        except Exception as e:
            traceback.print_exc()
            why = "這個檔案正在別的程式裡開著（PowerPoint、Acrobat、看圖程式），或這個資料夾不能寫。\n關掉那個程式，或換一個檔名、換一個資料夾再存一次。" if isinstance(e, PermissionError) else f"存圖失敗：{e}"
            messagebox.showerror("存圖", why)
            return None
        finally:
            if want:
                for k, (xl, yl) in before.items():
                    try:
                        axes[k].set_xlim(*xl)
                        axes[k].set_ylim(*yl)
                    except Exception:
                        _swallowed()
        self._remember_save_ranges(used)
        self._relayout_next()
        self.canvas.draw_idle()
        part = "" if keep is None else f"，存了第 {'、'.join(str(int(k) + 1) for k in sorted(keep))} 張"
        self._bump_today("saves")
        self.status(f"已存圖（{how}{part}）：{path}" + (f"　{used_note}" if used_note else ""), "ok")
        if rule:
            files = {"figure": path}
            if rule.get("pdf") and not path.lower().endswith(".pdf"):
                files["pdf"] = self._save_with(keep, titles=titles, suptitle=suptitle, path=os.path.splitext(path)[0] + ".pdf")
            if rule.get("csv") and getattr(self.result, "export", None):
                files.update(self._write_csvs(os.path.dirname(path)))
            self.offer_result_file(files, mode="auto")
            self.status(f"⬇ 已存（固定規則）：{os.path.basename(path)}" + ("＋PDF" if "pdf" in files else "")
                        + ("＋CSV" if any(k.startswith("csv") for k in files) else "")
                        + f"　在 {os.path.dirname(path)}（⚙ 存圖設定可以改回每次問）", "ok")
        elif asked:
            self.offer_result_file({"figure": path})
            self._last_manual_save = path
        return path

    # ---------------------------------------------------------------- 固定存圖規則（v2.85.0，第二份清單「存圖規則固定」）
    def save_rule(self):
        """「以後都這樣」：{"fmt": ".png", "pdf": bool, "csv": bool}；沒有設 → None（每次問）。"""
        r = self.gui_settings.get("save_rule")
        if not isinstance(r, dict):
            return None
        fmt = str(r.get("fmt") or ".png").lower()
        if fmt not in (".png", ".jpg", ".pdf", ".svg"):
            fmt = ".png"
        return {"fmt": fmt, "pdf": bool(r.get("pdf")), "csv": bool(r.get("csv"))}

    def set_save_rule(self, fmt=None, pdf=False, csv=False, on=True):
        if not on:
            self.gui_settings.pop("save_rule", None)
            self.status("存圖改回每次問位置", "ok")
        else:
            self.gui_settings["save_rule"] = {"fmt": fmt or ".png", "pdf": bool(pdf), "csv": bool(csv)}
            self.status("📌 以後存圖直接存到 01 Figure\\gui\\今天的資料夾（不再問；⚙ 存圖設定可以改）", "ok")
        try:
            ST.save_settings(self.gui_settings)
        except Exception:
            _swallowed()
        return self.save_rule()

    def _rule_path(self, name, fmt):
        """固定規則的存檔位置：今天的資料夾、預設檔名，同名就加 (2)、(3)…（不蓋掉以前的）。"""
        folder = self._fig_dir()
        base = os.path.join(folder, safe_name(name) or "figure")
        p, k = base + fmt, 2
        while os.path.exists(p):
            p, k = f"{base} ({k}){fmt}", k + 1
        return p

    def _write_csvs(self, folder):
        """固定規則：結果的每一份數據存成 CSV（和「⇩ CSV」一樣的格式），回傳 {"csv_名稱": 路徑}。"""
        out = {}
        for n, (header, rows) in (getattr(self.result, "export", None) or {}).items():
            p = os.path.join(folder, f"{self._default_name()}_{n}.csv")
            try:
                with open(p, "w", newline="", encoding="utf-8-sig") as f:
                    w = csv.writer(f)
                    w.writerow(header)
                    w.writerows(rows)
                out[f"csv_{n}"] = p
            except OSError:
                pass
        return out

    def _close_save_win(self):
        """換了資料 / 功能：開著的「存圖」視窗是舊的圖，關掉。"""
        win, self._save_win = getattr(self, "_save_win", None), None
        if win is not None:
            try:
                win.destroy()
            except tk.TclError:
                _swallowed()

    def open_save_panels(self):
        """存圖前的小視窗：勾要存的子圖（預設 = 畫面上看得到的）、標題留不留、要不要加大標題。"""
        from . import panels as PN
        gs_all = PN.groups(self.fig)
        win = tk.Toplevel(self.root)
        win.title("存圖：選要存的圖")
        self._save_win = win                             # 換了一張圖 → 自己關掉（以前還留著舊圖的預覽，按下去存的是新的圖）
        win.configure(bg=T.CARD)
        try:
            win.transient(self.root)
        except Exception:
            _swallowed()
        _sf = scroll_dialog(win, bg=T.CARD)
        dlg = _sf.body
        acc = T.ACCENTS[self.category]
        tk.Label(dlg, text="這張圖有好幾張子圖：勾要存的（只勾一張 = 只存那張分析圖，放大成整張）。",
                 bg=T.CARD, fg=T.MUTED, font=T.font(9), justify="left").pack(anchor="w", padx=12, pady=(10, 4))
        vars_ = []
        for k, g in enumerate(gs_all):
            v = tk.BooleanVar(value=bool(g["main"].get_visible()))
            ttk.Checkbutton(dlg, text=g["label"] + ("" if g["main"].get_visible() else "（目前摺疊）"),
                            variable=v).pack(anchor="w", padx=18, pady=1)
            vars_.append(v)
        opts = self._save_opts()
        tk.Frame(dlg, bg=T.BORDER, height=1).pack(fill="x", padx=12, pady=6)
        t_var = tk.BooleanVar(value=opts["titles"])
        ttk.Checkbutton(dlg, text="保留圖上的標題（每張圖的小標題、整張圖的大標題）", variable=t_var).pack(anchor="w", padx=12)
        sf = tk.Frame(dlg, bg=T.CARD)
        sf.pack(fill="x", padx=12, pady=(4, 0))
        tk.Label(sf, text="另外加大標題（空白 = 不加）", bg=T.CARD, fg=T.TEXT, font=T.font(9)).pack(side="left")
        s_var = tk.StringVar(value=opts["suptitle"])
        ttk.Entry(sf, textvariable=s_var, width=34).pack(side="left", padx=6, fill="x", expand=True)

        def auto_title():
            a = self.current[self.category]
            ids = [it.run_id for it in self.last_items]
            tag = f"run {ids[0]}" if len(ids) == 1 else (f"run {min(ids)}–{max(ids)}" if ids else "")
            s_var.set(f"{a.title(self.probe)} · {tag}".strip(" ·"))
        ttk.Button(sf, text="用功能名稱 + run", style="Small.TButton", command=auto_title).pack(side="left")
        tk.Label(dlg, text=f"大小：{ST.export_label(ST.export_cfg(self.gui_settings))}（Ctrl+Shift+S 可以改）",
                 bg=T.CARD, fg=T.NOTE, font=T.font(8)).pack(anchor="w", padx=12, pady=(6, 0))
        pv = tk.Frame(dlg, bg=T.SUBTLE, highlightthickness=1, highlightbackground=T.BORDER, height=T.px(310))
        pv.pack(fill="x", padx=12, pady=(6, 0))
        try:
            pv.pack_propagate(False)                       # 先留好預覽的位置（視窗大小一開始就對）
        except Exception:
            _swallowed()
        pv_lab = tk.Label(pv, text="預覽產生中…", bg=T.SUBTLE, fg=T.MUTED, font=T.font(8))
        pv_lab.pack(padx=4, pady=4)
        state = {"job": None, "img": None, "tmp": None}

        def _drop_preview(e=None):                       # 關掉視窗就刪預覽暫存
            if (e is None or e.widget is win) and state.get("tmp"):
                TMP.remove(os.path.dirname(state["tmp"]))
                state["tmp"] = None
        win.bind("<Destroy>", _drop_preview, add="+")

        def render_preview():
            """存出來的樣子（低解析度）：勾選、標題改了就重畫。"""
            state["job"] = None
            keep = [k for k, v in enumerate(vars_) if v.get()]
            if not keep:
                pv_lab.configure(text="至少勾一張圖", image="")
                return
            import tempfile
            if state["tmp"] is None:
                state["tmp"] = os.path.join(TMP.mkdtemp(prefix="lta_prev_"), "preview.png")
            ex = ST.export_cfg(self.gui_settings)
            w_in = ex["w_cm"] / 2.54 if ex["mode"] == "fixed" else ex["box"][0] / 100 if ex["mode"] == "box" else float(self.fig.get_size_inches()[0])
            dpi = max(20, min(150, int(T.px(430) / max(w_in, 0.5))))
            want, _note = self._ranges_for_save()          # 預覽也用「上次存這張圖的範圍」（和真的存出來一樣）
            before = self._view_lims()
            axes_ = self._label_axes(self.fig)
            try:
                self.hover._hide_all()
                if want:
                    for k_, (xl, yl) in want.items():
                        axes_[k_].set_xlim(*xl)
                        axes_[k_].set_ylim(*yl)
                try:
                    with PN.Keep(self.fig, keep if len(keep) < len(gs_all) else None, titles=bool(t_var.get()),
                                 suptitle=s_var.get().strip() or None):
                        self._export_figure(self.fig, state["tmp"], dpi=dpi)
                finally:
                    if want:
                        for k_, (xl, yl) in before.items():
                            axes_[k_].set_xlim(*xl)
                            axes_[k_].set_ylim(*yl)
                self._relayout_next()
                self.canvas.draw_idle()
                img = tk.PhotoImage(file=state["tmp"])
                k = max(1, int(np.ceil(img.height() / T.px(300))))
                if k > 1:
                    img = img.subsample(k, k)
                state["img"] = img
                pv_lab.configure(image=img, text="")
                win._preview_ok = True
            except Exception as e:
                pv_lab.configure(text=f"（沒辦法預覽：{e}）", image="")
                win._preview_ok = False

        def schedule(*_a):
            if state["job"] is not None:
                try:
                    win.after_cancel(state["job"])
                except Exception:
                    _swallowed()
            try:
                state["job"] = win.after(350, render_preview)
            except Exception:
                render_preview()
        for v in vars_:
            v.trace_add("write", schedule)
        t_var.trace_add("write", schedule)
        s_var.trace_add("write", schedule)

        def go(path=None):
            keep = [k for k, v in enumerate(vars_) if v.get()]
            if not keep:
                self.status("至少勾一張圖", "warn")
                return None
            self.gui_settings["save_titles"] = bool(t_var.get())
            self.gui_settings["save_suptitle"] = s_var.get().strip()
            ST.save_settings(self.gui_settings)
            try:
                win.destroy()
            except tk.TclError:
                pass
            return self._save_with(keep if len(keep) < len(gs_all) else None, bool(t_var.get()), s_var.get().strip(),
                                   path=path)
        bf = _sf.bar(padx=12, pady=10)
        ttk.Button(bf, text="⬇ 存圖…", style="Accent.TButton", command=go).pack(side="right")
        ttk.Button(bf, text="取消", style="Ghost.TButton", command=win.destroy).pack(side="left")
        win._go, win._vars, win._titles, win._sup = go, vars_, t_var, s_var
        win._preview = render_preview
        win._preview_ok = None
        self._save_dlg = win
        _sf.fit()
        try:
            win.after(80, render_preview)
        except Exception:
            _swallowed()
        return win

    # ------------------------------------------------------------------ 🤖 AI 連線（MCP）
    @property
    def _ai_perm(self):
        """AI 的權限；不是擁有者的電腦（沒有發佈私鑰）一律「只能看」。"""
        from ..ai import PERMS, is_owner
        p = self.gui_settings.get("ai_perm", "read")
        return p if p in PERMS and is_owner() else "read"

    def _ai_perm_label(self):
        from ..ai import PERM_LABELS
        return PERM_LABELS[self._ai_perm]

    def open_ai(self):
        from .ai_ui import AIPanel
        AIPanel(self)

    def start_ai(self):
        """開啟 AI 連線（使用者在 🤖 視窗按開啟、或上次開著時自動開）。"""
        if self._ai is not None:
            return True
        from ..ai.bridge import Bridge
        try:
            br = Bridge(self, self._ai_run_on_main, self._ai_perm,
                        on_event=lambda *a: self._queue.put(("ai_event", a)))
            br.start()
        except Exception as e:
            traceback.print_exc()
            self.status(f"沒辦法開啟 AI 連線：{e}", "error")
            return False
        self._ai = br
        self._ai_allow_session = False
        self.gui_settings["ai_enabled"] = True
        ST.save_settings(self.gui_settings)
        self.root.after(50, self._ai_pump)
        self._refresh_ai_lab()
        self.status(f"🤖 AI 連線已開啟（{self._ai_perm_label()}）：在 Claude 裡就可以叫它看軟體畫面", "ok")
        self._check_ai_network()
        return True

    def _check_ai_network(self):
        """AI 連線本身在本機（離線也開得起來），但 Claude 等 AI 服務要網路：沒網路就在狀態列說明，不是壞掉。"""
        if os.environ.get("LTA_SELFTEST") or self.offline_mode():
            return
        from ..core import netstate as NS

        def done(ok, err):
            if ok is False and self._ai is not None:
                self._set_offline("AI 連線")
        self._bg(NS.probe, done)

    def stop_ai(self):
        if self._ai is not None:
            self._ai.stop()
        self._ai = None
        self.gui_settings["ai_enabled"] = False
        ST.save_settings(self.gui_settings)
        self._refresh_ai_lab()
        self.status("🤖 AI 連線已中斷", "ok")

    def set_ai_perm(self, perm):
        from ..ai import PERMS, is_owner
        if perm not in PERMS or (perm != "read" and not is_owner()):
            return
        self.gui_settings["ai_perm"] = perm
        ST.save_settings(self.gui_settings)
        if self._ai is not None:
            self._ai.perm = perm
        self._ai_allow_session = False
        self._refresh_ai_lab()
        self.status(f"🤖 AI 權限：{self._ai_perm_label()}", "ok")

    def _refresh_ai_lab(self):
        lab = getattr(self, "ai_lab", None)
        if lab is None:
            return
        try:
            if self._ai is None:
                lab.configure(text="🤖 AI 連線：關", fg=T.NOTE, font=T.font(9))
            else:
                if getattr(self, "_offline", False):
                    lab.configure(text=f"🤖 AI 連線中（{self._ai_perm_label()}）· 🌐 離線中", fg=T.WARNING,
                                  font=T.font(9, "bold"))
                else:
                    lab.configure(text=f"🤖 AI 連線中（{self._ai_perm_label()}）", fg=T.SUCCESS, font=T.font(9, "bold"))
        except tk.TclError:
            pass
        win = getattr(self, "_ai_win", None)
        if win is not None:
            win.refresh()

    def _ai_run_on_main(self, fn, timeout=60):
        """（連線的執行緒呼叫）把 fn 交給畫面執行緒執行，等結果回來。"""
        if threading.current_thread() is threading.main_thread():
            return fn()
        box = {"done": threading.Event()}
        self._ai_jobs.put((fn, box))
        if not box["done"].wait(timeout):
            from ..ai.tools import ToolError
            raise ToolError("軟體忙碌中（畫面沒有回應），請稍後再試")
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def _ai_pump(self, reschedule=True):
        if self._dead:
            return
        try:
            while True:
                fn, box = self._ai_jobs.get_nowait()
                try:
                    box["value"] = fn()
                except BaseException as e:            # 例外交回連線的執行緒，變成給 AI 的錯誤訊息
                    box["error"] = e
                finally:
                    box["done"].set()
        except queue.Empty:
            pass
        if self._ai is not None and reschedule:
            self.root.after(50, self._ai_pump)

    def _ai_confirm(self, name, args):
        from .ai_ui import confirm
        return confirm(self, name, args)

    def _ai_on_event(self, kind, name, args, result):
        from ..ai.tools import describe_call, TOOLS
        self._ai_log.append((time.time(), "拒絕" if kind == "denied" else ("修改" if TOOLS.get(name, {}).get("perm") == "write"
                                                                         else "讀取"), describe_call(name, args), result))
        del self._ai_log[:-200]
        if kind == "denied":
            self.status(f"🤖 AI 想要「{describe_call(name, args)}」：{result}", "warn")
        try:
            self.ai_lab.configure(text=f"🤖 AI 連線中（{self._ai_perm_label()}）· {time.strftime('%H:%M')} {name}")
        except (tk.TclError, AttributeError):
            pass
        win = getattr(self, "_ai_win", None)
        if win is not None:
            win.refresh()

    # ------------------------------------------------------------------ 📝 分析筆記（每個資料庫一份；AI 的建議也寫在這）
    # ---------------------------------------------------------------- 清理暫存
    def clean_temp(self, quiet=False):
        """▾ 工具 →「清理暫存」：在背景刪掉暫存資料夾裡沒在用的 lta_* 殘留（超過 1 小時沒動過），顯示找到幾個、刪了幾個。"""
        self.status("🧹 清理暫存中…")

        def done(res, err):
            if err or not res:
                self.status(f"清理暫存沒有完成：{err}", "warn")
                return
            self._last_clean = res
            msg = TMP.describe(res)
            self.status("🧹 " + msg, "warn" if res["failed"] else "ok")
            if not quiet:
                messagebox.showinfo("清理暫存", msg + "\n\n只會動 lta_ 開頭、超過 1 小時沒動過的暫存資料夾"
                                    "（以前測試、預覽留下的）；正在用的、別的程式的都不會動。", parent=self.root)
        self._bg(lambda: TMP.clean("lta_", TMP.MANUAL_AGE_S), lambda res, err: (done(res, err), self._refresh_temp_count()))

    def _refresh_temp_count(self):
        """背景算「目前有幾個可以清」（工具選單的「清理暫存」旁邊顯示）。"""
        if getattr(self, "_counting_temp", False) or self._dead:
            return
        self._counting_temp = True

        def done(n, err):
            self._counting_temp = False
            if not err and n is not None:
                self._temp_count = n
        self._bg(lambda: len(TMP.find_old("lta_", TMP.MANUAL_AGE_S)), done)

    def open_cleanup(self, **kw):
        """▾ 工具 →「看大小再清」：列出暫存、超過 90 天的錯誤紀錄、舊備份各有幾個、多大，勾了再清。"""
        from .cleanup_dialog import open_dialog
        return open_dialog(self, **kw)

    # ---------------------------------------------------------------- Telegram 通知
    def _bg(self, work, done):
        """work() 在背景執行（網路），做完在主執行緒呼叫 done(結果, 錯誤)。"""
        box = {}

        def run():
            try:
                box["r"] = work()
            except Exception as e:                       # noqa: BLE001  網路錯誤交給 done 顯示
                box["e"] = e
            box["done"] = True
        threading.Thread(target=run, daemon=True).start()

        def poll():
            if self._dead:
                return
            if box.get("done"):
                done(box.get("r"), box.get("e"))
            else:
                self.root.after(100, poll)
        self.root.after(100, poll)

    def open_telegram(self):
        """▾ 工具 →「Telegram 通知」：貼 bot 的 token → 找你的帳號 → 傳測試訊息；選要通知什麼。"""
        from ..core import telegram as TG
        cfg = TG.load()
        win = tk.Toplevel(self.root)
        win.title("Telegram 通知")
        win.configure(bg=T.CARD)
        try:
            win.transient(self.root)
        except Exception:
            _swallowed()
        _sf = scroll_dialog(win, bg=T.CARD)
        dlg = _sf.body
        wrap = T.px(470)

        def lab(text, fg=T.MUTED, size=9, pady=(0, 0)):
            w = tk.Label(dlg, text=text, bg=T.CARD, fg=fg, font=T.font(size), justify="left", wraplength=wrap)
            w.pack(anchor="w", padx=12, pady=pady)
            return w
        lab("用你自己的 bot 傳訊息給你自己：量完一個 run、批次分析做完時通知你。只會傳給你，Telegram 和 bot 都免費。",
            pady=(10, 6))
        lab("① 貼上 @BotFather 給你的 token（像「數字:一長串英數字」）", fg=T.TEXT, size=10)
        tf = tk.Frame(dlg, bg=T.CARD)
        tf.pack(fill="x", padx=12, pady=(2, 0))
        tok_var = tk.StringVar(value=cfg.get("token", ""))
        te = ttk.Entry(tf, textvariable=tok_var, width=40, show="•")
        te.pack(side="left", fill="x", expand=True)
        Tooltip(te, "token 等於 bot 的密碼：只存在這台電腦（Windows 會加密），不會上傳、不會顯示在任何地方")
        b_conn = ttk.Button(tf, text="連線", style="Small.TButton")
        b_conn.pack(side="left", padx=(6, 0))
        Tooltip(b_conn, "確認 token 對不對，顯示 bot 的名稱")
        st1 = lab(f"✓ 已連上 @{cfg['bot']}" if cfg.get("bot") and cfg.get("token") else
                  (cfg.get("token_problem") or "還沒連線"), fg=T.NOTE, size=8)
        lab("② 在 Telegram 打開你的 bot、按 Start（或傳任何一句話），再按「找我的帳號」", fg=T.TEXT, size=10,
            pady=(10, 0))
        ff = tk.Frame(dlg, bg=T.CARD)
        ff.pack(fill="x", padx=12, pady=(2, 0))
        b_find = ttk.Button(ff, text="找我的帳號", style="Small.TButton")
        b_find.pack(side="left")
        Tooltip(b_find, "從你對 bot 傳的訊息找到你（之後只傳給這個帳號）")
        st2 = tk.Label(ff, text=f"✓ 會傳給：{cfg.get('name') or cfg.get('chat_id')}" if cfg.get("chat_id") else "還沒找到",
                       bg=T.CARD, fg=T.NOTE, font=T.font(8))
        st2.pack(side="left", padx=8)
        lab("③ 要通知什麼", fg=T.TEXT, size=10, pady=(10, 0))
        runs_var = tk.BooleanVar(value=bool(cfg.get("notify_runs", True)))
        batch_var = tk.BooleanVar(value=bool(cfg.get("notify_batch", True)))
        cb1 = ttk.Checkbutton(dlg, text="量完一個 run（開著軟體、勾「量測中自動更新」時）", variable=runs_var)
        cb1.pack(anchor="w", padx=18)
        cb2 = ttk.Checkbutton(dlg, text="批次分析（全部設定檔）做完", variable=batch_var)
        cb2.pack(anchor="w", padx=18)
        photo_var = tk.BooleanVar(value=bool(cfg.get("notify_photo", True)))
        cb3 = ttk.Checkbutton(dlg, text="量完的 run 附上那一筆的縮圖（人在外面也看得到量得怎麼樣；沒網路時只排文字）",
                              variable=photo_var)
        cb3.pack(anchor="w", padx=18)
        lab("訊息裡會附上 yeep:// 連結：Telegram 不會讓它變成可以點的連結，點一下複製 → Win+R → 貼上 → Enter 就會開。",
            fg=T.NOTE, size=8, pady=(4, 0))
        st3 = lab("", fg=T.NOTE, size=8, pady=(6, 0))
        state = dict(cfg)

        def cur_token():
            t = tok_var.get()
            return t.strip() if isinstance(t, str) else ""

        def connect():
            tok = cur_token()
            if not TG.valid_token(tok):
                st1.config(text="✗ token 格式不對：從 @BotFather 的訊息完整複製「數字:一長串英數字」", fg=T.ERROR)
                return
            st1.config(text="連線中…", fg=T.NOTE)

            def done(me, err):
                if err:
                    st1.config(text=f"✗ {TG.redact(err)}", fg=T.ERROR)
                    return
                state.update(token=tok, bot=me.get("username", ""))
                st1.config(text=f"✓ 已連上 @{me.get('username')}（{me.get('first_name', '')}）", fg=T.SUCCESS)
            self._bg(lambda: TG.get_me(tok), done)

        def find():
            tok = cur_token() or state.get("token", "")
            if not TG.valid_token(tok):
                st2.config(text="先完成 ①", fg=T.ERROR)
                return
            st2.config(text="尋找中…", fg=T.NOTE)

            def done(who, err):
                if err:
                    st2.config(text=f"✗ {TG.redact(err)}", fg=T.ERROR)
                    return
                state.update(token=tok, chat_id=who["chat_id"], name=who["name"])
                st2.config(text=f"✓ 會傳給：{who['name'] or who['chat_id']}", fg=T.SUCCESS)
            self._bg(lambda: TG.find_chat(tok), done)

        def collect():
            out = dict(state)
            tok = cur_token()
            if tok:
                out["token"] = tok
            out.update(notify_runs=bool(runs_var.get()), notify_batch=bool(batch_var.get()),
                       notify_photo=bool(photo_var.get()))
            return out

        def save(close=True):
            c = collect()
            if not TG.ready(c):
                st3.config(text="✗ 還沒完成 ① ②（要有 token、找到你的帳號）", fg=T.ERROR)
                return False
            try:
                TG.save(c)
            except Exception as e:
                st3.config(text=f"✗ 沒有存成功：{TG.redact(e)}", fg=T.ERROR)
                return False
            self.status("已儲存 Telegram 通知設定（token 只存在這台電腦）", "ok")
            if close:
                win.destroy()
            return True

        def test():
            c = collect()
            if not TG.ready(c):
                st3.config(text="✗ 還沒完成 ① ②", fg=T.ERROR)
                return
            st3.config(text="傳送中…", fg=T.NOTE)
            from ..core import yeepurl
            link = yeepurl.build("lta", "open", db=self.db.path) if self.db else None
            text = TG.format_message("LowTempAnalysis 測試訊息", ["收到這則就設定好了 🎉"], link)

            def done(_r, err):
                if err:
                    st3.config(text=f"✗ {TG.redact(err)}", fg=T.ERROR)
                else:
                    st3.config(text="✓ 已傳出，看一下 Telegram", fg=T.SUCCESS)
                    save(close=False)
            self._bg(lambda: TG.send(text, c), done)

        def remove():
            if messagebox.askyesno("Telegram 通知", "移除這台電腦上的 Telegram 設定（含 token）？\n"
                                   "bot 本身不會被刪掉。", parent=win):
                TG.clear()
                self.status("已移除 Telegram 通知設定", "ok")
                win.destroy()
        b_conn.config(command=connect)
        b_find.config(command=find)
        bf = _sf.bar(padx=12, pady=10)
        b_save = ttk.Button(bf, text="儲存", style="Accent.TButton", command=save)
        b_save.pack(side="right")
        b_test = ttk.Button(bf, text="傳測試訊息", style="Ghost.TButton", command=test)
        b_test.pack(side="right", padx=6)
        Tooltip(b_test, "傳一則測試訊息給你；成功會順便儲存")
        b_rm = ttk.Button(bf, text="移除設定", style="Ghost.TButton", command=remove)
        b_rm.pack(side="left")
        Tooltip(b_rm, "刪掉這台電腦上的 token 與設定")
        win._tg = dict(connect=connect, find=find, save=save, test=test, tok=tok_var, state=state, st1=st1, st2=st2,
                       st3=st3, runs=runs_var, batch=batch_var)
        _sf.fit()
        self._tg_dlg = win
        return win

    def _notify_finished_runs(self, runs, before):
        """量測中自動更新：上一輪還沒量完（或剛出現）、這一輪量完的 run → Telegram 通知（有設定才傳）。"""
        done_now = {r.run_id for r in runs if r.duration_s == r.duration_s}       # 有 completed_timestamp = 量完
        new_done = sorted(done_now - before) if before is not None else []
        self._tg_done = done_now
        if new_done and self.db is not None:                  # v2.94.0：🔬 量測引擎量的、它已經通知過了 → 不重複傳
            try:
                from ..measure import notify as _MN
                new_done = [r for r in new_done if not _MN.was_notified(self.db.path, r)]
            except Exception:
                _swallowed()
        if not new_done or self.db is None:
            return []
        from ..core import telegram as TG, yeepurl
        cfg = TG.load()
        if not TG.ready(cfg) or not cfg.get("notify_runs", True):
            return []
        infos = {r.run_id: r for r in runs}
        msgs = []
        db = self.db
        photo = bool(cfg.get("notify_photo", True))
        for rid in new_done[-5:]:                                   # 一次最多 5 則（重新開檔不會補傳舊的）
            r = infos[rid]
            lines = [f"{self.db.name} · run {rid}", r.exp_name, f"{r.n_points} 點" + (
                f"，{r.duration_s / 60:.1f} 分鐘" if r.duration_s == r.duration_s else "")]
            hs = self.run_health(r)
            if hs:
                lines.append("△ " + "；".join(hs[:2]))
            link = yeepurl.build("lta", "open", db=self.db.path, run=rid)
            msgs.append((rid, TG.format_message(f"✅ run {rid} 量完了", lines, link)))

        def send_all():                                             # v2.82.0：附上那一筆的縮圖（沒網路就只排文字）
            out = []
            for rid, m in msgs:
                png = None
                if photo:
                    try:
                        png = self._thumb_png_bytes(db.load(rid), infos[rid], size=(720, 440))
                    except Exception:
                        png = None
                out.append(TG.deliver_photo(png, m, cfg) if png else TG.deliver(m, cfg))
            return out
        def done(res, err):
            if err:
                self.status(f"Telegram 通知沒有傳出去：{TG.redact(err)}", "warn")
            elif res and "queued" in res and self.offline_mode():
                self.status(f"✈ 離線模式：Telegram 通知先存在本機（{TG.queued()} 則），按右下角「立刻同步」才傳", "ok")
                self._refresh_net()
            elif res and "queued" in res:
                self.status(f"沒有網路：Telegram 通知先排隊（{TG.queued()} 則），連上網路會自動補傳", "warn")
                self._set_offline("Telegram 通知", quiet=True)
        self._bg(send_all, done)
        return new_done

    # ---------------------------------------------------------------- 離線
    def _set_offline(self, what, retry_update=False, quiet=False):
        """沒有網路：狀態列說明「離線中，連上網路再自動檢查」（不是壞掉）；之後每分鐘看一次網路回來了沒。"""
        from ..core import netstate as NS
        was = getattr(self, "_offline", False)
        self._offline = True
        whats = getattr(self, "_offline_what", None)
        if whats is None:
            whats = self._offline_what = []
        if what and what not in whats:
            whats.append(what)
        self._offline_retry_update = getattr(self, "_offline_retry_update", False) or retry_update
        self._net_online = False
        if quiet:                                       # 呼叫的地方已經自己說明了
            self._offline_said = tuple(whats)
        elif not was or what not in getattr(self, "_offline_said", ()):
            self._offline_said = tuple(whats)
            self.status(f"🌐 {NS.OFFLINE_MSG}（{'、'.join(whats)}）", "warn")
        self._refresh_ai_lab()
        self._refresh_ai_panel()
        self._refresh_net()

    def _probe_network(self, force=False, say=False):
        """離線中：在背景試一下網路（很小的要求），回來了就自動補做剛剛沒做成的事。
        離線模式時不自動試（force=True 是你按的「檢查網路」）。"""
        if getattr(self, "_probing_net", False) or (self.offline_mode() and not force):
            return
        self._probing_net = True
        from ..core import netstate as NS

        def done(ok, err):
            self._probing_net = False
            self._net_online = bool(ok)
            if ok and getattr(self, "_offline", False) and not self.offline_mode():
                self._back_online()
            elif say:
                self.status("🌐 已連上網路" if ok else f"🌐 {NS.OFFLINE_MSG}", "ok" if ok else "warn")
            self._refresh_net()
        self._bg(NS.probe, done)

    def _back_online(self, check=True):
        """網路回來了：清掉離線狀態；剛才沒檢查成的更新再檢查一次、排隊的 Telegram 通知補傳。"""
        whats = list(getattr(self, "_offline_what", None) or [])
        retry = getattr(self, "_offline_retry_update", False)
        self._offline = False
        self._offline_what = []
        self._offline_said = ()
        self._offline_retry_update = False
        msg = "🌐 已連上網路"
        if check and retry:
            msg += "：重新檢查軟體更新…"
            self.check_update()
        elif whats:
            msg += f"（{'、'.join(whats)}恢復正常）"
        self._net_online = True
        self.status(msg, "ok")
        self._flush_telegram()
        self._refresh_ai_lab()
        self._refresh_ai_panel()
        self._refresh_net()

    # ---------------------------------------------------------------- 離線模式、網路狀態（狀態列常駐）
    def _net_start(self):
        self._refresh_net()
        if not os.environ.get("LTA_SELFTEST") and not self._dead:
            self._probe_network()

    def offline_mode(self):
        """離線模式（同一台電腦的 Yeep 軟體共用一個開關，存在 %LOCALAPPDATA%\\Yeep\\network.json）。"""
        from ..core import netstate as NS
        return NS.offline_mode()

    def set_offline_mode(self, on):
        """打開：不自動檢查更新、Telegram 先存本機，只有你按「收更新」「立即檢查更新」「立刻同步」時才連網。"""
        from ..core import netstate as NS
        NS.set_offline_mode(bool(on))
        if on:
            self.status("✈ 離線模式：" + NS.MODE_MSG.split("：", 1)[1] + "（狀態列右下角可以關掉）", "ok")
        else:
            self.status("🌐 離線模式已關：恢復自動檢查更新、Telegram 直接傳送", "ok")
            self._net_online = None
            self._probe_network(force=True)
        self._refresh_net()

    def sync_now(self, ids=None):
        """立刻同步：補傳排隊的 Telegram 通知（離線模式也會連網，因為是你按的；送完還是離線模式）。
        ids：只傳待同步清單裡選的那幾則。和 Magic Tool 的「⇪ 現在送出」同一個規則。"""
        from ..core import sharedqueue as SQ
        from ..core import telegram as TG
        n0 = TG.queued()
        self.status("🌐 立刻同步中…")

        def done(n, err):
            left = TG.queued()
            if err:
                self._sync_last = f"沒有完成：{TG.redact(err)}"
                self.status(f"同步{self._sync_last}", "warn")
            elif n:
                self._net_online = True
                self._sync_last = f"補傳 {n} 則" + (f"，還有 {left} 則沒傳出去" if left else "")
                self.status(f"🌐 已補傳 {n} 則 Telegram 通知" + (f"，還有 {left} 則沒傳出去（還是連不上）" if left else ""), "ok")
                self._net_flash(SQ.recovered_text(n))
            elif n0:
                self._net_online = False
                self._sync_last = "連不上網路，等一下再按一次"
                self.status(f"🌐 {left} 則 Telegram 通知還是傳不出去：連不上網路，等一下再按一次", "warn")
            else:
                self._sync_last = ""
                self.status("🌐 沒有排隊等同步的東西", "ok")
            self._refresh_net()
        self._bg(lambda: TG.flush(ids=ids), done)

    def _net_state(self):
        """None = 還沒檢查；True / False = 連得上 / 連不上（離線模式時是 None）。"""
        if self.offline_mode():
            return None
        return False if getattr(self, "_offline", False) else getattr(self, "_net_online", None)

    def _net_flash(self, text, ms=8000):
        """狀態列右下角短暫顯示（例如「已連線，補送 3 筆」），約 8 秒後回到常駐的「已連線 / 離線 / N 筆待同步」。"""
        import time as _time
        self._net_flash_until = (text, _time.time() + ms / 1000.0)
        self._refresh_net()
        try:
            self.root.after(ms + 50, self._refresh_net)
        except tk.TclError:
            pass

    def open_queue(self):
        """📋 待同步清單：排隊的 Telegram 通知一則一則看、全部送出 / 送出選的 / 刪掉；也看得到 Magic Tool 排隊的。"""
        from .queue_dialog import open_dialog
        return open_dialog(self)

    def _share_queue(self):
        """寫共用的待同步摘要（core/sharedqueue.py，Magic Tool 看得到；內容變了才寫）；排超過 7 天的提醒一次。"""
        from ..core import sharedqueue as SQ
        from ..core import telegram as TG
        try:
            items = TG.summary_items()
        except Exception:
            return
        sig = tuple((x["t"], x["label"]) for x in items)
        if sig != getattr(self, "_sq_sig", None):
            self._sq_sig = sig
            try:
                SQ.write("lta", items)
            except Exception:
                _swallowed()
        n = SQ.stale(items)
        self._stale_note = SQ.stale_text(n) if n else ""
        if n:
            try:
                due = SQ.remind_due("lta", items)
            except Exception:
                due = False
            if due:
                self.status(f"⏰ Telegram 通知{self._stale_note}：點狀態列右下角 →「📋 待同步清單」", "warn")

    def _net_queued(self):
        try:
            from ..core import telegram as TG
            return TG.queued()
        except Exception:
            return 0

    def _refresh_net(self):
        lab = getattr(self, "net_lab", None)
        if lab is None:
            return
        import time as _time
        from ..core import netstate as NS
        self._share_queue()
        mode = self.offline_mode()
        online = self._net_state()
        q = self._net_queued()
        icon = "✈" if mode else "🌐"
        fl = getattr(self, "_net_flash_until", None)
        try:
            if fl is not None and _time.time() < fl[1]:
                lab.configure(text=f"🌐 {fl[0]}", fg=T.SUCCESS)
            else:
                self._net_flash_until = None
                fg = T.WARNING if (mode or online is False or q) else (T.SUCCESS if online else T.NOTE)
                lab.configure(text=f"{icon} {NS.state_text(online, mode, q)}", fg=fg)
        except tk.TclError:
            pass
        d = getattr(self, "_queue_dlg", None)
        if d is not None and d.alive():
            d.fill()

    def _net_tip(self):
        from ..core import netstate as NS
        q = self._net_queued()
        if self.offline_mode():
            s = NS.MODE_MSG
        elif getattr(self, "_offline", False) or getattr(self, "_net_online", None) is False:
            s = "目前連不上網路（" + NS.OFFLINE_MSG + "）"
        elif getattr(self, "_net_online", None):
            s = "已連上網路"
        else:
            s = "還沒檢查過網路"
        from ..core import sharedqueue as SQ
        other = SQ.others_text(exclude="lta")
        stale = getattr(self, "_stale_note", "")
        return (s + (f"\n{q} 則 Telegram 通知排隊中（還沒傳出去）" if q else "") + (f"\n⏰ {stale}" if stale else "")
                + (f"\n同一台電腦：{other}" if other else "") + "\n點一下：待同步清單、離線模式開關、立刻同步")

    def net_menu(self, event=None):
        m = tk.Menu(self.root, tearoff=0)
        mode = self.offline_mode()
        m.add_command(label="📋 待同步清單…（一則一則看、送出、刪除）", command=self.open_queue)
        m.add_command(label=("✓ " if mode else "　") + "離線模式（只在收更新、你按的時候連網）",
                      command=lambda: self.set_offline_mode(not mode))
        q = self._net_queued()
        m.add_command(label="🌐 立刻同步" + (f"（{q} 則排隊中）" if q else "（沒有排隊的）"), command=self.sync_now)
        m.add_command(label="🌐 檢查網路", command=lambda: self._probe_network(force=True, say=True))
        try:
            x = event.x_root if event is not None else self.root.winfo_pointerx()
            y = event.y_root if event is not None else self.root.winfo_pointery()
            m.tk_popup(x, y)
        finally:
            m.grab_release()

    def _refresh_ai_panel(self):
        win = getattr(self, "_ai_win", None)
        if win is not None:
            try:
                win.refresh()
            except Exception:
                _swallowed()

    def _flush_telegram(self):
        """每 5 分鐘：有排隊的 Telegram 通知就在背景補傳（沒網路就下次再試）。"""
        from ..core import telegram as TG
        if not TG.queued() or self.offline_mode():           # 離線模式：等你按「立刻同步」
            self._refresh_net()
            return

        def done(n, err):
            if n:
                from ..core import sharedqueue as SQ
                self._sync_last = f"自動補傳 {n} 則"
                self.status(f"網路回來了：補傳 {n} 則 Telegram 通知", "ok")
                self._net_flash(SQ.recovered_text(n))
            self._refresh_net()
        self._bg(TG.flush, done)

    def open_notes(self):
        from .notes_ui import NotesDialog
        NotesDialog(self)

    def _notes_md_path(self):
        if not self.db:
            return None
        stem = os.path.splitext(os.path.basename(self.db.path))[0]
        return os.path.join(self._out_dir(), f"分析筆記_{safe_name(stem)}.md")

    def _note_path(self, rel):
        return os.path.join(self._out_dir(), rel)

    def add_note(self, text, author="我", title="", attach_figure=False, source="", record=True):
        """新增一則筆記：記下目前的功能、選取的 run、資料處理；可以附上目前的圖。回傳筆記。"""
        if not self.db:
            raise ValueError("還沒有開啟資料庫")
        import uuid
        a = self.current[self.category]
        steps = self.steps_now()
        n = {"id": uuid.uuid4().hex[:12], "t": time.time(), "author": author, "source": source,
             "title": str(title or "").strip()[:120], "text": str(text).strip(),
             "analysis": a.name, "runs": [i.run_id for i in self._selected_infos()][:200],
             "pipeline": PL.describe(steps)}
        if attach_figure and self.result is not None:
            rel = os.path.join("notes", f"{time.strftime('%Y%m%d_%H%M%S')}_{n['id'][:6]}.png")
            path = self._note_path(rel)
            ensure_dir(os.path.dirname(path))
            self.hover._hide_all()
            from . import legendhide as LH, darkfig as DF
            with LH.clean_legends(self.fig), DF.light_export(self.fig):   # 筆記裡的圖也一樣：藏起來的不放、白底
                self.fig.savefig(path, dpi=110)
            self.canvas.draw_idle()
            n["image"] = rel.replace(os.sep, "/")
        self._notes.append(n)
        if record and not getattr(self, "_undoing", False):
            self._push_history([("__note__", "", n["id"], "", json.dumps(n, ensure_ascii=False))])
        self._notes_changed()
        self.status(f"📝 已寫進筆記（{'🤖 AI' if author == 'AI' else '我'}）：{(n['title'] or n['text'])[:40]}", "ok")
        return n

    def delete_note(self, nid, record=True):
        n = next((x for x in self._notes if x.get("id") == nid), None)
        if n is None:
            return
        self._notes = [x for x in self._notes if x.get("id") != nid]
        if record and not getattr(self, "_undoing", False):
            self._push_history([("__note__", "", nid, json.dumps(n, ensure_ascii=False), "")])
        self._notes_changed()

    def _apply_note_change(self, nid, old_js, new_js):
        """Ctrl+Z / Ctrl+Y：new_js 空 = 拿掉這則；有內容 = 放回去。"""
        self._notes = [x for x in self._notes if x.get("id") != nid]
        if new_js:
            try:
                self._notes.append(json.loads(new_js))
                self._notes.sort(key=lambda x: x.get("t", 0))
            except (ValueError, TypeError):
                pass
        self._notes_changed()

    def _notes_changed(self):
        self._save_per_run()
        self._write_notes_md()
        self._refresh_notes_ui()

    def _refresh_notes_ui(self):
        btn = getattr(self, "_notes_btn", None)
        if btn is not None:
            try:
                n = len(getattr(self, "_notes", []))
                self._set_icon_text("notes", f"📝 筆記（{n}）" if n else "📝 筆記", f"📝{n}" if n else "📝")
                self._icon_row.after_idle(self._icon_row.reflow)
            except tk.TclError:
                pass
        win = getattr(self, "_notes_win", None)
        if win is not None:
            win.refresh()

    def _write_notes_md(self):
        """筆記也寫成 Markdown 檔放在資料庫旁邊（01 Figure\\gui），換電腦、給別人看都帶得走。"""
        path = self._notes_md_path()
        if not path:
            return
        if not self._notes and not os.path.exists(path):
            return
        lines = [f"# 分析筆記：{self.db.name}", "", f"資料庫：`{self.db.path}`", ""]
        if not self._notes:
            lines.append("（目前沒有筆記）")
        for n in reversed(self._notes):
            who = "🤖 AI" + (f"（{n['source']}）" if n.get("source") else "") if n.get("author") == "AI" else "✎ 我"
            lines.append(f"## {time.strftime('%Y-%m-%d %H:%M', time.localtime(n.get('t', 0)))}　{who}"
                         + (f"　{n['title']}" if n.get("title") else ""))
            meta = [f"功能：{n['analysis']}" if n.get("analysis") else "",
                    ("run：" + ", ".join(map(str, n["runs"]))) if n.get("runs") else "",
                    f"資料處理：{n['pipeline']}" if n.get("pipeline") else ""]
            meta = [m for m in meta if m]
            if meta:
                lines.append("*" + "　·　".join(meta) + "*")
            lines += ["", n.get("text", ""), ""]
            if n.get("image"):
                lines += [f"![附圖]({n['image']})", ""]
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
        except OSError as e:
            self.status(f"沒辦法寫入筆記檔：{e}", "warn")

    # ------------------------------------------------------------------ 🧪 可疊的資料處理
    def open_pipeline(self):
        from .pipeline_ui import PipelineDialog
        PipelineDialog(self)

    # ---------------------------------------------------------------- 🎚 色階（直方圖 · 上下限 · gamma）
    # ---------------------------------------------------------------- 📌 釘選比較
    def pin_figure(self):
        from . import pins_ui, history_ui
        lst = history_ui.entries(self)
        if lst:
            lst[-1]["star"] = True                         # v2.77.0：釘選的那張在 🗂 歷史圖裡也 ⭐ 留著
        return pins_ui.pin(self)

    def open_history(self):
        """🗂 歷史圖（v2.77.0）：每次畫好的圖都記著，勾選幾筆疊在一起比較、↺ 回到那一步。"""
        from . import history_ui
        return history_ui.HistoryWindow(self)

    def open_pins(self):
        from . import pins_ui
        pins_ui.PinsWindow(self)

    def _refresh_pins_soon(self):
        """比較視窗開著時，「目前的圖」跟著更新（連續換 run 時只更新最後一張）。"""
        if getattr(self, "_pins_win", None) is None:
            return
        job = getattr(self, "_pins_job", None)
        if job is not None:
            try:
                self.root.after_cancel(job)
            except Exception:
                _swallowed()

        def go():
            self._pins_job = None
            w = getattr(self, "_pins_win", None)
            if w is not None:
                try:
                    w.refresh()
                except tk.TclError:
                    self._pins_win = None
        self._pins_job = self.root.after(600, go)

    @staticmethod
    def _cuts_ui():
        from . import cuts_ui
        return cuts_ui

    def open_clim(self):
        from .clim_ui import ClimDialog, color_meshes
        if not color_meshes(self.fig):
            self.status("目前的圖沒有色圖：畫 2D 色圖類的功能後再調色階（也可以在色條上點兩下）", "warn")
        ClimDialog(self)

    def _clim_store(self):
        a = self.current.get(self.category)
        return a.store_key if a is not None else None

    def clim_override(self, k):
        lst = (self._view.get("clims") or {}).get(self._clim_store()) or []
        return lst[k] if 0 <= k < len(lst) and lst[k] else None

    def set_clim_override(self, k, val):
        """記住色階視窗的調整（依功能，存在這個資料庫）；None = 清掉，回到參數區的色階設定。"""
        key = self._clim_store()
        if key is None:
            return
        allc = self._view.setdefault("clims", {})
        lst = list(allc.get(key) or [])
        while len(lst) <= k:
            lst.append(None)
        lst[k] = [float(v) for v in val] if val else None
        if any(lst):
            allc[key] = lst
        else:
            allc.pop(key, None)
        self._schedule_view_save()

    def weak_on(self):
        """「看弱的結構」現在這個分析有沒有開（依分析、依資料庫記住）。"""
        return bool((self._view.get("weak") or {}).get(self._clim_store()))

    def _log_on(self):
        """「Y 軸 log」（色圖 = log 色階）開著：小的值已經放大了，「看弱的結構」先不疊上去。"""
        from . import workbar
        return workbar._ylog(self)

    def set_weak(self, on):
        key, w = self._clim_store(), self._view.setdefault("weak", {})
        if key is None or bool(w.get(key)) == bool(on):
            return
        if on:
            w[key] = True
        else:
            w.pop(key, None)
        self._schedule_view_save()

    def toggle_weak(self):
        """一鍵：顏色多留給小的值（v2.204.0，建議 8）。只換顏色怎麼對，數值、上下限都不變；再按一次回來。"""
        from ..core.colornorm import color_meshes, weak_helps
        if not color_meshes(self.fig):
            self.status("目前的圖沒有色圖：畫 2D 色圖類的功能後再按", "warn")
            return None
        on = not self.weak_on()
        if on and self._log_on():
            self.status("現在是 log 色階，小的值已經放大了。要用「看弱的結構」先取消「Y 軸 log」", "info")
            return False
        if on and not any(weak_helps(m) for m in color_meshes(self.fig)):
            self.status("這張圖大部分的值已經在色階中間，放大弱的不會更清楚。雜訊蓋住的話先按「平滑」", "info")
            return False
        self.set_weak(on)
        for k in range(len(color_meshes(self.fig)) if on else 0):
            v = self.clim_override(k)                         # 之前自己調過 gamma 的：上下限留著，gamma 交給這個
            if v and len(v) > 2 and abs(v[2] - 1) > 1e-3:
                self.set_clim_override(k, (v[0], v[1], 1.0))
        self._schedule_plot(delay=10)
        self.status("看弱的結構：開著。顏色多留給小的值，數值、上下限不變；再按一次回來" if on else "看弱的結構：關掉了", "ok")
        return on

    def after_clim_reset(self):
        self._schedule_plot(delay=10)
        self.status("色階：回到參數區的設定", "ok")

    def _prefill_clim_params(self, a):
        """色階範圍不是「手動」時：把現在色圖的上下限填進「手動下限 / 上限」（灰字、不會重畫）；切到手動就從整張圖開始改。"""
        keys = {q.key for q in a.global_params}
        if not {"range", "vmin", "vmax"} <= keys:
            return
        vars_ = self.param_vars.get(a.store_key, {})
        rv, lo_v, hi_v = vars_.get("range"), vars_.get("vmin"), vars_.get("vmax")
        if rv is None or lo_v is None or hi_v is None:
            return
        try:
            if str(rv.get()).startswith("手動"):
                return
            from ..core.colornorm import color_meshes
            ms = color_meshes(self.fig)
            if not ms:
                return
            lo, hi = ms[0].get_clim()
            if not (np.isfinite(lo) and np.isfinite(hi)):
                return
        except Exception:
            return
        old = self._loading_params
        self._loading_params = True                      # 只是顯示：不記進 Ctrl+Z、不重畫、不存
        try:
            lo_v.set(f"{lo:.4g}")
            hi_v.set(f"{hi:.4g}")
        except tk.TclError:
            pass
        finally:
            self._loading_params = old

    def _apply_clims(self, fig=None):
        """重畫後套用色階視窗記住的上下限與 gamma。"""
        lst = (self._view.get("clims") or {}).get(self._clim_store()) or []
        weak = self.weak_on() and not self._log_on()
        if not any(lst) and not weak:
            return
        from ..core.colornorm import apply_norm, color_meshes, show_weak
        meshes = color_meshes(fig or self.fig)
        for m, v in zip(meshes, lst):
            if v:
                try:
                    apply_norm(m, *v)
                except Exception:
                    _swallowed()
        for m in meshes if weak else ():
            show_weak(m)

    def _refresh_clim_dlg(self):
        dlg = getattr(self, "_clim_dlg", None)
        if dlg is not None and dlg.win is not None:
            try:
                dlg.refresh()
            except tk.TclError:
                self._clim_dlg = None

    def submean_on(self):
        """資料處理的「減平均」現在有沒有在做（總開關、套用範圍、那一步都要開）。"""
        return any(st["key"] == "submean" for st in PL.active_steps(getattr(self, "_pipeline", None), self.category))

    # ---------------------------------------------------------------- ⌫ 跳點（v2.72.0，core/spikes.py）
    def _spike_mark(self, run_id):
        """清單的「✂ N」：這一筆移除了幾個點。"""
        from ..core import spikes as SP
        from ..core import repair as RP
        n, m = SP.count(run_id), RP.count(run_id)
        up = any(o.get("op") == "shift" for v in (RP.RAW.get(int(run_id)) or {}).values() for o in v)
        return (f" ✂{n}" if n else "") + (f" ≈{m}" if m else "") + (" ↕" if up else "")

    def _eraser_key(self, event):
        """Enter / Esc：⌫ 修 noise 有選好的點時套用 / 取消（焦點在輸入框裡不搶；圖本身有焦點時 matplotlib 那邊處理）。"""
        tool = getattr(self, "_eraser_tool", None)
        if tool is None or not tool.n_any():
            return None
        w = event.widget
        try:
            if w is self.canvas.get_tk_widget():
                return None
            if w.winfo_class() in ("Entry", "TEntry", "Text", "Spinbox", "TSpinbox", "TCombobox"):
                return None
        except Exception:
            _swallowed()
        if event.keysym == "Escape":
            tool.cancel()
        else:
            tool.apply()
        return "break"

    def _enter_key(self, event):
        """主視窗按 Enter：⌫ 修 noise 有選好的點 → 套用；輸入框照它自己的；其他 = 重畫。
        v2.166.0：以前焦點不在圖上（剛關掉一個視窗、點過清單）時會直接重畫，選好的點就不見了。"""
        if self._eraser_key(event) == "break":
            return "break"
        if event.widget is self.canvas.get_tk_widget() and self._eraser_on:
            return None                                    # 圖自己收 Enter（剛套用完會重畫），不用再畫一次
        if not isinstance(event.widget, (tk.Entry, ttk.Entry, tk.Text)):
            self.plot()
        return None

    def toggle_eraser(self, on=None):
        """⌫ 修 noise 的開關：開著時左鍵點圖 / 拖曳 = 選點（紅圈），按 Enter 拿掉（或放回），Esc 取消。"""
        if on is None and not self._eraser_on and not getattr(self, "last_items", None):
            self.status("先選一筆資料、畫出圖，再用「⌫ 修 noise」", "info")
            return False
        self._eraser_on = (not self._eraser_on) if on is None else bool(on)
        if self._eraser_on and getattr(self, "_work_open", None):       # 「處理」「輸出」那兩列和修 noise 放同一個位置
            from . import workbar
            self._work_open.clear()
            workbar.show(self)
        tool = getattr(self, "_eraser_tool", None)
        applied = None
        if not self._eraser_on and tool is not None and tool.n_any() and not tool.done and tool.mpending is None:
            applied = tool.apply()                       # 使用者 17:02：再按一次「⌫ 修 noise」= 套用選好的點、再關掉
        from . import noise_ui as NZ
        if not self._eraser_on:
            self._noise_sel = None
        NZ.show(self)                                    # v2.139.0：圖上方那一列（怎麼修）；關掉就收起來
        self._set_icon_text("erase", "⌫ 修 noise ✓" if self._eraser_on else "⌫ 修 noise", "修 noise ✓" if self._eraser_on else "修 noise")
        try:
            self.canvas.get_tk_widget().configure(cursor="X_cursor" if self._eraser_on else "")
        except Exception:
            _swallowed()
        if self._eraser_on:
            msg = "⌫ 修 noise：開。點一下或框選跳點，按 Enter 就拿掉（Ctrl+Z 復原、Esc 取消）；要平滑、直線補、接回去：按上面的按鈕"
        else:
            msg = "⌫ 修 noise：關" + (f"（選的 {applied[1]} 點已經{applied[0]}；Ctrl+Z 復原）" if applied and applied[0] else "")
        self.status(msg, "ok" if (self._eraser_on or applied) else "info")
        return self._eraser_on

    def show_removed(self, on=None):
        """拿掉的點要不要畫紅 ×（v2.204.0，使用者 2026-12-30「移除完後不用顯示 ❌」）：平常不畫；要一點一點放回來時再打開。"""
        from ..analysis1d._common import SHOW_REMOVED
        SHOW_REMOVED["on"] = (not SHOW_REMOVED["on"]) if on is None else bool(on)
        if self.gui_settings.get("show_removed", False) != SHOW_REMOVED["on"]:
            self.gui_settings["show_removed"] = SHOW_REMOVED["on"]
            ST.save_settings(self.gui_settings)
            if self.result is not None:
                self.plot()
            self.status("拿掉的點畫紅 ×：開著「⌫ 修 noise」點它、按 Enter 就放回來" if SHOW_REMOVED["on"] else "拿掉的點不畫記號（Ctrl+Z 復原）", "ok")
        return SHOW_REMOVED["on"]

    def _spikes_json(self):
        from ..core import spikes as SP
        from ..core import repair as RP
        return json.dumps(dict(SP.to_store(), **{"#fix": RP.to_store()}), sort_keys=True)

    def set_spikes_store(self, store, record=True, msg=None, replot=True):
        """整份換掉（讀回、Ctrl+Z 用）。store = spikes.to_store() 的格式。"""
        from ..core import spikes as SP
        old = self._spikes_json()
        SP.SPIKES.clear()
        SP.SPIKES.update(SP.from_store(store))
        if "#fix" in (store or {}):                      # 沒有這一項的（讀回跳點檔）→ 手動修過的照舊
            from ..core import repair as RP
            RP.load_store(store["#fix"])
        self._after_spikes(old, record, msg, replot)

    def toggle_spikes(self, groups, on=None, msg_prefix=""):
        """groups = {(run_id, 通道): [第幾點…]}。on=None：全部都已經移除 → 放回，不然 → 全部移除。可以 Ctrl+Z。
        回傳 (做了什麼, 幾點)。"""
        from ..core import spikes as SP
        groups = {(int(r), str(ch)): [int(i) for i in idx] for (r, ch), idx in (groups or {}).items() if idx}
        if not groups:
            return None, 0
        if on is None:
            on = not all(set(idx) <= SP.removed(r, ch) for (r, ch), idx in groups.items())
        if on and getattr(self, "raw_mode", False):          # 原始資料模式：拿掉了也看不出來 → 先關掉（v2.204.0）
            self.toggle_raw(False)
        old = self._spikes_json()
        n = 0
        for (r, ch), idx in groups.items():
            SP.toggle(r, ch, idx, on=on)
            n += len(idx)
        what = "移除" if on else "放回"
        if len(groups) == 1 and n == 1:
            (r, ch), idx = next(iter(groups.items()))
            where = self._spike_where(r, ch, idx[0])
            msg = f"{msg_prefix}{what} run {r} 的 1 個點（{ch} 第 {idx[0]} 點{where}）"
        else:
            msg = f"{msg_prefix}{what} {n} 個點（{len({r for r, _c in groups})} 筆）"
        self._after_spikes(old, True, msg + "（原始資料不動；" + "Ctrl+Z 復原）")
        return what, n

    def _spike_where(self, rid, ch, i):
        try:
            ds = self._get_ds(rid)
            tbl = (getattr(ds, "tables", None) or {}).get(ch) or ds.data
            x = float(tbl[ds.setpoints[0]][i])
            from ..core.measurement import si_scale
            sx, u = si_scale([x], (ds.units or {}).get(ds.setpoints[0], ""))
            return f"，{ds.setpoints[0]} = {x / sx:.4g} {u}"
        except Exception:
            return ""

    def _after_spikes(self, old, record, msg=None, replot=True):
        new = self._spikes_json()
        if old == new:
            return
        self._save_per_run()
        if record and not getattr(self, "_undoing", False):
            self._push_history([("__spikes__", "", "", old, new)])
        try:
            self._fill_tree()
        except Exception:
            _swallowed()
        if msg:
            self.status(msg, "ok")
        if replot and self.tree.selection():
            self._schedule_plot(30)

    def clear_spikes(self, run_ids):
        """放回這幾筆移除的所有點。"""
        from ..core import spikes as SP
        store = SP.to_store()
        n = sum(SP.count(r) for r in run_ids)
        from ..core import repair as RP
        fix = RP.to_store()
        m = sum(RP.count(r) for r in run_ids)
        for r in run_ids:
            store.pop(str(int(r)), None)
            (fix.get("raw") or {}).pop(str(int(r)), None)
        store["#fix"] = fix
        self.set_spikes_store(store, msg=f"放回 {len(run_ids)} 筆移除的 {n} 個點" + (f"、手動修過的 {m} 處" if m else "") + "（Ctrl+Z 復原）")
        return n + m

    def clear_view_fix(self):
        """⌫ 修 noise：這個功能「只有這張圖」修過的全部放回。"""
        from ..core import repair as RP
        name = self.current[self.category].name
        old = self._spikes_json()
        n = sum(len(v) for v in (RP.VIEW.pop(name, None) or {}).values())
        if n:
            self._after_spikes(old, True, f"「{name}」圖上手動修過的 {n} 處放回來了（Ctrl+Z 復原）")
        return n

    def open_spike_finder(self):
        """⌫ 自動找跳點：選的每一筆一起跑，紅 × 預覽、表格寫每筆幾個點，按「套用」才拿掉；◀ ▶ 逐筆看。"""
        from .spikes_ui import SpikeFinder
        return SpikeFinder(self)

    def export_spikes(self, path=None):
        """⇩ 匯出移除的跳點（照 GUID，換電腦、別的資料庫複本也讀得回來）。"""
        from ..core import spikes as SP
        if not self.db:
            return None
        if path is None:
            from tkinter import filedialog
            path = filedialog.asksaveasfilename(parent=self.root, title="匯出移除的跳點", defaultextension=".json",
                                                initialfile=f"{os.path.splitext(self.db.name)[0]}_spikes.json",
                                                filetypes=[("跳點", "*.json")])
            if not path:
                return None
        infos = {}
        dss = {}
        from ..core import repair as RP
        for rid in set(SP.SPIKES) | set(RP.RAW):
            try:
                infos[rid] = self.db.info(rid)
                dss[rid] = self._get_ds(rid)
            except Exception:
                _swallowed()
        with open(path, "w", encoding="utf-8") as f:
            json.dump(SP.export_json(infos, dss), f, ensure_ascii=False, indent=1)
        self.status(f"移除的點、手動修過的匯出到 {path}（{sum(SP.count(r) for r in SP.SPIKES)} 點、{sum(RP.count(r) for r in RP.RAW)} 處）", "ok")
        return path

    def import_spikes(self, path=None):
        """⇧ 讀回移除的跳點：照 GUID 對到這個資料庫的 run（加進目前的，不會蓋掉）。"""
        from ..core import spikes as SP
        if not self.db:
            return None
        if path is None:
            from tkinter import filedialog
            path = filedialog.askopenfilename(parent=self.root, title="讀回移除的跳點", filetypes=[("跳點", "*.json")])
            if not path:
                return None
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            g2r = {str(getattr(r, "guid", "") or ""): r.run_id for r in self.all_runs if getattr(r, "guid", "")}
            fixes = {}
            got, ok, skip = SP.import_json(data, g2r, fixes)
        except (OSError, ValueError) as e:
            self.status(f"讀不了：{e}", "warn")
            return None
        store = SP.to_store()
        for rid, chans in got.items():
            cur = store.setdefault(str(rid), {})
            for ch, idx in chans.items():
                cur[ch] = sorted(set(cur.get(ch, [])) | set(idx))
        if fixes:
            from ..core import repair as RP
            fx = RP.to_store()
            for rid, chans in fixes.items():             # 同一個通道兩邊都修過 → 用檔案裡的
                fx.setdefault("raw", {}).setdefault(str(rid), {}).update(chans)
            store["#fix"] = fx
        self.set_spikes_store(store, msg=f"讀回跳點：對上 {ok} 筆" + (f"、{skip} 筆這個資料庫沒有（略過）" if skip else "")
                              + "（Ctrl+Z 復原）")
        return ok, skip

    def _eraser_menu(self, x, y):
        from ..core import spikes as SP
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label=("✓ " if self._eraser_on else "") + "⌫ 修 noise（點一下 / 框選，再選怎麼修）", command=self.toggle_eraser)
        m.add_command(label="⌫ 自動找跳點（選的每一筆）…", command=self.open_spike_finder)
        ids = [int(i) for i in self.tree.selection()]
        from ..core import repair as RP
        n = sum(SP.count(r) + RP.count(r) for r in ids)
        m.add_command(label=f"↺ 選的這幾筆：移除的點、修過的地方全部放回（{n}）", command=lambda: self.clear_spikes(ids),
                      state="normal" if n else "disabled")
        nv = sum(len(v) for v in (RP.VIEW.get(self.current[self.category].name) or {}).values())
        m.add_command(label=f"↺ 這個功能：只在圖上修過的全部放回（{nv}）", command=self.clear_view_fix, state="normal" if nv else "disabled")
        from ..analysis1d._common import SHOW_REMOVED
        m.add_command(label=("✓ " if SHOW_REMOVED["on"] else "") + "在圖上標出拿掉的點（紅 ×）", command=self.show_removed)
        m.add_separator()
        m.add_command(label="⇩ 匯出移除的點、修過的地方…", command=self.export_spikes, state="normal" if SP.SPIKES or RP.RAW else "disabled")
        m.add_command(label="⇧ 讀回移除的點、修過的地方…", command=self.import_spikes, state="normal" if self.db else "disabled")
        try:
            m.tk_popup(x, y)
        finally:
            m.grab_release()

    # ---------------------------------------------------------------- 🌡 同一組的所有溫度（v2.72.0）
    def same_group_runs(self, run_id, t_lo=None, t_hi=None):
        """名稱除了溫度（T_1.2K、T=300mK…）以外都一樣、量測方式也一樣的 run；可以只要某個溫度範圍（K）。照溫度排好。"""
        from ..core.measurement import temp_group_key
        try:
            r0 = self.db.info(int(run_id))
        except Exception:
            return []
        key = temp_group_key(r0.exp_name)
        out = []
        for r in self.all_runs:
            if temp_group_key(r.exp_name) != key or bool(r.is_2d) != bool(r0.is_2d) or r.mode != r0.mode:
                continue
            T = r.T_K
            if (t_lo is not None or t_hi is not None) and T is None:
                continue
            if t_lo is not None and T < t_lo:
                continue
            if t_hi is not None and T > t_hi:
                continue
            out.append(r)
        return sorted(out, key=lambda r: (r.T_K if r.T_K is not None else float("inf"), r.run_id))

    def select_same_group(self, run_id, t_lo=None, t_hi=None):
        runs = self.same_group_runs(run_id, t_lo, t_hi)
        if not runs:
            self.status("同一組裡沒有這個溫度範圍的 run", "warn")
            return []
        ids = [str(r.run_id) for r in runs]
        shown = [i for i in ids if self.tree.exists(i)]
        hidden = len(ids) - len(shown)
        if shown:
            self.tree.selection_set(shown)
            self.tree.see(shown[0])
        Ts = [r.T_K for r in runs if r.T_K is not None]
        rng = f"{min(Ts):g}–{max(Ts):g} K" if Ts else ""
        self.status(f"選了同一組的 {len(shown)} 筆（{rng}）" + (f"；{hidden} 筆被篩選藏起來了" if hidden else ""), "ok")
        return shown

    def ask_same_group_range(self, run_id):
        """🌡 同一組、只選某個溫度範圍：問最低、最高溫度（K）。"""
        from tkinter import simpledialog
        runs = self.same_group_runs(run_id)
        Ts = [r.T_K for r in runs if r.T_K is not None]
        if not Ts:
            self.status("這一組的 run 都沒有溫度", "warn")
            return None
        v = simpledialog.askstring("同一組、只選某個溫度範圍",
                                   f"同一組 {len(runs)} 筆，溫度 {min(Ts):g} ~ {max(Ts):g} K。\n"
                                   "要選的範圍（K），例如「0.03-0.5」「0.1~1」「<0.5」「>1」：", parent=self.root,
                                   initialvalue=f"{min(Ts):g}-{max(Ts):g}")
        if not v:
            return None
        from ..core.measurement import parse_t_range
        lo, hi = parse_t_range(v)
        if lo is None and hi is None:
            self.status(f"看不懂「{v}」：寫成 0.03-0.5、<0.5 或 >1", "warn")
            return None
        return self.select_same_group(run_id, lo, hi)

    def toggle_submean(self):
        """🎚 色階旁邊的「Δ 減平均」：開 → 資料處理加（或打開）「減平均」；關 → 那一步關掉（其他步驟不動）。可以 Ctrl+Z。"""
        pipe = PL.normalize(getattr(self, "_pipeline", None))
        steps = [st for st in pipe["steps"] if st["key"] == "submean"]
        if self.submean_on():
            for st in steps:
                st["on"] = False
            msg = "減平均：關（資料處理裡那一步關掉，Ctrl+Z 復原）"
        else:
            if steps:
                steps[0]["on"] = True
            else:
                pipe["steps"].append(PL.new_step("submean"))
            pipe["on"] = True
            if (pipe["scope"] == "只有 1D" and self.category != "1D") or (pipe["scope"] == "只有 2D" and self.category != "2D"):
                pipe["scope"] = PL.SCOPES[0]
            how = next((st.get("how") for st in pipe["steps"] if st["key"] == "submean" and st["on"]), PL.SUBMEAN[0])
            msg = f"減平均：開（{how}；要改成每欄減、中位數，打開「🧪 資料處理」；Ctrl+Z 復原）"
        self.set_pipeline(pipe)
        self._update_proc_chip()
        self.status(msg, "ok")

    def add_pipeline_step(self, key, open_dialog=True):
        """v2.68.0：在資料處理加一步（已經有就打開那一步），總開關打開、打開「🧪 資料處理」。背景相減、線性化從左邊的卡片
        改成步驟後，Ctrl+K「背景相減」「線性化」走這裡。可以 Ctrl+Z。線性化後面沒有「微分」就順便加一個。"""
        pipe = PL.normalize(getattr(self, "_pipeline", None))
        have = [st for st in pipe["steps"] if st["key"] == key]
        if have:
            have[0]["on"] = True
        else:
            pipe["steps"].append(PL.new_step(key))
            if key == "linearize" and not any(st["key"] == "deriv" for st in pipe["steps"]):
                pipe["steps"].append(PL.new_step("deriv"))
        pipe["on"] = True
        if (pipe["scope"] == "只有 1D" and self.category != "1D") or (pipe["scope"] == "只有 2D" and self.category != "2D"):
            pipe["scope"] = PL.SCOPES[0]
        self.set_pipeline(pipe)
        if open_dialog:
            self.open_pipeline()
        self.status(f"資料處理：{PL.STEPS[key][0]} 開著（在「🧪 資料處理」調參數；「↗ 詳細」看完整的功能；Ctrl+Z 復原）", "ok")
        return pipe

    def set_pipeline(self, pipe, record=True):
        """換資料處理的設定：存到這個資料庫、放進 Ctrl+Z 紀錄、重畫。"""
        new = PL.normalize(pipe)
        old = PL.normalize(getattr(self, "_pipeline", None))
        if new == old:
            return
        self._pipeline = new
        if record and not getattr(self, "_undoing", False):
            self._push_history([("__pipe__", "", "", json.dumps(old, ensure_ascii=False),
                                 json.dumps(new, ensure_ascii=False))])
        self._save_per_run()
        self._update_proc_chip()
        dlg = getattr(self, "_pipe_dlg", None)
        if dlg is not None:
            dlg.refresh()
        steps = PL.active_steps(new, self.category)
        self.status(("🧪 資料處理：" + " → ".join(PL.short_tags(steps))) if steps else "資料處理：不處理（原始資料）", "ok")
        self._schedule_plot(delay=30)

    # ------------------------------------------------------------------ Ctrl+C 複製圖
    def _ctrl_c(self, event, vector=False):
        w = getattr(event, "widget", None)
        kinds = tuple(k for k in (getattr(tk, n, None) for n in ("Entry", "Text", "Spinbox", "Listbox"))
                      if isinstance(k, type)) + tuple(k for k in (getattr(ttk, n, None) for n in
                                                                   ("Entry", "Combobox", "Spinbox")) if isinstance(k, type))
        if isinstance(w, kinds):
            return None                                    # 在輸入框裡 → 照常複製文字
        self.copy_figure(vector=vector)
        return "break"

    def copy_figure(self, vector=False, panel=None):
        """把目前的圖放到剪貼簿：PNG（依「存圖大小」與 dpi）；vector=True 時另外放向量圖（SVG / Mac 是 PDF）。
        panel：只複製第幾張子圖（和「⬇ 存圖」選幾張一樣，暫時只留那張、排滿，複製完原樣還原）；None = 整張圖。"""
        if self.result is None:
            self.status("目前沒有圖可以複製（先畫圖）", "warn")
            return False
        import sys
        from . import clipboard
        from . import panels as PN
        tmp = TMP.mkdtemp(prefix="lta_clip_")
        png = os.path.join(tmp, "figure.png")
        extra = {}
        self.hover._hide_all()
        gs_all = PN.groups(self.fig)
        keep = [panel] if (panel is not None and len(gs_all) >= 2 and 0 <= panel < len(gs_all)) else None
        what = f"「{gs_all[panel]['label']}」這張圖" if keep else "整張圖"
        self._export_transparent = bool(self.gui_settings.get("copy_transparent", False))
        try:
            with PN.Keep(self.fig, keep):
                how = self._export_figure(self.fig, png)
                self._export_transparent = False
                if self.gui_settings.get("copy_transparent", False):
                    how += "，透明背景"
                if vector:
                    ext = "pdf" if sys.platform == "darwin" else "svg"
                    vec = os.path.join(tmp, f"figure.{ext}")
                    self._export_figure(self.fig, vec)
                    extra[ext] = vec
            ok, msg = clipboard.copy_image(png, **extra)
        except Exception as e:
            traceback.print_exc()
            ok, msg, how = False, f"複製失敗：{e}", ""
        finally:
            self._export_transparent = False
        if keep:
            self._relayout_next()
        self.canvas.draw_idle()
        if ok:
            kind = "向量圖＋PNG" if vector else "PNG"
            self.status(f"{msg}：{what}（{kind}，{how}）→ 到 PowerPoint / Word 按 Ctrl+V 貼上", "ok")
        else:
            self.status(msg, "error")
        self.root.after(60000, lambda: TMP.remove(tmp))   # 貼上的程式讀完就刪（沒刪到的軟體關掉時刪）
        return ok

    # ------------------------------------------------------------------ 每張子圖右上角的 ⧉ 複製
    def _axcopy_btn(self):
        """子圖右上角的小工具：「⧉ 複製」＋「ⓘ」（這張圖的 run 資訊、量測時的儀器設定）。回傳外框。"""
        f = getattr(self, "_axcopy_b", None)
        if f is not None:
            return f
        acc = T.ACCENTS[self.category]
        f = tk.Frame(self.canvas.get_tk_widget(), bg=T.CARD, bd=0, highlightthickness=0)
        b = tk.Label(f, text="⧉ 複製", cursor="hand2", bg=T.CARD, fg=acc["text"],
                     font=T.font(8, "bold"), padx=T.px(5), pady=T.px(1), bd=0, highlightthickness=1, highlightbackground=T.mix_color(T.BORDER, T.TEXT, 0.22))
        b.pack(side="left")
        b.bind("<Button-1>", lambda e: self._axcopy_click(vector=False))
        b.bind("<Shift-Button-1>", lambda e: (self._axcopy_click(vector=True), "break")[1])
        Tooltip(b, "把這張圖複製到剪貼簿（PNG），到 PowerPoint / Word 按 Ctrl+V 貼上；Shift + 點：向量圖（放大不會糊）。"
                   "有好幾張子圖時只複製這一張；整張圖用上面的「⧉ 複製圖」或 Ctrl+C")
        i = tk.Label(f, text="ⓘ", cursor="hand2", bg=T.CARD, fg=acc["text"], font=T.font(8, "bold"),
                     padx=T.px(5), pady=T.px(1), bd=0, highlightthickness=1, highlightbackground=T.mix_color(T.BORDER, T.TEXT, 0.22))
        i.pack(side="left", padx=(T.px(3), 0))
        i.bind("<Button-1>", lambda e: self._axinfo_menu(i))
        Tooltip(i, "這張圖的資料：複製資訊（資料庫、run、GUID、實驗描述、量測時間、點數）、看量測時的儀器設定")
        for w in (f, b, i):
            w.bind("<Enter>", lambda e: self._axcopy_cancel_hide(), add="+")
            w.bind("<Leave>", lambda e: self._axcopy_hide_later(700), add="+")
        self._axcopy_b, self._axcopy_lab, self._axinfo_lab = f, b, i
        return f

    def _plotted_ids(self):
        out = []
        for it in getattr(self, "last_items", None) or []:
            rid = getattr(getattr(it, "info", None), "run_id", None)
            if rid is not None and int(rid) not in out:
                out.append(int(rid))
        return out

    def _axinfo_menu(self, w):
        ids = self._plotted_ids()
        n = len(ids)
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="⧉ 複製這張圖", command=lambda: self._axcopy_click(vector=False))
        m.add_command(label="📋 複製資訊（資料庫、run、GUID、實驗描述…）" + ("" if n <= 1 else f"：{n} 筆"),
                      command=lambda: self.copy_run_info(ids), state="normal" if ids else "disabled")
        m.add_separator()
        m.add_command(label=("ⓘ 比較這兩筆的儀器設定…" if n == 2 else "ⓘ 量測時的儀器設定…") +
                      (f"（第一筆 run {ids[0]}）" if n > 2 else ""),
                      command=lambda: self.show_snapshot(ids[:2] if n == 2 else ids[:1]),
                      state="normal" if ids else "disabled")
        m.add_command(label="🔬 照這筆的設定再量一次（只填回量測表單，不會開始）",       # v2.110.0
                      command=lambda: self.remeasure(ids[0]), state="normal" if n == 1 else "disabled")
        self._axcopy_cancel_hide()
        try:
            m.tk_popup(w.winfo_rootx(), w.winfo_rooty() + w.winfo_height())
        finally:
            try:
                m.grab_release()
            except tk.TclError:
                pass

    # ------------------------------------------------------------------ 複製資訊（像 plottr 的 Copy Meta）
    def run_info_text(self, ids):
        """選的 run 的資訊文字：資料庫、run、GUID、實驗描述、量測種類、時間、點數、掃描軸與範圍、檔案、開啟連結。"""
        from ..core import yeepurl
        blocks = []
        for rid in ids or []:
            try:
                info = self.db.info(int(rid))
            except Exception:
                continue
            dur = info.duration_s
            dur_t = (f"{dur / 60:.1f} 分" if dur >= 120 else f"{dur:g} 秒") if dur == dur else "—"
            ax = []
            for n_ in info.setpoints:
                u = info.units.get(n_, "")
                rng = (info.ranges or {}).get(n_)
                if rng:
                    ps, pu = M.si_scale(np.array(rng[:2], float), u)
                    ax.append(f"{n_}（{rng[0] / ps:.4g} → {rng[1] / ps:.4g} {pu}）")
                else:
                    ax.append(f"{n_} ({u})" if u else n_)
            meas = "、".join(f"{n_} ({info.units.get(n_, '')})" for n_ in info.measured) or "—"
            lines = [f"資料庫：{self.db.name}",
                     f"run {info.run_id}　GUID：{info.guid or '—'}",
                     f"實驗描述：{self.desc_shown(info) or '—'}"
                     + (f"（原本寫：{info.raw_name or info.exp_name}）" if info.raw_name or str(info.run_id) in self._desc_fixes() else "")]
            fax = self.run_field_axis(info)
            if fax:
                lines.append(f"磁場方向：{fax} 方向的磁鐵 = {M.field_symbol(fax, self.holder_for(info.run_id))}"
                             f"（樣品在{self.holder_for(info.run_id)}）")
                if self.run_dir_warning(info):
                    lines.append("⚠ " + self.run_dir_warning(info))
            if info.kind and info.kind != info.exp_name:
                lines.append(f"量測種類：{info.kind}")
            lines += [f"量測時間：{info.start or '—'}（{dur_t}）　點數：{info.n_points}",
                      f"掃描軸：{' × '.join(ax) or '—'}　→　量測值：{meas}"]
            if info.T_K is not None:
                lines.append(f"溫度：{fmt_T(info.T_K)}")
            lines.append(f"檔案：{self.db.path}")
            try:
                lines.append("開啟：" + yeepurl.build("lta", "open", db=self.db.path, run=info.run_id,
                                                    guid=info.guid or None))
            except Exception:
                _swallowed()
            blocks.append("\n".join(lines))
        return "\n\n".join(blocks)

    def copy_run_info(self, ids):
        """把選的 run 的資訊複製成文字（貼到筆記、報告）。"""
        text = self.run_info_text(ids)
        if not text:
            self.status("沒有選 run", "warn")
            return ""
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
        except tk.TclError:
            pass
        n = text.count("資料庫：")
        self.status(f"已複製 {n} 筆的資訊（資料庫、run、GUID、實驗描述、量測時間、點數…）→ 可以貼到筆記或報告", "ok")
        return text

    def copy_run_figure(self, ids):
        """run 清單右鍵「複製這筆的圖」：已經畫好的就直接複製，還沒畫的先畫（目前的分析功能）再複製。"""
        ids = [int(r) for r in ids or []]
        if not ids:
            return False
        if self.result is not None and sorted(self._plotted_ids()) == sorted(ids):
            return self.copy_figure()
        cur = sorted(int(i) for i in self.tree.selection())
        if cur != sorted(ids):
            self.tree.selection_set([str(r) for r in ids])
        self._copy_after_plot = True
        self.status("畫好就複製…", "info")
        self.plot()
        return None

    def show_snapshot(self, ids):
        """ⓘ 量測時的儀器設定（一筆：看；兩筆：比較）。"""
        ids = [int(r) for r in ids or []][:2]
        if not ids or self.db is None:
            self.status("先選一筆 run", "warn")
            return None
        from .snapshot_ui import SnapshotWindow
        return SnapshotWindow(self, ids)

    def _axcopy_panel_of(self, ax):
        """滑鼠所在的軸屬於第幾張子圖（色條、右軸算在它的主圖）；不屬於任何一張 → None。"""
        from . import panels as PN
        for k, g in enumerate(PN.groups(self.fig)):
            if ax is g["main"] or ax in g["axes"]:
                return k, g
        return None

    def _axcopy_motion(self, event):
        """滑鼠移到某張子圖上：右上角出現「⧉ 複製」。拖曳、框選放大時不出現。"""
        if getattr(event, "button", None) or str(getattr(self.toolbar, "mode", "")) or self._drag is not None:
            return
        ax = event.inaxes
        if ax is None:
            self._axcopy_hide_later(500)
            return
        if ax is getattr(self, "_axcopy_ax", None) and getattr(self, "_axcopy_shown", False):
            self._axcopy_cancel_hide()
            return
        hit = self._axcopy_panel_of(ax)
        if hit is None:
            return
        k, g = hit
        self._axcopy_ax, self._axcopy_k = ax, k
        self._axcopy_place(g["main"])

    def _axcopy_place(self, main):
        try:
            w = self.canvas.get_tk_widget()
            fw, fh = self.fig.bbox.width, self.fig.bbox.height
            ww = w.winfo_width() or 0
            sc = (ww / fw) if fw and ww > 1 else 1.0
            bb = main.get_window_extent()
            f = self._axcopy_btn()
            for lab in (self._axcopy_lab, self._axinfo_lab):
                lab.configure(fg=T.ACCENTS[self.category]["text"])
            x, y, anchor = self._axcopy_spot(main, bb, fh, sc, f.winfo_reqwidth() or T.px(90), f.winfo_reqheight() or T.px(18))
            f.place(x=max(0, x), y=max(0, y), anchor=anchor)
            f.lift()
            self._axcopy_shown = True
            self._axcopy_cancel_hide()
        except (tk.TclError, AttributeError, ValueError, TypeError):
            pass

    def _axcopy_spot(self, main, bb, fh, sc, bw, bh):
        """⧉ 複製 / ⓘ 放哪裡（v2.79.0）：不要蓋住圖例（使用者 2026-12-18：右上角的圖例第一項被按鈕擋住點不到）、
        也不要蓋住小標題。依序試：圖框上緣外的右邊 → 圖框裡右上 → 圖框裡左上 → 圖框上緣外的左邊。回傳 (x, y, anchor)，畫布座標。"""
        g = T.px(2)
        top, left, right = (fh - bb.y1) * sc, bb.x0 * sc, bb.x1 * sc

        def box(ext):                                    # matplotlib 的範圍 → 畫布座標 (x0, y0, x1, y1)
            return (ext.x0 * sc, (fh - ext.y1) * sc, ext.x1 * sc, (fh - ext.y0) * sc)
        avoid = []
        try:
            leg = main.get_legend()
            if leg is not None and leg.get_visible():
                avoid.append(box(leg.get_window_extent()))
        except Exception:
            _swallowed()
        for t in (main.title, getattr(main, "_left_title", None), getattr(main, "_right_title", None)):
            try:
                if t is not None and t.get_visible() and t.get_text():
                    avoid.append(box(t.get_window_extent()))
            except Exception:
                _swallowed()
        cands = [(right - g, top - g, "se", (right - g - bw, top - g - bh, right - g, top - g)),
                 (right - g, top + g, "ne", (right - g - bw, top + g, right - g, top + g + bh)),
                 (left + g, top + g, "nw", (left + g, top + g, left + g + bw, top + g + bh)),
                 (left + g, top - g, "sw", (left + g, top - g - bh, left + g + bw, top - g))]

        def clash(r):
            if r[1] < 0:                                 # 跑出畫布上緣
                return True
            return any(not (r[2] <= a[0] or r[0] >= a[2] or r[3] <= a[1] or r[1] >= a[3]) for a in avoid)
        for x, y, anc, r in cands:
            if not clash(r):
                return x, y, anc
        x, y, anc, _r = cands[1]
        return x, y, anc

    def _axcopy_cancel_hide(self):
        j = getattr(self, "_axcopy_job", None)
        if j is not None:
            try:
                self.root.after_cancel(j)
            except (tk.TclError, ValueError):
                pass
            self._axcopy_job = None

    def _axcopy_hide_later(self, ms=500):
        if not getattr(self, "_axcopy_shown", False):
            return
        self._axcopy_cancel_hide()
        try:
            self._axcopy_job = self.root.after(ms, self._axcopy_hide)
        except tk.TclError:
            pass

    def _axcopy_hide(self):
        self._axcopy_job = None
        self._axcopy_shown = False
        self._axcopy_ax = None
        b = getattr(self, "_axcopy_b", None)
        if b is not None:
            try:
                b.place_forget()
            except tk.TclError:
                pass

    def _axcopy_click(self, vector=False):
        k = getattr(self, "_axcopy_k", None)
        ax = getattr(self, "_axcopy_ax", None)
        self._axcopy_hide()
        if ax is None or ax not in self.fig.axes:            # 圖已經換了
            return self.copy_figure(vector=vector)
        return self.copy_figure(vector=vector, panel=k)

    # ------------------------------------------------------------------ 存圖大小
    def _export_figure(self, fig, path, ex=None, dpi=None):
        """依「存圖大小」存檔；回傳說明文字。畫面上的圖不受影響。dpi：指定解析度（存圖視窗的預覽用低解析度）。"""
        with self.as_saved(fig):
            how = self._export_figure_inner(fig, path, ex, dpi)
        return how + self.file_size_text(path)               # v2.107.0：順便說檔案多大

    @contextmanager
    def as_saved(self, fig):
        """這段期間圖是「存出來的樣子」：只在畫面上的（可以拖的分界、釘住的讀值、量測中的線）先藏起來、白底、全部的點；存圖和簡報籃共用（v2.202.0）。"""
        undo = self._full_data(fig)                  # 舊電腦模式抽點的線：存圖用全部的點
        live = [a_ for ax_ in fig.axes for a_ in list(ax_.lines) + list(ax_.texts)
                if (a_.get_gid() == "lta_live" or getattr(a_, "lta_split", False) or getattr(a_, "lta_split_label", False)
                    or getattr(a_, "lta_spike_mark", False))
                and a_.get_visible()]                # 量測中的線、疊圖可以拖的分界：只在畫面上
        if fig is self.fig:                          # v2.107.0：P 釘住的讀值（1、2、Δ）只在畫面上，不存進圖檔
            live += [a_ for _ax, _x, _y, arts in getattr(self.hover, "pins", []) for a_ in arts if a_.get_visible()]
        if not self.gui_settings.get("proc_tags_save", True):     # v2.115.0：角落的「原始」/ 處理標籤，存圖時可以不留
            live += [t_ for t_ in self._tag_artists(fig) if t_.get_visible()]
        tt = None if self.gui_settings.get("proc_tags_save", True) else getattr(fig, "_lta_title_tags", None)
        tt_old = None
        if tt:                                       # v2.153.0：處理接在標題後面的那一段，存圖不留 → 暫時拿掉
            tt_old = tt[0].get_text()
            tt[0].set_text(tt_old.replace(tt[1], "", 1))
        for a_ in live:                              # 量測中「最新」那條線只在畫面上，不存進圖檔
            a_.set_visible(False)
        self._exporting = True                       # v2.154.0：存圖時圖的大小是暫時改的，「圖有沒有跟上畫面」那個檢查先不要動它
        if fig is self.fig:
            self._relayout_next()                     # 存圖的大小不一樣：要重新排版
        from . import legendhide as LH, darkfig as DF
        try:
            with LH.clean_legends(fig), DF.light_export(fig):   # v2.79.0 藏起來的不放；v2.83.0 深色模式存成白底
                yield fig
        finally:
            undo()
            self._exporting = False
            for a_ in live:
                a_.set_visible(True)
            if tt_old is not None:
                tt[0].set_text(tt_old)
            if fig is self.fig:
                self._relayout_next()                 # 回到畫面大小也要重新排版
                self._freeze_after_draw = True

    @staticmethod
    def file_size_text(path):
        """「，1.2 MB」；讀不到回 ""。"""
        try:
            n = os.path.getsize(path)
        except (OSError, TypeError):
            return ""
        return f"，{n / 1048576:.1f} MB" if n >= 1048576 else f"，{max(n / 1024, 1):.0f} KB"

    def _savefig(self, fig, path, **kw):
        """fig.savefig；複製到剪貼簿而且設定了透明背景時加 transparent（v2.107.0）。"""
        if getattr(self, "_export_transparent", False) and str(path).lower().endswith(".png"):
            kw["transparent"] = True
        if str(path).lower().endswith(".png") and fig is self.fig and self.gui_settings.get("png_provenance", True):
            meta = self.png_meta()                           # v2.114.0：圖檔自己記得是怎麼做出來的
            if meta:
                kw["metadata"] = meta
        fig.savefig(path, **kw)

    PNG_KEY = "LowTempAnalysis"

    def png_meta(self):
        """寫進 PNG 的一小段文字：哪個資料庫（只有檔名）、哪些 run 和 GUID、哪個分析功能、參數、軟體版本。
        **不含使用者名字、資料夾路徑、文字結果**（圖會貼到簡報、傳給別人）。之後「開啟結果檔」選這張 PNG 就還原。"""
        import json
        from ..core import results as RS
        from .. import __version__
        try:
            a = self.current[self.category]
            items = list(getattr(self, "last_items", None) or [])
            if not items or self.db is None:
                return {}
            runs = [(it.run_id, getattr(getattr(it, "info", None), "guid", "") or "") for it in items]
            data = RS.build(a.name, self.category, runs, os.path.basename(self.db.path), self._params(),
                            user="", app_version=__version__, steps=self.steps_now())
            return {self.PNG_KEY: json.dumps(data, ensure_ascii=True, separators=(",", ":"), default=str)}
        except Exception:
            return {}

    @classmethod
    def read_png_meta(cls, path):
        """讀 PNG 裡記的那一段（沒有、讀不到 → None）。"""
        import json
        try:
            from PIL import Image
            with Image.open(path) as im:
                txt = (getattr(im, "text", None) or {}).get(cls.PNG_KEY)
            data = json.loads(txt) if txt else None
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def _export_figure_inner(self, fig, path, ex=None, dpi=None):
        from ..core import mathsafe as MS
        MS.fix_glyphs(fig)                           # 存圖（可能是另外開的圖）也一樣：舊 matplotlib 畫不出來的字先換掉
        MS.sanitize(fig)
        if str(path).lower().endswith((".html", ".htm")):    # v2.77.0：可以互動的 HTML（對方不用裝軟體）
            return self.save_html(path, fig)
        ex = ex or ST.export_cfg(self.gui_settings)
        dpi = int(dpi or self.settings.get("dpi", 300))
        if ex["mode"] == "screen":
            self._savefig(fig, path, dpi=dpi, bbox_inches="tight")
            return f"同畫面大小，{dpi} dpi"
        if ex["mode"] == "box":                      # 每張一樣大：視窗多寬都不影響（v2.224.0）；字、線和畫面上一樣
            w_in, h_in = ST.box_inches(self.gui_settings, fig, whole=self._fixed_size())
            ex = dict(ex, w_cm=w_in * 2.54, h_cm=h_in * 2.54, font=ST.EXPORT_FONTS[0])
        import matplotlib.text as mtext
        old_size = fig.get_size_inches().copy()
        pt = ST.export_font_pt(ex)
        texts, ticks, lines, tick_lw = [], [], [], []
        if pt:
            scale = pt / float(self.plot_style.get("xlabel", 12) or 12)
            for t in fig.findobj(mtext.Text):
                texts.append((t, t.get_fontsize()))
            for ax in fig.axes:
                for axis in (ax.xaxis, ax.yaxis):
                    tl = axis.get_ticklabels()
                    if tl:
                        ticks.append((axis, tl[0].get_fontsize()))
            for t, size in texts:
                t.set_fontsize(size * scale)
            for axis, size in ticks:
                axis.set_tick_params(labelsize=size * scale)
            lw = max(scale, 0.5)                    # 線條、刻度跟著字變細，比例才像畫面上看到的
            import matplotlib.lines as mlines
            for ln in fig.findobj(mlines.Line2D):
                lines.append((ln, ln.get_linewidth(), ln.get_markersize()))
                ln.set_linewidth(ln.get_linewidth() * lw)
                ln.set_markersize(ln.get_markersize() * lw)
            for ax in fig.axes:
                for sp in ax.spines.values():
                    lines.append((sp, sp.get_linewidth(), None))
                    sp.set_linewidth(sp.get_linewidth() * lw)
                for axis in (ax.xaxis, ax.yaxis):
                    mt = axis.get_major_ticks()
                    if mt:
                        tl = mt[0].tick1line
                        tick_lw.append((axis, tl.get_markersize(), tl.get_markeredgewidth()))
                        axis.set_tick_params(length=tl.get_markersize() * lw, width=tl.get_markeredgewidth() * lw)
        try:
            fig.set_size_inches(ex["w_cm"] / 2.54, ex["h_cm"] / 2.54, forward=False)
            self._savefig(fig, path, dpi=dpi)      # 不用 tight：輸出就是指定的大小
        finally:
            for t, size in texts:
                t.set_fontsize(size)
            for axis, size in ticks:
                axis.set_tick_params(labelsize=size)
            for art, w, ms in lines:
                art.set_linewidth(w)
                if ms is not None:
                    art.set_markersize(ms)
            for axis, length, width in tick_lw:
                axis.set_tick_params(length=length, width=width)
            fig.set_size_inches(old_size, forward=False)
        font = f"字 {pt:g} pt，" if pt else ""
        return f"{ex['w_cm']:.3g} × {ex['h_cm']:.3g} cm，{font}{dpi} dpi"

    def _refresh_export_choice(self):
        ex = ST.export_cfg(self.gui_settings)
        cur = ST.export_label(ex)
        values = [ST.export_label(dict(ex, mode="box"))] + [label for label, _ in ST.EXPORT_PRESETS]
        if cur not in values:
            values.append(cur)
        values.append("自訂大小…")
        try:
            self.export_cb.configure(values=values)
            self.export_var.set(cur)
        except (tk.TclError, AttributeError):
            pass

    def _set_export(self, **kw):
        ex = ST.export_cfg(self.gui_settings)
        ex.update(kw)
        ex.pop("box", None)                          # 寬、高跟「圖的大小」那一列走，不另外記
        ex["picked"] = True
        self.gui_settings["export"] = ex
        ST.save_settings(self.gui_settings)
        self._refresh_export_choice()

    def _on_export_choice(self, event=None):
        choice = self.export_var.get()
        if choice == "自訂大小…":
            self._refresh_export_choice()
            self.edit_export()
            return
        if choice.startswith("固定 "):
            self._set_export(mode="box")
        for label, size in ST.EXPORT_PRESETS:
            if label == choice:
                if size is None:
                    self._set_export(mode="screen")
                else:
                    self._set_export(mode="fixed", w_cm=size[0], h_cm=size[1])
                break
        ex = ST.export_cfg(self.gui_settings)
        self.status(f"之後存圖使用：{ST.export_label(ex)}" + ("" if ex["mode"] != "fixed" else f"（字 {ex['font']}）"), "ok")

    def edit_export(self):
        """⚙ 存圖設定：存檔的寬、高（cm）與字體大小；可以「確定並存圖」。"""
        ex = ST.export_cfg(self.gui_settings)
        win = tk.Toplevel(self.root)
        win.title("存圖設定")
        win.configure(bg=T.CARD)
        _sf = scroll_dialog(win, bg=T.CARD)        # 內容可以用滾輪捲動（小螢幕也看得到全部）
        dlg = _sf.body
        win.transient(self.root)
        tk.Label(dlg, text="存檔的大小可以和畫面上看到的不同，例如畫面上看大圖、存成論文用的 8.5 × 6 cm。\n"
                 "畫面上的圖不會改變；這個設定會記住，之後按「⬇ 存圖」或 Ctrl+S 都用這個大小。",
                 bg=T.CARD, fg=T.MUTED, font=T.font(9), justify="left").pack(anchor="w", padx=12, pady=(10, 6))
        body = tk.Frame(dlg, bg=T.CARD)
        body.pack(fill="x", padx=12)
        mode = tk.StringVar(value=ex["mode"])
        two = tk.Frame(body, bg=T.CARD)
        two.grid(row=0, column=0, columnspan=5, sticky="w")
        ttk.Radiobutton(two, text=f"每張一樣大：{ex['box'][0]} × {ex['box'][1]}，不管視窗多寬（在「多張圖・大小」的寬、高改）", value="box", variable=mode).pack(anchor="w")
        ttk.Radiobutton(two, text="跟畫面上的圖一樣（自動裁掉空白；視窗多扁就存多扁）", value="screen", variable=mode).pack(anchor="w", pady=(4, 0))
        ttk.Radiobutton(body, text="指定大小", value="fixed", variable=mode).grid(row=1, column=0, columnspan=4,
                                                                             sticky="w", pady=(4, 0))
        w_var, h_var = tk.StringVar(value=f"{ex['w_cm']:g}"), tk.StringVar(value=f"{ex['h_cm']:g}")
        wh = tk.Frame(body, bg=T.CARD)
        wh.grid(row=2, column=0, columnspan=5, sticky="w", padx=(18, 0))
        for lab, var in (("寬", w_var), ("×　高", h_var)):
            tk.Label(wh, text=lab, bg=T.CARD, fg=T.TEXT).pack(side="left", padx=(0, 4))
            sp = ttk.Spinbox(wh, from_=2, to=100, increment=0.5, width=7, textvariable=var)
            sp.pack(side="left", padx=(0, 8))
            sp.bind("<FocusIn>", lambda e: mode.set("fixed"))
        tk.Label(wh, text="cm", bg=T.CARD, fg=T.MUTED).pack(side="left")
        pre = tk.Frame(body, bg=T.CARD)
        pre.grid(row=3, column=0, columnspan=5, sticky="w", padx=(18, 0), pady=4)
        for label, size in ST.EXPORT_PRESETS[1:]:
            ttk.Button(pre, text=label.split("（")[0], style="Small.TButton",
                       command=lambda s=size: (w_var.set(f"{s[0]:g}"), h_var.set(f"{s[1]:g}"), mode.set("fixed"))
                       ).pack(side="left", padx=(0, 4))
        tk.Label(body, text="字體大小", bg=T.CARD, fg=T.TEXT).grid(row=4, column=0, columnspan=2, sticky="w", padx=(18, 0), pady=(6, 0))
        font_var = tk.StringVar(value=ex["font"])
        ttk.Combobox(body, textvariable=font_var, values=ST.EXPORT_FONTS, state="readonly", width=8).grid(
            row=4, column=2, columnspan=2, sticky="w", pady=(6, 0))
        tk.Label(body, text="（軸標籤的大小，其他文字等比例縮放；論文單欄常用 7–9 pt）", bg=T.CARD, fg=T.NOTE,
                 font=T.font(9)).grid(row=5, column=0, columnspan=5, sticky="w", padx=(18, 0))
        tk.Label(body, text=f"解析度：{int(self.settings.get('dpi', 300))} dpi（在 ⚙ 設定 → 資料與輸出 修改）",
                 bg=T.CARD, fg=T.MUTED, font=T.font(9)).grid(row=6, column=0, columnspan=5, sticky="w", pady=(8, 0))
        rem_var = tk.BooleanVar(value=bool(self.gui_settings.get("save_ranges", True)))
        ttk.Checkbutton(body, text="存圖時記住座標範圍", variable=rem_var).grid(row=7, column=0, columnspan=5, sticky="w",
                                                                         pady=(8, 0))
        tk.Label(body, text="（同一張圖 = 同一個功能、同樣的 run：用放大鏡框好一段存圖，下次再存自動用那一段；"
                            "畫面上自己縮放過就用現在看到的）",
                 bg=T.CARD, fg=T.NOTE, font=T.font(9), wraplength=T.px(460), justify="left").grid(
            row=8, column=0, columnspan=5, sticky="w", padx=(18, 0))
        tk.Label(body, text="存圖 / CSV 時的結果檔", bg=T.CARD, fg=T.TEXT).grid(row=9, column=0, columnspan=2,
                                                                         sticky="w", pady=(8, 0))
        rf_var = tk.StringVar(value=self.RESULT_MODES[("ask", "auto", "off").index(self._result_mode())])
        rf_box = ttk.Combobox(body, textvariable=rf_var, values=self.RESULT_MODES, state="readonly", width=18)
        rf_box.grid(row=9, column=2, columnspan=3, sticky="w", pady=(8, 0))
        Tooltip(rf_box, "結果檔（.mtres.json）記下資料庫、run、GUID、分析參數和結果，Magic Tool 等軟體可以讀")
        tk.Label(body, text="（每次詢問：存好圖 / CSV 後問要不要存、存在哪；自動：直接存在圖旁邊）",
                 bg=T.CARD, fg=T.NOTE, font=T.font(9), wraplength=T.px(460), justify="left").grid(
            row=10, column=0, columnspan=5, sticky="w", padx=(18, 0))
        r0 = self.save_rule()
        rule_on = tk.BooleanVar(value=bool(r0))
        rule_fmt = tk.StringVar(value=(r0 or {}).get("fmt", ".png"))
        rule_pdf = tk.BooleanVar(value=bool((r0 or {}).get("pdf")))
        rule_csv = tk.BooleanVar(value=bool((r0 or {}).get("csv")))
        rf2 = tk.Frame(body, bg=T.CARD)
        rf2.grid(row=11, column=0, columnspan=5, sticky="w", pady=(8, 0))
        cb = ttk.Checkbutton(rf2, text="固定存圖規則：不問位置，直接存到 01 Figure\\gui\\今天", variable=rule_on)
        cb.pack(side="left")
        Tooltip(cb, "⬇ 存圖 / Ctrl+S 直接存（檔名照預設、同名加編號），結果檔自動存在旁邊；關掉 = 每次問位置")
        ttk.Combobox(rf2, textvariable=rule_fmt, values=(".png", ".pdf", ".svg", ".jpg"), state="readonly",
                     width=5).pack(side="left", padx=(6, 0))
        ttk.Checkbutton(rf2, text="也存 PDF", variable=rule_pdf).pack(side="left", padx=(6, 0))
        ttk.Checkbutton(rf2, text="也存 CSV", variable=rule_csv).pack(side="left", padx=(6, 0))

        def apply(save=False):
            try:
                w, h = float(w_var.get()), float(h_var.get())
                if not (2 <= w <= 100 and 2 <= h <= 100):
                    raise ValueError
            except ValueError:
                messagebox.showerror("存圖設定", "寬和高請輸入 2–100 之間的數字（cm）", parent=win)
                return
            self._set_export(mode=mode.get(), w_cm=w, h_cm=h, font=font_var.get())
            self.gui_settings["save_ranges"] = bool(rem_var.get())
            rf = rf_var.get()
            if rf in self.RESULT_MODES:
                self.gui_settings["result_file"] = ("ask", "auto", "off")[self.RESULT_MODES.index(rf)]
            if rule_on.get():
                self.gui_settings["save_rule"] = {"fmt": rule_fmt.get(), "pdf": bool(rule_pdf.get()),
                                                  "csv": bool(rule_csv.get())}
            else:
                self.gui_settings.pop("save_rule", None)
            try:
                ST.save_settings(self.gui_settings)
            except Exception:
                _swallowed()
            win.destroy()
            if save:
                self.save_figure()
            else:
                ex2 = ST.export_cfg(self.gui_settings)
                self.status(f"之後存圖使用：{ST.export_label(ex2)}", "ok")
        bf = _sf.bar(padx=12, pady=10)
        ttk.Button(bf, text="確定並存圖…", style="Accent.TButton", command=lambda: apply(True)).pack(side="right")
        ttk.Button(bf, text="確定", style="Ghost.TButton", command=apply).pack(side="right", padx=6)
        ttk.Button(bf, text="取消", style="Ghost.TButton", command=win.destroy).pack(side="left")
        win._apply = apply
        _sf.fit()
        return win

    def export_csv(self):
        if self.result is None:
            messagebox.showinfo("匯出 CSV", "還沒有圖：先選資料")
            return
        if not self.result.export:                           # v2.140.0：分析沒有自己的表 → 圖上每一條線的數據
            from . import workbar
            return workbar.save_data(self)
        exports = self.result.export
        if len(exports) == 1:
            name, (header, rows) = next(iter(exports.items()))
            path = filedialog.asksaveasfilename(
                title="匯出 CSV", initialdir=self._fig_dir(),
                initialfile=f"{self._default_name()}_{name}.csv", defaultextension=".csv",
                filetypes=[("CSV", "*.csv")])
            targets = [(path, header, rows)] if path else []
        else:
            folder = filedialog.askdirectory(title="選擇存放資料夾", initialdir=self._fig_dir())
            targets = [(os.path.join(folder, f"{self._default_name()}_{n}.csv"), h, r)
                       for n, (h, r) in exports.items()] if folder else []
            from ..core import fitreport as FR
            ft = FR.table(getattr(self.result, "fits", None))
            if folder and ft:                              # v2.125.0：擬合參數（值、± 誤差、單位、R²）多一個檔
                targets.append((os.path.join(folder, f"{self._default_name()}_{FR.FILE}.csv"), *ft))
        for path, header, rows in targets:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(header)
                w.writerows(rows)
        if targets:
            self.status("已匯出：" + "、".join(os.path.basename(t[0]) for t in targets), "ok")
            self.offer_result_file({"csv" if len(targets) == 1 else f"csv_{k + 1}": t[0]
                                    for k, t in enumerate(targets)})

    # ---------------------------------------------------------------- 結果檔（*.mtres.json，schema 2）
    RESULT_MODES = ("每次詢問", "自動存到同一個資料夾", "不存")

    def _result_mode(self):
        m = self.gui_settings.get("result_file", "ask")
        return m if m in ("ask", "auto", "off") else "ask"

    def _result_data(self, files):
        """目前這張圖的結果檔內容：資料庫、run、GUID、完整參數、結果卡片、存的檔案。"""
        from ..core import results as RS, identity as ID
        from .. import __version__
        a = self.current[self.category]
        items = list(getattr(self, "last_items", None) or [])
        runs = []
        for it in items:
            info = getattr(it, "info", None)
            runs.append((it.run_id, getattr(info, "guid", "") or ""))
        db_path = self.db.path if self.db else ""
        try:
            params = self._params()
        except Exception:
            params = {}
        res = self.result
        cards = list(getattr(res, "cards", None) or [])
        names = {str(k) for k, _v in cards}
        cards += [c for c in (getattr(res, "file_cards", None) or []) if str(c[0]) not in names]   # 例如每個方向的 B₀、B_c
        try:
            preset = self.preset_info(a)
        except Exception:
            preset = None
        sp, fixes = {}, {}
        try:
            from ..core import spikes as SPK
            ex = SPK.export_json({it.run_id: getattr(it, "info", None) for it in items},
                                 {it.run_id: it.ds for it in items})["runs"]
            sp = {v["run_id"]: v["points"] for v in ex.values() if v["run_id"] in {it.run_id for it in items}}
            from ..core import repair as RP
            fx = RP.to_store()
            fixes = {"raw": {str(it.run_id): fx["raw"][str(it.run_id)] for it in items if str(it.run_id) in fx.get("raw", {})},
                     "figure_only": (fx.get("view") or {}).get(a.name) or {}}
            fixes = {} if getattr(self, "raw_mode", False) else {k_: v_ for k_, v_ in fixes.items() if v_}
            if getattr(self, "raw_mode", False):         # v2.115.0：原始資料模式的圖沒有拿掉這些點 → 結果檔也不記
                sp = {}
        except Exception:
            sp = {}
        out = RS.build(a.name, self.category, runs, db_path, params,
                       cards=cards, text=getattr(res, "text", "") or "",
                       files=files, user=ID.name(), app_version=__version__, preset=preset, spikes=sp, repairs=fixes, steps=self.steps_now())
        if getattr(self, "_paper_saved", None):                  # v2.194.0：「論文圖」存的 → 大小、字型、每條線的設定一起記，之後可以重新匯出一樣的圖
            from . import paper_ui as PU
            spec = PU.spec_for(self, files)
            if spec:
                out["paper"] = spec
        return out

    def open_paper(self, spec=None):
        """「輸出 → 論文圖…」（v2.194.0）。"""
        from . import paper_ui as PU
        return PU.open_window(self, spec)

    def _result_name(self):
        from ..core import results as RS
        items = list(getattr(self, "last_items", None) or [])
        exp = getattr(getattr(items[0], "info", None), "exp_name", "") if items else ""
        return RS.default_name([(it.run_id, "") for it in items], self.current[self.category].name, exp)

    def write_result_file(self, folder, files):
        """把結果檔寫到 folder，回傳路徑（失敗丟出例外）。"""
        from ..core import results as RS
        path = RS.write(folder, self._result_data(files), self._result_name())
        self.gui_settings["result_dir"] = folder
        try:
            ST.save_settings(self.gui_settings)
        except Exception:
            _swallowed()
        return path

    def offer_result_file(self, files, mode=None):
        """存圖 / CSV 之後：問要不要順便存結果檔、存在哪（存圖設定可以改成自動存或不存）。回傳小視窗（測試用）。"""
        if self.result is None or not getattr(self, "last_items", None) or not files:
            return None
        mode = mode or self._result_mode()
        same = os.path.dirname(next(iter(files.values())))
        if mode == "off":
            return None
        if mode == "auto":
            try:
                p = self.write_result_file(same, files)
                self.status(f"已存圖並存結果檔：{os.path.basename(p)}", "ok")
            except Exception as e:
                self.status(f"結果檔沒有存成功：{e}", "error")
            return None
        return self._result_dialog(files, same)

    def _result_dialog(self, files, same):
        from ..core import identity as ID
        win = tk.Toplevel(self.root)
        win.title("也存一份結果檔？")
        win.configure(bg=T.CARD)
        try:
            win.transient(self.root)
        except Exception:
            _swallowed()
        _sf = scroll_dialog(win, bg=T.CARD)
        dlg = _sf.body
        tk.Label(dlg, text="結果檔（.mtres.json）記下這個結果是怎麼來的：資料庫、run、GUID、完整的分析參數和結果，"
                           "之後 Magic Tool 等軟體可以讀進樣品紀錄。",
                 bg=T.CARD, fg=T.MUTED, font=T.font(9), justify="left", wraplength=T.px(440)).pack(
            anchor="w", padx=12, pady=(10, 6))
        tk.Label(dlg, text=f"檔名：{self._result_name()}", bg=T.CARD, fg=T.TEXT, font=T.font(9),
                 justify="left", wraplength=T.px(440)).pack(anchor="w", padx=12)
        uf = tk.Frame(dlg, bg=T.CARD)
        uf.pack(fill="x", padx=12, pady=(6, 0))
        tk.Label(uf, text="使用者", bg=T.CARD, fg=T.TEXT, font=T.font(9)).pack(side="left")
        user_var = tk.StringVar(value=ID.name())
        ue = ttk.Entry(uf, textvariable=user_var, width=22)
        ue.pack(side="left", padx=6)
        Tooltip(ue, "所有 Yeep 軟體共用的顯示名稱（存在 %LOCALAPPDATA%\\Yeep\\identity.json）；"
                    "結果檔的 user 欄位用這個")
        tk.Label(uf, text="" if ID.exists() else "（第一次使用：輸入你的名字，之後所有軟體共用）",
                 bg=T.CARD, fg=T.NOTE, font=T.font(8)).pack(side="left")
        last = self.gui_settings.get("result_dir")
        other0 = last if last and os.path.isdir(last) else same
        state = {"done": False}

        def save_user():
            n = (user_var.get() or "").strip() if isinstance(user_var.get(), str) else ""
            if n and n != ID.name():
                try:
                    ID.save_name(n)
                except Exception as e:
                    self.status(f"使用者名稱沒有存成功：{e}", "error")

        def choose(how, folder=None):
            if state["done"]:
                return None
            if how == "skip":
                state["done"] = True
                win.destroy()
                self.status("這次沒有存結果檔（存圖設定可以改成每次自動存或不再詢問）", "info")
                return None
            if how == "other" and folder is None:
                folder = filedialog.askdirectory(parent=win, title="結果檔存在哪個資料夾", initialdir=other0)
                if not folder:
                    return None
            folder = folder or same
            save_user()
            try:
                p = self.write_result_file(folder, files)
            except Exception as e:
                messagebox.showerror("結果檔", f"結果檔沒有存成功：{e}", parent=win)
                return None
            state["done"] = True
            if fig_path and rule_var.get():
                self.set_save_rule(os.path.splitext(fig_path)[1].lower() or ".png")
            win.destroy()
            self.status(f"已存結果檔：{p}" + ("（以後存圖照這次的規則，不再問）" if fig_path and rule_var.get() else ""), "ok")
            return p
        bf = tk.Frame(dlg, bg=T.CARD)
        bf.pack(fill="x", padx=12, pady=(10, 4))
        b1 = ttk.Button(bf, text="存到同一個資料夾", style="Accent.TButton", command=lambda: choose("same"))
        b1.pack(side="left")
        Tooltip(b1, f"存在剛剛存的圖 / CSV 旁邊：{same}")
        b2 = ttk.Button(bf, text="選其他資料夾…", style="Ghost.TButton", command=lambda: choose("other"))
        b2.pack(side="left", padx=6)
        Tooltip(b2, "例如存到樣品資料夾；會記住這次選的資料夾")
        b3 = ttk.Button(bf, text="這次不存", style="Ghost.TButton", command=lambda: choose("skip"))
        b3.pack(side="right")
        Tooltip(b3, "不存結果檔（圖 / CSV 已經存好了）")
        fig_path = files.get("figure") or ""
        rule_var = tk.BooleanVar(value=False)
        if fig_path:
            cb = ttk.Checkbutton(dlg, text=f"以後都這樣（存 {os.path.splitext(fig_path)[1] or '.png'} 到今天的資料夾、結果檔一起存，不再問）",
                                 variable=rule_var)
            cb.pack(anchor="w", padx=12, pady=(4, 0))
            Tooltip(cb, "之後按 ⬇ 存圖 / Ctrl+S 直接存到 01 Figure\\gui\\<日期>（檔名照預設、同名加編號），結果檔自動存在旁邊；"
                        "⚙ 存圖設定可以改回每次問，或另外存 PDF、CSV")
        win._rule_var = rule_var
        tk.Label(dlg, text="不想每次都問：⚙ 存圖設定 →「存圖 / CSV 時的結果檔」改成自動存或不存",
                 bg=T.CARD, fg=T.NOTE, font=T.font(8), justify="left", wraplength=T.px(440)).pack(
            anchor="w", padx=12, pady=(2, 10))
        win.protocol("WM_DELETE_WINDOW", lambda: choose("skip"))
        win._choose = choose
        _sf.fit()
        self._result_dlg = win
        return win

    def pop_out(self):
        """目前的圖在新視窗再畫一次，方便並排比較。"""
        from .app import SmoothCanvas, FitToolbar, install_ctrl_zoom
        if self.result is None or not self.last_items:
            return
        a = self.current[self.category]
        win = tk.Toplevel(self.root)
        ids = ", ".join(str(it.run_id) for it in self.last_items)
        win.title(f"{a.name} — run {ids}")
        win.geometry(f"{T.px(1000)}x{T.px(700)}")
        win.configure(bg=T.CARD)
        fig = Figure(figsize=(4, 3), layout="constrained")
        canvas = SmoothCanvas(fig, master=win)
        canvas.get_tk_widget().configure(width=320, height=240)
        state = {}
        tb = FitToolbar(canvas, win, lambda: self._fit_view(fig, canvas, tb, state.get("lim", {})),
                        pack_toolbar=False)
        tb.update()
        tb.pack(side="top", fill="x")
        canvas.get_tk_widget().pack(fill="both", expand=True)
        install_ctrl_zoom(canvas, lambda: tb)
        win._lta_hover = Hover(canvas)
        try:
            res = self._render(fig, a, self.last_items, self._plot_params())
            self._restore_cuts(res, a, self.last_items)
            from . import kinkmark, postproc
            postproc.apply(self, a, self.last_items, res, fig=fig)
            kinkmark.apply(self, a, self.last_items, fig=fig, drags=False)      # v2.155.0：另外開的視窗也標（這裡不能拖）
            ST.apply_style(fig, self.plot_style)
            self._apply_clims(fig)
            self._apply_fallback_log(a, fig)
            self._apply_ranges(a, fig)
            self._apply_end_labels(a, self.last_items, fig)
            if res.on_click:
                h = self._wrap_click(res.on_click, tb, win._lta_hover)
                for ev in self._click_events(res.on_click):
                    canvas.mpl_connect(ev, h)
            canvas.draw()
            state["lim"] = self._remember_view(fig)
        except Exception as e:
            fig.text(0.5, 0.5, f"錯誤：{e}", ha="center", color="crimson")
            canvas.draw()

    def _close(self):
        try:                                          # v2.108.0：關閉前要存畫面 / 設定：先說一聲（慢的磁碟上不會像當掉）
            if self._save_job is not None and self.db:
                self.status("正在存這個資料庫的設定，馬上關閉…", "info")
                self.root.update_idletasks()
        except Exception:
            _swallowed()
        try:
            self.perf.stop_watchdog()
            self.perf.flush()
        except Exception:
            _swallowed()
        try:
            self.usage.save()
        except Exception:
            _swallowed()
        if self._ai is not None:
            self._ai.stop()
            self._ai = None
        try:                                          # v2.89.0：🔬 量測：模擬引擎一起關；真實儀器的引擎留著（量測照常做完）
            con = self._measure_alive()
            if con is not None:
                con.close(shutdown_sim=True)
        except Exception:
            _swallowed()
        self._save_sash()
        if self._save_job is not None and self.db:      # 關閉前把還沒寫入的畫面 / 設定存好
            try:
                self.root.after_cancel(self._save_job)
            except Exception:
                _swallowed()
            self._save_per_run(wait=True)
        self._per_run_flush()                         # 背景還在寫的（v2.165.0）寫完再關
        self._gc_back()
        self._release_db()
        self._gen += 1
        # v2.126.0：先標成結束、停掉輪詢，再拆畫面。拆整個介面在使用者的電腦上要 1～2 秒，中間還會處理事件，
        # 以前這時候背景結果照樣進來 → 碰到已經拆掉的元件（12-23 error.log 兩次「invalid command name ".!frame3.!label"」）。
        self._dead = True
        for name in ("_poll_job", "_plot_job", "_restyle_job"):
            job = getattr(self, name, None)
            if job is not None:
                try:
                    self.root.after_cancel(job)
                except Exception:
                    _swallowed()
        try:
            self.root.withdraw()                      # 設定都存好了：先藏起來，不用看著畫面一塊一塊消失
        except Exception:
            _swallowed()
        self.root.quit()
        self.root.destroy()
