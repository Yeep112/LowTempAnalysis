"""介面截圖（給 GitHub Actions 用）：用合成資料開啟軟體，切到幾個常用畫面各拍一張，檢查文字有沒有被切掉。

    python -m lta screenshot 資料夾 [--size 1366x768]

只用自我測試的合成資料，不會讀任何真實量測資料。需要有螢幕的環境（Windows / Mac）。
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time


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


def main(out_dir, size="1366x768", scale=None):
    from . import selftest
    os.makedirs(out_dir, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="lta_shot_")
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
        if scale:
            cfg = ST.load_settings()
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

        def shot(name, full=False):
            root.update()
            x, y = root.winfo_rootx(), root.winfo_rooty()
            w, h = root.winfo_width(), root.winfo_height()
            path = os.path.join(out_dir, f"{len(shots) + 1:02d}_{name}.png")
            (ImageGrab.grab() if full else ImageGrab.grab(bbox=(x, y, x + w, y + h))).save(path)
            shots.append(path)
            print(f"  {path}（{w} × {h}）")

        plan = [("1D", runs["iv"], "微分 dV/dI · dI/dV", "1D_微分"),
                ("1D", runs["iv"], "曲線（IV / VI）", "1D_曲線"),
                ("2D:field", runs["map"], "色圖（微分 dZ/dF）+ 點擊切線", "2D_磁場_微分色圖"),
                ("2D:field", runs["map"], "指定位置的 IV / dV/dI 疊圖", "2D_磁場_疊圖"),
                ("2D:gate", runs["gate"], "Ic vs Vg（切換電流）", "2D_電場_Ic")]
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
            if name == "1D_曲線":                    # ⇕ 自動平移後的樣子
                app.auto_offset()
                _pump(root, app, 0.3)
                app.plot()
                _wait_plot(root, app)
                shot("1D_曲線_自動平移")
                app.stack_var.set("由高溫往上")      # 反向疊 + 曲線旁標溫度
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
        app._toggle_style_rows()                       # 樣式列收起來的樣子
        _pump(root, app, 0.8)
        shot("樣式列收起")
        app._toggle_style_rows()
        app.open_settings(tab="外觀")
        _pump(root, app, 0.8)
        shot("設定", full=True)
        app._close()
    finally:
        os.environ.pop("LTA_SELFTEST", None)
        if old is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = old
        shutil.rmtree(tmp, ignore_errors=True)
    return shots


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
