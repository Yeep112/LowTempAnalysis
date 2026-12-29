# 資料格式

## 1. 結果檔 `*.mtres.json`（格式 `magic-sample-result`，schema 2）

LowTempAnalysis 按「⬇ 存圖」或「CSV」時，可以順便存一份結果檔（每次詢問存在哪；
「⚙ 存圖設定 → 存圖 / CSV 時的結果檔」可以改成自動存在圖旁邊或不存）。
其他 Yeep 軟體（Magic Tool 的樣品紀錄等）讀寫同一個格式。程式：`lta/core/results.py`。

```json
{
  "format": "magic-sample-result",
  "schema": 2,
  "created": "2026-12-07T10:45:12+08:00",
  "provenance": {
    "app": "LowTempAnalysis",
    "app_version": "2.43.0",
    "user": "顯示名稱",
    "db_path": "D:\\data\\<使用者>\\<樣品編號>\\X001.db",
    "run_id": 153,
    "qcodes_guid": "aaaaaaaa-0000-0000-0000-000000000000",
    "runs": [
      {"run_id": 153, "qcodes_guid": "aaaaaaaa-0000-0000-0000-000000000000"},
      {"run_id": 154, "qcodes_guid": "bbbbbbbb-0000-0000-0000-000000000000"}
    ],
    "params": {"ic_method": "電壓門檻 |V − V(0)|", "thr": 0.5, "shift": true}
  },
  "analysis": {"name": "切換電流 Ic vs B（磁場）", "category": "2D"},
  "results": {
    "cards": [{"label": "Ic+ 最大", "value": "1.28 mA"}, {"label": "ΔB", "value": "6.107 mT"}],
    "text": "B₀ = 2.0000 mT（Ic+ max 1.28 mA，扣背景）\n…"
  },
  "files": {"figure": "IV_I+_17_run153_切換電流IcvsB.png", "csv": "…"}
}
```

| 欄位 | 說明 |
|---|---|
| `format` | 固定 `magic-sample-result` |
| `schema` | 2。讀到比自己新的 schema → 請使用者更新軟體 |
| `created` | 建立時間（ISO 8601，含時區） |
| `provenance.app`、`app_version` | 哪個軟體、哪一版算的 |
| `provenance.user` | `identity.json` 的 `name`；沒設定是空字串 |
| `provenance.db_path` | 原始資料的 `.db` 完整路徑（換電腦後可能不同，找資料以 GUID 為準） |
| `provenance.run_id`、`qcodes_guid` | 主要（第一筆）run 的編號與 qcodes GUID |
| `provenance.runs` | 全部用到的 run（多筆分析，例如疊圖） |
| `provenance.params` | 完整的分析參數（介面上每一個參數的值；NaN 存成 null、陣列存成 list） |
| `provenance.preset` | （可有可無，LowTempAnalysis v2.68.0 起）用了哪個「☰ 組合」：`{"name": "小訊號 Ic", "changed": ["thr"]}`；`changed` = 套用組合之後又改過的參數。沒用組合就沒有這欄 |
| `provenance.removed_points` | （可有可無，LowTempAnalysis v2.72.0 起）「⌫ 橡皮擦」拿掉的點：`{"81": {"meas_voltage_Lockin1": [[120, 1.2e-6], …]}}` = run → 量測值 → [原始資料第幾點, 那一點的掃描值]。原始 `.db` 沒有改；沒拿掉點就沒有這欄 |
| `provenance.steps` | （可有可無，LowTempAnalysis v2.195.0 起）算的時候「資料處理」做了哪些步驟：`[{"key": "smooth", "on": true, …}]`，照順序；`[]` = 沒有處理。沒有這欄 = 以前的版本存的，不知道。內容見 `lta/core/pipeline.py` 的 `STEPS` |
| `paper` | （可有可無，LowTempAnalysis v2.194.0 起）「論文圖」視窗存的圖：當時的大小（cm）、字型、框線、每條線、圖例…的設定，重新匯出、開啟結果檔時照這份再做一次。內容見 `lta/gui/paperfig.py` 的 `STYLE`、`FIGURE`；別的軟體可以不管 |
| `provenance.manual_repairs` | （可有可無，LowTempAnalysis v2.139.0 起）「⌫ 修 noise」手動修過的：`{"raw": {"81": {"meas_voltage_K2": [{"op": "smooth", "i": [120, 160], "w": 11}]}}, "figure_only": {線的鍵: [...]}}`。`op`：`cut` 拿掉、`line` 直線補、`smooth` 平滑（`w` 點）、`level` 整段平移、`shift` 整條平移 `dy`（量到的單位，SI；沒有 `i`，v2.140.0）；`i` = 原始資料第幾點到第幾點，色圖用 `box` = [慢軸起, 迄, 快軸起, 迄]。`figure_only` 只改圖，`results` 的數字沒有用到 |
| `analysis.name`、`category` | 分析功能名稱、1D / 2D |
| `results.cards` | 結果卡片上的數字（已含單位的文字）；有些功能會多放不顯示在圖上方的數值（例如「磁場方向並排」每個方向的 `B₀ B⊥（run 50）`、`B_c …`），格式一樣 |
| `results.text` | 文字結果（最多 2 萬字） |
| `files` | 同時存的圖、CSV 檔名（只存檔名；和結果檔放同一個資料夾時用相對路徑找） |

**schema 1**（舊格式，沒有 provenance）照樣讀得到：讀的時候補上空的 `provenance`
（`run_id` = null、其他是空字串 / 空清單），其他欄位照原樣。

**檔名**：`<量測描述>_run153_<分析功能>.mtres.json`（多筆：`run153-160`）；同名時加 ` (2)`、` (3)`，不會蓋掉舊檔。

### 拼圖的設定檔 `*.sheet.json`（只有 LowTempAnalysis 用，v2.195.0 起；v2.197.0 是 version 2，舊的讀得到）

論文圖板資料夾（`01 Figure\paper`）裡，和拼好的 PNG、PDF 同名。`format` 固定 `lta-paper-sheet`；`w` 整張寬（cm）、`mode` = `grid`（照格子排）或 `free`（自由擺）、`style`（整張共用的字型、大小、框線）、
`caption`／`caption_lang`（自己改過的圖說；空的 = 照圖自動寫）。

- 照格子排：`cols` 幾欄、`widths` 每欄寬的比例「2:1」、`heights` 每一列的高、`gap_x`／`gap_y`。自由擺：`h` 整張高（0 = 剛好包住）、`snap`。
- `cells`：`[{"name": 圖板上的名字} 或 {"image": 同資料夾的照片}, "id", "cs"／"rs" 佔幾欄／列, "aspect", "crop" 左上右下各裁幾 %, "box" 自由擺的框 [左, 上, 寬, 高]（cm，座標軸的框，不含外面的字）,
  "z" 疊放, "back" 墊白底, "letter" 要不要編號, "um" 照片一個像素幾 μm（0 = 沒量）, "spec"]`（`spec` = 在拼圖裡另外改過的；null = 跟著圖板上那張）。
- `marks`（標註）：`[{"kind": text／num／arrow／line／box／oval／bar, "on" 跟著哪一格（cell 的 id；0 = 整張）, "x", "y", "x2", "y2", "text", "size", "color", "lw", "um" 比例尺幾 μm…}]`；
  跟著格子的座標 = 在那個框裡的比例（照片 = 沒有裁的整張照片裡的比例），沒有跟的 = 整張的 cm，左上角都是 0。

程式：`lta/gui/papersheet.py`、`papermarks.py`。別的軟體不用管。

## 2. 共用身分檔 `identity.json`

| 系統 | 位置 |
|---|---|
| Windows | `%LOCALAPPDATA%\Yeep\identity.json` |
| Mac | `~/Library/Application Support/Yeep/identity.json` |
| Linux | `~/.local/share/Yeep/identity.json` |

內容 `{"name": "顯示名稱"}`。已存在就直接讀；不存在時，LowTempAnalysis 在第一次存結果檔時請使用者輸入。
只改 `name`，其他軟體加的欄位原封不動。測試時可以用環境變數 `YEEP_IDENTITY` 指定別的檔案。

## 3. qcodes `.db` 的相容性（qcodes 0.38）

LowTempAnalysis 直接用 SQLite 讀，不需要安裝 qcodes，以唯讀模式開啟、不修改檔案。用到的表格與欄位：

| 表格 | 欄位 |
|---|---|
| `experiments` | `exp_id`、`name`（量測種類，例如 `IV`、`IV vs By`）、`sample_name`（描述，溫度、接點在這裡） |
| `runs` | `run_id`、`exp_id`、`result_table_name`、`run_timestamp`、`completed_timestamp`、`parameters`、`run_description`（版本 3 的 interdependencies：單位、depends_on）、`guid` |
| `results-<run>-<n>` | 每個參數一欄；量測值空白的列會丟掉（和 `get_parameter_data` 一樣） |

- 很舊的資料庫沒有 `guid` 欄：照樣讀，GUID 是空字串（結果檔的 `qcodes_guid` 也是空的）。
- qcodes 0.38 另外有的欄位（`snapshot`、`captured_run_id`、`captured_counter`、`parent_datasets`）不影響讀取。
- 量測進行中被寫入鎖住（`database is locked`）：自動重試約 3 秒；還是不行就提示稍後按「重新整理」。
- 目前量測沒有記錄 `set_shapes`（qcodes_shape 是 None）：2D 的網格由掃描軸的值自己推出來（`measurement.reshape_grid`）。

## 4. 命令列開啟

```
LowTempAnalysis.pyw --db "D:\data\王小明\TaS2_01\X001.db" --run 153
LowTempAnalysis.pyw --db "D:\data" --guid <GUID>     # --db 給資料夾：在裡面（含子資料夾）的 .db 找
LowTempAnalysis.pyw --guid <GUID>                    # 沒給 --db：在 ⚙ 設定的資料夾（data_root）找
run_analysis.bat --db "…\X001.db" --run 153       # 一樣的參數
python -m lta app --db "…\X001.db" --run 153
```

LowTempAnalysis.pyw --result "…\xxx.mtres.json"       # 開結果檔：回到當時的資料庫、run、功能和參數
LowTempAnalysis.pyw --url "yeep://lta/open?db=…&run=153"
```

找不到檔案、run 或 GUID 時照常開軟體，狀態列說明哪裡不對，不會當掉。

## 5. `yeep://` 連結（軟體互相呼叫、Telegram 一鍵開啟）

格式 `yeep://<軟體>/<動作>?參數`（參數要 URL 編碼，程式：`lta/core/yeepurl.py` 的 `build()`）。

| 連結 | 作用 |
|---|---|
| `yeep://lta/open?db=<路徑>&run=153` | 開資料庫、選 run 153 |
| `yeep://lta/open?db=<資料夾>&guid=<GUID>` | 在資料夾裡用 GUID 找 run |
| `yeep://lta/open?result=<結果檔路徑>` | 重現結果檔的那張圖 |

**Windows 怎麼接手**：
1. `yeep` 這個開頭由第一個註冊的軟體接手（`HKCU\Software\Classes\yeep`，不需要系統管理員）。
   LowTempAnalysis 每次啟動、或執行 install 時會檢查：還沒人註冊、或登錄指到舊位置的 LowTempAnalysis → 註冊成自己；
   已經是別的軟體 → 不搶。
2. 共用的轉送表 `%LOCALAPPDATA%\Yeep\handlers.json`，每個軟體一行（`command` 最後會接上網址）：
   ```json
   {"lta": {"name": "LowTempAnalysis", "command": ["…\\pythonw.exe", "D:\\LowTempAnalysis\\LowTempAnalysis.pyw", "--url"]}}
   ```
3. 接手的軟體收到不是給自己的連結（例如 `yeep://magic/…`），就照 `handlers.json` 轉給那個軟體。
   **其他軟體要收連結**：在 `handlers.json` 加上自己那一行（保留別人的），並在自己接手時照同樣規則轉送。

## 6. Telegram 設定 `telegram.json`（共用）

位置：`identity.json` 同一個資料夾（Windows `%LOCALAPPDATA%\Yeep\telegram.json`）。所有自製軟體共用同一個 bot。

```json
{"bot": "yeep_assistant_bot", "chat_id": 123456789, "name": "Yeep",
 "token_dpapi": "<base64>", "notify_runs": true, "notify_batch": true}
```

- **token**：Windows 用 DPAPI（`CryptProtectData`，目前的 Windows 帳號才解得開）加密後存在 `token_dpapi`；
  Mac / Linux 存 `token`，檔案權限 600。程式：`lta/core/telegram.py`（`load()` / `save()` 會處理加解密）。
- **chat_id**：只傳給這個人（設定時從使用者對 bot 按的 Start 找到）。
- token 不能出現在畫面、log、錯誤訊息、GitHub（`telegram.redact()` 會遮掉；發佈前檢查也會擋）。
- 訊息用 HTML 格式；`yeep://` 連結放在 `<code>` 裡：Telegram 不會把自訂開頭的網址變成可以點的連結，
  使用者點一下複製 → Win+R → 貼上 → Enter 開啟。


## 移除的跳點（`*_spikes.json`，LowTempAnalysis v2.72.0）

「⌫ 橡皮擦」拿掉的點記在每個資料庫的設定（`%LOCALAPPDATA%\LowTempAnalysis` 的 per-run 設定，`"__spikes__"`），原始 `.db` 不動。
右鍵「⌫ 橡皮擦」→「⇩ 匯出」存成：

```json
{"format": "lta-spikes", "version": 1,
 "runs": {"<qcodes GUID>": {"run_id": 81, "points": {"meas_voltage_Lockin1": [[120, 1.2e-06], [121, 1.21e-06]]}}}}
```

讀回時照 GUID 對到這個資料庫的 run（沒有 GUID 的舊資料用 run 編號），加進目前的、不會蓋掉。程式：`lta/core/spikes.py`。
