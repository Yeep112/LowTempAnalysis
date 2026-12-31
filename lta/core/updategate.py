"""舊版檢查新版：收更新時，用這台電腦上「已經在用的那一版」看新版多了什麼（yeep-core 1.15.0；使用者 2026-12-25）。

為什麼：軟體和它的檢查程式都是 AI 寫的，同一次更新可以兩個一起改。所以檢查要由舊版來做，在執行新版的任何程式
（包括它的測試）之前。新版沒辦法先把檢查關掉；要放寬檢查本身也會停下來問。

停下來問的（少才有用：常常問，人就會習慣直接按 Y）：
  - 多了連到網路、叫別的程式、執行文字裡的程式碼的地方；多了沒連過的網站；多了看不懂內容的程式檔（exe、dll…）
  - 多了會打開別的 App 的連結（shortcuts://、mailto:、tel: 這類；1.17.0）：不用連網，也能把東西帶過去
  - 動到 tools/gate.json 的 watch（檢查和收更新本身）、少了 keep（一定要留著的那幾行字）
只在畫面上提一行、不停下來的：gate.json 的 look（和隱私有關、但這次沒有多出口的檔）。

用法（收更新程式，雲端測試過了以後、checkout 新版之前）：

    from yeep_core import updategate as UG
    ok, text = UG.approve(root, "origin/main", "origin/pending", "Daybook", "0.19.0", log=print)
    if not ok: return 1                   # 使用者按 N、視窗關掉、30 分鐘沒回：先不收，什麼都沒改

- 在資料夾雙擊收：直接在那個視窗問。從 Yeep Hub 在背景收：跳出一個視窗問，按 Y 之後背景那邊接著收完。
- 不是用 git 收的軟體（Tallomi 收的是更新包）：approve_files(舊版的檔, 新版的檔, 舊版整個軟體, 設定, 名字, 版本)，問法一樣（1.16.0）。
- 按 Y 的一定要是使用者：沒有參數、環境變數、設定可以跳過（YEEP_RECEIVE_CONFIRMED 只代表按過「收更新」，不算看過這個）。
- 檢查不了（git 讀不到、程式出錯）也要問，不能當作沒事。
- 設定 tools/gate.json 讀「舊版」的那一份：{"watch": ["tools/receive.py"], "look": ["app/server.py"], "keep": [["app/window.py", "--proxy-server="]],
  "skip": ["tests/fixtures/*"]}；路徑可以用 *。沒有這個檔就用 DEFAULT。
擋不住的（要老實跟使用者說）：這裡看的是程式的寫法，刻意繞的寫法（例如連結拆成好幾段再拼）有機會漏掉；連結後面接什麼看不到，只看得到連結本身；用螢幕操作電腦的 AI 也按得到 Y。
- 依賴：只用標準函式庫（ast、collections、fnmatch、json、os、re、subprocess、sys、tempfile、warnings；Windows 用 ctypes 把視窗放到最前面）。
"""
from __future__ import annotations

import ast
import collections
import fnmatch
import json
import os
import re
import subprocess
import sys
import tempfile
import warnings

CONFIG = "tools/gate.json"
DEFAULT = {"watch": ["tools/gate.json", "*updategate.py", "*netlock.py", "tools/receive*", "*收更新*"], "look": [], "keep": [], "skip": []}
ASK_WAIT_S = 30 * 60
YES = 77                                    # 視窗的結束碼：77 才算按了 Y（當掉、被關掉都不是）
SHOW = 12

NET, RUN, EVAL, SITE, APP, BIN, UNREAD, WATCH, GONE, BLOB = "net", "run", "eval", "site", "app", "bin", "unread", "watch", "gone", "blob"
SAY = {NET: "會連到網路", RUN: "會叫別的程式", EVAL: "會執行藏在文字裡的程式碼", SITE: "多了一個以前沒有的網站", APP: "會打開別的 App（可以把東西帶過去）", BIN: "多了看不到內容的程式檔",
       UNREAD: "這個檔讀不懂，檢查不了", WATCH: "改到收更新或檢查本身", GONE: "少了一個原本的保護", BLOB: "多了一大段看不懂的編碼文字"}

NET_MODS = {"socket", "ssl", "socketserver", "asyncio", "urllib.request", "http.client", "ftplib", "smtplib", "poplib", "imaplib", "telnetlib", "nntplib", "xmlrpc.client",
            "requests", "httpx", "aiohttp", "urllib3", "websocket", "websockets", "paramiko", "yt_dlp", "gspread", "googleapiclient", "webview"}
RUN_MODS = {"subprocess", "webbrowser", "multiprocessing", "pty", "win32com", "comtypes"}
EVAL_MODS = {"marshal", "pickle", "runpy", "importlib.machinery"}
NET_CALLS = {"urlopen", "urlretrieve", "create_connection", "getaddrinfo", "gethostbyname", "HTTPConnection", "HTTPSConnection", "sendto", "sendall", "open_connection", "SMTP", "FTP"}
RUN_CALLS = {"Popen", "check_output", "check_call", "startfile", "ShellExecuteW", "ShellExecuteExW", "WinExec", "create_subprocess_exec", "create_subprocess_shell", "CreateProcessW"}
RUN_OS = {"system", "popen", "execv", "execve", "execvp", "execl", "execlp", "spawnv", "spawnl", "posix_spawn"}
EVAL_CALLS = {"eval", "exec", "compile", "__import__"}
TOOLS = re.compile(r"\b(curl|wget|certutil|bitsadmin|nslookup|Invoke-WebRequest|Invoke-RestMethod|Start-BitsTransfer|WebClient|EncodedCommand|Invoke-Expression|schtasks|netsh)\b", re.I)
URL = re.compile(r"\b(?:https?|wss?|ftp)://([A-Za-z0-9.-]+)", re.I)
# 會打開別的 App 的連結：「名字://」一律算（網站、檔案、程式自己用的除外）；沒有兩條斜線的只認這幾種，而且要在一段字的開頭（不然「tel: 電話」這種標籤也會算）
APP_LINK = re.compile(r"(?<![\w%+.-])([a-z][a-z0-9+.-]+)://([^\s\"'`<>()\\]*)", re.I)
APP_BARE = re.compile(r"(?:^|(?<=[\"'`=]))(mailto|tel|sms|smsto|mms|facetime|facetime-audio|intent|webcal|geo|maps|tg|whatsapp|skype|callto|spotify|shortcuts|search-ms|ms-[a-z-]+|itms-[a-z-]+):(?!//|\s)([^\s\"'`<>()\\]*)", re.I)
APP_NOT = {"http", "https", "ws", "wss", "ftp", "data", "blob", "about", "res", "chrome", "chrome-extension", "devtools", "sqlite", "yeep"}                 # yeep://：Yeep 的軟體之間互相打開，只在這台電腦
UNC = re.compile(r"^\\\\[A-Za-z0-9.-]+\\")
LOCAL = re.compile(r"^(127\.0\.0\.1|localhost|0\.0\.0\.0)$|\.(invalid|example|test|localhost)$|^example\.(com|org|net)$|^(www\.w3\.org|schemas\.(openxmlformats\.org|microsoft\.com)|purl\.org)$", re.I)
B64 = re.compile(r"[A-Za-z0-9+/=_-]{400,}")
JS_NET = re.compile(r"\bfetch\s*\(|XMLHttpRequest|\bWebSocket\b|EventSource|sendBeacon|RTCPeer|importScripts|\bimport\s*\(|navigator\.share|WebTransport")
JS_RUN = re.compile(r"window\.open|location\.(?:assign|replace)|location\.href\s*=(?!=)|child_process")
JS_EVAL = re.compile(r"(?<![\w$])eval\s*\(|new\s+Function\b|innerHTML|insertAdjacentHTML|document\.write")
JS_OWN = re.compile(r"""\bfetch\s*\(\s*["']/(?!/)[^"']*["']\s*[,)]|location\.href\s*=\s*(?:\w+\.)?location\.pathname\b""")       # 連自己（同一個程式的 /api/…）、重開自己的頁面
HTML_NET = re.compile(r"""<(?:script|iframe|link|form|img|object|embed)\b[^>]*(?:src|href|action|data)\s*=\s*["']?(?:[a-z]+:|//)""", re.I)   # 自己的檔不算（內容另外看）
CSP = re.compile(r"Content-Security-Policy[^>]*", re.I)
SHELL = re.compile(r"\b(curl|wget|iwr|irm|iex|certutil|bitsadmin|Invoke-\w+|Start-Process|Start-BitsTransfer|WebClient|EncodedCommand|schtasks|netsh|ftp|RunAs|reg\s+add|powershell)\b", re.I)
BINARY = (".exe", ".dll", ".pyd", ".so", ".dylib", ".msi", ".scr", ".com", ".jar", ".vbs", ".wsf", ".hta", ".lnk", ".pth", ".pyc", ".whl", ".zip", ".7z", ".cab", ".reg", ".db")
CTRL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]")

Fact = collections.namedtuple("Fact", "kind path line text")


def clean(text, n=110):
    """給人看的一行：拿掉會改變畫面的控制字元（不然新版可以把自己那一行藏起來），太長的截掉。"""
    text = CTRL.sub("?", " ".join(str(text).split()))
    return text if len(text) <= n else text[:n - 1] + "…"


# ------------------------------------------------------------------------------------------ 一個檔案裡有哪些出口
def _name(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    parts.append(node.id if isinstance(node, ast.Name) else "")
    return ".".join(reversed(parts))


def _apps(path, line, value):
    """這段字裡會打開別的 App 的連結 → [Fact]。同一個連結搬到別的地方不算多出來，換了寫法（例如後面多帶一格）會再問。"""
    out = []
    for name, rest in APP_LINK.findall(value):
        if name.lower() not in APP_NOT and not (name.lower() == "file" and rest[:1] in ("", "/", "{", "%", "$")):        # file:///…：這台電腦自己的檔；file://別台/… 會連出去
            out.append(Fact(APP, path, line, clean(name.lower() + "://" + rest, 200)))
    return out + [Fact(APP, path, line, clean(name.lower() + ":" + rest, 200)) for name, rest in APP_BARE.findall(value)]


def _strings(kind_path, line, value, out):
    for host in URL.findall(value):
        if not LOCAL.search(host):
            out.append(Fact(SITE, kind_path, line, host.lower()))
    if UNC.match(value):
        out.append(Fact(SITE, kind_path, line, value.split("\\")[2].lower()))
    out += _apps(kind_path, line, value)
    for word in TOOLS.findall(value):
        out.append(Fact(RUN, kind_path, line, word.lower() + "：" + clean(value, 80)))
    if B64.search(value):
        out.append(Fact(BLOB, kind_path, line, clean(value, 40)))


def _full(raw, alias):
    head, _, rest = raw.partition(".")
    return alias.get(head, head) + ("." + rest if rest else "")


def _kind(full, raw):
    last = full.rsplit(".", 1)[-1]
    if last in NET_CALLS or (full.split(".")[0] in ("requests", "httpx") and "." in full) or full == "socket.socket":
        return NET
    if last in RUN_CALLS or full in ("subprocess.run", "subprocess.call", "webbrowser.open", "webbrowser.open_new", "webbrowser.open_new_tab", "webbrowser.get") \
            or (full.startswith("os.") and last in RUN_OS):
        return RUN
    if (last in EVAL_CALLS and "." not in raw) or full in ("importlib.import_module", "runpy.run_path", "runpy.run_module", "marshal.loads", "pickle.loads"):
        return EVAL
    return None


def python_facts(path, text):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")                                          # "\\d" 這類寫法的提醒，和檢查無關
            tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return [Fact(UNREAD, path, 0, "")]
    out, docs, alias = [], set(), {}
    nodes = list(ast.walk(tree))
    for node in nodes:
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body \
                and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant):
            docs.add(id(node.body[0].value))
        if isinstance(node, ast.Import):
            for a in node.names:
                alias[(a.asname or a.name).split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for a in node.names:
                alias[a.asname or a.name] = node.module + "." + a.name
    called = {id(n.func) for n in nodes if isinstance(n, ast.Call)}
    for node in nodes:
        line = getattr(node, "lineno", 0)
        if isinstance(node, (ast.Attribute, ast.Name)) and id(node) not in called and isinstance(node.ctx, ast.Load):
            full = _full(_name(node), alias)                                         # 沒有直接叫，先拿去存成別的名字（f = os.system）
            kind = _kind(full, _name(node)) if "." in full or full in EVAL_CALLS else None
            if kind:
                out.append(Fact(kind, path, line, "use " + full))
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            else:
                mods = [] if node.level else [node.module or ""] + [f"{node.module}.{a.name}" for a in node.names]
            for m in mods:
                kind = NET if m in NET_MODS else RUN if m in RUN_MODS else EVAL if m in EVAL_MODS else None
                if kind:
                    out.append(Fact(kind, path, line, "import " + m))
        elif isinstance(node, ast.Call):
            raw = _name(node.func)
            kind = _kind(_full(raw, alias), raw)
            if kind == EVAL and raw.rsplit(".", 1)[-1] in ("__import__", "import_module") and node.args and isinstance(node.args[0], ast.Constant):
                mod = str(node.args[0].value)                                        # 名字寫死的：和 import 那個模組一樣看
                kind = NET if mod in NET_MODS else RUN if mod in RUN_MODS else EVAL if mod in EVAL_MODS else None
            if kind == NET and node.args and isinstance(node.args[0], ast.Constant) and node.args[0].value in ("127.0.0.1", "localhost"):
                kind = None                                                         # 連自己這台電腦
            if kind:
                out.append(Fact(kind, path, line, clean(ast.unparse(node), 400)))
        elif isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)) and id(node) not in docs:
            value = node.value if isinstance(node.value, str) else node.value.decode("utf-8", "replace")
            _strings(path, line, value, out)
    return out


def text_facts(path, text):
    low = path.lower()
    js, html = low.endswith((".js", ".mjs", ".cjs", ".ts")), low.endswith((".html", ".htm", ".svg"))
    out = []
    if html:
        out += [Fact(WATCH, path, 0, clean(x, 400)) for x in CSP.findall(text)]
    for i, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or (js and line.startswith(("//", "*", "/*"))) or (not js and not html and line.lower().startswith(("#", "rem ", "::", "@rem "))):
            continue
        rules = ((JS_NET, NET), (JS_RUN, RUN), (JS_EVAL, EVAL)) if js else ((HTML_NET, NET), (JS_NET, NET), (JS_EVAL, EVAL)) if html else ((SHELL, RUN),)
        bare = JS_OWN.sub("", line)
        for pat, kind in rules:
            if pat.search(bare):
                out.append(Fact(kind, path, i, clean(line, 400)))
        for host in URL.findall(line):
            if not LOCAL.search(host):
                out.append(Fact(SITE, path, i, host.lower()))
        out += _apps(path, i, line)
        if B64.search(line):
            out.append(Fact(BLOB, path, i, clean(line, 40)))
    return out


def facts(path, data):
    """這個檔案裡每一個「出得去」的地方。data 是 bytes；不是程式的檔（圖片、說明文字）→ []。"""
    low = path.lower()
    if low.endswith(BINARY):
        return [Fact(BIN, path, 0, "%d bytes %s" % (len(data), __import__("hashlib").sha256(data).hexdigest()[:12]))]
    if not low.endswith((".py", ".pyw", ".js", ".mjs", ".cjs", ".ts", ".html", ".htm", ".svg", ".bat", ".cmd", ".ps1", ".psm1", ".sh", ".command")):
        return [Fact(BIN, path, 0, "MZ")] if data[:2] == b"MZ" else []           # 改了副檔名的 exe
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return [Fact(UNREAD, path, 0, "")]
    return python_facts(path, text) if low.endswith((".py", ".pyw")) else text_facts(path, text)


# ------------------------------------------------------------------------------------------ 兩版比一比
def _hit(path, patterns):
    return any(fnmatch.fnmatchcase(path, p) for p in patterns or [])


def compare(old, new, config=None, everything=None):
    """old、new：{路徑: bytes}，只要給有改的檔（刪掉的不在 new、新加的不在 old）。→ (要問的 [Fact], 只提一下的 [路徑])。
    everything：舊版整個軟體 {路徑: bytes}（不給就用 old）：哪些網站、哪些模組早就在用。
    搬到別的檔、同一行換位置不算多出來：全部放在一起數。測試檔裡多寫了一個網址、一個打開別的 App 的連結只提一下（真的去連的那一行照樣會問）。"""
    cfg = dict(DEFAULT, **(config or {}))
    cfg["watch"] = sorted(set(cfg["watch"]) | set(DEFAULT["watch"]))              # 設定只能加嚴，拿不掉檢查自己
    asks, look = [], []
    before, known = collections.Counter(), set()
    for path, data in dict(everything or {}, **old).items():
        for f in facts(path, data):
            if path in old:
                before[(f.kind, f.text)] += 1
            if f.kind == SITE or f.text.startswith(("import ", "use ")):
                known.add(f.text)
    for path in sorted(set(old) | set(new)):
        if _hit(path, cfg["watch"]) and old.get(path) != new.get(path):
            asks.append(Fact(WATCH, path, 0, "整個拿掉了" if path not in new else "新的檔" if path not in old else ""))
        elif _hit(path, cfg["look"]):
            look.append(path)
    for path in sorted(new):
        if _hit(path, cfg["skip"]):
            continue
        for f in facts(path, new[path]):
            if f.kind == SITE or f.text.startswith(("import ", "use ")):
                if f.text not in known:
                    known.add(f.text)
                    if f.kind == SITE and path.startswith("tests/"):
                        look.append(path)
                    else:
                        asks.append(f)
                continue
            if before[(f.kind, f.text)] > 0:
                before[(f.kind, f.text)] -= 1
            elif f.kind == APP and path.startswith("tests/"):
                look.append(path)
            else:
                asks.append(f)
    for path, words in cfg["keep"]:
        raw = words.encode("utf-8")
        if path in old and raw in old[path] and raw not in new.get(path, b""):
            asks.append(Fact(GONE, path, 0, words))
    order = [WATCH, GONE, NET, SITE, APP, RUN, EVAL, BIN, BLOB, UNREAD]
    asks.sort(key=lambda f: (order.index(f.kind), f.path, f.line))
    return asks, sorted(set(look))


def _git(root, exe, *args):
    p = subprocess.run([exe, *args], cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode:
        raise RuntimeError("git " + args[0] + " 讀不到：" + p.stderr.decode("utf-8", "replace").strip()[:200])
    return p.stdout


def _whole(root, ref, git):
    """舊版整個軟體的程式檔 {路徑: bytes}（一次讀完，不用一個一個叫 git）。"""
    want = []
    for row in _git(root, git, "ls-tree", "-r", "-z", ref).decode("utf-8", "replace").split("\0"):
        head, _, path = row.partition("\t")
        if path.lower().endswith((".py", ".pyw", ".js", ".html", ".bat", ".cmd", ".ps1", ".sh", ".command")):
            want.append((head.split()[2], path))
    p = subprocess.run([git, "cat-file", "--batch"], cwd=root, input="".join(h + "\n" for h, _ in want).encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out, at = {}, 0
    for _, path in want:
        end = p.stdout.index(b"\n", at)
        size = int(p.stdout[at:end].split()[2])
        out[path] = p.stdout[end + 1:end + 1 + size]
        at = end + 1 + size + 1
    return out


def look_at(root, old_ref, new_ref, git="git"):
    """從 git 讀兩版的差別 → (要問的, 只提一下的)。讀不到會丟例外（approve 會當成要問）。"""
    base = _git(root, git, "rev-parse", "--verify", old_ref + "^{commit}").decode().strip()
    tip = _git(root, git, "rev-parse", "--verify", new_ref + "^{commit}").decode().strip()
    names = _git(root, git, "diff", "--name-status", "--no-renames", "-z", base, tip).decode("utf-8", "replace").split("\0")
    old, new = {}, {}
    for status, path in zip(names[::2], names[1::2]):
        if status[:1] != "A":
            old[path] = _git(root, git, "cat-file", "blob", f"{base}:{path}")
        if status[:1] != "D":
            mode = _git(root, git, "ls-tree", tip, "--", path)[:6]
            new[path] = _git(root, git, "cat-file", "blob", f"{tip}:{path}") if mode != b"160000" else b"MZ"       # submodule：看不到內容
    try:
        config = json.loads(_git(root, git, "show", f"{base}:{CONFIG}").decode("utf-8"))
    except (RuntimeError, ValueError):
        config = {}
    return compare(old, new, config, _whole(root, base, git))


# ------------------------------------------------------------------------------------------ 給使用者看、問
def describe(asks, name, version):
    lines = [f"{name} v{version} 有 {len(asks)} 個地方要你看過再決定：", ""]
    for i, f in enumerate(asks[:SHOW], 1):
        where = clean(f.path, 70) + (f" 第 {f.line} 行" if f.line else "")
        lines.append(f"{i}. {SAY[f.kind]}：{where}")
        if f.text:
            lines.append("   " + clean(f.text))
    if len(asks) > SHOW:
        lines.append(f"…還有 {len(asks) - SHOW} 個")
    lines += ["", "這不代表有問題：新功能本來就可能要連網或打開別的程式。",
              "看不懂的話先按 N，把上面這段貼給另一個 AI 對話，問它「這會不會把我的資料往外傳」。"]
    return "\n".join(lines)


def _front():
    """把問問題的視窗放到最前面、響一聲（失敗就算了）。"""
    try:
        import ctypes
        u = ctypes.windll.user32
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            u.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(-1), 0, 0, 0, 0, 0x0003 | 0x0040)      # TOPMOST；NOMOVE|NOSIZE|SHOWWINDOW
            u.SetForegroundWindow(ctypes.c_void_p(hwnd))
        u.MessageBeep(0x30)
    except Exception:  # noqa: BLE001
        pass


def ask_here(text, read=input, out=print):
    out("\n" + text + "\n")
    try:
        return read("要收下並發佈嗎？按 Y 再按 Enter ＝ 收；直接按 Enter 或 N ＝ 先不收：").strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt, OSError):
        return False


def ask_window(text, title, wait=ASK_WAIT_S, popen=subprocess.Popen, me=None):
    """跳出一個視窗問（從 Yeep Hub 在背景收的時候）。只有那個視窗回 YES 才算；關掉、當掉、時間到都算 N。"""
    fd, path = tempfile.mkstemp(prefix="yeep-gate-", suffix=".txt")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(title + "\n" + text)
        exe = sys.executable
        if os.path.basename(exe).lower() == "pythonw.exe":                        # 沒有視窗的 Python 問不了
            exe = os.path.join(os.path.dirname(exe), "python.exe")
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONIOENCODING",)}
        p = popen([exe, "-X", "utf8", os.path.abspath(me or __file__), "--ask", path], env=env, creationflags=0x10)      # CREATE_NEW_CONSOLE
        try:
            return p.wait(timeout=wait) == YES
        except subprocess.TimeoutExpired:
            p.kill()
            return False
    except OSError:
        return False
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def _tty():
    try:
        return bool(sys.stdin and sys.stdout and sys.stdin.isatty() and sys.stdout.isatty())
    except (AttributeError, ValueError):
        return False


def approve(root, old_ref, new_ref, name, version, log=print, git="git", ask=None):
    """→ (可以繼續嗎, 要問的那段文字或 "")。ask(text) → bool 給測試用；不給就照情況在這個視窗問或跳視窗問。"""
    return _decide(lambda: look_at(root, old_ref, new_ref, git), name, version, log, ask)


def approve_files(old, new, everything, config, name, version, log=print, ask=None):
    """和 approve 一樣，給不是用 git 收的軟體（更新包；1.16.0）。old／new：有改的檔 {路徑: bytes}（新加的不在 old、刪掉的不在 new）；
    everything：現在裝著的整個軟體；config：現在裝著的 tools/gate.json（bytes、dict 或 None）。everything 可以給函式，讀不到也算檢查不了。"""
    def look():
        cfg = config() if callable(config) else config
        cfg = json.loads(cfg.decode("utf-8")) if isinstance(cfg, bytes) else (cfg or {})
        return compare(old() if callable(old) else old, new, cfg, everything() if callable(everything) else everything)
    return _decide(look, name, version, log, ask)


def _decide(looker, name, version, log, ask):
    try:
        asks, look = looker()
    except Exception as e:  # noqa: BLE001 — 檢查不了不能當作沒事
        asks, look = [Fact(UNREAD, "整個新版", 0, f"{type(e).__name__}: {e}")], []
    if look:
        log("    這版動到和隱私有關的檔案，但沒有多出口：" + "、".join(clean(p, 60) for p in look[:6]) + ("…" if len(look) > 6 else ""))
    if not asks:
        log("    舊版檢查新版：沒有多出會連網、叫別的程式的地方。")
        return True, ""
    text = describe(asks, name, version)
    if ask is None:
        if _tty():
            ask = ask_here
        elif sys.platform.startswith("win"):
            log(text)
            log("→ 已經跳出視窗等你回答：看完按 Y 才會繼續（30 分鐘沒回就先不收）。")
            ask = lambda t: ask_window(t, f"{name} v{version}：要你看過再收")            # noqa: E731
        else:
            log(text)
            ask = lambda t: False                                                    # noqa: E731
    if ask(text):
        log("✓ 你看過了，繼續。")
        return True, text
    log("✗ 已取消：這一版先不收，什麼都沒改。想好了再收一次就好。")
    return False, text


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) == 2 and argv[0] == "--ask":
        with open(argv[1], encoding="utf-8") as f:
            title, _, text = f.read().partition("\n")
        if sys.platform.startswith("win"):
            try:
                import ctypes
                ctypes.windll.kernel32.SetConsoleTitleW(clean(title))
            except Exception:  # noqa: BLE001
                pass
            _front()
        return YES if ask_here(text) else 1
    if len(argv) == 2:                                                             # 開發時自己看：python updategate.py origin/main HEAD
        asks, look = look_at(os.getcwd(), argv[0], argv[1])
        print(describe(asks, "這一版", "?") if asks else "沒有要問的")
        if look:
            print("只提一下：" + "、".join(look))
        return 0
    print("用法：python updategate.py <舊版> <新版>")
    return 2


if __name__ == "__main__":
    sys.exit(main())
