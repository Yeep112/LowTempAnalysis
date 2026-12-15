"""軟體之間互傳的小訊息（yeep-core 1.6.0 新增，1.7.0 多 forget_taken、clear_prefs；格式見 Yeep112/YeepHub 的 docs/integration.md「軟體之間」）。

用途（使用者 2026-12-15「軟體間溝通流暢」）：
  open     帶著資料打開另一個軟體：例如 Yeep Hub 叫 LowTempAnalysis 打開某個 .db、某個 run（只傳名字和編號，不傳檔案內容）
  updated  收更新發佈了新版：開著的那個軟體下次回到前面時說「新版 vX 已發佈，關掉再打開就是新版」
  prefs    共用的外觀設定改了（深色／淺色、字大小）
  note     一句話（給使用者看）

對方沒開也收得到：訊息先放在這台電腦的收件匣，對方打開或視窗回到前面時 `take()` 拿走（不輪詢；離線也能用）。

  Windows  %LOCALAPPDATA%\\Yeep\\inbox\\<收件的 id>\\<時間>-<訊息 id>.json
  Mac      ~/Library/Application Support/Yeep/inbox/...   其他  $XDG_DATA_HOME（或 ~/.local/share）/Yeep/inbox/...
  環境變數 YEEP_MSG_DIR 改位置；沒設但有 YEEPHUB_STATUS_DIR（測試）→ 放在它裡面的 _yeepmsg（測試一定不會寫到真的收件匣）

    from yeep_core import yeepmsg
    yeepmsg.send("lowtempanalysis", "open", "yeephub", {"db": "P038_RT", "run": "12"})
    for m in yeepmsg.take("lowtempanalysis", kinds=("open",)):   # 軟體打開、視窗回到前面時
        ...

- 只能「說」：訊息只有種類、一句話、幾個名字／編號（context），**不能**帶指令、路徑、程式碼；收的人自己決定要不要做、怎麼做。
- context 跟 hubstatus 一樣：key 小寫英文開頭（最多 24 字）、最多 8 個；值最多 80 字，不能有 / \\ ..、換行或控制字元（不能拿來指到別的地方）。
- 7 天沒人拿的訊息不算（`inbox` 不列、`take` 順便刪）。每個收件匣最多 50 封，多的丟最舊的。
- `_log.jsonl`：誰傳了什麼給誰、什麼時候被拿走（Yeep Hub 的「動態」→「軟體間」看得到）；最多留 300 行。
  `forget_taken()`：紀錄裡拿走了的整筆刪掉（還沒人拿的留著）。
- 共用設定 `prefs.json`：read_prefs / write_prefs（theme：light／dark；font_scale：0.8～1.6）。各軟體自己決定怎麼對應到自己的外觀。
  `clear_prefs()`：不再共用（刪掉 prefs.json，各軟體回到自己的設定）。
- `announce(app, version)`：軟體打開時說「我認得第幾版的訊息格式」（`_apps/<id>.json`），Yeep Hub 用 `announced()` 比對。
- 任何讀寫錯誤都吞掉：傳不出去回傳 None、讀不到回傳空的——不能讓軟體本身壞掉。
- 依賴：只用標準函式庫（json、os、re、secrets、sys、time）；不 import yeep_core 的其他模組，單獨複製也能用。Python 3.9 能跑。
"""
from __future__ import annotations

import json
import os
import re
import secrets
import sys
import time

FORMAT = 1                       # 訊息格式版本：改了欄位的意思就加一（Yeep Hub 體檢會比對各軟體認得的版本）
KINDS = ("open", "updated", "prefs", "note")
MAX_CONTEXT = 8
MAX_PER_INBOX = 50
EXPIRE_S = 7 * 86400
LOG_LINES = 300
THEMES = ("light", "dark")
FONT_SCALE = (0.8, 1.6)
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")
_KEY = re.compile(r"^[a-z][a-z0-9_]{0,23}$")
_BAD_VALUE = re.compile(r"[/\\\x00-\x1f\x7f]")
_SEQ = [0]


def base_dir() -> str:
    env = os.environ.get("YEEP_MSG_DIR")
    if env:
        return env
    status = os.environ.get("YEEPHUB_STATUS_DIR")
    if status:
        return os.path.join(status, "_yeepmsg")
    if sys.platform.startswith("win"):
        root = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "Yeep")
    elif sys.platform == "darwin":
        root = os.path.join(os.path.expanduser("~"), "Library", "Application Support", "Yeep")
    else:
        root = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share"),
                            "Yeep")
    return os.path.join(root, "inbox")


def _text(v, n) -> str:
    s = " ".join(str(v if v is not None else "").split())
    return s if len(s) <= n else s[:n - 1] + "…"


def clean_context(context) -> dict:
    """只留安全的 key／值（不合的整個丟掉，不是改寫）。"""
    out = {}
    for k, v in (context or {}).items():
        if len(out) >= MAX_CONTEXT:
            break
        if not (isinstance(k, str) and _KEY.match(k)) or v is None:
            continue
        v = str(v).strip()
        if not v or len(v) > 80 or ".." in v or _BAD_VALUE.search(v):
            continue
        out[k] = v
    return out


def _inbox(app, base=None) -> str:
    return os.path.join(base or base_dir(), app)


def _write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def _log(entry, base=None):
    try:
        b = base or base_dir()
        os.makedirs(b, exist_ok=True)
        path = os.path.join(b, "_log.jsonl")
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        if os.path.getsize(path) > LOG_LINES * 400:
            with open(path, encoding="utf-8", errors="replace") as f:
                lines = f.readlines()[-LOG_LINES:]
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                f.writelines(lines)
            os.replace(path + ".tmp", path)
    except OSError:
        pass


def send(to, kind, frm, context=None, text="", base=None, now=None):
    """放一封訊息到 to 的收件匣。成功回傳訊息 id，任何問題回傳 None。"""
    try:
        if not (_ID.match(str(to)) and _ID.match(str(frm))) or kind not in KINDS:
            return None
        now = time.time() if now is None else float(now)
        mid = secrets.token_hex(6)
        msg = {"yeepmsg": FORMAT, "id": mid, "from": frm, "to": to, "kind": kind, "t": now,
               "context": clean_context(context), "text": _text(text, 200)}
        box = _inbox(to, base)
        os.makedirs(box, exist_ok=True)
        _SEQ[0] = (_SEQ[0] + 1) % 1000000           # 同一毫秒寄好幾封：照寄的順序排（不是照隨機的 id）
        _write_json(os.path.join(box, f"{int(now * 1000):014d}-{_SEQ[0]:06d}-{mid}.json"), msg)
        names = sorted(n for n in os.listdir(box) if n.endswith(".json"))
        for n in names[:-MAX_PER_INBOX]:                       # 太多：丟最舊的
            _silent_remove(os.path.join(box, n))
        _log({"id": mid, "from": frm, "to": to, "kind": kind, "t": now, "event": "sent",
              "text": msg["text"], "context": msg["context"]}, base)
        return mid
    except Exception:  # noqa: BLE001
        return None


def _silent_remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _read_box(app, base=None, now=None):
    """[(路徑, 訊息)]，舊的在前；過期、壞掉的順便刪。"""
    now = time.time() if now is None else now
    box = _inbox(app, base)
    out = []
    try:
        names = sorted(n for n in os.listdir(box) if n.endswith(".json"))
    except OSError:
        return out
    for n in names:
        p = os.path.join(box, n)
        try:
            with open(p, encoding="utf-8") as f:
                m = json.load(f)
            ok = isinstance(m, dict) and m.get("to") == app and m.get("kind") in KINDS
        except (OSError, ValueError):
            ok, m = False, None
        if not ok or now - float(m.get("t") or 0) > EXPIRE_S:
            _silent_remove(p)
            continue
        m["context"] = clean_context(m.get("context"))           # 讀的時候再檢查一次（檔案可能被別的程式改過）
        out.append((p, m))
    return out


def inbox(app, kinds=None, base=None, now=None):
    """看收件匣（不拿走）：[訊息…]，舊的在前。"""
    if not _ID.match(str(app)):
        return []
    return [m for _p, m in _read_box(app, base, now) if kinds is None or m["kind"] in kinds]


def take(app, kinds=None, base=None, now=None):
    """拿走收件匣裡的訊息（拿了就刪，並記一筆「收到了」）：[訊息…]，舊的在前。"""
    if not _ID.match(str(app)):
        return []
    now = time.time() if now is None else now
    out = []
    for p, m in _read_box(app, base, now):
        if kinds is not None and m["kind"] not in kinds:
            continue
        _silent_remove(p)
        out.append(m)
        _log({"id": m.get("id"), "from": m.get("from"), "to": app, "kind": m["kind"], "t": now, "event": "taken"},
             base)
    return out


def log(base=None, limit=200):
    """傳送紀錄，新的在前：[{id, from, to, kind, sent（秒）, taken（秒或 None）, text, context}]。"""
    rows, taken = {}, {}
    path = os.path.join(base or base_dir(), "_log.jsonl")
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if e.get("event") == "sent" and e.get("id"):
                    rows[e["id"]] = {"id": e["id"], "from": e.get("from"), "to": e.get("to"), "kind": e.get("kind"),
                                     "sent": e.get("t"), "taken": None, "text": e.get("text") or "",
                                     "context": e.get("context") or {}}
                elif e.get("event") == "taken" and e.get("id"):
                    taken[e["id"]] = e.get("t")
    except OSError:
        return []
    for mid, t in taken.items():
        if mid in rows:
            rows[mid]["taken"] = t
    return sorted(rows.values(), key=lambda r: -(r["sent"] or 0))[:limit]


def forget_taken(base=None) -> int:
    """紀錄裡已經被拿走的訊息整筆刪掉（sent 和 taken 兩行都刪）；還沒人拿的留著。回傳刪了幾筆，失敗 0。"""
    path = os.path.join(base or base_dir(), "_log.jsonl")
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except OSError:
        return 0
    taken = set()
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("event") == "taken" and e.get("id"):
            taken.add(e["id"])
    if not taken:
        return 0
    keep = []
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue                                            # 壞掉的行順便丟
        if e.get("id") not in taken:
            keep.append(line if line.endswith("\n") else line + "\n")
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.writelines(keep)
        os.replace(tmp, path)
    except OSError:
        return 0
    return len(taken)


# ---- 共用的外觀設定 ----
def read_prefs(base=None) -> dict:
    """{theme, font_scale, by, t}；沒設過 → {}。值不合的不回傳。"""
    path = os.path.join(base or base_dir(), "prefs.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    out = {}
    if data.get("theme") in THEMES:
        out["theme"] = data["theme"]
    try:
        fs = float(data.get("font_scale"))
        if FONT_SCALE[0] <= fs <= FONT_SCALE[1]:
            out["font_scale"] = round(fs, 2)
    except (TypeError, ValueError):
        pass
    if out:
        out["by"], out["t"] = str(data.get("by") or ""), float(data.get("t") or 0)
    return out


def write_prefs(frm, theme=None, font_scale=None, base=None, now=None):
    """改共用設定（None = 不變）。成功回傳新的設定，值不合或寫不了回傳 None。"""
    try:
        if not _ID.match(str(frm)):
            return None
        cur = read_prefs(base)
        cur.pop("by", None)
        cur.pop("t", None)
        if theme is not None:
            if theme not in THEMES:
                return None
            cur["theme"] = theme
        if font_scale is not None:
            fs = float(font_scale)
            if not FONT_SCALE[0] <= fs <= FONT_SCALE[1]:
                return None
            cur["font_scale"] = round(fs, 2)
        cur["by"], cur["t"] = frm, time.time() if now is None else float(now)
        b = base or base_dir()
        os.makedirs(b, exist_ok=True)
        _write_json(os.path.join(b, "prefs.json"), cur)
        return cur
    except Exception:  # noqa: BLE001
        return None


def clear_prefs(base=None) -> bool:
    """不再共用外觀（刪掉 prefs.json；各軟體回到自己的設定）。本來就沒有也算成功。"""
    path = os.path.join(base or base_dir(), "prefs.json")
    try:
        os.remove(path)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return True


def announce(app, version=None, base=None, now=None):
    """說「我認得第幾版的訊息格式」（軟體打開時呼叫一次）：寫 <收件匣>/_apps/<id>.json {msg, version, t}。
    Yeep Hub 體檢比對（對不上就說先更新哪一個）。成功回傳路徑，失敗 None。"""
    try:
        if not _ID.match(str(app)):
            return None
        d = os.path.join(base or base_dir(), "_apps")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, f"{app}.json")
        _write_json(path, {"msg": FORMAT, "version": _text(version or "", 20),
                           "t": time.time() if now is None else float(now)})
        return path
    except Exception:  # noqa: BLE001
        return None


def announced(base=None) -> dict:
    """{軟體 id: {msg, version, t}}：各軟體說過自己認得的格式（壞掉的略過）。"""
    out = {}
    d = os.path.join(base or base_dir(), "_apps")
    try:
        names = os.listdir(d)
    except OSError:
        return out
    for n in names:
        app = n[:-5] if n.endswith(".json") else ""
        if not _ID.match(app):
            continue
        p = os.path.join(d, n)
        try:
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
            msg = data.get("msg")
            if isinstance(msg, int) and not isinstance(msg, bool):
                out[app] = {"msg": msg, "version": str(data.get("version") or "")[:20], "t": float(data.get("t") or 0)}
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    return out
