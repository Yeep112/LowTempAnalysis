"""主視窗的「外加條件」那一區（v2.120.0 從 gui/app.py 搬出來，只搬不改行為）。

裡面是：外加條件（全部 / 磁場 / 電場 / 無外加）、量測方式（4 點 / 2 點）和圖的種類的切換（`_on_condition`、`_on_kind`、`_on_probe`、`_on_category`）、
holder 方向（平行板 / 垂直板）和中途換 holder 的分段、每筆的磁場軸和方向提醒、實驗描述寫的方向和實際不一樣時的修正、
閘極角色和閘極換算（`edit_gate_roles`、`calibrate_gates`、`edit_gate_cal`）。

和 app_db.py、app_runs.py 一樣是 mixin；`App` 繼承時排在前面（這些方法原本是 App 自己的）。
"""
from __future__ import annotations

import json
import os
import re
import tkinter as tk

from ..core.quiet import swallowed as _swallowed
from tkinter import ttk, messagebox
from ..core import measurement as M
from ..core import pipeline as PL
from . import theme as T
from . import style as ST
from .widgets import Tooltip, Flow, scroll_dialog, round_box


class CondMixin:
    # ================================================================== 外加條件：磁場 / 電場 / 無外加
    def _active_conditions(self):
        """目前要顯示哪些外加條件的參數：選取的 run 的條件；沒選時用上面的分類；都沒有 = 全部顯示。"""
        conds = {i.condition for i in self._selected_infos()}
        if not conds and self.cond.get(self.category, "all") != "all":
            conds = {self.cond[self.category]}
        return frozenset(conds)

    def _feature_items(self):
        cond = self.cond.get(self.category, "all")
        lst = self.analyses[self.category]
        if cond != "all":
            lst = [a for a in lst if a.supports_condition(cond)] or lst
        bucket = self._bucket_runs() if self.db else []
        if bucket:                                  # 例如 2 點（給 V 量 I）不列只適用給 I 量 V 的功能
            lst = [a for a in lst if any(a.accepts(r) for r in bucket)] or lst
        return lst

    def _on_condition(self, key):
        self._only_sel = None
        self.cond[self.category] = key
        self._view.setdefault("cond", {})[self.category] = key
        self._schedule_view_save()
        self._fill_tree()
        self._load_feature_list()
        self._welcome_soon()

    def _current_kind(self):
        return "1D" if self.category == "1D" else f"2D:{self.cond.get('2D', 'all')}"

    @staticmethod
    def _axes_text(runs):
        """這群 run 最常見的 X × Y，例如 B⊥ × I → V。"""
        if not runs:
            return ""
        from collections import Counter
        ms = Counter(r.mode_short for r in runs).most_common(1)[0][0]
        return ms.replace("×", " × ").replace("→", " → ")

    def _update_conditions(self):
        """量測方式、圖的種類的筆數與 X × Y，以及閘極設定那一行。"""
        if not hasattr(self, "kind_bar"):
            return
        self._cond_n = getattr(self, "_cond_n", 0) + 1
        runs = self.all_runs if self.db else []
        for pr in ("4", "2"):
            rs = [r for r in runs if r.probe == pr]
            names_ = {"current_bias": "給 I 量 V", "voltage_bias": "給 V 量 I", "transfer": "掃 Vg 量 I", "generic": "其他"}
            modes = sorted({r.mode for r in rs}, key=lambda m: (-sum(1 for r in rs if r.mode == m), m))
            # v2.98.0：只寫最多的那一種（以前「給 I 量 V、其他 · 18 筆」換行後變成「· 8 / 筆」）；其他的在滑鼠提示
            main_ = [m for m in modes if m != "generic"][:1] or modes[:1]
            how = "、".join(names_.get(m, m) for m in main_) + ("…" if len(modes) > len(main_) else "") \
                or ("給 I 量 V" if pr == "4" else "給 V 量 I")
            n_new = sum(1 for p_, _k in (getattr(self, "_fresh_runs", None) or {}).values() if p_ == pr) if pr != self.probe else 0
            self.probe_bar.set_sub(pr, (f"{how} · {len(rs)} 筆" + (f"　🆕 {n_new}" if n_new else "")) if self.db else how,
                                   dim=bool(self.db) and not rs)
        fresh = getattr(self, "_fresh_runs", None) or {}
        here = self._current_kind()
        for rid in [rid for rid, (pr, kd) in fresh.items() if pr == self.probe and kd == here]:
            fresh.pop(rid, None)                     # 已經在看那一格了：不用再標
        for key, _t, _a in self.KINDS:
            cat, _, cond = key.partition(":")
            rs = self._bucket_runs(cat=cat, cond=cond or "all") if self.db else []
            n_new = sum(1 for pr, kd in fresh.values() if pr == self.probe and kd == key)
            self.kind_bar.set_sub(key, ((f"{self._axes_text(rs)} · {len(rs)} 筆" if rs else "0 筆")
                                        + (f"　🆕 {n_new}" if n_new else "")) if self.db else "",
                                  dim=bool(self.db) and not rs)
            self.kind_bar.set_visible(key, True)          # 每一種都一直顯示（沒有資料的變淡），切換時不會有選項消失
        self.probe_bar.select(self.probe, notify=False)
        self.kind_bar.select(self._current_kind(), notify=False)
        names = sorted({n for r in self._bucket_runs() for n in r.gate_params}) if self.db else []
        if names:
            txt = "⚡ 閘極：" + "、".join(f"{n} = {M.plain(M.symbol(n, 'V'))}" for n in names) + "　✎ 軸名稱"
            self.gate_line.configure(text=txt)
            if not self.gate_line.winfo_ismapped() and not getattr(self, "_left_rail", False):
                self.gate_line.pack(fill="x", pady=(2, 0), after=self._kind_anchor)
        else:
            self.gate_line.pack_forget()
        self._fill_rail()

    def _default_2d_cond(self):
        for c in ("field", "gate", "dualgate", "none"):
            if self._bucket_runs(cat="2D", cond=c):
                return c
        return "field"

    def _on_kind(self, key):
        """② 圖的種類：1D 曲線 / 2D 磁場 / 2D 電場 / 2D 其他。"""
        cat, _, cond = key.partition(":")
        cond = cond or "all"
        self.cond[cat] = cond
        self._view.setdefault("cond", {})[cat] = cond
        n = getattr(self, "_cond_n", 0)
        if cat != self.category:
            self.segment.select(0 if cat == "1D" else 1)
        else:
            self.cond_bar.select(cond)
        if getattr(self, "_cond_n", 0) == n:                   # 重填清單時已經更新過（v2.171.0）
            self._update_conditions()
        self._auto_pick_soon()

    # ---------------------------------------------------------------- v2.137.0：點了種類 / 功能，一定看得到圖
    def _auto_pick_soon(self):
        """使用者用滑鼠點了圖的種類或功能、但那一種還沒選資料 → 先選最近看過的（沒看過就最新的）一筆。
        以前點了左邊的圖示，右邊只剩一張「選一筆資料」的卡片。程式自己切換（開檔、AI 連線、測試）的不會動。"""
        if self.db is None or not self.gui_settings.get("auto_pick", True):
            return
        job = getattr(self, "_pick_job", None)
        if job is not None:
            self.root.after_cancel(job)
        self._pick_job = self.root.after(60, self._auto_pick)

    def _auto_pick(self):
        self._pick_job = None
        if self._dead or self.db is None or self.tree.selection() or not Tooltip.pressed_within(1.5):
            return None                                      # 按下的時間記在 bind_all，比元件自己的動作晚 → 到這裡才看
        rows = [int(r) for r in self.tree.get_children() if str(r).isdigit()]
        a = self.current.get(self.category)
        if a is not None:
            rows = [r for r in rows if a.accepts(self.db.info(r))]
        if not rows:
            return None
        last = getattr(self, "_kind_last", {}).get(self._current_kind())
        pick = last if last in rows else max(rows)
        self.tree.selection_set(str(pick))
        self.tree.see(str(pick))
        self._on_select()
        self.root.after(250, lambda: None if self._dead else self.tree.exists(str(pick)) and self.tree.see(str(pick)))     # 參數區排好之後清單高度會變
        self.status(f"先顯示{'剛剛看的' if pick == last else '最新的一筆'} run {pick}；要看別筆，點中間的清單", "info")
        return pick

    def _on_probe(self, key):
        """① 量測方式：4 點（給 I 量 V）/ 2 點（給 V 量 I）。"""
        self.probe = key
        self._view["probe"] = key
        self._schedule_view_save()
        self._suspend = True
        self.tree.selection_remove(self.tree.selection())
        self._suspend = False
        self._fill_tree()
        self._load_feature_list()
        self._welcome_soon()
        self._ensure_nonempty_kind()

    def _ensure_nonempty_kind(self):
        """目前的「量測方式 + 圖的種類」沒有資料時，跳到第一個有資料的圖的種類。"""
        if not self.db or self._bucket_runs():
            return
        for key, _t, _a in self.KINDS:
            cat, _, cond = key.partition(":")
            if self._bucket_runs(cat=cat, cond=cond or "all"):
                self._on_kind(key)
                return

    def _twin(self, a, items):
        """同一種分析（family）裡適用這些資料的版本，例如「Ic vs B」→「Ic vs Vg」。"""
        if not a.family:
            return None
        for b in self.analyses[self.category]:
            if b is not a and b.family == a.family and all(b.accepts(it.info) for it in items):
                return b
        return None

    # ---------------------------------------------------------------- 閘極設定（V_bottom / V_top）
    def _apply_gate_roles(self):
        M.GATE_ROLES.clear()
        M.GATE_ROLES.update(self.gui_settings.get("gate_roles") or {})
        M.GATE_ROLES.update(self._axes or {})
        M.CUSTOM_SYMBOLS.clear()                         # 自訂軸名稱：全部資料庫的預設 → 這個資料庫自己的
        M.CUSTOM_SYMBOLS.update(self.gui_settings.get("symbols") or {})
        M.CUSTOM_SYMBOLS.update(self._symbols or {})
        M.PARAM_UNIT.clear()                             # v2.96.0：每一軸固定的單位、數據種類（同上：預設 → 這個資料庫）
        M.PARAM_UNIT.update(self.gui_settings.get("param_units") or {})
        M.PARAM_UNIT.update(getattr(self, "_param_units", None) or {})
        for _k in [k for k, v in M.PARAM_UNIT.items() if not v]:
            M.PARAM_UNIT.pop(_k)
        M.PARAM_KIND.clear()
        M.PARAM_KIND.update(self.gui_settings.get("param_kinds") or {})
        M.PARAM_KIND.update(getattr(self, "_param_kinds", None) or {})
        M.FIELD_HOLDER = self.holder()                   # 樣品放在哪一種 holder → B⊥ / B∥x / B∥y / B∥z
        from ..core import registry as _RG
        _RG.LOCKIN_AMP.clear()
        _RG.LOCKIN_AMP.update(getattr(self, "_lockin_amp", None) or {})
        _RG.IAC_LABEL["on"] = bool((getattr(self, "_view", None) or {}).get("iac"))
        from ..core import gatecal as GC
        merged = {k: v for k, v in (self.gui_settings.get("gatecal_default") or {}).items()}   # 其他資料庫也用的預設
        for k, v in (getattr(self, "_gatecal", None) or {}).items():
            merged[k] = v
        GC.apply(merged)

    # ---------------------------------------------------------------- 樣品的 holder（磁場方向）
    def holder(self):
        """這個資料庫（樣品）的 holder：平行板（y ⊥ 樣品）/ 垂直板（z ⊥ 樣品）/ 不分方向；沒設過當平行板。"""
        h = (getattr(self, "_view", None) or {}).get("holder")
        return h if h in M.HOLDERS else "平行板"

    DIR_FILTERS = ("全部方向", "只看 B⊥", "只看 B∥")

    def holder_segments(self):
        """同一個資料庫中途換過 holder：[(從哪一個 run 開始, holder)]，照 run 排好。"""
        out = []
        for seg in (getattr(self, "_view", None) or {}).get("holder_segs") or []:
            try:
                if seg[1] in M.HOLDERS:
                    out.append((int(seg[0]), seg[1]))
            except (TypeError, ValueError, IndexError):
                continue
        return sorted(out)

    def holder_for(self, rid):
        """某一筆量的時候樣品在哪一種 holder：最後一個「從 run N 開始」（N ≤ 這筆）的分段；沒有分段 = 這個資料庫的 holder。"""
        h = self.holder()
        try:
            rid = int(rid)
        except (TypeError, ValueError):
            return h
        for start, hh in self.holder_segments():
            if rid >= start:
                h = hh
        return h

    def holder_for_items(self, items):
        for it in items or []:
            rid = getattr(getattr(it, "info", None), "run_id", None)
            if rid is not None:
                return self.holder_for(rid)
        return None

    def set_holder_from(self, rid, h):
        """從 run rid 開始（含）換成 holder h（例如回溫換樣品座）；h = None：拿掉從這筆開始的分段。"""
        segs = [s_ for s_ in self.holder_segments() if s_[0] != int(rid)]
        if h in M.HOLDERS:
            segs.append((int(rid), h))
        self._view["holder_segs"] = [list(s_) for s_ in sorted(segs)]
        self._view["holder_ok"] = True
        self._apply_gate_roles()
        self._save_per_run()
        self._update_holder_bar()
        self._fill_tree()
        self._update_conditions()
        self.status((f"從 run {rid} 開始換成「{h}」（{M.HOLDER_HELP[h]}）" if h in M.HOLDERS
                     else f"拿掉從 run {rid} 開始的 holder 分段") + "；" + self.holder_summary(), "ok")
        if self.tree.selection():
            self._schedule_plot()

    def holder_summary(self):
        """「平行板（run 1–57）、垂直板（run 58 起）」。"""
        segs = self.holder_segments()
        if not segs:
            return f"整個資料庫都是{self.holder()}"
        parts, prev_h, prev_s = [], self.holder(), None
        for start, h in segs:
            parts.append(f"{prev_h}（run {'1' if prev_s is None else prev_s}–{start - 1}）")
            prev_h, prev_s = h, start
        parts.append(f"{prev_h}（run {prev_s} 起）")
        return "、".join(parts)

    def _seg_boundaries(self):
        """清單裡 holder 換了的地方：[(那一列的 iid, 換成的 holder)]（照清單現在的順序，上一列和這一列 holder 不一樣）。"""
        if not self.holder_segments():
            return []
        out, prev = [], None
        for iid in self.tree.get_children():
            try:
                h = self.holder_for(int(iid))
            except ValueError:
                continue
            if prev is not None and h != prev:
                out.append((iid, h))
            prev = h
        return out

    def _place_seg_marks(self):
        """在 holder 換了的那一列上面畫一條分隔線、寫「以下是垂直板」（蓋在清單上面，捲動時跟著移）。"""
        marks = self.__dict__.setdefault("_seg_marks", [])
        for w in marks:
            try:
                w.destroy()
            except tk.TclError:
                pass
        marks.clear()
        try:
            bounds = self._seg_boundaries()
        except (tk.TclError, AttributeError):
            return
        acc = T.ACCENTS.get(getattr(self, "category", "2D"), T.ACCENTS["2D"])
        for iid, h in bounds:
            try:
                bb = self.tree.bbox(iid)
            except tk.TclError:
                bb = None
            if not bb:
                continue                                   # 捲到看不到的列
            x, y, w, _hh = bb
            ln = tk.Frame(self.tree, bg=acc["main"], height=2)
            ln.place(x=0, y=max(y - 1, 0), relwidth=1.0, height=2)
            lab = tk.Label(self.tree, text=f"▼ 以下是{h}（run {iid} 起）", bg=acc["main"], fg=acc.get("on", "white"),
                           font=T.font(8, "bold"), padx=T.px(4), pady=0)
            lab.place(relx=1.0, x=-T.px(18), y=max(y - 1, 0), anchor="e")
            marks += [ln, lab]
        self._seg_mark_text = [f"以下是{h}（run {iid} 起）" for iid, h in bounds]

    def run_field_axis(self, r):
        """這一筆掃的是哪個方向的磁鐵（'x' / 'y' / 'z'）；不是 x/y/z 磁場 → None。"""
        for n in list(getattr(r, "setpoints", None) or []):
            ax = M.field_axis(n)
            if ax:
                return ax
        return None

    def run_field_role(self, r):
        """'perp'（B⊥）/ 'inplane'（B∥）/ None：照這一筆那一段的 holder。"""
        ax = self.run_field_axis(r)
        if not ax:
            return None
        perp = M.HOLDER_PERP.get(self.holder_for(r.run_id))
        if perp is None:
            return None
        return "perp" if ax == perp else "inplane"

    def run_no_iac(self, r):
        """v2.71.0：這筆有 lock-in 振幅通道，但交流激發 I_ac 哪裡都找不到（沒手動填、儀器設定沒有、名稱 / 檔名沒寫）→ True。"""
        try:
            return PL.missing_ac(r, self._lockin_amp)
        except Exception:
            return False

    def run_dir_warning(self, r):
        """實驗描述寫的 By / Bz 和實際磁鐵的方向不一樣 → 提醒文字；一樣、沒寫、或按過「改描述的顯示」→ ""。"""
        if str(getattr(r, "run_id", "")) in self._desc_fixes():
            return ""
        return M.dir_mismatch(getattr(r, "exp_name", ""), self.run_field_axis(r), self.holder_for(r.run_id))

    def seg_range(self, rid):
        """rid 所在的 holder 分段：(第一筆, 最後一筆)（None = 沒有邊界），沒有分段 = 整個資料庫。"""
        starts = [s_ for s_, _h in self.holder_segments()]
        lo = max([s_ for s_ in starts if s_ <= int(rid)], default=None)
        hi = min([s_ for s_ in starts if s_ > int(rid)], default=None)
        return lo, (hi - 1 if hi is not None else None)

    def seg_warn_ids(self, rid):
        """和 rid 同一個 holder 分段裡、描述方向和磁鐵不一致的所有 run：(run 清單, 「這一段（垂直板，run 58 起）」)。"""
        lo, hi = self.seg_range(rid)
        out = []
        try:
            runs = self.db.runs() if self.db else []
        except Exception:
            runs = []
        for r in runs:
            if (lo is None or r.run_id >= lo) and (hi is None or r.run_id <= hi):
                try:
                    if self.run_dir_warning(r):
                        out.append(r.run_id)
                except Exception:
                    continue
        h = self.holder_for(rid)
        if lo is None and hi is None:
            name = "整個資料庫（" + h + "）"
        else:
            rng = (f"run {lo if lo is not None else 1}–{hi}" if hi is not None else f"run {lo} 起")
            name = f"這一段（{h}，{rng}）"
        return out, name

    def _desc_fixes(self):
        return (getattr(self, "_view", None) or {}).get("desc_fix") or {}

    def desc_shown(self, r):
        """清單上顯示的實驗描述：按過「改描述的顯示」的，把寫錯的 By / Bz 換成實際的方向（後面加 ✎，資料庫不動）。"""
        name = getattr(r, "exp_name", "") or ""
        ax = self._desc_fixes().get(str(getattr(r, "run_id", "")))
        if not ax:
            return name + ("　✎" if getattr(r, "raw_name", "") else "")
        new = re.sub(r"(?<![A-Za-z0-9])(B_?)([xyzXYZ])(?![A-Za-z0-9])", lambda m_: m_.group(1) + ax, name)
        return new + "　✎"

    def fix_desc_dir(self, ids, on=True):
        """「改描述的顯示」：描述寫的方向（By）換成實際磁鐵的方向（Bz），只在這個軟體裡（存在這個資料庫的設定，資料庫不動）；
        清單、滑鼠提示、複製資訊都用改過的，不再出現 ⚠。on=False：還原成原本的描述。"""
        fixes = dict(self._desc_fixes())
        done = []
        for rid in ids or []:
            try:
                r = self.db.info(int(rid))
            except Exception:
                continue
            if on:
                ax = self.run_field_axis(r)
                if ax and M.dir_mismatch(r.exp_name, ax):
                    fixes[str(r.run_id)] = ax
                    done.append(r.run_id)
            elif fixes.pop(str(r.run_id), None):
                done.append(r.run_id)
        self._view["desc_fix"] = fixes
        self._save_per_run()
        self._fill_tree()
        if done:
            self.status(("描述的方向改成實際的磁鐵（只在軟體裡，資料庫不動）：" if on else "還原成原本的描述：")
                        + "、".join(f"run {r}" for r in done), "ok")
        self._warn_dirs(quiet=True)
        return done

    def _has_xyz_field(self):
        try:
            return any(M.field_axis(n) for r in (self.db.runs() if self.db else []) for n in r.setpoints)
        except Exception:
            return False

    def set_holder(self, h, confirm=True):
        """設定樣品的 holder（每個資料庫記一個）：決定 x / y / z 哪個是 B⊥、哪兩個是 B∥；清單、所有圖、匯出跟著改。"""
        if h not in M.HOLDERS:
            return
        self._view["holder"] = h
        if confirm:
            self._view["holder_ok"] = True
        self._apply_gate_roles()
        self._save_per_run()
        self._update_holder_bar()
        try:
            self._holder_var.set(h)
        except (AttributeError, tk.TclError):
            pass
        self._fill_tree()
        self._update_conditions()
        self.status(f"樣品的 holder：{h}（{M.HOLDER_HELP[h]}）", "ok")
        if self.tree.selection():
            self._schedule_plot()

    def _build_holder_bar(self, parent):
        """v2.85.0（第二份清單「holder 詢問一行」）：問題、三個選項、目前當作哪一種擠成一行（窄的時候才換行）；
        長的說明放在滑鼠移上去的提示。"""
        acc = T.ACCENTS[self.category]
        bar = self._holder_bar = tk.Frame(parent, bg=acc["soft"], padx=T.px(6), pady=T.px(3),
                                          highlightthickness=0)
        round_box(bar)
        flow = Flow(bar, bg=acc["soft"], gap=T.px(5))
        flow.pack(fill="x")
        g = flow.group()
        self._holder_q = tk.Label(g, text="🧲 holder？", bg=acc["soft"], fg=acc["text"], font=T.font(9, "bold"), anchor="w")
        self._holder_q.pack(side="left")
        self._holder_tip = Tooltip(self._holder_q, "")
        self._holder_btns = {}
        for h, txt in (("平行板", "平行板 y⊥"), ("垂直板", "垂直板 z⊥"), ("不分方向", "不分")):
            g = flow.group()
            b = ttk.Button(g, text=txt, style="Small.TButton", command=lambda h_=h: self.set_holder(h_))
            b.pack(side="left")
            Tooltip(b, f"{h}：{M.HOLDER_HELP[h]}。每個資料庫（樣品）記一個；之後可以在「工具 → 🧲 樣品的 holder」改")
            self._holder_btns[h] = b
        # 還沒選之前先當作哪一種：那一顆用強調色（不另外佔一個「先當作…」的字）
        self._holder_note = tk.Label(bar, text="", bg=acc["soft"])
        self._holder_note_tip = None

    def _update_holder_bar(self):
        """有 x / y / z 方向磁場的資料、這個資料庫還沒回答過 → 資料清單上面問一次。"""
        bar = getattr(self, "_holder_bar", None)
        if bar is None:
            return
        has = self.db is not None and self._has_xyz_field()
        from .examples import demo_path                  # 範例資料不用問（第一次用的人不知道這是什麼）
        demo = has and os.path.normcase(getattr(self.db, "path", "") or "") == os.path.normcase(demo_path())
        show = has and not (self._view or {}).get("holder_ok") and not demo
        cb = getattr(self, "_dir_cb", None)
        try:
            if cb is not None:
                if has and not cb.winfo_ismapped():
                    cb.pack(side="left", padx=(6, 0))
                elif not has and cb.winfo_ismapped():
                    self.dir_var.set(self.DIR_FILTERS[0])
                    cb.pack_forget()
        except tk.TclError:
            pass
        try:
            if show:
                axes = sorted({M.field_axis(n) for r in self.db.runs() for n in r.setpoints if M.field_axis(n)})
                long_q = ("這個樣品放在哪一種量測 holder？決定哪個方向的磁場垂直樣品"
                          f"（這個資料庫有 {'、'.join(a + ' 方向' for a in axes)} 的磁場）")
                self._holder_q.configure(text="🧲 holder？")
                self._holder_note.configure(text=f"先當作{self.holder()}")
                for h_, b_ in (getattr(self, "_holder_btns", None) or {}).items():
                    b_.configure(style="SmallAccent.TButton" if h_ == self.holder() else "Small.TButton")
                long_n = (f"還沒選之前先當作「{self.holder()}」：{M.HOLDER_HELP[self.holder()]}。"
                          "選了就不會再問（每個資料庫記一個），之後在「工具 → 🧲 樣品的 holder」可以改")
                for tip, txt in ((getattr(self, "_holder_tip", None), long_q + "\n" + long_n),
                                 (getattr(self, "_holder_note_tip", None), long_n)):
                    if tip is not None:
                        tip.text = txt
                self._holder_long = long_q + "。" + long_n
                if not bar.winfo_ismapped():
                    tf = getattr(self, "_tree_frame", None)
                    bar.pack(fill="x", pady=(6, 0), **({"before": tf} if tf is not None else {}))
                    self.root.after(200, self._ensure_list_rows)
            elif bar.winfo_ismapped():
                bar.pack_forget()
        except tk.TclError:
            pass

    def holder_menu(self):
        """工具 →「🧲 樣品的 holder」：三選一（目前的打勾）。"""
        m = tk.Menu(self.root, tearoff=0)
        cur = self.holder()
        segs = self.holder_segments()
        if segs:
            m.add_command(label="目前：" + self.holder_summary(), state="disabled")
            m.add_command(label="一開始（第一段）的 holder：", state="disabled")
        for h in M.HOLDERS:
            m.add_command(label=("● " if cur == h else "　 ") + f"{h}：{M.HOLDER_HELP[h]}",
                          command=lambda h_=h: self.set_holder(h_))
        sel = sorted(int(i) for i in self.tree.selection())
        m.add_separator()
        if sel:
            sub = tk.Menu(m, tearoff=0)
            for h in M.HOLDERS:
                sub.add_command(label=f"{h}：{M.HOLDER_HELP[h]}", command=lambda h_=h: self.set_holder_from(sel[0], h_))
            m.add_cascade(label=f"從 run {sel[0]} 開始換成…（例如回溫換樣品座）", menu=sub)
        else:
            m.add_command(label="從某一筆開始換 holder：先在清單選那一筆（或在那一筆按右鍵）", state="disabled")
        for start, h in segs:
            m.add_command(label=f"拿掉「從 run {start} 開始是{h}」", command=lambda s_=start: self.set_holder_from(s_, None))
        try:
            m.tk_popup(self.root.winfo_pointerx(), self.root.winfo_pointery())
        finally:
            try:
                m.grab_release()
            except tk.TclError:
                pass

    def update_gatecal(self, name, replot=True, **kw):
        """改一個閘極的換算設定（例如由電荷中性線的斜率算出的 hBN 厚度、截距當 V₀）：存在這個資料庫、可以 Ctrl+Z。"""
        return self.calibrate_gates({name: kw}, replot=replot)

    def calibrate_gates(self, changes, dual=None, replot=True, msg="", src="手動"):
        """一次改好幾個閘極的換算設定（一個 Ctrl+Z 復原全部）。
        changes = {參數名稱: {d_nm / V0 / eps_r / material: 值}}；dual = (底部名稱, 頂部名稱, V_b0, V_t0, 說明) = 雙閘極 n–D 的中性點。
        src：這些值是從哪裡來的（手動、斜率反推、R vs Vg 中性點…），和時間一起記在每個值上、也記進變更紀錄。"""
        from ..core import gatecal as GC
        old = json.dumps(self._gatecal, ensure_ascii=False, sort_keys=True)
        g = GC.record_changes(dict(self._gatecal), changes or {}, src)
        if dual is not None:
            nb, nt, vb0, vt0, dsrc = dual
            g = GC.record_dual(g, nb, nt, float(vb0), float(vt0), str(dsrc or src or ""))
        self._gatecal = g
        self._apply_gate_roles()
        self._save_per_run()
        if not getattr(self, "_undoing", False):
            self._push_history([("__gatecal__", "", "", old, json.dumps(self._gatecal, ensure_ascii=False, sort_keys=True))])
        if not msg:
            parts = [f"{n} " + "、".join(f"{k} = {v:g}" if isinstance(v, (int, float)) else f"{k} = {v}" for k, v in kw.items())
                     for n, kw in (changes or {}).items()]
            if dual is not None:
                parts.append(f"雙閘極中性點 ({dual[2]:+.4g}, {dual[3]:+.4g}) V")
            msg = "⚡ 閘極換算：" + "；".join(parts)
        self.status(msg + "（Ctrl+Z 復原）", "ok")
        if replot and self.tree.selection():
            self._schedule_plot(60)

    def show_gatecal_log(self):
        """📜 閘極換算的變更紀錄：每一次改了哪個值、從多少改成多少、從哪裡來、什麼時候。"""
        from ..core import gatecal as GC
        txt = GC.log_text(self._gatecal) or "還沒有變更紀錄（之後在這個資料庫改閘極換算都會記下來）"
        win = tk.Toplevel(self.root)
        win.title("📜 閘極換算的變更紀錄")
        win.configure(bg=T.CARD)
        box = tk.Text(win, width=96, height=min(30, txt.count("\n") + 3), bg=T.CARD, fg=T.TEXT, font=T.font(9),
                      wrap="word", relief="flat")
        box.insert("1.0", txt)
        box.configure(state="disabled")
        box.pack(fill="both", expand=True, padx=12, pady=10)
        ttk.Button(win, text="關閉", style="Ghost.TButton", command=win.destroy).pack(pady=(0, 10))
        self._gatecal_log_win = win
        return txt

    def edit_gate_cal(self):
        """⚡ 閘極換算：每個閘極的介電層（材料 / ε_r / 厚度）與 Dirac 點 V₀、石墨烯 v_F → 圖上可以換成 n、μ、D。"""
        from ..core import gatecal as GC
        if not self.db:
            messagebox.showinfo("閘極換算", "先開一個資料庫")
            return
        gates = sorted({n for r in self.all_runs for n in r.gate_params} | {k for k in self._gatecal if not k.startswith("__")})
        win = tk.Toplevel(self.root)
        win.title("⚡ 閘極換算（載子濃度 n、化學勢 μ、位移場 D）")
        win.configure(bg=T.CARD)
        _sf = scroll_dialog(win, bg=T.CARD)
        dlg = _sf.body
        try:
            win.transient(self.root)
        except Exception:
            _swallowed()
        tk.Label(dlg, text="n = C(V_g − V₀)/e，C = ε₀ε_r/d（平行板電容）；μ = sgn(n)·ħv_F·√(π|n|)（石墨烯 Dirac 能帶）。\n"
                 "每個閘極各一組，存在這個資料庫。圖的參數「閘極軸顯示成」選 n / μ / D 就會用這裡的值。\n"
                 "V₀ = 電荷中性點（Dirac 點）的閘極電壓：「R vs Vg（電阻）」會自動找 R₀ 最大的位置。",
                 bg=T.CARD, fg=T.MUTED, font=T.font(9), justify="left").pack(anchor="w", padx=12, pady=(10, 6))
        body = tk.Frame(dlg, bg=T.CARD)
        body.pack(fill="x", padx=12)
        for c, h in enumerate(("閘極參數", "介電層", "ε_r", "厚度 d (nm)", "V₀ (V)", "")):
            tk.Label(body, text=h, bg=T.CARD, fg=T.FAINT, font=T.font(8)).grid(row=0, column=c, sticky="w", padx=(0, 8))
        rows = {}
        mats = list(GC.MATERIALS)

        def info_text(r):
            try:
                cal = dict(eps_r=float(r["eps"].get()), d_nm=float(r["d"].get()), V0=float(r["V0"].get() or 0))
                C = GC.capacitance(cal)
                return f"C = {C * 1e5:.3g} nF/cm²，每 1 V = {C / GC.E / 1e16:.3g}×10¹² cm⁻²"
            except (ValueError, ZeroDivisionError):
                return "（數字不對）"
        if not gates:
            tk.Label(body, text="這個資料庫沒有閘極掃描軸", bg=T.CARD, fg=T.MUTED).grid(row=1, column=0, columnspan=5, sticky="w")
        for k, n in enumerate(gates, start=1):
            cal = GC.get(n)
            r = {"mat": tk.StringVar(value=cal.get("material") if cal.get("material") in mats else "自訂"),
                 "eps": tk.StringVar(value=f"{cal['eps_r']:g}"), "d": tk.StringVar(value=f"{cal['d_nm']:g}"),
                 "V0": tk.StringVar(value=f"{cal.get('V0') or 0:g}")}
            tk.Label(body, text=n + ("　（預設值）" if cal.get("default") else ""), bg=T.CARD, fg=T.TEXT,
                     font=T.font(9, "bold")).grid(row=2 * k - 1, column=0, sticky="w", padx=(0, 8), pady=(4, 0))
            cb = ttk.Combobox(body, textvariable=r["mat"], values=mats, state="readonly", width=8)
            cb.grid(row=2 * k - 1, column=1, sticky="w", padx=(0, 8), pady=(4, 0))
            ttk.Entry(body, textvariable=r["eps"], width=6).grid(row=2 * k - 1, column=2, sticky="w", padx=(0, 8), pady=(4, 0))
            ttk.Entry(body, textvariable=r["d"], width=8).grid(row=2 * k - 1, column=3, sticky="w", padx=(0, 8), pady=(4, 0))
            ttk.Entry(body, textvariable=r["V0"], width=9).grid(row=2 * k - 1, column=4, sticky="w", padx=(0, 8), pady=(4, 0))
            lab = tk.Label(body, text=info_text(r), bg=T.CARD, fg=T.FAINT, font=T.font(8))
            lab.grid(row=2 * k, column=1, columnspan=5, sticky="w")
            prov = GC.provenance_text(n)
            if prov:
                Tooltip(lab, prov)
            r["lab"] = lab

            def on_mat(*_a, r=r):
                e = GC.MATERIALS.get(r["mat"].get())
                if e:
                    r["eps"].set(f"{e:g}")
            r["mat"].trace_add("write", on_mat)
            for key in ("eps", "d", "V0"):
                r[key].trace_add("write", lambda *_a, r=r: r["lab"].configure(text=info_text(r)))
            rows[n] = r
        bots = [n for n in gates if GC._side(n) == "bottom"]
        tops = [n for n in gates if GC._side(n) == "top"]
        dual_vars = None
        if bots and tops:                                   # 雙閘極 n–D 的中性點（D = 0）
            d = self._gatecal.get("__dual__") or {}
            nb = d.get("b") if d.get("b") in bots else bots[0]
            nt = d.get("t") if d.get("t") in tops else tops[0]
            db_ = tk.Frame(dlg, bg=T.CARD)
            db_.pack(fill="x", padx=12, pady=(8, 0))
            tk.Label(db_, text=f"雙閘極 n–D 的中性點（D = 0）：{nb} =", bg=T.CARD, fg=T.TEXT,
                     font=T.font(9)).pack(side="left")
            vb_var = tk.StringVar(value="" if d.get("Vb0") is None else f"{d['Vb0']:g}")
            ttk.Entry(db_, textvariable=vb_var, width=8).pack(side="left", padx=4)
            tk.Label(db_, text=f"V、{nt} =", bg=T.CARD, fg=T.TEXT, font=T.font(9)).pack(side="left")
            vt_var = tk.StringVar(value="" if d.get("Vt0") is None else f"{d['Vt0']:g}")
            ttk.Entry(db_, textvariable=vt_var, width=8).pack(side="left", padx=4)
            tk.Label(db_, text="V（空白 = 用各自的 V₀；「電荷中性線」頁的 n–D 自動校正會填）", bg=T.CARD, fg=T.FAINT,
                     font=T.font(8)).pack(side="left")
            dual_vars = (nb, nt, vb_var, vt_var, d.get("src") or "手動")
        o = GC.opts()
        ob = tk.Frame(dlg, bg=T.CARD)
        ob.pack(fill="x", padx=12, pady=(10, 0))
        tk.Label(ob, text="石墨烯 v_F (m/s)", bg=T.CARD, fg=T.TEXT, font=T.font(9)).pack(side="left")
        vf_var = tk.StringVar(value=f"{o['vF']:g}")
        ttk.Entry(ob, textvariable=vf_var, width=9).pack(side="left", padx=6)
        qc_var = tk.BooleanVar(value=bool(o["qc"]))
        ttk.Checkbutton(ob, text="n 含量子電容（e ΔV = e²n/C + μ；介電層很薄時差比較多）", variable=qc_var).pack(
            side="left", padx=(10, 0))
        glob_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(dlg, text="其他資料庫也預設用這些介電層（例如底部閘極一律 SiO₂ 280 nm；"
                        "每個資料庫自己填的值優先）", variable=glob_var).pack(anchor="w", padx=12, pady=(8, 0))
        tk.Label(dlg, text="計算方式：C = ε₀·ε_r / d，n = C·(V_g − V₀) / e；μ = sgn(n)·ħ·v_F·√(π|n|)；"
                 "D = [C_b(V_b − V_b0) − C_t(V_t − V_t0)] / (2ε₀)。\n"
                 "ε_r 跟著材料（SiO₂ 3.9、hBN 3.5、Al₂O₃ 9、HfO₂ 25），選「自訂」可以填任意值；"
                 "頂部 hBN 是轉移的，厚度每個樣品不同（用 AFM 量）。",
                 bg=T.CARD, fg=T.FAINT, font=T.font(8), justify="left").pack(anchor="w", padx=12, pady=(6, 0))

        def ok():
            new = {}
            try:
                for n, r in rows.items():
                    eps, d = float(r["eps"].get()), float(r["d"].get())
                    if eps <= 0 or d <= 0:
                        raise ValueError
                    new[n] = dict(material=r["mat"].get(), eps_r=eps, d_nm=d, V0=float(r["V0"].get() or 0))
                vf = float(vf_var.get())
            except ValueError:
                self.status("ε_r、厚度要是正數，V₀、v_F 要是數字", "error")
                return
            new["__opts__"] = dict(vF=vf, qc=bool(qc_var.get()))
            # 記來源：跟原本不一樣的值記成「手動（閘極換算視窗）」，沒改的保留原本的來源與時間
            merged = GC.record_changes(dict(self._gatecal),
                                       {n: {k: v for k, v in c.items()} for n, c in new.items() if not n.startswith("__")},
                                       "手動（閘極換算視窗）")
            merged["__opts__"] = new["__opts__"]
            merged.pop("__dual__", None)
            if dual_vars is not None:
                nb, nt, vb_var, vt_var, src = dual_vars
                try:
                    if vb_var.get().strip() and vt_var.get().strip():
                        vb_new, vt_new = float(vb_var.get()), float(vt_var.get())
                        d_old = self._gatecal.get("__dual__") or {}
                        same = (d_old.get("b"), d_old.get("t"), d_old.get("Vb0"), d_old.get("Vt0")) == (nb, nt, vb_new, vt_new)
                        merged = GC.record_dual(merged, nb, nt, vb_new, vt_new,
                                                src if same else "手動（閘極換算視窗）", keep_time=same, old=d_old)
                except ValueError:
                    self.status("雙閘極中性點要是數字", "error")
                    return
            new = merged
            self._gatecal = new
            if glob_var.get():
                self.gui_settings["gatecal_default"] = {k: v for k, v in new.items() if k not in ("__dual__", "__log__")}
                ST.save_settings(self.gui_settings)
            self._apply_gate_roles()
            self._save_per_run()
            win.destroy()
            self.status("閘極換算已更新：" + "；".join(f"{n} {c['d_nm']:g} nm ε_r {c['eps_r']:g} V₀ {c['V0']:+g} V"
                                                   for n, c in new.items() if not n.startswith("__"))[:160], "ok")
            if self.tree.selection():
                self._schedule_plot()
        prov_all = "\n".join(t for t in (GC.provenance_text(n, long=True) for n in gates) if t)
        dsrc = GC.dual_provenance_text()
        if prov_all or dsrc:
            tk.Label(dlg, text="目前的值從哪裡來：\n" + "\n".join(t for t in (prov_all, dsrc) if t), bg=T.CARD, fg=T.MUTED,
                     font=T.font(8), justify="left").pack(anchor="w", padx=12, pady=(6, 0))
        bf = _sf.bar(padx=12, pady=10)
        ttk.Button(bf, text="確定", style="Accent.TButton", command=ok).pack(side="right")
        ttk.Button(bf, text="取消", style="Ghost.TButton", command=win.destroy).pack(side="left")
        ttk.Button(bf, text="📜 變更紀錄", style="Ghost.TButton", command=self.show_gatecal_log).pack(side="left", padx=6)
        sug = self.fab_gate_suggestion()                    # v2.82.0：Magic Tool 的製程紀錄有頂部 hBN 厚度
        tops_ = [n for n in rows if GC._side(n) == "top"]
        win._fab = None
        if sug and tops_:
            def fill_fab():
                for n_ in tops_:
                    rows[n_]["mat"].set("hBN")
                    rows[n_]["eps"].set(f"{sug['eps_r']:g}")
                    rows[n_]["d"].set(f"{sug['d_nm']:g}")
                self.status(f"頂部閘極帶入 Magic Tool 的 hBN 厚度 {sug['d_nm']:g} nm（按「確定」才存）", "ok")
            fb = ttk.Button(bf, text=f"⇩ 帶入 Magic Tool 的頂部 hBN（{sug['d_nm']:g} nm）", style="Small.TButton",
                            command=fill_fab)
            fb.pack(side="left", padx=6)
            Tooltip(fb, "這個樣品在 Magic Tool 的製程紀錄（堆疊最上面那層 hBN，或 AFM 量到的厚度）填進頂部閘極；按「確定」才存")
            win._fab = fill_fab
        win._ok, win._rows, win._vf, win._qc, win._glob = ok, rows, vf_var, qc_var, glob_var
        self._gatecal_dlg = win
        _sf.fit()
        return win

    def edit_gate_roles(self):
        """✎ 軸名稱與閘極：每個參數在圖上的名稱（例如 appl_voltage → V_ds），閘極是 V_g / V_bottom / V_top。
        所有圖的軸標籤、微分符號（dI_ds/dV_g…）、清單的「量測」欄都會跟著改。"""
        if not self.db:
            messagebox.showinfo("軸名稱", "先開一個資料庫")
            return
        units = {}
        for r in self.all_runs:
            for n in list(r.setpoints) + list(r.measured):
                units.setdefault(n, r.units.get(n, ""))
        names = sorted(units, key=lambda n: (n not in {g for r in self.all_runs for g in r.gate_params}, n))
        gates = sorted({n for r in self.all_runs for n in r.gate_params})
        win = tk.Toplevel(self.root)
        win.title("軸名稱與閘極")
        win.configure(bg=T.CARD)
        _sf = scroll_dialog(win, bg=T.CARD)        # 內容可以用滾輪捲動（小螢幕也看得到全部）
        dlg = _sf.body
        win.transient(self.root)
        tk.Label(dlg, text="每個量測參數在圖上的名稱。所有圖的軸標籤、微分符號（例如 dI_ds/dV_g）、清單的「量測」欄都會跟著改。\n"
                 "寫法：V_ds → V 加下標 ds；也可以用 $...$ 寫數學式。空白 = 自動。設定存在這個資料庫。\n"
                 "這裡改的是「所有圖」。只想改這一張圖、或只改這個分析的圖：在圖上點兩下那個軸標籤，"
                 "或用圖上方的「✎ 標題、軸標籤與範圍」，可以選「只有這張圖」或「這個分析的所有圖」。",
                 bg=T.CARD, fg=T.MUTED, font=T.font(9), justify="left", wraplength=T.px(720)).pack(anchor="w", padx=12, pady=(10, 6))
        roles = list(M.GATE_ROLES_INFO)
        labels = [M.GATE_ROLES_INFO[r]["label"] for r in roles]
        role_vars, sym_vars = {}, {}
        if gates:
            tk.Label(dlg, text="⚡ 閘極（沒有自訂名稱時用這個）", bg=T.CARD, fg=T.ACCENTS["2D"]["text"],
                     font=T.font(10, "bold")).pack(anchor="w", padx=12, pady=(4, 2))
            gb = tk.Frame(dlg, bg=T.CARD)
            gb.pack(fill="x", padx=12)
            for k, n in enumerate(gates):
                tk.Label(gb, text=n, bg=T.CARD, fg=T.TEXT, font=T.font(10, "bold")).grid(row=k, column=0, sticky="w", pady=2)
                var = tk.StringVar(value=labels[roles.index(M.gate_role(n))])
                ttk.Combobox(gb, textvariable=var, values=labels, state="readonly", width=58).grid(
                    row=k, column=1, sticky="w", padx=(10, 0), pady=2)
                role_vars[n] = var
        tk.Label(dlg, text="✎ 軸名稱", bg=T.CARD, fg=T.ACCENTS["1D"]["text"],
                 font=T.font(10, "bold")).pack(anchor="w", padx=12, pady=(10, 2))
        tk.Label(dlg, text="先選「是哪一種數據」，名稱、單位就有常用的選項（下拉選或自己打）。單位會照數值自動加在名稱後面，"
                           "名稱裡不用打單位；要固定某個單位（例如電流一律 nA）用「顯示單位」。",
                 bg=T.CARD, fg=T.MUTED, font=T.font(9), justify="left", wraplength=T.px(720)).pack(anchor="w", padx=12, pady=(0, 4))
        body = tk.Frame(dlg, bg=T.CARD)
        body.pack(fill="x", padx=12)
        for c, h in enumerate(("參數", "資料庫單位", "是哪一種數據", "自動的名稱", "名稱（下拉或自己打，空白 = 自動）", "顯示單位",
                               "用在")):
            tk.Label(body, text=h, bg=T.CARD, fg=T.FAINT, font=T.font(8)).grid(row=0, column=c, sticky="w", padx=(0, 10))
        kind_keys = list(M.AXIS_KINDS)
        kind_labels = [M.AXIS_KINDS[k]["label"] for k in kind_keys]
        kind_vars, unit_vars, name_boxes, unit_boxes = {}, {}, {}, {}
        stripped_now = []

        def fill_choices(n, first=False):
            """選了種類 → 名稱、單位的下拉選項跟著換；閘極的上下也跟著改。"""
            kk = kind_keys[kind_labels.index(kind_vars[n].get())]
            info = M.AXIS_KINDS[kk]
            auto = M.plain(M.strip_unit(M.auto_symbol(n, units[n])))
            name_boxes[n]["values"] = [""] + [x for x in info["names"] if x != auto] + ([auto] if auto else [])
            ok_units = info["units"] if info.get("unit") in (units[n], None) or not units[n] else []
            unit_boxes[n]["values"] = ["自動"] + list(ok_units)
            if not first and n in role_vars and info.get("role"):
                role_vars[n].set(labels[roles.index(info["role"])])
        for k, n in enumerate(names, start=1):
            u = units[n]
            used = sum(1 for r in self.all_runs if n in r.setpoints or n in r.measured)
            tk.Label(body, text=n, bg=T.CARD, fg=T.TEXT, font=T.font(9)).grid(row=k, column=0, sticky="w", padx=(0, 10))
            tk.Label(body, text=u or "—", bg=T.CARD, fg=T.MUTED, font=T.font(9)).grid(row=k, column=1, sticky="w", padx=(0, 10))
            kv = tk.StringVar(value=M.AXIS_KINDS[M.kind_of(n, u)]["label"])
            kb = ttk.Combobox(body, textvariable=kv, values=kind_labels, state="readonly", width=13)
            kb.grid(row=k, column=2, sticky="w", padx=(0, 10), pady=1)
            kind_vars[n] = kv
            tk.Label(body, text=M.plain(M.strip_unit(M.auto_symbol(n, u))), bg=T.CARD, fg=T.MUTED, font=T.font(9)).grid(
                row=k, column=3, sticky="w", padx=(0, 10))
            cur = str(M.CUSTOM_SYMBOLS.get(n) or "")
            clean = M.strip_unit(cur)
            if clean != cur:                                  # 以前存的名稱帶單位（例如 I (nA)）：先拿掉，按確定才存
                stripped_now.append(f"{cur} → {clean}")
            var = tk.StringVar(value=clean)
            nb = ttk.Combobox(body, textvariable=var, width=14)
            nb.grid(row=k, column=4, sticky="w", padx=(0, 10), pady=1)
            name_boxes[n] = nb
            uv = tk.StringVar(value=str(M.PARAM_UNIT.get(n) or "自動"))
            ub = ttk.Combobox(body, textvariable=uv, width=7)
            ub.grid(row=k, column=5, sticky="w", padx=(0, 10), pady=1)
            unit_boxes[n], unit_vars[n] = ub, uv
            tk.Label(body, text=f"{used} 筆", bg=T.CARD, fg=T.FAINT, font=T.font(8)).grid(row=k, column=6, sticky="w")
            sym_vars[n] = var
            fill_choices(n, first=True)
            kb.bind("<<ComboboxSelected>>", lambda e, n_=n: fill_choices(n_))
        if stripped_now:
            tk.Label(dlg, text="⚠ 名稱裡的單位拿掉了（單位會自動加，不用打）：" + "、".join(stripped_now)
                     + "。按「確定」存起來；要固定單位請用「顯示單位」。",
                     bg=T.CARD, fg=T.WARNING, font=T.font(9), justify="left",
                     wraplength=T.px(720)).pack(anchor="w", padx=12, pady=(4, 0))
        as_default = tk.BooleanVar(value=False)
        ttk.Checkbutton(dlg, text="其他資料庫也預設這樣設定（閘極與軸名稱）", variable=as_default).pack(
            anchor="w", padx=12, pady=(10, 0))

        def clear_all():
            for var in sym_vars.values():
                var.set("")
            for uv in unit_vars.values():
                uv.set("自動")

        def ok():
            glob_r = dict(self.gui_settings.get("gate_roles") or {})
            glob_s = dict(self.gui_settings.get("symbols") or {})
            for n, var in role_vars.items():
                role = roles[labels.index(var.get())]
                self._axes[n] = role
                M.GATE_ROLES[n] = role                         # 下面判斷「種類是不是自動猜的」要用新的上下
                if as_default.get():
                    glob_r[n] = role
            bad_units, stripped = [], []
            glob_u = dict(self.gui_settings.get("param_units") or {})
            glob_k = dict(self.gui_settings.get("param_kinds") or {})
            for n, uv in unit_vars.items():                     # v2.96.0：顯示單位（要和這一軸的單位對得上）
                uu = uv.get().strip()
                if uu in ("", "自動"):
                    uu = ""
                elif M.parse_unit(uu, units[n]) is None:
                    bad_units.append(f"{n}：{uu}（這一軸是 {units[n] or '沒有單位'}）")
                    continue
                if uu:
                    self._param_units[n] = uu
                elif n in glob_u:
                    self._param_units[n] = ""                   # 這個資料庫用自動（蓋過預設）
                else:
                    self._param_units.pop(n, None)
                if as_default.get():
                    if uu:
                        glob_u[n] = uu
                    else:
                        glob_u.pop(n, None)
            for n, kv in kind_vars.items():                     # 種類：和自動猜的一樣就不存
                kk = kind_keys[kind_labels.index(kv.get())]
                M.PARAM_KIND.pop(n, None)
                self._param_kinds.pop(n, None)
                if kk != M.kind_of(n, units[n]):
                    self._param_kinds[n] = kk
                    if as_default.get():
                        glob_k[n] = kk
                elif as_default.get():
                    glob_k.pop(n, None)
            for n, var in sym_vars.items():
                raw = var.get().strip()
                v = M.strip_unit(raw)
                if v != raw:
                    stripped.append(f"{raw} → {v}")
                if as_default.get():
                    if v:
                        glob_s[n] = v
                    else:
                        glob_s.pop(n, None)
                if v:
                    self._symbols[n] = v
                elif n in glob_s:
                    self._symbols[n] = ""              # 空白：這個資料庫用自動（蓋過其他資料庫的預設）
                else:
                    self._symbols.pop(n, None)
            if as_default.get():
                self.gui_settings["gate_roles"] = glob_r
                self.gui_settings["symbols"] = glob_s
                self.gui_settings["param_units"] = glob_u
                self.gui_settings["param_kinds"] = glob_k
                ST.save_settings(self.gui_settings)
            self._apply_gate_roles()
            self._save_per_run()
            win.destroy()
            self._fill_tree()
            self._update_conditions()
            changed = [f"{n} = {M.plain(M.symbol(n, units[n]))}" for n in names if M.CUSTOM_SYMBOLS.get(n)]
            fixed_u = [f"{n} 用 {M.PARAM_UNIT[n]}" for n in names if M.PARAM_UNIT.get(n)]
            msg = "軸名稱已更新" + ("：" + "、".join((changed + fixed_u)[:4]) if changed or fixed_u else "（全部自動）")
            if stripped:
                msg += "；名稱裡的單位拿掉了（單位會自動加，不用打）：" + "、".join(stripped[:3])
            if bad_units:
                msg += "；這些顯示單位對不上、沒有存：" + "、".join(bad_units[:3])
            self.status(msg, "warn" if (stripped or bad_units) else "ok")
            win._last_msg = msg
            if self.tree.selection():
                self._schedule_plot()
        bf = _sf.bar(padx=12, pady=10)
        ttk.Button(bf, text="確定", style="Accent.TButton", command=ok).pack(side="right")
        ttk.Button(bf, text="全部改回自動", style="Ghost.TButton", command=clear_all).pack(side="right", padx=6)
        ttk.Button(bf, text="取消", style="Ghost.TButton", command=win.destroy).pack(side="left")
        win._ok, win._vars, win._default, win._syms = ok, role_vars, as_default, sym_vars
        win._kinds, win._units, win._name_boxes, win._unit_boxes, win._fill = kind_vars, unit_vars, name_boxes, unit_boxes, fill_choices
        _sf.fit()
        return win

    def _on_category(self, cat):
        if cat == self.category:
            return
        self._filters[self.category] = self.filter_var.get()
        self._only_sel = None
        self.category = cat
        if cat == "2D" and self.cond.get("2D", "all") == "all":
            self.cond["2D"] = self._default_2d_cond()      # 2D 一定分成 磁場 / 電場 / 其他
        if cat == "1D":
            self.cond["1D"] = "all"
        self.cond_bar.select(self.cond.get(cat, "all"), notify=False)
        self._apply_accent()
        self._suspend = True
        self.tree.selection_remove(self.tree.selection())
        self._suspend = False
        if self.filter_var.get() != self._filters[cat]:
            self.filter_var.set(self._filters[cat])
        else:
            self._fill_tree()
        self._params_hold = True                          # v2.171.0：參數區等選好資料再建一次就好（以前先照「沒選資料」建、馬上又照選的資料重建，
        try:                                              # 八十幾個元件全部砍掉重做，Windows 上很慢）
            self._load_feature_list()
            self._welcome_soon()
            self._view["category"] = cat
            self._schedule_view_save()
            self._restore_selection(cat)
        finally:
            self._params_hold = False
        self._build_params()
