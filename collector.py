"""
collector.py - 採集引擎模組
負責調用系統 API 獲取硬體指標，並以背景執行緒持續寫入資料庫。
"""

import threading
import time
import logging
from datetime import datetime
from typing import Optional

import psutil

from database import (
    init_db, get_session, upsert_process,
    insert_resource_log, auto_cleanup_if_needed
)

logger = logging.getLogger(__name__)

# 嘗試載入 GPUtil（可選，無 GPU 時略過）
try:
    import GPUtil
    _GPUTIL_AVAILABLE = True
except ImportError:
    _GPUTIL_AVAILABLE = False


# ──────────────────────────────────────────────
# 公用指標擷取函數
# ──────────────────────────────────────────────

def get_all_processes() -> list[dict]:
    """回傳系統中所有執行中進程的摘要清單（名稱 + PID）"""
    procs = []
    for proc in psutil.process_iter(["pid", "name", "status"]):
        try:
            info = proc.info
            if info["status"] not in (psutil.STATUS_ZOMBIE, psutil.STATUS_DEAD):
                procs.append({
                    "pid": info["pid"],
                    "name": info["name"] or "<unknown>",
                })
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return sorted(procs, key=lambda x: x["name"].lower())


def get_process_tree_metrics(pid: int) -> Optional[dict]:
    """
    取得目標進程（含所有子進程）的彙總資源指標。
    回傳字典或 None（進程不存在時）。
    """
    try:
        root = psutil.Process(pid)
        processes = [root] + root.children(recursive=True)

        total_cpu = 0.0
        total_private = 0.0
        total_working_set = 0.0
        total_page_faults = 0.0

        for p in processes:
            try:
                # cpu_percent 需要兩次呼叫之間有時間間隔；首次呼叫回傳 0.0 是正常的
                total_cpu += p.cpu_percent(interval=None)
                mem = p.memory_info()
                total_private += mem.private / (1024 * 1024)        # bytes -> MB
                total_working_set += mem.wset / (1024 * 1024)       # bytes -> MB
                total_page_faults += getattr(mem, "num_page_faults", 0)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

        gpu_usage, gpu_vram = _get_gpu_metrics()

        return {
            "pid": pid,
            "name": root.name(),
            "cpu_usage": round(total_cpu, 2),
            "ram_private": round(total_private, 2),
            "ram_working_set": round(total_working_set, 2),
            "page_faults": total_page_faults,
            "gpu_usage": gpu_usage,
            "gpu_vram": gpu_vram,
            "timestamp": datetime.utcnow(),
        }

    except psutil.NoSuchProcess:
        logger.warning("進程 PID=%d 已不存在", pid)
        return None
    except psutil.AccessDenied:
        logger.warning("存取進程 PID=%d 被拒絕，請以管理員身份執行", pid)
        return None


def get_system_stats() -> dict:
    """取得系統整體資源狀態（CPU、記憶體、磁碟 I/O）"""
    cpu_percent = psutil.cpu_percent(interval=None)
    vm = psutil.virtual_memory()
    disk = psutil.disk_io_counters()

    top_procs = _get_top_processes(n=5)
    gpu_usage, gpu_vram = _get_gpu_metrics()

    return {
        "cpu_percent": cpu_percent,
        "ram_total_mb": vm.total / (1024 * 1024),
        "ram_used_mb": vm.used / (1024 * 1024),
        "ram_percent": vm.percent,
        "disk_read_mb": (disk.read_bytes / (1024 * 1024)) if disk else 0,
        "disk_write_mb": (disk.write_bytes / (1024 * 1024)) if disk else 0,
        "gpu_usage": gpu_usage,
        "gpu_vram": gpu_vram,
        "top_processes": top_procs,
        "timestamp": datetime.utcnow(),
    }


def _get_gpu_metrics() -> tuple[Optional[float], Optional[float]]:
    """嘗試讀取第一顆 GPU 的使用率與 VRAM"""
    if not _GPUTIL_AVAILABLE:
        return None, None
    try:
        gpus = GPUtil.getGPUs()
        if gpus:
            gpu = gpus[0]
            return round(gpu.load * 100, 2), round(gpu.memoryUsed, 2)
    except Exception:
        pass
    return None, None


def _get_top_processes(n: int = 5) -> list[dict]:
    """回傳當前 CPU 使用率最高的前 N 個進程"""
    procs = []
    for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_info"]):
        try:
            info = p.info
            mem_mb = (info["memory_info"].rss / (1024 * 1024)
                      if info["memory_info"] else 0)
            procs.append({
                "pid": info["pid"],
                "name": info["name"] or "<unknown>",
                "cpu_percent": info["cpu_percent"] or 0.0,
                "ram_mb": round(mem_mb, 1),
            })
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return sorted(procs, key=lambda x: x["cpu_percent"], reverse=True)[:n]


# ──────────────────────────────────────────────
# 背景監控執行緒
# ──────────────────────────────────────────────

class MonitorThread(threading.Thread):
    """
    背景執行緒：定期採集目標進程的資源指標並寫入資料庫。
    採用 daemon=True，確保主程式結束時執行緒自動終止。
    """

    def __init__(self, pid: int, interval: float = 1.0):
        super().__init__(daemon=True)
        self.pid = pid
        self.interval = interval
        self._stop_event = threading.Event()
        self.process_terminated = False
        self.last_metrics: Optional[dict] = None

        # 初始化 cpu_percent 計算基準（第一次呼叫永遠回傳 0）
        try:
            root = psutil.Process(pid)
            root.cpu_percent(interval=None)
            for child in root.children(recursive=True):
                try:
                    child.cpu_percent(interval=None)
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

    def stop(self):
        self._stop_event.set()

    @property
    def is_running(self) -> bool:
        return not self._stop_event.is_set() and not self.process_terminated

    def run(self):
        init_db()
        session = get_session()

        try:
            root = psutil.Process(self.pid)
            upsert_process(session, self.pid, root.name())
        except (psutil.NoSuchProcess, psutil.AccessDenied) as e:
            logger.error("無法初始化進程監控 PID=%d：%s", self.pid, e)
            self.process_terminated = True
            session.close()
            return

        logger.info("開始監控 PID=%d，採樣間隔 %.1fs", self.pid, self.interval)

        while not self._stop_event.is_set():
            try:
                metrics = get_process_tree_metrics(self.pid)

                if metrics is None:
                    logger.info("PID=%d 已終止，停止監控", self.pid)
                    self.process_terminated = True
                    break

                self.last_metrics = metrics
                insert_resource_log(session, self.pid, metrics)
                auto_cleanup_if_needed(session)

            except Exception as e:
                logger.exception("採集 PID=%d 時發生未預期錯誤：%s", self.pid, e)

            self._stop_event.wait(self.interval)

        session.close()
        logger.info("監控執行緒已停止 PID=%d", self.pid)


# ──────────────────────────────────────────────
# 全域執行緒管理（供 Streamlit session 使用）
# ──────────────────────────────────────────────

_active_thread: Optional[MonitorThread] = None
_thread_lock = threading.Lock()


def start_monitoring(pid: int, interval: float = 1.0) -> MonitorThread:
    """啟動新的監控執行緒（若已有舊執行緒則先停止）"""
    global _active_thread
    with _thread_lock:
        if _active_thread is not None and _active_thread.is_alive():
            _active_thread.stop()
            _active_thread.join(timeout=3)
        _active_thread = MonitorThread(pid=pid, interval=interval)
        _active_thread.start()
        return _active_thread


def stop_monitoring():
    """停止目前的監控執行緒"""
    global _active_thread
    with _thread_lock:
        if _active_thread is not None:
            _active_thread.stop()
            _active_thread = None


def get_active_thread() -> Optional[MonitorThread]:
    """取得目前的監控執行緒（可能為 None）"""
    return _active_thread


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("用法: python collector.py <PID>")
        print("\n目前執行中的進程：")
        for p in get_all_processes()[:10]:
            print(f"  PID={p['pid']:6d}  {p['name']}")
    else:
        test_pid = int(sys.argv[1])
        print(f"測試採集 PID={test_pid}...")
        m = get_process_tree_metrics(test_pid)
        if m:
            print(m)
        else:
            print("無法取得指標（進程不存在或無權限）")
