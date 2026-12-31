"""兩個小視窗：

  · 最近的訊息：狀態列的提示一閃就被下一則蓋掉，這裡可以回頭看（點狀態列的文字打開）
  · 快捷鍵速查表：按 ? 打開（參考 InSpectra Gadget 的 cheat sheet），所有滑鼠 / 鍵盤操作集中在一張
"""
from ..core.quiet import swallowed as _swallowed
import time
import tkinter as tk
from tkinter import ttk

from . import theme as T

SHORTCUTS = [
    ("整體", [
        ("Ctrl + K", "找功能、設定、說明（打「我想要…」也可以）"),
        ("F1", "說明中心"),
        ("F5", "重新整理（重新讀資料庫）"),
        ("F11 / 圖的空白處點兩下", "專注模式：圖放到最大；Esc 回來"),
        ("C", "2D 色圖 + 點擊切線：收起 / 顯示切線圖（色圖放大）"),
        ("P（滑鼠在曲線或色圖上）", "釘住讀值；釘兩個點看 ΔX、ΔY、斜率。滑鼠移開圖再按 P 清掉"),
        ("在色條上拖", "調色階：上半段 = 上限、下半段 = 下限（放開後色階範圍變手動，Ctrl+Z 復原）"),
        ("滑鼠移到圖例的某一項", "那條線加粗，看得出是哪一條"),
        ("← / →（2D 色圖有切線時）", "選取的切線移到隔壁的掃描位置；Shift 一次五格"),
        ("↑ / ↓（在數字輸入框裡）", "數字調最後一位數；Shift + ↑ / ↓ 一次十格"),
        ("Ctrl + Z / Ctrl + Y", "復原 / 重做（設定、⭐ / ✗、筆記、資料處理、圖上的範圍與排除點）"),
        ("?", "這張速查表"),
    ]),
    ("資料清單", [
        ("↑ / ↓", "上一筆 / 下一筆並重畫（選了好幾筆時整組一起移動）"),
        ("PgUp / PgDn、Home / End", "一次 10 筆、第一筆 / 最後一筆"),
        ("Shift + ↑ / ↓", "一筆一筆連著選，往回按就少選；Shift + PgUp / PgDn 一次 10 筆、Shift + Home / End 到頭到尾"),
        ("Ctrl + ↑ / ↓", "已經選的都留著，再加上一筆 / 下一筆"),
        ("空白鍵", "現在這一筆（有細框的）拿掉，再按一次加回來：中間有不要的就這樣跳過"),
        ("S / X", "選取的 run 標 ⭐ / 打 ✗（再按一次清除）；或點最左邊那格"),
        ("Ctrl + A", "全選"),
        ("右鍵", "顏色、⭐ / ✗ 選單"),
        ("參數上按右鍵", "📌 釘到常用（永遠在最上面）、收進進階設定、恢復預設值"),
    ]),
    ("圖", [
        ("Ctrl + 滾輪", "以滑鼠位置為中心放大縮小"),
        ("Ctrl + S", "存圖（大小在「⚙ 存圖設定」）"),
        ("Ctrl + C / Ctrl + Shift + C", "複製圖（PNG / 向量圖）到 PowerPoint、Word"),
        ("點兩下標題、軸標籤、圖例", "直接改名"),
        ("點圖例的一項", "隱藏 / 顯示那條線；拖曳圖例可以移動"),
        ("Shift + 拖曳", "電阻、TLM、背景相減：在圖上選擬合範圍（Shift + 右鍵清除）"),
        ("點一下資料點", "Ic vs T、R vs T：排除 / 放回（空心 = 排除）"),
        ("📌", "把目前的圖釘到下面的比較列（改參數前後並排看）"),
        ("圖上方的結果卡", "點一下複製數值；右鍵複製「名稱 = 數值」"),
    ]),
    ("2D 色圖", [
        ("左鍵點色圖", "加一條切線（右邊畫那個位置的曲線）"),
        ("在切線上按住拖曳", "移動切線；右鍵刪除那一條；Delete 刪除選取的；空白處右鍵全部清除"),
        ("Ctrl + 拖曳", "任意方向的線：量斜率 y = m·x + t（✂ 切線 → 斜率清單）"),
        ("色條上點兩下", "🎚 色階：直方圖、拖曳上下限、gamma"),
        ("✂ 切線", "一次產生一組切線、複製 / 貼上切線位置"),
        ("切換電流：拖曳門檻虛線", "即時重算全部的 Ic，放開後存成參數"),
    ]),
]


def _toplevel(app, title, attr):
    old = getattr(app, attr, None)
    try:
        if old is not None and old.winfo_exists():
            old.destroy()
    except tk.TclError:
        pass
    win = tk.Toplevel(app.root)
    win.title(title)
    win.configure(bg=T.CARD)
    try:
        win.transient(app.root)
    except tk.TclError:
        pass
    win.bind("<Escape>", lambda e=None: win.destroy())
    setattr(app, attr, win)
    return win


def show_shortcuts(app):
    win = _toplevel(app, "⌨ 快捷鍵與滑鼠操作（按 ? 打開，Esc 關閉）", "_keys_win")
    from .widgets import scroll_dialog
    sf = scroll_dialog(win)
    body = sf.body
    pad = T.px(14)
    cols = tk.Frame(body, bg=T.CARD)
    cols.pack(fill="both", expand=True, padx=pad, pady=pad)
    acc = T.ACCENTS.get(getattr(app, "category", "1D"), T.ACCENTS["1D"])
    whats = []
    for k, (group, rows) in enumerate(SHORTCUTS):
        box = tk.Frame(cols, bg=T.CARD)
        box.grid(row=k // 2, column=k % 2, sticky="nw", padx=(0, pad), pady=(0, pad))
        tk.Label(box, text=group, bg=T.CARD, fg=acc["text"], font=T.font(11, "bold")).pack(anchor="w", pady=(0, 4))
        for key, what in rows:
            r = tk.Frame(box, bg=T.CARD)
            r.pack(fill="x", pady=1)
            tk.Label(r, text=key, bg=T.SUBTLE, fg=T.TEXT, font=T.font(9, "bold"), padx=6, pady=1,
                     width=22, anchor="w").pack(side="left")
            lab = tk.Label(r, text=what, bg=T.CARD, fg=T.TEXT, font=T.font(9), anchor="w", justify="left", wraplength=T.px(300))
            lab.pack(side="left", padx=(8, 0))
            whats.append(lab)
    ttk.Button(body, text="關閉", style="Small.TButton", command=win.destroy).pack(anchor="e", padx=pad, pady=(0, pad))
    win.update_idletasks()
    over = body.winfo_reqwidth() + sf.sb.winfo_reqwidth() + 6 - int(win.winfo_screenwidth() * 0.88)
    if over > 0:                                         # 小螢幕：說明換窄一點的欄，右邊才不會被切掉（v2.166.0）
        for lab in whats:
            lab.configure(wraplength=max(T.px(300) - over // 2 - 4, T.px(140)))
    sf.fit(min_w=T.px(820))
    return win


def show_messages(app):
    win = _toplevel(app, "💬 最近的訊息（狀態列）", "_msg_win")
    pad = T.px(10)
    tk.Label(win, text="狀態列的提示會被下一則蓋掉，這裡列出最近 80 則（最新的在最上面）。", bg=T.CARD, fg=T.MUTED,
             font=T.font(9)).pack(anchor="w", padx=pad, pady=(pad, 4))
    tree = ttk.Treeview(win, columns=("t", "msg"), show="headings", height=16)
    tree.heading("t", text="時間")
    tree.heading("msg", text="訊息")
    tree.column("t", width=T.px(70), anchor="w", stretch=False)
    tree.column("msg", width=T.px(640), anchor="w")
    for kind, col in (("error", T.ERROR), ("warn", T.WARNING), ("ok", T.SUCCESS)):
        tree.tag_configure(kind, foreground=col)
    for t, msg, kind in reversed(getattr(app, "_status_log", [])):
        tree.insert("", "end", values=(time.strftime("%H:%M:%S", time.localtime(t)), msg), tags=(kind,))
    tree.pack(fill="both", expand=True, padx=pad)

    def copy():
        rows = [f"{time.strftime('%H:%M:%S', time.localtime(t))}\t{m}" for t, m, _k in getattr(app, "_status_log", [])]
        app.root.clipboard_clear()
        app.root.clipboard_append("\n".join(rows))
    bar = tk.Frame(win, bg=T.CARD)
    bar.pack(fill="x", padx=pad, pady=pad)
    ttk.Button(bar, text="⧉ 全部複製", style="Small.TButton", command=copy).pack(side="left")
    ttk.Button(bar, text="關閉", style="Small.TButton", command=win.destroy).pack(side="right")
    try:
        win.update_idletasks()
        x = app.root.winfo_rootx() + T.px(40)
        y = app.root.winfo_rooty() + app.root.winfo_height() - win.winfo_reqheight() - T.px(60)
        win.geometry(f"+{max(x, 0)}+{max(y, 0)}")
    except Exception:
        _swallowed()
    return win
