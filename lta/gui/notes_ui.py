"""「📝 分析筆記」視窗：每個資料庫各自一份筆記（自己寫的、AI 寫的建議），也存成 Markdown 檔放在資料庫旁邊。"""
import time
import tkinter as tk
from tkinter import messagebox, ttk

from . import theme as T
from .widgets import Tooltip, scroll_dialog


class NotesDialog:
    def __init__(self, app):
        self.app = app
        old = getattr(app, "_notes_win", None)
        try:
            if old is not None and old.win.winfo_exists():
                old.win.deiconify()
                old.win.lift()
                self.win = None
                return
        except tk.TclError:
            pass
        app._notes_win = self
        win = tk.Toplevel(app.root)
        self.win = win
        win.title("📝 分析筆記")
        win.configure(bg=T.CARD)
        try:
            win.transient(app.root)
        except tk.TclError:
            pass
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda e: self.close())
        win.bind("<Control-z>", lambda e: app.undo(e))
        win.bind("<Control-y>", lambda e: app.redo(e))
        # 寫筆記的地方固定在最下面（清單再長都看得到）
        bot = tk.Frame(win, bg=T.CARD, padx=14, pady=10)
        bot.pack(side="bottom", fill="x")
        tk.Frame(win, bg=T.BORDER, height=1).pack(side="bottom", fill="x")
        tk.Label(bot, text="新增筆記（會記下目前的功能、選取的 run 和資料處理）", bg=T.CARD, fg=T.MUTED,
                 font=T.font(9)).pack(anchor="w")
        self.entry = tk.Text(bot, height=3, font=T.font(10), bg=T.TEXT_BG, fg=T.TEXT, bd=0, wrap="word",
                             highlightthickness=1, highlightbackground=T.BORDER, padx=6, pady=4)
        self.entry.pack(fill="x", pady=(2, 6))
        row = tk.Frame(bot, bg=T.CARD)
        row.pack(fill="x")
        self.fig_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text="附上目前的圖", variable=self.fig_var).pack(side="left")
        ttk.Button(row, text="關閉", style="Small.TButton", command=self.close).pack(side="right")
        ttk.Button(row, text="開啟 Markdown 檔", style="Small.TButton",
                   command=self._open_md).pack(side="right", padx=4)
        ttk.Button(row, text="＋ 加入", style="Accent.TButton", command=self._add).pack(side="right")
        self.sf = scroll_dialog(win)
        self.refresh()
        self.sf.fit(min_w=T.px(640))
        try:
            h = min(int(win.winfo_screenheight() * 0.8), T.px(640))
            win.geometry(f"{max(win.winfo_width(), T.px(640))}x{h}")
        except (tk.TclError, TypeError, ValueError):
            pass

    def close(self):
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        self.app._notes_win = None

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
        notes = list(app._notes)
        name = app.db.name if app.db else "（沒有開啟資料庫）"
        tk.Label(body, text=f"{name}：{len(notes)} 則筆記（新的在上面）", bg=T.CARD, fg=T.TEXT,
                 font=T.font(10, "bold"), anchor="w").pack(fill="x", padx=14, pady=(12, 2))
        tk.Label(body, text="AI 連線時，AI 給的分析建議也可以寫進這裡（🤖）。筆記存在樣品資料夾的 01 Figure\\gui，"
                            "也會寫成一個 Markdown 檔，跟著資料庫走。Ctrl+Z 可以復原新增 / 刪除。",
                 bg=T.CARD, fg=T.MUTED, font=T.font(8), anchor="w", justify="left",
                 wraplength=T.px(600)).pack(fill="x", padx=14, pady=(0, 8))
        if not notes:
            tk.Label(body, text="還沒有筆記。", bg=T.CARD, fg=T.FAINT, font=T.font(9)).pack(anchor="w", padx=14)
        for n in reversed(notes):
            ai = n.get("author") == "AI"
            bg = T.ACCENTS["2D"]["soft"] if ai else T.SUBTLE
            fr = tk.Frame(body, bg=bg, highlightthickness=1, highlightbackground=T.BORDER, padx=10, pady=6)
            fr.pack(fill="x", padx=14, pady=3)
            head = tk.Frame(fr, bg=bg)
            head.pack(fill="x")
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(n.get("t", 0)))
            who = "🤖 AI" + (f"（{n['source']}）" if n.get("source") else "") if ai else "✎ 我"
            ctx = " · ".join(x for x in (n.get("analysis"), ("run " + ", ".join(map(str, n["runs"][:8])) +
                                                               ("…" if len(n["runs"]) > 8 else "")) if n.get("runs") else "",
                                        ("🧪 " + n["pipeline"]) if n.get("pipeline") else "") if x)
            tk.Label(head, text=f"{when}　{who}", bg=bg, fg=T.TEXT, font=T.font(9, "bold")).pack(side="left")
            b = ttk.Button(head, text="刪除", style="Small.TButton", command=lambda i=n["id"]: self._delete(i))
            b.pack(side="right")
            if n.get("title"):
                tk.Label(fr, text=n["title"], bg=bg, fg=T.TEXT, font=T.font(10, "bold"), anchor="w", justify="left",
                         wraplength=T.px(580)).pack(fill="x", pady=(2, 0))
            if ctx:
                tk.Label(fr, text=ctx, bg=bg, fg=T.MUTED, font=T.font(8), anchor="w", justify="left",
                         wraplength=T.px(580)).pack(fill="x")
            txt = tk.Text(fr, font=T.font(9), bg=bg, fg=T.TEXT, bd=0, wrap="word", highlightthickness=0,
                          height=min(max(n.get("text", "").count("\n") + 1 + len(n.get("text", "")) // 70, 1), 14))
            txt.insert("1.0", n.get("text", ""))
            txt.configure(state="disabled")                 # 可以選取、複製，不能直接改
            txt.pack(fill="x", pady=(2, 0))
            if n.get("image"):
                lk = tk.Label(fr, text=f"🖼 附圖：{n['image']}", bg=bg, fg=T.ACCENTS["1D"]["text"], cursor="hand2",
                              font=T.font(8, "underline"), anchor="w")
                lk.pack(fill="x")
                lk.bind("<Button-1>", lambda e, p=n["image"]: app._open_path(app._note_path(p)))

    def _add(self):
        text = self.entry.get("1.0", "end").strip()
        if not text:
            self.app.status("筆記是空的", "warn")
            return
        if not self.app.db:
            messagebox.showinfo("分析筆記", "請先開啟資料庫", parent=self.win)
            return
        self.app.add_note(text, author="我", attach_figure=bool(self.fig_var.get()))
        self.entry.delete("1.0", "end")

    def _delete(self, nid):
        if messagebox.askyesno("分析筆記", "刪除這則筆記？（Ctrl+Z 可以復原）", parent=self.win):
            self.app.delete_note(nid)

    def _open_md(self):
        p = self.app._notes_md_path()
        if p:
            self.app._write_notes_md()
            self.app._open_path(p)
