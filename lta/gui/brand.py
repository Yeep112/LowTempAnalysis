"""標題列左邊的招牌（v2.141.0）：刻在深藍綠底上的干涉紋。

紋路不是裝飾畫：是短接面的切換電流 Ic(Φ) = |sin(πΦ/Φ₀) / (πΦ/Φ₀)|，一層一層往下是溫度升高、整個圖案變小 —— 這個軟體每天在畫的東西。
只在建立標題列、拉寬、換配色時畫一次（約 10 ms），有快取。
"""
from __future__ import annotations

import math

from . import theme as T


def lobes(w, h, ground, ink, gold, center=0.66, rows=6, fade=0.18):
    """干涉紋（w × h 真正的像素）：左邊淡出成底色（字放在那裡），右邊也淡出、接到標題列。"""
    from PIL import Image, ImageDraw, ImageChops
    ss = 3
    W, H = w * ss, h * ss
    lay, top = Image.new("L", (W, H), 0), Image.new("L", (W, H), 0)
    d, dg = ImageDraw.Draw(lay), ImageDraw.Draw(top)
    cx, period = W * center, W * 0.088
    for k in range(rows):
        base = H * (0.56 + 0.10 * k)
        amp = H * 0.44 * (1 - k / (rows + 1.5)) ** 0.8
        pts = []
        for i in range(0, W + 1, 3):
            u = (i - cx) / (period * (1 + 0.05 * k))
            pts.append((i, base - amp * (1.0 if abs(u) < 1e-6 else abs(math.sin(math.pi * u) / (math.pi * u)))))
        d.line(pts, fill=int(235 - 24 * k), width=max(int(ss * T.PX * 1.05), 2), joint="curve")
        if k == 0:
            dg.line(pts, fill=255, width=max(int(ss * T.PX * 1.35), 2), joint="curve")
    lay, top = lay.resize((w, h), Image.LANCZOS), top.resize((w, h), Image.LANCZOS)
    ramp = Image.new("L", (w, 1))
    for x in range(w):
        t = x / max(w - 1, 1)
        a = min(max((t - fade) / 0.22, 0), 1) * min(max((1 - t) / 0.16, 0), 1)
        ramp.putpixel((x, 0), int(255 * a * a * (3 - 2 * a)))
    ramp = ramp.resize((w, h))
    rgb = lambda c: tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))                  # noqa: E731
    im = Image.new("RGB", (w, h), rgb(ground))
    im.paste(Image.new("RGB", (w, h), rgb(ink)), mask=ImageChops.multiply(lay, ramp).point(lambda v: int(v * 0.42)))
    im.paste(Image.new("RGB", (w, h), rgb(gold)), mask=ImageChops.multiply(top, ramp))
    return im


def backdrop(master, w, h):
    """標題列的底圖（tk.PhotoImage）；畫不出來 → None。"""
    from .icons import photo
    key = ("brand", w, h, T.HEADER, T.HEADER_TEXT, T.GOLD)
    try:
        return photo(master, lobes(w, h, T.HEADER, T.HEADER_TEXT, T.GOLD), key)
    except Exception:
        from ..core.quiet import swallowed
        swallowed()
        return None


def logo(master, path):
    """軟體圖示換成標題列的配色（桌面、工作列的圖示檔不動）：同一條曲線，底 = 深藍綠、線 = 霜白、亮點 = 金。沒有金色的配色 → None（用原本的圖示）。"""
    if T.GOLD == T.ACCENTS["1D"]["main"]:
        return None
    try:
        from PIL import Image, ImageOps
        from .icons import photo
        with Image.open(path) as im:
            im = im.convert("RGBA")
            g = ImageOps.autocontrast(im.convert("L"), cutoff=2)
            out = ImageOps.colorize(g, T.mix_color(T.HEADER_2, "#ffffff", 0.06), "#ffffff", mid=T.mix_color(T.HEADER_2, "#ffffff", 0.20), midpoint=150)
            back = Image.new("RGB", im.size, T.HEADER)
            back.paste(out, mask=im.getchannel("A"))
        return photo(master, back, ("logo", path, T.HEADER, T.HEADER_2))
    except Exception:
        from ..core.quiet import swallowed
        swallowed()
        return None
