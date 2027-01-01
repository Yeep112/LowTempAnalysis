"""原始資料模式、圖上的處理標籤（v2.115.0，使用者 2026-12-23）。

- 「◇ 原始」：一個按鈕把所有會動到資料的東西先關掉（找 B₀ 平移、平滑、扣背景、資料處理的步驟、去跳點、移除的點），
  圖的角落標「原始」；再按一次回到原本的設定（設定本身完全沒改，只是畫的時候先不套用）。
- 有任何處理在作用時，標題旁邊的小標籤和圖的右上角列出來（「平滑 5 · 扣背景 · B − B₀」）；存圖時可以留在圖上、加進檔名。

哪些參數算「處理」寫在參數自己身上（registry.P 的 raw = 不處理時的值、tag = 標籤文字）。
"""
from __future__ import annotations
from ..core.quiet import swallowed as _swallowed

import tkinter as tk

from . import theme as T
from ..core.runfilter import run_span
from ..core import pipeline as PL
from ..core import registry as RG
from ..core import spikes as SP

TAG_GID = "lta_proc_tags"


def _legend_outside(fig):
    """有沒有圖例放在座標軸右邊的外面。"""
    try:
        return any(ax.get_visible() and ax.get_legend() is not None and ax.get_legend().get_visible()
                   and ax.get_legend().get_bbox_to_anchor().x0 >= ax.bbox.x1 - 1 for ax in fig.axes)
    except Exception:
        _swallowed()
        return False
RAW_TEXT = "原始"
TAG_SEP = " · "
TITLE_SEP = "　｜ "         # 整張圖的標題和後面接的處理之間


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
        from ..core import logorder as LOGO
        steps = self.steps_now()
        steps = LOGO.keep(steps, LOGO.skipped(a, steps, p))     # v2.160.0：這個功能沒有做的（log、微分…）→ 標題後面也不寫
        try:
            axes = {str(i.setpoints[0]) for i in ([it.info for it in items] if items is not None else self._selected_infos()) if len(i.setpoints or []) == 1}
        except (AttributeError, TypeError, KeyError):          # KeyError：剛換資料庫，清單上選的還是上一個的
            axes = set()
        if axes and all(not PL.on_axis([{"key": "offset", "how": PL.PLATEAU}], x) for x in axes):      # 都是方波：沒有對齊平台（v2.224.0）
            steps = PL.on_axis(steps, next(iter(axes)))
        tags = PL.short_tags(steps) + [t for t in RG.proc_tags(a, p)]
        try:
            ids = [it.run_id for it in items] if items is not None else [r.run_id for r in self._selected_infos()]
            n = sum(SP.count(r) for r in ids)
        except Exception:
            n = 0
        if n:
            tags.append(f"移除 {n} 點")
        try:
            from ..core import repair as RP
            m = sum(RP.count(r) for r in ids) + int(getattr(self.fig, "_lta_nfix_n", 0) or 0)
        except Exception:
            m = 0
        if m:
            tags.append(f"手動修 {m} 處")
        try:
            up = sum(1 for r in ids if any(o.get("op") == "shift" for v in (RP.RAW.get(int(r)) or {}).values() for o in v))
        except Exception:
            up = 0
        if up:
            tags.append(f"手動平移 {up} 筆")
        from . import postproc
        tags += postproc.tags(self, a)                       # v2.156.0：再處理（再微分 / log…）也接在標題後面
        out = []
        for t in tags:
            if t not in out:
                out.append(t)
        return out

    # ------------------------------------------------------------------ 參考 run（v2.121.0：資料處理的「和另一筆 run 相減 / 相除」）
    def _ref_data(self, run_id, channel, kind):
        """pipeline 要參考那一筆的原始資料時叫這裡（可能在背景執行緒）：同一個資料庫的另一筆 run，同一個量測通道
        （那一筆沒有這個通道就用它的第一個）。kind = "curve" / "map"；種類不對、沒有這一筆 → None。移除的跳點照樣拿掉。"""
        if not self.db:
            return None
        try:
            ds = self._get_ds(int(run_id))
        except Exception:
            return None
        if ds is None:
            return None
        is_map = len(getattr(ds, "setpoints", ()) or ()) > 1
        if is_map != (kind == "map"):
            return None
        if is_map:
            return ds.map2d(channel)
        from dataclasses import replace
        c = ds.curve(channel)
        y = SP.apply(c.y.values, int(run_id), c.y.name)
        return c if y is c.y.values else replace(c, y=replace(c.y, values=y))

    def ref_run_now(self):
        """資料處理裡現在用哪一筆當參考（沒有 = None）。"""
        for st in PL.normalize(getattr(self, "_pipeline", None))["steps"]:
            if st["key"] == "ref" and st["on"] and PL.ref_run(st) is not None:
                return PL.ref_run(st)
        return None

    def set_ref_run(self, run_id, divide=False):
        """清單右鍵「當參考」：在資料處理加（或改）「和另一筆 run 相減 / 相除」那一步，放在最前面（lock-in 那一步後面）。
        run_id=None → 那一步關掉。可以 Ctrl+Z。回傳現在的參考 run。"""
        pipe = PL.normalize(getattr(self, "_pipeline", None))
        have = [st for st in pipe["steps"] if st["key"] == "ref"]
        if run_id is None:
            for st in have:
                st["on"] = False
            self.set_pipeline(pipe)
            self.status("參考 run：不用了（資料處理裡那一步關掉，Ctrl+Z 復原）", "ok")
            return None
        if have:
            st = have[0]
        else:
            st = PL.new_step("ref")
            k = next((i + 1 for i, s_ in enumerate(pipe["steps"]) if s_["key"] == "lockin"), 0)
            pipe["steps"].insert(k, st)
        st.update(on=True, run=str(int(run_id)), op=PL.REF_OPS[1 if divide else 0])
        pipe["on"] = True
        if (pipe["scope"] == "只有 1D" and self.category != "1D") or (pipe["scope"] == "只有 2D" and self.category != "2D"):
            pipe["scope"] = PL.SCOPES[0]
        if self.raw_mode:                                  # 原始資料模式開著看不到效果：先關掉
            self.toggle_raw(False)
        self.set_pipeline(pipe)
        self.status(f"參考 run {int(run_id)}：選別筆來看，畫出來的是「那一筆 {'÷' if divide else '−'} run {int(run_id)}」"
                    "（資料處理的一步；再按右鍵可以取消，Ctrl+Z 復原）", "ok")
        return int(run_id)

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
                _swallowed()
        if on and "shift" in (getattr(self, "_work_open", None) or ()):     # 手動平移也是：原始的時候本來就沒有平移（v2.172.0）
            from . import workbar
            workbar.toggle(self, "shift", False)
        self.raw_mode = on
        SP.pause(on)
        self._paint_raw_btn()
        self._update_proc_chip()
        try:
            self._update_param_states()
        except Exception:
            _swallowed()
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
            self._set_icon_text("raw", "◆ 原始" if self.raw_mode else "◇ 原始", "◆原" if self.raw_mode else "◇原")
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
        low = _legend_outside(fig)                          # 圖例放在圖的右邊外面：右上角是圖例的第一行，改寫在右下角
        fig.text(0.995, 0.003 if low else 0.997, text, ha="right", va="bottom" if low else "top", fontsize=7, color="#6b7280", gid=TAG_GID)
        return text

    def _tag_artists(self, fig):
        return [t for t in fig.texts if t.get_gid() == TAG_GID]

    def tags_into_title(self, custom=False):
        """v2.153.0（使用者 2026-12-25「減平均等外加修飾功能可以顯示在標題，接續原本標題一直往後加上去」）：
        做了哪些處理（減平均、扣背景、微分、平滑…）接在整張圖標題的後面：「run 451 · 名稱　｜ 減平均 · 微分」，角落那行小字就不寫了。
        沒有標題、或標題是自己改過的（不動使用者打的字）→ 照舊寫在角落。⚙ 設定關掉「圖上標出處理」→ 都不寫。
        存圖時設定不留這行字：_export_figure 會暫時把後面那一段拿掉。回傳有沒有接上去。"""
        fig = self.fig
        fig._lta_title_tags = None
        text = getattr(fig, "_lta_proc_tags", "")
        st = getattr(fig, "_suptitle", None)
        if not text or custom or not self.tags_on_figure() or st is None or not st.get_text().strip():
            return False
        suffix = TITLE_SEP + text
        base = st.get_text()
        if suffix not in base:
            st.set_text(base + suffix)
            st.set_wrap(True)
        fig._lta_title_tags = (st, suffix)
        for t in self._tag_artists(fig):
            t.remove()
        return True

    def title_without_tags(self, text=None):
        """標題去掉後面接的處理（改標題的小視窗預填用：不然按確定會把那一段也存成自己打的標題）。"""
        tt = getattr(self.fig, "_lta_title_tags", None)
        if text is None:
            st = getattr(self.fig, "_suptitle", None)
            text = st.get_text() if st is not None else ""
        return text.replace(tt[1], "", 1) if tt else text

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
                self._set_icon_text("pipe", "🧪 處理 •" if cfg_steps else "🧪 處理", "處理 •" if cfg_steps else "處理")
                from . import workbar
                workbar.refresh(self)
            if getattr(self, "_submean_btn", None) is not None:
                on = self.submean_on()
                self._set_icon_text("submean", "Δ 減平均 ✓" if on else "Δ 減平均", "Δ✓" if on else "Δ")
                self._icon_row.after_idle(self._icon_row.reflow)
        except tk.TclError:
            pass

    # ------------------------------------------------------------------ 方法段落（v2.116.0）
    def methods_text(self):
        """這張圖是怎麼做出來的，寫成可以貼進論文／實驗紀錄的一段字（中文一段、英文一句）：
        功能、run、量測值、和預設不同的參數、有作用的處理、軟體版本。原始資料模式、沒有處理都會寫明。"""
        from .. import __version__
        a = self.current[self.category]
        items = list(getattr(self, "last_items", None) or [])
        ids = [it.run_id for it in items] or [r.run_id for r in self._selected_infos()]
        runs = run_span(ids) or "（沒有選 run）"
        db = self.db.name if self.db else ""
        chans = []
        for it in items:
            ch = getattr(it, "measured", None)
            if ch and ch not in chans:
                chans.append(ch)
        try:
            p = self._params(per_item=False)
        except Exception:
            p = {}
        changed = []
        for q in a.global_params:
            if q.key in p and not RG._same_value(p[q.key], q.default) and not getattr(q, "aux", False):
                v = p[q.key]
                changed.append((q.label.split("（")[0], q.key, "是" if v is True else "否" if v is False else v))
        tags = self.proc_tags(a, None, items or None)
        proc_zh = "原始資料模式（平滑、扣背景、B₀ 平移、資料處理都沒有套用）" if self.raw_mode else \
            ("有做的處理：" + TAG_SEP.join(tags) if tags else "沒有做平滑、扣背景或其他處理")
        zh = (f"分析功能「{a.name}」，{runs}" + (f"，資料庫 {db}" if db else "") + (f"，量測值 {'、'.join(chans[:3])}" if chans else "") + "。"
              + ("和預設不同的參數：" + "；".join(f"{lab} = {v}" for lab, _k, v in changed) + "。" if changed else "參數都是預設值。")
              + proc_zh + f"。軟體：LowTempAnalysis v{__version__}。")
        rr = (f"run {ids[0]}" if len(ids) == 1 else f"runs {min(ids)}-{max(ids)} ({len(ids)} runs)") if ids else "no run selected"
        proc_en = "raw-data mode (no smoothing, background subtraction, field re-centring or pipeline steps applied)" if self.raw_mode \
            else ("processing applied: " + ", ".join(tags) if tags else "no smoothing or background subtraction applied")
        en = (f"Data were analysed with LowTempAnalysis v{__version__} (analysis \"{a.name}\"; {rr}"
              + (f"; database {db}" if db else "")
              + ("; non-default parameters: " + ", ".join(f"{k}={v}" for _l, k, v in changed) if changed else "; default parameters")
              + f"; {proc_en}).")
        return zh + "\n\n" + en

    def copy_methods(self):
        """🧾 複製方法段落到剪貼簿。回傳那段字。"""
        if getattr(self, "result", None) is None:
            self.status("先畫一張圖，才有方法可以寫", "warn")
            return ""
        text = self.methods_text()
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
        except tk.TclError:
            pass
        self.status("已複製方法段落（功能、run、參數、處理、版本；中文一段、英文一句）：貼進論文或實驗紀錄", "ok")
        return text
