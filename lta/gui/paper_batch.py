"""論文圖板的好幾張圖，一張一張打開、畫好、做一件事（重新匯出、換樣式、拿去拼成一張），做完回到原本那張圖（v2.195.0）。

以前「全部重新匯出」做完會停在最後那一張，那幾個功能的參數、資料處理也留在那時候的樣子。現在：
  · 開始前把這個資料庫的設定存好、記住；中間不寫檔；做完換回來（參數、逐筆設定、資料處理、復原紀錄、選的 run 和功能都一樣）。
  · 每張圖用它自己記的「資料處理」（結果檔的 provenance.steps）；以前存的沒有記 → 用現在的。
"""
from __future__ import annotations

import copy
import json
import os
import time

from ..core import pipeline as PL, tmpfiles as TMP
from ..core.library import RESULT_EXT
from ..core.quiet import swallowed as _swallowed
from . import paperfig as PF, papersheet as PS

IDLE_S = 6.0                                                    # 都沒有在畫了還沒輪到我 → 這張畫不出來


class Hold:
    """記住現在的樣子；back() 換回來。"""

    def __init__(self, app):
        self.app, self.tmp, self.result = app, None, None
        app._save_per_run(wait=True)                             # 沒寫的先寫好：中間換資料庫的話，回來要從檔案讀原本的
        self.db = app.db.path if app.db else None
        self.pipe, self.raw = copy.deepcopy(getattr(app, "_pipeline", None)), app.raw_mode
        self.saved, self.per_run = copy.deepcopy(app.saved_params), copy.deepcopy(app.per_run)
        self.history, self.redo = list(app._history), list(app._redo)
        if app.last_items and app.result is not None:
            from ..core import results as RS
            self.tmp = TMP.mkdtemp("lta_hold_")
            self.result = RS.write(self.tmp, app._result_data({}), "now" + RS.EXT)
        app._save_per_run = lambda wait=None: None               # 中間不寫檔
        app._paper_hold = True                                   # 論文圖視窗開著的話，不要跟著一張一張換
        app.raw_mode = False

    def fresh(self, now=False):
        """每一張開始前：資料處理先回到你現在的；now = 就用現在的，不要換成那張圖記的。"""
        self.app._pipeline = copy.deepcopy(self.pipe)
        self.app._keep_steps = bool(now)

    def back(self, done):
        app = self.app
        app._keep_steps = False
        app.raw_mode = self.raw

        def settings():
            """參數、逐筆設定、資料處理放回原本的（開結果檔會把別的功能共用的參數也寫一份進去）。"""
            if app.db is not None and app.db.path == self.db:
                app.saved_params, app.per_run = copy.deepcopy(self.saved), copy.deepcopy(self.per_run)
                app._pipeline = copy.deepcopy(self.pipe)
                app._apply_saved_params()

        def end():
            app.__dict__.pop("_save_per_run", None)
            settings()
            app._history[:], app._redo[:] = self.history, self.redo
            app._update_undo_buttons()
            app._update_proc_chip()
            app._paper_hold = False
            app._save_per_run()
            if self.tmp:
                TMP.remove(self.tmp)
            done()
        settings()
        if self.result is None:
            return end()
        _open(app, self.result, end, end)


def _open(app, result, ok, bad):
    """打開一個結果檔，畫好 → ok()；打不開、畫不出來 → bad()。只會叫其中一個、一次。"""
    from ..core import openrun as OR
    state = {"over": False, "idle": time.time(), "want": None}

    def finish(fn):
        if state["over"]:
            return
        state["over"] = True
        if getattr(app, "_after_plot_once", None) is mine:
            app._after_plot_once = None
        app.root.after(1, fn)

    def mine():
        w = state["want"]
        got = {int(it.run_id) for it in (app.last_items or [])}
        a = app.current[app.category]
        if w and (getattr(app, "_open_req", None) or not got or not got <= set(w[1]) or w[0] and a.name != w[0]):      # 換資料庫時先自動畫了別張：不是這張，繼續等
            if not state["over"]:
                app._after_plot_once = mine
            return
        finish(ok)

    def watch():
        if state["over"] or getattr(app, "_dead", False):
            return
        if app._compute_job is not None or app._plot_job is not None or getattr(app, "_open_req", None):
            state["idle"] = time.time()
        if time.time() - state["idle"] > IDLE_S:                  # 功能說這組資料畫不出來（不會通知）：不要一直等
            return finish(bad)
        app.root.after(250, watch)
    try:
        info = OR.resolve_full(OR.OpenRequest(result=result), app.settings.get("data_root"))      # 打不開的先擋掉：一張一張做的時候不要跳視窗出來等人按
        if not info or info.get("problem"):
            return finish(bad)
        state["want"] = (info.get("analysis"), [int(r) for r in info["runs"]])
        app._after_plot_once = mine
        info = app.open_result_file(result)
    except Exception:
        _swallowed()
        info = None
    if not info or info.get("problem"):
        return finish(bad)
    app.root.after(250, watch)


def differs(app, entries):
    """這幾張圖記的資料處理，有哪幾張和現在的不一樣 → [名字]（沒有記的不算）。"""
    out = []
    for e in entries:
        got, cat = steps_of(e["result"])
        if got is not None and PL.normalize({"on": True, "steps": got})["steps"] != ([] if app.raw_mode else PL.active_steps(getattr(app, "_pipeline", None), cat)):
            out.append(e["name"])
    return out


def steps_of(result):
    """結果檔記的 (資料處理步驟, 1D／2D)；沒有記 → (None, None)。"""
    try:
        with open(result, encoding="utf-8") as f:
            d = json.load(f)
        return (d.get("provenance") or {}).get("steps"), (d.get("analysis") or {}).get("category")
    except (OSError, ValueError, AttributeError):
        return None, None


def parts(app, folder, cells, kids):
    """拼圖要用的每一格 [(編號, 格)]：照片、圖板上沒有的先放進 kids；其他的 → {圖的名字: [(編號, 格)]}，要打開來畫。"""
    need = {}
    for key, c in cells:
        path = os.path.join(folder, c["image"] or c["name"] + RESULT_EXT)
        if not os.path.isfile(path):
            kids[key] = PS.Blank(c["image"] or c["name"])
        elif c["image"]:
            try:
                kids[key] = PS.Picture(path)
            except Exception:                                     # 不是圖片、壞掉
                _swallowed()
                kids[key] = PS.Blank(c["image"])
        else:
            need.setdefault(c["name"], []).append((key, c))
    return need


def entries_of(folder, names):
    return [{"name": n, "result": os.path.join(folder, n + RESULT_EXT)} for n in names]


def kid_of(app, entry, cell):
    """現在畫面上這張（剛打開的 entry）→ 拼圖的一格。"""
    from . import paper_ui as PU
    base = PU.spec_in(entry["result"]) or PF.spec_of(app.gui_settings.get("paper_style"))
    spec = cell["spec"] or base
    kid = PU.redraw(app, spec["keep"], spec["view"])
    kid.base = base
    return kid


def walk(app, entries, each, done=None, now=False, say="重新匯出"):
    """一張一張：打開 → 畫好 → each(entry)。做完回到原本那張，done(成功的名字, 沒成功的名字)。回傳 (ok, fail) 的即時清單；上一批還沒做完 → None。"""
    if getattr(app, "_paper_hold", False):
        return None
    todo, ok, fail = list(entries), [], []
    hold = Hold(app)

    def end():
        app.status(f"↻ 論文圖板{say}完成：{len(ok)} 張" + (f"，{len(fail)} 張沒成功（{'、'.join(fail)}）" if fail else ""), "ok" if not fail else "warn")
        if done:
            done(ok, fail)

    def nxt():
        if not todo:
            return hold.back(end)
        e = todo.pop(0)
        app.status(f"↻ {say} {e['name']}（還有 {len(todo)} 張）…", "busy")
        hold.fresh(now)

        def good():
            try:
                each(e)
                ok.append(e["name"])
            except Exception:
                _swallowed()
                fail.append(e["name"])
            app.root.after(1, nxt)

        def bad():
            fail.append(e["name"])
            app.root.after(1, nxt)
        if not os.path.isfile(e["result"]):
            return bad()
        _open(app, e["result"], good, bad)
    nxt()
    return ok, fail
