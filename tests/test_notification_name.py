import unittest
from types import SimpleNamespace

from app import App


class NotificationNameTests(unittest.TestCase):
    def test_resolves_missing_quote_name_without_network(self):
        app = SimpleNamespace(
            config={"stocks": [{"code": "sh600000", "name": "浦发银行"}]},
            snapshots={"sz000001": (SimpleNamespace(name="平安银行"), None, None)},
            stock_search=SimpleNamespace(name_for_code=lambda code: "贵州茅台" if code == "sh600519" else ""),
        )
        for code, name, expected in (
            ("sh600000", "600000", "浦发银行"),
            ("sz000001", "", "平安银行"),
            ("sh600519", "未知股票", "贵州茅台"),
            ("bj920001", "bj920001", "920001"),
            ("sh600000", "行情名称", "行情名称"),
        ):
            with self.subTest(code=code, name=name):
                self.assertEqual(App.notification_stock_name(app, {"code": code, "name": name}), expected)
