@echo off
chcp 65001 > nul
echo ============================================
echo  OmniWatch - 智慧效能診斷導航員
echo ============================================
echo.

REM 檢查 Python 是否安裝
python --version > nul 2>&1
if %errorlevel% neq 0 (
    echo [錯誤] 找不到 Python，請先安裝 Python 3.10 以上版本。
    pause
    exit /b 1
)

REM 建立虛擬環境（若不存在）
if not exist "venv\" (
    echo [步驟 1/3] 建立 Python 虛擬環境...
    python -m venv venv
)

REM 啟動虛擬環境
echo [步驟 2/3] 啟動虛擬環境...
call venv\Scripts\activate.bat

REM 安裝依賴套件
echo [步驟 3/3] 安裝依賴套件...
pip install -r requirements.txt -q

echo.
echo [啟動] 正在啟動 OmniWatch...
echo [提示] 請以管理員身份執行此腳本以獲得完整的進程監控權限。
echo [提示] 瀏覽器將自動開啟 http://localhost:8501
echo.

streamlit run app.py --server.port 8501 --server.headless false

pause
