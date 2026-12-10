"""清理暫存（看大小再清）：列出可以清的東西、各有幾個、多大，使用者勾了再清。

  tmp       系統暫存資料夾裡沒在用的 lta_…（超過 1 小時沒動過、不是這次執行建的）       預設勾
  old_logs  %LOCALAPPDATA%\\LowTempAnalysis 的 .log 裡超過 90 天的段落（最近的留著）    預設不勾，列出檔名
  backups   程式資料夾 _backup 裡超過 90 天的舊版本（最新一份一定留著，還原上一版用）   預設不勾，列出檔名

設定、token、簽章私鑰、identity.json、jobs、結果檔都不在這裡（不會被刪）。

  scan(log_dir, backup_dir, tmp_root=None, now=None, old_days=90) → [{"key", "title", "why", "items", "bytes", "n",
                                                                       "default", "names"}]
  delete_groups(groups) → (處理了幾個, 清出多少 bytes, [刪不掉的路徑])
  human(bytes) → "1.2 MB"

依賴：只用標準函式庫和 core/tmpfiles（和 Magic Tool 共用）；不碰 Tk；能在 Python 3.9 跑。
"""
from __future__ import annotations

import os
import shutil

from . import tmpfiles as TMP

PREFIX = "lta_"
OLD_DAYS = TMP.OLD_LOG_DAYS


def human(b) -> str:
    b = float(b)
    for u in ("B", "KB", "MB", "GB"):
        if b < 1024 or u == "GB":
            return f"{b:.0f} {u}" if u == "B" else f"{b:.1f} {u}"
        b /= 1024.0
    return f"{b:.1f} GB"


def scan(log_dir, backup_dir, tmp_root=None, now=None, old_days=OLD_DAYS) -> list:
    out = []
    items = TMP.find_old(PREFIX, TMP.MANUAL_AGE_S, root=tmp_root, now=now)
    out.append({"key": "tmp", "title": "沒在用的暫存", "default": True, "names": [],
                "why": "系統暫存資料夾裡 lta_ 開頭、超過 1 小時沒動過的（以前的測試、存圖預覽、複製圖）",
                "items": items, "bytes": sum(TMP._size(p) for p in items), "n": len(items)})
    items, size, names = [], 0, []
    try:
        logs = sorted(n for n in os.listdir(str(log_dir)) if n.lower().endswith(".log"))
    except OSError:
        logs = []
    for nm in logs:
        p = os.path.join(str(log_dir), nm)
        n_b, b = TMP.old_log_blocks(p, old_days, now)
        if n_b:
            items.append(p)
            size += b
            names.append(f"{nm}：{n_b} 段（{human(b)}）")
    out.append({"key": "old_logs", "title": f"超過 {old_days} 天的錯誤紀錄", "default": False, "names": names,
                "why": f"error.log、crash.log、app.log 裡 {old_days} 天以前的段落；最近的留著，檔案也留著",
                "items": items, "bytes": size, "n": len(items)})
    items = TMP.old_backups(str(backup_dir), old_days, now, keep_newest=1) if backup_dir else []
    sizes = [TMP._size(p) for p in items]
    out.append({"key": "backups", "title": f"超過 {old_days} 天的舊版本備份", "default": False,
                "names": [f"{os.path.basename(p)}（{human(b)}）" for p, b in zip(items, sizes)],
                "why": "收更新前留的 _backup；最新的一份不管多舊都留著（還原上一版用）",
                "items": items, "bytes": sum(sizes), "n": len(items)})
    return out


def delete_groups(groups):
    n, freed, failed = 0, 0, []
    for g in groups:
        for p in g.get("items", []):
            if g.get("key") == "old_logs":
                b = TMP.trim_log_blocks(p)
                if b:
                    n += 1
                    freed += b
                continue
            b = TMP._size(p)
            if os.path.isdir(p):
                shutil.rmtree(p, ignore_errors=True)
            else:
                try:
                    os.remove(p)
                except OSError:
                    pass
            if os.path.exists(p):
                failed.append(p)
            else:
                n += 1
                freed += b
    return n, freed, failed
