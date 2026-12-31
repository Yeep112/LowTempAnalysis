"""⌫ 修 noise（v2.139.0）：任何分析的圖上選一段（點一下、框選）→ 圖上方出現一列：平滑、直線補、接回去、拿掉、放回原本。

- 「原始資料」：改那一筆資料（core/repair.RAW、spikes），所有分析跟著變。圖上的點對得到原始點時才有
  （曲線、微分、dV/dI 對 V、lock-in…；色圖的格子對得到掃描的格子時）。
- 「只有這張圖」：改畫出來的那條線 / 色圖（core/repair.VIEW），任何分析都可以；算出來的數字不變，文字結果和圖角落會寫。
選點的動作在 interact.EraserTool；這裡是「圖上有哪些線可以選、鍵怎麼取、修完怎麼套用、那一列按鈕」。
"""
from __future__ import annotations

import re
import tkinter as tk
from tkinter import ttk

import numpy as np

from . import theme as T
from .widgets import Tooltip, text_width
from ..core import repair as RP
from ..core.quiet import swallowed as _swallowed

MIN_POINTS = 5
TARGETS = (("raw", "原始資料（所有分析一起變）"), ("view", "只有這張圖"))


# ---------------------------------------------------------------- 圖上的線、色圖：鍵
def _owner(label, items):
    """這條線是哪一筆的：圖例文字開頭是那一筆的標籤 → r編號，其餘文字留著；只有一筆 → 就是它；分不出來 → 全部的編號（換了選取就不套用）。"""
    lab = str(label or "").lstrip("_")
    best = None
    for it in items:
        t = str(getattr(it, "label", "") or "")
        if t and lab.startswith(t) and (best is None or len(t) > len(best[1])):
            best = (it.run_id, t)
    if best is not None:
        return f"r{best[0]}", lab[len(best[1]):].strip()
    if len(items) == 1:
        return f"r{items[0].run_id}", re.sub(r"^child\d+$", "", lab)
    return "r" + ",".join(str(i) for i in sorted(it.run_id for it in items)), re.sub(r"^child\d+$", "", lab)


def x_factor(ax):
    """橫軸顯示單位 → SI 的倍數（「I (μA)」→ 1e-6）；看不懂 → 1。"""
    from ..core.measurement import base_unit
    lab = str(ax.get_xlabel() or "")
    if not lab:                                             # 上下兩張共用橫軸：名稱只寫在下面那張
        try:
            lab = next((str(q.get_xlabel()) for q in ax.get_shared_x_axes().get_siblings(ax) if q.get_xlabel()), "")
        except Exception:
            _swallowed()
    m = re.search(r"\(([^()]*)\)\s*$", lab)
    return base_unit(m.group(1))[1] if m else 1.0


def lines_of(fig):
    """可以修的線：[(第幾張座標軸, ax, 線)]（參考線、記號、太短的不算）。"""
    out = []
    for k, ax in enumerate(getattr(fig, "axes", []) or []):
        if getattr(ax, "name", "") == "3d" or getattr(ax, "lta_inset", False):
            continue
        for ln in ax.get_lines():
            if ln.get_gid() == "nohover" or getattr(ln, "lta_spike_mark", False) or getattr(ln, "lta_split", False) \
                    or getattr(ln, "lta_drag", None) is not None:
                continue
            if len(ln.get_xdata(orig=True)) >= MIN_POINTS:
                out.append((k, ax, ln))
    return out


def tag_lines(fig, items):
    """剛畫好的圖：每條線記下鍵（_lta_vkey）和橫軸的 SI 倍數。使用者之後改標籤、改圖例名稱都不影響。"""
    seen = {}
    for k, ax, ln in lines_of(fig):
        own, rest = _owner(ln.get_label(), items)
        base = f"{own}|{k}|{rest}"
        n = seen[base] = seen.get(base, -1) + 1
        ln._lta_vkey = f"{base}|{n}"
        ln._lta_xsi = x_factor(ax)


def fix_view(fig, name, items, res=None):
    """畫好之後套用「只有這張圖」的修改。回傳 [(線的鍵, 幾處)]；修過的線多一張「manual_fix」匯出表（修之前、之後）。"""
    tag_lines(fig, items)
    if RP.PAUSED[0] or not RP.VIEW.get(name):
        return []
    done, rows, axes = [], [], set()
    for _k, ax, ln in lines_of(fig):
        x, y = np.asarray(ln.get_xdata(orig=True)), np.asarray(ln.get_ydata(orig=True))
        try:
            x, y = x.astype(float), y.astype(float)
        except (TypeError, ValueError):
            continue
        y2, n = RP.apply_view(name, ln._lta_vkey, x * ln._lta_xsi, y)
        if not n:
            continue
        ln._lta_before = y
        ln.set_ydata(y2)
        axes.add(ax)
        done.append((ln._lta_vkey, n))
        lab = str(ln.get_label() or "").lstrip("_")
        rows += [[lab, float(a), None if not np.isfinite(b) else float(b), None if not np.isfinite(c) else float(c)]
                 for a, b, c in zip(x, y, y2)]
    for ax in axes:                                         # 尖峰修掉之後縱軸範圍跟著縮（使用者自己設的範圍之後才套用）
        try:
            ax.relim()
            ax.autoscale_view(scalex=False)
        except Exception:
            _swallowed()
    if rows and res is not None and isinstance(getattr(res, "export", None), dict):
        res.export = dict(res.export, manual_fix=(["line", "x（圖上的單位）", "y 修之前", "y 修之後"], rows))
    return done


def note(name, items, done, maps):
    """文字結果最後一行：修過什麼。沒有 → ""。"""
    if RP.PAUSED[0]:
        return ""
    out = []
    raw = [(it.run_id, RP.count(it.run_id)) for it in items]
    raw = [(r, n) for r, n in raw if n]
    if raw:
        out.append("✎ 手動修過原始資料：" + "、".join(f"run {r} {n} 處" for r, n in raw[:8]) + "（原始 .db 沒有動；「⌫ 修 noise」右鍵可以全部放回）")
    n = sum(k for _key, k in done) + maps
    if n:
        out.append(f"✎ 只在這張圖手動修過 {n} 處：上面的數字是修之前的資料算的；CSV 的 manual_fix 有修之前、之後")
    return "\n".join(out)


def raw_from_view(app, sel):
    """選到的是畫出來的線（那個分析沒有把原始點交出來）：橫軸就是掃描的那個量、點也對得上 → 換成原始的第幾點。
    來回掃、又分不出是去程還是回程的不換（不然會兩邊一起改）。{(run, 通道): {第幾點}}，任何一條對不到 → {}。"""
    from ..analysis1d._common import sweep_legs
    by = {it.run_id: it for it in app.last_items}
    out = {}
    for key, (idx, x_si) in sel.items():
        m = re.match(r"r(\d+)\|", key)
        it = by.get(int(m.group(1))) if m else None
        if it is None:
            return {}
        try:
            c = it.ds.curve(it.measured)
        except (ValueError, KeyError, TypeError, NotImplementedError):
            return {}
        xr = np.asarray(c.x.values, float)
        fin = np.flatnonzero(np.isfinite(xr))
        xv = x_si[np.isfinite(x_si)]
        if fin.size < MIN_POINTS or not xv.size:
            return {}
        o = fin[np.argsort(xr[fin], kind="stable")]
        step = float(np.median(np.abs(np.diff(xr[fin])))) or 1e-300

        def nearest(v):
            a = np.clip(np.searchsorted(xr[o], v), 1, len(o) - 1)
            return np.where(np.abs(xr[o[a - 1]] - v) <= np.abs(xr[o[a]] - v), o[a - 1], o[a])
        if np.mean(np.abs(xr[nearest(xv)] - xv) <= 0.6 * step) < 0.95 or np.ptp(xv) < 0.05 * np.ptp(xr[fin]):
            return {}                                       # 橫軸不是掃描的那個量（例如頻率、量到的電壓）
        if len(x_si) == len(xr) and np.allclose(np.nan_to_num(x_si), np.nan_to_num(xr), atol=1e-3 * step):
            hit = {int(i) for i in idx}
        elif len(sweep_legs(xr)) > 1:
            return {}
        else:
            hit = {int(i) for i in nearest(x_si[[i for i in idx if np.isfinite(x_si[i])]])}
        if hit:
            out.setdefault((it.run_id, c.y.name), set()).update(hit)
    return out


# ---------------------------------------------------------------- 色圖
class Ctx:
    """正在畫哪個功能、哪幾筆（analysis2d.add_map 用；背景批次畫圖時是 None）。"""
    now = None

    def __init__(self, name, items):
        self.name, self.items, self.k, self.fixed = name, items, 0, 0

    def __enter__(self):
        Ctx.now = self
        RP.MAP_HOOK = self.on_map
        return self

    def __exit__(self, *a):
        Ctx.now = None
        RP.MAP_HOOK = None

    def on_map(self, Z):
        """畫色圖之前：套用「只有這張圖」的修改。直接改同一個陣列，右邊的切線、滑鼠讀值才會一樣。回傳 (Z, 色圖的鍵)。"""
        key = "map" + str(self.k) + "|r" + ",".join(str(i) for i in sorted(it.run_id for it in self.items))
        self.k += 1
        if (RP.VIEW.get(self.name) or {}).get(key):
            Z2, n = RP.apply_view_map(self.name, key, np.asarray(Z, float))
            self.fixed += n
            if n:
                if isinstance(Z, np.ndarray) and Z.dtype.kind == "f" and Z.flags.writeable:
                    Z[...] = Z2
                else:
                    Z = Z2
        return Z, key


def raw_box(app, mesh, box):
    """圖上色圖的格子 → 原始資料的格子：(run, 通道, [s0, s1, f0, f1], 圖的橫軸是不是慢軸)；對不到 → None。"""
    try:
        items = app.last_items
        k = int(str(getattr(mesh, "_lta_mapkey", "map0")).split("|")[0][3:])
        maps = sum(1 for ax in app.fig.axes for im in list(ax.images) + list(ax.collections) if hasattr(im, "_lta_mapkey"))
        it = items[0] if len(items) == 1 else (items[k] if maps == len(items) and k < len(items) else None)
        if it is None:
            return None
        m = it.ds.map2d(it.measured)
        g = mesh.lta_grid
        shape = np.shape(g[2])
        ns, nf = m.z.values.shape
        i0, i1, j0, j1 = box
        near = lambda a, b: abs(a - b) <= 2                          # noqa: E731  微分會少一兩點
        x = np.asarray(g[0], float)
        x = x[:, 0] if x.ndim == 2 else x

        def like(v):
            v = np.asarray(v, float)
            if len(v) != len(x) or np.nanstd(v) == 0 or np.nanstd(x) == 0:
                return 0.0
            ok = np.isfinite(v) & np.isfinite(x)
            return abs(float(np.corrcoef(v[ok], x[ok])[0, 1])) if ok.sum() > 2 else 0.0
        direct, swap = near(shape[0], ns) and near(shape[1], nf), near(shape[0], nf) and near(shape[1], ns)
        if direct and swap:
            direct = like(np.nanmean(m.slow.values, axis=1)) >= like(np.nanmean(m.fast.values, axis=0))
            swap = not direct
        cv = lambda a, n0, n1: int(round(a * (n1 - 1) / max(n0 - 1, 1)))                # noqa: E731
        if direct:
            return it.run_id, m.z.name, [cv(i0, shape[0], ns), cv(i1, shape[0], ns), cv(j0, shape[1], nf), cv(j1, shape[1], nf)], True
        if swap:
            return it.run_id, m.z.name, [cv(j0, shape[1], ns), cv(j1, shape[1], ns), cv(i0, shape[0], nf), cv(i1, shape[0], nf)], False
    except Exception:
        _swallowed()
    return None


def map_box(ax, x0, y0, x1, y1):
    """像素的框 → 這張座標軸的色圖選到哪些格子：(mesh, [i0, i1, j0, j1])；沒有色圖、沒選到 → None。i = 圖的橫向、j = 直向。"""
    for im in list(getattr(ax, "images", [])) + list(getattr(ax, "collections", [])):
        g = getattr(im, "lta_grid", None)
        if g is None or not hasattr(im, "_lta_mapkey"):
            continue
        inv = ax.transData.inverted()
        (a, b), (c, d) = inv.transform((x0, y0)), inv.transform((x1, y1))
        X, Y = np.asarray(g[0], float), np.asarray(g[1], float)
        if X.ndim == 1:
            def pick(v, lo, hi):
                lo, hi = min(lo, hi), max(lo, hi)
                k = np.flatnonzero((v >= lo) & (v <= hi))
                return (int(k.min()), int(k.max())) if k.size else (int(np.nanargmin(np.abs(v - (lo + hi) / 2))),) * 2
            return im, [*pick(X, a, c), *pick(Y, b, d)]
        m = (X >= min(a, c)) & (X <= max(a, c)) & (Y >= min(b, d)) & (Y <= max(b, d))
        if not m.any():
            m = np.zeros(X.shape, bool)
            m[np.unravel_index(int(np.nanargmin(np.hypot((X - (a + c) / 2) / max(np.nanstd(X), 1e-30),
                                                        (Y - (b + d) / 2) / max(np.nanstd(Y), 1e-30)))), X.shape)] = True
        ii, jj = np.where(m)
        return im, [int(ii.min()), int(ii.max()), int(jj.min()), int(jj.max())]
    return None


# ---------------------------------------------------------------- 套用
def _sel(app):
    return getattr(app, "_noise_sel", None) or {}


def target(app):
    """現在修在哪裡："raw" / "view"。原始點對不到 → 一定是 view。"""
    s = _sel(app)
    if not (s.get("raw") or s.get("rawbox")):
        return "view"
    return "view" if app.gui_settings.get("noise_target") == "view" and (s.get("view") or s.get("viewbox")) else "raw"


def apply(app, op, w=None):
    """把選到的那一段照 op 修（"undo" = 放回原本）。回傳修了幾處；沒選 → 0。可以 Ctrl+Z；同一段再按別的修法 = 換掉上一次的。"""
    from ..core import spikes as SP
    s = _sel(app)
    tool = getattr(app, "_eraser_tool", None)
    if op in ("cut", "undo") and s.get("pick") and getattr(tool, "ppending", None):      # 描線、JDE…：這一頁自己可以刪的點 → 數字跟著重算（v2.204.0）
        return tool.apply_pick(op == "cut")[1]
    if op != "undo" and getattr(app, "raw_mode", False):                                 # 原始資料模式開著：修了也看不出來 → 先關掉
        app.toggle_raw(False)
    w = int(w or RP.STRENGTH.get(app.gui_settings.get("noise_w", "中"), 11))
    tg = target(app)
    old = app._spikes_json()
    n = 0
    name = s.get("name", "")
    if op == "undo":
        n = _restore(app, s, tg)
    elif tg == "raw" and s.get("raw"):
        if op == "cut":
            what, k = app.toggle_spikes({key: sorted(v) for key, v in s["raw"].items()}, on=True)
            app._noise_msg = f"{what} {k} 點"
            return k
        for (rid, ch), idx in s["raw"].items():
            gone = SP.recorded(rid, ch) & set(idx)
            if gone:                                        # 之前拿掉的點又要平滑 / 補：先放回來
                SP.toggle(rid, ch, gone, on=False)
            for a, b in RP.groups_of(idx):
                RP.add_raw(rid, ch, {"op": op, "i": [a, b], "w": w})
                n += 1
    elif tg == "raw" and s.get("rawbox"):
        rid, ch, box, slow_x = s["rawbox"]
        RP.add_raw(rid, ch, {"op": op, "box": box, "w": w, "dir": "slow" if (_dir(app, s) == "x") == slow_x else "fast", "bi": 1})
        n = 1
    elif s.get("viewbox"):
        key, box, shape = s["viewbox"]
        RP.add_view(name, key, {"op": op, "box": box, "shape": list(shape), "w": w, "dir": "slow" if _dir(app, s) == "x" else "fast"})
        n = 1
    else:
        for key, (idx, x_si) in (s.get("view") or {}).items():
            for a, b in RP.groups_of(idx):
                xx = x_si[a:b + 1]
                xx = xx[np.isfinite(xx)]
                if xx.size:
                    RP.add_view(name, key, {"op": op, "i": [a, b], "n": len(x_si), "x": [float(xx.min()), float(xx.max())], "w": w})
                    n += 1
    if n:
        where = "原始資料，所有分析一起變" if tg == "raw" else "只有這張圖，算出來的數字不變"
        t = "放回原本" if op == "undo" else RP.OPS[op] + (f"（{w} 點）" if op == "smooth" else "")
        app._after_spikes(old, True, f"⌫ 修 noise：{t} {n} 處（{where}；Ctrl+Z 復原，不滿意可以直接按別的修法）")
    elif op == "undo":
        app.status("選的這一段沒有修過", "info")
    return n


def _hit(o, a, b, x=None):
    if o.get("i") and (x is None or o.get("n") == len(x)):
        return o["i"][0] <= b and o["i"][1] >= a
    if x is not None and o.get("x"):
        xx = x[a:b + 1]
        return np.isfinite(xx).any() and o["x"][0] <= np.nanmax(xx) and o["x"][1] >= np.nanmin(xx)
    return False


def _cross(p, q):
    return p[0] <= q[1] and p[1] >= q[0] and p[2] <= q[3] and p[3] >= q[2]


def _restore(app, s, tg):
    """放回原本：和選到的範圍有重疊的修改全部拿掉。"""
    from ..core import spikes as SP
    n = 0

    def drop(store, k1, k2, test):
        lst = (store.get(k1) or {}).get(k2) or []
        keep = [o for o in lst if not test(o)]
        if len(keep) != len(lst):
            if keep:
                store[k1][k2] = keep
            else:
                store[k1].pop(k2, None)
                if not store[k1]:
                    store.pop(k1, None)
        return len(lst) - len(keep)
    if tg == "raw":
        for (rid, ch), idx in (s.get("raw") or {}).items():
            gone = SP.recorded(rid, ch) & set(idx)
            if gone:
                SP.toggle(rid, ch, gone, on=False)
                n += 1
            for a, b in RP.groups_of(idx):
                n += drop(RP.RAW, int(rid), ch, lambda o, a=a, b=b: _hit(o, a, b))
        if s.get("rawbox"):
            rid, ch, box, _sx = s["rawbox"]
            n += drop(RP.RAW, int(rid), ch, lambda o: bool(o.get("box")) and _cross(o["box"], box))
        return n
    for key, (idx, x_si) in (s.get("view") or {}).items():
        for a, b in RP.groups_of(idx):
            n += drop(RP.VIEW, s["name"], key, lambda o, a=a, b=b, x=x_si: _hit(o, a, b, x))
    if s.get("viewbox"):
        key, box, _shape = s["viewbox"]
        n += drop(RP.VIEW, s["name"], key, lambda o: bool(o.get("box")) and _cross(o["box"], box))
    return n


def _dir(app, s):
    """色圖要沿哪個方向補："x" = 用左右的鄰居、"y" = 用上下的鄰居。沒選過：很窄的直條（壞掉的一條掃描）用左右，其他用上下。"""
    d = getattr(app, "_noise_dir", None)
    if d in ("x", "y"):
        return d
    b = (s.get("viewbox") or (None, [0, 9, 0, 0]))[1]
    return "x" if (b[1] - b[0]) <= 2 and (b[3] - b[2]) > (b[1] - b[0]) else "y"


# ---------------------------------------------------------------- 圖上方那一列（工具開著時一直在；放在提示、結果卡的位置，不蓋住圖）
TIPS = {"smooth": "這一段的雜訊抹掉，往上跳的那一步照樣一格寬；強度在右邊選", "line": "這一段丟掉，用兩端連一條直線補起來：短的尖刺、壞掉的一小段",
        "level": "這一段整個往上或往下平移，和旁邊接起來：量到一半突然跳一階時用",
        "cut": "這幾點不要了（圖上斷開，擬合也不會用到）；選好按 Enter 也一樣，不留記號，Ctrl+Z 復原。描線、JDE 這些頁：Ic、ΔI、η 跟著重算。"
               "要拿去擬合的資料建議用這個：補上去、抹平的點不是量到的"}
EMPTY = "在圖上點一下、或拖曳框一段（曲線、色圖都可以）"


def close(app):
    """工具關掉：那一列收起來，提示、結果卡回來。"""
    fr, app._noise_bar = getattr(app, "_noise_bar", None), None
    if fr is not None:
        try:
            fr.destroy()
        except tk.TclError:
            _swallowed()
        app._relayout_head()


def _build(app):
    from .widgets import Flow
    from . import style as ST
    acc = T.ACCENTS[app.category]
    fr = tk.Frame(app._head_extra, bg=acc["soft"], padx=T.px(8), pady=T.px(4))
    flow = Flow(fr, bg=acc["soft"], gap=T.px(5), pady=T.px(2))       # 放不下時自己換行（窄螢幕不會被切掉）
    flow.pack(fill="x")

    def cell():
        g = flow.group()
        g.configure(bg=acc["soft"])
        return g
    first = cell()                                          # 寬度固定：「已選 N 點」變長變短時，後面的按鈕不會跟著移位（連按才不會按錯）
    fr._what = tk.Label(first, text=EMPTY, bg=acc["soft"], fg=acc["text"], font=T.font(10, "bold"), anchor="w")
    fr._what.pack(side="left", padx=(0, T.px(6)))
    fr._alt = tk.Label(fr._what.master, text="", bg=acc["soft"], fg=acc["text"], font=T.font(9, "underline"), cursor="hand2")
    fr._alt.bind("<Button-1>", lambda e: swap(app))
    Tooltip(fr._alt, "框裡不只一種東西：按一下換選（色圖 ↔ 上面的點；好幾筆 → 輪流只選其中一筆，再輪回全部）")
    first.configure(width=text_width(T.font(10, "bold"), EMPTY) + T.px(12), height=fr._what.winfo_reqheight())
    first.pack_propagate(False)
    fr._ops = {}
    g = cell()
    for op in ("cut", "smooth", "line", "level"):
        b = fr._ops[op] = ttk.Button(g, text=RP.OPS[op], style="SmallAccent.TButton" if op == "cut" else "Small.TButton",
                                    command=lambda o=op: apply(app, o))
        b.pack(side="left", padx=(0, T.px(3)))
        Tooltip(b, TIPS[op])
    b = fr._ops["undo"] = ttk.Button(g, text="放回原本", style="Small.TButton", command=lambda: apply(app, "undo"))
    b.pack(side="left")
    Tooltip(b, "選的這一段修過的全部放回來（全部放回：在「⌫ 修 noise」按右鍵）")
    g = cell()
    tk.Label(g, text="強度", bg=acc["soft"], fg=T.MUTED, font=T.font(9)).pack(side="left")
    sv = fr._sv = tk.StringVar(master=fr, value=app.gui_settings.get("noise_w", "中"))
    cb = ttk.Combobox(g, textvariable=sv, values=list(RP.STRENGTH), state="readonly", width=5)
    cb.pack(side="left", padx=(T.px(3), 0))
    Tooltip(cb, "平滑用附近幾個點：弱 5、中 11、強 25、很強 51；選好一段之後改強度會馬上重做")

    def strength(e=None):
        app.gui_settings["noise_w"] = sv.get()
        ST.save_settings(app.gui_settings)
        if _sel(app).get("n"):
            apply(app, "smooth")
    cb.bind("<<ComboboxSelected>>", strength)
    fr._dv = tk.StringVar(master=fr, value="用上下補")
    fr._dc = ttk.Combobox(g, textvariable=fr._dv, values=["用左右補", "用上下補"], state="readonly", width=8)
    Tooltip(fr._dc, "色圖的直線補、平滑沿哪個方向：整條掃描壞掉（直的一條）→ 用左右；一條掃描裡的幾點 → 用上下")
    fr._dc.bind("<<ComboboxSelected>>", lambda e: setattr(app, "_noise_dir", "x" if fr._dv.get() == "用左右補" else "y"))
    g = cell()
    tk.Label(g, text="修在", bg=acc["soft"], fg=T.MUTED, font=T.font(9)).pack(side="left", padx=(0, T.px(3)))
    var = fr._var = tk.StringVar(master=fr, value="raw")
    fr._radio = {}

    def pick():
        app.gui_settings["noise_target"] = var.get()
        ST.save_settings(app.gui_settings)
    for k, t in TARGETS:
        r = fr._radio[k] = tk.Radiobutton(g, text=t, value=k, variable=var, command=pick, bg=acc["soft"], fg=T.TEXT, selectcolor=T.CARD,
                                          activebackground=acc["soft"], disabledforeground=T.FAINT, font=T.font(9), bd=0, highlightthickness=0)
        r.pack(side="left", padx=(0, T.px(6)))
        Tooltip(r, "修那一筆量測的點：曲線、微分、Ic、擬合…全部跟著變。原始的 .db 檔不會動。灰色 = 這張圖的點對不到原始的點" if k == "raw" else
                "只改這個功能畫出來的線（色圖），別的功能、算出來的數字都不變。任何分析都可以用")
    fv = fr._fit = tk.BooleanVar(master=fr, value=RP.FIT_USES_FIXED[0])

    def fit_too():
        RP.FIT_USES_FIXED[0] = app.gui_settings["fit_uses_fixed"] = bool(fv.get())
        ST.save_settings(app.gui_settings)
        app.plot()
    ck = tk.Checkbutton(cell(), text="擬合也用", variable=fv, command=fit_too, bg=acc["soft"], fg=T.TEXT, selectcolor=T.CARD,
                        activebackground=acc["soft"], font=T.font(9), bd=0, highlightthickness=0)
    ck.pack(side="left")
    Tooltip(ck, "平滑過、直線補的點要不要拿去擬合（電阻、T_c、FET、TLM、霍爾、過剩電流）。平常不勾：那些點不是獨立的量測，用了 ± 誤差會偏小。"
                "整條都平滑過時一律照用（拿掉就沒有點了）")
    x = tk.Label(cell(), text="✕ 關掉", bg=acc["soft"], fg=T.MUTED, font=T.font(9), cursor="hand2")
    x.pack(side="left")
    x.bind("<Button-1>", lambda e: leave(app))
    Tooltip(x, "關掉「⌫ 修 noise」；已經修的留著。只想取消選取：按 Esc")
    fr._cat = app.category
    return fr


def show(app):
    """工具開著：那一列出現（沒選東西時按鈕是灰的，寫怎麼選）；選到之後按鈕可以按。"""
    if not getattr(app, "_eraser_on", False):
        close(app)
        return None
    fr = getattr(app, "_noise_bar", None)
    if fr is not None and fr._cat != app.category:                       # 1D / 2D 顏色不同 → 重建
        close(app)
        fr = None
    if fr is None:
        fr = app._noise_bar = _build(app)
        app._relayout_head()
    s = _sel(app)
    n = s.get("n", 0)
    try:
        fr._what.configure(text=(s.get("what", EMPTY) + ("" if getattr(getattr(app, "_eraser_tool", None), "done", False) else "　Enter = 拿掉")) if n else EMPTY)
        alt = getattr(getattr(app, "_eraser_tool", None), "alt", None)
        if n and alt:
            fr._alt.configure(text=alt[0])
            fr._alt.pack(side="right", padx=(0, T.px(6)))          # 靠右：右邊的 ▸ 位置固定，可以在同一個地方連按
        else:
            fr._alt.pack_forget()
        for op, b in fr._ops.items():
            b.state(["!disabled"] if n else ["disabled"])
        fr._radio["raw"].configure(state="normal" if not n or s.get("raw") or s.get("rawbox") else "disabled")
        fr._var.set(target(app) if n else app.gui_settings.get("noise_target", "raw"))
        if s.get("viewbox"):
            fr._dv.set({"x": "用左右補", "y": "用上下補"}[_dir(app, s)])
            fr._dc.pack(side="left", padx=(T.px(4), 0))
        else:
            fr._dc.pack_forget()
    except tk.TclError:
        _swallowed()
    return fr


def swap(app):
    """框裡不只一種東西：換選另一種（色圖 ↔ 上面的點、只選其中一筆）。"""
    tool = getattr(app, "_eraser_tool", None)
    alt = getattr(tool, "alt", None)
    return getattr(tool, alt[1])(*alt[2]) if alt else None


def leave(app):
    """✕：取消選取、關掉工具（不套用還沒按的）。"""
    cancel(app)
    app.toggle_eraser(False)


def cancel(app):
    tool = getattr(app, "_eraser_tool", None)
    if tool is not None:
        tool.cancel()
    else:
        app._noise_sel = None
        show(app)
