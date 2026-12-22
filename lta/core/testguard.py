"""測試防護：測試只能碰暫存資料夾裡的東西（1.13.0 新增；從 Yeep Hub v0.23.1 的 tests/__init__.py 搬來，各軟體共用）。

為什麼：測試在使用者電腦上也會跑（收更新時），那台電腦有真的開發資料夾（D:\\LowTempAnalysis、D:\\pennyworth…）。
測試不小心讀到真的收更新紀錄、真的設定，結果就跟著那台電腦最近做了什麼變；在雲端那些資料夾不存在、測試會過，
所以要「碰到暫存以外的就直接失敗」，在雲端也抓得到（Yeep Hub v0.23.0 就是這樣在使用者電腦 5 個沒過）。

  inside_temp(path, roots=None)            path 在不在暫存資料夾裡（系統暫存、roots、環境變數 YEEP_TEST_ROOTS）
  only_temp(fn, what="", hint="")          包一個「第一個參數是路徑」的函式：暫存以外 → AssertionError
  quiet_outside_temp(fn, default=None)     包一個函式：暫存以外不叫原本的、直接回 default（當成「那裡沒有」，和雲端一樣）
  only_temp_result(fn, what="", hint="")   包一個「回傳路徑」的函式（沒有路徑參數的，例如 identity.folder()）：回傳的不在暫存裡 → AssertionError
  guard(obj, name, mode="raise", …)        把 obj.name 換成包過的；回傳「換回來」的函式；包過的不會再包一次（check="result" 看回傳值）
  guard_receivemark(module, hint="")       收更新紀錄（receivemark 的 path、_hub_mark_path）只能在暫存裡；回傳「換回來」的函式
  guard_shared_data(identity=, sampletags=, telegram=)   1.14.0：所有軟體共用的資料（identity.json、sample_tags.json、telegram.json 和排隊的訊息）
                                           只能在暫存裡——測試要先把 LOCALAPPDATA／YEEP_DATA／YEEP_TELEGRAM 那種環境變數指到暫存
  allowed(*roots)                          with 區塊：這幾個資料夾暫時也算（測試真的要用別的位置時）

怎麼接（放在測試最早會跑到的地方：tests/__init__.py、conftest.py、自我測試的開頭）：
    from <軟體>.yeep_core import receivemark, testguard
    testguard.guard_receivemark(receivemark, hint="收更新的測試請把 root 指到 tmp_path")
pytest 用了 --basetemp 指到別的磁碟時，把那個位置放進 YEEP_TEST_ROOTS（用 os.pathsep 分開），或呼叫時給 roots=。

只在測試裡用：正式執行的程式不要 import 這個模組。
依賴：只用標準函式庫（os、tempfile、contextlib）；能在 Python 3.9 跑。
"""
from __future__ import annotations

import contextlib
import os
import tempfile

ENV_ROOTS = "YEEP_TEST_ROOTS"
_MARK = "_yeep_testguard"
_extra = []                     # allowed() 暫時加的


def _real(p):
    return os.path.normcase(os.path.realpath(os.fspath(p)))


def temp_roots(roots=None):
    """算「暫存」的資料夾：系統暫存、roots、YEEP_TEST_ROOTS、allowed() 加的。"""
    out = [tempfile.gettempdir()]
    out += [r for r in (roots or []) if r]
    out += [r for r in os.environ.get(ENV_ROOTS, "").split(os.pathsep) if r.strip()]
    out += list(_extra)
    return [_real(r) for r in out]


def inside_temp(path, roots=None):
    if not path:
        return False
    try:
        real = _real(path)
    except (TypeError, ValueError):
        return False
    for root in temp_roots(roots):
        try:
            if os.path.commonpath([real, root]) == root:
                return True
        except ValueError:          # Windows：不同磁碟（D:\ 對 C:\）
            continue
    return False


def _path_arg(args, kwargs, arg):
    if isinstance(arg, int):
        return args[arg] if len(args) > arg else None
    return kwargs.get(arg)


def only_temp(fn, what="", hint="", arg=0, roots=None):
    """fn 的第 arg 個參數（或叫 arg 的關鍵字參數）是路徑：不在暫存裡 → AssertionError。"""
    label = what or getattr(fn, "__name__", "函式")

    def guarded(*args, **kwargs):
        p = _path_arg(args, kwargs, arg)
        if not inside_temp(p, roots):
            raise AssertionError(f"測試碰到暫存資料夾以外的東西（{label}）：{p}" + (f"（{hint}）" if hint else ""))
        return fn(*args, **kwargs)
    guarded.__name__ = getattr(fn, "__name__", "guarded")
    guarded.__doc__ = getattr(fn, "__doc__", None)
    setattr(guarded, _MARK, fn)
    return guarded


def quiet_outside_temp(fn, default=None, arg=0, roots=None):
    """fn 的路徑參數不在暫存裡 → 不叫 fn、回 default（當成那裡什麼都沒有，和雲端一樣）。"""
    def guarded(*args, **kwargs):
        if not inside_temp(_path_arg(args, kwargs, arg), roots):
            return default
        return fn(*args, **kwargs)
    guarded.__name__ = getattr(fn, "__name__", "guarded")
    guarded.__doc__ = getattr(fn, "__doc__", None)
    setattr(guarded, _MARK, fn)
    return guarded


def only_temp_result(fn, what="", hint="", roots=None):
    """fn 回傳一個路徑（自己從環境變數算出來的那種）：回傳的不在暫存裡 → AssertionError（1.14.0）。"""
    label = what or getattr(fn, "__name__", "函式")

    def guarded(*args, **kwargs):
        p = fn(*args, **kwargs)
        if not inside_temp(p, roots):
            raise AssertionError(f"測試碰到暫存資料夾以外的東西（{label}）：{p}" + (f"（{hint}）" if hint else ""))
        return p
    guarded.__name__ = getattr(fn, "__name__", "guarded")
    guarded.__doc__ = getattr(fn, "__doc__", None)
    setattr(guarded, _MARK, fn)
    return guarded


def original(fn):
    """包過的函式原本的樣子（沒包過就是它自己）。"""
    return getattr(fn, _MARK, fn)


def guard(obj, name, mode="raise", what="", hint="", default=None, arg=0, roots=None, check="arg"):
    """把 obj.name 換成只認暫存的版本。mode："raise"（碰到就失敗）或 "quiet"（回 default）。
    check："arg"（看路徑參數）或 "result"（看回傳的路徑，只能配 raise；1.14.0）。
    已經包過就不再包。回傳一個函式，呼叫它就換回原本的。"""
    if mode not in ("raise", "quiet"):
        raise ValueError("mode 只能是 raise 或 quiet")
    if check not in ("arg", "result") or (check == "result" and mode != "raise"):
        raise ValueError("check 只能是 arg 或 result；result 只能配 mode=raise")
    cur = getattr(obj, name)
    if getattr(cur, _MARK, None) is None:
        label = what or f"{getattr(obj, '__name__', type(obj).__name__)}.{name}"
        if check == "result":
            new = only_temp_result(cur, label, hint, roots)
        else:
            new = (only_temp(cur, label, hint, arg, roots) if mode == "raise"
                   else quiet_outside_temp(cur, default, arg, roots))
        setattr(obj, name, new)

    def undo():
        now = getattr(obj, name)
        if getattr(now, _MARK, None) is not None:
            setattr(obj, name, original(now))
    return undo


def guard_receivemark(module, hint="", roots=None):
    """收更新紀錄只能讀寫暫存資料夾裡的。module 是那個軟體複製來的 receivemark（每個軟體各有一份，所以要自己傳進來）。"""
    undos = [guard(module, n, what=f"收更新紀錄 receivemark.{n}", hint=hint, roots=roots)
             for n in ("path", "_hub_mark_path") if hasattr(module, n)]

    def undo():
        for u in undos:
            u()
    return undo


def guard_shared_data(identity=None, sampletags=None, telegram=None, hint="", roots=None):
    """所有軟體共用的資料只能在暫存裡（1.14.0）。傳那個軟體自己複製的模組（沒有用到的不用傳）：
    identity → identity.json（和旁邊的設定）、sampletags → sample_tags.json、telegram → telegram.json 和排隊還沒傳的訊息。
    這些模組的位置是從環境變數算的，所以測試要先把環境變數指到暫存（LOCALAPPDATA；sampletags 另有 YEEP_DATA、
    telegram 另有它自己的 ENV），不然一叫到就失敗。回傳「換回來」的函式。"""
    hint = hint or "先把 LOCALAPPDATA（或 YEEP_DATA）指到暫存資料夾"
    undos = []
    for mod, name, what in ((identity, "folder", "共用設定 identity.folder"),
                            (sampletags, "folder", "樣品標籤 sampletags.folder"),
                            (telegram, "path", "Telegram 設定 telegram.path")):
        if mod is not None and hasattr(mod, name):
            undos.append(guard(mod, name, what=what, hint=hint, roots=roots, check="result"))

    def undo():
        for u in undos:
            u()
    return undo


@contextlib.contextmanager
def allowed(*roots):
    """with allowed(資料夾…): 這段裡面那幾個資料夾也算暫存（出來就不算）。"""
    added = [r for r in roots if r]
    _extra.extend(added)
    try:
        yield
    finally:
        for r in added:
            try:
                _extra.remove(r)
            except ValueError:
                pass
