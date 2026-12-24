# 設計決定（量測整合）

2026-12-20 和使用者（Yeep）在「量測整合」對話裡定下的。要改先問使用者。

## 目標
- 把量測（目前在 Jupyter 的 `Measurement.ipynb`）和分析（LowTempAnalysis）整合：在 LowTempAnalysis 裡多一個「量測」入口，量完一鍵在分析頁打開。
- 參考：PyMeasure 的 ManagedWindow（參數表單＋排隊＋即時曲線）、Labber（儀器伺服器和量測編輯器分開、量測設定可存檔重用）、
  instrumentserver（儀器由一支程式持有，其他介面透過它操作）。

## 架構
- **引擎和介面分開**：量測引擎是獨立的背景程式，是**唯一**持有儀器連線（qcodes Station）的程式；LowTempAnalysis 的量測頁只送指令、顯示狀態。
  介面卡住或關掉，量測照常跑完；同時只能有一個程式控制儀器（IVVI 接在序列埠，一次只能被一個程式打開——這就是 notebook 裡
  「確保沒有其他跟 ivvi 有關的 notebook 在 run」的原因）。
- **引擎在量測電腦的 qcodes 環境跑**（Python 3.9、qcodes 0.38.1），不升級、不安裝套件；介面用 LowTempAnalysis 自己的環境。
- **notebook 照樣能用**（專家模式），但和引擎不能同時連儀器，引擎會提示。
- **資料格式**：和實驗室 `sweeps.py` 的 `do1d`／`do2d` 一樣的參數登記方式，寫進同一套命名的 `.db`
  （規則同量測電腦上實際用的 `init_database.py`：放在 notebook 的資料夾，`<資料夾名稱>_<日期>_NN.db`；2026-12-21 對過），LowTempAnalysis、plottr、notebook 讀起來都一樣。
  另外補：`set_shapes`、metadata（範本、平均次數、分段設定、虛擬閘極的真實參數）。

## 實驗室程式的用法（只寫用法，不放程式碼）
- **主要**：自己重寫掃描函式（同樣的 db 結構），加上：斜坡到起點、內層斜坡回起點、中斷／出錯自動安全收尾（try/finally）、進度回報、
  `set_shapes`、平均次數寫進 metadata、虛擬閘極也記錄真實參數。
- **相容模式**：介面還沒有範本的特殊掃描（實驗室其他人的 sweeps 檔裡的函式）可以直接呼叫 `C:\qcodes` 的原函式，
  介面標示「相容模式：沒有自動收尾」。
- **驅動程式**：用 qcodes 內建的和實驗室 `drivers` 資料夾的，不重寫。

## 介面（量測頁）
- 左：儀器與狀態（連線燈號、目前電流／閘極／磁場／溫度；手動設定一律走斜坡和上限）。
- 中：量測設定——範本（IV、VI、excess current、閘極掃描、IV vs B、雙閘極、角度、時間、分段、平均、來回、虛擬閘極、條件停止）、
  儀器組態、range／gain、前置／收尾步驟（取代手寫的 `for i in range(21): appl_TG(i); sleep(1)`）、樣品名稱用欄位自動組合（接點、閘極、溫度、磁場）、
  預估時間和總點數。
- 右：即時曲線（1D 線、2D 逐行長）、暫停、安全停止、完成後「在分析頁打開」。
- 下：排隊、紀錄、「程式碼預覽」（等同的 Python，可以複製到 notebook）。

## 安全
- 兩層上限：硬體層（`init_BF1.py` 的磁場安全區 x<1、y<1、z<9 T）＋量測層（每次量測自訂，例如以前 `safe_do2d` 的 6 mT）。
- 每個輸出有上限和斜坡；超過就擋。大幅改變（例如閘極一次超過 5 V）要確認。
- 安全停止／自動收尾：電流歸零 → 閘極慢慢降回 0 → 關輸出；磁場歸零可設定。儀器沒回應、碰到上限、NaN → 自動收尾＋Telegram 通知。
- IVVI 的 `step`／`inter_delay` 現在寫在 notebook，引擎連線時要自動套用。
- 安全數值沒填之前，真實儀器模式鎖住。
- 輸出是關的（安全停止之後）就不能開始量、不能設非 0 的值；軟體不替使用者打開真實儀器的輸出，只說清楚要做什麼（v2.146.0）。

## 儀器設定
- 實驗室現在用「註解掉幾行」切換儀器組合；改成每台冷凍機（BF1）一份中央設定＋多組「組態」，存在 `%LOCALAPPDATA%`。
- 第一次可以「從 `init_BF1.py` 匯入」：只讀取解析，不執行那個檔。
- 冷凍機名稱是參數（BF1），之後多台不用改程式。

## 誰能用、怎麼更新（2026-12-21 改：併進 LowTempAnalysis）
- **程式在公開的 `Yeep112/LowTempAnalysis` 的 `lta/measure/`**（使用者 2026-12-21 決定；原本的私人 repo `LowTempAnalysis-Measure` 停在 v0.2.0，不再更新）。
  量測電腦本來就有 LowTempAnalysis，跟著它的自動更新（簽章驗證）拿新版：不用另外裝、不用 GitHub 金鑰、不用裝 Yeep Hub。
- **一般使用者的電腦只用分析**：上方的「🔬 量測」只在量測電腦顯示（有量測授權，或 qcodes＋`init_fridge.py`）；其他電腦從「▾ 工具」打開是模擬模式。
- **量測 notebook 照舊保留**，給使用者核對、備用；程式只讀它和 init 檔。
- **電腦授權**：授權綁電腦（Windows MachineGuid＋電腦名稱），用 **LowTempAnalysis 的發佈私鑰**簽（原本是量測 repo 自己的一把；併進來後只剩一把）；目前只授權量測電腦。
  實驗室所有人都能在那台電腦用；`%LOCALAPPDATA%\Yeep\identity.json` 只記錄是誰量的。
  新電腦：按「申請量測授權」→ 顯示電腦代碼 → 傳給 Yeep → `python -m lta measure auth issue <代碼>` → 匯入。可以設到期日。
- 程式碼公開了，所以授權是「同意與防誤用」不是防破解；**實驗室的程式碼、儀器位址、安全數值永遠不進 repo**（存在 `%LOCALAPPDATA%\LowTempAnalysis\measure`）。

## 分階段
1. 連線與手動控制（儀器設定、引擎持有 Station、狀態、斜坡＋上限的手動設定、安全停止）、模擬儀器、電腦授權、收更新／簽章。
2. 1D 量測：IV、VI、excess current、閘極掃描；前置／收尾；樣品名稱；即時曲線；完成後開分析頁。
3. 2D 和磁場：IV vs B、雙閘極、角度、分段；排隊；暫停、安全停止。
4. 進階：量測配方存檔、匯出 notebook 程式碼、Bluefors 溫度、和量測監控（Telegram）整合。
每一階段：模擬測試全過才推 pending；使用者在量測電腦照檢查清單驗證（先接 1 kΩ 假負載，數值和 notebook 一致再接樣品）。

## v0.1.0 實作時補的決定（2026-12-20）
- 設定檔用 **JSON**（`instruments.json`），不用 YAML：量測電腦的 qcodes 環境不能另外裝套件，JSON 標準函式庫就讀得了。
- **模擬模式不需要授權**（不碰儀器）；授權只管真實儀器模式。
- 第 1 階段拆兩版：v0.1.0 引擎＋控制台（獨立視窗）＋授權＋收更新；**v0.2.0** 量測電腦的安裝與自動更新（唯讀 token、驗證簽章）、
  LowTempAnalysis 的量測頁入口、Yeep Hub 卡片（🔒 私人、網站不顯示）。真實模式要等安全數值，所以先不急著裝到量測電腦。
- 斜坡一律用軟體一步一步走（每 0.1 秒最多 rate×0.1），磁場也是；AMI430 自己的 ramp rate 之後在第 3 階段（磁場掃描）再決定要不要改用。

## 2026-12-21 補的決定
- **range 和 gain 是量測設定的一部分，可以調**：`Irange`（1e-7～1e-3）、`Vrange`（1e-3～1e1）、`Gain_*` 在量測頁用下拉選單選
  （選項 1、2、5 × 10ⁿ，使用者會用 2e-6、5e-6；也可以手動輸入任何正數，輸入後檢查範圍、不在常用範圍內要確認），
  每次量測寫進 run 的 metadata（和現在 notebook 加進 station 一樣，LowTempAnalysis 讀得到）。
- IVVI 的 range 是**模組上的實體開關**，軟體改了不會自動改硬體：改 Irange／Vrange 時介面要跳「確認儀器上的開關也改成 X」，
  量測開始前再列一次目前的 range／gain 請使用者確認（換算錯了數值會差 10 倍以上，但不會傷樣品；上限檢查用換算後的物理值）。
- **輸出和儀器的對應不寫死**：每個組態裡「電流源、電壓源、BG、TG…」各自選哪一台儀器的哪個參數（例如另一台 2440），
  使用者要用新的接法時再告知；介面可以新增／改對應，改了要重新確認安全數值（`limits_fp` 指紋會變）。
- **樣品溫度用 Fridge log 的 CH9（FSE，樣品 holder）**：量測頁常駐顯示，每筆 run 開始／結束時的 CH9 寫進 metadata；
  MXC 只當參考。讀不到（沒有當天資料夾、同步延遲超過幾分鐘）就標「溫度未知／過期」，不要拿舊值當現在的溫度。
- **Fridge log 的位置**：預設找 `%USERPROFILE%\SynologyDrive\02 Data\Fridge log`（量測電腦、使用者電腦都是這個結構，只差帳號），找不到再讓使用者選，
  存在 %LOCALAPPDATA% 的設定。Synology Drive 是「隨選同步」（雲朵圖示 = 只在 NAS）：讀當天的檔會觸發下載、可能慢幾秒，
  建議在量測電腦把 Fridge log 設成「固定在本機」；讀不到不能卡住量測（背景讀、逾時就標「溫度未知」）。
- **版本順序調整（2026-12-21，使用者要先知道缺什麼）**：v0.2.0 = 還缺什麼清單＋量測電腦檢查（只讀，自己找 notebook／init／環境）＋溫度紀錄＋range／gain；
  原本的 v0.2.0（安裝到量測電腦、自動更新、LowTempAnalysis 量測頁、Yeep Hub 卡片）改成 v0.3.0。
- **量測電腦檢查只讀**：不連儀器、不開 VISA、不 import qcodes、不執行 init 檔和 notebook（都只當文字讀）；報告裡的位址一律遮掉，可以直接貼給 Claude。
  磁鐵控制器的設定程式讀不到，給使用者一段只讀的 notebook 程式（`envcheck.MAGNET_CHECK`）自己跑。


## 2026-12-21 第 2 階段（v2.89.0）補的決定
- **控制台預設嵌在主視窗**（使用者 2026-12-21 同意改進清單第 7 項）：主視窗的分頁，「◂ 回到分析」「↗ 另開視窗」；量測在背景照常跑。
  「▾ 工具 → 🔬 量測控制台開在」可以改成另一個視窗。
- **1D 量測的範本**：IV（電流源）、VI（kind other、單位 V 的電壓偏壓）、閘極掃描（kind gate，可以固定一個其他輸出，例如偏壓電流）。
  點和點之間照輸出的速率走（點距太大會補斜坡）；量完：電流源預設歸零、閘極預設留在終點（同 notebook 的 do1d）；按「停止這次」電流源一樣歸零。
- **.db 的參數名稱**照實驗室 notebook：appl_current、appl_<閘極>、appl_voltage、<x/y/z>_field、meas_voltage…、meas_current（設定檔 `db_name` 可以改）；
  LowTempAnalysis 照單位判斷量測方式。run 名稱 = 範本_說明, 固定的輸出, T_溫度（CH9，讀不到就不寫）。metadata `lta_measure` 記範本、spec、range／gain、開始溫度。
- **模擬模式不寫進真的 .db**：SimWriter 只寫自己建的模擬 .db（有 `lta_measure_sim` 表），遇到 qcodes 建的（有 layouts 表）一律拒絕。
- **解鎖精靈不給預設值**：輸出接法的範本列只有名稱和種類，參數一定要填；上限、速率、compliance 一律空白，旁邊灰字是 notebook 用過的值。
  最後一步打勾才 `confirm_limits`；中途可以「先存起來（還不確認）」。
- **真實模式的引擎用有 qcodes 的 Python**：設定檔 `engine_python` → 現在這個 → Anaconda／miniconda（base、envs\qcodes）；只用 find_spec 找，不 import。
- **notebook 同時連儀器**：沒辦法知道 kernel 連了哪幾台，所以只在「切到真實儀器」「開始量測（真實）」前看程序清單，有 ipykernel 就提醒、讓使用者決定；
  連儀器的錯誤看起來像被佔著（RSRC_BUSY、拒絕存取…）時補一句「可能 notebook 正連著」。
