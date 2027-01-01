"""自己畫的一整套圖示（v2.141.0，使用者 2026-12-24「以藝術總監的角度…一眼覺得被專業的美術團隊打磨過」）。

以前用字型裡的符號（⚗ ∿ ϟ ▥）：粗細、大小、風格各不相同，換一台電腦還會變成別的樣子。
現在全部用同一支筆畫：24 × 24 的格子、同樣的線寬、圓頭；雙色 = 線條 ＋ 同色很淡的面。
分析功能的圖示就是那張圖的樣子（干涉瓣用真的 |sinc|、台階、Landau fan 的斜線…），看圖示就知道會得到什麼。

只用 Pillow（matplotlib 本來就需要）；畫好的圖有快取，介面縮放、換配色才重畫。外觀效果關掉 → 不用這些（回到文字符號）。
"""
from __future__ import annotations

import base64
import io
import math

from . import theme as T
from ..core.quiet import swallowed as _swallowed

GRID = 24
SS = 8                    # 放大幾倍畫再縮回來（邊緣才平順）
STROKE = 1.75
_CACHE: dict = {}
DRAW: dict = {}


class Pen:
    """在 24 × 24 的格子上畫。line 層 = 線條、tone 層 = 淡色的面。"""

    def __init__(self, px, stroke=STROKE):
        from PIL import Image, ImageDraw
        self.k = px * SS / GRID
        n = int(px * SS)
        self.line, self.tone = Image.new("L", (n, n), 0), Image.new("L", (n, n), 0)
        self.d, self.t = ImageDraw.Draw(self.line), ImageDraw.Draw(self.tone)
        self.w = max(stroke * self.k, SS * 1.1)               # 小尺寸時線也不會細到看不清楚

    def _p(self, pts):
        return [(x * self.k, y * self.k) for x, y in pts]

    def l(self, *xy, w=1.0, close=False):                     # noqa: E743
        """折線：l(x0, y0, x1, y1, …)。"""
        pts = self._p(list(zip(xy[::2], xy[1::2])))
        if close:
            pts.append(pts[0])
        ww = self.w * w
        self.d.line(pts, fill=255, width=max(int(round(ww)), 1), joint="curve")
        r = ww / 2
        for x, y in pts:
            self.d.ellipse((x - r, y - r, x + r, y + r), fill=255)
        return self

    def c(self, x, y, r, fill=False, w=1.0):
        """圓。"""
        k, h = self.k, self.w * w / 2
        box = lambda q: ((x * k - q), (y * k - q), (x * k + q), (y * k + q))      # noqa: E731
        self.d.ellipse(box(r * k + (0 if fill else h)), fill=255)
        if not fill:
            self.d.ellipse(box(max(r * k - h, 0)), fill=0)
        return self

    def r(self, x0, y0, x1, y1, rad=2.0, w=1.0, fill=False):
        """圓角框。"""
        k, h = self.k, self.w * w / 2
        self.d.rounded_rectangle((x0 * k - h, y0 * k - h, x1 * k + h, y1 * k + h), radius=rad * k + h, fill=255)
        if not fill:
            self.d.rounded_rectangle((x0 * k + h, y0 * k + h, x1 * k - h, y1 * k - h), radius=max(rad * k - h, 0), fill=0)
        return self

    def a(self, x, y, r, a0, a1, w=1.0):
        """弧（角度：0 = 右、順時針）。"""
        n = max(int(abs(a1 - a0) / 6), 4)
        pts = []
        for i in range(n + 1):
            t = math.radians(a0 + (a1 - a0) * i / n)
            pts += [x + r * math.cos(t), y + r * math.sin(t)]
        return self.l(*pts, w=w)

    def f(self, *xy):
        """淡色的面（多邊形）。"""
        self.t.polygon(self._p(list(zip(xy[::2], xy[1::2]))), fill=255)
        return self

    def fr(self, x0, y0, x1, y1, rad=0.0):
        k = self.k
        self.t.rounded_rectangle((x0 * k, y0 * k, x1 * k, y1 * k), radius=rad * k, fill=255)
        return self

    def fc(self, x, y, r):
        k = self.k
        self.t.ellipse(((x - r) * k, (y - r) * k, (x + r) * k, (y + r) * k), fill=255)
        return self

    def y(self, fn, x0=3.0, x1=21.0, n=60, base=None, w=1.0):
        """函數曲線 fn(x) → y（格子座標）；base 有給 → 曲線到 base 之間填淡色。"""
        xs = [x0 + (x1 - x0) * i / n for i in range(n + 1)]
        pts = [v for x in xs for v in (x, fn(x))]
        if base is not None:
            self.f(x0, base, *pts, x1, base)
        return self.l(*pts, w=w)

    def dots(self, *xy, r=1.25):
        for x, y in zip(xy[::2], xy[1::2]):
            self.c(x, y, r, fill=True)
        return self


def icon(*names):
    def deco(fn):
        for n in names:
            DRAW[n] = fn
        return fn
    return deco


def _sinc(u):
    return 1.0 if abs(u) < 1e-9 else abs(math.sin(math.pi * u) / (math.pi * u))


def _axes(p):
    p.l(3.5, 3.5, 3.5, 20.5, 20.5, 20.5, w=0.8)


# ---------------------------------------------------------------- 分析：1D
@icon("iv")
def _(p):
    p.f(3, 21, 8, 12, 16, 12, 21, 3, 21, 12, 3, 12)
    p.l(3, 21, 7.6, 12.6, 8.6, 12, 15.4, 12, 16.4, 11.4, 21, 3)


@icon("ddi")
def _(p):
    g = lambda x: 19 - 13 * (math.exp(-((x - 7.2) / 1.6) ** 2) + math.exp(-((x - 16.8) / 1.6) ** 2)) - (1.5 if x < 6 or x > 18 else 0)      # noqa: E731
    p.y(g, 2.8, 21.2, base=21)


@icon("lockin")
def _(p):
    p.f(3, 12, 7.5, 5, 12, 12, 16.5, 19, 21, 12)
    p.y(lambda x: 12 - 7.2 * math.sin((x - 3) / 18 * 2 * math.pi))
    p.l(3, 12, 21, 12, w=0.6)


@icon("fft")
def _(p):
    p.fr(5.4, 6, 8.2, 20).fr(10.6, 12, 13.4, 20).fr(15.8, 15.5, 18.6, 20)
    p.l(3, 20.4, 21, 20.4, w=0.8).l(6.8, 20, 6.8, 4).l(12, 20, 12, 11).l(17.2, 20, 17.2, 15)


@icon("hist")
def _(p):
    for x, y in ((4.4, 15.6), (8.2, 10), (12, 4.6), (15.8, 8.4), (19.6, 14.6)):      # 一根一根的長條
        p.l(x, y, x, 19.6, w=1.35)


@icon("hyst")
def _(p):
    p.f(3.5, 19, 8, 18.5, 11, 5.5, 20.5, 5, 16, 5.5, 14, 18.5, 3.5, 19)
    p.l(3.5, 19, 14, 18.5, 16, 5.5, 20.5, 5).l(8, 18.5, 10.6, 5.5, 16, 5.3)


@icon("mirror")
def _(p):
    p.l(12, 3.5, 12, 20.5, w=0.7)
    p.l(12, 18.5, 16, 18, 16.6, 12.5, 21, 4.5).l(12, 18.5, 8, 18, 7.4, 12.5, 3, 4.5, w=0.8)


@icon("bg")
def _(p):
    p.f(3, 19, 21, 7, 21, 20.5, 3, 20.5)
    p.y(lambda x: 19 - (x - 3) * 0.667 - 3.2 * math.sin((x - 3) * 1.05), n=80)
    for k in range(4):
        p.l(3 + 4.8 * k, 19.6 - 3.2 * k, 5.6 + 4.8 * k, 17.9 - 3.2 * k, w=0.6)


@icon("lin")
def _(p):
    p.l(3, 21, 9, 13, 15, 11, 21, 3)
    p.dots(3, 21, 9, 13, 15, 11, 21, 3, r=1.7)


@icon("mar")
def _(p):
    p.f(3, 5, 6.2, 9, 7.6, 7.5, 9.8, 13, 12, 19.5, 14.2, 13, 16.4, 7.5, 17.8, 9, 21, 5, 21, 20.6, 3, 20.6)
    p.l(3, 5, 6.2, 9, 7.6, 7.2, 9.6, 13, 10.6, 12, 12, 19.5, 13.4, 12, 14.4, 13, 16.4, 7.2, 17.8, 9, 21, 5)


@icon("steps")
def _(p):
    p.f(3, 20, 8.4, 20, 8.4, 14, 14.4, 14, 14.4, 7, 21, 7, 21, 20.6, 3, 20.6)
    p.l(3, 19.5, 8.4, 19.5, 8.4, 13.5, 14.4, 13.5, 14.4, 6.5, 21, 6.5)
    p.c(8.4, 13.5, 1.9, fill=True).c(14.4, 6.5, 1.9, fill=True)


@icon("ict")
def _(p):
    g = lambda x: 20 - 14.5 * math.sqrt(max(1 - ((x - 3.6) / 16.4) ** 2.6, 0))          # noqa: E731
    p.y(g, 3.6, 20, base=20.4)
    p.dots(6, g(6), 11, g(11), 15.4, g(15.4), 18.6, g(18.6), r=1.6)


@icon("fwhm")
def _(p):
    g = lambda x: 19.5 - 14.5 / (1 + ((x - 12) / 3.4) ** 2)          # noqa: E731
    p.y(g, 3, 21, base=20.4)
    p.l(4.6, 12.3, 8.6, 12.3).l(15.4, 12.3, 19.4, 12.3)
    p.dots(8.6, 12.3, 15.4, 12.3, r=1.6)


@icon("res")
def _(p):
    p.l(2.8, 12, 5.6, 12, 7, 6.8, 9.6, 17.2, 12.2, 6.8, 14.8, 17.2, 17.2, 6.8, 18.6, 12, 21.2, 12)


@icon("iexc")
def _(p):
    p.f(6, 20.4, 13, 13.5, 20.5, 4, 20.5, 9.5, 9, 20.4)
    p.l(3.2, 20.4, 9.4, 20.4, 11, 15.4, 20.5, 4)
    p.l(9.4, 20.4, 12.2, 17.5, w=0.6).l(14.6, 14.9, 17, 12.4, w=0.6).l(19, 10.4, 20.8, 8.4, w=0.6)


@icon("tc")
def _(p):
    g = lambda x: 19.5 - 12.6 / (1 + math.exp(-(x - 10.5) / 0.75)) - max(x - 13, 0) * 0.22          # noqa: E731
    p.y(g, 3, 21, n=90, base=20.8)


@icon("fet")
def _(p):
    p.y(lambda x: 19.6 if x < 9 else 19.6 - 1.15 * (x - 9) ** 1.12, 3, 20.6, base=20.8)
    p.l(9, 3.6, 9, 6.2, w=0.6).l(9, 9, 9, 11.6, w=0.6).l(9, 14.4, 9, 17, w=0.6)


@icon("tlm")
def _(p):
    for x0, x1 in ((2.6, 5), (6.8, 9.2), (12.4, 14.8), (19, 21.4)):
        p.fr(x0, 5, x1, 19, 0.6)
        p.r(x0, 5, x1, 19, 0.6, w=0.8)


@icon("hall")
def _(p):
    p.fr(3, 9.6, 21, 14.4)
    p.l(3, 9.6, 7.2, 9.6, 7.2, 4.4, 9.8, 4.4, 9.8, 9.6, 14.2, 9.6, 14.2, 4.4, 16.8, 4.4, 16.8, 9.6, 21, 9.6, 21, 14.4,
        16.8, 14.4, 16.8, 19.6, 14.2, 19.6, 14.2, 14.4, 9.8, 14.4, 9.8, 19.6, 7.2, 19.6, 7.2, 14.4, 3, 14.4, close=True, w=0.85)


# ---------------------------------------------------------------- 分析：2D
@icon("cmap")
def _(p):
    p.r(3.4, 3.4, 20.6, 20.6, 2.2)
    p.f(4, 20, 12, 4, 20, 20)
    p.l(12, 3.6, 12, 20.4, w=0.7)


@icon("waterfall")
def _(p):
    for k in range(3):
        o = 5.4 * k
        p.y(lambda x, o=o: 9.6 + o - 5 * math.exp(-((x - 12 - o * 0.35) / 2.3) ** 2), 3, 21, base=9.6 + o if k == 0 else None, w=0.9)


@icon("stack")
def _(p):
    for k in range(3):
        o = 6 * k
        p.l(3.2, 9 + o, 9, 6.6 + o, 15, 6.4 + o, 20.8, 3.6 + o, w=0.95)
    p.f(3.2, 9, 9, 6.6, 15, 6.4, 20.8, 3.6, 20.8, 9.6, 15, 12.4, 9, 12.6, 3.2, 15)


@icon("cross")
def _(p):
    p.f(3, 18, 9, 16, 13, 7, 21, 5, 21, 9.5, 15, 11, 11, 20, 3, 21)
    p.l(3, 18, 9, 16, 13, 7, 21, 5).l(3, 21, 11, 20, 15, 11, 21, 9.5)


@icon("lobes")
def _(p):
    p.y(lambda x: 20 - 15.6 * _sinc((x - 12) / 3.35), 2.4, 21.6, n=150, base=20.6)


@icon("edge")
def _(p):
    up = lambda x: 12 - 8.4 * _sinc((x - 12) / 3.6)         # noqa: E731
    dn = lambda x: 12 + 8.4 * _sinc((x - 12) / 3.6)         # noqa: E731
    p.y(up, 2.6, 21.4, n=120, base=12).y(dn, 2.6, 21.4, n=120, base=12)


@icon("domes")
def _(p):
    a = lambda x: 19 - 13.5 * math.exp(-((x - 8.6) / 4.6) ** 2)          # noqa: E731
    b = lambda x: 19 - 13.5 * math.exp(-((x - 15.4) / 4.6) ** 2)         # noqa: E731
    p.y(b, 2.6, 21.4, n=90, base=19, w=0.8).y(a, 2.6, 21.4, n=90)
    p.l(2.6, 20.6, 21.4, 20.6, w=0.7)


@icon("overbulk")
def _(p):
    """圓頂比兩條橫線（bulk）高。"""
    p.y(lambda x: 19 - 15 * math.exp(-((x - 12) / 4.4) ** 2), 2.6, 21.4, n=90, base=19)
    p.l(2.6, 10.6, 7.4, 10.6, w=1.0).l(16.6, 10.6, 21.4, 10.6, w=1.0)
    p.l(2.6, 20.6, 21.4, 20.6, w=0.7)


@icon("diode")
def _(p):
    """ΔI 對磁場：左邊正、右邊負。"""
    p.y(lambda x: 12 - 8.2 * math.sin((12 - x) / 9.4 * math.pi) * 0.95, 2.6, 21.4, n=90, base=12)
    p.l(2.6, 12, 21.4, 12, w=0.7).l(12, 4.5, 12, 19.5, w=0.7)


@icon("again")
def _(p):
    """一次一次的點，平均線和 0 差一點。"""
    p.dots(4.4, 9.4, 7.6, 6.2, 10.8, 10.2, 14, 7.0, 17.2, 9.6, 20.2, 6.6, r=1.35)
    p.l(2.6, 8.2, 21.4, 8.2, w=1.2).l(2.6, 17.4, 21.4, 17.4, w=0.7)


@icon("square")
def _(p):
    """上面電流一正一負、下面電阻一下 0 一下有。"""
    p.l(2.6, 4, 7.3, 4, 7.3, 10.4, 12, 10.4, 12, 4, 16.7, 4, 16.7, 10.4, 21.4, 10.4, w=1.2)
    p.l(2.6, 20, 7.3, 20, 7.3, 14, 12, 14, 12, 20, 16.7, 20, 16.7, 14, 21.4, 14, w=1.2)


@icon("diodeiv")
def _(p):
    """往外掃在不一樣的電流跳上去（粗）、往回走的在裡面（細），負的在左下。"""
    p.l(12, 12, 18, 12, 18, 5.6, 21.4, 3.2, w=1.7)
    p.l(12, 12, 4.4, 12, 4.4, 19.4, 2.6, 20.8, w=1.7)
    p.l(18, 5.6, 15, 8.2, 14.4, 12, w=0.8)
    p.l(4.4, 19.4, 9, 15.8, 9.6, 12, w=0.8)


@icon("pairb")
def _(p):
    """正、負的 Ic 對磁場：左邊一條高、右邊換另一條高，在中心交叉。"""
    p.y(lambda x: 11.5 + 5.6 * math.sin((x - 12) / 9.4 * math.pi) * 0.95, 2.6, 21.4, n=70, w=1.5)
    p.y(lambda x: 11.5 - 5.6 * math.sin((x - 12) / 9.4 * math.pi) * 0.95, 2.6, 21.4, n=70, w=0.9)
    p.l(2.6, 20.6, 21.4, 20.6, w=0.7)


@icon("lobes2")
def _(p):
    p.y(lambda x: 13 - 9.4 * _sinc((x - 12) / 3.4), 2.6, 21.4, n=120, base=13, w=0.9)
    p.y(lambda x: 20.6 - 6.2 * _sinc((x - 12) / 2.6), 2.6, 21.4, n=120, w=0.9)


@icon("jx")
def _(p):
    p.f(5, 20, 5, 7, 8, 9.5, 16, 9.5, 19, 7, 19, 20)
    p.l(2.6, 20, 5, 20, 5, 6.4, 8.4, 9.4, 15.6, 9.4, 19, 6.4, 19, 20, 21.4, 20)


@icon("dirs")
def _(p):
    p.f(2.8, 17, 9, 12.6, 21.2, 12.6, 15, 17)
    p.l(2.8, 17, 9, 12.6, 21.2, 12.6, 15, 17, close=True, w=0.8)
    p.l(12, 14.6, 12, 3.4).l(9.4, 6, 12, 3.4, 14.6, 6)


@icon("icvg")
def _(p):
    p.y(lambda x: 18.6 - 0.15 * (x - 12) ** 2, 3, 21, base=20.8)
    p.dots(6, 13.2, 12, 18.6, 18, 13.2, r=1.6)


@icon("rvg")
def _(p):
    p.y(lambda x: 19.6 - 14.6 / (1 + ((x - 12) / 2.5) ** 2), 3, 21, n=80, base=20.8)


@icon("dual")
def _(p):
    p.f(3.4, 20.6, 20.6, 3.4, 20.6, 9, 9, 20.6)
    p.r(3.4, 3.4, 20.6, 20.6, 2.2).l(4.4, 19.6, 19.6, 4.4)


@icon("neutral")
def _(p):
    _axes(p)
    p.l(6, 6, 18.6, 17.6).dots(9, 8.8, 12.4, 11.9, 15.8, 15, r=1.6)


@icon("fan")
def _(p):
    p.f(12, 20.4, 3.4, 4.4, 9.2, 3.4)
    p.f(12, 20.4, 14.8, 3.4, 20.6, 4.4)
    for x in (3.4, 9.2, 14.8, 20.6):
        p.l(12, 20.4, x, 4.4 if x in (3.4, 20.6) else 3.4, w=0.9)


# ---------------------------------------------------------------- 圖的種類、量測方式
@icon("p4")
def _(p):
    p.fr(2.8, 10, 21.2, 14, 1)
    p.l(2.8, 12, 21.2, 12)
    p.dots(4, 12, 9.4, 12, 14.6, 12, 20, 12, r=2.1)
    p.l(9.4, 10, 9.4, 5.4, 14.6, 5.4, 14.6, 10, w=0.75)


@icon("p2")
def _(p):
    p.fr(4, 10, 20, 14, 1)
    p.l(4, 12, 20, 12).dots(5.4, 12, 18.6, 12, r=2.4)


@icon("curve")
def _(p):
    _axes(p)
    p.l(6.4, 17, 10.6, 12.6, 14.6, 12, 20, 5)


@icon("field")
def _(p):
    p.fc(12, 12, 8.6).c(12, 12, 8.6)
    p.l(8.8, 8.8, 15.2, 15.2).l(15.2, 8.8, 8.8, 15.2)


@icon("gate")
def _(p):
    p.fr(3, 12.4, 21, 16, 0.8)
    p.l(5.6, 8.6, 18.4, 8.6).l(12, 8.4, 12, 3.4).r(3, 12.4, 21, 16, 0.8, w=0.8).l(5, 20.4, 19, 20.4, w=0.7)


@icon("dualgate")
def _(p):
    p.fr(3, 10, 21, 14, 0.8)
    p.r(3, 10, 21, 14, 0.8, w=0.8)
    p.l(6, 6.4, 18, 6.4).l(12, 6.2, 12, 2.8).l(6, 17.6, 18, 17.6).l(12, 17.8, 12, 21.2)


@icon("other")
def _(p):
    p.r(3.4, 3.4, 20.6, 20.6, 2.2)
    p.dots(8, 12, 12, 12, 16, 12, r=1.4)


# ---------------------------------------------------------------- 介面
@icon("search")
def _(p):
    p.fc(10.4, 10.4, 6.4).c(10.4, 10.4, 6.4).l(15.2, 15.2, 20.6, 20.6)


@icon("open")
def _(p):
    p.f(3.4, 19.6, 6, 10.4, 21.4, 10.4, 18.8, 19.6)
    p.l(3.4, 19.6, 3.4, 5, 9, 5, 11, 7.4, 18.6, 7.4, 18.6, 10.4).l(3.4, 19.6, 6, 10.4, 21.4, 10.4, 18.8, 19.6, close=True)


@icon("tools", "sliders")
def _(p):
    for y, x in ((6, 15.4), (12, 8.4), (18, 13)):
        p.l(3.4, y, 20.6, y, w=0.8).c(x, y, 2.5, fill=True)


@icon("help")
def _(p):
    p.fc(12, 12, 8.8).c(12, 12, 8.8)
    p.a(12, 9.6, 2.7, 190, 395, w=1).l(13.4, 12, 12, 13.6, 12, 14.4).c(12, 17.2, 0.9, fill=True)


@icon("settings")
def _(p):
    p.fc(12, 12, 6.4).c(12, 12, 6.2).c(12, 12, 2.2)
    for k in range(8):
        t = math.radians(45 * k)
        p.l(12 + 7.4 * math.cos(t), 12 + 7.4 * math.sin(t), 12 + 9.2 * math.cos(t), 12 + 9.2 * math.sin(t), w=1.5)


@icon("refresh")
def _(p):
    p.a(12, 12, 7.8, -30, 255).l(20.2, 3.4, 19.2, 8.6, 14, 7.8)


@icon("mode")
def _(p):
    p.fr(3, 7, 21, 17, 5).r(3, 7, 21, 17, 5).c(16, 12, 2.6, fill=True)


@icon("process")
def _(p):
    p.l(2.6, 9.4, 4.4, 4.4, 6.2, 11, 8, 5.2, 9.8, 9.4, w=0.85)
    p.f(3, 20.6, 10, 18.6, 15, 12.4, 21.2, 11.4, 21.2, 20.6)
    p.y(lambda x: 19.4 - 8 / (1 + math.exp(-(x - 13) / 1.9)), 3, 21.2)
    p.l(16.4, 3, 16.4, 7.4, w=0.85).l(14.2, 5.2, 18.6, 5.2, w=0.85)


@icon("eraser")
def _(p):
    p.f(8.4, 9.4, 14.4, 15.4, 10.2, 19.6, 7, 19.6, 3.4, 16, 3.4, 14.4)
    p.l(13.6, 4.2, 19.6, 10.2, 10.2, 19.6, 7, 19.6, 3.4, 16, 3.4, 14.4, close=True).l(8.4, 9.4, 14.4, 15.4).l(12, 19.8, 20.6, 19.8, w=0.8)


@icon("export")
def _(p):
    p.f(4, 13.4, 20, 13.4, 20, 20.4, 4, 20.4)
    p.l(4, 13.4, 4, 20.4, 20, 20.4, 20, 13.4).l(12, 15.4, 12, 3.6).l(7.6, 8, 12, 3.6, 16.4, 8)


@icon("compare")
def _(p):
    p.fr(3.4, 5, 11, 19, 1.6).r(3.4, 5, 11, 19, 1.6).r(13.4, 5, 21, 19, 1.6)


@icon("view", "eye")
def _(p):
    p.f(2.4, 12, 7, 7, 12, 5.4, 17, 7, 21.6, 12, 17, 17, 12, 18.6, 7, 17)
    p.l(2.4, 12, 5.4, 8.4, 8.6, 6.2, 12, 5.4, 15.4, 6.2, 18.6, 8.4, 21.6, 12, 18.6, 15.6, 15.4, 17.8, 12, 18.6, 8.6, 17.8, 5.4, 15.6, close=True)
    p.c(12, 12, 3)


@icon("copy")
def _(p):
    p.fr(8.6, 8.6, 20.4, 20.4, 2).r(8.6, 8.6, 20.4, 20.4, 2).l(5.6, 15.2, 3.6, 15.2, 3.6, 3.6, 15.2, 3.6, 15.2, 5.6)


@icon("save")
def _(p):
    p.f(4, 15.4, 20, 15.4, 20, 20.4, 4, 20.4)
    p.l(12, 3.4, 12, 15).l(7.4, 10.6, 12, 15.2, 16.6, 10.6).l(4, 16, 4, 20.4, 20, 20.4, 20, 16)


@icon("table")
def _(p):
    p.fr(3.4, 4.4, 20.6, 9.4, 1.6).r(3.4, 4.4, 20.6, 19.6, 2).l(3.4, 9.4, 20.6, 9.4, w=0.8).l(3.4, 14.5, 20.6, 14.5, w=0.8).l(10, 9.4, 10, 19.6, w=0.8)


@icon("popout")
def _(p):
    p.fr(3.4, 7.4, 16.6, 20.6, 2).l(11, 5.4, 5.4, 5.4, 3.4, 7.4, 3.4, 18.6, 5.4, 20.6, 16.6, 20.6, 18.6, 18.6, 18.6, 13)
    p.l(11.4, 12.6, 20.6, 3.4).l(14.6, 3.4, 20.6, 3.4, 20.6, 9.4)


@icon("home")
def _(p):
    p.f(5.4, 11, 12, 4.4, 18.6, 11, 18.6, 20, 5.4, 20).l(3.2, 12, 12, 3.6, 20.8, 12).l(5.6, 10.4, 5.6, 20, 18.4, 20, 18.4, 10.4)


@icon("back")
def _(p):
    p.l(19.6, 12, 4.6, 12).l(10.4, 6, 4.4, 12, 10.4, 18)


@icon("pan")
def _(p):
    p.l(12, 3.4, 12, 20.6).l(3.4, 12, 20.6, 12)
    p.l(9.2, 6, 12, 3.2, 14.8, 6).l(9.2, 18, 12, 20.8, 14.8, 18).l(6, 9.2, 3.2, 12, 6, 14.8).l(18, 9.2, 20.8, 12, 18, 14.8)


@icon("forward")
def _(p):
    p.l(4.4, 12, 19.4, 12).l(13.6, 6, 19.6, 12, 13.6, 18)


@icon("pan")
def _(p):
    p.l(12, 3.4, 12, 20.6).l(3.4, 12, 20.6, 12)
    for a, b, c, d, e, f in ((9.4, 6, 12, 3.4, 14.6, 6), (9.4, 18, 12, 20.6, 14.6, 18), (6, 9.4, 3.4, 12, 6, 14.6), (18, 9.4, 20.6, 12, 18, 14.6)):
        p.l(a, b, c, d, e, f)


@icon("zoom")
def _(p):
    p.fc(10.4, 10.4, 6.4).c(10.4, 10.4, 6.4).l(15.2, 15.2, 20.6, 20.6).l(7.6, 10.4, 13.2, 10.4, w=0.85).l(10.4, 7.6, 10.4, 13.2, w=0.85)


@icon("focus")
def _(p):
    p.fr(7.4, 7.4, 16.6, 16.6, 1)
    for x, y, sx, sy in ((3.6, 3.6, 1, 1), (20.4, 3.6, -1, 1), (3.6, 20.4, 1, -1), (20.4, 20.4, -1, -1)):
        p.l(x + 5.4 * sx, y, x, y, x, y + 5.4 * sy)


@icon("star")
def _(p):
    pts = []
    for k in range(10):
        r = 9 if k % 2 == 0 else 4
        t = math.radians(-90 + 36 * k)
        pts += [12 + r * math.cos(t), 12.6 + r * math.sin(t)]
    p.f(*pts).l(*pts, close=True)


@icon("close")
def _(p):
    p.l(6, 6, 18, 18).l(18, 6, 6, 18)


@icon("calendar")
def _(p):
    p.fr(3.6, 5, 20.4, 10, 1.6).r(3.6, 5, 20.4, 20.4, 2).l(3.6, 10, 20.4, 10, w=0.8).l(8, 2.8, 8, 6.6).l(16, 2.8, 16, 6.6).dots(8, 14.6, 12, 14.6, r=1.2)


@icon("tag")
def _(p):
    p.f(3.6, 3.6, 12, 3.6, 20.6, 12.4, 12.4, 20.6, 3.6, 12).l(3.6, 3.6, 12, 3.6, 20.6, 12.4, 12.4, 20.6, 3.6, 12, close=True).c(8, 8, 1.2, fill=True)


@icon("list", "data")
def _(p):
    p.fr(3.4, 9.6, 20.6, 14.4, 1.2)
    for y in (5.6, 12, 18.4):
        p.c(4.8, y, 1.2, fill=True).l(9, y, 20.4, y)


@icon("play")
def _(p):
    p.f(7, 4.4, 19.4, 12, 7, 19.6).l(7, 4.4, 19.4, 12, 7, 19.6, close=True)


@icon("doc")
def _(p):
    p.f(5, 3.4, 14, 3.4, 19, 8.4, 19, 20.6, 5, 20.6).l(14, 3.4, 5, 3.4, 5, 20.6, 19, 20.6, 19, 8.4, 14, 3.4, 14, 8.4, 19, 8.4).l(8.6, 13, 15.4, 13, w=0.8).l(8.6, 16.6, 13, 16.6, w=0.8)


@icon("note")
def _(p):
    p.f(4, 20, 5, 15.4, 16, 4.4, 19.6, 8, 8.6, 19).l(4, 20, 5, 15.4, 16.2, 4.2, 19.8, 7.8, 8.6, 19, close=True).l(13.6, 6.8, 17.2, 10.4, w=0.8)


@icon("pin")
def _(p):
    p.fc(12, 9.6, 6.2).a(12, 9.6, 6.4, 150, 390).l(6.5, 12.9, 12, 21, 17.5, 12.9).c(12, 9.6, 2, fill=True)


@icon("history")
def _(p):
    p.fc(12.4, 12, 8).a(12.4, 12, 8.2, -160, 130).l(3.4, 4.6, 4.6, 8.8, 8.8, 8).l(12.4, 7.4, 12.4, 12.4, 15.8, 14.4)


@icon("trend")
def _(p):
    _axes(p)
    p.f(6.4, 20, 6.4, 16.6, 11, 12.4, 14.4, 14, 20, 6.6, 20, 20).l(6.4, 16.6, 11, 12.4, 14.4, 14, 20, 6.6).l(15.6, 6.2, 20.2, 6.2, 20.2, 10.8)


@icon("template")
def _(p):
    p.fr(3.4, 3.4, 20.6, 8.6, 1.6).r(3.4, 3.4, 20.6, 8.6, 1.6).r(3.4, 12, 10, 20.6, 1.6).r(13.4, 12, 20.6, 20.6, 1.6)


@icon("thermo")
def _(p):
    p.fc(10.4, 17, 3.6).l(8, 14.4, 8, 5.6).l(12.8, 14.4, 12.8, 5.6).a(10.4, 5.6, 2.4, 180, 360).a(10.4, 17, 3.8, -50, 230).c(10.4, 17, 1.6, fill=True).l(10.4, 16.6, 10.4, 9.4, w=0.8)
    p.l(16.4, 6, 20, 6, w=0.8).l(16.4, 10, 18.6, 10, w=0.8).l(16.4, 14, 20, 14, w=0.8)


@icon("sample")
def _(p):
    p.f(3, 14.6, 12, 10, 21, 14.6, 12, 19.4).l(3, 9.4, 12, 4.6, 21, 9.4, 12, 14.2, close=True).l(3, 14.4, 12, 19.2, 21, 14.4)


@icon("basket", "slides")
def _(p):
    p.fr(3, 4.4, 21, 15.6, 1.6).r(3, 4.4, 21, 15.6, 1.6).l(12, 15.6, 12, 20.4).l(8, 20.4, 16, 20.4).l(7, 12, 10, 9, 13, 11, 17, 7.4, w=0.85)


@icon("paper")
def _(p):
    p.r(4.4, 3.4, 19.6, 20.6, 1.8).fr(7.4, 6.4, 16.6, 12.4, 0.6).l(7.6, 15, 16.4, 15, w=0.75).l(7.6, 17.8, 13.4, 17.8, w=0.75)


@icon("web")
def _(p):
    p.fc(12, 12, 8.8).c(12, 12, 8.8).l(3.4, 12, 20.6, 12, w=0.75)
    p.l(*[v for i in range(25) for v in (12 + 3.9 * math.sin(math.pi * i / 24), 3.2 + 17.6 * i / 24)], w=0.75)
    p.l(*[v for i in range(25) for v in (12 - 3.9 * math.sin(math.pi * i / 24), 3.2 + 17.6 * i / 24)], w=0.75)


@icon("code")
def _(p):
    p.l(8, 6.4, 2.8, 12, 8, 17.6).l(16, 6.4, 21.2, 12, 16, 17.6).l(13.8, 4.4, 10.2, 19.6)


@icon("library")
def _(p):
    p.fr(3.6, 4, 8, 20).r(3.6, 4, 8, 20, 0.8).r(8, 4, 12.4, 20, 0.8).l(14, 5.4, 17.6, 4.2, 21.2, 19, 17.6, 20, close=True)


@icon("moon")
def _(p):
    pts = []
    for i in range(33):
        t = math.radians(-60 + 300 * i / 32)
        pts.append((12 + 8.6 * math.cos(t + 0.35), 12 + 8.6 * math.sin(t + 0.35)))
    flat = [v for q in pts[3:26] for v in q]
    x0, y0, x1, y1 = flat[0], flat[1], flat[-2], flat[-1]
    back = [(x1 + (x0 - x1) * i / 16 - 3.4 * math.sin(math.pi * i / 16) * 0.9, y1 + (y0 - y1) * i / 16 + 3.4 * math.sin(math.pi * i / 16) * 0.9) for i in range(17)]
    flat += [v for q in back for v in q]
    p.f(*flat).l(*flat, close=True)


@icon("sidebar")
def _(p):
    p.fr(14.6, 4.4, 20.6, 19.6, 1.6).r(3.4, 4.4, 20.6, 19.6, 2).l(14.6, 4.4, 14.6, 19.6, w=0.85)


@icon("info")
def _(p):
    p.fc(12, 12, 8.8).c(12, 12, 8.8).c(12, 7.8, 1.1, fill=True).l(12, 11.4, 12, 16.6)


@icon("label")
def _(p):
    p.l(3, 19, 8.4, 5, 13.8, 19).l(5, 14.4, 11.8, 14.4, w=0.85).c(18, 15.4, 3).l(21, 12, 21, 19)


@icon("cut")
def _(p):
    p.fc(6.4, 17.4, 2.8).fc(6.4, 6.6, 2.8).c(6.4, 6.6, 2.8).c(6.4, 17.4, 2.8).l(8.8, 8.4, 20.6, 17.6).l(8.8, 15.6, 20.6, 6.4)


@icon("colorbar")
def _(p):
    p.fr(4, 12, 11, 20.6, 1).r(4, 3.4, 11, 20.6, 1.8).l(14.4, 5.4, 20, 5.4, w=0.85).l(14.4, 12, 18, 12, w=0.85).l(14.4, 18.6, 20, 18.6, w=0.85)


@icon("grid")
def _(p):
    p.fr(3.4, 3.4, 10.8, 10.8, 1.4).r(3.4, 3.4, 10.8, 10.8, 1.4).r(13.2, 3.4, 20.6, 10.8, 1.4).r(3.4, 13.2, 10.8, 20.6, 1.4).r(13.2, 13.2, 20.6, 20.6, 1.4)


@icon("sheet")
def _(p):
    """拼圖：大小不一樣的幾格，其中一格裡面還有小圖。"""
    p.fr(10.4, 3.4, 20.6, 14.2, 1.4).r(3.4, 3.4, 8, 8.4, 1.2).r(3.4, 11, 8, 14.2, 1.2).r(10.4, 3.4, 20.6, 14.2, 1.4).r(3.4, 16.8, 20.6, 20.6, 1.2).r(15.2, 5.8, 18.4, 8.6, 0.6, w=0.85)


@icon("palette")
def _(p):
    p.fc(12, 12, 8.6).a(12, 12, 8.8, 50, 372).l(20.6, 13.8, 19, 15, 15.4, 14.8, 14.4, 16.6, 15.6, 18.6, 15.4, 20)
    p.dots(8, 9.4, 12, 7, 16.2, 9.6, 7.4, 14, r=1.35)


@icon("measure")
def _(p):
    p.fc(12, 13.4, 8).a(12, 14, 8.8, 180, 360).l(3.2, 14, 3.2, 17.4, 20.8, 17.4, 20.8, 14).l(12, 14, 16, 8.6).c(12, 14, 1.5, fill=True)


@icon("send")
def _(p):
    p.f(3, 11, 21, 3.6, 14, 20.6, 11, 13.4).l(3, 11, 21, 3.6, 14, 20.6, 11, 13.4, close=True).l(11, 13.4, 21, 3.6, w=0.8)


@icon("expand")
def _(p):
    p.l(6, 5, 13, 12, 6, 19).l(12.4, 5, 19.4, 12, 12.4, 19)


@icon("bulb")
def _(p):
    p.fc(12, 9.6, 6).a(12, 9.6, 6.2, 125, 415).l(8.6, 14.8, 8.6, 17.4, 15.4, 17.4, 15.4, 14.8).l(10, 20.6, 14, 20.6)


# ---------------------------------------------------------------- 取圖
def mask(name, px):
    """(線條, 淡色面) 兩張灰階遮罩。"""
    key = ("mask", name, px)
    got = _CACHE.get(key)
    if got is None:
        from PIL import Image
        p = Pen(px)
        DRAW[name](p)
        got = _CACHE[key] = tuple(m.resize((px, px), Image.LANCZOS) for m in (p.line, p.tone))
    return got


def _rgb(c):
    c = str(c).lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4)) if len(c) == 6 else (0, 0, 0)


def pil(name, px, color, tone=None, alpha=0.20):
    """上色好的 RGBA 圖。tone：面的顏色（None = 和線同色）。"""
    from PIL import Image
    line, area = mask(name, px)
    im = Image.new("RGBA", (px, px), _rgb(color) + (0,))
    if alpha:
        a = area.point(lambda v: int(v * alpha))
        im = Image.composite(Image.merge("RGBA", (*[Image.new("L", (px, px), v) for v in _rgb(tone or color)], a)), im, a.point(lambda v: 255 if v else 0))
    top = Image.new("RGBA", (px, px), _rgb(color) + (255,))
    top.putalpha(line)
    return Image.alpha_composite(im, top)


def cached(master, key):
    """這個視窗程式已經做過的圖（沒有 → None）。先問這個再畫。"""
    return _CACHE.get((getattr(master, "tk", None), key))


def photo(master, im, key=None):
    """PIL → tk.PhotoImage（用 PNG 資料，不需要 ImageTk）。"""
    import tkinter as tk
    if key is not None:                                     # 用 tkapp 本身當鍵：每個視窗程式各自一份，位址不會重複用到
        key = (getattr(master, "tk", None), key)
        if key in _CACHE:
            return _CACHE[key]
    buf = io.BytesIO()
    im.save(buf, "PNG", compress_level=1)
    img = tk.PhotoImage(master=master, data=base64.b64encode(buf.getvalue()))
    if key is not None:
        _CACHE[key] = img                                   # 不清：元件還在用的圖被丟掉會變成空白（種類有限，不會一直長）
    return img


def image(master, name, size=16, color=None, tone=None, alpha=0.24):
    """畫面上用的圖示；沒有這個名字、畫不出來 → None（用原本的文字符號）。size 是設計尺寸，會照介面大小縮放。"""
    if name not in DRAW:
        return None
    px, color = max(T.px(size), 10), color or T.TEXT
    key = ("icon", name, px, color, tone, alpha)
    try:
        return cached(master, key) or photo(master, pil(name, px, color, tone, alpha), key)
    except Exception:
        _swallowed()
        return None


def on():
    """現在用自己畫的圖示嗎（外觀效果、單色圖示都開著；自我測試照原本的文字）。"""
    from . import monoicons as MI
    return bool(MI.DRAWN["on"])


def badge(master, name, box=34, size=22, color="#000000", fill="#ffffff", back="#ffffff", r=9):
    """圖示放在一塊圓角底上（圖的標題旁邊、起始頁）。"""
    if name not in DRAW:
        return None
    from . import skin
    n, s = max(T.px(box), 12), max(T.px(size), 10)
    got = cached(master, ("badge", name, box, size, color, fill, back, r, T.PX))
    if got is not None:
        return got
    try:
        im = skin.plate(box, box, r, fill, back).convert("RGBA").resize((n, n))
        ic = pil(name, s, color, None, 0.22)
        im.alpha_composite(ic, ((n - s) // 2, (n - s) // 2))
        return photo(master, im.convert("RGB"), ("badge", name, box, size, color, fill, back, r, T.PX))
    except Exception:
        _swallowed()
        return None


def lead(label, name, glyph, text="", size=14, color=None):
    """標籤前面放一個小圖示（搜尋框旁邊的放大鏡…）；關掉自己畫的圖示 → 照舊用字型的符號。"""
    img = image(label, name, size, color or T.MUTED) if on() else None
    label._lta_img = img
    if img is None:
        label.configure(text=f"{glyph} {text}".strip())
    else:
        label.configure(image=img, text=(" " + text) if text else "", compound="left" if text else "none")
    return label


def put(label, name, text, **kw):
    """標籤上放圖示；沒有自己畫的（或關掉了）→ 放文字符號。image / badge 的參數用 kw 給。"""
    img = None
    if on() and name:
        img = badge(label, name, **kw) if "fill" in kw else image(label, name, **kw)
    label._lta_img = img
    label.configure(image=img if img is not None else "", text="" if img is not None else text)
    return img is not None


# 分析功能（功能名稱的開頭）→ 圖示；順序有關係（先比到的先用）
FEATURE = {
    "1D": [("IV 曲線", "iv"), ("曲線 + 二次", "ddi"), ("曲線（", "iv"), ("曲線 + 微分", "ddi"), ("微分 dV/dI 對 V", "mar"), ("微分 dV/dI", "ddi"),
           ("lock-in", "lockin"), ("FFT", "fft"), ("直方圖", "hist"), ("上下掃", "hyst"), ("正負對折", "mirror"), ("背景相減", "bg"), ("線性化", "lin"), ("dV/dI 對 V", "mar"),
           ("找轉折點", "steps"), ("轉折點追蹤", "steps"), ("IV 轉折點", "steps"), ("Ic vs T", "ict"), ("接面和 bulk", "overbulk"), ("重複量", "again"), ("±I 輪流切換", "square"), ("超導二極體的 IV", "diodeiv"), ("I_c± 對磁場", "pairb"), ("峰的半高寬", "fwhm"), ("電阻 R", "res"), ("過剩電流", "iexc"),
           ("降溫曲線", "tc"), ("轉移曲線", "fet"), ("TLM", "tlm"), ("霍爾", "hall")],
    "2D": [("色圖", "cmap"), ("閘極微分", "cmap"), ("3D", "waterfall"), ("FFT", "fft"), ("指定位置的 IV", "stack"), ("跨 run", "cross"),
           ("指定位置切線", "steps"), ("切換電流 Ic vs B", "lobes"), ("描出隨磁場變", "domes"), ("接面和 bulk", "overbulk"), ("二極體效應", "diode"), ("正負對折", "mirror"), ("描出 Ic", "edge"), ("多筆 Ic", "lobes2"), ("超電流分布", "jx"),
           ("磁場方向", "dirs"), ("Ic vs Vg", "icvg"), ("R vs Vg", "rvg"), ("雙閘極色圖", "dual"), ("雙閘極：", "neutral"), ("Landau", "fan")],
}
KIND = {"1D": "curve", "2D:field": "field", "2D:gate": "gate", "2D:dualgate": "dualgate", "2D:none": "other", "2D:all": "grid"}


def feature(category, title):
    return next((n for head, n in FEATURE.get(category, ()) if str(title).startswith(head)), None)


# 文字開頭的符號 → 圖示（按鈕、選單的字不用改，掛在 monoicons 同一個地方換）
GLYPH = {
    "🧪": "process", "⌫": "eraser", "⬆": "export", "🎨": "palette", "▦": "grid", "⚙": "settings", "🎚": "colorbar", "✂": "cut", "⧉": "copy",
    "⛶": "focus", "🔍": "search", "🔎": "search", "⌕": "search", "▤": "open", "📘": "help", "⟳": "refresh", "🔰": "mode", "🧰": "mode", "⬇": "save", "⇩": "table",
    "📌": "pin", "📝": "note", "🗂": "history", "⊞": "table", "📈": "trend", "📊": "template", "🌡": "thermo", "🧺": "slides", "📄": "paper",
    "🌐": "web", "📜": "code", "🧾": "doc", "✎": "label", "🌙": "moon", "ⓘ": "info", "📤": "send", "⭐": "star", "☆": "star", "🏷": "tag", "📅": "calendar",
    "▷": "play", "▶": "play", "↗": "popout", "☰": "list", "🔬": "measure", "💡": "bulb", "📋": "copy", "❔": "help", "⌨": "table", "📓": "doc",
    "◫": "sheet", "🗺": "grid", "📨": "send", "↺": "history", "🧲": "field", "🤖": "bulb", "🎛": "sliders",
}
