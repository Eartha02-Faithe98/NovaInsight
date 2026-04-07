這是根據您提供的 PRD 所生成的 **精簡版系統設計文件 (SDD)**。這份文件針對 **Python 生態系** 進行了優化，旨在讓初學者能透過 AI 輔助快速構建出原型。

---

# 智慧型電腦資源監控與分析工具 (v1.0 MVP) 系統設計文件 (SDD)

## 1. 簡介

### 1.1 專案概述
本專案開發一款專為 Windows 開發者設計的輕量級效能監控工具。透過 Python 後端擷取系統指標，並利用 Streamlit 提供直觀的 Web UI，協助開發者識別記憶體洩漏、追蹤歷史資源佔用，並提供人性化的診斷建議。

### 1.2 系統目標
*   **非侵入式監控**：無需修改目標程式碼即可獲取 CPU、記憶體、GPU 指標。
*   **歷史回溯**：支援至少 24 小時的本地數據儲存與圖表回放。
*   **進程樹分析**：自動加總主進程及其子進程（如 Electron 應用）的資源消耗。
*   **智慧診斷**：利用線性回歸算法自動偵測潛在的記憶體洩漏趨勢。
*   **極低開銷**：監控工具運行的 CPU 佔用率需低於 1%。

### 1.3 技術選型
*   **程式語言**：Python 3.10+
*   **Web UI 框架**：Streamlit (提供即時圖表與互動介面)
*   **指標擷取**：`psutil` (系統資訊)、`GPUtil` 或 `pyadl` (GPU 指標)
*   **資料分析**：Pandas, NumPy (用於趨勢分析與線性回歸)
*   **資料庫**：SQLite (單一檔案，易於部署)
*   **資料庫 ORM**：SQLAlchemy

---

## 2. 系統架構與運作流程

### 2.1 整體架構
系統採用「生產者-消費者」模式，以確保監控不間斷且介面流暢。

```
[系統底層 (Windows APIs)] 
      | (psutil / GPUtil)
[資料採集模組 (Monitor Thread)] -> 定期寫入 -> [SQLite 資料庫]
                                              |
[使用者瀏覽器] <-> [Streamlit Web UI] <-------+ (SQLAlchemy 讀取)
      |               |
      +--- 互動操作 ---+
```

### 2.2 運作流程詳解
1.  **啟動階段**：啟動 `app.py` 時，系統自動初始化 SQLite 資料庫並開啟後端監控執行緒。
2.  **進程選擇**：使用者在 UI 搜尋並選定目標進程 (PID)。
3.  **數據循環**：
    *   監控執行緒依設定頻率（如 1s）採集指標。
    *   計算進程樹總和並將數據存入 `resource_logs` 表。
4.  **即時顯示**：Streamlit 定期刷新頁面，從資料庫讀取最新 60 秒數據繪製折線圖。
5.  **診斷觸發**：當數據累積到一定量，背景邏輯執行線性回歸，若斜率異常則在 UI 顯示警告。
6.  **歷史回溯**：使用者拖動滑桿，Streamlit 根據時間區間向資料庫查詢並重新渲染圖表。

---

## 3. 核心模組設計

| 模組名稱 | 檔案名稱 | 職責 | 核心功能 (函數) |
| :--- | :--- | :--- | :--- |
| **資料模型模組** | `database.py` | 定義資料表結構與資料庫連接 | `init_db()`, `ResourceLog` 類別 |
| **採集引擎模組** | `collector.py` | 負責調用系統 API 獲取硬體指標 | `get_process_metrics()`, `get_system_stats()` |
| **分析引擎模組** | `analyzer.py` | 執行數學運算與警示判斷 | `detect_memory_leak()`, `calculate_load_score()` |
| **介面主程式** | `app.py` | 負責 Streamlit 配置與 UI 渲染 | `main()`, `draw_charts()`, `show_sidebar()` |

---

## 4. 資料庫設計

### 4.1 資料庫選型
選用 **SQLite**。其優點為無需安裝服務、讀寫效能足以應付每秒次的採集，且所有監控數據完整保存在單一 `.db` 檔案中，方便使用者備份。

### 4.2 資料表設計

#### 表 A：`processes` (儲存曾監控過的進程資訊)
| 欄位名稱 | 資料型態 | 說明 | 備註 |
| :--- | :--- | :--- | :--- |
| pid | INTEGER | 進程識別碼 | 主鍵 |
| name | VARCHAR | 進程名稱 | |
| created_at | DATETIME | 首次監控時間 | |

#### 表 B：`resource_logs` (核心時序數據)
| 欄位名稱 | 資料型態 | 說明 | 備註 |
| :--- | :--- | :--- | :--- |
| id | INTEGER | 唯一識別碼 | 主鍵，自動遞增 |
| pid | INTEGER | 進程 PID | 外鍵 |
| cpu_usage | FLOAT | CPU 使用率 (%) | 包含子進程 |
| ram_private | FLOAT | Private Bytes (MB) | 記憶體洩漏關鍵指標 |
| ram_working_set | FLOAT | Working Set (MB) | |
| gpu_usage | FLOAT | GPU 使用率 (%) | 若可用 |
| timestamp | DATETIME | 採樣時間 | 索引，優化查詢效率 |

---

## 5. 使用者介面與互動規劃

### 5.1 頁面結構
*   **側邊欄 (Sidebar)**：
    *   進程選擇器（支援關鍵字模糊搜尋）。
    *   採樣頻率調整 (1s, 5s, 10s)。
    *   「開始/停止」監控開關。
*   **頂部概覽卡片**：顯示當前系統負載評分與前五大資源消耗應用。
*   **中央圖表區**：
    *   實時 CPU/記憶體雙軸折線圖。
    *   歷史時光滑桿（可回溯 24 小時）。
*   **底部診斷面板**：人性化文字警告（如：「偵測到記憶體持續攀升，建議檢查單例模式釋放」）。

### 5.2 核心互動流程
1.  使用者輸入 "Chrome" -> 系統列出所有相關 PID -> 使用者點選。
2.  點擊「開始監控」-> 圖表開始動態更新。
3.  使用者發現異常 -> 拖動下方時間滑桿 -> 圖表切換至過去特定時段。
4.  點擊「匯出」按鈕 -> 系統生成 CSV 並下載。

---

## 6. API 設計 / 功能函數

*   **`get_process_tree_metrics(pid)`**:
    *   **輸入**: 目標 PID。
    *   **內部邏輯**: 遍歷 `psutil.Process(pid).children()`，加總所有子進程的 `cpu_percent` 與 `memory_info`。
    *   **輸出**: 包含總和數據的字典。
*   **`detect_memory_leak(data_list)`**:
    *   **輸入**: 最近 300 個記憶體採樣點。
    *   **內部邏輯**: 使用 `numpy.polyfit` 計算時間與記憶體的線性擬合斜率。
    *   **輸出**: 若斜率顯著大於 0 且持續時間長，傳回警告等級與建議。

---

## 7. 錯誤處理策略

| 錯誤情境 | 處理策略 | UI 呈現 |
| :--- | :--- | :--- |
| **進程突然崩潰/關閉** | 採集模組捕獲 `psutil.NoSuchProcess` 異常 | 停止更新，並在圖表標記「進程已終止」 |
| **權限不足 (Access Denied)** | 提示使用者需以「管理員權限」執行 Python | 彈出警告視窗 (st.error) |
| **硬碟空間不足** | 檢查 SQLite 檔案大小，若超過 5GB 則刪除舊資料 | 顯示「儲存空間已滿，循環清理中」 |

---

## 8. 實作路徑 (Implementation Roadmap)

### 8.1 環境建置與依賴安裝
```bash
# 創建專案夾
mkdir win_monitor
cd win_monitor

# 建立環境
python -m venv venv
source venv/bin/activate  # Windows: .\venv\Scripts\activate

# 安裝必要套件
pip install streamlit pandas sqlalchemy psutil numpy gputil
```

**requirements.txt:**
```text
streamlit
pandas
sqlalchemy
psutil
numpy
gputil
```

### 8.2 資料庫模組開發 (`database.py`)
*   實作 `Base` 模型與 `ResourceLog` 類別。
*   實作 `get_db_session()` 函數供其他模組調用。

### 8.3 採集引擎開發 (`collector.py`)
*   利用 `threading` 建立背景任務。
*   實作採集循環：`while monitoring: collect -> save to db -> sleep`。

### 8.4 使用者介面開發 (`app.py`)
*   使用 `st.empty()` 與 `st.line_chart()` 建立動態刷新效果。
*   實作時光滑桿與資料過濾邏輯。
*   **核心 UI 代碼片段：**
    ```python
    import streamlit as st
    import pandas as pd

    st.title("智慧效能診斷導航員")
    selected_pid = st.sidebar.selectbox("選擇監控進程", get_all_pids())
    
    if st.sidebar.button("開始監控"):
        # 啟動背景執行緒...
        pass

    # 繪製圖表
    data = load_data_from_db(selected_pid)
    st.line_chart(data, x="timestamp", y=["cpu_usage", "ram_private"])
    ```

### 8.5 測試與驗證
*   **壓力測試**：開啟一個故意 Memory Leak 的 Python 腳本，驗證偵測引擎是否在 5 分鐘內發出警示。
*   **效能測試**：使用 Windows 工作管理員觀測 `streamlit run app.py` 的 CPU 佔用，確保低於 1%。

### 8.6 部署與運行說明
1.  確保已安裝 Python 3.10 以上版本。
2.  以管理員權限開啟終端機 (PowerShell / CMD)。
3.  執行 `streamlit run app.py`。
4.  自動跳出瀏覽器視窗（預設 `localhost:8501`）。