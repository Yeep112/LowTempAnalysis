"""每一張 2D 磁場圖偏移多少，標在清單的「偏移」欄和圖上方的說明列（v2.185.0，使用者 2026-12-28）。怎麼算的在 analysis2d/field_shift.py（手動平移磁場軸是另一個：shift_ui.py）。

不能讓畫面變慢：在原本的背景執行緒裡算（範圍、體檢都讀完才輪到它，使用者正在操作、正在畫圖就先讓路），一次一張；
算好的數字記在這台電腦（core/rangecache，和掃描範圍同一個檔），下次開不用再讀資料。舊電腦模式只算選的和最近的 LITE_MOST 張。"""
from __future__ import annotations

from collections import deque

from ..analysis2d import field_shift as FS
from ..core import rangecache as RC

LITE_MOST = 12


def _state(app):
    st = app.__dict__.get("_preload_st")
    return st if st is not None and app.db is not None and st["db"] is app.db else None


def of(app, rid):
    """這一筆的結果（field_shift.find 的 dict）；還沒算 → None。"""
    st = _state(app)
    return (st.get("shifts") or {}).get(int(rid)) if st else None


def shown(app):
    """這一類的清單要不要有「偏移」欄：有 2D 磁場圖，而且不是全部算過都沒有（不是超導的樣品）。"""
    if app.category != "2D" or not app.db:
        return False
    runs = [r for r in app._bucket_runs() if FS.wanted(r)]
    got = [of(app, r.run_id) for r in runs]
    return any(g is None or g["kind"] != "none" for g in got)


def cell(app, r):
    if not r.is_2d or not FS.wanted(r):
        return ""
    s = of(app, r.run_id)
    return FS.cell(s) if s else "…" if r.run_id in (_state(app) or {}).get("shift", ()) else ""


def key(app, r):
    s = of(app, r.run_id) or {}
    return "B0" not in s, s.get("B0", 0.0), r.run_id


def _epoch(app):
    """有沒有新的圖可以拿來比：多了幾張、正在量的那一張量完了 → 全部再看一次（只看清單、不重算沒變的）。"""
    return len(app.all_runs), app.live_run_id()


def queue(app):
    """主執行緒：還沒算過的排進背景（選的先，再來清單上看得到的、新的在前）。範圍還沒讀完的下次再排。"""
    st = _state(app)
    if st is None or app.category != "2D" or app._dead:
        return 0
    seen, now, live = st.setdefault("shift_seen", {}), _epoch(app), app.live_run_id()
    st["shift_runs"] = list(app.all_runs)

    def due(r):
        if not FS.wanted(r):
            return False
        was = seen.get(r.run_id)
        if r.run_id == live:                                    # 正在量的：多了一成的點才再算一次，不要每 10 秒重算
            return was is None or r.n_points > 1.1 * was[1]
        return was is None or was[0] != now or was[1] != r.n_points
    picked = [r for r in app._selected_infos() if due(r)][:4]
    near = [r for r in sorted(app._visible_runs(), key=lambda r: -r.run_id) if FS.wanted(r)]
    rest = [r for r in (near[:LITE_MOST] if app.lite else near) if r not in picked and due(r)]
    ids = [r.run_id for r in picked + rest]
    with st["lock"]:
        st["shift"] = deque(ids)
        st["shift_epoch"] = now
    if ids:
        app._bg_start(st)
    return len(ids)


def work(app, st, rid):
    """背景執行緒：算一張。用到的幾張和上次一樣就用記得的數字，不讀資料。"""
    db = st["db"]
    info, runs = db.info(rid), st.get("shift_runs") or []
    by = {r.run_id: r for r in runs}
    deps = [RC._key(by[i]) for i in FS.needs(info, runs) if i in by]
    got = RC.get_shift(st["disk"], info)
    if got is None or got.pop("deps") != deps:
        got = FS.find(info, runs, lambda run: _lines(app, st, run))
        if info.duration_s == info.duration_s:                   # 量完的才記在電腦上
            RC.put_shift(st["disk"], info, got, deps)
            st["dirty"] += 1
    st.setdefault("shift_seen", {})[rid] = (st.get("shift_epoch"), info.n_points)
    was = st.setdefault("shifts", {}).get(rid)
    st["shifts"][rid] = got
    if was != got:
        with st["lock"]:
            st["changed"].add(rid)
            st["shift_new"] = True
        app._bg_tell(st)


def _lines(app, st, run):
    """那一張描出來的線（很小，留著）；資料讀完就放掉，不佔記憶體。"""
    from ..core.registry import Item
    info = st["db"].info(run)
    k, memo = (run, info.n_points), st.setdefault("shift_lines", {})
    if k not in memo:
        ds = app.cache.get(run)
        ds = st["db"].load(run) if ds is None else ds
        memo[k] = FS.lines_of(Item(ds, "", "C0", info.T_K, []))
        for old in [q for q in memo if q[0] == run and q != k]:
            memo.pop(old, None)
    return memo[k]


def sub(app, ids):
    """圖上方說明列的字：只選一張 2D 磁場圖時。"""
    s = of(app, ids[0]) if len(ids) == 1 else None
    return FS.short(s)


def show(app, st):
    """主執行緒：算好了 → 補清單的欄位、圖上方那一行。"""
    if not st.pop("shift_new", False):
        return
    have = "sh" in (getattr(app, "_tree_base_cols", None) or ())
    if shown(app) != have:
        app._apply_range_columns()
    app._put_sub()
