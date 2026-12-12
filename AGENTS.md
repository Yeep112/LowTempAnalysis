# LowTempAnalysis：給 AI 工具（Codex、Cursor、Copilot…）的專案說明

> 內容和 `CLAUDE.md` 相同（兩份一起更新）。

低溫量測分析工具（Python + Tk），讀 qcodes 的 `.db`，分 1D、2D 分析。使用者是實驗室的研究生；
介面、訊息、回覆一律用**繁體中文**（技術名詞、專有名詞可以保留英文）。

## 固定規則（所有 Yeep 軟體共用）

- **開始改之前先讀 `docs/worklog.md`**（開發紀錄），再看 GitHub 上 `pending` 和 `claude/*` 分支有沒有還沒發佈的工作，新的工作接在它們後面；改完把這次改了什麼、改哪些檔案、為什麼、還沒做完的記進 `docs/worklog.md`，讓其他對話看得到。
- **和 Magic Tool 共用的程式碼 / 檔案格式**（例如 Magic Tool 的 `magic/yeep_core/numbering.py`、identity.json、結果檔 schema 2）記在 `docs/shared-code.md`（兩個 repo 一模一樣）：改了要更新那份表格，並在**兩個 repo** 的 `docs/worklog.md` 都記一筆，才不會兩邊各改各的。
  雲端測試會跑 `tools/check_shared_remote.py`：讀另一個 repo main / pending 的 shared-code.md 比對指紋（2026-12-12）。
- **暫存資料用完就刪**（使用者要求）：程式和測試要用暫存資料夾一律用 `lta/core/tmpfiles.py` 的 `mkdtemp("lta_xxx_")`
  （和 Magic Tool 共用的同一份），用完 `remove()`；程式結束時會刪掉沒刪的，軟體開啟、自我測試結束時會清掉以前留下超過兩天的 `lta_*`。
  自我測試會檢查程式裡沒有自己 `tempfile.mkdtemp`、測試完暫存都刪掉了。Claude 在雲端或使用者電腦上測試時留下的東西
  （截圖、log、合成資料、測試用的結果檔或筆記）做完也要刪掉，不要留著。
- **開發途中的測試**（使用者同意，2026-12-11）：改到哪裡就先跑相關的項目（`python -m lta selftest --only 關鍵字,關鍵字`，
  名字含這些字的才跑；載入模組、產生測試資料一定會跑），不用每加一個小功能就整套重跑；一批功能做完才推一次 pending
  （中途不要每個小功能都推，雲端會一直被取消重跑）。**要給使用者收更新的最後那一版一定整套跑**：本機完整自我測試 + 雲端全部平台都過；
  收更新.bat 也照樣整套跑（要省收更新的測試得先問使用者）。`python -m lta selftest --list` 列出所有項目名稱（挑關鍵字用）。
  自我測試結束會列「最花時間的 5 項」，跑的時候寫「預計還要約 N 分鐘」（計時是和 Magic Tool 共用的 `lta/core/testtiming.py`；
  開視窗那一大項用 `_lap("名稱")` 分段，新加的介面測試段落前面也加一行 `_lap`；每項時間記在 `%LOCALAPPDATA%\LowTempAnalysis\selftest_times_gui.json`）。
- 回覆用繁體中文、條列式；每次回答最後附上「目前版本可改進的地方」。
- 在使用者說「開始」或「給更新版」之前只討論，不產生檔案。（2026-12-07 起使用者同意：可以直接做、推新版本，直到使用者說「要等」再停下來討論。）
- 發佈前一定要實際測試：`python -m lta selftest`（含開視窗的 GUI 自我測試）、雲端截圖檢查排版；沒通過不交付。
- 交付時告訴使用者版本號；commit 第一行就是 GitHub Desktop 看到的 Summary，格式「LowTempAnalysis vX.Y.Z：重點」。
- **真實量測資料不進 repo**：自我測試只用程式產生的合成資料（`selftest.make_db`）。
- 設定檔、token、密碼、簽章私鑰存在 `%LOCALAPPDATA%`（Mac：`~/Library/Application Support`），
  不放在程式資料夾、不寫進程式碼；表格網址、儀器 IP 也不寫死。
- 任何要花錢的東西先問使用者，以免費的做法為主。
- 每個功能都要能離線用（使用者常在外面、網路不穩）：要連網的功能（Telegram…）沒網路時先存在本機、連上再補。
  網路判斷和「離線模式」開關是和 Magic Tool 共用的 `lta/core/netstate.py`（同一台電腦共用 `%LOCALAPPDATA%\Yeep\network.json`）；
  離線模式打開時，只有使用者自己按的動作（收更新、立即檢查更新、立刻同步）才連網。狀態列右下角常駐網路狀態（`app.net_lab`）。

## 發佈流程（維持 pending 流程）

```
Claude 推到 pending 分支 → GitHub Actions（Windows 3.11 cp950+bat、Windows 3.13、Mac 3.12、Windows 3.9 量測電腦）
→ 使用者雙擊 D:\LowTempAnalysis\收更新.bat（發佈前檢查 → 自我測試 → 用本機私鑰簽章）→ 發佈到 main
```

- 推之前先 `git fetch`，接在最新的 `origin/main` 後面（main 上會多出「vX 簽章」commit）。
- main 已經是「vX 簽章」→ 新的修改用下一個版本號：`updater.push_history(rel)`，release.json 開新的 notes、日期。
- 不要直接推 main、不要在 GitHub 上按 Merge；簽章私鑰永遠不上 GitHub。
- 推到 pending 後提醒使用者雙擊 `D:\LowTempAnalysis\收更新.bat`。

## 發佈前檢查（`lta/release_check.py`，收更新.bat、publish.bat 都會跑；任何一項沒過就停止並說明原因）

1. 這次要發佈的 commit 作者 email 是 GitHub 的 noreply 地址（收更新自己做的簽章 commit 也一律用 noreply）
2. `CLAUDE.md`、`AGENTS.md`、`docs/README.md`、`docs/data-format.md`、`docs/worklog.md` 都在
3. 要發佈的檔案裡沒有 `.db`、token / 私鑰格式的字串、寫死的 IP（127.0.0.1 除外）、Google Sheet 網址
4. 本機沒有還沒推上 GitHub 的版本
5. 自我測試全部通過

## 資料約定（這一輪起所有軟體遵守）

- 結果檔 `*.mtres.json`（格式 `magic-sample-result`）**schema 2**，含 provenance：
  `qcodes_guid`、`db_path`、`run_id`、`params`（完整分析參數）、`app`、`app_version`、`user`。舊的 schema 1 要讀得到。
  欄位說明：`docs/data-format.md`；程式：`lta/core/results.py`。
- 使用者身分：所有軟體共用 `%LOCALAPPDATA%\Yeep\identity.json`，內容 `{"name": "顯示名稱"}`；
  不存在時才請使用者設定，已存在就直接讀（`lta/core/identity.py`），只改 `name`、其他欄位原封不動。
- 軟體互相呼叫的網址格式 `yeep://<軟體>/<動作>?參數`，例如
  `yeep://lta/open?db=<編碼後路徑>&run=153&guid=<GUID>`。這一輪只先定格式；LowTempAnalysis 先做命令列開啟：
  `LowTempAnalysis --db "<路徑>" --run 153`、`--guid <GUID>`（`lta/core/openrun.py`）。

## 程式規則

- 讀寫文字檔一定寫 `encoding="utf-8"`（繁體中文 Windows 預設 cp950）。
- Tk 只能在主執行緒碰：背景工作的結果用 `self._queue.put(...)` 回到主執行緒再更新畫面。
- 要能在 **Python 3.9**（量測電腦 qcodes 0.38.1）執行：每個檔案開頭 `from __future__ import annotations`，
  不用 `match`、`zip(strict=)`、`tomllib`（要有 tomli 備援）、numpy 2 才有的函式（`np.trapezoid` 要有備援）。
- 新功能要有測試：數值放 `selftest.py` 的 `check_*`，介面流程放 GUI 自我測試（雲端會實際開視窗）。
- 新按鈕要有 `Tooltip`；新的一鍵動作加進 `helptext.ACTIONS` 與 `gui/guide.py`（Ctrl+K 搜尋得到）。
- 改了功能要更新 `release.json` 的 notes，必要時更新 `README.md`、說明卡片。
- AI 連線（MCP）權限：擁有者的電腦可以讀和改（走可以復原的介面路徑）；其他使用者只能看；發佈只有擁有者。

## 常用指令

```
python -m lta selftest                      # 全部自我測試（含開視窗）
python -m lta selftest --only Telegram,暫存  # 開發途中只跑相關的項目（發佈前一定整套跑）
python -c "import sys; sys.path.insert(0,'.'); from lta import selftest as S; S.main(gui=False)"   # 不開視窗
python -m lta screenshot shots/1366x768_125 --size 1366x768 --scale 1.25   # 截圖檢查排版
python -m lta app --db "檔案.db" --run 153  # 開啟並直接選 run
```

更多：`docs/worklog.md`（開發紀錄，先讀）、`docs/README.md`（架構、資料夾、測試、發佈）、`擴充指南.md`（加新分析功能）、`發佈與更新.md`（收更新與自動更新）。
