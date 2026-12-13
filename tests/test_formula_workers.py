import os
import time
from concurrent.futures import CancelledError, ThreadPoolExecutor
from threading import Event
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app_paths import board_formula_path, default_formula_paths
from engine import Formula
from formula_workers import FormulaWorkers
from test_board_formula import sample


class ExitingFormula:
    def calculate(self, snapshot, tolerance):
        os._exit(17)


def wait_for_release(directory):
    path = Path(directory)
    (path / "ready").touch()
    deadline = time.monotonic() + 12
    while not (path / "release").exists():
        if time.monotonic() > deadline:
            raise TimeoutError("测试未释放并发任务")
        time.sleep(.01)
    return os.getpid()


class FormulaWorkerTests(unittest.TestCase):
    def test_cancelled_waiter_releases_caller_before_active_job_finishes(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)
            workers = FormulaWorkers(path, 1)
            cancel = Event()
            try:
                with ThreadPoolExecutor(2) as callers:
                    active = callers.submit(workers.run, wait_for_release, directory)
                    try:
                        deadline = time.monotonic() + 10
                        while not (path / "ready").exists() and time.monotonic() < deadline:
                            time.sleep(.01)
                        self.assertTrue((path / "ready").exists())
                        waiting = callers.submit(workers.run, os.getpid, cancel=cancel)
                        cancel.set()
                        with self.assertRaises(CancelledError):
                            waiting.result(timeout=2)
                        self.assertFalse(active.done())
                    finally:
                        (path / "release").touch()
                    self.assertEqual(active.result(timeout=5), workers.run(os.getpid))
            finally:
                workers.close()

    def test_crash_does_not_cancel_other_active_or_subsequent_jobs(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)
            workers = FormulaWorkers(path, 2)
            try:
                with ThreadPoolExecutor(max_workers=1) as caller:
                    active = caller.submit(workers.run, wait_for_release, directory)
                    try:
                        deadline = time.monotonic() + 12
                        while not (path / "ready").exists() and time.monotonic() < deadline:
                            time.sleep(.01)
                        self.assertTrue((path / "ready").exists())
                        with self.assertRaisesRegex(RuntimeError, "计算进程异常退出"):
                            workers.run(os._exit, 17)
                        replacement = workers.run(os.getpid)
                    finally:
                        (path / "release").touch()
                    other = active.result(timeout=5)
                    self.assertEqual(len({other, replacement, os.getpid()}), 3)
            finally:
                workers.close()

    def test_bad_condition_does_not_suppress_other_conditions_or_next_quote(self):
        formula = Formula(*default_formula_paths(), board_formula_path())
        snapshot = sample()
        expected, _, _ = formula.calculate(snapshot, .3)
        original = formula.conditions["accumulate"]
        formula.conditions["accumulate"] = "UNSUPPORTED(C)"
        actual, _, _ = formula.calculate(snapshot, .3)
        self.assertIn("accumulate", actual.errors)
        self.assertEqual(actual["moneybag"], expected["moneybag"])
        self.assertEqual(actual["board_ignition"], expected["board_ignition"])
        formula.conditions["accumulate"] = original
        recovered, _, _ = formula.calculate(snapshot, .3)
        self.assertNotIn("accumulate", recovered.errors)
        self.assertEqual(recovered["accumulate"], expected["accumulate"])

    def test_abrupt_worker_exit_then_real_board_calculation(self):
        snapshot = sample()
        formula = Formula(*default_formula_paths(), board_formula_path())
        expected, support, resistance = formula.calculate(snapshot, .3)
        with TemporaryDirectory() as directory:
            workers = FormulaWorkers(Path(directory), 1)
            try:
                with self.assertRaisesRegex(RuntimeError, "计算进程异常退出"):
                    workers.calculate(ExitingFormula(), "minute", snapshot, .3, (), ())
                actual, low, high = workers.calculate(formula, "minute", snapshot, .3, (), ())
                self.assertEqual((low, high), (support, resistance))
                self.assertEqual(actual["board_ignition"], expected["board_ignition"])
                self.assertEqual(actual.errors, expected.errors)
                self.assertEqual(actual.context["board_buy"], expected.context["board_buy"])
            finally:
                workers.close()
