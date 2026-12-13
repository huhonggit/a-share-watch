"""并发行情请求共享一个独立进程和一份日线缓存。"""
from multiprocessing import get_context
from multiprocessing.managers import BaseManager
from threading import Lock

from daily import DailyProvider
from engine import fetch_snapshot
from formula_workers import install_worker_logging


class MarketData(DailyProvider):
    def request(self, method, code, options):
        try:
            if method == "minute":
                return fetch_snapshot(code)
            return self.get(code, **options)
        except (EOFError, BrokenPipeError, ConnectionResetError) as error:
            # Manager proxies re-raise remote exceptions in the client. Distinguish
            # an upstream disconnect from losing the IPC connection to this process.
            raise OSError(f"行情数据源连接中断：{error}") from error


class MarketManager(BaseManager):
    pass


MarketManager.register("MarketData", MarketData, exposed=("request",))


class MarketClient:
    def __init__(self, log_dir):
        self.log_dir = log_dir
        self.lock = Lock()
        self.manager = None
        self.proxy = None
        self.closed = False

    def _request(self, method, code, options):
        with self.lock:
            if self.closed:
                raise RuntimeError("行情服务已关闭")
            if self.manager is None:
                manager = MarketManager(ctx=get_context("spawn"))
                manager.start(initializer=install_worker_logging, initargs=(self.log_dir,))
                try:
                    self.proxy = manager.MarketData()
                except Exception:
                    manager.shutdown()
                    raise
                self.manager = manager
            proxy = self.proxy
        try:
            return proxy.request(method, code, options)
        except (EOFError, BrokenPipeError, ConnectionResetError):
            with self.lock:
                if self.proxy is proxy:
                    self.manager.shutdown()
                    self.manager = self.proxy = None
            raise RuntimeError("行情服务连接中断，下次刷新将重新连接") from None

    def minute(self, code):
        return self._request("minute", code, {})

    def get(self, code, **options):
        return self._request("get", code, options)

    def close(self):
        with self.lock:
            self.closed = True
            if self.manager is not None:
                self.manager.shutdown()
                self.manager = self.proxy = None
