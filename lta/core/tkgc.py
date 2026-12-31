"""Tk 的變數、圖、字型在背景執行緒被回收時，不要停下來等（1.19.0，從 LowTempAnalysis v2.166.0 的 gui/tkgc.py 搬來）。

tkinter 的 Variable、Image、Font 被 Python 回收時（__del__）會叫 Tk 把名字刪掉。回收發生在哪一個執行緒不一定：剛好在背景讀檔的執行緒，
tkinter 就會停下來等主執行緒來做。主執行緒那時如果正在等背景執行緒手上的鎖（要讀同一份資料），兩邊互等，整個軟體卡死；
主執行緒不在 mainloop 裡（啟動畫面、自我測試）則是每一個白等 1 秒（雲端 Windows 3.9 有一次等掉一分多鐘）。
→ 不在主執行緒回收的先記下來，主執行緒輪到自己的時候再刪（drain；平常是空的）。

用法：開視窗之前 install()；主執行緒本來就固定會跑的地方（看佇列、計時器）叫 drain()。沒有那種地方的用 watch(root)：每半秒看一次，空的就什麼都不做。
依賴：只用標準函式庫（tkinter；沒有的電腦 install() 回傳 False）。
"""
from __future__ import annotations

import sys
import threading
from collections import deque

LEFT = deque()                      # 還沒刪的：(tkapp, 種類, 名字, 附帶的回呼)；deque 的 append / popleft 不用鎖


def _in_main():
    return threading.current_thread() is threading.main_thread()


def install():
    """換掉三個 __del__（可以重複呼叫）。回傳這次有沒有換。"""
    try:
        import tkinter
        from tkinter import font as tkfont
        kinds = (tkinter.Variable, tkinter.Image, tkfont.Font)
    except (ImportError, AttributeError):
        return False                                         # 沒有 Tk、測試用的假 Tk
    done = False
    kinds, laters = list(kinds), [_var, _image, _font]
    pil = sys.modules.get("PIL.ImageTk")                     # Pillow 的圖自己另外寫了一套回收（1.19.1）。載入了才換，所以載入之後再叫一次 install()
    for name in ("PhotoImage", "BitmapImage"):
        if hasattr(pil, name):
            kinds.append(getattr(pil, name))
            laters.append(_pil_image)
    for cls, later in zip(kinds, laters):
        real = getattr(cls, "__del__", None)
        if real is None or getattr(real, "_yeep", False):
            continue

        def __del__(self, _real=real, _later=later, _main=_in_main, _ending=sys.is_finalizing):
            if _ending() or _main():                         # Python 正在結束：模組裡的名字已經清掉了，照 tkinter 原本的（v2.167.0）
                _real(self)
            else:
                _later(self)
        __del__._yeep = True
        cls.__del__ = __del__
        done = True
    return done


def _var(v):
    if getattr(v, "_tk", None) is not None:
        LEFT.append((v._tk, "var", v._name, tuple(getattr(v, "_tclCommands", None) or ())))
        v._tclCommands = None


def _image(im):
    if getattr(im, "name", None):
        LEFT.append((im.tk, "image", im.name, ()))


def _pil_image(im):
    for key, photo in list(vars(im).items()):                # _PhotoImage__photo、_BitmapImage__photo
        if key.endswith("__photo") and getattr(photo, "name", None):
            LEFT.append((photo.tk, "image", photo.name, ()))
            photo.name = None                                # 裡面那張 tkinter 的圖不要再刪一次


def _font(f):
    if getattr(f, "delete_font", False):
        LEFT.append((f._tk, "font", f.name, ()))


def drain(limit=300, note=None):
    """主執行緒叫：把記下來的刪掉（一次最多 limit 個，不擋畫面）。回傳刪了幾個。note：沒料到的錯交給它（在 except 裡叫，不給就算了）。"""
    n = 0
    while LEFT and n < limit:
        try:
            tk, kind, name, cmds = LEFT.popleft()
        except IndexError:
            break
        n += 1
        try:
            if kind == "var":
                if tk.getboolean(tk.call("info", "exists", name)):
                    tk.globalunsetvar(name)
                for c in cmds:
                    tk.deletecommand(c)
            else:
                tk.call(kind, "delete", name)
        except Exception as e:                               # 那個視窗程式已經關了、名字已經不在：沒有東西要刪
            if type(e).__name__ not in ("TclError", "RuntimeError"):
                if note is not None:
                    note()
    return n


def watch(root, every=500, note=None):
    """主執行緒每 every 毫秒看一次；視窗關了就停。回傳一個「停下來」的函式。"""
    job = [None]

    def tick():
        job[0] = None
        if LEFT:
            drain(note=note)
        try:
            job[0] = root.after(every, tick)
        except Exception:                                    # 視窗已經關了
            pass

    def stop():
        if job[0] is not None:
            try:
                root.after_cancel(job[0])
            except Exception:
                pass
            job[0] = None

    tick()
    return stop
