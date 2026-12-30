"""股票输入候选、键盘选择、备注维护和过期检索响应的桌面回归。"""
import json
import sys
import tempfile
import threading
import time
import tkinter as tk
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App, DEFAULTS, create_desktop_window
from engine import atomic_json
from public_market import parse_kline_snapshot
from stock_search import Stock
from stock_picker import StockPicker
from test_public_market import NOW, payload


def pump(root, condition, seconds=5):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "股票检索界面响应超时"
        root.update()
        time.sleep(0.01)


def smoke_etf():
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory)
        options = dict(DEFAULTS, stocks=[], signals=[], sound=False, native=False)
        atomic_json(path / "settings.json", options)
        etf = Stock("sz159915", "创业板ETF易方达", "CYBETFYFD")
        root = create_desktop_window()
        app = App(root, path, auto_start=False)
        try:
            with patch("stock_search.public_search", return_value=[etf]), \
                 patch("app.messagebox.showerror", side_effect=AssertionError("ETF 添加不应报错")):
                pump(root, app.stocks.winfo_viewable)
                app.code_var.set("588170")
                app.stock_picker.submit()
                assert app.stocks.exists("sh588170")
                app.code_var.set("创业板ETF")
                pump(root, lambda: app.stock_picker.results == [etf])
                app.stock_picker.choose(0)
                app.stock_picker.submit()
                assert app.stocks.exists(etf.code)

            def quote(code):
                snapshot = parse_kline_snapshot(code, payload(code), NOW)
                snapshot.name = "科创半导体ETF华夏" if code == "sh588170" else etf.name
                return snapshot

            with patch.object(app.market, "minute", side_effect=quote) as minute:
                app.refresh_once()
                pump(root, lambda: not app.busy)
                assert {call.args[0] for call in minute.call_args_list} == {"sh588170", etf.code}
            assert float(app.stocks.set("sh588170", "price")) == 10.2
            pump(root, lambda: app.stock_names_save_timer is None)
        finally:
            app.close()

        root = create_desktop_window()
        app = App(root, path, auto_start=False)
        try:
            assert [(stock["code"], stock["name"]) for stock in app.config["stocks"]] == [
                ("sh588170", "科创半导体ETF华夏"), (etf.code, etf.name)]
        finally:
            app.close()
    print("ETF WATCHLIST SMOKE PASSED")


def smoke():
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory)
        atomic_json(path / "stock_catalog.json", [dict(code=code, name=name, initials=initials) for code, name, initials in
                    [("sz000628", "高新发展", "GXFZ"), ("sz000001", "平安银行", "PAYH"), ("sh600519", "贵州茅台", "GZMT")]])
        atomic_json(path / "settings.json", dict(DEFAULTS,
                    stocks=[], sound=False, native=False))
        formulas = (Path(__file__).with_name("fixture_formula.txt"), Path(__file__).with_name("fixture_galaxy.txt"))
        root = tk.Tk()
        app = App(root, path, formulas, auto_start=False)
        root.update()
        try:
            with patch("stock_search.public_search", side_effect=AssertionError("已有缓存不应重复联网")):
                picker = app.stock_picker
                picker.entry.focus_force()
                app.code_var.set("gxfz")
                assert picker.results and picker.results[0].code == "sz000628", "内存命中应立即返回候选"
                pump(root, lambda: picker.popup is not None and picker.popup.state() == "normal" and bool(picker.results))
                assert picker.results[0].code == "sz000628"
                assert picker.entry.focus_get() == picker.entry, "候选列表不应抢走输入焦点"
                picker.entry.event_generate("<Return>")
                root.update()
                assert app.config["stocks"] == [{"code": "sz000628", "name": "高新发展", "enabled": True}]
                assert not app.code_var.get()
                app.code_var.set("6005")
                assert picker.results and all(stock.code.startswith("sh6005") for stock in picker.results)
                app.code_var.set("600519")
                pump(root, lambda: bool(picker.results) and picker.results[0].code == "sh600519")
                picker.choose(0)
                assert app.code_var.get() == "sh600519" and app.name_var.get() == "贵州茅台"
                app.code_var.set("000001")
                assert not app.name_var.get(), "修改代码时应清掉自动填入的旧名称"
                pump(root, lambda: bool(picker.results) and picker.results[0].code == "sz000001")
                app.name_var.set("自定义备注")
                picker.choose(0)
                assert app.name_var.get() == "自定义备注"
                app.add_stock()
                saved = json.loads((path / "settings.json").read_text(encoding="utf-8"))
                assert saved["stocks"][1]["code"] == "sz000001"
                assert saved["stocks"][1]["name"] == "自定义备注"
                app.code_var.set("GZMT")
                picker.dismiss()
                # 模拟旧请求迟到；Esc 取消后不能重新弹出候选。
                picker.queue.put((picker.generation - 1, "GZMT", app.search_context(),
                                  [Stock("sh600519", "贵州茅台", "GZMT")], "旧结果"))
                pump(root, picker.queue.empty)
                assert not picker.results
                assert picker.popup.state() == "withdrawn"
                app.stocks.selection_set("sz000628")
                root.geometry("960x620+95+65")
                root.update()
                app.edit_stock()
                edit = next(window for window in root.winfo_children()
                            if isinstance(window, tk.Toplevel) and window.title() == "编辑盯盘股票")
                root.update()
                expected_x = root.winfo_rootx() + (root.winfo_width() - edit.winfo_width()) // 2
                expected_y = root.winfo_rooty() + (root.winfo_height() - edit.winfo_height()) // 2
                # Compare the dialog frame origin, allowing for native window decorations.
                assert abs(edit.winfo_x() - expected_x) <= 16, (edit.winfo_x(), expected_x)
                assert abs(edit.winfo_y() - expected_y) <= 40, (edit.winfo_y(), expected_y)
                edit_picker = next(child for frame in edit.winfo_children() for child in frame.winfo_children()
                                   if isinstance(child, StockPicker))
                edit_picker.entry.focus_force()
                edit_picker.variable.set("GZMT")
                pump(root, lambda: bool(edit_picker.results))
                edit_picker.choose(0)
                edit_picker.submit()
                root.update()
                assert app.config["stocks"][0]["code"] == "sh600519"
                assert app.config["stocks"][0]["name"] == "贵州茅台"
                assert not hasattr(app, "path_var")
            # 两个联网线程都被旧输入占用时，新输入命中内置目录仍应立即显示。
            entered = [threading.Event(), threading.Event()]
            release = threading.Event()
            def slow_public(query):
                index = ("__slow_one__", "__slow_two__").index(query)
                entered[index].set()
                assert release.wait(5), "慢请求未被测试释放"
                return [Stock("sh600519", "过期查询", "OLD")]
            with patch("stock_search.public_search", side_effect=slow_public):
                try:
                    picker.entry.focus_force()
                    root.update()
                    app.code_var.set("__slow_one__")
                    with patch("app.messagebox.showerror", side_effect=AssertionError("等待期间不应报代码错误")):
                        picker.submit()
                    pump(root, entered[0].is_set)
                    app.code_var.set("__slow_two__")
                    pump(root, entered[1].is_set)
                    before = time.perf_counter()
                    app.code_var.set("300895")
                    elapsed = time.perf_counter() - before
                    assert picker.results and picker.results[0].code == "sz300895"
                    assert elapsed < 0.5, f"内存命中被慢联网请求阻塞：{elapsed:.3f}s"
                    picker.dismiss()
                finally:
                    release.set()
                pump(root, lambda: not app.stock_search.pending)
                root.update()
                assert picker.popup.state() == "withdrawn", "旧输入返回后不应重新打开候选"
                assert all(stock.name != "过期查询" for stock in picker.results)
        finally:
            app.close()
        print(f"STOCK SEARCH UI SMOKE PASSED: offline code/initials, Enter add, notes, stale-response rejection, lookup with two blocked network workers {elapsed * 1000:.1f}ms")


if __name__ == "__main__":
    smoke()
    smoke_etf()
