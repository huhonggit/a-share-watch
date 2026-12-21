"""分时简图的真实单元格绘制、滚动、选中、刷新、错误清理和拖动列宽。"""
import sys
import tempfile
import tkinter as tk
from dataclasses import replace
from pathlib import Path
from tkinter import ttk
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App, DEFAULTS, create_desktop_window
from engine import atomic_json
from sparkline import make_series
from ui_theme import colors
from stock_table import STOCK_ROW_HEIGHT
from smoke_sources import pump
from smoke_stock_columns import drag_column
from test_engine import sample


def smoke():
    errors = []
    with tempfile.TemporaryDirectory() as temporary:
        directory = Path(temporary)
        stocks = [{"code": f"sh{600000 + index}", "name": f"简图测试{index}", "enabled": True} for index in range(20)]
        atomic_json(directory / "settings.json", dict(DEFAULTS, stocks=stocks, stock_rows=3, native=False, sound=False))
        root = create_desktop_window()
        root.report_callback_exception = lambda *error: errors.append(error)
        app = App(root, directory, auto_start=False)
        try:
            root.update()
            tree = app.stocks
            assert tuple(tree["columns"][:5]) == ("tag", "code", "name", "sparkline", "enabled")
            assert tree.bbox("sh600000")[3] == STOCK_ROW_HEIGHT == 50
            assert int(ttk.Style(root).lookup("Treeview", "rowheight")) == 29, "运行记录行高应保留"
            chart = tree.sparkline_views["sh600000"]
            assert chart.find_withtag("placeholder")
            snapshot = sample([9, 10, 11], ["0930", "1000", "1030"])
            app.snapshots[snapshot.code] = (snapshot, 8, 12)
            app.render_snapshot(snapshot, 8, 12)
            root.update()
            assert chart.find_withtag("trace") and chart.find_withtag("previous")
            original = [chart.coords(item) for item in chart.find_withtag("trace")]
            assert {chart.itemcget(item, "fill") for item in chart.find_withtag("trace")} == {colors.DANGER, colors.SUCCESS}
            with patch.object(app.radar, "open") as opened:
                for stamp in (1000, 1100):
                    chart.event_generate("<ButtonPress-1>", x=20, y=20, time=stamp)
                    chart.event_generate("<ButtonRelease-1>", x=20, y=20, time=stamp + 30)
                root.update()
                assert opened.called and opened.call_args.args == (snapshot.code,)
            tree.selection_remove(snapshot.code)
            for previous, color in ((10, colors.DANGER), (12, colors.SUCCESS)):
                one_side = replace(snapshot, closes=[11, 11.1, 11.2], previous=previous)
                app.render_snapshot(one_side, 8, 12)
                root.update()
                assert not chart.find_withtag("previous"), "范围外的昨收不应影响最高最低坐标"
                traces = chart.find_withtag("trace")
                assert all(chart.itemcget(item, "fill") == color for item in traces)
                ys = [y for item in traces for y in chart.coords(item)[1::2]]
                assert abs(min(ys) - 6) < 1e-6
                assert abs(max(ys) - (chart.winfo_height() - 6)) < 1e-6
            updated = replace(snapshot, closes=[9, 11, 9])
            app.snapshots[snapshot.code] = (updated, 8, 12)
            app.render_snapshot(updated, 8, 12)
            root.update()
            assert [chart.coords(item) for item in chart.find_withtag("trace")] != original
            tree.yview_moveto(1)
            root.update()
            assert not chart.winfo_ismapped()
            tree.yview_moveto(0)
            root.update()
            assert chart.winfo_ismapped()
            tree.xview_moveto(1)
            root.update()
            assert not chart.winfo_ismapped()
            tree.xview_moveto(0)
            root.update()
            drag_column(root, tree, "sparkline", 65, 3000)
            root.update()
            saved_width = tree.column("sparkline", "width")
            assert chart.winfo_width() == saved_width - 2
            assert app.config["stock_column_widths"]["sparkline"] == saved_width
            app.refresh_stocks()
            root.update()
            assert chart.find_withtag("trace"), "重绘股票列表应恢复缓存简图"
            offscreen = replace(snapshot, code=stocks[-1]["code"])
            with patch("stock_table.make_series", wraps=make_series) as build_series, \
                    patch.object(tree, "visible_rows", wraps=tree.visible_rows) as scan_rows:
                app.render_snapshot(offscreen, 8, 12)
                root.update_idletasks()
                build_series.assert_not_called()
                scan_rows.assert_not_called()
            peak_visible = 0
            for step in range(21):
                tree.yview_moveto(step / 20)
                root.update()
                peak_visible = max(peak_visible, len(tree.visible_rows()))
                assert len(tree.sparkline_views) <= 2 * peak_visible
                assert len(tree.code_labels) <= 2 * peak_visible
            assert snapshot.code not in tree.sparkline_views
            assert len(tree.sparkline_views) + len(tree._overlay_pool["sparkline"]) <= 3 * peak_visible
            tagged = next(code for code in tree.visible_rows()
                          if code in tree.tag_selects and tree.tag_selects[code].winfo_ismapped())
            select = tree.tag_selects[tagged]
            select.set("抓板")
            select.event_generate("<<ComboboxSelected>>")
            assert app.stock_by_code[tagged]["tag"] == "抓板"
            assert app.stock_by_code[snapshot.code].get("tag", "普通") == "普通"
            tree.yview_moveto(0)
            root.update()
            chart = tree.sparkline_views[snapshot.code]
            assert chart.find_withtag("trace")
            app.messages.put(("error", app.generation, snapshot.code, "模拟行情失败"))
            pump(root, lambda: snapshot.code not in app.snapshots)
            root.update()
            assert not chart.find_withtag("trace") and chart.find_withtag("placeholder")
            app.stocks.selection_set(snapshot.code)
            app.remove_stock()
            root.update()
            assert snapshot.code not in tree.sparkline_views
            assert not errors, errors
        finally:
            app.close()
        root = create_desktop_window()
        app = App(root, directory, auto_start=False)
        try:
            root.update()
            assert app.stocks.column("sparkline", "width") == saved_width
        finally:
            app.close()
    print("SPARKLINE SMOKE PASSED: taller stock rows, separate history style, real traces, updates, scrolling, double-click, column persistence and quote error cleanup")


if __name__ == "__main__":
    smoke()
