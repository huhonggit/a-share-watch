"""公开行情唯一入口、旧设置迁移、停止后的在途结果隔离。"""
import copy
import json
import sys
import tempfile
import threading
import time
import tkinter as tk
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App, DEFAULTS
from engine import atomic_json
from test_engine import sample


def pump(root, condition, seconds=5):
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("等待界面后台任务超时")
        root.update()
        time.sleep(0.01)


def smoke():
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory)
        config = dict(DEFAULTS, data_source="tdx", tdx_dir="missing-install", tdx_auto_refresh=True,
            stocks=[{"code": "sh600000", "name": "自定义备注", "enabled": True}],
            signals=["accumulate"], sound=False, native=False, interval=3)
        atomic_json(path / "settings.json", config)
        root = tk.Tk()
        app = App(root, path, auto_start=False)
        entered, release = threading.Event(), threading.Event()
        calls = []

        def provider(code):
            calls.append(code)
            entered.set()
            assert release.wait(5), "请求未释放"
            return copy.deepcopy(sample())

        try:
            assert app.config["data_source"] == "public"
            assert app.config["stocks"] == config["stocks"] and app.config["signals"] == ["accumulate"]
            assert "tdx_dir" not in app.config and "tdx_auto_refresh" not in app.config
            assert app.search_context() == ("public", "")
            assert not hasattr(app, "source_choice") and not hasattr(app, "local_market")
            assert not hasattr(app, "tdx_refresher")
            with patch.object(app.market, "minute", side_effect=provider):
                app.start()
                pump(root, entered.is_set)
                app.stop()
                release.set()
                pump(root, lambda: not app.busy)
                assert not app.snapshots and not app.popups, "停止后不应接收旧轮结果或弹窗"
                app.start()
                pump(root, lambda: not app.busy)
                assert "sh600000" in app.snapshots and calls == ["sh600000", "sh600000"]
                app.stop()
            saved = json.loads((path / "settings.json").read_text(encoding="utf-8"))
            assert saved["data_source"] == "public" and saved["stocks"] == config["stocks"]
            assert "tdx_dir" not in saved and "tdx_auto_refresh" not in saved
        finally:
            release.set()
            app.close()
        root = tk.Tk()
        restored = App(root, path, auto_start=False)
        root.update()
        assert restored.config["data_source"] == "public"
        assert not restored.history_filter_vars["运行"].get()
        assert all(restored.history.item(row, "values")[2] != "运行" for row in restored.history.get_children())
        restored.history_filter_checks["运行"].invoke()
        assert any("已停止盯盘" in restored.history.item(row, "values")[3] for row in restored.history.get_children())
        restored.close()
    print("SOURCE UI SMOKE PASSED: public-only UI, legacy settings migration, preserved watchlist, stopped-request isolation, persisted runtime logs")


if __name__ == "__main__":
    smoke()
