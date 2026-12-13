"""记录股票搜索：全量历史分页、代码/名称/首字母、联合筛选及实时新增。"""
import json
import sqlite3
import sys
import tempfile
import tkinter as tk
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App, DEFAULTS
from engine import atomic_json, china_now
from history_store import HistoryStore
from smoke_sources import pump


def smoke():
    with tempfile.TemporaryDirectory() as temporary:
        directory = Path(temporary)
        now = china_now()
        store = HistoryStore(directory)
        for index in range(620):
            store.append("提醒", "sh688172", "庄", f"旧目标-{index}", "芯片观察", now=now - timedelta(hours=2), commit=False)
        store.append("提醒", "sh688172", "分时买入", "目标买入", "芯片观察", now=now - timedelta(hours=1))
        for index in range(650):
            store.append("提醒", "sz000628", "庄", f"其它-{index}", "高新发展", now=now, commit=False)
        store.connection.commit()
        store.close()
        atomic_json(directory / "settings.json", dict(DEFAULTS, native=False, sound=False))
        root = tk.Tk()
        app = App(root, directory, auto_start=False)
        try:
            root.update()
            assert len(app.history.get_children()) == 500
            assert all("688172" not in app.history.set(row, "stock") for row in app.history.get_children())
            with patch("stock_search.public_search", side_effect=AssertionError("历史搜索不应联网")):
                app.history_search_var.set("688172")
                pump(root, lambda: app.history_stock_query == "688172")
                assert len(app.history.get_children()) == 500
                assert all("688172" in app.history.set(row, "stock") for row in app.history.get_children())
                app.history_more.invoke()
                assert len(app.history.get_children()) == 621
                assert app.history_more.instate(["disabled"])
                for query in ("ydw", "燕东微", "观察", "688172.SH"):
                    app.history_search_var.set(query)
                    app.history_search_button.invoke()
                    assert len(app.history.get_children()) == 500, query
                    assert all("688172" in app.history.set(row, "stock") for row in app.history.get_children()), query
                app.history_filter_checks["分时低吸"].invoke()
                assert len(app.history.get_children()) == 1
                app.log("提醒", "sh688172", "庄", "被类型筛选隐藏", "燕东微")
                app.log("提醒", "sz000628", "分时买入", "被股票筛选隐藏", "高新发展")
                assert len(app.history.get_children()) == 1
                app.log("提醒", "sh688172", "分时买入", "匹配的新记录", "燕东微")
                pump(root, lambda: not app.pending_history)
                assert len(app.history.get_children()) == 2
                with patch.object(HistoryStore, "append", side_effect=sqlite3.OperationalError("模拟磁盘故障")):
                    app.log("提醒", "sz000628", "分时买入", "其它股票不能穿过筛选", "高新发展")
                    pump(root, lambda: not app.pending_history)
                    assert "模拟磁盘故障" in app.status_var.get()
                    assert len(app.history.get_children()) == 2
                app.history_search_var.set("not_a_real_stock_xyz")
                app.history_search_button.invoke()
                assert not app.history.get_children() and app.history_more.instate(["disabled"])
                app.history_search_clear.invoke()
                assert not app.history_stock_query and not app.history_search_var.get()
                assert len(app.history.get_children()) == 3
                app.history_filter_checks["分时低吸"].invoke()
                assert len(app.history.get_children()) == 500
                assert app.config["signals"] == DEFAULTS["signals"] and not app.config["stocks"]
                assert not app.popups and not app.running
                app.history_search_var.set("关闭前的待执行检索")
        finally:
            app.close()
    print("HISTORY STOCK SEARCH PASSED: offline code/name/initials, all-history paging, combined signal types, live records, clear, disk-error isolation, pending-search cancellation")


if __name__ == "__main__":
    smoke()
