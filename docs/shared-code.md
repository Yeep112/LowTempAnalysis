# 兩邊共用的程式碼紀錄（Magic Tool ↔ LowTempAnalysis ↔ yeep-core）

這份檔案在兩個 repo 裡**內容一樣**：`Yeep112/MagicTool` 的 `docs/shared-code.md`、`Yeep112/LowTempAnalysis` 的 `docs/shared-code.md`。
目的：同一段程式碼、同一個檔案格式，不要兩邊各改各的。

**2026-12-12 起共用的程式正本搬到獨立 repo `Yeep112/yeep-core`**（1.0.0，從 Magic Tool v0.63.0 的 `magic/yeep_core/` 抽出來）。
兩個軟體裡的都是**複製來的固定版本**：旁邊的 `_yeep_core.json` 記 yeep-core 的版本和每個檔案的指紋，測試會擋住直接改複製來的檔。

## 規則

1. 下面表格裡的模組，**不要在軟體裡直接改**：先到 `Yeep112/yeep-core` 改、發新版本號（見那個 repo 的 `CLAUDE.md`），
   再用 yeep-core 的 `python tools/vendor.py <位置>` 重新複製到兩個軟體（Magic Tool：`magic/yeep_core`；
   LowTempAnalysis：`lta/core --no-init --modules tmpfiles,testtiming,netstate,sharedqueue,helprefs,hubstatus,ghauth,receivemark,prepush,mcpconfig,yeepmsg,findhelp,sampletags,pptx,telegram,testguard,updategate,hang,tkgc,keyclick`）。
2. 改了之後，**兩個 repo 的 `docs/worklog.md` 都要記一筆**（就算另一邊這次沒跟上，也要記「yeep-core X 改了 ○○，這邊還沒跟上 / 不受影響」），
   並更新這份表格的「最近一次改」和指紋，兩個 repo 的這份檔案一起改。
3. 指紋 = 檔案內容（換行統一成 `\n`）的 SHA-256 前 12 碼（和 `yeep_core.vendor.fingerprint` 一樣）。
   Magic Tool 的 pytest（`tests/test_shared_code.py`）、LowTempAnalysis 的自我測試比對這份紀錄和 `_yeep_core.json`；
   雲端的 `tools/check_shared_remote.py` 比對另一個 repo main / pending 的這份紀錄。

## 共用的程式碼

| 模組 | 正本 | 做什麼 | 另一邊 | 最近一次改 | 指紋 |
|---|---|---|---|---|---|
| `numbering.py` | yeep-core 1.0.0 `yeep_core/numbering.py`（Magic Tool `magic/yeep_core/` 是複製） | 樣品編號：每個使用者的編號系列、簡寫展開（P038,39）、從 .db / 照片檔名找編號（`find_in_name`）、從 `D:\data\<使用者>\` 找使用者（`user_from_path`） | LowTempAnalysis：**還沒用**。之後「樣品資料夾」（從 .db 路徑知道是哪一顆樣品）會用，到時複製成 `lta/core/numbering.py` | Magic Tool v0.54.0 新增 | `4754d2cde218` |
| `tmpfiles.py` | yeep-core 1.0.0 `yeep_core/tmpfiles.py`（Magic Tool `magic/yeep_core/` 是複製） | 暫存資料用完就刪：`mkdtemp(prefix)` 記下來、`remove`、結束時 `cleanup`（atexit）、`sweep_old(prefix)` 清掉超過兩天的殘留（只碰自己的開頭 `magic_` / `lta_`）；`clean()` / `describe()` 給「清理暫存」按鈕（找到幾個、刪了幾個），`empty_tmp=True` 也清空的 `tmpXXXXXXXX`；`old_log_blocks` / `trim_log_blocks`（紀錄檔超過 90 天的段落）、`old_backups`（超過 90 天的備份，最新一份留著） | LowTempAnalysis：**有在用**，一模一樣的 `lta/core/tmpfiles.py`（它的自我測試也比對指紋） | 2026-12-10 加 `clean` / `describe` / 空的 tmp / 舊紀錄段落 / 舊備份（Magic Tool v0.60.0、LowTempAnalysis v2.47.0） | `9bc65e8fd69c` |
| `testtiming.py` | yeep-core 1.0.0 `yeep_core/testtiming.py`（Magic Tool `magic/yeep_core/` 是複製） | 自我測試計時：每一段花多久（巢狀的外層扣掉裡面的）、`summary_lines` 最花時間的 5 項、`eta_minutes` 預計還要幾分鐘（照上次每一項的時間，0.5 ～ 2 倍速度修正）、`lap` 一大段測試裡分段（不用重新縮排）、`load_times` / `save_times` | LowTempAnalysis：**有在用**，一模一樣的 `lta/core/testtiming.py`（它的自我測試也比對指紋） | 2026-12-11 新增（Magic Tool v0.62.0、LowTempAnalysis v2.49.0） | `e7e0027b8918` |
| `netstate.py` | yeep-core 1.0.0 `yeep_core/netstate.py`（Magic Tool `magic/yeep_core/` 是複製） | 網路狀態：`is_offline_error`（分辨沒網路和真的壞了）、`probe`（HEAD GitHub）、`OFFLINE_MSG`；離線模式開關 `offline_mode` / `set_offline_mode`（同一台電腦共用 `%LOCALAPPDATA%\Yeep\network.json`）、`state_text`（狀態列那一句） | LowTempAnalysis：**有在用**，一模一樣的 `lta/core/netstate.py`（原本 v2.47.0 自己寫的，搬到 Magic Tool 當正本） | 2026-12-11 新增（Magic Tool v0.63.0、LowTempAnalysis v2.49.0） | `850db0a98372` |
| `sharedqueue.py` | yeep-core 1.0.0 `yeep_core/sharedqueue.py`（Magic Tool `magic/yeep_core/` 是複製） | 待同步摘要：每個軟體把還沒送出去的寫一份小摘要到 `%LOCALAPPDATA%\Yeep\queues\<軟體>.json`（只有種類、時間、一句說明），別的軟體讀得到（任何一個軟體都看得到全部待送的）；`stale` / `remind_due`（排超過 7 天提醒一次，同一批只提醒一次）、`recovered_text`（「已連線，補送 N 筆」） | LowTempAnalysis：**有在用**，一模一樣的 `lta/core/sharedqueue.py`（它的自我測試也比對指紋） | 2026-12-12 新增（Magic Tool v0.63.0、LowTempAnalysis v2.50.0） | `7aa1eca41645` |
| `helprefs.py` | yeep-core 1.0.0 `yeep_core/helprefs.py`（Magic Tool `magic/yeep_core/` 是複製） | 說明對照介面：原始碼裡「⚙ 設定 → 分頁 →「選項」」這種說明，自我測試打開設定視窗比對分頁、選項真的存在（介面改了說明沒跟著改 → 測試失敗） | LowTempAnalysis：**有在用**，一模一樣的 `lta/core/helprefs.py` | 2026-12-12 新增（Magic Tool v0.63.0、LowTempAnalysis v2.50.0） | `f90342463219` |
| `hubstatus.py` | yeep-core 1.1.1 `yeep_core/hubstatus.py`（Magic Tool `magic/yeep_core/` 是複製） | 寫給 Yeep Hub 卡片的即時數據 `%LOCALAPPDATA%\Yeep\status\<軟體>.json`（items、line、context；`YEEPHUB_STATUS_DIR` 改位置；錯誤一律吞掉） | LowTempAnalysis：**有在用**，一模一樣的 `lta/core/hubstatus.py`（最近分析的檔）；Magic Tool：樣品數、最近一次蝕刻速率 | 2026-12-14 yeep-core 1.1.0 新增、1.1.1 說明補依賴（Magic Tool v0.64.0、LowTempAnalysis v2.52.0） | `711471654183` |
| `yeepmsg.py` | yeep-core 1.7.0 `yeep_core/yeepmsg.py`（Magic Tool `magic/yeep_core/` 是複製） | 軟體之間互傳的小訊息：收件匣 `%LOCALAPPDATA%\Yeep\inbox\<id>\`（open／updated／note／prefs，context 只收名字和編號、7 天過期）、`announce`（認得哪一版的格式，Yeep Hub 體檢比對）、`log`、共用外觀 `read_prefs`／`write_prefs` | LowTempAnalysis：**有在用**（從 Yeep Hub 帶資料打開、新版發佈、跟著 Yeep Hub 的外觀、把樣品傳給 Magic Tool）；Magic Tool：**有在用**（收樣品編號、新版發佈、外觀；v0.65.0 起） | 2026-12-15 yeep-core 1.6.0 新增、1.7.0 多 forget_taken／clear_prefs（LowTempAnalysis v2.55.0、Yeep Hub v0.18.0、Magic Tool v0.65.0） | `cefc3a1e5e9a` |
| `findhelp.py` | yeep-core 1.8.0 `yeep_core/findhelp.py` | 找功能的引擎：同義字（`variants`）、打錯一個字也找得到（`near_in`）、`score` / `search`（標題 3、在哪裡 2、說明 1；用過次數加分）、找不到時 `nearest`、`keys_of`（快捷鍵）、`UseLog`（用了幾次，只存在這台電腦）、`MissLog`（找不到的字） | LowTempAnalysis：**有在用**（v2.67.0，Ctrl+K、F1 搜尋、篩選參數、用了幾次）。Magic Tool：**有在用**（v0.66.0 起 `magic/gui/featuremap.py` 改用它：F1「⌕ 我想要…」搜尋、功能地圖的次數、找不到的字） | 2026-12-17 yeep-core 1.8.0 新增（LowTempAnalysis v2.67.0、Magic Tool v0.66.0） | `fdaf9ddbce06` |
| `sampletags.py` | yeep-core 1.9.0 `yeep_core/sampletags.py` | 樣品的標籤，所有軟體共用：`%LOCALAPPDATA%\Yeep\sample_tags.json`（`{"v": 1, "samples": {"P038": {"tags": [...], "t", "by"}}}`）；`key`（p038 = P038）、`get`、`set_tags`、`add`、`remove`、`all_tags`、`samples_with`；別的軟體改了會重讀、寫的時候只改那一個樣品 | LowTempAnalysis：**有在用**（v2.78.0 起，`lta/core/sampletags.py`；清單右鍵「🏷 標籤…」的樣品標籤）；Magic Tool：**有在用**（v0.68.0 起，樣品頁的標籤） | 2026-12-18 新增（LowTempAnalysis v2.78.0、Magic Tool v0.68.0） | `af2c00442e14` |
| `pptx.py` | yeep-core 1.10.0 `yeep_core/pptx.py` | 不用 python-pptx 的最小 .pptx 產生器（`Deck(author=…)`、`Slide.text/image/table/rect/line`、`save`）；從 Magic Tool 的 `magic/fab/pptx_writer.py` 搬來 | LowTempAnalysis：**有在用**（v2.82.0 起，`lta/core/pptx.py`；🧺 簡報籃）；Magic Tool：**有在用**（v0.69.0 起，`magic/fab/pptx_writer.py` 轉接到 `magic/yeep_core/pptx.py`，匯出 PPT） | 2026-12-18 新增（LowTempAnalysis v2.82.0、Magic Tool v0.69.0） | `3dbacf616add` |
| `telegram.py` | yeep-core 1.12.0 `yeep_core/telegram.py` | 用你自己的 bot 傳訊息給你自己（`%LOCALAPPDATA%\Yeep\telegram.json`，token 在 Windows 用 DPAPI）；`deliver`／`notify` 沒網路先排隊（`telegram_outbox.json`）、`flush` 補傳；`send_photo`／`deliver_photo` 附圖；`get_updates` 讀你傳給 bot 的訊息 | LowTempAnalysis：**有在用**（v2.90.0 起改用複製來的這份，以前是自己的 `lta/core/telegram.py`；量完的 run、批次分析的通知）；Tallomi：**有在用**（1.81.63 起，yeep-core 1.11.0，提醒和傳訊息記帳）；Magic Tool：還沒用 | 2026-12-21 yeep-core 1.11.0 從 LowTempAnalysis 搬過去、1.12.0 加附圖（LowTempAnalysis v2.90.0） | `bfc8682dfcce` |
| `testguard.py` | yeep-core 1.14.0 `yeep_core/testguard.py` | **只給測試用**：測試只能碰暫存資料夾。`guard_receivemark(receivemark)` 讓收更新紀錄（`.git/yeep-receive.json`）碰到暫存以外就直接失敗；1.14.0 起 `guard_shared_data`（樣品標籤、Telegram 設定也只能在暫存裡）；`guard`、`inside_temp`、`allowed()`、`YEEP_TEST_ROOTS` | LowTempAnalysis：**有在用**（v2.109.0 起，自我測試開頭）；Magic Tool：**有在用**（v0.82.0 起，`tests/conftest.py`）；Yeep Hub：v0.38.0 起（`tests/__init__.py`） | 2026-12-22 新增（從 Yeep Hub 的 tests/__init__.py 搬到 yeep-core） | `875715cb47fd` |
| `updategate.py` | yeep-core 1.18.0 `yeep_core/updategate.py` | 收更新時由電腦上現在這一版檢查新版：多了連網、叫別的程式、沒連過的網站、會打開別的 App 的連結，或動到檢查本身 → 列給使用者看，按 Y 才繼續（背景收時跳視窗）。沒有跳過的方法；保護清單在 `tools/gate.json`。`approve`、`look_at`、`ask_window` | LowTempAnalysis：**有在用**（v2.147.0 起，`lta/updater.py` `gate_check`）；Magic Tool：**有在用**（v0.110.0 起，`magic/updater.py` `gate_check`）；Yeep Hub v0.60.0、Daybook v0.19.0、Magpie v0.6.6 起 | 2026-12-31（1.15.0 → 1.18.0，兩邊同時換） | `9a91e0055a61` |
| `hang.py` | yeep-core 1.15.1 `yeep_core/hang.py` | 整個視窗停住再也沒回來（只好強制關掉）：由 Python 內建的看門的寫下停在哪一行，下次打開時交給軟體記（只有檔名、行號、函式名）；`Watch(root, 資料夾, note, name, crash=False, back=False)` | 兩邊 | 2026-12-29 | `8b971c0f73b7` |
| `tkgc.py` | yeep-core 1.19.1 `yeep_core/tkgc.py` | tkinter 的變數、圖（Pillow 的也算）、字型在背景執行緒被回收時先記下來，輪到主執行緒再刪；以前會停下來等，兩邊互等整個軟體卡死。`install()`、`LEFT`、`drain()`、`watch(root)` | 兩邊（從 LowTempAnalysis v2.166.0 的 `lta/gui/tkgc.py` 搬來） | 2026-12-31 新增 | `9f2b396be462` |
| `keyclick.py` | yeep-core 1.20.0 `yeep_core/keyclick.py` | tkinter 用 Frame／Label 拼的「可以點的方塊」，Tab 走得到、Enter 或空白鍵＝點一下、走到時有框、會自己捲進來；`install(root, color)` 一次就好 | LowTempAnalysis：**有在用**（v2.215.0 起，`gui/app.py`）；Magic Tool：在 `magic/yeep_core/` 裡，還沒用（畫布畫的元件用自己的 `magic/gui/keynav.py`） | 2026-12-31 | `638a34826e7b` |
| `ghauth.py` | yeep-core 1.2.0 `yeep_core/ghauth.py`（Magic Tool `magic/yeep_core/` 是複製） | 查 api.github.com 時借用這台電腦已登入 GitHub 的帳號（`git credential fill`，不跳視窗、只放記憶體、只加在 api.github.com；`YEEP_NO_GH_TOKEN=1` 關掉）；`rate_limited` 認得查詢次數用完 | LowTempAnalysis：**有在用**（`updater._get`）；Magic Tool：收更新查 GitHub | 2026-12-14 yeep-core 1.2.0 新增（Magic Tool v0.64.0、LowTempAnalysis v2.52.0） | `00d3fdc28c2b` |
| `receivemark.py` | yeep-core 1.5.0 `yeep_core/receivemark.py`（Magic Tool `magic/yeep_core/` 是複製） | 收更新「正在收」「上次收」的紀錄（開發資料夾的 `.git/yeep-receive.json`）：資料夾雙擊的收更新和 Yeep Hub 的收更新互相提醒，同時收會擋（`Busy`）；1.5.0 起 `finish(tail=)` 存收更新最後幾行 | LowTempAnalysis：**有在用**（`updater.receive`）；Magic Tool：**有在用**（收更新） | 2026-12-14 yeep-core 1.5.0 加最後幾行（Magic Tool v0.64.0、LowTempAnalysis v2.53.0） | `830825604b78` |
| `mcpconfig.py` | yeep-core 1.4.0 `yeep_core/mcpconfig.py`（Magic Tool `magic/yeep_core/` 是複製） | 加進 Claude Desktop 的設定：只動自己那一項、留 .bak、寫完再讀確認（`add_server`／`has_server`）；`claude_running`（Claude Desktop 開著會把設定蓋掉，先請使用者結束） | LowTempAnalysis：**有在用**（`ai/mcp_server.py`、AI 連線視窗）；Magic Tool：**有在用**（`ai/clients.py` 寫完確認、AI 連線視窗） | 2026-12-14 yeep-core 1.4.0 新增（Magic Tool v0.64.0、LowTempAnalysis v2.53.0） | `247734397e7b` |
| `prepush.py` | yeep-core 1.3.0 `yeep_core/prepush.py`（Magic Tool `magic/yeep_core/` 是複製） | 推 pending 之前的檢查：版本號要比 main 新（收過的版號不再推）、接在最新的 pending 和 main 後面 | LowTempAnalysis、Magic Tool：`tools/prepush.py`（Claude 推之前跑） | 2026-12-14 yeep-core 1.3.0 新增（Magic Tool v0.64.0、LowTempAnalysis v2.52.0） | `e66a3d515537` |

其他 yeep_core 模組（settings、identity、journal…）也都在 yeep-core，Magic Tool 整包複製；LowTempAnalysis 目前只複製上面除了 numbering 以外的（numbering 還沒用）。說明：yeep-core 的 `yeep_core/README.md`、Magic Tool 的 `docs/core-modules.md`。

## 兩邊各自寫、但格式要一樣的

這些沒有共用程式碼，但檔案格式兩邊都要讀得懂；改格式時一樣兩個 repo 的 worklog 都記一筆。

| 格式 | Magic Tool | LowTempAnalysis | 說明 |
|---|---|---|---|
| 使用者身分 `%LOCALAPPDATA%\Yeep\identity.json`（`{"name": ...}`，只改 `name`，其他欄位原封不動） | `magic/yeep_core/identity.py` | `lta/core/identity.py` | 兩邊的 CLAUDE.md |
| 結果檔 schema 2（provenance：`qcodes_guid`、`db_path`、`run_id`、`params`、`app`、`app_version`、`user`） | `magic/yeep_core/result.py` | `lta/core/results.py` | LowTempAnalysis `docs/data-format.md` |
| 待同步摘要 `%LOCALAPPDATA%\Yeep\queues\<軟體>.json`（`{"app", "name", "count", "updated", "items": [{"kind", "t", "label"}]}`）、`<軟體>.remind.json`（上次提醒的那一批） | `magic/yeep_core/sharedqueue.py`（`magic`） | `lta/core/sharedqueue.py`（`lta`） | 共用程式碼，格式在那個檔案開頭 |
| 離線模式 `%LOCALAPPDATA%\Yeep\network.json`（`{"offline": true}`，只改 `offline`，其他欄位原封不動） | `magic/yeep_core/netstate.py` | `lta/core/netstate.py` | 同一台電腦的軟體共用一個開關 |
| 樣品的閘極與幾何：樣品紀錄檔（`<樣品資料夾>/<編號>.json`）的 `"gate"`：`{"bg": {"material", "t_nm", "eps", "on"}, "tg": {…，t_nm 空白 = 頂層 hBN}, "w_um", "l_um", "holder": "parallel"|"vertical"|""}` | `magic/fab/gate.py`（寫：樣品頁「✎ 閘極與幾何」；PPMS 讀 W、L） | （還沒讀；之後閘極換算、R□ 可以先帶這裡的值） | 平行板 = y 垂直樣品、垂直板 = z 垂直樣品。本來要放 yeep-core，v0.72.0 那個對話拿不到 yeep-core 的推送權限，先放 Magic Tool |
| 軟體互相呼叫 `yeep://<軟體>/<動作>?參數`、共用路由表 `%LOCALAPPDATA%\Yeep\handlers.json` | （還沒做） | `lta/core/yeepurl.py` | LowTempAnalysis `docs/data-format.md` |

## 紀錄（新的寫在最上面）

- 2026-12-31：yeep-core 1.20.0 新增 `keyclick.py`（LowTempAnalysis v2.215.0 用；Magic Tool v0.127.0 只是一起複製）。
- 2026-12-31：yeep-core 1.19.1 新增 `tkgc.py`；`updategate.py` 從 1.15.0 換到 1.18.0（多認得「會打開別的 App」的連結）。Magic Tool v0.127.0、LowTempAnalysis v2.215.0 同時換，收更新各會問一項「動到檢查本身：updategate.py」。
- 2026-12-18：Magic Tool v0.72.0 新增樣品紀錄檔的 `"gate"`（閘極與幾何），格式記在上面「兩邊各自寫、但格式要一樣的」。LowTempAnalysis 還沒讀；要共用程式碼時搬到 yeep-core（需要 yeep-core 的推送權限）。
- 2026-12-17：yeep-core 1.8.0 新增 `findhelp.py`（找功能的引擎：同義字、打錯一個字、用過次數、找不到的字）。LowTempAnalysis v2.67.0 起 `--modules` 有 findhelp；Magic Tool v0.66.0 整包重新複製 1.8.0，`featuremap.py` 改用它（使用者：兩個軟體的 F1、Ctrl+K 一樣）。兩個 repo 的 worklog 都記了一筆。
- 2026-12-18：yeep-core 1.9.0 新增 `sampletags.py`（樣品的標籤共用；檔案格式 `sample_tags.json`）。LowTempAnalysis v2.78.0 `--modules` 加 sampletags；Magic Tool v0.68.0 整包重新複製 1.9.0。兩個 repo 的 worklog 都記了一筆。
- 2026-12-18：yeep-core 1.10.0 新增 `pptx.py`（簡報產生器共用）。LowTempAnalysis v2.82.0 `--modules` 加 pptx；Magic Tool v0.69.0 整包重新複製 1.10.0、`fab/pptx_writer.py` 改成轉接。兩個 repo 的 worklog 都記了一筆。
- 2026-12-14：yeep-core 1.4.0 新增 `mcpconfig.py`（使用者在 Yeep Hub 按「加進 Claude Desktop」卻被 Claude Desktop 蓋掉）、1.5.0 `receivemark` 存收更新最後幾行（使用者：資料夾雙擊收的那次也要看得到原因）。兩個 repo 都重新複製（LowTempAnalysis v2.53.0、Magic Tool 併進 v0.64.0），worklog 都記了一筆。
- 2026-12-14：yeep-core 1.2.0 新增 `ghauth.py`（使用者同意：查 GitHub API 借用這台電腦已登入的帳號，一小時 5000 次；沒登入的一小時 60 次，Yeep Hub 和收更新一起用完過）。兩個 repo 都重新複製、worklog 都記了一筆。
- 2026-12-14：yeep-core 1.3.0 新增 `receivemark.py`（使用者：以後可能從 Yeep Hub 收、也可能在各資料夾收，一邊收的時候互相提醒）。兩個 repo 都重新複製、worklog 都記了一筆。
- 2026-12-14：yeep-core 1.3.0 再加 `prepush.py`（推 pending 之前的檢查；使用者：收過的版號不要再推）。兩個 repo 都重新複製。
- 2026-12-15：yeep-core 1.6.0 新增、1.7.0 加了一點的 `yeepmsg.py`（軟體之間的小訊息）。LowTempAnalysis v2.54.0 起 `--modules` 有 yeepmsg；Magic Tool v0.65.0 整包重新複製 1.7.0 第一次有它（收樣品編號、新版發佈、共用外觀）。
- 2026-12-14：yeep-core 1.1.0（1.1.1 只補說明）新增 `hubstatus.py`（寫給 Yeep Hub 卡片的即時數據，格式見 Yeep112/YeepHub 的 `docs/integration.md`）。
  Magic Tool 整包重新複製（樣品數、最近一次蝕刻速率），LowTempAnalysis `--modules` 加 hubstatus（最近分析的檔）。兩個 repo 的 worklog 都記了一筆。

- 2026-12-12：整合第 2 階段——共用程式的正本搬到獨立 repo `Yeep112/yeep-core` 1.0.0（從 Magic Tool v0.63.0 的 `magic/yeep_core/` 原封不動抽出，指紋都沒變）。
  Magic Tool v0.64.0 的 `magic/yeep_core/` 換成 vendor 複製的整包（多了 `vendor.py`、`_yeep_core.json`）；LowTempAnalysis v2.51.0 的 `lta/core/` 五個共用模組
  換成 vendor 複製（`_yeep_core.json`）。以後改共用程式先改 yeep-core。兩個 repo 的 worklog 都記了一筆。

- 2026-12-12：新增共用的 `sharedqueue.py`（待同步摘要：兩個軟體互相看得到對方排隊的東西、排超過 7 天提醒一次、恢復連線的提示文字）
  和 `helprefs.py`（說明對照介面的自我測試）。正本在 Magic Tool `yeep_core/`，LowTempAnalysis 複製成 `lta/core/`。
  兩邊的 CI 也會讀對方 repo 的這份紀錄互相比對指紋（`tools/check_shared_remote.py`）。兩個 repo 的 worklog 都記了一筆
  （Magic Tool v0.63.0、LowTempAnalysis v2.50.0）。
- 2026-12-11：新增共用的 `netstate.py`（網路狀態 + 離線模式開關）。原本是 LowTempAnalysis v2.47.0 的 `lta/core/netstate.py`，
  加上離線模式後放到 Magic Tool `yeep_core/` 當正本（Magic Tool v0.63.0 的待送清單 / 離線模式另外在 `magic/core/offline.py`，
  離線模式的開關跟著這份共用的 `network.json`），LowTempAnalysis 換成一模一樣的一份。兩個 repo 的 worklog 都記了一筆。
- 2026-12-11：新增共用的 `testtiming.py`（自我測試計時）。Magic Tool v0.62.0 另一個對話先寫在 `magic/selftest.py` 裡，
  抽出來放進 `yeep_core/`（selftest 改成呼叫它）；LowTempAnalysis 複製成 `lta/core/testtiming.py`，取代自己那份，並用 `lap` 把
  「軟體視窗：開啟並畫圖」分成 35 段計時。兩個 repo 的 worklog 都記了一筆。
- 2026-12-10：`tmpfiles.py` 加 `old_log_blocks` / `trim_log_blocks` / `old_backups`（兩邊「看大小再清」列出超過 90 天的錯誤紀錄段落、舊版本備份，
  預設不勾、列出檔名讓使用者確認）。兩個 repo 的 worklog 都記了一筆。
- 2026-12-10：`tmpfiles.py` 加 `find_old` / `clean` / `describe`（兩邊的「清理暫存」按鈕用）和 `empty_tmp`（空的 `tmpXXXXXXXX` 用 `os.rmdir`，
  有東西就刪不掉）。兩個 repo 的 worklog 都記了一筆。
- 2026-12-10：新增共用的 `tmpfiles.py`（暫存資料用完就刪；使用者要求寫進 repo）。正本在 Magic Tool `magic/yeep_core/`，
  LowTempAnalysis 複製成 `lta/core/tmpfiles.py`（內容一樣）。兩個 repo 的 worklog 都記了一筆（Magic Tool v0.60.0、LowTempAnalysis v2.47.0）。
- 2026-12-07：建立這份紀錄。`numbering.py` 正本在 Magic Tool（v0.54.0 新增），LowTempAnalysis 還沒用。
  兩個 repo 的 worklog 都記了一筆（Magic Tool v0.54.0、LowTempAnalysis v2.47.0）。
- 2026-12-21：yeep-core 1.11.0 把 LowTempAnalysis 的 `telegram.py` 搬過去（Tallomi 1.81.63 用）、1.12.0 加附圖；LowTempAnalysis v2.90.0 `--modules` 加 telegram、自己的那份換成複製來的。Magic Tool 還沒用 telegram，它的這份表格下一版補上這一列（worklog 也要記一筆）。
- 2026-12-22：yeep-core 1.13.0 新增 `testguard.py`（測試只能碰暫存資料夾）。LowTempAnalysis v2.109.0 `--modules` 加 testguard；Magic Tool v0.82.0 整包重新複製 1.13.0（它的這份表格還沒有 testguard、telegram 這兩列，下一版補上）；Yeep Hub v0.38.0。
- 2026-12-22：yeep-core 1.14.0 `testguard.guard_shared_data`（共用資料也只能在暫存裡）。LowTempAnalysis v2.109.0、Magic Tool v0.82.0（都還沒收，併在同一版）重新複製（Yeep Hub 沒有用到這幾個共用資料的模組，留在 1.13.0）；Magic Tool 的這份表格補上 `telegram.py`、`testguard.py` 兩列。
- 2026-12-25：yeep-core 1.15.0 新增 `updategate.py`（舊版檢查新版）。LowTempAnalysis v2.147.0 `--modules` 加 updategate；Magic Tool v0.110.0 整包重新複製（多一個 `netlock.py`，這裡沒有用到）。
- 2026-12-29：yeep-core 1.15.1 新增 `hang.py`（1.15.0 只多這一個檔）。`updategate.py` 先不動：換 1.18 要兩邊同一天一起換。
