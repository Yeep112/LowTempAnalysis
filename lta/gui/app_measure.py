"""🔬 量測（v2.88.0）：主視窗上的入口。量測控制台本身在 `lta/measure/gui.py`，量測引擎是另一個程序。

- 上方的「🔬 量測」按鈕只在量測電腦顯示（`lta/measure/presence.py`）；一般電腦只用分析，上方列和原本一樣。
- 「▾ 工具 → 🔬 量測」每台都有：一般電腦打開的是模擬模式（不碰儀器）。
- 開引擎（最多十幾秒）在背景做，主視窗不卡；控制台是另一個視窗，同時只開一個。
- 量測 notebook（Measurement.ipynb）照舊保留：軟體只讀它和 init 檔，不改。
"""
from __future__ import annotations

import tkinter as tk



class MeasureMixin:
    """App 的「🔬 量測」部分。"""

    def measure_mode(self):
        m = (getattr(self, "gui_settings", None) or {}).get("measure_ui", "auto")
        return m if m in ("auto", "on", "off") else "auto"

    def measure_here(self, refresh=False):
        """(上方要不要顯示 🔬 量測, 為什麼)。結果記住，改設定或匯入授權才重算。"""
        if refresh or getattr(self, "_measure_here", None) is None:
            from ..measure import presence
            try:
                self._measure_here = presence.detect(self.measure_mode())
            except Exception as e:                        # 判斷失敗就當一般電腦，不影響分析
                self._measure_here = (False, f"判斷失敗：{e}")
        return self._measure_here

    def _build_measure_btn(self, sub):
        """標題列左邊「低溫量測分析」下面那一行：量測電腦把英文副標換成「🔬 量測」（標題列不會變寬，小螢幕也不會擠掉右邊的按鈕）。"""
        from . import theme as T
        from .widgets import Tooltip
        acc = T.ACCENTS["1D"]
        self.measure_btn = tk.Label(sub, text="🔬 量測", bg=acc["main"], fg="white", font=T.font(9, "bold"),
                                    padx=8, pady=1, cursor="hand2")
        self.measure_btn.bind("<Button-1>", lambda e: self.open_measure())
        Tooltip(self.measure_btn, lambda: "🔬 量測控制台：儀器、斜坡、安全停止、還缺什麼（只有量測電腦顯示這個按鈕："
                                          f"{self.measure_here()[1]}）。量測 notebook 照舊可以用、拿來核對")
        self._place_measure_btn()

    def _place_measure_btn(self):
        b = getattr(self, "measure_btn", None)
        if b is None:
            return
        sub_t = getattr(self, "_subtitle", None)
        if self.measure_here()[0]:
            if sub_t is not None:
                sub_t.pack_forget()
            kw = {"before": self.version_badge} if getattr(self, "version_badge", None) is not None else {}
            b.pack(side="left", **kw)
        else:
            b.pack_forget()
            if sub_t is not None and not sub_t.winfo_manager():
                kw = {"before": self.version_badge} if getattr(self, "version_badge", None) is not None else {}
                sub_t.pack(side="left", **kw)

    def set_measure_mode(self, mode):
        from ..measure import presence
        mode = mode if mode in presence.MODES else "auto"
        self.gui_settings["measure_ui"] = mode
        try:
            from . import style as ST
            ST.save_settings(self.gui_settings)
        except Exception:
            pass
        shown, why = self.measure_here(refresh=True)
        self._place_measure_btn()
        self.status(f"上方的 🔬 量測：{presence.MODE_TEXT[mode]}（{'顯示' if shown else '不顯示'}：{why}）", "info")
        return shown

    def _measure_menu(self, m):
        """「▾ 工具」選單裡的量測項目（每台電腦都有）。"""
        from ..measure import presence
        m.add_command(label="🔬 量測（量測控制台：儀器、斜坡、安全停止、還缺什麼）…", command=self.open_measure)
        sub = tk.Menu(m, tearoff=0)
        var = tk.StringVar(value=self.measure_mode())
        self._measure_mode_var = var
        for k in presence.MODES:
            sub.add_radiobutton(label=presence.MODE_TEXT[k], value=k, variable=var,
                                command=lambda k=k: self.set_measure_mode(k))
        m.add_cascade(label="🔬 上方的量測按鈕：" + presence.MODE_TEXT[self.measure_mode()], menu=sub)

    def open_measure(self, mode="sim", info=None):
        """打開量測控制台。已經開著就拿到前面。引擎在背景開（不讓主視窗卡住）。回傳控制台（測試用）或 None。"""
        con = getattr(self, "_measure_console", None)
        if con is not None:
            try:
                if con.root.winfo_exists():
                    con.root.deiconify()
                    con.root.lift()
                    return con
            except tk.TclError:
                pass
            self._measure_console = None
        from ..measure import client as CL

        def made(res):
            info_, err = res
            top = tk.Toplevel(self.root)
            from ..measure import gui as MG
            self._measure_console = MG.Console(top, mode=mode, info=info_ if not err else None,
                                               start=(lambda m: CL.start_engine(m)) if not err else self._measure_no_engine(err))
            self.status("🔬 量測控制台開好了（" + ("模擬模式：不碰儀器" if mode == "sim" else "真實儀器") + "）", "info")

        if info is not None:
            made((info, None))
            return self._measure_console
        self.status("🔬 正在開量測引擎（模擬模式，不碰儀器）……", "info")

        def work():
            try:
                return CL.start_engine(mode), None
            except Exception as e:
                return None, f"{type(e).__name__}：{e}"
        self.submit(work, made)
        return None

    @staticmethod
    def _measure_no_engine(err):
        def start(_m):
            from ..measure import client as CL
            raise CL.NoEngine(err)
        return start
