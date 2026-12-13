"""信号／记录类型全选、部分选择、独立性及重启恢复。"""
import json
import sys
import tempfile
import tkinter as tk
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App, DEFAULTS
from engine import atomic_json
from smoke_sources import pump


def smoke():
    with tempfile.TemporaryDirectory() as temporary:
        directory = Path(temporary)
        atomic_json(directory / "settings.json", dict(DEFAULTS, native=False, sound=False))
        root = tk.Tk()
        app = App(root, directory, auto_start=False)
        try:
            root.update()
            assert app.signal_all_var.get() == 1
            assert app.history_all_var.get() == -1 and not app.history_filter_vars["运行"].get()
            key = next(iter(app.signal_checks))
            app.signal_checks[key].invoke()
            assert app.signal_all_var.get() == -1
            app.signal_all_check.invoke()
            assert app.signal_all_var.get() == 1 and all(var.get() for var in app.signal_vars.values())
            app.signal_all_check.invoke()
            assert app.signal_all_var.get() == 0 and not any(var.get() for var in app.signal_vars.values())
            assert app.config["signals"] == [] and not app.sound_var.get() and not app.native_var.get()
            app.log("运行", "", "", "全选测试运行记录")
            app.log("提醒", "sh600000", "庄", "全选测试信号", "测试股票")
            pump(root, lambda: not app.pending_history)
            app.history_all_check.invoke()
            assert app.history_all_var.get() == 1 and all(var.get() for var in app.history_filter_vars.values())
            assert any(app.history.set(row, "signal") == "运行" for row in app.history.get_children())
            assert app.config["signals"] == [], "记录类型全选不应改变提醒信号设置"
            app.history_all_check.invoke()
            assert app.history_all_var.get() == 0 and not app.history.get_children()
            app.add_history_filter("新增测试类型")
            assert app.history_all_var.get() == -1, "新类型的默认选择应同步到全选状态"
            app.history_filter_checks["新增测试类型"].invoke()
            assert app.history_all_var.get() == 0
            app.history_search_var.set("600000")
            app.history_all_check.invoke()
            assert app.history_stock_query == "600000"
            assert all("600000" in app.history.set(row, "stock") for row in app.history.get_children())
            app.history_all_check.invoke()
            assert not app.history.get_children()
            app.history_filter_checks["分时低吸"].invoke()
            assert app.history_all_var.get() == -1
            assert all(app.history.set(row, "signal") == "分时低吸" for row in app.history.get_children())
            app.signal_checks[key].invoke()
            assert app.signal_all_var.get() == -1
            saved = json.loads((directory / "settings.json").read_text(encoding="utf-8"))
            assert saved["signals"] == [key]
            assert "运行" in saved["history_hidden_types"] and "分时低吸" not in saved["history_hidden_types"]
        finally:
            app.close()
        root = tk.Tk()
        app = App(root, directory, auto_start=False)
        try:
            root.update()
            assert app.signal_all_var.get() == -1 and app.signal_vars[key].get()
            assert app.history_all_var.get() == -1 and app.history_filter_vars["分时低吸"].get()
            assert not app.history_filter_vars["运行"].get()
        finally:
            app.close()
    print("SELECT ALL SMOKE PASSED: all/none/mixed states, defaults, new types, independent settings, combined search, persistence and restart")


if __name__ == "__main__":
    smoke()
