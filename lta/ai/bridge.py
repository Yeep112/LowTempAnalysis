"""軟體裡的 AI 連線：一個只聽 127.0.0.1 的小 HTTP 伺服器。

安全：
  • 預設關閉，使用者在「🤖 AI 連線」同意後才開；關掉軟體或按「中斷」就停。
  • 只綁 127.0.0.1（別台電腦連不到），每次開啟產生新的隨機金鑰，存在使用者自己的資料夾（ai_bridge.json）。
  • 權限：只能看 / 可以修改（每次先問）/ 可以修改；修改都走軟體原本的路徑（可以 Ctrl+Z 復原），沒有刪檔、沒有執行程式。
"""
from ..core.quiet import swallowed as _swallowed
import json
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import info_path, is_owner, PERMS


class Ctx:
    """工具執行時用的環境：main(fn) 在畫面執行緒執行（Tk 只能在主執行緒動）。"""

    def __init__(self, bridge):
        self.bridge = bridge
        self.app = bridge.app

    def main(self, fn, timeout=60):
        return self.bridge.run_on_main(fn, timeout)

    @property
    def perm(self):
        return self.bridge.perm


class Bridge:
    def __init__(self, app, run_on_main, perm="read", on_event=None):
        self.app = app
        self.run_on_main = run_on_main          # (fn, timeout) -> 結果；由軟體提供
        self.perm = perm if perm in PERMS else "read"
        self.on_event = on_event or (lambda *a: None)
        self.token = secrets.token_urlsafe(24)
        self.httpd = None
        self.thread = None
        self.last_seen = 0.0
        self.calls = 0

    # ------------------------------------------------------------------ 開 / 關
    def start(self):
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):          # 不要印到主控台
                pass

            def _send(self, code, obj):
                data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                if self.client_address[0] not in ("127.0.0.1", "::1"):
                    return self._send(403, {"error": "只接受本機連線"})
                if not secrets.compare_digest(self.headers.get("X-LTA-Token", ""), bridge.token):
                    return self._send(403, {"error": "金鑰不對（軟體重新開啟過 AI 連線？請重新連線）"})
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    req = json.loads(self.rfile.read(min(n, 2_000_000)).decode("utf-8") or "{}")
                except (ValueError, UnicodeDecodeError):
                    return self._send(400, {"error": "格式錯誤"})
                self._send(200, bridge.handle(req))

            def do_GET(self):
                self._send(404, {"error": "請用 MCP 連線（python -m lta mcp）"})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, name="lta-ai-bridge", daemon=True)
        self.thread.start()
        self._write_info()
        return self.httpd.server_address[1]

    def _write_info(self):
        from .. import __version__
        info = {"port": self.httpd.server_address[1], "token": self.token, "pid": os.getpid(),
                "version": __version__, "started": time.time()}
        path = info_path()
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(info, f)
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)

    def stop(self):
        if self.httpd is not None:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:
                _swallowed()
            self.httpd = None
        try:
            from . import read_info
            info = read_info()
            if info and info.get("token") == self.token:
                os.remove(info_path())
        except OSError:
            pass

    @property
    def port(self):
        return self.httpd.server_address[1] if self.httpd else None

    # ------------------------------------------------------------------ 處理要求
    def handle(self, req):
        from . import tools as TL
        self.last_seen = time.time()
        op = req.get("op")
        if op == "hello":
            from .. import __version__
            return {"ok": True, "version": __version__, "perm": self.perm}
        owner = is_owner()
        if op == "list":
            return {"ok": True, "tools": TL.specs(self.perm, owner)}
        if op != "call":
            return {"ok": False, "error": f"不認得的要求：{op}"}
        name, args = req.get("tool"), req.get("args") or {}
        tool = TL.TOOLS.get(name)
        if tool is None:
            return {"ok": False, "error": f"沒有這個工具：{name}"}
        if tool["perm"] in ("write", "owner") and not owner:
            self.on_event("denied", name, args, "不是擁有者的電腦")
            return {"ok": False, "error": "這台電腦不是軟體擁有者的電腦：AI 只能看畫面、讀資料和設定來回答問題、給建議，"
                                          "不能修改任何東西（設定和軟體都不能）。"}
        if tool["perm"] == "write" and self.perm == "read":
            self.on_event("denied", name, args, "目前只開放「只能看」")
            return {"ok": False, "error": "使用者只開放「只能看」：這個動作需要修改權限。"
                                          "請使用者到軟體的「🤖 AI 連線」改權限。"}
        ctx = Ctx(self)
        if tool["perm"] == "write" and self.perm == "ask":
            ok = self.run_on_main(lambda: self.app._ai_confirm(name, args), 300)
            if not ok:
                self.on_event("denied", name, args, "使用者拒絕")
                return {"ok": False, "error": "使用者拒絕了這個動作。"}
        self.calls += 1
        try:
            content = tool["run"](ctx, args)
            self.on_event("call", name, args, "ok")
            return {"ok": True, "content": content}
        except TL.ToolError as e:
            self.on_event("call", name, args, f"錯誤：{e}")
            return {"ok": False, "error": str(e)}
        except Exception as e:                    # 工具出錯不能讓軟體掛掉
            import traceback
            traceback.print_exc()
            self.on_event("call", name, args, f"錯誤：{e}")
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}
