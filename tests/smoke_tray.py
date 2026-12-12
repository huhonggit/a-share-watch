"""真实 Windows 托盘消息、原生菜单、隐藏后轮询和退出清理。"""
import ctypes
import sys
import tempfile
import tkinter as tk
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App, DEFAULTS
from engine import atomic_json
from smoke_sources import pump
from test_engine import sample


def check_window_bounds(root, app):
    from ctypes import wintypes as w
    from windows_shell import fit_initial_window
    width, height = app.initial_size
    assert width == min(round(min(1120, max(800, root.winfo_screenwidth() - 80)) * 1.3), root.maxsize()[0])
    assert height == min(round(min(810, max(540, root.winfo_screenheight() - 100)) * 1.3), root.maxsize()[1])
    user = ctypes.windll.user32
    handle = user.GetParent(root.winfo_id())
    rect, work = w.RECT(), w.RECT()
    user.GetWindowRect(handle, ctypes.byref(rect))
    user.SystemParametersInfoW(48, 0, ctypes.byref(work), 0)
    assert rect.left >= work.left and rect.top >= work.top, (rect.left, rect.top)
    assert rect.right <= work.right and rect.bottom <= work.bottom, (rect.right, rect.bottom, work.right, work.bottom)
    # 模拟 800×600 小屏幕：最小尺寸和窗口边框也必须服从屏幕限制。
    with patch.object(root, "winfo_screenwidth", return_value=800), \
         patch.object(root, "winfo_screenheight", return_value=600), \
         patch("windows_shell.os", SimpleNamespace(name="posix")):
        fit_initial_window(root)
        root.update()
        assert root.winfo_width() <= 784 and root.winfo_height() <= 560
    fit_initial_window(root)
    root.update()


def smoke():
    with tempfile.TemporaryDirectory() as temporary:
        directory = Path(temporary)
        atomic_json(directory / "settings.json", dict(DEFAULTS, interval=3600, native=False, sound=False,
            signals=["accumulate"], stocks=[{"code": "sh600000", "name": "测试", "enabled": True}]))
        root = tk.Tk()
        app = App(root, directory)
        tray = app.notifier
        try:
            with patch.object(app.market, "minute", side_effect=lambda code: sample()) as fetch:
                pump(root, lambda: app.running and not app.busy)
                assert tray.added and not app.config["native"], "关闭通知时仍应保留托盘"
                check_window_bounds(root, app)
                root.tk.call(root.protocol("WM_DELETE_WINDOW"))
                root.update()
                assert root.state() == "withdrawn" and app.running and not app.closing
                count = fetch.call_count
                app.poll()
                pump(root, lambda: not app.busy)
                assert fetch.call_count == count + 1 and root.state() == "withdrawn", "隐藏后应继续更新"
                tray.user.PostMessageW(tray.hwnd, tray.CALLBACK, 1, 0x203)
                pump(root, lambda: root.state() == "normal")
                app.hide_to_tray()
                # 任务栏重新创建时恢复图标。
                tray.shell.Shell_NotifyIconW(2, ctypes.byref(tray.item))
                tray.user.PostMessageW(tray.hwnd, tray.taskbar_created, 0, 0)
                root.update()
                assert tray.added
                # 验证右键实际创建的原生菜单文字，并通过该消息链选择显示/退出。
                from ctypes import wintypes as w
                tray.user.GetMenuStringW.argtypes = [w.HMENU, w.UINT, w.LPWSTR, ctypes.c_int, w.UINT]

                def choose(command):
                    def track(menu, *_):
                        buffer = ctypes.create_unicode_buffer(40)
                        tray.user.GetMenuStringW(menu, tray.SHOW, buffer, 40, 0)
                        assert buffer.value == "显示主窗口"
                        tray.user.GetMenuStringW(menu, tray.EXIT, buffer, 40, 0)
                        assert buffer.value == "退出"
                        return command
                    with patch.object(tray.user, "TrackPopupMenu", side_effect=track):
                        tray.user.PostMessageW(tray.hwnd, tray.CALLBACK, 1, 0x205)
                        pump(root, lambda: app.closing if command == tray.EXIT else root.state() == "normal")

                choose(tray.SHOW)
                assert root.state() == "normal" and app.running
                app.hide_to_tray()
                choose(tray.EXIT)
                assert app.closing and not app.running and not tray.added and tray.hwnd is None
                assert tray.icon_handle is None and app.poll_cancel.is_set()
                app.close()  # 重复退出不重复访问已关闭的日志库。
        finally:
            app.close()
    print("TRAY / WINDOW SMOKE PASSED: bounds, small screen, close hides, background polling, restore, restart icon, right-click exit")


if __name__ == "__main__":
    smoke()
