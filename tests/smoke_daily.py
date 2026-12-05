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
                pump(root, lambda: (path / "state.json").is_file())
                state = json.loads((path / "state.json").read_text(encoding="utf-8"))
                assert "golden_bull" in state["daily:sz000628:20261118"]["last"]
                app.stop()
                app.refresh_once()
                pump(root, lambda: not app.busy)
                assert len(app.popups) == 1, "停止时手动刷新不应弹窗"
        finally:
            app.close()
        # 使用原文件缺失 ZXNH 的实际情况，验证自动近似、弹窗标记和跨重启去重。
        original, = default_daily_formula_paths()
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
            app = App(root, low_settings, daily_paths=(golden,), auto_start=False)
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
                    assert app.signal_vars["low_buy"].get()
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
