"""效能紀錄：記下平常操作花了多少時間（畫圖、換功能、開資料庫）與畫面卡住的時候。

只存在這台電腦（%LOCALAPPDATA%\\LowTempAnalysis\\perf_log.jsonl，最多約 2000 筆），不記資料內容，
只記功能名稱、筆數、秒數。AI 連線的 get_perf_log 工具可以讀，用來找出真正慢的地方。
"""
from __future__ import annotations
from ..core.quiet import swallowed as _swallowed

import json
import os
import threading
import time

KEEP = 2000


def log_path():
    from ..core import paths as P
    return P.file("perf_log.jsonl")


class PerfLog:
    def __init__(self, root=None):
        self.root = root
        self.lock = threading.Lock()
        self.recent = []
        self.action = "啟動"
        self._beat = None
        self._buf = []
        self._last_flush = time.time()

    # ------------------------------------------------------------------ 記錄
    def record(self, kind, **fields):
        e = {"t": round(time.time(), 2), "kind": kind}
        e.update({k: (round(v, 3) if isinstance(v, float) else v) for k, v in fields.items()})
        with self.lock:
            self.recent.append(e)
            del self.recent[:-KEEP]
            self._buf.append(e)
        if len(self._buf) >= 20 or time.time() - self._last_flush > 30:
            self.flush()
        return e

    def flush(self):
        with self.lock:
            buf, self._buf = self._buf, []
        self._last_flush = time.time()
        if not buf:
            return
        try:
            path = log_path()
            with open(path, "a", encoding="utf-8") as f:
                for e in buf:
                    f.write(json.dumps(e, ensure_ascii=False) + "\n")
            if os.path.getsize(path) > 600_000:              # 太大就只留最近的
                with open(path, encoding="utf-8") as f:
                    lines = f.readlines()[-KEEP:]
                with open(path, "w", encoding="utf-8") as f:
                    f.writelines(lines)
        except OSError:
            pass

    def load(self, limit=KEEP):
        """讀檔案裡的紀錄（含之前開軟體時的）＋還沒寫進檔案的。"""
        out = []
        try:
            with open(log_path(), encoding="utf-8") as f:
                for ln in f.readlines()[-limit:]:
                    try:
                        out.append(json.loads(ln))
                    except ValueError:
                        pass
        except OSError:
            pass
        with self.lock:
            out += list(self._buf)
        return out[-limit:]

    def clear(self):
        with self.lock:
            self.recent, self._buf = [], []
        try:
            os.remove(log_path())
        except OSError:
            pass

    # ------------------------------------------------------------------ 畫面卡住偵測
    def start_watchdog(self, interval=0.1, threshold=0.45):
        """每 0.1 秒排一次空工作；實際隔太久才執行 = 畫面卡住了（記下卡多久、當時在做什麼）。"""
        if self.root is None:
            return
        self._expect = time.perf_counter() + interval

        self._where = None
        self._watch_stop = False
        if getattr(self, "_watch_thread", None) is None:           # v2.114.0：卡住時記下主執行緒停在哪（使用者同意加）
            import threading
            self._native_id = threading.get_native_id()
            self._watch_thread = threading.Thread(target=self._watch, args=(threading.get_ident(), threshold),
                                                  name="lta-stall-watch", daemon=True)
            self._watch_thread.start()

        def beat():
            now = time.perf_counter()
            lag = now - self._expect
            if lag > threshold and not str(self._where or "").startswith(BY_USER):
                self.record("stall", s=lag, during=self.action, where=self._where or "")
            self._where = None
            self._expect = time.perf_counter() + interval
            try:
                self._beat = self.root.after(int(interval * 1000), beat)
            except Exception:
                _swallowed()
        self._beat = self.root.after(int(interval * 1000), beat)


    def _watch_once(self, main_id, threshold):
        """畫面已經卡超過 threshold、這次卡住還沒記過 → 記下主執行緒現在停在哪（給 beat() 寫進紀錄）。"""
        if self._where is None and time.perf_counter() - self._expect > threshold:
            import sys
            why = user_modal(getattr(self, "_native_id", 0))
            if why:                                        # v2.126.0：使用者正在拖曳視窗 / 開著選單，不是軟體卡住
                self._where = f"{BY_USER}{why}）"
                return True
            self._where = where_text(sys._current_frames().get(main_id)) or "?"
            return True
        return False

    def _watch(self, main_id, threshold):
        """很輕的監看執行緒：每 0.25 秒醒一次、只比一個時間；平常什麼都不做。"""
        while not getattr(self, "_watch_stop", False):
            time.sleep(0.25)
            try:
                self._watch_once(main_id, threshold)
            except Exception:
                _swallowed()

    def stop_watchdog(self):
        self._watch_stop = True


BY_USER = "（使用者"


def user_modal(thread_id):
    """Windows：這個執行緒是不是在「拖曳 / 縮放視窗」或「開著選單」（系統自己的迴圈，Tk 的計時器會停）→ 說明文字；都不是 → ""。
    以前這種情形也被記成「畫面卡住」（使用者 2026-12-23 的紀錄：19:31 三筆裡有兩筆停在 mainloop，沒有任何程式在跑）。"""
    import sys
    if not sys.platform.startswith("win") or not thread_id:
        return ""
    import ctypes
    from ctypes import wintypes

    class Info(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD)] \
            + [(n_, wintypes.HWND) for n_ in ("active", "focus", "capture", "menu", "move", "caret")] + [("rc", wintypes.RECT)]
    gi = Info()
    gi.cbSize = ctypes.sizeof(Info)
    if not ctypes.windll.user32.GetGUIThreadInfo(wintypes.DWORD(int(thread_id)), ctypes.byref(gi)):
        return ""
    if gi.flags & 0x2:                                     # GUI_INMOVESIZE
        return "拖曳或縮放視窗"
    return "開著選單" if gi.flags & (0x4 | 0x8 | 0x10) else ""


def where_text(frame, n=4):
    """主執行緒停在哪：最裡面 n 層「檔名:行號 函式」（只記程式位置，不記任何資料）。軟體自己的和 tkinter 的才列。"""
    import traceback
    if frame is None:
        return ""
    out = []
    for f in traceback.extract_stack(frame):
        fn = f.filename.replace("\\", "/")
        if "/lta/" in fn or "/tkinter/" in fn or "/matplotlib/" in fn:
            t = f"{fn.rsplit('/', 1)[-1]}:{f.lineno} {f.name}"
            if out and out[-1].rsplit(" ", 1)[-1] == f.name and out[-1].split(":")[0] == t.split(":")[0]:
                out[-1] = t                                # 同一個函式一層一層叫自己（destroy…）：只留一層，看得到是誰叫的
                continue
            out.append(t)
    return " ← ".join(reversed(out[-n:]))


# 不算「慢」的紀錄：背景預先算的、預先載入的、啟動各步驟（另外看）、使用者自己選檔花的時間
NOT_SLOW = ("prefetch", "warm", "startup_steps")


def counts_as_slow(e):
    """這筆紀錄要不要放進「最慢的動作」排行（v2.104.0）。
    第一次開好資料庫的 startup 紀錄是「開軟體到資料庫列出來」，含自己選檔的時間（67 秒是在選檔，不是慢），
    舊版沒寫名稱的那種也一樣不算。"""
    k = e.get("kind")
    if k in NOT_SLOW:
        return False
    if k == "startup" and (e.get("user_wait") or not e.get("what")):
        return False
    return True


def week_top(entries, n=5, days=7, now=None):
    """最近 days 天最慢的 n 件事（⚙ 設定、效能報告用）：[{kind, name, count, median_s, max_s}] ＋ 卡住次數。"""
    now = time.time() if now is None else now
    recent = [e for e in entries if float(e.get("t") or 0) >= now - days * 86400]
    s = summarize(recent, only_slow=True)
    return s["slowest"][:n], len(s["stalls"])


def startup_breakdown(entries, last=5):
    """最近幾次開軟體每一步花的時間（中位數）：{步驟: 秒}，沒有紀錄回 {}。"""
    rows = [e for e in entries if e.get("kind") == "startup_steps"][-last:]
    keys = []
    for e in rows:
        for k in e:
            if k not in ("t", "kind") and k not in keys:
                keys.append(k)
    out = {}
    for k in keys:
        vals = sorted(float(e[k]) for e in rows if isinstance(e.get(k), (int, float)))
        if vals:
            out[k] = round(vals[len(vals) // 2], 2)
    return out


def entry_name(e):
    """這筆紀錄的名稱（v2.104.0：沒名稱的舊版啟動紀錄補上說明，才分得出來）。"""
    name = e.get("analysis") or e.get("what") or ""
    if not name and e.get("kind") == "startup":
        name = "（舊版的啟動紀錄：開軟體到資料庫列出來，含選檔時間）"
    return name


def summarize(entries, only_slow=False):
    """依種類、功能整理：次數、中位數、最慢；卡住的紀錄另外列。
    only_slow=True：不算背景預先算的、第一次開資料庫（含選檔時間）這類，只留使用者真的會等的動作（排行榜用）。"""
    groups = {}
    stalls = []
    for e in entries:
        k = e.get("kind")
        if k == "stall":
            stalls.append(e)
            continue
        if k == "startup_steps":                          # 啟動各步驟：一筆有好幾個欄位，另外讀（startup_breakdown）
            continue
        if only_slow and not counts_as_slow(e):
            continue
        key = (k, entry_name(e))
        groups.setdefault(key, []).append(float(e.get("s") or e.get("total_s") or 0))
    rows = []
    for (k, name), vals in groups.items():
        vals.sort()
        rows.append({"kind": k, "name": name, "count": len(vals), "median_s": round(vals[len(vals) // 2], 3),
                     "max_s": round(vals[-1], 3)})
    rows.sort(key=lambda r: -r["median_s"] * r["count"] ** 0.5)
    stalls.sort(key=lambda e: -float(e.get("s", 0)))
    # 每次開軟體後的第一張圖（看預先載入字型 / 數學式有沒有用）
    firsts = [{k: e.get(k) for k in ("t", "analysis", "draw_s", "show_s", "math", "warmed")}
              for e in entries if e.get("kind") == "plot" and e.get("first")][-10:]
    return {"slowest": rows[:30], "stalls": stalls[:30], "first_plots": firsts, "total_entries": len(entries)}
