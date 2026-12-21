"""量測電腦檢查（v0.2.0）：自己去找「還缺的資料」，使用者不用一個一個去翻。

**只讀**：不連儀器、不開 VISA、不 import qcodes（只看套件版本）、不執行任何實驗室的程式（init 檔、notebook 都只當文字讀）。
找的東西：
- Python／qcodes 環境：版本、python.exe 位置、conda 環境、qcodes、qcodes_contrib_drivers、pyvisa 的版本。
- 量測 notebook（內容有 init_fridge 的 .ipynb）：照 notebook 裡的 `%run ..\\init_fridge.py` 推出實際用的 init_fridge.py、
  init_BF1.py、drivers、資料庫資料夾，並檢查存不存在（以前要使用者自己在 notebook 印 os.getcwd()）。
- notebook 裡用過的數值（給使用者填安全數值時參考，**不是預設值**）：閘極用到多大、手動升降多快、磁鐵 ramp rate、
  compliance、IVVI step／inter_delay、range／gain，還有「一次直接跳很大」的地方。
- 現在用的 init_BF1.py 有哪些儀器（位址一律遮掉）。
- Fridge log：在哪、最新的樣品溫度是幾分鐘前。

報告裡的儀器位址（GPIB、ASRL、IP…）一律換成「<位址>」，可以直接貼給 Claude。
"""
from __future__ import annotations

import datetime as dt
import json
import ntpath
import os
import re
import sys
import time

from . import fridgelog as FL

SKIP_DIRS = {"windows", "program files", "program files (x86)", "programdata", "appdata", "$recycle.bin",
             "system volume information", "node_modules", "__pycache__", "anaconda3", "miniconda3", ".git",
             ".ipynb_checkpoints", "site-packages", "recovery", "perflogs", "steamlibrary"}
MAX_DIRS = 20000            # 最多走幾個資料夾（D 槽很大也不會掃很久）
MAX_SECONDS = 25.0
MAX_DEPTH = 7
NB_MAX_BYTES = 60 * 1024 * 1024

_ADDR = re.compile(r"(GPIB\d*::\d+(::\d+)?(::INSTR)?|ASRL\d+::INSTR|ASRL\d+|TCPIP\d*::[^'\"\s,)]+|USB\d*::[^'\"\s,)]+|"
                   r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b|COM\d+)", re.I)


def redact(text):
    return _ADDR.sub("<位址>", str(text))


# ---------------------------------------------------------------- Python 環境
def _version(dist):
    try:
        from importlib import metadata
        return metadata.version(dist)
    except Exception:
        return None


def python_env():
    try:
        import importlib.util
        tk_ok = importlib.util.find_spec("tkinter") is not None
    except Exception:
        tk_ok = False
    return {
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "conda_env": os.environ.get("CONDA_DEFAULT_ENV") or os.path.basename(sys.prefix),
        "tkinter": tk_ok,
        "packages": {d: _version(d) for d in ("qcodes", "qcodes_contrib_drivers", "qcodes-contrib-drivers", "pyvisa",
                                               "numpy", "matplotlib")},
    }


# ---------------------------------------------------------------- 找檔案
def default_roots():
    if os.name != "nt":
        return [os.path.expanduser("~")]
    home = os.path.expanduser("~")
    roots = []
    for r in ("D:\\", "C:\\qcodes", os.path.join(home, "Desktop"), os.path.join(home, "Documents"), "E:\\"):
        if os.path.isdir(r) and r not in roots:
            roots.append(r)
    return roots


def scan(roots=None, max_dirs=MAX_DIRS, max_seconds=MAX_SECONDS, max_depth=MAX_DEPTH):
    """走一遍資料夾，收集：量測 notebook、init_fridge.py、init_database.py、fridge_specific、drivers、C:\\qcodes。"""
    t0 = time.time()
    found = {"notebooks": [], "init_fridge": [], "init_database": [], "fridge_specific": [], "drivers": [],
             "dirs_seen": 0, "truncated": False}
    for root in (roots if roots is not None else default_roots()):
        base = root.rstrip("\\/").count(os.sep)
        for d, dirs, files in os.walk(root):
            found["dirs_seen"] += 1
            if found["dirs_seen"] > max_dirs or time.time() - t0 > max_seconds:
                found["truncated"] = True
                break
            depth = d.rstrip("\\/").count(os.sep) - base
            dirs[:] = [x for x in dirs if x.lower() not in SKIP_DIRS and not x.startswith((".", "$"))]
            if depth >= max_depth:
                dirs[:] = []
            low = {x.lower(): x for x in dirs}
            if "fridge_specific" in low:
                found["fridge_specific"].append(os.path.join(d, low["fridge_specific"]))
            if "drivers" in low:
                found["drivers"].append(os.path.join(d, low["drivers"]))
            for f in files:
                fl = f.lower()
                p = os.path.join(d, f)
                if fl == "init_fridge.py":
                    found["init_fridge"].append(p)
                elif fl == "init_database.py":
                    found["init_database"].append(p)
                elif fl.endswith(".ipynb") and "checkpoint" not in fl:
                    try:
                        if os.path.getsize(p) > NB_MAX_BYTES:
                            continue
                        with open(p, "rb") as fh:
                            if b"init_fridge" not in fh.read():
                                continue
                        found["notebooks"].append(p)
                    except OSError:
                        continue
        if found["truncated"]:
            break
    found["notebooks"].sort(key=lambda p: _mtime(p), reverse=True)
    return found


def _mtime(p):
    try:
        return os.path.getmtime(p)
    except OSError:
        return 0.0


# ---------------------------------------------------------------- 讀 notebook（只當文字）
def nb_cells(path):
    """[(第幾格（從 0 算，含 markdown 格，和 Jupyter 裡看到的順序一樣）, 程式碼)]，只有程式格。"""
    with open(path, encoding="utf-8") as f:
        nb = json.load(f)
    return [(i, "".join(c.get("source") or [])) for i, c in enumerate(nb.get("cells", [])) if c.get("cell_type") == "code"]


def _is_win(p):
    return os.name == "nt" or "\\" in str(p) or bool(re.match(r"^[A-Za-z]:", str(p)))


def _wjoin(base, rel):
    """照 notebook 的寫法接路徑：Windows 路徑用 Windows 的規則（`..` 到磁碟根目錄就停在根目錄，在 Linux 測試也一樣）。"""
    rel = rel.strip().strip("'\"")
    if _is_win(base):
        rel = rel.replace("/", "\\")
        return ntpath.normpath(rel if ntpath.isabs(rel) else ntpath.join(base, rel))
    import posixpath
    rel = rel.replace("\\", "/")
    return posixpath.normpath(rel if rel.startswith("/") else posixpath.join(base, rel))


def _dirname(p):
    return ntpath.dirname(p.rstrip("\\")) if _is_win(p) else os.path.dirname(p.rstrip("/"))


def _child(base, name):
    return ntpath.join(base, name) if _is_win(base) else os.path.join(base, name)


def _exists(p):
    if os.name != "nt" and _is_win(p):
        return False                   # Linux 上測試 Windows 路徑：一律當作不存在
    return os.path.exists(p)


_RUN_FRIDGE = re.compile(r"%run\s+(\S*init_fridge\.py)\s*(\S*)")
_RUN_DB = re.compile(r"%run\s+(\S*init_database\.py)")
_FRIDGE_NAME = re.compile(r"""fridge_name\s*=\s*['"](\w+)['"]""")


def resolve_notebook(path, read=open):
    """照 notebook 推出實際用的檔：{"cwd", "fridge", "init_fridge", "init_fridge_exists", "init_fridge_file",
    "init_file_exists", "drivers", "drivers_exists", "db_dir", "db_dir_exists", "wafer", "sample", "problems"}。"""
    cwd = _dirname(path)
    out = {"notebook": path, "cwd": cwd, "problems": []}
    try:
        cells = nb_cells(path)
    except Exception as e:
        out["problems"].append(f"讀不了 notebook：{type(e).__name__}")
        return out
    # 只看沒有被註解掉的行（notebook 常留著舊的 # %run ..\code\qcodes\init_fridge.py）
    text = "\n".join(ln for _i, src in cells for ln in src.splitlines() if not ln.lstrip().startswith("#"))
    m = _FRIDGE_NAME.search(text)
    out["fridge"] = m.group(1) if m else None
    m = _RUN_FRIDGE.search(text)
    if m:
        out["init_fridge"] = _wjoin(cwd, m.group(1))
        out["init_fridge_exists"] = _exists(out["init_fridge"])
        if out["init_fridge_exists"]:
            try:
                with read(out["init_fridge"], encoding="utf-8", errors="replace") as f:
                    src = f.read()
                want = out.get("fridge") or "BF1"
                live_src = "\n".join(ln for ln in src.splitlines() if not ln.lstrip().startswith("#"))
                mm = re.search(r"""open\(\s*[rRuU]?['"]([^'"]*init_%s\.py)['"]""" % re.escape(want), live_src)
                if mm:
                    out["init_file"] = _wjoin(cwd, mm.group(1))       # exec(open(...)) 是相對於 notebook 的資料夾
                    out["init_file_exists"] = _exists(out["init_file"])
                else:
                    out["problems"].append(f"init_fridge.py 裡找不到 {want} 的 init 檔")
            except OSError as e:
                out["problems"].append(f"讀不了 init_fridge.py：{e}")
        else:
            out["problems"].append("notebook 用的 init_fridge.py 不在推算出來的位置")
    else:
        out["problems"].append("notebook 裡沒有 %run …init_fridge.py")
    parent = _dirname(cwd)
    out["drivers"] = _child(parent, "drivers")
    out["drivers_exists"] = _exists(out["drivers"])
    parts = [p for p in re.split(r"[\\/]", cwd) if p]
    mdb = _RUN_DB.search(text)
    rule = "old"
    if mdb:
        out["init_database"] = _wjoin(cwd, mdb.group(1))
        out["init_database_exists"] = _exists(out["init_database"])
        if out["init_database_exists"]:
            try:
                with read(out["init_database"], encoding="utf-8", errors="replace") as f:
                    dsrc = f.read()
                if re.search(r"sample_name\s*=\s*dirpath\.split\([^)]*\)\[-1\]", dsrc):
                    rule = "folder"
            except OSError:
                pass
    else:
        out["problems"].append("notebook 裡沒有 %run …init_database.py")
    out["db_rule"] = rule
    if rule == "folder" and parts:
        # D 槽的 init_database.py（2026-12-21 看到的）：資料庫就在 notebook 的資料夾，檔名「資料夾名稱_日期_NN.db」
        out["sample"], out["wafer"] = parts[-1], None
        out["db_dir"] = cwd
        out["db_dir_exists"] = _exists(cwd)
        out["db_name"] = f"{parts[-1]}_<日期>_NN.db"
    elif len(parts) >= 3:
        out["sample"], out["wafer"] = parts[-2], parts[-3]          # C:\qcodes 的舊版：上一層的 data\、wafer_樣品_日期
        out["db_dir"] = _child(parent, "data")
        out["db_dir_exists"] = _exists(out["db_dir"])
        out["db_name"] = f"{parts[-3]}_{parts[-2]}_<日期>_NN.db"
    else:
        out["problems"].append("notebook 的資料夾太淺：init_database.py 拿不到 wafer／樣品名稱")
    return out


# ---------------------------------------------------------------- notebook 用過的數值（只當參考）
_NUM = r"(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)"


def _f(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def reference_values(cells):
    """notebook 用過的數值（給使用者填安全數值時參考，不會自動當成上限）。"""
    ref = {"gate_max": {}, "gate_jumps": [], "gate_loop_rate": {}, "ramp_rate": {}, "field_max": {},
           "compliance": {}, "ivvi": {}, "ranges": {}}

    def bump(d, k, v):
        if v is not None and (k not in d or abs(v) > abs(d[k])):
            d[k] = abs(v)
    for k, item in enumerate(cells):
        ci, src = item if isinstance(item, tuple) else (k, item)
        live = "\n".join(ln.split("#", 1)[0] for ln in src.splitlines())
        looped = set(re.findall(r"for\s+\w+\s+in\s+range\([^)]*\)\s*:\s*\n\s*(appl_\w+)\(", live))
        for name, a, b in re.findall(r"do[12]d\w*\(\s*(appl_\w+)\s*,\s*" + _NUM + r"\s*,\s*" + _NUM, live):
            if name not in ("appl_current", "appl_voltage"):
                bump(ref["gate_max"], name, max(abs(_f(a)), abs(_f(b))))
        for name, a, b in re.findall(r"do2d\w*\([^)]*?,\s*(appl_\w+)\s*,\s*" + _NUM + r"\s*,\s*" + _NUM, live):
            if name not in ("appl_current", "appl_voltage"):
                bump(ref["gate_max"], name, max(abs(_f(a)), abs(_f(b))))
        for name, v in re.findall(r"\b(appl_(?:BG|TG)\w*)\(\s*" + _NUM + r"\s*\)", live):
            val = _f(v)
            bump(ref["gate_max"], name, val)
            if val is not None and abs(val) >= 10 and name not in looped:   # 同一格有 for 迴圈慢慢升的不算
                ref["gate_jumps"].append({"cell": ci, "param": name, "value": val})
        for n, name, a, sign in re.findall(r"for\s+i\s+in\s+range\((\d+)\)\s*:\s*\n\s*(appl_\w+)\(\s*" + _NUM +
                                           r"\s*([+-])\s*i\s*\)", live):
            if name not in ("appl_current", "appl_voltage"):
                end = _f(a) + (int(n) - 1) * (1 if sign == "+" else -1)       # for 迴圈走到的地方也算用過
                bump(ref["gate_max"], name, max(abs(_f(a)), abs(end)))
        loop = re.search(r"for\s+i\s+in\s+range\((\d+)\)\s*:\s*\n\s*(appl_\w+)\([^)]*\bi\b[^)]*\)\s*\n\s*sleep\(" + _NUM + r"\)",
                         live)
        if loop:
            rate = 1.0 / _f(loop.group(3)) if _f(loop.group(3)) else None
            if rate:
                ref["gate_loop_rate"][loop.group(2)] = rate
        for mag, v in re.findall(r"\b(magnet_\w+)\.ramp_rate\(\s*" + _NUM + r"\s*\)", live):
            ref["ramp_rate"].setdefault(mag, [])
            if _f(v) not in ref["ramp_rate"][mag]:
                ref["ramp_rate"][mag].append(_f(v))
        for mag, a, b in re.findall(r"(magnet_\w+)\.field\s*,\s*" + _NUM + r"\s*,\s*" + _NUM, live):
            bump(ref["field_max"], mag, max(abs(_f(a)), abs(_f(b))))
        for inst, v in re.findall(r"\b(\w+)\.compliance[iv]\(\s*" + _NUM + r"\s*\)", live):
            ref["compliance"].setdefault(inst, [])
            if _f(v) not in ref["compliance"][inst]:
                ref["compliance"][inst].append(_f(v))
        for dac, key, v in re.findall(r"ivvi\.(dac\d+)\.(step|inter_delay)\s*=\s*" + _NUM, live):
            ref["ivvi"].setdefault(dac, {})[key] = _f(v)
        for rng, v in re.findall(r"\b(\w*range|Gain_\w+)\.set\(\s*" + _NUM + r"\s*\)", live, flags=re.I):
            ref["ranges"].setdefault(rng, [])
            if _f(v) not in ref["ranges"][rng]:
                ref["ranges"][rng].append(_f(v))
    for k in ("gate_jumps",):
        seen, uniq = set(), []
        for j in ref[k]:
            key = (j["param"], j["value"])
            if key not in seen:
                seen.add(key)
                uniq.append(j)
        ref[k] = uniq[:12]
    return ref


# ---------------------------------------------------------------- init 檔
def init_instruments(path):
    from . import initimport as II
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            found = II.parse(f.read())
    except OSError:
        return None
    return {k: {"driver": d.get("driver"), "enabled": bool(d.get("enabled"))} for k, d in found.items()}


def fridge_specific_files(folder):
    out = []
    try:
        for f in sorted(os.listdir(folder)):
            if f.lower().startswith("init_") and f.lower().endswith(".py"):
                p = os.path.join(folder, f)
                out.append({"name": f, "mtime": _mtime(p)})
    except OSError:
        pass
    return out


# ---------------------------------------------------------------- 防毒軟體的沙箱
SANDBOX_MARKS = ("norton sandbox", "\\sandbox\\", "/sandbox/")


def sandbox_paths(found):
    """掃到的路徑裡，在防毒沙箱（例如 D:\\Norton sandbox\\…）裡面的。
    沙箱裡的程式（例如 Jupyter）寫的檔會被轉存到沙箱資料夾，在檔案總管的「真的」位置看不到。"""
    out = []
    for key in ("notebooks", "init_fridge", "init_database", "fridge_specific", "drivers"):
        for p in found.get(key) or []:
            if any(m in str(p).lower() for m in SANDBOX_MARKS) and p not in out:
                out.append(p)
    return out


def sandbox_real_path(p):
    """`D:\\Norton sandbox\\<使用者代碼>\\r19\\jupyter.exe_{…}\\D\\data\\x` → `D:\\data\\x`（沙箱裡的程式以為自己寫在哪）。"""
    m = re.search(r"\\[^\\]+\.exe_\{[^}]*\}\\([A-Za-z])\\(.*)$", str(p))
    return f"{m.group(1).upper()}:\\{m.group(2)}" if m else None


# ---------------------------------------------------------------- 全部
def collect(roots=None, cfg=None, now=None):
    t0 = time.time()
    rep = {"created": (now or dt.datetime.now()).strftime("%Y-%m-%d %H:%M"), "computer": os.environ.get("COMPUTERNAME", ""),
           "env": python_env()}
    found = scan(roots)
    rep["found"] = {k: v for k, v in found.items() if k != "notebooks"}
    rep["sandbox"] = sandbox_paths(found)
    rep["notebooks"] = []
    for nb in found["notebooks"][:5]:
        info = resolve_notebook(nb)
        info["mtime"] = dt.datetime.fromtimestamp(_mtime(nb)).strftime("%Y-%m-%d %H:%M")
        try:
            info["reference"] = reference_values(nb_cells(nb))
        except Exception:
            info["reference"] = None
        rep["notebooks"].append(info)
    init_file = None
    for nb in rep["notebooks"]:
        if nb.get("init_file_exists"):
            init_file = nb["init_file"]
            break
    rep["init_file"] = init_file
    rep["init_instruments"] = init_instruments(init_file) if init_file else None
    rep["fridge_specific_files"] = {p: fridge_specific_files(p) for p in found["fridge_specific"][:4]}
    root = FL.find_dir(cfg)
    rep["fridge_log"] = {"dir": root}
    if root:
        for ch in ("CH9", "CH6"):
            got = FL.latest(root, ch, now=now)
            rep["fridge_log"][ch] = None if got is None else {
                "value": got["value"], "time": got["time"].strftime("%Y-%m-%d %H:%M:%S"), "age_s": round(got["age_s"]),
                "stale": got["stale"]}
    rep["seconds"] = round(time.time() - t0, 1)
    return rep


def _fmt_list(v):
    return "、".join(f"{x:g}" for x in v) if v else "—"


def to_text(rep):
    """給人看、可以直接貼給 Claude 的報告（位址都遮掉）。"""
    L = []
    add = L.append
    env = rep.get("env") or {}
    pk = env.get("packages") or {}
    add(f"量測電腦檢查報告　{rep.get('created', '')}　電腦：{rep.get('computer') or '—'}（花了 {rep.get('seconds', 0)} 秒）")
    add("")
    sb = rep.get("sandbox") or []
    if sb:
        add("【⚠ 重要】有檔案在防毒軟體的沙箱裡（Norton sandbox）")
        add("  沙箱裡的程式（例如 Jupyter）寫的檔，實際存在沙箱資料夾，在檔案總管的「真的」位置看不到；")
        add("  沙箱被清空（或重灌防毒）時可能會不見。請確認量測資料（.db）在真的 D 槽也有一份。")
        for p in sb[:8]:
            real = sandbox_real_path(p)
            add(f"  ・{p}" + (f"\n      （在沙箱裡的程式看來是 {real}）" if real else ""))
        add("")
    add("【1】Python／qcodes 環境")
    add(f"  Python {env.get('python')}　環境：{env.get('conda_env')}　tkinter：{'有' if env.get('tkinter') else '沒有'}")
    add(f"  python.exe：{env.get('executable')}")
    qc = pk.get("qcodes")
    contrib = pk.get("qcodes_contrib_drivers") or pk.get("qcodes-contrib-drivers")
    add(f"  qcodes {qc or '✗ 沒有'}　qcodes_contrib_drivers {contrib or '✗ 沒有'}　pyvisa {pk.get('pyvisa') or '—'}　"
        f"numpy {pk.get('numpy') or '—'}")
    if not qc:
        add("  ⚠ 這個 Python 沒有 qcodes：量測要用 qcodes 的環境跑（量測電腦檢查.bat 會先找名字是 qcodes 的 conda 環境）")
    add("")
    add("【2】量測 notebook 和它實際用的檔")
    nbs = rep.get("notebooks") or []
    if not nbs:
        add("  ✗ 找不到內容有 init_fridge 的 notebook" + ("（掃到一半就停了，資料夾太多）" if (rep.get("found") or {}).get("truncated") else ""))
    for k, nb in enumerate(nbs):
        add(f"  {'★' if k == 0 else '・'} {nb['notebook']}（最後修改 {nb.get('mtime')}）")
        if k > 0:
            continue
        add(f"      notebook 的資料夾：{nb.get('cwd')}")
        add(f"      冷凍機：{nb.get('fridge') or '—'}")
        for key, lab in (("init_fridge", "init_fridge.py"), ("init_file", "init 檔"), ("drivers", "drivers"),
                         ("db_dir", "資料庫資料夾")):
            if nb.get(key):
                ok = nb.get(key + "_exists")
                add(f"      {'✓' if ok else '✗'} {lab}：{nb[key]}")
        if nb.get("init_database"):
            add(f"      {'✓' if nb.get('init_database_exists') else '✗'} init_database.py：{nb['init_database']}")
        if nb.get("db_name"):
            add(f"      資料庫：{nb.get('db_dir')}\\{nb['db_name']}"
                + ("（D 槽版：就在 notebook 的資料夾）" if nb.get("db_rule") == "folder" else "（C:\\qcodes 舊版的規則）"))
        if nb.get("wafer"):
            add(f"      wafer／樣品（照資料夾）：{nb['wafer']} ／ {nb['sample']}")
        for p in nb.get("problems") or []:
            add(f"      ⚠ {p}")
    add("")
    add("【3】現在用的 init 檔有哪些儀器（位址遮掉）")
    insts = rep.get("init_instruments")
    if insts is None:
        add("  ✗ 沒有找到（看上面【2】的 init 檔）")
    else:
        add(f"  {rep.get('init_file')}")
        for name, d in insts.items():
            add(f"    {'✓' if d['enabled'] else '·（註解掉）'} {name}：{d['driver']}")
    fs = rep.get("fridge_specific_files") or {}
    for folder, files in fs.items():
        add(f"  fridge_specific：{folder}　" + "、".join(f["name"] for f in files))
    add("")
    add("【4】notebook 用過的數值（填安全數值時參考，不會自動變成上限）")
    ref = (nbs[0].get("reference") if nbs else None) or {}
    if not ref:
        add("  —")
    else:
        gm = ref.get("gate_max") or {}
        add("  閘極用到最大：" + ("、".join(f"{k} {v:g} V" for k, v in sorted(gm.items())) or "—"))
        lr = ref.get("gate_loop_rate") or {}
        add("  手動升降（for 迴圈＋sleep）：" + ("、".join(f"{k} 約 {v:g} V/s" for k, v in sorted(lr.items())) or "—"))
        for j in ref.get("gate_jumps") or []:
            add(f"  ⚠ 第 {j['cell'] + 1} 格：{j['param']}({j['value']:g}) 一次直接設到 {j['value']:g} V（之後軟體會慢慢升、跳太大先問）")
        add("  磁鐵 ramp_rate：" + ("、".join(f"{k} {_fmt_list(v)}" for k, v in sorted((ref.get('ramp_rate') or {}).items())) or "—")
            + "（單位要看控制器設定，見【6】）")
        add("  磁場掃到最大：" + ("、".join(f"{k} {v:g} T" for k, v in sorted((ref.get('field_max') or {}).items())) or "—"))
        add("  compliance：" + ("、".join(f"{k} {_fmt_list(v)} A" for k, v in sorted((ref.get('compliance') or {}).items())) or "—"))
        add("  IVVI：" + ("、".join(f"{d} step {v.get('step', '—')} inter_delay {v.get('inter_delay', '—')}"
                                   for d, v in sorted((ref.get('ivvi') or {}).items())) or "—"))
        add("  range／gain 用過：" + ("、".join(f"{k} {_fmt_list(v)}" for k, v in sorted((ref.get('ranges') or {}).items())) or "—"))
    add("")
    add("【5】溫度紀錄（Fridge log）")
    fl = rep.get("fridge_log") or {}
    if not fl.get("dir"):
        add("  ✗ 找不到：預設在 使用者資料夾\\SynologyDrive\\02 Data\\Fridge log")
    else:
        add(f"  ✓ {fl['dir']}")
        for ch in ("CH9", "CH6"):
            got = fl.get(ch)
            name = FL.CHANNELS[ch]
            if got is None:
                add(f"    ✗ {name}（{ch}）：讀不到今天的紀錄（Synology 還沒同步，或冷凍機軟體沒在記）")
            else:
                add(f"    {'⚠' if got['stale'] else '✓'} {name}（{ch}）：{FL.fmt_temp(got['value'])}，{got['time']}"
                    f"（{FL.fmt_age(got['age_s'])}）")
    add("")
    add("【6】要你自己查的（程式不會連儀器，所以讀不到）")
    add("  在已經初始化好、而且現在沒有在量的 notebook 裡跑 MAGNET_CHECK（控制台「還缺什麼」可以複製），把結果貼給 Claude。")
    add("  安全數值：上面【4】是以前用過的值，最後要你（或老師、學長姐）決定。")
    return redact("\n".join(L))


MAGNET_CHECK = """for m in (magnet_x, magnet_y, magnet_z):
    for p in ('ramp_rate', 'ramp_rate_units', 'field_units', 'current_limit', 'field_ramp_limit', 'current_ramp_limit'):
        try:
            print(m.name, p, getattr(m, p)())
        except Exception as e:
            print(m.name, p, '讀不到', type(e).__name__)
"""


LAST_REPORT = "last_check.txt"          # v2.89.0：上一次的報告（位址遮掉），控制台「🤖 複製給 Claude」用


def save_last(text):
    try:
        from . import paths as P
        with open(P.path(LAST_REPORT), "w", encoding="utf-8") as f:
            f.write(redact(text))
    except OSError:
        pass


def copy_to_clipboard(text):
    """Windows：用 clip 放進剪貼簿（UTF-16，中文不會變亂碼）。其他系統不做。回傳有沒有成功。"""
    if os.name != "nt":
        return False
    import subprocess
    try:
        subprocess.run(["clip"], input=text.encode("utf-16-le"), check=True, timeout=10,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def report_path(folder=None):
    folder = folder or os.path.join(os.path.expanduser("~"), "Desktop")
    if not os.path.isdir(folder):                    # 沒有桌面：放在量測的使用者資料夾（不放程式資料夾，免得被加進 git）
        from . import paths as P
        folder = P.user_dir()
    return os.path.join(folder, f"量測電腦檢查報告_{time.strftime('%Y%m%d_%H%M')}.txt")


def write_report(rep, path=None):
    path = path or report_path()
    with open(path, "w", encoding="utf-8") as f:
        f.write(to_text(rep))
    return path


def main(argv=None, roots=None):
    """`python -m lta measure check`：掃描、存報告（桌面），印出來；Windows 用記事本打開。"""
    print("正在檢查這台電腦（只讀，不連儀器）……最多約半分鐘")
    from . import auth as A
    from . import config as C
    from . import needs as N
    try:
        cfg = C.load()
    except (C.ConfigError, ValueError, OSError):
        cfg = dict(C.EMPTY)
    rep = collect(roots, cfg=cfg)
    text = "【還缺什麼】\n" + N.to_text(N.items(cfg, A.is_authorized(), rep)) + "\n\n" + to_text(rep)
    path = path_out = report_path()
    with open(path_out, "w", encoding="utf-8") as f:
        f.write(redact(text))
    save_last(text)
    print(redact(text))
    print()
    print("報告存在：", path)
    if not os.environ.get("LTM_NO_OPEN") and copy_to_clipboard(redact(text)):
        print("✓ 已經複製到剪貼簿（位址已遮掉）：直接貼給 Claude 就好。")
    else:
        print("把這個檔（或上面的文字）傳給 Claude 就好。")
    if os.name == "nt" and not os.environ.get("LTM_NO_OPEN"):
        try:
            os.startfile(path)            # noqa: S606 — 只是用記事本打開報告
        except OSError:
            pass
    return 0
