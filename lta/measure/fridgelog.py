"""讀 BlueFors 的溫度紀錄（Fridge log）：只讀、不寫，標準函式庫就夠（量測電腦的 qcodes 環境不能裝東西）。

位置：預設 `%USERPROFILE%\\SynologyDrive\\02 Data\\Fridge log`（量測電腦、Yeep 的電腦都是這個結構，只差帳號）；
設定 `instruments.json` 的 "fridge_log" 可以改；測試用環境變數 LTM_FRIDGE_LOG。

格式（2026-12-21 對過 BF1 的紀錄和 BlueFors 控制軟體的畫面）：
- 每天一個資料夾 `YY-MM-DD`（例 26-12-20），檔名 `CH9 T 26-12-20.log`（溫度 K）、`CH9 R …`（電阻 Ω）。
- 每行 `DD-MM-YY,hh:mm:ss,數值`：**行內的日期是日-月-年，資料夾是年-月-日**。每分鐘一筆，本地時間。
- 通道（使用者確認）：C1 50K、C2 4K、C3 磁鐵、C5 still、C6 MXC、**C9 FSE = 樣品 holder 的溫度**。
  （實驗室舊的 BlueFors 驅動程式設定把 still／MXC 寫反了，不要照抄。）

Synology Drive 是隨選同步：讀當天的檔會觸發下載、可能慢幾秒；讀不到一律回 None，不能讓量測卡住。
"""
from __future__ import annotations

import datetime as dt
import os

ENV = "LTM_FRIDGE_LOG"
CHANNELS = {
    "CH9": "樣品（FSE）",
    "CH6": "MXC",
    "CH5": "still",
    "CH3": "磁鐵",
    "CH2": "4K",
    "CH1": "50K",
}
SAMPLE = "CH9"
STALE_S = 10 * 60          # 超過 10 分鐘沒有新的一筆 = 過期（紀錄每分鐘一筆，同步再慢幾分鐘）
TAIL_BYTES = 4096


def candidates():
    """可能的位置（依序）：環境變數 → 使用者資料夾的 SynologyDrive → C:\\SynologyDrive。"""
    out = []
    if os.environ.get(ENV):
        out.append(os.environ[ENV])
    home = os.path.expanduser("~")
    for base in (os.path.join(home, "SynologyDrive"), "C:\\SynologyDrive"):
        out.append(os.path.join(base, "02 Data", "Fridge log"))
        out.append(os.path.join(base, "09 Data", "Fridge log"))     # 舊的 init 檔寫的位置
    return out


def find_dir(cfg=None):
    """回傳 Fridge log 資料夾（找不到 None）。設定裡的位置優先。"""
    want = (cfg or {}).get("fridge_log") if isinstance(cfg, dict) else None
    for p in ([want] if want else []) + candidates():
        if p and os.path.isdir(p):
            return p
    return None


def day_folder(day):
    return day.strftime("%y-%m-%d")


def file_for(root, channel, day, kind="T"):
    d = day_folder(day)
    return os.path.join(root, d, f"{channel} {kind} {d}.log")


def parse_line(line):
    """`20-12-26,00:00:46,9.07e-01` → (datetime, 數值)；格式不對 → None。"""
    parts = line.strip().split(",")
    if len(parts) < 3:
        return None
    try:
        t = dt.datetime.strptime(parts[0].strip() + " " + parts[1].strip(), "%d-%m-%y %H:%M:%S")
        return t, float(parts[2])
    except ValueError:
        return None


def _tail_lines(path, nbytes=TAIL_BYTES):
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(0, size - nbytes))
        data = f.read().decode("utf-8", errors="replace")
    lines = data.splitlines()
    return lines[1:] if size > nbytes else lines      # 第一行可能被切一半


def latest(root, channel=SAMPLE, now=None, kind="T"):
    """最新的一筆：{"value", "time", "age_s", "stale", "file"}；讀不到 None。今天沒有就看昨天（剛過午夜）。"""
    if not root:
        return None
    now = now or dt.datetime.now()
    for day in (now.date(), now.date() - dt.timedelta(days=1)):
        p = file_for(root, channel, day, kind)
        try:
            lines = _tail_lines(p)
        except OSError:
            continue
        for ln in reversed(lines):
            got = parse_line(ln)
            if got:
                t, v = got
                age = (now - t).total_seconds()
                return {"value": v, "time": t, "age_s": age, "stale": age > STALE_S, "file": p}
    return None


def recent(root, n=30, channel=SAMPLE, now=None, kind="T"):
    """最近 n 筆 [(datetime, 數值)]（舊 → 新；控制台的小趨勢線用，v2.108.0）。只讀檔案尾巴；今天不夠就補昨天的。讀不到回 []。"""
    if not root:
        return []
    now = now or dt.datetime.now()
    out = []
    for day in (now.date(), now.date() - dt.timedelta(days=1)):
        try:
            lines = _tail_lines(file_for(root, channel, day, kind))
        except OSError:
            continue
        got = [g for g in (parse_line(ln) for ln in lines) if g]
        out = got + out
        if len(out) >= n:
            break
    return out[-n:]


def read_day(root, channel, day, kind="T"):
    """一整天的紀錄 [(datetime, 數值)]（給 run 前後的溫度、之後畫圖用）。讀不到回 []。"""
    out = []
    try:
        with open(file_for(root, channel, day, kind), encoding="utf-8", errors="replace") as f:
            for ln in f:
                got = parse_line(ln)
                if got:
                    out.append(got)
    except OSError:
        pass
    return out


def value_at(root, channel, when, max_gap_s=180.0):
    """某個時間點的溫度（最接近的一筆，差超過 max_gap_s 就算沒有）。"""
    rows = read_day(root, channel, when.date())
    if when.hour == 0:
        rows = read_day(root, channel, when.date() - dt.timedelta(days=1)) + rows
    best = None
    for t, v in rows:
        gap = abs((t - when).total_seconds())
        if best is None or gap < best[0]:
            best = (gap, v)
    if best is None or best[0] > max_gap_s:
        return None
    return best[1]


def fmt_temp(v):
    if v is None:
        return "—"
    if v < 1:
        return f"{v * 1e3:.3g} mK"
    return f"{v:.4g} K"


def fmt_age(s):
    if s is None:
        return ""
    if s < 90:
        return "剛剛"
    if s < 3600:
        return f"{s / 60:.0f} 分鐘前"
    if s < 86400 * 2:
        return f"{s / 3600:.1f} 小時前"
    return f"{s / 86400:.0f} 天前"


def summary(root, now=None):
    """控制台上方那一行：`樣品 52 mK（剛剛）　MXC 7.8 mK　still 906 mK`。"""
    if not root:
        return "溫度：找不到 Fridge log 資料夾"
    parts = []
    for ch in ("CH9", "CH6", "CH5"):
        got = latest(root, ch, now=now)
        name = CHANNELS[ch]
        if got is None:
            parts.append(f"{name} —")
            continue
        s = f"{name} {fmt_temp(got['value'])}"
        if ch == SAMPLE:
            s += "（" + ("⚠ 過期：" if got["stale"] else "") + fmt_age(got["age_s"]) + "）"
        parts.append(s)
    return "　".join(parts)
