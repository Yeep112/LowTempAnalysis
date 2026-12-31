"""📜 複製成 Python 程式碼（v2.77.0）：收集介面上這張圖的狀態 → core/codegen.snippet() → 視窗顯示、複製到剪貼簿。"""
from __future__ import annotations

import time
import tkinter as tk
from tkinter import ttk

from . import theme as T
from .widgets import Tooltip


def state(app):
    """目前這張圖的狀態（給 core.codegen.snippet）；還沒畫圖 → None。"""
    from .. import api, __version__
    from ..core import pipeline as PL
    from ..core.registry import defaults_for
    from ..batch.runner import TOOL_ROOT
    a = app.current.get(app.category)
    items = list(getattr(app, "last_items", None) or [])
    if a is None or not items or getattr(app, "result", None) is None or app.db is None:
        return None
    from ..core.codegen import changed_params
    try:
        params = app._params()
    except Exception:
        params = {}
    try:
        defaults = defaults_for(a, items)
    except Exception:
        defaults = {}
    guids = [str(getattr(it.info, "guid", "") or "") for it in items]
    st = dict(tool_root=TOOL_ROOT, db=app.db.path, analysis=a.name, version=__version__,
              when=time.strftime("%Y-%m-%d %H:%M"),
              note=f"{app.db.name}：{len(items)} 筆" + (f"，量測通道 {app._view.get('channel')}" if app._view.get("channel") else ""),
              runs=[it.run_id for it in items],
              guids=guids if all(guids) else None,
              params=changed_params(params, defaults),
              pipeline=app.steps_now(),
              channel=str((getattr(app, "_view", None) or {}).get("channel") or ""),
              labels=[it.label for it in items],
              colors=[api.to_hex(it.color) for it in items],
              figsize=[float(x) for x in app.fig.get_size_inches()],
              view=_colors(app, api.describe_view(app.fig)))
    if app.fig_lang() == "en":
        st["lang"] = "en"
    sup = getattr(app.fig, "_suptitle", None)
    if sup is not None and sup.get_text():
        st["suptitle"] = sup.get_text()
    style = getattr(app, "plot_style", None) or {}
    keep = ("grid", "xlabel", "ylabel", "cbar", "ticks", "legend", "title")
    st["style"] = {k: style[k] for k in keep if k in style}
    return st


def _colors(app, view):
    """自己調過的色階、「看弱的結構」也帶上（v2.205.0：以前貼進 Jupyter 顏色和畫面上不一樣）；沒動過的照自動的，換 run 才不會用到這一筆的範圍。"""
    from ..api import main_axes
    from ..core.colornorm import color_meshes
    axes, weak = main_axes(app.fig), app.weak_on() and not app._log_on()
    for k, m in enumerate(color_meshes(app.fig)):
        g = float(getattr(m.norm, "gamma", 1.0) or 1.0)
        if m.axes in axes and (app.clim_override(k) or weak and abs(g - 1.0) > 1e-3):
            view[axes.index(m.axes)]["clim"] = [float(x) for x in m.get_clim()] + ([round(g, 3)] if abs(g - 1.0) > 1e-3 else [])
    return view


def text(app):
    from ..core.codegen import snippet
    st = state(app)
    return snippet(st) if st else ""


def show(app):
    """視窗：程式碼（可以選、可以改）＋「複製」。同時先複製到剪貼簿。回傳程式碼。"""
    code = text(app)
    if not code:
        app.status("先畫一張圖，再複製成 Python 程式碼", "warn")
        return ""
    return show_code(app, code)


def show_code(app, code, title="📜 這張圖的 Python 程式碼", head_text=None, file_name="lta_figure.py",
              copied="📜 已複製 Python 程式碼：貼進 Jupyter（Ctrl+V）就能畫出一樣的圖"):
    app.copy_text(code, copied)
    old = getattr(app, "_code_win", None)
    try:
        if old is not None and old.winfo_exists():
            old.destroy()
    except tk.TclError:
        pass
    acc = T.ACCENTS[app.category]
    win = tk.Toplevel(app.root)
    app._code_win = win
    win.title(title)
    win.configure(bg=T.CARD)
    try:
        win.transient(app.root)
    except tk.TclError:
        pass
    head = tk.Label(win, text=head_text or ("已經複製到剪貼簿：貼進 Jupyter 就能畫出一樣的圖（參數、資料處理、範圍、軸名稱都一樣）。"
                                            "改參數、換 run 直接改程式裡的字。"), bg=T.CARD, fg=acc["text"], font=T.font(9),
                    justify="left", anchor="w", wraplength=T.px(640))
    head.pack(fill="x", padx=12, pady=(10, 4))
    bar = tk.Frame(win, bg=T.CARD)
    bar.pack(side="bottom", fill="x", padx=12, pady=(4, 10))
    box = tk.Frame(win, bg=T.CARD)
    box.pack(fill="both", expand=True, padx=12)
    t = tk.Text(box, wrap="none", font=(T.MONO_FAMILY, 9), bg=T.TEXT_BG, fg=T.TEXT, relief="flat",
                highlightthickness=1, highlightbackground=T.BORDER, height=min(28, code.count("\n") + 2), width=96)
    sy = ttk.Scrollbar(box, orient="vertical", command=t.yview)
    sx = ttk.Scrollbar(box, orient="horizontal", command=t.xview)
    t.configure(yscrollcommand=sy.set, xscrollcommand=sx.set)
    t.grid(row=0, column=0, sticky="nsew")
    sy.grid(row=0, column=1, sticky="ns")
    sx.grid(row=1, column=0, sticky="ew")
    box.rowconfigure(0, weight=1)
    box.columnconfigure(0, weight=1)
    t.insert("1.0", code)
    win._text = t

    def copy_again():
        app.copy_text(t.get("1.0", "end-1c"), "📜 已複製（包含你在視窗裡改的字）")

    def save_py():
        from tkinter import filedialog
        import os
        path = filedialog.asksaveasfilename(parent=win, defaultextension=".py", initialfile=file_name,
                                            filetypes=[("Python", "*.py")],
                                            initialdir=os.path.dirname(app.db.path) if app.db else None)
        if path:
            with open(path, "w", encoding="utf-8") as f:
                f.write(t.get("1.0", "end-1c"))
            app.status(f"已存成 {path}", "ok")
    b = ttk.Button(bar, text="⧉ 複製", style="SmallAccent.TButton", command=copy_again)
    b.pack(side="right")
    Tooltip(b, "再複製一次（視窗裡改過的字也一起）")
    ttk.Button(bar, text="⬇ 存成 .py", style="Small.TButton", command=save_py).pack(side="right", padx=(0, 6))
    ttk.Button(bar, text="關閉", style="Small.TButton", command=win.destroy).pack(side="left")
    win.bind("<Escape>", lambda e: win.destroy())
    return code
