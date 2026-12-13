"""在可重建的子进程中计算行情，避免原生计算故障关闭盯盘主窗口。"""
from concurrent.futures import CancelledError, ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from datetime import timedelta
from multiprocessing import get_context
import os
from queue import Empty, LifoQueue
from threading import Lock
from time import monotonic

from crash_log import install_crash_logging
from signal_results import prepare_result


def calculate_quote(formula, period, snapshot, tolerance, imports, enabled, context=None, started=None):
    if period == "daily":
        calculation = result = formula.calculate(snapshot)
    else:
        calculation = formula.calculate(snapshot, tolerance)
        result = calculation[0]
    for imported in imports:
        if imported.period == period:
            try:
                imported.calculate(snapshot, enabled, result)
            except Exception as error:
                for key in imported.labels.keys() & enabled:
                    result.errors[key] = str(error)
    if context is None:
        return calculation
    if started is not None:
        allow, cooldown, state, baselines, now = context
        context = (allow, cooldown, state, baselines, now + timedelta(seconds=monotonic() - started))
    return prepare_result(period, snapshot, calculation, enabled, formula.digest, imports, context)


class FormulaWorkers:
    def __init__(self, log_dir, max_workers):
        self.log_dir = log_dir
        self.lock = Lock()
        if max_workers < 1:
            raise ValueError("至少需要一个公式计算进程")
        self.pools = [None] * max_workers
        self.available = LifoQueue()
        for index in range(max_workers):
            self.available.put(index)
        self.closed = False

    def calculate(self, formula, period, snapshot, tolerance, imports, enabled, context=None, cancel=None):
        return self.run(calculate_quote, formula, period, snapshot, tolerance, imports, enabled, context,
                        monotonic(), cancel=cancel)

    def run(self, function, *args, cancel=None):
        # Admit one job per independent executor. A native crash cannot cancel sibling jobs.
        while True:
            if self.closed or (cancel is not None and cancel.is_set()):
                raise CancelledError()
            try:
                index = self.available.get(timeout=.1)
                break
            except Empty:
                continue
        try:
            with self.lock:
                if self.closed or (cancel is not None and cancel.is_set()):
                    raise CancelledError()
                pool = self.pools[index]
                if pool is None:
                    pool = ProcessPoolExecutor(
                        max_workers=1, mp_context=get_context("spawn"),
                        initializer=start_formula_worker, initargs=(self.log_dir,))
                    self.pools[index] = pool
                future = pool.submit(function, *args)
            return future.result()
        except BrokenProcessPool as error:
            with self.lock:
                if self.pools[index] is pool:
                    self.pools[index] = None
                    pool.shutdown(wait=False, cancel_futures=True)
            raise RuntimeError("公式计算进程异常退出，本次结果已丢弃，下次刷新将重新计算") from error
        finally:
            self.available.put(index)

    def close(self):
        with self.lock:
            self.closed = True
            pools = [pool for pool in self.pools if pool is not None]
            self.pools = [None] * len(self.pools)
        for pool in pools:
            pool.shutdown(wait=True, cancel_futures=True)


def install_worker_logging(directory):
    try:
        install_crash_logging(directory)
    except OSError:
        pass


def start_formula_worker(directory):
    install_worker_logging(directory)
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        kernel.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.SetPriorityClass(kernel.GetCurrentProcess(), 0x4000)  # BELOW_NORMAL_PRIORITY_CLASS
