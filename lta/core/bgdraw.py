"""背景畫圖的執行緒（小圖、示意圖、先載入字型、先算下一張）都從這裡開：程式結束之前等它們收尾（v2.218.0）。

Python 結束時會硬停掉還在跑的背景執行緒。Linux、Mac 上它如果正在載字型（matplotlib 的 C++ 程式），整個程式會當掉：結束碼 139，Mac 會跳出「意外結束」。
剛打開、剛換配色就關掉最容易遇到，那時候背景正在載中文字型。等的時候視窗已經不見了，看不出來。
"""
from __future__ import annotations

import atexit
import threading
import time
import weakref

LIMIT = 3.0               # 最多等幾秒；畫一張小圖不到 0.1 秒，載字型大約 1 秒
_ON = weakref.WeakSet()


def start(work, name="draw"):
    """在背景跑 work()。會用到 matplotlib 的都從這裡開。"""
    th = threading.Thread(target=work, name=f"lta-{name}", daemon=True)
    th.start()
    _ON.add(th)
    return th


def wait(limit=LIMIT):
    """等它們做完，太久就不等了。回傳還有幾個沒做完。"""
    end = time.monotonic() + limit
    for th in list(_ON):
        if th is not threading.current_thread():
            th.join(max(0.0, end - time.monotonic()))
    return sum(th.is_alive() for th in list(_ON))


atexit.register(wait)
