"""效能紀錄：記下平常操作花了多少時間（畫圖、換功能、開資料庫）與畫面卡住的時候。

只存在這台電腦（%LOCALAPPDATA%\\LowTempAnalysis\\perf_log.jsonl，最多約 2000 筆），不記資料內容，
只記功能名稱、筆數、秒數。AI 連線的 get_perf_log 工具可以讀，用來找出真正慢的地方。
"""
import json
import os
import threading
import time

KEEP = 2000


def log_path():
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
    d = os.path.join(base, "LowTempAnalysis")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "perf_log.jsonl")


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

        def beat():
            now = time.perf_counter()
            lag = now - self._expect
            if lag > threshold:
                self.record("stall", s=lag, during=self.action)
            self._expect = time.perf_counter() + interval
            try:
                self._beat = self.root.after(int(interval * 1000), beat)
            except Exception:
                pass
        self._beat = self.root.after(int(interval * 1000), beat)


def summarize(entries):
    """依種類、功能整理：次數、中位數、最慢；卡住的紀錄另外列。"""
    groups = {}
    stalls = []
    for e in entries:
        k = e.get("kind")
        if k == "stall":
            stalls.append(e)
            continue
        key = (k, e.get("analysis") or e.get("what") or "")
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
