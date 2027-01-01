"""「方波（±I 輪流切換）」小視窗（v2.222.0）：填要在哪些磁場量、電流掃到多少，排進去；或存成 notebook，真的儀器用那一份量。

一個磁場兩段：走磁場、直接用方波試電流（寫一段就連磁場一起找）→ 量方波；最後再掃 IV（往外掃、往回走，square.py）。
真實儀器模式鎖著的時候（安全數值沒有填）排進去的是模擬；「存成 notebook」不受影響：上限是 notebook 裡的 I_max、B_max。
"""
from __future__ import annotations

import copy
import os
import re
import tkinter as tk
from tkinter import filedialog, ttk

from . import look as LK
from . import square as SQ
from . import square_nb as NB
from . import sweep as SW

FREE = 1e9                                                     # 存 notebook 的時候不看控制台的上限（模擬的上限是假的）


def pasted(text):
    """分析頁「複製方波的參數」那一段 → {"amp", "fields"（mT 的字）, "T"}；看不懂 → {}。v2.222.0 以前複製的（B_mT、T_K）也認得。"""
    num = r"(-?[\d.]+(?:e-?\d+)?)"
    got = {m.group(1): float(m.group(2)) for m in re.finditer(rf"(?m)^\s*(I_b|B_mT|T_K|T|plus|minus)\s*=\s*{num}", str(text or ""))}
    out = {}
    if got.get("I_b"):
        out["amp"] = f"{1e6 * got['I_b']:.6g}u"
    other = re.search(r"(?m)^\s*B_mT\b.*對照那一筆 (?:at|go)\((-?[\d.]+)\)", str(text))
    fields = [got[k] for k in ("B_mT", "plus", "minus") if k in got] + ([float(other.group(1))] if other else [])
    if fields:
        out["fields"] = ", ".join(f"{b:g}" for b in sorted(fields))
    T = got.get("T", got.get("T_K"))
    if T:
        out["T"] = f"{T:g}"
    return out


class SquareDialog:
    KEEP = "square_dialog"                                     # 上次填的

    def __init__(self, panel, qid=None, spec=None):
        from .sweep_ui import _num
        self._num, self.panel, self.con, self.qid = _num, panel, panel.con, qid
        w = self.win = tk.Toplevel(panel.frame)
        w.title("方波（±I 輪流切換）")
        w.transient(panel.frame.winfo_toplevel())
        w.columnconfigure(1, weight=1)
        w.columnconfigure(4, weight=1)
        w.rowconfigure(11, weight=1)
        old = dict(panel._pref(self.KEEP) or {})
        if spec:
            old.update(self.texts(spec))
        try:
            old.setdefault("top", f"{1e6 * SW.one_side(panel.spec())[0]:.6g}u")
        except (ValueError, KeyError):
            old.setdefault("top", "")
        self.head = ttk.Label(w, padding=(10, 8), justify="left", wraplength=560,
                              text="每個磁場：電流由小到大，直接用 ±I 試，找只有一邊有電阻的 → 量方波。\n"
                                   "磁場寫一段（-2.5~-1）就連磁場一起找：挑範圍寬、旁邊的磁場也可以的。\n"
                                   "磁場讀回來不對、沒有「只有一邊有電阻」的都不會量，紀錄裡會寫為什麼。")
        self.head.grid(row=0, column=0, columnspan=6, sticky="ew")
        self.ent = {}

        def field(row, col, key, text, tail="", wide=False):
            ttk.Label(w, text=text).grid(row=row, column=col, sticky="w", padx=(10, 6), pady=2)
            e = ttk.Entry(w, width=12)
            e.insert(0, str(old.get(key) or ""))
            e.grid(row=row, column=col + 1, columnspan=5 if wide else 1, sticky="ew", pady=2, padx=(0, 10 if wide or not tail else 0))
            if tail and not wide:
                ttk.Label(w, text=tail, foreground=LK.c("muted")).grid(row=row, column=col + 2, sticky="w", padx=(4, 10))
            e.bind("<KeyRelease>", lambda ev: self.refresh(), add="+")
            self.ent[key] = e
            if key == "ivs":
                try:
                    from ..gui.widgets import Tooltip
                    Tooltip(e, "方波量完，正、負各掃幾次：往外（0 → ±I）、往回（±I → 0）各存一筆，分析頁「超導二極體的 IV」四筆一起選就是論文那張圖。填 0 = 不掃。掃 IV 會改變樣品的狀態，所以不拿來決定方波的電流")
                except ImportError:
                    pass
            if key in ("n_plus", "n_minus"):
                try:
                    from ..gui.widgets import Tooltip
                    Tooltip(e, "量正電流幾次、負電流幾次，這樣一直交替。兩邊可以不一樣多；每一邊停的時間照「每一邊停」（讀得比較慢的話會久一點）")
                except ImportError:
                    pass
            if key == "wash":
                try:
                    from ..gui.widgets import Tooltip
                    Tooltip(e, "樣品裡卡住的磁通會記得前一次掃的方向，量到的 Ic 會亂跳。每個磁場先正、負各掃到這個電流一次洗掉；"
                               "要掃過更上面 bulk 的那一跳才有用，也要樣品能承受（平常 2D 掃到的那個電流就好）")
                except ImportError:
                    pass
        field(1, 0, "fields", "磁場（mT）", wide=True)
        field(2, 0, "from", "每次先走到", "mT，空白 = 不先走")
        field(2, 3, "find_step", "找的時候一格", "mT，空白 = 0.3")
        field(3, 0, "top", "電流最大 ±", "A（可以寫 5u）")
        field(3, 3, "amp", "方波電流", "A，空白 = 正中間")
        field(4, 0, "wash", "先洗磁通，掃到 ±", "A，空白 = 不洗")
        field(4, 3, "start", "從多少開始試", "A，空白 = 一半")
        field(5, 0, "n_plus", "方波 +I 讀", "次，空白 = 50")
        field(5, 3, "step", "試的時候一格", "A，空白 = 自動")
        field(6, 0, "n_minus", "　　 −I 讀", "次，空白 = 50")
        field(6, 3, "hold", "每一邊停", "秒，空白 = 8")
        field(7, 0, "cycles", "　　 交替", "輪，空白 = 20")
        field(7, 3, "ivs", "量完再掃 IV", "次，空白 = 1")
        field(8, 0, "label", "說明（接點）", wide=True)
        nb = ttk.LabelFrame(w, text=" 存成 notebook 才用到 ", padding=(8, 2, 8, 6))
        nb.grid(row=9, column=0, columnspan=6, sticky="ew", padx=10, pady=(6, 0))
        nb.columnconfigure(1, weight=1)
        for c, key, text, width in ((0, "called", "裡面的名稱", 34), (2, "T", "溫度（K）", 8)):
            ttk.Label(nb, text=text).grid(row=0, column=c, sticky="w", padx=(0 if not c else 12, 6))
            e = ttk.Entry(nb, width=width)
            e.insert(0, str(old.get(key) or (NB.USUAL if key == "called" else "")))
            e.grid(row=0, column=c + 1, sticky="ew")
            e.bind("<KeyRelease>", lambda ev: self.refresh(), add="+")
            self.ent[key] = e
        self.junction = tk.BooleanVar(value=True)
        if self.con.mode == "sim":
            ttk.Checkbutton(w, text="模擬的樣品用超導接面（不勾是 1 kΩ 電阻，沒有 Ic）", variable=self.junction).grid(row=10, column=0, columnspan=6, sticky="w", padx=10, pady=(4, 0))
        self.box = tk.Listbox(w, height=6, activestyle="none", bg=LK.c("field"), fg=LK.c("text"), highlightthickness=1, relief="flat",
                              highlightbackground=LK.c("border"), selectbackground=LK.c("soft"), selectforeground=LK.c("text"))
        self.box.grid(row=11, column=0, columnspan=6, sticky="nsew", padx=10, pady=(8, 0))
        self.msg = ttk.Label(w, text="", wraplength=560, justify="left", padding=(10, 6, 10, 0))
        self.msg.grid(row=12, column=0, columnspan=6, sticky="ew")
        bar = ttk.Frame(w, padding=10)
        bar.grid(row=13, column=0, columnspan=6, sticky="ew")
        bar.columnconfigure(1, weight=1)
        self.btn_paste = ttk.Button(bar, style="Ghost.TButton", text="貼上分析頁複製的參數", command=self.paste)
        self.btn_paste.grid(row=0, column=0, sticky="w")
        self.btn_nb = ttk.Button(bar, style="Ghost.TButton", text="存成 notebook…", command=self.save_notebook)
        self.btn_nb.grid(row=0, column=2, padx=(6, 0))
        self.btn = ttk.Button(bar, style="Accent.TButton", text="＋ 加到排隊" if qid is None else f"✔ 更新排隊 #{qid}", command=self.apply)
        self.btn.grid(row=0, column=3, padx=(6, 0))
        try:
            from ..gui.widgets import Tooltip
            Tooltip(self.btn_paste, "分析頁的「複製方波的參數」（二極體效應 JDE、正負對折比較）複製的那一段：磁場、電流、溫度直接填進來")
            Tooltip(self.btn_nb, "存成兩個檔（.ipynb 和 jde_square.py，要放在同一個資料夾），在量測電腦的 Jupyter 跑：真的儀器用這一份量。換樣品改 ①、換溫度改 ②，再按 ③ 一鍵量完。磁場讀不到、不對都不會加電流")
        except ImportError:
            pass
        w.bind("<Escape>", lambda e: w.destroy())
        self.ent["fields"].focus_set()
        self.refresh()
        w.update_idletasks()
        w.bind("<Configure>", lambda e: self._wrap(e.width) if e.widget is w else None, add="+")
        self._wrap(w.winfo_reqwidth())
        w.update_idletasks()
        tall = min(w.winfo_reqheight(), int(w.winfo_screenheight() * 0.85))
        w.minsize(w.winfo_reqwidth(), tall)
        w.geometry(f"{w.winfo_reqwidth()}x{tall}")

    def _wrap(self, width):
        for lab in (self.head, self.msg):
            want = max(240, int(width) - 24)
            if abs(int(str(lab.cget("wraplength") or 0)) - want) > 2:
                lab.configure(wraplength=want)

    @staticmethod
    def texts(spec):
        """排隊裡的設定 → 表單上的字。"""
        m, a = (lambda x: f"{1e3 * x:.6g}"), (lambda x: f"{1e6 * x:.6g}u")
        out = {"fields": ", ".join("~".join(m(b) for b in f) if isinstance(f, (tuple, list)) else m(f) for f in spec.get("fields") or []), "label": spec.get("label") or ""}
        for key, fn in (("from", m), ("find_step", m), ("top", a), ("amp", a), ("wash", a), ("start", a), ("step", a), ("ivs", "{:g}".format), ("n_plus", "{:g}".format), ("n_minus", "{:g}".format), ("cycles", "{:g}".format), ("hold", "{:g}".format)):
            v = spec.get(key, spec.get("points") if key in ("n_plus", "n_minus") else None)      # 以前排的：兩邊共用 points
            out[key] = fn(v) if v not in (None, "") else ""
        return out

    def spec(self):
        """照填的 → spec；不是數字 → ValueError。"""
        def num(key, what, k=1.0):
            t = self.ent[key].get().strip().replace("−", "-")
            if not t:
                return None
            try:
                return self._num(t) * k
            except ValueError:
                raise ValueError(f"「{what}」不是數字：{t}")
        kind = lambda want: next((n for n, o in self.panel.outputs.items() if o.get("kind") == want), None)      # noqa: E731
        I, B = self.panel.swp.get(), kind("field")
        if (self.panel.outputs.get(I) or {}).get("kind") != "current":
            I = kind("current")
        V = next((n for n, v in self.panel.read_vars.items() if v.get() and (self.panel.readings.get(n) or {}).get("unit") == "V"), None) \
            or next((n for n, r in self.panel.readings.items() if r.get("unit") == "V"), None)
        if not I or not B or not V:
            raise ValueError("方波要有電流源、磁場和一個電壓讀值：儀器設定裡少了 " + "、".join(t for x, t in ((I, "電流源"), (B, "磁場"), (V, "電壓")) if not x))
        return {"template": SQ.KEY, "sweep": I, "field": B, "read": V, "fields": SQ.parse_fields(self.ent["fields"].get()),
                "from": num("from", "每次先走到", 1e-3), "find_step": num("find_step", "找的時候一格", 1e-3), "top": num("top", "電流最大 ±"), "amp": num("amp", "方波電流"), "wash": num("wash", "先洗磁通，掃到 ±"),
                "start": num("start", "從多少開始試"), "step": num("step", "試的時候一格"), "ivs": num("ivs", "量完再掃 IV"), "n_plus": num("n_plus", "方波 +I 讀"), "n_minus": num("n_minus", "方波 −I 讀"), "cycles": num("cycles", "方波交替"), "hold": num("hold", "每一邊停"),
                "label": self.ent["label"].get().strip(), "folder": self.panel.ent["folder"].get().strip(), "new_db": self.panel.new_db.get()}

    def config(self, free=False):
        """檢查用的儀器設定（引擎給的上限）；free：存 notebook 用，不看上限。"""
        outs = copy.deepcopy(self.panel.limits)
        for o in outs.values():
            o.setdefault("rate", 1.0)
            if free:
                o["max_abs"] = FREE
        return {"outputs": outs, "readings": dict(self.panel.readings)}

    def refresh(self):
        """下面的清單、要多久：打字就更新（只算、不碰儀器）。"""
        self.box.delete(0, "end")
        self.spec_ = self.nb_ = None
        try:
            raw = self.spec()
            self.nb_ = SQ.check(self.config(free=True), dict(raw, folder=""))
            NB.names(self.ent["called"].get())
        except (ValueError, KeyError, TypeError) as e:
            blank = not self.ent["fields"].get().strip()
            self.nb_ = None
            self.msg.configure(text="先填要在哪些磁場量，例如 -1.8, 1.6；要程式自己找就寫 -2.5~-1, 1~2.5" if blank else f"✗ {e}", foreground=LK.c("muted" if blank else "error"))
            self.btn.state(["disabled"])
            self.btn_nb.state(["disabled"])
            return None
        for k, f in enumerate(self.nb_["fields"], 1):
            find = isinstance(f, tuple)
            way = f"{SQ._mT(self.nb_['from'])} → " if self.nb_["from"] is not None else ""
            ua = lambda x: SQ._ua(x).replace(" μA", "")          # noqa: E731
            todo = [f"{1e3 * f[0]:g} ~ {1e3 * f[1]:g} mT 一起找（{len(SQ.find_grid(f[0], f[1], self.nb_['find_step']))} 個磁場）" if find else SQ._mT(f)]
            todo += ["洗磁通"] if self.nb_["wash"] else []
            todo += [f"試 {ua(self.nb_['start'])} ~ {ua(self.nb_['top'])} μA", f"方波 +{self.nb_['n_plus']}／−{self.nb_['n_minus']} 次 × {self.nb_['cycles']} 輪"] + ([f"IV {self.nb_['ivs']} 次"] if self.nb_["ivs"] else [])
            self.box.insert("end", f"{k}. {way}" + " → ".join(todo).replace("-", "−"))
        self.btn_nb.state(["!disabled"])
        try:
            p = SQ.plan(self.config(), dict(raw, folder=""))
            self.spec_ = raw
            self.msg.configure(text=f"{len(self.nb_['fields'])} 個磁場，約 {SW.fmt_seconds(p['seconds'])}（照控制台的速率算）", foreground=LK.c("text"))
            self.btn.state(["!disabled"])
        except (ValueError, KeyError, TypeError) as e:        # 只有上限不合：notebook 照樣可以存
            self.msg.configure(text=f"控制台不能排：{e}" + ("（模擬儀器的上限）" if self.con.mode == "sim" else "") + "。存成 notebook 沒有關係，那裡的上限是 I_max、B_max", foreground=LK.c("muted"))
            self.btn.state(["disabled"])
        return self.nb_

    def _keep(self):
        self.panel._set_pref(self.KEEP, {k: e.get().strip() for k, e in self.ent.items()})

    def paste(self):
        """剪貼簿裡「複製方波的參數」那一段填進來。"""
        try:
            got = pasted(self.win.clipboard_get())
        except tk.TclError:
            got = {}
        if not got:
            self.msg.configure(text="剪貼簿裡不是方波的參數：先到分析頁按「複製方波的參數」", foreground=LK.c("error"))
            return False
        for k, v in got.items():
            self.ent[k].delete(0, "end")
            self.ent[k].insert(0, v)
        self.refresh()
        return True

    def save_notebook(self, path=None):
        """存成 .ipynb；取消、填錯 → None。"""
        if self.refresh() is None:
            return None
        T = self.ent["T"].get().strip()
        try:
            text = NB.build(self.nb_, self.ent["called"].get(), self._num(T) if T else None)
        except ValueError as e:
            self.msg.configure(text=f"✗ {e}", foreground=LK.c("error"))
            return None
        path = path or filedialog.asksaveasfilename(parent=self.win, title="方波的 notebook 存在哪", defaultextension=".ipynb", filetypes=[("Jupyter notebook", "*.ipynb")],
                                                    initialdir=self.panel.ent["folder"].get() or None, initialfile=f"JDE_{NB.version()}.ipynb")
        if not path:
            return None
        try:
            moved = NB.save(path, text)
        except OSError as e:
            self.msg.configure(text=f"✗ 存不了：{e}", foreground=LK.c("error"))
            return None
        self._keep()
        self.msg.configure(text=f"✓ 存好了：{os.path.basename(path)} 和 {NB.PROGRAM}（{NB.version()}），兩個要放在同一個資料夾。" + (f"原本那個 {NB.PROGRAM} 不一樣，改名成 {moved}。" if moved else "")
                           + "在量測電腦先跑你的初始化，再跑 ① ② ③", foreground=LK.c("text"))
        return path

    def apply(self):
        """排進去（引擎會再檢查一次上限）；改排隊的就換掉那一項。"""
        if self.refresh() is None or self.spec_ is None:
            return 0
        if self.con.mode == "sim":
            self.con._call("sim_sample", kind="junction" if self.junction.get() else "load")
        if self.qid is not None:
            r = self.con._call("queue_update", id=self.qid, spec=self.spec_)
            n = int(bool(r and r.get("ok")))
            if not n:
                self.msg.configure(text="✗ " + ((r or {}).get("error") or "改不了"), foreground=LK.c("error"))
        else:
            n = self.panel.add_to_queue(specs=[self.spec_])
            if not n:
                self.msg.configure(text="排不進去，看控制台下面的訊息", foreground=LK.c("error"))
        if n:
            self._keep()
            self.con.say("方波排好了。按「▶ 開始排隊」" if self.qid is None else f"✔ 排隊 #{self.qid} 改好了")
            self.panel._queue_shown = None
            self.win.destroy()
            self.panel.show_queue()
        return n
