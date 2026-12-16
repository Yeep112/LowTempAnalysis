"""圖上的兩種互動（分析功能在 Result 裡宣告，介面負責滑鼠）：

  span：Shift + 拖曳 → 設定擬合範圍（參數 lo / hi，X 軸顯示單位）；Shift + 右鍵 → 清除範圍
  pick：點一下資料點 → 排除 / 放回（存在一個文字參數裡，逗號分開的 id）

改參數走一般的參數變數，所以會自動重畫、可以 Ctrl+Z 復原。"""
import numpy as np


def _fmt(v):
    return f"{float(v):.4g}"


class SpanTool:
    def __init__(self, app, spec):
        self.app, self.ax = app, spec["ax"]
        try:                                                # 有右軸（twinx）時，滑鼠事件落在右軸上也算
            self.axes = set(self.ax.get_shared_x_axes().get_siblings(self.ax)) | {self.ax}
        except Exception:
            self.axes = {self.ax}
        self.lo_key, self.hi_key = spec.get("lo", "lo"), spec.get("hi", "hi")
        self.label = spec.get("label", "範圍")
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
                pass
        self.cids = []
        self._drop_patch()

    @staticmethod
    def _shift(event):
        mods = getattr(event, "modifiers", None) or ()
        return "shift" in mods or "shift" in str(getattr(event, "key", "") or "")

    def _busy(self):
        return bool(str(getattr(self.app.toolbar, "mode", "")))

    def on_press(self, event):
        if self._busy() or event.inaxes not in self.axes or not self._shift(event) or event.xdata is None:
            return
        if event.button == 3:                                   # Shift + 右鍵：清除範圍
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
            self.patch = self.ax.axvspan(a, b, color="#2563eb", alpha=0.18, lw=0, gid="nohover")
        else:
            self.patch.set_x(a)
            self.patch.set_width(b - a)
        self.app.canvas.draw_idle()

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
        self.app.set_params({self.lo_key: _fmt(a), self.hi_key: _fmt(b)}, f"{self.label}：{_fmt(a)} ~ {_fmt(b)}")

    def _drop_patch(self):
        if self.patch is not None:
            try:
                self.patch.remove()
            except Exception:
                pass
            self.patch = None


class PickTool:
    """點一下資料點：在參數 key（逗號分開的 id）裡加入 / 拿掉。"""

    def __init__(self, app, spec):
        self.app, self.ax = app, spec["ax"]
        self.axes = spec.get("axes") or [self.ax]
        self.key = spec.get("key", "exclude")
        self.points = list(spec.get("points") or [])
        self.label = spec.get("label", "點")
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
                pass
        self.cids = []

    def _near(self, event, tol=8):
        best, hit = tol, None
        for pt in self.points:
            ax = pt[3] if len(pt) > 3 else self.ax
            if ax is not event.inaxes:
                continue
            try:
                px, py = ax.transData.transform((pt[0], pt[1]))
            except Exception:
                continue
            d = float(np.hypot(px - event.x, py - event.y))
            if d <= best:
                best, hit = d, pt
        return hit

    def on_press(self, event):
        if str(getattr(self.app.toolbar, "mode", "")) or event.button != 1 or event.inaxes not in self.axes:
            return
        if SpanTool._shift(event) or getattr(event, "dblclick", False):
            return
        self.press = (event.x, event.y, self._near(event), event.inaxes)

    def _in_box(self, ax, x0, y0, x1, y1):
        """框（像素座標）裡面的點。"""
        lo_x, hi_x, lo_y, hi_y = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
        out = []
        for pt in self.points:
            if (pt[3] if len(pt) > 3 else self.ax) is not ax:
                continue
            try:
                px, py = ax.transData.transform((pt[0], pt[1]))
            except Exception:
                continue
            if lo_x <= px <= hi_x and lo_y <= py <= hi_y:
                out.append(str(pt[2]))
        return out

    def on_motion(self, event):
        if self.press is None or not self.box or len(self.press) < 4:
            return
        x, y, _hit, ax = self.press
        if abs(event.x - x) < 6 and abs(event.y - y) < 6:
            return
        try:
            inv = ax.transData.inverted()
            (dx0, dy0), (dx1, dy1) = inv.transform((x, y)), inv.transform((event.x, event.y))
            if self._rect is None:
                from matplotlib.patches import Rectangle
                self._rect = Rectangle((dx0, dy0), dx1 - dx0, dy1 - dy0, fill=True, fc="#38bdf8", alpha=0.15,
                                       ec="#0284c7", lw=1, ls="--", gid="nohover")
                ax.add_patch(self._rect)
            else:
                self._rect.set_bounds(dx0, dy0, dx1 - dx0, dy1 - dy0)
            self.app.canvas.draw_idle()
        except Exception:
            pass

    def _drop_rect(self):
        if self._rect is not None:
            try:
                self._rect.remove()
            except Exception:
                pass
            self._rect = None

    def on_release(self, event):
        if self.press is None:
            return
        x, y, hit = self.press[:3]
        ax = self.press[3] if len(self.press) > 3 else None
        self.press = None
        self._drop_rect()
        if self.box and ax is not None and (abs(event.x - x) > 8 or abs(event.y - y) > 8):
            self.toggle_box(ax, x, y, event.x, event.y)
            return
        if hit is None or abs(event.x - x) > 5 or abs(event.y - y) > 5:
            return
        pid = str(hit[2])
        cur = [t.strip() for t in str(self.app.current_param(self.key) or "").split(",") if t.strip()]
        if pid in cur:
            cur.remove(pid)
            what = "放回"
        else:
            cur.append(pid)
            what = "排除"
        self.app.set_params({self.key: ", ".join(cur)}, f"{what}{self.label} {pid}（再點一下{'排除' if what == '放回' else '放回'}；Ctrl+Z 復原）")


    def toggle_box(self, ax, x0, y0, x1, y1):
        """框裡的點：還有沒排除的 → 全部排除；全部都已經排除 → 全部放回。回傳 (做了什麼, 幾個)。"""
        ids = self._in_box(ax, x0, y0, x1, y1)
        if not ids:
            self.app.status("框裡沒有可以排除的" + self.label, "info")
            return None, 0
        cur = [t.strip() for t in str(self.app.current_param(self.key) or "").split(",") if t.strip()]
        if all(i in cur for i in ids):
            cur = [t for t in cur if t not in ids]
            what = "放回"
        else:
            cur += [i for i in ids if i not in cur]
            what = "排除"
        self.app.set_params({self.key: ", ".join(cur)},
                            f"框選{what} {len(ids)} 個{self.label}（同一個框再拖一次{'排除' if what == '放回' else '放回'}；Ctrl+Z 復原）")
        return what, len(ids)


def parse_ids(text):
    return {t.strip() for t in str(text or "").split(",") if t.strip()}
