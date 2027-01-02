"""📘 說明：Ctrl+K「我想要…」搜尋、流程範本（一步一步帶著做）、範例資料。

文字內容在 lta/helptext.py；這裡只負責介面。第一次用到時才 import。
"""
from __future__ import annotations
from ..core.quiet import swallowed as _swallowed

import os
import tkinter as tk
from tkinter import ttk

from . import crumb
from . import theme as T


# ---------------------------------------------------------------------------
# 範例資料
# ---------------------------------------------------------------------------
from .examples import demo_path  # noqa: E402（範例資料庫的位置和示意圖共用）


def open_demo(app):
    """打開內建的合成示範資料庫（第一次用時建立）。是假資料，可以放心試每個功能。"""
    from .examples import _demo_db
    path = demo_path()
    if not os.path.exists(path):
        app.status("正在建立範例資料…", "busy")
        app.root.update_idletasks()
    path = _demo_db()
    app.open_db(path)
    app.status("已開啟範例資料（合成的假資料，可以放心試每個功能；Ctrl+K 搜尋功能）", "ok")


# ---------------------------------------------------------------------------
# 前往某個功能（自動切到對的 1D / 2D 種類）
# ---------------------------------------------------------------------------
def goto_feature(app, name):
    a = next((x for cat in app.analyses.values() for x in cat if x.name == name), None)
    if a is None:
        return False
    if app.db and getattr(app, "all_runs", None):          # 功能只適用另一種量測方式（例如 2 點的 FET）→ 自動切過去
        probes = sorted({r.probe for r in app.all_runs if a.accepts(r) and bool(r.is_2d) == (a.category == "2D")})
        if probes and app.probe not in probes:
            try:
                app.probe_bar.select(probes[0])
            except Exception:
                _swallowed()
    if a.category == "1D":
        kind = "1D"
    else:
        cur = f"2D:{app.cond.get('2D', 'all')}" if app.category == "2D" else None
        conds = list(a.conditions or ())
        if cur and (not conds or cur.split(":")[1] in conds):
            kind = cur
        else:
            kind = "2D:" + (conds[0] if conds else "field")
    try:
        app.kind_bar.select(kind)
    except Exception:
        _swallowed()
    if name not in getattr(app.features, "cards", {name: 1}):
        app._load_feature_list()
    try:
        app.features.select(name)
    except Exception:
        return False
    return True


def reveal_param(app, name, key):
    """v2.67.0：帶到某個功能的某個參數：切到那個功能、打開收起來的「進階設定」或小標題那一區、捲過去、閃一下。"""
    if not goto_feature(app, name):
        return False
    try:
        return bool(app.reveal_param(key))
    except Exception:
        return False


def reveal_aux(app, name, key, tries=40):
    """v2.169.0：「加畫…」這種輔助的開關不在參數區，在圖上方「輔助：」那一列——帶到那個功能，等圖畫好、那一列出來了，把那一顆框起來閃。"""
    if not goto_feature(app, name):
        return False
    a = next((x for lst in app.analyses.values() for x in lst if x.name == name), None)
    q = next((q_ for q_ in (a.params if a is not None else ()) if q_.key == key), None)
    if q is None:
        return False
    label = app._aux_label(q)

    def look(k=0):
        try:
            if app._aux_menu_btn.winfo_ismapped() and any(t == label for t, *_ in getattr(app, "_aux_items", None) or ()):      # 視窗矮：收在選單裡（v2.213.0）
                flash_box(app, app._aux_menu_btn)
                app.status(f"圖上方「＋ 加畫 ▾」選單裡的這一項：{label}（按一下加上，再按一下拿掉）", "info")
                return
            for top in (getattr(app, "_fix_flow", None), app.aux_bar):
                if top is None or not top.winfo_exists():
                    continue
                w = _find_text(top, "＋ " + label) or _find_text(top, "✓ " + label)
                if w is not None and w.winfo_ismapped():
                    flash_box(app, w)
                    app.status(f"圖上方「輔助：」這一顆：{label}（按一下加上，再按一下拿掉）", "info")
                    return
            if k < tries:
                app.root.after(150, look, k + 1)
            else:
                app.status(f"「{label}」在圖上方「輔助：」那一列；要先選適合的資料才會出現", "info")
        except tk.TclError:
            pass
    app.root.after(150, look)
    return True


def flash(widget, times=6, color=None):
    """把元件閃幾下（提示「按這裡」）。只對 tk 元件有效，ttk 元件會略過。"""
    color = color or T.ACCENTS["1D"]["main"]
    try:
        old = (widget.cget("highlightthickness"), widget.cget("highlightbackground"), widget.cget("highlightcolor"))
    except Exception:
        return

    def step(k):
        try:
            on = k % 2 == 0
            widget.configure(highlightthickness=3 if on else old[0], highlightbackground=color if on else old[1],
                             highlightcolor=color if on else old[2])
            if k < times:
                widget.after(260, lambda: step(k + 1))
        except Exception:
            _swallowed()
    step(0)


# ---------------------------------------------------------------------------
# 流程範本
# ---------------------------------------------------------------------------
class FlowGuide:
    """浮在右上角的小視窗：第 k / n 步、說明、「幫我做這一步」「上一步 / 下一步」。"""

    def __init__(self, app, name):
        from .. import helptext as H
        self.app, self.name, self.steps, self.k = app, name, H.FLOWS[name], 0
        old = getattr(app, "_flow", None)
        if old is not None:
            old.close()
        app._flow = self
        acc = T.ACCENTS[app.category]
        self.win = tk.Toplevel(app.root)
        self.win.title(f"流程範本：{name}")
        self.win.configure(bg=T.CARD, highlightthickness=2, highlightbackground=acc["main"])
        try:
            self.win.transient(app.root)
            self.win.attributes("-topmost", True)
        except Exception:
            _swallowed()
        head = tk.Frame(self.win, bg=acc["main"], padx=12, pady=6)
        head.pack(fill="x")
        ink = acc.get("on", "white")                      # 深色版面的主色是亮的：字用深的才看得清楚（v2.166.0）
        tk.Label(head, text=f"流程範本：{name}", bg=acc["main"], fg=ink, font=T.font(10, "bold")).pack(anchor="w")
        self.step_lab = tk.Label(head, text="", bg=acc["main"], fg=ink, font=T.font(8))
        self.step_lab.pack(anchor="w")
        from .widgets import scroll_dialog
        self._sf = scroll_dialog(self.win, max_frac=0.6)        # 說明很長、螢幕很小時可以用滾輪捲
        body = tk.Frame(self._sf.body, bg=T.CARD, padx=12, pady=8)
        body.pack(fill="both", expand=True)
        self.title_lab = tk.Label(body, text="", bg=T.CARD, fg=acc["text"], font=T.font(11, "bold"), anchor="w")
        self.title_lab.pack(anchor="w", fill="x")
        self.text_lab = tk.Label(body, text="", bg=T.CARD, fg=T.TEXT, font=T.font(9), justify="left",
                                 anchor="w", wraplength=T.px(300))
        self.text_lab.pack(anchor="w", fill="x", pady=(4, 8))
        bf = tk.Frame(body, bg=T.CARD)
        bf.pack(fill="x")
        self.prev_btn = ttk.Button(bf, text="← 上一步", style="Small.TButton", command=lambda: self.go(-1))
        self.prev_btn.pack(side="left")
        self.next_btn = ttk.Button(bf, text="下一步 →", style="Accent.TButton", command=lambda: self.go(1))
        self.next_btn.pack(side="right")
        ttk.Button(bf, text="幫我做這一步", style="Small.TButton", command=self.do_step).pack(side="right", padx=6)
        tk.Label(body, text="（關掉這個小視窗就結束；隨時可以自己操作）", bg=T.CARD, fg=T.NOTE,
                 font=T.font(8)).pack(anchor="w", pady=(6, 0))
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.win.bind("<Escape>", lambda e: self.close())
        self._place()
        self.show()

    def _place(self):
        try:
            self.win.update_idletasks()
            r = self.app.root
            x = r.winfo_rootx() + r.winfo_width() - self.win.winfo_reqwidth() - 24
            y = r.winfo_rooty() + T.px(90)
            self.win.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        except Exception:
            _swallowed()

    def show(self):
        title, text, _action = self.steps[self.k]
        n = len(self.steps)
        self.step_lab.configure(text=f"第 {self.k + 1} / {n} 步")
        self.title_lab.configure(text=title)
        self.text_lab.configure(text=text)
        self.prev_btn.state(["!disabled"] if self.k else ["disabled"])
        self.next_btn.configure(text="完成" if self.k == n - 1 else "下一步 →")
        self._sf.fit()
        self._place()
        self.do_step()

    def go(self, d):
        if self.k + d >= len(self.steps):
            self.app.status(f"流程範本「{self.name}」完成", "ok")
            self.close()
            return
        self.k = max(0, self.k + d)
        self.show()

    def do_step(self):
        """執行這一步的自動動作（切到對的功能、選資料），並把該按的地方閃一下。"""
        _t, _x, action = self.steps[self.k]
        app = self.app
        if not action or not app.db:
            if not app.db:
                app.status("先開一個資料庫（或 📘 說明 → 開啟範例資料），再按「幫我做這一步」", "warn")
            return
        kind, arg = action
        try:
            if kind == "category":
                app.kind_bar.select("1D" if arg == "1D" else "2D:field")
                flash(app.tree.master)
            elif kind == "feature":
                goto_feature(app, arg)
                flash(app.param_frame.master)
            elif kind == "select_first":
                rows = app.tree.get_children()
                if rows:
                    app.tree.selection_set(rows[:1])
                    app.tree.see(rows[0])
                    app._on_select()
                flash(app.tree.master)
            elif kind == "select_T":
                app.kind_bar.select("1D")
                rows = [i for i in app.tree.get_children() if app.db.info(int(i)).T_K is not None]
                if rows:
                    app.tree.selection_set(rows)
                    app._on_select()
                flash(app.tree.master)
            elif kind == "select_first_2d":
                arg, _, probe = str(arg).partition(":")            # "gate:2" = 2 點量測的閘極 2D
                if probe and probe != app.probe and any(r.probe == probe for r in app.all_runs):
                    app.probe_bar.select(probe)
                app.kind_bar.select(f"2D:{arg}")
                rows = app.tree.get_children()
                if rows:
                    app.tree.selection_set(rows[:1])
                    app._on_select()
                else:
                    app.status(f"這個資料庫沒有 2D {'磁場' if arg == 'field' else '電場'} 的資料", "warn")
                flash(app.tree.master)
            elif kind == "highlight":
                app.status("工具列的 💾 或 Ctrl+S 存圖", "ok")
        except Exception as e:
            app.status(f"這一步沒辦法自動做：{e}（可以照說明自己操作）", "warn")

    def close(self):
        try:
            self.win.destroy()
        except Exception:
            _swallowed()
        if getattr(self.app, "_flow", None) is self:
            self.app._flow = None


# ---------------------------------------------------------------------------
# Ctrl+K「我想要…」
# ---------------------------------------------------------------------------
def _entries(app):
    """搜尋清單：(標題, 說明, 搜尋用文字, 動作函式, 記次數的 key, 只帶我去的函式)。
    v2.67.0：多兩欄——key（用了幾次：feature: / flow: / howto: / action: / param:）、point（Shift+Enter：只帶過去、閃一下，不執行）。"""
    from .. import helptext as H
    out = []
    for cat, lst in app.analyses.items():
        for a in lst:
            f = H.feature(a.name) or {}
            text = " ".join([a.name, a.help or "", f.get("when", ""), f.get("keywords", ""), cat, a.group or "",
                             " ".join(p.label for p in a.params)])
            title = a.title(getattr(app, "probe", None))
            text += " " + " ".join((a.titles or {}).values())
            go = (lambda n=a.name: goto_feature(app, n))
            from ..core.flow import merge_of
            mg = merge_of(a.name)
            card = f" ›「{mg[0]}」卡片選「{mg[1]}」" if mg else ""
            from ..core.pipeline import DETAIL
            where = (f"左欄 ③ 分析功能 ›「{a.group}」那一組{card}" if a.name not in DETAIL.values() else
                     "圖上方「🧪 資料處理」的一步（「↗ 詳細」打開這個完整的功能）")
            out.append((f"{a.icon} {title}", f"在：{where}\n{cat}：{f.get('when') or a.help}",
                        text, go, f"feature:{a.name}", go))
    for name, steps in H.FLOWS.items():
        fn = (lambda n=name: FlowGuide(app, n))
        out.append((f"▶ 流程範本：{name}", " → ".join(s[0] for s in steps), name + " 流程 範本 教學 步驟", fn,
                    f"flow:{name}", fn))
    for name, h in H.HOWTO.items():                     # ❔ 怎麼做（v2.62.0）
        fn = (lambda n=name: HelpCenter(app, ("howto", n)))
        out.append((f"❔ 怎麼做：{name}", h["why"], " ".join([name, h["why"], " ".join(h["steps"]), h.get("keywords", ""),
                                                           "怎麼做 怎麼 說明 教學 how to"]), fn, f"howto:{name}", fn))
    acts = action_map(app)
    for title, desc, kw, code, where in H.ACTIONS:
        if code in acts:
            w = H.where_text(where)                       # v2.67.0：在哪裡（搜尋也比對區域的字）
            out.append((f"⚙ {title}", f"在：{w}\n{desc}", f"{title} {desc} {kw} {w}", acts[code], f"action:{code}",
                        (lambda wh=where: point_action(app, wh))))
    _param_entries(app, out)
    return out


def synonyms(app):
    """內建的同義字（helptext.SYNONYMS）＋ 使用者自己加的（功能地圖最下面「找不到的字」→「＋ 意思和…」）。"""
    from .. import helptext as H
    from ..core import findhelp as FH
    path = getattr(app, "synonyms_path", None)
    return tuple(H.SYNONYMS) + (FH.load_synonyms(path) if path else ())


def use(app, key):
    """用了一次（app.usage：yeep-core findhelp.UseLog；只存在這台電腦）。"""
    try:
        app.use(key)
    except Exception:
        _swallowed()


def _concepts(query, syn):
    """一口氣打好幾個意思（中間沒有空格）：「反轉磁場軸」= 磁場＋反過來，每個意思是一組同義字。只有一個意思 → 空的。"""
    q = str(query or "").lower()
    out = []
    for grp in syn:
        low = [str(g).lower() for g in grp]
        if any(len(g) >= 2 and not g.isascii() and g in q for g in low):
            out.append(low)
    return out if len(out) >= 2 else []


def _rank(app, items, query, fields, boost=None, limit=60):
    """找功能（yeep-core findhelp）：同義字、完全有的太少再容錯（打錯一個字）、用過的次數加分；boost(項目) 再乘一個倍數。"""
    from .. import helptext as H
    from ..core import findhelp as FH
    usage = getattr(app, "usage", None)
    syn = synonyms(app)
    ideas = _concepts(query, syn)

    def run(fuzzy):
        out = []
        for k, e in enumerate(items):
            sc = FH.score(query, fields(e), synonyms=syn, fuzzy=fuzzy)
            if sc <= 0:
                continue
            if ideas:                                        # v2.169.0：打的每個意思都有的排前面（以前只要有「磁場」兩個字就算，「反轉磁場軸」找到一堆只跟磁場有關的）
                low = [str(f or "").lower() for f in fields(e)]
                hit = [sum(any(v in f for v in grp) for grp in ideas) for f in (low[0], " ".join(low))]
                sc += 4.0 * max(0, hit[0] - 1) + 1.5 * max(0, hit[1] - 1)
            if boost is not None:
                sc *= boost(e)
            n = usage.count(e[4]) if usage is not None and len(e) > 4 and e[4] else 0
            out.append((-(sc + min(3.0, (n ** 0.5) / 2)), k, e))
        out.sort(key=lambda x: (x[0], x[1]))
        return [e for _s, _k, e in out]
    res = run(False)
    if len(res) < 3:
        res += [e for e in run(True) if not any(e is r for r in res)]
    return res[:limit]


def _miss(app, query):
    """找不到的字記下來（之後補同義字、說明）；回傳最接近的 3 個。"""
    try:
        app.misses.add(query)
    except Exception:
        _swallowed()


def top_used(app, items, k=6):
    """用最多的 k 個（有記到次數的才算），一樣多的比最近。"""
    usage = getattr(app, "usage", None)
    if usage is None:
        return []
    by_key = {e[4]: e for e in items if len(e) > 4 and e[4]}
    return [by_key[x] for x in usage.top(200) if x in by_key][:k]


def recent_used(app, items, k=4):
    usage = getattr(app, "usage", None)
    if usage is None:
        return []
    by_key = {e[4]: e for e in items if len(e) > 4 and e[4]}
    return [by_key[x] for x in usage.recent(200) if x in by_key][:k]


# ---------------------------------------------------------------------------
# 指給我看：區域、按鈕閃一下（ttk 的按鈕不能改框線 → 在外面畫一個閃的框）
# ---------------------------------------------------------------------------
def region_widget(app, code):
    """REGIONS 的代碼 → 畫面上那一區的元件（選單、設定視窗 → 打開它的按鈕；鍵盤 → None）。"""
    if code == "tools":
        return getattr(app, "tools_btn", None)
    if code == "settings":
        return _find_text(getattr(app, "_header", None) or app.root, "⚙ 設定")
    if code == "listmenu":
        return getattr(app, "tree", None)
    if code == "figure":
        cv = getattr(app, "canvas", None)
        try:
            return cv.get_tk_widget()
        except Exception:
            return None
    if code == "keys":
        return None

    def walk(w):
        r = getattr(w, "_lta_region", None)
        if isinstance(r, str) and r == code:
            return w
        try:
            kids = w.winfo_children()
        except Exception:
            kids = []
        for c in kids:
            hit = walk(c)
            if hit is not None:
                return hit
        return None
    return walk(app.root)


def _wtext(w):
    try:
        t = w.cget("text")
    except Exception:
        t = None
    if not isinstance(t, str):
        t = (getattr(w, "kw", None) or {}).get("text") if isinstance(getattr(w, "kw", None), dict) else None
    return str(t or "")


def _find_text(root, token):
    """root 底下第一個文字開頭是 token 的元件（按鈕、標籤、勾選框）。"""
    from .monoicons import mono                         # v2.83.0：單色圖示開著時，畫面上的字是換過的
    tok = mono(str(token or "").rstrip("…").strip())
    if not tok or root is None:
        return None
    stack = [root]
    while stack:
        w = stack.pop(0)
        if w is not root and mono(_wtext(w).strip()).startswith(tok):
            return w
        try:
            stack.extend(w.winfo_children())
        except Exception:
            _swallowed()
    return None


def flash_box(app, widget, times=6, color=None):
    """在元件外面畫一個會閃的框（任何元件都可以，ttk 按鈕也看得到）。回傳有沒有畫。"""
    if widget is None:
        return False
    color = color or T.ACCENTS[getattr(app, "category", "1D")]["main"]
    try:
        top = widget.winfo_toplevel()
        x = widget.winfo_rootx() - top.winfo_rootx()
        y = widget.winfo_rooty() - top.winfo_rooty()
        w, h = widget.winfo_width(), widget.winfo_height()
    except Exception:
        return False
    if not isinstance(w, int) or not isinstance(h, int) or w <= 1 or h <= 1:
        return False
    t = max(T.px(3), 2)
    bars = []
    try:
        for (bx, by, bw, bh) in ((x - t, y - t, w + 2 * t, t), (x - t, y + h, w + 2 * t, t),
                                 (x - t, y, t, h), (x + w, y, t, h)):
            f = tk.Frame(top, bg=color, width=bw, height=bh)
            f.place(x=bx, y=by)
            f.lift()
            bars.append(f)
    except Exception:
        return False
    app._flash_bars = bars                                # 測試用

    for f, (bx, by, bw, bh) in zip(bars, ((x - t, y - t, w + 2 * t, t), (x - t, y + h, w + 2 * t, t),
                                          (x - t, y, t, h), (x + w, y, t, h))):
        f._xy = (bx, by)

    def show(k):
        try:
            for f in bars:
                if k % 2 == 0:
                    f.place(x=f._xy[0], y=f._xy[1])
                    f.lift()
                else:
                    f.place_forget()
            if k < times:
                top.after(280, lambda: show(k + 1))
            else:
                for f in bars:
                    f.destroy()
        except Exception:
            _swallowed()
    show(0)
    return True


def point_region(app, code):
    """功能地圖「👁 指給我看」：那一區閃一下框線。鍵盤 → 狀態列說一聲。"""
    from .. import helptext as H
    w = region_widget(app, code)
    name = H.REGION_NAMES.get(code, code)
    if w is None:
        app.status(f"「{name}」：用鍵盤（沒有固定的位置）", "info")
        return False
    ok = flash_box(app, w)
    app.status(f"👁 {name}（閃框線的那一塊）", "info")
    return ok


def point_action(app, where):
    """Shift+Enter「只帶我去」：找到那個按鈕閃一下（在選單、設定視窗裡的：閃打開它的按鈕），不執行。"""
    from .. import helptext as H
    code, _d = H.split_where(where)
    box = region_widget(app, code)
    target = None
    if code not in ("tools", "settings", "listmenu", "keys", "figure"):
        target = _find_text(box, H.where_token(where))
        if target is None and code == "icons":         # 窄螢幕時按鈕只剩圖示（「📌」）→ 照完整的文字找
            tok = H.where_token(where).rstrip("…").strip()
            for k_, (full_, _short) in (getattr(app, "_icon_texts", {}) or {}).items():
                if tok and full_.startswith(tok):
                    target = (getattr(app, "_icon_btns", {}) or {}).get(k_)
                    break
    w = target if target is not None else box
    msg = f"👉 在：{H.where_text(where)}"
    key = _icon_key(app, target)
    if key is not None and not app.icon_shown(key):      # v2.76.0：收進選單的 → 閃那個選單；1D / 2D 才有的 → 說要切過去
        place = app.icon_where(key)
        if place in ("1D", "2D"):
            msg = f"👉「{_wtext(target).strip()}」只有 {place} 的圖有：先切到上面的「{place}」"
            w = getattr(app, "segment", None) or box
        else:
            w = app.menu_btn(place) or box
            msg = f"👉 在：圖上方那一排按鈕 › {app.MENU_TEXT.get(place, '')} ›「{_wtext(target).strip()}」"
    app.status(msg, "info")
    app._last_point_msg = msg                            # 測試用
    if w is None:
        return False
    return flash_box(app, w)


def _icon_key(app, widget):
    """圖上方那排按鈕的代碼（notes、clim…）；不是那排的 → None。"""
    if widget is None:
        return None
    for k, b in (getattr(app, "_icon_btns", {}) or {}).items():
        if b is widget:
            return k
    return None


def _controls(app):
    from .controls_ui import open_dialog
    return open_dialog(app)


def _square(app):
    """「複製方波的參數」：現在這張圖有就按；沒有就說怎麼選（v2.220.0）。"""
    f = next((f for t, f in getattr(getattr(app, "result", None), "actions", None) or [] if t == "複製方波的參數"), None)
    if f is None:
        app.status("先選正、負電流各一張 2D，開「二極體效應 JDE」；或同一個磁場的正、負 IV，開「正負對折比較」。正負差得不夠多的樣品不會有", "info")
        return None
    return f(app)


def _wave_page(app):
    """打開「±I 輪流切換」；清單上有方波就選最後一筆（v2.224.0）。"""
    from ..analysis1d import switch_pm
    runs = [r.run_id for r in app.all_runs if switch_pm._requires(r)]
    if not runs:
        app.status("這個檔案沒有方波（±I 輪流切換）的資料", "info")
        return None
    app.select_run_ids([max(runs)])
    return goto_feature(app, switch_pm.NAME)


def _wave(app):
    """正負 IV 疊在一起、標出方波的電流範圍（v2.221.0）；選的不是 1D 就說怎麼選。"""
    from ..analysis1d import repeat as RP
    infos = app._selected_infos()
    if not infos or any(getattr(i, "is_2d", False) for i in infos):
        app.status("先選同一個磁場的 0 → +I、0 → −I（1D），各一筆以上，再按一次", "info")
        return None
    return RP.open_wave(app)


def _mean(app):
    from ..core import meanof as MO
    MO.switch(not MO.on())(app)


def _scan_nb(app):
    """掃場 2D 的 notebook（v2.225.0）。"""
    from .scan_nb_ui import open_window
    return open_window(app)


def _jde_plan(app):
    """JDE 量測進度（v2.224.0）。"""
    from .jde_ui import open_progress
    return open_progress(app)


def action_map(app):
    """ACTIONS 的代碼 → 要做的事（Ctrl+K、說明中心「怎麼做」的「→ 打開」共用）。"""
    return {"save": app.save_figure, "export_cfg": app.edit_export, "auto_offset": app.auto_offset,
            "end_labels": lambda: (app.endlab_var.set(not app.endlab_var.get()), app._on_end_labels()),
            "stack_dir": lambda: (app.stack_var.set("由高溫往上" if app.stack_var.get() == "由低溫往上" else "由低溫往上"),
                                  app._on_stack_dir()),
            "settings_perf": lambda: app.open_settings(tab="資料與輸出"), "settings": app.open_settings,
            "jde_plan": lambda: _jde_plan(app), "demo": lambda: open_demo(app), "refresh": app.refresh, "undo": lambda: app.undo(None),
            "bugreport": app.bug_report, "symbols": app.edit_gate_roles, "channels": app.open_channels, "labels": app.edit_labels,
            "settinglog": app.show_setting_log, "copy": app.copy_figure, "submean": app.toggle_submean, "eraser": app.toggle_eraser,
            "raw": app.toggle_raw, "kink": app.toggle_kink, "post": app.post_menu,
            "volt_unit": lambda: app.status("電壓單位：圖上方「⚙ 通用・範圍」那一列（電流單位旁邊）", "info"),
            "aux": lambda: app.status("圖上方「輔助：」那一列按一下加上 / 拿掉" if app.aux_params() else "這個功能沒有輔助的標記", "info"),
            "spikefind": app.open_spike_finder, "spikes_io": lambda: app._eraser_menu(app.root.winfo_pointerx(), app.root.winfo_pointery()),
            "samegroup": lambda: app.select_same_group(int(app.tree.selection()[0])) if app.tree.selection() else
            app.status("先在清單選一筆", "info"), "holder": app.holder_menu, "copy_info": lambda: app.copy_run_info([int(i) for i in app.tree.selection()]),
            "snapshot": lambda: app.show_snapshot([int(i) for i in app.tree.selection()][:2]), "focus": app.toggle_focus,
            "rail": app.toggle_left_rail, "text": app.toggle_text,
            "pipeline": app.open_pipeline, "ai": app.open_ai,
            "notes": app.open_notes, "clim": app.open_clim, "weak": app.toggle_weak,
            "cuts": lambda: app._cuts_ui().cut_menu(app, app._icon_anchor("cut")),
            "stars": lambda: (app.only_star_var.set(True), app._on_mark_filter()),
            "fill_series": app.focus_fill_series,
            "only_sel": app.toggle_only_selected,
            "facet": lambda: (app.focus_search(), app.status("清單上面「只看」那一列：點一個溫度（磁場、閘極）只列那幾筆，再點一下拿掉", "info")),
            "crumb": lambda: crumb.popup(app) if app._crumb.winfo_manager() else app.status("先選資料畫一張圖：標題下面就會寫這個功能在左欄的哪一組", "info"),
            "search_value": lambda: (app._filter_entry.focus_set(),
                                     app.status("搜尋框：BG=20、BG=-20..20、TG=..0、T=1..2（名稱裡的值或溫度）", "info")),
            "cards_fold": lambda: app.set_cards_open(app.cards_compact()),
            "axis_range": app.focus_axis_range,
            "iac_ask": lambda: app.set_iac(None),
            "hidden_params": app.restore_hidden,
            "result_file": app.edit_export,
            "open_result": app.open_result_file,
            "telegram": app.open_telegram, "measure": app.open_measure, "clean_temp": app.clean_temp, "sync_now": app.sync_now, "queue_list": app.open_queue,
            "offline_mode": lambda: app.set_offline_mode(not app.offline_mode()), "cleanup": app.open_cleanup,
            "plugins": app.open_plugin_dir,
            "panels": app.show_all_panels, "cut_panel": app.toggle_cut_panel, "gatecal": app.edit_gate_cal, "lockin": app._lockin_fix, "lockin_amp": app.edit_lockin_amps,
            "pins": app.open_pins, "palette": lambda: CommandPalette(app), "more": lambda: app._group_menu("cmp"), "proc": lambda: app._toggle_work("proc", True), "shift": lambda: (app._toggle_work("proc", True), app._toggle_work("shift", True)),
            "align": lambda: (app._toggle_work("proc", True), app._press_proc("offset")), "out": lambda: app._toggle_work("out", True),
            "pick": app.focus_search, "picked": app.show_search_history, "code": app.copy_python, "methods": app.copy_methods, "figlang": app.toggle_fig_lang, "table": app.open_value_table, "fitplot": app.open_fit_plot, "group": app.group_menu, "history": app.open_history,
            "summary": lambda: app.open_summary(), "fridge": lambda: app.open_fridge(), "html": app.save_html_dialog,
            "tags": lambda: app.tag_dialog([int(i) for i in app.tree.selection()]), "relabel": lambda: app.edit_run_labels(),
            "mean": lambda: _mean(app), "datefilter": app.date_menu, "keysel": app._key_sel.hint, "dayrail": lambda: app.set_day_rail(not app.gui_settings.get("day_rail", True)), "autopage": lambda: _wave_page(app), "scan_nb": lambda: _scan_nb(app), "setrail": lambda: app.set_set_rail(not app.gui_settings.get("set_rail", True)), "controls": lambda: _controls(app), "square": lambda: _square(app), "wave": lambda: _wave(app),
            "plain": lambda: _plain_show(app),
            "uimode": lambda: app.set_ui_mode("完整" if app.ui_simple() else "簡單"), "shortcuts": lambda: app._cheats().show_shortcuts(app),
            "messages": lambda: app._cheats().show_messages(app),
            "paper": lambda: app.open_library("paper"), "papersheet": app.open_sheets, "sheetfree": app.open_sheets, "scalebar": app.open_sheets, "library": lambda: app.open_library(), "perf": app.open_perf_report,
            "settingspack": app.export_settings_pack,
            "dbpick": app.open_file, "nbpick": app.open_notebooks, "saverule": app.edit_export,
            "each_temp": app.add_each_temp, "basket": app.open_basket, "sampleview": app.open_sample_overview, "dark": app.toggle_dark, "rowsside": app.set_rows_side, "undock": app.undock_figure,
            "droppt": lambda: app.status("在 JDE、描出隨磁場變的 Ic 的圖上：點一下 = 刪掉那一點（再點放回）；斜著拖一個框 = 刪一段，框到好幾條線會問要刪哪一條", "info"),
            "paperfig": lambda: app.open_paper(),
            "stylepreset": lambda: app.status("「🎨 樣式」那一列最前面的下拉選單：螢幕／論文／簡報", "info"),
            "health": lambda: app.status("清單「量測」欄後面有 △ 的那幾筆可能有問題：滑鼠移到那一列看原因", "info"),
            "onlychanged": lambda: app.set_only_changed(), "midfocus": lambda: app.mid_focus("list"), "figtitle": lambda: app.focus_title(),
            "treecols": lambda: app.tree_cols_menu(app.tree.winfo_rootx() + 40, app.tree.winfo_rooty() + 10),
            "cardtable": lambda: app.copy_cards("excel"),
            "numfmt": lambda: app.status("數字欄可以打 1e-9、1n、1 nA、2.5k、500μ（參數名稱有單位就換成那個單位）", "info"),
            "map": lambda: HelpCenter(app, ("map", None)),
            "whatis": lambda: WhatIs(app),
            "run_menu": lambda: app._color_menu_at(app.tree),
            "set_theme": lambda: app.open_settings(tab="外觀"), "set_colors": lambda: app.open_settings(tab="數據顏色"),
            "set_data": lambda: app.open_settings(tab="資料與輸出"), "set_launch": lambda: app.open_settings(tab="啟動與安裝"),
            "set_update": lambda: app.open_settings(tab="更新"),
            "presets": lambda: app._preset_popup(app.preset_btn),
            "param_filter": lambda: (app._pf_entry.focus_set() if getattr(app, "_pf_shown", False) else app._toggle_filter_row() if getattr(app, "_pf_want", False) else
                                     app.status("這個功能的參數不多（9 個以上才有「⌕ 篩選參數」）", "info")),
            "intro": lambda: app.show_intro_tour(0),
            "step_bg": lambda: app.add_pipeline_step("bg"), "step_linearize": lambda: app.add_pipeline_step("linearize")}


def _param_entries(app, out):
    from .. import helptext as H
    # 參數：找得到「平滑」「門檻」就跳到那個功能（同名的參數合併成一項）
    params = {}
    for cat, lst in app.analyses.items():
        for a in lst:
            for p in a.params:
                tip = p.tip or H.tip(a.name, p.key)
                ent = params.setdefault(p.label, {"tip": tip, "where": [], "key": p.key, "sec": p.section,
                                                  "default": p.default, "aux": bool(getattr(p, "aux", False))})
                ent["where"].append(a.name)
    for label, ent in params.items():
        where = ent["where"]
        val = param_value(app, where[0], ent["key"])
        names = "、".join(f"「{w}」" for w in where[:3]) + ("等" if len(where) > 3 else "")
        sec = ent.get("sec") or ""
        loc = f"參數區 ›「{sec}」那一區" if sec else "參數區"
        fn = (lambda n=where[0], k=ent["key"]: reveal_param(app, n, k))
        if ent["aux"]:                                    # v2.169.0：以前寫「在參數區」，去了也找不到
            loc, val = "圖上方「輔助：」那一列（按一下加上）", None
            fn = (lambda n=where[0], k=ent["key"]: reveal_aux(app, n, k))
        shown = f" ＝ {val}" if val not in (None, "") else ""          # v2.67.0：現在的值（打數字、單位也找得到）
        out.append((f"　· {label}{shown}", f"參數，在 {names}的{loc}：{ent['tip']}" + (f"\n現在：{val}" if shown else ""),
                    f"{label} {ent['tip']} {sec} {val} 預設 {ent.get('default', '')}", fn, f"param:{label}", fn))
    return out


import re as _re
SET_RE = _re.compile(r"^(?P<what>.*?)\s*(?:改成|改為|設成|設為|設定成|=|＝|→|->)\s*(?P<val>\S.*)$")
TRUE_WORDS = ("開", "打開", "勾", "是", "true", "on", "yes", "✓", "1")
FALSE_WORDS = ("關", "關掉", "不勾", "否", "false", "off", "no", "✗", "0")


def parse_set(query):
    """Ctrl+K「門檻 改成 0.3」→ ("門檻", "0.3")；「改成 0.3」（沒寫哪個）→ ("", "0.3")；不是 → None。"""
    m = SET_RE.match(str(query or "").strip())
    if not m:
        return None
    what, val = m.group("what").strip(), m.group("val").strip()
    return (what, val) if val else None


def coerce_value(prm, text):
    """「改成 …」的字 → 這個參數可以用的值；不行 → ValueError（說為什麼）。"""
    t = str(text).strip()
    if prm.kind == "bool":
        if t.lower() in TRUE_WORDS:
            return True
        if t.lower() in FALSE_WORDS:
            return False
        raise ValueError(f"「{prm.label}」是勾選的，打「開」或「關」")
    if prm.choices:
        hit = [c for c in prm.choices if str(c) == t] or [c for c in prm.choices if t and t.lower() in str(c).lower()]
        if len(hit) != 1:
            raise ValueError(f"「{prm.label}」只能選：" + "、".join(map(str, prm.choices))[:120])
        return hit[0]
    if prm.kind in ("int", "float"):
        try:
            v = float(t.replace("，", "").replace(",", ""))
        except ValueError:
            raise ValueError(f"「{prm.label}」要數字，收到「{t}」")
        return int(v) if prm.kind == "int" and v == int(v) else v
    return t


def set_param_entries(app, items, what, val):
    """「改成 …」：符合 what 的參數 → 一筆筆「✎ 參數 改成 值」（Enter 直接改、Ctrl+Z 復原；Shift+Enter 只帶過去）。
    目前功能有的參數排前面；what 空白 = 目前功能的每個參數。"""
    cur = app.current.get(app.category) if hasattr(app, "current") else None
    params = [e for e in items if e[0].startswith("　·")]
    if what:
        params = _rank(app, params, what, lambda e: (e[0], "", e[2]))
    else:                                               # 沒寫哪個參數：目前功能的參數
        mine = {q.label for q in (cur.params if cur is not None else [])}
        params = [e for e in params if str(e[4])[len("param:"):] in mine]
    out = []
    seen = set()
    for e in params:
        label = e[4][len("param:"):] if str(e[4]).startswith("param:") else ""
        cands = [(a, q) for lst in app.analyses.values() for a in lst for q in a.params if q.label == label]
        if not cands:
            continue
        a, q = next(((a_, q_) for a_, q_ in cands if cur is not None and a_.name == cur.name), cands[0])
        if (a.name, q.key) in seen:
            continue
        seen.add((a.name, q.key))
        try:
            v = coerce_value(q, val)
            err = ""
        except ValueError as ex:
            v, err = None, str(ex)
        now = param_value(app, a.name, q.key)
        here = cur is not None and a.name == cur.name
        title = f"✎ {label} 改成 {val}" + ("" if here else f"（在「{a.title(getattr(app, 'probe', None))}」）")

        def go(a_=a, q_=q, v_=v, err_=err, label_=label):
            if err_:
                app.status(err_, "warn")
                return
            if cur is None or cur.name != a_.name:
                goto_feature(app, a_.name)
            app.set_params({q_.key: v_}, f"「{label_}」改成 {v_}（Ctrl+Z 復原）")
        desc = (err or f"Enter 直接改（現在 {now}；Ctrl+Z 復原）；Shift+Enter 只帶到那個參數") + "\n" + e[1]
        out.append((title, desc, e[2], go, e[4], e[5] if len(e) > 5 else e[3]))
        if len(out) >= 8:
            break
    return out


def param_value(app, name, key):
    """某個功能的某個參數現在的值（這個資料庫記住的，沒有就是預設）；找不到 → None。"""
    a = next((x for lst in app.analyses.values() for x in lst if x.name == name), None)
    if a is None:
        return None
    q = next((p for p in a.params if p.key == key), None)
    if q is None:
        return None
    try:
        v = (getattr(app, "saved_params", None) or {}).get(a.store_key, {}).get(key)
    except Exception:
        v = None
    if v is None:
        v = q.default
    if q.kind == "bool":
        return "✓" if v in (True, "True", "1", 1) else "✗"
    return str(v)


def _score(query, text):
    """每個關鍵字都要出現；出現在越前面分數越高。"""
    q = query.lower().split()
    t = text.lower()
    if not q:
        return 1.0
    total = 0.0
    for w in q:
        i = t.find(w)
        if i < 0:
            return 0.0
        total += 1.0 / (1 + i / 40)
    return total


class CommandPalette:
    def __init__(self, app, query=""):
        self.app = app
        old = getattr(app, "_palette", None)
        if old is not None:
            try:
                old.win.destroy()
            except Exception:
                _swallowed()
        app._palette = self
        self.items = _entries(app)
        try:                                            # 跟目前功能有關的「怎麼做」排前面（沒打字時列在最上面）
            from .. import helptext as H
            rel = H.related_howtos(app.current.get(app.category))
        except Exception:
            rel = []
        self.related = {f"❔ 怎麼做：{n}": len(rel) - k for k, n in enumerate(rel)}
        self.shown = []
        acc = T.ACCENTS[app.category]
        self.win = tk.Toplevel(app.root)
        self.win.title("我想要…")
        self.win.configure(bg=T.CARD, highlightthickness=2, highlightbackground=acc["main"], highlightcolor=acc["main"])      # 2D 的時候以前是 1D 的顏色
        try:
            self.win.transient(app.root)
        except Exception:
            _swallowed()
        w = T.px(620)
        tk.Label(self.win, text="🔍 我想要…（打關鍵字，例如：遲滯、Ic、電阻、平滑、存圖、論文尺寸）", bg=T.CARD,
                 fg=acc["text"], font=T.font(10, "bold"), anchor="w").pack(fill="x", padx=12, pady=(10, 4))
        self.var = tk.StringVar()
        self.entry = ttk.Entry(self.win, textvariable=self.var, font=T.font(11))
        self.entry.pack(fill="x", padx=12)
        foot = tk.Frame(self.win, bg=T.CARD)              # 說明和按鍵提示先佔好位置：說明長到三行時，縮的是清單，不是把最下面那一行擠掉
        foot.pack(side="bottom", fill="x", padx=12, pady=(0, 8))
        self.desc = tk.Label(self.win, text="", bg=T.CARD, fg=T.MUTED, font=T.font(9), justify="left", anchor="w",
                             wraplength=w - T.px(30))
        self.desc.pack(side="bottom", fill="x", padx=12, pady=(0, 4))
        box = tk.Frame(self.win, bg=T.CARD)
        box.pack(fill="both", expand=True, padx=12, pady=6)
        self.lb = tk.Listbox(box, font=T.font(10), activestyle="none", height=12, relief="flat", bg=T.CARD, fg=T.TEXT,
                             highlightthickness=1, highlightbackground=T.BORDER, highlightcolor=T.BORDER,
                             selectbackground=acc["soft"], selectforeground=T.TEXT)
        sb = ttk.Scrollbar(box, orient="vertical", command=self.lb.yview)
        from . import edges
        edges.attach(self.lb, sb.set)
        self.lb.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        from .widgets import Tooltip
        self.clear_btn = tk.Label(foot, text="清掉找過的", bg=T.CARD, fg=T.NOTE, font=T.font(8, "underline"), cursor="hand2")
        self.clear_btn.bind("<Button-1>", lambda e: self.forget(all_=True))
        Tooltip(self.clear_btn, "清掉「🕘 找過的」全部紀錄；只清一個：選到它按 Delete。紀錄只存在這台電腦，匯出設定不會帶出去")
        tk.Label(foot, text="↑ ↓ 選擇　Enter 直接做　Shift+Enter 只帶我去（閃一下在哪裡）　Esc 關閉", bg=T.CARD, fg=T.NOTE,
                 font=T.font(8)).pack(side="right")
        self.lb.bind("<Delete>", lambda e: self.forget())
        self.entry.bind("<Delete>", lambda e: self.forget() if not self.var.get() else None)
        self.var.trace_add("write", lambda *a: self.refresh())
        self.entry.bind("<Down>", lambda e: self.move(1))
        self.entry.bind("<Up>", lambda e: self.move(-1))
        self.entry.bind("<Return>", lambda e: self.run())
        self.entry.bind("<Shift-Return>", lambda e: (self.run(point=True), "break")[1])
        self.lb.bind("<Shift-Return>", lambda e: (self.run(point=True), "break")[1])
        self.lb.bind("<Double-Button-1>", lambda e: self.run())
        self.lb.bind("<<ListboxSelect>>", lambda e: self.describe())
        self.win.bind("<Escape>", lambda e: self.win.destroy())
        try:
            r = app.root
            self.win.geometry(f"{w}x{T.px(430)}+{r.winfo_rootx() + (r.winfo_width() - w) // 2}+{r.winfo_rooty() + T.px(80)}")
        except Exception:
            _swallowed()
        if query:                                       # v2.76.0：標題列「🔍 找功能」打的字帶過來（游標在最後）
            self.var.set(query)
            try:
                self.entry.icursor("end")
            except Exception:
                _swallowed()
        self.refresh()
        self.entry.focus_set()

    def refresh(self):
        """v2.67.0：沒打字 → 🕘 找過的（v2.143.0）、⭐ 常用、最近用過、跟目前功能有關的「怎麼做」、其他功能；打字 → 同義字、打錯一個字也找得到、
        用過的排前面；找不到 → 最接近的 3 個 ＋「🗺 看功能地圖」（找不到的字記下來）。"""
        q = self.var.get().strip()
        rel = getattr(self, "related", {})
        self.labels, self.nearest = {}, False
        self._forget_btn(not q)
        if not q:
            seen, parts = set(), []
            for title, tag, lst in (("🕘 找過的", "🕘 ", self.found_before(8)), ("⭐ 常用", "⭐ ", top_used(self.app, self.items, 6)),
                                    ("最近用過", "", recent_used(self.app, self.items, 4))):
                part = []
                for e in lst:
                    if id(e) not in seen:
                        seen.add(id(e))
                        part.append(e)
                        self.labels[id(e)] = tag + e[0].strip()
                        word = self.app.found.word(e[4]) if tag == "🕘 " else ""
                        if word and word not in e[0]:
                            self.labels[id(e)] = self.short_row(self.labels[id(e)]) + f"　← 找「{word}」"
                parts.append((title, part))
            rest = [it for it in self.items if not it[0].startswith("　·") and id(it) not in seen]
            rest.sort(key=lambda it: -(100 + rel[it[0]]) if it[0] in rel else 0)
            parts.append(("全部功能", rest[:max(60 - len(seen), 20)]))
            self._fill_parts(parts)
            self.describe()
            return
        else:
            ps = parse_set(q)
            sets = set_param_entries(self.app, self.items, ps[0], ps[1]) if ps else []
            if sets:                                    # v2.68.0：「門檻 改成 0.3」→ 選了直接改值（Ctrl+Z 復原）
                self.shown = sets
                self._rows = None
                self.lb.delete(0, "end")
                for it in self.shown:
                    self.lb.insert("end", it[0])
                self.lb.selection_set(0)
                self.describe()
                return
            self.shown = _rank(self.app, self.items, q, lambda e: (e[0], "", e[2]),
                               boost=lambda e: 1.0 if e[0].startswith("　·") else (2.0 if e[0] in rel else 1.6))
            self.shown = self._everyday_first(q, self.shown)
            by_key = {e[4]: e for e in self.items if len(e) > 4 and e[4]}
            before = [by_key[k] for k in self.app.found.matching(q) if k in by_key][:3]      # 以前打這個字最後去的地方 → 最上面
            for e in before:
                self.labels[id(e)] = "🕘 " + e[0].strip()
            self.shown = before + [e for e in self.shown if not any(e is b for b in before)]
            if not self.shown:                          # 找不到：最接近的 3 個 + 功能地圖
                from .. import helptext as H
                from ..core import findhelp as FH
                _miss(self.app, q)
                near = FH.nearest(self.items, q, lambda e: (e[0], "", e[2]), synonyms=synonyms(self.app), k=3)
                mp = next((e for e in self.items if e[4] == "action:map"), None)
                self.shown = near + ([mp] if mp is not None and mp not in near else [])
                self.nearest = True
                for e in near:
                    self.labels[id(e)] = "≈ " + e[0].strip()
        if q:                                           # v2.108.0：最後一項「在設定裡找」（設定頁裡的選項也找得到）
            self.shown = list(self.shown) + [(f"⚙ 在設定裡找「{q}」", "打開 ⚙ 設定，跳到含這個字的那一項（再按 Enter 找下一個）", q,
                                               lambda q=q: self.app.find_setting(q), "action:find_setting")]
        self._fill_grouped(grouped=bool(q) and not self.nearest and len(self.shown) > 5)
        self.describe()

    def found_before(self, k=8):
        """「🕘 找過的」：最近找到並選過的功能（這個版本還有的才列）。「在設定裡找」的也記得，選了再找一次。"""
        by_key = {e[4]: e for e in self.items if len(e) > 4 and e[4]}
        out = []
        for r in self.app.found.rows:
            e = by_key.get(r["key"])
            if e is None and r["key"].startswith("find_setting:"):
                q = r["key"].split(":", 1)[1]
                e = (f"⚙ 在設定裡找「{q}」", "打開 ⚙ 設定，跳到含這個字的那一項（再按 Enter 找下一個）", q, lambda q=q: self.app.find_setting(q), r["key"])
            if e is not None:
                out.append(e)
        return out[:k]

    def forget(self, all_=False):
        """Delete：選到的那一個不再列在「找過的」；all_ = 全部清掉。"""
        if all_:
            self.app.found.clear()
        else:
            i = self._sel_index()
            if i is None or not self.app.found.remove(self.shown[i][4]):
                return None
        self.refresh()
        return "break"

    def _forget_btn(self, on):
        if on and self.app.found.rows:
            self.clear_btn.pack(side="left")
        else:
            self.clear_btn.pack_forget()

    def _fill_parts(self, parts):
        """沒打字時的清單：每一段有標題（標題列選不到）。"""
        self.lb.delete(0, "end")
        self.shown, self._rows = [], []
        for title, part in parts:
            if not part:
                continue
            self._head_row(title, len(part))
            for e in part:
                self.lb.insert("end", self.labels[id(e)] if "　← 找「" in self.labels.get(id(e), "") else self._row_text(e))
                self._rows.append(len(self.shown))
                self.shown.append(e)
        first = next((i for i, r in enumerate(self._rows) if r is not None), None)
        if first is not None:
            self.lb.selection_set(first)

    def _head_row(self, title, n):
        self.lb.insert("end", f"── {title}（{n}）")
        self.lb.itemconfigure("end", foreground=T.NOTE, selectbackground=T.CARD, selectforeground=T.NOTE)
        self._rows.append(None)

    def _everyday_first(self, q, shown):
        """平常講的話（「字太小」「印出來」「變黑」）→ 真的要的那一項放最上面（v2.137.0，plain.EVERYDAY）。"""
        from .. import plain as P
        first = []
        for code in P.everyday(q):
            feat = code.startswith("feature:")
            e = next((e for e in self.items if (str(e[4] or "").startswith(code) if feat else str(e[4] or "") == "action:" + code)), None)
            if e is not None and e not in first:
                first.append(e)
        return first + [e for e in shown if e not in first]

    # v2.100.0（使用者建議 27）：打字搜尋的結果分組（功能／怎麼做／流程範本／動作與設定），每組有標題；
    # 組的順序照最符合的那一項（最好的結果還是在最上面），標題列選不到（上下鍵會跳過）
    GROUPS = (("feature", "📊 分析功能"), ("howto", "❔ 怎麼做"), ("flow", "▶ 流程範本"), ("action", "⚙ 動作與設定"),
              ("param", "🎛 參數"), ("", "其他"))

    @classmethod
    def group_of(cls, e):
        key = str(e[4] if len(e) > 4 and e[4] else "")
        kind = key.split(":", 1)[0]
        return kind if kind in {g for g, _t in cls.GROUPS} else ""

    ROW_MAX = 34                 # v2.102.0：一列最多幾個字（中文算 2），太長的只放前半段，完整的放在下面的說明

    @classmethod
    def short_row(cls, text):
        """「　· Ic 的定義（台階來源）　名稱: 正側線…」→「　· Ic 的定義（台階來源）…」。"""
        def width(t):
            return sum(2 if ord(c) > 0x2e80 else 1 for c in t)
        if width(text) <= cls.ROW_MAX * 2:
            return text
        lead = len(text) - len(text.lstrip(" 　·•≈"))
        body = text[lead:]
        for sep in ("　", " = ", "：", ": ", "＝"):
            i = body.find(sep)
            if i >= 4:
                body = body[:i]
                break
        out = text[:lead]
        for c in body:
            if width(out + c) > cls.ROW_MAX * 2 - 2:
                break
            out += c
        return out.rstrip() + "…"

    def _row_text(self, it):
        return self.short_row(self.labels.get(id(it), it[0]))

    def _fill_grouped(self, grouped=True):
        self.lb.delete(0, "end")
        self._rows = []
        if grouped:
            order, buckets, last = [], {}, ""
            for it in self.shown:
                g = last if it[0].startswith("　·") else self.group_of(it)     # 功能底下的參數跟著那個功能
                last = g
                if g not in buckets:
                    buckets[g] = []
                    order.append(g)
                buckets[g].append(it)
            self.shown = [it for g in order for it in buckets[g]]
            titles = dict(self.GROUPS)
            k = 0
            for g in order:
                self._head_row(titles.get(g, "其他"), len(buckets[g]))
                for it in buckets[g]:
                    self.lb.insert("end", self._row_text(it))
                    self._rows.append(k)
                    k += 1
        else:
            for k, it in enumerate(self.shown):
                self.lb.insert("end", self._row_text(it))
                self._rows.append(k)
        first = next((i for i, r in enumerate(self._rows) if r is not None), None)
        if first is not None:
            self.lb.selection_set(first)

    def _sel_index(self):
        """listbox 選的那一列 → self.shown 的第幾個（標題列 → None）。"""
        sel = self.lb.curselection()
        rows = getattr(self, "_rows", None)
        if not sel:
            return None
        if rows is None:
            return sel[0]
        return rows[sel[0]] if sel[0] < len(rows) else None

    def move(self, d):
        if not self.shown:
            return "break"
        rows = getattr(self, "_rows", None) or list(range(len(self.shown)))
        cur = (self.lb.curselection() or (0,))[0]
        new = cur
        while True:
            nxt = max(0, min(len(rows) - 1, new + d))
            if nxt == new:
                break
            new = nxt
            if rows[new] is not None:                    # 跳過分組的標題列
                break
        if rows[new] is None:
            new = cur
        self.lb.selection_clear(0, "end")
        self.lb.selection_set(new)
        self.lb.see(new)
        self.describe()
        return "break"

    def describe(self):
        idx = self._sel_index()
        if idx is not None and self.shown:
            e = self.shown[idx]
            usage = getattr(self.app, "usage", None)
            n = usage.count(e[4]) if usage is not None and len(e) > 4 and e[4] else 0
            head = f"找不到「{self.var.get().strip()}」；最接近的是這幾個（或看功能地圖）\n" if self.nearest else ""
            full = self.labels.get(id(e), e[0]).strip(" 　·•≈")
            if self._row_text(e).endswith("…") and full not in e[1]:          # 列上被截短 → 完整名稱放說明最上面
                head += full + "\n"
            self.desc.configure(text=head + e[1] + (f"\n（用過 {n} 次）" if n else ""))
        elif self.lb.curselection() and self.shown:
            self.desc.configure(text="")                  # 點到分組的標題列
        else:
            self.desc.configure(text="找不到；換個說法試試，例如「微分」「色圖」「閘極」" if self.var.get().strip() else "")

    def run(self, point=False):
        """Enter：直接做；Shift+Enter：只帶我去（切過去、閃一下那個按鈕，不執行）。"""
        idx = self._sel_index()
        if idx is None or not self.shown:
            return
        e = self.shown[idx]
        action = e[5] if point and len(e) > 5 and e[5] is not None else e[3]
        q = self.var.get().strip()
        key = f"find_setting:{q}" if len(e) > 4 and e[4] == "action:find_setting" else e[4] if len(e) > 4 else None
        self.win.destroy()
        self.app.found.add(key, q)                       # 記下打了什麼字、去了哪裡（下次打開就在最上面）
        if not point and len(e) > 4:
            use(self.app, e[4])
        try:
            action()
        except Exception as ex:
            self.app.status(f"沒辦法執行：{ex}", "warn")


# ---------------------------------------------------------------------------
# 📘 說明 選單
# ---------------------------------------------------------------------------
def _plain_show(app):
    from . import plainbar
    return plainbar.show(app)


def help_menu(app, widget):
    from .. import helptext as H
    m = tk.Menu(app.root, tearoff=0, font=T.font(10))
    from . import plainbar as _PLB
    m.add_command(label="ⓘ 看懂這張圖（白話說明）", command=lambda: _PLB.show(app))
    m.add_command(label="📖 說明中心：所有功能、參數、流程（F1）", command=lambda: HelpCenter(app))
    m.add_command(label="🔍 我想要…（Ctrl+K 搜尋功能與設定）", command=lambda: CommandPalette(app))
    m.add_command(label="🗺 功能地圖：每一區有什麼（按鈕、選單、參數在哪裡）", command=lambda: HelpCenter(app, ("map", None)))
    m.add_command(label="❓ 這是什麼？點畫面上任何地方（Shift+F1）", command=lambda: WhatIs(app))
    m.add_command(label="▶ 找功能的三個方法（30 秒小導覽）", command=lambda: app.show_intro_tour(0))
    m.add_command(label="❔ 怎麼做：手動調 B₀、holder、切線、色階…（一步一步）", command=lambda: app.show_howto(None))
    m.add_separator()
    fl = tk.Menu(m, tearoff=0, font=T.font(10))
    for name in H.FLOWS:
        fl.add_command(label=name, command=lambda n=name: FlowGuide(app, n))
    m.add_cascade(label="▶ 一步一步帶我做（流程範本）", menu=fl)
    m.add_command(label="📘 開啟範例資料（合成的假資料，可以放心試）", command=lambda: open_demo(app))
    m.add_command(label="❓ 顯示 / 收起每個功能的「怎麼用」", command=app._toggle_help)
    m.add_command(label="📄 完整使用說明（README）", command=app._open_readme)
    try:
        m.tk_popup(widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height())
    finally:
        m.grab_release()


# ---------------------------------------------------------------------------
# 📖 說明中心：所有功能、參數、流程（左邊目錄、右邊可以用滾輪捲動的說明頁）
# ---------------------------------------------------------------------------
INTRO = [
    ("三個步驟就能畫圖", [
        "① 量測方式：4 點量測（給 I 量 V，微分是 dV/dI）或 2 點量測（給 V 量 I，微分是 dI/dV；掃閘極是 dI/dV_g）",
        "② 圖的種類：1D 曲線、2D 磁場、2D 電場（閘極）",
        "③ 分析功能：常用的在上面；功能名稱會依 4 點 / 2 點自動換成對的寫法（dV/dI ↔ dI/dV）",
        "然後在中間的清單點資料（Ctrl / Shift 可以多選），圖就會畫出來"]),
    ("不知道要用哪個功能？", [
        "Ctrl + K：打關鍵字（例如 遲滯、Ic、電阻、閘極、3D），直接跳到那個功能或參數",
        "每個功能的參數區最上面有「怎麼用」說明卡（3 個步驟、示意圖、常見問題）",
        "參數旁邊的 ⓘ：滑鼠移上去看說明；也可以勾「參數說明直接寫在每個參數下面」",
        "流程範本：一步一步帶著做（例如 Ic vs T 完整流程、2 點 FET 與接觸電阻）",
        "❔ 怎麼做：常見操作一步一步（手動調 B₀、設定 holder、切線、色階…）；參數區小標題旁的 ❔ 直接打開那一則",
        "出錯時圖上方會出現解法按鈕（例如參數格式不對 → 一鍵恢復預設值）",
        "變灰的選項：目前的設定用不到（例如沒勾「顯示切線面板」時，切線相關的選項），後面會寫要先做什麼",
        "勾選框、下拉選單一改就馬上重畫；打字的欄位停手 0.7 秒才重畫",
        "改錯了？Ctrl+Z 一步一步復原（設定、逐筆設定、圖上拖曳都算；每個資料庫各一條、關掉也記得），Ctrl+Y 重做；狀態列「🕘 最近改的設定」可以直接挑一筆改回",
        "圖比較大時，圖上方的細進度條和「⏳ 繪圖中…」表示正在畫",
        "🧪 資料處理：平滑 → 背景相減 → 微分 → log … 一步一步疊起來，每一步可以開關、調順序，所有分析功能都用處理後的資料",
        "螢幕小？圖上方那排小按鈕（🎨 樣式、▦ 多張圖・大小、⚙ 通用・範圍）各自展開一列；左欄可以「◂ 縮成圖示」；"
        "說明卡會用了就按「✓ 我會用了，收起來」；文字結果按 ▸ 收起",
        "📘 說明 → 開啟範例資料：合成的假資料，可以放心試每個功能"]),
    ("常用快捷鍵", [
        "F1 說明中心　Ctrl+K 搜尋　Ctrl+S 存圖　F5 重新讀資料庫　Ctrl+Z / Ctrl+Y 復原 / 重做",
        "Ctrl+C 複製圖（直接貼到 PowerPoint / Word）　Ctrl+Shift+C 複製向量圖",
        "F11 專注模式：圖放到最大（也可以在圖的空白處點兩下），Esc 回來",
        "清單按 ↑ / ↓ 換下一筆並重畫；Shift + ↑ / ↓ 連著選，Ctrl + ↑ / ↓ 再加一筆，空白鍵拿掉現在這一筆",
        "Ctrl + 滾輪：放大 / 縮小滑鼠底下的圖（3D 圖也可以）；🏠 回到原本的範圍",
        "改標籤：在圖上的 X / Y / Z 軸標籤、色條標籤或標題上「點兩下」直接改名（只改這張圖）",
        "改圖例：在圖例的一項上「點兩下」改名，可以選這筆資料在所有圖都用這個名字；點一下 = 隱藏 / 顯示",
        "軸標籤：「✎ 軸名稱（所有圖）」一次改全部（例如 V → V_ds、I → I_ds、閘極 V_g）；「✎ 標題、軸標籤與範圍」只改目前這張圖",
        "3D 圖：按住滑鼠拖曳旋轉"]),
    ("電腦比較舊、覺得卡？", [
        "⚙ 設定 → 資料與輸出 → 舊電腦模式：抽點顯示、快取變小",
        "多條曲線的功能（3D 瀑布圖、疊圖）把「最多畫幾條」調小",
        "說明頁、示意圖都是用到才畫，不會拖慢開啟速度"]),
]


# ---------------------------------------------------------------------------
# 功能清單匯出（含用了幾次）、一頁速查表 PDF
# ---------------------------------------------------------------------------
def map_rows(app):
    """[(區域, 種類, 名稱, 用了幾次, 最後一次, 說明)]：功能地圖的每一項，照主視窗的順序。"""
    import time as _t
    from .. import helptext as H
    usage = getattr(app, "usage", None)

    def n_last(key):
        if usage is None:
            return 0, ""
        t = usage.last(key)
        return usage.count(key), (_t.strftime("%Y-%m-%d %H:%M", _t.localtime(t)) if t else "")
    by_region = {}
    for title, desc, _kw, code, where in H.ACTIONS:
        c, detail = H.split_where(where)
        by_region.setdefault(c, []).append((title, code, detail, desc))
    from ..core.registry import by_section
    basic_n = getattr(type(app), "ADV_BASIC", 6)
    p_counts = [usage.count(k) for k in usage.n if k.startswith("param:")] if usage is not None else []
    enough = sum(p_counts) >= 20                          # 參數改了 20 次以上才給建議（次數太少看不出什麼）
    hot = max(3, sorted(p_counts)[int(len(p_counts) * 0.75)] if p_counts else 3)

    def advice_param(n, basic):
        if not enough:
            return "（用的次數還太少，先不建議）"
        if basic and n == 0:
            return "很少用：可以收進進階"
        if not basic and n >= hot:
            return "常用：可以拿出來（參數上按右鍵 → 📌 釘到常用）"
        return ""
    rows = []
    for code, rname in H.REGIONS:
        if code == "left":
            for cat, lst in app.analyses.items():
                for a in lst:
                    n, last = n_last(f"feature:{a.name}")
                    rows.append((f"{rname} › {cat} ·{a.group}", "分析功能", a.name, n, last, (a.help or "").split("。")[0],
                                 "" if n or usage is None else "還沒用過"))
        elif code == H.PARAM_REGION:
            seen = set()
            for lst in app.analyses.values():
                for a in lst:
                    order = [q.key for q in by_section(list(a.global_params))]
                    for prm in a.params:
                        if prm.label in seen:
                            continue
                        seen.add(prm.label)
                        n, last = n_last(f"param:{prm.label}")
                        basic = prm.key in order[:basic_n]
                        rows.append((H.param_where(a, prm) + ("" if basic else " › 進階設定"), "參數", prm.label, n, last,
                                     prm.tip or H.tip(a.name, prm.key), advice_param(n, basic)))
        for title, acode, detail, desc in by_region.get(code, []):
            n, last = n_last(f"action:{acode}")
            rows.append((H.where_text(f"{code}: {detail}"), "按鈕 / 選單", title, n, last, desc,
                         "" if n or usage is None else "還沒用過"))
    return rows


def _month():
    import time as _t
    return _t.strftime("%Y-%m")


def monthly_advice(app):
    """這個月的整理（v2.68.0）：{"misses": [找不到的字], "demote": [(store, key, 名稱, 功能)], "pin": [...], "enough": bool}。
    只看用過的功能；已經 📌 / 收進進階的不再建議。參數一共改了 20 次以上才給參數建議（和功能清單 CSV 的「建議」一樣）。"""
    from ..core.registry import by_section
    usage = getattr(app, "usage", None)
    ml = getattr(app, "misses", None)
    out = {"misses": [m.get("q") for m in (ml.list() if ml is not None else [])], "demote": [], "pin": [], "enough": False}
    if usage is None:
        return out
    p_counts = [usage.count(k) for k in usage.n if k.startswith("param:")]
    out["enough"] = enough = sum(p_counts) >= 20
    if not enough:
        return out
    hot = max(3, sorted(p_counts)[int(len(p_counts) * 0.75)] if p_counts else 3)
    basic_n = getattr(type(app), "ADV_BASIC", 6)
    gs = getattr(app, "gui_settings", None) or {}
    seen = set()
    for lst in app.analyses.values():
        for a in lst:
            if usage.count(f"feature:{a.name}") <= 0 or a.store_key in seen:
                continue
            seen.add(a.store_key)
            params = list(a.global_params)
            if len(params) <= basic_n + 2:                 # 參數少的功能沒有「進階設定」
                continue
            pins = set((gs.get("pinned_params") or {}).get(a.store_key) or [])
            dems = set((gs.get("demoted_params") or {}).get(a.store_key) or [])
            order = [q.key for q in by_section(params)]
            for q in params:
                if q.key in pins or q.key in dems or q.per_item:
                    continue
                n = usage.count(f"param:{q.label}")
                basic = q.key in order[:basic_n]
                if basic and n == 0:
                    out["demote"].append((a.store_key, q.key, q.label, a.name))
                elif not basic and n >= hot:
                    out["pin"].append((a.store_key, q.key, q.label, a.name))
    return out


def monthly_due(app):
    """這個月還沒提醒過、而且有東西可以整理。"""
    gs = getattr(app, "gui_settings", None)
    if not isinstance(gs, dict) or gs.get("monthly_seen") == _month():
        return False
    adv = monthly_advice(app)
    return bool(adv["misses"] or adv["demote"] or adv["pin"])


def mark_monthly(app):
    gs = getattr(app, "gui_settings", None)
    if isinstance(gs, dict) and gs.get("monthly_seen") != _month():
        gs["monthly_seen"] = _month()
        try:
            from . import style as ST
            ST.save_settings(gs)
        except Exception:
            _swallowed()


def apply_advice(app, adv=None):
    """一鍵套用這個月的參數建議：收進進階 / 📌 釘到常用（先記下原本的，可以「↶ 復原上次套用」）。回傳套用了幾個。"""
    adv = adv or monthly_advice(app)
    gs = app.gui_settings
    pins = {k: list(v) for k, v in (gs.get("pinned_params") or {}).items()}
    dems = {k: list(v) for k, v in (gs.get("demoted_params") or {}).items()}
    app._advice_undo = ({k: list(v) for k, v in pins.items()}, {k: list(v) for k, v in dems.items()})
    n = 0
    for store, key, _l, _f in adv.get("demote", []):
        if key not in dems.setdefault(store, []):
            dems[store].append(key)
            n += 1
    for store, key, _l, _f in adv.get("pin", []):
        if key not in pins.setdefault(store, []):
            pins[store].append(key)
            n += 1
    gs["pinned_params"] = {k: v for k, v in pins.items() if v}
    gs["demoted_params"] = {k: v for k, v in dems.items() if v}
    try:
        from . import style as ST
        ST.save_settings(gs)
    except Exception:
        _swallowed()
    try:
        app._build_params()
    except Exception:
        _swallowed()
    app.status(f"🗓 套用了 {n} 個建議（說明中心「🗓 這個月的整理」可以復原；參數上按右鍵也能改回）", "ok")
    return n


def undo_advice(app):
    """復原上次「一鍵套用建議」。"""
    old = getattr(app, "_advice_undo", None)
    if not old:
        return False
    app.gui_settings["pinned_params"], app.gui_settings["demoted_params"] = old
    app._advice_undo = None
    try:
        from . import style as ST
        ST.save_settings(app.gui_settings)
        app._build_params()
    except Exception:
        _swallowed()
    app.status("已復原上次套用的建議", "ok")
    return True


def export_map_csv(app, path=None, ask=False):
    """功能清單（含用了幾次）存成 CSV（utf-8-sig：Excel 直接開不會亂碼）。回傳路徑；取消 → None。"""
    import csv
    if path is None:
        if not ask:
            return None
        from tkinter import filedialog
        path = filedialog.asksaveasfilename(parent=app.root, title="匯出功能清單", defaultextension=".csv",
                                            initialfile="LowTempAnalysis 功能清單.csv", filetypes=[("CSV", "*.csv")])
        if not path:
            return None
    rows = map_rows(app)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["在哪裡", "種類", "名稱", "用了幾次", "最後一次", "做什麼", "建議"])
        w.writerows(rows)
    app.status(f"⇩ 功能清單存好了：{os.path.basename(path)}（{len(rows)} 項）", "ok")
    return path


def export_map_pdf(app, path=None, ask=False):
    """功能地圖存成一頁 A4 橫的 PDF 速查表：每一區一個框（區名、裡面的按鈕 / 選單；分析功能照分組；參數只寫怎麼找）。"""
    from matplotlib.figure import Figure
    from matplotlib.patches import FancyBboxPatch
    from .. import helptext as H
    if path is None:
        if not ask:
            return None
        from tkinter import filedialog
        path = filedialog.asksaveasfilename(parent=app.root, title="存成速查表", defaultextension=".pdf",
                                            initialfile="LowTempAnalysis 功能地圖.pdf", filetypes=[("PDF", "*.pdf")])
        if not path:
            return None
    by_region = {}
    for title, _desc, _kw, _code, where in H.ACTIONS:
        c, detail = H.split_where(where)
        by_region.setdefault(c, []).append(f"{title}　→ {detail}")
    blocks = []
    for code, rname in H.REGIONS:
        if code == "left":
            lines = []
            for cat, lst in app.analyses.items():
                groups = {}
                for a in lst:
                    groups.setdefault(a.group, []).append(a.name.split("（")[0])
                lines += [f"{cat}·{g}：" + "、".join(v) for g, v in groups.items()]
            blocks.append((rname, lines))
        elif code == H.PARAM_REGION:
            blocks.append((rname, ["選了哪個功能就是它的參數，照小標題分區；F1 或 Ctrl+K 搜參數名稱會帶過去"]
                           + by_region.get(code, [])))
        elif by_region.get(code):
            blocks.append((rname, by_region[code]))
    fig = Figure(figsize=(11.69, 8.27))
    fig.text(0.02, 0.975, "LowTempAnalysis 功能地圖（F1 → 🗺 功能地圖；Ctrl+K 搜尋；Shift+F1 這是什麼？）",
             fontsize=11, weight="bold", va="top")
    cols = 3
    col_lines = [[] for _ in range(cols)]
    for name, lines in blocks:                       # 照順序填到最短的那一欄
        k = min(range(cols), key=lambda c: sum(len(b[1]) + 2 for b in col_lines[c]))
        col_lines[k].append((name, lines))
    total = max(sum(len(b[1]) + 2 for b in c) for c in col_lines) or 1
    fs = max(4.0, min(7.0, 0.92 * 8.27 * 72 / (total * 1.45)))
    step = fs * 1.45 / (8.27 * 72)
    for c, col in enumerate(col_lines):
        x0 = 0.02 + c * (0.96 / cols)
        y = 0.94
        for name, lines in col:
            h = (len(lines) + 1.3) * step
            fig.patches.append(FancyBboxPatch((x0, y - h), 0.96 / cols - 0.01, h, boxstyle="round,pad=0.004",
                                              transform=fig.transFigure, fill=False, lw=0.6, ec="#6b7280"))
            fig.text(x0 + 0.004, y - 0.6 * step, name, fontsize=fs + 0.5, weight="bold", va="center")
            for k, ln in enumerate(lines):
                t = ln if len(ln) <= 46 else ln[:45] + "…"
                fig.text(x0 + 0.008, y - (k + 1.6) * step, t, fontsize=fs, va="center")
            y -= h + step
    fig.savefig(path)
    app.status(f"⇩ 速查表存好了：{os.path.basename(path)}", "ok")
    return path


# ---------------------------------------------------------------------------
# ❓ 這是什麼？（Shift+F1）：點畫面上任何地方 → 那一區叫什麼、點到的東西做什麼、這一區還有什麼
# ---------------------------------------------------------------------------
class WhatIs:
    TAG = "LtaWhatIs"

    def __init__(self, app):
        self.app = app
        self.win = None
        self.tagged = []
        old = getattr(app, "_whatis", None)
        if old is not None:
            old.stop()
        app._whatis = self
        root = app.root
        root.bind_class(self.TAG, "<Button-1>", self._click)
        root.bind_class(self.TAG, "<Button-3>", lambda e: (self.stop(), "break")[1])

        def tag(w):
            try:
                tags = w.bindtags()
                if self.TAG not in tags:
                    w.bindtags((self.TAG,) + tuple(tags))
                    self.tagged.append(w)
                for c in w.winfo_children():
                    if not isinstance(c, tk.Toplevel):
                        tag(c)
            except Exception:
                _swallowed()
        tag(root)
        self._esc = root.bind("<Escape>", lambda e: self.stop(), add="+")
        try:
            root.configure(cursor="question_arrow")
        except Exception:
            _swallowed()
        app.status("❓ 這是什麼？點畫面上任何地方（按鈕不會被按到）；Esc 或右鍵取消", "info")

    def stop(self):
        for w in self.tagged:
            try:
                w.bindtags(tuple(t for t in w.bindtags() if t != self.TAG))
            except Exception:
                _swallowed()
        self.tagged = []
        try:
            self.app.root.configure(cursor="")
        except Exception:
            _swallowed()
        if getattr(self.app, "_whatis", None) is self:
            self.app._whatis = None

    def describe(self, w):
        """點到的元件 → (區域名稱, 點到的字, 它的說明, 這一區的其他功能)。"""
        from .. import helptext as H
        code = H.region_of(w)
        text = _wtext(w).strip()
        tip = ""
        tt = getattr(w, "_lta_tip", None)
        if tt is not None:
            try:
                tip = tt.text() if callable(tt.text) else str(tt.text or "")
            except Exception:
                tip = ""
        others = []
        for title, desc, _kw, acode, where in H.ACTIONS:
            c, detail = H.split_where(where)
            if c == code:
                others.append(title)
                tok = H.where_token(where).rstrip("…").strip()
                if not tip and text and tok and (text.startswith(tok) or (len(text) <= 3 and tok.startswith(text))):
                    tip = desc
        return code, H.REGION_NAMES.get(code, "（沒有分區的地方）"), text, tip, others

    def _click(self, event):
        self.stop()
        self.show(event.widget, event.x_root, event.y_root, event.x, event.y)
        return "break"

    FIG_PARTS = {
        "xaxis": ("X 軸", "在軸標籤上點兩下改名；範圍在「⚙ 通用・範圍」那一列改（或放大鏡框選）；Ctrl + 滾輪以滑鼠位置縮放"),
        "yaxis": ("Y 軸", "在軸標籤上點兩下改名；範圍在「⚙ 通用・範圍」改；1D 可以勾「Y 軸 log」"),
        "colorbar": ("色條（色階）", "在色條上點兩下或按「🎚 色階」：拖曳上下限、調 gamma；色盤在參數區的「色盤」"),
        "legend": ("圖例", "點一下圖例的一項隱藏 / 顯示那條線（線上的點一起藏；存圖、複製圖也不會有它）；拖曳搬位置；點兩下改名字（例如 1.6 K → 樣品 A）"),
        "axes": ("圖（座標區）", "滑鼠移上去左下角有座標；拖曳、Shift + 拖曳選範圍（看功能）；右上角「⧉ 複製」只複製這一張"),
        "title": ("標題", "點兩下改；整張圖的標題預設用資料名稱"),
        "figure": ("圖的空白處", "點兩下進專注模式（圖放到最大，F11 也可以）"),
    }

    def figure_part(self, x, y):
        """圖上 (x, y)（Tk 元件的像素，左上為原點）點到哪一部分：xaxis / yaxis / colorbar / legend / title / axes / figure。"""
        fig = getattr(self.app, "fig", None)
        if fig is None:
            return "figure"
        try:
            h = fig.canvas.get_width_height()[1]
            fx, fy = float(x), float(h - y)                    # matplotlib 的像素：左下為原點
            renderer = fig.canvas.get_renderer()
        except Exception:
            return "figure"
        for ax in fig.axes:
            try:
                leg = ax.get_legend()
                if leg is not None and leg.get_visible() and leg.get_window_extent(renderer).contains(fx, fy):
                    return "legend"
            except Exception:
                _swallowed()
        for ax in fig.axes:
            try:
                bb = ax.get_window_extent(renderer)
            except Exception:
                continue
            is_cb = bool(getattr(ax, "_colorbar", None)) or ax.get_label() == "<colorbar>"
            if bb.contains(fx, fy):
                return "colorbar" if is_cb else "axes"
            try:
                if ax.title.get_text() and ax.title.get_window_extent(renderer).contains(fx, fy):
                    return "title"
                tb = ax.get_tightbbox(renderer)
            except Exception:
                tb = None
            if tb is not None and tb.contains(fx, fy):
                if is_cb:
                    return "colorbar"
                if bb.x0 <= fx <= bb.x1 and fy < bb.y0:
                    return "xaxis"
                if bb.y0 <= fy <= bb.y1 and fx < bb.x0:
                    return "yaxis"
        return "figure"

    def param_of(self, w):
        """點到的元件是不是某個參數（標籤或輸入框，含裡面的小元件）→ 參數 key；不是 → None。"""
        pw = getattr(self.app, "_param_widgets", None) or {}
        chain, cur = [], w
        for _i in range(6):
            if cur is None:
                break
            chain.append(cur)
            try:
                cur = cur.master
            except Exception:
                break
        for key, pair in pw.items():
            if any(x is not None and x in chain for x in pair):
                return key
        return None

    def show(self, w, x=0, y=0, wx=None, wy=None):
        key = self.param_of(w)
        a = getattr(self.app, "current", {}).get(getattr(self.app, "category", ""), None)
        if key is not None and a is not None:          # v2.68.0：點到參數 → 直接打開那個參數的說明和「❔ 怎麼做」
            use(self.app, "action:whatis")
            self.last = ("params", "左邊：參數", key, "", [])
            return HelpCenter(self.app, ("param", (a.name, key)))
        code, rname, text, tip, others = self.describe(w)
        try:                                             # 點在圖裡面：說是軸、色條、圖例…，可以怎麼改
            cv = self.app.canvas.get_tk_widget()
        except Exception:
            cv = None
        if cv is not None and w is cv and wx is not None:
            part = self.figure_part(wx, wy)
            name, how = self.FIG_PARTS.get(part, self.FIG_PARTS["figure"])
            code, rname, text, tip = "figure", "右邊：圖", name, how
            from .. import helptext as _H
            others = [a[0] for a in _H.ACTIONS if a[4].startswith("figure:")]
        elif code == "text" or getattr(self.app, "text", None) is w:
            code, rname = "text", "右邊：圖下面的文字結果"
            text = "文字結果"
            tip = ("分析算出來的數字和說明：第一行是摘要；▸ 開頭的小標題點一下展開 / 收起那一段；⚠ 先寫一行短的，點那一列看整句（原因、怎麼處理）；"
                   "可以選取複製；「文字結果收起 / 展開」在標題列")
        use(self.app, "action:whatis")
        win = self.win = tk.Toplevel(self.app.root)
        win.title("❓ 這是什麼？")
        win.configure(bg=T.CARD, padx=12, pady=10)
        try:
            win.transient(self.app.root)
            win.geometry(f"+{max(int(x) - 40, 0)}+{max(int(y) + 16, 0)}")
        except Exception:
            _swallowed()
        acc = T.ACCENTS[getattr(self.app, "category", "1D")]
        wl = T.px(420)

        def lab(t, fg=None, font=None, pady=(0, 2)):
            x_ = tk.Label(win, text=t, bg=T.CARD, fg=fg or T.TEXT, font=font or T.font(10), anchor="w",
                          justify="left", wraplength=wl)
            x_.pack(fill="x", pady=pady)
            return x_
        lab(f"在：{rname}", fg=acc["text"], font=T.font(11, "bold"))
        if text:
            lab(f"點到的是「{text[:60]}」", font=T.font(10, "bold"), pady=(6, 0))
        lab(tip or "（這個沒有另外的說明；滑鼠停在按鈕上 0.6 秒也會跳說明）", fg=T.MUTED)
        if others:
            lab("這一區還有：" + "、".join(others[:12]) + ("…" if len(others) > 12 else ""), fg=T.MUTED, pady=(6, 0))
        bf = tk.Frame(win, bg=T.CARD)
        bf.pack(fill="x", pady=(8, 0))
        ttk.Button(bf, text="🗺 在功能地圖看", style="Small.TButton",
                   command=lambda: (win.destroy(), HelpCenter(self.app, ("map", None)))).pack(side="left")
        ttk.Button(bf, text="再點一個", style="Small.TButton",
                   command=lambda: (win.destroy(), WhatIs(self.app))).pack(side="left", padx=(6, 0))
        ttk.Button(bf, text="關閉", style="Small.TButton", command=win.destroy).pack(side="right")
        win.bind("<Escape>", lambda e: win.destroy())
        self.last = (code, rname, text, tip, others)        # 測試用
        return win


MAP_MINE_MIN = 3        # 功能地圖「只看我常用的」：用過幾次以上才列


class HelpCenter:
    """F1：所有功能的完整說明。左邊目錄（可搜尋），右邊說明頁用滾輪捲動；只畫目前那一頁（不會卡）。"""

    def __init__(self, app, start=None):
        from .widgets import ScrollFrame
        old = getattr(app, "_help_center", None)
        if old is not None:
            try:
                old.win.destroy()
            except Exception:
                _swallowed()
        app._help_center = self
        self.app = app
        self.acc = T.ACCENTS[app.category]
        self.win = win = tk.Toplevel(app.root)
        win.title("📖 說明中心")
        win.configure(bg=T.CARD)
        try:
            win.transient(app.root)
        except Exception:
            _swallowed()
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        w, h = min(T.px(980), int(sw * 0.9)), min(T.px(680), int(sh * 0.85))
        win.geometry(f"{w}x{h}+{max((sw - w) // 2, 0)}+{max((sh - h) // 3, 0)}")
        left = tk.Frame(win, bg=T.CARD, width=T.px(300))
        left.pack(side="left", fill="y", padx=(10, 0), pady=10)
        left.pack_propagate(False)
        tk.Label(left, text="🔍 找功能（例如 FET、3D、Ic、平滑）", bg=T.CARD, fg=self.acc["text"],
                 font=T.font(9, "bold"), anchor="w").pack(fill="x")
        self.q = tk.StringVar()
        ent = ttk.Entry(left, textvariable=self.q)
        ent.pack(fill="x", pady=(2, 6))
        box = tk.Frame(left, bg=T.CARD)
        box.pack(fill="both", expand=True)
        self.lb = tk.Listbox(box, font=T.font(10), activestyle="none", relief="flat", highlightthickness=1, bg=T.CARD, fg=T.TEXT,
                             highlightbackground=T.BORDER, selectbackground=self.acc["soft"], selectforeground=T.TEXT)
        sb = self._lb_bar = ttk.Scrollbar(box, orient="vertical", command=self.lb.yview)
        self.lb.configure(yscrollcommand=sb.set)
        self.lb.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.page = ScrollFrame(win, bg=T.CARD)
        self.page.pack(side="left", fill="both", expand=True, padx=10, pady=10)
        self._start = start
        self.entries = self._build_entries()
        self.shown = []
        self._img_jobs = {}
        self._pages, self._page_labels = {}, {}
        self.q.trace_add("write", lambda *a: self._fill())
        self.lb.bind("<<ListboxSelect>>", lambda e: self._on_pick())
        ent.bind("<Down>", lambda e: (self.lb.focus_set(), "break")[1])
        win.bind("<Escape>", lambda e: win.destroy())
        self._fill()
        self._pf = tk.Frame(self.page.body, bg=T.CARD)       # 視窗先出來，說明頁下一刻才畫（不會覺得按了沒反應）
        tk.Label(self._pf, text="載入中…", bg=T.CARD, fg=T.NOTE, font=T.font(10)).pack(anchor="w")
        self._pf.pack(fill="both", expand=True)
        self._labels = []
        first = start or ("intro", None)
        if start is None:
            try:
                if monthly_due(app):                     # v2.68.0：每個月第一次打開說明中心，先看這個月的整理（只提醒一次）
                    first = ("monthly", None)
            except Exception:
                _swallowed()

        def show_first():
            try:
                self._pf.destroy()
                self.open(first)
            except tk.TclError:
                pass
        win.after(15, show_first)
        ent.focus_set()

    # ---- 目錄
    def _build_entries(self):
        from .. import helptext as H, physics as PHY
        app = self.app
        out = [("🗺 功能地圖：每一區有什麼", ("map", None), "地圖 功能地圖 在哪裡 哪裡 找不到 位置 區域 按鈕 選單 map"),
               ("📌 開始之前：怎麼用這個軟體", ("intro", None), "開始 入門 快捷鍵 步驟 卡 慢 舊電腦")]
        a_ctx = self._context_analysis()
        rel = H.related_howtos(a_ctx)
        if rel:                                     # 跟目前的功能有關的先列（使用者 2026-12-16）
            out.append((f"— ❔ 和「{a_ctx.title(app.probe).split('（')[0]}」有關的怎麼做 —", None, ""))
            for name in rel:
                h = H.HOWTO[name]
                out.append((f"★ {name}", ("howto", name), " ".join([name, h["why"], h.get("keywords", "")])))
        self.related = rel
        usage = getattr(app, "usage", None)             # v2.67.0：你最常用的（這台電腦記的次數）
        if usage is not None:
            tops = []
            names = {a.name: a for lst in app.analyses.values() for a in lst}
            acts = {a[3]: k for k, a in enumerate(H.ACTIONS)}
            for key in usage.top(40):
                kind, _sep, arg = key.partition(":")
                if kind == "feature" and arg in names:
                    a = names[arg]
                    tops.append((f"⭐ {a.icon} {a.title(app.probe)}", ("feature", arg), a.name))
                elif kind == "howto" and arg in H.HOWTO:
                    tops.append((f"⭐ ❔ {arg}", ("howto", arg), arg))
                elif kind == "action" and arg in acts:
                    tops.append((f"⭐ ⚙ {H.ACTIONS[acts[arg]][0]}", ("action", acts[arg]), arg))
                if len(tops) >= 6:
                    break
            if tops:
                out.append(("— ⭐ 你最常用的（這台電腦記的次數）—", None, ""))
                out += tops
        out.append(("🗓 這個月的整理：找不到的字、參數建議", ("monthly", None), "整理 每月 建議 找不到 進階 常用 釘選 收進"))
        out.append(("— ❔ 怎麼做（常見操作一步一步）—", None, ""))
        for name, h in H.HOWTO.items():
            out.append((f"❔ {name}", ("howto", name), " ".join([name, h["why"], " ".join(h["steps"]),
                                                               " ".join(h.get("tips", [])), h.get("keywords", "")])))
        out.append(("— 流程範本（一步一步帶著做）—", None, ""))
        for name, steps in H.FLOWS.items():
            out.append((f"▶ {name}", ("flow", name), name + " " + " ".join(f"{a} {b}" for a, b, _ in steps)))
        for cat, lst in app.analyses.items():
            group = None
            for a in lst:
                if a.group != group:
                    group = a.group
                    out.append((f"— {cat} · {group} —", None, ""))
                f = H.feature(a.name) or {}
                text = " ".join([a.name, " ".join((a.titles or {}).values()), a.help or "", f.get("when", ""),
                                 f.get("keywords", ""), cat, " ".join(p.label for p in a.params), PHY.text(a.name)])
                out.append((f"{a.icon} {a.title(app.probe)}", ("feature", a.name), text))
        # v2.67.0：按鈕、選單（ACTIONS）和每個參數也找得到，頁面上寫在哪一區
        out.append(("— ⚙ 按鈕、選單、設定（寫在哪一區）—", None, ""))
        for k, (title, desc, kw, _code, where) in enumerate(H.ACTIONS):
            out.append((f"⚙ {title}", ("action", k), f"{title} {desc} {kw} {H.where_text(where)}"))
        out.append(("— · 參數（寫在哪個功能的哪一區）—", None, ""))
        seen = set()
        for lst in app.analyses.values():
            for a in lst:
                for prm in a.params:
                    if prm.label in seen:
                        continue
                    seen.add(prm.label)
                    out.append((f"· {prm.label}", ("param", (a.name, prm.key)),
                                f"{prm.label} {prm.tip or H.tip(a.name, prm.key)} {prm.section} 參數"))
        return out

    def _context_analysis(self):
        """說明中心的「目前的功能」：從某個功能的說明打開的就是那個功能，否則是主視窗現在選的功能。"""
        app = self.app
        start = getattr(self, "_start", None)
        if start and start[0] == "feature":
            hit = next((a for lst in app.analyses.values() for a in lst if a.name == start[1]), None)
            if hit is not None:
                return hit
        try:
            return app.current.get(app.category)
        except Exception:
            return None

    @staticmethod
    def _key_of(target):
        """說明中心的一項 → 記次數的 key（和 Ctrl+K 同一種）。"""
        if not target:
            return None
        kind, arg = target
        if kind == "feature":
            return f"feature:{arg}"
        if kind in ("howto", "flow"):
            return f"{kind}:{arg}"
        if kind == "action":
            from .. import helptext as H
            return f"action:{H.ACTIONS[arg][3]}"
        return None

    def _fill(self):
        """v2.67.0：打字 → 同義字、打錯一個字也找得到、用過的排前面；找不到 → 最接近的 3 個 ＋ 功能地圖。"""
        q = self.q.get().strip()
        self.lb.delete(0, "end")
        self.shown = []
        self.nearest = False
        if not q:
            rows = [(t, g) for t, g, _x in self.entries]
        else:
            items = [(t, g, x, None, self._key_of(g)) for t, g, x in self.entries if g is not None]
            hits = _rank(self.app, items, q, lambda e: (e[0], "", e[2]))
            if not hits:
                from .. import helptext as H
                from ..core import findhelp as FH
                _miss(self.app, q)
                near = FH.nearest(items, q, lambda e: (e[0], "", e[2]), synonyms=synonyms(self.app), k=3)
                rows = [(f"— 找不到「{q}」，最接近的 —", None)] + [("≈ " + e[0], e[1]) for e in near] + \
                    [("🗺 功能地圖：每一區有什麼", ("map", None))]
                self.nearest = True
            else:
                rows = [(e[0], e[1]) for e in hits]
        from ..core.textfit import fit_text
        from .wrapfix import measurer
        room, wide = T.px(300) - int(self._lb_bar.winfo_reqwidth()) - T.px(14), measurer(T.font(10))
        for title, target in rows:
            self.lb.insert("end", fit_text(title, room, wide))              # 放不下的寫「…」，不要切在捲軸後面（完整的名稱在右邊那一頁）
            if target is None:
                self.lb.itemconfigure("end", fg=T.NOTE)
            self.shown.append(target)
        if q:
            first = next((k for k, t in enumerate(self.shown) if t), None)
            if first is not None:
                self.lb.selection_set(first)
                self.open(self.shown[first])

    def _on_pick(self):
        sel = self.lb.curselection()
        if not sel:
            return
        t = self.shown[sel[0]]
        if t is None:                      # 分組標題不能選
            self.lb.selection_clear(sel[0])
            return
        self.open(t)

    # ---- 說明頁
    def _clear(self):
        """每一頁是自己的框：看過的頁留著（切回來直接顯示，不用重建）。"""
        for pf in self._pages.values():
            pf.pack_forget()
        self._pf = tk.Frame(self.page.body, bg=T.CARD)
        self._pf.pack(fill="both", expand=True)
        self._labels = []
        if not getattr(self, "_bound", False):
            self.page.body.bind("<Configure>", self._rewrap, add="+")
            self._bound = True

    def _rewrap(self, e=None):
        w = max(self.page.canvas.winfo_width() - T.px(30), T.px(260))
        for lab in getattr(self, "_labels", []):
            try:
                lab.configure(wraplength=w)
            except tk.TclError:
                pass

    def _lab(self, text, fg=None, font=None, pady=(0, 2), padx=0):
        w = tk.Label(self._pf, text=text, bg=T.CARD, fg=fg or T.TEXT, font=font or T.font(10),
                     justify="left", anchor="w", wraplength=T.px(560))
        w.pack(anchor="w", fill="x", pady=pady, padx=padx)
        self._labels.append(w)
        return w

    def _head(self, text):
        return self._lab(text, fg=self.acc["text"], font=T.font(11, "bold"), pady=(12, 3))

    def _link(self, text, cmd):
        w = tk.Label(self._pf, text=text, bg=T.CARD, fg=self.acc["text"], cursor="hand2",
                     font=T.font(10, "underline"), anchor="w")
        w.pack(anchor="w", pady=2)
        w.bind("<Button-1>", lambda e: cmd())
        return w

    def open(self, target):
        kind, arg = target
        key = (kind, arg)
        if key in self._pages:
            for pf in self._pages.values():
                pf.pack_forget()
            self._pf = self._pages[key]
            self._labels = self._page_labels.get(key, [])
            self._pf.pack(fill="both", expand=True)
        else:
            self._clear()
            try:
                getattr(self, f"_page_{kind}")(arg)
            except Exception as e:
                self._lab(f"這一頁畫不出來：{e}", fg=T.MUTED)
            self._pages[key] = self._pf
            self._page_labels[key] = self._labels
            if len(self._pages) > 15:                    # 最多留 15 頁
                old = next(k for k in self._pages if k != key)
                self._pages.pop(old).destroy()
                self._page_labels.pop(old, None)
        self.page.to_top()
        self.win.after(50, self._rewrap)

    def _page_monthly(self, _):
        """🗓 這個月的整理：找不到的字（＋ 加同義字）、參數建議（收進進階 / 拿出來），一鍵套用。"""
        app = self.app
        adv = monthly_advice(app)
        self.monthly = adv                                   # 測試用
        mark_monthly(app)
        self._lab("🗓 這個月的整理", fg=self.acc["text"], font=T.font(15, "bold"), pady=(0, 4))
        self._lab("照這台電腦記的使用次數整理（不上傳）：每個月第一次打開說明中心時提醒一次，之後在左邊目錄「🗓 這個月的整理」也看得到。",
                  fg=T.MUTED)
        n_d, n_p = len(adv["demote"]), len(adv["pin"])
        self._head(f"參數的建議（收進進階 {n_d} 個、拿出來 {n_p} 個）")
        if not adv["enough"]:
            self._lab("參數改的次數還太少（20 次以上才建議），先照原本的樣子用", fg=T.MUTED)
        for store, key, label, fname in adv["demote"][:12]:
            self._lab(f"↓ 很少用，收進進階：「{label}」（{fname}）", padx=(6, 0))
        for store, key, label, fname in adv["pin"][:12]:
            self._lab(f"↑ 常用，拿出來放最上面：「{label}」（{fname}）", padx=(6, 0))
        if n_d or n_p:
            bf = tk.Frame(self._pf, bg=T.CARD)
            bf.pack(anchor="w", pady=(6, 2))
            self.apply_btn = ttk.Button(bf, text=f"✓ 一鍵套用這 {n_d + n_p} 個建議", style="Accent.TButton",
                                        command=lambda: (apply_advice(app, adv), self._pages.pop(("monthly", None), None),
                                                         self.open(("monthly", None))))
            self.apply_btn.pack(side="left")
            if getattr(app, "_advice_undo", None):
                ttk.Button(bf, text="↶ 復原上次套用", style="Small.TButton",
                           command=lambda: (undo_advice(app), self._pages.pop(("monthly", None), None),
                                            self.open(("monthly", None)))).pack(side="left", padx=(6, 0))
            self._lab("套用 = 照建議 📌 釘到常用 / 收進進階（每個功能各自記）；隨時可以在參數上按右鍵改回來", fg=T.MUTED,
                      font=T.font(9))
        elif getattr(app, "_advice_undo", None):
            ttk.Button(self._pf, text="↶ 復原上次套用", style="Small.TButton",
                       command=lambda: (undo_advice(app), self._pages.pop(("monthly", None), None),
                                        self.open(("monthly", None)))).pack(anchor="w", pady=(4, 0))
        self._misses_section()

    def _page_intro(self, _):
        self._lab("📖 說明中心", fg=self.acc["text"], font=T.font(15, "bold"), pady=(0, 6))
        self._lab("左邊選一個功能看完整說明（什麼時候用、要選的資料、步驟、怎麼看結果、示意圖、每個參數的意思）。"
                  "這一頁和每個說明頁都可以用滑鼠滾輪往下捲。", fg=T.MUTED)
        self._link("🗺 功能地圖：每一區有什麼（找不到按鈕、參數在哪裡時看這裡）", lambda: self.open(("map", None)))
        for title, lines in INTRO:
            self._head(title)
            for t in lines:
                self._lab("• " + t, padx=(6, 0))

    def _page_howto(self, name):
        from .. import helptext as H
        h = H.HOWTO[name]
        self._lab(f"❔ 怎麼做：{name}", fg=self.acc["text"], font=T.font(14, "bold"), pady=(0, 4))
        self._lab(h["why"], fg=T.MUTED)
        self._head("步驟")
        for k, st in enumerate(h["steps"]):
            self._lab(f"{k + 1}. {st}", padx=(6, 0), pady=(0, 3))
        if h.get("tips"):
            self._head("小提示")
            for t in h["tips"]:
                self._lab("• " + t, padx=(6, 0))
        bar = tk.Frame(self._pf, bg=T.CARD)
        bar.pack(anchor="w", pady=(12, 2))
        if h.get("feature") and any(a.name == h["feature"] for lst in self.app.analyses.values() for a in lst):
            ttk.Button(bar, text="→ 前往這個功能", style="Accent.TButton",
                       command=lambda: (goto_feature(self.app, h["feature"]), self.win.lift())).pack(side="left")
        act = action_map(self.app).get(h.get("action") or "")
        if act is not None:
            ttk.Button(bar, text="→ 打開", style="Accent.TButton", command=act).pack(side="left", padx=(6, 0))
        ttk.Button(bar, text="📋 複製這段說明", style="Ghost.TButton",
                   command=lambda: self.app.copy_text(H.howto_text(name), "已複製這段說明")).pack(side="left", padx=(6, 0))
        others = [n for n in H.HOWTO if n != name]
        self._head("其他「怎麼做」")
        for n in others:
            self._link(f"❔ {n}", lambda n=n: self.open(("howto", n)))

    def _page_flow(self, name):
        from .. import helptext as H
        self._lab(f"▶ 流程範本：{name}", fg=self.acc["text"], font=T.font(14, "bold"), pady=(0, 6))
        for k, (title, text, _a) in enumerate(H.FLOWS[name]):
            self._head(f"第 {k + 1} 步：{title}")
            self._lab(text)
        ttk.Button(self._pf, text="▶ 開始這個流程（小視窗會一步一步帶著做）", style="Accent.TButton",
                   command=lambda: (self.win.destroy(), FlowGuide(self.app, name))).pack(anchor="w", pady=12)

    # ---- v2.67.0：🗺 功能地圖、按鈕 / 參數在哪裡
    def _go_link(self, text, cmd, detail=""):
        """一行：藍字（點了帶過去）＋ 灰字的位置細節。"""
        row = tk.Frame(self._pf, bg=T.CARD)
        row.pack(anchor="w", fill="x", padx=(8, 0), pady=1)
        lk = tk.Label(row, text=text, bg=T.CARD, fg=self.acc["text"], cursor="hand2", font=T.font(10, "underline"),
                      anchor="w")
        lk.pack(side="left")
        lk.bind("<Button-1>", lambda e: cmd())
        if detail:
            d = tk.Label(row, text="　" + detail, bg=T.CARD, fg=T.MUTED, font=T.font(9), anchor="w", justify="left",
                         wraplength=T.px(420))
            d.pack(side="left", fill="x", expand=True)
            self._labels.append(d)
        return lk

    def _region_head(self, code, name):
        """一區的標題 ＋「👁 指給我看」（主視窗那一區閃一下框線）。"""
        row = tk.Frame(self._pf, bg=T.CARD)
        row.pack(anchor="w", fill="x", pady=(12, 3))
        h = tk.Label(row, text=name, bg=T.CARD, fg=self.acc["text"], font=T.font(11, "bold"), anchor="w",
                     justify="left", wraplength=T.px(460))
        h.pack(side="left")
        self._labels.append(h)
        if code != "keys":
            eye = tk.Label(row, text="👁 指給我看", bg=T.CARD, fg=T.MUTED, cursor="hand2", font=T.font(9, "underline"))
            eye.pack(side="left", padx=(8, 0))
            eye.bind("<Button-1>", lambda e, c=code: point_region(self.app, c))
            self.eyes = getattr(self, "eyes", {})
            self.eyes[code] = eye
        return h

    def _run_action(self, k):
        from .. import helptext as H
        code = H.ACTIONS[k][3]
        fn = action_map(self.app).get(code)
        if fn is None:
            return False
        use(self.app, f"action:{code}")
        try:
            fn()
        except Exception as e:
            self.app.status(f"沒辦法打開：{e}", "warn")
            return False
        return True

    def _page_map(self, _):
        """主視窗由上往下、由左往右：每一區有哪些功能、按鈕、設定；點了帶過去（參數會打開那一區、閃一下）。"""
        from .. import helptext as H
        app = self.app
        self._lab("🗺 功能地圖：每一區有什麼", fg=self.acc["text"], font=T.font(15, "bold"), pady=(0, 4))
        self._lab("照主視窗由上往下、由左往右排。藍字點了帶你過去（參數會打開收起來的那一區、閃一下）；"
                  "每一區標題旁的「👁」閃一下那一區在主視窗的哪裡。左邊的搜尋也找得到每個按鈕、參數，說明頁會寫它在哪一區。",
                  fg=T.MUTED)
        bar = tk.Frame(self._pf, bg=T.CARD)
        bar.pack(anchor="w", pady=(4, 2))
        b1 = ttk.Button(bar, text="⇩ 匯出功能清單（含用了幾次，CSV）", style="Small.TButton",
                        command=lambda: export_map_csv(app, ask=True))
        b1.pack(side="left")
        b2 = ttk.Button(bar, text="⇩ 存成一頁速查表（PDF）", style="Small.TButton",
                        command=lambda: export_map_pdf(app, ask=True))
        b2.pack(side="left", padx=(6, 0))
        try:
            from .widgets import Tooltip
            Tooltip(b1, "每一區的按鈕、選單、分析功能、參數，和這台電腦記的用了幾次、最後一次；"
                        "要決定哪些放常用、哪些收進進階、哪些可以合併時看這個")
            Tooltip(b2, "功能地圖存成一頁 A4（橫）的 PDF：每一區一個框，可以印出來貼在量測電腦旁邊")
        except Exception:
            _swallowed()
        mine = bool(app.gui_settings.get("map_mine")) if isinstance(getattr(app, "gui_settings", None), dict) else False
        self.mine_var = tk.BooleanVar(value=mine)
        cb = ttk.Checkbutton(bar, text=f"只看我常用的（用過 {MAP_MINE_MIN} 次以上）", variable=self.mine_var,
                             command=self._toggle_mine)
        cb.pack(side="left", padx=(12, 0))
        u = getattr(app, "usage", None)

        def often(key):
            return not mine or (u is not None and u.count(key) >= MAP_MINE_MIN)
        by_region = {}
        for k, act in enumerate(H.ACTIONS):
            code, detail = H.split_where(act[4])
            if often(f"action:{act[3]}"):
                by_region.setdefault(code, []).append((k, act[0], detail))
        self.map_regions = []                              # 測試用：畫出來的區
        self.map_items = 0
        if mine:
            self._lab("只列這台電腦用過 " + str(MAP_MINE_MIN) + " 次以上的功能、按鈕、參數（取消勾選看全部）",
                      fg=self.acc["text"], font=T.font(9, "bold"), pady=(2, 0))
        for code, rname in H.REGIONS:
            if code == "left":
                feats = [(cat, a) for cat, lst in app.analyses.items() for a in lst if often(f"feature:{a.name}")]
                if not feats:
                    continue
                self._region_head(code, rname)
                self.map_regions.append(code)
                for cat, lst in app.analyses.items():
                    group = None
                    for a in lst:
                        if not often(f"feature:{a.name}"):
                            continue
                        self.map_items += 1
                        if a.group != group:
                            group = a.group
                            self._lab(f"{cat} · {group}", fg=T.MUTED, font=T.font(9, "bold"), pady=(4, 0), padx=(6, 0))
                        from ..core.flow import merge_of
                        mg = merge_of(a.name)
                        self._go_link(f"{a.icon} {a.title(app.probe)}",
                                      lambda n=a.name: (goto_feature(app, n), self.win.lift()),
                                      f"在「{mg[0]}」卡片選「{mg[1]}」" if mg else "")
            elif code == H.PARAM_REGION:
                cur = self._context_analysis()
                prms_here = [q for q in (cur.params if cur is not None else []) if often(f"param:{q.label}")]
                if not prms_here and not by_region.get(code):
                    continue
                self._region_head(code, rname)
                self.map_regions.append(code)
                if cur is not None and prms_here:
                    from ..core.registry import by_section
                    self._lab(f"目前的功能「{cur.title(app.probe)}」的參數（照小標題分區；別的功能的參數在它自己的說明頁）",
                              fg=T.MUTED, font=T.font(9))
                    secs = {}
                    for prm in by_section(prms_here):
                        secs.setdefault(prm.section or "（沒有小標題的）", []).append(prm)
                    for sec, prms in secs.items():
                        self._lab(f"▪ {sec}", font=T.font(9, "bold"), pady=(4, 0), padx=(6, 0))
                        for prm in prms:
                            self.map_items += 1
                            self._go_link(prm.label, lambda n=cur.name, k=prm.key: (reveal_param(app, n, k),
                                                                                  self.win.lift()))
                for k, title, detail in by_region.get(code, []):
                    self.map_items += 1
                    self._go_link(f"⚙ {title}", lambda k=k: self._run_action(k), detail)
            elif by_region.get(code):
                self._region_head(code, rname)
                self.map_regions.append(code)
                for k, title, detail in by_region[code]:
                    self.map_items += 1
                    self._go_link(f"⚙ {title}", lambda k=k: self._run_action(k), detail)
        if mine and not self.map_items:
            self._lab("還沒有用過 " + str(MAP_MINE_MIN) + " 次以上的東西：多用幾天再來看，或取消勾選看全部", fg=T.MUTED)
        self._misses_section()

    def _toggle_mine(self):
        """功能地圖「只看我常用的」開關（記住）。"""
        app = self.app
        try:
            app.gui_settings["map_mine"] = bool(self.mine_var.get())
            from . import style as ST
            ST.save_settings(app.gui_settings)
        except Exception:
            _swallowed()
        self.open(("map", None))

    def _misses_section(self):
        """功能地圖最下面：大家搜過、找不到的字（這台電腦記的）→「＋ 意思和…」加成同義字、「✕ 不用管」。"""
        app = self.app
        ml = getattr(app, "misses", None)
        items = ml.list() if ml is not None else []
        self._head(f"🔎 找不到的字（最近 {len(items)} 個）")
        self.miss_links = {}
        if not items:
            self._lab("目前沒有：Ctrl+K、F1 搜尋找不到東西時會記在這裡，可以把它加成同義字（例如「鎖相」= lock-in）", fg=T.MUTED,
                      font=T.font(9))
            return
        self._lab("點「＋ 意思和…」填它想找的是哪個字（例如功能或參數的名字），之後搜這個字就找得到", fg=T.MUTED, font=T.font(9))
        for it in items[:20]:
            row = tk.Frame(self._pf, bg=T.CARD)
            row.pack(anchor="w", fill="x", padx=(8, 0), pady=1)
            tk.Label(row, text=f"「{it['q']}」× {it.get('n', 1)}", bg=T.CARD, fg=T.TEXT, font=T.font(10)).pack(side="left")
            add = tk.Label(row, text="＋ 意思和…", bg=T.CARD, fg=self.acc["text"], cursor="hand2",
                           font=T.font(9, "underline"))
            add.pack(side="left", padx=(8, 0))
            add.bind("<Button-1>", lambda e, q=it["q"]: self.ask_synonym(q))
            drop = tk.Label(row, text="✕ 不用管", bg=T.CARD, fg=T.MUTED, cursor="hand2", font=T.font(9, "underline"))
            drop.pack(side="left", padx=(8, 0))
            drop.bind("<Button-1>", lambda e, q=it["q"]: self.drop_miss(q))
            self.miss_links[it["q"]] = (add, drop)

    def ask_synonym(self, q, means=None):
        """「q」的意思和哪個字一樣 → 加成同義字（使用者資料夾 synonyms.json），從找不到的清單拿掉。means 給了就不問（測試用）。"""
        from ..core import findhelp as FH
        app = self.app

        def done(vals):
            m = str(vals.get("means", "")).strip()
            if not m:
                return
            FH.add_synonym(getattr(app, "synonyms_path", None), q, m)
            try:
                app.misses.remove(q)
            except Exception:
                _swallowed()
            app.status(f"✓ 以後搜「{q}」也會找到「{m}」", "ok")
            self._pages.pop(("map", None), None)
            self.open(("map", None))
        if means is not None:
            done({"means": means})
            return None
        near = FH.nearest([(e[0], "", e[2]) for e in _entries(app)], q, synonyms=synonyms(app), k=1)
        guess = near[0][0].lstrip("⚙❔▶ ").split("（")[0].strip() if near else ""
        return app.ask_fields("加成同義字", [("means", f"「{q}」的意思和這個字一樣", guess, None,
                                         "功能、按鈕或參數名稱裡的一個字，例如「色階」「臨界電流」")], done,
                              note=f"以後搜「{q}」就會找到有這個字的功能、按鈕、參數（只存在這台電腦）。")

    def drop_miss(self, q):
        try:
            self.app.misses.remove(q)
        except Exception:
            _swallowed()
        self._pages.pop(("map", None), None)
        self.open(("map", None))

    def _page_action(self, k):
        from .. import helptext as H
        title, desc, _kw, code, where = H.ACTIONS[k]
        self._lab(f"⚙ {title}", fg=self.acc["text"], font=T.font(14, "bold"), pady=(0, 4))
        self._head("在哪裡")
        self._lab(H.where_text(where))
        self._head("做什麼")
        self._lab(desc)
        if code in action_map(self.app):
            ttk.Button(self._pf, text="→ 打開", style="Accent.TButton",
                       command=lambda: self._run_action(k)).pack(anchor="w", pady=(8, 2))
        self._link("🗺 看功能地圖（每一區有什麼）", lambda: self.open(("map", None)))

    def _page_param(self, arg):
        from .. import helptext as H
        app = self.app
        label = next((p.label for lst in app.analyses.values() for a in lst for p in a.params if p.key == arg[1]
                      and a.name == arg[0]), arg[1])
        self._lab(f"· {label}", fg=self.acc["text"], font=T.font(14, "bold"), pady=(0, 4))
        self._head("在哪裡（有這個參數的功能）")
        for a in (x for lst in app.analyses.values() for x in lst):
            prm = next((p for p in a.params if p.label == label), None)
            if prm is None:
                continue
            self._go_link(f"{a.icon} {a.title(app.probe)}", lambda n=a.name, k=prm.key: (reveal_param(app, n, k),
                                                                                       self.win.lift()),
                          H.param_where(None, prm))
            from .. import physics as PHY
            tip = (prm.tip or H.tip(a.name, prm.key) or "") + PHY.aux(prm.key)
            if tip:
                self._lab(tip, fg=T.MUTED, font=T.font(9), padx=(24, 0))
        cur = app.current.get(app.category) if hasattr(app, "current") else None
        prm0 = next((p for p in (cur.params if cur is not None and cur.name == arg[0] else []) if p.key == arg[1]), None)
        if prm0 is not None:                             # 現在的值、和預設一不一樣
            try:
                v = app.current_param(arg[1])
                self._head("現在的值")
                self._lab(f"{v}" + ("（預設）" if str(v) == str(prm0.default) else f"（預設：{prm0.default}）"),
                          font=T.font(10, "bold"))
            except Exception:
                _swallowed()
        hts = H.howtos_for_param(arg[1], getattr(prm0, "section", "") if prm0 is not None else "")
        if hts:
            self._head("❔ 怎麼做（用到這個參數的）")
            for n in hts:
                self._link(f"❔ {n}", lambda n=n: self.open(("howto", n)))
        self.param_howtos = hts                          # 測試用

    def _page_feature(self, name):
        from .. import helptext as H
        app = self.app
        a = next(x for lst in app.analyses.values() for x in lst if x.name == name)
        f = H.feature(name) or {}
        self._lab(f"{a.icon} {a.title(app.probe)}", fg=self.acc["text"], font=T.font(14, "bold"), pady=(0, 2))
        if a.titles and len(set(a.titles.values())) > 1:
            self._lab("名稱依量測方式：" + "；".join(f"{k} 點 → {v}" for k, v in sorted(a.titles.items(), reverse=True)),
                      fg=T.MUTED, font=T.font(9))
        self._lab(f"{a.category} · {a.group}　適用：{a.modes_text}；{a.conditions_text}"
                  + ("" if a.multi else "　（一次分析一筆）"), fg=T.MUTED, font=T.font(9))
        ttk.Button(self._pf, text="→ 前往這個功能", style="Accent.TButton",
                   command=lambda: (goto_feature(app, name), self.win.lift())).pack(anchor="w", pady=(6, 2))
        self._link("🗺 功能地圖（每一區有什麼；參數照小標題分區，點了帶過去）", lambda: self.open(("map", None)))
        rel = H.related_howtos(a, 4)
        if rel:                                     # 這個功能常用到的「怎麼做」
            self._head("❔ 怎麼做（這個功能常用到的）")
            for n in rel:
                self._link(f"❔ {n}", lambda n=n: self.open(("howto", n)))
        if f:
            self._head("什麼時候用")
            self._lab(f["when"])
            self._head("要選的資料")
            self._lab(f["data"])
            self._head("步驟")
            for k, st in enumerate(f["steps"]):
                self._lab(f"{'①②③④⑤⑥'[k]} {st}", padx=(6, 0))
            self._head("怎麼看結果")
            self._lab(f["read"])
        from .. import physics as PHY                       # v2.164.0
        phy = PHY.note(name)
        if phy:
            self._head("⚛ 可能看到的物理")
            self._lab("怎麼量：" + phy["how"], fg=T.MUTED)
            for seen, means in phy["see"]:
                self._lab(f"• {seen}", font=T.font(10, "bold"), pady=(3, 0), padx=(6, 0))
                self._lab(f"→ {means}", padx=(18, 0))
            self._lab("⚠ 小心：" + phy["care"], pady=(4, 0))
        self._head("示意圖（範例資料畫出來的樣子）")
        self._example(name)
        if f.get("faq"):
            self._head("常見問題")
            for q, ans in f["faq"]:
                self._lab(f"Q：{q}", font=T.font(10, "bold"), pady=(4, 0), padx=(6, 0))
                self._lab(f"A：{ans}", fg=T.MUTED, padx=(6, 0))
        if a.params:
            from ..core.registry import by_section
            self._head(f"參數說明（{len(a.params)} 個；在「中間下半：參數」，照小標題分區）")
            sec_prev = None
            for prm in by_section(list(a.params)):
                if prm.section != sec_prev:                # v2.67.0：照參數區的小標題分區（和畫面上一樣）
                    sec_prev = prm.section
                    self._lab(f"▪ {prm.section or '（沒有小標題的）'}", fg=self.acc["text"], font=T.font(9, "bold"),
                              pady=(6, 0), padx=(2, 0))
                tip = prm.tip or H.tip(name, prm.key)
                extra = f"　選項：{' / '.join(map(str, prm.choices))}" if prm.choices else f"　預設：{prm.default!r}"
                lk = self._link(f"• {prm.label}" + ("（逐筆）" if prm.per_item else ""),
                                lambda k=prm.key: (reveal_param(app, name, k), self.win.lift()))
                lk.pack_configure(padx=(6, 0), pady=(2, 0))
                lk.configure(font=T.font(10, "bold"))
                self._lab(f"{tip}{extra}", fg=T.MUTED, font=T.font(9), padx=(18, 0))
        flows = [n for n, steps in H.FLOWS.items() if any(st[2] == ("feature", name) for st in steps)]
        if flows:
            self._head("相關的流程範本")
            for n in flows:
                self._link(f"▶ {n}", lambda n=n: self.open(("flow", n)))

    def _example(self, name):
        from . import examples as EX
        holder = tk.Frame(self._pf, bg=T.CARD)
        holder.pack(anchor="w", pady=4)
        hit = EX.cached(name)
        if hit:
            self._show_img(holder, name, hit)
            return
        tk.Label(holder, text="（正在用範例資料畫示意圖…）", bg=T.CARD, fg=T.NOTE, font=T.font(9)).pack(anchor="w")
        from ..core import bgdraw as BG
        res = {}
        BG.start(lambda: res.setdefault("v", EX.render(name)), "example")

        def poll(n=0):
            if not holder.winfo_exists():
                return
            if "v" in res:
                for w in holder.winfo_children():
                    w.destroy()
                if res["v"]:
                    self._show_img(holder, name, res["v"])
                else:
                    tk.Label(holder, text="（這個功能沒辦法用範例資料畫示意圖）", bg=T.CARD, fg=T.NOTE,
                             font=T.font(9)).pack(anchor="w")
                return
            if n < 200:
                holder.after(150, lambda: poll(n + 1))
        poll()

    def _show_img(self, holder, name, hit):
        try:
            img = tk.PhotoImage(master=self.win, file=hit[0])
        except Exception:
            return
        lab = tk.Label(holder, image=img, bg=T.CARD, bd=0, highlightthickness=1, highlightbackground=T.BORDER, cursor="hand2")
        lab.image = img
        lab.pack(anchor="w")
        lab.bind("<Button-1>", lambda e: self.app._show_example_large(name, hit[1]))
        tk.Label(holder, text="↑ 點圖看大圖", bg=T.CARD, fg=T.NOTE, font=T.font(8)).pack(anchor="w")
