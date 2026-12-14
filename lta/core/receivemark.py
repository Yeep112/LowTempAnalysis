"""收更新的「正在收」和「上次收」紀錄（yeep-core 1.3.0；使用者 2026-12-14）。

收更新有兩種收法，以後都可能用：在軟體的開發資料夾雙擊收更新 bat，或從 Yeep Hub 按「收更新」（Yeep Hub 在新視窗跑同一個 bat，
另外設環境變數 YEEP_RECEIVE_BY=yeephub）。兩邊互相提醒靠開發資料夾裡的一個檔：

    <開發資料夾>/.git/yeep-receive.json     （放在 .git 裡：git 不追蹤、reset／clean 也不會刪；沒有 .git 資料夾時放在資料夾本身）

    {"state": "running" | "done", "by": "yeephub" | "folder", "pid": 1234, "version": "0.64.0",
     "started": 1765690000, "finished": 1765690300, "result": "published" | "not_published" | "busy", "note": "…"}

用法（收更新程式）：

    from yeep_core import receivemark as RM
    try:
        prev = RM.start(root, version)          # 別人正在收 → RM.Busy（訊息可以直接印給使用者）
    except RM.Busy as e:
        print(e); return 1
    if prev: print("上次收更新：" + RM.describe(prev))
    ok = False
    try:
        ... 收更新 ...
        ok = True
    finally:
        RM.finish(root, "published" if ok else "not_published", version, note)
    # 沒有東西可收（沒有 pending、main 已經是這一版）→ RM.cancel(root, prev)：不蓋掉上一次的紀錄

Yeep Hub：`busy(folder)` 決定收更新按鈕能不能按；`read(folder)` 的 finished 比上次看過的新 → 卡片和動態島說「剛在資料夾收了 …」。
- Mac：Yeep Hub 用 Terminal 打開 .command，環境變數傳不過去 → Yeep Hub 開之前呼叫 `mark_hub(folder)` 留一個一次性標記
  （`.git/yeep-receive-by-hub`），收更新 `start` 時讀到（三分鐘內）就記成 yeephub、並把標記刪掉。Windows 一樣會留，不衝突。
- 「正在收」只有在那個程式還活著（pid）而且開始不到 STALE_S 才算數；視窗被關掉、當掉留下來的不擋人（describe 會說沒有正常結束）。
- 所有錯誤都吞掉（寫不了紀錄不能讓收更新失敗）：start 只會丟 Busy。
- 1.5.0：`finish(..., tail=)` 存收更新視窗最後幾行（`tail` 欄位，最多 TAIL_LINES 行），Yeep Hub 看得到「在資料夾雙擊收的那次為什麼沒發佈」。
  收更新程式用 `with RM.Capture() as cap:` 把印出來的字同時留一份（原本的輸出照舊），結束時 `RM.finish(..., tail=cap.lines())`。
  只留自己 print 的字；子程式直接寫到主控台的（例如另外開的 pytest）抓不到，所以結尾的結論要自己 print 一行。
- 依賴：只用標準函式庫（collections、json、os、sys、time；Windows 用 ctypes 看 pid 還在不在）。
"""
from __future__ import annotations

import collections
import json
import os
import sys
import time

FILE = "yeep-receive.json"
HUB_MARK = "yeep-receive-by-hub"
HUB_MARK_MAX_S = 180          # Yeep Hub 留的「這次是我叫的」標記：三分鐘內才算（Terminal 開得慢也夠）
STALE_S = 3 * 3600            # 收更新最多等雲端一兩個小時；超過三小時的「正在收」一定是沒有正常結束
WHO = {"yeephub": "Yeep Hub", "folder": "資料夾的收更新"}
RESULT = {"published": "已發佈", "not_published": "沒有發佈", "busy": "另一邊正在收，沒有開始"}
TAIL_LINES = 30
TAIL_CHARS = 300


def clean_tail(lines, n=TAIL_LINES):
    """最後 n 行（去掉結尾空行、每行最多 TAIL_CHARS 字）。"""
    out = [str(x).rstrip()[:TAIL_CHARS] for x in (lines or [])]
    while out and not out[-1]:
        out.pop()
    return out[-n:]


class _Tee:
    """寫到原本的輸出，同時留一份最後幾行。其他屬性（encoding、fileno…）都照原本的。"""

    def __init__(self, orig, sink):
        self._orig, self._sink = orig, sink

    def write(self, text):
        try:
            self._sink(text)
        except Exception:  # noqa: BLE001 — 留紀錄出錯不能讓收更新失敗
            pass
        return self._orig.write(text) if self._orig is not None else len(text)

    def flush(self):
        if self._orig is not None:
            self._orig.flush()

    def __getattr__(self, name):
        return getattr(self._orig, name)


class Capture:
    """`with Capture() as cap:` 期間 print 的字照常印，另外留最後幾行；`cap.lines()` 拿回來給 finish(tail=)。"""

    def __init__(self, keep=200):
        self._buf = collections.deque(maxlen=keep)
        self._part = ""
        self._saved = None

    def _sink(self, text):
        text = self._part + str(text)
        parts = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        self._part = parts.pop()
        self._buf.extend(parts)

    def __enter__(self):
        self._saved = (sys.stdout, sys.stderr)
        sys.stdout = _Tee(sys.stdout, self._sink)
        sys.stderr = _Tee(sys.stderr, self._sink)
        return self

    def __exit__(self, *exc):
        if self._saved is not None:
            sys.stdout, sys.stderr = self._saved
            self._saved = None
        return False

    def lines(self, n=TAIL_LINES):
        return clean_tail(list(self._buf) + ([self._part] if self._part else []), n)


class Busy(Exception):
    """另一邊正在收同一個軟體。str(e) 是給使用者看的一句話；e.record 是對方的紀錄。"""

    def __init__(self, record):
        self.record = record
        super().__init__(f"{WHO.get(record.get('by'), '另一個視窗')}正在收這個軟體的更新"
                         f"（{_hm(record.get('started'))} 開始）：等它跑完再收，不要同時收。")


def by_now(environ=None, folder=None, now=None):
    """這次是誰在收：Yeep Hub 跑的（環境變數 YEEP_RECEIVE_BY=yeephub，或 Mac 上 Yeep Hub 留的一次性標記）或資料夾直接雙擊的。"""
    env = os.environ if environ is None else environ
    if str(env.get("YEEP_RECEIVE_BY", "")).strip().lower() == "yeephub":
        return "yeephub"
    if folder:
        try:
            age = (time.time() if now is None else now) - os.path.getmtime(_hub_mark_path(folder))
            if -60 < age < HUB_MARK_MAX_S:
                return "yeephub"
        except OSError:
            pass
    return "folder"


def path(folder):
    git = os.path.join(folder, ".git")
    return os.path.join(git, FILE) if os.path.isdir(git) else os.path.join(folder, "." + FILE)


def _hub_mark_path(folder):
    git = os.path.join(folder, ".git")
    return os.path.join(git, HUB_MARK) if os.path.isdir(git) else os.path.join(folder, "." + HUB_MARK)


def mark_hub(folder):
    """Yeep Hub 要開收更新之前呼叫：留「這次是 Yeep Hub 叫的」（Mac 的 Terminal 傳不了環境變數）。"""
    try:
        p = _hub_mark_path(folder)
        with open(p, "w", encoding="utf-8") as f:
            f.write("yeephub\n")
        return True
    except OSError:
        return False


def clear_hub_mark(folder):
    try:
        os.remove(_hub_mark_path(folder))
        return True
    except OSError:
        return False


def read(folder):
    """紀錄（dict）或 None。"""
    try:
        p = path(folder)
        with open(p, encoding="utf-8") as f:
            rec = json.load(f)
        return rec if isinstance(rec, dict) else None
    except (OSError, ValueError):
        return None


def pid_alive(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if sys.platform.startswith("win"):
        try:
            import ctypes
            k = ctypes.windll.kernel32
            h = k.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return False
            try:
                code = ctypes.c_ulong()
                return bool(k.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259   # STILL_ACTIVE
            finally:
                k.CloseHandle(h)
        except Exception:  # noqa: BLE001
            return True                                    # 查不了：當它還在（寧可多等，不要兩邊同時收）
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def busy(folder, now=None, alive=pid_alive):
    """正在收（而且是真的還在跑）→ 紀錄；沒有 → None。"""
    rec = read(folder)
    if not rec or rec.get("state") != "running":
        return None
    now = time.time() if now is None else now
    try:
        fresh = now - float(rec.get("started") or 0) < STALE_S
    except (TypeError, ValueError):
        fresh = False
    return rec if fresh and alive(rec.get("pid")) else None


def _write(folder, rec):
    p = path(folder)
    tmp = p + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False)
        os.replace(tmp, p)
        return True
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False


def start(folder, version="", by=None, pid=None, now=None, alive=pid_alive):
    """開始收：別人正在收 → 丟 Busy；不然寫「正在收」，回傳上一次的紀錄（給使用者看「上次是誰收的」）。"""
    other = busy(folder, now=now, alive=alive)
    if other and int(other.get("pid") or 0) != int(pid or os.getpid()):
        raise Busy(other)
    prev = read(folder)
    by = by or by_now(folder=folder, now=now)
    clear_hub_mark(folder)                                 # 一次性：用過就刪
    now = time.time() if now is None else now
    _write(folder, {"state": "running", "by": by, "pid": int(pid or os.getpid()),
                    "version": str(version or ""), "started": now, "previous": _brief(prev)})
    return prev


def finish(folder, result, version="", note="", now=None, tail=None):
    """收完（不論成功與否都要呼叫）：寫「上次收」。result：published／not_published。
    tail：收更新視窗最後幾行（1.5.0；Capture().lines()），沒發佈時 Yeep Hub 拿來說原因。"""
    rec = read(folder) or {}
    now = time.time() if now is None else now
    rec.update({"state": "done", "finished": now, "result": result or "not_published",
                "version": str(version or rec.get("version") or ""), "note": str(note or "")[:300]})
    if tail is not None:
        rec["tail"] = clean_tail(tail)
    else:
        rec.pop("tail", None)
    rec.setdefault("by", "folder")
    rec.setdefault("started", now)
    rec.pop("pid", None)
    return _write(folder, rec)


def cancel(folder, prev):
    """這次其實沒有東西可收（沒有 pending、已經發佈過）：把紀錄放回開始前的樣子，不蓋掉上一次真正的收更新。"""
    if prev:
        return _write(folder, prev)
    try:
        os.remove(path(folder))
        return True
    except OSError:
        return False


def _brief(rec):
    if not rec:
        return None
    return {k: rec.get(k) for k in ("state", "by", "version", "started", "finished", "result")}


def _hm(t, now=None):
    try:
        t = float(t)
    except (TypeError, ValueError):
        return "?"
    now = time.time() if now is None else now
    lt, ln = time.localtime(t), time.localtime(now)
    if lt[:3] == ln[:3]:
        return time.strftime("%H:%M", lt)
    return time.strftime("%m/%d %H:%M", lt)


def describe(rec, now=None, alive=pid_alive):
    """一句話：「12:40 從 Yeep Hub 收了 v0.64.0（已發佈）」／「資料夾的收更新正在收 v0.64.0（12:40 開始）」。"""
    if not rec:
        return ""
    who = WHO.get(rec.get("by"), "某個視窗")
    ver = f" v{rec['version']}" if rec.get("version") else ""
    if rec.get("state") == "running":
        try:
            fresh = (time.time() if now is None else now) - float(rec.get("started") or 0) < STALE_S
        except (TypeError, ValueError):
            fresh = False
        if fresh and alive(rec.get("pid")):
            return f"{who}正在收{ver}（{_hm(rec.get('started'), now)} 開始）"
        return f"{_hm(rec.get('started'), now)} 從{who}收{ver}，沒有正常結束（視窗被關掉或當掉）"
    res = RESULT.get(rec.get("result"), rec.get("result") or "")
    return f"{_hm(rec.get('finished'), now)} 從{who}收了{ver}" + (f"（{res}）" if res else "")
