"""把圖片放進系統剪貼簿（Ctrl+C 複製圖 → 直接貼到 PowerPoint / Word / OneNote）。

Windows：同時放 PNG（保留解析度、透明度）與 CF_DIB（舊程式也能貼）。
macOS：osascript 設定 «class PNGf»。
Linux：xclip / wl-copy（有裝才行）。
回傳 (ok, 說明文字)。"""
from ..core.quiet import swallowed as _swallowed
import os
import subprocess
import sys


def copy_image(path, svg=None, pdf=None):
    """把 PNG 檔（＋可選的向量圖 SVG / PDF）放進剪貼簿；回傳 (ok, msg)。"""
    if not os.path.isfile(path):
        return False, "找不到暫存圖檔"
    try:
        if sys.platform.startswith("win"):
            return _copy_windows(path, svg)
        if sys.platform == "darwin":
            return _copy_mac(path, pdf)
        return _copy_linux(path, svg)
    except Exception as e:                      # 剪貼簿失敗不能讓主程式掛掉
        return False, f"複製失敗：{e}"


# ---------------------------------------------------------------- Windows
def _dib_bytes(path):
    """PNG → CF_DIB 內容（BITMAPINFOHEADER + 由下往上的 24-bit 像素）；透明處補白色。"""
    from PIL import Image
    import io
    im = Image.open(path)
    dpi = im.info.get("dpi", (96, 96))
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.split()[-1])
        im = bg
    else:
        im = im.convert("RGB")
    buf = io.BytesIO()
    im.save(buf, "BMP", dpi=tuple(int(round(d)) for d in dpi[:2]))
    return buf.getvalue()[14:]                  # 去掉 14 bytes 的 BITMAPFILEHEADER 就是 DIB


def _copy_windows(path, svg=None):
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
    user32.RegisterClipboardFormatW.restype = wintypes.UINT
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    GMEM_MOVEABLE, CF_DIB = 0x0002, 8

    with open(path, "rb") as f:
        png = f.read()
    blobs = [(user32.RegisterClipboardFormatW("PNG"), png)]
    if svg and os.path.isfile(svg):                # Office 365 認得 image/svg+xml，貼上就是向量圖
        with open(svg, "rb") as f:
            blobs.insert(0, (user32.RegisterClipboardFormatW("image/svg+xml"), f.read()))
    try:
        blobs.append((CF_DIB, _dib_bytes(path)))
    except Exception:
        _swallowed()                                    # 沒有 PIL 也至少有 PNG

    def _global(data):
        h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not h:
            raise OSError("GlobalAlloc 失敗")
        p = kernel32.GlobalLock(h)
        ctypes.memmove(p, data, len(data))
        kernel32.GlobalUnlock(h)
        return h

    import time
    for _ in range(10):                         # 別的程式正開著剪貼簿時稍等再試
        if user32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        return False, "剪貼簿被別的程式占用，請再按一次"
    try:
        user32.EmptyClipboard()
        n = 0
        for fmt, data in blobs:
            h = _global(data)
            if user32.SetClipboardData(fmt, h):
                n += 1                          # 成功後記憶體歸系統管，不能自己 free
            else:
                kernel32.GlobalFree(h)
        if not n:
            return False, "SetClipboardData 失敗"
    finally:
        user32.CloseClipboard()
    return True, "已複製到剪貼簿"


# ---------------------------------------------------------------- macOS / Linux
def _copy_mac(path, pdf=None):
    def q(p):
        return os.path.abspath(p).replace("\\", "\\\\").replace('"', '\\"')
    png = f'(read (POSIX file "{q(path)}") as «class PNGf»)'
    scripts = []
    if pdf and os.path.isfile(pdf):
        vec = f'(read (POSIX file "{q(pdf)}") as «class PDF »)'
        scripts += [f"set the clipboard to {{«class PDF »:{vec}, «class PNGf»:{png}}}",
                    f"set the clipboard to {vec}"]
    scripts.append(f"set the clipboard to {png}")
    err = ""
    for script in scripts:
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=15)
        if r.returncode == 0:
            return True, "已複製到剪貼簿"
        err = (r.stderr or "osascript 失敗").strip()
    return False, err


def _copy_linux(path, svg=None):
    import shutil
    src, mime = (svg, "image/svg+xml") if svg and os.path.isfile(svg) else (path, "image/png")
    for cmd in (["wl-copy", "--type", mime],
                ["xclip", "-selection", "clipboard", "-t", mime, "-i"]):
        if shutil.which(cmd[0]):
            with open(src, "rb") as f:
                r = subprocess.run(cmd, stdin=f, capture_output=True, timeout=15)
            if r.returncode == 0:
                return True, "已複製到剪貼簿"
    return False, "這台電腦沒有 xclip / wl-copy，無法放圖片到剪貼簿"
