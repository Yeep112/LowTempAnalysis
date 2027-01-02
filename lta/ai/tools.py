"""AI 可以用的工具。每個工具：說明、權限（read / write）、輸入格式（JSON Schema）、run(ctx, args)。

run 在連線的執行緒裡跑；動到畫面（Tk）的部分一律用 ctx.main(lambda: ...) 交給主執行緒。
回傳 MCP 的 content：[{"type": "text", "text": ...}, {"type": "image", "data": base64, "mimeType": "image/png"}]
這個檔案不在最上面 import tkinter / numpy，MCP 伺服器（另一個程式）只用到 specs()。
"""
import base64
import json
import os
import time


class ToolError(Exception):
    pass


def _jsonable(o):
    try:
        f = float(o)
        return f if f == f else None
    except (TypeError, ValueError):
        return str(o)


def text(s):
    return {"type": "text", "text": s if isinstance(s, str) else
            json.dumps(s, ensure_ascii=False, indent=1, default=_jsonable)}


def image(png_bytes):
    return {"type": "image", "data": base64.b64encode(png_bytes).decode("ascii"), "mimeType": "image/png"}


# ---------------------------------------------------------------------------- 讀取
def _param_rows(app, a):
    from ..core.registry import group_params, is_hidden
    from .. import helptext as H
    glob, per = group_params(a)
    vars_ = app.param_vars.get(a.store_key, {})
    p = app._params(per_item=False)
    rows = []
    for prm in glob:
        rows.append({"key": prm.key, "label": prm.label, "value": p.get(prm.key),
                     "choices": list(prm.choices) if prm.choices else None,
                     "type": prm.kind, "shown": prm.key in vars_, "active": prm.is_active(p),
                     **({"hidden_by_user": True} if is_hidden(prm) else {}),
                     "tip": (prm.tip or H.tip(a.name, prm.key) or "")[:200]})
    for prm in per:
        rows.append({"key": prm.key, "label": prm.label, "per_run": True,
                     "values": {str(k): v for k, v in app.per_run.get(a.store_key, {}).get(prm.key, {}).items()}})
    return rows


def _state(app):
    from ..core import pipeline as PL
    from .. import __version__
    a = app.current[app.category]
    try:
        body = app.text.get("1.0", "end").strip()
    except Exception:
        body = ""
    sel = [i.run_id for i in app._selected_infos()]
    try:
        from ..gui import panels as PN
        panels = [dict(n=k + 1, label=g["label"], visible=bool(g["main"].get_visible()))
                  for k, g in enumerate(PN.groups(app.fig))]
    except Exception:
        panels = []
    return {
        "software": f"低溫量測分析 LowTempAnalysis v{__version__}",
        "database": {"name": app.db.name, "path": app.db.path} if app.db else None,
        "category": app.category, "probe": {"4": "4 點（給 I 量 V）", "2": "2 點（給 V 量 I）"}.get(app.probe, app.probe),
        "kind": app._current_kind(),
        "analysis": {"name": a.name, "title": a.title(app.probe), "help": a.help, "multi": a.multi},
        "params": _param_rows(app, a),
        "selected_runs": sel,
        "runs_in_list": len(app.tree.get_children()),
        "pipeline": app._pipeline, "pipeline_active": PL.describe(PL.active_steps(app._pipeline, app.category)),
        "plot_title": app.title_text(), "plot_sub": getattr(app.plot_sub, "_lta_full", "") or app.plot_sub.cget("text"),
        "axis_ranges": {"fixed": app.range_fixed(a) if hasattr(app, "range_fixed") else {},
                        "panels": [n for _k, n in getattr(app, "_range_ax_map", [])]},
        "status": app.status_var.get(),
        "result_text": body[:4000],
        "panels": panels,
        "ai_permission": app._ai_perm,
    }


def t_get_state(ctx, args):
    return [text(ctx.main(lambda: _state(ctx.app)))]


def t_list_runs(ctx, args):
    flt = str(args.get("filter") or "").lower()
    limit = int(args.get("limit") or 300)

    def go():
        app = ctx.app
        if not app.db:
            raise ToolError("還沒有開啟資料庫")
        sel = {i.run_id for i in app._selected_infos()}
        out = []
        for r in app.all_runs:
            row = {"run_id": r.run_id, "name": r.exp_name, "kind": r.kind, "T_K": r.T_K, "mode": r.mode,
                   "axes": r.mode_short, "is_2d": bool(r.is_2d), "condition": r.condition, "probe": r.probe,
                   "points": r.n_points, "start": r.start, "ranges": r.ranges, "selected": r.run_id in sel,
                   "mark": getattr(app, "run_marks", {}).get(r.run_id)}       # "star" ⭐ / "x" ✗ / None
            if flt and flt not in json.dumps(row, ensure_ascii=False).lower():
                continue
            out.append(row)
        return out
    rows = ctx.main(go)
    more = f"（只列前 {limit} 筆，共 {len(rows)} 筆）" if len(rows) > limit else f"（共 {len(rows)} 筆）"
    return [text(more), text(rows[:limit])]


def t_list_analyses(ctx, args):
    def go():
        app = ctx.app
        out = {}
        for cat, lst in app.analyses.items():
            out[cat] = [{"name": a.name, "title": a.title(app.probe), "group": a.group, "help": a.help,
                         "multi": a.multi, "modes": list(a.modes) if a.modes else None,
                         "conditions": list(a.conditions) if a.conditions else None} for a in lst]
        return out
    return [text(ctx.main(go))]


def _png_figure(app, dpi=90):
    import io
    buf = io.BytesIO()
    app.hover._hide_all()
    app.fig.savefig(buf, format="png", dpi=dpi)
    app.canvas.draw_idle()
    return buf.getvalue()


def _printwindow(root):
    """Windows：用 PrintWindow 直接請視窗把自己畫出來 → 被別的視窗蓋住也拍得到軟體本身。"""
    import ctypes
    from ctypes import wintypes
    from PIL import Image
    user32, gdi32 = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
    user32.GetDC.restype = wintypes.HDC
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                                ctypes.c_void_p, wintypes.UINT]
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    hwnd = int(root.wm_frame(), 16)
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    w, h = r.right - r.left, r.bottom - r.top
    if w <= 0 or h <= 0:
        raise OSError("視窗大小是 0")

    class BMI(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", ctypes.c_long),
                    ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wintypes.DWORD),
                    ("biClrImportant", wintypes.DWORD)]
    wdc = user32.GetDC(hwnd)
    mdc = gdi32.CreateCompatibleDC(wdc)
    bmp = gdi32.CreateCompatibleBitmap(wdc, w, h)
    old = gdi32.SelectObject(mdc, bmp)
    try:
        if not user32.PrintWindow(hwnd, mdc, 2):          # 2 = PW_RENDERFULLCONTENT
            raise OSError("PrintWindow 失敗")
        bmi = BMI(ctypes.sizeof(BMI), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(w * h * 4)
        if not gdi32.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bmi), 0):
            raise OSError("GetDIBits 失敗")
    finally:
        gdi32.SelectObject(mdc, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mdc)
        user32.ReleaseDC(hwnd, wdc)
    im = Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1)
    if im.getextrema() in (((0, 0), (0, 0), (0, 0)),):
        raise OSError("拍到全黑的畫面")
    return im


def _shoot(root, platform):
    im = None
    if platform.startswith("win"):
        try:
            im = _printwindow(root)
        except Exception:
            im = None
    if im is None:                                       # 其他系統：拍螢幕上那一塊（被蓋住時會拍到上面的視窗）
        from PIL import ImageGrab
        x, y, w, h = root.winfo_rootx(), root.winfo_rooty(), root.winfo_width(), root.winfo_height()
        im = ImageGrab.grab(bbox=(x, y, x + w, y + h), all_screens=True)
    return im


def _png_window(app, max_w):
    import io
    import sys
    root = app.root
    root.update_idletasks()
    if str(root.state()) == "iconic":
        raise OSError("軟體視窗縮到最小了（請使用者把它打開，不用放在最上面）")
    from ..gui import heatstrip
    with heatstrip.hidden(app):                          # 量的時候的溫度（冷凍機 log）不給 AI（v2.230.0）
        im = _shoot(root, sys.platform)
    if im.width > max_w:
        im = im.resize((max_w, int(im.height * max_w / im.width)))
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def t_screenshot(ctx, args):
    target = args.get("target") or "window"
    max_w = int(args.get("max_width") or 1600)

    def go():
        app = ctx.app
        if target == "figure":
            return _png_figure(app), "目前的圖（只有圖，沒有介面）"
        try:
            return _png_window(app, max_w), "整個軟體視窗的截圖"
        except Exception as e:                     # 沒辦法截螢幕（例如視窗被縮小）→ 至少給圖
            return _png_figure(app), f"沒辦法截整個視窗（{e}），改給目前的圖"
    png, what = ctx.main(go)
    return [text(what), image(png)]


def t_get_result(ctx, args):
    max_rows = int(args.get("max_rows") or 100)

    def go():
        app = ctx.app
        try:
            body = app.text.get("1.0", "end").strip()
        except Exception:
            body = ""
        tables = {}
        res = app.result
        for name, tab in ((getattr(res, "export", None) or {}).items() if res is not None else []):
            try:
                head, rows = tab
                tables[name] = {"columns": list(head), "rows": [list(map(_num, r)) for r in rows[:max_rows]],
                                "total_rows": len(rows)}
            except (TypeError, ValueError):
                continue
        return {"title": app.title_text(), "status": app.status_var.get(), "text": body,
                "tables": tables}
    return [text(ctx.main(go))]


def _num(v):
    try:
        f = float(v)
        return round(f, 8) if f == f else None
    except (TypeError, ValueError):
        return str(v)


def t_get_help(ctx, args):
    from .. import helptext as H
    name = str(args.get("feature") or "").strip()
    if not name:
        return [text({"features": list(H.FEATURES), "flows": list(H.FLOWS)})]
    f = H.FEATURES.get(name) or next((v for k, v in H.FEATURES.items() if name in k), None)
    if not f:
        raise ToolError(f"找不到功能「{name}」；可以先不給 feature 列出全部")
    return [text(f)]


def t_list_databases(ctx, args):
    def go():
        app = ctx.app
        return {"current": app.db.name if app.db else None,
                "databases": [{"name": k, "path": v} for k, v in app._db_paths.items()]}
    return [text(ctx.main(go))]


def t_get_notes(ctx, args):
    limit = int(args.get("limit") or 30)

    def go():
        notes = list(ctx.app._notes)[-limit:]
        return {"database": ctx.app.db.name if ctx.app.db else None, "count": len(ctx.app._notes),
                "notes": [{k: v for k, v in n.items() if k != "id"} | {"id": n.get("id")} for n in notes]}
    return [text(ctx.main(go))]


def t_add_note(ctx, args):
    body = str(args.get("text") or "").strip()
    if not body:
        raise ToolError("text 不能是空的")
    if len(body) > 20000:
        raise ToolError("筆記太長（最多 20000 字），請精簡")

    def go():
        n = ctx.app.add_note(body, author="AI", title=str(args.get("title") or ""),
                             attach_figure=bool(args.get("attach_figure")), source=str(args.get("source") or "")[:40])
        return n, ctx.app._notes_md_path()
    n, md = ctx.main(go)
    return [text(f"已寫進「📝 分析筆記」（資料庫 {ctx.app.db.name if ctx.app.db else ''}）"
                 + (f"，附圖 {n['image']}" if n.get("image") else "") + f"；也存在 {md}；使用者可以 Ctrl+Z 復原")]


def t_perf_log(ctx, args):
    """效能紀錄：平常操作哪一步最慢、畫面卡住的時候在做什麼（只存在使用者電腦上）。"""
    from ..gui.perflog import summarize, startup_breakdown, week_top
    limit = max(50, min(int(args.get("limit") or 2000), 2000))

    def go():
        entries = ctx.app.perf.load(limit)
        out = summarize(entries)
        out["recent"] = entries[-int(args.get("recent") or 25):]
        out["startup_steps_median_s"] = startup_breakdown(entries)         # v2.104.0：開軟體每一步花的時間（最近 5 次的中位數）
        wk, wk_stalls = week_top(entries)
        out["week_top5"] = {"slowest": wk, "stalls": wk_stalls}              # 最近 7 天使用者真的會等的動作
        out["note"] = ("kind：plot = 畫圖（s = 從開始畫到完成，含讀檔與計算；draw_s = 畫到畫面上；preview = 用了快速預覽）、"
                       "panel = 換功能時的參數區（cached = 用了建好的）、open_db、startup、stall = 畫面卡住（during = 當時在做什麼）。"
                       "startup「第一次開好資料庫」含使用者自己選檔的時間，不算慢；startup_steps = 開軟體各步驟（秒）")
        return out
    return [text(ctx.main(go))]


# ---------------------------------------------------------------------------- 只有擁有者的電腦
def t_ci_status(ctx, args):
    """pending 分支（還沒發佈的更新）和 GitHub 上 Windows / Mac 測試的結果。只讀，不會發佈。"""
    from .. import updater as U
    from .. import __version__
    info = U.pending_info(timeout=10)
    out = {"installed_version": __version__}
    if info is None:
        from ..core import netstate as NS
        out["pending"] = (f"讀不到 GitHub：{NS.OFFLINE_MSG}" if not NS.probe(timeout=4) else
                          "讀不到 GitHub（網路是通的：可能是 GitHub 額度用完或暫時有問題，等一下再試）")
    elif not info.get("ahead"):
        out["pending"] = "沒有待發佈的更新（pending 和 main 一樣）"
    else:
        state, jobs = U.ci_report(U.read_release().get("repo", ""), info.get("sha"))
        out.update(pending_version=info.get("version"), commits=info.get("messages"), notes=info.get("notes"),
                   ci=state, jobs=[{"name": n, "status": st, "conclusion": c} for n, st, c in jobs],
                   how_to_publish="只有擁有者能發佈：雙擊工具資料夾的 收更新.bat（AI 不能代為發佈）")
    return [text(out)]


def t_diagnostics(ctx, args):
    """環境資訊與錯誤紀錄（error.log、crash.log、app.log 的最後一段）。"""
    from .. import bugreport as BR
    from ..gui.launcher import log_dir
    n = max(2000, min(int(args.get("max_chars") or 12000), 60000))
    out = {"environment": BR.environment({"來源": "AI 連線"})}
    from ..core import quiet as _Q                    # v2.117.0：程式選擇忽略的錯誤（以前完全看不到）
    out["swallowed_errors"] = {"total": _Q.TOTAL[0], "sites": len(_Q.SITES), "top": _Q.top(10)}
    for name in BR.LOGS:
        p = os.path.join(log_dir(), name)
        if os.path.isfile(p):
            try:
                raw = BR._tail(p)
                txt = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
                out[name] = txt[-n:]
            except OSError as e:
                out[name] = f"（讀不到：{e}）"
    return [text(out)]


# ---------------------------------------------------------------------------- 修改
def _wait_plot(ctx, timeout=90):
    """等重畫完：沒有排程中的繪圖 / 計算，而且狀態列不是「…中」，連續兩次確認。"""
    end = time.time() + timeout
    stable = 0
    while time.time() < end:
        busy, st = ctx.main(lambda: (ctx.app._plot_job is not None or ctx.app._compute_job is not None
                                     or (getattr(ctx.app, "_loading", None) is not None
                                         and ctx.app._loading == ctx.app._compute_gen),
                                     ctx.app.status_var.get()))
        if not busy and st and "中…" not in st and "中..." not in st:
            stable += 1
            if stable >= 2:
                return st
        else:
            stable = 0
        time.sleep(0.15)
    return ctx.main(lambda: ctx.app.status_var.get()) + "（等太久，可能還在畫）"


def _after_change(ctx, args, what):
    """修改後：預設等重畫完，回傳狀態 + 圖。"""
    if args.get("wait", True) is False:
        return [text(what)]
    st = _wait_plot(ctx)

    def summary():
        app = ctx.app
        try:
            body = app.text.get("1.0", "end").strip()
        except Exception:
            body = ""
        return app.title_text(), body[:1500]
    title, body = ctx.main(summary)
    out = [text(f"{what}\n狀態：{st}\n圖：{title}\n文字結果（前段）：\n{body}")]
    if args.get("include_image", True):
        out.append(image(ctx.main(lambda: _png_figure(ctx.app))))
    return out


def _switch_to_runs(app, ids):
    infos = [app.db.info(r) for r in ids]
    first = infos[0]
    app.probe_bar.select(first.probe)
    app.kind_bar.select("1D" if not first.is_2d else f"2D:{first.condition}")
    from ..gui.listfilter import clear
    clear(app, ids)                                 # 被篩選（搜尋、日期、標籤…）藏起來了 → 回到全部
    shown = set(app.tree.get_children())
    missing = [str(r) for r in ids if str(r) not in shown]
    if missing:
        raise ToolError(f"清單裡找不到 run {', '.join(missing)}（可能量測方式或種類不同，請分開選）")
    app.tree.selection_set([str(r) for r in ids])
    app.tree.see(str(ids[-1]))                      # 選好幾筆：盡量都看得到，第一筆一定看得到
    app.tree.see(str(ids[0]))
    app._on_select()


def t_select_runs(ctx, args):
    ids = [int(r) for r in (args.get("run_ids") or [])]
    if not ids:
        raise ToolError("run_ids 不能是空的")

    def go():
        app = ctx.app
        if not app.db:
            raise ToolError("還沒有開啟資料庫")
        known = {r.run_id for r in app.all_runs}
        bad = [r for r in ids if r not in known]
        if bad:
            raise ToolError(f"資料庫裡沒有 run {bad}")
        _switch_to_runs(app, ids)
        if args.get("analysis"):
            _goto(app, args["analysis"])
        app.status(f"🤖 AI 選了 run {', '.join(map(str, ids))}", "ok")
    ctx.main(go)
    return _after_change(ctx, args, f"已選取 run {ids}")


def _goto(app, name):
    from ..gui.guide import goto_feature
    a = next((x for cat in app.analyses.values() for x in cat if x.name == name or x.title(app.probe) == name), None)
    if a is None:
        a = next((x for cat in app.analyses.values() for x in cat if name in x.name), None)
    if a is None:
        raise ToolError(f"沒有功能「{name}」；用 list_analyses 看全部名稱")
    goto_feature(app, a.name)
    return a


def t_set_analysis(ctx, args):
    def go():
        a = _goto(ctx.app, str(args.get("name") or ""))
        ctx.app.status(f"🤖 AI 換成「{a.name}」", "ok")
        return a.name
    name = ctx.main(go)
    return _after_change(ctx, args, f"已切換到「{name}」")


def t_set_params(ctx, args):
    params = args.get("params") or {}
    if not isinstance(params, dict) or not params:
        raise ToolError("params 要是 {參數 key: 值}，key 用 get_state 裡 params 的 key")

    def go():
        from ..core.registry import group_params
        app = ctx.app
        a = app.current[app.category]
        glob, _per = group_params(a)
        by = {p.key: p for p in glob}
        for p_ in glob:                                     # 舊的參數名字（v2.67.0 起，例如 J(x) 的 df_thr → thr）
            for old in getattr(p_, "old_keys", ()) or ():
                by.setdefault(old, p_)
        vars_ = app.param_vars.get(a.store_key, {})
        done, errs = [], []
        app._begin_group()
        try:
            for k, v in params.items():
                prm = by.get(k) or next((p for p in glob if p.label == k), None)
                if prm is None:
                    errs.append(f"{k}：這個功能沒有這個參數")
                    continue
                from ..core.registry import is_hidden
                if is_hidden(prm):
                    errs.append(f"{k}：使用者隱藏了這個選項（計算時當作預設值）；要用的話請使用者先恢復顯示")
                    continue
                var = vars_.get(prm.key)
                if var is None:
                    errs.append(f"{k}：目前沒有顯示（不適用於選取的資料）")
                    continue
                if prm.kind == "bool":
                    val = v if isinstance(v, bool) else str(v).strip().lower() in ("1", "true", "yes", "是", "on")
                else:
                    val = str(v)
                    if prm.choices and val not in [str(c) for c in prm.choices]:
                        errs.append(f"{k}：要是其中之一 {list(prm.choices)}")
                        continue
                var.set(val)
                done.append(f"{prm.label} = {val}")
        finally:
            app._end_group()
        if done:
            app.status("🤖 AI 改了：" + "；".join(done)[:150], "ok")
            app._schedule_plot(30)
        return done, errs
    done, errs = ctx.main(go)
    msg = ("已設定：" + "；".join(done) if done else "沒有改任何參數") + ("\n問題：" + "；".join(errs) if errs else "")
    if not done:
        raise ToolError(msg)
    return _after_change(ctx, args, msg)


def t_plot(ctx, args):
    ctx.main(lambda: ctx.app.plot())
    return _after_change(ctx, dict(args, wait=True), "已重畫")


def t_set_pipeline(ctx, args):
    from ..core import pipeline as PL
    pipe = args.get("pipeline")
    if not isinstance(pipe, dict):
        raise ToolError('pipeline 要是 {"on": true, "scope": "全部", "steps": [{"key": "smooth", "window": "11"}, …]}；'
                        f"步驟 key：{list(PL.STEPS)}")
    bad = [s.get("key") for s in pipe.get("steps") or [] if isinstance(s, dict) and s.get("key") not in PL.STEPS]
    if bad:
        raise ToolError(f"不認得的步驟 {bad}；可以用：{list(PL.STEPS)}")
    ctx.main(lambda: ctx.app.set_pipeline(pipe))
    return _after_change(ctx, args, "已設定資料處理：" +
                         (PL.describe(PL.active_steps(pipe)) or "不處理"))


def t_save_figure(ctx, args):
    fmt = str(args.get("format") or "png").lower().lstrip(".")
    if fmt not in ("png", "pdf", "svg", "jpg"):
        raise ToolError("format 只能是 png / pdf / svg / jpg")

    def go():
        from ..core.common import safe_name
        app = ctx.app
        if app.result is None:
            raise ToolError("目前沒有圖")
        name = safe_name(str(args.get("filename") or "").strip()) or app._default_name()
        name = os.path.splitext(name)[0]
        folder = app._out_dir()                    # 只存在資料庫旁邊的 01 Figure\gui，不會蓋掉別的檔案
        path = os.path.join(folder, f"{name}.{fmt}")
        k = 2
        while os.path.exists(path):
            path = os.path.join(folder, f"{name}_{k}.{fmt}")
            k += 1
        from ..gui import panels as PN
        n = len(PN.groups(app.fig))
        keep = None
        if args.get("panels"):
            keep = sorted({int(k) - 1 for k in args["panels"] if 1 <= int(k) <= n})
            if not keep:
                raise ToolError(f"panels 要是 1 到 {n} 的編號（這張圖有 {n} 張子圖）")
        titles = args.get("titles")
        with PN.Keep(app.fig, keep, titles=True if titles is None else bool(titles),
                     suptitle=str(args.get("suptitle") or "") or None):
            how = app._export_figure(app.fig, path)
        app._relayout_next()
        app.canvas.draw_idle()
        app.status(f"🤖 AI 存了圖：{path}", "ok")
        return path, how
    path, how = ctx.main(go)
    return [text(f"已存圖（{how}）：{path}")]


def t_undo(ctx, args):
    n = max(1, min(int(args.get("steps") or 1), 20))
    redo = bool(args.get("redo"))

    def go():
        out = []
        for _ in range(n):
            ctx.app.redo() if redo else ctx.app.undo()
            out.append(ctx.app.status_var.get())
        return out
    msgs = ctx.main(go)
    return _after_change(ctx, args, "\n".join(msgs))


def t_open_database(ctx, args):
    name = str(args.get("name") or "")

    def go():
        app = ctx.app
        path = app._db_paths.get(name) or next((v for k, v in app._db_paths.items() if name and name in k), None)
        if not path:
            raise ToolError(f"清單裡沒有「{name}」；用 list_databases 看可以開的資料庫")
        app.open_db(path)
        return path
    path = ctx.main(go)
    end = time.time() + 60
    while time.time() < end:
        if ctx.main(lambda: bool(ctx.app.db) and ctx.app.db.path == path):
            break
        time.sleep(0.2)
    return [text(f"已開啟 {path}")]


# ---------------------------------------------------------------------------- 工具清單
def _obj(props=None, required=None):
    return {"type": "object", "properties": props or {}, "required": required or [], "additionalProperties": False}


_WAIT = {"wait": {"type": "boolean", "description": "等重畫完再回傳（預設 true）"},
         "include_image": {"type": "boolean", "description": "回傳重畫後的圖（預設 true）"}}

TOOLS = {
    "get_state": dict(perm="read", run=t_get_state, schema=_obj(),
                      description="讀目前軟體的狀態：開的資料庫、1D/2D、量測方式、目前的分析功能與所有參數（key、值、選項、說明）、"
                                  "選取的 run、資料處理步驟、圖的標題、狀態列、文字結果。先呼叫這個了解現在的畫面。"),
    "get_screenshot": dict(perm="read", run=t_screenshot, schema=_obj({
        "target": {"type": "string", "enum": ["window", "figure"], "description": "window = 整個軟體視窗；figure = 只有圖"},
        "max_width": {"type": "integer", "description": "最大寬度（像素，預設 1600）"}}),
        description="看軟體畫面：整個視窗的截圖（介面、參數、清單都看得到）或只有目前的圖。"),
    "list_runs": dict(perm="read", run=t_list_runs, schema=_obj({
        "filter": {"type": "string", "description": "關鍵字（例如 T_1.6K、By、I→V），空白 = 全部"},
        "limit": {"type": "integer", "description": "最多幾筆（預設 300）"}}),
        description="列出資料庫裡所有 run：run_id、名稱、溫度、量測模式、1D/2D、外加條件（磁場/閘極）、是否選取。"),
    "list_analyses": dict(perm="read", run=t_list_analyses, schema=_obj(),
                          description="列出所有分析功能（1D / 2D）：名稱、分組、說明、支援的量測模式與外加條件。"),
    "get_result": dict(perm="read", run=t_get_result, schema=_obj({
        "max_rows": {"type": "integer", "description": "每個表格最多幾列（預設 100）"}}),
        description="讀目前分析的完整文字結果與可匯出的數據表（例如擬合參數、Ic、R）。"),
    "get_help": dict(perm="read", run=t_get_help, schema=_obj({
        "feature": {"type": "string", "description": "功能名稱；空白 = 列出所有說明"}}),
        description="讀某個分析功能的說明卡：什麼時候用、要選的資料、步驟、怎麼看結果、常見問題。"),
    "list_databases": dict(perm="read", run=t_list_databases, schema=_obj(),
                           description="列出軟體找到的資料庫（.db）與目前開的那一個。"),
    "get_notes": dict(perm="read", run=t_get_notes, schema=_obj({
        "limit": {"type": "integer", "description": "最近幾則（預設 30）"}}),
        description="讀這個資料庫的「📝 分析筆記」（使用者自己寫的想法、之前 AI 留下的建議），給建議前先看一下以前的結論。"),
    "add_note": dict(perm="write", run=t_add_note, schema=_obj({
        "text": {"type": "string", "description": "筆記內容（例如分析結論、建議下一步、要注意的問題；可以用 Markdown）"},
        "title": {"type": "string", "description": "標題（一句話）"},
        "attach_figure": {"type": "boolean", "description": "附上目前的圖（預設 false）"},
        "source": {"type": "string", "description": "你是誰（例如 Claude），會顯示在筆記上"}}, ["text"]),
        description="把分析建議寫進這個資料庫的「📝 分析筆記」，會記下當時的功能、選取的 run、資料處理，可以附圖；"
                    "筆記跟著資料庫保存（也寫成 Markdown 檔放在樣品資料夾）。"),
    "get_perf_log": dict(perm="read", run=t_perf_log, schema=_obj({
        "limit": {"type": "integer", "description": "最多讀幾筆紀錄（預設 2000）"},
        "recent": {"type": "integer", "description": "另外列出最近幾筆原始紀錄（預設 25）"}}),
        description="讀效能紀錄：使用者平常操作哪一步最慢（畫圖、換功能、開資料庫）和畫面卡住的時候在做什麼。"
                    "只記功能名稱、筆數、秒數，存在使用者電腦上。用來找要優化的地方。"),
    "get_ci_status": dict(perm="owner", run=t_ci_status, schema=_obj(),
                          description="（只有擁有者的電腦）讀待發佈的更新（pending）與 GitHub 上 Windows / Mac 測試結果。"
                                      "只能讀，AI 不能發佈。"),
    "get_diagnostics": dict(perm="owner", run=t_diagnostics, schema=_obj({
        "max_chars": {"type": "integer", "description": "每個紀錄檔最多幾個字（預設 12000）"}}),
        description="（只有擁有者的電腦）讀環境資訊與錯誤紀錄（error.log、crash.log、app.log 的最後一段），用來找問題。"),
    "select_runs": dict(perm="write", run=t_select_runs, schema=_obj(dict({
        "run_ids": {"type": "array", "items": {"type": "integer"}, "description": "要選的 run_id"},
        "analysis": {"type": "string", "description": "順便切換到這個分析功能（可省略）"}}, **_WAIT), ["run_ids"]),
        description="在資料清單選 run（會自動切到對的量測方式與 1D/2D），選完自動重畫。"),
    "set_analysis": dict(perm="write", run=t_set_analysis, schema=_obj(dict({
        "name": {"type": "string", "description": "分析功能名稱（list_analyses 的 name）"}}, **_WAIT), ["name"]),
        description="切換分析功能（例如「微分 dV/dI · dI/dV」「超電流分布 J(x)（Dynes–Fulton）」）。"),
    "set_params": dict(perm="write", run=t_set_params, schema=_obj(dict({
        "params": {"type": "object", "description": "{參數 key: 值}；key 和選項看 get_state 的 params"}}, **_WAIT),
        ["params"]),
        description="改目前分析功能的參數（一次可以改好幾個，算一步 Ctrl+Z），改完自動重畫並回傳圖。"),
    "plot": dict(perm="write", run=t_plot, schema=_obj({"include_image": _WAIT["include_image"]}),
                 description="重畫目前的圖，等畫完回傳狀態與圖。"),
    "set_pipeline": dict(perm="write", run=t_set_pipeline, schema=_obj(dict({
        "pipeline": {"type": "object", "description":
                     '{"on": true, "scope": "全部|只有 1D|只有 2D", "steps": [{"key": "smooth", "on": true, "window": "11"}, '
                     '{"key": "bg", "order": "1"}, {"key": "deriv"}, {"key": "log"}]}；'
                     "步驟：crop(lo,hi) smooth(window,method) bg(order,region) deriv(smooth) abs log(floor) "
                     "norm(how) offset(how,value) symx(how)"}}, **_WAIT), ["pipeline"]),
        description="設定可疊的資料處理（平滑 → 背景相減 → 微分 → log…），套用到所有分析功能。"),
    "save_figure": dict(perm="write", run=t_save_figure, schema=_obj({
        "filename": {"type": "string", "description": "檔名（不含資料夾；空白 = 自動）"},
        "format": {"type": "string", "enum": ["png", "pdf", "svg", "jpg"]},
        "panels": {"type": "array", "items": {"type": "integer"},
                   "description": "只存這幾張子圖（1 起算，照 get_state 的 panels；空 = 畫面上看得到的）"},
        "titles": {"type": "boolean", "description": "false = 拿掉圖上的標題（預設保留）"},
        "suptitle": {"type": "string", "description": "另外加的大標題（空白 = 不加）"}}),
        description="把目前的圖存到資料庫旁邊的「01 Figure\\gui」資料夾（依存圖大小設定；同名不覆蓋，自動加編號）。"
                    "有好幾張子圖時可以只存其中幾張。"),
    "undo": dict(perm="write", run=t_undo, schema=_obj(dict({
        "steps": {"type": "integer", "description": "幾步（預設 1，最多 20）"},
        "redo": {"type": "boolean", "description": "true = 重做（Ctrl+Y）"}}, **_WAIT)),
        description="復原（Ctrl+Z）或重做（Ctrl+Y）最近的修改。"),
    "open_database": dict(perm="write", run=t_open_database, schema=_obj({
        "name": {"type": "string", "description": "list_databases 裡的名稱"}}, ["name"]),
        description="開啟另一個資料庫（只能選軟體已經找到的）。"),
}


def specs(perm="write", owner=True):
    """MCP tools/list 用的清單：只能看時不列修改的工具；不是擁有者的電腦只列讀取的工具。"""
    out = []
    for name, t in TOOLS.items():
        if t["perm"] in ("write", "owner") and not owner:
            continue
        if t["perm"] == "write" and perm == "read":
            continue
        desc = t["description"] + ("（修改：可以 Ctrl+Z 復原）" if t["perm"] == "write" else "")
        out.append({"name": name, "description": desc, "inputSchema": t["schema"],
                    # 只看的工具標 readOnlyHint（v2.54.0）：Yeep Hub 的 AI 連線只轉這些（「一個 AI 連線看全部」）
                    "annotations": {"readOnlyHint": t["perm"] == "read"}})
    return out


def describe_call(name, args):
    """給使用者看的一句話（確認視窗、AI 動作紀錄）。"""
    a = args or {}
    if name == "select_runs":
        return f"選 run {a.get('run_ids')}" + (f"，切到「{a['analysis']}」" if a.get("analysis") else "")
    if name == "set_analysis":
        return f"切換到「{a.get('name')}」"
    if name == "set_params":
        return "改參數：" + "；".join(f"{k} = {v}" for k, v in (a.get("params") or {}).items())
    if name == "set_pipeline":
        from ..core import pipeline as PL
        return "資料處理：" + (PL.describe(PL.active_steps(a.get("pipeline") or {})) or "不處理")
    if name == "save_figure":
        return f"存圖：{a.get('filename') or '（自動檔名）'}.{a.get('format') or 'png'}"
    if name == "undo":
        return ("重做" if a.get("redo") else "復原") + f" {a.get('steps') or 1} 步"
    if name == "open_database":
        return f"開啟資料庫「{a.get('name')}」"
    if name == "plot":
        return "重畫"
    if name == "add_note":
        return "寫進分析筆記：" + (a.get("title") or str(a.get("text") or "")[:60])
    return name
