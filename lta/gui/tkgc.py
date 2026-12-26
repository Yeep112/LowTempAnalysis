"""Tk 的變數、圖、字型在背景執行緒被回收時，不要停下來等（v2.166.0）。

tkinter 的 Variable、Image、Font 被 Python 回收時（__del__）會叫 Tk 把名字刪掉。回收發生在哪一個執行緒不一定：剛好在背景讀檔的執行緒，
tkinter 就會停下來等主執行緒來做。主執行緒那時如果正在等背景執行緒手上的鎖（要讀同一份資料），兩邊互等，整個軟體卡死；
主執行緒不在 mainloop 裡（啟動畫面、自我測試）則是每一個白等 1 秒（雲端 Windows 3.9 有一次等掉一分多鐘）。
→ 不在主執行緒回收的先記下來，主執行緒輪到自己的時候再刪（drain，App 每次看佇列時順便做；平常是空的）。
"""
from __future__ import annotations

import sys
import threading
from collections import deque

from ..core.quiet import swallowed as _swallowed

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
    for cls, later in zip(kinds, (_var, _image, _font)):
        real = getattr(cls, "__del__", None)
        if real is None or getattr(real, "_lta", False):
            continue

        def __del__(self, _real=real, _later=later, _main=_in_main, _ending=sys.is_finalizing):
            if _ending() or _main():                         # Python 正在結束：模組裡的名字已經清掉了，照 tkinter 原本的（v2.167.0）
                _real(self)
            else:
                _later(self)
        __del__._lta = True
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


def _font(f):
    if getattr(f, "delete_font", False):
        LEFT.append((f._tk, "font", f.name, ()))


def drain(limit=300):
    """主執行緒叫：把記下來的刪掉（一次最多 limit 個，不擋畫面）。回傳刪了幾個。"""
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
                _swallowed()
    return n
