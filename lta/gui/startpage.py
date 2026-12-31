"""起始頁（v2.134.0）：還沒開資料庫時、開了資料庫還沒選資料時，圖區中間放的卡片。

以前第一次打開只有「開啟資料庫」和「用範例資料試試看」兩個按鈕，點了範例之後還要自己選種類、選 run、選功能，才看得到第一張圖。
現在：
- 還沒開資料庫：四張範例圖（都是合成資料跑出來的真的結果），點一張 = 開範例資料 → 選好那幾筆 → 直接畫出來。
- 開了資料庫還沒選：列出這個檔案裡有哪幾種資料、各幾筆，一鍵看最新的一筆。

輕量：圖是先存好的小 PNG（assets/start_*.png，tools/make_start_thumbs.py 產生），不在開軟體時畫。
"""
from __future__ import annotations

import os
import re
import tkinter as tk
from tkinter import ttk

from ..core import bgdraw as BG
from . import theme as T
from .colors import legible
from .widgets import Tooltip, one_line, round_box
from ..core.quiet import swallowed as _swallowed

# (鍵, 標題, 會得到什麼, 功能名稱開頭, run 的實驗名稱, 用白話問的問題 = 卡片上的大字，v2.137.0)
TILES = [
    ("fraunhofer", "磁場色圖 → 干涉圖案", "Ic(B)、ΔB、接面有效面積", "切換電流 Ic vs B", r"IV_vs_By_.*, demo", "磁場讓超導忽強忽弱？"),
    ("iv_t", "IV 隨溫度", "超導轉變、dV/dI、Ic", "曲線 + 微分 上下對照", r"IV_I.*, demo, T_", "電流多大會撐不住？"),
    ("tc", "降溫曲線 R(T)", "T_c、轉變寬度、RRR", "降溫曲線 R(T)", r"R_vs_T", "冷到幾度電阻消失？"),
    ("fan", "閘極 × 磁場", "Landau fan、填充因子 ν", "Landau fan", r"Rxx_BG", "這些條紋怎麼來的？"),
]
W_IMG, H_IMG = 190, 106                                    # 小圖在 100% 縮放時的大小


def image_path(key):
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(here, "assets", f"start_{key}.png")


def tile_layout(w, h):
    """範例圖排幾欄、圖縮多少，才放得進圖區（w × h 像素）：放得下 4 張就一列，不然 2 × 2；還是太高就把圖縮小。"""
    if w >= T.px(4 * (W_IMG + 24) + 40):
        return 4, 1.0
    free = h - T.px(210) - 2 * T.px(66)                    # 標題、按鈕、最下面那行；每張卡片的兩行字
    return 2, min(1.0, max(0.45, free / (2 * T.px(H_IMG))))


def load_image(root, key, scale=1.0):
    """小圖（照縮放調大小）；檔案不在、讀不到 → None（那張卡片只有字，照樣可以點）。"""
    try:
        from PIL import Image, ImageTk
        with Image.open(image_path(key)) as im:
            im = im.convert("RGB").resize((round(T.px(W_IMG) * scale), round(T.px(H_IMG) * scale)), Image.LANCZOS)
        return ImageTk.PhotoImage(im, master=root)
    except Exception:
        _swallowed()
        return None


def tile_runs(tile, runs):
    """這張卡片要選哪幾筆（照 run 編號）。"""
    pat = re.compile(tile[4])
    return [r.run_id for r in runs if pat.match(str(getattr(r, "exp_name", "") or ""))]


def open_tile(app, key):
    """點了起始頁的一張圖：開範例資料，開好之後選那幾筆、切到那個功能（_finish_open 會叫 run_pending）。"""
    if key not in [t[0] for t in TILES]:
        return False
    app._start_tile = key
    from .examples import demo_path
    if app.db is not None and os.path.normcase(getattr(app.db, "path", "")) == os.path.normcase(demo_path()):
        return run_pending(app)
    app.open_demo()
    return True


def run_pending(app):
    """範例資料開好了：選 run、切功能 → 直接畫出來。"""
    key, app._start_tile = getattr(app, "_start_tile", None), None
    tile = next((t for t in TILES if t[0] == key), None)
    if tile is None or app.db is None:
        return False
    ids = tile_runs(tile, app.all_runs)
    name = next((a.name for lst in app.analyses.values() for a in lst if a.name.startswith(tile[3])), None)
    if not ids or name is None:
        return False
    try:
        from ..ai.tools import _switch_to_runs
        from .guide import goto_feature
        _switch_to_runs(app, ids)
        goto_feature(app, name)
        app.status(f"範例：{tile[1]}（合成的假資料）。左邊換功能、中間換 run；要看自己的資料按上面的「▤ 開啟檔案」", "ok")
        return True
    except Exception as e:
        app.status(f"範例開不起來：{e}", "warn")
        return False


def _lab(parent, text, size=9, bold=False, fg=None, **kw):
    return tk.Label(parent, text=text, bg=T.CARD, fg=fg or T.TEXT, font=T.font(size, "bold") if bold else T.font(size), anchor="w", **kw)


def _tile(app, parent, t, acc, scale=1.0):
    def hot(on):
        c = acc["main"] if on else T.BORDER
        fr.configure(highlightbackground=c, highlightcolor=c)
        round_box(fr, line=c)
    fr = tk.Frame(parent, bg=T.CARD, highlightthickness=1, highlightbackground=T.BORDER, cursor="hand2", padx=T.px(6), pady=T.px(6))
    round_box(fr, line=T.BORDER)
    img = load_image(app.root, t[0], scale)
    parts = [fr]
    if img is not None:
        im = tk.Label(fr, image=img, bg=T.CARD, cursor="hand2", bd=0)
        im.image = img
        im.pack(anchor="w")
        parts.append(im)
    for w in (_lab(fr, t[5], 10, True, cursor="hand2"), _lab(fr, t[1], 8, fg=T.MUTED, cursor="hand2")):
        w.pack(anchor="w", fill="x")
        parts.append(w)
    for w in parts:                                        # 整張卡片都可以點
        w.bind("<Button-1>", lambda e, k=t[0]: open_tile(app, k))
        w.bind("<Enter>", lambda e: hot(True))
        w.bind("<Leave>", lambda e: hot(False))
    Tooltip(fr, f"用範例資料（合成的）直接畫出來：{t[1]} → {t[2]}")
    fr._lta_tile = t[0]
    return fr


def _link(parent, text, cmd, acc):
    w = tk.Label(parent, text=text, bg=T.CARD, fg=acc["text"], font=T.font(9, "underline"), cursor="hand2", anchor="w")
    w.pack(anchor="w", pady=(T.px(4), 0))
    w.bind("<Button-1>", lambda e: cmd())
    return w


def _recent_row(app, parent, path, ok, t, acc):
    """最近開過的一列：檔名、在電腦的哪裡、什麼時候開的。整列可以點；右鍵有「打開所在的資料夾」「複製位置」。"""
    from .dbpicker import _when
    fr = tk.Frame(parent, bg=acc["soft"] if ok else T.CARD, cursor="hand2" if ok else "arrow", padx=T.px(8), pady=T.px(2))
    fr.pack(fill="x", pady=(0, T.px(2)))
    folder = os.path.dirname(path)
    parts = [fr]
    round_box(fr, radius=6)
    for text, side, fg, size in ((os.path.basename(path), "left", T.TEXT if ok else T.FAINT, 10),
                                 (_when(t) if ok else "找不到檔案", "right", T.MUTED if ok else T.FAINT, 8),
                                 (folder if len(folder) <= 52 else "…" + folder[-50:], "left", T.MUTED if ok else T.FAINT, 8)):
        w = tk.Label(fr, text=text, bg=fr.cget("bg"), fg=fg, font=T.font(size), cursor=fr.cget("cursor"), anchor="w")
        w.pack(side=side, padx=(0, T.px(12)) if side == "left" else (T.px(12), 0))
        parts.append(w)
    for w in parts:
        w.bind("<Button-1>", lambda e: app.open_db(path) if os.path.isfile(path) else
               app.status(f"找不到：{path}（搬走、改名，或硬碟沒接上）；右鍵可以從清單拿掉", "warn"))
        w.bind("<Button-3>", lambda e: app.recent_menu(path, e.x_root, e.y_root, after=app._card_rebuild))
    Tooltip(fr, path)
    fr._lta_path = path
    return fr


def build_open(app, parent):
    """還沒開資料庫。回傳 (卡片, 按鈕清單)：開啟資料庫、看範例資料、最近開過的…（順序測試會看）。"""
    acc = T.ACCENTS[app.category]
    f = tk.Frame(parent, bg=T.CARD, padx=T.px(18), pady=T.px(12))
    _lab(f, "開一個 .db，馬上看到結果", 17, True).pack(anchor="w")
    _lab(f, "量測存下來的檔案（qcodes 資料庫）。只會讀，不會改到你的檔案", 9, fg=T.MUTED).pack(anchor="w", pady=(T.px(2), T.px(8)))
    row = tk.Frame(f, bg=T.CARD)
    row.pack(anchor="w", fill="x")
    b = ttk.Button(row, text="▤ 開啟資料庫…", style="Accent.TButton", command=app.open_file)
    b.pack(side="left")
    Tooltip(b, "選一個 qcodes 的 .db 檔；之後開軟體會自動回到上次看的那個")
    d = ttk.Button(row, text="▷ 沒有資料？用範例資料試試看", style="Ghost.TButton", command=app.open_demo)
    d.pack(side="left", padx=(T.px(8), 0))
    Tooltip(d, "打開內建的範例資料庫（程式產生的假資料：IV、磁場色圖、閘極、FET、TLM…），每個功能都可以放心試；不會動到你的資料")
    btns = [b, d]
    every, nbs = app.recent_info(), app.recent_nbs()
    rec = [r for r in every if r[1]]                       # 起始頁只放打得開的；找不到的在「開啟舊檔」視窗查得到
    if rec:                                                # 用過的人：最近開過的放前面，範例圖就不佔地方
        _lab(f, "最近開過的", 9, True, fg=T.MUTED).pack(anchor="w", pady=(T.px(12), T.px(2)))
        room = max(int((parent.winfo_height() - T.px(230 + (30 if nbs else 0))) / T.px(27)), 3)      # 放得下幾個就列幾個，其他在「開啟舊檔」
        for p, ok, t in rec[:room]:
            btns.append(_recent_row(app, f, p, ok, t, acc))
    more = len(every) - len(rec[:room]) if rec else len(every)
    if more:
        _link(f, f"以前開過的還有 {more} 個 →", app.open_file, acc)
    if nbs:
        _link(f, f"▤ 量過的 notebook（{len(nbs)}）→", app.open_notebooks, acc)
    if not rec:
        _lab(f, "或點一個問題，馬上看到答案（範例資料，可以放心試）", 10, True, fg=acc["text"]).pack(anchor="w", pady=(T.px(14), T.px(4)))
        grid = tk.Frame(f, bg=T.CARD)
        grid.pack(anchor="w")
        f._lta_tiles = []
        cols, scale = tile_layout(parent.winfo_width(), parent.winfo_height())
        for k, t in enumerate(TILES):
            fr = _tile(app, grid, t, acc, scale)
            fr.grid(row=k // cols, column=k % cols, padx=(0, T.px(10)), pady=(0, T.px(8)), sticky="nsew")
            f._lta_tiles.append(fr)
    _lab(f, "找功能：Ctrl+K（打「我想要…」）　不知道那是什麼：Shift+F1 再點它", 9, fg=T.MUTED).pack(anchor="w", pady=(T.px(8), 0))
    return f, btns


def kinds(app):
    """這個資料庫裡有哪幾種：[(標題, 筆數, 最新的 run)]，筆數多的在前。"""
    names = {"field": "磁場色圖", "gate": "閘極色圖", "dualgate": "雙閘極色圖"}
    groups = {}
    for r in app.all_runs:
        if r.is_2d:
            key = ("2D", names.get(r.condition, "2D 色圖"))
        else:
            key = ("1D", {"transfer": "轉移曲線"}.get(r.mode, "1D 曲線"))
        groups.setdefault((r.probe,) + key, []).append(r)
    out = []
    for (probe, _dim, name), rs in groups.items():
        out.append((name + ("（2 點）" if probe == "2" else ""), len(rs), max(rs, key=lambda r: r.run_id)))
    return sorted(out, key=lambda t: -t[1])


# ---------------------------------------------------------------- 大小卡混排（v2.216.0，使用者 2026-12-31 傳來的介面技巧：Bento grid）
GAP = 10


def bento(w, h, n):
    """圖區 w × h 像素、n 種資料 → (大卡寬, 小卡寬, 每張小卡高, 幾欄, 幾列)；放不下 → None（照舊一列一列）。"""
    if n < 1 or w < T.px(700) or h < T.px(400):
        return None
    cols = 1 if n == 1 else 2
    rows = max((n + cols - 1) // cols, 2)
    tall = min(h - T.px(190), T.px(300), int(w * 0.30))              # 標題、最下面那一行、上下留白
    small = (tall - (rows - 1) * T.px(GAP)) // rows
    if small < T.px(58):
        return None
    free = min(w - T.px(80), T.px(860))
    big = int(free * 0.46)
    return big, (free - big - cols * T.px(GAP)) // cols, small, cols, rows


def _box(parent, acc, w, h, run, soft=False):
    """一張卡片：固定大小、整張可以點、滑過框線變主色。"""
    fr = tk.Frame(parent, bg=acc["soft"] if soft else T.CARD, width=w, height=h, highlightthickness=1, cursor="hand2")
    fr.pack_propagate(False)
    rest = acc["soft"] if soft else T.BORDER

    def hot(on):
        fr.configure(highlightbackground=acc["main"] if on else rest, highlightcolor=acc["main"] if on else rest)
        round_box(fr, line=acc["main"] if on else rest, radius=10)
    hot(False)
    fr._lta_hot, fr._lta_run = hot, run
    return fr


def _wire(app, fr):
    """卡片和裡面的字：點了就看那一筆。"""
    stack = [fr]
    while stack:
        w = stack.pop()
        if isinstance(w, ttk.Button) or getattr(w, "_where", None):
            continue
        stack += w.winfo_children()
        w.bind("<Button-1>", lambda e, i=fr._lta_run: show_run(app, i))
        w.bind("<Enter>", lambda e: fr._lta_hot(True), add="+")
        w.bind("<Leave>", lambda e: fr._lta_hot(False), add="+")


def _preview(app, lab, r, size):
    """最新那一筆的小圖：背景畫好再放上去（只留在記憶體裡，和滑鼠停在清單上的小圖同一個做法）。"""
    key = (int(r.run_id), r.n_points, "start", size, T.CARD)

    def put(_a=None):
        png = app._thumb_png.get(key)
        try:
            if png and lab.winfo_exists():
                import base64
                lab.image = tk.PhotoImage(master=app.root, data=base64.b64encode(png).decode("ascii"))
                lab.configure(image=lab.image)
        except tk.TclError:
            _swallowed()
    if key in app._thumb_png:
        return put()
    if app.run_is_empty(r) or not r.setpoints:
        return None
    db, cache, have = app.db, app.cache, app._thumb_png

    def work():
        try:
            ds = cache.get(key[0]) or db.load(key[0])
            png = app._thumb_png_bytes(ds, r, size=size, back=T.CARD)
        except Exception:
            png = b""
        app._keep_thumb(have, key, png)
        app._queue.put(("call", (put, None)))
    BG.start(work, "thumb")
    return None


def _bento(app, f, last, tip, lay, acc):
    """大卡 = 最新的一筆（有小圖），旁邊小卡 = 這個檔案裡有哪幾種。回傳按鈕清單（第一個是「看最新的一筆」）。"""
    from . import icons as IC
    big, small, high, cols, rows = lay
    tall = high * rows + (rows - 1) * T.px(GAP)
    g = tk.Frame(f, bg=T.CARD)
    g.pack(anchor="w")
    a = _box(g, acc, big, tall, last.run_id)
    a.grid(row=0, column=0, rowspan=rows, sticky="nw")
    foot = tk.Frame(a, bg=T.CARD)
    foot.pack(side="bottom", fill="x", padx=T.px(10), pady=(T.px(4), T.px(10)))
    b = ttk.Button(foot, text=f"▶ 看最新的一筆：run {last.run_id}", style="Accent.TButton", command=lambda: show_run(app, last.run_id))
    b.pack(side="left")
    name = _lab(a, "", 8, fg=T.MUTED, cursor="hand2", width=1)
    name.pack(side="bottom", fill="x", padx=T.px(10))
    from .dayrail import when
    one_line(name, "　".join(x for x in (when(last), tip or f"{last.n_points} 點") if x))
    Tooltip(b, tip)
    im = tk.Label(a, bg=T.CARD, bd=0, cursor="hand2")
    im.pack(side="top", fill="both", expand=True, padx=T.px(6), pady=(T.px(6), 0))
    size = (big - T.px(16), max(tall - T.px(80), T.px(80)))
    _preview(app, im, last, size)
    _wire(app, a)
    btns, dim, ink = [b], legible(T.MUTED, acc["soft"]), legible(acc["text"], acc["soft"])
    icon = {"磁場": "2D:field", "閘極": "2D:gate", "雙閘": "2D:dualgate", "2D": "2D:none"}
    for k, (title, n, r) in enumerate(kinds(app)[:cols * rows]):
        c = _box(g, acc, small, high, r.run_id, soft=True)
        c.grid(row=k // cols, column=1 + k % cols, padx=(T.px(GAP), 0), pady=(0 if k < cols else T.px(GAP), 0), sticky="nw")
        top = tk.Frame(c, bg=acc["soft"])
        top.pack(fill="x", padx=T.px(10), pady=(T.px(7), 0))
        pic = tk.Label(top, bg=acc["soft"], bd=0, cursor="hand2")
        IC.put(pic, IC.KIND.get(next((v for w, v in icon.items() if title.startswith(w)), "1D")), "∿", size=20, color=acc["main"])
        pic.pack(side="left")
        for text, font, fg in ((" 筆", T.font(9), dim), (str(n), T.num(15, "bold"), ink)):
            tk.Label(top, text=text, bg=acc["soft"], fg=fg, font=font, bd=0, padx=0, cursor="hand2").pack(side="right")
        low = tk.Frame(c, bg=acc["soft"])
        low.pack(side="bottom", fill="x", padx=T.px(10), pady=(0, T.px(7)))
        tk.Label(low, text=f"run {r.run_id} ›", bg=acc["soft"], fg=dim, font=T.font(8), cursor="hand2").pack(side="right")
        t = tk.Label(low, text=title, bg=acc["soft"], fg=T.TEXT, font=T.font(10), anchor="w", cursor="hand2", width=1)
        t.pack(side="left", fill="x", expand=True)
        one_line(t)
        _wire(app, c)
        Tooltip(c, f"看最新的{title}：run {r.run_id}　{r.exp_name or ''}")
        btns.append(c)
    f._lta_bento = lay
    return btns


def show_run(app, run_id):
    try:
        from ..ai.tools import _switch_to_runs
        _switch_to_runs(app, [run_id])
        return True
    except Exception as e:
        app.status(f"選不到 run {run_id}：{e}", "warn")
        return False


def build_db(app, parent):
    """開了資料庫還沒選資料。回傳 (卡片, 按鈕清單)；沒有任何 run → (None, [])。"""
    runs = [r for r in app.all_runs if r.probe in ("4", "2")]
    if not runs:
        return None, []
    acc = T.ACCENTS[app.category]
    last = max(runs, key=lambda r: r.run_id)
    f = tk.Frame(parent, bg=T.CARD, padx=T.px(18), pady=T.px(12))
    _lab(f, "選一筆資料，圖就畫在這裡", 17, True).pack(anchor="w")
    _lab(f, "中間的清單點一筆；Ctrl 或 Shift 可以選好幾筆一起比較", 9, fg=T.MUTED).pack(anchor="w", pady=(T.px(2), T.px(8)))
    lay = bento(parent.winfo_width(), parent.winfo_height(), len(kinds(app)[:6]))
    if lay is not None:                                    # v2.216.0：放得下 → 大卡看最新的一筆（有小圖）、小卡是這個檔案裡有哪幾種
        btns = _bento(app, f, last, str(last.exp_name or ""), lay, acc)
        _lab(f, "找功能：Ctrl+K（打「我想要…」）　不知道那是什麼：Shift+F1 再點它", 9, fg=T.MUTED).pack(anchor="w", pady=(T.px(10), 0))
        return f, btns
    b = ttk.Button(f, text=f"▶ 看最新的一筆：run {last.run_id}", style="Accent.TButton", command=lambda: show_run(app, last.run_id))
    b.pack(anchor="w")
    tip = str(last.exp_name or "")
    if tip:
        Tooltip(b, tip)
        _lab(f, tip if len(tip) <= 60 else tip[:58] + "…", 8, fg=T.NOTE).pack(anchor="w", pady=(T.px(2), 0))
    btns = [b]
    _lab(f, "這個檔案裡有", 9, True, fg=T.MUTED).pack(anchor="w", pady=(T.px(12), T.px(2)))
    for name, n, r in kinds(app)[:6]:
        w = tk.Frame(f, bg=acc["soft"], cursor="hand2", padx=T.px(10), pady=T.px(4))
        w.pack(anchor="w", fill="x", pady=(0, T.px(3)))
        round_box(w, radius=6)
        a = tk.Label(w, text=name, bg=acc["soft"], fg=T.TEXT, font=T.font(10), cursor="hand2", anchor="w")
        a.pack(side="left")
        c = tk.Label(w, text=f"{n} 筆　最新 run {r.run_id} ›", bg=acc["soft"], fg=legible(acc["text"], acc["soft"]), font=T.font(9), cursor="hand2")
        c.pack(side="right", padx=(T.px(30), 0))
        for x in (w, a, c):
            x.bind("<Button-1>", lambda e, i=r.run_id: show_run(app, i))
        Tooltip(w, f"看最新的{name}：run {r.run_id}　{r.exp_name or ''}")
        btns.append(w)
    _lab(f, "找功能：Ctrl+K（打「我想要…」）　不知道那是什麼：Shift+F1 再點它", 9, fg=T.MUTED).pack(anchor="w", pady=(T.px(8), 0))
    return f, btns
