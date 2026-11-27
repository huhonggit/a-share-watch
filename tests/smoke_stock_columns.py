"""开盘价/昨收涨幅、真实表头拖动、重启列宽恢复及异常配置隔离。"""
import json
import math
import sys
import tempfile
import tkinter as tk
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App, DEFAULTS, STOCK_COLUMNS
from engine import atomic_json
from smoke_sources import pump
from test_engine import sample


def drag_column(root, tree, column, delta, stamp):
    tree.xview_moveto(0)
    root.update()
    identifier = f"#{list(tree['columns']).index(column) + 1}"
    point = next((x, y) for y in range(5, 25) for x in range(tree.winfo_width())
                 if tree.identify_region(x, y) == "separator" and tree.identify_column(x) == identifier)
    x, y = point
    original = tree.column(column, "width")
    tree.event_generate("<ButtonPress-1>", x=x, y=y, time=stamp)
    tree.event_generate("<B1-Motion>", x=x + delta, y=y, state=0x100, time=stamp + 20)
    tree.event_generate("<ButtonRelease-1>", x=x + delta, y=y, time=stamp + 40)
    root.update()
    # Treeview 分隔线有数像素的命中区，最终宽度以控件实际结果为准。
    assert abs(tree.column(column, "width") - original - delta) <= 6, (column, original, tree.column(column, "width"))


def smoke():
    with tempfile.TemporaryDirectory() as temporary:
        directory = Path(temporary)
        stocks = [{"code": "sh600000", "name": "列显示测试", "enabled": True}]
        atomic_json(directory / "settings.json", dict(DEFAULTS, stocks=stocks, signals=["dealer"], native=False))
        root = tk.Tk()
        app = App(root, directory, auto_start=False)
        try:
            root.update()
            assert not app.formula_status_label.winfo_ismapped(), "正常就绪信息应隐藏且不占空间"
            snapshot = sample()
            snapshot.opening, snapshot.previous, snapshot.current = 12, 10, 11
            app.snapshots[snapshot.code] = (snapshot, 9, 13)
            app.refresh_stocks()
            assert app.stocks.set(snapshot.code, "opening") == "12.000"
            assert app.stocks.set(snapshot.code, "change") == "+10.00%", "涨幅必须相对昨收计算"
            root.update()
            for column in ("price", "change"):
                label = app.stocks.quote_labels[(snapshot.code, column)]
                assert label.winfo_ismapped() and label.cget("fg") == "#d93025"
                assert label.cget("text") == app.stocks.set(snapshot.code, column)
            snapshot.current = 9.5
            app.render_snapshot(snapshot, 9, 13)
            assert app.stocks.set(snapshot.code, "change") == "-5.00%"
            root.update()
            assert all(app.stocks.quote_labels[(snapshot.code, column)].cget("fg") == "#008542"
                       for column in ("price", "change"))
            snapshot.current = 10
            app.render_snapshot(snapshot, 9, 13)
            root.update()
            assert all(app.stocks.quote_labels[(snapshot.code, column)].cget("fg") == "#008542"
                       for column in ("price", "change")), "平盘按要求显示绿色"
            app.stocks.selection_set(snapshot.code)
            root.update()
            assert all(app.stocks.quote_labels[(snapshot.code, column)].cget("fg") == "#008542"
                       for column in ("price", "change")), "选中行仍需显示绿色"
            app.stocks.selection_remove(snapshot.code)
            snapshot.opening, snapshot.previous = math.nan, 0
            app.render_snapshot(snapshot, 9, 13)
            assert app.stocks.set(snapshot.code, "opening") == "—"
            assert app.stocks.set(snapshot.code, "change") == "—"
            root.update()
            assert all(not app.stocks.quote_labels[(snapshot.code, column)].winfo_ismapped()
                       for column in ("price", "change")), "昨收缺失时不保留旧颜色"
            app.messages.put(("error", app.generation, snapshot.code, "模拟获取失败"))
            pump(root, lambda: snapshot.code not in app.snapshots)
            assert all(app.stocks.set(snapshot.code, column) == "—" for column in ("price", "opening", "change"))
            root.update()
            assert snapshot.code not in app.stocks.quote_colors
            drag_column(root, app.stocks, "code", 45, 1000)
            drag_column(root, app.stocks, "price", 60, 3000)
            expected = {key: app.stocks.column(key, "width") for key, _, _ in STOCK_COLUMNS}
            saved = json.loads((directory / "settings.json").read_text(encoding="utf-8"))
            assert saved["stock_column_widths"] == expected, "松开表头后应立即保存列宽"
        finally:
            app.close()
        root = tk.Tk()
        app = App(root, directory, auto_start=False)
        try:
            root.update()
            assert {key: app.stocks.column(key, "width") for key, _, _ in STOCK_COLUMNS} == expected
            original_height = root.winfo_height()
            root.geometry(f"940x{original_height}")
            root.update()
            assert {key: app.stocks.column(key, "width") for key, _, _ in STOCK_COLUMNS} == expected
            assert app.stocks.xview()[1] < 1
        finally:
            app.close()
        saved["stock_column_widths"] = {"code": "bad", "opening": -10, "change": 165, "name": 99999999}
        atomic_json(directory / "settings.json", saved)
        root = tk.Tk()
        app = App(root, directory, auto_start=False)
        try:
            root.update()
            assert app.config["stocks"] == stocks and app.config["signals"] == ["dealer"]
            assert not app.startup_errors, "无效列宽不应重置其它设置"
            assert app.stocks.column("change", "width") == 165
            assert app.stocks.column("code", "width") == 85
            assert app.stocks.column("opening", "width") == 140
        finally:
            app.close()
    print("STOCK COLUMN SMOKE PASSED: opening/latest change, missing quotes, native separator drag, immediate persistence, restart restore, window resize, invalid-width isolation")


if __name__ == "__main__":
    smoke()
