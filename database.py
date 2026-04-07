"""
database.py - 資料模型模組
定義資料表結構與資料庫連接，使用 SQLAlchemy ORM 操作 SQLite。
"""

import os
from datetime import datetime
from sqlalchemy import (
    create_engine, Column, Integer, Float, String, DateTime,
    ForeignKey, Index, text
)
from sqlalchemy.orm import declarative_base, sessionmaker, relationship

# --- 設定 ---
DB_PATH = os.path.join(os.path.dirname(__file__), "omniwatch.db")
DB_URL = f"sqlite:///{DB_PATH}"
MAX_DB_SIZE_BYTES = 5 * 1024 * 1024 * 1024  # 5 GB

Base = declarative_base()


# --- 資料表定義 ---

class MonitoredProcess(Base):
    """儲存曾監控過的進程資訊"""
    __tablename__ = "processes"

    pid = Column(Integer, primary_key=True)
    name = Column(String(255), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    logs = relationship("ResourceLog", back_populates="process",
                        cascade="all, delete-orphan")

    def __repr__(self):
        return f"<Process pid={self.pid} name={self.name}>"


class ResourceLog(Base):
    """核心時序數據表，儲存每次採樣的資源指標"""
    __tablename__ = "resource_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    pid = Column(Integer, ForeignKey("processes.pid"), nullable=False)
    cpu_usage = Column(Float, nullable=False, default=0.0)
    ram_private = Column(Float, nullable=False, default=0.0)   # Private Bytes (MB)
    ram_working_set = Column(Float, nullable=False, default=0.0)  # Working Set (MB)
    page_faults = Column(Float, nullable=True, default=0.0)
    gpu_usage = Column(Float, nullable=True, default=None)
    gpu_vram = Column(Float, nullable=True, default=None)       # GPU VRAM (MB)
    timestamp = Column(DateTime, nullable=False, default=datetime.utcnow)

    process = relationship("MonitoredProcess", back_populates="logs")

    __table_args__ = (
        Index("ix_resource_logs_pid_timestamp", "pid", "timestamp"),
    )

    def __repr__(self):
        return (f"<ResourceLog pid={self.pid} "
                f"cpu={self.cpu_usage:.1f}% "
                f"ram={self.ram_private:.1f}MB "
                f"ts={self.timestamp}>")


class EventMarker(Base):
    """使用者手動標記的事件"""
    __tablename__ = "event_markers"

    id = Column(Integer, primary_key=True, autoincrement=True)
    pid = Column(Integer, nullable=True)
    label = Column(String(255), nullable=False)
    timestamp = Column(DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        Index("ix_event_markers_timestamp", "timestamp"),
    )


# --- 資料庫初始化 ---

_engine = None
_SessionFactory = None


def get_engine():
    """取得（或建立）資料庫引擎（單例）"""
    global _engine
    if _engine is None:
        _engine = create_engine(
            DB_URL,
            connect_args={"check_same_thread": False},
            echo=False,
        )
    return _engine


def init_db():
    """初始化資料庫：建立所有資料表（若不存在）"""
    engine = get_engine()
    Base.metadata.create_all(engine)
    return engine


def get_session():
    """取得資料庫 Session"""
    global _SessionFactory
    if _SessionFactory is None:
        engine = get_engine()
        _SessionFactory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    return _SessionFactory()


# --- 工具函數 ---

def upsert_process(session, pid: int, name: str) -> MonitoredProcess:
    """新增或更新進程記錄"""
    proc = session.get(MonitoredProcess, pid)
    if proc is None:
        proc = MonitoredProcess(pid=pid, name=name)
        session.add(proc)
        session.commit()
    return proc


def insert_resource_log(session, pid: int, metrics: dict) -> ResourceLog:
    """寫入一筆資源採樣數據"""
    log = ResourceLog(
        pid=pid,
        cpu_usage=metrics.get("cpu_usage", 0.0),
        ram_private=metrics.get("ram_private", 0.0),
        ram_working_set=metrics.get("ram_working_set", 0.0),
        page_faults=metrics.get("page_faults", 0.0),
        gpu_usage=metrics.get("gpu_usage"),
        gpu_vram=metrics.get("gpu_vram"),
        timestamp=metrics.get("timestamp", datetime.utcnow()),
    )
    session.add(log)
    session.commit()
    return log


def query_logs(session, pid: int, start_dt: datetime = None,
               end_dt: datetime = None, limit: int = None):
    """查詢特定 PID 在時間範圍內的資源紀錄"""
    q = session.query(ResourceLog).filter(ResourceLog.pid == pid)
    if start_dt:
        q = q.filter(ResourceLog.timestamp >= start_dt)
    if end_dt:
        q = q.filter(ResourceLog.timestamp <= end_dt)
    q = q.order_by(ResourceLog.timestamp.asc())
    if limit:
        q = q.limit(limit)
    return q.all()


def cleanup_old_data(session, hours: int = 24 * 7):
    """刪除超過指定小時數的舊資料（預設保留 7 天）"""
    from datetime import timedelta
    cutoff = datetime.utcnow() - timedelta(hours=hours)
    deleted = (
        session.query(ResourceLog)
        .filter(ResourceLog.timestamp < cutoff)
        .delete(synchronize_session=False)
    )
    session.commit()
    return deleted


def check_db_size() -> float:
    """回傳資料庫檔案大小 (bytes)"""
    if os.path.exists(DB_PATH):
        return os.path.getsize(DB_PATH)
    return 0.0


def auto_cleanup_if_needed(session):
    """若資料庫超過 5GB 上限，自動清理最舊的 24 小時資料"""
    size = check_db_size()
    if size > MAX_DB_SIZE_BYTES:
        return cleanup_old_data(session, hours=24)
    return 0


if __name__ == "__main__":
    init_db()
    print(f"資料庫已初始化：{DB_PATH}")
