"""离线验证双页签、记录填充、列宽、自动启动及停止/关闭取消启动。"""
import copy
import sys
import tempfile
import tkinter as tk
from pathlib import Path
from tkinter import ttk
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App, DEFAULTS
from engine import atomic_json
from smoke_sources import pump
from test_engine import sample


def check_layout(root, app):
    assert [app.tabs.tab(tab, "text") for tab in app.tabs.tabs()] == ["盯盘设置", "信号", "日志"]
    assert app.tabs.cget("style") == "Card.TNotebook"
    assert app.tabs.select() == str(app.watch_tab)
    assert int(app.stocks.cget("height")) == 12
    for checks in (app.history_filter_checks,):
        for index, check in enumerate(checks.values()):
            assert int(check.grid_info()["row"]) == index // 6
            assert int(check.grid_info()["column"]) == index % 6
    for column, expected in {"enabled": 100, "price": 140, "support": 140,
                             "resistance": 140, "time": 250}.items():
        assert app.stocks.column(column, "width") == expected, column
    app.tabs.select(app.records_tab)
    root.update()
    original_width, original_height = root.winfo_width(), root.winfo_height()
    root.geometry(f"{original_width - 180}x{original_height - 120}")
    root.update()
    height = app.history_panel.winfo_height()
    tree_height = app.history.winfo_height()
    width, window_height = root.winfo_width(), root.winfo_height()
    root.geometry(f"{width + 180}x{window_height + 120}")
    root.update()
    assert abs(app.history_panel.winfo_height() - height - 120) <= 2, "记录区未填满新增空间"
    assert abs(app.history.winfo_height() - tree_height - 120) <= 2
    assert app.history_panel.winfo_height() == app.records_tab.winfo_height() - 20
    # 在记录页触发一轮，监控继续、后台股票表继续更新，且不会抢回默认页。
    app.poll()
    pump(root, lambda: not app.busy)
    assert app.running and app.tabs.select() == str(app.records_tab)
    root.geometry(f"{width}x{window_height}")
    root.update()
    assert abs(app.history_panel.winfo_height() - height) <= 2
    root.geometry(f"{min(original_width, 1000)}x{original_height}")
    app.tabs.select(app.watch_tab)
    root.update()
    assert app.stocks.xview()[1] < 1, "宽表应可以横向滚动"
    app.stocks.xview_moveto(1)
    root.update()
    assert app.stocks.xview()[0] > 0, "无法查看右侧列"
    root.geometry(f"{original_width}x{original_height}")
    # 窄窗口及新出现的记录类型仍固定六列，通过文字换行避免勾选框超出右侧。
    app.add_history_filter("新出现的较长信号类型，用于验证六列布局")
    root.geometry(f"940x{original_height}")
    for page, checks in ((app.records_tab, app.history_filter_checks),):
        app.tabs.select(page)
        root.update()
        for index, check in enumerate(checks.values()):
            assert int(check.grid_info()["row"]) == index // 6
            assert int(check.grid_info()["column"]) == index % 6
            assert check.winfo_x() + check.winfo_width() <= check.master.winfo_width(), check.cget("text")
    root.geometry(f"{original_width}x{original_height}")
    app.tabs.select(app.watch_tab)
    root.update()
    # 连续拖动到两端时仍有有效表格，设置校验不会因为高度越界而丢失其它设置。
    row_height = int(ttk.Style(root).lookup(app.stocks.cget("style"), "rowheight"))
    for delta, expected_rows in ((-10000, 3), (10000, 60), (-(60 - 12) * row_height, 12)):
        end_y = 400 + delta
        app.stock_resize.event_generate("<ButtonPress-1>", x=10, y=5, rooty=400)
        app.stock_resize.event_generate("<B1-Motion>", x=10, y=5, rooty=end_y)
        app.stock_resize.event_generate("<ButtonRelease-1>", x=10, y=5, rooty=end_y)
        root.update()
        assert app.config["stock_rows"] == expected_rows
        assert int(app.stocks.cget("height")) == expected_rows


def smoke():
    with tempfile.TemporaryDirectory() as temporary:
        directory = Path(temporary)
        calls = []

        def provider(code):
            calls.append(code)
            snapshot = copy.deepcopy(sample())
            return snapshot

        with patch("market_process.MarketClient.minute", side_effect=provider), \
             patch("urllib.request.urlopen", side_effect=AssertionError("此测试不应联网")):
            for source in ("public", "tdx"):
                settings = directory / source
                atomic_json(settings / "settings.json", dict(DEFAULTS, interval=3600, sound=False, native=False,
                    data_source=source, tdx_dir="removed-directory", tdx_auto_refresh=True, signals=["accumulate"],
                    stocks=[{"code": "sh600000", "name": "测试", "enabled": True}]))
                root = tk.Tk()
                app = App(root, settings)
                try:
                    assert not app.running, "界面就绪前不应开始"
                    pump(root, lambda: app.running and "sh600000" in app.snapshots and not app.busy)
                    assert calls[-1] == "sh600000" and app.config["data_source"] == "public", "未迁移为公开行情自动盯盘"
                    assert app.start_button.instate(["!disabled"])
                    assert app.start_button.cget("text") == "停止盯盘"
                    assert app.start_button.cget("style") == "Danger.TButton"
                    assert app.timer is not None
                    check_layout(root, app)
                    app.stop()
                    root.update()
                    assert not app.running and app.timer is None and app.auto_start_timer is None
                    assert app.start_button.instate(["!disabled"])
                finally:
                    app.close()

            before = len(calls)
            root = tk.Tk()
            app = App(root, directory / "public")
            app.stop()
            root.update()
            assert not app.running and len(calls) == before, "停止后仍触发了待执行的自动启动"
            app.close()
            root = tk.Tk()
            app = App(root, directory / "public")
            app.close()
            assert len(calls) == before, "关闭后仍触发自动启动"
            for stocks in ([], [{"code": "sh600000", "name": "暂停", "enabled": False}]):
                settings = directory / "empty"
                atomic_json(settings / "settings.json", dict(DEFAULTS, stocks=stocks))
                root = tk.Tk()
                app = App(root, settings)
                root.update()
                assert not app.running and not app.busy
                assert "启用至少一只股票" in app.status_var.get()
                assert len(calls) == before
                app.close()
    print("LAYOUT / STARTUP SMOKE PASSED: two tabs, default watch tab, doubled table height, records fill, polling across tabs, wide columns, autostart, cancellation")


if __name__ == "__main__":
    smoke()
