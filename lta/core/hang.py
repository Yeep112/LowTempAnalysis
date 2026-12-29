"""整個視窗沒有反應、或突然不見的時候，記下那時候停在哪裡（1.18.0，另外補進 1.15.1；從 Yeep Hub v0.87.0 的 `yeephub/hang.py` 搬來）。

為什麼：各軟體自己的卡頓紀錄（Yeep Hub stalls、Magic Tool stallwatch、LowTempAnalysis perflog）都要等畫面回來才寫得出來。真的整個停住、只能從工作管理員關掉的那種，什麼都沒有留下來，只能猜。
怎麼做：主視窗每 BEAT_S 秒跟 Python 內建的看門的（faulthandler）說一聲「還在」。超過 AFTER_S 秒沒說，看門的就把每個執行緒停在
        哪個檔、第幾行寫進 hang.log；畫面回來時、或下次打開時交給 note(一段字)，要記在哪裡由各軟體決定。
        突然不見（當掉）的那一刻也由它寫進同一個檔，下次打開時看得到。
記什麼：只有程式的檔名、行號、函式名；沒有資料、沒有畫面上的字。資料夾在交出去之前就拿掉（`tidy`：裡面有使用者名稱）。
不算的：電腦睡著、被系統暫停（主程式停在「等你動」的地方，不是停在某個函式裡）、開著系統的對話框等你按、Windows 自己處理掉的小錯。
        正常結束就把檔案刪掉。
用法：`watch = hang.Watch(root, 紀錄資料夾, note, name="Magic Tool", crash=False, back=False).start()`，mainloop 結束後 `watch.stop()`。
        crash=False：軟體自己已經有當掉的紀錄（faulthandler 只能寫到一個檔）。back=False：停住又恢復的由軟體自己的卡頓紀錄記，這裡只管沒有回來的。
依賴：只用標準函式庫。
"""
from __future__ import annotations

import faulthandler
import os
import re
import time

AFTER_S, BEAT_S = 30, 5
STUCK = "Timeout ("            # 看門的寫的第一行
CRASH = ("Fatal Python error", "access violation", "stack overflow", "Segmentation fault", "Aborted")
WAITING = ("messagebox.py", "commondialog.py", "filedialog.py")          # 系統的對話框開著：是在等使用者，不是停住


_FILE = re.compile(r'File "([^"]*)"')


def tidy(text):
    """檔案只留最後兩層（gui/app.py）：前面的資料夾有使用者名稱，找問題也用不到。"""
    return _FILE.sub(lambda m: 'File "' + "/".join(re.split(r"[\\/]+", m[1])[-2:]) + '"', text)


def really(text):
    """看門的寫的是不是真的停住：主視窗那個執行緒最裡面那一行就是 mainloop＝它在等使用者動（電腦睡著、被暫停），不算；停在對話框也不算。"""
    if STUCK not in text or any(w in text for w in WAITING):
        return False
    for block in text.split("\n\n"):
        lines = [ln for ln in block.splitlines() if ln.lstrip().startswith("File ")]
        if any(ln.endswith(" in mainloop") for ln in lines):
            return not lines[0].endswith(" in mainloop")
    return True                                          # 還沒開始等使用者動（打開的時候就停住）


class Watch:
    def __init__(self, root, folder, note, name="Yeep Hub", after=AFTER_S, beat=BEAT_S, crash=True, back=True):
        self.root, self.note, self.name, self.after, self.beat = root, note, name, after, beat
        self.crash, self.back = crash, back
        self.path = os.path.join(folder, "hang.log")
        self.f = self.job = None
        self.last = time.monotonic()

    def _take(self):
        """看門的寫了什麼（沒有 → ""）。"""
        try:
            with open(self.path, encoding="utf-8", errors="replace") as f:
                return f.read().strip()
        except OSError:
            return ""

    def _new_file(self):
        if self.f is not None:
            self.f.close()
        self.f = open(self.path, "w", encoding="utf-8")
        if self.crash:
            faulthandler.enable(file=self.f)             # 當掉的那一刻也寫在這裡

    def start(self):
        """先看上次有沒有停住就沒回來過，再開始看著。寫不了檔就算了。"""
        left = self._take()
        if any(w in left for w in CRASH):
            self.note(f"{self.name} 上次突然不見（當掉了），那時候在：\n{tidy(left)}")
        elif really(left):
            self.note(f"{self.name} 上次整個沒有反應（超過 {self.after:g} 秒），停在：\n{tidy(left)}")
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            self._new_file()
        except OSError:
            self.f = None
            return self
        self._tick()
        return self

    def _tick(self):
        self.job = None
        if self.f is None:
            return
        try:
            faulthandler.cancel_dump_traceback_later()
            if os.fstat(self.f.fileno()).st_size:
                text = self._take()
                if self.back and really(text):
                    self.note(f"{self.name} 有 {time.monotonic() - self.last:.0f} 秒整個沒有反應，後來又好了。那時候停在：\n{tidy(text)}")
                self._new_file()
            self.last = time.monotonic()
            faulthandler.dump_traceback_later(self.after, file=self.f)
        except (OSError, ValueError, RuntimeError):
            pass
        self.job = self.root.after(int(self.beat * 1000), self._tick)

    def stop(self):
        """正常結束：不看了，檔案刪掉（留著的話下次會以為是停住）。"""
        faulthandler.cancel_dump_traceback_later()
        if self.f is not None and self.crash:
            faulthandler.disable()
        if self.job is not None:
            try:
                self.root.after_cancel(self.job)
            except Exception:  # noqa: BLE001 — 視窗已經關了
                pass
            self.job = None
        if self.f is not None:
            self.f.close()
            self.f = None
            try:
                os.remove(self.path)
            except OSError:
                pass
