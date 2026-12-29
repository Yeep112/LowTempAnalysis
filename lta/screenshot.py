"""介面截圖（給 GitHub Actions 用）：用合成資料開啟軟體，切到幾個常用畫面各拍一張，檢查文字有沒有被切掉。

    python -m lta screenshot 資料夾 [--size 1366x768]

只用自我測試的合成資料，不會讀任何真實量測資料。需要有螢幕的環境（Windows / Mac）。
"""
from __future__ import annotations
from .core.quiet import swallowed as _swallowed

import os
import shutil
import sys
import tempfile
import time
from .core import tmpfiles as TMP


def _pump(root, app, seconds):
    end = time.time() + seconds
    while time.time() < end:
        root.update()
        app._poll_queue()
        time.sleep(0.02)


def _wait_plot(root, app, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        root.update()
        app._poll_queue()
        st = app.status_var.get()
        if st.startswith(("完成", "錯誤")) or "失敗" in st:
            break
        time.sleep(0.05)
    _pump(root, app, 0.8)


def clipped_labels(fig, tol=2.0):
    """圖上的軸標籤、刻度數字、標題有沒有超出畫布（被切掉）：[說明…]。看不到的軸不算。"""
    out = []
    try:
        r = fig.canvas.get_renderer()
        W, H = fig.bbox.width, fig.bbox.height
        for k, ax in enumerate(fig.axes):
            if not ax.get_visible():
                continue
            for what, art in (("Y 軸標籤", ax.yaxis.label), ("X 軸標籤", ax.xaxis.label), ("標題", ax.title)):
                if not art.get_text() or not art.get_visible():
                    continue
                bb = art.get_window_extent(r)
                if bb.x0 < -tol or bb.y0 < -tol or bb.x1 > W + tol or bb.y1 > H + tol:
                    out.append(f"第 {k + 1} 張的{what}「{art.get_text()[:20]}」（{bb.x0:.0f}..{bb.x1:.0f} / {W:.0f}）")
            yl = ax.yaxis.label
            if yl.get_text() and yl.get_visible() and ax.yaxis.get_label_position() == "left":
                ybb = yl.get_window_extent(r)
                ticks = [t.get_window_extent(r) for t in ax.get_yticklabels() if t.get_visible() and t.get_text()]
                if ticks and ybb.x1 > min(t.x0 for t in ticks) + 4 * tol:      # 旋轉文字的外框本身有幾 px 留白
                    out.append(f"第 {k + 1} 張的 Y 軸標籤「{yl.get_text()[:20]}」蓋到刻度數字"
                               f"（標籤右邊 {ybb.x1:.0f}，數字左邊 {min(t.x0 for t in ticks):.0f}）")
    except Exception as e:
        out.append(f"（檢查不了：{e}）")
    return out


def main(out_dir, size="1366x768", scale=None):
    from . import selftest
    os.makedirs(out_dir, exist_ok=True)
    tmp = TMP.mkdtemp(prefix="lta_shot_")
    old = os.environ.get("LOCALAPPDATA")
    os.environ["LOCALAPPDATA"] = os.path.join(tmp, "appdata")
    os.environ["LTA_SELFTEST"] = "1"
    shots = []
    try:
        db = os.path.join(tmp, "demo_2026-01-01_01.db")
        runs = selftest.make_db(db)
        import tkinter as tk
        from PIL import ImageGrab
        from .gui import app as A
        from .gui import style as ST
        cfg = ST.load_settings()
        cfg["mono_icons"] = True                               # v2.141.0：截圖要和使用者看到的一樣（自我測試平常照文字符號跑）
        if scale:
            cfg["ui_scale"] = scale
        ST.save_settings(cfg)
        root = tk.Tk()
        root.geometry(f"{size}+0+0")
        A.prepare(root)
        app = A.App(root, db)
        root.geometry(f"{size}+0+0")
        end = time.time() + 30
        while (app.db is None or not app.tree.get_children()) and time.time() < end:
            root.update()
            app._poll_queue()
            time.sleep(0.02)
        _pump(root, app, 1.0)
        app._auto_width_test = True                            # v2.166.0：左欄照真的預設自動縮成圖示（LTA_SELFTEST 平常把它關掉），拍到的才是使用者看到的
        app._schedule_auto_width()
        _pump(root, app, 1.2)

        def shot(name, full=False):
            root.update()
            x, y = root.winfo_rootx(), root.winfo_rooty()
            w, h = root.winfo_width(), root.winfo_height()
            path = os.path.join(out_dir, f"{len(shots) + 1:02d}_{name}.png")
            (ImageGrab.grab() if full else ImageGrab.grab(bbox=(x, y, x + w, y + h))).save(path)
            shots.append(path)
            print(f"  {path}（{w} × {h}）")
            bad_ = clipped_labels(app.fig)                         # v2.97.0：軸標籤、刻度被切到圖外面或互相蓋到
            if os.environ.get("LTA_SHOT_DEBUG"):
                cw_ = app.canvas.get_tk_widget()
                print(f"    圖 {app.fig.bbox.width:.0f}×{app.fig.bbox.height:.0f}（dpi {app.fig.dpi:.0f}），"
                      f"元件 {cw_.winfo_width()}×{cw_.winfo_height()}，區域 {app.plot_host.winfo_width()}×{app.plot_host.winfo_height()}")
            if bad_ and os.environ.get("LTA_SHOT_DEBUG"):
                _pump(root, app, 1.5)
                print(f"    （等 1.5 秒後：{len(clipped_labels(app.fig))} 個）")
            for msg in bad_:
                print(f"    ✗ 圖的文字被切掉：{msg}")
            try:
                xv, yv = app.plot_host.xview(), app.plot_host.yview()
                aw_, ah_ = app.plot_host.winfo_width(), app.plot_host.winfo_height()
                cw_ = app.canvas.get_tk_widget()
                if xv[0] > 0.001 or cw_.winfo_width() > aw_ + 2:
                    print(f"    ✗ 圖比顯示的地方寬：圖 {cw_.winfo_width()}×{cw_.winfo_height()}，區域 {aw_}×{ah_}，"
                          f"左右捲到 {xv[0]:.2f}，上下 {yv[0]:.2f}")
            except Exception:
                _swallowed()

        plan = [("1D", runs["iv"], "微分 dV/dI · dI/dV", "1D_微分"),
                ("1D", runs["iv"], "曲線（IV / VI）", "1D_曲線"),
                ("2D:field", runs["map"], "色圖（微分 dZ/dF）+ 點擊切線", "2D_磁場_微分色圖"),
                ("2D:field", runs["map"], "指定位置的 IV / dV/dI 疊圖", "2D_磁場_疊圖"),
                ("2D:field", runs["map"], "超電流分布 J(x)（Dynes–Fulton）", "2D_磁場_DynesFulton"),
                ("2D:field", runs["map"][:1], "切換電流 Ic vs B（磁場）", "2D_磁場_切換電流_一張"),
                ("2D:field", (runs.get("map2") or runs["map"])[:2], "切換電流 Ic vs B（磁場）", "2D_磁場_切換電流_比較兩張"),
                ("2D:field", runs["map"], "描出隨磁場變的 Ic（正負疊在一起）", "2D_磁場_描出Ic_正負疊在一起"),
                ("2D:field", runs.get("map2") or runs["map"], "多筆 Ic(B) 疊圖（干涉圖案比較）", "2D_磁場_多筆Ic疊圖"),
                ("2D:gate", runs["gate"], "Ic vs Vg（切換電流）", "2D_電場_Ic"),
                ("2D:gate", runs.get("gate_bg") or runs["gate"], "R vs Vg（電阻）", "2D_電場_R多筆中性線"),
                ("1D", runs["fet"], "微分 dV/dI · dI/dV", "2點_1D_dIdVg"),
                ("2D:gate", runs["vmap"], "閘極微分 dZ/dV_g（色圖 + 切線）", "2點_閘極微分"),
                ("2D:gate", runs["vmap"], "3D 瀑布圖（每條掃描一條線）", "2點_3D瀑布圖"),
                ("1D", runs["tlm"], "TLM 接觸電阻（R 對間距 L）", "2點_TLM")]
        if runs.get("dual"):
            plan += [("2D:dualgate", runs["dual"], "雙閘極色圖（V_b × V_t → 載子濃度 n、位移場 D）", "2D_雙閘極_n色圖"),
                     ("2D:dualgate", runs["dual"], "雙閘極：電荷中性線的原點與斜率", "2D_雙閘極_中性線斜率")]
        try:                                           # ⭐ / ✗ 欄：先標幾筆（截圖裡看得到）
            app.set_run_marks({runs["iv"][0]: "star", runs["iv"][2]: "star", runs["iv"][-1]: "x"})
        except Exception as e:
            print("  ✗ 標記失敗：", e)
        from .gui import examples as EX              # 說明卡的示意圖先畫好，截圖裡才看得到
        t_ex = time.time()
        ok_ex = [bool(EX.render(feat)) for _c, _r, feat, _n in plan]
        print(f"  說明卡示意圖：{sum(ok_ex)}/{len(ok_ex)}（{time.time() - t_ex:.1f} s）")
        for kind, ids, feature, name in plan:
            info = app.db.info(ids[0])
            app.probe_bar.select(info.probe)
            app.kind_bar.select(kind)
            _pump(root, app, 0.3)
            app.tree.selection_set([str(r) for r in ids])
            app._on_select()
            app.features.select(feature)
            app.plot()
            _wait_plot(root, app)
            shot(name)
            if name in ("1D_曲線", "2D_磁場_微分色圖"):     # 清單的滑鼠提示 + 縮圖
                rows = app.tree.get_children()
                if rows:
                    row = rows[min(1, len(rows) - 1)]
                    bb = app.tree.bbox(row) or (10, 30, 100, 20)
                    tx, ty = app.tree.winfo_rootx() + bb[0] + 60, app.tree.winfo_rooty() + bb[1] + bb[3]
                    t0 = time.time()
                    app._row_tip._still = lambda _row: True               # 滑鼠不在那一列上：平常不會顯示（v2.143.0），拍照時當作在
                    app._row_tip.row = row
                    app._row_tip._show(row, tx, ty)
                    _pump(root, app, 0.8)
                    has_img = app._row_tip.win is not None and any(
                        isinstance(w, tk.Label) and str(w.cget("image")) for w in _walk(app._row_tip.win))
                    print(f"  清單縮圖（run {row}）：", "✓" if has_img else "✗ 沒有縮圖", f"{time.time() - t0:.2f} s")
                    shot(f"{name}_清單縮圖")
                    app._row_tip.hide()
                    app._row_tip.__dict__.pop("_still", None)
                    app._row_tip.hide()
            if name == "2D_磁場_微分色圖":           # Ctrl + 滾輪：用真的 Tk 滾輪事件放大色圖中間
                ax = app.fig.axes[0]
                before = (ax.get_xlim(), ax.get_ylim())
                w = app.canvas.get_tk_widget()
                bb = ax.bbox
                px, py = (bb.x0 + bb.x1) / 2, app.fig.bbox.height - (bb.y0 + bb.y1) / 2
                for _ in range(3):
                    w.event_generate("<MouseWheel>", delta=120, state=0x0004, x=int(px), y=int(py),
                                     rootx=w.winfo_rootx() + int(px), rooty=w.winfo_rooty() + int(py), when="now")
                _pump(root, app, 0.5)
                after = (ax.get_xlim(), ax.get_ylim())
                print(f"  Ctrl+滾輪：{before} → {after}", "✓" if after != before else "✗ 沒有放大")
                shot("2D_Ctrl滾輪放大")
                app.toolbar.home()
                _pump(root, app, 0.3)
                app.open_clim()                          # 🎚 色階視窗
                _pump(root, app, 0.6)
                shot("色階_視窗", full=True)
                app._clim_dlg.close()
                w_ = app.open_paper()                    # 論文圖視窗（v2.194.0）
                _pump(root, app, 1.0)
                shot("論文圖_視窗", full=True)
                w_.close()
                w_ = app.open_sheets()                   # 拼圖（v2.197.0）
                w_.add_now()
                w_.set_mode("free")
                _pump(root, app, 1.0)
                shot("拼圖_視窗", full=True)
                w_._stale = False
                w_.win.destroy()
            if name == "2D_雙閘極_中性線斜率":           # n–D 自動校正 → 雙閘極色圖 n–D：n = 0 線對準脊線
                try:
                    acts = getattr(app.result, "actions", None) or []
                    if acts:
                        acts[0][1](app)
                        _pump(root, app, 0.3)
                    app.features.select("雙閘極色圖（V_b × V_t → 載子濃度 n、位移場 D）")
                    from .analysis2d.dualgate import COORDS
                    a_ = app.current[app.category]
                    var = app.param_vars.get(a_.store_key, {}).get("coords")
                    if var is not None:
                        var.set(COORDS[1])
                    app.plot()
                    _wait_plot(root, app)
                    shot("2D_雙閘極_nD_自動校正後")
                    app.edit_lockin_amps()
                    _pump(root, app, 0.4)
                    shot("lockin_每筆激發振幅", full=True)
                    app._lockin_dlg.destroy()
                except Exception as e:
                    print("  ✗ 雙閘極校正截圖失敗：", e)
            if name == "2D_電場_Ic":                  # 閘極軸換成載子濃度 n（預設介電層）
                try:
                    from .analysis2d._common import GATE_X
                    a_ = app.current[app.category]
                    var = app.param_vars.get(a_.store_key, {}).get("gate_x")
                    if var is not None:
                        var.set(GATE_X[1])
                        app.plot()
                        _wait_plot(root, app)
                        shot("2D_電場_Ic_載子濃度n")
                        var.set(GATE_X[0])
                    app.edit_gate_cal()
                    _pump(root, app, 0.4)
                    shot("閘極換算_視窗", full=True)
                    app._gatecal_dlg.destroy()
                    gw_ = app.edit_gate_roles()                   # v2.96.0：✎ 軸名稱（種類、預設名稱、顯示單位）
                    _pump(root, app, 0.4)
                    shot("軸名稱_視窗", full=True)
                    gw_.destroy()
                except Exception as e:
                    print("  ✗ 閘極換算截圖失敗：", e)
            if name == "2D_磁場_切換電流_門檻檢查":     # 多張圖：摺疊色圖（其他放大）、存圖選要存哪幾張
                try:
                    app.set_panel_hidden(0, True)
                    _wait_plot(root, app)
                    shot("2D_切換電流_摺疊色圖")
                    dlg = app.open_save_panels()
                    _pump(root, app, 0.4)
                    shot("存圖_選要存的圖", full=True)
                    dlg.destroy()
                    rdlg = app.offer_result_file({"figure": os.path.join(out_dir, "demo.png")}, mode="ask")
                    _pump(root, app, 0.4)
                    shot("存圖後_結果檔_存在哪", full=True)
                    rdlg.destroy()
                    from .selftest import _cleanup_fixture       # 看大小再清（合成的紀錄檔、備份、暫存）
                    hk = TMP.mkdtemp(prefix="lta_hkshot_")
                    lg_, bk_, tr_ = _cleanup_fixture(hk)
                    cdl = app.open_cleanup(log_dir=lg_, backup_dir=bk_, tmp_root=tr_)
                    _pump(root, app, 0.6)
                    shot("清理暫存_看大小再清", full=True)
                    cdl.destroy()
                    TMP.remove(hk)
                    app.show_all_panels()
                    _wait_plot(root, app)
                except Exception as e:
                    print("  ✗ 摺疊 / 存圖視窗失敗：", e)
                try:                                   # 扣背景 + 比較（虛線）+ 背景電阻 R(B) 小圖（右邊三格）
                    app.set_params({"bg_sub": True, "bg_compare": True, "bg_R": True}, "截圖：扣背景比較")
                    _wait_plot(root, app)
                    shot("2D_切換電流_扣背景比較_背景R")
                    app.set_params({"bg_sub": False, "bg_compare": False, "bg_R": False}, "截圖：還原")
                    _wait_plot(root, app)
                except Exception as e:
                    print("  ✗ 扣背景比較截圖失敗：", e)
            if name == "1D_曲線":                    # ⇕ 自動平移後的樣子
                app.auto_offset()
                _pump(root, app, 0.3)
                app.plot()
                _wait_plot(root, app)
                shot("1D_曲線_自動平移")
                app.stack_var.set("由高溫往上")      # 反向疊 + 曲線旁寫圖例
                app._on_stack_dir()
                app.endlab_var.set(True)
                app._on_end_labels()
                _wait_plot(root, app)
                shot("1D_曲線_標溫度_高溫往上")
                app.stack_var.set("由低溫往上")
                app._on_stack_dir()
                app.endlab_var.set(False)
                app._on_end_labels()
                _wait_plot(root, app)
        app._toggle_style_rows()                       # 樣式列全部切換（小螢幕預設收起成一排小圖示）
        _pump(root, app, 0.8)
        shot("樣式列切換")
        app._toggle_style_rows()
        app.probe_bar.select("4")                       # 🧪 資料處理：平滑 → 背景相減 → 微分 → log
        app.kind_bar.select("1D")
        _pump(root, app, 0.3)
        app.tree.selection_set([str(r) for r in runs["iv"]])
        app._on_select()
        app.features.select("曲線（IV / VI）")
        from .core import pipeline as PL
        app.open_pipeline()
        app._pipe_dlg._preset(PL.PRESETS["平滑 → 背景相減 → 微分 → log"])
        _wait_plot(root, app)
        shot("資料處理_視窗", full=True)
        app._pipe_dlg.close()
        app.set_pipeline({"on": False, "steps": []})
        _wait_plot(root, app)
        app.open_ai()                                   # 🤖 AI 連線視窗
        _pump(root, app, 0.8)
        shot("AI連線_視窗", full=True)
        app._ai_win.close()
        try:                                            # 📌 釘選比較、⌨ 快捷鍵速查表
            app.pin_figure()
            _pump(root, app, 0.8)
            shot("釘選比較_視窗", full=True)
            app._pins_win.close()
            app._pins = []
            from .gui import cheatsheet as CS
            w = CS.show_shortcuts(app)
            _pump(root, app, 0.6)
            shot("快捷鍵速查表", full=True)
            w.destroy()
        except Exception as e:
            print("  ✗ 釘選 / 速查表：", e)
        app.toggle_focus()                             # 專注模式：圖放到最大
        _pump(root, app, 0.8)
        shot("專注模式")
        app.toggle_focus()
        app.toggle_left_rail()                         # 左欄縮成圖示
        _pump(root, app, 0.8)
        shot("左欄縮成圖示")
        app.toggle_left_rail()
        _pump(root, app, 0.5)

        from .gui import guide as G                  # 說明：Ctrl+K 搜尋、流程範本
        app.probe_bar.select("4")                       # 前面最後是 2 點的截圖，切回 4 點
        app.kind_bar.select("1D")                       # 一鍵解決：參數格式不對 → 標紅 + 恢復預設值
        _pump(root, app, 0.3)
        G.goto_feature(app, "電阻 R（直線擬合）vs T")
        app.tree.selection_set([str(r) for r in runs["iv"]])
        app._on_select()
        a_r = app.current["1D"]
        app.param_vars[a_r.store_key]["lo"].set("abc")
        app.plot()
        _pump(root, app, 1.0)
        print(f"  一鍵解決：{getattr(app, '_fix_actions_shown', [])}")
        shot("一鍵解決_參數格式")
        app._reset_keys(a_r, ["lo"])
        _pump(root, app, 0.3)

        hc = G.HelpCenter(app, ("feature", "3D 瀑布圖（每條掃描一條線）"))   # 說明中心：滑鼠在說明頁上滾動
        _pump(root, app, 1.5)
        hc.win.update()
        top0 = hc.page.canvas.yview()[0]
        labs = [w for w in _walk(hc.page.body) if isinstance(w, tk.Label) and len(str(w.cget("text"))) > 10]
        if labs:
            lab = labs[min(3, len(labs) - 1)]
            for _ in range(6):
                lab.event_generate("<MouseWheel>", delta=-120, x=5, y=5,
                                   rootx=lab.winfo_rootx() + 5, rooty=lab.winfo_rooty() + 5, when="now")
            _pump(root, app, 0.4)
        top1 = hc.page.canvas.yview()[0]
        print(f"  說明中心滾輪：{top0:.2f} → {top1:.2f}", "✓" if top1 > top0 else "✗ 沒有捲動")
        shot("說明中心_捲動後", full=True)
        hc.win.destroy()
        a2 = app.current[app.category]                  # 🕘 最近改的設定：改兩個設定再打開
        vs = app.param_vars.get(a2.store_key, {})
        for prm in a2.global_params:
            if prm.kind == "bool" and prm.key in vs and sum(1 for e in app._setting_log) < 2:
                vs[prm.key].set(not vs[prm.key].get())
        _pump(root, app, 1.0)
        lw = app.show_setting_log()
        _pump(root, app, 0.5)
        print(f"  最近改的設定：{len(app._setting_log)} 筆", "✓" if app._setting_log else "✗ 沒有記錄")
        shot("最近改的設定", full=True)
        lw.destroy()
        pal = G.CommandPalette(app)
        pal.var.set("Ic")
        _pump(root, app, 0.5)
        print(f"  Ctrl+K「Ic」：{[t for t, *_ in pal.shown[:4]]}")
        shot("Ctrl+K_搜尋", full=True)
        pal.win.destroy()
        flow = G.FlowGuide(app, "Ic vs T 完整流程")
        flow.go(1)
        _pump(root, app, 1.0)
        _wait_plot(root, app)
        shot("流程範本_第2步", full=True)
        flow.close()
        _pump(root, app, 0.3)

        long_note = "這是一段比較長的更新說明，用來確認一次跳過好幾個版本時，視窗不會超出螢幕、可以用滾輪捲動、按鈕一直看得到。"
        fake = {"latest": "2.20.0", "current": "2.12.0", "notes": [],
                "since": [(f"2.{20 - k}.0", "2026-11-30", [long_note, "第二項：" + long_note[:30], "第三項"])
                          for k in range(8)]}

        def grab_dialog():
            dlg = next((w for w in root.winfo_children() if isinstance(w, tk.Toplevel) and w.title() == "有新版本"), None)
            if dlg is None:
                print("  ✗ 找不到更新視窗")
                return
            dlg.update()

            def grab(name):
                x, y, ww, hh = dlg.winfo_rootx(), dlg.winfo_rooty(), dlg.winfo_width(), dlg.winfo_height()
                path = os.path.join(out_dir, f"{len(shots) + 1:02d}_{name}.png")
                ImageGrab.grab(bbox=(x, y, x + ww, y + hh)).save(path)
                shots.append(path)
                print(f"  {path}（{ww} × {hh}）")
            grab("更新視窗")
            for blk in getattr(dlg, "_lta_blocks", []):        # v2.100.0：舊的版本先收起來；展開全部再測滾輪
                if not blk["open"]:
                    blk["toggle"]()
            dlg.update()
            sf = next(w for w in _walk(dlg) if w.__class__.__name__ == "ScrollFrame")
            lab = next(w for w in _walk(sf.body) if isinstance(w, tk.Label) and len(str(w.cget("text"))) > 20)
            top0 = sf.canvas.yview()[0]
            for _ in range(6):                     # 滑鼠停在文字上滾動（真的 Tk 滾輪事件）
                lab.event_generate("<MouseWheel>", delta=-120, x=5, y=5,
                                   rootx=lab.winfo_rootx() + 5, rooty=lab.winfo_rooty() + 5, when="now")
            dlg.update()
            top1 = sf.canvas.yview()[0]
            btn_ok = dlg.winfo_rooty() + dlg.winfo_height() <= dlg.winfo_screenheight()
            print(f"  更新視窗滾輪：{top0:.2f} → {top1:.2f}", "✓" if top1 > top0 else "✗ 沒有捲動",
                  "| 視窗在螢幕內" if btn_ok else "| ✗ 超出螢幕")
            grab("更新視窗_捲動後")
            dlg.destroy()
        root.after(1500, grab_dialog)
        app._prompt_update(fake)
        _pump(root, app, 0.3)
        app.open_settings(tab="外觀")
        _pump(root, app, 0.8)
        shot("設定", full=True)
        try:                                           # v2.89.0：🔬 量測分頁（模擬儀器，引擎在這個程式裡跑）
            import threading
            from .measure import backend as MB, config as MC, engine as ME
            for w_ in list(root.winfo_children()):
                if isinstance(w_, tk.Toplevel):
                    w_.destroy()
            mcfg = MC.load(sim=True)
            meng = ME.Engine(mcfg, MB.SimBackend(mcfg), "sim", sleep=lambda s_: None)
            meng.refresh()
            msrv = ME.Server(meng)
            threading.Thread(target=msrv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
            try:
                meng.start_sweep({"template": "IV", "sweep": "I", "start": -5e-6, "stop": 5e-6, "points": 81, "read": ["V"],
                                  "folder": os.path.join(tmp, "量測", "模擬樣品"), "label": "I+_1, V+_2, V-_3, I-_4"},
                                 wait=True)
                con = app.open_measure(info=ME.running_info(), where="tab")
                _pump(root, app, 1.5)
                shot("量測_手動控制")
                con.tabs.select(1)
                _pump(root, app, 1.5)
                shot("量測_1D量測_即時曲線")
                iv_q = {"template": "IV", "sweep": "I", "start": -5e-6, "stop": 5e-6, "points": 21, "read": ["V"],
                        "folder": os.path.join(tmp, "量測", "模擬樣品")}
                for bg in (0.0, 1.0):                           # v2.94.0：排隊（做完的標 run、還在排的）
                    meng.enqueue(dict(iv_q, fixed={"BG": bg}))
                meng.queue_start()
                meng.wait_idle()
                meng.enqueue(dict(iv_q, fixed={"BG": 2.0}))
                meng.enqueue(dict(iv_q, points=41, fixed={"BG": 3.0}))
                _pump(root, app, 1.5)
                con.sweep.scroll.canvas.yview_moveto(1.0)
                _pump(root, app, 0.5)
                shot("量測_1D量測_排隊")
                meng.unqueue()
                meng.start_sweep({"template": "IV_B", "slow": "By", "slow_start": -5e-3, "slow_stop": 5e-3, "slow_points": 21,
                                  "sweep": "I", "start": -5e-6, "stop": 5e-6, "points": 41, "read": ["V"],
                                  "folder": os.path.join(tmp, "量測", "模擬樣品")}, wait=True)
                con.tabs.select(2)
                _pump(root, app, 1.5)
                shot("量測_2D量測_即時色圖")
                meng.start_sweep({"template": "IV_B", "slow": "By", "slow_start": -5e-3, "slow_stop": 5e-3, "slow_points": 11,
                                  "sweep": "I", "start": -5e-6, "stop": 5e-6, "points": 41, "read": ["V"], "twoway": True,
                                  "folder": os.path.join(tmp, "量測", "模擬樣品")}, wait=True)
                con.sweep2.cut_deriv.set(True)
                _pump(root, app, 1.5)
                con.sweep2.redraw(force=True)
                _pump(root, app, 0.4)
                shot("量測_2D量測_來回_切線dVdI")
                con.sweep2.cut_deriv.set(False)
                vwin = con.open_verify()
                _pump(root, app, 1.0)
                shot("量測_驗證清單", full=True)
                vwin.close()
                wiz = con.open_unlock()
                _pump(root, app, 0.4)
                wiz.next()
                _pump(root, app, 0.4)
                shot("量測_解鎖精靈_輸出接法", full=True)
                wiz.close()
                con.close(shutdown_sim=False)
                app.show_analysis_view()
            finally:
                msrv.shutdown()
                msrv.server_close()
        except Exception as e:
            print("  ✗ 量測截圖失敗：", e)
        app._close()
    finally:
        os.environ.pop("LTA_SELFTEST", None)
        if old is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = old
        shutil.rmtree(tmp, ignore_errors=True)
    return shots


def _walk(w):
    for c in w.winfo_children():
        yield c
        yield from _walk(c)


def print_b64(paths, quality=72):
    """把截圖用 base64 印在輸出裡（GitHub Actions 的記錄看得到，不用另外下載 artifact）。"""
    import base64
    import io
    from PIL import Image
    for p in paths:
        im = Image.open(p).convert("RGB")
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=quality)
        data = base64.b64encode(buf.getvalue()).decode("ascii")
        print(f"===SHOT {os.path.basename(os.path.dirname(p))}/{os.path.basename(p)}===")
        for i in range(0, len(data), 8000):
            print(data[i:i + 8000])
        print("===END===")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "screenshots")
