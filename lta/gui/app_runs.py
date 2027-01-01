"""主視窗的「run 清單」那一區（v2.120.0 從 gui/app.py 搬出來，只搬不改行為）。

裡面是：中間那張 run 清單——依日期 / 條件決定顯示哪些（`_visible_runs`、日期篩選）、掃描範圍欄、自動欄寬、滑鼠提示的縮圖、
資料體檢的 △、搜尋框和記住的搜尋、只看選取的、排序、欄位開關、全選 / 清除、選取之後更新功能清單（`_on_select`）。

和 app_db.py、app_cond.py 一樣是 mixin；`App` 繼承時排在前面（這些方法原本是 App 自己的）。
"""
from __future__ import annotations

import numpy as np
import re
import threading
import time
import tkinter as tk

from ..core import bgdraw as BG
from ..core.quiet import swallowed as _swallowed
from tkinter import ttk
from matplotlib.figure import Figure
from ..core import measurement as M
from ..core import snapshot as SNP
from . import crumb, shift_ui
from . import theme as T
from . import style as ST
from .widgets import one_line, text_width


class RunsMixin:
    # ================================================================== run 清單
    def _bucket_runs(self, probe=None, cat=None, cond=None):
        """量測方式 + 圖的種類 篩出來的 run（還沒套用文字篩選）。"""
        probe = probe or self.probe
        cat = cat or self.category
        cond = cond or self.cond.get(cat, "all")
        runs = [r for r in self.all_runs if r.is_2d == (cat == "2D") and r.probe == probe]
        if cond != "all":
            runs = [r for r in runs if r.condition == cond]
        return runs

    # ---------------------------------------------------------------- 📅 日期（v2.77.0，學 arbok-inspector：大的資料庫只讀選的那幾天）
    BIG_DB = 1000            # 超過這麼多筆：一開只列最近 7 天（有量的那幾天）

    def run_days(self):
        """[(日期 "YYYY-MM-DD", 筆數)]，新的在前面（這一類：1D / 2D）。"""
        cnt = {}
        for r in self._bucket_runs():
            d = (r.start or "")[:10]
            if d:
                cnt[d] = cnt.get(d, 0) + 1
        return sorted(cnt.items(), reverse=True)

    def date_ok(self, r, flt=None):
        flt = self._date_filter if flt is None else flt
        if not flt:
            return True
        d = (getattr(r, "start", "") or "")[:10]
        kind, val = flt
        if kind == "day":
            return d == val
        if kind == "days":
            days = [x for x, _n in self._all_days()][:int(val)]
            return d in days
        return val[0] <= d <= val[1] if kind == "span" else True      # 一段日子（月曆上拖過去；v2.216.0）

    def _all_days(self):
        cnt = {}
        for r in getattr(self, "all_runs", None) or []:
            d = (r.start or "")[:10]
            if d:
                cnt[d] = cnt.get(d, 0) + 1
        return sorted(cnt.items(), reverse=True)

    def date_filter_text(self):
        f = getattr(self, "_date_filter", None)
        if not f:
            return "全部日期"
        return f"只看 {f[1]}" if f[0] == "day" else f"只看 {f[1][0]} 到 {f[1][1]}" if f[0] == "span" else f"只看最近 {f[1]} 天（有量的）"

    def _filter_btn(self, b, icon, on, text=""):
        """📅、🏷：正在篩選時按鈕換成主色，不用看字就知道清單列的不是全部（v2.166.0）。"""
        try:
            b.configure(text=f"{icon} {text}" if on and text else icon, style="SmallAccent.TButton" if on else "Small.TButton")
        except (tk.TclError, AttributeError):
            _swallowed()

    def set_date_filter(self, flt):
        """None = 全部；("days", 7) = 最近 7 個有量的日子；("day", "2026-12-17") = 那一天；("span", (第一天, 最後一天)) = 一段。"""
        self._date_filter, self._date_auto = flt, False
        from .dayrail import short_filter
        self._filter_btn(self._date_btn, "📅", flt, short_filter(flt))
        self._fill_tree()
        from . import dayview
        dayview.follow(self)                                 # 選的不是這幾天的：右邊換成這幾天的小圖（v2.218.0）
        crumb.refresh(self, getattr(self, "_open_card", None) is None and self.result is not None)      # 標題下面「‹ 12/31 的小圖」
        return flt

    def date_menu(self):
        """📅：月曆（v2.216.0；以前是一串日期的選單）。"""
        from . import calendar_ui
        return calendar_ui.open_calendar(self)

    def set_day_rail(self, on):
        """清單左邊照日期分段的那一欄，開或關。記住。"""
        self.gui_settings["day_rail"] = bool(on)
        self._day_rail.fill()
        if not on:
            self._day_rail._room(back=True)
        ST.save_settings(self.gui_settings)
        self.status("清單左邊照日期分段（只量了一天的檔案不會出現）" if on else "清單左邊的日期收起來了（⊞ 可以再打開）", "ok")

    def set_set_rail(self, on):
        """清單左邊的括號（同一次量測的框在一起），開或關。記住。"""
        self.gui_settings["set_rail"] = bool(on)
        self._set_rail.fill()
        ST.save_settings(self.gui_settings)
        self.status("同一次量測的用括號框在一起（只有各量一筆的檔案不會出現）" if on else "清單左邊的括號收起來了（⊞ 可以再打開）", "ok")

    # ------------------------------------------------------------------ 🏷 只看某一組（v2.124.0）
    def group_ok(self, r, flt):
        """這一筆在不在這一組：("cd", 2) = 第 2 次降溫；("tag", "論文") = 有這個標籤；("notag",) = 沒有任何標籤；
        ("dev", run)、("wire", run, 接法) = 哪個樣品（device_ui）。"""
        if not flt:
            return True
        if flt[0] in ("dev", "wire"):
            from . import device_ui
            return device_ui.predicate(self, flt)(r)
        if flt[0] == "cd":
            return self.cooldown_of(r) == flt[1]
        tags = (getattr(self, "run_tags", None) or {}).get(r.run_id) or []
        if flt[0] == "tag":
            return flt[1] in tags
        if flt[0] == "notag":
            return not tags
        return True

    def run_groups(self):
        """現在這一類（量測方式 + 圖的種類）的 run 可以怎麼分組：
        {"n": 總數, "cooldowns": [(第幾次, 筆數)…]（照次數）, "tags": [(標籤, 筆數)…]（多的在前）, "untagged": 沒有標籤的筆數}。"""
        runs = self._bucket_runs() if self.db else []
        cds, tags, untagged = {}, {}, 0
        all_tags = getattr(self, "run_tags", None) or {}
        for r in runs:
            n = self.cooldown_of(r)
            if n:
                cds[n] = cds.get(n, 0) + 1
            ts = all_tags.get(r.run_id) or []
            if not ts:
                untagged += 1
            for t in ts:
                tags[t] = tags.get(t, 0) + 1
        return {"n": len(runs), "cooldowns": sorted(cds.items()),
                "tags": sorted(tags.items(), key=lambda kv: (-kv[1], kv[0])), "untagged": untagged}

    def group_filter_text(self):
        f = getattr(self, "_group_filter", None)
        if not f:
            return "全部（不分組）"
        if f[0] in ("dev", "wire"):
            from . import device_ui
            return device_ui.filter_text(self, f)
        return {"cd": lambda: f"第 {f[1]} 次降溫", "tag": lambda: f"標籤「{f[1]}」", "notag": lambda: "沒有標籤的"}[f[0]]()

    def set_group_filter(self, flt):
        """None = 全部；("cd", 2)；("tag", "論文")；("notag",)；("dev", run)；("wire", run, 接法)。回傳現在的篩選。"""
        self._group_filter = tuple(flt) if flt else None
        f = self._group_filter
        short = "" if not f else f"第 {f[1]} 次" if f[0] == "cd" else f[1][:8] if f[0] == "tag" else "沒標籤"
        if f and f[0] in ("dev", "wire"):
            from . import device_ui
            devs, where, _l = device_ui.index(self)
            k = where.get(int(f[1])) if f[1] is not None else None
            short = "" if self._dev_bar.winfo_manager() else device_ui.title(self, k)[:8] if k is not None else "沒寫接點"      # 上面那一列已經寫了是哪一個：不要把旁邊的選單擠掉
        self._filter_btn(self._group_btn, "🏷", f, short)
        self._fill_tree()
        if f:
            back = "，點上面的「全部」回到全部的 run" if f[0] in ("dev", "wire") and self._dev_bar.winfo_manager() else "：🏷 → 全部 取消"
            self.status(f"清單只看{self.group_filter_text()}（{len(self.tree.get_children())} 筆）{back}", "ok")
        return f

    def group_menu(self):
        """🏷：這一類的 run 依「第幾次降溫」和「標籤」各有幾筆，點一個就只看那一組。"""
        m = self.group_menu_build()
        try:
            m.tk_popup(self._group_btn.winfo_rootx(), self._group_btn.winfo_rooty() + self._group_btn.winfo_height())
        finally:
            try:
                m.grab_release()
            except Exception:
                _swallowed()

    def group_menu_build(self):
        """🏷 的選單（只建、不跳出來）。分開是因為 Windows / Mac 的 tk_popup 會等到選單關掉才回來：
        自我測試只能叫這個，叫 group_menu() 會整個卡住（v2.124.0 第一次推，雲端四台都卡到逾時）。"""
        g = self.run_groups()
        cur = getattr(self, "_group_filter", None)
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label=("✓ " if not cur else "") + f"全部（{g['n']} 筆）", command=lambda: self.set_group_filter(None))
        from . import device_ui
        has_dev = device_ui.add_menu(self, m, cur)
        if g["cooldowns"]:
            m.add_separator()
            for n, k in g["cooldowns"]:
                m.add_command(label=("✓ " if cur == ("cd", n) else "") + f"第 {n} 次降溫（{k} 筆）",
                              command=lambda n=n: self.set_group_filter(("cd", n)))
        if g["tags"]:
            m.add_separator()
            for t, k in g["tags"][:20]:
                m.add_command(label=("✓ " if cur == ("tag", t) else "") + f"🏷 {t}（{k} 筆）",
                              command=lambda t=t: self.set_group_filter(("tag", t)))
            m.add_command(label=("✓ " if cur == ("notag",) else "") + f"沒有標籤的（{g['untagged']} 筆）",
                          command=lambda: self.set_group_filter(("notag",)))
        if not g["cooldowns"] and not g["tags"] and not has_dev:
            m.add_separator()
            m.add_command(label="還沒有可以分的組：在 run 上按右鍵「🏷 標籤…」，或設定冷凍機 log（第幾次降溫）", state="disabled")
        self._last_group_menu = m
        return m

    def _visible_runs(self, search=True):
        """清單要列的 run。search=False：不管搜尋框的字（「只看」那一列要列出有哪些溫度、磁場可以選）。"""
        runs = self._bucket_runs()
        flt = getattr(self, "_date_filter", None)
        if flt and flt[0] == "days":                         # v2.103.0：「最近 N 天」的日子只算一次（以前每一筆都重算）
            days = {x for x, _n in self._all_days()[:int(flt[1])]}
            runs = [r for r in runs if (getattr(r, "start", "") or "")[:10] in days]
        elif flt:
            runs = [r for r in runs if self.date_ok(r)]
        gf = getattr(self, "_group_filter", None)            # v2.124.0：🏷 只看某一組（第幾次降溫 / 某個標籤 / 沒有標籤的）
        if gf and gf[0] in ("dev", "wire"):
            from . import device_ui
            ok_ = device_ui.predicate(self, gf)                 # 只算一次（每一筆各算一次的話 400 筆要重看 400 次描述）
            runs = [r for r in runs if ok_(r)]
        elif gf:
            runs = [r for r in runs if self.group_ok(r, gf)]
        marks = getattr(self, "run_marks", {})
        if getattr(self, "only_star_var", None) is not None and self.only_star_var.get():
            runs = [r for r in runs if marks.get(r.run_id) == "star"]
        if getattr(self, "hide_x_var", None) is not None and self.hide_x_var.get():
            runs = [r for r in runs if marks.get(r.run_id) != "x"]
        if self.gui_settings.get("hide_empty"):               # v2.153.0：藏起還沒有資料點的 run（⊞ 選單勾；正在量的那一筆不藏）
            live = self.live_run_id() if self.db else None
            runs = [r for r in runs if r.run_id == live or not self.run_is_empty(r)]
        dv = self.dir_var.get() if getattr(self, "dir_var", None) is not None else self.DIR_FILTERS[0]
        if dv != self.DIR_FILTERS[0]:                        # 只看 B⊥ / 只看 B∥
            want = "perp" if "⊥" in dv else "inplane"
            runs = [r for r in runs if self.run_field_role(r) == want]
        only = getattr(self, "_only_sel", None)
        if only is not None:                                 # 「只看選取」：只列按下時選的那幾筆（檢查有沒有選錯）
            runs = [r for r in runs if str(r.run_id) in only]
        if not search:
            return runs
        from ..core.runfilter import value_condition, split_runs
        want_, toks_ = split_runs(self.filter_var.get())     # v2.140.0：261, 289-290, 316 = 這幾筆都列出來
        if want_:
            runs = [r for r in runs if any(a <= r.run_id <= b for a, b in want_)]
        for tok in toks_:
            if tok.startswith(("#", "-#")) and len(tok.lstrip("-#")) >= 1:     # v2.77.0：#論文 = 有這個標籤；-#壞 = 沒有
                want = tok.lstrip("-#").lower()
                neg = tok.startswith("-")
                tags_ = getattr(self, "run_tags", None) or {}
                samp = any(want in t.lower() for t in self.sample_tags())      # 樣品的標籤 = 每一筆都有
                runs = [r for r in runs if neg != (samp or any(want in t.lower() for t in tags_.get(r.run_id, [])))]
                continue
            sf = self._snap_filter(tok)
            if sf is not None:                               # ⓘ 儀器設定那一欄：volt=-20..-10、frequency=17.77
                runs = [r for r in runs if sf(r.run_id)]
                continue
            m = re.fullmatch(r"(\d+)-(\d+)", tok)
            cond = None if m else value_condition(tok)
            if cond is not None:                             # BG=20、BG=-20..20、T=1..2：名稱裡的值（或溫度）
                runs = [r for r in runs if cond.match(r.exp_name, r.T_K)]
                continue
            if m:
                a, b = sorted((int(m.group(1)), int(m.group(2))))
                runs = [r for r in runs if a <= r.run_id <= b]
            elif tok.isdigit():
                runs = [r for r in runs if r.run_id == int(tok) or tok in r.exp_name]
            else:
                t = tok.lower()
                runs = [r for r in runs if t in r.exp_name.lower() or t in r.kind.lower()
                        or t in r.mode_short.lower() or t in self._mode_compact(r).lower()]
        from ..core.runfilter import voltage_settings, field_settings
        from . import offset_ui as SH
        col, desc = self._sort
        keyf = {"mk": lambda r: ({"star": 0, None: 1, "x": 2}.get(marks.get(r.run_id), 1), r.run_id),
                "run": lambda r: r.run_id, "T": lambda r: (r.T_K is None, r.T_K or 0, r.run_id),
                "pts": lambda r: r.n_points, "mode": lambda r: r.mode_short, "time": lambda r: r.start,
                "step": lambda r: self._step_key(r),
                "gv": lambda r: (not voltage_settings(r.exp_name), [v for _k, v in voltage_settings(r.exp_name)], r.run_id),
                "B": lambda r: ([(f[1], f[0]) for f in field_settings(r.exp_name)] or [(0.0, "")], r.run_id),
                "name": lambda r: r.exp_name,
                "rng": lambda r: self._range_key(r, 0), "rng2": lambda r: self._range_key(r, 1),
                "snap": lambda r: self._snap_key(r.run_id),
                "dur": lambda r: (r.duration_s if r.duration_s == r.duration_s else -1),
                "cd": lambda r: (self.cooldown_of(r) or 0, r.run_id),
                "sh": lambda r: SH.key(self, r),
                "tags": lambda r: ("、".join(self.run_tags.get(r.run_id) or []) or "\uffff", r.run_id)}.get(col, lambda r: r.run_id)
        return sorted(runs, key=keyf, reverse=desc)

    # ---------------------------------------------------------------- 資料清單：依圖的種類換欄位
    RANGE_HEADS = {"1D": ("掃描範圍", None), "2D:field": ("B 範圍", "I 範圍"), "2D:gate": ("Vg 範圍", "I 範圍"), "2D:dualgate": ("V_b 範圍", "V_t 範圍"),
                   "2D:none": ("慢軸範圍", "快軸範圍"), "2D:all": ("慢軸範圍", "快軸範圍")}

    @staticmethod
    def _range_axes(r):
        """(主要的軸, 第二個軸)：1D = 掃描軸；2D 磁場 = B、I；2D 電場 = Vg、I；其他 2D = 慢軸、快軸。"""
        sp = list(r.setpoints)
        if not sp:
            return None, None
        if len(sp) == 1:
            return sp[0], None
        u = r.units
        main = next((n for n in sp if M.is_field(n, u.get(n, ""))), None) if r.condition == "field" else None
        if main is None and r.condition in ("gate", "dualgate") and r.gate_params:
            main = r.gate_params[0]
        if main is None:
            main = sp[0]
        other = next((n for n in sp[::-1] if n != main), None)
        return main, other

    @staticmethod
    def _fmt_range(rng, unit):
        """(最小, 最大[, 路徑]) → 「−1 → +1 mA」（單向）、「±1 mA ⇄」（來回）、「0 → +1 → −1 mA」等。"""
        if not rng:
            return ""
        lo, hi = rng[0], rng[1]
        path = list(rng[2]) if len(rng) > 2 and rng[2] else []
        mx = max(abs(lo), abs(hi))
        if unit in M.UNIT_OVERRIDE or not unit or mx == 0:
            p, u = M.si_scale([lo, hi], unit)
        else:                                            # 讓數字落在 1–999：1 mA 而不是 1000 μA
            p, pre = next(((q, s_) for q, s_ in reversed(M._PREFIXES) if mx / q >= 0.9995), M._PREFIXES[0])
            u = pre + unit
        a, b = lo / p, hi / p
        signed = a < 0 < b

        def g(v, sign=signed):
            t = f"{v:.4g}"
            if sign and v > 0:
                t = "+" + t
            return t.replace("-", "−")
        unit_txt = f" {u}" if u else ""
        if a == b:
            return f"{g(a, False)}{unit_txt}"
        sym = abs(a + b) <= 1e-3 * max(abs(a), abs(b))
        span_txt = f"±{g(max(abs(a), abs(b)), False)}" if sym else f"{g(a, False)} ~ {g(b, False)}"
        if len(path) < 2:
            return span_txt + unit_txt
        pts = [x / p for x in path]
        tol = 0.02 * (b - a)
        if len(pts) == 2:                                # 單向
            return f"{g(pts[0])} → {g(pts[1])}{unit_txt}"
        back = abs(pts[-1] - pts[0]) <= tol              # 回到起點
        loops = len(pts) - 2                              # 折返次數
        if back and loops <= 2:                          # 0 → +1 → −1 → 0、−1 → +1 → −1：來回一次
            core = span_txt if sym else f"{g(a, False)} ⇄ {g(b, False)}"
            return f"{core}{unit_txt} ⇄" if sym else f"{core}{unit_txt}"
        if len(pts) <= 4:
            return " → ".join(g(x) for x in pts) + unit_txt
        return f"{span_txt}{unit_txt} ⇄×{loops}"

    def _range_cells(self, r):
        rg = getattr(r, "ranges", None)
        if rg is None:
            return "…" if r.setpoints else "", ""
        m, o = self._range_axes(r)
        return (self._fmt_range(rg.get(m), r.units.get(m, "")) if m else "",
                self._fmt_range(rg.get(o), r.units.get(o, "")) if o else "")

    @staticmethod
    def run_step(r):
        """每一步多大（SI；掃描走過的總路程 ÷ (點數 − 1)，來回掃的算整條路）。只有 1D、範圍讀到了才有；不然 None。"""
        rg, sp = getattr(r, "ranges", None), list(r.setpoints)
        if not rg or len(sp) != 1 or r.n_points < 2:
            return None
        v = rg.get(sp[0])
        if not v:
            return None
        path = list(v[2]) if len(v) > 2 and v[2] else [v[0], v[1]]
        total = sum(abs(b - a) for a, b in zip(path, path[1:]))
        return total / (r.n_points - 1) if total > 0 else None

    def _step_cell(self, r):
        """清單「每步」那一格：0.1 μA；還沒讀到範圍 →「…」；只有一點、算不出來 → 空白。
        2D（v2.150.0）：每一條掃描（快軸）的間隔，慢軸的間隔寫在滑鼠提示。"""
        if getattr(r, "ranges", None) is None:
            return "…" if len(r.setpoints) in (1, 2) else ""
        if len(r.setpoints) == 2:
            fast, _slow = self.run_steps_2d(r)
            return self._fmt_step(fast[0], r.units.get(fast[1], "")) if fast else ""
        st = self.run_step(r)
        if st is None:
            return ""
        return self._fmt_step(st, r.units.get(r.setpoints[0], ""))

    @staticmethod
    def _fmt_step(st, unit):
        p_, u_ = M.si_scale([st], unit)
        if unit and st / p_ >= 999.5:                    # 1600 nA → 1.6 μA（不要寫成 1.6e+03 nA）
            p_, pre = next(((q, s_) for q, s_ in reversed(M._PREFIXES) if st / q >= 0.9995), M._PREFIXES[-1])
            u_ = pre + unit
        return f"{st / p_:.3g} {u_}".strip()

    def run_steps_2d(self, r):
        """2D：((快軸每步, 快軸名稱), (慢軸每步, 慢軸名稱))；算不出來的那個是 None。
        快軸 = 範圍欄第二格的那個軸（compute_ranges 只留它第一條的路）；一條幾點 = 第一條的路走完用掉的點數，
        資料庫沒有直接記，用「總點數 ÷ 條數」不行（條數也不知道）→ 用 shapes（量測程式有存的話），沒有就不寫。"""
        rg, sp = getattr(r, "ranges", None) or {}, list(r.setpoints)
        if len(sp) != 2 or not rg:
            return None, None
        from ..core.db import grid_shape
        fast_name = next((n for n in sp if len(rg.get(n) or ()) > 3), None)
        if fast_name is None:
            return None, None
        slow_name = next(n for n in sp if n != fast_name)
        nf, ns = grid_shape(rg, r.n_points)
        out = []
        for name, n in ((fast_name, nf), (slow_name, ns)):
            v = rg.get(name)
            if not v or not n or n < 2:
                out.append(None)
                continue
            path = list(v[2]) if len(v) > 2 and v[2] else [v[0], v[1]]
            total = sum(abs(b - a) for a, b in zip(path, path[1:]))
            out.append((total / (n - 1), name) if total > 0 else None)
        return out[0], out[1]

    def _step_key(self, r):
        st = self.run_step(r)
        if st is None and len(r.setpoints) == 2:
            fast = self.run_steps_2d(r)[0]
            st = fast[0] if fast else None
        return (st is None, st or 0, r.run_id)

    def _step_tip(self, r):
        """滑鼠提示裡的「每步 …」：2D 兩個軸都寫（I 100 nA × B 50 μT）。"""
        if len(r.setpoints) == 2:
            parts = [f"{M.plain(M.symbol(n, r.units.get(n, '')))} {self._fmt_step(s, r.units.get(n, ''))}"
                     for s, n in (x for x in self.run_steps_2d(r) if x)]
            return " × ".join(parts)
        st = self._step_cell(r)
        return st if st and st != "…" else ""

    def _pts_cell(self, r, live_id=None):
        """清單「點數」那一格：正在量的那一筆前面加 ●（v2.150.0）。"""
        return f"● {r.n_points}" if live_id is not None and r.run_id == live_id else r.n_points

    def _range_key(self, r, k):
        ax = self._range_axes(r)[k]
        v = (getattr(r, "ranges", None) or {}).get(ax)
        return (v is None, (v[1] - v[0]) if v else 0, r.run_id)

    @staticmethod
    def _mode_compact(r):
        """清單用的短寫法：V_bottom×I→V → Vb×I→V（標題、圖上仍用完整的名字）。"""
        return r.mode_short.replace("V_bottom", "Vb").replace("V_top", "Vt")

    def _autofit_columns(self):
        """量測、範圍、T 等欄位的寬度配合內容（不會被切掉，也不會太寬）。"""
        body, head = T.font(10), T.font(9, "bold")
        cols = list(self.tree["columns"] or ())
        rows = [v for v, _t in (getattr(self, "_rows_was", None) or {}).values()]      # v2.165.0：不用一列一列問 Tk
        mine = self.gui_settings.get("tree_widths") or {}
        # v2.103.0：同一欄很多列內容一樣（模式、T、範圍…）→ 去重後才量，量過的字存起來（換字型／縮放才重量）；
        # 546 筆的資料庫這一步從 4 秒降到 0.1 秒以內
        fk = (str(body), str(head), T.PX)
        cache = getattr(self, "_fw_cache", None)
        if cache is None or cache[0] != fk:
            cache = self._fw_cache = (fk, {})
        fw = cache[1]
        if len(fw) > 5000:
            fw.clear()

        def _w(font, tag, text):
            key = (tag, text)
            v = fw.get(key)
            if v is None:
                v = fw[key] = text_width(font, text)
            return v
        for c in ("mode", "T", "sh", "B", "gv", "rng", "step", "rng2", "pts", "dur", "tags"):
            if c not in cols or c in mine:              # 自己拉過的欄寬照你的
                continue
            k = cols.index(c)
            try:
                texts = {str(v[k]) for v in rows if len(v) > k}
                w = max([_w(body, "b", t) for t in texts] or [0])
                w = max(w, _w(head, "h", str(self.tree.heading(c, "text") or "")))
            except Exception:
                continue
            self.tree.column(c, width=int(min(max(w + 2 * (4 + T.px(3)) + T.px(6), T.px(44)), T.px(270))))
        self._fit_tree_columns()

    def _apply_range_columns(self):
        kind = self._current_kind()
        h1, h2 = self.RANGE_HEADS.get(kind, ("掃描範圍", None))
        self.tree.heading("rng", text=h1)
        # 名稱裡有固定的電壓（BG_26=20V、TG=-3V）時多一欄「閘極」：一眼看出每筆是哪個電壓（可以排序）
        from ..core.runfilter import voltage_settings, field_settings
        gv = any(voltage_settings(r.exp_name) for r in self._bucket_runs()) if self.db else False
        sc = self.snap_col()
        bf = any(field_settings(r.exp_name) for r in self._bucket_runs()) if self.db else False      # v2.164.0：有一筆寫了磁場就多一欄
        self._has_B = bf
        from . import offset_ui as SH
        cols = ["mk", "run", "pts", "mode", "T"] + (["sh"] if SH.shown(self) else []) + (["B"] if bf else []) + (["gv"] if gv else []) + ["rng"] + (["step"] if not h2 else []) + (["rng2", "step"] if h2 else []) \
            + (["snap"] if sc else []) + ["time", "dur", "tags"] + (["cd"] if self._cooldowns() else []) + ["name"]
        off = self.tree_cols_off()
        cols = [c for c in cols if c not in off]
        from ..core.runfilter import OMIT
        self.tree.heading("name", text="實驗描述" + ("（有省略）" if any(k in self.desc_omit() for k in OMIT) else ""))
        if h2:
            self.tree.heading("rng2", text=h2)
        if sc:
            self.tree.heading("snap", text="ⓘ " + SNP.short_name(sc))
        self._tree_base_cols = cols
        self._fit_tree_columns()

    def _fit_tree_columns(self, event=None):
        """清單太窄時（例如筆電 125% 縮放）：先收起「時間」，再「每步」，再「I 範圍」（移到滑鼠提示），
        實驗描述欄寬度 = 剩下的空間（不夠就左右捲動）。
        v2.149.0：點數一直顯示（以前說是這樣、其實也會被收起來）；自己在「⊞ 欄位」勾過的欄不會被自動收起來。"""
        cols = list(getattr(self, "_tree_base_cols", None) or self.tree["columns"] or ())
        try:
            avail = int(self.tree.winfo_width())
        except Exception:
            avail = 0
        hidden = []
        if avail > 50:
            def width(c):
                try:
                    return int(self.tree.column(c, "width"))
                except Exception:
                    return 0
            name_min = max(T.px(150), min(self._desc_need(), int(avail * 0.55)))   # v2.75.1：描述放得下最重要
            pinned = set(self.gui_settings.get("tree_cols_on") or ())
            for drop in ("time", "step", "rng2"):
                if sum(width(c) for c in cols if c != "name") + name_min <= avail:
                    break
                if drop in cols and drop not in pinned:
                    cols.remove(drop)
                    hidden.append(drop)
            rest = avail - sum(width(c) for c in cols if c != "name") - 4
            try:
                self.tree.column("name", width=max(rest, name_min, self._desc_need()))      # 放不下就左右捲：捲到底一定看得到最後一個字（v2.164.0）
            except Exception:
                _swallowed()
        self._tree_hidden = hidden
        if cols != getattr(self, "_tree_shown", None):
            self._tree_shown = cols
            try:
                self.tree.configure(displaycolumns=cols)
            except tk.TclError:
                pass

    def _desc_need(self):
        """清單裡最長的實驗描述要多寬（像素）。"""
        try:
            from .widgets import text_width
            font = ttk.Style().lookup("Treeview", "font") or "TkDefaultFont"
            k = list(self.tree["columns"]).index("name")
            names = tuple(sorted({v[k] for v, _t in (getattr(self, "_rows_was", None) or {}).values()}, key=lambda t: (-len(t), t))[:12])
            key = (names, str(font), T.PX)
            old = getattr(self, "_desc_need_was", None)
            if old is None or old[0] != key:             # 字最多的幾個量寬度（全部的列都看；量過的字有記）
                old = self._desc_need_was = (key, max([text_width(font, t) for t in names] or [0]) + T.px(30))
            return old[1]
        except Exception:
            return T.px(150)

    def _schedule_fit_tree(self, event=None):
        job = getattr(self, "_fit_tree_job", None)
        if job is not None:
            try:
                self.root.after_cancel(job)
            except Exception:
                _swallowed()
        self._fit_tree_job = self.root.after(60, self._fit_tree_columns)

    def _row_tip_text(self, iid):
        """清單的滑鼠提示：那一筆的小縮圖（1D 曲線 / 2D 微分色圖）＋ 被收起來的欄位、放不下的實驗描述。"""
        if not self.db:
            return ""
        try:
            r = self.db.info(int(iid))
        except (KeyError, ValueError):
            return ""
        with M.holder_as(self.holder_for(r.run_id)):
            lines = [f"run {r.run_id}　{r.mode_short}" + (f"　{r.T_K:g} K" if r.T_K is not None else "")]
        warn = self.run_dir_warning(r)
        if warn:
            lines.append("⚠ " + warn)
        for h_ in self.run_health(r):                       # v2.81.0：資料體檢
            lines.append("△ " + h_)
        from . import side_ui as _SIDE
        fixed_ = _SIDE.describe(r.run_id)                    # v2.163.0：「✎ 判斷錯了…」改過的
        if fixed_:
            lines.append("✎ 判斷是你改的：" + fixed_)
        ru = getattr(r, "raw_units", None) or {}
        if ru:                                              # v2.92.0：資料庫存的是 nA、μV…，軟體換成 SI 算
            lines.append("⇄ 資料庫存的單位：" + "、".join(f"{M.plain(M.symbol(n, r.units.get(n, '')))} {u}" for n, u in ru.items())
                         + f"（軟體換成 {'、'.join(sorted({r.units.get(n, '') for n in ru}))} 再算，軸和微分都照換過的）")
        cf = getattr(r, "chan_from", None) or {}
        if cf:                                              # v2.130.0：🔌 指定通道
            lines.append("🔌 指定的通道：" + "、".join(f"{M.plain(M.symbol(n, r.units.get(n, '')))} ← {t}" for n, t in cf.items()))
        from . import offset_ui as SH
        tell = SH.FS.explain(SH.of(self, r.run_id))         # v2.185.0：這張圖偏移多少、怎麼算的
        if tell:
            lines.append("↔ " + tell)
        if self.run_no_iac(r):
            lines.append("〰? 有 lock-in 通道，但找不到交流激發 I_ac（儀器設定沒有 appl_current_AC、名稱和檔名也沒寫 lockin_…）："
                         "右鍵或「▾ 工具 →〰 每筆的激發振幅」填")
        m, o = self._range_axes(r)
        rg = r.ranges or {}
        for ax_name in (m, o):
            if ax_name and rg.get(ax_name):
                lines.append(f"{M.plain(M.symbol(ax_name, r.units.get(ax_name, '')))}：{self._fmt_range(rg[ax_name], r.units.get(ax_name, ''))}")
        from ..core.runfilter import voltage_text, field_text
        if field_text(r.exp_name):
            lines.append(f"名稱裡的磁場：{field_text(r.exp_name)}")
        if voltage_text(r.exp_name):
            lines.append(f"名稱裡的電壓：{voltage_text(r.exp_name)} V")
        st_ = self._step_tip(r)
        if self.run_is_empty(r):                            # v2.150.0
            lines.append("還沒有資料點（還沒開始量、正在量第一個點，或量測被中斷）：一次選很多筆時這一筆會略過")
        elif r.run_id == self.live_run_id():
            lines.append("● 正在量")
        lines.append(f"{r.n_points} 點" + (f"　每步 {st_}" if st_ else "") + f"　{r.start}")
        if r.exp_name:
            lines.append(self.desc_shown(r))
            if r.raw_name or str(r.run_id) in self._desc_fixes():
                lines.append(f"（原本的描述：{r.raw_name or r.exp_name}）")
        img = self._thumb_for(r) if self.gui_settings.get("row_thumbs", True) else None
        if img is None and r.setpoints and self.gui_settings.get("row_thumbs", True):
            lines.append("（縮圖畫好後會自動出現）")
        return "\n".join(lines), img

    THUMB_KEEP = 300

    def _thumb_for(self, r):
        """一筆 run 的小縮圖（tk.PhotoImage）；還沒畫過 → 在背景讀檔、畫好再補上，先回 None（滑鼠停留時不會卡住）。"""
        import base64
        key = (int(r.run_id), r.n_points)
        imgs = self.__dict__.setdefault("_thumbs", {})
        if key in imgs:
            return imgs[key]
        png = self._thumb_png.get(key)
        if png is None:
            self._thumb_background(r)
            return None
        img = None
        if png:
            try:
                img = tk.PhotoImage(master=self.root, data=base64.b64encode(png).decode("ascii"))
            except Exception:
                img = None
        if len(imgs) > 200:                        # 不要無限長大
            imgs.pop(next(iter(imgs)))
        imgs[key] = img
        return img

    def _thumb_ahead(self, iid):
        """滑鼠停在清單的一列 0.12 秒：先在背景把縮圖畫好，提示出現時就有圖（v2.165.0）。
        以前是開檔時把每一筆都先畫好：400 筆要 25 秒，那段時間點什麼都慢。"""
        if not self.db or not self.gui_settings.get("row_thumbs", True):
            return
        try:
            r = self.db.info(int(iid))
        except (KeyError, ValueError):
            return
        if r.setpoints and not self.run_is_empty(r) and (int(r.run_id), r.n_points) not in self._thumb_png:
            self._thumb_background(r)

    def _keep_thumb(self, have, key, png):
        """小圖留在記憶體裡（最多 THUMB_KEEP 張，舊的先丟）。可以在背景叫。have：開始畫的時候的 _thumb_png。"""
        have[key] = png
        while len(have) > self.THUMB_KEEP:
            try:
                have.pop(next(iter(have)), None)
            except (StopIteration, RuntimeError):
                break

    def _thumb_background(self, r):
        key = (int(r.run_id), r.n_points)
        if key in self._thumb_busy or not self.db:
            return
        self._thumb_busy.add(key)
        db, cache, have = self.db, self.cache, self._thumb_png      # 中間換了資料庫：放回原本那一份，不會變成別的檔案同一個編號的圖

        def work():
            try:
                ds = cache.get(key[0]) or db.load(key[0])
                got = self._thumb_png_bytes(ds, r)
            except Exception:
                got = b""
            finally:
                self._thumb_busy.discard(key)
            self._keep_thumb(have, key, got)
            self._queue.put(("thumb", key[0]))
        BG.start(work, "thumb")

    def _thumb_ready(self, rid):
        """背景畫好縮圖：如果滑鼠還停在那一列，就把提示重新顯示（這次有縮圖）。"""
        tip = getattr(self, "_row_tip", None)
        if tip is not None and tip.win is not None and tip.row == str(rid):
            tip.refresh()

    def _render_thumb(self, ds, r):
        import base64
        png = self._thumb_png_bytes(ds, r)
        return tk.PhotoImage(master=self.root, data=base64.b64encode(png).decode("ascii"))

    def _thumb_png_bytes(self, ds, r, size=None, back=None, titled=True):
        """縮圖的 PNG（可以在背景執行緒呼叫：只用 Figure + Agg，不碰 Tk）。size = (寬, 高) 像素（v2.82.0：Telegram 用大一點的）。
        back：放在畫面上的卡片裡，底色跟著介面（字也照介面放大；v2.216.0）。titled=False：不寫「log₁₀|沿快軸微分|」（很多張排在一起，上面說一次就好）。"""
        import base64
        import io
        import numpy as np
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        w, h = size or (T.px(230), T.px(140))
        dpi = 100 if back is None else 100 * T.PX
        fig = Figure(figsize=(w / dpi, h / dpi), dpi=dpi, facecolor=back or ("white" if size else T.CARD))
        FigureCanvasAgg(fig)
        two = len(ds.setpoints) > 1 and titled
        room = [0.17, 0.2, 0.79, 0.68 if two else 0.75]
        if back:                                             # 卡片比清單旁邊的小圖大：邊上只留放得下刻度和軸名稱的寬度
            left, low, right, up = (k * T.PX for k in (50, 32, 8, 20 if two else 8))
            room = [left / w, low / h, 1 - (left + right) / w, 1 - (low + up) / h]
        ax = fig.add_axes(room, facecolor=T.PLOT_DARK["bg"] if T.DARK and (size is None or back) else "white")
        fs = 6.5 if size is None else 7.5 if back else 9
        if len(ds.setpoints) == 1:
            c = ds.curve()
            x, y = np.asarray(c.x.values, float), np.asarray(c.y.values, float)
            px_, ux = M.si_scale(x, c.x.unit)
            py_, uy = M.si_scale(y, c.y.unit)
            col = self.run_colors.get(r.run_id, T.PLOT_CYCLE[0])
            from ..analysis1d._common import split_sweep, SWEEP_MODES
            fx, fy, bx, by = split_sweep(x / px_, y / py_, SWEEP_MODES[0])
            ax.plot(fx, fy, color=col, lw=1.0)
            if len(bx):
                ax.plot(bx, by, color=col, lw=1.0, ls="--")
            ax.set_xlabel(f"{M.plain(M.symbol(c.x.name, c.x.unit))} ({ux})", fontsize=fs, labelpad=1)
            ax.set_ylabel(f"{M.plain(M.symbol(c.y.name, c.y.unit))} ({uy})", fontsize=fs, labelpad=1)
        else:
            mp = ds.map2d()
            S, F, Z = (np.asarray(a.values, float) for a in (mp.slow, mp.fast, mp.z))
            n = F.shape[1] // 75                                  # 小圖一百多個像素高：點很多的，相鄰幾點先平均再微分，雜訊小四倍（v2.218.0）
            if n > 1:
                F, Z = (np.where(ok.all(axis=2), np.nansum(np.where(ok, a, 0), axis=2) / n, np.nan)
                        for a in (q[:, :q.shape[1] // n * n].reshape(q.shape[0], -1, n) for q in (F, Z)) for ok in (np.isfinite(a),))
            with np.errstate(divide="ignore", invalid="ignore"):
                dF = np.gradient(F, axis=1)
                D = np.gradient(Z, axis=1) / np.where(dF == 0, np.nan, dF)       # 沿快軸微分（例如 dV/dI）
            with np.errstate(divide="ignore", invalid="ignore"):
                D = np.log10(np.abs(D))                          # 和 notebook 一樣看 log10|dV/dI|，弱的結構也看得到
            D[~np.isfinite(D)] = np.nan
            fin = D[np.isfinite(D)]
            lo, hi = (np.percentile(fin, [2, 98]) if fin.size else (0, 1))
            low = D[:, np.argsort(np.abs(F[0]))[:max(F.shape[1] // 5, 3)]]      # 電流最小的五分之一：超導的只有雜訊，取 log 之後整片都是花的
            low = low[np.isfinite(low)]
            if mp.fast.unit == "A" and low.size and hi - (np.median(low) + 0.6) > 1:      # 雜訊以下畫成同一個顏色（v2.218.0）；不是超導的不動
                lo = max(lo, np.median(low) + 0.6)
            ps, us = M.si_scale(S, mp.slow.unit)
            pf, uf = M.si_scale(F, mp.fast.unit)
            s1, f1 = S[:, 0] / ps, F[0] / pf
            ext = (min(s1[0], s1[-1]), max(s1[0], s1[-1]), min(f1[0], f1[-1]), max(f1[0], f1[-1]))
            img = D.T
            if s1[0] > s1[-1]:
                img = img[:, ::-1]
            if f1[0] > f1[-1]:
                img = img[::-1, :]
            ax.imshow(img, origin="lower", aspect="auto", extent=ext, cmap="inferno",
                      vmin=lo, vmax=hi if hi > lo else lo + 1, interpolation="nearest")
            ax.set_xlabel(f"{M.plain(M.symbol(mp.slow.name, mp.slow.unit))} ({us})", fontsize=fs, labelpad=1)
            ax.set_ylabel(f"{M.plain(M.symbol(mp.fast.name, mp.fast.unit))} ({uf})", fontsize=fs, labelpad=1)
            if two:
                ax.set_title("log₁₀|沿快軸微分|", fontsize=fs, pad=2)
            ax.grid(False)
        ax.tick_params(labelsize=fs - 0.5, length=2, pad=1)
        for sp in ax.spines.values():
            sp.set_linewidth(0.6)
        from ..core import mathsafe as MS
        MS.fix_glyphs(fig)
        buf = io.BytesIO()
        fig.savefig(buf, format="png", dpi=dpi, facecolor=fig.get_facecolor())
        return buf.getvalue()

    def _update_range_cells(self, ids=None):
        """背景讀完資料後補上範圍、每步、「△」、變淡（不重建清單、不影響選取）。ids = 只看這幾筆（None = 整張清單）。
        v2.165.0：以前背景每讀 10 筆就把整張清單從頭檢查一次，400 筆的資料庫每次重新整理要檢查 40 次。"""
        if not self.db:
            return
        self._refresh_rows([int(i) for i in self.tree.get_children()] if ids is None else ids, tidy=False)
        job = getattr(self, "_autofit_job", None)
        if job is None:                                      # 欄寬等一批都補完再調一次（不要每一筆都重算）
            self._autofit_job = self.root.after(150, self._autofit_later)

    def _autofit_later(self):
        self._autofit_job = None
        if not self._dead:
            self._autofit_columns()

    # ---------------------------------------------------------------- v2.81.0：資料體檢（清單的「△」）
    def run_health(self, r):
        """這一筆可能有問題的地方（文字 list）；core/health。讀過資料的才有跳點、相位、空的點。"""
        if not self.gui_settings.get("health_marks", True) or not self.db:
            return []
        from ..core import health as HC
        key = (self.db.path, int(r.run_id))
        h = (getattr(self, "_health", None) or {}).get(key) or {}
        lr = getattr(self, "_last_rid", None)
        if lr is None or lr[0] != len(self.all_runs):
            lr = self._last_rid = (len(self.all_runs), max((int(x.run_id) for x in self.all_runs), default=-1))
        last = int(r.run_id) == lr[1]
        out = HC.meta_checks(r, tau=h.get("tau"), live=last)
        return out + list(h.get("data") or [])

    def _health_from(self, db, rid, ds):
        """背景執行緒：讀進來的資料做體檢、讀 snapshot 的 lock-in 時間常數（存在 self._health）。"""
        from ..core import health as HC
        hd = self.__dict__.setdefault("_health", {})
        key = (db.path, int(rid))
        if key in hd:
            return
        try:
            tau = HC.tau_from_snapshot(db.snapshot(rid))
        except Exception:
            tau = None
        try:
            data = HC.data_checks(ds) if ds is not None else []
        except Exception:
            data = []
        hd[key] = {"tau": tau, "data": data}

    # ---------------------------------------------------------------- 鍵盤切換 run
    def _nav_runs(self, step):
        """↑/↓：換上一筆 / 下一筆並重畫（選了好幾筆時整組一起移動）；PgUp/PgDn 一次 10 筆；Home/End 第一筆 / 最後一筆。"""
        rows = list(self.tree.get_children())
        if not rows:
            return "break"
        pos = {iid: k for k, iid in enumerate(rows)}
        idx = sorted(pos[i] for i in self.tree.selection() if i in pos)
        if not idx:
            new = [rows[0] if step > 0 else rows[-1]]
        else:
            lo, hi = idx[0], idx[-1]
            step = max(-lo, min(step, len(rows) - 1 - hi))
            if step == 0:
                self.status("已經是最後一筆" if hi == len(rows) - 1 else "已經是第一筆", "warn")
                return "break"
            new = [rows[k + step] for k in idx]
        self._nav_fast = True
        self.tree.selection_set(new)
        lead = new[-1] if step > 0 else new[0]
        self.tree.focus(lead)
        self.tree.see(lead)
        return "break"

    def _nav_from_anywhere(self, event, step):
        """焦點在圖或按鈕上時，↑/↓ 也能換 run（在輸入框、下拉選單裡不搶按鍵）。"""
        if self._dead:
            return None
        w = event.widget
        if shift_ui.is_on(self) and w is self.canvas.get_tk_widget():       # 手動平移開著、焦點在圖上：↑↓ 是微調那一條
            return "break"
        try:
            cls = w.winfo_class()
        except Exception:
            return None
        if cls in ("Entry", "TEntry", "Spinbox", "TSpinbox", "TCombobox", "Text", "Listbox", "Treeview",
                   "Scale", "TScale", "Menu", "TNotebook") or not self.db or w.winfo_toplevel() is not self.root:
            return None
        return self._key_sel.from_anywhere(event, step) or self._nav_runs(step)

    def _row_of(self, k, r, ctx):
        """清單的一列：(列 id, 每一欄的字, 標籤)。k = 第幾列（隔列換底色）。ctx = _row_ctx()。"""
        from ..core.runfilter import voltage_text, field_text, shorten
        live_id, omit, snap = ctx
        from ..core.relabel import changed
        from . import offset_ui as SH
        pen = changed(r.exp_name, r.raw_name) if r.raw_name else ()        # v2.180.0：✎ 改過的那一格做記號
        T_txt = (f"{r.T_K:g}" if r.T_K is not None else "") + (" ✎" if "T" in pen else "")
        col = self.run_colors.get(r.run_id)
        mark = self.run_marks.get(r.run_id)
        tags = ("m_2D" if r.is_2d else f"m_{r.mode}",) + (("odd",) if k % 2 else ()) + (("crossed",) if mark == "x" else ()) \
            + (("empty",) if self.run_is_empty(r) else ())
        if col:
            ctag = "c_" + col[1:]
            self.tree.tag_configure(ctag, foreground=col)
            tags = tags + (ctag,)
        rng, rng2 = self._range_cells(r)
        desc = self.desc_shown(r)
        with M.holder_as(self.holder_for(r.run_id)):         # 中途換過 holder：照那一段的
            mode_txt = self._mode_compact(r) + (" ⚠" if self.run_dir_warning(r) else "") \
                + (" 〰?" if self.run_no_iac(r) else "") + self._spike_mark(r.run_id) \
                + (" △" if self.run_health(r) else "") + (" ⇄" if getattr(r, "raw_units", None) else "")
        return str(r.run_id), (self.MARK_TEXT.get(mark, ""), r.run_id, self._pts_cell(r, live_id), mode_txt, T_txt,
                               (field_text(r.exp_name) or "—") + (" ✎" if "B" in pen else ""),
                               voltage_text(r.exp_name) + (" ✎" if "gate" in pen else ""),
                               rng, self._step_cell(r), rng2, self._snap_col_vals.get(r.run_id, "…" if snap else ""),
                               r.start[5:16], self.tag_prefix(r.run_id) + shorten(desc[:-2] if desc.endswith("　✎") else desc, omit) + ("　✎" if desc.endswith("　✎") else ""),
                               self._dur_text(r.duration_s), "、".join(self.run_tags.get(r.run_id) or []),
                               self.cooldown_text(r), SH.cell(self, r)), tags

    def _row_ctx(self):
        return self.live_run_id() if self.db else None, self.desc_omit(), self.snap_col()

    def _put_rows(self, rows):
        """清單換成這些列，只動有變的（v2.165.0；以前每次都全部刪掉重建，正在量的時候捲到一半還會跳回最上面）。
        現在清單上有什麼記在 self._rows_was：{列 id: (字, 標籤)}；直接改清單的地方都要經過 _row_put。"""
        tr = self.tree
        had = getattr(self, "_rows_was", None) or {}
        if tuple(had) != tuple(tr.get_children()):           # 對不上（介面重建過）→ 全部重來
            had = {}
        want = {iid: (vals, tags) for iid, vals, tags in rows}
        stay = [i for i in had if i in want]
        if not stay or stay != [i for i in want if i in had]:       # 順序變了（換排序）
            tr.delete(*tr.get_children())
            for iid, (vals, tags) in want.items():
                tr.insert("", "end", iid=iid, tags=tags, values=vals)
        else:
            drop = [i for i in had if i not in want]
            if drop:
                tr.delete(*drop)
            for k, (iid, now) in enumerate(want.items()):
                was = had.get(iid)
                if was is None:
                    tr.insert("", k, iid=iid, tags=now[1], values=now[0])
                elif was != now:
                    self._row_put(iid, now, was)
        self._rows_was = want

    def _row_put(self, iid, now, was=None):
        """改清單的一列：(字, 標籤)。"""
        rows = self.__dict__.setdefault("_rows_was", {})
        was = was or rows.get(iid) or (None, None)
        if was[0] != now[0] and was[1] != now[1]:
            self.tree.item(iid, values=now[0], tags=now[1])
        elif was[0] != now[0]:
            self.tree.item(iid, values=now[0])
        elif was[1] != now[1]:
            self.tree.item(iid, tags=now[1])
        if iid in rows:
            rows[iid] = now

    def _refresh_rows(self, ids, tidy=True):
        """只重寫這幾列（內容變了、順序和有哪些列不變）。回傳 False = 這樣不夠，要整張重填（照會變的欄排序、藏起沒有點的）。"""
        if not ids:
            return True
        rows = getattr(self, "_rows_was", None) or {}
        if tidy and (self._sort[0] in ("pts", "step", "rng", "rng2", "dur", "sh") or self.gui_settings.get("hide_empty")):
            return False
        ctx, n = self._row_ctx(), 0
        for rid in ids:
            iid = str(rid)
            was = rows.get(iid)
            if was is None:
                continue                                     # 在別的分類、被篩掉
            try:
                r = self.db.info(int(rid))
            except (KeyError, ValueError):
                continue
            _i, vals, tags = self._row_of(1 if "odd" in was[1] else 0, r, ctx)
            if (vals, tags) != was:
                self._row_put(iid, (vals, tags), was)
                n += 1
        if n and tidy:
            self._autofit_columns()
        return True

    def _fill_tree(self):
        self._apply_range_columns()
        self._fill_n = getattr(self, "_fill_n", 0) + 1
        # 篩選（只看 ⭐、藏 ✗、搜尋框）藏起來的選取先記著，取消篩選時選回來
        held = getattr(self, "_held_sel", set())
        keep = set(self.tree.selection()) | held
        self._suspend = True
        try:
            ctx = self._row_ctx()
            self._put_rows([self._row_of(k, r, ctx) for k, r in enumerate(self._visible_runs())])
        except Exception:
            self._suspend = False                            # 不要停在「不理會選取」的狀態
            raise
        have = self._rows_was
        again = [i for i in keep if i in have]
        bucket = {str(r.run_id) for r in self._bucket_runs()} if self.db else set()
        self._held_sel = {i for i in keep if i not in have and i in bucket}     # 同一類、只是被篩選藏起來的
        self._schedule_fit_tree()                            # v2.75.1：描述的寬度照這次的內容重算
        if again and set(self.tree.selection()) != set(again):
            self.tree.selection_set(again)
        self._last_fill_sel = set(again)
        try:
            from . import condchips, device_ui, listfilter, pickbar as PB, offset_ui as SH
            condchips.refresh(self)                              # 「只看」那一列（v2.216.0）
            self._day_rail.fill()                                # 左邊的日期（v2.216.0）
            self._set_rail.fill()                                # 同一次量測的括號（v2.224.0）
            PB.refresh(self)
            device_ui.refresh(self)
            listfilter.refresh(self)                             # 一筆都不剩：寫為什麼、點一下看全部（v2.216.0）
            SH.queue(self)                                   # 每張磁場圖的偏移：背景慢慢算（v2.185.0）
        except Exception:
            _swallowed()
        self._autofit_columns()
        self._suspend = False
        self._update_count()
        self._update_conditions()
        self._fit_list_soon()
        try:
            self.root.after_idle(self._place_seg_marks)   # holder 換了的地方畫分隔線（等清單排好位置）
            card = getattr(self, "_open_card", None)
            if card is not None and (self._date_filter or hasattr(card, "_lta_ids")):      # 右邊是這幾天的小圖：搜尋、藏 ✗、換 1D ↔ 2D、一次清掉全部的篩選也要跟著
                from . import dayview
                self.root.after_idle(lambda: dayview.follow(self))
        except tk.TclError:
            pass

    # ---------------------------------------------------------------- 搜尋框：打錯提示、最近的搜尋
    def _check_search(self):
        """有看不懂的條件（例如 BG=2O）時，在搜尋框下面那行說原因；沒問題就回到範例文字。"""
        from ..core.runfilter import token_problem
        ex = getattr(self, "_search_ex", None)
        from ..core.runfilter import tokens
        probs = [m for m in (token_problem(t) for t in tokens(self.filter_var.get())) if m]
        self._search_problem = probs[0] if probs else ""
        from . import pickbar as PB
        PB.refresh(self)
        if not probs and self.filter_var.get().strip():
            return                                           # 有找到幾筆那一行了，範例先不放
        if ex is None:
            return
        try:
            if probs:
                ex._lta_open = True                          # 警告要看得完整：照舊換行
                ex.configure(fg=T.WARNING)
                one_line(ex, "⚠ " + probs[0] + ("（這個詞先當成一般文字找）" if len(probs[0]) < 40 else ""))
                if not ex.winfo_manager():
                    ex.pack(fill="x", after=self._search_row)
            else:
                ex._lta_open = False
                ex.configure(fg=T.NOTE)
                one_line(ex, self._search_ex_text)
                if ex.winfo_manager():
                    ex.pack_forget()
        except tk.TclError:
            pass

    def _remember_search(self):
        text = " ".join(self.filter_var.get().split())
        if not text or getattr(self, "_search_problem", ""):
            return
        hist = [h for h in (self.gui_settings.get("search_history") or []) if h != text]
        hist.insert(0, text)
        if hist[:15] != (self.gui_settings.get("search_history") or []):
            self.gui_settings["search_history"] = hist[:15]
            try:
                ST.save_settings(self.gui_settings)
            except Exception:
                _swallowed()

    def _save_gui(self):
        try:
            ST.save_settings(self.gui_settings)
        except Exception:
            _swallowed()

    def pin_search(self, text, pin=True):
        """釘選常用的搜尋：固定在 ↓ 選單最上面，不會被新的擠掉（最多 10 個）。"""
        text = " ".join(str(text or "").split())
        if not text:
            return False
        pins = [p for p in (self.gui_settings.get("search_pinned") or []) if p != text]
        if pin:
            pins.append(text)
            self.status(f"📌 已釘選「{text}」（搜尋框按 ↓ 最上面）", "ok")
        else:
            self.status(f"已取消釘選「{text}」", "ok")
        self.gui_settings["search_pinned"] = pins[-10:]
        self._save_gui()
        return True

    def show_search_history(self, post=True):
        """搜尋框按 ↓：📌 釘選的在最上面，再來是最近用過的（最新的在上面），點一下套用；下面可以釘選 / 取消釘選。
        post=False：只建立選單不彈出（彈出會等使用者點）。"""
        pins = list(self.gui_settings.get("search_pinned") or [])
        hist = [h for h in (self.gui_settings.get("search_history") or []) if h not in pins]
        cur = " ".join(self.filter_var.get().split())
        menu = tk.Menu(self.root, tearoff=0)
        from . import pickbar as PB
        PB.fill_menu(self, menu)                             # v2.140.0：記住的組合、最近選過的
        menu.add_command(label="最近的搜尋" if hist or pins else "最近的搜尋：還沒有（打好搜尋按 Enter 就會記住）", state="disabled")
        use = (lambda t: (self.filter_var.set(t), self._remember_search(), self._filter_entry.icursor("end")))
        for h in pins:
            menu.add_command(label="📌 " + h, command=lambda t=h: use(t))
        if pins and hist:
            menu.add_separator()
        for h in hist:
            menu.add_command(label=h, command=lambda t=h: use(t))
        menu.add_separator()
        if cur and cur not in pins and not getattr(self, "_search_problem", ""):
            menu.add_command(label=f"📌 釘選目前的搜尋「{cur}」", command=lambda t=cur: self.pin_search(t))
        if hist:
            sub = tk.Menu(menu, tearoff=0)
            for h in hist:
                sub.add_command(label=h, command=lambda t=h: self.pin_search(t))
            menu.add_cascade(label="📌 釘選…", menu=sub)
        if pins:
            sub2 = tk.Menu(menu, tearoff=0)
            for h in pins:
                sub2.add_command(label=h, command=lambda t=h: self.pin_search(t, pin=False))
            menu.add_cascade(label="取消釘選…", menu=sub2)

        def clear():
            self.gui_settings["search_history"] = []
            self._save_gui()
            self.status("已清除最近的搜尋（釘選的留著）", "ok")
        if hist:
            menu.add_command(label="清除最近的搜尋（釘選的留著）", command=clear)
        if not post:
            return menu
        try:
            e = self._filter_entry
            menu.tk_popup(e.winfo_rootx(), e.winfo_rooty() + e.winfo_height())
        except (tk.TclError, TypeError):
            pass
        finally:
            try:
                menu.grab_release()
            except tk.TclError:
                pass
        return menu

    def _update_count(self):
        n, s = len(self.tree.get_children()), len(self.tree.selection())
        h = len(getattr(self, "_held_sel", ()))
        a = T.ACCENTS[self.category]
        if getattr(self, "_only_sel", None) is not None:
            self.count_chip.set(f"只看選取 {s} / {n} ✕", fg=a.get("on", "white"), bg=a["main"])
            return
        self.count_chip.set(f"{s} / {n} 已選" + (f" · 藏 {h}" if h else ""), fg=a["text"] if s or h else T.MUTED,
                            bg=a["soft"] if s or h else T.CHIP)

    FILTER_DEBOUNCE_RUNS = 300

    def _filter_typed(self):
        """搜尋框的字變了。run 很多（> 300）時停 0.18 秒才重列，連續打字不會每個字都重列一次（v2.105.0）；少的照舊馬上列。"""
        job = getattr(self, "_filter_job", None)
        if job is not None:
            try:
                self.root.after_cancel(job)
            except Exception:
                _swallowed()
            self._filter_job = None

        def go():
            self._filter_job = None
            self._fill_tree()
            self._check_search()
        if len(getattr(self, "all_runs", None) or ()) > self.FILTER_DEBOUNCE_RUNS:
            self._filter_job = self.root.after(180, go)
        else:
            go()

    def selection_summary(self):
        """v2.105.0：選了什麼的一行摘要（「選 6 筆：run 12–31、T 1.6–20 K」）；沒選回 ""。只看清單已有的資訊，不讀資料。"""
        try:
            ids = sorted(int(i) for i in self.tree.selection())
        except Exception:
            ids = []
        if not ids:
            return ""
        by = {r.run_id: r for r in (getattr(self, "all_runs", None) or [])}
        parts = [f"run {ids[0]}" if len(ids) == 1 else f"run {ids[0]}–{ids[-1]}"]
        ts = sorted(by[i].T_K for i in ids if i in by and by[i].T_K is not None)
        if ts:
            f = lambda v: (f"{v * 1000:g} mK" if v < 1 else f"{v:g} K")
            parts.append(f"T {f(ts[0])}" if ts[0] == ts[-1] else f"T {f(ts[0])} – {f(ts[-1])}")
        return f"選 {len(ids)} 筆：" + "、".join(parts)

    def toggle_only_selected(self, on=None):
        """「只看選取」：清單只列目前選取的 run（看有沒有選錯：取消選取的那幾筆還留在清單裡，可以再選回來）；
        再按一次回到全部，選取照現在的。"""
        cur = getattr(self, "_only_sel", None)
        on = (cur is None) if on is None else bool(on)
        if on:
            sel = set(self.tree.selection())
            if not sel:
                self.status("先選 run，再按「只看選取」", "warn")
                return False
            self._only_sel = sel
            self._fill_tree()
            self.status(f"只看選取的 {len(sel)} 筆：取消選取不要的，再按一次清單上方的「只看選取 ✕」回到全部", "info")
        else:
            if cur is None:
                return False
            self._only_sel = None
            self._fill_tree()
            sel = self.tree.selection()
            if sel:
                self.tree.see(sel[0])
            self.status(f"回到全部的 run（選取 {len(sel)} 筆）", "ok")
        return True

    def _sort_by(self, col):
        c, desc = self._sort
        self._sort = (col, not desc if c == col else False)
        self.gui_settings["tree_sort"] = list(self._sort)      # v2.80.0：下次打開照這個排
        self._fill_tree()

    # ---------------------------------------------------------------- v2.80.0：清單的欄位自己選、欄寬記住
    TREE_COL_FIXED = ("mk", "run", "name")             # 一定要有的欄
    TREE_COL_DEFAULT_OFF = ("dur", "tags")              # 一開始不顯示（標題按右鍵打開）

    def tree_cols_off(self):
        v = self.gui_settings.get("tree_cols_off")
        return set(self.TREE_COL_DEFAULT_OFF if v is None else v) - set(self.TREE_COL_FIXED)

    def set_tree_col(self, col, on):
        off = self.tree_cols_off()
        (off.discard if on else off.add)(col)
        self.gui_settings["tree_cols_off"] = sorted(off)
        pin = set(self.gui_settings.get("tree_cols_on") or ())      # v2.149.0：自己勾的 = 一直顯示（視窗窄也不自動收）
        (pin.add if on else pin.discard)(col)
        self.gui_settings["tree_cols_on"] = sorted(pin)
        try:
            ST.save_settings(self.gui_settings)
        except Exception:
            _swallowed()
        self._apply_range_columns()

    def tree_cols_menu_build(self):
        """清單欄位的選單（只建、不跳出來：自我測試叫這個，tk_popup 在 Windows / Mac 會等到選單關掉才回來）。"""
        m = tk.Menu(self.root, tearoff=0)
        off = self.tree_cols_off()
        hidden = set(getattr(self, "_tree_hidden", None) or ())
        self._cols_vars = []
        for c, hd in self._tree_heads.items():
            if c in self.TREE_COL_FIXED or c in ("gv", "rng2", "snap") or (c == "B" and not getattr(self, "_has_B", False)):
                continue                                 # 依資料自動出現的欄不在這裡選
            v = tk.BooleanVar(value=c not in off)
            self._cols_vars.append(v)
            m.add_checkbutton(label=hd + ("（視窗太窄先收起來了：再勾一次就一直顯示）" if c in hidden else ""), variable=v,
                              command=lambda c=c, v=v, h=c in hidden: self.set_tree_col(c, True if h else v.get()))
        from ..core.runfilter import OMIT                # v2.164.0（使用者「看要忽略甚麼的都可以」）：描述裡不想看到的部分
        sub, om = tk.Menu(m, tearoff=0), self.desc_omit()
        for k, (nm, ex) in OMIT.items():
            v = tk.BooleanVar(value=k in om)
            self._cols_vars.append(v)
            sub.add_checkbutton(label=f"{nm}（{ex}）", variable=v, command=lambda k=k, v=v: self.set_desc_omit(k, v.get()))
        m.add_cascade(label="描述裡省略哪些", menu=sub)
        m._omit_menu = sub
        m.add_separator()
        n_empty = sum(1 for r in self._bucket_runs() if self.run_is_empty(r))
        hv = tk.BooleanVar(value=bool(self.gui_settings.get("hide_empty")))
        m.add_checkbutton(label=f"藏起還沒有資料點的 run（現在 {n_empty} 筆）", variable=hv, command=lambda: self.set_hide_empty(hv.get()))
        m._hide_empty_var = hv
        dv = tk.BooleanVar(value=bool(self.gui_settings.get("day_rail", True)))
        m.add_checkbutton(label="左邊照日期分段", variable=dv, command=lambda: self.set_day_rail(dv.get()))
        m._day_var = dv
        sv = tk.BooleanVar(value=bool(self.gui_settings.get("set_rail", True)))
        m.add_checkbutton(label="左邊框出同一次量測", variable=sv, command=lambda: self.set_set_rail(sv.get()))
        m._set_var = sv
        m.add_command(label="欄寬回到自動", command=self.reset_col_widths)
        self._cols_menu = m                             # 測試用
        return m

    def desc_omit(self):
        """清單的描述裡省略哪些部分（runfilter.OMIT 的 key）。"""
        return set(self.gui_settings.get("desc_omit") or ())

    def set_desc_omit(self, key, on):
        """描述裡省略接點／溫度／磁場／閘極：只有清單的那一欄變短（滑鼠提示、下面那一行、複製照樣是完整的）。記住。"""
        om = self.desc_omit()
        (om.add if on else om.discard)(key)
        self.gui_settings["desc_omit"] = sorted(om)
        ST.save_settings(self.gui_settings)
        self._fill_tree()
        from ..core.runfilter import OMIT
        self.status("描述裡省略：" + "、".join(OMIT[k][0] for k in OMIT if k in om) + "（滑鼠停在那一筆看完整的）" if om else "描述顯示完整的", "ok")

    def set_hide_empty(self, on):
        """清單藏起還沒有資料點的 run（變淡的那些；正在量的那一筆照樣顯示）。記住。"""
        self.gui_settings["hide_empty"] = bool(on)
        ST.save_settings(self.gui_settings)
        self._fill_tree()
        n = sum(1 for r in self._bucket_runs() if self.run_is_empty(r))
        self.status(f"清單藏起 {n} 筆還沒有資料點的 run（⊞ 取消勾選就回來）" if on else "還沒有資料點的 run 顯示回來（變淡的那些）", "ok")

    def tree_cols_menu(self, x=0, y=0):
        """清單的欄位標題按右鍵（或按搜尋列的 ⊞）：勾要顯示哪些欄（點數、每步、時間、量了多久、標籤…）；記住。"""
        m = self.tree_cols_menu_build()
        try:
            m.tk_popup(x, y)
        finally:
            m.grab_release()
        return "break"

    def tree_cols_popup(self):
        b = self._cols_btn
        return self.tree_cols_menu(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height())

    def _remember_col_widths(self, event=None):
        """拖過欄位分隔線：記住那幾欄的寬度（之後不會被自動寬度蓋掉）。"""
        try:
            if event is not None and self.tree.identify_region(event.x, event.y) not in ("separator", "heading"):
                return
            cur = {c: int(self.tree.column(c, "width")) for c in self.tree["columns"] if c != "name"}
        except (tk.TclError, TypeError, ValueError):
            return
        last = getattr(self, "_col_w_seen", None)
        self._col_w_seen = cur
        if last is None:
            return
        moved = {c: w for c, w in cur.items() if last.get(c) != w}
        if not moved:
            return
        d = dict(self.gui_settings.get("tree_widths") or {})
        d.update(moved)
        self.gui_settings["tree_widths"] = d
        try:
            ST.save_settings(self.gui_settings)
        except Exception:
            _swallowed()

    def reset_col_widths(self):
        self.gui_settings.pop("tree_widths", None)
        try:
            ST.save_settings(self.gui_settings)
        except Exception:
            _swallowed()
        self._autofit_columns()

    @staticmethod
    def _dur_text(sec):
        try:
            s_ = float(sec)
        except (TypeError, ValueError):
            return ""
        if not np.isfinite(s_) or s_ <= 0:
            return ""
        if s_ < 90:
            return f"{s_:.0f} 秒"
        if s_ < 5400:
            return f"{s_ / 60:.0f} 分"
        return f"{s_ / 3600:.1f} 時"

    def _select_all(self):
        self.tree.selection_set(self.tree.get_children())

    def _clear_sel(self):
        self.tree.selection_remove(self.tree.selection())

    def _selected_infos(self):
        if not self.db:
            return []
        return [self.db.info(int(i)) for i in self.tree.selection()]

    def _on_select(self, event=None):
        if self._suspend:
            return
        now, was = frozenset(self.tree.selection()), self.__dict__.get("_sel_echo")
        if event is None:                                  # 程式自己選的（一鍵、← →）：Tk 等一下還會再送一次同樣的選取事件
            self._sel_echo = (now, time.monotonic())
        elif was is not None:
            if was[0] == now and time.monotonic() - was[1] < 1.0:
                return                                     # 就是那一次：不理，不然會被當成連續點選、多等 0.15 秒才畫（v2.168.0）。換 1D ↔ 2D 時會送兩次（取消舊的、選新的），所以先不清掉（v2.170.0）
            self._sel_echo = None
        self._show_desc(None)
        self._close_save_win()
        cur = set(self.tree.selection())
        if cur:
            self.__dict__.setdefault("_kind_last", {})[self._current_kind()] = int(self.tree.selection()[-1])
        held = getattr(self, "_held_sel", set())
        # 重填清單時 Tk 會連送好幾個選取事件（刪除、重新選取），都和重填後的選取一樣 → 不算使用者改的
        if held and cur != getattr(self, "_last_fill_sel", None):
            held = self._held_sel = set()                  # 篩選中自己改了選取 → 不再記著藏起來的
        self._view.setdefault("sel", {})[self.category] = [int(i) for i in self.tree.selection()] + [int(i) for i in held]
        self._schedule_view_save()
        small = getattr(getattr(self, "_open_card", None), "_lta_paint", None)      # 右邊正在畫這幾天的小圖：選了資料就先讓那張圖算
        if small is not None:
            small.hold = bool(cur)
        if not cur and held:                               # 選取的全部被篩選藏起來：圖留著，取消篩選就選回來
            self._update_count()
            self.status(f"選取的 {len(held)} 筆被篩選藏起來了" + ("（圖先留著）" if small is None else "") + "；取消篩選就會選回來", "info")
            return
        self._update_count()
        self._key_sel.seen()
        self._day_rail.paint()                             # 選的是哪一天的：那一塊換成主色的淡色
        self._set_rail.paint()
        self._update_feature_compat()
        from . import autopage
        autopage.follow(self)                              # 方波、Ic(B)：換到看得懂它的那一頁（v2.224.0）
        self._refresh_item_table()
        fast, self._nav_fast = getattr(self, "_nav_fast", False), False
        was, self._sel_t = self.__dict__.get("_sel_t", 0.0), time.monotonic()
        # 單獨點一下、按一下（離上一次 0.3 秒以上）馬上畫（v2.166.0；以前每一下都先等 0.12～0.15 秒）；按住 ↓、連續點選時等停下來才畫最後那一次
        self._schedule_plot(15 if self._sel_t - was > 0.3 else 120 if fast else 150)
        if len(cur) == 1:
            self._warm_near(next(iter(cur)))

    def _warm_near(self, iid):
        """只選一筆時：下一筆、上一筆、下下一筆先在背景讀進記憶體（↑ ↓ 一張一張看 2D 色圖時不用等讀檔）。"""
        rows = list(getattr(self, "_rows_was", None) or ())
        try:
            k = rows.index(iid)
        except ValueError:
            return
        self._bg_warm([rows[j] for j in (k + 1, k - 1, k + 2) if 0 <= j < len(rows)])

    def _look_kind(self, items):
        """圖畫好之後看這一、兩筆有沒有超導轉變（一筆 3～30 ms，看過的不再看）：沒有的話，要有轉變才有意義的功能收起來。"""
        if self._dead or not self.gui_settings.get("feat_fold", True):
            return
        from ..core import ivkind
        for it in items:
            info = getattr(it, "info", None)
            if info is not None and getattr(info, "_sc", "") == "":
                info._sc = None                                # 看過了、判斷不了（不是施加電流的）
                ivkind.verdict(it)
        if any(getattr(it.info, "_sc", None) == "no" for it in items):
            self._fold_features()

    def _fold_features(self, infos=None):
        """左邊的功能清單：現在選的用不到的收成一列「其他 N 個」（v2.176.0；⚙ 設定可以關）。"""
        from ..core.relevance import reasons
        if not self.gui_settings.get("feat_fold", True):
            self.features.set_relevance({})
            return
        infos = self._selected_infos() if infos is None else infos
        self.features.set_relevance(reasons(self.analyses[self.category], infos) if infos else {})

    def _update_feature_compat(self):
        infos = self._selected_infos()
        self.features.set_enabled({a.name: all(a.accepts(i) for i in infos)
                                   for a in self.analyses[self.category]})
        self._fold_features(infos)
        self._fill_rail()
        if self._active_conditions() != self._param_conds and self.current.get(self.category) is not None:
            self._build_params()            # 參數只顯示適用於選取資料的（例如閘極資料不顯示 B₀ 平移）
