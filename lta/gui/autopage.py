"""選到只有某一頁看得懂的資料，自己換到那一頁（v2.224.0，使用者 2027-01-01「目前我使用的版本還無法分析這類數據」：方波停在「正負對折比較」，只有一句「要有正、負電流兩半」）。

方波（±I 輪流切換）、每個磁場正負輪流量的 Ic(B)：一般的 IV 功能畫出來是空白，或把正、負磁場當成正、負電流對折。
只在換選取的時候看；現在的頁面什麼曲線都能畫的（曲線、FFT、直方圖）不動。再選回一般的 IV → 回到原本那一頁；中間自己換過頁就不換回去。
"""
from __future__ import annotations

from ..analysis1d import scan_b, switch_pm

OPEN = ("曲線（", "FFT", "直方圖")                          # 什麼曲線都能畫的
PAGES = ((switch_pm.NAME, "方波（±I 輪流切換）"), (scan_b.NAME, "每個磁場正、負輪流量的 I_c"))


def home(app, infos):
    """這幾筆要在哪一頁看 → (頁名, 是什麼)；一般的資料 → None。"""
    by = {a.name: a for a in app.analyses["1D"]}
    return next(((n, what) for n, what in PAGES if n in by and all(by[n].accepts(i) for i in infos)), None)


def follow(app):
    """換了選取：要不要換頁。→ 換到哪一頁；沒有換 → None。"""
    a = app.current.get(app.category) if app.category == "1D" else None
    infos = app._selected_infos() if a is not None and app.db is not None else []
    if not infos:
        return None
    got, was = home(app, infos), app.__dict__.get("_auto_page")
    if was is not None and a.name != was[1]:                     # 自己換過頁了：不再管
        was = app._auto_page = None
    if got is not None and a.name != got[0] and not a.name.startswith(OPEN):
        app._auto_page = (was[0] if was else a.name, got[0])
        app.features.select(got[0])
        app.status(f"這是{got[1]}：換到看得懂它的「{got[0].split('（')[0]}」；選回一般的 IV 會回到原本那一頁", "info")
        return got[0]
    if got is None and was is not None:
        app._auto_page = None
        app.features.select(was[0])
        return was[0]
    return None
