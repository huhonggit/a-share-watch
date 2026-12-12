"""离线验证腾讯失败后百度行情进入股票表，腾讯恢复后自动切回。"""
import sys
import tempfile
import tkinter as tk
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App, DEFAULTS
from baidu_market import BaiduMarket
from engine import atomic_json
from market_http import TencentGateway
from public_market import PublicMarket
from smoke_sources import pump
from test_baidu_market import NOW, payload
from test_public_market import payload as tencent_payload


def smoke():
    with tempfile.TemporaryDirectory() as directory:
        settings = Path(directory)
        atomic_json(settings / "settings.json", dict(DEFAULTS, interval=3600, sound=False, native=False,
            signals=["dealer"], stocks=[{"code": "sz000628", "name": "保留备注", "enabled": True}]))
        state = {"failure": True, "clock": 0}
        calls = []
        def tencent(url):
            if state["failure"]:
                raise TimeoutError("模拟腾讯不可用")
            return tencent_payload()
        def baidu(url):
            calls.append(url)
            return payload()
        market = PublicMarket(TencentGateway(tencent, lambda: state["clock"]), baidu=BaiduMarket(baidu))
        root = tk.Tk()
        app = App(root, settings, auto_start=False)
        try:
            with patch.object(app.market, "minute", side_effect=market.fetch), patch("engine.china_now", return_value=NOW), \
                 patch("app.china_now", return_value=NOW), patch("public_market.china_now", return_value=NOW), \
                 patch("baidu_market.china_now", return_value=NOW):
                app.start()
                pump(root, lambda: not app.busy)
                assert "百度财经" in app.stocks.set("sz000628", "status")
                assert app.stocks.set("sz000628", "price") == "10.200"
                assert app.stocks.set("sz000628", "name") == "保留备注"
                assert "百度财经" in app.snapshots["sz000628"][0].source_detail
                assert len(calls) == 1 and not app.popups
                state.update(failure=False, clock=121)
                app.poll()
                pump(root, lambda: not app.busy)
                assert "腾讯" in app.stocks.set("sz000628", "status")
                assert len(calls) == 1 and not app.popups
                assert len(app.gate.state) == 1 and "public:sz000628:20261118" in app.gate.state
                app.stop()
        finally:
            app.close()
    print("BAIDU UI SMOKE PASSED: automatic fallback, source display, real quote, preserved stock name, recovery, no duplicate alert")


if __name__ == "__main__":
    smoke()
