"""在交易时段回放被延迟的行情、公式结果和历史写入，通过真实窗口控件修改盯盘设置。"""
import gc
import json
import sys
import tempfile
import threading
import tkinter as tk
import weakref
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from tkinter import ttk
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App, DEFAULTS
from engine import CHINA, atomic_json
from history_store import HistoryStore
from signal_results import SignalResult
from smoke_sources import pump
from stock_picker import StockPicker
from test_engine import sample


def smoke():
    first, second, added, replacement = "sh600000", "sz000628", "sh600519", "sz000001"
    stocks = [{"code": code, "name": code, "enabled": True, "short_term": code == first}
              for code in (first, second)]
    now = datetime(2026, 12, 1, 10, 0, tzinfo=CHINA)
    with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
        path = Path(directory)
        atomic_json(path / "settings.json", dict(DEFAULTS, settings_version=14, tags=["普通"], stocks=stocks,
                    signals=["moneybag", "accumulate"], short_term_signals=["moneybag"],
                    interval=3600, native=False, sound=False))
        root = tk.Tk()
        errors = []
        root.report_callback_exception = lambda *error: errors.append(str(error[1]))
        app = App(root, path, auto_start=False)
        root.update()
        assert app.config["tags"] == ["普通", "抓板"]
        assert all(app.stocks.set(code, "tag") == "普通" for code in (first, second))
        assert all(select.get() == "普通" for select in app.signal_tag_vars.values())
        calls, delivered = Counter(), []
        picker_variables = []
        lock = threading.Lock()
        blockers = {}
        releases = []

        def block_next(code):
            entered, release = threading.Event(), threading.Event()
            with lock:
                blockers[code] = entered, release
            releases.append(release)
            return entered, release

        def calculate(formula, period, snapshot, tolerance, imports, enabled, *context):
            with lock:
                calls[snapshot.code] += 1
                number = calls[snapshot.code]
                blocker = blockers.pop(snapshot.code, None)
            if blocker:
                blocker[0].set()
                assert blocker[1].wait(15)
            events = [{"code": snapshot.code, "name": snapshot.name, "signal": key, "detail": f"call-{number}"}
                      for key in enabled if key in ("moneybag", "accumulate", "board_ignition")]
            return SignalResult("", events=events, support=9, resistance=12)

        def edit_selected(code):
            app.edit_stock()
            dialog = root.grab_current()
            assert dialog.title() == "编辑盯盘股票"
            children = dialog.winfo_children()[0].winfo_children()
            picker = next(w for w in children if isinstance(w, StockPicker))
            picker_variables.extend(weakref.ref(var) for var in (picker.variable, picker.hint))
            picker.variable.set(code)
            entry = next(w for w in children if isinstance(w, ttk.Entry))
            entry.delete(0, "end")
            entry.insert(0, "盘中备注")
            next(w for w in children if isinstance(w, ttk.Button)).invoke()
            return dialog

        stack.enter_context(patch("app.china_now", return_value=now))
        stack.enter_context(patch.object(app.market, "minute", side_effect=lambda code: replace(sample(), code=code)))
        stack.enter_context(patch.object(app.formula_workers, "calculate", side_effect=calculate))
        stack.enter_context(patch.object(app, "notify", side_effect=delivered.extend))
        stack.enter_context(patch.object(sys, "unraisablehook",
                                        side_effect=lambda error: errors.append(str(error.exc_value))))
        try:
            a_entered, a_release = block_next(first)
            b_entered, b_release = block_next(second)
            app.start_button.invoke()
            pump(root, lambda: a_entered.is_set() and b_entered.is_set())
            timer = app.timer
            app.code_var.set(added)
            app.add_stock()
            pump(root, lambda: added in app.snapshots)
            assert app.timer == timer
            app.stocks.selection_set(first)
            app.toggle_stock()
            assert app.stocks.set(first, "status") == "该股票已暂停"
            app.toggle_stock()
            app.remove_stock()
            app.stocks.selection_set(second)
            edit_selected(second)
            b_release.set()
            a_release.set()
            pump(root, lambda: not app.busy and not app.pending_popup_events)
            assert first not in app.snapshots and first not in app.daily_status
            assert app.stocks.set(second, "name") == "盘中备注"
            assert calls[second] == 1 and any(e["code"] == second for e in delivered)
            assert all(e["code"] != first for e in delivered)

            # A code changed in the editor is a new watch. Its old quote must never return.
            old_entered, old_release = block_next(second)
            app.refresh_once()
            pump(root, old_entered.is_set)
            edit_selected(replacement)
            pump(root, lambda: replacement in app.snapshots)
            old_release.set()
            pump(root, lambda: not app.busy)
            assert second not in app.snapshots and not app.stocks.exists(second)
            assert app.stocks.selection() == (replacement,)

            # Hold accepted history across a disable/re-enable, while a modal window holds notifications.
            delayed = [{"code": added, "name": "测试", "signal": signal, "detail": "delayed-commit"}
                       for signal in ("moneybag", "accumulate")]
            hold_history = threading.Event()
            releases.append(hold_history)
            disk_entered = threading.Event()
            append = HistoryStore.append
            def slow_append(store, *args, **kwargs):
                if kwargs.get("detail") == "delayed-commit":
                    disk_entered.set()
                    assert hold_history.wait(15)
                return append(store, *args, **kwargs)

            stack.enter_context(patch.object(HistoryStore, "append", slow_append))
            root.grab_set()
            app.pending_popup_events.extend(dict(e, detail="queued-popup") for e in delayed)
            app.store_alerts(delayed)
            pump(root, disk_entered.is_set)
            app.toggle_signal("moneybag")
            app.toggle_signal("moneybag")
            root.grab_release()
            pump(root, lambda: any(e["detail"] == "delayed-commit" for e in delivered))
            assert app.pending_history and app.running
            hold_history.set()
            pump(root, lambda: not app.busy and not app.pending_popup_events)
            for detail in ("delayed-commit", "queued-popup"):
                assert [e["signal"] for e in delivered if e["detail"] == detail] == ["accumulate"]
            assert sum(r["detail"] == "delayed-commit" for r in app.history_store.load()) == 2

            old_entered, old_release = block_next(added)
            app.board_import_button.invoke()
            pump(root, old_entered.is_set)
            delivered.clear()
            app.delete_imported_signal("board_ignition")
            old_release.set()
            pump(root, lambda: not app.busy and not app.pending_popup_events)
            assert not any(e["signal"] == "board_ignition" for e in delivered)
            assert any(e["code"] == added and e["signal"] == "moneybag" for e in delivered)

            app.tabs.set("设置")
            root.update()
            editor = app.tag_editor
            editor.add_button.invoke()
            editor.entry.insert(0, " 短线 ")
            editor.entry.event_generate("<FocusOut>")
            assert app.config["tags"] == ["普通", "抓板", "短线"]
            assert "普通" in editor.chips and "短线" in editor.chips
            long_tag = "用于验证标签区域在宽标签添加后仍按相同宽度和高度整齐换行的标签"
            editor.add_button.invoke()
            editor.entry.insert(0, long_tag)
            editor.entry.event_generate("<FocusOut>")
            root.update()
            widgets = (*editor.chips.values(), editor.add_button)
            assert len({(widget.winfo_width(), widget.winfo_height()) for widget in widgets}) == 1
            assert all(widget.winfo_x() + widget.winfo_width() <= editor.winfo_width() for widget in widgets)
            assert editor.add_button.winfo_y() > editor.chips["普通"].winfo_y()
            next(child for child in editor.chips[long_tag].winfo_children() if isinstance(child, ttk.Button)).invoke()
            root.update()

            app.tabs.set("盯盘设置")
            pump(root, lambda: app.stocks.winfo_ismapped() and added in app.stocks.tag_selects)
            # A queued alert is invalidated when the stock moves to another tag.
            root.grab_set()
            app.pending_popup_events.append(dict(delayed[0], detail="before-switch"))
            stock_select = app.stocks.tag_selects[added]
            signal_select = app.signal_tag_vars["moneybag"]
            assert stock_select["values"] == app.signal_table.options == ("普通", "抓板", "短线")
            with patch.object(app.radar, "open") as radar:
                stock_select.set("短线")
                stock_select.event_generate("<<ComboboxSelected>>")
                radar.assert_not_called()
            assert app.stock_by_code[added]["tag"] == app.stocks.set(added, "tag") == "短线"
            assert not app.pending_popup_events
            app.choose_signal_tag("moneybag", "短线")
            assert app.config["signal_tags"]["moneybag"] == "短线"
            root.grab_release()
            pump(root, lambda: not app.busy and not app.pending_popup_events)
            delivered.clear()
            app.refresh_once()
            pump(root, lambda: not app.busy and not app.pending_popup_events)
            assert {(e["code"], e["signal"]) for e in delivered} == {
                (added, "moneybag"), (replacement, "accumulate")}
            assert app.stocks.set(added, "tag") == "短线"

            # Restart while an old calculation for the same code still owns its slot.
            old_entered, old_release = block_next(added)
            app.refresh_once()
            pump(root, old_entered.is_set)
            before = calls[added]
            app.stop()
            app.start()
            old_release.set()
            pump(root, lambda: not app.busy)
            assert calls[added] == before + 1
            saved = json.loads(app.config_path.read_text(encoding="utf-8"))
            def disk_full(*_):
                raise OSError("disk full")

            with patch("app.atomic_json", side_effect=disk_full), patch("app.messagebox.showerror"):
                app.stocks.selection_set(added)
                app.remove_stock()
                assert app.stocks.exists(added)
                dialog = edit_selected(first)
                assert dialog.winfo_exists()
                dialog.destroy()
                app.toggle_signal("moneybag")
                assert app.signal_vars["moneybag"].get()
                app.choose_signal_tag("moneybag", "普通")
                assert signal_select.get() == "短线"
                assert app.config == saved
            remove = next(child for child in editor.chips["短线"].winfo_children() if isinstance(child, ttk.Button))
            remove.invoke()
            pump(root, lambda: not app.busy)
            assert app.config["tags"] == ["普通", "抓板"] and "moneybag" not in app.config["signal_tags"]
            assert stock_select.get() == signal_select.get() == "普通"
            assert stock_select["values"] == app.signal_table.options == ("普通", "抓板")
            assert all(ref() is None for ref in picker_variables)
            with ThreadPoolExecutor(1) as collector:
                collector.submit(gc.collect).result(timeout=5)
            assert not errors, errors
        finally:
            for release in releases:
                release.set()
            app.close()
    print("LIVE EDITS PASSED")


if __name__ == "__main__":
    smoke()
