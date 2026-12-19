"""实际 Tk 流程：版本迁移、每行六项、提醒、记录筛选及重启持久化。"""
import copy
import json
import sys
import tempfile
import tkinter as tk
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from tkinter import ttk
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App, DEFAULTS
from daily import GOLDEN_EXTRA_SIGNALS, RETIRED_DAILY_SIGNALS
from engine import BOARD_SIGNALS, BUILTIN_ORIGINAL_SIGNAL_NAMES, CHINA, atomic_json
from smoke_sources import pump
from test_board_formula import sample


def smoke():
    now = datetime(2026, 11, 25, 9, 33, 30, tzinfo=CHINA)
    s = sample([10, 10.001, 10.002], [100, 200, 300])
    ordinary_code = "sz000001"
    s.quote_time = "20261125093330"
    prefix = copy.deepcopy(s)
    for field in ("closes", "volumes", "averages", "minutes", "opens", "highs", "lows"):
        setattr(prefix, field, getattr(prefix, field)[:2])
    prefix.minute = prefix.minutes[-1]
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory)
        atomic_json(path / "settings.json", dict(DEFAULTS, settings_version=9, interval=3600,
            signals=["moneybag", "board_ignition"], native=False, sound=False,
            history_hidden_types=["运行", "主力扫板", "突破（分时）(抓板)"],
            stocks=[{"code": s.code, "name": "起爆测试", "enabled": True},
                    {"code": ordinary_code, "name": "普通股票", "enabled": True}]))
        root = tk.Tk()
        app = App(root, path, auto_start=False)
        try:
            root.update()
            assert app.formula.board is None and not (BOARD_SIGNALS.keys() & app.signal_vars.keys())
            assert app.config["tags"] == ["普通", "抓板"]
            app.board_import_button.invoke()
            app.delete_imported_signal("board_full")
            assert "board_full" not in app.signal_vars
            app.board_import_button.invoke()
            app.board_import_button.invoke()
            for tag in ("普通", "抓板"):
                assert not any(isinstance(child, ttk.Button) for child in app.tag_editor.chips[tag].winfo_children())
                app.remove_tag(tag)
            assert app.config["tags"] == ["普通", "抓板"]
            assert app.signal_tag_selects["moneybag"].get() == "普通"
            assert len(app.imports) == 1
            assert set(app.config["signals"]) == {"moneybag", *BOARD_SIGNALS, *GOLDEN_EXTRA_SIGNALS} - set(RETIRED_DAILY_SIGNALS)
            assert "主力扫板" not in app.history_filter_vars
            assert not app.history_filter_vars["主力扫板(抓板)"].get()
            assert not app.history_filter_vars["突破(抓板)"].get()
            assert "突破（分时）(抓板)" not in app.history_filter_vars
            for key, label in BOARD_SIGNALS.items():
                assert label.endswith("(抓板)")
                assert app.signal_checks[key].cget("text") == BUILTIN_ORIGINAL_SIGNAL_NAMES[key]
                assert app.signal_tag_selects[key].get() == "抓板"
                assert label in app.history_filter_checks
            assert not app.signal_vars["dealer"].get(), "升级不能改动原有信号的选择"
            for widgets in (app.history_filter_checks,):
                slots = [widget.grid_info() for widget in widgets.values()]
                assert max(int(slot["column"]) for slot in slots) == 5
                assert all(sum(slot["row"] == row for slot in slots) <= 6 for row in {s["row"] for s in slots})
            for key, variable in app.signal_vars.items():
                variable.set(key == "board_ignition")
            app.read_settings()
            stock_select = app.stocks.tag_selects[s.code]
            stock_select.set("抓板")
            stock_select.event_generate("<<ComboboxSelected>>")
            with patch.object(app.market, "minute", side_effect=lambda code: replace(prefix, code=code)) as fetch, \
                 patch("engine.china_now", return_value=now), patch("app.china_now", return_value=now):
                app.start()
                pump(root, lambda: not app.busy)
                assert not app.popups
                fetch.side_effect = lambda code: replace(s, code=code)
                app.poll()
                pump(root, lambda: not app.busy)
                assert len(app.popups) == 1
                popup = app.popups[0]
                content = next(widget for child in popup.winfo_children()
                               for widget in child.winfo_children() if isinstance(widget, tk.Text))
                popup_text = content.get("1.0", "end-1c")
                assert "价格" in popup_text and "指标：" not in popup_text
                rows = [row for row in app.history_store.load() if row.get("event")]
                assert len(rows) == 1 and rows[0]["signal"] == "起爆（分时）(抓板)"
                event = rows[0]["event"]
                assert event["code"] == s.code and ordinary_code in app.snapshots
                assert event["indicator"]["indicator_file"] == "抓板起爆分时.txt"
                app.poll()
                pump(root, lambda: not app.busy)
                assert len(app.popups) == 1
                app.history_filter_checks["起爆（分时）(抓板)"].invoke()
                assert not any(app.history.set(i, "signal") == "起爆（分时）(抓板)" for i in app.history.get_children())
                app.delete_imported_signal("board_ignition")
                app.stop()
        finally:
            app.close()
        settings_path = path / "settings.json"
        saved = json.loads(settings_path.read_text(encoding="utf-8"))
        saved["settings_version"] = 16
        saved["tags"] = ["普通", "打板", "抓板", "自定义"]
        saved["signal_tags"] = dict.fromkeys(saved["signal_tags"], "打板")
        next(stock for stock in saved["stocks"] if stock["code"] == s.code)["tag"] = "打板"
        atomic_json(settings_path, saved)
        root = tk.Tk()
        app = App(root, path, auto_start=False)
        try:
            root.update()
            assert app.config["tags"] == ["普通", "抓板", "自定义"]
            assert app.stocks.tag_selects[s.code].get() == "抓板"
            assert "board_ignition" not in app.signal_vars and "board_full" in app.signal_vars
            assert app.signal_tag_selects["board_full"].get() == "抓板"
            assert not app.history_filter_vars["起爆（分时）(抓板)"].get()
            assert app.config["signals"] == [], "再次启动不能重新勾选已关闭的新信号"
            assert any(row.get("event", {}).get("signal") == "board_ignition" for row in app.history_store.load())
            for key in list(app.imports[0].labels):
                app.delete_imported_signal(key)
            assert not app.imports and not app.config["imported_formulas"]
        finally:
            app.close()
    print("BOARD UI SMOKE PASSED: upgrade, six-column checkboxes, real calculation, popup, deduplication, history filter and restart")


if __name__ == "__main__":
    smoke()
