"""▾ 工具 →「🧹 看大小再清（暫存、舊紀錄、舊備份）…」：先列出可以清的東西、各有幾個、多大，勾了再清。

超過 90 天的錯誤紀錄、舊版本備份預設不勾，並列出會刪哪些檔案，看過自己勾了才清（core/housekeep.py）。
算大小在背景做（app._bg），算好回主執行緒更新畫面。
"""
from __future__ import annotations
from ..core.quiet import swallowed as _swallowed

import os
import tkinter as tk
from tkinter import ttk

from ..core import housekeep as HK
from . import theme as T
from .widgets import ScrollFrame, Tooltip


class CleanupDialog(tk.Toplevel):
    def __init__(self, app, backup_dir=None, log_dir=None, tmp_root=None):
        super().__init__(app.root)
        from .launcher import TOOL_ROOT, log_dir as _log_dir
        self.app = app
        self.backup_dir = backup_dir or os.path.join(TOOL_ROOT, "_backup")
        self.log_dir = log_dir or _log_dir()
        self.tmp_root = tmp_root
        self.groups, self.vars, self.done_text, self.last = [], {}, "", None
        self.title("清理暫存")
        self.configure(bg=T.CARD, padx=12, pady=10)
        try:
            self.transient(app.root)
        except Exception:
            _swallowed()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry(f"{min(600, int(sw * 0.9))}x{min(460, int(sh * 0.85))}")
        self.minsize(380, 300)
        bot = tk.Frame(self, bg=T.CARD)                       # 按鈕先放最下面（視窗矮時不會被擠掉）
        bot.pack(side="bottom", fill="x", pady=(8, 0))
        self.msg = tk.Label(bot, text="算大小中…", bg=T.CARD, fg=T.MUTED, font=T.font(9), anchor="w",
                            justify="left", wraplength=T.px(500))
        self.msg.pack(side="top", fill="x", pady=(0, 6))
        self.msg.bind("<Configure>", lambda e: self.msg.configure(wraplength=max(e.width - 8, 200)))
        br = tk.Frame(bot, bg=T.CARD)
        br.pack(side="right")
        self.go_btn = ttk.Button(br, text="🧹 清掉勾的", style="Accent.TButton", command=self.clean)
        self.go_btn.pack(side="left", padx=3)
        Tooltip(self.go_btn, "刪掉勾的項目（舊紀錄只刪 90 天以前的段落；最新的備份一定留著）")
        b2 = ttk.Button(br, text="↻ 重新算", style="Small.TButton", command=self.rescan)
        b2.pack(side="left", padx=3)
        Tooltip(b2, "重新看一次有哪些可以清、多大")
        b3 = ttk.Button(br, text="關閉", style="Small.TButton", command=self.destroy)
        b3.pack(side="left", padx=3)
        Tooltip(b3, "不清，關掉這個視窗")
        self.go_btn.state(["disabled"])
        head = tk.Label(self, text="這些都可以放心刪。超過 90 天的錯誤紀錄、舊版本備份預設不勾，看過下面的清單再自己勾。"
                                   "設定、token、簽章私鑰、identity.json、jobs、結果檔不在這裡，不會被刪。",
                        bg=T.CARD, fg=T.MUTED, font=T.font(9), anchor="w", justify="left", wraplength=T.px(500))
        head.pack(fill="x")
        head.bind("<Configure>", lambda e: head.configure(wraplength=max(e.width - 8, 200)))
        sf = ScrollFrame(self, bg=T.CARD)                     # 視窗縮小時可以捲（不會被切掉）
        sf.pack(fill="both", expand=True, pady=(8, 0))
        self.body = sf.body
        self.bind("<Escape>", lambda e: self.destroy())
        self.rescan()

    # ------------------------------------------------------------------ 算（背景）
    def rescan(self):
        self.msg.configure(text="算大小中…")
        self.go_btn.state(["disabled"])
        args = (self.log_dir, self.backup_dir, self.tmp_root)
        self.app._bg(lambda: HK.scan(*args), lambda res, err: self.show(res or [], err))

    def show(self, groups, err=None):
        try:
            ex = self.winfo_exists()
            if ex is not None and not ex:                      # 視窗已經關了
                return
        except tk.TclError:
            return
        self.groups = groups
        for w in self.body.winfo_children():
            w.destroy()
        for g in groups:
            old = self.vars.get(g["key"])
            dflt = bool(g["n"]) and g.get("default", True)
            v = tk.BooleanVar(value=dflt if old is None else (old.get() and bool(g["n"])))
            self.vars[g["key"]] = v
            row = tk.Frame(self.body, bg=T.CARD)
            row.pack(fill="x", pady=(0, 8))
            cb = ttk.Checkbutton(row, text=f"{g['title']}　{g['n']} 個、{HK.human(g['bytes'])}", variable=v,
                                 command=self._update_msg)
            cb.pack(anchor="w")
            if not g["n"]:
                cb.state(["disabled"])
            tk.Label(row, text=g["why"], bg=T.CARD, fg=T.FAINT, font=T.font(8), anchor="w", justify="left",
                     wraplength=T.px(460)).pack(fill="x", padx=(22, 0))
            names = g.get("names") or []
            if names:
                more = f"\n…還有 {len(names) - 8} 個" if len(names) > 8 else ""
                tk.Label(row, text="會刪：\n" + "\n".join("‧ " + x for x in names[:8]) + more, bg=T.CARD, fg=T.MUTED,
                         font=T.font(8), anchor="w", justify="left", wraplength=T.px(460)).pack(fill="x", padx=(22, 0))
        if err:
            self.done_text = f"算的時候出錯：{err}"
        self._update_msg()

    def _picked(self):
        return [g for g in self.groups if g["n"] and self.vars.get(g["key"]) is not None and self.vars[g["key"]].get()]

    def _update_msg(self):
        pk = self._picked()
        pre = (self.done_text + "\n") if self.done_text else ""
        if not any(g["n"] for g in self.groups):
            self.msg.configure(text=pre + "沒有可以清的東西（都很乾淨）")
        else:
            b = sum(g["bytes"] for g in pk)
            self.msg.configure(text=pre + (f"勾的這些一共 {HK.human(b)}；按「🧹 清掉勾的」就刪掉。" if pk else "勾要清的項目"))
        self.go_btn.state(["!disabled"] if pk else ["disabled"])

    # ------------------------------------------------------------------ 清
    def clean(self):
        picked = self._picked()
        if not picked:
            return 0
        n, freed, failed = HK.delete_groups(picked)
        txt = f"清掉 {n} 個，空出 {HK.human(freed)}"
        if failed:
            txt += f"；{len(failed)} 個正在用，先留著（關掉其他視窗再試一次）"
        self.last = (n, freed, failed)
        self.done_text = "✓ " + txt
        self.app.status("🧹 " + txt, "warn" if failed else "ok")
        self.app._refresh_temp_count()
        self.rescan()
        return n


def open_dialog(app, **kw):
    d = getattr(app, "_cleanup_dlg", None)
    try:
        if d is not None and d.winfo_exists():
            d.lift()
            return d
    except tk.TclError:
        pass
    app._cleanup_dlg = CleanupDialog(app, **kw)
    return app._cleanup_dlg
