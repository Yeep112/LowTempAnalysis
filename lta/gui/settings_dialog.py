"""⚙ 設定視窗：介面配色、預設數據顏色、資料與輸出、啟動與安裝、關於。

設定存在 %LOCALAPPDATA%\\LowTempAnalysis\\gui_settings.json；
資料夾與輸出格式寫到 %LOCALAPPDATA%\\LowTempAnalysis\\settings.toml（批次分析也會用）。
"""
from __future__ import annotations
from ..core.quiet import swallowed as _swallowed

import os
import re
import shutil
import sys

import tkinter as tk
from tkinter import ttk, filedialog, messagebox, colorchooser

from . import icons as IC, theme as T
from .widgets import ScrollFrame, Tooltip, Flow, WrapCheck
from . import style as ST
from .colors import THEME_PRESETS, DEFAULT_CYCLE, SWATCHES, LOOK_BASE, parse_color, describe_base
from .launcher import TOOL_ROOT, log_dir


def update_toml_value(path, key, literal):
    """把 settings.toml 裡 key = ... 這一行換掉（保留其他內容與註解）；沒有就加在最後。"""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        text = ""
    pat = re.compile(rf"^{re.escape(key)}\s*=.*$", re.M)
    line = f"{key} = {literal}"
    text = pat.sub(lambda m: line, text, count=1) if pat.search(text) else text.rstrip() + "\n" + line + "\n"
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class SettingsDialog:
    def __init__(self, app, tab=None, geometry=None):
        self.app = app
        self.cfg = dict(app.gui_settings)
        self.win = win = tk.Toplevel(app.root)
        win.title("設定")
        if not geometry:                              # 不超過螢幕（1366×768 加 125% 時 680 px 會超出）
            try:
                sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
                geometry = f"{min(T.px(820), int(sw * 0.92))}x{min(T.px(680), int(sh * 0.88))}"
            except (tk.TclError, TypeError, ValueError):
                geometry = f"{T.px(820)}x{T.px(680)}"
        win.geometry(geometry)
        win.configure(bg=T.BG)
        win.transient(app.root)
        self.base_var = tk.StringVar(value=self._current_base())
        self.acc1_var = tk.StringVar(value=self.cfg.get("theme_accent_1d", ""))
        self.acc2_var = tk.StringVar(value=self.cfg.get("theme_accent_2d", ""))
        self.cycle = list(self.cfg.get("cycle") or T.PLOT_CYCLE)

        bf = tk.Frame(win, bg=T.BG)                  # 按鈕列先放在最下面：視窗再矮也看得到「儲存」
        bf.pack(side="bottom", fill="x", padx=10, pady=(4, 10))
        sr = tk.Frame(win, bg=T.BG)                  # v2.107.0：找設定（打「圖例」「字型」→ 跳到那一頁、那一項）
        sr.pack(side="top", fill="x", padx=10, pady=(8, 0))
        IC.lead(tk.Label(sr, bg=T.BG, fg=T.MUTED, font=T.font(9)), "search", "⌕", "找設定").pack(side="left")
        self.find_var = tk.StringVar()
        self.find_entry = ttk.Entry(sr, textvariable=self.find_var, width=22)
        self.find_entry.pack(side="left", padx=6)
        self.find_lab = tk.Label(sr, text="打關鍵字按 Enter（再按一次找下一個）", bg=T.BG, fg=T.FAINT, font=T.font(8))
        self.find_lab.pack(side="left")
        self.find_entry.bind("<Return>", lambda e: (self.find(self.find_var.get(), again=True), "break")[1])
        self._find_last = (None, -1)
        nb = ttk.Notebook(win)
        nb.pack(fill="both", expand=True, padx=10, pady=(6, 4))
        self.tabs = {}
        self._pending = {}                            # 還沒建的分頁：點到才建（開設定視窗快很多）
        for title, builder in (("外觀", self._tab_theme), ("數據顏色", self._tab_colors),
                               ("資料與輸出", self._tab_data), ("啟動與安裝", self._tab_launch),
                               ("更新", self._tab_update), ("關於", self._tab_about)):
            outer = tk.Frame(nb, bg=T.CARD)
            nb.add(outer, text=f"  {title}  ")
            self.tabs[title] = outer
            self._pending[title] = builder
        self._nb = nb
        nb.bind("<<NotebookTabChanged>>", lambda e: self._build_tab(self._current_tab()), add="+")
        self._build_tab(tab if tab in self.tabs else "外觀")
        if tab in self.tabs:
            nb.select(self.tabs[tab])

        ttk.Button(bf, text="取消", style="Ghost.TButton", command=win.destroy).pack(side="right")
        ttk.Button(bf, text="儲存", style="Accent.TButton", command=self.save).pack(side="right", padx=6)
        tk.Label(bf, text="介面顏色點一下就套用；其他分頁的設定按「儲存」生效。", bg=T.BG,
                 fg=T.MUTED, font=T.font(9)).pack(side="left")

    def _current_tab(self):
        try:
            cur = self._nb.select()
            return next((t for t, w in self.tabs.items() if str(w) == str(cur)), None)
        except tk.TclError:
            return None

    def _build_tab(self, title):
        builder = self._pending.pop(title, None) if title else None
        if builder is None:
            return
        outer = self.tabs[title]
        if title == "更新":                          # 這頁自己有捲動的更新記錄
            fr = tk.Frame(outer, bg=T.CARD, padx=16, pady=12)
            fr.pack(fill="both", expand=True)
            builder(fr)
            return
        sf = ScrollFrame(outer, bg=T.CARD)            # 內容超出視窗時可以上下捲動
        sf.pack(fill="both", expand=True)
        fr = tk.Frame(sf.body, bg=T.CARD, padx=16, pady=12)
        fr.pack(fill="both", expand=True)
        builder(fr)

    @staticmethod
    def _walk_texts(w):
        """(元件, 文字) 由上到下。"""
        out = []
        try:
            t = w.cget("text")
            if isinstance(t, str) and t.strip():
                out.append((w, t))
        except tk.TclError:                            # 框、輸入框本來就沒有 text（打開設定會有七百多次，不用記）
            pass
        for k in w.winfo_children():
            out += SettingsDialog._walk_texts(k)
        return out

    def find_all(self, q):
        """含這個字的設定：[(分頁, 元件, 文字)]（全部分頁，照分頁順序；不分大小寫）。"""
        q = (q or "").strip().lower()
        if not q:
            return []
        self._build_all()
        return [(title, w, t) for title, outer in self.tabs.items() for w, t in self._walk_texts(outer) if q in t.lower()]

    def find(self, q, again=False):
        """跳到第一個（again：同一個字再按一次 → 下一個）含這個字的設定：切到那一頁、捲到看得到、閃一下。回傳 (分頁, 文字) 或 None。"""
        hits = self.find_all(q)
        if not hits:
            self.find_lab.configure(text=f"找不到「{(q or '').strip()}」" if (q or "").strip() else "打關鍵字按 Enter", fg=T.WARNING)
            return None
        last_q, last_i = self._find_last
        i = (last_i + 1) % len(hits) if (again and last_q == q.strip().lower()) else 0
        self._find_last = (q.strip().lower(), i)
        title, w, t = hits[i]
        self._nb.select(self.tabs[title])
        self.find_lab.configure(text=f"{i + 1} / {len(hits)}：「{title}」→ {t.strip().splitlines()[0][:28]}", fg=T.MUTED)
        try:
            self.win.update_idletasks()
            p = w
            while p is not None and not isinstance(p, ScrollFrame):
                p = p.master
            if p is not None:
                total = max(p.body.winfo_height(), 1)
                y = w.winfo_rooty() - p.body.winfo_rooty()
                p.canvas.yview_moveto(max(0.0, min(1.0, (y - T.px(40)) / total)))
            if isinstance(w, tk.Label):                       # 閃一下（ttk 的元件不改顏色，只捲到那裡）
                old = (w.cget("bg"), w.cget("fg"))
                w.configure(bg=T.ACCENTS["1D"]["soft"], fg=T.TEXT)
                self.win.after(1400, lambda: w.winfo_exists() and w.configure(bg=old[0], fg=old[1]))
        except Exception:
            _swallowed()
        return title, t

    def _build_all(self):
        """儲存前把還沒打開過的分頁也建好（它們的設定值才讀得到）。"""
        for title in list(self._pending):
            self._build_tab(title)

    def _current_base(self):
        base = self.cfg.get("theme_base")
        if base:
            return SWATCHES.get(base, base)
        if self.cfg.get("theme_preset") == "自訂":
            return (self.cfg.get("theme_custom") or {}).get("bg", SWATCHES["預設藍"])
        if self.cfg.get("theme_preset") in THEME_PRESETS:
            return THEME_PRESETS[self.cfg["theme_preset"]]["bg"]
        return LOOK_BASE

    # ------------------------------------------------------------------ 小工具
    def _h(self, parent, text, sub=None):
        tk.Label(parent, text=text, bg=T.CARD, fg=T.TEXT, font=T.font(11, "bold"), anchor="w").pack(fill="x", pady=(6, 0))
        if sub:
            tk.Label(parent, text=sub, bg=T.CARD, fg=T.FAINT, font=T.font(9), anchor="w", justify="left",
                     wraplength=T.px(700)).pack(fill="x", pady=(0, 6))

    def _swatch(self, parent, color, w=3, cmd=None):
        lab = tk.Label(parent, text=" " * w, bg=color, relief="flat", bd=0, cursor="hand2" if cmd else "",
                       highlightthickness=1, highlightbackground=T.BORDER)
        if cmd:
            lab.bind("<Button-1>", lambda e: cmd())
        return lab

    def _choose(self, initial, title):
        try:
            res = colorchooser.askcolor(color=initial, title=title, parent=self.win)
        except Exception:
            res = None
        return res[1] if res and res[1] else None

    # ------------------------------------------------------------------ 外觀
    def _tab_theme(self, f):
        # ---- 外觀效果（v2.115.0，使用者 2026-12-23）----
        self._h(f, "外觀效果", None)
        self.fx = tk.BooleanVar(value=self.app.gui_settings.get("fx", True))
        WrapCheck(f, wraplength=T.px(760), text="外觀效果：按鈕按下去的回饋、漸層、卡片陰影、圖上方的動態島（按儲存後馬上生效）",
                        variable=self.fx).pack(anchor="w")
        tk.Label(f, text="量測電腦、舊電腦可以關掉，回到樸素的樣子（功能都一樣）。動態島 = 圖上方中間的小膠囊：讀資料、存圖、量測時展開寫進度，"
                         "點一下看最近的訊息。", bg=T.CARD, fg=T.MUTED, font=T.font(9), wraplength=T.px(740),
                 justify="left").pack(anchor="w", pady=(0, 8))
        # ---- 介面大小 ----
        self._h(f, "介面大小", None)
        srow = tk.Frame(f, bg=T.CARD)
        srow.pack(fill="x", pady=(2, 2))
        cur = self.cfg.get("ui_scale", "auto")
        self.scale_var = tk.StringVar(value=T.scale_label(cur))
        ttk.Combobox(srow, textvariable=self.scale_var, values=[l for l, _ in T.SCALE_CHOICES], state="readonly",
                     width=20).pack(side="left")
        ttk.Button(srow, text="套用", style="Accent.TButton", command=self._apply_scale).pack(side="left", padx=8)
        sc = T.SCREEN or {}
        if sc:
            auto_lab = next((l for l, v in T.SCALE_CHOICES if v == sc["auto"]), f"{sc['auto']:.0%}")
            info = (f"偵測到：螢幕 {sc['width']}×{sc['height']}，Windows 縮放 {sc['win_scale']:.0%}"
                    f"（可用畫面約 {sc['logical'][0]}×{sc['logical'][1]}）→ 自動選 {auto_lab}：{sc['why']}。"
                    f"　目前使用 {T.UI_FACTOR:.0%}")
        else:
            info = "（尚未偵測螢幕）"
        tk.Label(f, text=info, bg=T.CARD, fg=T.MUTED, font=T.font(9), wraplength=T.px(740),
                 justify="left").pack(anchor="w", pady=(2, 8))

        self._h(f, "介面顏色", None)
        row = Flow(f, bg=T.CARD, gap=T.px(8), pady=T.px(3))
        row.pack(fill="x", pady=(4, 8))
        self._circles = {}
        cur = self._safe(self.base_var.get(), "")
        for name, c in SWATCHES.items():
            cell = row.group()
            w, h = T.px(76), T.px(56)
            cv = tk.Canvas(cell, width=w, height=h, bg=T.CARD, highlightthickness=0, cursor="hand2")
            cv.pack()
            cv._img = self._mini(cv, c, w, h)                 # v2.141.0：縮小的軟體畫面（標題列、卡片、1D／2D 主色），不只是一個圓點
            if cv._img is not None:
                cv.create_image(0, 0, image=cv._img, anchor="nw")
            else:
                cv.create_rectangle(4, 4, w - 4, h - 4, fill=c, outline=T.BORDER)
            ring = cv.create_rectangle(1, 1, w - 2, h - 2, outline="", width=max(2, T.px(2)))
            tk.Label(cell, text=name, bg=T.CARD, fg=T.TEXT, font=T.font(9)).pack()
            cv.bind("<Button-1>", lambda e, col=c: self._choose_base(col))
            self._circles[c] = (cv, ring)
        self._mark_circle(cur)

        self._h(f, "自訂 Hex 色碼", None)
        hrow = tk.Frame(f, bg=T.CARD)
        hrow.pack(fill="x", pady=(2, 4))
        self._base_sw = tk.Label(hrow, text="    ", width=5, bg=cur or "#ffffff", relief="flat",
                                 highlightthickness=1, highlightbackground=T.BORDER, cursor="hand2")
        self._base_sw.pack(side="left", ipady=6)
        self._base_sw.bind("<Button-1>", lambda e: self._pick_base())
        ent = ttk.Entry(hrow, textvariable=self.base_var, width=14, font=T.font(11))
        ent.pack(side="left", padx=8)
        ent.bind("<Return>", lambda e: self._choose_base(self.base_var.get()))
        ttk.Button(hrow, text="🎨 色盤", style="Ghost.TButton", command=self._pick_base).pack(side="left")
        ttk.Button(hrow, text="套用", style="Accent.TButton",
                   command=lambda: self._choose_base(self.base_var.get())).pack(side="left", padx=6)
        self._kind_lab = tk.Label(hrow, text="", bg=T.CARD, fg=T.MUTED, font=T.font(9))
        self._kind_lab.pack(side="left", padx=8)
        tk.Label(f, text="淺色（例如薰衣草紫）會直接當作背景；較深或較飽和的顏色會當作重點色；很深的顏色會自動切成"
                 "深色版面。文字對比會自動調整，換成什麼顏色都看得清楚。可輸入 #RRGGBB 或 R, G, B。",
                 bg=T.CARD, fg=T.MUTED, font=T.font(9), wraplength=T.px(740), justify="left").pack(anchor="w", pady=(2, 8))
        self.base_var.trace_add("write", lambda *a: self._update_preview())

        self._h(f, "預覽", None)
        self._preview = tk.Frame(f, bg=T.CARD)
        self._preview.pack(fill="x", pady=(2, 8))

        self._h(f, "進階：1D / 2D 主色（空白 = 依介面顏色自動）", None)
        grid = tk.Frame(f, bg=T.CARD)
        grid.pack(fill="x")
        self._acc_sw = {}
        for c, (lab, var) in enumerate((("1D 主色", self.acc1_var), ("2D 主色", self.acc2_var))):
            tk.Label(grid, text=lab, bg=T.CARD, fg=T.MUTED, font=T.font(9)).grid(row=0, column=c * 3, sticky="w")
            e = ttk.Entry(grid, textvariable=var, width=12)
            e.grid(row=0, column=c * 3 + 1, padx=6)
            e.bind("<Return>", lambda ev: self._choose_base(self.base_var.get()))
            sw = self._swatch(grid, self._safe(var.get(), T.CARD), 4,
                              cmd=lambda v=var: self._pick_into(v))
            sw.grid(row=0, column=c * 3 + 2, padx=(0, 18))
            self._acc_sw[str(var)] = sw
            var.trace_add("write", lambda *a: self._update_preview())

        self._h(f, "圖中的中文字型", "圖上的中文（標題、標籤）變成方框時，在這裡換一個字型。")
        frow = tk.Frame(f, bg=T.CARD)
        frow.pack(fill="x")
        fonts = ["自動"] + T.cjk_font_candidates()
        self.font_var = tk.StringVar(value=self.cfg.get("plot_cjk_font") or "自動")
        ttk.Combobox(frow, textvariable=self.font_var, values=fonts, state="readonly", width=28).pack(side="left")
        tk.Label(frow, text=f"目前使用：{T.current_cjk_font() or '（找不到中文字型）'}", bg=T.CARD, fg=T.MUTED,
                 font=T.font(9)).pack(side="left", padx=10)
        self._update_preview()

    def _mini(self, master, base, w, h):
        """這個配色的縮圖：標題列、鍍金線（有的話）、一張卡片、1D／2D 主色。"""
        try:
            from PIL import Image, ImageDraw
            from .icons import photo
            t = T.theme_palette({"theme_base": base})
            a, b, k = t["ACCENTS"]["1D"], t["ACCENTS"]["2D"], 4
            im = Image.new("RGB", (w * k, h * k), T.CARD)
            d = ImageDraw.Draw(im)
            u = w * k / 76
            d.rounded_rectangle((4 * u, 4 * u, 72 * u, 52 * u), radius=5 * u, fill=t["BG"], outline=t["BORDER"], width=int(u))
            d.rounded_rectangle((4 * u, 4 * u, 72 * u, 20 * u), radius=5 * u, fill=t["HEADER"])
            d.rectangle((4 * u, 14 * u, 72 * u, 16 * u), fill=t["HEADER"])
            d.rectangle((4 * u, 16 * u, 72 * u, 21 * u), fill=t["BG"])
            if "GOLD" in t:
                d.rectangle((4 * u, 16 * u, 72 * u, 17.2 * u), fill=t["GOLD"])
            d.rounded_rectangle((9 * u, 22 * u, 67 * u, 47 * u), radius=3 * u, fill=t["CARD"], outline=t["BORDER"], width=int(u))
            d.rounded_rectangle((13 * u, 26 * u, 36 * u, 33 * u), radius=3 * u, fill=a["main"])
            d.rounded_rectangle((40 * u, 26 * u, 63 * u, 33 * u), radius=3 * u, fill=b["main"])
            for y, x1 in ((37.5, 58), (41.5, 46)):
                d.rectangle((13 * u, y * u, x1 * u, (y + 1.6) * u), fill=t["MUTED"])
            return photo(master, im.resize((w, h), Image.LANCZOS), ("mini", base, w, h, T.CARD))
        except Exception:
            _swallowed()
            return None

    def _apply_scale(self):
        """換介面大小 → 立刻重建畫面（資料與選取都保留）。"""
        label = self.scale_var.get()
        val = next((v for l, v in T.SCALE_CHOICES if l == label), "auto")
        cfg = self.app.gui_settings
        cfg["ui_scale"] = val
        cfg.pop("panes", None)                   # 分隔線位置依新的大小重新安排
        ST.save_settings(cfg)
        self.win.destroy()
        new_app = self.app.rebuild()
        new_app.status(f"介面大小：{label}（{T.UI_FACTOR:.0%}）", "ok")
        SettingsDialog(new_app, tab="外觀")

    def _mark_circle(self, color):
        for c, (cv, ring) in self._circles.items():
            cv.itemconfigure(ring, outline=T.ACCENTS["1D"]["main"] if c == color else "")

    def _palette_for(self, base):
        cfg = {"theme_base": base, "theme_accent_1d": self.acc1_var.get().strip(),
               "theme_accent_2d": self.acc2_var.get().strip()}
        return T.theme_palette(cfg)

    def _update_preview(self):
        try:
            base = parse_color(self.base_var.get())
        except ValueError:
            self._kind_lab.configure(text="看不懂這個顏色", fg=T.ERROR)
            return
        self._base_sw.configure(bg=base)
        self._kind_lab.configure(text=f"→ {describe_base(base)}", fg=T.MUTED)
        for var in (self.acc1_var, self.acc2_var):
            sw = self._acc_sw.get(str(var))
            if sw is not None:
                sw.configure(bg=self._safe(var.get(), T.CARD))
        t = self._palette_for(base)
        for w in self._preview.winfo_children():
            w.destroy()
        box = tk.Frame(self._preview, bg=t["BG"], highlightthickness=1, highlightbackground=t["BORDER"])
        box.pack(anchor="w")
        hd = tk.Frame(box, bg=t["HEADER"], width=T.px(520), height=T.px(34))
        hd.pack(fill="x")
        tk.Label(hd, text="  ◢ 低溫量測分析", bg=t["HEADER"], fg=t["HEADER_TEXT"], font=T.font(10, "bold")).pack(side="left", pady=5)
        tk.Label(hd, text=" ⚙ 設定 ", bg=t["HEADER_2"], fg=t["HEADER_TEXT"], font=T.font(9)).pack(side="right", padx=8)
        body = tk.Frame(box, bg=t["BG"], padx=10, pady=10)
        body.pack(fill="x")
        for key in ("1D", "2D"):
            a = t["ACCENTS"][key]
            card = tk.Frame(body, bg=t["CARD"], highlightthickness=1, highlightbackground=t["BORDER"], padx=10, pady=8)
            card.pack(side="left", padx=(0, 10))
            tk.Label(card, text=f"{key} 資料分析", bg=a["main"], fg=a["on"], font=T.font(9, "bold"),
                     padx=10, pady=3).pack(anchor="w")
            tk.Label(card, text="已選取的項目", bg=a["soft"], fg=a["text"], font=T.font(9), padx=8).pack(anchor="w", pady=(6, 0))
            tk.Label(card, text="一般文字　次要說明", bg=t["CARD"], fg=t["TEXT"], font=T.font(9)).pack(anchor="w", pady=(4, 0))
            tk.Label(card, text="提示文字", bg=t["CARD"], fg=t["MUTED"], font=T.font(8)).pack(anchor="w")
        self._theme_prev = tk.Label(box, bg=t["BG"], bd=0)         # v2.101.0：圖區真的長這樣（深色主題 → 深色圖區）
        self._theme_prev.pack(anchor="w", padx=10, pady=(0, 10))
        self._plot_preview(self._theme_prev, bool(t.get("dark")), small=True)

    def _plot_preview(self, label, dark, small=False):
        """用 Agg 畫一張小圖放進 label（停 150 ms 再畫，打字改顏色時不會每個字都畫一次）。"""
        if label is None:
            return
        key = "_pp_after_" + str(label)
        old = getattr(self, "_pp_jobs", {}).get(key)
        if old:
            try:
                self.win.after_cancel(old)
            except tk.TclError:
                pass

        def draw():
            try:
                if not label.winfo_exists():
                    return
                from . import minipreview as MP
                w, h = (T.px(300), T.px(150)) if small else (T.px(360), T.px(180))
                curves, labs = MP.app_curves(self.app)               # v2.102.0：畫面上選的那幾筆真的資料（沒有 → 合成的曲線）
                img = MP.photo(label, self.cycle, dark, w, h, curves=curves, labels=labs)
                label._real = bool(curves)
                label.configure(image=img)
                label._img = img                                   # 留著參照，圖才不會消失
                self._pp_drawn = getattr(self, "_pp_drawn", 0) + 1
            except Exception as e:                                 # 預覽畫不出來不影響設定
                label.configure(text=f"（預覽畫不出來：{e}）", image="")
        if not hasattr(self, "_pp_jobs"):
            self._pp_jobs = {}
        self._pp_jobs[key] = self.win.after(150, draw)

    def _choose_base(self, color):
        """點顏色 → 立刻套用到整個介面（畫面在原視窗重建，資料與選取都保留）。"""
        try:
            base = parse_color(color)
            for v in (self.acc1_var, self.acc2_var):
                if v.get().strip():
                    parse_color(v.get())
        except ValueError as e:
            messagebox.showerror("介面顏色", str(e), parent=self.win)
            return
        cfg = self.app.gui_settings
        cfg["theme_base"] = base
        cfg["theme_accent_1d"] = parse_color(self.acc1_var.get()) if self.acc1_var.get().strip() else ""
        cfg["theme_accent_2d"] = parse_color(self.acc2_var.get()) if self.acc2_var.get().strip() else ""
        cfg.pop("theme_preset", None)
        cfg.pop("theme_custom", None)
        if self.font_var.get() != (cfg.get("plot_cjk_font") or "自動"):
            cfg["plot_cjk_font"] = "" if self.font_var.get() == "自動" else self.font_var.get()
        ST.save_settings(cfg)
        geo = self.win.geometry()
        self.win.destroy()
        new_app = self.app.rebuild()
        new_app.status(f"已套用介面顏色 {base}", "ok")
        SettingsDialog(new_app, tab="外觀", geometry=geo)

    def _pick_base(self):
        c = self._choose(self._safe(self.base_var.get()), "選擇介面顏色")
        if c:
            self.base_var.set(c)
            self._choose_base(c)

    def _pick_into(self, var):
        c = self._choose(self._safe(var.get(), "#2563eb"), "選擇主色")
        if c:
            var.set(c)

    def _safe(self, c, fallback="#ffffff"):
        try:
            return parse_color(c)
        except ValueError:
            return fallback

    # ------------------------------------------------------------------ 數據顏色
    def _tab_colors(self, f):
        self._h(f, "預設顏色循環", "沒有個別指定顏色的數據，依序使用這些顏色（選取 10 筆以內、顏色設定為「自動」時）。"
                "點色塊用色盤改，或在下面直接編輯（HEX 或 R, G, B，用 ; 分開）。")
        self.cycle_frame = tk.Frame(f, bg=T.CARD)
        self.cycle_frame.pack(fill="x", pady=4)
        self.cycle_text = tk.StringVar()
        ent = ttk.Entry(f, textvariable=self.cycle_text)
        ent.pack(fill="x", pady=(6, 2))
        ent.bind("<Return>", lambda e: self._cycle_from_text())
        ent.bind("<FocusOut>", lambda e: self._cycle_from_text())
        br = tk.Frame(f, bg=T.CARD)
        br.pack(fill="x", pady=4)
        ttk.Button(br, text="恢復預設", style="Small.TButton", command=self._cycle_reset).pack(side="left")
        ttk.Button(br, text="套用文字", style="Small.TButton", command=self._cycle_from_text).pack(side="left", padx=6)
        self._cycle_prev = tk.Label(f, bg=T.CARD, bd=0)           # v2.101.0：用這組顏色畫的真的圖（合成曲線）
        self._cycle_prev.pack(anchor="w", pady=(2, 6))
        self._draw_cycle()

        self._h(f, "個別數據的顏色", "在資料清單上選取 run → 按右鍵（或「● 顏色」按鈕）→ 用色盤選、輸入 HEX / RGB，"
                "或依溫度套用兩色漸層。設定會存在樣品資料夾，下次開啟還在。")
        n = len(self.app.run_colors)
        ttk.Button(f, text=f"清除這個資料庫所有自訂顏色（目前 {n} 筆）", style="Small.TButton",
                   command=self._clear_run_colors).pack(anchor="w", pady=4)

    def _draw_cycle(self):
        for w in self.cycle_frame.winfo_children():
            w.destroy()
        for i, c in enumerate(self.cycle):
            cell = tk.Frame(self.cycle_frame, bg=T.CARD)
            cell.pack(side="left", padx=3)
            self._swatch(cell, c, 5, cmd=lambda i=i: self._pick_cycle(i)).pack()
            tk.Label(cell, text=c, bg=T.CARD, fg=T.MUTED, font=T.font(8)).pack()
        self.cycle_text.set(" ; ".join(self.cycle))
        self._plot_preview(getattr(self, "_cycle_prev", None), T.DARK)

    def _pick_cycle(self, i):
        c = self._choose(self.cycle[i], f"第 {i + 1} 個顏色")
        if c:
            self.cycle[i] = c
            self._draw_cycle()

    def _cycle_from_text(self):
        try:
            cyc = [parse_color(x) for x in re.split(r"[;\n]", self.cycle_text.get()) if x.strip()]
        except ValueError as e:
            messagebox.showerror("顏色", str(e), parent=self.win)
            return
        if cyc:
            self.cycle = cyc
            self._draw_cycle()

    def _cycle_reset(self):
        self.cycle = list(DEFAULT_CYCLE)
        self._draw_cycle()

    def _clear_run_colors(self):
        if self.app.run_colors and messagebox.askyesno("清除顏色", "確定清除這個資料庫所有自訂的數據顏色？",
                                                       parent=self.win):
            self.app.set_run_colors({r: None for r in list(self.app.run_colors)})

    # ------------------------------------------------------------------ 資料與輸出
    def _tab_data(self, f):
        s = self.app.settings
        self._h(f, "資料夾", "所有樣品資料夾的最上層。上方的資料庫下拉選單與資料總表會從這裡往下找 .db。")
        row = tk.Frame(f, bg=T.CARD)
        row.pack(fill="x")
        self.root_var = tk.StringVar(value=s.get("data_root", ""))
        ttk.Entry(row, textvariable=self.root_var).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="瀏覽…", style="Small.TButton", command=self._browse_root).pack(side="left", padx=6)

        self.restore_view = tk.BooleanVar(value=self.app.gui_settings.get("restore_view", True))
        WrapCheck(f, wraplength=T.px(760), text="開啟資料庫時回到上次的畫面（1D/2D、功能、選的 run、篩選）",
                        variable=self.restore_view).pack(anchor="w", pady=(6, 0))
        live_row = tk.Frame(f, bg=T.CARD)
        live_row.pack(fill="x", pady=(4, 0))
        tk.Label(live_row, text="量測中自動更新：每", bg=T.CARD, fg=T.MUTED).pack(side="left")
        self.live_var = tk.StringVar(value=str(self.app.live_s()))
        ttk.Combobox(live_row, textvariable=self.live_var, values=[str(x) for x in self.app.LIVE_CHOICES],
                     width=5).pack(side="left", padx=6)
        tk.Label(live_row, text="秒看一次資料庫（量測中想看得更即時就調小；資料庫放在網路磁碟時別太小）",
                 bg=T.CARD, fg=T.FAINT, font=T.font(8)).pack(side="left")
        self._h(f, "效能（舊電腦）", "電腦比較舊、資料庫很大時，這裡可以讓軟體比較不卡、不會因為記憶體不足而閃退。")
        from ..core import sysinfo
        lite_row = tk.Frame(f, bg=T.CARD)
        lite_row.pack(fill="x")
        tk.Label(lite_row, text="舊電腦模式", bg=T.CARD, fg=T.MUTED).pack(side="left")
        self.lite_var = tk.StringVar(value=self.app.gui_settings.get("lite_mode", "自動"))
        ttk.Combobox(lite_row, textvariable=self.lite_var, values=["自動", "開", "關"], state="readonly",
                     width=6).pack(side="left", padx=8)
        auto_on = sysinfo.is_old_pc()
        tk.Label(lite_row, text=f"這台電腦：{sysinfo.describe()}（自動 = {'開' if auto_on else '關'}）",
                 bg=T.CARD, fg=T.FAINT, font=T.font(8)).pack(side="left")
        tk.Label(f, text="舊電腦模式：螢幕上超過 4000 點的線先抽點顯示（尖峰保留，存圖仍用全部的點）、"
                         "縮圖不預先算、資料快取上限較小。", bg=T.CARD, fg=T.FAINT, font=T.font(8),
                 justify="left", wraplength=T.px(520)).pack(anchor="w")
        cache_row = tk.Frame(f, bg=T.CARD)
        cache_row.pack(fill="x", pady=(4, 0))
        tk.Label(cache_row, text="資料快取上限 (MB)", bg=T.CARD, fg=T.MUTED).pack(side="left")
        self.cache_var = tk.StringVar(value=str(self.app.gui_settings.get("cache_mb", "自動")))
        ttk.Combobox(cache_row, textvariable=self.cache_var, values=["自動", "256", "512", "1024", "2048"],
                     width=8).pack(side="left", padx=8)
        tk.Label(cache_row, text=f"目前：{self.app.cache.usage_text()}", bg=T.CARD, fg=T.FAINT,
                 font=T.font(8)).pack(side="left")
        from . import perf_ui                                 # v2.104.0：最近一週最慢的 5 件事（不用靠 AI 讀）
        wrow = tk.Frame(f, bg=T.CARD)
        wrow.pack(fill="x", pady=(8, 0))
        tk.Label(wrow, text="最近 7 天最慢的 5 件事", bg=T.CARD, fg=T.TEXT, font=T.font(10, "bold")).pack(side="left")
        wb = ttk.Button(wrow, text="⏱ 效能報告", style="Small.TButton", command=self.app.open_perf_report)
        wb.pack(side="left", padx=8)
        Tooltip(wb, "完整的：最慢的動作、畫面卡住的紀錄、開啟軟體每一步花多久（可以複製給 Claude）")
        self.week_lab = tk.Label(f, text=perf_ui.week_summary(self.app), bg=T.CARD, fg=T.MUTED, font=T.font(9),
                                 justify="left", anchor="w", wraplength=T.px(520))
        self.week_lab.pack(anchor="w", pady=(2, 6))
        self.png_prov = tk.BooleanVar(value=self.app.gui_settings.get("png_provenance", True))
        WrapCheck(f, wraplength=T.px(760), text="存 PNG 時把「這張圖怎麼做的」寫進圖檔（run、功能、參數；不含名字和資料夾路徑），之後可以從圖檔還原",
                        variable=self.png_prov).pack(anchor="w")
        # v2.115.0：圖上的處理標籤（「原始」、「平滑 5 · 扣背景 · B − B₀」）
        self.proc_tags = tk.BooleanVar(value=self.app.gui_settings.get("proc_tags", True))
        WrapCheck(f, wraplength=T.px(760), text="圖上標出有作用的處理（減平均、平滑、扣背景、B − B₀…；原始資料模式標「原始」）：接在標題後面，沒有標題時寫在右上角",
                        variable=self.proc_tags).pack(anchor="w")
        self.proc_tags_save = tk.BooleanVar(value=self.app.gui_settings.get("proc_tags_save", True))
        WrapCheck(f, wraplength=T.px(760), text="存圖、複製圖時也留著這些字（關掉 = 只在畫面上看得到）",
                        variable=self.proc_tags_save).pack(anchor="w")
        self.proc_tags_name = tk.BooleanVar(value=self.app.gui_settings.get("proc_tags_name", False))
        WrapCheck(f, wraplength=T.px(760), text="存圖的預設檔名後面加上處理（例如 run9_色圖_平滑5_扣背景.png、…_原始.png）",
                        variable=self.proc_tags_name).pack(anchor="w")
        self.fit_resid = tk.BooleanVar(value=self.app.gui_settings.get("fit_resid", True))
        WrapCheck(f, wraplength=T.px(760), text="擬合的圖在角落畫殘差小圖（自動放在資料點最少的角落；放進簡報不想要就關掉）",
                        variable=self.fit_resid).pack(anchor="w")
        self.follow_new = tk.BooleanVar(value=self.app.gui_settings.get("follow_new", False))
        WrapCheck(f, wraplength=T.px(760), text="🔴 跟著量：量測中有新的 run 就自動選它、畫它（要勾上方的「量測中自動更新」）",
                        variable=self.follow_new).pack(anchor="w")
        self.copy_transparent = tk.BooleanVar(value=self.app.gui_settings.get("copy_transparent", False))
        WrapCheck(f, wraplength=T.px(760), text="⧉ 複製圖用透明背景（貼到有底色的簡報不用去背；存檔不受影響）",
                        variable=self.copy_transparent).pack(anchor="w")
        self.row_thumbs = tk.BooleanVar(value=self.app.gui_settings.get("row_thumbs", True))
        WrapCheck(f, wraplength=T.px(760), text="滑鼠停在清單某一列時顯示那一筆的小縮圖（1D 曲線、2D 微分色圖）",
                        variable=self.row_thumbs).pack(anchor="w")
        lrow = tk.Frame(f, bg=T.CARD)                      # v2.100.0：圖例放哪（窄螢幕自動放到圖下面）
        lrow.pack(anchor="w", pady=(2, 0))
        tk.Label(lrow, text="疊圖的圖例：", bg=T.CARD, fg=T.TEXT, font=T.font(10)).pack(side="left")
        self.legend_place = tk.StringVar(value={"auto": "自動（圖窄的時候放到圖下面）", "right": "一律放右邊",
                                                "below": "一律放下面"}.get(self.app.gui_settings.get("legend_place", "auto"),
                                                                       "自動（圖窄的時候放到圖下面）"))
        ttk.Combobox(lrow, textvariable=self.legend_place, state="readonly", width=26,
                     values=["自動（圖窄的時候放到圖下面）", "一律放右邊", "一律放下面"]).pack(side="left")
        self.fast_preview = tk.BooleanVar(value=self.app.gui_settings.get("fast_preview", True))
        WrapCheck(f, wraplength=T.px(760), text="快速預覽：結構一樣的圖先用上次的排版畫出來，停下來 0.45 秒後再完整排版",
                        variable=self.fast_preview).pack(anchor="w")
        self.auto_stack = tk.BooleanVar(value=self.app.gui_settings.get("auto_stack", True))
        WrapCheck(f, wraplength=T.px(760), text="圖的欄位太窄時，左右並排的多張圖自動改成上下排（拉寬後自動回來）",
                        variable=self.auto_stack).pack(anchor="w")
        self.db_picker = tk.BooleanVar(value=self.app.gui_settings.get("db_picker", True))
        WrapCheck(f, wraplength=T.px(760), text="點上方「資料庫」選單時用可以打字搜尋、⭐ 常用排前面的小視窗（關掉 = 原本的下拉選單）",
                        variable=self.db_picker).pack(anchor="w")
        sdf = tk.Frame(f, bg=T.CARD)
        sdf.pack(anchor="w")
        tk.Label(sdf, text="開軟體時先開：", bg=T.CARD, fg=T.TEXT).pack(side="left")
        self.start_db = tk.StringVar(value=self.app.gui_settings.get("start_db", "上次開的"))
        ttk.Combobox(sdf, textvariable=self.start_db, values=("上次開的", "最新的"), state="readonly",
                     width=10).pack(side="left", padx=(4, 0))
        tk.Label(sdf, text="（最新的 = 最後修改的資料庫，例如正在量的）", bg=T.CARD, fg=T.FAINT, font=T.font(9)).pack(side="left")
        self.bg_three = tk.BooleanVar(value=self.app.gui_settings.get("bg_three", True))
        WrapCheck(f, wraplength=T.px(760), text="底色只用三種：視窗、白色卡片、強調色淡底（關掉 = 以前好幾種很接近的灰；重新開啟後生效）",
                        variable=self.bg_three).pack(anchor="w")
        self.fig_by_date = tk.BooleanVar(value=self.app.gui_settings.get("fig_by_date", True))
        WrapCheck(f, wraplength=T.px(760), text="存圖、CSV 預設放在 01 Figure\\gui\\日期 資料夾（一天一個；關掉 = 全部放在 gui）",
                        variable=self.fig_by_date).pack(anchor="w")
        self.auto_width = tk.BooleanVar(value=self.app.gui_settings.get("auto_width", True))
        WrapCheck(f, wraplength=T.px(760), text="視窗窄的時候左欄自動縮成圖示、中欄變窄，圖至少佔一半寬度（變寬會展開回來）",
                        variable=self.auto_width).pack(anchor="w")
        self.big_plot = tk.BooleanVar(value=self.app.gui_settings.get("big_plot", True))
        WrapCheck(f, wraplength=T.px(760), text="圖放大：1600、1920 寬的螢幕左欄也縮成圖示，視窗不高時結果收成一行（關掉 = 以前的樣子）",
                        variable=self.big_plot).pack(anchor="w")
        self.plot_font_same = tk.BooleanVar(value=self.app.gui_settings.get("plot_font_same", True))
        WrapCheck(f, wraplength=T.px(760), text="圖上的英文、數字也用中文字型（「Ic（μA）」字型一致；關掉 = 英文用 DejaVu Sans）",
                        variable=self.plot_font_same).pack(anchor="w")
        self.mono_icons = tk.BooleanVar(value=self.app.gui_settings.get("mono_icons", True))
        WrapCheck(f, wraplength=T.px(760), text="圖示用單色字形（不用彩色 emoji：Windows、Mac 一樣大小，舊電腦不會變方框；重開軟體後生效）",
                        variable=self.mono_icons).pack(anchor="w")
        self.health_marks = tk.BooleanVar(value=self.app.gui_settings.get("health_marks", True))
        WrapCheck(f, wraplength=T.px(760), text="資料體檢：清單上可能有問題的 run 標「△」（點數太少、中斷、跳點多、lock-in 相位偏、掃太快）",
                        variable=self.health_marks).pack(anchor="w")
        self.feat_frequent = tk.BooleanVar(value=self.app.gui_settings.get("feat_frequent", True))
        WrapCheck(f, wraplength=T.px(760), text="左邊功能清單最上面顯示「★ 常用」（這台電腦用得最多的 3 個功能）",
                        variable=self.feat_frequent).pack(anchor="w")
        self.feat_fold = tk.BooleanVar(value=self.app.gui_settings.get("feat_fold", True))
        WrapCheck(f, wraplength=T.px(760), text="左邊功能清單：現在選的用不到的收成一列「其他 N 個」（點開看得到每一個和原因）",
                        variable=self.feat_fold).pack(anchor="w")
        self.rows_one = tk.BooleanVar(value=bool(self.app._rows_exclusive()))
        WrapCheck(f, wraplength=T.px(760), text="樣式 / 多張圖 / 通用三列一次只展開一列（小螢幕預設打開，圖才不會被擠掉）",
                        variable=self.rows_one).pack(anchor="w")

        self._h(f, "輸出", "「存圖」的解析度，以及批次分析輸出的圖檔格式。")
        grid = tk.Frame(f, bg=T.CARD)
        grid.pack(fill="x")
        tk.Label(grid, text="解析度 (dpi)", bg=T.CARD, fg=T.MUTED).grid(row=0, column=0, sticky="w", pady=3)
        self.dpi_var = tk.StringVar(value=str(s.get("dpi", 300)))
        ttk.Spinbox(grid, from_=72, to=1200, increment=50, width=8, textvariable=self.dpi_var).grid(row=0, column=1, padx=8)
        tk.Label(grid, text="批次圖檔格式", bg=T.CARD, fg=T.MUTED).grid(row=1, column=0, sticky="w", pady=3)
        self.fmt_var = tk.StringVar(value=s.get("fig_format", "png"))     # 沒選過 → png；選過的照舊
        ttk.Combobox(grid, textvariable=self.fmt_var, values=["png", "jpg", "pdf", "svg"], state="readonly",
                     width=8).grid(row=1, column=1, padx=8, sticky="w")
        from ..batch.runner import settings_path
        sp = settings_path()
        self._h(f, "設定檔位置", "這些設定存在你電腦的使用者資料夾，不在工具資料夾裡：換工具資料夾、從 GitHub 更新或上傳，"
                "都不會遺失也不會被上傳。")
        row2 = tk.Frame(f, bg=T.CARD)
        row2.pack(fill="x")
        tk.Label(row2, text=sp, bg=T.CARD, fg=T.TEXT, font=T.font(9)).pack(side="left")
        ttk.Button(row2, text="開啟資料夾", style="Small.TButton",
                   command=lambda: self._open(os.path.dirname(sp))).pack(side="left", padx=8)

    def _browse_root(self):
        d = filedialog.askdirectory(title="選擇資料夾", initialdir=self.root_var.get() or os.path.expanduser("~"),
                                    parent=self.win)
        if d:
            self.root_var.set(os.path.normpath(d))

    # ------------------------------------------------------------------ 啟動與安裝
    def _tab_launch(self, f):
        self._h(f, "位置", "啟動檔（run_analysis.bat）複製到任何地方都能用：每次啟動都會記下下面的程式與 Python 位置。")
        info = tk.Frame(f, bg=T.CARD)
        info.pack(fill="x")
        from ..core.registry import plugin_dir
        for r, (lab, val) in enumerate((("程式資料夾", TOOL_ROOT), ("Python", sys.executable),
                                        ("記錄與設定", log_dir()), ("外部擴充", plugin_dir()))):
            tk.Label(info, text=lab, bg=T.CARD, fg=T.MUTED, font=T.font(9)).grid(row=r, column=0, sticky="w", pady=2)
            e = ttk.Entry(info, width=70)
            e.insert(0, val)
            e.configure(state="readonly")
            e.grid(row=r, column=1, sticky="ew", padx=8, pady=2)
        info.columnconfigure(1, weight=1)

        self._h(f, "捷徑", "在開始功能表與桌面建立「低溫量測分析」（沒有黑色視窗、有圖示、可釘選到工作列）。"
                "程式資料夾搬家後，按一次「建立 / 修復」即可。")
        row = tk.Frame(f, bg=T.CARD)
        row.pack(fill="x", pady=4)
        ttk.Button(row, text="建立 / 修復捷徑", style="Ghost.TButton", command=self._install).pack(side="left")
        ttk.Button(row, text="移除捷徑", style="Ghost.TButton", command=self._uninstall).pack(side="left", padx=6)
        ttk.Button(row, text="複製啟動檔到桌面", style="Ghost.TButton", command=self._copy_bat).pack(side="left")
        row = tk.Frame(f, bg=T.CARD)
        row.pack(fill="x", pady=4)
        ttk.Button(row, text="開啟程式資料夾", style="Small.TButton",
                   command=lambda: self._open(TOOL_ROOT)).pack(side="left")
        ttk.Button(row, text="開啟記錄資料夾", style="Small.TButton",
                   command=lambda: self._open(log_dir())).pack(side="left", padx=6)
        pb = ttk.Button(row, text="開啟外部擴充資料夾", style="Small.TButton", command=self._open_plugins)
        pb.pack(side="left")
        Tooltip(pb, "自己加的分析功能（.py）放這裡：自動更新會整個換掉程式資料夾的 lta\\，放在這裡的不會消失。"
                    "寫法見程式資料夾的「擴充指南.md」4.1；放好後重新開軟體")

    def _open_plugins(self):
        from ..core.registry import plugin_dir
        d = plugin_dir()
        os.makedirs(d, exist_ok=True)
        self._open(d)

    def _capture(self, func):
        lines = []
        try:
            func(log=lines.append)
        except SystemExit as e:
            lines.append(str(e))
        except Exception as e:
            lines.append(f"失敗：{e}")
        messagebox.showinfo("捷徑", "\n".join(lines) or "完成", parent=self.win)

    def _install(self):
        from ..install import install
        self._capture(install)

    def _uninstall(self):
        from ..install import uninstall
        self._capture(uninstall)

    def _copy_bat(self):
        try:
            from ..install import _desktop_dir
            dst = os.path.join(_desktop_dir(), "run_analysis.bat")
            shutil.copy2(os.path.join(TOOL_ROOT, "run_analysis.bat"), dst)
            messagebox.showinfo("啟動檔", f"已複製到：\n{dst}\n\n這個檔案放在任何地方都能開啟選單。", parent=self.win)
        except Exception as e:
            messagebox.showerror("啟動檔", f"複製失敗：{e}", parent=self.win)

    def _open(self, path):
        try:
            os.startfile(path)
        except Exception:
            messagebox.showinfo("位置", path, parent=self.win)

    # ------------------------------------------------------------------ 更新
    def _tab_update(self, f):
        from .. import updater
        rel = updater.read_release()
        running = getattr(self.app, "_running_version", rel.get("version", "?"))
        disk = rel.get("version", "?")
        self._h(f, "版本", None)
        tk.Label(f, text=f"目前版本　v{running}", bg=T.CARD, fg=T.TEXT, font=T.font(11)).pack(anchor="w")
        if updater.parse_version(disk) != updater.parse_version(running):
            row = tk.Frame(f, bg=T.CARD)
            row.pack(fill="x", pady=(2, 2))
            tk.Label(row, text=f"資料夾裡已經是 v{disk}（覆蓋了新檔案但軟體還沒重開）", bg=T.CARD, fg=T.WARNING,
                     font=T.font(9, "bold")).pack(side="left")
            ttk.Button(row, text="重新開啟以套用", style="Accent.TButton",
                       command=lambda: (self.win.destroy(), self.app.restart())).pack(side="left", padx=8)
        repo = rel.get("repo") or "（尚未設定）"
        tk.Label(f, text=f"更新來源　github.com/{repo}　分支 {rel.get('branch', 'main')}", bg=T.CARD,
                 fg=T.MUTED).pack(anchor="w", pady=(2, 8))
        self.auto_upd = tk.BooleanVar(value=self.app.gui_settings.get("auto_update_check", True))
        WrapCheck(f, wraplength=T.px(760), text="開啟軟體時與執行中（每 30 分鐘）自動檢查更新", variable=self.auto_upd).pack(anchor="w")
        self.offline = tk.BooleanVar(value=self.app.offline_mode())
        WrapCheck(f, wraplength=T.px(760), text="✈ 離線模式（只在收更新、你自己按的時候連網）", variable=self.offline,
                        command=lambda: self.app.set_offline_mode(self.offline.get())).pack(anchor="w")
        tk.Label(f, text="打開後不自動檢查更新、Telegram 通知先存在本機；按「收更新」「立即檢查更新」或狀態列右下角的"
                 "「立刻同步」才連網。量測電腦可以一直開著；同一台電腦的 Magic Tool 也會一起切換。",
                 bg=T.CARD, fg=T.MUTED, font=T.font(9), justify="left", wraplength=T.px(620)).pack(anchor="w", padx=(22, 0))
        self.show_new = tk.BooleanVar(value=self.app.gui_settings.get("show_whats_new", True))
        WrapCheck(f, wraplength=T.px(760), text="更新後第一次開啟時，顯示「這版新增了什麼」", variable=self.show_new).pack(anchor="w")
        self.no_countdown = tk.BooleanVar(value=bool(self.app.gui_settings.get("restart_no_countdown")))   # v2.92.0
        WrapCheck(f, wraplength=T.px(760), text="收了新版時直接關掉舊的、開新版（不倒數 10 秒）", variable=self.no_countdown).pack(anchor="w")
        row = tk.Frame(f, bg=T.CARD)
        row.pack(fill="x", pady=8)
        ttk.Button(row, text="立即檢查更新", style="Ghost.TButton",
                   command=lambda: self.app.check_update(manual=True)).pack(side="left")
        ttk.Button(row, text="還原上一版", style="Ghost.TButton", command=self._rollback).pack(side="left", padx=6)
        rrow = tk.Frame(f, bg=T.CARD)
        rrow.pack(fill="x", pady=(0, 4))
        ttk.Button(rrow, text="📦 打包錯誤記錄", style="Ghost.TButton", command=self._bug_report).pack(side="left")
        tk.Label(rrow, text="軟體出錯或閃退時按這裡：把錯誤記錄與環境資訊壓成一個 zip（不含量測資料），\n"
                 "再用 Email / Teams / LINE 傳給維護者。", bg=T.CARD, fg=T.MUTED, justify="left",
                 font=T.font(9)).pack(side="left", padx=10)
        if updater.is_dev_folder():
            prow = tk.Frame(f, bg=T.CARD)
            prow.pack(fill="x", pady=(2, 4))
            ttk.Button(prow, text="📥 收更新", style="Accent.TButton",
                       command=lambda: self.app.spawn_console("receive", pause=True)).pack(side="left")
            ttk.Button(prow, text="⬆ 發佈我自己的修改", style="Ghost.TButton",
                       command=lambda: self.app.spawn_console("publish", pause=True)).pack(side="left", padx=(6, 0))
            pend = getattr(self.app, "_pending_info", None)
            if pend and pend.get("ahead"):
                state = f"GitHub 上有待發佈的 v{pend.get('version') or '?'}，按「📥 收更新」發佈"
            elif pend is not None:
                state = "目前沒有待發佈的更新"
            else:
                state = ""
            tk.Label(prow, text=(state + "\n" if state else "") +
                     "📥 收更新 = Claude 推到 pending 的更新（同 收更新.bat）；⬆ = 你自己改的程式（同 publish.bat）。\n"
                     "兩者都會先自我測試、再用你的私鑰簽章才上傳。直接用 GitHub Desktop 推上去的版本沒有簽章，"
                     "同事的軟體不會安裝。", bg=T.CARD, fg=T.MUTED, justify="left", font=T.font(9),
                     wraplength=T.px(620)).pack(side="left", padx=10)
        self._h(f, "更新記錄", None)
        box = ScrollFrame(f, bg=T.CARD)
        box.pack(fill="both", expand=True)
        body = box.body
        body.columnconfigure(1, weight=1)
        r = 0
        for k, (v, d, notes) in enumerate(updater.all_notes(rel)):
            cur = updater.parse_version(v) == updater.parse_version(running)
            tag = "　← 目前" if cur else ""
            tk.Label(body, text=f"v{v}" + (f"　{d}" if d else "") + tag, bg=T.CARD,
                     fg=T.ACCENTS["1D"]["text"] if k == 0 else T.TEXT, font=T.font(10, "bold"),
                     anchor="w").grid(row=r, column=0, columnspan=2, sticky="w", pady=(8 if k else 0, 2))
            r += 1
            for n in notes:
                tk.Label(body, text="‧", bg=T.CARD, fg=T.MUTED).grid(row=r, column=0, sticky="nw", padx=(6, 4))
                tk.Label(body, text=n, bg=T.CARD, fg=T.TEXT, anchor="w", justify="left",
                         wraplength=T.px(640)).grid(row=r, column=1, sticky="w")
                r += 1
        tk.Label(f, text="更新時會先把目前的程式備份到工具資料夾的 _backup\\（保留最近 3 份）；"
                 "設定、jobs 裡的設定檔、資料總表都不會被覆蓋。", bg=T.CARD, fg=T.FAINT,
                 font=T.font(9), wraplength=T.px(700), justify="left").pack(anchor="w", pady=(6, 0))

    def _bug_report(self):
        self.app.bug_report(parent=self.win)

    def _rollback(self):
        from .. import updater
        backups = updater.list_backups()
        if not backups:
            messagebox.showinfo("還原", "沒有可以還原的備份", parent=self.win)
            return
        name = os.path.basename(backups[0])
        if not messagebox.askyesno("還原", f"還原到 {name}？還原後會重新開啟軟體。", parent=self.win):
            return
        try:
            updater.rollback()
        except Exception as e:
            messagebox.showerror("還原", str(e), parent=self.win)
            return
        self.win.destroy()
        self.app.restart()

    # ------------------------------------------------------------------ 關於
    def _tab_about(self, f):
        from .. import __version__
        tk.Label(f, text="低溫量測分析", bg=T.CARD, fg=T.TEXT, font=T.font(18, "bold")).pack(anchor="w")
        tk.Label(f, text=f"Low-Temperature Analysis　版本 {__version__}", bg=T.CARD, fg=T.MUTED).pack(anchor="w")
        tk.Label(f, text="\n程式是工具資料夾裡的 Python 原始檔（lta\\），修改後重新開啟即生效。\n"
                 "新增分析功能、新的量測方式請看工具資料夾裡的「擴充指南.md」。", bg=T.CARD, fg=T.TEXT,
                 justify="left").pack(anchor="w")
        bar = tk.Frame(f, bg=T.CARD)
        bar.pack(anchor="w", pady=(12, 0))
        for text, cmd, tip in (("📦 匯出設定包", self.app.export_settings_pack,
                                "樣式、分析組合、範本、釘選…打包成一個 zip（不含 token、密碼、這台電腦的路徑）"),
                               ("📥 匯入設定包", self.app.import_settings_pack, "換電腦、跟學長姐用一樣的設定；匯入前的設定會先備份"),
                               ("⏱ 效能報告", self.app.open_perf_report, "這台電腦最慢的動作、畫面卡住的紀錄（可以複製給 Claude）")):
            b = ttk.Button(bar, text=text, style="Small.TButton", command=cmd)
            b.pack(side="left", padx=(0, 6))
            Tooltip(b, tip)
        st = getattr(self.app, "_startup_s", None)
        if st:
            tk.Label(f, text=f"這次開啟花了 {st:.1f} 秒", bg=T.CARD, fg=T.FAINT, font=T.font(9)).pack(anchor="w", pady=(6, 0))

    # ------------------------------------------------------------------ 儲存
    def save(self, restart=False):
        self._build_all()
        cfg = self.app.gui_settings
        old_font = cfg.get("plot_cjk_font") or ""
        if hasattr(self, "font_var"):
            cfg["plot_cjk_font"] = "" if self.font_var.get() == "自動" else self.font_var.get()
        self._cycle_from_text()
        cfg["cycle"] = list(self.cycle)
        if hasattr(self, "auto_upd"):
            cfg["auto_update_check"] = bool(self.auto_upd.get())
        if hasattr(self, "show_new"):
            cfg["show_whats_new"] = bool(self.show_new.get())
        if hasattr(self, "no_countdown"):
            cfg["restart_no_countdown"] = bool(self.no_countdown.get())
        if hasattr(self, "restore_view"):
            cfg["restore_view"] = bool(self.restore_view.get())
        if hasattr(self, "row_thumbs"):
            cfg["row_thumbs"] = bool(self.row_thumbs.get())
        if hasattr(self, "png_prov"):
            cfg["png_provenance"] = bool(self.png_prov.get())
        if hasattr(self, "follow_new"):
            cfg["follow_new"] = bool(self.follow_new.get())
        if hasattr(self, "copy_transparent"):
            cfg["copy_transparent"] = bool(self.copy_transparent.get())
        if hasattr(self, "legend_place"):
            cfg["legend_place"] = {"一律放右邊": "right", "一律放下面": "below"}.get(self.legend_place.get(), "auto")
        if hasattr(self, "live_var"):
            try:
                cfg["live_s"] = min(max(int(float(self.live_var.get())), 1), 600)
            except (TypeError, ValueError):
                pass
        for key in ("fast_preview", "auto_stack", "auto_width", "feat_frequent", "feat_fold", "health_marks", "mono_icons", "plot_font_same",
                    "fig_by_date", "bg_three", "db_picker", "fx", "proc_tags", "proc_tags_save", "proc_tags_name",
                    "fit_resid"):
            if hasattr(self, key):
                cfg[key] = bool(getattr(self, key).get())
        if hasattr(self, "big_plot") and bool(self.big_plot.get()) != self.app.big_plot():
            self.app.set_big_plot(bool(self.big_plot.get()))
        if hasattr(self, "start_db"):
            cfg["start_db"] = self.start_db.get()
        if hasattr(self, "rows_one"):
            cfg["rows_one_at_a_time"] = bool(self.rows_one.get())
        if hasattr(self, "lite_var"):
            cfg["lite_mode"] = self.lite_var.get()
            cm = self.cache_var.get().strip()
            cfg["cache_mb"] = cm if cm and cm != "自動" else "自動"
            self.app._apply_lite_rc()
            self.app.cache.set_budget(self.app._cache_budget())
        ST.save_settings(cfg)

        # settings.toml
        from ..batch.runner import settings_path
        path = settings_path()
        try:
            root_dir = self.root_var.get().strip()
            if "'" in root_dir:
                raise ValueError("資料夾路徑不能包含單引號 '")
            dpi = int(float(self.dpi_var.get()))
            update_toml_value(path, "data_root", f"'{root_dir}'")
            update_toml_value(path, "dpi", str(dpi))
            update_toml_value(path, "fig_format", f'"{self.fmt_var.get()}"')
            changed_root = root_dir != self.app.settings.get("data_root")
            self.app.settings.update(data_root=root_dir, dpi=dpi, fig_format=self.fmt_var.get())
        except (ValueError, OSError) as e:
            messagebox.showerror("設定", f"無法寫入 settings.toml：{e}", parent=self.win)
            return

        # 立即生效：數據顏色循環、圖中字型
        T.PLOT_CYCLE = list(cfg["cycle"])
        T.PLOT_CJK_FONT = cfg.get("plot_cjk_font") or ""
        T.apply_mpl_style()
        if changed_root:
            self.app._scan_dbs()
        self.app._schedule_plot(delay=50)
        try:
            self.app._check_auto_stack()                 # 「自動上下排」開關馬上生效
        except Exception:
            _swallowed()
        try:
            self.app.apply_fx()                          # v2.115.0：外觀效果開關馬上生效
        except Exception:
            _swallowed()
        from ..core import physics as PH                 # v2.125.0：殘差小圖開關；現在這張圖有擬合就重畫
        on = bool(cfg.get("fit_resid", True))
        if on != PH.RESID_ON:
            PH.set_resid(on)
            if not restart and getattr(self.app.result, "fits", None):
                self.app.plot()
        self.win.destroy()
        if restart:
            self.app.restart()
        else:
            self.app.status("設定已儲存" + ("（字型已更換）" if old_font != (cfg.get("plot_cjk_font") or "") else ""), "ok")
