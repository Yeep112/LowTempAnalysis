"""網路狀態：分辨「沒有網路（離線）」和「真的壞了」，讓狀態列說清楚，不會讓人以為軟體壞掉。

  is_offline_error(例外)   連不上（找不到主機、逾時、網路斷了、被拒絕）→ True；
                           伺服器有回應（HTTP 403、404…）或資料格式錯誤 → False（那是別的問題）
  probe(timeout)           現在有沒有網路：送一個很小的 HEAD 要求到 GitHub（會走系統的 proxy 設定）；
                           伺服器有回應（就算是錯誤碼）→ True；連不上 → False
  OFFLINE_MSG              狀態列的固定說法

只用標準函式庫；能在 Python 3.9 跑；沒有寫死任何 IP。
"""
from __future__ import annotations

import errno
import socket
import urllib.error
import urllib.request

OFFLINE_MSG = "離線中，連上網路再自動檢查"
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
        return True                                      # 例如 "unknown url type" 以外的字串理由，多半是連不上
    if isinstance(exc, (socket.gaierror, socket.timeout, TimeoutError, ConnectionError)):
        return True
    if isinstance(exc, OSError):
        return getattr(exc, "errno", None) in _NET_ERRNOS or getattr(exc, "winerror", None) in _NET_ERRNOS
    return False


def probe(timeout=4, url=PROBE_URL, opener=None) -> bool:
    """現在連得到網路嗎？opener 給測試用（預設 urllib.request.urlopen）。"""
    opener = opener or urllib.request.urlopen
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "LowTempAnalysis-netcheck"})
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
