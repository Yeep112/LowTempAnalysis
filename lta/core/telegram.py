"""Telegram 通知：用你自己的 bot 傳訊息給你自己（量完一個 run、批次分析做完、記帳的提醒…）。

yeep-core 1.11.0：從 LowTempAnalysis 的 lta/core/telegram.py 搬來，給所有 Yeep 軟體共用（Tallomi 1.81.63 的提醒和傳訊息記帳）；
多了 get_updates()（讀你傳給 bot 的訊息）。1.12.0：附圖的 send_photo()／deliver_photo() 也搬來（LowTempAnalysis 改用這一份）。

設定存在所有自製軟體共用的 %LOCALAPPDATA%\\Yeep\\telegram.json（之後「實驗室助手」也用同一個 bot）：
    {"bot": "yeep_assistant_bot", "chat_id": 123456789, "name": "Yeep",
     "token_dpapi": "<base64>",        ← Windows：token 用 Windows 的 DPAPI 加密（只有這個 Windows 帳號解得開）
     "notify_runs": true, "notify_batch": true}
    Mac / Linux 沒有 DPAPI：存 "token"，檔案權限設成只有自己能讀（600）。

· token 等於 bot 的密碼：不印在畫面、log、錯誤訊息裡（一律遮掉），不進 GitHub。
· 只會傳給 chat_id 這一個人（設定時按「找我的帳號」，從你對 bot 按的 Start 找到你）。
· Telegram 和 bot 都免費；沒網路時通知先排隊（telegram_outbox.json，最多 200 則，再多的最舊的合併成一則摘要；超過 3 天的補傳時合併成一則），
  連上再補傳，不影響軟體。

依賴：標準函式庫，和同一包的 identity（檔案位置）、netstate（離線模式）；Python 3.9 可以跑。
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
    p = path()
    try:
        with open(p, encoding="utf-8") as f:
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
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "Yeep"})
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
        raise TelegramError(cfg.get("token_problem") or "還沒設定 Telegram 通知")
    params = {"chat_id": cfg["chat_id"], "text": text[:4000], "disable_web_page_preview": "true"}
    if html:
        params["parse_mode"] = "HTML"
    return call(cfg["token"], "sendMessage", params, **kw)


def get_updates(token, offset=None, timeout=0, **kw):
    """你傳給 bot 的新訊息（Bot API getUpdates）：[{update_id, chat_id, text, date}]。offset = 上次最後一個 update_id + 1（Telegram 就不會再給舊的）。
    只讀文字訊息；別的（貼圖、照片…）只回 update_id，讓呼叫的人把 offset 往後移。"""
    params = {"timeout": str(int(timeout)), "allowed_updates": json.dumps(["message"])}
    if offset is not None:
        params["offset"] = str(int(offset))
    got = call(token, "getUpdates", params, timeout=max(10, int(timeout) + 10), **kw)
    out = []
    for u in got if isinstance(got, list) else []:
        m = u.get("message") or {}
        out.append({"update_id": u.get("update_id"), "chat_id": (m.get("chat") or {}).get("id"), "text": m.get("text") or "", "date": m.get("date")})
    return out


def send_photo(png, caption, cfg=None, html=True, timeout=20, opener=None, filename="photo.png"):
    """傳一張圖（PNG bytes）＋ 說明。只用標準函式庫做 multipart。
    （yeep-core 1.12.0：LowTempAnalysis v2.82.0「量完的 run 附縮圖」的那份搬來；User-Agent 換成 Yeep、檔名可以給。）"""
    import uuid
    cfg = load() if cfg is None else cfg
    if not ready(cfg):
        raise TelegramError(cfg.get("token_problem") or "還沒設定 Telegram 通知")
    token = cfg["token"]
    if not valid_token(token):
        raise TelegramError("token 格式不對")
    bnd = "----yeep" + uuid.uuid4().hex
    fields = {"chat_id": str(cfg["chat_id"]), "caption": str(caption)[:1000]}
    if html:
        fields["parse_mode"] = "HTML"
    body = b""
    for k, v in fields.items():
        body += (f"--{bnd}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n").encode("utf-8")
    name = re.sub(r"[^\w.-]", "_", str(filename or "photo.png"))[:60] or "photo.png"
    body += (f"--{bnd}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"{name}\"\r\n"
             "Content-Type: image/png\r\n\r\n").encode("utf-8") + bytes(png) + f"\r\n--{bnd}--\r\n".encode("utf-8")
    req = urllib.request.Request(f"{API}/bot{token.strip()}/sendPhoto", data=body,
                                 headers={"User-Agent": "Yeep", "Content-Type": f"multipart/form-data; boundary={bnd}"})
    try:
        with (opener or urllib.request.urlopen)(req, timeout=timeout) as resp:
            res = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            res = json.loads(e.read().decode("utf-8"))
        except Exception:
            res = {"ok": False, "description": f"HTTP {e.code}"}
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise TelegramError(f"連不上 Telegram：{redact(getattr(e, 'reason', e))}")
    if not res.get("ok"):
        raise TelegramError(redact(res.get("description") or "Telegram 回傳錯誤"))
    return res.get("result")


def deliver_photo(png, text, cfg=None, now=None, offline_mode=None, **kw):
    """附圖的通知：傳得出去就傳圖 + 說明；沒網路 / 離線模式 → 只把文字排隊（圖不存，省空間）；傳圖失敗改傳文字。"""
    if offline_mode is None:
        from . import netstate
        offline_mode = netstate.offline_mode()
    if offline_mode or not png:
        return deliver(text, cfg, now=now, offline_mode=offline_mode, **kw)
    cfg = load() if cfg is None else cfg
    try:
        send_photo(png, text, cfg, **kw)
    except TelegramError as e:
        if _offline(e):
            _enqueue(text, now)
            return "queued"
        return deliver(text, cfg, now=now, offline_mode=False, **kw)     # 圖太大、格式不對：至少文字要到
    flush(cfg, **kw)
    return "sent"


# ---------------------------------------------------------------- 離線排隊（沒網路時先存著，連上再補傳）
OUTBOX_MAX = 200                   # 最多排 200 則；再多的話，最舊的合併成一則摘要（不會不見）
OUTBOX_DAYS = 3                    # 補傳時，超過 3 天的合併成一則「離線時另外排了 N 則」摘要（不一則一則洗版）
MERGE_SHOW = 30                    # 摘要裡最多列 30 個標題


def outbox_path():
    return os.path.join(os.path.dirname(path()), "telegram_outbox.json")


def _new_id():
    import uuid
    return uuid.uuid4().hex[:10]


def _read_outbox():
    try:
        ob = outbox_path()
        with open(ob, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    out = []
    for x in data:
        if isinstance(x, dict) and "text" in x:
            x.setdefault("id", f"t{float(x.get('t', 0)):.3f}")      # 舊版排的沒有 id
            out.append(x)
    return out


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
        json.dump(_cap(items), f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def title_of(x):
    """一則通知的標題（第一行，拿掉 HTML）。"""
    import html
    first = str(x.get("text", "")).strip().split("\n", 1)[0]
    return html.unescape(re.sub(r"<[^>]+>", "", first)).strip() or "（通知）"


def _stamp(t):
    import time as _t
    return _t.strftime("%m/%d %H:%M", _t.localtime(float(t or 0)))


def merge(items, why="離線時另外排了"):
    """好幾則合併成一則摘要（照時間排，列前 30 個標題；本來就是摘要的，算進總數、列出它裡面的標題）。"""
    items = sorted(items, key=lambda x: float(x.get("t", 0)))
    total = sum(int(x.get("merged") or 1) for x in items)
    titles = []
    for x in items:
        titles += x.get("titles") or [f"{_stamp(x.get('t'))}　{title_of(x)}"]
    lines = [f"<b>{html_escape(f'📦 {why} {total} 則通知（合併成一則）')}</b>"]
    lines += [html_escape(f"• {t}") for t in titles[:MERGE_SHOW]]
    if len(titles) > MERGE_SHOW:
        lines.append(html_escape(f"…還有 {len(titles) - MERGE_SHOW} 則"))
    return {"id": _new_id(), "t": float(items[0].get("t", 0)) if items else 0.0, "text": "\n".join(lines),
            "merged": total, "titles": titles[:200]}


def _cap(items):
    """超過 OUTBOX_MAX 則：最舊的合併成一則摘要放在最前面（不會不見，也不會一直變大）。"""
    if len(items) <= OUTBOX_MAX:
        return items
    k = len(items) - OUTBOX_MAX + 1
    return [merge(items[:k])] + items[k:]


def queued():
    """排隊中（還沒傳出去）的通知數（合併過的照原本的則數算）。"""
    return sum(int(x.get("merged") or 1) for x in _read_outbox())


def items():
    """排隊的通知（給「待同步清單」顯示）：[{"id", "t", "title", "text", "merged"}]，舊的在前面。"""
    return [dict(x, title=title_of(x)) for x in _read_outbox()]


def remove(ids):
    """從排隊裡拿掉（你在清單裡按「刪除」）。回傳拿掉幾則。"""
    ids = set(ids)
    all_ = _read_outbox()
    keep = [x for x in all_ if x["id"] not in ids]
    _write_outbox(keep)
    return len(all_) - len(keep)


def summary_items():
    """給共用的待同步摘要（sharedqueue）：[{"kind", "t", "label"}]，合併過的照則數展開。"""
    out = []
    for x in _read_outbox():
        out += [{"kind": "Telegram 通知", "t": float(x.get("t", 0)), "label": title_of(x)}] * int(x.get("merged") or 1)
    return out


def _offline(err):
    return "連不上" in str(err)


def _enqueue(text, now=None):
    import time as _t
    items_ = _read_outbox()
    items_.append({"id": _new_id(), "t": float(now if now is not None else _t.time()), "text": text})
    _write_outbox(items_)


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


def flush(cfg=None, now=None, ids=None, **kw):
    """補傳排隊的通知。回傳補傳了幾則（合併過的照則數算）；還是沒網路就留著下次。
    ids：只傳這幾則（清單裡選的）。超過 3 天的先合併成一則摘要再傳（不一則一則洗版，也不會不見）。"""
    import time as _t
    all_ = _read_outbox()
    if not all_:
        return 0
    cfg = load() if cfg is None else cfg
    if not ready(cfg):
        return 0
    now = float(now if now is not None else _t.time())
    pick = [x for x in all_ if ids is None or x["id"] in set(ids)]
    rest = [x for x in all_ if x not in pick]
    old = [x for x in pick if now - float(x.get("t", 0)) >= OUTBOX_DAYS * 86400]
    if len(old) > 1:
        m = merge(old, "離線時排了超過 3 天的")
        pick = [m] + [x for x in pick if x not in old]
    sent = 0
    while pick:
        x = pick[0]
        try:
            head = "" if x.get("merged") else f"<i>（離線時排隊，{_stamp(x['t'])} 發生）</i>\n"
            send(head + x["text"], cfg, **kw)
        except TelegramError:
            break                                 # 還是不通（或其他錯誤）：剩下的留著下次再試
        pick.pop(0)
        sent += int(x.get("merged") or 1)
    _write_outbox(sorted(pick + rest, key=lambda x: float(x.get("t", 0))))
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
