"""用定向窗口消息调用已运行的通达信分时页，不广播、不模拟全局按键。"""
from __future__ import annotations

import ctypes
import os
import threading
from pathlib import Path

from engine import normalize_code
from tdx import vipdoc_directory

# 已验证 TdxW 的“功能 > 即时分析”命令；F5 是图表切换，不能当作刷新键。
MINUTE_COMMAND = 33040


def stock_message_code(code):
    code = normalize_code(code)
    # 已核对客户端 Stock 消息市场标记：上海 7、深圳 6、北京 4，仅用于查看行情。
    return int({"sh": "7", "sz": "6", "bj": "4"}[code[:2]] + code[2:])


def install_directory(directory):
    return vipdoc_directory(directory).parent.resolve()


class WindowsTdxBackend:
    def __init__(self):
        if os.name != "nt":
            raise ValueError("通达信自动刷新仅支持 Windows")
        from ctypes import wintypes as w
        self.w = w
        self.user = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.callback_type = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        self.user.EnumWindows.argtypes = [self.callback_type, w.LPARAM]
        self.user.EnumWindows.restype = w.BOOL
        self.user.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
        self.user.GetClassNameW.restype = ctypes.c_int
        self.user.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
        self.user.GetWindowThreadProcessId.restype = w.DWORD
        self.user.IsWindowEnabled.argtypes = [w.HWND]
        self.user.IsWindowEnabled.restype = w.BOOL
        self.user.IsWindow.argtypes = [w.HWND]
        self.user.IsWindow.restype = w.BOOL
        self.kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        self.kernel.OpenProcess.restype = w.HANDLE
        self.kernel.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
        self.kernel.QueryFullProcessImageNameW.restype = w.BOOL
        self.kernel.CloseHandle.argtypes = [w.HANDLE]
        self.kernel.CloseHandle.restype = w.BOOL
        self.user.RegisterWindowMessageW.argtypes = [w.LPCWSTR]
        self.user.RegisterWindowMessageW.restype = w.UINT
        self.user.SendMessageTimeoutW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.UINT, w.UINT,
                                                  ctypes.POINTER(ctypes.c_size_t)]
        self.user.SendMessageTimeoutW.restype = ctypes.c_ssize_t
        self.user.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        self.user.PostMessageW.restype = w.BOOL
        self.stock_message = self.user.RegisterWindowMessageW("Stock")
        if not self.stock_message:
            raise OSError("无法注册通达信联动消息")

    def process_path(self, hwnd):
        pid = self.w.DWORD()
        self.user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        handle = self.kernel.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            length = self.w.DWORD(32768)
            name = ctypes.create_unicode_buffer(length.value)
            if self.kernel.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(length)):
                return Path(name.value).resolve()
        finally:
            self.kernel.CloseHandle(handle)
        return None

    def find_window(self, directory):
        install = install_directory(directory)
        found = []

        @self.callback_type
        def visit(hwnd, _):
            name = ctypes.create_unicode_buffer(256)
            self.user.GetClassNameW(hwnd, name, len(name))
            if name.value == "TdxW_MainFrame_Class":
                path = self.process_path(hwnd)
                if (path is not None and path.parent == install
                        and path.name.lower() in ("tdxw.exe", "tdxw64.exe")):
                    found.append(hwnd)
            return True

        if not self.user.EnumWindows(visit, 0):
            raise OSError("无法查找通达信窗口")
        if not found:
            raise ValueError("未找到所选目录的通达信主窗口，请先启动并登录该目录下的通达信行情")
        if len(found) != 1:
            raise ValueError("所选目录有多个通达信窗口，无法确定刷新目标，请仅保留一个行情主窗口")
        return found[0]

    def send(self, window, message, value):
        if not self.user.IsWindow(window):
            raise ValueError("通达信窗口已关闭")
        if not self.user.IsWindowEnabled(window):
            raise ValueError("通达信正在显示对话框，请先关闭对话框后重试刷新")
        result = ctypes.c_size_t()
        ctypes.set_last_error(0)
        # 只向校验过安装目录的主窗口发送；最多等待 500ms，客户端卡住时不积压请求。
        if not self.user.SendMessageTimeoutW(window, message, value, 0, 0x2 | 0x20, 500, ctypes.byref(result)):
            error = ctypes.get_last_error()
            if error == 5:
                raise OSError("通达信拒绝刷新消息，请让盯盘工具与通达信以相同权限运行")
            raise OSError("通达信未响应刷新请求，已跳过本轮自动刷新")

    def open_minute(self, window, code):
        self.send(window, 0, 0)  # WM_NULL：探测响应，卡住时不继续投递。
        # Stock 需经过客户端消息队列；同步 SendMessage 可能跳过其消息预处理而被忽略。
        for message, value in ((self.stock_message, stock_message_code(code)), (0x111, MINUTE_COMMAND)):
            if not self.user.PostMessageW(window, message, value, 0):
                raise OSError("通达信拒绝分时联动消息，请检查客户端状态及双方运行权限")


class TdxRefresher:
    def __init__(self, backend=None, settle_seconds=0.5):
        self.backend = backend
        self.settle_seconds = settle_seconds

    def refresh(self, codes, directory, cancel=None):
        codes = list(dict.fromkeys(normalize_code(code) for code in codes))
        cancel = cancel or threading.Event()
        if not codes or cancel.is_set():
            return 0
        if self.backend is None:
            self.backend = WindowsTdxBackend()
        window = self.backend.find_window(directory)
        count = 0
        for code in codes:
            if cancel.is_set():
                break
            self.backend.open_minute(window, code)
            count += 1
            # 等待客户端异步请求/写盘，不以消息处理成功认定磁盘数据已经更新。
            if cancel.wait(self.settle_seconds):
                break
        return count
