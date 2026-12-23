"""README 用的圖（v2.129.0）：全部用程式產生的合成資料，不含任何真實量測。

用法：python tools/readme_figs.py            → docs/images/analyses.png（六種分析的總覽）
介面截圖 docs/images/ui.png 另外用：python -m lta screenshot 資料夾 --size 1600x950（挑「2D_磁場_微分色圖」那張）
"""
from __future__ import annotations

import os
import sys
import warnings

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
OUT = os.path.join(ROOT, "docs", "images")
warnings.simplefilter("ignore")


def main():
    import matplotlib
    matplotlib.use("Agg")
    import numpy as np
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from lta import selftest as S
    from lta.core import registry as RG, tmpfiles as TMP
    from lta.core.measurement import Axis, Curve
    from lta.gui import theme as T
    T.apply_mpl_style()
    tmp = TMP.mkdtemp("lta_readme_")
    os.environ["LOCALAPPDATA"] = tmp                        # 範例資料庫、示意圖不寫進自己的資料夾
    from lta.gui import examples as EX
    reg = {a.name: a for lst in RG.load_analyses().values() for a in lst}
    rng = np.random.default_rng(4)

    class Info:
        exp_name = "demo"

    class It:
        def __init__(self, rid, label, color="C0", curve=None, mp=None):
            self.run_id, self.label, self.color, self.T, self.steps, self.info = rid, label, color, None, [], Info()
            self._c, self._m = curve, mp
            self.ds = type("D", (), dict(units={}, data={}, dependents=[], setpoints=[]))()

        def curve(self):
            return self._c

        def map2d(self):
            return self._m

    def xy(x, y, xu, yu):
        return Curve(Axis("y_field" if xu == "T" else "x", xu, np.asarray(x, float)), Axis("y", yu, np.asarray(y, float)), "current_bias")

    def own(name, items, **kw):
        fig = Figure(figsize=(6.4, 4.4), layout="constrained", facecolor="white")
        p = RG.defaults_for(reg[name])
        p.update(kw)
        reg[name].func(fig, items, p)
        path = os.path.join(tmp, f"{len(os.listdir(tmp))}.png")
        FigureCanvasAgg(fig)
        fig.savefig(path, dpi=130)
        return path

    def Rt(T_, Tc):
        return 100 * (1 + 0.02 * (T_ - 4)) / (1 + np.exp(-np.clip((T_ - Tc) / 0.04, -500, 500)))
    B = np.linspace(-1, 1, 401)
    hall = [It(k, f"V_BG = {v} V", f"C{k - 1}", xy(B, 6.24e18 / n * B + 20 * B ** 2 + rng.normal(0, 2, B.size), "T", "Ω"))
            for k, (v, n) in enumerate(((10, 0.8e16), (20, 1.6e16), (30, 2.4e16)), 1)]
    T1 = np.linspace(3, 5, 400)
    rt = [It(1, "R(T)", "C0", xy(np.r_[T1, T1[::-1]], np.r_[Rt(T1, 4.02), Rt(T1[::-1], 3.96)] + rng.normal(0, 0.4, 800), "K", "Ω"))]
    fr = [It(1, "run 1", "C0", mp=S._small_signal_map()[0])]
    from lta.analysis2d import _common as CM
    panels = [
        ("Fraunhofer：Ic(B)、ΔB、有效面積　(Ic vs B, sinc fit)", lambda: own("切換電流 Ic vs B（磁場）", fr, ic_method=CM.IC_METHODS[1], fraun=True, check=False)),
        ("超電流分布 J(x)　(Dynes–Fulton)", lambda: EX.render("超電流分布 J(x)（Dynes–Fulton）")[1]),
        ("雙閘極：電荷中性線　(dual-gate CNP line)", lambda: EX.render("雙閘極：電荷中性線的原點與斜率")[1]),
        ("霍爾：n、μ，帶 ± 誤差　(Hall)", lambda: own("霍爾 R_xy：載子濃度 n、遷移率 μ、量子霍爾 ν", hall)),
        ("降溫曲線：T_c、RRR、遲滯　(T_c)", lambda: own("降溫曲線 R(T)：T_c、RRR、升溫／降溫", rt)),
        ("TLM：接觸電阻、R_sheet　(contact resistance)", lambda: EX.render("TLM 接觸電阻（R 對間距 L）")[1]),
    ]
    fig = Figure(figsize=(15, 8.2), layout="constrained", facecolor="white")
    FigureCanvasAgg(fig)
    try:
        for ax, (title, fn) in zip(fig.subplots(2, 3).ravel(), panels):
            ax.imshow(matplotlib.image.imread(fn()))
            ax.set_title(title, fontsize=12)
            ax.axis("off")
        os.makedirs(OUT, exist_ok=True)
        fig.savefig(os.path.join(OUT, "analyses.png"), dpi=100, pil_kwargs={"optimize": True})
    finally:
        TMP.remove(tmp)
    print("✓ 寫好 docs/images/analyses.png")


if __name__ == "__main__":
    main()
