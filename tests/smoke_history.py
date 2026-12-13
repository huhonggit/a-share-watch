"""历史页的分页、72 小时清理、旧信号导入和重启恢复，不产生真实提醒。"""
import json
import sys
import tempfile
import tkinter as tk
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App, DEFAULTS
from engine import atomic_json, china_now
from history_store import HistoryStore
from smoke_sources import pump


def smoke():
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory)
        now = china_now()
        store = HistoryStore(path)
        for index in range(1200):
            store.append("运行", "", "", f"运行记录-{index}", now=now - timedelta(minutes=index), commit=False)
        store.append("提醒", "sh600000", "吸筹", "已过期", now=now - timedelta(hours=73))
        store.close()
        alerts = path / "alerts"
        alerts.mkdir()
        old_event = {"code": "sh600000", "name": "旧股票", "signal": "accumulate", "detail": "旧版历史信号",
                     "time": (now - timedelta(hours=2)).isoformat()}
        (alerts / (now.strftime("%Y-%m-%d") + ".jsonl")).write_text(json.dumps(old_event) + "\n", encoding="utf-8")
        atomic_json(path / "settings.json", dict(DEFAULTS, sound=False, native=False))
        root = tk.Tk()
        app = App(root, path, auto_start=False)
        root.update()
        try:
            assert not app.history_filter_vars["运行"].get()
            assert len(app.history.get_children()) == 1, "默认应跳过运行日志并读取较早的真实信号"
            assert not app.popups
            app.log("运行", "", "", "默认隐藏的新运行记录")
            pump(root, lambda: not app.pending_history)
            assert len(app.history.get_children()) == 1
            assert any(row["detail"] == "默认隐藏的新运行记录" for row in app.history_store.load())
            app.history_filter_checks["运行"].invoke()
            assert len(app.history.get_children()) == 500
            assert not app.history_more.instate(["disabled"])
            app.log("运行", "", "", "最新运行记录")
            pump(root, lambda: not app.pending_history)
            assert len(app.history.get_children()) == 500, "实时日志不应无限增加界面行数"
            app.history_more.invoke()
            app.history_more.invoke()
            assert len(app.history.get_children()) == 1203, "超过 1000 条的三天内日志不应丢失"
            assert app.history_more.instate(["disabled"])
            values = [app.history.item(row, "values") for row in app.history.get_children()]
            assert all(value[3] != "已过期" for value in values)
            assert sum(value[3] == "旧版历史信号" for value in values) == 1
            assert not app.popups and app.tabs.select() == str(app.watch_tab), "恢复记录不应补弹或抢页签"
            app.log("行情错误", "sz000628", "", "断线运行日志")
            expired = app.history_store.append("运行", "", "", "运行中到期", now=now - timedelta(hours=73))
            app.render_record(expired)
            root.after_cancel(app.history_timer)
            app.prune_history()
            pump(root, lambda: not app.history.exists(f"log-{expired['id']}"))
            assert not app.history.exists(f"log-{expired['id']}")
            app.history_filter_checks["运行"].invoke()
            app.history_filter_checks["吸筹"].invoke()
            assert all(app.history.item(row, "values")[2] not in ("运行", "吸筹") for row in app.history.get_children())
            app.log("提醒", "sh600000", "吸筹", "新信号也应按筛选隐藏")
            app.log("运行错误", "", "", "运行错误应继续显示")
            pump(root, lambda: not app.pending_history)
            assert any(app.history.item(row, "values")[2] == "运行错误" for row in app.history.get_children())
        finally:
            app.close()
        root = tk.Tk()
        app = App(root, path, auto_start=False)
        root.update()
        try:
            assert not app.history_filter_vars["运行"].get() and not app.history_filter_vars["吸筹"].get()
            assert all(app.history.item(row, "values")[2] not in ("运行", "吸筹") for row in app.history.get_children())
            app.history_filter_checks["运行"].invoke()
            app.history_filter_checks["吸筹"].invoke()
            while not app.history_more.instate(["disabled"]):
                app.history_more.invoke()
            values = [app.history.item(row, "values") for row in app.history.get_children()]
            assert any(value[3] == "断线运行日志" for value in values)
            assert sum(value[3] == "旧版历史信号" for value in values) == 1
            assert len([value for value in values if value[3].startswith("运行记录-")]) == 1200
            assert not app.popups and not app.running
            assert app.tabs.select() == str(app.watch_tab)
            for check in app.history_filter_checks.values():
                if check.getvar(check.cget("variable")):
                    check.invoke()
            assert not app.history.get_children() and app.history_more.instate(["disabled"])
        finally:
            app.close()
    print("HISTORY UI SMOKE PASSED: 1200+ records, pagination, old-signal import, 72-hour cleanup, restart recovery, no historical popups")


if __name__ == "__main__":
    smoke()
