"""独立分钟/日线线程池、快请求先显示、一秒调度与停止取消。"""
import copy
import sys
import tempfile
import threading
import time
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App, DEFAULTS
from engine import atomic_json
from smoke_sources import pump
from test_engine import sample
from test_daily import sample as daily_sample


def smoke():
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory)
        codes = ["sh600000", "sz000628", "sh688172"]
        atomic_json(path / "settings.json", dict(DEFAULTS, interval=1, sound=False, native=False,
            signals=["accumulate", "golden_bull"], stocks=[
                {"code": code, "name": "线程测试", "enabled": True} for code in codes] +
                [{"code": "sz300604", "name": "暂停", "enabled": False}]))
        root = tk.Tk()
        app = App(root, path, auto_start=False)
        release = threading.Event()
        minute_entered = {code: threading.Event() for code in codes}
        daily_entered = {code: threading.Event() for code in codes}
        thread_names, starts, daily_starts = [], [], []
        lock = threading.Lock()

        def provider(code):
            with lock:
                thread_names.append(threading.current_thread().name)
                starts.append((code, time.monotonic()))
            minute_entered[code].set()
            if code == "sh600000":
                assert release.wait(5), "慢请求未被释放"
            snapshot = copy.deepcopy(sample())
            snapshot.code = code
            return snapshot

        def daily_provider(code):
            with lock:
                thread_names.append(threading.current_thread().name)
                daily_starts.append(code)
            daily_entered[code].set()
            snapshot = daily_sample()
            snapshot.code = code
            return snapshot

        try:
            with patch("app.china_now", return_value=datetime(2026, 12, 3, 10)), \
                 patch("app.fetch_snapshot", side_effect=provider), patch.object(app.daily_provider, "get", side_effect=daily_provider), \
                 patch("app.os.cpu_count", return_value=2), patch("app.ThreadPoolExecutor", wraps=ThreadPoolExecutor) as pools:
                app.start()
                pump(root, lambda: all(event.is_set() for event in minute_entered.values())
                     and all(event.is_set() for event in daily_entered.values()))
                pump(root, lambda: "sz000628" in app.snapshots and bool(app.daily_status))
                assert "sh600000" not in app.snapshots and app.busy
                assert any(name.startswith("minute-quote") for name in thread_names)
                assert any(name.startswith("daily-quote") for name in thread_names)
                assert all(not name.startswith("MainThread") for name in thread_names)
                # 慢分时请求仍在运行时，其他股票继续轮询。
                app.tabs.select(app.records_tab)
                root.update()
                pump(root, lambda: len(starts) >= 5, seconds=4)
                assert sum(code == "sh600000" for code, _ in starts) == 1
                assert daily_starts.count("sh600000") == 1
                release.set()
                pump(root, lambda: len(starts) >= 8 and not app.busy, seconds=5)
                assert sum(code == "sh600000" for code, _ in starts) >= 2
                first = [stamp for code, stamp in starts if code == "sz000628"]
                assert 0.8 <= first[1] - first[0] <= 1.8, first
                assert len(app.snapshots) == 3 and "sz300604" not in app.snapshots
                app.stop()
                assert app.timer is None and app.poll_cancel.is_set()
                assert len(pools.call_args_list) >= 2
                assert all(call.kwargs["max_workers"] == 2 for call in pools.call_args_list)
                assert {call.kwargs["thread_name_prefix"] for call in pools.call_args_list} == {"minute-quote", "daily-quote"}
            # 停止后重新启动时复用现有线程池。
            with patch("app.os.cpu_count", return_value=None), patch("app.ThreadPoolExecutor", wraps=ThreadPoolExecutor) as pools, \
                 patch("app.fetch_snapshot", side_effect=provider), patch.object(app.daily_provider, "get", side_effect=daily_provider):
                app.start()
                pump(root, lambda: not app.busy)
                app.stop()
                pools.assert_not_called()
        finally:
            release.set()
            app.close()
    print("REFRESH UI SMOKE PASSED: independent reusable pools, slow stock skipped, one-second schedule, cancellation")


if __name__ == "__main__":
    smoke()
