"""离线界面回归：分钟失败时仍能计算日线、勾选过滤、弹窗及跨重启去重。"""
import json
import sys
import tempfile
import tkinter as tk
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App, DEFAULTS
from app_paths import default_daily_formula_paths
from engine import atomic_json
from test_daily import NOW, sample
from test_breakthrough import NEW_SIGNALS, breakout_sample, strong_breakout_sample
from smoke_sources import pump


def smoke():
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory)
        atomic_json(path / "settings.json", dict(DEFAULTS, sound=False, native=False,
                    stocks=[{"code": "sz000628", "name": "高新发展", "enabled": True}],
                    signals=["golden_bull"]))
        root = tk.Tk()
        app = App(root, path, auto_start=False)
        try:
            with patch("app.china_now", return_value=NOW), patch("daily.china_now", return_value=NOW), \
                 patch("app.fetch_snapshot", side_effect=ValueError("模拟分钟接口失败")), \
                 patch.object(app.daily_provider, "get", return_value=sample()):
                app.start()
                pump(root, lambda: not app.busy)
                assert "2026-11-18" in app.stocks.set("sz000628", "daily")
                assert "金牛爆起" in app.stocks.set("sz000628", "daily")
                assert "进场" not in app.stocks.set("sz000628", "daily")
                assert "模拟分钟接口失败" in app.stocks.set("sz000628", "status")
                assert len(app.popups) == 1
                app.poll()
                pump(root, lambda: not app.busy)
                assert len(app.popups) == 1, "同日日线不应重复弹窗"
                state = json.loads((path / "state.json").read_text(encoding="utf-8"))
                assert "golden_bull" in state["daily:sz000628:20261118"]["last"]
                app.signal_checks["daily_entry"].invoke()
                app.poll()
                pump(root, lambda: not app.busy)
                assert len(app.popups) == 2, "新勾选的进场应独立提醒"
                records = [row["event"] for row in app.history_store.load() if "event" in row]
                assert {event["signal"] for event in records} == {"golden_bull", "daily_entry"}
                assert all(event["period"] == "day" and "盘中未收盘" in event["detail"] for event in records)
                app.stop()
                app.refresh_once()
                pump(root, lambda: not app.busy)
                assert len(app.popups) == 2, "停止时手动刷新不应弹窗"
        finally:
            app.close()
        for signal in ("batch_sell", "daily_escape"):
            prices = ([10 + i * 0.1 for i in range(80)] + [22] if signal == "batch_sell" else
                      [10] * 100 + [10 + i * 0.2 for i in range(1, 31)] + [15.85])
            snapshot = sample(prices)
            for bar in snapshot.bars:
                spread = 0.01 if signal == "batch_sell" else 0.2
                bar.high, bar.low = bar.close + spread, bar.close - spread
            if signal == "daily_escape":
                snapshot.current_average = 15.7
            settings = path / signal
            # 从上一版配置升级，仅补上新选项，旧股票及信号选择保留。
            atomic_json(settings / "settings.json", dict(DEFAULTS, settings_version=7, sound=False, native=False,
                signals=["accumulate"], stocks=[{"code": "sz000628", "name": "新信号样本", "enabled": True}]))
            for restart in (False, True):
                root = tk.Tk()
                app = App(root, settings, auto_start=False)
                try:
                    assert {"accumulate", "batch_sell", "daily_escape"}.issubset(app.config["signals"])
                    if not restart:
                        for key in NEW_SIGNALS:
                            app.signal_checks[key].invoke()
                    label = app.signal_checks[signal].cget("text")
                    with patch("app.china_now", return_value=NOW), patch("daily.china_now", return_value=NOW), \
                         patch("app.fetch_snapshot", side_effect=ValueError("模拟分时失败")), \
                         patch.object(app.daily_provider, "get", return_value=snapshot) as provider:
                        if not restart:
                            app.signal_checks[signal].invoke()
                        app.start()
                        pump(root, lambda: not app.busy)
                        assert not app.popups, "取消勾选或重启后不应弹出信号"
                        if not restart:
                            app.signal_checks[signal].invoke()
                            app.poll()
                            pump(root, lambda: not app.busy)
                            assert len(app.popups) == 1
                            provider.assert_called_with("sz000628", include_average=True)
                            assert label.replace("（日线）", "") in app.stocks.set("sz000628", "daily")
                            app.poll()
                            pump(root, lambda: not app.busy)
                            assert len(app.popups) == 1, "同股同信号同日只应提醒一次"
                            app.history_filter_checks[label].invoke()
                            assert all(app.history.item(row, "values")[2] != label for row in app.history.get_children())
                        events = [row["event"] for row in app.history_store.load() if "event" in row]
                        assert len(events) == 1 and events[0]["signal"] == signal
                        if signal == "daily_escape":
                            assert "当日真实均价" in events[0]["detail"] and events[0]["current_average"] == 15.7
                finally:
                    app.close()
        for signal in NEW_SIGNALS:
            settings = path / signal
            atomic_json(settings / "settings.json", dict(DEFAULTS, settings_version=8, sound=False, native=False,
                signals=["accumulate"], stocks=[{"code": "sz000628", "name": "突破新信号样本", "enabled": True}]))
            for restart in (False, True):
                root = tk.Tk()
                app = App(root, settings, auto_start=False)
                try:
                    if not restart:
                        assert set(NEW_SIGNALS).issubset(app.config["signals"])
                        assert "accumulate" in app.config["signals"] and "daily_entry" not in app.config["signals"]
                        assert len(app.config["stocks"]) == 1
                        for key in NEW_SIGNALS:
                            app.signal_checks[key].invoke()
                    label = app.signal_checks[signal].cget("text")
                    with patch("app.china_now", return_value=NOW), patch("daily.china_now", return_value=NOW), \
                         patch("app.fetch_snapshot", side_effect=ValueError("模拟分时失败")), \
                         patch.object(app.daily_provider, "get", return_value=(strong_breakout_sample()
                             if signal == "daily_main_entry" else breakout_sample())) as provider:
                        app.start()
                        pump(root, lambda: not app.busy)
                        assert not app.popups, "未勾选或已提醒的突破信号不应弹窗"
                        if not restart:
                            app.signal_checks[signal].invoke()
                            app.poll()
                            pump(root, lambda: not app.busy)
                            assert len(app.popups) == 1
                            provider.assert_called_with("sz000628")
                            assert label.replace("（日线）", "") in app.stocks.set("sz000628", "daily")
                            app.poll()
                            pump(root, lambda: not app.busy)
                            assert len(app.popups) == 1
                            app.history_filter_checks[label].invoke()
                            assert all(app.history.item(row, "values")[2] != label for row in app.history.get_children())
                            app.history_filter_checks[label].invoke()
                            assert any(app.history.item(row, "values")[2] == label for row in app.history.get_children())
                        assert not any(key in app.config["signals"] for key in NEW_SIGNALS if key != signal)
                        events = [row["event"] for row in app.history_store.load() if "event" in row]
                        assert len(events) == 1 and events[0]["signal"] == signal
                        assert events[0]["period"] == "day" and "盘中未收盘" in events[0]["detail"]
                finally:
                    app.close()
        # 使用原文件缺失 ZXNH 的实际情况，验证自动近似、弹窗标记和跨重启去重。
        original, entry = default_daily_formula_paths()
        golden = path / "金牛副.txt"
        golden.write_text(original.read_text(encoding="utf-8"), encoding="utf-8")
        snapshot = sample([10] * 60 + [8.5])
        for bar in snapshot.bars:
            bar.high, bar.low, bar.amount = 12, 8, 100000
        low_settings = path / "low-buy"
        atomic_json(low_settings / "settings.json", dict(DEFAULTS, sound=False, native=False,
            signals=["low_buy"], stocks=[{"code": "sz000628", "name": "低买样本", "enabled": True}]))
        for restart in (False, True):
            root = tk.Tk()
            app = App(root, low_settings, daily_paths=(golden, entry), auto_start=False)
            try:
                with patch("app.china_now", return_value=NOW), patch("daily.china_now", return_value=NOW), \
                     patch("app.fetch_snapshot", side_effect=ValueError("模拟分钟失败")), \
                     patch.object(app.daily_provider, "get", return_value=snapshot) as provider:
                    app.start()
                    pump(root, lambda: not app.busy)
                    provider.assert_called_with("sz000628", include_amount=True)
                    assert "低买" in app.stocks.set("sz000628", "daily")
                    assert len(app.popups) == (0 if restart else 1)
                    events = [row["event"] for row in app.history_store.load() if "event" in row]
                    assert len(events) == 1 and events[0]["signal"] == "low_buy"
                    assert events[0]["zxnh_mode"] == "approximate" and events[0]["zxnh_period"] == 34
                    assert "直线拟合近似" in events[0]["detail"]
                    assert "直线拟合近似" in app.formula_status.get()
                    assert app.signal_checks["low_buy"].cget("indicatoron") == 1
                    assert app.history_filter_vars["低买（日线）"].get()
            finally:
                app.close()
        root = tk.Tk()
        app = App(root, path, auto_start=False)
        try:
            with patch("app.china_now", return_value=NOW), patch("daily.china_now", return_value=NOW), \
                 patch("app.fetch_snapshot", side_effect=ValueError("模拟分钟接口失败")), \
                 patch.object(app.daily_provider, "get", return_value=sample()):
                app.start()
                pump(root, lambda: not app.busy)
                assert not app.popups, "重启后不应重弹已发日线信号"
        finally:
            app.close()
    print("DAILY UI SMOKE PASSED: independent daily polling, checkbox filtering, popup, day deduplication, persistence")


if __name__ == "__main__":
    smoke()
