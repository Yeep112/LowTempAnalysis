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
    from ..core import paths as P
    return os.path.join(P.user_dir(), "help_imgs", f"v{__version__}")


def paths(name):
    safe = re.sub(r"[^\w一-鿿]+", "_", name).strip("_")[:60] or "feature"
    d = cache_dir()
    return os.path.join(d, safe + "_s.png"), os.path.join(d, safe + "_l.png")


def cached(name):
    small, large = paths(name)
    return (small, large) if os.path.exists(small) and os.path.exists(large) else None


def demo_path():
    """範例資料庫放的位置（第一次用時建立）。"""
    from ..core import paths as P
    # 範例資料有新增種類時換檔名（舊的範例資料庫沒有新資料，例如 v2.26 的 FET、TLM）
    return os.path.join(P.user_dir(), "demo", "示範資料_2026-12-29_01.db")


def _demo_db():
    from .. import selftest
    path = demo_path()
    with _lock:
        if not os.path.exists(path):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            from . import demo_extra
            tmp = path + ".making"                      # 做到一半關掉軟體：下次重做，不會留下缺資料的
            if os.path.exists(tmp):
                os.remove(tmp)
            selftest.make_db(tmp, extra=demo_extra.add_all)
            os.replace(tmp, path)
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


# 有些功能要特定的資料：名稱開頭是這個的那幾筆先試（v2.129.0；以前 TLM 的示意圖拿到一般 IV，畫出「至少要 2 個不同間距」）
WANT = {"TLM": "VI_I_(37|38|13|11),", "霍爾": "Rxy_", "降溫曲線": "R_vs_T", "Landau": "Rxx_BG", "lock-in": r"IV_.*lockin_",
        "跨 run": "IV_vs_By", "上下掃": "Transfer", "輪流切換": "IV_switch_"}


def _groups(db, a):
    """這個功能要試哪幾組資料（照順序）：指定的 → 一般的（不含霍爾、降溫、lock-in 那些特別的）。"""
    names = {r.run_id: str(r.exp_name or "") for r in db.runs()}
    first = [[rid for rid, nm in names.items() if re.match(pat, nm)] for key, pat in WANT.items() if key in a.name]
    special = [pat for key, pat in WANT.items() if key not in ("TLM", "跨 run", "上下掃")] + [r".*, demo, "]      # 起始頁用的（μA 等級），不和 mA 的混在一起
    rest = [[rid for rid in ids if not any(re.match(pat, names.get(rid, "")) for pat in special) and not names.get(rid, "").startswith("Rxx_")]
            for ids in _runs(db)[a.category]]
    return first + rest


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
    from ..core.runfilter import labels
    from .. import selftest
    a = next((x for lst in load_analyses().values() for x in lst if x.name == name), None)
    if a is None:
        return None
    db = QDB(_demo_db())
    cm = colormaps["viridis"]
    for ids in _groups(db, a):
        if not ids:
            continue
        named = labels([db.info(r) for r in ids])
        items = [Item(db.load(r), named[r], cm(k / max(len(ids) - 1, 1))) for k, r in enumerate(ids)]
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
            from .darkfig import light_export
            with light_export(fig):
                fig.savefig(large + ".tmp", dpi=LARGE_DPI, format="png")
                fig.savefig(small + ".tmp", dpi=SMALL_DPI, format="png")
            os.replace(large + ".tmp", large)
            os.replace(small + ".tmp", small)
            return small, large
        except Exception:
            continue
    return None
