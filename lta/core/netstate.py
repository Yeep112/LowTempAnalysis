"""網路狀態與「離線模式」。（Magic Tool 和 LowTempAnalysis 共用，見 docs/shared-code.md）

分辨「沒有網路（離線）」和「真的壞了」，讓狀態列說清楚，不會讓人以為軟體壞掉：
  is_offline_error(例外)   連不上（找不到主機、逾時、網路斷了、被拒絕）→ True；
                           伺服器有回應（HTTP 403、404…）或資料格式錯誤 → False（那是別的問題）
  probe(timeout)           現在有沒有網路：送一個很小的 HEAD 要求到 GitHub（會走系統的 proxy 設定）；
                           伺服器有回應（就算是錯誤碼）→ True；連不上 → False
  OFFLINE_MSG              狀態列的固定說法

離線模式（同一台電腦的所有 Yeep 軟體共用一個開關；量測電腦可以一直開著）：
  offline_mode() → bool    打開時：不自動檢查更新、Telegram / 試算表先存在本機，只有按「收更新」「檢查更新」
                           「立刻同步」這種你自己按的操作才連網
  set_offline_mode(bool)   存在 %LOCALAPPDATA%\\Yeep\\network.json（Mac：~/Library/Application Support/Yeep），
                           只改 offline，其他欄位原封不動；環境變數 YEEP_NETWORK 可以指定別的檔案（測試用）
  state_text(online, mode, queued) → 狀態列的一句話（不含圖示，圖示由各軟體自己加）

依賴：只用標準函式庫（urllib、socket、json）；能在 Python 3.9 跑；沒有寫死任何 IP。這個檔案兩個 repo 要一模一樣（改了照 docs/shared-code.md 兩邊都記）。
"""
from __future__ import annotations

import errno
import json
import os
import socket
import sys
import urllib.error
import urllib.request

OFFLINE_MSG = "離線中，連上網路再自動檢查"
MODE_MSG = "離線模式：只有你按「收更新」「檢查更新」「立刻同步」時才連網"
PROBE_URL = "https://api.github.com/"

# 斷網時常見的錯誤碼（Linux / Mac 的 errno，加上 Windows 的 WSA 錯誤碼）
_NET_ERRNOS = {getattr(errno, n) for n in ("ENETUNREACH", "EHOSTUNREACH", "ENETDOWN", "ECONNREFUSED",
                                           "ECONNRESET", "ECONNABORTED", "ETIMEDOUT", "EHOSTDOWN")
               if hasattr(errno, n)}
_NET_ERRNOS |= {10050, 10051, 10053, 10054, 10060, 10061, 10064, 10065, 11001, 11002, 11004}


def is_offline_error(exc) -> bool:
    """這個例外是不是「連不上網路」造成的。"""
    if exc is None:
        return False
    if isinstance(exc, urllib.error.HTTPError):          # 伺服器有回應：有網路，是別的問題
        return False
    if isinstance(exc, urllib.error.URLError):
        reason = exc.reason
        if isinstance(reason, BaseException):
            return is_offline_error(reason) or isinstance(reason, OSError)
        return True
    if isinstance(exc, (socket.gaierror, socket.timeout, TimeoutError, ConnectionError)):
        return True
    if isinstance(exc, OSError):
        return getattr(exc, "errno", None) in _NET_ERRNOS or getattr(exc, "winerror", None) in _NET_ERRNOS
    # 別的套件（gspread、requests…）包過一層的：看原因或訊息
    cause = getattr(exc, "__cause__", None) or getattr(exc, "__context__", None)
    if cause is not None and cause is not exc and is_offline_error(cause):
        return True
    text = str(exc).lower()
    return any(k in text for k in ("getaddrinfo failed", "name or service not known", "temporary failure in name resolution",
                                   "network is unreachable", "no route to host", "timed out", "connection refused",
                                   "failed to establish a new connection", "max retries exceeded", "nodename nor servname"))


def probe(timeout=4, url=PROBE_URL, opener=None) -> bool:
    """現在連得到網路嗎？opener 給測試用（預設 urllib.request.urlopen）。"""
    opener = opener or urllib.request.urlopen
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "Yeep-netcheck"})
    try:
        r = opener(req, timeout=timeout)
        try:
            r.close()
        except Exception:
            pass
        return True
    except urllib.error.HTTPError:
        return True                                       # 有回應（例如 403 額度用完）＝ 有網路
    except Exception as e:                                # noqa: BLE001
        return not is_offline_error(e)


# ---------------------------------------------------------------------------------------------- 離線模式
def mode_path() -> str:
    p = os.environ.get("YEEP_NETWORK")
    if p:
        return p
    if sys.platform == "darwin":
        base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    else:
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "Yeep", "network.json")


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def offline_mode(path=None) -> bool:
    return bool(_read(path or mode_path()).get("offline"))


def set_offline_mode(on, path=None) -> bool:
    """存起來（只改 offline，其他欄位原封不動）；存不了回傳 False。"""
    path = path or mode_path()
    d = _read(path)
    d["offline"] = bool(on)
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def state_text(online, mode=False, queued=0) -> str:
    """狀態列常駐的一句話：「離線模式」「離線」「已連線」，有東西排隊就加「・N 筆待同步」。online=None → 還不知道。"""
    s = "離線模式" if mode else ("離線" if online is False else ("已連線" if online else "網路"))
    if queued:
        s += f"・{queued} 筆待同步"
    return s
