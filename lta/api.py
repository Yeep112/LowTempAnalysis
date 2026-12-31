"""在 Jupyter / 自己的程式裡畫出和 LowTempAnalysis 介面一樣的圖（v2.77.0，使用者 2026-12-18「📜 複製成 Python 程式碼」）。

介面的 ⋯ 更多 →「📜 複製成 Python 程式碼」會產生像這樣的程式（貼進 notebook 就能跑）：

    import sys
    sys.path.insert(0, r"D:\\LowTempAnalysis")          # 程式資料夾
    from lta import api
    fig, res = api.plot(r"D:\\Data\\X001.db", guids=["aaaaaaaa-..."], analysis="微分 dV/dI · dI/dV",
                        params={"window": 11}, pipeline=[{"key": "smooth", "on": True, "window": 7}])
    fig.savefig("fig.png", dpi=300)

也可以只拿資料：

    d = api.data(r"D:\\Data\\X001.db", guid="aaaaaaaa-...")     # {"I_bias": array, "meas_voltage_K2": array, ...}

這個檔不 import tkinter（沒有視窗的電腦、Jupyter 都可以用）。介面記在樣品資料夾的設定（移除的跳點、holder、閘極換算、
lock-in 振幅、軸名稱）預設也會一起套用（use_saved=False 可以關掉）。
"""
from __future__ import annotations
from .core.quiet import swallowed as _swallowed

import json
import os

import numpy as np

__all__ = ["analyses", "find_analysis", "Session", "plot", "run_template", "data", "finish", "to_hex"]


# ---------------------------------------------------------------------------- 功能清單
def analyses(category=None):
    """所有分析功能的名稱：{"1D": [...], "2D": [...]}；給 category 只回那一類的清單。"""
    from .core.registry import load_analyses
    allf = load_analyses()
    if category:
        return [a.name for a in allf.get(category, [])]
    return {c: [a.name for a in lst] for c, lst in allf.items()}


def find_analysis(name):
    """功能名稱（或介面上顯示的標題）→ Analysis。找不到 → KeyError（列出最接近的幾個）。"""
    from .core.registry import load_analyses
    allf = [a for lst in load_analyses().values() for a in lst]
    for a in allf:
        if a.name == name:
            return a
    for a in allf:
        if name in [a.title(p) for p in ("4", "2")]:
            return a
    near = [a.name for a in allf if any(w and w in a.name for w in str(name).split())][:5]
    raise KeyError(f"沒有「{name}」這個功能" + (f"；是不是：{'、'.join(near)}" if near else ""))


def to_hex(color):
    """matplotlib 認得的顏色（名稱、(r, g, b[, a])）→ "#rrggbb"。"""
    from matplotlib.colors import to_hex as _h
    try:
        return _h(color)
    except (ValueError, TypeError):
        return str(color)


# ---------------------------------------------------------------------------- 介面記住的狀態
def _per_run_file(db_path):
    return os.path.join(os.path.dirname(os.path.abspath(db_path)), "01 Figure", "gui", "per_run_settings.json")


def _gui_settings():
    try:
        from .core import paths as P
        with open(os.path.join(P.user_dir(create=False), "gui_settings.json"), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


class Session:
    """一個 .db ＋ 介面替它記住的設定。plot() 每次都會建一個；要畫很多張可以自己建一個重複用。"""

    def __init__(self, db, use_saved=True):
        from .core.db import QDB
        self.db = db if hasattr(db, "runs") and hasattr(db, "load") else QDB(str(db))
        self.use_saved = bool(use_saved)
        self.saved = {}
        self.gui = {}
        if self.use_saved:
            try:
                with open(_per_run_file(self.db.path), encoding="utf-8") as f:
                    self.saved = (json.load(f) or {}).get(self.db.name, {}) or {}
            except (OSError, ValueError, TypeError, AttributeError):
                self.saved = {}
            self.gui = _gui_settings()
        self._cache = {}

    # ---- 和介面的 App._apply_gate_roles / _apply_current_unit 一樣（selftest 比對兩邊畫出來的圖）
    def view(self):
        v = self.saved.get("__view__") or {}
        return v if isinstance(v, dict) else {}

    def holder(self):
        from .core import measurement as M
        h = self.view().get("holder")
        return h if h in M.HOLDERS else "平行板"

    def holder_for(self, rid):
        from .core import measurement as M
        h = self.holder()
        segs = []
        for seg in self.view().get("holder_segs") or []:
            try:
                if seg[1] in M.HOLDERS:
                    segs.append((int(seg[0]), seg[1]))
            except (TypeError, ValueError, IndexError):
                continue
        for start, hh in sorted(segs):
            if int(rid) >= start:
                h = hh
        return h

    def apply(self, channel=None, units=None):
        """把設定放進各模組的全域狀態（畫圖之前呼叫；plot() 會自己做）。"""
        from .core import measurement as M
        from .core import registry as RG
        from .core import gatecal as GC
        from .core import spikes as SP
        g, s, v = self.gui, self.saved, self.view()
        if self.use_saved:                                # v2.128.0：批次、Notebook 也照「擬合的圖在角落畫殘差小圖」的設定
            from .core import physics as PH
            PH.set_resid(g.get("fit_resid", True))
        M.GATE_ROLES.clear()
        M.GATE_ROLES.update(g.get("gate_roles") or {})
        M.GATE_ROLES.update(s.get("__axes__") or {})
        M.CUSTOM_SYMBOLS.clear()
        M.CUSTOM_SYMBOLS.update(g.get("symbols") or {})
        M.CUSTOM_SYMBOLS.update(s.get("__symbols__") or {})
        M.PARAM_UNIT.clear()                                  # v2.96.0：每一軸固定的單位、數據種類（同介面）
        M.PARAM_UNIT.update({k: v for k, v in dict(g.get("param_units") or {}, **(s.get("__units__") or {})).items() if v})
        M.PARAM_KIND.clear()
        M.PARAM_KIND.update(dict(g.get("param_kinds") or {}, **(s.get("__kinds__") or {})))
        M.FIELD_HOLDER = self.holder()
        RG.LOCKIN_AMP.clear()
        for r, a in (s.get("__lockin_amp__") or {}).items():
            try:
                RG.LOCKIN_AMP[int(r)] = float(a)
            except (TypeError, ValueError):
                pass
        RG.IAC_LABEL["on"] = bool(v.get("iac"))
        cal = dict(g.get("gatecal_default") or {})
        cal.update(s.get("__gatecal__") or {})
        GC.apply(cal)
        SP.clear()
        from .core import sides as SD
        SD.load_store(s.get("__side__") if self.use_saved else None)
        if self.use_saved:
            SP.SPIKES.update(SP.from_store(s.get("__spikes__")))
        ch = channel if channel is not None else str(v.get("channel") or "")
        RG.PREFERRED_MEASURED[:] = [ch] if ch else []
        M.UNIT_OVERRIDE.clear()
        u = dict(units or {})
        if units is None and self.use_saved:
            for key, setting, choices in (("A", "current_unit", M.UNIT_CHOICES), ("T", "field_unit", M.FIELD_CHOICES),
                                          ("V", "volt_unit", M.VOLT_CHOICES)):
                sc = choices.get(g.get(setting, "自動"))
                if sc is not None:
                    u[key] = sc
        M.UNIT_OVERRIDE.update({k: val for k, val in u.items() if val is not None})

    def applied(self, channel=None, units=None):
        """with sess.applied(): …　畫完把各模組的全域狀態還原（在介面同一個程式裡用也不會改到介面的設定）。"""
        return _Applied(self, channel, units)

    # ---- 資料
    def info(self, run=None, guid=None):
        if guid:
            r = self.db.run_by_guid(guid)
            if r is None:
                raise KeyError(f"{self.db.name} 裡找不到 GUID {guid}")
            return r
        return self.db.info(int(run))

    def dataset(self, info):
        ds = self._cache.get(info.run_id)
        if ds is None:
            ds = self._cache[info.run_id] = self.db.load(info.run_id)
        return ds

    def items(self, infos, pipeline=None, labels=None, colors=None):
        from .core.registry import Book, Item
        from .core import pipeline as PL
        from .core.runfilter import labels as auto_labels
        infos = list(infos)
        auto = auto_labels(infos)                            # 和軟體的圖例一樣：不同的條件＋ run 編號（v2.174.0）
        steps = PL.normalize({"on": True, "steps": list(pipeline or [])})["steps"] if pipeline else []
        steps = [st for st in steps if st.get("on", True)]
        names = self.saved.get("__runlabels__") or {}
        out, book = [], Book(self.db.runs(), lambda r: self.dataset(self.db.info(int(r))))
        for k, info in enumerate(infos):
            lab = (labels[k] if labels and k < len(labels) else None) or names.get(str(info.run_id)) or auto[info.run_id]
            col = (colors[k] if colors and k < len(colors) else None) or f"C{k % 10}"
            out.append(Item(self.dataset(info), lab, col, steps=steps))
            out[-1].book = book
        return out


class _Applied:
    def __init__(self, sess, channel, units):
        self.sess, self.channel, self.units = sess, channel, units

    def __enter__(self):
        from .core import measurement as M
        from .core import registry as RG
        from .core import gatecal as GC
        from .core import spikes as SP
        import copy
        from .core import sides as SD
        self.side = SD.to_store()
        self.saved = dict(roles=dict(M.GATE_ROLES), sym=dict(M.CUSTOM_SYMBOLS), holder=M.FIELD_HOLDER,
                          amp=dict(RG.LOCKIN_AMP), iac=dict(RG.IAC_LABEL), cal=copy.deepcopy(GC.GATE_CAL),
                          spikes=copy.deepcopy(SP.SPIKES), pref=list(RG.PREFERRED_MEASURED),
                          units=dict(M.UNIT_OVERRIDE), punit=dict(M.PARAM_UNIT), pkind=dict(M.PARAM_KIND))
        self.sess.apply(channel=self.channel, units=self.units)
        return self.sess

    def __exit__(self, *exc):
        from .core import measurement as M
        from .core import registry as RG
        from .core import gatecal as GC
        from .core import spikes as SP
        s = self.saved
        from .core import sides as SD
        SD.load_store(self.side)
        M.GATE_ROLES.clear(); M.GATE_ROLES.update(s["roles"])                 # noqa: E702
        M.CUSTOM_SYMBOLS.clear(); M.CUSTOM_SYMBOLS.update(s["sym"])           # noqa: E702
        M.PARAM_UNIT.clear(); M.PARAM_UNIT.update(s["punit"])                 # noqa: E702
        M.PARAM_KIND.clear(); M.PARAM_KIND.update(s["pkind"])                 # noqa: E702
        M.FIELD_HOLDER = s["holder"]
        RG.LOCKIN_AMP.clear(); RG.LOCKIN_AMP.update(s["amp"])                 # noqa: E702
        RG.IAC_LABEL.clear(); RG.IAC_LABEL.update(s["iac"])                   # noqa: E702
        GC.apply(s["cal"])
        SP.SPIKES.clear(); SP.SPIKES.update(s["spikes"])                      # noqa: E702
        RG.PREFERRED_MEASURED[:] = s["pref"]
        M.UNIT_OVERRIDE.clear(); M.UNIT_OVERRIDE.update(s["units"])           # noqa: E702
        return False


# ---------------------------------------------------------------------------- 畫圖
def plot(db, runs=None, guids=None, analysis="曲線（IV / VI）", params=None, pipeline=None, channel=None,
         labels=None, colors=None, use_saved=True, units=None, fig=None, figsize=(8.0, 6.0), view=None,
         suptitle=None, style=None, session=None, lang="zh"):
    """畫一張和介面一樣的圖。回傳 (fig, Result)；Result.text 是文字結果、Result.cards 是圖上方的數字、Result.export 是表格。

    db       .db 的路徑（或 QDB）
    runs     run 編號清單；guids 也可以（換電腦、資料庫複本也找得到）
    analysis 功能名稱（介面左欄看到的；api.analyses() 列出全部）
    params   和預設不一樣的參數（其他用預設）；逐筆的參數寫成 {key: {run_id: 值}}
    pipeline 資料處理步驟：[{"key": "smooth", "on": True, ...}, ...]（介面「🧪 資料處理」）
    channel  量測通道（例如 "meas_voltage_K2"）；None = 介面上次選的
    lang     圖上的字："zh"（中文）、"en"（英文，v2.191.0）
    view     每張子圖的範圍、軸名稱、log：[{"xlim": (a, b), "ylim": ..., "xlabel": ..., "yscale": "log"}, ...]
    """
    import matplotlib
    a = find_analysis(analysis)
    sess = session or Session(db, use_saved=use_saved)
    with sess.applied(channel=channel, units=units), matplotlib.rc_context(_fonts()):
        fig, res = _plot(sess, a, runs, guids, params, pipeline, labels, colors, fig, figsize, view, suptitle, style)
    from .core import figtext
    figtext.speak(fig, lang)
    return fig, res


def _fonts():
    """腳本、notebook 裡 matplotlib 預設的字型沒有中文，軸名、圖例會變方框（v2.219.0）→ 你設的字型後面補一個中文字型。已經有的、找不到的不動。"""
    import matplotlib
    from matplotlib import font_manager
    rc = matplotlib.rcParams
    try:
        from .gui import theme as T
        found = T.cjk_font_candidates()
    except ImportError:                                   # 沒有 tkinter 的環境
        return {}
    mine = [n for f in rc["font.family"] for n in (rc["font.sans-serif"] if f == "sans-serif" else [f])]
    if not found or set(mine) & set(found):
        return {}
    have = {f.name for f in font_manager.fontManager.ttflist}
    mine = [n for n in mine if n in have][:1]             # 只留真的有裝的第一個：每多一個，每段字都要多找一次
    try:
        new = tuple(int(x) for x in matplotlib.__version__.split(".")[:2]) >= (3, 6)
    except ValueError:
        new = False
    names = mine + found[:1] if new else found[:1] + mine  # 舊版只會用第一個
    return {"font.family": names, "font.sans-serif": names, "axes.unicode_minus": False}


def _plot(sess, a, runs, guids, params, pipeline, labels, colors, fig, figsize, view, suptitle, style):
    from matplotlib.figure import Figure
    from .core import measurement as M
    from .core.registry import defaults_for
    infos = []
    for g in guids or []:
        infos.append(sess.info(guid=g))
    for r in runs or []:
        infos.append(sess.info(run=r))
    if not infos:
        raise ValueError("要給 runs=[...] 或 guids=[...]")
    items = sess.items(infos, pipeline=pipeline, labels=labels, colors=colors)
    items = a.use(items)
    p = defaults_for(a, items)
    for k, val in (params or {}).items():
        if isinstance(val, dict) and k in p and isinstance(p[k], dict):
            p[k] = {int(r): x for r, x in val.items()}
        else:
            p[k] = val
    from .core import logorder as LOGO
    p, _kind = LOGO.apply(a, items, p)                    # v2.160.0：log₁₀ 永遠最後取（微分完才取）
    if fig is None:
        fig = Figure(figsize=figsize, layout="constrained", facecolor="white")
        try:
            from matplotlib.backends.backend_agg import FigureCanvasAgg
            FigureCanvasAgg(fig)
        except Exception:
            _swallowed()
    if a.compute is not None:
        p = dict(p)
        p["_data"] = a.compute(items, dict(p), lambda *x: None)
    with M.holder_as(sess.holder_for(items[0].run_id) if items else None):
        res = a.func(fig, items, p)
    note = LOGO.volt_note(items)                          # 選的通道是 lock-in、這個功能要用 V：寫清楚 V 是哪裡來的（v2.165.0）
    if note:
        res.text = note + "\n" + (res.text or "")
    if getattr(res, "title", "") and suptitle is None:
        fig.suptitle(res.title, fontsize=10)
    finish(fig, view=view, suptitle=suptitle, style=style)
    return fig, res


def main_axes(fig):
    """圖裡真正的座標軸（不含色條）；順序和介面一樣。"""
    cbars = set()
    for ax in fig.axes:
        for coll in list(ax.collections) + list(ax.images):
            cb = getattr(coll, "colorbar", None)
            if cb is not None:
                cbars.add(cb.ax)
    return [ax for ax in fig.axes if ax not in cbars and (ax.axison or getattr(ax, "name", "") == "3d")]


def finish(fig, view=None, suptitle=None, style=None):
    """收尾：照介面上的範圍、軸名稱、log、標題、字的大小（介面產生的程式碼會把這些寫成 view=[...]）。"""
    axes = main_axes(fig)
    from matplotlib.ticker import ScalarFormatter
    for ax in fig.axes:                                    # 和介面一樣：刻度寫真的數字，不把共同的部分拿到角落（v2.165.0）
        for axis in (ax.xaxis, ax.yaxis):
            f = axis.get_major_formatter()
            if isinstance(f, ScalarFormatter):
                f.set_useOffset(False)
    for ax, v in zip(axes, view or []):
        if not v:
            continue
        for key, fn in (("xscale", ax.set_xscale), ("yscale", ax.set_yscale)):
            if v.get(key):
                try:
                    fn(v[key])
                except (ValueError, TypeError):
                    pass
        for key, fn in (("xlim", ax.set_xlim), ("ylim", ax.set_ylim)):
            lim = v.get(key)
            if lim and len(lim) == 2 and all(np.isfinite(float(x)) for x in lim):
                fn(*[float(x) for x in lim])
        if v.get("clim"):                                 # 自己調過的色階、「看弱的結構」（v2.205.0）
            from .core.colornorm import apply_norm, color_meshes
            for m in color_meshes(fig):
                if m.axes is ax:
                    apply_norm(m, *(list(v["clim"]) + [1.0])[:3])
        if v.get("xlabel") is not None:
            ax.set_xlabel(v["xlabel"])
        if v.get("ylabel") is not None:
            ax.set_ylabel(v["ylabel"])
        if v.get("title") is not None:
            ax.set_title(v["title"])
    if suptitle:
        fig.suptitle(suptitle, fontsize=10)
    if style:
        try:
            from .gui import style as ST                  # style.py 只用 json / os（不碰 tkinter）
            ST.apply_style(fig, style)
        except Exception:
            _swallowed()
    try:
        from .analysis1d._common import settle_legends
        settle_legends(fig)                               # v2.205.0：圖例蓋到數據就移開，和視窗裡一樣
    except Exception:
        _swallowed()
    return fig


def describe_view(fig):
    """目前的圖 → view=[...]（finish 用）：每張子圖的範圍、軸名稱、log。"""
    out = []
    for ax in main_axes(fig):
        if getattr(ax, "name", "") == "3d":
            out.append({})
            continue
        v = {"xlim": [float(x) for x in ax.get_xlim()], "ylim": [float(x) for x in ax.get_ylim()],
             "xlabel": ax.get_xlabel(), "ylabel": ax.get_ylabel()}
        if ax.get_xscale() != "linear":
            v["xscale"] = ax.get_xscale()
        if ax.get_yscale() != "linear":
            v["yscale"] = ax.get_yscale()
        if ax.get_title():
            v["title"] = ax.get_title()
        out.append(v)
    return out


# ---------------------------------------------------------------------------- 分析範本（v2.78.0）
def run_template(db, runs=None, guids=None, analysis="曲線（IV / VI）", params=None, pipeline=None, channel=None,
                 use_saved=True, units=None, keep_figures=False):
    """📊 分析範本：同一組設定一筆一筆畫（例如每個溫度），收集結果卡 → [{"run", "T", "desc", "guid", "cards", "error"}]。
    和介面「📊 分析範本」的總表一樣；core.summary.csv_text(rows) 存 CSV、column_values(rows, "Ic") 拿數字（SI）畫結果對溫度。
    keep_figures=True 時每一列多一個 "fig"。"""
    sess = Session(db, use_saved=use_saved)
    targets = [("guid", g) for g in (guids or [])] + [("run", r) for r in (runs or [])]
    rows = []
    for kind, v in targets:
        info = sess.info(guid=v) if kind == "guid" else sess.info(run=v)
        row = dict(run=info.run_id, T=info.T_K, desc=info.exp_name, guid=getattr(info, "guid", ""), cards={}, error="")
        try:
            fig, res = plot(db, guids=[info.guid] if getattr(info, "guid", "") else None,
                            runs=None if getattr(info, "guid", "") else [info.run_id], analysis=analysis, params=params,
                            pipeline=pipeline, channel=channel, units=units, session=sess)
            for c in list(getattr(res, "cards", None) or []) + list(getattr(res, "file_cards", None) or []):
                if len(c) >= 2 and str(c[0]) not in row["cards"]:
                    row["cards"][str(c[0])] = str(c[1])
            if keep_figures:
                row["fig"] = fig
        except Exception as e:                            # 一筆不行不影響其他筆
            row["error"] = f"{type(e).__name__}: {e}"[:160]
        rows.append(row)
    rows.sort(key=lambda r: (r.get("T") is None, r.get("T") or 0, r["run"]))
    return rows


# ---------------------------------------------------------------------------- 只拿資料
def data(db, run=None, guid=None, use_saved=True):
    """一筆 run 的原始資料：{欄位名稱: numpy 陣列}（qcodes 的 SI 單位，沒有處理過）。
    和 qcodes 的 load_by_guid(guid).get_parameter_data() 是同一份資料；這裡直接讀 .db，不用裝 qcodes。"""
    sess = Session(db, use_saved=use_saved)
    info = sess.info(run=run, guid=guid)
    ds = sess.dataset(info)
    return {k: np.asarray(v) for k, v in ds.data.items()}
