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
from .examples import demo_path  # noqa: E402（範例資料庫的位置和示意圖共用）


def open_demo(app):
    """打開內建的合成示範資料庫（第一次用時建立）。是假資料，可以放心試每個功能。"""
    from .examples import _demo_db
    path = demo_path()
    if not os.path.exists(path):
        app.status("正在建立範例資料…", "busy")
        app.root.update_idletasks()
    path = _demo_db()
    app.open_db(path)
    app.status("已開啟範例資料（合成的假資料，可以放心試每個功能；Ctrl+K 搜尋功能）", "ok")


# ---------------------------------------------------------------------------
# 前往某個功能（自動切到對的 1D / 2D 種類）
# ---------------------------------------------------------------------------
def goto_feature(app, name):
    a = next((x for cat in app.analyses.values() for x in cat if x.name == name), None)
    if a is None:
        return False
    if app.db and getattr(app, "all_runs", None):          # 功能只適用另一種量測方式（例如 2 點的 FET）→ 自動切過去
        probes = sorted({r.probe for r in app.all_runs if a.accepts(r) and bool(r.is_2d) == (a.category == "2D")})
        if probes and app.probe not in probes:
            try:
                app.probe_bar.select(probes[0])
            except Exception:
                pass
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


def reveal_param(app, name, key):
    """v2.67.0：帶到某個功能的某個參數：切到那個功能、打開收起來的「進階設定」或小標題那一區、捲過去、閃一下。"""
    if not goto_feature(app, name):
        return False
    try:
        return bool(app.reveal_param(key))
    except Exception:
        return False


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
        from .widgets import scroll_dialog
        self._sf = scroll_dialog(self.win, max_frac=0.6)        # 說明很長、螢幕很小時可以用滾輪捲
        body = tk.Frame(self._sf.body, bg=T.CARD, padx=12, pady=8)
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
        self._sf.fit()
        self._place()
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
                arg, _, probe = str(arg).partition(":")            # "gate:2" = 2 點量測的閘極 2D
                if probe and probe != app.probe and any(r.probe == probe for r in app.all_runs):
                    app.probe_bar.select(probe)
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
            title = a.title(getattr(app, "probe", None))
            text += " " + " ".join((a.titles or {}).values())
            out.append((f"{a.icon} {title}", f"{cat}：{f.get('when') or a.help}", text,
                        lambda n=a.name: goto_feature(app, n)))
    for name, steps in H.FLOWS.items():
        out.append((f"▶ 流程範本：{name}", " → ".join(s[0] for s in steps), name + " 流程 範本 教學 步驟",
                    lambda n=name: FlowGuide(app, n)))
    for name, h in H.HOWTO.items():                     # ❔ 怎麼做（v2.62.0）
        out.append((f"❔ 怎麼做：{name}", h["why"], " ".join([name, h["why"], " ".join(h["steps"]), h.get("keywords", ""),
                                                           "怎麼做 怎麼 說明 教學 how to"]),
                    lambda n=name: HelpCenter(app, ("howto", n))))
    acts = action_map(app)
    for title, desc, kw, code, where in H.ACTIONS:
        if code in acts:
            w = H.where_text(where)                       # v2.67.0：在哪裡（搜尋也比對區域的字）
            out.append((f"⚙ {title}", f"在：{w}\n{desc}", f"{title} {desc} {kw} {w}", acts[code]))
    _param_entries(app, out)
    return out


def action_map(app):
    """ACTIONS 的代碼 → 要做的事（Ctrl+K、說明中心「怎麼做」的「→ 打開」共用）。"""
    return {"save": app.save_figure, "export_cfg": app.edit_export, "auto_offset": app.auto_offset,
            "end_labels": lambda: (app.endlab_var.set(not app.endlab_var.get()), app._on_end_labels()),
            "stack_dir": lambda: (app.stack_var.set("由高溫往上" if app.stack_var.get() == "由低溫往上" else "由低溫往上"),
                                  app._on_stack_dir()),
            "settings_perf": lambda: app.open_settings(tab="資料與輸出"), "settings": app.open_settings,
            "demo": lambda: open_demo(app), "refresh": app.refresh, "undo": lambda: app.undo(None),
            "bugreport": app.bug_report, "symbols": app.edit_gate_roles, "labels": app.edit_labels,
            "settinglog": app.show_setting_log, "copy": app.copy_figure, "submean": app.toggle_submean, "holder": app.holder_menu, "copy_info": lambda: app.copy_run_info([int(i) for i in app.tree.selection()]),
            "snapshot": lambda: app.show_snapshot([int(i) for i in app.tree.selection()][:2]), "focus": app.toggle_focus,
            "rail": app.toggle_left_rail, "text": app.toggle_text,
            "pipeline": app.open_pipeline, "ai": app.open_ai,
            "notes": app.open_notes, "clim": app.open_clim,
            "cuts": lambda: app._cuts_ui().cut_menu(app, app._cut_btn),
            "stars": lambda: (app.only_star_var.set(True), app._on_mark_filter()),
            "fill_series": app.focus_fill_series,
            "only_sel": app.toggle_only_selected,
            "search_value": lambda: (app._filter_entry.focus_set(),
                                     app.status("搜尋框：BG=20、BG=-20..20、TG=..0、T=1..2（名稱裡的值或溫度）", "info")),
            "cards_fold": lambda: app.set_cards_open(app.cards_compact()),
            "axis_range": app.focus_axis_range,
            "iac_ask": lambda: app.set_iac(None),
            "hidden_params": app.restore_hidden,
            "result_file": app.edit_export,
            "open_result": app.open_result_file,
            "telegram": app.open_telegram, "clean_temp": app.clean_temp, "sync_now": app.sync_now, "queue_list": app.open_queue,
            "offline_mode": lambda: app.set_offline_mode(not app.offline_mode()), "cleanup": app.open_cleanup,
            "plugins": app.open_plugin_dir,
            "panels": app.show_all_panels, "gatecal": app.edit_gate_cal, "lockin": app._lockin_fix, "lockin_amp": app.edit_lockin_amps,
            "pins": app.open_pins, "shortcuts": lambda: app._cheats().show_shortcuts(app),
            "messages": lambda: app._cheats().show_messages(app),
            "map": lambda: HelpCenter(app, ("map", None))}


def _param_entries(app, out):
    from .. import helptext as H
    # 參數：找得到「平滑」「門檻」就跳到那個功能（同名的參數合併成一項）
    params = {}
    for cat, lst in app.analyses.items():
        for a in lst:
            for p in a.params:
                tip = p.tip or H.tip(a.name, p.key)
                ent = params.setdefault(p.label, {"tip": tip, "where": [], "key": p.key, "sec": p.section})
                ent["where"].append(a.name)
    for label, ent in params.items():
        where = ent["where"]
        names = "、".join(f"「{w}」" for w in where[:3]) + ("等" if len(where) > 3 else "")
        sec = ent.get("sec") or ""
        loc = f"參數區 ›「{sec}」那一區" if sec else "參數區"
        out.append((f"　· {label}", f"參數，在 {names}的{loc}：{ent['tip']}", f"{label} {ent['tip']} {sec}",
                    lambda n=where[0], k=ent["key"]: reveal_param(app, n, k)))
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
        try:                                            # 跟目前功能有關的「怎麼做」排前面（沒打字時列在最上面）
            from .. import helptext as H
            rel = H.related_howtos(app.current.get(app.category))
        except Exception:
            rel = []
        self.related = {f"❔ 怎麼做：{n}": len(rel) - k for k, n in enumerate(rel)}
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
        rel = getattr(self, "related", {})
        scored = [(_score(q, it[2]) * (1.0 if it[0].startswith("　·") else 1.6)   # 功能、流程排在參數前面
                   * ((1.25 if q else 100 + rel[it[0]]) if it[0] in rel else 1.0), k, it)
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
    m.add_command(label="📖 說明中心：所有功能、參數、流程（F1）", command=lambda: HelpCenter(app))
    m.add_command(label="🔍 我想要…（Ctrl+K 搜尋功能與設定）", command=lambda: CommandPalette(app))
    m.add_command(label="🗺 功能地圖：每一區有什麼（按鈕、選單、參數在哪裡）", command=lambda: HelpCenter(app, ("map", None)))
    m.add_command(label="❔ 怎麼做：手動調 B₀、holder、切線、色階…（一步一步）", command=lambda: app.show_howto(None))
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


# ---------------------------------------------------------------------------
# 📖 說明中心：所有功能、參數、流程（左邊目錄、右邊可以用滾輪捲動的說明頁）
# ---------------------------------------------------------------------------
INTRO = [
    ("三個步驟就能畫圖", [
        "① 量測方式：4 點量測（給 I 量 V，微分是 dV/dI）或 2 點量測（給 V 量 I，微分是 dI/dV；掃閘極是 dI/dV_g）",
        "② 圖的種類：1D 曲線、2D 磁場、2D 電場（閘極）",
        "③ 分析功能：常用的在上面；功能名稱會依 4 點 / 2 點自動換成對的寫法（dV/dI ↔ dI/dV）",
        "然後在中間的清單點資料（Ctrl / Shift 可以多選），圖就會畫出來"]),
    ("不知道要用哪個功能？", [
        "Ctrl + K：打關鍵字（例如 遲滯、Ic、電阻、閘極、3D），直接跳到那個功能或參數",
        "每個功能的參數區最上面有「怎麼用」說明卡（3 個步驟、示意圖、常見問題）",
        "參數旁邊的 ⓘ：滑鼠移上去看說明；也可以勾「參數說明直接寫在每個參數下面」",
        "流程範本：一步一步帶著做（例如 Ic vs T 完整流程、2 點 FET 與接觸電阻）",
        "❔ 怎麼做：常見操作一步一步（手動調 B₀、設定 holder、切線、色階…）；參數區小標題旁的 ❔ 直接打開那一則",
        "出錯時圖上方會出現解法按鈕（例如參數格式不對 → 一鍵恢復預設值）",
        "變灰的選項：目前的設定用不到（例如沒勾「顯示切線面板」時，切線相關的選項），後面會寫要先做什麼",
        "勾選框、下拉選單一改就馬上重畫；打字的欄位停手 0.7 秒才重畫",
        "改錯了？Ctrl+Z 一步一步復原（設定、逐筆設定、圖上拖曳都算；每個資料庫各一條、關掉也記得），Ctrl+Y 重做；狀態列「🕘 最近改的設定」可以直接挑一筆改回",
        "圖比較大時，圖上方的細進度條和「⏳ 繪圖中…」表示正在畫",
        "🧪 資料處理：平滑 → 背景相減 → 微分 → log … 一步一步疊起來，每一步可以開關、調順序，所有分析功能都用處理後的資料",
        "螢幕小？圖上方那排小按鈕（🎨 樣式、▦ 多張圖・大小、⚙ 通用・範圍）各自展開一列；左欄可以「◂ 縮成圖示」；"
        "說明卡會用了就按「✓ 我會用了，收起來」；文字結果按 ▸ 收起",
        "📘 說明 → 開啟範例資料：合成的假資料，可以放心試每個功能"]),
    ("常用快捷鍵", [
        "F1 說明中心　Ctrl+K 搜尋　Ctrl+S 存圖　F5 重新讀資料庫　Ctrl+Z / Ctrl+Y 復原 / 重做",
        "Ctrl+C 複製圖（直接貼到 PowerPoint / Word）　Ctrl+Shift+C 複製向量圖",
        "F11 專注模式：圖放到最大（也可以在圖的空白處點兩下），Esc 回來",
        "清單按 ↑ / ↓ 換下一筆並重畫",
        "Ctrl + 滾輪：放大 / 縮小滑鼠底下的圖（3D 圖也可以）；🏠 回到原本的範圍",
        "改標籤：在圖上的 X / Y / Z 軸標籤、色條標籤或標題上「點兩下」直接改名（只改這張圖）",
        "改圖例：在圖例的一項上「點兩下」改名，可以選這筆資料在所有圖都用這個名字；點一下 = 隱藏 / 顯示",
        "軸標籤：「✎ 軸名稱（所有圖）」一次改全部（例如 V → V_ds、I → I_ds、閘極 V_g）；「✎ 標題、軸標籤與範圍」只改目前這張圖",
        "3D 圖：按住滑鼠拖曳旋轉"]),
    ("電腦比較舊、覺得卡？", [
        "⚙ 設定 → 資料與輸出 → 舊電腦模式：抽點顯示、快取變小",
        "多條曲線的功能（3D 瀑布圖、疊圖）把「最多畫幾條」調小",
        "說明頁、示意圖都是用到才畫，不會拖慢開啟速度"]),
]


class HelpCenter:
    """F1：所有功能的完整說明。左邊目錄（可搜尋），右邊說明頁用滾輪捲動；只畫目前那一頁（不會卡）。"""

    def __init__(self, app, start=None):
        from .widgets import ScrollFrame
        old = getattr(app, "_help_center", None)
        if old is not None:
            try:
                old.win.destroy()
            except Exception:
                pass
        app._help_center = self
        self.app = app
        self.acc = T.ACCENTS[app.category]
        self.win = win = tk.Toplevel(app.root)
        win.title("📖 說明中心")
        win.configure(bg=T.CARD)
        try:
            win.transient(app.root)
        except Exception:
            pass
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        w, h = min(T.px(980), int(sw * 0.9)), min(T.px(680), int(sh * 0.85))
        win.geometry(f"{w}x{h}+{max((sw - w) // 2, 0)}+{max((sh - h) // 3, 0)}")
        left = tk.Frame(win, bg=T.CARD, width=T.px(300))
        left.pack(side="left", fill="y", padx=(10, 0), pady=10)
        left.pack_propagate(False)
        tk.Label(left, text="🔍 找功能（例如 FET、3D、Ic、平滑）", bg=T.CARD, fg=self.acc["text"],
                 font=T.font(9, "bold"), anchor="w").pack(fill="x")
        self.q = tk.StringVar()
        ent = ttk.Entry(left, textvariable=self.q)
        ent.pack(fill="x", pady=(2, 6))
        box = tk.Frame(left, bg=T.CARD)
        box.pack(fill="both", expand=True)
        self.lb = tk.Listbox(box, font=T.font(10), activestyle="none", relief="flat", highlightthickness=1,
                             highlightbackground=T.BORDER, selectbackground=self.acc["soft"], selectforeground=T.TEXT)
        sb = ttk.Scrollbar(box, orient="vertical", command=self.lb.yview)
        self.lb.configure(yscrollcommand=sb.set)
        self.lb.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.page = ScrollFrame(win, bg=T.CARD)
        self.page.pack(side="left", fill="both", expand=True, padx=10, pady=10)
        self._start = start
        self.entries = self._build_entries()
        self.shown = []
        self._img_jobs = {}
        self._pages, self._page_labels = {}, {}
        self.q.trace_add("write", lambda *a: self._fill())
        self.lb.bind("<<ListboxSelect>>", lambda e: self._on_pick())
        ent.bind("<Down>", lambda e: (self.lb.focus_set(), "break")[1])
        win.bind("<Escape>", lambda e: win.destroy())
        self._fill()
        self._pf = tk.Frame(self.page.body, bg=T.CARD)       # 視窗先出來，說明頁下一刻才畫（不會覺得按了沒反應）
        tk.Label(self._pf, text="載入中…", bg=T.CARD, fg=T.FAINT, font=T.font(10)).pack(anchor="w")
        self._pf.pack(fill="both", expand=True)
        self._labels = []
        first = start or ("intro", None)

        def show_first():
            try:
                self._pf.destroy()
                self.open(first)
            except tk.TclError:
                pass
        win.after(15, show_first)
        ent.focus_set()

    # ---- 目錄
    def _build_entries(self):
        from .. import helptext as H
        app = self.app
        out = [("🗺 功能地圖：每一區有什麼", ("map", None), "地圖 功能地圖 在哪裡 哪裡 找不到 位置 區域 按鈕 選單 map"),
               ("📌 開始之前：怎麼用這個軟體", ("intro", None), "開始 入門 快捷鍵 步驟 卡 慢 舊電腦")]
        a_ctx = self._context_analysis()
        rel = H.related_howtos(a_ctx)
        if rel:                                     # 跟目前的功能有關的先列（使用者 2026-12-16）
            out.append((f"— ❔ 和「{a_ctx.title(app.probe)}」有關的怎麼做 —", None, ""))
            for name in rel:
                h = H.HOWTO[name]
                out.append((f"★ {name}", ("howto", name), " ".join([name, h["why"], h.get("keywords", "")])))
        self.related = rel
        out.append(("— ❔ 怎麼做（常見操作一步一步）—", None, ""))
        for name, h in H.HOWTO.items():
            out.append((f"❔ {name}", ("howto", name), " ".join([name, h["why"], " ".join(h["steps"]),
                                                               " ".join(h.get("tips", [])), h.get("keywords", "")])))
        out.append(("— 流程範本（一步一步帶著做）—", None, ""))
        for name, steps in H.FLOWS.items():
            out.append((f"▶ {name}", ("flow", name), name + " " + " ".join(f"{a} {b}" for a, b, _ in steps)))
        for cat, lst in app.analyses.items():
            group = None
            for a in lst:
                if a.group != group:
                    group = a.group
                    out.append((f"— {cat} · {group} —", None, ""))
                f = H.feature(a.name) or {}
                text = " ".join([a.name, " ".join((a.titles or {}).values()), a.help or "", f.get("when", ""),
                                 f.get("keywords", ""), cat, " ".join(p.label for p in a.params)])
                out.append((f"{a.icon} {a.title(app.probe)}", ("feature", a.name), text))
        # v2.67.0：按鈕、選單（ACTIONS）和每個參數也找得到，頁面上寫在哪一區
        out.append(("— ⚙ 按鈕、選單、設定（寫在哪一區）—", None, ""))
        for k, (title, desc, kw, _code, where) in enumerate(H.ACTIONS):
            out.append((f"⚙ {title}", ("action", k), f"{title} {desc} {kw} {H.where_text(where)}"))
        out.append(("— · 參數（寫在哪個功能的哪一區）—", None, ""))
        seen = set()
        for lst in app.analyses.values():
            for a in lst:
                for prm in a.params:
                    if prm.label in seen:
                        continue
                    seen.add(prm.label)
                    out.append((f"· {prm.label}", ("param", (a.name, prm.key)),
                                f"{prm.label} {prm.tip or H.tip(a.name, prm.key)} {prm.section} 參數"))
        return out

    def _context_analysis(self):
        """說明中心的「目前的功能」：從某個功能的說明打開的就是那個功能，否則是主視窗現在選的功能。"""
        app = self.app
        start = getattr(self, "_start", None)
        if start and start[0] == "feature":
            hit = next((a for lst in app.analyses.values() for a in lst if a.name == start[1]), None)
            if hit is not None:
                return hit
        try:
            return app.current.get(app.category)
        except Exception:
            return None

    def _fill(self):
        q = self.q.get().strip()
        self.lb.delete(0, "end")
        self.shown = []
        for title, target, text in self.entries:
            if q and (target is None or not _score(q, title + " " + text)):
                continue
            self.lb.insert("end", title)
            if target is None:
                self.lb.itemconfigure("end", fg=T.FAINT)
            self.shown.append(target)
        if q:
            first = next((k for k, t in enumerate(self.shown) if t), None)
            if first is not None:
                self.lb.selection_set(first)
                self.open(self.shown[first])

    def _on_pick(self):
        sel = self.lb.curselection()
        if not sel:
            return
        t = self.shown[sel[0]]
        if t is None:                      # 分組標題不能選
            self.lb.selection_clear(sel[0])
            return
        self.open(t)

    # ---- 說明頁
    def _clear(self):
        """每一頁是自己的框：看過的頁留著（切回來直接顯示，不用重建）。"""
        for pf in self._pages.values():
            pf.pack_forget()
        self._pf = tk.Frame(self.page.body, bg=T.CARD)
        self._pf.pack(fill="both", expand=True)
        self._labels = []
        if not getattr(self, "_bound", False):
            self.page.body.bind("<Configure>", self._rewrap, add="+")
            self._bound = True

    def _rewrap(self, e=None):
        w = max(self.page.canvas.winfo_width() - T.px(30), T.px(260))
        for lab in getattr(self, "_labels", []):
            try:
                lab.configure(wraplength=w)
            except tk.TclError:
                pass

    def _lab(self, text, fg=None, font=None, pady=(0, 2), padx=0):
        w = tk.Label(self._pf, text=text, bg=T.CARD, fg=fg or T.TEXT, font=font or T.font(10),
                     justify="left", anchor="w", wraplength=T.px(560))
        w.pack(anchor="w", fill="x", pady=pady, padx=padx)
        self._labels.append(w)
        return w

    def _head(self, text):
        return self._lab(text, fg=self.acc["text"], font=T.font(11, "bold"), pady=(12, 3))

    def _link(self, text, cmd):
        w = tk.Label(self._pf, text=text, bg=T.CARD, fg=self.acc["text"], cursor="hand2",
                     font=T.font(10, "underline"), anchor="w")
        w.pack(anchor="w", pady=2)
        w.bind("<Button-1>", lambda e: cmd())
        return w

    def open(self, target):
        kind, arg = target
        key = (kind, arg)
        if key in self._pages:
            for pf in self._pages.values():
                pf.pack_forget()
            self._pf = self._pages[key]
            self._labels = self._page_labels.get(key, [])
            self._pf.pack(fill="both", expand=True)
        else:
            self._clear()
            try:
                getattr(self, f"_page_{kind}")(arg)
            except Exception as e:
                self._lab(f"這一頁畫不出來：{e}", fg=T.MUTED)
            self._pages[key] = self._pf
            self._page_labels[key] = self._labels
            if len(self._pages) > 15:                    # 最多留 15 頁
                old = next(k for k in self._pages if k != key)
                self._pages.pop(old).destroy()
                self._page_labels.pop(old, None)
        self.page.to_top()
        self.win.after(50, self._rewrap)

    def _page_intro(self, _):
        self._lab("📖 說明中心", fg=self.acc["text"], font=T.font(15, "bold"), pady=(0, 6))
        self._lab("左邊選一個功能看完整說明（什麼時候用、要選的資料、步驟、怎麼看結果、示意圖、每個參數的意思）。"
                  "這一頁和每個說明頁都可以用滑鼠滾輪往下捲。", fg=T.MUTED)
        self._link("🗺 功能地圖：每一區有什麼（找不到按鈕、參數在哪裡時看這裡）", lambda: self.open(("map", None)))
        for title, lines in INTRO:
            self._head(title)
            for t in lines:
                self._lab("• " + t, padx=(6, 0))

    def _page_howto(self, name):
        from .. import helptext as H
        h = H.HOWTO[name]
        self._lab(f"❔ 怎麼做：{name}", fg=self.acc["text"], font=T.font(14, "bold"), pady=(0, 4))
        self._lab(h["why"], fg=T.MUTED)
        self._head("步驟")
        for k, st in enumerate(h["steps"]):
            self._lab(f"{k + 1}. {st}", padx=(6, 0), pady=(0, 3))
        if h.get("tips"):
            self._head("小提示")
            for t in h["tips"]:
                self._lab("• " + t, padx=(6, 0))
        bar = tk.Frame(self._pf, bg=T.CARD)
        bar.pack(anchor="w", pady=(12, 2))
        if h.get("feature") and any(a.name == h["feature"] for lst in self.app.analyses.values() for a in lst):
            ttk.Button(bar, text="→ 前往這個功能", style="Accent.TButton",
                       command=lambda: (goto_feature(self.app, h["feature"]), self.win.lift())).pack(side="left")
        act = action_map(self.app).get(h.get("action") or "")
        if act is not None:
            ttk.Button(bar, text="→ 打開", style="Accent.TButton", command=act).pack(side="left", padx=(6, 0))
        ttk.Button(bar, text="📋 複製這段說明", style="Ghost.TButton",
                   command=lambda: self.app.copy_text(H.howto_text(name), "已複製這段說明")).pack(side="left", padx=(6, 0))
        others = [n for n in H.HOWTO if n != name]
        self._head("其他「怎麼做」")
        for n in others:
            self._link(f"❔ {n}", lambda n=n: self.open(("howto", n)))

    def _page_flow(self, name):
        from .. import helptext as H
        self._lab(f"▶ 流程範本：{name}", fg=self.acc["text"], font=T.font(14, "bold"), pady=(0, 6))
        for k, (title, text, _a) in enumerate(H.FLOWS[name]):
            self._head(f"第 {k + 1} 步：{title}")
            self._lab(text)
        ttk.Button(self._pf, text="▶ 開始這個流程（小視窗會一步一步帶著做）", style="Accent.TButton",
                   command=lambda: (self.win.destroy(), FlowGuide(self.app, name))).pack(anchor="w", pady=12)

    # ---- v2.67.0：🗺 功能地圖、按鈕 / 參數在哪裡
    def _go_link(self, text, cmd, detail=""):
        """一行：藍字（點了帶過去）＋ 灰字的位置細節。"""
        row = tk.Frame(self._pf, bg=T.CARD)
        row.pack(anchor="w", fill="x", padx=(8, 0), pady=1)
        lk = tk.Label(row, text=text, bg=T.CARD, fg=self.acc["text"], cursor="hand2", font=T.font(10, "underline"),
                      anchor="w")
        lk.pack(side="left")
        lk.bind("<Button-1>", lambda e: cmd())
        if detail:
            d = tk.Label(row, text="　" + detail, bg=T.CARD, fg=T.MUTED, font=T.font(9), anchor="w", justify="left",
                         wraplength=T.px(420))
            d.pack(side="left", fill="x", expand=True)
            self._labels.append(d)
        return lk

    def _run_action(self, k):
        from .. import helptext as H
        code = H.ACTIONS[k][3]
        fn = action_map(self.app).get(code)
        if fn is None:
            return False
        try:
            fn()
        except Exception as e:
            self.app.status(f"沒辦法打開：{e}", "warn")
            return False
        return True

    def _page_map(self, _):
        """主視窗由上往下、由左往右：每一區有哪些功能、按鈕、設定；點了帶過去（參數會打開那一區、閃一下）。"""
        from .. import helptext as H
        app = self.app
        self._lab("🗺 功能地圖：每一區有什麼", fg=self.acc["text"], font=T.font(15, "bold"), pady=(0, 4))
        self._lab("照主視窗由上往下、由左往右排。藍字點了帶你過去（參數會打開收起來的那一區、閃一下）；"
                  "左邊的搜尋也找得到每個按鈕、參數，說明頁會寫它在哪一區。", fg=T.MUTED)
        by_region = {}
        for k, act in enumerate(H.ACTIONS):
            code, detail = H.split_where(act[4])
            by_region.setdefault(code, []).append((k, act[0], detail))
        self.map_regions = []                              # 測試用：畫出來的區
        for code, rname in H.REGIONS:
            if code == "left":
                self._head(rname)
                self.map_regions.append(code)
                for cat, lst in app.analyses.items():
                    group = None
                    for a in lst:
                        if a.group != group:
                            group = a.group
                            self._lab(f"{cat} · {group}", fg=T.MUTED, font=T.font(9, "bold"), pady=(4, 0), padx=(6, 0))
                        self._go_link(f"{a.icon} {a.title(app.probe)}",
                                      lambda n=a.name: (goto_feature(app, n), self.win.lift()))
            elif code == H.PARAM_REGION:
                self._head(rname)
                self.map_regions.append(code)
                cur = self._context_analysis()
                if cur is not None and cur.params:
                    from ..core.registry import by_section
                    self._lab(f"目前的功能「{cur.title(app.probe)}」的參數（照小標題分區；別的功能的參數在它自己的說明頁）",
                              fg=T.MUTED, font=T.font(9))
                    secs = {}
                    for prm in by_section(list(cur.params)):
                        secs.setdefault(prm.section or "（沒有小標題的）", []).append(prm)
                    for sec, prms in secs.items():
                        self._lab(f"▪ {sec}", font=T.font(9, "bold"), pady=(4, 0), padx=(6, 0))
                        for prm in prms:
                            self._go_link(prm.label, lambda n=cur.name, k=prm.key: (reveal_param(app, n, k),
                                                                                  self.win.lift()))
                for k, title, detail in by_region.get(code, []):
                    self._go_link(f"⚙ {title}", lambda k=k: self._run_action(k), detail)
            elif by_region.get(code):
                self._head(rname)
                self.map_regions.append(code)
                for k, title, detail in by_region[code]:
                    self._go_link(f"⚙ {title}", lambda k=k: self._run_action(k), detail)

    def _page_action(self, k):
        from .. import helptext as H
        title, desc, _kw, code, where = H.ACTIONS[k]
        self._lab(f"⚙ {title}", fg=self.acc["text"], font=T.font(14, "bold"), pady=(0, 4))
        self._head("在哪裡")
        self._lab(H.where_text(where))
        self._head("做什麼")
        self._lab(desc)
        if code in action_map(self.app):
            ttk.Button(self._pf, text="→ 打開", style="Accent.TButton",
                       command=lambda: self._run_action(k)).pack(anchor="w", pady=(8, 2))
        self._link("🗺 看功能地圖（每一區有什麼）", lambda: self.open(("map", None)))

    def _page_param(self, arg):
        from .. import helptext as H
        app = self.app
        label = next((p.label for lst in app.analyses.values() for a in lst for p in a.params if p.key == arg[1]
                      and a.name == arg[0]), arg[1])
        self._lab(f"· {label}", fg=self.acc["text"], font=T.font(14, "bold"), pady=(0, 4))
        self._head("在哪裡（有這個參數的功能）")
        for a in (x for lst in app.analyses.values() for x in lst):
            prm = next((p for p in a.params if p.label == label), None)
            if prm is None:
                continue
            self._go_link(f"{a.icon} {a.title(app.probe)}", lambda n=a.name, k=prm.key: (reveal_param(app, n, k),
                                                                                       self.win.lift()),
                          H.param_where(None, prm))
            tip = prm.tip or H.tip(a.name, prm.key)
            if tip:
                self._lab(tip, fg=T.MUTED, font=T.font(9), padx=(24, 0))

    def _page_feature(self, name):
        from .. import helptext as H
        app = self.app
        a = next(x for lst in app.analyses.values() for x in lst if x.name == name)
        f = H.feature(name) or {}
        self._lab(f"{a.icon} {a.title(app.probe)}", fg=self.acc["text"], font=T.font(14, "bold"), pady=(0, 2))
        if a.titles and len(set(a.titles.values())) > 1:
            self._lab("名稱依量測方式：" + "；".join(f"{k} 點 → {v}" for k, v in sorted(a.titles.items(), reverse=True)),
                      fg=T.MUTED, font=T.font(9))
        self._lab(f"{a.category} · {a.group}　適用：{a.modes_text}；{a.conditions_text}"
                  + ("" if a.multi else "　（一次分析一筆）"), fg=T.MUTED, font=T.font(9))
        ttk.Button(self._pf, text="→ 前往這個功能", style="Accent.TButton",
                   command=lambda: (goto_feature(app, name), self.win.lift())).pack(anchor="w", pady=(6, 2))
        self._link("🗺 功能地圖（每一區有什麼；參數照小標題分區，點了帶過去）", lambda: self.open(("map", None)))
        rel = H.related_howtos(a, 4)
        if rel:                                     # 這個功能常用到的「怎麼做」
            self._head("❔ 怎麼做（這個功能常用到的）")
            for n in rel:
                self._link(f"❔ {n}", lambda n=n: self.open(("howto", n)))
        if f:
            self._head("什麼時候用")
            self._lab(f["when"])
            self._head("要選的資料")
            self._lab(f["data"])
            self._head("步驟")
            for k, st in enumerate(f["steps"]):
                self._lab(f"{'①②③④⑤⑥'[k]} {st}", padx=(6, 0))
            self._head("怎麼看結果")
            self._lab(f["read"])
        self._head("示意圖（範例資料畫出來的樣子）")
        self._example(name)
        if f.get("faq"):
            self._head("常見問題")
            for q, ans in f["faq"]:
                self._lab(f"Q：{q}", font=T.font(10, "bold"), pady=(4, 0), padx=(6, 0))
                self._lab(f"A：{ans}", fg=T.MUTED, padx=(6, 0))
        if a.params:
            from ..core.registry import by_section
            self._head(f"參數說明（{len(a.params)} 個；在「中間下半：參數」，照小標題分區）")
            sec_prev = None
            for prm in by_section(list(a.params)):
                if prm.section != sec_prev:                # v2.67.0：照參數區的小標題分區（和畫面上一樣）
                    sec_prev = prm.section
                    self._lab(f"▪ {prm.section or '（沒有小標題的）'}", fg=self.acc["text"], font=T.font(9, "bold"),
                              pady=(6, 0), padx=(2, 0))
                tip = prm.tip or H.tip(name, prm.key)
                extra = f"　選項：{' / '.join(map(str, prm.choices))}" if prm.choices else f"　預設：{prm.default!r}"
                lk = self._link(f"• {prm.label}" + ("（逐筆）" if prm.per_item else ""),
                                lambda k=prm.key: (reveal_param(app, name, k), self.win.lift()))
                lk.pack_configure(padx=(6, 0), pady=(2, 0))
                lk.configure(font=T.font(10, "bold"))
                self._lab(f"{tip}{extra}", fg=T.MUTED, font=T.font(9), padx=(18, 0))
        flows = [n for n, steps in H.FLOWS.items() if any(st[2] == ("feature", name) for st in steps)]
        if flows:
            self._head("相關的流程範本")
            for n in flows:
                self._link(f"▶ {n}", lambda n=n: self.open(("flow", n)))

    def _example(self, name):
        from . import examples as EX
        holder = tk.Frame(self._pf, bg=T.CARD)
        holder.pack(anchor="w", pady=4)
        hit = EX.cached(name)
        if hit:
            self._show_img(holder, name, hit)
            return
        tk.Label(holder, text="（正在用範例資料畫示意圖…）", bg=T.CARD, fg=T.FAINT, font=T.font(9)).pack(anchor="w")
        import threading
        res = {}
        threading.Thread(target=lambda: res.setdefault("v", EX.render(name)), daemon=True).start()

        def poll(n=0):
            if not holder.winfo_exists():
                return
            if "v" in res:
                for w in holder.winfo_children():
                    w.destroy()
                if res["v"]:
                    self._show_img(holder, name, res["v"])
                else:
                    tk.Label(holder, text="（這個功能沒辦法用範例資料畫示意圖）", bg=T.CARD, fg=T.FAINT,
                             font=T.font(9)).pack(anchor="w")
                return
            if n < 200:
                holder.after(150, lambda: poll(n + 1))
        poll()

    def _show_img(self, holder, name, hit):
        try:
            img = tk.PhotoImage(master=self.win, file=hit[0])
        except Exception:
            return
        lab = tk.Label(holder, image=img, bg=T.CARD, relief="solid", borderwidth=1, cursor="hand2")
        lab.image = img
        lab.pack(anchor="w")
        lab.bind("<Button-1>", lambda e: self.app._show_example_large(name, hit[1]))
        tk.Label(holder, text="↑ 點圖看大圖", bg=T.CARD, fg=T.FAINT, font=T.font(8)).pack(anchor="w")
