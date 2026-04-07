"""
app.py - Streamlit UI 主程式
智慧型電腦資源監控與分析工具 - OmniWatch
"""

import io
import time
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

import psutil

from collector import (
    get_all_processes, get_system_stats,
    start_monitoring, stop_monitoring, get_active_thread,
)
from database import (
    init_db, get_session, query_logs,
    EventMarker, check_db_size,
)
from analyzer import (
    logs_to_dataframe, run_diagnostics,
    calculate_load_score, Severity,
)

# ──────────────────────────────────────────────
# 基本設定
# ──────────────────────────────────────────────

logging.basicConfig(level=logging.WARNING)

st.set_page_config(
    page_title="OmniWatch - 智慧效能診斷導航員",
    page_icon="🔍",
    layout="wide",
    initial_sidebar_state="expanded",
)

# 初始化資料庫（僅執行一次）
init_db()

# ──────────────────────────────────────────────
# Session State 初始化
# ──────────────────────────────────────────────

def _init_session():
    defaults = {
        "monitoring": False,
        "selected_pid": None,
        "selected_name": "",
        "interval": 1.0,
        "process_terminated": False,
        "last_alert_count": 0,
    }
    for key, val in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = val

_init_session()

# ──────────────────────────────────────────────
# 自定義 CSS（深色主題強化）
# ──────────────────────────────────────────────

st.markdown("""
<style>
/* 卡片樣式 */
.metric-card {
    background: #1e1e2e;
    border-radius: 10px;
    padding: 16px 20px;
    border: 1px solid #313244;
    margin-bottom: 8px;
}
.metric-card h3 { color: #cdd6f4; font-size: 0.85rem; margin: 0 0 4px 0; }
.metric-card .value { color: #89b4fa; font-size: 1.6rem; font-weight: 700; }
.metric-card .sub { color: #a6adc8; font-size: 0.75rem; }

/* 警告面板 */
.alert-warning { background: #2a1f00; border-left: 4px solid #f9e2af; padding: 12px 16px; border-radius: 6px; margin: 8px 0; }
.alert-critical { background: #2a0000; border-left: 4px solid #f38ba8; padding: 12px 16px; border-radius: 6px; margin: 8px 0; }
.alert-info    { background: #001a2a; border-left: 4px solid #89b4fa; padding: 12px 16px; border-radius: 6px; margin: 8px 0; }
.alert-title { font-weight: 700; font-size: 1rem; margin-bottom: 6px; }
.alert-body  { font-size: 0.85rem; color: #cdd6f4; line-height: 1.6; }
</style>
""", unsafe_allow_html=True)


# ──────────────────────────────────────────────
# 側邊欄
# ──────────────────────────────────────────────

def show_sidebar():
    with st.sidebar:
        st.title("🔍 OmniWatch")
        st.caption("智慧效能診斷導航員")
        st.divider()

        # --- 進程選擇器 ---
        st.subheader("🎯 目標進程")
        search_term = st.text_input("搜尋進程名稱", placeholder="例如：chrome, node, python")

        all_procs = get_all_processes()
        if search_term:
            filtered = [p for p in all_procs
                        if search_term.lower() in p["name"].lower()]
        else:
            filtered = all_procs

        options = [f"[{p['pid']}] {p['name']}" for p in filtered[:100]]

        selected_option = st.selectbox(
            "選擇進程",
            options=options,
            index=None,
            placeholder="請選擇目標進程…",
        )

        if selected_option:
            pid_str = selected_option.split("]")[0].lstrip("[")
            st.session_state.selected_pid = int(pid_str)
            st.session_state.selected_name = selected_option.split("] ", 1)[1]

        # --- 採樣頻率 ---
        st.divider()
        st.subheader("⚙️ 監控設定")
        interval_label = st.radio(
            "採樣頻率",
            options=["1 秒", "5 秒", "10 秒"],
            index=0,
            horizontal=True,
        )
        interval_map = {"1 秒": 1.0, "5 秒": 5.0, "10 秒": 10.0}
        st.session_state.interval = interval_map[interval_label]

        # --- 開始/停止按鈕 ---
        st.divider()
        col1, col2 = st.columns(2)
        with col1:
            if st.button("▶ 開始監控", type="primary",
                         disabled=st.session_state.monitoring or
                                  st.session_state.selected_pid is None,
                         use_container_width=True):
                _start_monitor()

        with col2:
            if st.button("⏹ 停止監控",
                         disabled=not st.session_state.monitoring,
                         use_container_width=True):
                _stop_monitor()

        # --- 執行緒狀態顯示 ---
        thread = get_active_thread()
        if thread and thread.process_terminated:
            st.session_state.monitoring = False
            st.session_state.process_terminated = True

        if st.session_state.monitoring:
            st.success(f"🟢 監控中：{st.session_state.selected_name}")
        elif st.session_state.process_terminated:
            st.warning("⚠️ 目標進程已終止")
        else:
            st.info("⚪ 未在監控")

        # --- 事件標記 ---
        st.divider()
        st.subheader("🏷️ 事件標記")
        event_label = st.text_input("標記說明", placeholder="例如：開始壓力測試")
        if st.button("📌 新增標記", disabled=st.session_state.selected_pid is None):
            _add_event_marker(event_label)
            st.success("標記已新增！")

        # --- 資料庫資訊 ---
        st.divider()
        db_size_mb = check_db_size() / (1024 * 1024)
        st.caption(f"💾 資料庫大小：{db_size_mb:.1f} MB")


def _start_monitor():
    pid = st.session_state.selected_pid
    interval = st.session_state.interval
    start_monitoring(pid, interval)
    st.session_state.monitoring = True
    st.session_state.process_terminated = False
    st.toast(f"開始監控 PID={pid}", icon="▶️")


def _stop_monitor():
    stop_monitoring()
    st.session_state.monitoring = False
    st.toast("監控已停止", icon="⏹️")


def _add_event_marker(label: str):
    if not label:
        label = "手動標記"
    session = get_session()
    try:
        marker = EventMarker(
            pid=st.session_state.selected_pid,
            label=label,
            timestamp=datetime.utcnow(),
        )
        session.add(marker)
        session.commit()
    finally:
        session.close()


# ──────────────────────────────────────────────
# 頂部概覽卡片
# ──────────────────────────────────────────────

def show_system_overview():
    stats = get_system_stats()
    score, label = calculate_load_score(
        stats["cpu_percent"],
        stats["ram_percent"],
        stats.get("gpu_usage"),
    )

    score_color = {
        "輕載": "#a6e3a1",
        "中載": "#f9e2af",
        "高載": "#fab387",
        "極限": "#f38ba8",
    }.get(label, "#cdd6f4")

    cols = st.columns([1, 1, 1, 1, 1.5])

    with cols[0]:
        st.metric("🖥️ 系統 CPU", f"{stats['cpu_percent']:.1f}%")
    with cols[1]:
        used = stats["ram_used_mb"] / 1024
        total = stats["ram_total_mb"] / 1024
        st.metric("🧠 系統記憶體", f"{used:.1f} GB",
                  delta=f"共 {total:.1f} GB")
    with cols[2]:
        if stats.get("gpu_usage") is not None:
            st.metric("🎮 GPU 使用率", f"{stats['gpu_usage']:.1f}%")
        else:
            st.metric("🎮 GPU 使用率", "N/A")
    with cols[3]:
        if stats.get("gpu_vram") is not None:
            st.metric("💻 GPU VRAM", f"{stats['gpu_vram']:.0f} MB")
        else:
            st.metric("💻 GPU VRAM", "N/A")
    with cols[4]:
        st.markdown(
            f"<div class='metric-card'>"
            f"<h3>系統負載評分</h3>"
            f"<span class='value' style='color:{score_color}'>{score}</span>"
            f"<span class='sub'> / 100 &nbsp;({label})</span>"
            f"</div>",
            unsafe_allow_html=True,
        )

    # 前五名資源消耗排行
    with st.expander("📊 資源消耗排行榜（前 5 名）", expanded=False):
        top = stats.get("top_processes", [])
        if top:
            df_top = pd.DataFrame(top)[["pid", "name", "cpu_percent", "ram_mb"]]
            df_top.columns = ["PID", "進程名稱", "CPU (%)", "記憶體 (MB)"]
            st.dataframe(df_top, use_container_width=True, hide_index=True)


# ──────────────────────────────────────────────
# 主圖表區
# ──────────────────────────────────────────────

def load_chart_data(pid: int, start_dt: datetime, end_dt: datetime) -> pd.DataFrame:
    session = get_session()
    try:
        logs = query_logs(session, pid, start_dt=start_dt, end_dt=end_dt)
        return logs_to_dataframe(logs)
    finally:
        session.close()


def load_event_markers(pid: int, start_dt: datetime, end_dt: datetime) -> list:
    session = get_session()
    try:
        markers = (
            session.query(EventMarker)
            .filter(
                EventMarker.pid == pid,
                EventMarker.timestamp >= start_dt,
                EventMarker.timestamp <= end_dt,
            )
            .order_by(EventMarker.timestamp)
            .all()
        )
        return [(m.timestamp, m.label) for m in markers]
    finally:
        session.close()


def draw_resource_chart(df: pd.DataFrame, markers: list) -> go.Figure:
    """繪製 CPU 與記憶體雙軸折線圖"""
    fig = make_subplots(
        rows=2, cols=1,
        shared_xaxes=True,
        vertical_spacing=0.06,
        subplot_titles=("CPU 使用率 (%)", "記憶體使用量 (MB)"),
        row_heights=[0.45, 0.55],
    )

    if not df.empty:
        # CPU 曲線
        fig.add_trace(
            go.Scatter(
                x=df["timestamp"], y=df["cpu_usage"],
                name="CPU %",
                line=dict(color="#89b4fa", width=2),
                fill="tozeroy", fillcolor="rgba(137,180,250,0.1)",
            ),
            row=1, col=1,
        )

        # Private Bytes 曲線
        fig.add_trace(
            go.Scatter(
                x=df["timestamp"], y=df["ram_private"],
                name="Private Bytes (MB)",
                line=dict(color="#a6e3a1", width=2),
            ),
            row=2, col=1,
        )

        # Working Set 曲線
        fig.add_trace(
            go.Scatter(
                x=df["timestamp"], y=df["ram_working_set"],
                name="Working Set (MB)",
                line=dict(color="#f9e2af", width=1.5, dash="dot"),
                opacity=0.8,
            ),
            row=2, col=1,
        )

        # 事件標記線
        for ts, label in markers:
            for row in [1, 2]:
                fig.add_vline(
                    x=ts, line_width=1.5,
                    line_dash="dash", line_color="#f38ba8",
                    row=row, col=1,
                    annotation_text=label if row == 1 else "",
                    annotation_position="top",
                    annotation=dict(font_size=11, font_color="#f38ba8"),
                )

    fig.update_layout(
        height=500,
        paper_bgcolor="#1e1e2e",
        plot_bgcolor="#181825",
        font=dict(color="#cdd6f4"),
        legend=dict(
            bgcolor="#313244",
            bordercolor="#45475a",
            borderwidth=1,
        ),
        margin=dict(l=0, r=0, t=40, b=0),
        hovermode="x unified",
    )
    fig.update_xaxes(gridcolor="#313244", showgrid=True)
    fig.update_yaxes(gridcolor="#313244", showgrid=True)

    return fig


def show_chart_section():
    pid = st.session_state.selected_pid
    if pid is None:
        st.info("請在左側選擇目標進程後開始監控。")
        return

    st.subheader(f"📈 進程資源監控：{st.session_state.selected_name}")

    # --- 時間軸控制 ---
    tab_realtime, tab_history = st.tabs(["🔴 即時監控", "📅 歷史回溯"])

    with tab_realtime:
        _show_realtime_chart(pid)

    with tab_history:
        _show_history_chart(pid)


def _show_realtime_chart(pid: int):
    """即時圖表：顯示最近 60 秒的數據"""
    now = datetime.utcnow()
    start = now - timedelta(seconds=120)
    df = load_chart_data(pid, start_dt=start, end_dt=now)
    markers = load_event_markers(pid, start_dt=start, end_dt=now)

    if df.empty:
        st.info("尚無監控數據，請點擊「開始監控」。")
        # 若正在監控，自動刷新
        if st.session_state.monitoring:
            time.sleep(st.session_state.interval)
            st.rerun()
        return

    fig = draw_resource_chart(df, markers)
    st.plotly_chart(fig, use_container_width=True)

    # 最新一筆指標
    last = df.iloc[-1]
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("CPU", f"{last['cpu_usage']:.1f}%")
    c2.metric("Private Bytes", f"{last['ram_private']:.1f} MB")
    c3.metric("Working Set", f"{last['ram_working_set']:.1f} MB")
    gpu_val = f"{last['gpu_usage']:.1f}%" if pd.notna(last.get("gpu_usage")) else "N/A"
    c4.metric("GPU", gpu_val)

    # 監控中自動刷新
    if st.session_state.monitoring:
        time.sleep(st.session_state.interval)
        st.rerun()


def _show_history_chart(pid: int):
    """歷史回溯：時光滑桿控制時間範圍"""
    st.markdown("**拖動滑桿選擇歷史時間範圍**")

    hours_back = st.slider(
        "回溯時間（小時前至現在）",
        min_value=1, max_value=24, value=1, step=1,
        format="%d 小時",
    )

    now = datetime.utcnow()
    start = now - timedelta(hours=hours_back)
    df = load_chart_data(pid, start_dt=start, end_dt=now)
    markers = load_event_markers(pid, start_dt=start, end_dt=now)

    if df.empty:
        st.info(f"過去 {hours_back} 小時內無監控數據。")
        return

    st.caption(f"共 {len(df)} 筆採樣，時間範圍：{start.strftime('%H:%M:%S')} ~ {now.strftime('%H:%M:%S')}")
    fig = draw_resource_chart(df, markers)
    st.plotly_chart(fig, use_container_width=True)

    # 匯出功能
    st.divider()
    col_csv, col_json = st.columns(2)
    with col_csv:
        csv_buf = df.to_csv(index=False)
        st.download_button(
            label="⬇️ 匯出 CSV",
            data=csv_buf,
            file_name=f"omniwatch_pid{pid}_{now.strftime('%Y%m%d_%H%M%S')}.csv",
            mime="text/csv",
        )
    with col_json:
        json_buf = df.to_json(orient="records", date_format="iso", indent=2)
        st.download_button(
            label="⬇️ 匯出 JSON",
            data=json_buf,
            file_name=f"omniwatch_pid{pid}_{now.strftime('%Y%m%d_%H%M%S')}.json",
            mime="application/json",
        )


# ──────────────────────────────────────────────
# 診斷面板
# ──────────────────────────────────────────────

def show_diagnostics_panel():
    pid = st.session_state.selected_pid
    if pid is None:
        return

    st.subheader("🧠 智慧診斷面板")

    # 取最近 10 分鐘數據進行分析
    now = datetime.utcnow()
    df = load_chart_data(pid, start_dt=now - timedelta(minutes=10), end_dt=now)
    alerts = run_diagnostics(df)

    if not alerts:
        st.success("✅ 目前未偵測到異常。系統運行正常。")
        return

    for alert in alerts:
        css_class = {
            "critical": "alert-critical",
            "warning": "alert-warning",
            "info": "alert-info",
        }.get(alert.severity.value, "alert-info")

        st.markdown(
            f"<div class='{css_class}'>"
            f"<div class='alert-title'>{alert.title}</div>"
            f"<div class='alert-body'>"
            f"<b>📋 問題描述：</b>{alert.description}<br><br>"
            f"<b>🔍 觸發原因：</b>{alert.cause}<br><br>"
            f"<b>💡 排解建議：</b><pre style='background:transparent;border:none;padding:0;color:#cdd6f4;white-space:pre-wrap'>{alert.suggestion}</pre>"
            f"</div>"
            f"</div>",
            unsafe_allow_html=True,
        )


# ──────────────────────────────────────────────
# 主程式
# ──────────────────────────────────────────────

def main():
    show_sidebar()

    st.title("🔍 OmniWatch — 智慧效能診斷導航員")
    st.caption("非侵入式 Windows 進程資源監控，支援記憶體洩漏偵測與 24 小時歷史回溯")

    st.divider()

    # 系統概覽
    with st.container():
        show_system_overview()

    st.divider()

    # 主圖表區
    show_chart_section()

    st.divider()

    # 診斷面板
    show_diagnostics_panel()

    # 頁腳
    st.markdown(
        "<br><center><small>OmniWatch v1.0 MVP · "
        "資料僅保存於本機 · "
        "監控工具 CPU 佔用目標 &lt; 1%</small></center>",
        unsafe_allow_html=True,
    )


if __name__ == "__main__":
    main()
