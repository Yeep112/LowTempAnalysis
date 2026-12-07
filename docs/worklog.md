# 開發紀錄（給接手的對話 / AI 看）

每次改程式都在這裡記一段：改了什麼、改了哪些檔案、為什麼這樣做、還沒做完的。
**開始改之前先讀這份**，再到 GitHub 看 `pending` 和 `claude/*` 分支有沒有還沒發佈的工作，
新的工作要接在它們後面（不然推 pending 會蓋掉別人的）。
使用者看的更新說明在 `release.json`（`notes` 是這一版、`history` 是以前的版本）；這份寫給開發的人，可以寫技術細節。
最新的寫在最上面。

---

## v2.46.0（推到 pending，等使用者收更新）

接在 main 的 9387e7e（v2.45.0 簽章）後面；推之前 pending 沒有未發佈的工作、也沒有 `claude/*` 分支。

- **開發紀錄**：新增這份 `docs/worklog.md`（和 Magic Tool 同樣的規則）；`CLAUDE.md`、`AGENTS.md` 的共用規則第一條：
  開始改之前先讀這份、看 pending / `claude/*`，改完記進來。`lta/release_check.py` 的 `REQUIRED_DOCS` 加上 `docs/worklog.md`
  （收更新時少了這份就不發佈）；selftest 改成比對 `len(RC.REQUIRED_DOCS)`。
- **Telegram 離線排隊**（使用者的規則：每個功能都要有離線版本）：
  - `lta/core/telegram.py`：`deliver()` 沒網路（`TelegramError` 訊息有「連不上」）→ 存進
    `%LOCALAPPDATA%\Yeep\telegram_outbox.json`（最多 50 則、超過 3 天不補傳）；其他錯誤（token 錯）照樣丟出、不排隊。
    `flush()` 照順序補傳，訊息前面加「（離線時排隊，MM/DD HH:MM 發生）」；`notify()` 改用 `deliver()`。
  - `lta/gui/app.py`：`_notify_finished_runs` 改用 `TG.deliver`，排隊時狀態列說明；`_flush_telegram()` 每 5 分鐘
    （`_auto_update` 的 `_watch_tick % 30 == 1`）有排隊就背景補傳。
  - 測試：`selftest.check_telegram` 加離線排隊、還是沒網路要留著、恢復後照順序補傳、超過 3 天丟掉、token 錯不排隊。

### 還沒做
- 監看程式常駐（`python -m lta monitor`，關掉介面也通知、`/status`）、通知附縮圖、量測整合（等使用者給量測的 code；
  架構討論見下面 v2.45.0 的「之後」）。
- 結果檔帶出樣品資料夾：等 Magic Tool 定好樣品資料夾規則（Magic Tool 的 `magic/yeep_core/numbering.py` 有
  `find_in_name` / `user_from_path` 可以從 db 路徑找樣品編號，之後可以共用）。

---

## v2.45.0（已發佈）

- `lta/core/telegram.py`（新）：Bot API（`getMe` / `getUpdates` / `sendMessage`，用 urllib，不用另外裝套件）；
  token 格式檢查、`redact()` 遮掉任何像 token 的字串；設定存共用的 `%LOCALAPPDATA%\Yeep\telegram.json`，
  Windows 用 DPAPI（ctypes 呼叫 `CryptProtectData`）加密存在 `token_dpapi`，其他系統存 `token` + 權限 600；
  `find_chat()` 從使用者對 bot 按的 Start 找私人聊天的 chat_id；訊息 HTML，`yeep://` 連結放 `<code>`
  （Telegram 不會把自訂開頭的網址變成可以點的連結 → 複製後 Win+R 貼上）。
- `lta/gui/app.py`：`open_telegram()` 設定視窗（① token「連線」② 「找我的帳號」③ 通知開關、傳測試訊息成功順便儲存、移除設定）；
  網路在背景跑 `_bg(work, done)`（結果用 `root.after` 回主執行緒）；`_notify_finished_runs()`：`refresh()` 時比較
  「有 completed_timestamp（duration_s 不是 NaN）」的 run，新量完的通知，一次最多 5 則，開檔時記下 `_tg_done` 不補傳舊的。
- `lta/__main__.py` `cmd_run_all`：做完 `TG.notify("batch", ...)`。
- 使用者的 bot：Yeep 助手（@yeep_assistant_bot）；token 只在使用者電腦，**不要跟使用者要 token**。

### 之後：量測軟體整合（和使用者討論過的方向，還沒開始）
- 放進同一個 repo / 同一套發佈，但**量測、監看各自是獨立的程序**：`python -m lta measure`（用量測電腦有 qcodes 0.38.1 的 Python）、
  `python -m lta monitor`（24 小時、讀 .db 與 Bluefors 溫度、Telegram、`/status`）；分析介面當掉或收更新不能中斷量測。
- 量測範本沿用 `@analysis` / `P(...)` 的寫法（`@measurement`）；儀器上限、安全收尾（停止時 ramp 回 0）；
  AI 連線（MCP）與 Telegram 都**不能控制儀器**，只能看；Bluefors 只讀；量測中延後收更新。
- 量測電腦：116-1（Chrome Remote Desktop），qcodes 0.38.1 + Python 3.9；資料 `D:\data\<使用者>\<樣品編號>\<樣品編號>_<日期>_<序號>.db`；
  Bluefors 兩個網址在實驗室內網（存在設定檔，不寫進程式碼）；使用者自己包的 do1d / do2d 沒有 `set_shapes`。
- 版本順序：①監看（只讀，先做）②量測範本 ③量完自動分析。

---

## v2.44.0（已發佈）

- `lta/core/openrun.py`：`OpenRequest` 加 `result`、`url`；`from_url()`；`resolve_full()`（結果檔 → 資料庫、runs、分析、參數；
  db 搬走了用 GUID 在結果檔附近與 data_root 找；別的軟體的結果檔不重現）。
- `lta/core/yeepurl.py`（新）：`parse` / `build`；共用轉送表 `%LOCALAPPDATA%\Yeep\handlers.json`（每個軟體一行）；
  `register_windows`（HKCU，已經被別的軟體註冊就不搶、`is_lta_command` 認得舊位置的 LTA 才換）、`unregister_windows`（只刪自己的）、
  `dispatch`（不是 lta 的連結轉給 handlers.json 裡的軟體）；`setup_lta()` 啟動 4 秒後背景執行、`install()` 也會跑；
  環境變數 `LTA_NO_YEEP_REGISTER` 讓 GUI 自我測試不動真的登錄。
- `lta/gui/app.py`：`_apply_open_request()` 支援 runs / analysis / params；`restore_params()`（全域參數用 `set_params`、
  逐筆用 `_set_raw` + `_refresh_item_table`）；`open_result_file()`（工具選單、Ctrl+K）；`App(open_request=...)`。
- `lta/gui/launcher.py` `_open_request()`：給別的軟體的 `yeep://` 直接轉送、不開介面；`LowTempAnalysis.pyw --url`、
  `run_analysis.bat` 拖 `.json`。

## v2.43.0（已發佈）：整合準備

- 文件：`CLAUDE.md`、`AGENTS.md`（內容相同）、`docs/README.md`、`docs/data-format.md`。
- `lta/core/results.py`：結果檔 `*.mtres.json` schema 2（provenance：qcodes_guid、db_path、run_id、runs、params、app、
  app_version、user）；`read()` 認得 schema 1、拒絕比自己新的 schema。存圖 / CSV 後 `offer_result_file()` 問要不要存、存在哪
  （`gui_settings["result_file"]`：ask / auto / off，「存圖設定」可以改；`result_dir` 記住上次的資料夾）。
- `lta/core/identity.py`：共用 `%LOCALAPPDATA%\Yeep\identity.json`（只改 name，保留其他軟體的欄位；`YEEP_IDENTITY` 測試用）。
- `lta/core/db.py`：`RunInfo.guid`；`with_lock_retry()`（database is locked 時 0.2 / 0.4 / 0.8 / 1.6 秒重試）；`run_by_guid()`。
- `lta/core/openrun.py`：`--db` / `--run` / `--guid`。
- `lta/release_check.py`：發佈前檢查（noreply email、文件、無 .db / token / IP / Google Sheet 網址），`updater.receive()` 與
  `publish()` 都會跑；簽章 commit 一律用 noreply 身分（`_identity`）。
- `lta/core/minitoml.py`：Python 3.9 沒有 tomllib / tomli 時讀 settings.toml。CI 加「Windows · Python 3.9（numpy 1.x）」。
- selftest 的合成 .db 改成 qcodes 0.38 的 runs 欄位（含 GUID：`selftest.fake_guid`）。

## v2.42.0 以前

只有使用者看的更新說明：`release.json` 的 `history`。主要的設計：分析功能一個檔案一個（`@analysis`、`P(...)`，見 `擴充指南.md`）、
Ic / B₀ 判斷集中在 `lta/analysis2d/_common.py`（門檻 / 斜率 / lock-in 峰值、扣背景 `background_rows`、`background_jumps`）、
座標範圍（自己的 > 套到同類 > 自動）、AI 連線（`lta/ai/`，擁有者可改、其他人只能看）。
