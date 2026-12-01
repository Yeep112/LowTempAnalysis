"""MCP 伺服器（stdio）：`python -m lta mcp`。

Claude Desktop / Claude Code 等 AI 用 MCP 啟動這個程式；它把 AI 的要求轉給「已經開著、而且使用者開啟了 AI 連線」的軟體。
軟體沒開、或沒開 AI 連線時，每個工具都回傳說明（請使用者開啟），不會自己去讀資料。

協定：一行一個 JSON-RPC 2.0 訊息（MCP stdio transport）。只用標準函式庫。
"""
import json
import sys
import urllib.error
import urllib.request

PROTOCOL = "2025-06-18"
INSTRUCTIONS = (
    "這是使用者自己的低溫量測分析軟體（LowTempAnalysis，Windows / Mac 的 Tkinter 程式），分析 qcodes .db 的 IV、dV/dI、"
    "Ic、色圖等。先用 get_state 和 get_screenshot 了解目前畫面，再給建議。"
    "修改類的工具只有在軟體擁有者的電腦、而且使用者開放權限時才能用，可能每次都要使用者在軟體裡按同意；"
    "所有修改都可以 Ctrl+Z 復原。其他使用者的電腦上只能看、回答問題和給建議。發佈更新只有擁有者本人能做（AI 不能）。"
    "量測數據是使用者的研究資料，請不要要求上傳到別的地方。")


def _bridge(req, timeout=120):
    from . import read_info
    info = read_info()
    if not info:
        raise ConnectionError("低溫量測分析軟體沒有開啟 AI 連線：請使用者打開軟體 → 狀態列右下角「🤖 AI 連線」（或「▾ 工具」→「🤖 AI 連線」）→ 開啟。")
    data = json.dumps(req, ensure_ascii=False).encode("utf-8")
    r = urllib.request.Request(f"http://127.0.0.1:{int(info['port'])}/", data=data, method="POST",
                               headers={"Content-Type": "application/json", "X-LTA-Token": info.get("token", "")})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # 本機連線不走代理伺服器
    try:
        with opener.open(r, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode("utf-8"))
        except Exception:
            return {"ok": False, "error": f"HTTP {e.code}"}
    except (urllib.error.URLError, OSError) as e:
        raise ConnectionError(f"連不到低溫量測分析軟體（{e}）：軟體可能已經關掉，或 AI 連線被中斷了。"
                              "請使用者重新打開軟體並開啟「🤖 AI 連線」。")


def _tools_list():
    from . import tools as TL
    try:
        res = _bridge({"op": "list"}, timeout=5)
        if res.get("ok"):
            return res["tools"]
    except ConnectionError:
        pass
    from . import is_owner
    return TL.specs("write", is_owner())             # 軟體沒開時先列全部，呼叫時再說明


def _call(name, args):
    try:
        res = _bridge({"op": "call", "tool": name, "args": args or {}}, timeout=330)
    except ConnectionError as e:
        return {"content": [{"type": "text", "text": str(e)}], "isError": True}
    if res.get("ok"):
        return {"content": res.get("content") or [{"type": "text", "text": "完成"}], "isError": False}
    return {"content": [{"type": "text", "text": res.get("error") or "失敗"}], "isError": True}


def handle(msg):
    """一個 JSON-RPC 訊息 → 回應（通知回傳 None）。"""
    mid = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}
    if mid is None:                                  # notifications/initialized 等通知：不用回
        return None
    try:
        if method == "initialize":
            from .. import __version__
            from . import SERVER_NAME
            ver = params.get("protocolVersion") or PROTOCOL
            result = {"protocolVersion": ver, "capabilities": {"tools": {"listChanged": False}},
                      "serverInfo": {"name": SERVER_NAME, "title": "低溫量測分析 LowTempAnalysis", "version": __version__},
                      "instructions": INSTRUCTIONS}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": _tools_list()}
        elif method == "tools/call":
            result = _call(params.get("name"), params.get("arguments"))
        elif method in ("resources/list", "prompts/list"):
            result = {method.split("/")[0]: []}
        else:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"不支援：{method}"}}
        return {"jsonrpc": "2.0", "id": mid, "result": result}
    except Exception as e:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": f"{type(e).__name__}: {e}"}}


def main(stdin=None, stdout=None):
    stdin = stdin or sys.stdin.buffer
    stdout = stdout or sys.stdout.buffer
    for raw in stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            out = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            if isinstance(msg, list):               # 批次（舊版協定）
                outs = [o for o in (handle(m) for m in msg if isinstance(m, dict)) if o]
                out = outs or None
            else:
                out = handle(msg) if isinstance(msg, dict) else None
        if out is not None:
            stdout.write(json.dumps(out, ensure_ascii=False).encode("utf-8") + b"\n")
            stdout.flush()
    return 0


# ---------------------------------------------------------------------------- 設定 Claude
def server_command():
    """給 Claude Desktop / Claude Code 的啟動指令：(python 執行檔, 參數, 環境變數)。"""
    import os
    from ..batch.runner import TOOL_ROOT
    exe = sys.executable
    base = os.path.basename(exe).lower()
    if base.startswith("pythonw"):                   # stdio 要用有主控台的 python.exe
        cand = os.path.join(os.path.dirname(exe), base.replace("pythonw", "python"))
        if os.path.exists(cand):
            exe = cand
    return exe, ["-m", "lta", "mcp"], {"PYTHONPATH": TOOL_ROOT, "PYTHONIOENCODING": "utf-8"}


def desktop_config_path():
    import os
    if sys.platform.startswith("win"):
        return os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "Claude", "claude_desktop_config.json")
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/Claude/claude_desktop_config.json")
    return os.path.expanduser("~/.config/Claude/claude_desktop_config.json")


def desktop_entry():
    exe, args, env = server_command()
    return {"command": exe, "args": args, "env": env}


def add_to_desktop_config():
    """把這個 MCP 伺服器加進 Claude Desktop 的設定檔（保留其他設定；先備份）。回傳設定檔路徑。"""
    import os
    import shutil
    from . import SERVER_NAME
    path = desktop_config_path()
    cfg = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            text = f.read().strip()
        cfg = json.loads(text) if text else {}
        shutil.copy2(path, path + ".bak")
    cfg.setdefault("mcpServers", {})[SERVER_NAME] = desktop_entry()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return path


def claude_code_command():
    from . import SERVER_NAME
    exe, args, env = server_command()
    envs = " ".join(f'-e {k}="{v}"' for k, v in env.items())
    return f'claude mcp add {SERVER_NAME} {envs} -- "{exe}" {" ".join(args)}'
