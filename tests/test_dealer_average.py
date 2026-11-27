"""使用燕东微实盘快照回归 DYNAINFO(11) 常量口径及提醒流程；不访问网络。"""
import copy
import json
import math
import sys
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app_paths import bundled_formula_paths
from engine import AlertGate, CHINA, Formula, Snapshot, truth


class DealerAverageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.formula = Formula(*bundled_formula_paths()[:2])
        cls.recorded = json.loads(Path(__file__).with_name("fixture_688172_20261120.json").read_text(encoding="utf-8"))

    def snapshot(self):
        return Snapshot(**copy.deepcopy(self.recorded))

    def test_recorded_real_data_uses_latest_average_for_filter(self):
        snapshot = self.snapshot()
        originals = copy.deepcopy(snapshot.averages)
        signals = self.formula.calculate(snapshot, 0.3)[0]
        self.assertEqual([minute for minute, value in zip(snapshot.minutes, signals["dealer"]) if truth(value)],
                         ["1326", "1340"])
        self.assertEqual(snapshot.averages, originals, "不能覆盖行情中的真实历史均价")

    def test_old_average_values_do_not_change_current_calculation(self):
        snapshot = self.snapshot()
        expected = self.formula.calculate(snapshot, 0.3)[0]
        snapshot.averages[:-1] = [math.nan] * (len(snapshot.averages) - 1)
        actual = self.formula.calculate(snapshot, 0.3)[0]
        for key in expected:
            self.assertEqual(actual[key], expected[key], key)

    def test_missing_latest_average_pauses_dealer_without_borrowing_old_value(self):
        expected = self.formula.calculate(self.snapshot(), 0.3)[0]
        for value in (math.nan, math.inf, 0, -1):
            with self.subTest(value=value):
                snapshot = self.snapshot()
                snapshot.averages[-1] = value
                signals = self.formula.calculate(snapshot, 0.3)[0]
                self.assertFalse(any(truth(value) for value in signals["dealer"]))
                for key in expected.keys() - {"dealer"}:
                    self.assertEqual(signals[key], expected[key], key)

    def test_misaligned_average_list_is_not_used(self):
        snapshot = self.snapshot()
        snapshot.averages.pop()
        signals = self.formula.calculate(snapshot, 0.3)[0]
        self.assertFalse(any(truth(value) for value in signals["dealer"]))

    def test_new_minute_can_alert_and_restart_does_not_replay_history(self):
        snapshot = self.snapshot()
        def at(minute):
            size = snapshot.minutes.index(minute) + 1
            return replace(snapshot, minute=minute, quote_time=snapshot.date + minute + "30",
                           closes=snapshot.closes[:size], volumes=snapshot.volumes[:size],
                           averages=snapshot.averages[:size], minutes=snapshot.minutes[:size])
        gate = AlertGate()
        def process(snapshot):
            signals = self.formula.calculate(snapshot, 0.3)[0]
            return gate.process(snapshot, signals, ["dealer"], 30,
                                datetime.strptime(snapshot.quote_time, "%Y%m%d%H%M%S").replace(tzinfo=CHINA))
        self.assertEqual(process(at("1339")), [])
        events = process(at("1340"))
        self.assertEqual([(event["signal"], event["minute"]) for event in events], [("dealer", "1340")])
        self.assertEqual(process(at("1340")), [])
        gate = AlertGate(gate.state)
        self.assertEqual(process(at("1413")), [])


if __name__ == "__main__":
    unittest.main()
