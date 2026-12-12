import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app import App


class PollScheduleTests(unittest.TestCase):
    def test_closed_hours_schedule_one_wakeup_without_loading_formulas(self):
        china = timezone(timedelta(hours=8))
        for now, hours in (
            (datetime(2026, 12, 1, 9, 29, tzinfo=china), 1 / 60),
            (datetime(2026, 12, 1, 11, 30, tzinfo=china), 1.5),
            (datetime(2026, 12, 1, 12, 59, tzinfo=china), 1 / 60),
            (datetime(2026, 12, 1, 15, 0, tzinfo=china), 18.5),
            (datetime(2026, 12, 1, 15, 5, tzinfo=china), 18 + 25 / 60),
            (datetime(2026, 12, 4, 15, 5, tzinfo=china), 66 + 25 / 60),
        ):
            with self.subTest(now=now), patch("app.china_now", return_value=now):
                app = SimpleNamespace(closing=False, timer=None, busy=False, running=True,
                                      root=Mock(), status_var=Mock(),
                                      current_formula_stamp=Mock(), poll=Mock())
                App.poll(app)
                app.current_formula_stamp.assert_not_called()
                app.root.after.assert_called_once_with(round(hours * 3600000), app.poll)

    def test_open_boundary_and_manual_refresh_reach_formula_check(self):
        china = timezone(timedelta(hours=8))
        for hour, minute, manual in ((9, 30, False), (11, 29, False), (13, 0, False),
                                     (14, 59, False), (9, 0, True)):
            with self.subTest(hour=hour, minute=minute, manual=manual), patch(
                "app.china_now", return_value=datetime(2026, 12, 1, hour, minute, tzinfo=china)
            ):
                app = SimpleNamespace(closing=False, timer=None, busy=False, running=True,
                                      root=Mock(), status_var=Mock(), stop=Mock(),
                                      current_formula_stamp=Mock(side_effect=OSError))
                App.poll(app, manual=manual)
                app.current_formula_stamp.assert_called_once_with()
                app.root.after.assert_not_called()
