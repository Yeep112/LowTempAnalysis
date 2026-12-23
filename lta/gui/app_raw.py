"""原始資料模式、圖上的處理標籤（v2.115.0，使用者 2026-12-23）。

- 「◇ 原始」：一個按鈕把所有會動到資料的東西先關掉（找 B₀ 平移、平滑、扣背景、資料處理的步驟、去跳點、移除的點），
  圖的角落標「原始」；再按一次回到原本的設定（設定本身完全沒改，只是畫的時候先不套用）。
- 有任何處理在作用時，標題旁邊的小標籤和圖的右上角列出來（「平滑 5 · 扣背景 · B − B₀」）；存圖時可以留在圖上、加進檔名。

哪些參數算「處理」寫在參數自己身上（registry.P 的 raw = 不處理時的值、tag = 標籤文字）。
"""
from __future__ import annotations

import tkinter as tk

from . import theme as T
from ..core import pipeline as PL
from ..core import registry as RG
from ..core import spikes as SP

TAG_GID = "lta_proc_tags"
RAW_TEXT = "原始"
TAG_SEP = " · "


def tags_text(tags, raw=False):
    """圖角落、小標籤上的字。"""
    return RAW_TEXT if raw else TAG_SEP.join(tags)


def name_suffix(tags, raw=False):
    """加在預設檔名後面的字（「_平滑5_扣背景」；原始資料模式 = 「_原始」；沒有處理 = ""）。"""
    if raw:
        return "_" + RAW_TEXT
    keep = []
    for t in tags:
        s = "".join(ch for ch in str(t) if ch.isalnum() or ch in "₀-−")
        s = s.replace("−", "-")
        if s:
            keep.append(s)
    return ("_" + "_".join(keep)) if keep else ""


class RawMixin:
    raw_mode = False

    # ------------------------------------------------------------------ 現在真的在用的處理
    def steps_now(self):
        """這張圖真的會做的資料處理步驟（原始資料模式 = 不做）。"""
        if self.raw_mode:
            return []
        return PL.active_steps(getattr(self, "_pipeline", None), self.category)

    def proc_tags(self, analysis=None, params=None, items=None):
        """現在有哪些處理在作用（標籤文字的清單）。原始資料模式 = []。"""
        if self.raw_mode:
            return []
        a = analysis or self.current[self.category]
        try:
            p = self._params(per_item=True) if params is None else params
        except Exception:
            p = {}
        tags = PL.short_tags(self.steps_now()) + [t for t in RG.proc_tags(a, p)]
        try:
            ids = [it.run_id for it in items] if items is not None else [r.run_id for r in self._selected_infos()]
            n = sum(SP.count(r) for r in ids)
        except Exception:
            n = 0
        if n:
            tags.append(f"移除 {n} 點")
        out = []
        for t in tags:
            if t not in out:
                out.append(t)
        return out

    # ------------------------------------------------------------------ 開關
    def toggle_raw(self, on=None):
        """◇ 原始：開 = 平滑、扣背景、B₀ 平移、資料處理、去跳點、移除的點都先不套用；關 = 回到原本的設定。回傳現在有沒有開。"""
        on = (not self.raw_mode) if on is None else bool(on)
        if on == self.raw_mode:
            return on
        before = self.proc_tags() if on else []
        if on and getattr(self, "_eraser_on", False):          # 橡皮擦開著：先關掉（原始資料模式下移除的點看不出效果）
            try:
                self.toggle_eraser(False)
            except Exception:
                pass
        self.raw_mode = on
        SP.pause(on)
        self._paint_raw_btn()
        self._update_proc_chip()
        try:
            self._update_param_states()
        except Exception:
            pass
        if on:
            self.status("原始資料模式：開（先不套用：" + (TAG_SEP.join(before) if before else "目前本來就沒有處理")
                        + "；設定都還在，再按一次「◆ 原始」回來）", "ok")
        else:
            now = self.proc_tags()
            self.status("原始資料模式：關（回到原本的設定" + ("：" + TAG_SEP.join(now) if now else "，目前沒有處理") + "）", "ok")
        self._schedule_plot(delay=30)
        return on

    def _paint_raw_btn(self):
        if getattr(self, "_icon_btns", {}).get("raw") is None:
            return
        try:
            self._set_icon_text("raw", "◆ 原始" if self.raw_mode else "◇ 原始", "◆" if self.raw_mode else "◇")
            self._icon_btns["raw"].configure(style="SmallAccent.TButton" if self.raw_mode else "Small.TButton")
            self._icon_row.after_idle(self._icon_row.reflow)
        except (tk.TclError, AttributeError):
            pass

    def _update_param_states(self):
        """參數變灰（P.active）重新看一次：原始資料模式下跟著處理走的參數（例如 B₀ 門檻）會變灰。"""
        fn = getattr(self, "_refresh_active", None) or getattr(self, "_update_active", None)
        if fn is not None:
            fn()

    # ------------------------------------------------------------------ 圖上的標籤
    def tags_on_figure(self):
        return bool(self.gui_settings.get("proc_tags", True))

    def _draw_proc_tags(self, fig, analysis, items, params):
        """畫完之後在圖的右上角寫小字：原始資料模式寫「原始」，有處理就列出來；沒有處理、沒開原始模式 = 不寫。回傳寫的字。"""
        for t in list(fig.texts):
            if t.get_gid() == TAG_GID:
                t.remove()
        tags = self.proc_tags(analysis, params, items)
        text = tags_text(tags, self.raw_mode)
        fig._lta_proc_tags = text
        if not text or not self.tags_on_figure():
            return ""
        fig.text(0.995, 0.997, text, ha="right", va="top", fontsize=7, color="#6b7280", gid=TAG_GID)
        return text

    def _tag_artists(self, fig):
        return [t for t in fig.texts if t.get_gid() == TAG_GID]

    def _name_tags(self):
        """預設檔名後面要不要加處理（⚙ 設定 →「資料與輸出」，預設不加）。"""
        if not self.gui_settings.get("proc_tags_name", False):
            return ""
        try:
            return name_suffix(self.proc_tags(items=self.last_items), self.raw_mode)
        except Exception:
            return ""

    # ------------------------------------------------------------------ 標題旁邊的小標籤
    def _chip_click(self):
        if self.raw_mode:
            self.toggle_raw(False)
        elif self.steps_now():
            self.open_pipeline()
        else:
            self.status("這些處理是這個功能的參數（中間「參數」那一欄）；想先全部關掉看原始的資料 → 圖上方「◇ 原始」", "info")

    def _chip_tip(self):
        if self.raw_mode:
            return "原始資料模式開著：平滑、扣背景、B₀ 平移、資料處理、去跳點、移除的點都先不套用（設定都還在）。點一下關掉"
        tags = self.proc_tags()
        return ("這張圖有做這些處理：" + TAG_SEP.join(tags) + "。圖上方「◇ 原始」一次全部先關掉；"
                + ("點一下打開「🧪 資料處理」" if self.steps_now() else "各自在參數那一欄改")) if tags else ""

    def _update_proc_chip(self):
        chip = getattr(self, "proc_chip", None)
        if chip is None:
            return
        steps = self.steps_now()
        cfg_steps = PL.active_steps(getattr(self, "_pipeline", None), self.category)
        acc = T.ACCENTS.get(self.category, T.ACCENTS["1D"])
        try:
            tags = self.proc_tags()
            if self.raw_mode:
                chip.set("◆ " + RAW_TEXT, fg="#166534", bg="#dcfce7")
            elif tags:
                text = ("🧪 " if steps else "") + TAG_SEP.join(tags)
                chip.set(text if len(text) <= 34 else text[:32] + "…", fg=acc["text"], bg=acc["soft"])
            if self.raw_mode or tags:
                if not chip.winfo_ismapped():
                    tt = getattr(self, "_plot_tt", None)
                    if tt is not None:
                        chip.pack(side="right", padx=(6, 0), before=tt)
                    else:
                        chip.pack(side="right", padx=(6, 0))
            else:
                chip.pack_forget()
            if getattr(self, "_pipe_btn", None) is not None:
                self._set_icon_text("pipe", "🧪 資料處理 •" if cfg_steps else "🧪 資料處理", "🧪•" if cfg_steps else "🧪")
            if getattr(self, "_submean_btn", None) is not None:
                on = self.submean_on()
                self._set_icon_text("submean", "Δ 減平均 ✓" if on else "Δ 減平均", "Δ✓" if on else "Δ")
                self._icon_row.after_idle(self._icon_row.reflow)
        except tk.TclError:
            pass
