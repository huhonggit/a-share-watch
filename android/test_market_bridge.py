"""Exercise the Python Android bridge with recorded-shaped data and no network."""
import base64
from dataclasses import replace
from copy import deepcopy
from datetime import datetime
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests"), str(ROOT / "android" / "app" / "src" / "main" / "python")]
from engine import CHINA
from mobile_market import Market
from test_board_formula import sample


class MobileMarketTest(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.market = Market(directory, ROOT / "resources")

    def test_offline_stock_search_and_tdx_import(self):
        result = self.market.search({"query": "600519"})
        self.assertEqual(result["stocks"][0]["code"], "sh600519")
        encoded = base64.b64encode(b"1600519\r\n0000001\r\n1600519\r\ninvalid\r\n").decode()
        imported = self.market.watchlist({"data": encoded})
        self.assertEqual([row["code"] for row in imported["stocks"]], ["sh600519", "sz000001"])
        self.assertEqual(imported["skipped"], 1)

    def test_board_signal_alerts_only_for_matching_stock_tag(self):
        now = datetime(2026, 11, 25, 9, 33, 30, tzinfo=CHINA)
        current = replace(sample([10, 10.001, 10.002], [100, 200, 300]), quote_time="20261125093330",
                          current=10.123, previous=10)
        prefix = replace(current, minute=current.minutes[1], **{
            field: getattr(current, field)[:2] for field in
            ("closes", "volumes", "averages", "minutes", "opens", "highs", "lows")
        })
        settings = {"stocks": [
            {"code": "sz000628", "tag": "抓板", "enabled": True},
            {"code": "sh600519", "tag": "普通", "enabled": True},
        ], "imports": [{"preset": "board"}], "signals": ["board_ignition"],
            "signal_tags": {"board_ignition": "抓板"}, "aliases": {},
            "interval": 3, "cooldown": 10, "tolerance": 0.3}
        options = {"settings": settings, "state": {}, "baselines": [], "manual": False, "alerts": True}
        with patch("mobile_market.china_now", return_value=now), patch("engine.china_now", return_value=now), \
                patch("mobile_market.fetch_snapshot", side_effect=lambda code: replace(prefix, code=code)) as fetch:
            initial = self.market.poll(options)
            self.assertEqual(initial["alerts"], [])
            fetch.side_effect = lambda code: replace(current, code=code)
            latest = self.market.poll(dict(options, state=deepcopy(initial["state"]), baselines=initial["baselines"]))
            slow_started, release_slow = Event(), Event()
            emitted = []

            def read_snapshot(code):
                if code == "sh600519":
                    slow_started.set()
                    if not release_slow.wait(2):
                        raise TimeoutError("慢行情请求阻塞了信号通知")
                return replace(current, code=code)

            def on_alert(update):
                self.assertTrue(slow_started.wait(1))
                emitted.append(update)
                release_slow.set()

            fetch.side_effect = read_snapshot
            streamed = self.market.poll(dict(options, state=initial["state"], baselines=initial["baselines"]), on_alert)
        self.assertEqual({quote["code"] for quote in latest["quotes"]}, {"sz000628", "sh600519"})
        self.assertEqual([(item["code"], item["signal"]) for item in latest["alerts"]],
                         [("sz000628", "board_ignition")])
        self.assertEqual(latest["alerts"][0]["change_percent"], 1.23)
        self.assertEqual(len(emitted), 1)
        self.assertEqual(emitted[0]["alerts"], latest["alerts"])
        self.assertTrue(emitted[0]["state"])
        self.assertEqual(streamed["alerts"], [])
        self.assertEqual(streamed["state"], latest["state"])
        self.assertTrue(all("获取失败" not in quote.get("status", "") for quote in streamed["quotes"]))

    def test_market_open_is_returned_as_an_absolute_wake_time(self):
        now = datetime(2026, 11, 25, 9, 0, tzinfo=CHINA)
        with patch("mobile_market.china_now", return_value=now):
            result = self.market.poll({"manual": False})
        self.assertEqual(result["resume_at"], int(now.replace(minute=30).timestamp() * 1000))


if __name__ == "__main__":
    unittest.main()
