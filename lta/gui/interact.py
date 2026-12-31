"""圖上的兩種互動（分析功能在 Result 裡宣告，介面負責滑鼠）：

  span：Shift + 拖曳 → 設定擬合範圍（參數 lo / hi，X 軸顯示單位）；Shift + 右鍵 → 清除範圍
  pick：點一下資料點 → 排除 / 放回（存在一個文字參數裡，逗號分開的 id）

改參數走一般的參數變數，所以會自動重畫、可以 Ctrl+Z 復原。"""
from ..core.quiet import swallowed as _swallowed
import re

import numpy as np


def _fmt(v):
    return f"{float(v):.4g}"



def _busy(app):
    from .shift_ui import grabbing
    return grabbing(app)


def rubber(app, ax, art):
    """拖動中只重畫橡皮筋（blitting）；不行就整張重畫（v2.103.0）。"""
    h = getattr(app, "hover", None)
    try:
        if h is not None and h.rubber(ax, art):
            return
    except Exception:
        _swallowed()
    app.canvas.draw_idle()


def rubber_done(app, art):
    h = getattr(app, "hover", None)
    if h is not None:
        try:
            h.rubber_done(art)
        except Exception:
            _swallowed()


class SpanTool:
    def __init__(self, app, spec):
        self.app, self.ax = app, spec["ax"]
        try:                                                # 有右軸（twinx）時，滑鼠事件落在右軸上也算
            self.axes = set(self.ax.get_shared_x_axes().get_siblings(self.ax)) | {self.ax}
        except Exception:
            self.axes = {self.ax}
        self.lo_key, self.hi_key = spec.get("lo", "lo"), spec.get("hi", "hi")
        self.label = spec.get("label", "範圍")
        # v2.149.0：可以框好幾段（半高寬「要比的峰」）。add(a, b) → (要改的參數, 狀態列的話)；remove(x) → 同上，或 None（那裡沒有框）；
        # none = 點在框外面時說的話。有 add 時，app._span_arm（按了圖上方的按鈕）之後的一次拖曳不用按 Shift。
        self.add, self.remove, self.none_text = spec.get("add"), spec.get("remove"), spec.get("none", "")
        self.press = None
        self.patch = None
        c = app.canvas
        self.cids = [c.mpl_connect("button_press_event", self.on_press),
                     c.mpl_connect("motion_notify_event", self.on_move),
                     c.mpl_connect("button_release_event", self.on_release)]

    def disconnect(self):
        for cid in self.cids:
            try:
                self.app.canvas.mpl_disconnect(cid)
            except Exception:
                _swallowed()
        self.cids = []
        self._drop_patch()

    @staticmethod
    def _shift(event):
        mods = getattr(event, "modifiers", None) or ()
        return "shift" in mods or "shift" in str(getattr(event, "key", "") or "")

    def _busy(self):
        return bool(str(getattr(self.app.toolbar, "mode", "")))

    ARM_S = 90.0        # 按了「＋ 框…」之後多久內的拖曳算數（放著沒用就失效，不會過很久突然框一段）

    def _armed(self):
        import time
        t = getattr(self.app, "_span_arm", None)
        return self.add is not None and bool(t) and time.time() - float(t) < self.ARM_S

    def on_press(self, event):
        if self._busy() or event.inaxes not in self.axes or event.xdata is None:
            return
        if not (self._shift(event) or (event.button == 1 and self._armed())):
            return
        if event.button == 3:                                   # Shift + 右鍵：清除範圍（可以框好幾段的：拿掉點到的那一段）
            if self.remove is not None:
                got = self.remove(event.xdata)
                if got:
                    self.app.set_params(*got)
                elif self.none_text:
                    self.app.status(self.none_text, "info")
                return
            self.app.set_params({self.lo_key: "", self.hi_key: ""}, f"{self.label}：清除（用全部的點）")
            return
        if event.button != 1:
            return
        self.press = (event.xdata, event.x)
        try:
            self.app.hover.paused = True
        except AttributeError:
            pass

    def on_move(self, event):
        if self.press is None or event.xdata is None or event.inaxes not in self.axes:
            return
        a, b = sorted((self.press[0], event.xdata))
        if self.patch is None:
            self.patch = self.ax.axvspan(a, b, color="#2563eb", alpha=0.18, lw=0, gid="nohover", animated=True)
        else:
            self.patch.set_x(a)
            self.patch.set_width(b - a)
        rubber(self.app, self.ax, self.patch)

    def on_release(self, event):
        if self.press is None:
            return
        x0, px0 = self.press
        self.press = None
        try:
            self.app.hover.paused = False
        except AttributeError:
            pass
        x1 = event.xdata if event.inaxes in self.axes and event.xdata is not None else None
        if x1 is None or abs(event.x - px0) < 4:
            self._drop_patch()
            self.app.canvas.draw_idle()
            return
        a, b = sorted((x0, x1))
        if self.add is not None:
            self.app._span_arm = None
            vals, msg = self.add(a, b)
            self._drop_patch()
            if vals:
                self.app.set_params(vals, msg)
            else:
                self.app.canvas.draw_idle()
                self.app.status(msg, "warn")
            return
        self._drop_patch()
        self.app.set_params({self.lo_key: _fmt(a), self.hi_key: _fmt(b)}, f"{self.label}：{_fmt(a)} ~ {_fmt(b)}")

    def _drop_patch(self):
        if self.patch is not None:
            rubber_done(self.app, self.patch)
            try:
                self.patch.remove()
            except NotImplementedError:                         # 圖已經重畫了：這一塊跟著舊的圖一起沒了，不用再拿
                self.patch = None
            except Exception:
                _swallowed()
            self.patch = None


class PickTool:
    """點一下資料點：在參數 key（逗號分開的 id）裡加入 / 拿掉。

    points 的一個點 = (x, y, id, 座標軸, 移過了嗎, 那條線, 那條線的名字)，後面三個可以不給。
    v2.193.0（使用者 2026-12-29「可以手動針對特定數據做刪除」）：藏起來的線點不到、框不到；框到好幾條線 → 問要刪哪一條；在點上按右鍵也有選單。"""

    def __init__(self, app, spec):
        self.app, self.ax = app, spec["ax"]
        self.axes = spec.get("axes") or [self.ax]
        self.key = spec.get("key", "exclude")
        self.points = list(spec.get("points") or [])
        self.label = spec.get("label", "點")
        self.names = spec.get("names") or {}      # id 開頭那一段（"60+"）→ 給人看的名字（1.2 K I⁺）
        self.move = spec.get("move")              # v2.144.0：點上下拖 = 移動：move(id, 新的 y) → 要改的參數（文字，或 fn(現在的文字)）
        self.move_axes = spec.get("move_axes") or self.axes      # 只有這幾張上下拖才是移動（ΔI 那種算出來的不能拖）
        self.moved = spec.get("moved")            # 移過之後那個點的拖曳 group（重畫後自動選起來，接著用方向鍵）
        self._mk = None
        self.box = bool(spec.get("box"))          # 拖曳框選一段點：一次排除 / 放回（使用者 2026-12-16）
        self.press = None
        self._rect = None
        c = app.canvas
        self.cids = [c.mpl_connect("button_press_event", self.on_press),
                     c.mpl_connect("button_release_event", self.on_release)]
        if self.box:
            self.cids.append(c.mpl_connect("motion_notify_event", self.on_motion))

    def disconnect(self):
        for cid in self.cids:
            try:
                self.app.canvas.mpl_disconnect(cid)
            except Exception:
                _swallowed()
        self.cids = []

    def _on(self, ax):
        """這張座標軸上看得到的點 → (點的清單, 像素座標 N×2)；線藏起來的（點圖例）不算。"""
        got = [pt for pt in self.points if (pt[3] if len(pt) > 3 else self.ax) is ax and (len(pt) < 6 or pt[5] is None or pt[5].get_visible())]
        if not got:
            return [], np.empty((0, 2))
        try:
            return got, np.asarray(ax.transData.transform(np.array([(pt[0], pt[1]) for pt in got], float)))
        except Exception:
            return [], np.empty((0, 2))

    def _alive(self, got):
        """點的清單 → 沒有刪掉的（刪掉的平常不畫，看不到的不能點到；打開「顯示拿掉的點」就都可以）。"""
        from ..analysis1d._common import SHOW_REMOVED
        cur = () if SHOW_REMOVED["on"] else set(self._now())
        return [k for k, pt in enumerate(got) if str(pt[2]) not in cur]

    def hit(self, ax, x, y, tol):
        """像素 (x, y) 最近的、還沒刪掉的點（⌫ 修 noise 用；手動移過的也可以）；太遠 → None。"""
        got, xy = self._on(ax)
        on = self._alive(got)
        if not on:
            return None
        d = np.hypot(xy[on, 0] - x, xy[on, 1] - y)
        d = np.where(np.isfinite(d), d, np.inf)
        k = int(np.argmin(d))
        return got[on[k]] if d[k] <= tol else None

    def _near(self, event, tol=8):
        got, xy = self._on(event.inaxes)
        on = self._alive(got)
        got, xy = [got[k] for k in on], xy[on] if len(on) else xy[:0]
        if not got:
            return None
        d = np.hypot(xy[:, 0] - event.x, xy[:, 1] - event.y)
        d[[len(pt) > 4 and bool(pt[4]) for pt in got]] = np.inf              # 移過的點（◆）自己可以拖，不歸這裡
        d = np.where(np.isfinite(d), d, np.inf)
        k = int(np.argmin(d))
        return got[k] if d[k] <= tol else None

    def on_press(self, event):
        if str(getattr(self.app.toolbar, "mode", "")) or event.button not in (1, 3) or event.inaxes not in self.axes:
            return
        if _busy(self.app):                             # ⌫ 修 noise、手動平移開著：左鍵給它們
            return
        if SpanTool._shift(event) or getattr(event, "dblclick", False):
            return
        if self.move is not None and self.app._near_draggable(event) is not None:
            return
        if event.button == 3:
            hit = self._near(event)
            if hit is not None and self.app._legend_text_at(event) is None:
                self.point_menu(hit)
            return
        self.press = (event.x, event.y, self._near(event), event.inaxes)

    def _in_box(self, ax, x0, y0, x1, y1):
        """框（像素座標）裡面的點。"""
        got, xy = self._on(ax)
        with np.errstate(invalid="ignore"):
            on = (xy[:, 0] >= min(x0, x1)) & (xy[:, 0] <= max(x0, x1)) & (xy[:, 1] >= min(y0, y1)) & (xy[:, 1] <= max(y0, y1))
        return list(dict.fromkeys(str(got[k][2]) for k in np.flatnonzero(on)))

    def _by_line(self, ax, ids):
        """框裡的點照是哪一條線分 → {名字: ([id…], 顏色)}；沒有給名字的分不出來 → {}。"""
        want, out = set(ids), {}
        for pt in self._on(ax)[0]:
            if str(pt[2]) in want:
                if len(pt) < 7 or not pt[6]:
                    return {}
                out.setdefault(pt[6], ([], pt[5].get_color() if pt[5] is not None else None))[0].append(str(pt[2]))
        return {k: (list(dict.fromkeys(v)), c) for k, (v, c) in out.items()}

    def _said(self, pid, x=None):
        """給人看的：「1.2 K I⁺ 在 -3」；沒有名字的照舊寫 id。"""
        m = re.match(r"\d+[+-]", str(pid))
        name = self.names.get(m.group(0)) if m else None
        return f" {name}" + (f" 在 {x:.4g} 的點".replace("-", "−") if x is not None else "") if name else f"{self.label} {pid}"

    def _now(self):
        return [t.strip() for t in str(self.app.current_param(self.key) or "").split(",") if t.strip()]

    def _popup(self, m):
        try:
            m.tk_popup(self.app.root.winfo_pointerx(), self.app.root.winfo_pointery())
        finally:
            try:
                m.grab_release()
            except Exception:
                _swallowed()

    def point_menu(self, hit, show=True):
        """在一個點上按右鍵：刪掉（放回）這一點、這條線刪掉的全部放回。"""
        import tkinter as tk
        pid, cur = str(hit[2]), self._now()
        m = tk.Menu(self.app.root, tearoff=0)
        m.add_command(label=("放回" if pid in cur else "刪掉") + self._said(pid, hit[0]), command=lambda: self.toggle(pid, hit[0]))
        head = re.match(r"\d+[+-]", pid)
        mine = [t for t in cur if head and t.startswith(head.group(0))]
        if mine:
            m.add_command(label=f"↺ 放回{self._said(pid)} 刪掉的 {len(mine)} 點", command=lambda: self.apply_ids(mine, on=False))
        if show:
            self.app.root.after(1, lambda: self._popup(m))
        return m

    def ask(self, lines, show=True):
        """框到好幾條線：問要刪哪一條（全部都已經刪掉的那一條 = 放回）。"""
        import tkinter as tk
        cur = set(self._now())
        m = tk.Menu(self.app.root, tearoff=0)
        m.add_command(label=f"框到 {len(lines)} 條線，要刪哪一條？", state="disabled")
        for name, (ids, col) in lines.items():
            back = all(i in cur for i in ids)
            try:
                from matplotlib.colors import to_hex
                look = dict(foreground=to_hex(col)) if col is not None else {}
            except ValueError:
                look = {}
            m.add_command(label=f"{'↺ 放回' if back else '只刪'} {name}（{len(ids)} 點）", command=lambda i=ids, b=back: self.apply_ids(i, on=not b), **look)
        m.add_separator()
        every = [i for ids, _c in lines.values() for i in ids]
        m.add_command(label=f"{len(lines)} 條都刪（{len(every)} 點）", command=lambda: self.apply_ids(every, on=True))
        if show:
            self.app.root.after(1, lambda: self._popup(m))
        return m

    def apply_ids(self, ids, on=None, say=None):
        """一批點：on = True 刪掉、False 放回、None = 還有沒刪的就全部刪，都刪了就放回。→ (做了什麼, 幾個)。"""
        cur = self._now()
        on = not all(i in cur for i in ids) if on is None else on
        cur = cur + [i for i in ids if i not in cur] if on else [t for t in cur if t not in set(ids)]
        what = "排除" if on else "放回"
        self.app.set_params({self.key: ", ".join(cur)}, say or f"框選{what} {len(ids)} 個{self.label}（同一個框再拖一次{'放回' if on else '排除'}；Ctrl+Z 復原）")
        return what, len(ids)

    def on_motion(self, event):
        if self.press is None or not self.box or len(self.press) < 4:
            return
        x, y, _hit, ax = self.press
        if self._mk is not None:
            if event.inaxes is ax and event.ydata is not None:
                self._mk.set_ydata([event.ydata])
                rubber(self.app, ax, self._mk)
            return
        if abs(event.x - x) < 6 and abs(event.y - y) < 6:
            return
        if self._rect is None and self.move is not None and ax in self.move_axes and _hit is not None and abs(event.y - y) > 2 * abs(event.x - x):
            try:                                                    # 從點開始、往上下拖 → 移動這一點（斜著、橫著拖 = 框選）
                self._mk, = ax.plot([_hit[0]], [event.ydata if event.ydata is not None else _hit[1]], "D", ms=7, color="#38bdf8", mec="black",
                                    mew=1, gid="nohover", animated=True, zorder=20, scalex=False, scaley=False)
                rubber(self.app, ax, self._mk)
            except Exception:
                _swallowed()
            return
        try:
            inv = ax.transData.inverted()
            (dx0, dy0), (dx1, dy1) = inv.transform((x, y)), inv.transform((event.x, event.y))
            if self._rect is None:
                from matplotlib.patches import Rectangle
                self._rect = Rectangle((dx0, dy0), dx1 - dx0, dy1 - dy0, fill=True, fc="#38bdf8", alpha=0.15,
                                       ec="#0284c7", lw=1, ls="--", gid="nohover", animated=True)
                ax.add_patch(self._rect)
            else:
                self._rect.set_bounds(dx0, dy0, dx1 - dx0, dy1 - dy0)
            rubber(self.app, ax, self._rect)
        except Exception:
            _swallowed()

    def _drop_rect(self):
        if self._rect is not None:
            rubber_done(self.app, self._rect)
            try:
                self._rect.remove()
            except Exception:
                _swallowed()
            self._rect = None
            try:
                self.app.canvas.draw_idle()                 # 把畫面上殘留的框擦掉（blit 畫的不在背景裡）
            except Exception:
                _swallowed()

    def on_release(self, event):
        if self.press is None:
            return
        x, y, hit = self.press[:3]
        ax = self.press[3] if len(self.press) > 3 else None
        self.press = None
        if self._mk is not None:
            v, mk, self._mk = float(self._mk.get_ydata()[0]), self._mk, None
            rubber_done(self.app, mk)
            try:
                mk.remove()
            except Exception:
                _swallowed()
            self.move_point(hit, v)
            return
        self._drop_rect()
        if self.box and ax is not None and (abs(event.x - x) > 8 or abs(event.y - y) > 8):
            lines = self._by_line(ax, self._in_box(ax, x, y, event.x, event.y))
            if len(lines) > 1:                                      # 好幾條線都在框裡：不要一起刪，問要刪哪一條（v2.193.0）
                self.ask(lines)
            else:
                self.toggle_box(ax, x, y, event.x, event.y)
            return
        if hit is None or abs(event.x - x) > 5 or abs(event.y - y) > 5:
            return
        self.toggle(str(hit[2]), hit[0])

    def toggle(self, pid, x=None):
        cur = self._now()
        if pid in cur:
            cur.remove(pid)
            what = "放回"
        else:
            cur.append(pid)
            what = "排除"
        self.app.set_params({self.key: ", ".join(cur)}, f"{what}{self._said(pid, x)}（Ctrl+Z 復原）")

    def move_point(self, hit, v):
        """把點移到 v（座標軸的值）；重畫之後選起來，可以接著按方向鍵。"""
        pid = str(hit[2])
        new = {k: (f(self.app.current_param(k) or "") if callable(f) else f) for k, f in self.move(pid, v).items()}
        if self.moved is not None:
            self.app._nudge = {"gid": self.moved(pid), "v": v}
            try:
                self.app.canvas.get_tk_widget().focus_set()
            except Exception:
                _swallowed()
        self.app.set_params(new, f"移動{self.label} {pid}（↑ ↓ 細調、右鍵恢復自動；Ctrl+Z 復原）")

    def toggle_box(self, ax, x0, y0, x1, y1):
        """框裡的點：還有沒排除的 → 全部排除；全部都已經排除 → 全部放回。回傳 (做了什麼, 幾個)。"""
        ids = self._in_box(ax, x0, y0, x1, y1)
        if not ids:
            self.app.status("框裡沒有可以排除的" + self.label, "info")
            return None, 0
        return self.apply_ids(ids)


def parse_ids(text):
    return {t.strip() for t in str(text or "").split(",") if t.strip()}


class EraserTool:
    """「⌫ 修 noise」（v2.72.0；v2.73.0 改成先選、按 Enter 才套用）：開著時在 1D 圖點一下 → 選最近的原始點；拖曳框選 → 選框裡的點；
    選到的畫紅圈（再點一次 / 再框一次 = 取消選這幾點）。按 Enter 套用（拿掉；選的全部都已經拿掉 → 放回），Esc 取消選取。
    圖上可以擦的點由分析函式用 _common.add_erasable 交給這裡（記在那一筆資料上，原始 .db 不動）。"""

    TOL = 12                                     # 點一下：離最近的點多少像素內才算點到
    MARK = dict(marker="o", mfc="none", mec="#dc2626", ms=8, mew=1.5, ls="none", gid="nohover", zorder=21)

    def __init__(self, app):
        self.app = app
        self.press = None
        self._rect = None
        self.pending = {}                        # (run_id, 通道) -> {第幾點}：選了、還沒套用
        self.done = False                        # 選到的這一段已經修過（重畫之後記號淡一點）
        self.vpending = {}                       # v2.139.0：線的鍵 -> {第幾點}：畫出來的線（任何分析）
        self.ppending = {}                       # v2.204.0：id -> (座標軸, x, y)：這個分析自己可以刪的點（描線、JDE…），拿掉之後數字跟著重算
        self.mpending = None                     # v2.139.0：(mesh, [i0, i1, j0, j1])：色圖選到的格子
        self.alt = None                          # 框裡同時有色圖和疊在上面的點：(改選的文字, 方法名稱, 參數)
        self._marks = []
        self._note = None
        app._eraser_tool = self
        c = app.canvas
        self.cids = [c.mpl_connect("button_press_event", self.on_press),
                     c.mpl_connect("button_release_event", self.on_release),
                     c.mpl_connect("motion_notify_event", self.on_motion),
                     c.mpl_connect("key_press_event", self.on_key)]
        self._resume()

    def disconnect(self):
        for cid in self.cids:
            try:
                self.app.canvas.mpl_disconnect(cid)
            except Exception:
                _swallowed()
        self.cids = []
        self.pending, self.ppending = {}, {}
        self.vpending, self.mpending = {}, None
        if getattr(self.app, "_eraser_tool", None) is self:
            self.app._eraser_tool = None

    def _on(self):
        return bool(getattr(self.app, "_eraser_on", False)) and not str(getattr(self.app.toolbar, "mode", ""))

    def _pick(self):
        """這個分析自己可以刪的點（PickTool）；沒有 → None。"""
        return next((t for t in getattr(self.app, "_tools", None) or [] if isinstance(t, PickTool) and t.points), None)

    def _pick_ax(self, x, y):
        pk = self._pick()
        for ax in pk.axes if pk is not None else ():
            try:
                if ax.get_visible() and ax.bbox.contains(x, y):
                    return pk, ax
            except Exception:
                _swallowed()
        return None, None

    def _pick_view(self, pts):
        """選到的這幾點在畫出來的線上是第幾點 → {線的鍵: {第幾點}}（平滑、直線補只改圖的時候用）。"""
        out = {}
        for pt in pts:
            ln = pt[5] if len(pt) > 5 else None
            key = getattr(ln, "_lta_vkey", None)
            if key is None:
                continue
            xs = np.asarray(ln.get_xdata(orig=True), float)
            if len(xs) and np.isfinite(xs).any():
                out.setdefault(key, set()).add(int(np.nanargmin(np.abs(xs - pt[0]))))
        return out

    def _toggle_pick(self, pts):
        """點、框到的：還有沒選的 → 全部選；都選了 → 取消。"""
        self.pending, self.mpending = {}, None
        ids = {str(pt[2]): pt for pt in pts}
        if all(i in self.ppending for i in ids):
            for i in ids:
                self.ppending.pop(i)
            back = self._pick_view(ids.values())
            self.vpending = {k: v - back.get(k, set()) for k, v in self.vpending.items() if v - back.get(k, set())}
        else:
            self.ppending.update({i: (pt[3] if len(pt) > 3 else self._pick().ax, pt[0], pt[1]) for i, pt in ids.items()})
            for k, v in self._pick_view(ids.values()).items():
                self.vpending.setdefault(k, set()).update(v)
        self._redraw()
        return self.n_any()

    def _pick_box(self, x0, y0, x1, y1):
        """框到這個分析自己可以刪的點 → 選起來（沒刪的優先；裡面只有刪掉的 → 選那幾點，Enter = 放回）。沒有 → None。"""
        pk, ax = self._pick_ax(x0, y0)
        ids = set(pk._in_box(ax, x0, y0, x1, y1)) if pk is not None else ()
        if not ids:
            return None
        cur = set(pk._now())
        ids = (ids - cur) or ids
        pts = [pt for pt in pk._on(ax)[0] if str(pt[2]) in ids]
        lines = {}
        for pt in pts:
            lines.setdefault(pt[6] if len(pt) > 6 and pt[6] else "", []).append(pt)
        self.alt = ("只選一條 ▸", "_only_pick", (list(lines.items()), 0)) if len(lines) > 1 else None
        return self._toggle_pick(pts)

    def _only_pick(self, lines, k):
        """框到好幾條線：只留第 k 條；再按 = 下一條，輪完一圈 = 全部。"""
        pts = lines[k][1] if k < len(lines) else [pt for _n, v in lines for pt in v]
        self.done, self.ppending, self.vpending = False, {}, {}
        self.alt = (f"只有 {lines[k][0]} ▸" if k < len(lines) else "只選一條 ▸", "_only_pick", (lines, (k + 1) if k < len(lines) else 0))
        return self._toggle_pick(pts)

    def _sets(self):
        from ..analysis1d._common import erasable_of
        try:
            return erasable_of(self.app.fig)
        except Exception:
            return []

    @staticmethod
    def _px(ax, xs, ys):
        try:
            return ax.transData.transform(np.column_stack([xs, ys]))
        except Exception:
            return np.empty((0, 2))

    def nearest(self, x, y, tol=None):
        """像素 (x, y) 最近的原始點 → (run_id, 通道, 第幾點)；太遠 → None。只看滑鼠所在的那張座標軸。拿掉的（平常不畫）點不到。"""
        from ..analysis1d._common import SHOW_REMOVED
        from ..core import spikes as SP
        tol = self.TOL if tol is None else tol
        best, hit = tol, None
        for ax, rid, ch, xs, ys, idx in self._sets():
            try:
                if not ax.bbox.contains(x, y):
                    continue
            except Exception:
                continue
            p = self._px(ax, xs, ys)
            if not len(p):
                continue
            d = np.hypot(p[:, 0] - x, p[:, 1] - y)
            gone = () if SHOW_REMOVED["on"] else SP.removed(rid, ch)
            if gone:
                d = np.where(np.isin(idx, list(gone)), np.inf, d)
            k = int(np.argmin(d))
            if d[k] <= best:
                best, hit = float(d[k]), (rid, ch, int(idx[k]))
        return hit

    def in_box(self, x0, y0, x1, y1):
        """框（像素）裡的原始點：{(run_id, 通道): [第幾點…]}。框的起點在哪張座標軸就只看那張（上下對照時不會擦到另一張）。
        拿掉的平常不畫：框裡還有別的點 → 只選別的；只有拿掉的 → 選它們（Enter = 放回）。"""
        from ..analysis1d._common import SHOW_REMOVED
        from ..core import spikes as SP
        lo_x, hi_x, lo_y, hi_y = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
        out = {}
        for ax, rid, ch, xs, ys, idx in self._sets():
            try:
                if not ax.bbox.contains(x0, y0):
                    continue
            except Exception:
                continue
            p = self._px(ax, xs, ys)
            if not len(p):
                continue
            m = (p[:, 0] >= lo_x) & (p[:, 0] <= hi_x) & (p[:, 1] >= lo_y) & (p[:, 1] <= hi_y)
            if m.any():
                out.setdefault((rid, ch), set()).update(int(i) for i in idx[m])
        if not SHOW_REMOVED["on"]:
            alive = {k: v - SP.removed(*k) for k, v in out.items()}
            out = {k: v for k, v in alive.items() if v} or out
        return {k: sorted(v) for k, v in out.items()}

    EDGE = 40                                    # 從圖外面一點點開始框也算（要框到最邊邊時很常這樣拖）

    def _start(self, x, y, inaxes=None):
        """按下去的位置 → (x, y, 座標軸)；在圖邊外面 EDGE 像素內 → 移到圖的邊上；離太遠 → None。"""
        if inaxes is not None:
            return x, y, inaxes
        best = None
        for ax in getattr(self.app.fig, "axes", []) or []:
            if not ax.get_visible() or not (ax.lines or ax.images or ax.collections):
                continue
            bb = ax.bbox
            cx, cy = min(max(x, bb.x0 + 1), bb.x1 - 1), min(max(y, bb.y0 + 1), bb.y1 - 1)
            d = float(np.hypot(cx - x, cy - y))
            if d <= self.EDGE and (best is None or d < best[0]):
                best = (d, cx, cy, ax)
        return best[1:] if best else None

    def on_press(self, event):
        if not self._on() or event.button != 1 or getattr(event, "dblclick", False):
            return
        hit = self._start(event.x, event.y, event.inaxes)
        if hit is None:
            return
        self.press = hit
        try:
            self.app.canvas.get_tk_widget().focus_set()   # Enter / Esc 才收得到
        except Exception:
            _swallowed()

    def on_motion(self, event):
        if self.press is None or not self._on():
            return
        x, y, ax = self.press
        if abs(event.x - x) < 6 and abs(event.y - y) < 6:
            return
        try:
            inv = ax.transData.inverted()
            (dx0, dy0), (dx1, dy1) = inv.transform((x, y)), inv.transform((event.x, event.y))
            if self._rect is None:
                from matplotlib.patches import Rectangle
                self._rect = Rectangle((dx0, dy0), dx1 - dx0, dy1 - dy0, fill=True, fc="#f87171", alpha=0.15,
                                       ec="#dc2626", lw=1, ls="--", gid="nohover", animated=True)
                ax.add_patch(self._rect)
            else:
                self._rect.set_bounds(dx0, dy0, dx1 - dx0, dy1 - dy0)
            rubber(self.app, ax, self._rect)
        except Exception:
            _swallowed()

    def _drop_rect(self):
        if self._rect is not None:
            rubber_done(self.app, self._rect)
            try:
                self._rect.remove()
            except Exception:
                _swallowed()
            self._rect = None
            try:
                self.app.canvas.draw_idle()                 # 把畫面上殘留的框擦掉（blit 畫的不在背景裡）
            except Exception:
                _swallowed()

    def on_release(self, event):
        if self.press is None:
            return
        x, y, _ax = self.press
        self.press = None
        self.alt = None
        if self.done:                                        # 上一段修好了，又框新的 → 從新的開始選（不是接著加）
            self.pending, self.ppending, self.vpending, self.mpending, self.done = {}, {}, {}, None, False
        self._drop_rect()
        if not self._on():
            return
        if abs(event.x - x) > 8 or abs(event.y - y) > 8:
            self.erase_box(x, y, event.x, event.y)
        else:
            self.erase_at(x, y)

    def on_key(self, event):
        k = str(getattr(event, "key", "") or "").lower()
        if k in ("enter", "return"):
            self.apply()
        elif k == "escape":
            self.cancel()

    # ------------------------------------------------------------------ v2.139.0：畫出來的線、色圖（任何分析都可以選）
    def _vlines(self, x=None, y=None):
        """[(ax, 線, 鍵, xs, ys)]；給 x, y（像素）→ 只看那一點所在的座標軸（包含右邊的第二個 Y 軸）。"""
        from . import noise_ui as NZ
        out = []
        for _k, ax, ln in NZ.lines_of(self.app.fig):
            key = getattr(ln, "_lta_vkey", None)
            if key is None or not ax.get_visible() or not ln.get_visible():
                continue
            if x is not None and not ax.bbox.contains(x, y):
                continue
            try:
                out.append((ax, ln, key, np.asarray(ln.get_xdata(orig=True), float), np.asarray(ln.get_ydata(orig=True), float)))
            except (TypeError, ValueError):
                continue
        return out

    def view_in_box(self, x0, y0, x1, y1):
        """框裡有哪些畫出來的點：{線的鍵: {第幾點}}。拿掉的點（NaN）看橫向位置，才選得到、放得回來。"""
        lx, hx, ly, hy = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
        out = {}
        for ax, _ln, key, xs, ys in self._vlines(x0, y0):
            p = self._px(ax, xs, np.where(np.isfinite(ys), ys, np.nanmean(ax.get_ylim())))
            if len(p):
                with np.errstate(invalid="ignore"):
                    m = (p[:, 0] >= lx) & (p[:, 0] <= hx) & (((p[:, 1] >= ly) & (p[:, 1] <= hy)) | ~np.isfinite(ys))
                if (m & np.isfinite(ys)).any() or (m.any() and not np.isfinite(ys[m]).any()):
                    out[key] = {int(i) for i in np.flatnonzero(m)}
        return out

    def view_nearest(self, x, y):
        best, hit = self.TOL, None
        for ax, _ln, key, xs, ys in self._vlines(x, y):
            p = self._px(ax, xs, ys)
            d = np.hypot(p[:, 0] - x, p[:, 1] - y) if len(p) else np.array([])
            if d.size and np.isfinite(d).any() and np.nanmin(d) <= best:
                best = float(np.nanmin(d))
                hit = {key: {int(np.nanargmin(d))}}
        return hit or {}

    def _toggle_view(self, groups):
        if not groups:
            return
        if all(v <= self.vpending.get(k, set()) for k, v in groups.items()):
            for k, v in groups.items():
                left = self.vpending.get(k, set()) - v
                if left:
                    self.vpending[k] = left
                else:
                    self.vpending.pop(k, None)
        else:
            for k, v in groups.items():
                self.vpending.setdefault(k, set()).update(v)

    def _select_map(self, x0, y0, x1, y1):
        """色圖：選框裡的格子（重新框 = 換一塊）。沒有色圖 → False。"""
        from . import noise_ui as NZ
        for ax in self.app.fig.axes:
            if ax.get_visible() and ax.bbox.contains(x0, y0):
                got = NZ.map_box(ax, x0, y0, x1, y1)
                if got is not None:
                    self.pending, self.ppending, self.vpending, self.mpending = {}, {}, {}, got
                    self._redraw()
                    return True
        return False

    def _share(self):
        """選到什麼 → 記在 app 上（重畫之後還在，才能換一種修法），圖上方出現修法的按鈕。"""
        from . import noise_ui as NZ
        app = self.app
        try:
            name, runs = app.current[app.category].name, [it.run_id for it in app.last_items]
        except (AttributeError, KeyError):
            return
        s = {"name": name, "runs": runs}
        if self.mpending is not None:
            mesh, box = self.mpending
            ni, nj = box[1] - box[0] + 1, box[3] - box[2] + 1
            s.update(viewbox=(mesh._lta_mapkey, box, np.shape(mesh.lta_grid[2])), rawbox=NZ.raw_box(app, mesh, box), n=ni * nj,
                     what=f"已選 {ni} × {nj} 格")
        else:
            xsi = {key: xs * ln._lta_xsi for _ax, ln, key, xs, _ys in self._vlines()}
            s["raw"] = {k: set(v) for k, v in self.pending.items() if v}
            s["view"] = {k: (sorted(v), xsi[k]) for k, v in self.vpending.items() if v and k in xsi}
            if not s["raw"] and s["view"]:
                s["raw"] = NZ.raw_from_view(app, s["view"])
                s["derived"] = True
            s["pick"] = list(self.ppending)
            n = len(self.ppending) or self.n_pending() or sum(len(v) for v in self.vpending.values())
            s.update(n=n, what=f"已選 {n} 點" + (f"（{max(len(s['raw']), len(s['view']))} 條線）" if max(len(s["raw"]), len(s["view"])) > 1 else ""))
        s["alt"] = self.alt                                 # 修完重畫後（這個物件換新的）還可以接著改選、修下一條
        app._noise_sel = s if s["n"] else None
        NZ.show(app)

    def _resume(self):
        """修完、重畫之後：同一個功能、同樣幾筆 → 選到的那一段還在，可以直接換一種修法。"""
        app = self.app
        s = getattr(app, "_noise_sel", None)
        if not s or not getattr(app, "_eraser_on", False):
            return
        try:
            if s["name"] != app.current[app.category].name or s["runs"] != [it.run_id for it in app.last_items]:
                from . import noise_ui as NZ
                app._noise_sel = None
                NZ.show(app)
                return
            if s.get("viewbox"):
                key, box, _shape = s["viewbox"]
                for ax in app.fig.axes:
                    for im in list(ax.images) + list(ax.collections):
                        if getattr(im, "_lta_mapkey", None) == key:
                            self.mpending = (im, box)
            else:
                self.pending = {k: set(v) for k, v in ({} if s.get("derived") else s.get("raw") or {}).items()}
                n_of = {key: len(xs) for _ax, _ln, key, xs, _ys in self._vlines()}
                self.vpending = {k: set(i) for k, (i, x) in (s.get("view") or {}).items() if n_of.get(k) == len(x)}
            self.done, self.alt = True, s.get("alt")
            self._redraw()
        except Exception:
            _swallowed()

    # ------------------------------------------------------------------ 選取（還沒套用）
    def n_pending(self):
        return sum(len(v) for v in self.pending.values())

    def n_any(self):
        return len(self.ppending) or self.n_pending() or sum(len(v) for v in self.vpending.values()) or (1 if self.mpending is not None else 0)

    def _select(self, groups):
        """這幾點：還有沒選的 → 全部選；全部都選了 → 取消選這幾點。回傳選了幾點（全部）。"""
        groups = {k: set(v) for k, v in groups.items() if v}
        if not groups:
            return self.n_pending()
        if all(v <= self.pending.get(k, set()) for k, v in groups.items()):
            for k, v in groups.items():
                left = self.pending.get(k, set()) - v
                if left:
                    self.pending[k] = left
                else:
                    self.pending.pop(k, None)
        else:
            for k, v in groups.items():
                self.pending.setdefault(k, set()).update(v)
        self._redraw()
        return self.n_pending()

    def _redraw(self):
        """選到的點畫紅圈；左上角寫「已選 N 點：Enter 套用、Esc 取消」。"""
        from ..core import spikes as SP
        for a in self._marks:
            try:
                a.remove()
            except Exception:
                _swallowed()
        self._marks = []
        n = self.n_pending()
        n_gone = 0
        for ax in dict.fromkeys(a for a, _x, _y in self.ppending.values()):
            at = [(x, y) for a, x, y in self.ppending.values() if a is ax]
            self._marks += ax.plot([q[0] for q in at], [q[1] for q in at], scalex=False, scaley=False, **self.MARK)
        for ax, _ln, key, xs, ys in self._vlines() if not self.ppending else ():        # 記號畫在看得到的線上（修過之後跟著動）
            want = [i for i in self.vpending.get(key, ()) if i < len(xs) and np.isfinite(ys[i])]
            if want:
                self._marks += self._mark(ax, xs, ys, want)
        for ax, rid, ch, xs, ys, idx in self._sets():
            want = self.pending.get((rid, ch))
            if not want:
                continue
            gone = SP.removed(rid, ch)
            m = np.array([i in want and (not self.vpending or i in gone) for i in idx], bool)
            if m.any():
                self._marks += self._mark(ax, xs, ys, np.flatnonzero(m))
        for (rid, ch), v in self.pending.items():
            n_gone += len(v & SP.removed(rid, ch))
        if self.mpending is not None:
            self._mark_map()
        self._share()
        if self.ppending:
            back = set(self.ppending) <= set(self._pick()._now())
            self.app.status(f"⌫ 已選 {len(self.ppending)} 點：按 Enter {'放回' if back else '拿掉（數字跟著重算）'}、Esc 取消", "info")
        elif n:
            restore = n_gone == n
            msg = (f"⌫ 已選 {n} 點：按 Enter（或再按一次「⌫ 修 noise」）{'放回' if restore else '拿掉'}、Esc 取消"
                   "（再點一次 / 再框一次 = 取消選那幾點）")
            self.app.status(msg, "info")
        try:
            self.app.canvas.draw_idle()
        except Exception:
            _swallowed()

    MANY = 30                                    # 選超過這麼多點：不畫紅圈（會把線蓋住），改成線後面的螢光筆底色

    def _mark(self, ax, xs, ys, want):
        """選到的點的記號；修過了 → 淡一點，看得到修完的樣子。"""
        want = np.sort(np.asarray(want, int))
        if len(want) <= self.MANY:
            return ax.plot(xs[want], ys[want], **(dict(self.MARK, ms=4, alpha=0.3) if self.done else self.MARK))
        x, y = np.asarray(xs, float)[want], np.asarray(ys, float)[want]
        cut = np.flatnonzero(np.diff(want) > 1) + 1         # 沒有連在一起的兩段：中間斷開
        return ax.plot(np.insert(x, cut, np.nan), np.insert(y, cut, np.nan), color="#ef4444", lw=9, alpha=0.12 if self.done else 0.3,
                       solid_capstyle="round", gid="nohover", zorder=1.5)

    def _mark_map(self):
        from matplotlib.patches import Rectangle
        mesh, (i0, i1, j0, j1) = self.mpending
        g = mesh.lta_grid
        try:
            X, Y = np.asarray(g[0], float), np.asarray(g[1], float)
            if X.ndim == 2:
                X, Y = X[i0:i1 + 1, j0:j1 + 1], Y[i0:i1 + 1, j0:j1 + 1]
                dx = dy = 0.0
            else:
                dx, dy = abs(float(np.nanmedian(np.diff(X)))) / 2, abs(float(np.nanmedian(np.diff(Y)))) / 2
                X, Y = X[i0:i1 + 1], Y[j0:j1 + 1]
            r = Rectangle((np.nanmin(X) - dx, np.nanmin(Y) - dy), np.ptp(X) + 2 * dx, np.ptp(Y) + 2 * dy, fill=False, ec="#dc2626",
                          lw=1.6, gid="nohover", zorder=21)
            mesh.axes.add_patch(r)
            self._marks.append(r)
        except Exception:
            _swallowed()

    def erase_at(self, x, y):
        """點一下：選 / 取消選最近的原始點（還沒套用）。回傳現在選了幾點；沒點到 → None。"""
        pk, ax = self._pick_ax(x, y)
        pt = pk.hit(ax, x, y, self.TOL) if pk is not None else None
        if pt is not None:
            return self._toggle_pick([pt])
        hit = self.nearest(x, y)
        near = self.view_nearest(x, y)
        if hit is None and near:                            # 這張圖對不到原始點：選畫出來的點
            self.mpending = None
            self._toggle_view(near)
            self._redraw()
            return self.n_any()
        if hit is None and not self._vlines(x, y) and self._select_map(x, y, x, y):
            return 1
        if hit is None:
            if not self._sets():
                self.app.status("附近沒有資料點：點在線上，或拖曳框選一段", "info")
            else:
                self.app.status("附近沒有資料點：點在跳點上，或拖曳框選一段", "info")
            return None
        rid, ch, i = hit
        self.mpending = None
        self._toggle_view(near)
        return self._select({(rid, ch): [i]})

    def erase_box(self, x0, y0, x1, y1, over=False):
        """框選：選 / 取消選框裡的點（還沒套用）。回傳現在選了幾點；框裡沒有點 → None。"""
        if not over:
            got = self._pick_box(x0, y0, x1, y1)
            if got is not None:
                return got
        groups = self.in_box(x0, y0, x1, y1)
        seen = self.view_in_box(x0, y0, x1, y1)
        if not groups and not over:                         # 色圖上疊著算出來的點（Ic、峰…）：先選色圖（修原始資料，點會跟著重算）
            self.alt = ("改選圖上的點", "_swap", (x0, y0, x1, y1, True)) if seen else None
            if self._select_map(x0, y0, x1, y1):
                return self.n_any()
        self.alt = ("改選色圖", "_swap", (x0, y0, x1, y1, False)) if over else None
        rids = sorted({k[0] for k in groups} | {int(m.group(1)) for m in (re.match(r"r(\d+)\|", k) for k in seen) if m})
        if not over and len(rids) > 1:                      # 框到好幾筆：可以輪流只選其中一筆
            self.alt = ("只選一條 ▸", "_only", (groups, seen, rids, 0))
        if groups or seen:
            self.mpending = None
            self._toggle_view(seen)
        if seen and not groups:
            self._redraw()
            return self.n_any()
        if not groups:
            self.app.status("框裡沒有資料點", "info")
            return None
        return self._select(groups)

    def _only(self, groups, seen, rids, k):
        """框到好幾筆：只留第 k 筆；再按 = 下一筆，輪完一圈 = 全部。"""
        rid = rids[k] if k < len(rids) else None
        self.done, self.mpending = False, None
        self.pending = {q: set(v) for q, v in groups.items() if rid in (None, q[0])}
        self.vpending = {q: set(v) for q, v in seen.items() if rid is None or q.startswith(f"r{rid}|")}
        lab = next((str(it.label) for it in self.app.last_items if it.run_id == rid), f"run {rid}") if rid is not None else ""
        lab = lab if len(lab) <= 14 else lab[:13] + "…"
        self.alt = (f"{lab} ▸" if lab else "只選一條 ▸", "_only", (groups, seen, rids, k + 1 if rid is not None else 0))
        self._redraw()
        return self.n_any()

    def _swap(self, x0, y0, x1, y1, over):
        """同一個框，換選另一種（色圖 ↔ 疊在上面的點）。"""
        self.pending, self.ppending, self.vpending, self.mpending, self.done = {}, {}, {}, None, False
        return self.erase_box(x0, y0, x1, y1, over)

    def apply(self):
        """Enter：套用選的點（拿掉；選的全部都已經拿掉 → 放回）。回傳 (做了什麼, 幾點)。"""
        if self.ppending:
            return self.apply_pick()
        if not self.pending and (self.vpending or self.mpending is not None):
            from . import noise_ui as NZ
            return "拿掉", NZ.apply(self.app, "cut")
        if not self.pending:
            self.app.status("還沒選點：⌫ 修 noise 開著時點一下或框選，再按 Enter", "info")
            return None
        groups = {k: sorted(v) for k, v in self.pending.items()}
        self.pending, self.ppending, self.vpending, self.mpending = {}, {}, {}, None
        self._redraw()
        return self.app.toggle_spikes(groups)

    def apply_pick(self, on=None):
        """這個分析自己可以刪的點：拿掉（on=False 放回）→ 線、結果卡、文字結果一起重算；不留記號，Ctrl+Z 復原。"""
        pk, ids = self._pick(), list(self.ppending)
        cur = set(pk._now())
        on = not all(i in cur for i in ids) if on is None else on
        where = pk._said(ids[0], self.ppending[ids[0]][1]) if len(ids) == 1 else f" {len(ids)} 點"
        self.pending, self.ppending, self.vpending, self.mpending, self.alt = {}, {}, {}, None, None
        self._redraw()
        what, n = pk.apply_ids(ids, on, f"⌫ {'拿掉' if on else '放回'}{where}：數字跟著重算了（Ctrl+Z 復原）")
        return "拿掉" if on else "放回", n

    def cancel(self):
        """Esc：取消選取（什麼都不改）。"""
        n = self.n_any()
        self.pending, self.ppending, self.vpending, self.mpending, self.alt = {}, {}, {}, None, None
        self._redraw()
        if n:
            self.app.status("取消選取", "info")
        return n


class SplitTool:
    """疊圖（微分在上、曲線在下）中間那條淡淡的虛線：按住上下拖 → 改兩邊佔的高度（參數 tw_split；v2.74.0，使用者 2026-12-17）。"""

    TOL = 6

    def __init__(self, app):
        self.app = app
        self.drag = None
        c = app.canvas
        self.cids = [c.mpl_connect("button_press_event", self.on_press),
                     c.mpl_connect("motion_notify_event", self.on_motion),
                     c.mpl_connect("button_release_event", self.on_release)]

    def disconnect(self):
        for cid in self.cids:
            try:
                self.app.canvas.mpl_disconnect(cid)
            except Exception:
                _swallowed()
        self.cids = []

    def handles(self):
        out = []
        for ax in getattr(self.app.fig, "axes", []) or []:
            for ln in ax.get_lines():
                if getattr(ln, "lta_split", False):
                    out.append((ax, ln))
        return out

    def hit(self, x, y):
        for ax, ln in self.handles():
            try:
                bb = ax.bbox
                if not (bb.x0 <= x <= bb.x1):
                    continue
                yy = bb.y0 + float(ln.get_ydata()[0]) * bb.height
                if abs(y - yy) <= self.TOL:
                    return ax, ln
            except Exception:
                continue
        return None

    def on_press(self, event):
        if _busy(self.app) or str(getattr(self.app.toolbar, "mode", "")) or event.button != 1:
            return
        h = self.hit(event.x, event.y)
        if h is not None:
            self.drag = h
            try:                                            # v2.103.0：拖動時只重畫這條線（blit）；先整張畫一次，背景裡就沒有它
                h[1].set_animated(True)
                self.app.canvas.draw()
            except Exception:
                _swallowed()

    def _frac(self, ax, y):
        bb = ax.bbox
        return float(np.clip((y - bb.y0) / max(bb.height, 1.0), 0.0, 1.0))

    def on_motion(self, event):
        if self.drag is None:
            try:
                w = self.app.canvas.get_tk_widget()
                on = self.hit(event.x, event.y) is not None and not _busy(self.app)
                if on != getattr(self, "_cursor_on", False):
                    w.configure(cursor="sb_v_double_arrow" if on else "")
                    self._cursor_on = on
            except Exception:
                _swallowed()
            return
        ax, ln = self.drag
        f = self._frac(ax, event.y)
        ln.set_ydata([f, f])
        try:
            rubber(self.app, ax, ln)
        except Exception:
            _swallowed()

    def on_release(self, event):
        if self.drag is None:
            return
        ax, ln = self.drag
        self.drag = None
        rubber_done(self.app, ln)
        try:
            ln.set_animated(False)
        except Exception:
            _swallowed()
        return self.apply(self._frac(ax, event.y))

    def apply(self, y_frac):
        """分界拖到座標軸的 y_frac（0 = 下、1 = 上）→ 微分佔的高度 = 0.95 − y（0.2–0.8）。"""
        from ..analysis1d._common import SPLIT_RANGE
        top = round(float(np.clip(0.95 - y_frac, *SPLIT_RANGE)), 2)
        self.app.set_params({"tw_split": top}, f"微分佔 {top:.0%} 高度、曲線佔 {0.9 - top:.0%}（Ctrl+Z 復原）")
        return top
