"""簡報：同一份內容輸出成 PowerPoint、PDF、HTML 簡報（v2.200.0，使用者 2026-12-29「ppt 功能有些電腦做不了，完善一下，還有 html 的功能也要」）。

三種都是自己寫檔，不用裝 PowerPoint、不用網路。內容是一頁一個 dict：
title、sub（標題下面的小字）、png（圖的位置）、cards [[名稱, 值]]、params [[名稱, 值]]、note（備註）、spec（互動圖的資料，沒有 = 只有圖片）。

做不出來的情況都要有路走：
- 名稱、備註裡有看不見的控制字元（從 PowerPoint 貼過來的換行 \\x0b…）→ 拿掉；以前整份 .pptx 會打不開。
- 檔案正被 PowerPoint 開著 → 存成「名稱_2」；資料夾不能寫、隨身碟拔掉了 → 換到桌面、文件或軟體的資料夾，並說存到哪裡。
- 這台電腦的字型放不進 PDF → 每一頁改成圖片。
"""
from __future__ import annotations

import base64
import html
import os
import shutil
import time

from . import tmpfiles as TMP
from .quiet import swallowed as _swallowed

KINDS = {".pptx": "PowerPoint", ".pdf": "PDF", ".html": "HTML 簡報"}
W, H = 13.333, 7.5
PINK, INK, SOFT = "DB2777", "1F2937", "64748B"
LINE = 1.42


class CannotSave(OSError):
    """每個地方都存不進去；文字可以直接給使用者看。"""


def clean(text):
    """拿掉檔案格式放不下的字（控制字元、單獨的代理字元）；各種換行都變成 \\n。"""
    s = str("" if text is None else text)
    for old in ("\r\n", "\r", "\x0b", "\x0c", "\u2028", "\u2029"):
        s = s.replace(old, "\n")
    return "".join(c for c in s if c in "\t\n" or (c >= " " and not "\x7f" <= c <= "\x9f" and not "\ud800" <= c <= "\udfff" and c not in "\ufffe\uffff"))


def _words(v):
    """圖上的寫法（$I_c$）→ 一般的字；只有一個 $ 的（「$5」）是真的錢字號，留著。"""
    from .measurement import plain
    s = clean(v)
    return (plain(s) if s.count("$") >= 2 else s).strip()


def _wide(c):
    return 1.0 if "\u2e80" <= c <= "\uffef" else 0.62 if c.isupper() or c in "mwMW%@＝=" else 0.3 if c in " .,:;'|il()[]" else 0.53


def wrap(text, width, pt):
    """一段字在 width 英吋寬、pt 大小會變成哪幾行（估的：中文字一個字寬，英文大約一半）。"""
    room, out = width * 72.0 / pt, []
    for row in clean(text).split("\n"):
        line, used, cut = "", 0.0, 0
        for c in row:
            w = _wide(c)
            if used + w > room and line:
                keep = cut if cut and not "\u2e80" <= c <= "\uffef" and c != " " else len(line)
                out.append(line[:keep].rstrip())
                line = line[keep:].lstrip()
                used, cut = sum(map(_wide, line)), 0
            line, used = line + c, used + w
            if c in " ,;/_-·、，；" or "\u2e80" <= c <= "\uffef":
                cut = len(line)
        out.append(line)
    return out


def _fit(png, x, y, w, h):
    """圖等比例放進這塊：靠上（和右邊的表對齊）、左右置中；讀不到大小 → 整塊。"""
    from .pptx import image_size
    try:
        pw, ph = image_size(png)
    except (OSError, ValueError, TypeError):
        return x, y, w, h
    r = min(w / max(pw, 1), h / max(ph, 1))
    return x + (w - pw * r) / 2, y, pw * r, ph * r


def layout(page):
    """一頁怎麼擺（英吋；PowerPoint 和 PDF 用同一份）。放不下就把字縮小，再放不下寫「還有幾個」。
    表格一行字高 = 字的 1.42 倍（正黑體在 PowerPoint 裡的行高；算少了會蓋到下面的參數）。"""
    say = _words
    title, sub, note = say(page.get("title") or "圖"), say(page.get("sub")), clean(page.get("note")).strip()
    cards = [[say(c[0]), say(c[1])] for c in page.get("cards") or []]
    params = [f"{say(k)} = {say(v)}" for k, v in page.get("params") or []]
    big = next((s for s in (20, 18, 16, 14) if len(wrap(title, 12.4, s)) == 1), 14)
    head = wrap(title, 12.4, big)[:2]
    y = 0.25 + len(head) * big * 1.3 / 72 + 0.08
    subs = wrap(sub, 12.4, 11)[:3] if sub else []
    out = dict(title=(0.4, 0.25, 12.5, y - 0.25, head, big), sub=(0.4, y, 12.5, len(subs) * 0.2 + 0.1, subs, 11) if subs else None)
    y += len(subs) * 0.2 + (0.18 if subs else 0.05)
    notes = wrap(note, 12.4, 12)[:4] if note else []
    foot = H - 0.25 - len(notes) * 0.22 - (0.08 if notes else 0.0)
    out["note"] = (0.4, foot + 0.04, 12.5, len(notes) * 0.22 + 0.1, notes, 12) if notes else None
    room, side = foot - y, bool(cards or params)
    out["image"] = _fit(page.get("png"), 0.4, y, 8.55 if side else 12.53, room)
    out["table"] = out["params"] = None
    if not side:
        return out
    x, w = 9.15, 3.8
    for pt in (11, 10, 9, 8):
        rows = [[wrap(a, w * 0.42 - 0.16, pt), wrap(b, w * 0.58 - 0.16, pt)] for a, b in cards]
        high = [max(len(a), len(b)) * pt * LINE / 72 + 0.09 for a, b in rows]
        small = max(pt - 2, 7)
        text = [r for p in params for r in wrap(p, w - 0.1, small)]
        need = (sum(high) + pt * LINE / 72 + 0.09 + 0.2 if rows else 0) + (0.3 + len(text) * small * 1.3 / 72 if text else 0)
        if need <= room:
            break
    top = y
    if rows:
        bar, n, used = pt * LINE / 72 + 0.09, 0, 0.0
        while n < len(rows) and used + bar + high[n] <= room:
            used, n = used + high[n], n + 1
        if n < len(rows):                                                                   # 還是放不下：最後一列寫還有幾個
            n = max(n - 1, 0)
            rows, high = rows[:n] + [[["…"], [f"還有 {len(rows) - n} 個"]]], high[:n] + [bar]
        out["table"] = (x, top, w, bar, rows, high, pt)
        top += bar + sum(high) + 0.2
    if text and foot - top > 0.6:
        most = int((foot - top - 0.3) / (small * 1.3 / 72))
        if len(text) > most:
            text = text[:max(most - 1, 0)] + [f"… 還有 {len(text) - max(most - 1, 0)} 行"]
        out["params"] = (x, top, w, foot - top, text, small)
    return out


def _cover(pages, title, who):
    return clean(title), time.strftime("%Y-%m-%d") + (f"　{clean(who)}" if who else "") + f"　共 {len(pages)} 張"


# ---------------------------------------------------------------- PowerPoint
def to_pptx(path, pages, title="LowTempAnalysis 圖", who="", author="LowTempAnalysis"):
    from . import pptx as PP
    d = PP.Deck(title=clean(title), author=author)
    big, small = _cover(pages, title, who)
    c = d.slide(big)
    c.text(0.8, 2.6, 11.7, 1.2, [big], size=36, bold=True, color=INK)
    c.text(0.8, 3.9, 11.7, 0.8, [small], size=16, color=SOFT)
    for p in pages:
        L = layout(p)
        s = d.slide(" ".join(L["title"][4]))
        for key, color, bold in (("title", INK, True), ("sub", SOFT, False), ("note", INK, False)):
            if L[key]:
                x, y, w, h, rows, pt = L[key]
                s.text(x, y, w, h, rows, size=pt, bold=bold, color=color, name={"title": "標題", "sub": "說明", "note": "備註"}[key])
        s.image(p["png"], *L["image"])
        if L["table"]:
            x, y, w, _bar, rows, high, pt = L["table"]
            s.table(x, y, w, [["結果", ""]] + [["\n".join(a), "\n".join(b)] for a, b in rows], col_w=[42, 58], size=pt, row_h=min(high + [0.36]))
        if L["params"]:
            x, y, w, h, rows, pt = L["params"]
            s.text(x, y, w, 0.3, ["改過的參數"], size=pt + 1, bold=True, color="475569")
            s.text(x, y + 0.27, w, max(h - 0.27, 0.3), rows, size=pt, color="334155")
    d.save(path)


# ---------------------------------------------------------------- PDF
def _pdf_pages(pages, title, who):
    """一頁一張 matplotlib 圖（英吋 = 投影片的英吋）。"""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from matplotlib.patches import Rectangle
    from PIL import Image
    from . import mathsafe as MS
    import numpy as np

    def page():
        fig = Figure(figsize=(W, H), facecolor="white")
        FigureCanvasAgg(fig)
        return fig

    def text(fig, x, y, rows, pt, color, bold=False, step=1.3):
        for k, r in enumerate(rows):
            fig.text(x / W, 1 - (y + (k * step + 0.16) * pt / 72) / H, r.replace("$", r"\$"), fontsize=pt, color="#" + color, va="top", ha="left", weight="bold" if bold else "normal")

    def rect(fig, x, y, w, h, color, edge="E5E7EB"):
        fig.add_artist(Rectangle((x / W, 1 - (y + h) / H), w / W, h / H, transform=fig.transFigure, facecolor="#" + color, edgecolor="#" + edge, linewidth=0.5))
    big, small = _cover(pages, title, who)
    fig = page()
    text(fig, 0.8, 2.6, wrap(big, 11.7, 36)[:2], 36, INK, True)
    text(fig, 0.8, 3.9, [small], 16, SOFT)
    MS.fix_glyphs(fig)
    yield fig
    for p in pages:
        L, fig = layout(p), page()
        for key, color, bold in (("title", INK, True), ("sub", SOFT, False), ("note", INK, False)):
            if L[key]:
                x, y, _w, _h, rows, pt = L[key]
                text(fig, x, y, rows, pt, color, bold)
        with Image.open(p["png"]) as im:
            pix = np.asarray(im.convert("RGB"))
        x, y, w, h = L["image"]
        ax = fig.add_axes([x / W, 1 - (y + h) / H, w / W, h / H])
        ax.imshow(pix, interpolation="none", aspect="auto")
        ax.set_axis_off()
        if L["table"]:
            x, y, w, bar, rows, high, pt = L["table"]
            rect(fig, x, y, w, bar, PINK)
            text(fig, x + 0.07, y + 0.045, ["結果"], pt, "FFFFFF", True)
            y += bar
            for k, ((a, b), hh) in enumerate(zip(rows, high)):
                rect(fig, x, y, w, hh, "F8FAFC" if k % 2 else "FFFFFF")
                text(fig, x + 0.07, y + 0.045, a, pt, INK, step=LINE)
                text(fig, x + 0.42 * w + 0.07, y + 0.045, b, pt, INK, step=LINE)
                y += hh
        if L["params"]:
            x, y, w, h, rows, pt = L["params"]
            text(fig, x, y, ["改過的參數"], pt + 1, "475569", True)
            text(fig, x, y + 0.27, rows, pt, "334155")
        MS.fix_glyphs(fig)
        yield fig


def to_pdf(path, pages, title="LowTempAnalysis 圖", who="", raster=False):
    """raster：每一頁做成圖片（字型放不進 PDF 的電腦）。"""
    import matplotlib
    if not raster:
        from matplotlib.backends.backend_pdf import PdfPages
        try:
            with matplotlib.rc_context({"pdf.fonttype": 3}), PdfPages(path, metadata={"Title": clean(title), "Creator": "LowTempAnalysis"}) as pdf:
                for fig in _pdf_pages(pages, title, who):
                    pdf.savefig(fig)
            return
        except OSError:
            raise
        except Exception:                                      # 字型放不進去（少數中文字型）：改用圖片，內容一樣
            _swallowed()
    from PIL import Image
    shots = []
    for fig in _pdf_pages(pages, title, who):
        fig.set_dpi(170)
        fig.canvas.draw()
        w, h = fig.canvas.get_width_height()
        shots.append(Image.frombuffer("RGBA", (w, h), bytes(fig.canvas.buffer_rgba()), "raw", "RGBA", 0, 1).convert("RGB"))
    shots[0].save(path, "PDF", save_all=True, append_images=shots[1:], resolution=170.0, title=clean(title))


# ---------------------------------------------------------------- HTML 簡報
_CSS = """
*{box-sizing:border-box}html,body{margin:0;background:#e5e7eb;color:#1f2937;font-family:'Microsoft JhengHei','PingFang TC','Noto Sans TC',Arial,sans-serif}
.page{background:#fff;margin:18px auto;padding:26px 34px 22px;max-width:1280px;box-shadow:0 2px 14px rgba(17,24,39,.12);position:relative}
.page h2{font-size:24px;line-height:1.3;margin:0 0 2px;font-weight:700}.page .small{font-size:13px;color:#64748b;margin:0 0 10px;line-height:1.5}
.row{display:flex}.row .pic{flex:1 1 auto;min-width:0}.row .side{flex:0 0 27%;margin-left:22px;font-size:13px}
.pic img{display:block;width:100%;height:auto}.pic .hold{margin:0 auto}
table{border-collapse:collapse;width:100%}th{background:#db2777;color:#fff;text-align:left}th,td{padding:5px 9px;border:1px solid #e5e7eb;vertical-align:top;line-height:1.45;overflow-wrap:anywhere}
tr:nth-child(odd) td{background:#f8fafc}.par{margin-top:14px;color:#334155;font-size:12px;line-height:1.6;overflow-wrap:anywhere}.par b{color:#475569}
.memo{margin:12px 0 0;font-size:15px;line-height:1.55;white-space:pre-wrap}.cover{min-height:420px;padding-top:150px}.cover h1{font-size:42px;margin:0 0 14px}.cover p{font-size:18px;color:#64748b}
.bar{position:fixed;right:14px;bottom:12px;z-index:20;background:rgba(17,24,39,.82);color:#fff;border-radius:9px;padding:5px 6px;font-size:13px;display:none}
.bar button{font:inherit;color:#fff;background:transparent;border:0;border-radius:6px;padding:5px 10px;cursor:pointer}.bar button:hover,.bar button:focus{background:rgba(255,255,255,.2)}
.js .bar{display:block}.show{overflow:hidden;background:#fff}.show .page{display:none;margin:0;max-width:none;width:100%;height:100vh;box-shadow:none;overflow:auto}.show .page.on{display:block}
.show .cover{padding-top:32vh}
@page{size:13.333in 7.5in;margin:0}
@media print{html,body{background:#fff}.bar{display:none!important}.show{overflow:visible}.page,.show .page{display:block!important;box-shadow:none;margin:0;max-width:none;height:7.4in;overflow:hidden;page-break-after:always;break-after:page}}
@media (max-width:760px){.row{display:block}.row .side{margin:14px 0 0}.page{padding:16px}}
"""

_JS = r"""
(function () {
  var b = document.body, pages = Array.prototype.slice.call(document.querySelectorAll('.page')), now = 0, on = false, bar = document.querySelector('.bar'), num = bar.querySelector('.num');
  function fit() {                                                   // 一頁剛好放得下：圖照剩下的高度縮
    pages.forEach(function (p) {
      var h = p.querySelector('.hold'), side = p.querySelector('.side'); if (!h) return;
      h.style.maxWidth = ''; if (side) { side.style.maxHeight = ''; side.style.overflow = ''; }
      if (on && p.className.indexOf('on') >= 0) {
        var memo = p.querySelector('.memo'), room = window.innerHeight - (h.getBoundingClientRect().top - p.getBoundingClientRect().top) - (memo ? memo.offsetHeight + 14 : 0) - 30;
        h.style.maxWidth = Math.max(240, room * parseFloat(h.getAttribute('data-ratio'))) + 'px';
        if (side) { side.style.maxHeight = room + 'px'; side.style.overflow = 'auto'; }        // 結果很多：右邊自己捲，備註留在畫面上
      }
    });
    (window.ltaFigures || []).forEach(function (f) { if (f) f.layout(); });
  }
  function go(k) { now = Math.max(0, Math.min(pages.length - 1, k)); pages.forEach(function (p, i) { p.className = p.className.replace(/ ?\bon\b/g, '') + (i === now ? ' on' : ''); }); num.textContent = (now + 1) + ' / ' + pages.length; if (!on) pages[now].scrollIntoView(); fit(); }
  function mode(v) { on = v; b.className = 'js' + (v ? ' show' : ''); bar.querySelector('.mode').textContent = v ? '全部列出' : '一頁一頁放'; go(now); }
  function full() { var d = document, e = d.documentElement, is = d.fullscreenElement || d.webkitFullscreenElement || d.msFullscreenElement; if (is) (d.exitFullscreen || d.webkitExitFullscreen || d.msExitFullscreen).call(d); else (e.requestFullscreen || e.webkitRequestFullscreen || e.msRequestFullscreen || function () {}).call(e); }
  bar.querySelector('.prev').onclick = function () { go(now - 1); }; bar.querySelector('.next').onclick = function () { go(now + 1); };
  bar.querySelector('.mode').onclick = function () { mode(!on); }; bar.querySelector('.full').onclick = full;
  document.addEventListener('keydown', function (e) {
    var k = e.key || '', c = e.keyCode;
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (k === 'ArrowRight' || k === 'PageDown' || c === 39 || c === 34 || (c === 32 && on && (!document.activeElement || document.activeElement.tagName !== 'BUTTON'))) go(now + 1);
    else if (k === 'ArrowLeft' || k === 'PageUp' || c === 37 || c === 33) go(now - 1);
    else if (c === 36) go(0); else if (c === 35) go(pages.length - 1); else if (k === 'f' || k === 'F') full(); else return;
    e.preventDefault();
  });
  var from = null;                                                   // 手機、平板：左右滑換頁（圖正在放大、兩指縮放的時候不算）
  document.addEventListener('touchstart', function (e) { from = e.touches.length === 1 && on ? [e.touches[0].clientX, e.touches[0].clientY] : null; }, { passive: true });
  document.addEventListener('touchmove', function (e) { if (e.touches.length > 1 || document.querySelector('.ltahold')) from = null; }, { passive: true });
  document.addEventListener('touchend', function (e) {
    if (!from) return;
    var t = e.changedTouches[0], dx = t.clientX - from[0], dy = t.clientY - from[1]; from = null;
    if (Math.abs(dx) > 60 && Math.abs(dx) > 2.2 * Math.abs(dy)) go(now + (dx < 0 ? 1 : -1));
  });
  window.addEventListener('resize', fit); window.addEventListener('load', fit); mode(true);
})();
"""


def to_html(path, pages, title="LowTempAnalysis 圖", who="", live=True):
    """一個檔案：瀏覽器打開就能一頁一頁放（← →、F 全螢幕），也可以列印；live：圖可以縮放、看數值（把圖上的數據放進檔案）。"""
    from . import htmlfig as HF
    e = lambda v: html.escape(_words(v))                                                    # noqa: E731
    big, small = _cover(pages, title, who)
    out = [f"<!DOCTYPE html><html lang='zh-Hant'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>{html.escape(big)}</title>"
           f"<style>{_CSS}{HF.CSS}</style></head><body><section class='page cover'><h1>{html.escape(big)}</h1><p>{html.escape(small)}</p></section>"]
    any_live = False
    for p in pages:
        with open(p["png"], "rb") as f:
            png = f.read()
        from .pptx import image_size
        pw, ph = image_size(p["png"])
        name, spec = e(p.get("title") or "圖"), p.get("spec") if live else None
        any_live = any_live or bool(spec)
        pic = HF.block(spec, png, _words(p.get("title") or "圖"), bare=True) if spec else f"<img src='data:image/png;base64,{base64.b64encode(png).decode('ascii')}' alt='{name}'>"
        side = ""
        if p.get("cards"):
            side += "<table><tr><th colspan='2'>結果</th></tr>" + "".join(f"<tr><td>{e(a)}</td><td>{e(b)}</td></tr>" for a, b in p["cards"]) + "</table>"
        if p.get("params"):
            side += "<div class='par'><b>改過的參數</b><br>" + "<br>".join(f"{e(k)} = {e(v)}" for k, v in p["params"]) + "</div>"
        out.append(f"<section class='page'><h2>{name}</h2>" + (f"<p class='small'>{e(p['sub'])}</p>" if p.get("sub") else "") +
                   f"<div class='row'><div class='pic'><div class='hold' data-ratio='{pw / max(ph, 1):.4f}'>{pic}</div></div>" + (f"<div class='side'>{side}</div>" if side else "") + "</div>" +
                   (f"<p class='memo'>{html.escape(clean(p['note']).strip())}</p>" if str(p.get("note") or "").strip() else "") + "</section>")
    out.append("<div class='bar'><button type='button' class='prev' title='上一頁（←）'>‹</button><span class='num'></span><button type='button' class='next' title='下一頁（→、空白鍵）'>›</button>"
               "<button type='button' class='full' title='全螢幕（F）'>全螢幕</button><button type='button' class='mode'>全部列出</button></div>")
    out.append((f"<script>{HF.JS}\n{HF.START}</script>" if any_live else "") + f"<script>{_JS}</script></body></html>")
    with open(path, "w", encoding="utf-8") as f:
        f.write("".join(out))


# ---------------------------------------------------------------- 存檔
def _elsewhere():
    """原本的地方存不進去時依序試哪裡。"""
    from .paths import user_dir
    home = os.path.expanduser("~")
    return [d for d in (os.path.join(home, "Desktop"), os.path.join(home, "Documents"), home, os.path.join(user_dir(), "output"))]


def put(tmp, path, elsewhere=None):
    """做好的檔案 tmp 放到 path；放不進去就換名字、換地方。回傳 (真正的位置, 為什麼換（沒換 = ""）)。不會蓋掉別的檔案（只蓋使用者自己選的那一個）。"""
    path = os.path.abspath(path)
    stem, ext = os.path.splitext(os.path.basename(path))

    def try_(dst):
        part = f"{dst}.{os.getpid()}.part"
        try:
            shutil.copyfile(tmp, part)
            os.replace(part, dst)
            return ""
        except OSError as err:
            return str(getattr(err, "strerror", "") or err) or "存不進去"
        finally:
            if os.path.exists(part):
                try:
                    os.remove(part)
                except OSError:
                    pass
    free = lambda d: next(q for q in (os.path.join(d, f"{stem}{'' if k == 1 else f'_{k}'}{ext}") for k in range(1, 1000)) if not os.path.exists(q))      # noqa: E731
    first = try_(path)
    if not first:
        return path, ""
    here = os.path.dirname(path)
    if os.path.isdir(here) and os.path.exists(path):
        dst = free(here)
        if not try_(dst):
            return dst, f"「{stem}{ext}」正在別的程式裡開著（例如 PowerPoint），改存成「{os.path.basename(dst)}」"
    spots = list(_elsewhere() if elsewhere is None else elsewhere)
    for d in spots:
        if not os.path.isdir(d):
            if d != spots[-1]:                                  # 沒有桌面的電腦（搬到 OneDrive）不要幫它建一個
                continue
            try:
                os.makedirs(d, exist_ok=True)
            except OSError:
                continue
        dst = free(d)
        if not try_(dst):
            return dst, f"「{here}」不能寫（{first}），改存到「{d}」"
    raise CannotSave(f"存不進「{here}」（{first}），桌面和文件也不行：換一個資料夾再試")


def write(path, pages, title="LowTempAnalysis 圖", who="", live=True, elsewhere=None):
    """照副檔名輸出（.pptx、.pdf、.html）。回傳 (真正的位置, 頁數, 為什麼換了名字或位置)。"""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".htm":
        ext = ".html"
    if ext not in KINDS:
        path, ext = path + ".pptx", ".pptx"
    work = TMP.mkdtemp("lta_deck_")
    try:
        tmp = os.path.join(work, "deck" + ext)
        if ext == ".pptx":
            to_pptx(tmp, pages, title, who)
        elif ext == ".pdf":
            to_pdf(tmp, pages, title, who)
        else:
            to_html(tmp, pages, title, who, live)
        dst, why = put(tmp, path, elsewhere)
    finally:
        TMP.remove(work)
    return dst, len(pages) + 1, why
