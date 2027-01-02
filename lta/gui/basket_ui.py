"""🧺 簡報籃（v2.82.0，改進清單第 32 項＋使用者 18:40「一次輸出成一份 PowerPoint」）。

看到要的圖按一下「🧺 加入簡報籃」：存一張 PNG（藏起來的曲線、圖例項目都不放）＋ 標題、分析、run、結果卡、改過的參數、
一句備註，還有圖上的線和色圖（v2.200.0，HTML 簡報縮放、看數值用）。最後輸出成 PowerPoint、PDF 或 HTML 簡報（core/slidedeck.py，
三種內容一樣；電腦不用裝 PowerPoint）。籃子放在這台電腦的設定資料夾（user_dir/basket），關掉軟體還在。
"""
from __future__ import annotations
from ..core.quiet import swallowed as _swallowed

import gzip
import json
import os
import shutil
import time

import tkinter as tk
from tkinter import ttk, filedialog

from . import theme as T
from .widgets import Tooltip

MAX_ITEMS = 60
TITLE = "LowTempAnalysis 圖"


def folder():
    from ..core.paths import user_dir
    d = os.environ.get("LTA_BASKET_DIR") or os.path.join(user_dir(), "basket")
    os.makedirs(d, exist_ok=True)
    return d


def _index_path():
    return os.path.join(folder(), "basket.json")


def load():
    try:
        with open(_index_path(), encoding="utf-8") as f:
            items = json.load(f)
        return [x for x in items if isinstance(x, dict) and os.path.isfile(os.path.join(folder(), x.get("png", "")))]
    except (OSError, ValueError):
        return []


def save(items):
    p = _index_path()
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(items[:MAX_ITEMS], f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def _new_name(n):
    """新的圖檔名字。同一秒裡放第二次、換圖：不能和還在的同名（舊的那張會被蓋掉，按「復原」就回不來了）。"""
    base = name = f"fig_{time.strftime('%Y%m%d_%H%M%S')}_{n}"
    k = 1
    while os.path.exists(os.path.join(folder(), name + ".png")):
        k += 1
        name = f"{base}_{k}"
    return name


def _keep_data(name, spec):
    """圖上的線、色圖（HTML 簡報縮放、看數值用）→ 檔名。"""
    data = name + ".json.gz"
    with gzip.open(os.path.join(folder(), data), "wt", encoding="utf-8", compresslevel=5) as f:
        json.dump(spec, f, ensure_ascii=False, separators=(",", ":"))
    return data


def _put(app, items, entry):
    """放進籃子最後面；太多張時最舊的拿掉（圖檔也刪）。"""
    items.append(entry)
    for old in items[:-MAX_ITEMS]:
        _remove_png(old)
    items = items[-MAX_ITEMS:]
    save(items)
    app.status(f"🧺 加進簡報籃（現在 {len(items)} 張）：⬆ 輸出 → 放進別的地方 → 「🧺 簡報籃」排順序、輸出 PowerPoint、PDF 或 HTML", "ok")
    return entry


def _about(app):
    """目前這張圖的 run、溫度、處理、結果卡、改過的參數 → 投影片右邊和小字用的。"""
    last = getattr(app, "last_items", None) or []
    temps, proc = [], None
    try:                                                # v2.122.0：投影片的小字多寫溫度和有沒有處理過
        tk_ = [float(t) for t in (getattr(getattr(it, "info", None), "T_K", None) for it in last) if t is not None and t == t]
        temps = [min(tk_), max(tk_)] if tk_ else []
        proc = "原始" if getattr(app, "raw_mode", False) else " · ".join(app.proc_tags(items=app.last_items))
    except Exception:
        _swallowed()
    return dict(db=os.path.basename(getattr(app.db, "path", "") or ""), runs=[it.run_id for it in last][:40], temps=temps, proc=proc,
                cards=[[str(c[0]), str(c[1])] for c in (getattr(app.result, "cards", None) or [])][:10],
                params=[[str(k), str(v)] for k, v in app.changed_params()][:12], origins=origins(app.result))


def add(app, note=""):
    """目前的圖加進籃子。回傳新的那一項（dict）；沒有圖 → None。"""
    if getattr(app, "result", None) is None:
        app.status("目前沒有圖可以加進簡報籃", "warn")
        return None
    items = load()
    return _put(app, items, _now(app, _new_name(len(items)), note))


def each_groups(app):
    """「每個溫度各一頁」要畫哪幾組 → [(溫度的字, (run, …))]（v2.213.0，使用者 2026-12-31「1-10」）。
    選了兩個溫度以上 → 選的那幾個；JDE、描線頁只選了一個溫度 → 清單裡量過的每個溫度（和參數區上面那一列一樣）。不到兩個溫度 → []。"""
    from . import pairbar as PB
    from ..analysis2d._common import near_T
    from ..core.common import fmt_T
    a = (getattr(app, "current", None) or {}).get(getattr(app, "category", ""))
    infos = app._selected_infos() if a is not None and app.db is not None else []
    if a is not None and a.name in PB.PAGES and infos:
        got = PB.sets(app)
        on = [q for q in got if q[2]]
        use = on if len(on) > 1 else [q for q in got if len(q[1]) > 1 or q[2]]
        return [(fmt_T(t), tuple(ids)) for t, ids, _s in use] if len(use) > 1 else []
    out = []
    for i in sorted((i for i in infos if i.T_K is not None), key=lambda i: i.T_K):
        if not out or not near_T(out[-1][0], i.T_K):
            out.append((i.T_K, []))
        out[-1][1].append(i.run_id)
    return [(fmt_T(t), tuple(ids)) for t, ids in out] if len(out) > 1 else []


def add_each(app, done=None, wait_s=120.0):
    """現在這個功能、現在的設定，每個溫度各畫一次、各一頁放進籃子（v2.213.0：以前五個溫度要按二十幾下）。
    之前放過同一組 → 那一頁換成新的圖，標題、備註、順序留著。畫完回到原本選的那幾筆；中間自己點了別的就停下來。done(幾頁)：放完叫一次。"""
    groups = each_groups(app)
    if not groups:
        app.status("要有兩個以上的溫度：在清單選好幾個溫度（或到二極體效應 JDE、描出隨磁場變的 Ic 那兩頁）", "info")
        return False
    if getattr(app, "_each_job", None) is not None:
        return False
    a, back = app.current[app.category], [i.run_id for i in app._selected_infos()]
    if len(load()) + len(groups) > MAX_ITEMS:                              # 不能為了放進去，把以前的偷偷擠掉
        app.status(f"簡報籃放不下（最多 {MAX_ITEMS} 頁，現在 {len(load())} 頁）：先拿掉一些", "warn")
        return False
    st = dict(k=0, t=time.time(), n=0, was=app.result)
    app._each_job = st

    def end(said, kind="ok"):
        app._each_job = None
        if sorted(i.run_id for i in app._selected_infos()) != sorted(back):
            app.select_run_ids(back)
        app.status(said, kind)
        show_new(app)
        if done is not None:
            done(st["n"])

    def ask():
        T_, ids = groups[st["k"]]
        st.update(t=time.time(), was=app.result)
        app.status(f"🧺 每個溫度各一頁：{st['k'] + 1}／{len(groups)}（{T_}）…", "info")
        if sorted(it.run_id for it in getattr(app, "last_items", None) or []) == sorted(ids):
            st["was"] = None                                               # 現在畫的就是這一組
        else:
            app.select_run_ids(list(ids))
        app.root.after(60, look)

    def look():
        if app._each_job is not st:
            return
        T_, ids = groups[st["k"]]
        if sorted(i.run_id for i in app._selected_infos()) != sorted(ids) or app.current[app.category] is not a:
            app._each_job = None
            app.status(f"🧺 停下來了（放了 {st['n']} 頁）：中間選了別的", "warn")
            return
        busy = getattr(app, "_draw_on", False) or getattr(app, "_compute_job", None) is not None
        if busy or app.result is st["was"] and st["was"] is not None or sorted(it.run_id for it in getattr(app, "last_items", None) or []) != sorted(ids):
            if time.time() - st["t"] > wait_s:
                return end(f"🧺 {T_} 畫不出來，停下來了（放了 {st['n']} 頁）", "warn")
            app.root.after(60, look)
            return
        items = load()
        src = [os.path.basename(getattr(app.db, "path", "") or ""), a.name, *map(str, sorted(ids))]
        at = next((k for k, e in enumerate(items) if e.get("src") == src), None)
        e = dict(_now(app, _new_name(len(items))), title=f"{T_}　{a.title(app.probe)}", named=True, src=src)      # 溫度放前面：清單窄的時候才看得到
        if at is None:
            items.append(e)
        else:
            old = items[at]
            items[at] = dict(e, title=old.get("title", ""), note=old.get("note", ""), side=old.get("side", True))
        save(items)
        st["n"] += 1
        st["k"] += 1
        if st["k"] < len(groups):
            ask()
        else:
            end(f"🧺 每個溫度各一頁：{st['n']} 頁放進簡報籃了（⬆ 輸出 →「🧺 簡報籃」排順序、輸出 PowerPoint、PDF、HTML）")
    ask()
    return True


def add_pages(app, done=None, wait_s=120.0):
    """JDE 的五頁（analysis2d/_pages）各畫一次、各一頁放進籃子（v2.230.0）。放過同一組 → 換成新的圖，標題、備註、順序留著。畫完回到原本那一頁；中間自己點了別的就停。"""
    from ..analysis2d import _pages as PG
    if getattr(app, "_each_job", None) is not None or app.result is None:
        return False
    a, ids, back, todo = app.current[app.category], sorted(i.run_id for i in app._selected_infos()), app.current_param("jde_page"), list(PG.PAGES[1:])
    if len(load()) + len(todo) > MAX_ITEMS:
        app.status(f"簡報籃放不下（最多 {MAX_ITEMS} 頁，現在 {len(load())} 頁）：先拿掉一些", "warn")
        return False
    st = dict(k=0, t=0.0, n=0)
    app._each_job = st

    def end(said, kind="ok"):
        app._each_job = None
        app.set_params({"jde_page": back})
        app.status(said, kind)
        show_new(app)
        if done is not None:
            done(st["n"])

    def ask():
        st["t"] = time.time()
        app.status(f"🧺 五頁放進簡報籃：{st['k'] + 1}／{len(todo)}（{todo[st['k']]}）…", "info")
        if app.current_param("jde_page") != todo[st["k"]]:
            app.set_params({"jde_page": todo[st["k"]]})
        app.root.after(80, look)

    def look():
        if app._each_job is not st:
            return
        page = todo[st["k"]]
        if sorted(i.run_id for i in app._selected_infos()) != ids or app.current[app.category] is not a or app.current_param("jde_page") != page:
            app._each_job = None
            app.status(f"🧺 停下來了（放了 {st['n']} 頁）：中間選了別的", "warn")
            return
        if getattr(app, "_draw_on", False) or getattr(app, "_compute_job", None) is not None or getattr(app.fig, "_lta_page", None) != page:
            if time.time() - st["t"] > wait_s:
                return end(f"🧺 「{page}」畫不出來，停下來了（放了 {st['n']} 頁）", "warn")
            app.root.after(60, look)
            return
        items = load()
        src = [os.path.basename(getattr(app.db, "path", "") or ""), a.name, page, *map(str, ids)]
        at = next((k for k, e in enumerate(items) if e.get("src") == src), None)
        e = dict(_now(app, _new_name(len(items))), title=f"{page}　{a.title(app.probe)}", named=True, src=src)
        if at is None:
            items.append(e)
        else:
            old = items[at]
            items[at] = dict(e, title=old.get("title", ""), note=old.get("note", ""), side=old.get("side", True))
        save(items)
        st["n"] += 1
        st["k"] += 1
        ask() if st["k"] < len(todo) else end(f"🧺 {st['n']} 頁都放進簡報籃了（⬆ 輸出 →「🧺 簡報籃」排順序、輸出 PowerPoint、PDF、HTML）")
    ask()
    return True


def replace(app, k):
    """第 k 頁的圖換成主畫面現在的（v2.204.0，建議 10）：順序、備註、右邊放不放結果、自己打的標題都留著；run、結果、參數換新的。
    那一頁是論文圖視窗加的 → 照同一組樣式重畫。回傳新的那一項；沒有圖 → None。"""
    items = load()
    if getattr(app, "result", None) is None or not 0 <= k < len(items):
        app.status("主畫面沒有圖：先畫一張，再按「換成現在的圖」", "warn")
        return None
    old, name = items[k], _new_name(k)
    if old.get("paper"):
        from . import paper_ui as PU
        items[k] = dict(PU.slide_now(app, old["paper"], old.get("paper_key"), os.path.join(folder(), name + ".png"), lambda spec: _keep_data(name, spec)), **_about(app))
    else:
        items[k] = _now(app, name)
    items[k].update(png=name + ".png", t=time.time(), note=old.get("note", ""), side=old.get("side", True))
    if old.get("named"):
        items[k].update(title=old.get("title", ""), named=True)
    save(items)
    app.status(f"🧺 第 {k + 1} 頁換成現在的圖了：標題、備註、順序不變", "ok")
    return items[k]


def add_board(app, figs, sheets):
    """論文圖板上的圖全部（或選的）放進籃子（v2.204.0，建議 9）：圖板上存好的 PNG，不用重畫。
    之前放過同一張 → 那一頁換成新的圖，標題、備註、順序留著。回傳 (新加幾頁, 換新幾頁, 放不下幾張)。"""
    items = load()
    where = os.path.basename(getattr(app.db, "path", "") or "")
    have = {tuple(e["src"]): k for k, e in enumerate(items) if e.get("src")}
    new = fresh = left = 0
    for n, e in enumerate(list(figs) + list(sheets)):
        if not os.path.isfile(e["png"]):
            continue
        src = (where, e["name"])
        if src not in have and len(items) >= MAX_ITEMS:                 # 不能為了放進去，把以前的偷偷擠掉
            left += 1
            continue
        name = _new_name(n)
        shutil.copyfile(e["png"], os.path.join(folder(), name + ".png"))
        got = dict(db=where, runs=[r for r in e.get("runs") or [] if r is not None][:40], png=name + ".png", t=time.time(), note="", named=True, src=list(src),
                   title=e["name"] + (f"　{e['analysis']}" if e.get("analysis") else ""), cards=_file_cards(e.get("result")), data=None)
        if src in have:
            old = items[have[src]]
            items[have[src]] = dict(got, title=old.get("title", ""), note=old.get("note", ""), side=old.get("side", True))
            fresh += 1
        else:
            have[src] = len(items)
            items.append(got)
            new += 1
    save(items)
    show_new(app)
    return new, fresh, left


def _file_cards(path):
    """結果檔裡的結果卡（投影片右邊）；讀不到 → []。"""
    try:
        with open(path, encoding="utf-8") as f:
            cards = (json.load(f).get("results") or {}).get("cards") or []
        return [[str(c["label"]), str(c["value"])] for c in cards][:10]
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return []


def _now(app, name, note=""):
    """主畫面現在的圖存成 name.png（和圖上的線、色圖）→ 籃子裡的一項。"""
    path = os.path.join(folder(), name + ".png")
    try:
        app.hover._hide_all()
    except Exception:
        _swallowed()
    from ..core import figtext as FT, htmlfig as HF
    data = None
    with app.as_saved(app.fig):                         # 和存圖一樣：可以拖的分界、「⇕ 拖曳」這些只在畫面上的不放（v2.202.0）
        try:                                            # 圖上的線、色圖一起留著：HTML 簡報可以縮放、看數值
            with FT.swapped(app.fig, getattr(app.fig, "_lta_lang", "zh")):
                spec, pic = HF.figure_spec(app.fig), HF.picture(app.fig)
            with open(path, "wb") as f:
                f.write(pic)
            data = _keep_data(name, spec)
        except Exception:                               # 讀不出來的圖：只留圖片
            _swallowed()
            data = None
            app.fig.savefig(path, dpi=150, facecolor="white")
    try:
        app.canvas.draw_idle()
    except Exception:
        _swallowed()
    return dict(_about(app), png=name + ".png", t=time.time(), title=app.current[app.category].title(app.probe), note=str(note or ""), data=data)


def dpi_for(width_cm):
    """投影片上的圖要幾 dpi：大約 1800 個像素寬。"""
    return int(min(max(1800 * 2.54 / max(width_cm, 1.0), 200), 600))


def add_drawn(app, title, write, width_cm, read=None, about=True, paper=None):
    """論文圖、拼圖視窗裡的圖加進籃子（v2.202.0）。write(檔案, dpi)：存成 PNG；read()：圖上的線、色圖（拼圖沒有 → None）；
    about：右邊放目前這張圖的結果和參數（拼圖是好幾張拼的，不放）；paper：(論文圖的設定, 是哪一張圖)，之後「換成現在的圖」照同一組樣式。"""
    items = load()
    name = _new_name(len(items))
    write(os.path.join(folder(), name + ".png"), dpi_for(width_cm))
    data = None
    if read is not None:
        try:
            data = _keep_data(name, read())
        except Exception:                               # 讀不出來：HTML 裡只有圖片
            _swallowed()
            data = None
    entry = _put(app, items, dict(_about(app) if about else {}, png=name + ".png", t=time.time(), title=title, named=True, note="", data=data,
                                  **(dict(zip(("paper", "paper_key"), paper)) if paper else {})))
    show_new(app)
    return entry


def show_new(app):
    """簡報籃的視窗開著：馬上看到新的那一張。"""
    w = getattr(app, "_basket_win", None)
    try:
        if w is not None and w.win.winfo_exists():
            w.refresh(last=True)
    except tk.TclError:
        pass


def _remove_png(e):
    for f in (e.get("png"), e.get("data"), _thumb_name(e)):
        try:
            os.remove(os.path.join(folder(), os.path.basename(str(f or ""))))
        except OSError:
            pass


def tidy():
    """拿掉的那幾張的圖檔：關掉簡報籃視窗、下次打開時才刪（在那之前都可以復原）。"""
    keep = {f for e in load() for f in (e.get("png"), e.get("data"), _thumb_name(e))}
    for f in os.listdir(folder()):
        if f.startswith("fig_") and f not in keep:
            try:
                os.remove(os.path.join(folder(), f))
            except OSError:
                pass


def remove(index):
    items = load()
    if 0 <= index < len(items):
        items.pop(index)
        save(items)
    return items


def move(index, step):
    items = load()
    j = index + step
    if 0 <= index < len(items) and 0 <= j < len(items):
        items.insert(j, items.pop(index))
        save(items)
    return items


def by_temp(items):
    """照溫度排（v2.218.0）：同一個溫度的放在一起、從低溫到高溫，裡面照原本的順序；好幾個溫度畫在一起的、沒有溫度的放最後。
    三種圖 × 八個溫度是一種接一種放進來的，以前要照溫度講得一頁一頁拖。"""
    from ..analysis2d._common import near_T
    own = [(e["temps"][0], k) for k, e in enumerate(items) if e.get("temps") and near_T(*e["temps"][:2])]
    sets = []
    for t, k in sorted(own):
        if sets and near_T(sets[-1][0], t):
            sets[-1][1].append(k)
        else:
            sets.append((t, [k]))
    first = [k for _t, ks in sets for k in sorted(ks)]
    return [items[k] for k in first + [k for k in range(len(items)) if k not in set(first)]], len(sets)


def change(index, **new):
    """改這一頁的標題、備註、右邊放不放結果。"""
    items = load()
    if 0 <= index < len(items):
        items[index].update(new)
        save(items)
    return items


def clear():
    save([])
    tidy()


def _thumb_name(e):
    return os.path.splitext(str(e.get("png") or ""))[0] + "_s.png"


def thumb(e, w, h):
    """清單上的小圖（PNG 檔；第一次用時做，之後直接讀）；做不出來 → None。"""
    p = os.path.join(folder(), _thumb_name(e))
    try:
        from PIL import Image
        if os.path.isfile(p):
            with Image.open(p) as im:
                if im.info.get("lta") == f"{w}x{h}":
                    return p
        from PIL.PngImagePlugin import PngInfo
        from PIL import ImageFilter
        with Image.open(os.path.join(folder(), e["png"])) as im:
            im = im.convert("RGB")
            if max(im.width / w, im.height / h) > 6:         # 縮很小：線先加粗，不然只剩淡淡的影子
                im = im.filter(ImageFilter.MinFilter(5 if im.width / w > 10 else 3))
            im.thumbnail((w, h), Image.LANCZOS if hasattr(Image, "LANCZOS") else 1)
            out = Image.new("RGB", (w, h), "white")               # 大小都一樣，清單才對得齊
            out.paste(im, ((w - im.width) // 2, (h - im.height) // 2))
        info = PngInfo()
        info.add_text("lta", f"{w}x{h}")
        out.save(p, pnginfo=info)
        return p
    except (OSError, ValueError, KeyError):
        return None


def _meta():
    return os.path.join(folder(), "deck.json")


def deck_title(new=None):
    """封面的標題；new 有給就換掉（空白 = 回到預設）。"""
    if new is not None:
        with open(_meta(), "w", encoding="utf-8") as f:
            json.dump({"title": str(new).strip()}, f, ensure_ascii=False)
    try:
        with open(_meta(), encoding="utf-8") as f:
            return str(json.load(f).get("title") or "").strip() or TITLE
    except (OSError, ValueError, AttributeError):
        return TITLE


def origins(result):
    """文字結果裡「↔ 原點」那幾行（磁場軸平移過）→ 投影片小字用的短句，例如「run 58：0 = 原本的 B⊥ = +2 mT」。沒平移 = []。"""
    from ..analysis2d._common import ORIGIN_MARK
    out = []
    for ln in str(getattr(result, "text", "") or "").splitlines():
        if ln.startswith(ORIGIN_MARK):
            out.append(ln[len(ORIGIN_MARK):].split("；")[0].replace("：平移後的 ", "：", 1).strip().lstrip("：").strip())
    return out[:6]


def sub_line(e):
    """投影片標題下面那行小字：run、溫度（一個值或範圍）、處理（「原始」/ 有哪些 / 沒有）。舊的項目沒有記溫度、處理 → 只寫 run。"""
    parts = []
    runs = e.get("runs") or []
    if runs:
        from ..core.runfilter import run_span
        parts.append(run_span(runs))
    t = e.get("temps") or []
    if len(t) == 2:
        lo, hi = float(t[0]), float(t[1])
        parts.append(f"T = {lo:.3g} K" if abs(hi - lo) < 1e-9 else f"T = {lo:.3g}–{hi:.3g} K")
    if e.get("proc") is not None:
        parts.append("原始資料（沒有處理）" if e["proc"] == "原始" else ("處理：" + e["proc"] if e["proc"] else "沒有平滑、扣背景等處理"))
    og = [str(o) for o in (e.get("origins") or [])]
    if og:                                              # v2.133.0：磁場軸平移過，看投影片的人要知道原本的原點在哪
        parts.append("↔ 磁場軸平移過，" + "、".join(og[:3]) + ("…" if len(og) > 3 else ""))
    return "　·　".join(parts)


def _data(e):
    """這張圖的線、色圖（HTML 簡報用）；舊的項目沒有、壞掉 → None（只放圖片）。"""
    if not e.get("data"):
        return None
    try:
        with gzip.open(os.path.join(folder(), os.path.basename(str(e["data"]))), "rt", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError, EOFError):
        return None


def pages(items, live=False):
    """籃子裡的 → core/slidedeck 的一頁一頁。"""
    side = lambda e, k: e.get(k) if e.get("side", True) else None                             # noqa: E731
    return [dict(title=(e.get("title") or "圖") + (f"　{e['db']}" if e.get("db") and not e.get("named") else ""), sub=sub_line(e), png=os.path.join(folder(), e["png"]), cards=side(e, "cards"),
                 params=side(e, "params"), note=e.get("note"), spec=_data(e) if live else None) for e in items]


def export(path, items=None, title=None, live=True, elsewhere=None):
    """輸出：照副檔名是 PowerPoint、PDF 或 HTML 簡報；封面一頁 + 每張圖一頁。回傳 (真正存的位置, 頁數, 為什麼換了名字或位置)。
    live：HTML 簡報的圖可以縮放、看數值（圖上的數據會在檔案裡）。"""
    from ..core import slidedeck as SD
    items = load() if items is None else items
    who = ""
    try:
        from ..core import identity
        who = identity.name() or ""
    except Exception:
        _swallowed()
    html_ = os.path.splitext(path)[1].lower() in (".html", ".htm")
    return SD.write(path, pages(items, live and html_), title or deck_title(), who, live, elsewhere)


class BasketWindow:
    """簡報籃視窗：每一頁一列（小圖、標題、run、備註），拖曳或 ↑ ↓ 排順序；下面改這一頁的標題、備註；輸出 PowerPoint、PDF、HTML 簡報。"""
    PIC = (84, 52)                                           # 小圖多大（放大前的像素）

    def __init__(self, app):
        self.app = app
        self._pics, self._gone, self._job, self._thumbs, self._on, self._drag = {}, None, None, None, None, None
        win = self.win = tk.Toplevel(app.root)
        win.title("🧺 簡報籃")
        win.configure(bg=T.CARD)
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Destroy>", lambda e: self._stop() if e.widget is win else None, add="+")
        try:
            win.transient(app.root)
        except tk.TclError:
            pass
        tidy()
        pad = T.px(10)
        # 下面的先放：視窗矮的時候縮的是清單，按鈕不會不見
        self.done = tk.Frame(win, bg=T.CARD)                 # 存好了、存到哪裡、存不進去的原因：寫在這個視窗裡（主畫面的狀態列會被它蓋住）
        self.done.pack(side="bottom", fill="x", padx=pad, pady=(0, pad))
        self._outputs(win, pad)
        self._this_page(win, pad)
        self._buttons(win, pad)
        head = tk.Frame(win, bg=T.CARD)
        head.pack(side="top", fill="x", padx=pad, pady=(pad, T.px(6)))
        tk.Label(head, text="封面標題", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(side="left", padx=(0, 6))
        self.cover = tk.StringVar(win, value="" if deck_title() == TITLE else deck_title())
        e = ttk.Entry(head, textvariable=self.cover, width=34, font=T.font(10))
        e.pack(side="left", fill="x", expand=True)
        Tooltip(e, f"封面那一頁寫什麼（例如「組會 12/30」）；空白 = 「{TITLE}」。日期、你的名字、幾張會自己寫")
        self.cover.trace_add("write", lambda *_a: self._later())
        mid = tk.Frame(win, bg=T.CARD)
        mid.pack(side="top", fill="both", expand=True, padx=pad)
        w, h = (T.px(v) for v in self.PIC)
        ttk.Style(win).configure("Basket.Treeview", rowheight=h + T.px(6))
        self.tree = ttk.Treeview(mid, columns=("title", "runs", "note"), show="tree headings", height=6, style="Basket.Treeview", selectmode="browse")
        self.tree.heading("#0", text="")
        self.tree.column("#0", width=w + T.px(44), stretch=False, anchor="w")
        for c, name, cw in (("title", "標題", 250), ("runs", "run", 100), ("note", "備註", 190)):
            self.tree.heading(c, text=name, anchor="w")
            self.tree.column(c, width=T.px(cw), anchor="w")
        bar = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._show_page())
        self.tree.bind("<ButtonPress-1>", lambda e: setattr(self, "_drag", self.tree.identify_row(e.y) or None))
        self.tree.bind("<B1-Motion>", self._dragged)
        self.tree.bind("<ButtonRelease-1>", lambda e: setattr(self, "_drag", None))
        self.tree.bind("<Double-Button-1>", lambda e: self.note_box.focus_set())
        self.tree.bind("<Delete>", lambda e: self._remove())
        Tooltip(self.tree, "拖曳一列（或 ↑ ↓）換順序；點一列，下面改它的標題和備註")
        self.refresh()
        win.update_idletasks()
        # 縮到最小：按鈕全部都在，清單至少看得到兩列（下面多留一塊給「存好了…」）
        least = win.winfo_reqheight() - self.tree.winfo_reqheight() + T.px(80) + 2 * (h + T.px(6))
        win.minsize(min(win.winfo_reqwidth(), int(win.winfo_screenwidth() * 0.9)), min(least, int(win.winfo_screenheight() * 0.85)))

    def _buttons(self, win, pad):
        bar = tk.Frame(win, bg=T.CARD)
        bar.pack(side="bottom", fill="x", padx=pad, pady=(T.px(6), 0))
        for text, cmd, tip in (("↑", lambda: self._move(-1), "往前移（也可以直接拖曳那一列）"), ("↓", lambda: self._move(1), "往後移"),
                               ("照溫度排", self._by_temp, "同一個溫度的圖放在一起，從低溫到高溫；同一個溫度裡照現在的順序。好幾個溫度畫在一起的放最後。可以復原"),
                               ("✕ 拿掉", self._remove, "從籃子拿掉這一頁；關掉這個視窗之前都可以復原"), ("清空", self._clear, "全部拿掉；關掉這個視窗之前都可以復原")):
            b = ttk.Button(bar, text=text, style="Small.TButton", command=cmd)
            b.pack(side="left", padx=(0, 4))
            Tooltip(b, tip)
        b = self.swap_btn = ttk.Button(bar, text="換成現在的圖", style="Small.TButton", command=self._swap)
        b.pack(side="left", padx=(T.px(6), 0))
        Tooltip(b, "這一頁的圖換成主畫面現在的這張，標題、備註、順序都不用重打（論文圖視窗加的：照同一組樣式重畫）")
        self.undo_btn = ttk.Button(bar, text="↺ 復原", style="Small.TButton", command=self.undo)
        Tooltip(self.undo_btn, "回到剛才那一步之前（拿掉的放回原本的位置、換掉的圖換回來）")
        b = self.add_btn = ttk.Button(bar, text="＋ 加入目前的圖", style="Small.TButton", command=lambda: (add(self.app), self.refresh(last=True)))
        b.pack(side="right")
        Tooltip(b, "把主畫面現在的圖加進來（主畫面按 Ctrl+B 也可以）。論文圖、拼圖視窗下面也有「加入簡報籃」")

    def _this_page(self, win, pad):
        """點到的那一頁：標題、備註、右邊放不放結果。"""
        box = self.page = tk.Frame(win, bg=T.CARD)
        box.pack(side="bottom", fill="x", padx=pad, pady=(T.px(8), 0))
        box.columnconfigure(1, weight=1)
        self.title_var, self.side_var = tk.StringVar(win), tk.BooleanVar(win, True)
        for r, name in enumerate(("標題", "備註")):
            tk.Label(box, text=name, bg=T.CARD, fg=T.MUTED, font=T.font(9)).grid(row=r, column=0, sticky="nw", padx=(0, 6), pady=T.px(4))
        e = self.title_box = ttk.Entry(box, textvariable=self.title_var, font=T.font(10))
        e.grid(row=0, column=1, sticky="we", pady=T.px(2))
        e.bind("<Return>", lambda _e: self._next_page())
        Tooltip(e, "這一頁最上面寫什麼。按 Enter 改下一頁的標題")
        self.title_var.trace_add("write", lambda *_a: self._later())
        t = self.note_box = tk.Text(box, height=2, width=40, wrap="word", font=T.font(10), relief="flat", bd=0, highlightthickness=1, highlightbackground=T.BORDER, highlightcolor=T.ACCENTS["1D"]["main"],
                                    bg=T.CARD, fg=T.TEXT, insertbackground=T.TEXT, padx=T.px(5), pady=T.px(3))
        t.grid(row=1, column=1, sticky="we", pady=T.px(2))
        t.bind("<KeyRelease>", lambda _e: self._later())
        for seq in ("<<Paste>>", "<<Cut>>"):
            t.bind(seq, lambda _e: self.win.after_idle(self._later), add="+")
        t.bind("<Tab>", lambda _e: (self.side_chk.focus_set(), "break")[1])
        Tooltip(t, "寫在圖下面，可以好幾行")
        self.side_chk = ttk.Checkbutton(box, text="右邊放結果和改過的參數", variable=self.side_var, command=self._later)
        self.side_chk.grid(row=2, column=1, sticky="w")
        Tooltip(self.side_chk, "拿掉：圖放大到整頁寬")

    def _outputs(self, win, pad):
        out = tk.Frame(win, bg=T.CARD)
        out.pack(side="bottom", fill="x", padx=pad, pady=(T.px(8), T.px(4)))
        tk.Label(out, text="輸出成", bg=T.CARD, fg=T.MUTED, font=T.font(9)).pack(side="left", padx=(0, 6))
        self.out_btns = {}
        for ext, text, style, tip in ((".pptx", "PowerPoint", "Accent.TButton", "每頁一張圖，右邊是結果卡和改過的參數，下面是備註；字、表格都可以再改。這台電腦不用裝 PowerPoint"),
                                      (".pdf", "PDF", "Small.TButton", "每台電腦、手機都打得開，字型不會跑掉；內容和 PowerPoint 一樣"),
                                      (".html", "HTML 簡報", "Small.TButton", "一個檔案，瀏覽器打開就能一頁一頁放（← →、F 全螢幕，手機左右滑），不用網路；圖可以縮放、看數值")):
            b = self.out_btns[ext] = ttk.Button(out, text=text, style=style, command=lambda e=ext: self.export_dialog(kind=e))
            b.pack(side="left", padx=(0, 6))
            Tooltip(b, tip)
        self.live = tk.BooleanVar(win, bool(self.app.gui_settings.get("deck_live", True)))
        c = ttk.Checkbutton(out, text="HTML 的圖可以縮放、看數值（圖上的數據會放進檔案）", variable=self.live, command=self._keep_live)
        c.pack(side="left", padx=(T.px(8), 0))
        Tooltip(c, "關掉：HTML 裡只有圖片，拿到檔案的人看不到每一點的數值")

    def _keep_live(self):
        self.app.gui_settings["deck_live"] = bool(self.live.get())
        self.app._save_gui()

    def tell(self, text, kind="ok", path=None):
        """視窗下面那一行：結果；有檔案的話加「打開」「打開資料夾」。"""
        for w in self.done.winfo_children():
            w.destroy()
        color = {"ok": T.TEXT, "warn": T.WARNING, "error": T.ERROR}.get(kind, T.TEXT)
        tk.Label(self.done, text=text, bg=T.CARD, fg=color, font=T.font(9), justify="left", anchor="w", wraplength=T.px(560)).pack(fill="x")
        if path:
            row = tk.Frame(self.done, bg=T.CARD)
            row.pack(fill="x", pady=(T.px(4), 0))
            for t, p in (("打開", path), ("打開資料夾", os.path.dirname(path))):
                ttk.Button(row, text=t, style="Small.TButton", command=lambda q=p: self._open(q)).pack(side="left", padx=(0, 6))
        self.app.status(text.replace("\n", "　"), kind)

    def _open(self, path):
        if self.app._open_path(path) is False:
            ext = os.path.splitext(path)[1].lower()
            more = "：這台電腦沒有可以打開它的程式。給別人看或在這台放，改按「PDF」或「HTML 簡報」" if ext == ".pptx" else ""
            self.tell(f"打不開{more}\n檔案在 {path}", "warn")

    # -------- 清單
    def _row(self, k, e):
        from ..core.runfilter import run_span
        from ..core.slidedeck import clean
        runs = e.get("runs") or []
        return dict(text=f" {k + 1}", values=(e.get("title", ""), run_span(runs).replace("run ", "", 1), " ".join(clean(e.get("note", "")).split())))

    def refresh(self, last=False, at=None):
        """重新列一次；last：選最後一張（剛加的）；at：選第幾張。"""
        self._flush()
        items = load()
        at = len(items) - 1 if last else at if at is not None else self._on if self._on is not None else 0
        self._on = None
        self.tree.delete(*self.tree.get_children())
        for k, e in enumerate(items):
            self.tree.insert("", "end", iid=str(k), image=self._pics.get(e["png"], ""), **self._row(k, e))
        from .widgets import empty_note
        empty_note(self.tree, "還沒有圖：在主畫面看到要的圖按 Ctrl+B，或按下面的「＋ 加入目前的圖」；論文圖、拼圖視窗下面也可以加")
        if items:
            at = str(min(max(at, 0), len(items) - 1))
            self.tree.selection_set(at)
            self.tree.see(at)
        self._show_page()
        self._draw_thumbs()

    def _draw_thumbs(self):
        """小圖一次做一張、做完畫面先動一下：幾十張也不會卡住。"""
        if self._thumbs is not None:
            self.win.after_cancel(self._thumbs)
            self._thumbs = None
        todo = [(k, e) for k, e in enumerate(load()) if e["png"] not in self._pics]
        if not todo:
            return
        k, e = todo[0]
        p = thumb(e, *(T.px(v) for v in self.PIC))
        try:
            self._pics[e["png"]] = tk.PhotoImage(master=self.win, file=p) if p else ""
        except tk.TclError:
            self._pics[e["png"]] = ""
        if self.tree.exists(str(k)):
            self.tree.item(str(k), image=self._pics[e["png"]])
        self._thumbs = self.win.after(5, self._draw_thumbs)

    def _sel(self):
        s = self.tree.selection()
        return int(s[0]) if s else None

    def _dragged(self, e):
        """拖曳一列：經過哪一列就換到那裡。"""
        to = self.tree.identify_row(e.y)
        if not self._drag or not to or to == self._drag or not self.tree.exists(self._drag):
            return
        a, b = int(self._drag), int(to)
        self._flush()
        move(a, b - a)
        self._drag = to
        self.refresh(at=b)

    def _move(self, step):
        k = self._sel()
        if k is None:
            return
        self._flush()
        move(k, step)
        self.refresh(at=k + step)

    def _by_temp(self):
        self._flush()
        was, k = load(), self._sel()
        new, n = by_temp(was)
        if n < 2:
            return self.tell("還不能照溫度排：要有兩個溫度以上，而且一頁只畫一個溫度（好幾個溫度畫在一起的分不出來）", "warn")
        if new == was:
            return self.tell(f"已經照溫度排好了（{n} 個溫度）", "ok")
        save(new)
        self._can_undo(was)
        self.refresh(at=next((j for j, e in enumerate(new) if k is not None and e["png"] == was[k]["png"]), 0))
        self.tell(f"照溫度排好了：{n} 個溫度，從低到高", "ok")

    def _remove(self):
        k = self._sel()
        if k is not None:
            self._flush()
            was = load()
            remove(k)
            self._can_undo(was)
            self.refresh(at=k)

    def _clear(self):
        self._flush()
        was = load()
        if was:
            save([])
            self._can_undo(was)
            self.refresh()

    def _swap(self):
        """這一頁換成主畫面現在的圖（v2.204.0，建議 10）。"""
        k = self._sel()
        if k is None:
            return None
        self._flush()
        was = load()
        try:
            e = replace(self.app, k)
        except Exception as err:                                # 不能按了沒反應
            _swallowed()
            self.tell(f"沒有換成功：{type(err).__name__}：{err}", "error")
            return None
        if e is None:
            self.tell("主畫面沒有圖：先畫一張，再按「換成現在的圖」", "warn")
            return None
        self._can_undo(was, e["png"])
        self.refresh(at=k)
        return e

    def _can_undo(self, was, made=None):
        self._gone, self._made = was, made
        self.undo_btn.pack(side="left", padx=(T.px(8), 0))

    def undo(self):
        """剛才拿掉的放回來（之後又加的留著，接在後面）。"""
        if not self._gone:
            return
        self._flush()
        had = {e["png"] for e in self._gone}
        save(self._gone + [e for e in load() if e["png"] not in had and e["png"] != self._made])
        self._gone = None
        self.undo_btn.pack_forget()
        self.refresh()

    # -------- 這一頁
    def _show_page(self):
        k = self._sel()
        if k == self._on and k is not None:
            return
        self._flush()
        items = load()
        e = items[k] if k is not None and k < len(items) else None
        self._on = None                                        # 填進去的時候不算使用者改的
        self.title_var.set(str((e or {}).get("title") or ""))
        self.note_box.configure(state="normal")
        self.note_box.delete("1.0", "end")
        self.note_box.insert("1.0", self._note(e))
        self.note_box.configure(state="normal" if e else "disabled")
        self.side_var.set(bool((e or {}).get("side", True)))
        self._on = k if e else None
        for w in (self.title_box, self.side_chk):
            w.state(["!disabled"] if e else ["disabled"])
        if e and not (e.get("cards") or e.get("params")):
            self.side_chk.state(["disabled"])
        self._cancel()

    @staticmethod
    def _note(e):
        from ..core.slidedeck import clean
        return clean((e or {}).get("note")).strip()

    def _cancel(self):
        if self._job is not None:
            self.win.after_cancel(self._job)
            self._job = None

    def _later(self):
        """打字停一下就存，不用按「確定」。"""
        self._cancel()
        self._job = self.win.after(350, self._flush)

    def _flush(self):
        """還沒存的標題、備註先存好。"""
        if self._job is None:
            return
        self._cancel()
        t = self.cover.get().strip()
        if (t or TITLE) != deck_title():
            deck_title(t)
        k = self._on
        items = load()
        if k is None or k >= len(items):
            return
        e, new = items[k], {}
        if self.title_var.get().strip() != str(e.get("title") or "").strip():
            new.update(title=self.title_var.get().strip(), named=True)
        note = self.note_box.get("1.0", "end").strip()
        if note != self._note(e):
            new["note"] = note
        if bool(self.side_var.get()) != bool(e.get("side", True)):
            new["side"] = bool(self.side_var.get())
        if new:
            e = change(k, **new)[k]
            if self.tree.exists(str(k)):
                self.tree.item(str(k), **self._row(k, e))

    def _next_page(self):
        """標題按 Enter：存好、換下一頁，游標留在標題。"""
        self._flush()
        k = self._sel()
        if k is not None and self.tree.exists(str(k + 1)):
            self.tree.selection_set(str(k + 1))
            self.tree.see(str(k + 1))
            self._show_page()
            self.title_box.icursor("end")
        return "break"

    def _stop(self):
        """視窗沒了：排好的存檔、小圖不要再跑。"""
        for job in (self._job, self._thumbs):
            if job is not None:
                self.win.after_cancel(job)
        self._job = self._thumbs = None

    def close(self):
        self._flush()
        self.win.destroy()
        tidy()

    def export_dialog(self, path=None, kind=".pptx"):
        """輸出：path 沒給就問存哪裡（kind = 先選好的種類）。回傳真正存的位置；沒存 → None。"""
        from ..core import slidedeck as SD
        self._flush()
        items = load()
        if not items:
            self.tell("簡報籃是空的：在主畫面看到要的圖按 Ctrl+B", "warn")
            return None
        if path is None:
            base = self.app._out_dir() if self.app.db else os.getcwd()
            kinds = [(n, "*" + x) for x, n in sorted(SD.KINDS.items(), key=lambda q: q[0] != kind)]
            path = filedialog.asksaveasfilename(parent=self.win, defaultextension=kind, initialdir=base, title=f"輸出{SD.KINDS[kind]}",
                                                initialfile=os.path.splitext(default_pptx_name(items))[0] + kind, filetypes=kinds)
            if not path:
                return None
        try:
            dst, n, why = export(path, items, live=bool(self.live.get()))
        except SD.CannotSave as e:
            self.tell(str(e), "error")
            return None
        except Exception as e:                              # 不能按了沒反應：寫出原因，並記進錯誤紀錄
            _swallowed()
            self.tell(f"沒有輸出成功：{type(e).__name__}：{e}\n先試另外兩種（PDF、HTML 簡報）；內容一樣", "error")
            return None
        name = SD.KINDS.get(os.path.splitext(dst)[1].lower(), "PowerPoint")
        self.tell((why + "\n" if why else "") + f"存好了：{name}，{n} 頁，{os.path.basename(dst)}", "warn" if why else "ok", dst)
        return dst


def default_pptx_name(items, today=None):
    """v2.94.0：簡報檔名帶 run 編號（例如 LTA_run12-15_20261221.pptx）；沒有 run → LTA_日期.pptx。"""
    ids = sorted({int(r) for e in items or () for r in (e.get("runs") or []) if str(r).lstrip("-").isdigit()})
    day = today or time.strftime("%Y%m%d")
    if not ids:
        return f"LTA_{day}.pptx"
    tag = f"run{ids[0]}" if len(ids) == 1 else (f"run{ids[0]}-{ids[-1]}" if len(ids) > 3 else "run" + "_".join(map(str, ids)))
    return f"LTA_{tag}_{day}.pptx"


def open_window(app):
    w = getattr(app, "_basket_win", None)
    try:
        if w is not None and w.win.winfo_exists():
            w.refresh()
            w.win.lift()
            return w
    except tk.TclError:
        pass
    app._basket_win = BasketWindow(app)
    return app._basket_win
