"""連到量測引擎（控制台、之後的 LowTempAnalysis 量測頁都用這個）。"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time

from . import ROOT
from . import engine as E


class NoEngine(RuntimeError):
    pass


class Client:
    def __init__(self, info=None, timeout=5.0):
        self.info = info or E.running_info()
        if not self.info:
            raise NoEngine("量測引擎沒有在跑")
        self.timeout = timeout

    def call(self, cmd, **kw):
        req = dict(kw, cmd=cmd, token=self.info["token"])
        with socket.create_connection(("127.0.0.1", int(self.info["port"])), timeout=self.timeout) as s:
            s.sendall((json.dumps(req, ensure_ascii=False) + "\n").encode("utf-8"))
            buf = b""
            while not buf.endswith(b"\n"):
                chunk = s.recv(65536)
                if not chunk:
                    break
                buf += chunk
        if not buf:
            raise NoEngine("量測引擎沒有回應")
        return json.loads(buf.decode("utf-8"))


def start_engine(mode="sim", wait=15.0, python=None):
    """另外開一個量測引擎（不跳黑色視窗）；等它寫好 engine.json 再回傳連線資訊。已經在跑就直接用。"""
    d = E.running_info()
    if d:
        return d
    args = [python or sys.executable, "-m", "lta.measure", "engine"] + (["--real"] if mode == "real" else [])
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    log = open(os.path.join(os.path.dirname(E.info_path()), "engine.log"), "a", encoding="utf-8")
    subprocess.Popen(args, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                     creationflags=flags, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    log.close()
    t0 = time.time()
    while time.time() - t0 < wait:
        d = E.running_info()
        if d:
            return d
        time.sleep(0.2)
    raise NoEngine("量測引擎沒有開起來，看 engine.log")
