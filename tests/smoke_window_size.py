"""窗口尺寸自动保存、最大化/托盘/最小化保护、重启和屏幕限制回归。"""
import json
import os
import time
import sys
import tempfile
import tkinter as tk
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App, DEFAULTS, create_desktop_window
from engine import atomic_json
from smoke_sources import pump
from windows_shell import fit_initial_window


def saved(directory):
    return json.loads((directory / "settings.json").read_text(encoding="utf-8"))["window_size"]


def smoke():
    callback_errors = []
    def create_root():
        root = create_desktop_window()
        root.report_callback_exception = lambda *error: callback_errors.append(error)
        return root
    with tempfile.TemporaryDirectory() as temporary:
        directory = Path(temporary)
        atomic_json(directory / "settings.json", dict(DEFAULTS, native=False, sound=False))
        root = create_root()
        app = App(root, directory, auto_start=False)
        try:
            root.update()
            target = (min(1120, root.maxsize()[0]), min(max(720, root.minsize()[1] + 30), root.maxsize()[1]))
            root.geometry(f"{target[0]}x{target[1]}")
            expected = {"width": target[0], "height": target[1], "maximized": False}
            pump(root, lambda: app.config["window_size"] == expected)
            assert saved(directory) == expected, "调整后应自动落盘，不依赖退出"
            if os.name == "nt":
                redraw = app.resize_redraw
                assert redraw and not redraw.paused
                with patch.object(redraw, "dragging", return_value=True):
                    root.geometry(f"{target[0]-40}x{target[1]-30}")
                    root.update()
                    assert redraw.paused
                    held_until = time.monotonic() + .45
                    pump(root, lambda: time.monotonic() >= held_until)
                    assert app.tabs.winfo_width() == target[0]
                    assert saved(directory) == expected
                pump(root, lambda: not redraw.paused and app.tabs.winfo_width() == root.winfo_width())
                assert app.tabs.winfo_viewable()
                root.geometry(f"{target[0]}x{target[1]}")
                root.update()
            child = tk.Toplevel(root)
            child.geometry("200x100")
            root.update()
            child.destroy()
            assert app.last_normal_size == target, "子窗口不能覆盖主窗口尺寸"
            root.iconify()
            root.update()
            app.save_window_size()
            assert saved(directory) == expected, "最小化不能保存成异常尺寸"
            root.deiconify()
            root.update()
            root.state("zoomed")
            pump(root, lambda: app.config["window_size"] == dict(expected, maximized=True))
            assert app.last_normal_size == target, "最大化不能覆盖还原尺寸"
        finally:
            app.close()
        root = create_root()
        app = App(root, directory, auto_start=False)
        try:
            pump(root, lambda: root.state() == "zoomed")
            assert app.last_normal_size == target
            root.state("normal")
            root.update()
            assert (root.winfo_width(), root.winfo_height()) == target, "最大化还原后应保持原尺寸"
            app.hide_to_tray()
            root.update()
            assert root.state() == "withdrawn"
            assert saved(directory) == expected
        finally:
            app.close()
        root = create_root()
        app = App(root, directory, auto_start=False)
        try:
            root.update()
            assert root.state() == "normal" and (root.winfo_width(), root.winfo_height()) == target
            # 将超大历史尺寸恢复到模拟的小屏幕，边框和任务栏区域也必须留出。
            with patch.object(root, "winfo_screenwidth", return_value=800), \
                 patch.object(root, "winfo_screenheight", return_value=600), patch("windows_shell.os", SimpleNamespace(name="posix")):
                fit_initial_window(root, {"width": 99999, "height": 99999})
                root.update()
                assert root.winfo_width() <= 784 and root.winfo_height() <= 560
        finally:
            app.close()
        config = json.loads((directory / "settings.json").read_text(encoding="utf-8"))
        config.update(window_size={"width": "bad", "height": -10}, interval=37, signals=["dealer"])
        atomic_json(directory / "settings.json", config)
        root = create_root()
        app = App(root, directory, auto_start=False)
        try:
            root.update()
            assert app.config["interval"] == 37 and app.config["signals"] == ["dealer"]
            assert not app.startup_errors
        finally:
            app.close()
    assert not callback_errors, callback_errors
    print("WINDOW SIZE SMOKE PASSED: automatic save, restart, maximize/restore, minimize, tray, child windows, small-screen clamp, invalid-setting isolation")


if __name__ == "__main__":
    smoke()
