"""「🤖 AI 連線」視窗：開 / 關、權限、怎麼接上 Claude、AI 做過的動作。"""
import json
import time
import tkinter as tk
from tkinter import messagebox, ttk

from . import theme as T
from .widgets import Tooltip, scroll_dialog
from ..ai import PERM_LABELS, PERMS, is_owner

CONSENT = ("開啟後，你電腦上的 AI 程式（例如 Claude Desktop、Claude Code）可以透過 MCP 連到這個軟體：\n\n"
           "• 看得到：軟體畫面截圖、目前的圖、設定與參數、資料清單（run 名稱、溫度）、文字結果與數據表。\n"
           "  這些內容會送到你使用的 AI 服務（例如 Anthropic），和你在對話裡貼上去一樣。\n"
           "• 有修改權限時（只有擁有者的電腦能開）：可以選 run、換功能、改參數、資料處理、重畫、存圖到資料庫旁的 01 Figure\\gui。\n"
           "  不能刪檔、不能執行程式；所有修改都可以 Ctrl+Z 復原。\n"
           "• 只接受這台電腦本機的連線（127.0.0.1）＋ 每次開啟產生的新金鑰；按「中斷」或關掉軟體就停止。\n\n"
           "要開啟 AI 連線嗎？")


class AIPanel:
    def __init__(self, app):
        self.app = app
        old = getattr(app, "_ai_win", None)
        try:
            if old is not None and old.win.winfo_exists():
                old.win.deiconify()
                old.win.lift()
                self.win = None
                return
        except tk.TclError:
            pass
        app._ai_win = self
        win = tk.Toplevel(app.root)
        self.win = win
        win.title("🤖 AI 連線（MCP）")
        win.configure(bg=T.CARD)
        try:
            win.transient(app.root)
        except tk.TclError:
            pass
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda e: self.close())
        self.sf = scroll_dialog(win)
        self.refresh()
        self.sf.fit(min_w=T.px(680))

    def close(self):
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        self.app._ai_win = None

    def refresh(self):
        if self.win is None:
            return
        try:
            if not self.win.winfo_exists():
                return
        except tk.TclError:
            return
        body = self.sf.body
        for w in body.winfo_children():
            w.destroy()
        app = self.app
        on = app._ai is not None
        acc = T.ACCENTS["1D"]
        pad = dict(padx=16)

        def lab(text, fg=None, font=None, pady=(0, 4), master=None):
            w = tk.Label(master or body, text=text, bg=T.CARD, fg=fg or T.TEXT, font=font or T.font(9),
                         justify="left", anchor="w", wraplength=T.px(640))
            w.pack(fill="x", pady=pady, **({} if master else pad))
            return w
        lab("讓 Claude 等 AI 看得到這個軟體的畫面與設定，並在你允許時幫你操作（選 run、改參數、重畫、存圖），給你建議。",
            font=T.font(10, "bold"), pady=(14, 4))
        lab("使用業界標準的 MCP（Model Context Protocol）：Claude Desktop、Claude Code 和其他支援 MCP 的 AI 都能用。"
            "預設關閉；只在本機連線，不會把資料傳到其他地方（除了你正在用的 AI 服務本身）。", fg=T.MUTED)

        # ---- 開關
        row = tk.Frame(body, bg=T.CARD)
        row.pack(fill="x", pady=(8, 4), **pad)
        dot = tk.Label(row, text="●", bg=T.CARD, fg=T.SUCCESS if on else T.FAINT, font=T.font(12))
        dot.pack(side="left")
        if on:
            seen = app._ai.last_seen
            ago = f"，最近一次 AI 動作 {time.strftime('%H:%M:%S', time.localtime(seen))}" if seen else "，等待 AI 連線…"
            st = f"已開啟（{PERM_LABELS[app._ai_perm]}）{ago}"
        else:
            st = "關閉"
        tk.Label(row, text=f"AI 連線：{st}", bg=T.CARD, fg=T.TEXT, font=T.font(10, "bold")).pack(side="left", padx=(4, 12))
        if on:
            ttk.Button(row, text="■ 中斷", style="Small.TButton", command=self._stop).pack(side="right")
        else:
            ttk.Button(row, text="▶ 開啟 AI 連線", style="Accent.TButton", command=self._start).pack(side="right")

        if getattr(app, "_offline", False):
            from ..core import netstate as NS
            lab(f"🌐 {NS.OFFLINE_MSG}：本機的 AI 連線是好的，但 Claude 等 AI 服務要網路才能回答。"
                "網路回來後軟體會自己發現，不用重開、也不用重新連線。", fg=T.WARNING, pady=(0, 4))

        # ---- 權限
        pf = tk.Frame(body, bg=T.SUBTLE, highlightthickness=1, highlightbackground=T.BORDER, padx=10, pady=6)
        pf.pack(fill="x", pady=(6, 6), **pad)
        tk.Label(pf, text="AI 可以做什麼", bg=T.SUBTLE, fg=T.TEXT, font=T.font(9, "bold")).pack(anchor="w")
        self.perm_var = tk.StringVar(value=app._ai_perm)
        tips = {"read": "看畫面、讀設定與結果、給建議；不能改任何東西",
                "ask": "AI 要修改時，軟體會跳出視窗問你，按「允許」才會做",
                "write": "AI 直接操作（狀態列會顯示它做了什麼，可以 Ctrl+Z 復原）"}
        owner = is_owner()
        for k in PERMS:
            r = tk.Radiobutton(pf, text=f"{PERM_LABELS[k]}　— {tips[k]}", value=k, variable=self.perm_var, bg=T.SUBTLE, fg=T.TEXT, selectcolor=T.CARD,
                               activebackground=T.SUBTLE, activeforeground=T.TEXT, disabledforeground=T.FAINT, font=T.font(10), bd=0, highlightthickness=0,
                               command=lambda: app.set_ai_perm(self.perm_var.get()))      # tk 的：底色跟著這一塊（ttk 的後面會多一條白底；v2.166.0）
            r.pack(anchor="w", pady=1)
            if k != "read" and not owner:
                r.configure(state="disabled")
        note = ("這台是擁有者的電腦（有發佈私鑰）：可以開放修改，AI 也能讀 GitHub 測試（CI）結果和錯誤紀錄來找問題。"
                "發佈更新還是只有你自己雙擊 收更新.bat 才能做，AI 不能發佈。" if owner else
                "這台不是軟體擁有者的電腦：AI 只能看畫面、讀你的資料和設定，用來回答問題、給建議，"
                "不能修改任何東西（設定和軟體都不能）。")
        tk.Label(pf, text=note, bg=T.SUBTLE, fg=T.MUTED, font=T.font(8), justify="left", anchor="w",
                 wraplength=T.px(620)).pack(fill="x", pady=(4, 0))

        # ---- 接上 Claude
        lab("怎麼接上 AI", font=T.font(10, "bold"), pady=(10, 2))
        from ..ai import mcp_server as MS
        f1 = tk.Frame(body, bg=T.CARD)
        f1.pack(fill="x", **pad)
        tk.Label(f1, text="Claude Desktop：", bg=T.CARD, fg=T.TEXT, font=T.font(9, "bold")).pack(side="left")
        b = ttk.Button(f1, text="加到 Claude Desktop 設定", style="Small.TButton", command=self._add_desktop)
        b.pack(side="left", padx=(4, 4))
        Tooltip(b, f"在 {MS.desktop_config_path()} 加上這個軟體（原本的設定會保留，舊檔另存成 .bak）；"
                   "加完要把 Claude Desktop 完全關掉再打開")
        ttk.Button(f1, text="複製設定 JSON", style="Small.TButton",
                   command=lambda: self._copy(json.dumps({"mcpServers": {"lowtemp-analysis": MS.desktop_entry()}},
                                                         ensure_ascii=False, indent=2), "設定 JSON")).pack(side="left")
        lab("加完後重新打開 Claude Desktop，對話框的工具（🔨）裡會出現「lowtemp-analysis」，就可以說"
            "「看一下我的軟體現在的圖，給我建議」。", fg=T.MUTED, pady=(2, 6))
        f2 = tk.Frame(body, bg=T.CARD)
        f2.pack(fill="x", **pad)
        tk.Label(f2, text="Claude Code：", bg=T.CARD, fg=T.TEXT, font=T.font(9, "bold")).pack(side="left")
        cmd = MS.claude_code_command()
        ttk.Button(f2, text="複製指令", style="Small.TButton", command=lambda: self._copy(cmd, "指令")).pack(side="left", padx=4)
        e = tk.Text(body, height=2, font=(T.MONO_FAMILY, 9), bg=T.TEXT_BG, fg=T.TEXT, bd=0, wrap="char",
                    highlightthickness=1, highlightbackground=T.BORDER)
        e.insert("1.0", cmd)
        e.configure(state="disabled")
        e.pack(fill="x", pady=(2, 6), **pad)
        exe, args, env = MS.server_command()
        lab(f"其他支援 MCP 的 AI：用 stdio 啟動「{exe} {' '.join(args)}」，環境變數 PYTHONPATH={env['PYTHONPATH']}。"
            "軟體要開著、而且這裡要是「已開啟」。", fg=T.MUTED, font=T.font(8))

        # ---- 紀錄
        lab("AI 做過的動作（這次開啟以來）", font=T.font(10, "bold"), pady=(10, 2))
        log = tk.Text(body, height=8, font=(T.MONO_FAMILY, 9), bg=T.TEXT_BG, fg=T.TEXT, bd=0, wrap="none",
                      highlightthickness=1, highlightbackground=T.BORDER)
        lines = [f"{time.strftime('%H:%M:%S', time.localtime(t))}  {k:<6} {d}  → {r}"
                 for t, k, d, r in app._ai_log[-60:]] or ["（還沒有）"]
        log.insert("1.0", "\n".join(lines))
        log.configure(state="disabled")
        log.see("end")
        log.pack(fill="x", pady=(0, 6), **pad)
        # ---- 效能紀錄
        from .perflog import summarize
        try:
            summ = summarize(app.perf.load())
        except Exception:
            summ = {"slowest": [], "stalls": [], "total_entries": 0}
        lab("效能紀錄（只存在這台電腦，AI 連線可以讀來找卡頓）", font=T.font(10, "bold"), pady=(10, 2))
        pr = tk.Frame(body, bg=T.CARD)
        pr.pack(fill="x", **pad)
        top = summ["slowest"][:3]
        txt = f"{summ['total_entries']} 筆紀錄；畫面卡住 {len(summ['stalls'])} 次"
        if top:
            from .perf_ui import what
            txt += "；最常慢的：" + "、".join(f"{what(r)}（{r['median_s']:.2f} s × {r['count']}）"
                                          for r in top)
        tk.Label(pr, text=txt, bg=T.CARD, fg=T.MUTED, font=T.font(9), justify="left", anchor="w",
                 wraplength=T.px(540)).pack(side="left", fill="x", expand=True)
        ttk.Button(pr, text="清除", style="Small.TButton",
                   command=lambda: (app.perf.clear(), self.refresh())).pack(side="right")
        bot = tk.Frame(body, bg=T.CARD)
        bot.pack(fill="x", pady=(4, 14), **pad)
        ttk.Button(bot, text="關閉", style="Small.TButton", command=self.close).pack(side="right")
        ttk.Button(bot, text="⟳ 更新", style="Small.TButton", command=self.refresh).pack(side="right", padx=4)

    # ------------------------------------------------------------------
    def _start(self):
        if not self.app.gui_settings.get("ai_consent"):
            if not messagebox.askyesno("開啟 AI 連線", CONSENT, parent=self.win):
                return
            self.app.gui_settings["ai_consent"] = True
        self.app.start_ai()
        self.refresh()

    def _stop(self):
        self.app.stop_ai()
        self.refresh()

    def _copy(self, text, what):
        try:
            self.app.root.clipboard_clear()
            self.app.root.clipboard_append(text)
            self.app.status(f"已複製{what}到剪貼簿", "ok")
        except tk.TclError:
            pass

    def _add_desktop(self, running=None):
        from ..ai import mcp_server as MS
        from ..core import mcpconfig as MC
        path = MS.desktop_config_path()
        # v2.53.0：Claude Desktop 開著的時候會把整份設定存回去、蓋掉剛加的（2026-12-14 Yeep Hub 就是這樣）→ 先請你結束它
        running = MC.claude_running() if running is None else running
        if running:
            if not messagebox.askokcancel("加到 Claude Desktop",
                                          "Claude Desktop 現在開著。它開著的時候會把設定存回去，剛加進去的會被蓋掉。\n\n"
                                          "請先完全結束 Claude Desktop：\n" + MC.quit_hint() +
                                          "\n\n結束之後按「確定」；開著的其實是 Claude Code（終端機）的話，也可以直接按「確定」。",
                                          parent=self.win):
                return
        elif not messagebox.askyesno("加到 Claude Desktop",
                                     f"要在 Claude Desktop 的設定檔加上這個軟體嗎？\n\n{path}\n\n"
                                     "原本的設定會保留，舊檔另存成 .bak。加完再打開 Claude Desktop。",
                                     parent=self.win):
            return
        try:
            p = MS.add_to_desktop_config()
        except Exception as e:
            messagebox.showerror("加到 Claude Desktop", f"沒辦法寫入設定檔：{e}\n\n可以改用「複製設定 JSON」手動貼上。",
                                 parent=self.win)
            return
        self.app.status(f"已加到 Claude Desktop 設定，也再讀了一次確認在裡面 ✓：{p}（打開 Claude Desktop 生效）", "ok")
        if self.app._ai is None and messagebox.askyesno("AI 連線", "AI 連線目前是關的，要現在開啟嗎？", parent=self.win):
            self._start()
            return
        self.refresh()


def confirm(app, name, args):
    """「每次先問我」：AI 要修改時跳出的確認視窗。回傳 True = 允許。"""
    from ..ai.tools import describe_call
    if getattr(app, "_ai_allow_session", False):
        return True
    win = tk.Toplevel(app.root)
    win.title("🤖 AI 想要修改")
    win.configure(bg=T.CARD)
    try:
        win.transient(app.root)
        win.attributes("-topmost", True)
    except tk.TclError:
        pass
    ans = {"v": False}
    tk.Label(win, text="AI 想要做：", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(anchor="w", padx=16, pady=(14, 2))
    tk.Label(win, text=describe_call(name, args), bg=T.CARD, fg=T.TEXT, font=T.font(11, "bold"), justify="left",
             wraplength=T.px(460)).pack(anchor="w", padx=16)
    tk.Label(win, text="允許後可以 Ctrl+Z 復原。", bg=T.CARD, fg=T.FAINT, font=T.font(8)).pack(anchor="w", padx=16, pady=(4, 8))
    row = tk.Frame(win, bg=T.CARD)
    row.pack(fill="x", padx=16, pady=(0, 14))

    def done(v, session=False):
        ans["v"] = v
        if session:
            app._ai_allow_session = True
        win.destroy()
    ttk.Button(row, text="拒絕", style="Small.TButton", command=lambda: done(False)).pack(side="right")
    ttk.Button(row, text="這次連線都允許", style="Small.TButton", command=lambda: done(True, True)).pack(side="right", padx=4)
    ttk.Button(row, text="允許", style="Accent.TButton", command=lambda: done(True)).pack(side="right")
    win.protocol("WM_DELETE_WINDOW", lambda: done(False))
    win.bind("<Escape>", lambda e: done(False))
    try:
        win.update_idletasks()
        x = app.root.winfo_rootx() + (app.root.winfo_width() - win.winfo_reqwidth()) // 2
        y = app.root.winfo_rooty() + app.root.winfo_height() // 3
        win.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        win.lift()
        win.focus_force()
        win.grab_set()
    except tk.TclError:
        pass
    app.root.wait_window(win)
    return ans["v"]
