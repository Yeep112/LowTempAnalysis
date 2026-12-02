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
        self.press = None
        c = app.canvas
        self.cids = [c.mpl_connect("button_press_event", self.on_press),
                     c.mpl_connect("button_release_event", self.on_release)]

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
        self.press = (event.x, event.y, self._near(event))

    def on_release(self, event):
        if self.press is None:
            return
        x, y, hit = self.press
        self.press = None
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


def parse_ids(text):
    return {t.strip() for t in str(text or "").split(",") if t.strip()}
