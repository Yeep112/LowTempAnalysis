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


# ---------------------------------------------------------------------------
# v2.89.0：真實模式的引擎要用有 qcodes 的 Python（量測電腦是 Anaconda base）
# ---------------------------------------------------------------------------
def _home():
    return os.environ.get("USERPROFILE") or os.path.expanduser("~")


def qcodes_candidates():
    """量測電腦上可能有 qcodes 的 Python（同量測控制台.bat 的找法）。"""
    out = []
    for base in ("C:\\ProgramData\\Anaconda3", os.path.join(_home(), "anaconda3"), "C:\\ProgramData\\miniconda3",
                 os.path.join(_home(), "miniconda3")):
        out += [os.path.join(base, "envs", "qcodes", "python.exe"), os.path.join(base, "python.exe")]
    return out


def has_qcodes(python, timeout=30.0):
    """這個 Python 找得到 qcodes 嗎（只找、不 import，很快）。"""
    if python == sys.executable:
        import importlib.util
        try:
            return importlib.util.find_spec("qcodes") is not None
        except (ImportError, ValueError):
            return False
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        r = subprocess.run([python, "-c", "import importlib.util,sys; sys.exit(0 if importlib.util.find_spec('qcodes') else 3)"],
                           capture_output=True, timeout=timeout, creationflags=flags)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def qcodes_python(preferred=None, current=None, candidates=None, exists=os.path.exists, probe=has_qcodes):
    """有 qcodes 的 Python：設定指定的 → 現在這個 → 常見的位置。找不到 → None。參數給測試用。"""
    current = current or sys.executable
    order = ([preferred] if preferred else []) + [current] + list(candidates if candidates is not None else qcodes_candidates())
    seen = set()
    for p in order:
        if not p or p in seen:
            continue
        seen.add(p)
        if (p == current or exists(p)) and probe(p):
            return p
    return None


def engine_python(mode):
    """開引擎用哪個 Python：模擬 → 現在這個；真實 → 有 qcodes 的（設定檔 engine_python 可以指定）。"""
    if mode != "real":
        return sys.executable
    try:
        from . import config as C
        pref = C.load().get("engine_python") or None
    except Exception:
        pref = None
    got = qcodes_python(pref)
    if not got:
        raise NoEngine("找不到有 qcodes 的 Python：真實儀器要在量測電腦的 qcodes 環境跑（例如 C:\\ProgramData\\Anaconda3\\python.exe）。"
                       "可以在設定檔寫 \"engine_python\": \"<python.exe 的位置>\"")
    return got
