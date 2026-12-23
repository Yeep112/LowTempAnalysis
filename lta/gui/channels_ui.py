"""🔌 指定通道的視窗（v2.130.0）：每一欄選「這是什麼」、單位、倍數，下面馬上寫套用後會讀成什麼。規則在 core/chanmap（純函式）。"""
from __future__ import annotations

import os
import tkinter as tk
from tkinter import ttk, messagebox

from ..core import chanmap as C
from . import style as ST
from . import theme as T
from .widgets import Flow, Tooltip, scroll_dialog

LABEL = {k: v[0] for k, v in C.KINDS.items()}
KEY = {v: k for k, v in LABEL.items()}
SAME = "照資料庫"


def build_config(rows):
    """[(名稱, 種類文字, 單位文字, 倍數文字)] → (設定, 錯誤)。種類是「照原本的」的不存。"""
    cfg, bad = {}, []
    for name, kind, unit, fac in rows:
        if kind not in KEY:
            continue
        try:
            f = float(str(fac).strip() or 1)
            if f == 0 or f != f or abs(f) == float("inf"):
                raise ValueError
        except ValueError:
            bad.append(f"{name}：「再乘以」要填數字（不能是 0），現在是「{fac}」")
            continue
        u = str(unit).strip()
        cfg[name] = {"as": KEY[kind], "unit": "" if u in ("", SAME) else u, "factor": f}
    return cfg, bad


def _g(v):
    return "—" if v is None else f"{v:.4g}"


class ChannelDialog:
    def __init__(self, app):
        self.app, self.path = app, app.db.path
        self.channels, self.runs = C.scan(self.path)
        cur = C.load(self.path)
        win = self.win = tk.Toplevel(app.root)
        win.title("指定通道")
        win.configure(bg=T.CARD)
        win.transient(app.root)
        sf = scroll_dialog(win, bg=T.CARD)
        dlg = sf.body
        tk.Label(dlg, text="欄位名稱或單位和軟體習慣的不一樣（別的實驗室、別的程式存的）時，告訴軟體每一欄是什麼。\n"
                           "只影響怎麼讀，不會改原始的 .db；設定存在這個資料庫旁邊，批次分析和 Notebook 也會照用。",
                 bg=T.CARD, fg=T.MUTED, font=T.font(9), justify="left", wraplength=T.px(760)).pack(
                     anchor="w", padx=12, pady=(10, 6))
        g = tk.Frame(dlg, bg=T.CARD)
        g.pack(fill="x", padx=12)
        heads = ("欄位（資料庫裡的名稱）", "單位", "最小 ~ 最大", "筆數", "這一欄是什麼", "資料的單位", "再乘以")
        for k, h in enumerate(heads):
            tk.Label(g, text=h, bg=T.CARD, fg=T.FAINT, font=T.font(8)).grid(row=0, column=k, sticky="w", padx=(0, 8))
        self.rows = {}
        for i, c in enumerate(self.channels, start=1):
            ok = C.known(c["name"], c["unit"], c["applied"])
            name = tk.Label(g, text=("" if ok else "？ ") + c["name"], bg=T.CARD, fg=T.TEXT if ok else T.WARNING,
                            font=T.font(9, "bold" if c["applied"] else "normal"), wraplength=T.px(190), justify="left")
            name.grid(row=i, column=0, sticky="w", padx=(0, 8), pady=2)
            Tooltip(name, ("掃描軸（粗體）" if c["applied"] else "量測值") + (f"；標籤：{c['label']}" if c["label"] not in ("", c["name"]) else "")
                    + ("" if ok else "。？ = 軟體認不出來這是什麼"))
            for k, t in ((1, c["unit"] or "—"), (2, f"{_g(c['lo'])} ~ {_g(c['hi'])}"), (3, str(c["n"]))):
                tk.Label(g, text=t, bg=T.CARD, fg=T.MUTED, font=T.font(9)).grid(row=i, column=k, sticky="w", padx=(0, 8))
            s = cur.get(c["name"])
            kv = tk.StringVar(value=LABEL[s["as"]] if s else C.KEEP_LABEL)
            uv = tk.StringVar(value=(s or {}).get("unit") or SAME)
            fv = tk.StringVar(value=f"{(s or {}).get('factor', 1.0):g}")
            kb = ttk.Combobox(g, textvariable=kv, values=[C.KEEP_LABEL] + list(LABEL.values()), state="readonly", width=24)
            ub = ttk.Combobox(g, textvariable=uv, width=8)
            fe = ttk.Entry(g, textvariable=fv, width=8)
            for k, w in ((4, kb), (5, ub), (6, fe)):
                w.grid(row=i, column=k, sticky="w", padx=(0, 8), pady=2)
            Tooltip(fe, "轉換過的訊號才要填：例如 DAC 輸出 1 V 等於 1 μA，填 1e-6；1/10 分壓填 0.1；沒有轉換就是 1")
            Tooltip(ub, "資料庫沒寫單位、或寫錯時才要選；「照資料庫」= 用左邊那個單位")
            self.rows[c["name"]] = (kv, uv, fv, ub)
            for v in (kv, uv, fv):
                v.trace_add("write", lambda *_a, n=c["name"]: self._changed(n))
        self.out = tk.Label(dlg, text="", bg=T.CARD, fg=T.TEXT, font=T.font(9), justify="left", wraplength=T.px(760))
        self.out.pack(anchor="w", padx=12, pady=(10, 0))
        self.warn = tk.Label(dlg, text="", bg=T.CARD, fg=T.WARNING, font=T.font(9), justify="left", wraplength=T.px(760))
        self.warn.pack(anchor="w", padx=12)
        self.default = tk.BooleanVar(value=False)
        ttk.Checkbutton(dlg, text="其他還沒設定過的資料庫也這樣（同一套量測程式存的）", variable=self.default).pack(
            anchor="w", padx=12, pady=(8, 0))
        bf = tk.Frame(dlg, bg=T.CARD)
        bf.pack(fill="x", padx=12, pady=10)
        for text, fn, tip, side, style in (
                ("套用", self.apply, "存起來，重新讀這個資料庫", "right", "SmallAccent.TButton"),
                ("取消", win.destroy, "不改", "right", "Small.TButton"),
                ("照名稱猜", self.guess, "依名稱和單位先填認不出來的那幾欄（? 的）；看過再按「套用」", "left", "Small.TButton"),
                ("全部照原本的", self.reset, "清掉這個資料庫的指定（按「套用」才生效）", "left", "Small.TButton")):
            b = ttk.Button(bf, text=text, command=fn, style=style)
            b.pack(side=side, padx=(6, 0) if side == "right" else (0, 6))
            Tooltip(b, tip)
        for n in self.rows:
            self._units(n)
        self.show()
        win.bind("<Escape>", lambda e: win.destroy())
        sf.fit()

    def config(self):
        return build_config([(n, kv.get(), uv.get(), fv.get()) for n, (kv, uv, fv, _b) in self.rows.items()])

    def _units(self, n):
        kv, _uv, _fv, ub = self.rows[n]
        k = KEY.get(kv.get())
        ub["values"] = [SAME] + (C.UNITS.get(C.KINDS[k][2], []) if k else [])

    def _changed(self, n):
        self._units(n)
        self.show()

    def show(self):
        cfg, bad = self.config()
        self.out.configure(text="套用後會讀成：\n" + "\n".join("　" + t for t in C.preview(cfg, self.runs)))
        notes = bad + C.check(cfg, self.channels)
        self.warn.configure(text="\n".join("⚠ " + t for t in notes))

    def guess(self):
        n = 0
        for c in self.channels:
            kv, *_ = self.rows[c["name"]]
            if kv.get() == C.KEEP_LABEL and not C.known(c["name"], c["unit"], c["applied"]):
                k = C.guess(c["name"], c["unit"], c["applied"], c["label"])
                if k:
                    kv.set(LABEL[k])
                    n += 1
        self.guessed = n
        if not n:
            self.warn.configure(text="沒有可以猜的（都認得了，或名稱和單位看不出來是什麼：請自己選）")

    def reset(self):
        for kv, uv, fv, _b in self.rows.values():
            kv.set(C.KEEP_LABEL)
            uv.set(SAME)
            fv.set("1")

    def apply(self):
        cfg, bad = self.config()
        if bad:
            messagebox.showwarning("指定通道", "\n".join(bad), parent=self.win)
            return
        app = self.app
        try:
            C.save(self.path, cfg)
        except OSError as e:
            messagebox.showerror("指定通道", f"存不了設定（資料夾可能是唯讀的）：{e}", parent=self.win)
            return
        if self.default.get():
            app.gui_settings["channels_default"] = C.clean(cfg)
            ST.save_settings(app.gui_settings)
        self.win.destroy()
        app.open_db(self.path, sync=True)
        app.status(f"已指定 {len(cfg)} 欄並重新讀取（工具 →「🔌 指定通道」可以再改）" if cfg else "已改回照資料庫原本的名稱", "ok")


def open_dialog(app):
    if app.db is None:
        messagebox.showinfo("指定通道", "先開一個資料庫", parent=app.root)
        return None
    old = getattr(app, "_channel_dlg", None)
    try:
        if old is not None and old.win.winfo_exists() and old.path == app.db.path:
            old.win.lift()
            return old
    except tk.TclError:
        pass
    try:
        app._channel_dlg = ChannelDialog(app)
    except Exception as e:
        messagebox.showerror("指定通道", f"讀不到 {os.path.basename(app.db.path)} 的欄位：{e}", parent=app.root)
        return None
    return app._channel_dlg


def build_bar(app, parent):
    """清單上面的一行：主要的軸認不出來時才出現。"""
    bar = app._chan_bar = tk.Frame(parent, bg=T.CARD, padx=T.px(6), pady=T.px(3), highlightthickness=1,
                                   highlightbackground=T.WARNING)
    flow = Flow(bar, bg=T.CARD, gap=T.px(5))                   # 和 🧲 holder 那一條一樣：一行，窄的時候才換行
    flow.pack(fill="x")
    app._chan_lab = tk.Label(flow.group(), text="", bg=T.CARD, fg=T.WARNING, font=T.font(9, "bold"), anchor="w")
    app._chan_lab.pack(side="left")
    app._chan_tip = Tooltip(app._chan_lab, "")
    b = ttk.Button(flow.group(), text="🔌 指定通道", style="SmallAccent.TButton", command=app.open_channels)
    b.pack(side="left")
    Tooltip(b, "告訴軟體每一欄是電流、電壓、磁場還是閘極；不會改原始的 .db")
    b2 = ttk.Button(flow.group(), text="不用", style="Small.TButton", command=lambda: dismiss(app))
    b2.pack(side="left")
    Tooltip(b2, "這個資料庫不再提醒；之後在「工具 → 🔌 指定通道」還是可以改")


def dismiss(app):
    app._view["chan_ok"] = True
    app._save_per_run()
    update_bar(app)


def update_bar(app):
    """一半以上的 run 主要的軸認不出來、還沒按「不用」、也還沒指定過 → 顯示。"""
    bar = getattr(app, "_chan_bar", None)
    if bar is None:
        return
    show = False
    if app.db is not None and app.all_runs and not app.db.channels and not (app._view or {}).get("chan_ok"):
        n, names = C.unknown_runs(app.all_runs)
        show = n * 2 > len(app.all_runs)
    if show:
        first = names[0] if len(names[0]) <= 14 else names[0][:13] + "…"
        app._chan_lab.configure(text=f"認不出 {first}" + (f" 等 {len(names)} 欄" if len(names) > 1 else ""))
        app._chan_tip.text = (f"{n} 筆 run 的主要軸，軟體看名稱和單位認不出是電流、電壓、磁場還是閘極：{'、'.join(names[:8])}。"
                              "這樣很多分析功能會用不了；按「指定通道」說一次就記住")
        if not bar.winfo_manager():
            tf = getattr(app, "_tree_frame", None)
            bar.pack(fill="x", pady=(6, 0), **({"before": tf} if tf is not None else {}))
            app.root.after(200, app._ensure_list_rows)
    elif bar.winfo_manager():                         # 不用 winfo_ismapped：專注模式、視窗縮小時沒有顯示，但還是要拿掉
        bar.pack_forget()
