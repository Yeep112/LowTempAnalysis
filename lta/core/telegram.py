"""Telegram 通知：用你自己的 bot 傳訊息給你自己（量完一個 run、批次分析做完…）。

設定存在所有自製軟體共用的 %LOCALAPPDATA%\\Yeep\\telegram.json（之後「實驗室助手」也用同一個 bot）：
    {"bot": "yeep_assistant_bot", "chat_id": 123456789, "name": "Yeep",
     "token_dpapi": "<base64>",        ← Windows：token 用 Windows 的 DPAPI 加密（只有這個 Windows 帳號解得開）
     "notify_runs": true, "notify_batch": true}
    Mac / Linux 沒有 DPAPI：存 "token"，檔案權限設成只有自己能讀（600）。

· token 等於 bot 的密碼：不印在畫面、log、錯誤訊息裡（一律遮掉），不進 GitHub。
· 只會傳給 chat_id 這一個人（設定時按「找我的帳號」，從你對 bot 按的 Start 找到你）。
· Telegram 和 bot 都免費；沒網路時通知先排隊（telegram_outbox.json，最多 50 則、3 天），連上再補傳，不影響軟體。
"""
from __future__ import annotations

import base64
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.telegram.org"
ENV = "YEEP_TELEGRAM"
TOKEN_RE = re.compile(r"^\d{5,12}:[A-Za-z0-9_-]{30,}$")
_TOKEN_ANY = re.compile(r"\d{5,12}:[A-Za-z0-9_-]{30,}")


class TelegramError(RuntimeError):
    pass


def redact(text):
    """把字串裡任何長得像 token 的部分遮掉。"""
    return _TOKEN_ANY.sub("<token>", str(text or ""))


def valid_token(token):
    return bool(TOKEN_RE.match(str(token or "").strip()))


# ---------------------------------------------------------------- 設定檔
def path():
    if os.environ.get(ENV):
        return os.environ[ENV]
    from .identity import path as _identity_path
    return os.path.join(os.path.dirname(_identity_path()), "telegram.json")


def _dpapi(data, protect):
    """Windows DPAPI（目前登入的 Windows 帳號才解得開）。"""
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    buf = ctypes.create_string_buffer(data, len(data))
    inp = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out = BLOB()
    crypt = ctypes.windll.crypt32
    fn = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    ok = fn(ctypes.byref(inp), "Yeep" if protect else None, None, None, None, 0x1, ctypes.byref(out))
    if not ok:
        raise OSError("Windows 加密 / 解密失敗（換了 Windows 帳號或電腦？請重新貼一次 token）")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def load():
    """讀設定（含解密後的 token，key 是 "token"）；沒有設定 → {}。"""
    try:
        with open(path(), encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(cfg, dict):
        return {}
    if cfg.get("token_dpapi") and os.name == "nt":
        try:
            cfg["token"] = _dpapi(base64.b64decode(cfg["token_dpapi"]), protect=False).decode("utf-8")
        except Exception:
            cfg["token"] = ""
            cfg["token_problem"] = "token 解不開（換了 Windows 帳號或電腦？請重新貼一次）"
    cfg.pop("token_dpapi", None)
    return cfg


def save(cfg):
    """存設定（token 在 Windows 加密；其他欄位原樣）。回傳檔案路徑。"""
    p = path()
    data = {k: v for k, v in dict(cfg).items() if k not in ("token", "token_problem")}
    tok = str(cfg.get("token") or "").strip()
    if tok:
        if os.name == "nt":
            data["token_dpapi"] = base64.b64encode(_dpapi(tok.encode("utf-8"), protect=True)).decode("ascii")
        else:
            data["token"] = tok
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    if os.name != "nt":
        os.chmod(tmp, 0o600)
    os.replace(tmp, p)
    return p


def clear():
    try:
        os.remove(path())
    except OSError:
        pass


def ready(cfg=None):
    cfg = load() if cfg is None else cfg
    return bool(cfg.get("token")) and cfg.get("chat_id") not in (None, "")


# ---------------------------------------------------------------- Bot API
def call(token, method, params=None, timeout=10, opener=None):
    """呼叫 Telegram Bot API。錯誤一律變成 TelegramError（訊息裡不會有 token）。"""
    if not valid_token(token):
        raise TelegramError("token 格式不對（應該像「數字:一長串英數字」，從 @BotFather 複製）")
    url = f"{API}/bot{token.strip()}/{method}"
    data = urllib.parse.urlencode(params).encode("utf-8") if params else None
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "LowTempAnalysis"})
    try:
        with (opener or urllib.request.urlopen)(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read().decode("utf-8"))
        except Exception:
            body = {"ok": False, "description": f"HTTP {e.code}"}
        if e.code == 401:
            raise TelegramError("token 不對或已經作廢（在 @BotFather 用 /token 看、或 /revoke 換新的）")
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise TelegramError(f"連不上 Telegram：{redact(getattr(e, 'reason', e))}")
    if not body.get("ok"):
        raise TelegramError(redact(body.get("description") or "Telegram 回傳錯誤"))
    return body.get("result")


def get_me(token, **kw):
    """bot 的資料：{"username": ..., "first_name": ...}"""
    return call(token, "getMe", **kw)


def find_chat(token, **kw):
    """從「你對 bot 按的 Start / 傳的訊息」找到你的 chat_id（私人聊天，最新的一則）。
    回傳 dict(chat_id, name, username)；找不到 → TelegramError（請先對 bot 按 Start）。"""
    ups = call(token, "getUpdates", {"timeout": 0, "allowed_updates": json.dumps(["message"])}, **kw) or []
    for u in reversed(ups):
        msg = u.get("message") or {}
        chat = msg.get("chat") or {}
        if chat.get("type") == "private" and chat.get("id") is not None:
            return {"chat_id": chat["id"], "name": chat.get("first_name") or chat.get("username") or "",
                    "username": chat.get("username") or ""}
    raise TelegramError("還沒收到你的訊息：請在 Telegram 打開你的 bot、按 Start（或傳任何一句話），再按一次")


def html_escape(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def format_message(title, lines=(), link=None):
    """訊息內容（HTML）：粗體標題、幾行說明；yeep:// 連結放在可以一鍵複製的區塊
    （Telegram 不會把 yeep:// 變成可以點的連結：複製後按 Win+R 貼上、Enter 就會開）。"""
    out = [f"<b>{html_escape(title)}</b>"] + [html_escape(x) for x in lines if x]
    if link:
        out += ["", "在電腦上開啟：點一下複製 → Win+R → 貼上 → Enter", f"<code>{html_escape(link)}</code>"]
    return "\n".join(out)


def send(text, cfg=None, html=True, **kw):
    """傳訊息給自己。沒設定 → TelegramError。"""
    cfg = load() if cfg is None else cfg
    if not ready(cfg):
        raise TelegramError(cfg.get("token_problem") or "還沒設定 Telegram 通知（▾ 工具 → Telegram 通知）")
    params = {"chat_id": cfg["chat_id"], "text": text[:4000], "disable_web_page_preview": "true"}
    if html:
        params["parse_mode"] = "HTML"
    return call(cfg["token"], "sendMessage", params, **kw)


# ---------------------------------------------------------------- 離線排隊（沒網路時先存著，連上再補傳）
OUTBOX_MAX = 50                    # 最多排 50 則
OUTBOX_DAYS = 3                    # 超過 3 天的就不補傳了


def outbox_path():
    return os.path.join(os.path.dirname(path()), "telegram_outbox.json")


def _read_outbox():
    try:
        with open(outbox_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _write_outbox(items):
    p = outbox_path()
    if not items:
        try:
            os.remove(p)
        except OSError:
            pass
        return
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(items[-OUTBOX_MAX:], f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def queued():
    """排隊中（還沒傳出去）的通知數。"""
    return len(_read_outbox())


def _offline(err):
    return "連不上" in str(err)


def _enqueue(text, now=None):
    import time as _t
    items = _read_outbox()
    items.append({"t": float(now if now is not None else _t.time()), "text": text})
    _write_outbox(items)


def deliver(text, cfg=None, now=None, offline_mode=None, **kw):
    """傳訊息；沒網路就排隊（之後 flush() 補傳）。回傳 "sent" / "queued"；其他錯誤（token 錯…）照樣丟出。
    離線模式（netstate.offline_mode()）打開時不連網，直接排隊，等你按「立刻同步」才傳。"""
    if offline_mode is None:
        from . import netstate
        offline_mode = netstate.offline_mode()
    if offline_mode:
        _enqueue(text, now)
        return "queued"
    cfg = load() if cfg is None else cfg
    try:
        send(text, cfg, **kw)
    except TelegramError as e:
        if not _offline(e):
            raise
        _enqueue(text, now)
        return "queued"
    flush(cfg, **kw)                              # 網路回來了：順便把之前排隊的補傳
    return "sent"


def flush(cfg=None, now=None, **kw):
    """補傳排隊的通知（太舊的丟掉）。回傳補傳了幾則；還是沒網路就留著。"""
    import time as _t
    items = _read_outbox()
    if not items:
        return 0
    cfg = load() if cfg is None else cfg
    if not ready(cfg):
        return 0
    now = float(now if now is not None else _t.time())
    keep = [x for x in items if now - float(x.get("t", 0)) < OUTBOX_DAYS * 86400]
    sent = 0
    while keep:
        x = keep[0]
        stamp = _t.strftime("%m/%d %H:%M", _t.localtime(float(x["t"])))
        try:
            send(f"<i>（離線時排隊，{stamp} 發生）</i>\n" + x["text"], cfg, **kw)
        except TelegramError:
            break                                 # 還是不通（或其他錯誤）：剩下的留著下次再試
        keep.pop(0)
        sent += 1
    _write_outbox(keep)
    return sent


def notify(kind, title, lines=(), link=None, **kw):
    """依設定的開關傳通知（kind："runs" / "batch"）；沒網路先排隊。
    回傳 True（傳出或排隊）/ False（沒設定、關掉、其他錯誤），不丟例外。"""
    try:
        cfg = load()
        if not ready(cfg) or not cfg.get(f"notify_{kind}", True):
            return False
        deliver(format_message(title, lines, link), cfg, **kw)
        return True
    except Exception:
        return False
