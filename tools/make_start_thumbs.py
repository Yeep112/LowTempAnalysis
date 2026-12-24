"""產生起始頁的四張小圖（assets/start_*.png）：用範例資料（合成的）畫，沒有任何真實資料。改了 gui/startpage.TILES 或範例資料才要重跑。

    python tools/make_start_thumbs.py
"""
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)


def main():
    import numpy as np
    from matplotlib import colormaps
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from PIL import Image
    from lta import selftest
    from lta.core import tmpfiles as TMP
    from lta.core.db import QDB
    from lta.gui import demo_extra, startpage as SP
    tmp = TMP.mkdtemp("lta_thumb_")
    try:
        path = os.path.join(tmp, "demo.db")
        selftest.make_db(path, extra=demo_extra.add_all)
        db = QDB(path)
        for t in SP.TILES:
            ids = SP.tile_runs(t, db.runs())
            fig = Figure(figsize=(3.8, 2.12), dpi=100, facecolor="white")
            FigureCanvasAgg(fig)
            ax = fig.add_axes([0.02, 0.03, 0.96, 0.94])
            its = selftest._items(db, ids)
            if t[0] in ("fraunhofer", "fan"):
                m = its[0].map2d()
                X, Y, Z = np.asarray(m.slow.values), np.asarray(m.fast.values), np.asarray(m.z.values)
                if t[0] == "fraunhofer":
                    R = np.gradient(Z, axis=1) / np.gradient(Y, axis=1)
                    ax.pcolormesh(X, Y, np.clip(R, 0, 420), cmap="magma", shading="gouraud", rasterized=True)
                else:
                    ax.pcolormesh(X, Y, np.log(np.abs(Z) + 1e-9), cmap="viridis", shading="gouraud", rasterized=True)
                ax.set_xlim(np.nanmin(X), np.nanmax(X))
                ax.set_ylim(np.nanmin(Y), np.nanmax(Y))
            else:
                cm = colormaps["plasma"]
                for k, it in enumerate(its):
                    c = it.curve()
                    x, y = np.asarray(c.x.values), np.asarray(c.y.values)
                    if t[0] == "iv_t":
                        ax.plot(x, y, lw=2, color=cm(0.85 * k / max(len(its) - 1, 1)))
                    else:
                        ax.plot(x, y, ".", ms=5, color="#2563eb", alpha=0.5)
                ax.margins(0.03, 0.08)
            ax.set_xticks([])
            ax.set_yticks([])
            for s in ax.spines.values():
                s.set_color("#cbd5e1")
            out = SP.image_path(t[0])
            fig.savefig(out)
            with Image.open(out) as im:
                im.convert("RGB").quantize(128).save(out, optimize=True)
            print(f"✓ {os.path.basename(out)}　{os.path.getsize(out) / 1024:.0f} KB")
    finally:
        TMP.remove(tmp)


if __name__ == "__main__":
    main()
