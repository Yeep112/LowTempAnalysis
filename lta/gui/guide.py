"""📘 說明：Ctrl+K「我想要…」搜尋、流程範本（一步一步帶著做）、範例資料。

文字內容在 lta/helptext.py；這裡只負責介面。第一次用到時才 import。
"""
from __future__ import annotations

import os
import tkinter as tk
from tkinter import ttk

from . import theme as T


# ---------------------------------------------------------------------------
# 範例資料
# ---------------------------------------------------------------------------
def demo_path():
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "LowTempAnalysis", "demo", "示範資料_2026-01-01_01.db")


def open_demo(app):
    """打開內建的合成示範資料庫（第一次用時建立）。是假資料，可以放心試每個功能。"""
    path = demo_path()
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        from .. import selftest
        app.status("正在建立範例資料…", "busy")
        app.root.update_idletasks()
        selftest.make_db(path)
    app.open_db(path)
    app.status("已開啟範例資料（合成的假資料，可以放心試每個功能；Ctrl+K 搜尋功能）", "ok")


# ---------------------------------------------------------------------------
# 前往某個功能（自動切到對的 1D / 2D 種類）
# ---------------------------------------------------------------------------
def goto_feature(app, name):
    a = next((x for cat in app.analyses.values() for x in cat if x.name == name), None)
    if a is None:
        return False
    if a.category == "1D":
        kind = "1D"
    else:
        cur = f"2D:{app.cond.get('2D', 'all')}" if app.category == "2D" else None
        conds = list(a.conditions or ())
        if cur and (not conds or cur.split(":")[1] in conds):
            kind = cur
        else:
            kind = "2D:" + (conds[0] if conds else "field")
    try:
        app.kind_bar.select(kind)
    except Exception:
        pass
    if name not in getattr(app.features, "cards", {name: 1}):
        app._load_feature_list()
    try:
        app.features.select(name)
    except Exception:
        return False
    return True


def flash(widget, times=6, color=None):
    """把元件閃幾下（提示「按這裡」）。只對 tk 元件有效，ttk 元件會略過。"""
    color = color or T.ACCENTS["1D"]["main"]
    try:
        old = (widget.cget("highlightthickness"), widget.cget("highlightbackground"), widget.cget("highlightcolor"))
    except Exception:
        return

    def step(k):
        try:
            on = k % 2 == 0
            widget.configure(highlightthickness=3 if on else old[0], highlightbackground=color if on else old[1],
                             highlightcolor=color if on else old[2])
            if k < times:
                widget.after(260, lambda: step(k + 1))
        except Exception:
            pass
    step(0)


# ---------------------------------------------------------------------------
# 流程範本
# ---------------------------------------------------------------------------
class FlowGuide:
    """浮在右上角的小視窗：第 k / n 步、說明、「幫我做這一步」「上一步 / 下一步」。"""

    def __init__(self, app, name):
        from .. import helptext as H
        self.app, self.name, self.steps, self.k = app, name, H.FLOWS[name], 0
        old = getattr(app, "_flow", None)
        if old is not None:
            old.close()
        app._flow = self
        acc = T.ACCENTS[app.category]
        self.win = tk.Toplevel(app.root)
        self.win.title(f"流程範本：{name}")
        self.win.configure(bg=T.CARD, highlightthickness=2, highlightbackground=acc["main"])
        self.win.resizable(False, False)
        try:
            self.win.transient(app.root)
            self.win.attributes("-topmost", True)
        except Exception:
            pass
        head = tk.Frame(self.win, bg=acc["main"], padx=12, pady=6)
        head.pack(fill="x")
        tk.Label(head, text=f"流程範本：{name}", bg=acc["main"], fg="white", font=T.font(10, "bold")).pack(anchor="w")
        self.step_lab = tk.Label(head, text="", bg=acc["main"], fg="white", font=T.font(8))
        self.step_lab.pack(anchor="w")
        body = tk.Frame(self.win, bg=T.CARD, padx=12, pady=8)
        body.pack(fill="both", expand=True)
        self.title_lab = tk.Label(body, text="", bg=T.CARD, fg=acc["text"], font=T.font(11, "bold"), anchor="w")
        self.title_lab.pack(anchor="w", fill="x")
        self.text_lab = tk.Label(body, text="", bg=T.CARD, fg=T.TEXT, font=T.font(9), justify="left",
                                 anchor="w", wraplength=T.px(300))
        self.text_lab.pack(anchor="w", fill="x", pady=(4, 8))
        bf = tk.Frame(body, bg=T.CARD)
        bf.pack(fill="x")
        self.prev_btn = ttk.Button(bf, text="← 上一步", style="Small.TButton", command=lambda: self.go(-1))
        self.prev_btn.pack(side="left")
        self.next_btn = ttk.Button(bf, text="下一步 →", style="Accent.TButton", command=lambda: self.go(1))
        self.next_btn.pack(side="right")
        ttk.Button(bf, text="幫我做這一步", style="Small.TButton", command=self.do_step).pack(side="right", padx=6)
        tk.Label(body, text="（關掉這個小視窗就結束；隨時可以自己操作）", bg=T.CARD, fg=T.FAINT,
                 font=T.font(8)).pack(anchor="w", pady=(6, 0))
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.win.bind("<Escape>", lambda e: self.close())
        self._place()
        self.show()

    def _place(self):
        try:
            self.win.update_idletasks()
            r = self.app.root
            x = r.winfo_rootx() + r.winfo_width() - self.win.winfo_reqwidth() - 24
            y = r.winfo_rooty() + T.px(90)
            self.win.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        except Exception:
            pass

    def show(self):
        title, text, _action = self.steps[self.k]
        n = len(self.steps)
        self.step_lab.configure(text=f"第 {self.k + 1} / {n} 步")
        self.title_lab.configure(text=title)
        self.text_lab.configure(text=text)
        self.prev_btn.state(["!disabled"] if self.k else ["disabled"])
        self.next_btn.configure(text="完成" if self.k == n - 1 else "下一步 →")
        self.do_step()

    def go(self, d):
        if self.k + d >= len(self.steps):
            self.app.status(f"流程範本「{self.name}」完成", "ok")
            self.close()
            return
        self.k = max(0, self.k + d)
        self.show()

    def do_step(self):
        """執行這一步的自動動作（切到對的功能、選資料），並把該按的地方閃一下。"""
        _t, _x, action = self.steps[self.k]
        app = self.app
        if not action or not app.db:
            if not app.db:
                app.status("先開一個資料庫（或 📘 說明 → 開啟範例資料），再按「幫我做這一步」", "warn")
            return
        kind, arg = action
        try:
            if kind == "category":
                app.kind_bar.select("1D" if arg == "1D" else "2D:field")
                flash(app.tree.master)
            elif kind == "feature":
                goto_feature(app, arg)
                flash(app.param_frame.master)
            elif kind == "select_first":
                rows = app.tree.get_children()
                if rows:
                    app.tree.selection_set(rows[:1])
                    app.tree.see(rows[0])
                    app._on_select()
                flash(app.tree.master)
            elif kind == "select_T":
                app.kind_bar.select("1D")
                rows = [i for i in app.tree.get_children() if app.db.info(int(i)).T_K is not None]
                if rows:
                    app.tree.selection_set(rows)
                    app._on_select()
                flash(app.tree.master)
            elif kind == "select_first_2d":
                app.kind_bar.select(f"2D:{arg}")
                rows = app.tree.get_children()
                if rows:
                    app.tree.selection_set(rows[:1])
                    app._on_select()
                else:
                    app.status(f"這個資料庫沒有 2D {'磁場' if arg == 'field' else '電場'} 的資料", "warn")
                flash(app.tree.master)
            elif kind == "highlight":
                app.status("工具列的 💾 或 Ctrl+S 存圖", "ok")
        except Exception as e:
            app.status(f"這一步沒辦法自動做：{e}（可以照說明自己操作）", "warn")

    def close(self):
        try:
            self.win.destroy()
        except Exception:
            pass
        if getattr(self.app, "_flow", None) is self:
            self.app._flow = None


# ---------------------------------------------------------------------------
# Ctrl+K「我想要…」
# ---------------------------------------------------------------------------
def _entries(app):
    """搜尋清單：(標題, 說明, 搜尋用文字, 動作函式)。"""
    from .. import helptext as H
    out = []
    for cat, lst in app.analyses.items():
        for a in lst:
            f = H.feature(a.name) or {}
            text = " ".join([a.name, a.help or "", f.get("when", ""), f.get("keywords", ""), cat,
                             " ".join(p.label for p in a.params)])
            out.append((f"{a.icon} {a.name}", f"{cat}：{f.get('when') or a.help}", text,
                        lambda n=a.name: goto_feature(app, n)))
    for name, steps in H.FLOWS.items():
        out.append((f"▶ 流程範本：{name}", " → ".join(s[0] for s in steps), name + " 流程 範本 教學 步驟",
                    lambda n=name: FlowGuide(app, n)))
    acts = {"save": app.save_figure, "export_cfg": app.edit_export, "auto_offset": app.auto_offset,
            "end_labels": lambda: (app.endlab_var.set(not app.endlab_var.get()), app._on_end_labels()),
            "stack_dir": lambda: (app.stack_var.set("由高溫往上" if app.stack_var.get() == "由低溫往上" else "由低溫往上"),
                                  app._on_stack_dir()),
            "settings_perf": lambda: app.open_settings(tab="資料與輸出"), "settings": app.open_settings,
            "demo": lambda: open_demo(app), "refresh": app.refresh, "undo": lambda: app.undo(None),
            "bugreport": app.bug_report}
    for title, desc, kw, code in H.ACTIONS:
        if code in acts:
            out.append((f"⚙ {title}", desc, f"{title} {desc} {kw}", acts[code]))
    # 參數：找得到「平滑」「門檻」就跳到那個功能（同名的參數合併成一項）
    params = {}
    for cat, lst in app.analyses.items():
        for a in lst:
            for p in a.params:
                tip = p.tip or H.tip(a.name, p.key)
                ent = params.setdefault(p.label, {"tip": tip, "where": []})
                ent["where"].append(a.name)
    for label, ent in params.items():
        where = ent["where"]
        names = "、".join(f"「{w}」" for w in where[:3]) + ("等" if len(where) > 3 else "")
        out.append((f"　· {label}", f"參數，在 {names}：{ent['tip']}", f"{label} {ent['tip']}",
                    lambda n=where[0]: goto_feature(app, n)))
    return out


def _score(query, text):
    """每個關鍵字都要出現；出現在越前面分數越高。"""
    q = query.lower().split()
    t = text.lower()
    if not q:
        return 1.0
    total = 0.0
    for w in q:
        i = t.find(w)
        if i < 0:
            return 0.0
        total += 1.0 / (1 + i / 40)
    return total


class CommandPalette:
    def __init__(self, app):
        self.app = app
        old = getattr(app, "_palette", None)
        if old is not None:
            try:
                old.win.destroy()
            except Exception:
                pass
        app._palette = self
        self.items = _entries(app)
        self.shown = []
        acc = T.ACCENTS[app.category]
        self.win = tk.Toplevel(app.root)
        self.win.title("我想要…")
        self.win.configure(bg=T.CARD, highlightthickness=2, highlightbackground=acc["main"])
        try:
            self.win.transient(app.root)
        except Exception:
            pass
        w = T.px(620)
        tk.Label(self.win, text="🔍 我想要…（打關鍵字，例如：遲滯、Ic、電阻、平滑、存圖、論文尺寸）", bg=T.CARD,
                 fg=acc["text"], font=T.font(10, "bold"), anchor="w").pack(fill="x", padx=12, pady=(10, 4))
        self.var = tk.StringVar()
        self.entry = ttk.Entry(self.win, textvariable=self.var, font=T.font(11))
        self.entry.pack(fill="x", padx=12)
        box = tk.Frame(self.win, bg=T.CARD)
        box.pack(fill="both", expand=True, padx=12, pady=6)
        self.lb = tk.Listbox(box, font=T.font(10), activestyle="none", height=12, relief="flat",
                             highlightthickness=1, highlightbackground=T.BORDER,
                             selectbackground=acc["soft"], selectforeground=T.TEXT)
        sb = ttk.Scrollbar(box, orient="vertical", command=self.lb.yview)
        self.lb.configure(yscrollcommand=sb.set)
        self.lb.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.desc = tk.Label(self.win, text="", bg=T.CARD, fg=T.MUTED, font=T.font(9), justify="left", anchor="w",
                             wraplength=w - T.px(30))
        self.desc.pack(fill="x", padx=12, pady=(0, 4))
        tk.Label(self.win, text="↑ ↓ 選擇　Enter 前往　Esc 關閉", bg=T.CARD, fg=T.FAINT,
                 font=T.font(8)).pack(anchor="e", padx=12, pady=(0, 8))
        self.var.trace_add("write", lambda *a: self.refresh())
        self.entry.bind("<Down>", lambda e: self.move(1))
        self.entry.bind("<Up>", lambda e: self.move(-1))
        self.entry.bind("<Return>", lambda e: self.run())
        self.lb.bind("<Double-Button-1>", lambda e: self.run())
        self.lb.bind("<<ListboxSelect>>", lambda e: self.describe())
        self.win.bind("<Escape>", lambda e: self.win.destroy())
        try:
            r = app.root
            self.win.geometry(f"{w}x{T.px(430)}+{r.winfo_rootx() + (r.winfo_width() - w) // 2}+{r.winfo_rooty() + T.px(80)}")
        except Exception:
            pass
        self.refresh()
        self.entry.focus_set()

    def refresh(self):
        q = self.var.get().strip()
        scored = [(_score(q, it[2]) * (1.0 if it[0].startswith("　·") else 1.6), k, it)   # 功能、流程排在參數前面
                  for k, it in enumerate(self.items)]
        if not q:                                       # 沒打字：先列功能和流程範本（不列參數）
            scored = [s for s in scored if not s[2][0].startswith("　·")]
        scored = [s for s in scored if s[0] > 0]
        scored.sort(key=lambda s: (-s[0], s[1]))
        self.shown = [s[2] for s in scored[:60]]
        self.lb.delete(0, "end")
        for title, *_ in self.shown:
            self.lb.insert("end", title)
        if self.shown:
            self.lb.selection_set(0)
        self.describe()

    def move(self, d):
        if not self.shown:
            return "break"
        cur = (self.lb.curselection() or (0,))[0]
        new = max(0, min(len(self.shown) - 1, cur + d))
        self.lb.selection_clear(0, "end")
        self.lb.selection_set(new)
        self.lb.see(new)
        self.describe()
        return "break"

    def describe(self):
        sel = self.lb.curselection()
        self.desc.configure(text=self.shown[sel[0]][1] if sel and self.shown else
                            ("找不到；換個說法試試，例如「微分」「色圖」「閘極」" if self.var.get().strip() else ""))

    def run(self):
        sel = self.lb.curselection()
        if not sel or not self.shown:
            return
        action = self.shown[sel[0]][3]
        self.win.destroy()
        try:
            action()
        except Exception as e:
            self.app.status(f"沒辦法執行：{e}", "warn")


# ---------------------------------------------------------------------------
# 📘 說明 選單
# ---------------------------------------------------------------------------
def help_menu(app, widget):
    from .. import helptext as H
    m = tk.Menu(app.root, tearoff=0, font=T.font(10))
    m.add_command(label="🔍 我想要…（Ctrl+K 搜尋功能與設定）", command=lambda: CommandPalette(app))
    m.add_separator()
    for name in H.FLOWS:
        m.add_command(label=f"▶ 流程範本：{name}", command=lambda n=name: FlowGuide(app, n))
    m.add_separator()
    m.add_command(label="📘 開啟範例資料（合成的假資料，可以放心試）", command=lambda: open_demo(app))
    m.add_command(label="❓ 顯示 / 收起每個功能的「怎麼用」", command=app._toggle_help)
    m.add_command(label="📄 完整使用說明（README）", command=app._open_readme)
    try:
        m.tk_popup(widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height())
    finally:
        m.grab_release()
