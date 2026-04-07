"""
test_leak.py - 記憶體洩漏測試腳本
用於驗證 OmniWatch 的偵測引擎是否能正確識別洩漏趨勢。
執行後請在 OmniWatch 中選擇此腳本的 PID 進行監控。
"""

import os
import time

print(f"[TEST] 記憶體洩漏測試腳本已啟動，PID = {os.getpid()}")
print("[TEST] 此腳本將每秒申請約 1 MB 記憶體而不釋放。")
print("[TEST] 請在 OmniWatch 中選擇此進程的 PID 開始監控。")
print("[TEST] 預期：約 5 分鐘後 OmniWatch 應發出記憶體洩漏警告。")
print("[TEST] 按 Ctrl+C 停止測試。")
print()

leaked = []

try:
    i = 0
    while True:
        # 每次迴圈申請約 1 MB 但不釋放（模擬洩漏）
        leaked.append(bytearray(1024 * 1024))  # 1 MB
        i += 1
        used_mb = len(leaked)
        print(f"\r[TEST] 已累積 {used_mb} MB 記憶體…（{i} 次迴圈）", end="", flush=True)
        time.sleep(1)
except KeyboardInterrupt:
    print("\n[TEST] 測試已停止，記憶體已釋放。")
