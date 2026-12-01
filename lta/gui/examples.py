"""說明卡的示意圖：用內建的合成範例資料，實際跑一次該功能畫出來（看得出「正確的結果長什麼樣子」）。

第一次打開某個功能的說明卡時在背景畫，存成 PNG 放在 %LOCALAPPDATA%\\LowTempAnalysis\\help_imgs\\v版本\\，
之後直接讀檔。只用 Figure + Agg（不碰 Tk、不改 rcParams），可以在背景執行緒呼叫。
"""
from __future__ import annotations

import os
import re
import threading

_lock = threading.Lock()
SMALL_DPI, LARGE_DPI = 52, 100
FIGSIZE = (8.0, 4.4)


def cache_dir():
    from .. import __version__
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "LowTempAnalysis", "help_imgs", f"v{__version__}")


def paths(name):
    safe = re.sub(r"[^\w一-鿿]+", "_", name).strip("_")[:60] or "feature"
    d = cache_dir()
    return os.path.join(d, safe + "_s.png"), os.path.join(d, safe + "_l.png")


def cached(name):
    small, large = paths(name)
    return (small, large) if os.path.exists(small) and os.path.exists(large) else None


def demo_path():
    """範例資料庫放的位置（第一次用時建立）。"""
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    # 範例資料有新增種類時換檔名（舊的範例資料庫沒有新資料，例如 v2.26 的 FET、TLM）
    return os.path.join(base, "LowTempAnalysis", "demo", "示範資料_2026-12-01_01.db")


def _demo_db():
    from .. import selftest
    path = demo_path()
    with _lock:
        if not os.path.exists(path):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            selftest.make_db(path)
    return path


def _runs(db):
    """範例資料庫裡各種資料的 run：IV（多溫度）、VI（含 TLM）、轉移曲線、磁場色圖、閘極色圖。"""
    iv, vi, fet, fmap, gate = [], [], [], [], []
    for r in db.runs():
        if r.is_2d:
            (gate if r.condition == "gate" else fmap).append(r.run_id)
        elif r.mode == "voltage_bias":
            vi.append(r.run_id)
        elif r.mode == "transfer":
            fet.append(r.run_id)
        else:
            iv.append(r.run_id)
    return {"1D": [iv, vi, fet], "2D": [fmap, gate]}


def render(name):
    """畫 name 這個功能的示意圖；回傳 (小圖路徑, 大圖路徑)，畫不出來回傳 None。"""
    hit = cached(name)
    if hit:
        return hit
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib import colormaps
    from ..core.db import QDB
    from ..core.registry import load_analyses, defaults_for, Item
    from .. import selftest
    a = next((x for lst in load_analyses().values() for x in lst if x.name == name), None)
    if a is None:
        return None
    db = QDB(_demo_db())
    cm = colormaps["viridis"]
    for ids in _runs(db)[a.category]:
        if not ids:
            continue
        items = [Item(db.load(r), f"run {r}", cm(k / max(len(ids) - 1, 1))) for k, r in enumerate(ids)]
        items = [it for it in items if a.accepts(it.info)]     # 同一類裡混了不同量測方式時只用適用的
        if not items:
            continue
        if not a.multi:
            items = items[:1]
        p = defaults_for(a, items)
        p.update({k: v for k, v in selftest.overrides(a).items() if k in p})
        try:
            if a.compute is not None:
                p["_data"] = a.compute(items, dict(p), lambda *x: None)
            fig = Figure(figsize=FIGSIZE, layout="constrained", facecolor="white")
            FigureCanvasAgg(fig)
            res = a.func(fig, items, p)
            if res.title:
                fig.suptitle(res.title, fontsize=10)
            small, large = paths(name)
            os.makedirs(os.path.dirname(small), exist_ok=True)
            fig.savefig(large + ".tmp", dpi=LARGE_DPI, format="png")
            fig.savefig(small + ".tmp", dpi=SMALL_DPI, format="png")
            os.replace(large + ".tmp", large)
            os.replace(small + ".tmp", small)
            return small, large
        except Exception:
            continue
    return None
