"""离线检查表格边框与合并按钮，包含请求进行中停止和重新启动。"""
import copy
import sys
import tempfile
import threading
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from ctk_kit import CTkButton, tokens
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App, DEFAULTS
from engine import atomic_json
from smoke_sources import pump
from test_engine import sample
from ui_theme import colors


def smoke():
    with tempfile.TemporaryDirectory() as temporary:
        directory = Path(temporary)
        stocks = [{"code": f"sh{600000 + i}", "name": f"边框测试{i}", "enabled": True} for i in range(20)]
        atomic_json(directory / "settings.json", dict(DEFAULTS, stocks=stocks, stock_rows=3,
                    signals=["accumulate"], sound=False, native=False, interval=3600))
        root = tk.Tk()
        errors = []
        root.report_callback_exception = lambda *args: errors.append(args)
        app = App(root, directory, auto_start=False)
        entered, release = threading.Event(), threading.Event()
        try:
            root.update()
            style = ttk.Style(root)
            assert style.lookup("Treeview", "bordercolor") == colors.BORDER
            assert style.lookup("Danger.TButton", "foreground") == colors.DANGER
            for index in range(70):
                app.log("提醒", "sh600000", "吸筹", f"测试信号 {index}", "测试股票")
            pump(root, lambda: not app.pending_history)
            for tab, table in (("盯盘设置", app.stocks), ("日志", app.history)):
                app.tabs.set(tab)
                root.update()
                lines = [line for line in table._grid_lines if line.winfo_ismapped()]
                assert any(line.winfo_width() == 1 for line in lines), "缺少列边框"
                assert any(line.winfo_height() == 1 for line in lines), "缺少行边框"
                assert all(line.cget("bg") == colors.BORDER for line in lines)
                old = table.yview()
                line = lines[0]
                line.event_generate("<MouseWheel>", x=1, y=0, delta=-120)
                root.update()
                assert table.yview()[0] > old[0], "边框不应拦截滚轮"
                assert any(line.winfo_ismapped() for line in table._grid_lines)
                table.yview_moveto(0)
            root.update()
            double_clicks = []
            app.history.bind("<Double-1>", lambda _: double_clicks.append(True))
            app.history.bind("<<BorderedRowDoubleClick>>", lambda _: double_clicks.append(True))
            line = next(line for line in app.history._grid_lines if line.winfo_ismapped() and line.winfo_width() == 1)
            for stamp in (1000, 1100):
                line.event_generate("<ButtonPress-1>", x=0, y=12, time=stamp)
                line.event_generate("<ButtonRelease-1>", x=0, y=12, time=stamp + 20)
            root.update()
            assert double_clicks and app.history.selection(), "边框不应拦截选中或双击记录"
            app.tabs.set("盯盘设置")
            app.config["stocks"] = stocks[:1]
            app.refresh_stocks()
            root.update()
            button = app.start_button
            assert button.cget("text") == "开始盯盘" and button.cget("fg_color") == tokens.COLOR_ACCENT
            assert sum(isinstance(widget, CTkButton) and widget.cget("text") in ("开始盯盘", "停止盯盘", "停止")
                       for widget in button.master.winfo_children()) == 1

            def provider(_):
                entered.set()
                assert release.wait(5)
                return copy.deepcopy(sample())

            with patch.object(app.market, "minute", side_effect=provider):
                button.invoke()
                pump(root, entered.is_set)
                assert app.running and app.busy and button.cget("state") == "normal"
                assert button.cget("text") == "停止盯盘" and button.cget("style") == "Danger.TButton"
                button.invoke()
                assert not app.running and app.poll_cancel.is_set() and app.timer is None
                assert button.cget("text") == "开始盯盘" and button.cget("fg_color") == tokens.COLOR_ACCENT
                release.set()
                pump(root, lambda: not app.busy)
                assert not app.snapshots and not app.popups, "停止后不能接收旧请求的行情或提醒"
                button.invoke()
                pump(root, lambda: not app.busy and bool(app.snapshots))
                assert app.running and app.timer is not None and button.cget("text") == "停止盯盘"
                button.invoke()
                assert not app.running and app.timer is None and button.cget("text") == "开始盯盘"

            app.config["stocks"][0]["enabled"] = False
            button.invoke()
            assert not app.running and button.cget("fg_color") == tokens.COLOR_ACCENT
            app.setting_vars["interval"].set("0")
            with patch("app.messagebox.showerror") as error:
                button.invoke()
                assert error.called
            assert not app.running and button.cget("text") == "开始盯盘"
            assert not errors, errors
        finally:
            release.set()
            app.close()
    print("TABLE / MONITOR SMOKE PASSED: row/column borders, scrolling, one button, danger style, cancellation, restart and validation")


if __name__ == "__main__":
    smoke()
