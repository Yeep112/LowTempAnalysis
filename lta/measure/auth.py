"""電腦授權：真實儀器模式只在 Yeep 同意過的電腦打開（使用者 2026-12-20）。

流程：
  1. 那台電腦：控制台「申請授權」（或 `python -m lta measure auth request`）→ 顯示電腦代碼，傳給 Yeep。
  2. Yeep 的電腦（有 LowTempAnalysis 的發佈私鑰，收更新時產生的那把）：`python -m lta measure auth issue <電腦代碼> --name 量測電腦 [--days 365]`
     → 產生 `量測授權_<代碼>.json`。
  3. 那台電腦：控制台「匯入授權檔」（或 `python -m lta measure auth import <檔案>`）。
- 電腦代碼 = SHA-256（Windows 的 MachineGuid＋電腦名稱）的前 20 碼：授權檔複製到別台電腦沒有用。電腦改名要重新申請。
- 授權檔改過內容就失效。可以設到期日。
- 這台電腦上的所有人都可以用（授權綁電腦不綁人）。模擬模式不需要授權（不碰儀器）。
- 這是「同意與防誤用」，不是防破解（程式碼是公開的）：保護靠真實模式要授權＋使用者確認過的安全數值，
  實驗室的程式碼、儀器位址、安全數值都不在 repo 裡。授權檔用 LowTempAnalysis 的發佈私鑰簽（v2.88.0 起）。
"""
from __future__ import annotations

import hashlib
import json
import platform
import socket
import time

from . import paths as P
from .. import signing as S

FILE = "authorization.json"


def _machine_guid():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography",
                            0, winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0)) as k:
            return str(winreg.QueryValueEx(k, "MachineGuid")[0])
    except (ImportError, OSError):
        pass
    for p in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        try:
            with open(p, encoding="utf-8") as f:
                v = f.read().strip()
            if v:
                return v
        except OSError:
            pass
    import uuid
    return f"node-{uuid.getnode():x}"


def machine_code(guid=None, host=None) -> str:
    guid = guid if guid is not None else _machine_guid()
    host = (host if host is not None else socket.gethostname()).strip().lower()
    h = hashlib.sha256(f"{guid}|{host}".encode("utf-8")).hexdigest()[:20].upper()
    return "-".join(h[i:i + 5] for i in range(0, 20, 5))


def issue(secret: bytes, code: str, name: str = "", days=None, now=None) -> dict:
    now = time.time() if now is None else now
    body = {"app": "LowTempAnalysis-measure", "machine": code.strip().upper(), "name": name,
            "issued": time.strftime("%Y-%m-%d", time.localtime(now)),
            "expires": time.strftime("%Y-%m-%d", time.localtime(now + float(days) * 86400)) if days else None,
            "modes": ["real"]}
    msg = json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return {"body": body, "sig": S.sign(secret, msg).hex()}


def check(doc, public: bytes, code=None, today=None):
    """驗證授權檔。成功回傳 body；不對就丟 ValueError（說明原因）。"""
    if not isinstance(doc, dict) or "body" not in doc or "sig" not in doc:
        raise ValueError("授權檔格式不對")
    body = doc["body"]
    msg = json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")
    try:
        sig = bytes.fromhex(str(doc["sig"]))
    except ValueError:
        raise ValueError("授權檔的簽章格式不對")
    if not public or not S.verify(public, msg, sig):
        raise ValueError("授權檔的簽章不對：不是 Yeep 簽的，或內容被改過")
    code = code or machine_code()
    if str(body.get("machine", "")).upper() != code.upper():
        raise ValueError(f"授權檔是給另一台電腦的（這台的代碼 {code}）")
    today = today or time.strftime("%Y-%m-%d")
    if body.get("expires") and today > body["expires"]:
        raise ValueError(f"授權已經在 {body['expires']} 到期，請重新申請")
    return body


def public_key():
    from . import ROOT
    return S.read_public_key(ROOT)


def load():
    try:
        with open(P.path(FILE), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def state():
    """(有沒有授權, 說明)。"""
    doc = load()
    if doc is None:
        return False, "這台電腦還沒有量測授權"
    pub = public_key()
    if not pub:
        return False, "程式裡還沒有公鑰（Yeep 第一次收更新後才有）"
    try:
        body = check(doc, pub)
    except ValueError as e:
        return False, str(e)
    exp = f"，到 {body['expires']}" if body.get("expires") else "（不會到期）"
    return True, f"已授權：{body.get('name') or '這台電腦'}{exp}"


def is_authorized():
    return state()[0]


def import_file(src):
    with open(src, encoding="utf-8") as f:
        doc = json.load(f)
    pub = public_key()
    check(doc, pub)                                    # 不對就不存
    with open(P.path(FILE), "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    return state()


def request_text():
    return (f"量測授權申請\n電腦代碼：{machine_code()}\n電腦名稱：{socket.gethostname()}\n"
            f"系統：{platform.system()} {platform.release()}\n"
            "把這段傳給 Yeep；Yeep 會回傳一個授權檔，在控制台按「匯入授權檔」。")
