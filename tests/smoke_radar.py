"""真实 Tk 点击、黑色代码、WebView2 图表、自动查询及窗口尺寸恢复。"""
import json
import ctypes
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ui_theme import colors
from app import App, DEFAULTS, create_desktop_window
from engine import atomic_json
from radar import RadarLauncher
from smoke_sources import pump


def ui_smoke():
    errors = []
    with tempfile.TemporaryDirectory() as temporary:
        directory = Path(temporary)
        stocks = [{"code": "sh688172", "name": "燕东微", "enabled": True}]
        atomic_json(directory / "settings.json", dict(DEFAULTS, stocks=stocks, native=False, sound=False))
        root = create_desktop_window()
        root.report_callback_exception = lambda *error: errors.append(error)
        app = App(root, directory, auto_start=False)
        try:
            root.update()
            tree = app.stocks
            label = tree.code_labels["sh688172"]
            assert label.winfo_ismapped() and label.cget("fg") == colors.ACTIVE
            assert not tree.item("sh688172", "tags"), "代码颜色不应影响整行"
            with patch.object(app.radar, "open") as opened:
                x, y, width, height = tree.bbox("sh688172", "name")
                tree.event_generate("<ButtonPress-1>", x=x+20, y=y+height//2, time=1000)
                tree.event_generate("<ButtonRelease-1>", x=x+20, y=y+height//2, time=1040)
                root.update()
                opened.assert_called_once_with("sh688172")
                opened.reset_mock()
                x, y, width, height = tree.bbox("sh688172", "price")
                for stamp in (2000, 2100):
                    tree.event_generate("<ButtonPress-1>", x=x+20, y=y+height//2, time=stamp)
                    tree.event_generate("<ButtonRelease-1>", x=x+20, y=y+height//2, time=stamp+30)
                root.update()
                opened.assert_called_once_with("sh688172")
                opened.reset_mock()
                label.event_generate("<ButtonPress-1>", x=20, y=10, time=2600)
                label.event_generate("<ButtonRelease-1>", x=20, y=10, time=2630)
                root.update()
                opened.assert_called_once_with("sh688172")
                opened.reset_mock()
                for stamp in (3000, 3100):
                    label.event_generate("<ButtonPress-1>", x=20, y=10, time=stamp)
                    label.event_generate("<ButtonRelease-1>", x=20, y=10, time=stamp+30)
                root.update()
                assert opened.called and all(call.args == ("sh688172",) for call in opened.call_args_list)
            tree.xview_moveto(1)
            root.update()
            assert not label.winfo_ismapped()
            tree.xview_moveto(0)
            root.update()
            assert label.winfo_ismapped()
            app.refresh_stocks()
            root.update()
            assert tree.code_labels["sh688172"].winfo_ismapped()
        finally:
            app.close()
        assert not errors, errors


def webview_smoke(command, directory, environment=None):
    directory.mkdir(parents=True, exist_ok=True)
    previous = None
    for index in range(2):
        report = directory / f"radar-{index}.json"
        result = subprocess.run(command + ["--radar-self-test", str(report), str(directory / "user")],
                                env=environment, timeout=60,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        data = json.loads(report.read_text(encoding="utf-8"))
        assert result.returncode == 0 and data["success"], data
        if previous:
            assert data["initial"] == previous, data
        previous = data["saved"]
    return data


def lifecycle_smoke(executable, *, frozen=True):
    errors = []
    with tempfile.TemporaryDirectory(prefix="radar-lifecycle-") as temporary:
        directory = Path(temporary)
        root = create_desktop_window()
        launcher = RadarLauncher(root, directory, errors.append)
        process = None
        second_process = None
        try:
            with patch("radar.sys", SimpleNamespace(executable=str(executable), frozen=frozen)):
                launcher.open("sh688172")
                launcher.open("sh688172")
            assert len(launcher.children) == 1
            process, session = launcher.children[0]
            pump(root, lambda: (directory / "radar-window.json").exists() or bool(errors), seconds=20)
            assert not errors, errors
            assert process.poll() is None, "雷达子进程应独立运行"
            pump(root, lambda: (session / "window.json").exists(), seconds=10)
            info = json.loads((session / "window.json").read_text(encoding="utf-8"))
            user = ctypes.windll.user32
            user.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
            user.IsIconic.argtypes = [ctypes.c_void_p]
            user.GetForegroundWindow.restype = ctypes.c_void_p
            hwnd = info["hwnd"]
            user.ShowWindow(hwnd, 6)
            pump(root, lambda: bool(user.IsIconic(hwnd)))
            root.deiconify()
            root.lift()
            root.focus_force()
            root.update()
            with patch("radar.sys", SimpleNamespace(executable=str(executable), frozen=frozen)):
                launcher.open("sh688172")
            pump(root, lambda: not user.IsIconic(hwnd) and user.GetForegroundWindow() == hwnd, seconds=10)
            assert len(launcher.children) == 1 and launcher.children[0][0] is process
            with patch("radar.sys", SimpleNamespace(executable=str(executable), frozen=frozen)):
                launcher.open("sz000001")
            second_process, second_session = launcher.by_code["000001"]
            pump(root, lambda: (second_session / "window.json").exists() or bool(errors), seconds=20)
            assert not errors and len(launcher.children) == 2, errors
            second_info = json.loads((second_session / "window.json").read_text(encoding="utf-8"))
            assert second_info["code"] == "000001" and second_info["hwnd"] != hwnd
            root.deiconify()
            root.focus_force()
            root.update()
            launcher.open("sh688172")
            pump(root, lambda: user.GetForegroundWindow() == hwnd, seconds=10)
            assert len(launcher.children) == 2 and launcher.by_code["688172"][0] is process
            root.withdraw()
            root.update()
            assert process.poll() is None, "盯盘隐藏时雷达应保持打开"
            launcher.close()
            process.wait(timeout=15)
            second_process.wait(timeout=15)
            assert process.returncode == 0, (session / "error.json").read_text(encoding="utf-8")
            assert second_process.returncode == 0
            assert (directory / "radar-window.json").exists()
        finally:
            launcher.close()
            root.destroy()
            if process is not None and process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
            if second_process is not None and second_process.poll() is None:
                second_process.terminate()
                second_process.wait(timeout=5)


if __name__ == "__main__":
    ui_smoke()
    lifecycle_smoke(sys.executable, frozen=False)
    with tempfile.TemporaryDirectory(prefix="radar-smoke-") as temporary:
        webview_smoke([sys.executable, str(Path(__file__).resolve().parents[1] / "app.py")], Path(temporary))
    print("RADAR SMOKE PASSED: themed code cells, name click/row double-click/code overlay, default chart, auto-query, resized-window persistence and restart")
