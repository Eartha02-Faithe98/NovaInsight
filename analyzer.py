"""
analyzer.py - 分析引擎模組
執行數學運算與警示判斷，包含記憶體洩漏偵測、系統負載評分等功能。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from typing import Optional

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────
# 警告等級與資料結構
# ──────────────────────────────────────────────

class Severity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


@dataclass
class DiagnosticAlert:
    severity: Severity
    title: str
    description: str
    cause: str
    suggestion: str
    timestamp: datetime = field(default_factory=datetime.utcnow)

    def to_dict(self) -> dict:
        return {
            "severity": self.severity.value,
            "title": self.title,
            "description": self.description,
            "cause": self.cause,
            "suggestion": self.suggestion,
            "timestamp": self.timestamp.isoformat(),
        }


# ──────────────────────────────────────────────
# 記憶體洩漏偵測
# ──────────────────────────────────────────────

# 觸發條件（可依需求調整）
LEAK_MIN_SAMPLES = 60          # 至少需要 60 個採樣點才進行分析
LEAK_SLOPE_THRESHOLD = 0.05    # MB/sample 的增長斜率閾值
LEAK_R2_THRESHOLD = 0.75       # R² 線性擬合品質閾值（越接近 1 越像洩漏）
LEAK_TOTAL_GROWTH_MB = 50.0    # 整段期間內增長量須超過 50 MB


def detect_memory_leak(data: list[float] | pd.Series) -> Optional[DiagnosticAlert]:
    """
    針對 Private Bytes 序列執行線性回歸，偵測潛在的記憶體洩漏趨勢。

    Args:
        data: 最近 N 個記憶體採樣值（MB），按時間升序排列。

    Returns:
        若判定為洩漏，回傳 DiagnosticAlert；否則回傳 None。
    """
    arr = np.array(data, dtype=float)
    n = len(arr)

    if n < LEAK_MIN_SAMPLES:
        return None

    # 過濾 NaN
    valid = arr[~np.isnan(arr)]
    if len(valid) < LEAK_MIN_SAMPLES:
        return None

    x = np.arange(len(valid), dtype=float)
    coeffs = np.polyfit(x, valid, deg=1)
    slope = coeffs[0]   # MB / sample

    # 計算 R²
    y_pred = np.polyval(coeffs, x)
    ss_res = np.sum((valid - y_pred) ** 2)
    ss_tot = np.sum((valid - valid.mean()) ** 2)
    r_squared = 1 - (ss_res / ss_tot) if ss_tot > 0 else 0.0

    total_growth = valid[-1] - valid[0]

    logger.debug(
        "記憶體趨勢分析：slope=%.4f MB/sample, R²=%.3f, growth=%.1f MB",
        slope, r_squared, total_growth,
    )

    if (slope >= LEAK_SLOPE_THRESHOLD
            and r_squared >= LEAK_R2_THRESHOLD
            and total_growth >= LEAK_TOTAL_GROWTH_MB):

        severity = (Severity.CRITICAL
                    if slope >= LEAK_SLOPE_THRESHOLD * 3
                    else Severity.WARNING)

        return DiagnosticAlert(
            severity=severity,
            title="⚠️ 偵測到潛在記憶體洩漏",
            description=(
                f"在過去 {n} 個採樣點中，Private Bytes 呈現持續上升趨勢，"
                f"增長斜率為 {slope:.3f} MB/採樣，總增長量達 {total_growth:.1f} MB，"
                f"線性擬合 R² = {r_squared:.3f}（越接近 1.0 代表趨勢越明顯）。"
            ),
            cause=(
                "可能原因：程式中存在未釋放的物件參考、事件監聽器未移除、"
                "快取無上限增長，或原生資源（如檔案描述符、GDI 物件）未關閉。"
            ),
            suggestion=(
                "建議步驟：\n"
                "1. 確認是否有靜態集合（List、Dictionary）不斷累積物件。\n"
                "2. 檢查單例模式（Singleton）中是否持有大量參考。\n"
                "3. 使用 Visual Studio 診斷工具拍攝記憶體快照進行 Heap 比對。\n"
                "4. 在操作前後標記事件，對比圖表確認觸發點。"
            ),
        )

    return None


# ──────────────────────────────────────────────
# CPU 熱降頻偵測
# ──────────────────────────────────────────────

CPU_TEMP_THRESHOLD = 90.0      # °C
CPU_FREQ_DROP_RATIO = 0.85     # 頻率降至最高頻率的 85% 以下視為降頻


def detect_thermal_throttling(
    current_temp: Optional[float],
    current_freq_mhz: Optional[float],
    max_freq_mhz: Optional[float],
) -> Optional[DiagnosticAlert]:
    """
    偵測 CPU 熱降頻（Thermal Throttling）狀況。

    Args:
        current_temp: 當前 CPU 溫度 (°C)；None 表示無法讀取。
        current_freq_mhz: 當前 CPU 頻率 (MHz)。
        max_freq_mhz: CPU 最大頻率 (MHz)。

    Returns:
        若偵測到降頻，回傳 DiagnosticAlert；否則回傳 None。
    """
    if current_temp is None or current_freq_mhz is None or max_freq_mhz is None:
        return None

    is_hot = current_temp >= CPU_TEMP_THRESHOLD
    freq_ratio = current_freq_mhz / max_freq_mhz if max_freq_mhz > 0 else 1.0
    is_throttling = freq_ratio < CPU_FREQ_DROP_RATIO

    if is_hot and is_throttling:
        return DiagnosticAlert(
            severity=Severity.CRITICAL,
            title="🔥 CPU 熱降頻警告 (Thermal Throttling)",
            description=(
                f"當前 CPU 溫度為 {current_temp:.1f}°C，"
                f"頻率已降至 {current_freq_mhz:.0f} MHz"
                f"（最高 {max_freq_mhz:.0f} MHz 的 {freq_ratio * 100:.1f}%）。"
                "系統已自動降頻以保護硬體。"
            ),
            cause=(
                "CPU 溫度超過安全閾值，觸發了主機板的熱保護機制，"
                "強制降低時脈以減少發熱量。"
            ),
            suggestion=(
                "建議步驟：\n"
                "1. 確認機箱散熱通風是否良好。\n"
                "2. 清理 CPU 散熱器積塵，考慮更換散熱膏。\n"
                "3. 在 BIOS 中確認風扇轉速曲線設定正確。\n"
                "4. 若為筆電，置於散熱墊上，避免置於軟質表面遮蔽進風口。"
            ),
        )
    return None


# ──────────────────────────────────────────────
# 系統負載評分
# ──────────────────────────────────────────────

def calculate_load_score(
    cpu_percent: float,
    ram_percent: float,
    gpu_percent: Optional[float] = None,
) -> tuple[int, str]:
    """
    根據 CPU、記憶體與 GPU 使用率計算系統負載評分（0–100）。

    Returns:
        (score, label)，label 為 "輕載" / "中載" / "高載" / "極限"。
    """
    weights = {"cpu": 0.45, "ram": 0.35, "gpu": 0.20}

    if gpu_percent is None:
        # 重新分配權重
        weights = {"cpu": 0.55, "ram": 0.45, "gpu": 0.0}

    score = (
        cpu_percent * weights["cpu"]
        + ram_percent * weights["ram"]
        + (gpu_percent or 0) * weights["gpu"]
    )
    score = min(int(score), 100)

    if score < 30:
        label = "輕載"
    elif score < 60:
        label = "中載"
    elif score < 85:
        label = "高載"
    else:
        label = "極限"

    return score, label


# ──────────────────────────────────────────────
# 綜合診斷入口
# ──────────────────────────────────────────────

def run_diagnostics(df: pd.DataFrame) -> list[DiagnosticAlert]:
    """
    對歷史資源數據執行全部診斷，回傳所有觸發的警告清單。

    Args:
        df: 含有 'ram_private', 'cpu_usage', 'timestamp' 欄位的 DataFrame，
            按 timestamp 升序排列。

    Returns:
        DiagnosticAlert 列表（可能為空）。
    """
    alerts: list[DiagnosticAlert] = []

    if df.empty:
        return alerts

    # 1. 記憶體洩漏偵測
    if "ram_private" in df.columns and len(df) >= LEAK_MIN_SAMPLES:
        alert = detect_memory_leak(df["ram_private"].tolist())
        if alert:
            alerts.append(alert)

    # 2. CPU 高使用率警告
    if "cpu_usage" in df.columns:
        recent = df["cpu_usage"].tail(30)
        avg_cpu = recent.mean()
        if avg_cpu >= 90.0:
            alerts.append(DiagnosticAlert(
                severity=Severity.WARNING,
                title="⚡ CPU 長時間高使用率",
                description=(
                    f"最近 {len(recent)} 個採樣的平均 CPU 使用率為 {avg_cpu:.1f}%，"
                    "持續高負載可能影響應用程式整體回應速度。"
                ),
                cause="目標進程或其子進程佔用大量 CPU 資源，或有無限迴圈/忙等情形。",
                suggestion=(
                    "建議使用 CPU Profiler 確認熱點函數，"
                    "確認是否有不必要的輪詢（polling）邏輯或同步 I/O 操作。"
                ),
            ))

    return alerts


# ──────────────────────────────────────────────
# 數據匯出輔助
# ──────────────────────────────────────────────

def logs_to_dataframe(logs: list) -> pd.DataFrame:
    """將 ResourceLog ORM 物件列表轉換為 Pandas DataFrame"""
    if not logs:
        return pd.DataFrame()
    rows = [
        {
            "timestamp": log.timestamp,
            "cpu_usage": log.cpu_usage,
            "ram_private": log.ram_private,
            "ram_working_set": log.ram_working_set,
            "page_faults": log.page_faults or 0,
            "gpu_usage": log.gpu_usage,
            "gpu_vram": log.gpu_vram,
        }
        for log in logs
    ]
    df = pd.DataFrame(rows)
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    df.sort_values("timestamp", inplace=True)
    df.reset_index(drop=True, inplace=True)
    return df


if __name__ == "__main__":
    # 簡單自我測試
    print("=== 記憶體洩漏偵測測試 ===")

    # 模擬正常數據（無洩漏）
    normal = [100.0 + np.random.randn() * 2 for _ in range(100)]
    result = detect_memory_leak(normal)
    print(f"正常數據（期望 None）：{result}")

    # 模擬洩漏數據
    leak = [100.0 + i * 0.1 + np.random.randn() * 1 for i in range(100)]
    result = detect_memory_leak(leak)
    print(f"洩漏數據（期望 Alert）：{result}")

    print("\n=== 負載評分測試 ===")
    for cpu, ram in [(10, 20), (50, 60), (80, 75), (95, 90)]:
        score, label = calculate_load_score(cpu, ram)
        print(f"  CPU={cpu}% RAM={ram}% -> 評分={score} ({label})")
