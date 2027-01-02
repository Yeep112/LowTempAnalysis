"""暫時的：雲端 Windows 上看「一列一個溫度」的每一列排在哪裡（編的資料）。用完就刪。"""
import os, sys, tempfile, time, traceback, warnings
warnings.filterwarnings("ignore")
os.environ["LOCALAPPDATA"] = tempfile.mkdtemp("lta_probe")
sys.path.insert(0, os.getcwd())
import numpy as np
import matplotlib, kiwisolver
print("mpl", matplotlib.__version__, "kiwi", kiwisolver.__version__, "numpy", np.__version__, sys.version.split()[0], flush=True)


def plain():
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    for h in (8, 12, 19):
        for last in (1.0, 1.05):
            fig = Figure(figsize=(14, h), constrained_layout=True); FigureCanvasAgg(fig)
            gs, ax = fig.add_gridspec(4, 1, height_ratios=[1.0, 1.0, 1.0, last]), []
            for r in range(4):
                sub = gs[r].subgridspec(1, 2, width_ratios=[1.75, 1.0], wspace=0.16)
                a, b = fig.add_subplot(sub[0], sharex=ax[0] if ax and r < 3 else None), fig.add_subplot(sub[1])
                a.plot([0, 1], [0, 1]); a.set_title(f"row {r}", loc="left"); a.set_xlabel("B (mT)"); ax.append(a)
            fig.suptitle("t"); fig.canvas.draw()
            print("plain", h, last, [round(float(a.get_position().y0), 3) for a in ax], flush=True)


plain()
import tkinter as tk
from lta import selftest as S
d = tempfile.mkdtemp("lta_probe2"); path = os.path.join(d, "a.db")
spec = [("y_field", "T", []), ("appl_current", "A", []), ("meas_voltage", "V", ["y_field", "appl_current"])]


def more(add, rng):
    ids, B = [], np.linspace(-15, 15, 121)
    for k in range(14):
        s = 1 if k % 2 == 0 else -1
        Tk, f = (1.6, 1 - .02 * (k // 2)) if k < 8 else (1.9, .85) if k < 12 else (2.1, .7)
        c = f * 1.2e-4 * (1 + .25 * np.exp(-((B - s * .8) / 2.4) ** 2)) * (1 + rng.normal(0, .012, 121))
        if k > 11:
            c[rng.integers(0, 121, 8)] *= 0.4
        rows = []
        for b, c_ in zip(B, c):
            I = np.r_[np.linspace(0, .8 * c_, 10), np.linspace(.82 * c_, 1.15 * c_, int(rng.integers(38, 46))), np.linspace(1.2 * c_, 3e-4, 18)]
            V = np.where(I > c_, 9e-4 + 9 * (I - c_), 0) + rng.normal(0, 4e-7, len(I)) + 2e-6
            rows.append(np.column_stack([np.full(len(I), 1e-3 * b), s * I, s * V]))
        ids.append(add("IV vs By", f"IV_I+_1, V+_2, V-_3, I-_4, T_{Tk}K, By, I_0_I{'+' if s > 0 else '-'}, from -16mT", spec, ["y_field", "appl_current", "meas_voltage"], np.vstack(rows)))
    return dict(rows=ids)


ids = S.make_db(path, seed=3, extra=more)["rows"]
from lta.gui.app import App, prepare
import lta.gui.app as A_, lta.gui.widgets as W_
for m in (A_, W_):
    m.notes_dialog = lambda *a, **k: None
App._auto_update = App._prompt_update = lambda *a, **k: None
from lta.gui import theme as T_
root = tk.Tk(); T_._BASE_DPI = 144.0; prepare(root); root.geometry("1900x1000+0+0")
app = App(root, path); app.gui_settings["auto_update_check"] = False


def pump(sec):
    t = time.time()
    while time.time() - t < sec:
        root.update(); time.sleep(0.01)


def state(tag):
    from lta.gui import panels as PN
    axs = [g["main"] for g in PN.groups(app.fig)]
    pos = [(round(float(a.get_position().x0), 2), round(float(a.get_position().y0), 2)) for a in axs]
    print(tag, len(pos), "OVERLAP" if len(set(pos)) < len(pos) else "ok", "H", app.fig.bbox.height, "engine", type(app.fig.get_layout_engine()).__name__, pos, flush=True)


try:
    pump(6)
    from lta.analysis2d import diode as D, _temps as TM, ic_trace as IT
    from lta.gui import theme as T
    print("PX", T.PX, root.winfo_screenwidth(), root.winfo_screenheight(), flush=True)
    app.plot_style["grid"] = False
    app.set_ui_mode("完整"); pump(1)
    app.set_pipeline({"on": True, "steps": [{"key": "offset", "how": "超導平台（自動找）"}]})
    app.select_run_ids(ids[:2]); pump(4); app.features.select(D.NAME); pump(5); state("one")
    app.select_run_ids(ids); pump(7); state("three T")
    for k in range(4):
        app.plot(); pump(3); state(f"again {k}")
    app.select_run_ids(ids[2:10]); pump(6); state("two T")
    app.select_run_ids(ids[:12]); pump(6); state("two T b")
    app.select_run_ids(ids[2:]); pump(6); state("three T b")
    app.features.select(IT.NAME); pump(6); state("trace")
    for k in range(5):
        app.plot(); pump(2.5); state(f"trace {k}")
except Exception:
    traceback.print_exc()
os._exit(0)
