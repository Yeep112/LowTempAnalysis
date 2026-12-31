"""ttk 元件的外皮（v2.141.0）：按鈕、輸入框、下拉選單、勾選、捲軸、分頁全部換成自己畫的圓角圖（九宮格拉伸）。

以前是 clam 主題：按鈕直角、下拉選單雙層框、勾選框是一個 ×。現在同一套圓角、同一種邊線、看得到的鍵盤焦點。
只用 Pillow 畫小圖＋ttk 內建的 image element，不裝套件。每種元件一張小圖，整個軟體共用；換配色（1D ↔ 2D、深色）只換那幾張圖的內容。
圖是不透明的（角落先塗上後面的底色）：Tk 畫半透明的圖很慢。外觀效果關掉 → restore()，回到 clam 原本的樣子。
"""
from __future__ import annotations

import base64
import functools
import io

from . import theme as T
from ..core.quiet import swallowed as _swallowed

SS = 4
_IMG: dict = {}           # tkapp → {名字: PhotoImage}
_NOW: dict = {}           # tkapp → {名字: 現在放的那張}：一樣就不換
_DONE: dict = {}          # tkapp → 上次畫的顏色（一樣就不重畫）
_LAYOUT: dict = {}        # tkapp → {樣式: clam 原本的排法}
MADE = [0]                # 畫了幾張（自我測試：切換 1D／2D 只畫需要的）


def _hex(c):
    c = str(c).lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4)) if len(c) == 6 else (255, 255, 255)


_PLATES: dict = {}


def _kept(f):
    """畫過的留著：1D ↔ 2D 來回切換時同樣的底圖不用重畫。回傳同一張：不要在上面畫（要畫的先 copy）。"""
    @functools.wraps(f)
    def g(*a, **kw):
        key = (f.__name__, a, tuple(sorted(kw.items())), T.PX, T.CARD, T.BG)
        im = _PLATES.get(key)
        if im is None:
            if len(_PLATES) > 600:
                _PLATES.clear()
            im = _PLATES[key] = f(*a, **kw)
        return im
    return g


def plate(*a, **kw):
    return _plate(*a, **kw)


@_kept
def _plate(w, h, r, fill, back, line=None, lw=1.0, ring=None, shine=None, shade=None):
    """一塊圓角的板子（設計像素）。line = 邊線、ring = 外圈（焦點）、shine / shade = 上緣亮線、下緣暗線（按鈕有一點厚度）。"""
    from PIL import Image, ImageDraw
    W, H = max(T.px(w), 4), max(T.px(h), 4)
    im = Image.new("RGB", (W * SS, H * SS), _hex(back))
    d = ImageDraw.Draw(im)
    k = SS * T.PX
    box = [0, 0, W * SS - 1, H * SS - 1]
    rr = r * k
    if ring:
        d.rounded_rectangle(box, radius=rr + 1.6 * k, fill=_hex(ring))
    m = 1.6 * k if ring else 0
    box = [m, m, box[2] - m, box[3] - m]
    if line:
        d.rounded_rectangle(box, radius=rr, fill=_hex(line))
        e = max(lw * k, SS)
        box = [box[0] + e, box[1] + e, box[2] - e, box[3] - e]
        rr = max(rr - e, 0)
    if shade:
        d.rounded_rectangle(box, radius=rr, fill=_hex(shade))
        box = [box[0], box[1], box[2], box[3] - max(1.2 * k, SS)]
    if shine:
        d.rounded_rectangle(box, radius=rr, fill=_hex(shine))
        box = [box[0], box[1] + max(1.0 * k, SS), box[2], box[3]]
    d.rounded_rectangle(box, radius=rr, fill=_hex(fill))
    return im.resize((W, H), Image.LANCZOS)


def _put(tk_, master, name, im):
    """同一個名字的圖：已經有 → 換內容（用到它的元件會自己重畫）。"""
    import tkinter as tk
    now = _NOW.setdefault(tk_, {})
    if name in now and now[name] is im and name in _IMG.get(tk_, {}):          # 和現在一樣：不動（換內容會叫用到它的元件都重畫一次）
        return _IMG[tk_][name]
    now[name] = im
    data = getattr(im, "_lta_png", None)                    # 快取的底圖連 PNG 也留著：切換 1D／2D 不用再壓一次
    if data is None:
        buf = io.BytesIO()
        im.save(buf, "PNG", compress_level=1)
        data = im._lta_png = base64.b64encode(buf.getvalue())
    store = _IMG.setdefault(tk_, {})
    if name in store:
        store[name].configure(data=data)
    else:
        store[name] = tk.PhotoImage(master=master, data=data)
    MADE[0] += 1
    return store[name]


@_kept
def _check(kind, on, color, back, line, mark="#ffffff", size=16, field=None):
    """勾選框 / 單選：（空的、勾起來的）。"""
    from PIL import Image, ImageDraw
    n = max(T.px(size), 10)
    s = n * SS
    im = Image.new("RGB", (s, s), _hex(back))
    d = ImageDraw.Draw(im)
    g = s / size
    box = (1 * g, 1 * g, s - 1 * g, s - 1 * g)
    rad = 4.2 * g if kind == "check" else s / 2
    d.rounded_rectangle(box, radius=rad, fill=_hex(color if on else line))
    if not on:
        d.rounded_rectangle((2.3 * g, 2.3 * g, s - 2.3 * g, s - 2.3 * g), radius=max(rad - 1.3 * g, 0), fill=_hex(field or (T.FIELD if T.FIELD.startswith("#") else "#ffffff")))
    elif kind == "check":
        pts = [(4.4 * g, 8.3 * g), (7.0 * g, 10.9 * g), (11.7 * g, 5.4 * g)]
        d.line(pts, fill=_hex(mark), width=int(1.9 * g), joint="curve")
        for x, y in pts:
            d.ellipse((x - .95 * g, y - .95 * g, x + .95 * g, y + .95 * g), fill=_hex(mark))
    else:
        d.ellipse((s / 2 - 2.9 * g, s / 2 - 2.9 * g, s / 2 + 2.9 * g, s / 2 + 2.9 * g), fill=_hex(mark))
    return im.resize((n, n), Image.LANCZOS)


@_kept
def _chevron(color, back, w=17, h=14, up=False):
    from PIL import Image, ImageDraw
    W, H = max(T.px(w), 12), max(T.px(h), 9)
    im = Image.new("RGB", (W * SS, H * SS), _hex(back))
    d = ImageDraw.Draw(im)
    cx, cy, q = W * SS / 2 - 1.0 * SS, H * SS / 2, 3.6 * SS * T.PX
    lw = 1.6 * SS * T.PX
    if h < 12:
        q *= 0.75
    u = -1 if up else 1
    pts = [(cx - q, cy - u * q * .5), (cx, cy + u * q * .5), (cx + q, cy - u * q * .5)]
    d.line(pts, fill=_hex(color), width=max(int(lw), 1), joint="curve")
    for x, y in pts:
        d.ellipse((x - lw / 2, y - lw / 2, x + lw / 2, y + lw / 2), fill=_hex(color))
    return im.resize((W, H), Image.LANCZOS)


# 按鈕：樣式 → (圓角, 內距)
BTN = {"Small.TButton": (6, (9, 4)), "SmallAccent.TButton": (6, (9, 4)), "Soft.TButton": (6, (9, 4)), "Accent.TButton": (8, (18, 8)),
       "On.Small.TButton": (6, (9, 4)), "On.SmallAccent.TButton": (6, (9, 4)), "On.Ghost.TButton": (8, (12, 7)), "Ghost.TButton": (8, (12, 7)), "Header.TButton": (7, (11, 6)), "TMenubutton": (7, (11, 6))}
ON_SOFT = ("Small.TButton", "SmallAccent.TButton", "Ghost.TButton", "TEntry", "TCombobox")      # 放在淡主色底上的：角落要接那個底色 → "On.…"
FIELDS = ("TEntry", "Bad.TEntry", "Auto.TEntry", "Find.TEntry", "On.TEntry", "TCombobox", "On.TCombobox", "Header.TCombobox", "TSpinbox")


def colors(accent):
    """每一種元件每個狀態的顏色。"""
    a = T.ACCENTS[accent]
    mix = T.mix_color
    ink = T.TEXT
    quiet = mix(T.CARD, ink, 0.055 if not T.DARK else 0.09)          # 次要按鈕：不用框線，一塊很淡的面
    c = {}
    c["Small.TButton"] = dict(n=dict(fill=quiet), a=dict(fill=a["soft"], line=mix(a["soft"], a["main"], 0.35)),
                              p=dict(fill=mix(a["soft"], a["main"], 0.24)), d=dict(fill=mix(T.CARD, ink, 0.025)), back=T.CARD)
    c["Soft.TButton"] = dict(c["Small.TButton"], n=dict(fill=T.CARD), d=dict(fill=mix(a["soft"], T.CARD, 0.45)), back=a["soft"])
    main = dict(fill=a["main"], shine=mix(a["main"], "#ffffff", 0.22), shade=mix(a["main"], "#000000", 0.22))
    hot = dict(fill=mix(a["main"], "#ffffff", 0.10), shine=mix(a["main"], "#ffffff", 0.32), shade=mix(a["main"], "#000000", 0.18))
    down = dict(fill=a["dark"])
    off = dict(fill=mix(a["main"], T.CARD, 0.66))
    for k in ("SmallAccent.TButton", "Accent.TButton"):
        c[k] = dict(n=main, a=hot, p=down, d=off, back=T.CARD)
    c["Ghost.TButton"] = dict(n=dict(fill=T.CARD, line=mix(T.BORDER, ink, 0.10)), a=dict(fill=a["soft"], line=a["main"]),
                              p=dict(fill=mix(a["soft"], a["main"], 0.24), line=a["main"]), d=dict(fill=T.CARD, line=T.BORDER), back=T.CARD)
    c["TMenubutton"] = c["Ghost.TButton"]
    c["Header.TButton"] = dict(n=dict(fill=T.HEADER), a=dict(fill=T.HEADER_2), p=dict(fill=mix(T.HEADER_2, T.HEADER_TEXT, 0.14)),
                               d=dict(fill=T.HEADER), back=T.HEADER)
    c["On.Small.TButton"] = c["Soft.TButton"]
    c["On.SmallAccent.TButton"] = dict(c["SmallAccent.TButton"], back=a["soft"])
    c["On.Ghost.TButton"] = dict(c["Ghost.TButton"], back=a["soft"])
    return c


def apply(style, accent):
    """換上外皮。切換 1D／2D、換配色時重新叫（只重畫圖，排法只設一次）。"""
    tk_ = style.tk
    master = style.master
    a = T.ACCENTS[accent]
    field = T.FIELD if str(T.FIELD).startswith("#") else "#ffffff"
    sig = (accent, T.PX, T.CARD, T.BG, T.BORDER, T.TEXT, T.HEADER, field, tuple(sorted(a.items())))
    first = tk_ not in _LAYOUT
    if _DONE.get(tk_) != sig:
        cols = colors(accent)
        for name, (rad, _pad) in BTN.items():
            c = cols[name]
            for st in ("n", "a", "p", "d"):
                _put(tk_, master, f"{name}:{st}", plate(72, 2 * rad + 14, rad, back=c["back"], **c[st]))
            _put(tk_, master, f"{name}:f", plate(72, 2 * rad + 14, rad, back=c["back"], **dict(c["n"], line=a["main"] if "Header" not in name else T.HEADER_TEXT, lw=1.6)))
        edge = T.mix_color(T.BORDER, T.TEXT, 0.10)
        for name, kw, back in (("field:n", dict(fill=field, line=edge), T.CARD), ("field:a", dict(fill=field, line=T.mix_color(edge, a["main"], 0.55)), T.CARD),
                               ("field:f", dict(fill=field, line=a["main"], lw=1.7), T.CARD), ("field:d", dict(fill=T.mix_color(field, T.TEXT, 0.04), line=T.BORDER), T.CARD),
                               ("ofield:n", dict(fill=field, line=edge), a["soft"]), ("ofield:a", dict(fill=field, line=T.mix_color(edge, a["main"], 0.55)), a["soft"]),
                               ("ofield:f", dict(fill=field, line=a["main"], lw=1.7), a["soft"]),
                               ("field:bad", dict(fill="#fdecea" if not T.DARK else "#4a2326", line=T.ERROR, lw=1.4), T.CARD),
                               ("find:n", dict(fill=T.HEADER_2), T.HEADER), ("find:a", dict(fill=T.HEADER_2, line=T.mix_color(T.HEADER_2, T.HEADER_TEXT, 0.45)), T.HEADER)):
            _put(tk_, master, name, plate(96, 26, 7, back=back, **kw))
        _put(tk_, master, "chev:n", _chevron(T.MUTED, field))
        _put(tk_, master, "chev:up", _chevron(T.MUTED, field, 16, 10, up=True))
        _put(tk_, master, "chev:dn", _chevron(T.MUTED, field, 16, 10))
        _put(tk_, master, "chev:h", _chevron(T.HEADER_TEXT, T.HEADER_2))
        _put(tk_, master, "chev:m", _chevron(T.MUTED, T.CARD))
        _put(tk_, master, "chev:a", _chevron(a["main"], field))
        for kind in ("check", "radio"):
            _put(tk_, master, f"{kind}:0", _check(kind, False, a["main"], T.CARD, T.mix_color(T.BORDER, T.TEXT, 0.32)))
            _put(tk_, master, f"{kind}:0a", _check(kind, False, a["main"], T.CARD, a["main"]))
            _put(tk_, master, f"{kind}:1", _check(kind, True, a["main"], T.CARD, a["main"], a.get("on", "#ffffff")))
            _put(tk_, master, f"{kind}:1d", _check(kind, True, T.mix_color(a["main"], T.CARD, 0.6), T.CARD, T.BORDER))
        thumb = T.mix_color(T.BORDER, T.TEXT, 0.34)                 # v2.143.0：深一點、軌道有底色，一眼看得出捲到哪裡
        rail = T.mix_color(T.CARD, T.BORDER, 0.55)
        for o, w, h in (("v", 12, 32), ("h", 32, 12)):              # 長的那一邊 = 滑塊最短的長度：幾百筆時也抓得到
            _put(tk_, master, f"{o}thumb:n", _thumb(w, h, thumb, rail))
            _put(tk_, master, f"{o}thumb:a", _thumb(w, h, T.ACCENTS["1D"]["main"], rail))
            _put(tk_, master, f"{o}thumb:d", _thumb(w, h, T.CARD))
            _put(tk_, master, f"{o}trough", _thumb(w, h, rail))
        _put(tk_, master, "scale:rail", _slider("rail", T.mix_color(T.BORDER, T.TEXT, 0.12)))
        for st, fill in (("n", T.CARD), ("a", a["soft"]), ("p", a["main"])):
            _put(tk_, master, f"scale:{st}", _slider("knob", T.mix_color(T.BORDER, T.TEXT, 0.12), fill, a["main"]))
        _put(tk_, master, "tab:n", plate(60, 30, 0, T.BG, T.BG))
        _put(tk_, master, "tab:a", plate(60, 30, 7, T.mix_color(T.BG, T.CARD, 0.6), T.BG))
        _put(tk_, master, "tab:s", _tab(a["main"]))
        _DONE[tk_] = sig
    if first:
        _LAYOUT[tk_] = {}
        _elements(style, _IMG[tk_])
    if first or not getattr(style, "_lta_skinned", False):
        _layouts(style)
        style._lta_skinned = True
    for name, (_r, pad) in BTN.items():
        style.configure(name, padding=pad, borderwidth=0, relief="flat", background=T.HEADER if name == "Header.TButton" else a["soft"] if name.startswith(("Soft", "On.")) else T.CARD)
        style.map(name, background=[], bordercolor=[])
    for name in FIELDS:
        style.configure(name, padding=(6, 3) if "TCombobox" not in name else (5, 2), borderwidth=0)
    style.configure("Header.TCombobox", foreground=T.HEADER_TEXT)
    style.map("Header.TCombobox", foreground=[("readonly", T.HEADER_TEXT)], selectforeground=[("readonly", T.HEADER_TEXT)],
              selectbackground=[("readonly", T.HEADER_2)], fieldbackground=[("readonly", T.HEADER_2)])
    for name in ("Small.TButton", "SmallAccent.TButton", "Soft.TButton", "Header.TButton", "Ghost.TButton", "Accent.TButton"):
        style.configure(name, width=0)                      # clam 按鈕最少 11 個字寬：兩個字的按鈕空一大塊
    style.configure("Find.TEntry", background=T.HEADER, foreground=T.HEADER_TEXT)
    style.map("Find.TEntry", foreground=[("readonly", T.HEADER_TEXT)], fieldbackground=[("readonly", T.HEADER_2)])
    style.configure("Soft.TButton", foreground=T.TEXT, font=T.font(9))
    style.map("Soft.TButton", foreground=[("disabled", T.FAINT), ("active", a["text"])])
    style.configure("Small.TButton", foreground=T.TEXT)
    style.map("Small.TButton", foreground=[("disabled", T.FAINT), ("active", a["text"])])
    style.configure("Header.TButton", foreground=T.HEADER_TEXT, font=T.font(10))
    style.map("Header.TButton", foreground=[("disabled", T.HEADER_MUTED)])
    for o in ("Vertical", "Horizontal"):
        style.configure(f"{o}.TScrollbar", background=T.CARD, borderwidth=0, arrowsize=T.px(10))
    style.configure("TNotebook", background=T.BG, borderwidth=0, tabmargins=(T.px(8), T.px(6), T.px(8), 0))
    style.configure("TNotebook.Tab", padding=(T.px(14), T.px(6), T.px(14), T.px(10)), font=T.font(10), background=T.BG, borderwidth=0)
    style.map("TNotebook.Tab", foreground=[("selected", a["text"]), ("active", T.TEXT)], font=[("selected", T.font(10, "bold"))], background=[])
    style.configure("Treeview.Heading", background=T.CARD, foreground=T.MUTED, relief="flat")
    style.map("Treeview.Heading", background=[("pressed", a["soft"]), ("active", a["soft"])], foreground=[("active", a["text"])])
    return True


@_kept
def _thumb(w, h, color, under=None):
    """捲軸的滑塊、軌道：圓角的長條；under = 滑塊後面軌道的顏色（滑塊的角落才接得上）。"""
    from PIL import Image, ImageDraw
    W, H = max(T.px(w), 6), max(T.px(h), 6)
    im = Image.new("RGB", (W * SS, H * SS), _hex(T.CARD))
    m = 2.0 * SS * T.PX
    r = (min(W, H) * SS - 2 * m) / 2
    d = ImageDraw.Draw(im)
    if under is not None:                                 # 軌道是直的穿過去，滑塊蓋在上面
        box = (m, 0, W * SS - 1 - m, H * SS) if H >= W else (0, m, W * SS, H * SS - 1 - m)
        d.rectangle(box, fill=_hex(under))
    d.rounded_rectangle((m, m, W * SS - 1 - m, H * SS - 1 - m), radius=r, fill=_hex(color))
    return im.resize((W, H), Image.LANCZOS)


@_kept
def _slider(kind, rail, color=None, line=None):
    """滑桿（色階的 gamma）：一條細的圓角軌道＋一顆圓鈕；圓鈕後面也畫軌道，拖到哪裡都接得上（v2.166.0，以前是 clam 的灰色方塊）。"""
    from PIL import Image, ImageDraw
    W, H = (max(T.px(48), 24), max(T.px(18), 10)) if kind == "rail" else (max(T.px(18), 10),) * 2
    im = Image.new("RGB", (W * SS, H * SS), _hex(T.CARD))
    d = ImageDraw.Draw(im)
    k = SS * T.PX
    y = H * SS / 2
    if kind == "rail":
        d.rounded_rectangle((0, y - 2 * k, W * SS - 1, y + 2 * k), radius=2 * k, fill=_hex(rail))
    else:
        d.rectangle((0, y - 2 * k, W * SS, y + 2 * k), fill=_hex(rail))
        r = 7.4 * k
        d.ellipse((W * SS / 2 - r, y - r, W * SS / 2 + r, y + r), fill=_hex(line))
        r -= 2.2 * k
        d.ellipse((W * SS / 2 - r, y - r, W * SS / 2 + r, y + r), fill=_hex(color))
    return im.resize((W, H), Image.LANCZOS)


@_kept
def _tab(color):
    """選到的分頁：下面一條主色的粗線。"""
    from PIL import ImageDraw
    im = plate(60, 30, 7, T.CARD, T.BG).copy()
    d = ImageDraw.Draw(im)
    w, h = im.size
    d.rectangle((0, h // 2, w, h), fill=_hex(T.CARD))
    d.rectangle((T.px(10), h - T.px(3), w - T.px(10), h), fill=_hex(color))
    return im


def _elements(style, im):
    """ttk 的 image element：名字在同一個主題裡只能建一次。"""
    def make(name, base, *states, **kw):
        try:
            style.element_create(name, "image", str(im[base]), *[(*s[:-1], str(im[s[-1]])) for s in states], **kw)
        except Exception as e:
            if "Duplicate" not in str(e):
                raise
    for name, (rad, _p) in BTN.items():
        b = T.px(rad + 3)
        make(f"Lta.{name}", f"{name}:n", ("disabled", f"{name}:d"), ("pressed", "!disabled", f"{name}:p"), ("active", f"{name}:a"), ("focus", f"{name}:f"),
             border=b, sticky="nsew", width=1, height=1, padding=T.px(2) if name == "TMenubutton" else 0)          # 最小就 1：大小由字和內距決定，不被底圖撐大
    b = T.px(10)
    make("Lta.field", "field:n", ("disabled", "field:d"), ("focus", "field:f"), ("hover", "field:a"), border=b, sticky="nsew", width=1, height=1, padding=T.px(2))
    make("Lta.ofield", "ofield:n", ("focus", "ofield:f"), ("hover", "ofield:a"), border=b, sticky="nsew", width=1, height=1, padding=T.px(2))
    make("Lta.badfield", "field:bad", border=b, sticky="nsew", width=1, height=1, padding=T.px(2))
    make("Lta.find", "find:n", ("hover", "find:a"), ("focus", "find:a"), border=b, sticky="nsew", width=1, height=1, padding=T.px(2))
    make("Lta.uparrow", "chev:up", sticky="")                 # 名字的結尾要是 uparrow / downarrow：ttk 照名字判斷按到哪一個
    make("Lta.downarrow", "chev:dn", sticky="")
    make("Lta.hchev", "chev:h", sticky="")
    make("Lta.mchev", "chev:m", sticky="")
    make("Lta.chev", "chev:n", ("hover", "chev:a"), ("focus", "chev:a"), sticky="")
    for kind in ("check", "radio"):
        make(f"Lta.{kind}", f"{kind}:0", ("selected", "disabled", f"{kind}:1d"), ("selected", f"{kind}:1"), ("active", f"{kind}:0a"), sticky="", width=T.px(21))
    for o in "vh":
        bb = (0, T.px(8)) if o == "v" else (T.px(8), 0)
        # 名字最後一段一定要是 thumb / trough：ttk 照名字找滑塊來擺位置、判斷按到哪裡（v2.141.0 取成 vthumb → 滑塊永遠整條、拖不動）
        make(f"Lta{o}.thumb", f"{o}thumb:n", ("disabled", f"{o}thumb:d"), ("active", f"{o}thumb:a"), ("pressed", f"{o}thumb:a"), border=bb, sticky="nsew", padding=0)
        make(f"Lta{o}.trough", f"{o}trough", border=bb, sticky="nsew", padding=0)      # 沒寫 padding = 用 border：捲軸會胖一倍、圖變窄。v2.216.0：border 要包住整個圓頭，不然軌道每隔一截就有一個小缺口
    make("Ltas.trough", "scale:rail", border=(T.px(6), 0), sticky="we", padding=0)
    make("Ltas.slider", "scale:n", ("pressed", "scale:p"), ("active", "scale:a"), sticky="", padding=0)
    make("Lta.tab", "tab:n", ("selected", "tab:s"), ("active", "tab:a"), border=(T.px(12), T.px(10), T.px(12), T.px(6)), sticky="nsew", width=1, height=1, padding=0)


def _layouts(style):
    keep = _LAYOUT[style.tk]

    def lay(name, spec):
        if name not in keep:
            try:
                keep[name] = style.layout(name)
            except Exception:
                keep[name] = None
        style.layout(name, spec)
    for name in BTN:
        arrow = [("Lta.mchev", {"side": "right", "sticky": ""})] if name == "TMenubutton" else []
        lay(name, [(f"Lta.{name}", {"sticky": "nswe", "children": arrow + [("Button.padding", {"sticky": "nswe", "children": [("Button.label", {"sticky": "nswe"})]})]})])
    for name in ("TEntry", "Auto.TEntry", "Bad.TEntry", "Find.TEntry", "On.TEntry"):
        el = {"Bad.TEntry": "Lta.badfield", "Find.TEntry": "Lta.find", "On.TEntry": "Lta.ofield"}.get(name, "Lta.field")
        lay(name, [(el, {"sticky": "nswe", "children": [("Entry.padding", {"sticky": "nswe", "children": [("Entry.textarea", {"sticky": "nswe"})]})]})])
    for name, el, ch in (("TCombobox", "Lta.field", "Lta.chev"), ("On.TCombobox", "Lta.ofield", "Lta.chev"), ("Header.TCombobox", "Lta.find", "Lta.hchev")):
        lay(name, [(el, {"sticky": "nswe", "children": [(ch, {"side": "right", "sticky": ""}), ("Combobox.padding", {
            "expand": "1", "sticky": "nswe", "children": [("Combobox.textarea", {"sticky": "nswe"})]})]})])
    lay("TSpinbox", [("Lta.field", {"sticky": "nswe", "children": [("null", {"side": "right", "sticky": "", "children": [
        ("Lta.uparrow", {"side": "top", "sticky": "e"}), ("Lta.downarrow", {"side": "bottom", "sticky": "e"})]}),
        ("Spinbox.padding", {"sticky": "nswe", "children": [("Spinbox.textarea", {"sticky": "nswe"})]})]})])
    for name, k in (("TCheckbutton", "check"), ("TRadiobutton", "radio")):
        lay(name, [("Checkbutton.padding", {"sticky": "nswe", "children": [(f"Lta.{k}", {"side": "left", "sticky": ""}), ("Checkbutton.label", {"side": "left", "sticky": "nswe"})]})])
    lay("Vertical.TScrollbar", [("Ltav.trough", {"sticky": "nswe", "children": [("Ltav.thumb", {"expand": "1", "sticky": "nswe"})]})])
    lay("Horizontal.TScrollbar", [("Ltah.trough", {"sticky": "nswe", "children": [("Ltah.thumb", {"expand": "1", "sticky": "nswe"})]})])
    lay("Horizontal.TScale", [("Ltas.trough", {"sticky": "nswe", "children": [("Ltas.slider", {"side": "left", "sticky": ""})]})])
    lay("TNotebook.Tab", [("Lta.tab", {"sticky": "nswe", "children": [("Notebook.padding", {"sticky": "nswe", "children": [("Notebook.label", {"side": "top", "sticky": ""})]})]})])


def restore(style):
    """外觀效果關掉：回到 clam 原本的排法。"""
    keep = _LAYOUT.get(style.tk)
    if not keep or not getattr(style, "_lta_skinned", False):
        return False
    base = {"On." + k: k for k in ON_SOFT}
    base.update({"Header.TCombobox": "TCombobox", "Find.TEntry": "TEntry", "Bad.TEntry": "TEntry", "Auto.TEntry": "TEntry", "Small.TButton": "TButton", "SmallAccent.TButton": "TButton", "Soft.TButton": "TButton", "Accent.TButton": "TButton", "Ghost.TButton": "TButton",
                 "Header.TButton": "TButton"})
    for name, spec in keep.items():
        try:
            style.layout(name, spec or style.layout(base.get(name, name)))
        except Exception:
            _swallowed()
    style._lta_skinned = False
    return True


def tick(master, kind, back):
    """tk.Checkbutton / tk.Radiobutton 用的（沒勾、勾了）兩張圖。深色底（標題列）上用金色。"""
    from .colors import is_light
    from .icons import photo
    a = next(iter(T.ACCENTS.values()))
    dark = back.startswith("#") and not is_light(back)
    col, line, mark = (T.GOLD, T.mix_color(back, "#ffffff", 0.45), T.GOLD_INK) if dark else (T.mix_color(T.TEXT, a["main"], 0.6), T.mix_color(T.BORDER, T.TEXT, 0.32), "#ffffff")
    out = []
    for on in (False, True):
        im = _check(kind, on, col, back, line, mark, field=T.mix_color(back, "#ffffff", 0.08) if dark else None)
        out.append(photo(master, im, ("tick", kind, on, back, col, line, mark, T.PX)))
    return out


def pill(master, w, h, fill, back, line=None, r=None):
    """小標籤的底（膠囊形）：大小、顏色一樣就用同一張。w、h 是真正的像素。"""
    from PIL import Image, ImageDraw
    from .icons import cached, photo
    w, h = max(int(w), 4), max(int(h), 4)
    r = h / 2 if r is None else r
    key = ("pill", w, h, fill, back, line, r)
    got = cached(master, key)
    if got is not None:
        return got
    im = Image.new("RGB", (w * SS, h * SS), _hex(back))
    d = ImageDraw.Draw(im)
    box = (0, 0, w * SS - 1, h * SS - 1)
    if line:
        d.rounded_rectangle(box, radius=r * SS, fill=_hex(line))
        e = SS * max(T.PX, 1)
        box = (e, e, box[2] - e, box[3] - e)
    d.rounded_rectangle(box, radius=max(r * SS - (SS if line else 0), 0), fill=_hex(fill))
    return photo(master, im.resize((w, h), Image.LANCZOS), key)
