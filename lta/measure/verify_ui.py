"""✅ 真實儀器驗證清單的視窗（v2.92.0；資料規則在 verify.py）。

- 每一項一列：打勾、標題、怎麼做、自動檢查的結果、備註（例如 notebook 讀到的數值）。點整列的標題也能打勾。
- 「🔄 重新檢查」：自動項目在背景看一次（notebook kernel 要讀程序清單，幾秒），過了就自動打勾；結果回主執行緒才更新畫面。
- 狀態一改就存（verify_checklist.json），關掉再開還在。
- v2.94.0：全部打勾的那一刻自動存一份驗證紀錄（verify_records/，.json＋.txt；有選樣品資料夾的話也放一份 .txt 在那裡）；
  「📄 存一份紀錄」隨時手動存，「📂 以前的紀錄」打開那個資料夾。
"""
from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import ttk

from ..core.quiet import swallowed as _swallowed
from . import look as LK
from . import verify as V


class VerifyWindow:
    def __init__(self, master, console=None, ctx_fn=None):
        self.con = console
        self._ctx_fn = ctx_fn or self._console_ctx
        self.state = V.load()
        self.q = queue.Queue()
        w = self.win = tk.Toplevel(master)
        w.title("✅ 真實儀器驗證清單（先接 1 kΩ 假負載）")
        w.minsize(560, 420)
        w.geometry("780x620")
        w.columnconfigure(0, weight=1)
        w.rowconfigure(1, weight=1)
        self.head = ttk.Label(w, text="", padding=(10, 8), justify="left")
        self.head.grid(row=0, column=0, sticky="ew")
        from ..gui.widgets import ScrollFrame
        sf = ScrollFrame(w)
        sf.grid(row=1, column=0, sticky="nsew", padx=8)
        f = sf.body
        f.columnconfigure(1, weight=1)
        self.vars, self.autos, self.notes = {}, {}, {}
        self._wraps = []
        for i, (key, title, how) in enumerate(V.ITEMS):
            it = self.state["items"].get(key) or {}
            v = tk.BooleanVar(value=bool(it.get("done")))
            self.vars[key] = v
            r = 4 * i
            ttk.Checkbutton(f, variable=v, command=lambda k=key: self.toggle(k)).grid(row=r, column=0, sticky="nw", pady=(8, 0))
            t = ttk.Label(f, text=f"{i + 1}. {title}", font=("TkDefaultFont", 10, "bold"), cursor="hand2", justify="left")
            t.grid(row=r, column=1, sticky="w", pady=(8, 0))
            t.bind("<Button-1>", lambda e, k=key: (self.vars[k].set(not self.vars[k].get()), self.toggle(k)))
            h = ttk.Label(f, text=how, foreground=LK.c("muted"), justify="left")
            h.grid(row=r + 1, column=1, sticky="w")
            a = ttk.Label(f, text="", foreground=LK.c("info"), justify="left")       # 自動檢查的結果（自己一行，長的會換行）
            a.grid(row=r + 2, column=1, sticky="w")
            self.autos[key] = a
            nf = ttk.Frame(f)
            nf.grid(row=r + 3, column=1, sticky="ew")
            nf.columnconfigure(1, weight=1)
            ttk.Label(nf, text="備註", foreground=LK.c("muted")).grid(row=0, column=0, sticky="w")
            e = ttk.Entry(nf)
            e.insert(0, it.get("note", ""))
            e.grid(row=0, column=1, sticky="ew", padx=(6, 0))
            e.bind("<FocusOut>", lambda ev, k=key: self.save_note(k), add="+")
            e.bind("<Return>", lambda ev, k=key: self.save_note(k), add="+")
            self.notes[key] = e
            self._wraps += [t, h, a]

        def rewrap(ev):                                    # 說明跟著視窗寬度換行（差不到 8 px 不重排）
            wl = max(ev.width - 60, 200)
            if abs(wl - getattr(self, "_wl", 0)) >= 8:
                self._wl = wl
                for lab_ in self._wraps:
                    lab_.configure(wraplength=wl)
        f.bind("<Configure>", rewrap, add="+")
        bar = ttk.Frame(w, padding=(8, 6))
        bar.grid(row=2, column=0, sticky="ew")
        self.btn_check = ttk.Button(bar, style="Ghost.TButton", text="🔄 重新檢查自動項目", command=self.check)
        self.btn_check.pack(side="left")
        ttk.Button(bar, style="Ghost.TButton", text="清除全部", command=self.reset).pack(side="left", padx=(6, 0))
        self.btn_rec = ttk.Button(bar, style="Ghost.TButton", text="📄 存一份紀錄", command=self.save_record)
        self.btn_rec.pack(side="left", padx=(6, 0))
        ttk.Button(bar, style="Ghost.TButton", text="📂 以前的紀錄", command=self.open_records).pack(side="left", padx=(6, 0))
        try:
            from ..gui.widgets import Tooltip
            Tooltip(self.btn_rec, "把現在每一項的狀態、備註、自動檢查的結果存成一份紀錄（日期、誰）；全部打勾時會自動存")
        except Exception:
            _swallowed()
        ttk.Button(bar, style="Ghost.TButton", text="關閉", command=self.close).pack(side="right")
        w.protocol("WM_DELETE_WINDOW", self.close)
        self._job = w.after(150, self._drain)
        self._refresh_head()
        self.check()

    # ---------------- 狀態 ----------------
    def _refresh_head(self):
        done, n = V.progress(self.state)
        self.head.configure(text=f"第一次用真實儀器：先接 1 kΩ 假負載，一項一項確認（{done} / {n} 完成）。"
                                 + ("　✓ 全部好了，可以接樣品。" if done == n else ""))

    def toggle(self, key):
        V.mark(self.state, key, self.vars[key].get(), self.notes[key].get(), by=self._who())
        V.save(self.state)
        self._refresh_head()
        self._maybe_record()

    # ---------------- 驗證紀錄（v2.94.0）----------------
    def _sample_folder(self):
        try:
            return self.con.sweep.ent["folder"].get().strip() or None
        except Exception:
            return None

    def save_record(self, auto=False):
        for k in V.KEYS:
            self.state["items"].setdefault(k, {})["note"] = self.notes[k].get()
        autos = {k: lab.cget("text") for k, lab in self.autos.items()}
        rec = V.make_record(self.state, who=self._who(), mode=getattr(self.con, "mode", None), autos=autos)
        try:
            paths = V.save_record(rec, also_to=self._sample_folder())
        except OSError as e:
            self._say(f"✗ 驗證紀錄存不了：{e}")
            return None
        if rec["complete"]:
            self.state["recorded_at"] = rec["date"]
            V.save(self.state)
        import os
        self._say(("✓ 全部打勾：自動存了驗證紀錄 " if auto else "✓ 存了驗證紀錄 ") + os.path.basename(paths[0])
                  + ("（樣品資料夾也放了一份）" if len(paths) > 2 else ""))
        self.last_record = paths
        return paths

    def _maybe_record(self):
        done, n = V.progress(self.state)
        if done == n and not self.state.get("recorded_at"):
            return self.save_record(auto=True)
        if done < n and self.state.get("recorded_at"):
            self.state.pop("recorded_at", None)                 # 又取消了一項：下次全部打勾時再存一份
            V.save(self.state)
        return None

    def open_records(self):
        import os
        import subprocess
        import sys
        d = V.record_dir()
        if os.environ.get("LTM_NO_OPEN"):
            return d
        try:
            if sys.platform.startswith("win"):
                os.startfile(d)                                  # noqa: S606（打開資料夾）
            elif sys.platform == "darwin":
                subprocess.Popen(["open", d])
            else:
                subprocess.Popen(["xdg-open", d])
        except OSError as e:
            self._say(f"✗ 打不開資料夾：{e}")
        return d

    def _say(self, msg):
        try:
            self.head.configure(text=msg)
            if self.con is not None:
                self.con.say(msg)
        except Exception:
            _swallowed()

    def save_note(self, key):
        it = self.state["items"].setdefault(key, {})
        it["note"] = self.notes[key].get()
        V.save(self.state)

    def reset(self):
        self.state = {"items": {}}                               # 以前存的驗證紀錄留著（verify_records/）
        V.save(self.state)
        for k, v in self.vars.items():
            v.set(False)
            self.notes[k].delete(0, "end")
            self.autos[k].configure(text="")
        self._refresh_head()

    @staticmethod
    def _who():
        try:
            from ..core import identity
            return identity.name() or ""
        except Exception:
            return ""

    # ---------------- 自動檢查（背景）----------------
    def _console_ctx(self):
        from . import auth as A
        from . import config as C
        from . import procs
        con = self.con
        try:
            probs = C.real_mode_problems(C.load(), A.is_authorized())
        except Exception as e:
            probs = [f"設定檔讀不了：{e}"]
        iv = ([], [])
        if con is not None:
            sp = con.sweep
            ys = sp.ys.get("V") or next(iter(sp.ys.values()), [])
            if sp.meta.get("xunit") == "A":
                iv = (list(sp.xs), list(ys))
        return {"cfg_problems": probs, "kernels": procs.notebook_kernels(),
                "mode": getattr(con, "mode", None), "status": getattr(con, "status", None) or {}, "iv": iv}

    def check(self):
        self.btn_check.state(["disabled"])

        def work():
            try:
                ctx = self._ctx_fn()
                self.q.put(("ctx", {k: V.auto(k, ctx) for k in V.KEYS}))
            except Exception as e:                       # 檢查失敗不能讓視窗壞掉
                self.q.put(("err", str(e)))
        threading.Thread(target=work, daemon=True).start()

    def _drain(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                self.btn_check.state(["!disabled"])
                if kind == "ctx":
                    self.apply_auto(payload)
        except queue.Empty:
            pass
        try:
            self._job = self.win.after(150, self._drain)
        except tk.TclError:
            pass

    def apply_auto(self, results):
        changed = False
        for k, (ok, txt) in results.items():
            if ok is None and not txt:
                self.autos[k].configure(text="")
                continue
            self.autos[k].configure(text=f"{V.fmt_ok(ok)} {txt}", foreground=LK.c("ok") if ok else
                                    (LK.c("error") if ok is False else LK.c("info")))
            if ok and not self.vars[k].get():
                self.vars[k].set(True)
                V.mark(self.state, k, True, self.notes[k].get(), by=self._who())
                changed = True
        if changed:
            V.save(self.state)
        self._refresh_head()
        if changed:
            self._maybe_record()
        return results

    def close(self):
        for k in V.KEYS:
            self.save_note(k)
        try:
            self.win.after_cancel(self._job)
        except (tk.TclError, ValueError):
            pass
        self.win.destroy()
