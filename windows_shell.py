"""Windows 原生托盘及通知；所有窗口消息都由 Tk 主线程处理。"""
from __future__ import annotations

import ctypes
import os
import queue
import subprocess
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

from app_paths import resource_path


STARTUP_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
STARTUP_NAME = "AShareWatch"


def launch_command():
    command = [sys.executable]
    if not getattr(sys, "frozen", False):
        command.append(str(Path(__file__).resolve().with_name("app.py")))
    return command


def startup_enabled():
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_KEY) as key:
            winreg.QueryValueEx(key, STARTUP_NAME)
    except FileNotFoundError:
        return False
    return True


def set_startup_enabled(enabled):
    import winreg

    if enabled:
        command = launch_command()
        if not getattr(sys, "frozen", False):
            windowed = Path(command[0]).with_name("pythonw.exe")
            if windowed.is_file():
                command[0] = str(windowed)
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, STARTUP_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, STARTUP_NAME, 0, winreg.REG_SZ, subprocess.list2cmdline(command))
    else:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, STARTUP_NAME)
        except FileNotFoundError:
            pass


class TaskbarIdentity:
    """任务栏固定图标位置及本次启动路径，不把临时解压目录写进任务栏属性。"""
    def __init__(self, root, icon_path):
        from ctypes import wintypes as w

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", w.DWORD), ("Data2", w.WORD), ("Data3", w.WORD), ("Data4", w.BYTE * 8)]

        class PROPERTYKEY(ctypes.Structure):
            _fields_ = [("fmtid", GUID), ("pid", w.DWORD)]

        class Value(ctypes.Union):
            _fields_ = [("text", w.LPWSTR), ("storage", w.BYTE * 16)]

        class PROPVARIANT(ctypes.Structure):
            _fields_ = [("vt", w.WORD), ("reserved", w.WORD * 3), ("value", Value)]

        self.GUID, self.PROPERTYKEY, self.PROPVARIANT = GUID, PROPERTYKEY, PROPVARIANT
        self.store = ctypes.c_void_p()
        self.fmtid = GUID.from_buffer_copy(uuid.UUID("9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3").bytes_le)
        iid = GUID.from_buffer_copy(uuid.UUID("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99").bytes_le)
        shell = ctypes.WinDLL("shell32")
        shell.SHGetPropertyStoreForWindow.argtypes = [w.HWND, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
        shell.SHGetPropertyStoreForWindow.restype = ctypes.HRESULT
        user = ctypes.windll.user32
        user.GetParent.argtypes, user.GetParent.restype = [w.HWND], w.HWND
        root.update_idletasks()
        hwnd = user.GetParent(root.winfo_id()) or root.winfo_id()
        self.check(shell.SHGetPropertyStoreForWindow(hwnd, ctypes.byref(iid), ctypes.byref(self.store)))
        table = ctypes.cast(self.store, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        self.release = ctypes.WINFUNCTYPE(w.ULONG, ctypes.c_void_p)(table[2])
        signature = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, ctypes.POINTER(PROPERTYKEY), ctypes.POINTER(PROPVARIANT))
        self.get_value, self.set_value = signature(table[5]), signature(table[6])
        self.properties = {}
        command = launch_command()
        if getattr(sys, "frozen", False):
            # 仅刷新本程序当前位置的 Shell 图标，不清理系统或其它程序的图标缓存。
            shell.SHChangeNotify.argtypes = [ctypes.c_long, w.UINT, w.LPCWSTR, w.LPCWSTR]
            shell.SHChangeNotify.restype = None
            shell.SHChangeNotify(0x2000, 0x5, sys.executable, None)  # SHCNE_UPDATEITEM | SHCNF_PATHW
        try:
            for pid, text in ((2, subprocess.list2cmdline(command)), (3, f"{icon_path},0"),
                              (4, "A股盯盘"), (5, "AShareWatch.Desktop")):
                value = PROPVARIANT(vt=31)
                value.value.text = text
                key = PROPERTYKEY(self.fmtid, pid)
                self.check(self.set_value(self.store, ctypes.byref(key), ctypes.byref(value)))
                self.properties[pid] = text
        except OSError:
            self.close()
            raise

    @staticmethod
    def check(result):
        if result < 0:
            raise OSError(f"设置任务栏图标失败：HRESULT {result & 0xffffffff:08x}")

    def read(self, pid):
        value = self.PROPVARIANT()
        key = self.PROPERTYKEY(self.fmtid, pid)
        self.check(self.get_value(self.store, ctypes.byref(key), ctypes.byref(value)))
        try:
            return value.value.text if value.vt == 31 else None
        finally:
            ctypes.windll.ole32.PropVariantClear(ctypes.byref(value))

    def close(self):
        if not self.store:
            return
        for pid in self.properties:
            key = self.PROPERTYKEY(self.fmtid, pid)
            empty = self.PROPVARIANT()
            self.set_value(self.store, ctypes.byref(key), ctypes.byref(empty))
        self.release(self.store)
        self.store = ctypes.c_void_p()


def normalize_window_size(value):
    if (not isinstance(value, dict)
            or any(type(value.get(key)) is not int or not 1 <= value[key] <= 100000 for key in ("width", "height"))):
        return None
    return {"width": value["width"], "height": value["height"], "maximized": value.get("maximized") is True}


@dataclass(frozen=True)
class DisplayMonitor:
    device: str
    work_area: tuple[int, int, int, int]
    primary: bool

    @property
    def label(self):
        name = self.device.rsplit("\\", 1)[-1]
        number = name.removeprefix("DISPLAY")
        return f"显示器 {number}" if number.isdecimal() else name


def display_monitors():
    """读取当前可用的显示器及排除任务栏后的桌面坐标。"""
    if os.name != "nt":
        return []

    from ctypes import wintypes as w

    class MONITORINFOEXW(ctypes.Structure):
        _fields_ = [("size", w.DWORD), ("monitor", w.RECT), ("work_area", w.RECT),
                    ("flags", w.DWORD), ("device", w.WCHAR * 32)]

    callback_type = ctypes.WINFUNCTYPE(w.BOOL, w.HANDLE, w.HDC, ctypes.POINTER(w.RECT), w.LPARAM)
    user = ctypes.WinDLL("user32")
    user.EnumDisplayMonitors.argtypes = [w.HDC, ctypes.POINTER(w.RECT), callback_type, w.LPARAM]
    user.EnumDisplayMonitors.restype = w.BOOL
    user.GetMonitorInfoW.argtypes = [w.HANDLE, ctypes.POINTER(MONITORINFOEXW)]
    user.GetMonitorInfoW.restype = w.BOOL
    monitors = []

    @callback_type
    def collect(handle, _dc, _rect, _data):
        info = MONITORINFOEXW(size=ctypes.sizeof(MONITORINFOEXW))
        if user.GetMonitorInfoW(handle, ctypes.byref(info)):
            area = info.work_area
            if info.device and area.right > area.left and area.bottom > area.top:
                monitors.append(DisplayMonitor(info.device, (area.left, area.top, area.right, area.bottom),
                                               bool(info.flags & 1)))
        return True

    return monitors if user.EnumDisplayMonitors(None, None, collect, 0) else []


def fit_initial_window(root, saved_size=None):
    """恢复已保存尺寸；首次启动放大 30%，含边框限制在当前显示器工作区。"""
    root.update_idletasks()
    left, top, right, bottom = 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()
    border_width, border_height = 16, 40
    if os.name == "nt":
        from ctypes import wintypes as w

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", w.DWORD), ("rcMonitor", w.RECT), ("rcWork", w.RECT), ("dwFlags", w.DWORD)]

        user = ctypes.windll.user32
        user.GetParent.argtypes, user.GetParent.restype = [w.HWND], w.HWND
        user.MonitorFromWindow.argtypes, user.MonitorFromWindow.restype = [w.HWND, w.DWORD], w.HANDLE
        user.GetMonitorInfoW.argtypes = [w.HANDLE, ctypes.POINTER(MONITORINFO)]
        user.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
        user.GetClientRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
        handle = user.GetParent(root.winfo_id()) or root.winfo_id()
        info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
        if user.GetMonitorInfoW(user.MonitorFromWindow(handle, 2), ctypes.byref(info)):
            left, top, right, bottom = info.rcWork.left, info.rcWork.top, info.rcWork.right, info.rcWork.bottom
        outer, client = w.RECT(), w.RECT()
        if user.GetWindowRect(handle, ctypes.byref(outer)) and user.GetClientRect(handle, ctypes.byref(client)):
            border_width = outer.right - outer.left - client.right
            border_height = outer.bottom - outer.top - client.bottom
    available_width = max(1, right - left - border_width)
    available_height = max(1, bottom - top - border_height)
    old_width = min(1120, max(800, root.winfo_screenwidth() - 80))
    old_height = min(810, max(540, root.winfo_screenheight() - 100))
    saved_size = normalize_window_size(saved_size)
    width = saved_size["width"] if saved_size else round(old_width * 1.3)
    height = saved_size["height"] if saved_size else round(old_height * 1.3)
    # The fixed watch controls scale with DPI and need to leave room for the table.
    window_scale = getattr(root, "_get_window_scaling", lambda: 1.0)()
    minimum_width = min(940, available_width)
    minimum_height = min(round(600 * max(1.0, window_scale)), available_height)
    width = max(minimum_width, min(width, available_width))
    height = max(minimum_height, min(height, available_height))
    root.maxsize(available_width, available_height)
    root.minsize(minimum_width, minimum_height)
    x, y = left + (available_width - width) // 2, top + (available_height - height) // 2
    root.geometry(f"{width}x{height}{x:+d}{y:+d}")
    return width, height


class WindowResizeRedraw:
    """Suspend this Tk client's paint while Windows runs its native move/size loop."""
    def __init__(self, root):
        from ctypes import wintypes as w

        class GUIThreadInfo(ctypes.Structure):
            _fields_ = [("size", w.DWORD), ("flags", w.DWORD),
                        ("active", w.HWND), ("focus", w.HWND), ("capture", w.HWND),
                        ("menu", w.HWND), ("move_size", w.HWND), ("caret", w.HWND),
                        ("caret_rect", w.RECT)]

        self.user = ctypes.WinDLL("user32")
        self.user.GetParent.argtypes, self.user.GetParent.restype = [w.HWND], w.HWND
        self.user.GetGUIThreadInfo.argtypes = [w.DWORD, ctypes.POINTER(GUIThreadInfo)]
        self.user.SendMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        self.user.SendMessageW.restype = ctypes.c_ssize_t
        self.user.RedrawWindow.argtypes = [w.HWND, ctypes.c_void_p, w.HANDLE, w.UINT]
        self.client = root.winfo_id()
        self.frame = self.user.GetParent(self.client)
        self.info = GUIThreadInfo(size=ctypes.sizeof(GUIThreadInfo))
        self.paused = False

    def dragging(self):
        return (self.user.GetGUIThreadInfo(0, ctypes.byref(self.info))
                and self.info.flags & 2 and self.info.move_size == self.frame)

    def pause(self):
        if not self.paused:
            self.user.SendMessageW(self.client, 0x000B, 0, 0)  # WM_SETREDRAW
            self.paused = True

    def resume(self):
        if self.paused:
            self.paused = False
            self.user.SendMessageW(self.client, 0x000B, 1, 0)
            self.user.RedrawWindow(self.client, None, None, 0x0485)  # invalidate frame and children


class WindowsTray:
    CALLBACK = 0x8001
    SHOW, EXIT, MENU, RESTORE_ICON = 1, 2, 3, 4

    def __init__(self, root, on_show, on_exit, *, icon_path=None):
        self.root, self.on_show, self.on_exit = root, on_show, on_exit
        self.added, self.icon_handle, self.hwnd = False, None, None
        self.disposed = False
        self.events = queue.SimpleQueue()
        self.timer = None
        if os.name != "nt":
            return
        from ctypes import wintypes as w

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", w.DWORD), ("Data2", w.WORD), ("Data3", w.WORD), ("Data4", w.BYTE * 8)]

        class NOTIFYICONDATA(ctypes.Structure):
            _fields_ = [("cbSize", w.DWORD), ("hWnd", w.HWND), ("uID", w.UINT),
                        ("uFlags", w.UINT), ("uCallbackMessage", w.UINT), ("hIcon", w.HICON),
                        ("szTip", w.WCHAR * 128), ("dwState", w.DWORD), ("dwStateMask", w.DWORD),
                        ("szInfo", w.WCHAR * 256), ("uTimeoutOrVersion", w.UINT),
                        ("szInfoTitle", w.WCHAR * 64), ("dwInfoFlags", w.DWORD),
                        ("guidItem", GUID), ("hBalloonIcon", w.HICON)]

        callback_type = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)

        class WNDCLASS(ctypes.Structure):
            _fields_ = [("style", w.UINT), ("lpfnWndProc", callback_type), ("cbClsExtra", ctypes.c_int),
                        ("cbWndExtra", ctypes.c_int), ("hInstance", w.HINSTANCE), ("hIcon", w.HICON),
                        ("hCursor", w.HANDLE), ("hbrBackground", w.HBRUSH),
                        ("lpszMenuName", w.LPCWSTR), ("lpszClassName", w.LPCWSTR)]

        self.user = ctypes.WinDLL("user32", use_last_error=True)
        self.shell = ctypes.WinDLL("shell32", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetModuleHandleW.argtypes, kernel.GetModuleHandleW.restype = [w.LPCWSTR], w.HMODULE
        self.instance = kernel.GetModuleHandleW(None)
        signatures = {
            "DefWindowProcW": ([w.HWND, w.UINT, w.WPARAM, w.LPARAM], ctypes.c_ssize_t),
            "RegisterClassW": ([ctypes.POINTER(WNDCLASS)], w.ATOM),
            "UnregisterClassW": ([w.LPCWSTR, w.HINSTANCE], w.BOOL),
            "RegisterWindowMessageW": ([w.LPCWSTR], w.UINT),
            "CreateWindowExW": ([w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int,
                                 ctypes.c_int, ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID], w.HWND),
            "DestroyWindow": ([w.HWND], w.BOOL),
            "LoadImageW": ([w.HINSTANCE, w.LPCWSTR, w.UINT, ctypes.c_int, ctypes.c_int, w.UINT], w.HANDLE),
            "DestroyIcon": ([w.HICON], w.BOOL),
            "CreatePopupMenu": ([], w.HMENU),
            "AppendMenuW": ([w.HMENU, w.UINT, ctypes.c_size_t, w.LPCWSTR], w.BOOL),
            "DestroyMenu": ([w.HMENU], w.BOOL),
            "GetCursorPos": ([ctypes.POINTER(w.POINT)], w.BOOL),
            "SetForegroundWindow": ([w.HWND], w.BOOL),
            "TrackPopupMenu": ([w.HMENU, w.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                w.HWND, ctypes.POINTER(w.RECT)], w.UINT),
            "PostMessageW": ([w.HWND, w.UINT, w.WPARAM, w.LPARAM], w.BOOL),
        }
        for name, (arguments, result) in signatures.items():
            function = getattr(self.user, name)
            function.argtypes, function.restype = arguments, result
        self.structure = NOTIFYICONDATA
        self.shell.Shell_NotifyIconW.argtypes = [w.DWORD, ctypes.POINTER(NOTIFYICONDATA)]
        self.shell.Shell_NotifyIconW.restype = w.BOOL
        self.taskbar_created = self.user.RegisterWindowMessageW("TaskbarCreated")
        self.class_name = f"AShareWatchTray-{os.getpid()}-{id(self)}"
        self.window_proc = callback_type(self._window_proc)
        window_class = WNDCLASS(lpfnWndProc=self.window_proc, hInstance=self.instance, lpszClassName=self.class_name)
        if not self.user.RegisterClassW(ctypes.byref(window_class)):
            raise ctypes.WinError(ctypes.get_last_error())
        self.hwnd = self.user.CreateWindowExW(0x80, self.class_name, "A 股盯盘托盘", 0,
                                              0, 0, 0, 0, None, None, self.instance, None)
        if not self.hwnd:
            self.user.UnregisterClassW(self.class_name, self.instance)
            raise ctypes.WinError(ctypes.get_last_error())
        self.icon_handle = self.user.LoadImageW(None, str(icon_path or resource_path("app.ico")), 1, 32, 32, 0x10)
        if not self.icon_handle:
            self.dispose()
            raise OSError("系统托盘图标资源加载失败")
        self.item = NOTIFYICONDATA(cbSize=ctypes.sizeof(NOTIFYICONDATA), hWnd=self.hwnd, uID=1,
                                  uFlags=1 | 2 | 4, uCallbackMessage=self.CALLBACK, hIcon=self.icon_handle,
                                  szTip="A 股盯盘 · 双击打开，右键退出")
        try:
            self.ensure_visible()
        except OSError:
            # Explorer may be absent or still starting. Retry on demand or TaskbarCreated.
            pass
        self.timer = root.after(80, self.dispatch)

    def ensure_visible(self):
        if os.name == "nt" and not self.disposed and not self.added:
            self.item.uFlags = 1 | 2 | 4  # NIF_MESSAGE | NIF_ICON | NIF_TIP
            if not self.shell.Shell_NotifyIconW(0, ctypes.byref(self.item)):
                raise OSError("系统托盘图标创建失败，请稍后重试")
            self.added = True

    def _window_proc(self, hwnd, message, wparam, lparam):
        try:
            if self.disposed:
                return self.user.DefWindowProcW(hwnd, message, wparam, lparam)
            if message == self.taskbar_created:
                self.events.put(self.RESTORE_ICON)
                return 0
            if message == self.CALLBACK:
                if lparam in (0x203, 0x405):  # 双击左键 / 点击通知
                    self.select_command(self.SHOW)
                elif lparam in (0x205, 0x7B):  # 右键 / 键盘菜单
                    self.events.put(self.MENU)
                return 0
            if message == 0x11:  # WM_QUERYENDSESSION
                return 1
            if message == 0x16 and wparam:  # 系统注销时也正常落盘
                self.select_command(self.EXIT)
                return 0
        except Exception as error:
            self.events.put(error)
        return self.user.DefWindowProcW(hwnd, message, wparam, lparam)

    def select_command(self, command):
        if not self.disposed and command in (self.SHOW, self.EXIT):
            # 原生 WndProc 可能嵌套在 Tcl 消息泵中，不能在此重入任何 Tk API。
            self.events.put(command)

    def dispatch(self):
        self.timer = None
        while not self.disposed:
            try:
                command = self.events.get_nowait()
            except queue.Empty:
                break
            try:
                if isinstance(command, Exception):
                    raise command
                if command == self.SHOW:
                    self.on_show()
                elif command == self.EXIT:
                    self.on_exit()
                elif command == self.MENU:
                    self.show_menu()
                elif command == self.RESTORE_ICON:
                    self.added = False
                    try:
                        self.ensure_visible()
                    except OSError:
                        self.on_show()
            except Exception as error:
                self.root.report_callback_exception(type(error), error, error.__traceback__)
        if not self.disposed:
            self.timer = self.root.after(80, self.dispatch)

    def show_menu(self):
        from ctypes import wintypes as w
        menu = self.user.CreatePopupMenu()
        if not menu:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            self.user.AppendMenuW(menu, 0, self.SHOW, "显示主窗口")
            self.user.AppendMenuW(menu, 0x800, 0, None)
            self.user.AppendMenuW(menu, 0, self.EXIT, "退出")
            point = w.POINT()
            self.user.GetCursorPos(ctypes.byref(point))
            self.user.SetForegroundWindow(self.hwnd)
            command = self.user.TrackPopupMenu(menu, 0x100 | 0x2 | 0x20, point.x, point.y, 0, self.hwnd, None)
            self.user.PostMessageW(self.hwnd, 0, 0, 0)
            self.select_command(command)
        finally:
            self.user.DestroyMenu(menu)

    def notify(self, title, content):
        if os.name != "nt":
            return
        self.ensure_visible()
        self.item.uFlags = 0x10  # NIF_INFO；保留常驻图标及回调
        # The Shell limits these fields in UTF-16 code units, including the terminator.
        self.item.szInfoTitle = title[:63].encode("utf-16-le", "replace")[:126].decode("utf-16-le", "ignore")
        self.item.szInfo = content[:255].encode("utf-16-le", "replace")[:510].decode("utf-16-le", "ignore")
        self.item.dwInfoFlags = 1 | 16  # NIIF_INFO | NIIF_NOSOUND
        self.item.uTimeoutOrVersion = 10000
        if not self.shell.Shell_NotifyIconW(1, ctypes.byref(self.item)):
            raise OSError("Windows 系统通知发送失败")

    def dispose(self):
        if self.disposed:
            return
        self.disposed = True
        if self.timer:
            self.root.after_cancel(self.timer)
            self.timer = None
        if self.added:
            self.shell.Shell_NotifyIconW(2, ctypes.byref(self.item))
            self.added = False
        if self.hwnd:
            self.user.DestroyWindow(self.hwnd)
            self.hwnd = None
            self.user.UnregisterClassW(self.class_name, self.instance)
        if self.icon_handle:
            self.user.DestroyIcon(self.icon_handle)
            self.icon_handle = None
        self.on_show = self.on_exit = None
def show_alert_window(window):
    # Tk's Windows deiconify command explicitly brings the window to the
    # foreground. Setting its WM state maps it without that extra step.
    window.wm_state("normal")
