"""這幾天量的，一頁看完（v2.218.0，v2.217.0 的建議 4；接著使用者 2026-12-31「量測數據我希望可以用日期區分」）。

清單用日期篩選、又沒有選資料的時候，右邊放清單那幾筆的小圖：順序、篩選都和左邊一樣，點一張就畫那一筆。
選了資料就是原本的圖；按清單下面的「清除」回到這裡。沒有多一個視窗、也沒有多一顆按鈕。
小圖和滑鼠停在清單上的同一個做法（背景畫、只留在記憶體）：一次一張、從最上面開始，換掉就停。
"""
from __future__ import annotations

import base64
import threading
import time
import tkinter as tk

from ..core import bgdraw as BG
from ..core import runfilter as RF
from ..core.quiet import swallowed as _swallowed
from . import icons as IC
from . import startpage as SP
from . import theme as T
from .colors import legible
from .widgets import ScrollFrame, Tooltip, one_line

MORE = 40                 # 一次放幾張；量很多的日子，最下面按「再放…」
FOOT = 40                 # 小圖下面那一行（編號、溫度、時間）加上上下的空白
WIDE, WIDEST, GAP = 232, 420, 10      # 一張至少、最多多寬（100 % 時的像素）、中間空多少


def wanted(app):
    """要不要換成小圖：他自己點了日期（不是開大的資料庫時自動只列最近 7 天）、清單裡有東西。"""
    return bool(app._date_filter) and not app._date_auto and bool(app.tree.get_children())


def ids_of(app):
    return [int(i) for i in app.tree.get_children() if str(i).isdigit()]


def follow(app):
    """篩選換了，右邊跟著換：選的還在 → 原本的圖；選的不是這幾天的 → 這幾天的小圖；沒有篩選了 → 起始頁。一樣的不重做，
    只補畫還在量、點數變多的那幾筆。"""
    if app._dead or app.db is None:
        return
    if app._day_making:                                              # 小圖正在排（排版時會順便做完排隊的事）：排好再看，不要疊兩層
        app.root.after(60, lambda: follow(app))
        return
    card = getattr(app, "_open_card", None)
    mine = getattr(card, "_lta_ids", None)
    if app.tree.selection():
        if card is not None:
            app._schedule_plot(20)
    elif wanted(app) if mine is None else (mine != ids_of(app) or not wanted(app)):
        app._welcome()
    elif mine is not None:
        card._lta_grown()


def show(app):
    """圖區換成這幾天的小圖，標題寫哪一天、幾筆。"""
    again = getattr(getattr(app, "_open_card", None), "_lta_ids", None) is not None      # 視窗大小變了，同一頁重排
    app._hide_open_card()
    app._no_result_rows()
    app._day_making = True
    try:
        if app._text_open and not again and not getattr(app, "_text_auto_closed", False):      # 沒有結果可以寫：高度留給小圖；選了資料再照原本的打開。重排時不要關掉他自己打開的
            app._text_auto_closed = True
            app._set_text_open(False, save=False)
        app.root.update_idletasks()                                  # 先排好再量圖區多大：不然卡片做好又要重做一次
        f, btns = build(app, app.canvas.get_tk_widget())
        one_line(app.plot_title, f._lta_head[0])
        one_line(app.plot_sub, f._lta_head[1])
        acc = T.ACCENTS[app.category]
        IC.put(app.plot_icon, "calendar", "◢", box=36, size=25, color=acc["main"], fill=acc["soft"], back=T.CARD)
        app._place_card(f, btns)
        at = getattr(app, "_day_at", None)
        if at and at[0] == f._lta_flt:                               # 看完一張回來、正在量多了一筆：停在原本捲到的地方
            f._lta_back(*at[1:])
        return f
    finally:
        app._day_making = False


def grid(room, high, n):
    """圖區多寬、多高、幾張 → (幾欄, 一張多寬, 小圖多高)。筆數少就放大到剛好不用捲；放不下的照最小的寬度排、往下捲。
    寬度取整到 8 的倍數：視窗拉一點點不用全部重畫。"""
    gap, most = T.px(GAP), max(1, (room + T.px(GAP)) // (T.px(WIDE) + T.px(GAP)))

    def size(cols):
        w = max(min((room - (cols - 1) * gap) // cols, T.px(WIDEST)) // 8 * 8, T.px(120))
        return w, int(w * 0.58)
    fit = [(size(c)[0], c) for c in range(1, min(most, max(n, 1)) + 1) if -(-n // c) * (size(c)[1] + T.px(FOOT) + gap) <= high]
    cols = max(fit)[1] if fit else most
    return (cols, *size(cols))


class _Painter:
    """一張一張在背景畫；畫好一張就放上去。關掉（stop）就不再畫後面的；都畫好了執行緒就結束，之後再加（「再放…」）再開一條。"""

    def __init__(self, app):
        self.app, self.jobs, self.done, self.stop, self.hold = app, [], 0, False, False
        self.on, self.lock = False, threading.Lock()
        self.of = (app.db, app.cache, app._thumb_png)

    def add(self, r, lab, size):
        with self.lock:
            self.jobs.append((r, lab, size))
            if self.on:
                return
            self.on = True
        self.app.root.after(120, lambda: BG.start(self._work, "day"))      # 等卡片都排好、畫面換過去了再開始

    def _next(self):
        while self.hold and not self.stop:                          # 選了一筆、正在算那張圖：先讓它
            time.sleep(0.05)
        with self.lock:
            if self.stop or self.done >= len(self.jobs):
                self.on = False
                return None
            self.done += 1
            return self.jobs[self.done - 1]

    def _work(self):
        app = self.app
        db, cache, have = self.of                                   # 中間換了檔案：這一份還是原本的，不會變成別的檔案同一個編號的圖
        for r, lab, size in iter(self._next, None):
            key = (int(r.run_id), r.n_points, "day", size, T.CARD)
            png = have.get(key)
            if png is None:
                try:
                    ds = cache.get(key[0]) or db.load(key[0])
                    png = app._thumb_png_bytes(ds, r, size=size, back=T.CARD, titled=False)
                except Exception:                                   # noqa: BLE001 — 這一筆畫不出來（沒有點、讀不到）：留空，其他照畫
                    png = b""
                app._keep_thumb(have, key, png)
                time.sleep(0.01)                                    # 讓介面先動
            app._queue.put(("call", (lambda _a, q=(lab, png): self._put(*q), None)))

    def _put(self, lab, png):
        try:
            if self.stop or not lab.winfo_exists():
                return
            if not png:
                lab.configure(text="沒有圖可以看（還沒有資料點）", fg=T.NOTE, font=T.font(8))
                return
            lab.image = tk.PhotoImage(master=self.app.root, data=base64.b64encode(png).decode("ascii"))
            lab.configure(image=lab.image)
        except tk.TclError:
            _swallowed()


def _tile(app, parent, r, name, size, acc, dated=False):
    """一張：小圖，下面是 run、和別筆不同的條件、幾點量的（dated：好幾天放在一起，連日期一起寫）。"""
    w, h = size
    at = str(r.start or "")
    at = (f"{int(at[5:7])}/{int(at[8:10])} " if dated and at[5:7].isdigit() and at[8:10].isdigit() else "") + at[11:16]
    b = SP._box(parent, acc, w + T.px(12), h + T.px(FOOT), r.run_id)
    foot = tk.Frame(b, bg=T.CARD)
    foot.pack(side="bottom", fill="x", padx=T.px(9), pady=(0, T.px(7)))
    tk.Label(foot, text=at, bg=T.CARD, fg=T.MUTED, font=T.font(8), bd=0, padx=0, cursor="hand2").pack(side="right")
    tk.Label(foot, text=str(r.run_id), bg=T.CARD, fg=legible(acc["text"], T.CARD), font=T.font(10, "bold"), bd=0, padx=0, cursor="hand2").pack(side="left")
    t = tk.Label(foot, text="", bg=T.CARD, fg=T.TEXT, font=T.font(9), anchor="w", width=1, bd=0, cursor="hand2")
    t.pack(side="left", fill="x", expand=True, padx=(T.px(7), T.px(6)))
    one_line(t, name)
    im = b._lta_pic = tk.Label(b, bg=T.CARD, bd=0, cursor="hand2")
    im.pack(side="top", fill="both", expand=True, padx=T.px(5), pady=(T.px(6), 0))
    SP._wire(app, b)
    Tooltip(im, f"run {r.run_id}　{r.mode_short}　{r.n_points} 點" + ("　（顏色：沿快軸微分取 log₁₀）" if r.is_2d else "") + f"\n{r.exp_name or ''}")
    return b, im


def _link(parent, text, cmd, acc):
    w = tk.Label(parent, text=text, bg=T.CARD, fg=legible(acc["text"], T.CARD), font=T.font(9, "underline"), cursor="hand2", anchor="w")
    w.bind("<Button-1>", lambda e: cmd())
    return w


def build(app, parent):
    """→ (整塊, [可以點的…])。整塊放滿圖區（_lta_fill）；標題、幾筆寫在圖的標題那裡（_lta_head）。"""
    from .dayrail import long_words, short_filter, span_of
    acc, flt, ids = T.ACCENTS[app.category], app._date_filter, ids_of(app)
    runs = [app.db.info(i) for i in ids]
    names = RF.tell_apart(runs)
    f = tk.Frame(parent, bg=T.CARD)
    span = span_of(runs) if flt[0] == "day" else ""
    f._lta_fill, f._lta_ids, f._lta_flt = True, ids, (app.db.path, flt)      # 換了檔案就不是同一頁：不要停在上一個檔案捲到的地方
    f._lta_head = (long_words(flt[1]) if flt[0] == "day" else short_filter(flt), "　・　".join(x for x in (f"{len(runs)} 筆", span, app.db.name) if x))
    top = tk.Frame(f, bg=T.CARD)
    top.pack(side="top", fill="x", padx=T.px(16), pady=(T.px(6), T.px(8)))
    _link(top, "看全部的日期", lambda: app.set_date_filter(None), acc).pack(side="right")
    tip = SP._lab(top, "", 9, fg=T.MUTED, width=1)
    tip.pack(side="left", fill="x", expand=True)
    one_line(tip, "點一張就畫；要疊好幾筆，在左邊的清單按住 Ctrl 或 Shift 選")
    sf = ScrollFrame(f, bg=T.CARD)
    sf.pack(fill="both", expand=True, padx=(T.px(16), T.px(4)), pady=(0, T.px(6)))
    plan = lambda wide, high: grid(max(wide - T.px(16 + 4 + 18), T.px(200)), high - top.winfo_reqheight() - T.px(20), len(runs))      # noqa: E731
    cols, w, h = plan(parent.winfo_width(), parent.winfo_height())
    f._lta_same = lambda wide, high: plan(wide, high) == (cols, w, h)
    size, gap = (w - T.px(12), h), T.px(GAP)
    paint = f._lta_paint = _Painter(app)
    btns, more, seen = [], [], {}

    def draw(r, im):
        seen[r.run_id] = (r.n_points, im)
        if r.setpoints and not app.run_is_empty(r):
            paint.add(r, im, size)
        else:
            paint._put(im, None)

    def grown():
        for i, (n, im) in list(seen.items()):
            r = app.db.info(i)
            if r.n_points != n:
                draw(r, im)

    def walk(k):
        if 0 <= k < len(btns):
            btns[k].focus_set()
        return "break"

    def at():
        return len(btns), sf.canvas.canvasy(0)

    def back(n, y):
        put(n)
        sf.update_idletasks()
        box = sf.canvas.bbox("all")
        if box and box[3] > 0:
            sf.canvas.configure(scrollregion=box)
            sf.canvas.yview_moveto(max(0.0, y / box[3]))

    def put(upto):
        for b in more:
            b.destroy()
        more.clear()
        for k in range(len(btns), min(upto, len(runs))):
            b, im = _tile(app, sf.body, runs[k], names.get(runs[k].run_id) or runs[k].mode_short, size, acc, dated=flt[0] != "day")
            b.grid(row=k // cols, column=k % cols, padx=(0, gap), pady=(0, gap), sticky="nw")
            for key, step in (("<Left>", -1), ("<Right>", 1), ("<Up>", -cols), ("<Down>", cols)):      # Tab 走到小圖之後用方向鍵走
                b.bind(key, lambda e, to=k + step: walk(to))
            btns.append(b)
            draw(runs[k], im)
        left = len(runs) - len(btns)
        if left:
            q = _link(sf.body, f"再放 {min(left, MORE)} 張（還有 {left} 筆）", lambda: put(len(btns) + MORE), acc)
            q.grid(row=len(btns) // cols + 1, column=0, columnspan=cols, sticky="w", pady=(T.px(2), T.px(8)))
            more.append(q)
    put(MORE)
    f._lta_more, f._lta_grown, f._lta_at, f._lta_back = (lambda: put(len(btns) + MORE)), grown, at, back
    f.bind("<Destroy>", lambda e: setattr(paint, "stop", True) if e.widget is f else None, add="+")
    return f, btns
