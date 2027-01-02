# LowTempAnalysis 開發說明

給要修改程式的人（以及 AI 工具）看的：架構、資料夾、怎麼測試、怎麼發佈。
一般使用方式請看根目錄的 `README.md`；加新分析功能請看 `擴充指南.md`。
**每次改程式前先讀 `docs/worklog.md`（開發紀錄），改完記進去。**

## 架構

```
qcodes .db ──▶ core/db.py（QDB：唯讀、量測寫入中會自動重試）
                 │  RunInfo（run_id、GUID、量測描述、掃描軸、量測值…）
                 ▼
         core/registry.py（Item、P 參數、@analysis 註冊）
                 │
     ┌───────────┴───────────┐
analysis1d/*.py         analysis2d/*.py       ← 一個功能一個檔案，回傳 Result（文字、卡片、匯出、互動）
     └───────────┬───────────┘
                 ▼
          gui/app.py（介面）── 存圖 / CSV ──▶ core/results.py（*.mtres.json，schema 2）
                 │                              core/identity.py（共用身分檔）
                 ├── ai/（AI 連線：MCP，只聽 127.0.0.1）
                 └── batch/（批次分析：jobs/*.toml）
```

- **主視窗分成幾個檔（mixin）**：`gui/app.py` 的 `App` 繼承 `RunsMixin`（`app_runs.py`：run 清單；v2.120.0）、`CondMixin`（`app_cond.py`：外加條件、holder、閘極；v2.120.0）、
  `DbMixin`（`app_db.py`：開資料庫、預先載入、舊電腦模式、量測中自動更新、背景佇列；v2.118.0 搬出來）、
  `RawMixin`（`app_raw.py`：原始資料模式、處理標籤、方法段落）、`OutputMixin`（`app_output.py`：存圖、CSV、結果檔、複製）、`MeasureMixin`（`app_measure.py`）。
  `app.py` 還很大（版面、功能與參數各約四千行），之後一次搬一區：**只搬不改行為**，搬之前先確認和其他 mixin 沒有同名的方法、
  用到的名字都有 import（`App`、app.py 自己的常數要在函式裡才拿，不然循環載入），`DbMixin` 這種原本是 App 自己的方法要排在繼承順序最前面。
- **🔬 量測（v2.88.0）**：`lta/measure/`（從私人 repo LowTempAnalysis-Measure v0.2.0 併進來）。量測引擎 `engine.py` 是另一個程序
  （`python -m lta.measure engine`，127.0.0.1＋金鑰，唯一持有儀器），控制台 `gui.py` 和主視窗只送指令；安全規則在 `safety.py`（純函式）。
  主視窗的入口是 `gui/app_measure.py`（`MeasureMixin`）；上方按鈕只在量測電腦顯示（`measure/presence.py`）。
  v2.89.0：1D 量測 `measure/sweep.py`（範本、檢查、預估，純函式）＋引擎的 `start_sweep`（一點一點設定 → 等 → 讀 → 寫）＋
  `measure/dbwriter.py`（真實：qcodes Measurement；模擬：只寫 LowTempAnalysis 讀得懂的表，不寫進 qcodes 建的 .db）＋
  控制台的 `measure/sweep_ui.py`（表單、即時曲線）；`measure/unlock.py`／`unlock_ui.py` 解鎖精靈；`measure/procs.py` notebook kernel 提醒；
  `measure/client.py` 的 `engine_python()` 真實模式找有 qcodes 的 Python。控制台預設嵌在主視窗（`Console(frame, actions=…)`）。
  v2.92.0：2D（`sweep.check2d`／`estimate2d`、引擎 `_run_sweep2d`）、排隊（引擎 `enqueue`／`queue_start`／`_queue_next`）、
  配方（`sweep_ui.save_recipe`，recipes.json）、`SweepPanel(dim=1|2)`、驗證清單 `measure/verify.py`＋`verify_ui.py`、
  拖曳速度 `gui.bench_drag`、按鈕不用 emoji（`ui.json` 的 plain_labels）。
  v2.148.0：安全停止不等量測那一段（引擎 `_halt`／`_released`／`_stop_lock`，同一時間只有一段在設儀器）、狀態列（`Console.state_text`／
  `outs_text`／`show_strip`，引擎的 `job["phase"]`、`status()["output_on"]`）、開始／停止／進度固定在表單下面（`SweepPanel.act`）、
  範圍連單位（`SweepPanel.range_text`）、重畫間隔跟著畫一次多久（`redraw_gap`）、顏色一律從 `measure/look.py` 的 `c(名字)` 拿（跟主題；
  安全停止的紅色固定）、換外觀時控制台開回來（`app_measure._measure_keep`／`_measure_reopen`）。
  設計決定見 `docs/measure-decisions.md`。
- **單位**（v2.91.0）：.db 裡帶前綴的單位（nA、μV、kOhm、mT…）讀進來就換成 SI（`measurement.base_unit`），之後的分析一律假設 SI；
  原本的單位在 `Dataset.raw_units`。
- **讀資料**：`core/db.py` 直接讀 SQLite，不需要安裝 qcodes；以唯讀模式開啟，不會修改原始資料。
  遇到 `database is locked`（量測程式正在寫入）會等 0.2、0.4、0.8、1.6 秒重試。
- **量測模式**：`core/measurement.py` 判斷 給 I 量 V（4 點）或 給 V 量 I（2 點），功能名稱跟著改寫。
- **分析功能**：`@analysis(...)` 註冊，參數用 `P(...)` 宣告，介面自動產生參數區、說明、Ctrl+K 搜尋。
- **結果檔**：存圖或匯出 CSV 後，依「存圖設定」詢問／自動存一份 `*.mtres.json`（格式見 `docs/data-format.md`）。
- **命令列開啟**：`core/openrun.py` 解析 `--db`、`--run`、`--guid`，`gui/launcher.py` 開啟後由 `App._apply_open_request` 選 run。

## 資料夾

| 位置 | 內容 |
|---|---|
| `lta/core/` | 資料層：讀 .db、量測模式、參數註冊、快取、結果檔、身分檔、命令列開啟 |
| `lta/analysis1d/`、`lta/analysis2d/` | 分析功能（一個功能一個檔案；`_template.py` 是範本） |
| `lta/gui/` | 分析介面（`app.py` 主視窗、`launcher.py` 啟動畫面、`guide.py` 說明與 Ctrl+K） |
| `lta/batch/` | 批次分析（`jobs/*.toml` → 一次產生所有圖和 `index.html`） |
| `lta/api.py` | v2.77.0：Jupyter / 自己的程式畫出和介面一樣的圖（`api.plot`、`api.data`；不碰 tkinter）。介面「📜 複製成 Python 程式碼」產生的程式用它（`core/codegen.py`） |
| `%LOCALAPPDATA%\LowTempAnalysis\range_cache\` | v2.77.0：算好的掃描範圍（照 GUID ＋ 點數，`core/rangecache.py`）；刪掉沒關係，下次開資料庫重算 |
| `lta/measure/` | v2.88.0：🔬 量測（引擎、模擬儀器、安全、設定、授權、量測電腦檢查、溫度紀錄、range／gain、控制台）；自我測試名稱都是「量測：…」 |
| `%LOCALAPPDATA%\LowTempAnalysis\measure\` | 量測的設定、儀器位址、授權檔、引擎連線資訊（`measure/paths.py`）；不進 repo |
| `lta/ai/` | AI 連線（MCP 伺服器、工具清單、權限） |
| `lta/selftest.py` | 自我測試（合成資料 + 開視窗的 GUI 測試） |
| `lta/updater.py`、`lta/signing.py`、`lta/release_check.py` | 收更新、簽章、發佈前檢查、自動更新 |
| `.github/workflows/test.yml` | 雲端測試（推到 pending、main、ci-check 時執行） |
| `%LOCALAPPDATA%\LowTempAnalysis\`（Mac：`~/Library/Application Support/LowTempAnalysis/`） | 每台電腦自己的設定（settings.toml、介面設定、簽章私鑰、log）；位置只由 `lta/core/paths.py` 決定 |
| `%LOCALAPPDATA%\LowTempAnalysis\plugins\` | 外部擴充（自己加的分析 .py，自動更新不會蓋掉；`registry.load_plugins`，見 `擴充指南.md` 4.1） |
| `%LOCALAPPDATA%\Yeep\identity.json` | 所有 Yeep 軟體共用的使用者身分 |

## 怎麼測試

```
python -m lta selftest            # 全部（含開視窗的 GUI 測試），約 1–3 分鐘
python -c "import sys; sys.path.insert(0,'.'); from lta import selftest as S; S.main(gui=False)"
python -m lta screenshot shots/1366x768_125 --size 1366x768 --scale 1.25   # 截圖檢查文字有沒有被切掉
python -m lta perf --size 1366x768 --scale 1.25                            # 介面操作效能
```

- 只用合成資料：`selftest.make_db()` 產生 qcodes 0.38 格式的小資料庫（含 GUID）。
- 雲端（GitHub Actions）整套跑四台：Windows 3.11（中文 cp950、用 bat 啟動）、Windows 3.13、Mac 3.12、Windows 3.9（量測電腦的版本，numpy 1.x）；
  另外一台截圖、量效能；兩台跑收更新時的輕量測試（`selftest --light`）：Windows 縮放 150 %、Linux 4K 螢幕縮放 200 %。

## 怎麼發佈

```
Claude 推到 pending → 雲端測試全過 → 使用者雙擊 收更新.bat → 舊版檢查新版 → 發佈前檢查 → 輕量測試（full = 整套） → 簽章 → main
```

- 每一版推 pending 之前跑 `python tools/compare_numbers.py`：和上一版比每個功能的數字，結果寫進更新說明「數字：…」（v2.191.0；沒跑自我測試會擋）。
- 再照 `tools/old_env.py` 開頭的做法，在 Python 3.9＋matplotlib 3.5（和量測電腦一樣）把視窗測試的前後兩半跑過，推之前 `python tools/old_env.py --check` 要是 ✓（v2.192.0；記的是程式的指紋，跑完又改了要重跑，推上 pending 沒跑過雲端會擋）。
- 雲端把整套測試分四台同時跑（`selftest --part 1/4`～`4/4`，照名字自動分；本機要分兩個視窗跑就用 `--part 1`、`--part 2`），本機照舊 `python -m lta selftest` 一次跑完。
- 發佈前檢查的項目見 `CLAUDE.md`；沒過會列出原因、還原，不會上傳。
- 同事的軟體只接受用擁有者私鑰簽章的版本（`release_manifest.json` + `.sig`）。
- 詳細步驟（第一次設定、同事怎麼更新、出問題怎麼辦）：`發佈與更新.md`。
