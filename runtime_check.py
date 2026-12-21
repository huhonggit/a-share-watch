"""发布程序的隔离自检入口：A股盯盘.exe --self-test <报告路径>。"""
import ctypes
import hashlib
import json
import struct
import sys
import tempfile
import threading
import time
import traceback
from contextlib import ExitStack
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from ctk_kit import CTkButton

from app_paths import board_formula_path, bundled_formula_paths, resource_path
from engine import CHINA, atomic_json, china_now
from daily import DailyAlertGate, DailyBar, DailySnapshot
from ui_theme import colors


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def replay_signal_results(base, current, calc, daily, keys, now, digest):
    import os
    from signal_results import prepare_result

    state, baselines = {}, set()
    output = []
    for period, snapshot in (("minute", base), ("minute", current), ("daily", daily),
                             ("minute", current), ("daily", daily)):
        values = calc if period == "minute" else {"golden_bull": [1.]}
        source = "daily" if period == "daily" else snapshot.source
        key = f"{source}:{snapshot.code}:{snapshot.date}"
        prior = {key: state[key]} if key in state else {}
        result = prepare_result(period, snapshot, values, keys, digest, (),
                                (True, 0, prior, {key} & baselines, now))
        state.update(result.state)
        baselines.update(result.baselines)
        output.append(("daily" if period == "daily" else "snapshot",
                       snapshot.code if period == "daily" else snapshot, result))
    return os.getpid(), output


def check_popup_burst(app):
    import os
    from collections import Counter
    from concurrent.futures import ThreadPoolExecutor
    from dataclasses import replace
    from engine import Snapshot

    root = app.root
    now = datetime(2026, 11, 18, 10, 1, 30, tzinfo=CHINA)
    stamp = "20261118100130"
    minute_signals = ("moneybag", "accumulate", "board_ignition")
    keys = (*minute_signals, "golden_bull")
    app.config.update(signals=list(keys), signal_tags={}, duration=3, speech=False, sound=False, native=False)
    app.running = True
    original_notify = app.notify
    received = Counter()
    errors, batches = [], []
    peak = 0
    delays = []

    def heartbeat():
        nonlocal scheduled, heartbeat_timer
        now_tick = time.monotonic()
        delays.append(max(0., now_tick - scheduled) * 1000)
        scheduled = now_tick + .016
        heartbeat_timer = root.after(16, heartbeat)

    def pump(condition):
        deadline = time.monotonic() + 15
        while not condition():
            require(time.monotonic() < deadline, f"等待并发弹窗超时，已处理 {sum(received.values())} 条")
            root.update()
            time.sleep(.005)

    def record(events):
        nonlocal peak
        require(threading.current_thread() is threading.main_thread(), "后台线程操作了 Tk 弹窗")
        original_notify(events)
        received.update((event["code"], event["signal"]) for event in events)
        batches.append(len(events))
        peak = max(peak, len(app.popups))
        require(0 < len(app.popups) <= 3 and set(app.popup_timers) == set(app.popups), "弹窗或定时器泄漏")

    workers, waves = 12, 20
    app.config["stocks"] = [{"code": f"sh{680000+i}", "name": f"并发自检{i}", "enabled": True}
                            for i in range(workers * waves)]
    app.refresh_stocks()
    root.update()
    barrier = threading.Barrier(workers, timeout=10)
    generation = app.generation
    digest = app.formula.digest

    def publish(index):
        code = f"sh{680000 + index}"
        minutes = [f"09{m:02d}" for m in range(30, 60)] + ["1000"]
        prices = [10 + .01 * (m % 7) for m in range(len(minutes))]
        base = Snapshot(code, "并发自检", "20261118", "1000", prices, [100.] * 31, [10.] * 31,
                        10., 11., 9., stamp, minutes, prices[-1])
        current = replace(base, minute="1001", closes=prices + [10.], minutes=minutes + ["1001"],
                          volumes=base.volumes + [100.], averages=base.averages + [10.])
        calc = (dict.fromkeys(minute_signals, [0.] * 31 + [1.]), [9.] * 32, [11.] * 32)
        daily = DailySnapshot(code, base.name, [DailyBar(base.date, 10., 11., 9., 10., 100.)],
                              stamp, "public", "并发自检")
        barrier.wait()
        pid, updates = app.formula_workers.run(replay_signal_results, base, current, calc,
                                              daily, keys, now, digest)
        require(pid != os.getpid(), "行情信号在界面进程中计算")
        for kind, item, result in updates:
            app.messages.put((kind, generation, item, result))

    with patch.object(app, "notify", side_effect=record), patch("engine.china_now", return_value=now), \
         patch("daily.china_now", return_value=now), patch("app.china_now", return_value=now), \
         patch.object(root, "report_callback_exception", side_effect=lambda *args: errors.append(str(args[1]))), \
         ThreadPoolExecutor(max_workers=workers) as producers:
        scheduled = time.monotonic() + .016
        heartbeat_timer = root.after(16, heartbeat)
        root.grab_set()
        for wave in range(waves):
            futures = [producers.submit(publish, wave * workers + i) for i in range(workers)]
            tab = "日志" if wave % 4 == 2 else "盯盘设置"
            root.after(0, app.tabs.set, tab)
            pump(lambda: all(f.done() for f in futures) and app.messages.empty() and not app.busy)
            for future in futures:
                future.result()
            if wave == 0:
                require(not batches and len(app.pending_popup_events) == workers * len(keys), "模态窗口未暂存全部信号")
                root.grab_release()
            pump(lambda: sum(received.values()) == (wave + 1) * workers * len(keys))
            require(app.tabs.get() == tab, "并发行情期间页签切换未响应")
            if wave % 4 == 1:
                button = next(w for w in app.popups[-1].winfo_children() if isinstance(w, CTkButton))
                button.invoke()
            if wave % 4 == 2:
                popup = app.popups[-1]
                root.tk.call(popup.protocol("WM_DELETE_WINDOW"))
        root.after_cancel(heartbeat_timer)
        pump(lambda: not app.popups)
    expected = Counter((f"sh{680000+i}", key) for i in range(workers * waves) for key in keys)
    stored = Counter((r["code"], r["event"]["signal"]) for r in app.history_store.load(limit=5000)
                     if r["code"].startswith("sh68") and r.get("event"))
    require(received == stored == expected, "并发信号重复、漏报或未落盘")
    require(not errors and not app.popup_timers, f"弹窗回调错误或定时器未释放：{errors}")
    return {"producers": workers, "waves": waves, "watchlist_stocks": workers * waves,
            "signals": sum(received.values()),
            "popup_batches": len(batches), "peak_windows": peak,
            "ui_delay_p95_ms": round(sorted(delays)[int(.95 * (len(delays)-1))], 1),
            "ui_delay_max_ms": round(max(delays), 1)}


def check_embedded_icon(executable, icon_path):
    """核对 EXE 内嵌图标像素资源，而不是只检查运行时 ICO 文件是否存在。"""
    from ctypes import wintypes as w
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    signatures = {
        "LoadLibraryExW": ([w.LPCWSTR, w.HANDLE, w.DWORD], w.HMODULE),
        "FreeLibrary": ([w.HMODULE], w.BOOL),
        "FindResourceW": ([w.HMODULE, ctypes.c_void_p, ctypes.c_void_p], w.HANDLE),
        "LoadResource": ([w.HMODULE, w.HANDLE], w.HANDLE),
        "LockResource": ([w.HANDLE], ctypes.c_void_p),
        "SizeofResource": ([w.HMODULE, w.HANDLE], w.DWORD),
    }
    for name, (arguments, result) in signatures.items():
        function = getattr(kernel, name)
        function.argtypes, function.restype = arguments, result
    module = kernel.LoadLibraryExW(str(executable), None, 0x22)  # 仅以数据资源映射，不执行 EXE。
    if not module:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        def read(identity, kind):
            resource = kernel.FindResourceW(module, identity, kind)
            require(bool(resource), f"EXE 缺少图标资源 {kind}/{identity}")
            pointer = kernel.LockResource(kernel.LoadResource(module, resource))
            require(bool(pointer), "EXE 图标资源读取失败")
            return ctypes.string_at(pointer, kernel.SizeofResource(module, resource))

        group = read(1, 14)  # RT_GROUP_ICON
        count = struct.unpack_from("<H", group, 4)[0]
        actual = [read(struct.unpack_from("<H", group, 6 + index * 14 + 12)[0], 3) for index in range(count)]
        ico = Path(icon_path).read_bytes()
        expected = []
        for index in range(struct.unpack_from("<H", ico, 4)[0]):
            size, offset = struct.unpack_from("<II", ico, 6 + index * 16 + 8)
            expected.append(ico[offset:offset + size])
        require(bool(actual) and sorted(actual) == sorted(expected), "EXE 内嵌图标与指定图标不一致")
    finally:
        kernel.FreeLibrary(module)


def run_self_test(report_path, *, startup_only=False):
    import tkinter as tk
    from app import App, create_desktop_window, DEFAULTS, default_quote_workers
    from stock_table import STOCK_ROW_HEIGHT

    report = {"success": False, "frozen": bool(getattr(sys, "frozen", False)),
              "executable": sys.executable, "python": sys.version, "checks": {}}
    root, app = None, None
    try:
        with tempfile.TemporaryDirectory(prefix="AShareWatch-check-") as temporary, ExitStack() as cleanup:
            directory = Path(temporary)
            today = china_now()
            settings = directory / "settings"
            removed_signals = ["daily_entry", "daily_escape", "daily_ignition",
                               "daily_unusual_entry", "daily_main_entry", "daily_large_funds",
                               "golden_trend_up", "golden_trend_down"]
            atomic_json(settings / "settings.json", dict(DEFAULTS, stocks=[], data_source="tdx",
                        settings_version=12, signals=list(DEFAULTS["signals"]) + removed_signals,
                        tdx_dir="removed-path", tdx_auto_refresh=True, sound=False, native=False))
            root = create_desktop_window()
            app = App(root, settings, auto_start=False)
            cleanup.callback(app.close)
            root.update()
            require(app.formula is not None, "公式加载失败")
            require(not app.formula_status_label.winfo_ismapped(), "已就绪信息未隐藏")
            report["checks"]["ready_formula_information_hidden"] = True
            if startup_only:
                require(root.winfo_viewable() and app.watch_tab.winfo_viewable(), "主窗口未显示")
                deadline = time.monotonic() + 2
                while not app.stocks.winfo_viewable() and time.monotonic() < deadline:
                    root.update()
                    time.sleep(.01)
                require(app.stocks.winfo_viewable(), "盯盘股票表未显示")
                report["checks"]["startup_window_visible"] = True
                report["checks"]["startup_stock_table_visible"] = True
                report["success"] = True
                return 0
            require(app.signal_all_var.get() == 1 and app.history_all_var.get() == -1
                    and not app.history_filter_vars["运行"].get(), "全选初始状态或运行记录默认筛选错误")
            original_signals = list(app.config["signals"])
            require(not (set(removed_signals) & set(original_signals)), "旧日线信号设置未迁移")
            app.signal_all_check.invoke()
            require(not app.config["signals"] and app.signal_all_var.get() == 0, "提醒信号未全部取消")
            app.signal_all_check.invoke()
            require(app.config["signals"] == original_signals and app.signal_all_var.get() == 1, "提醒信号未全选")
            app.history_all_check.invoke()
            require(app.history_all_var.get() == 1 and not app.config["history_hidden_types"], "记录类型未全选")
            app.history_all_check.invoke()
            require(app.history_all_var.get() == 0 and not app.history.get_children(), "记录类型未全部取消")
            app.history_all_check.invoke()
            app.history_filter_checks["运行"].invoke()
            require(app.history_all_var.get() == -1 and app.config["history_hidden_types"] == ["运行"],
                    "单个筛选未同步全选状态")
            report["checks"]["select_all_alerts_and_record_types"] = True
            report["formula_files"] = [str(path) for path in app.formula_paths + app.daily_paths]
            report["formula_digest"] = app.formula.digest
            require(all(path.is_file() for path in bundled_formula_paths()), "缺少内置公式")
            report["checks"]["bundled_formulas"] = True
            require(app.formula_paths + app.daily_paths + (board_formula_path(),) == bundled_formula_paths(),
                    "应用公式资源不完整")
            report["formula_file_sha256"] = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                                              for path in bundled_formula_paths()}
            report["checks"]["bundled_formulas_only"] = True
            report["tcl_library"] = root.tk.eval("info library")
            require(app.config["data_source"] == "public" and "tdx_dir" not in app.config
                    and not hasattr(app, "local_market") and not hasattr(app, "source_choice"),
                    "旧本地模式未移除或迁移失败")
            report["checks"]["public_only_and_legacy_settings_migration"] = True
            require(resource_path("app.ico").is_file() and resource_path("app.png").is_file()
                    and bool(app.notifier.icon_handle), "应用图标资源缺失或加载失败")
            report["checks"]["custom_application_icon"] = True
            require(root._app_icon_path.is_relative_to(settings / "icons")
                    and root._app_icon_path.read_bytes() == resource_path("app.ico").read_bytes(), "固定图标缓存不完整")
            identity = root._taskbar_identity
            require(identity is not None and identity.read(3) == f"{root._app_icon_path},0"
                    and identity.read(5) == "AShareWatch.Desktop", "任务栏未使用固定图标资源")
            user = ctypes.windll.user32
            from ctypes import wintypes
            user.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user.SendMessageW.restype = ctypes.c_ssize_t
            hwnd = user.GetParent(root.winfo_id()) or root.winfo_id()
            require(bool(user.SendMessageW(hwnd, 0x7F, 0, 0)) and bool(user.SendMessageW(hwnd, 0x7F, 1, 0)),
                    "主窗口大小图标未设置")
            if report["frozen"]:
                check_embedded_icon(sys.executable, resource_path("app.ico"))
                require(str(Path(sys.executable)) in identity.read(2), "任务栏启动路径未跟随当前 EXE 更新")
                report["checks"]["embedded_executable_icon"] = True
            report["checks"]["stable_icon_cache_and_taskbar_identity"] = True
            require(app.signal_table.rows["moneybag"].name == "钱袋子"
                    and "分时买入" in app.history_filter_checks, "分时买入信号名称未更新")
            report["checks"]["renamed_intraday_buy_signal"] = True
            require(app.signal_table.rows["dealer"].name == "●庄"
                    and "分时低吸" in app.history_filter_checks and "庄" not in app.history_filter_checks,
                    "分时低吸信号名称未更新")
            report["checks"]["renamed_intraday_dip_signal"] = True
            require(root.winfo_width() == app.initial_size[0]
                    and root.winfo_height() == app.initial_size[1], "初始窗口尺寸不正确")
            require(app.initial_size[0] == min(round(min(1120, max(800, root.winfo_screenwidth() - 80)) * 1.3), root.maxsize()[0])
                    and app.initial_size[1] == max(root.minsize()[1], min(
                        round(min(810, max(540, root.winfo_screenheight() - 100)) * 1.3), root.maxsize()[1])),
                    "默认窗口未增加 30% 或未限制在屏幕范围")
            if app.notifier.added:
                app.hide_to_tray()
                root.update()
                require(root.state() == "withdrawn" and not app.closing and app.notifier.added, "关闭窗口未隐藏到托盘")
                app.notifier.user.PostMessageW(app.notifier.hwnd, app.notifier.CALLBACK, 1, 0x203)
                deadline = time.monotonic() + 2
                while root.state() != "normal" and time.monotonic() < deadline:
                    root.update()
                    time.sleep(0.01)
                require(root.state() == "normal", "托盘双击未恢复窗口")
                report["checks"]["larger_window_with_screen_limit_and_persistent_tray"] = True
            else:
                require(root.state() == "normal" and not app.closing, "无托盘时主窗口不可用")
                with patch.object(app.notifier, "ensure_visible", side_effect=OSError), patch.object(app, "close") as close:
                    app.hide_to_tray()
                    close.assert_called_once_with()
                report["checks"]["startup_without_system_tray"] = True
            app.setting_vars["interval"].set("1")
            require(app.read_settings() and app.config["interval"] == 1, "不支持一秒轮询")
            report["checks"]["one_second_interval"] = True
            for checks in (app.history_filter_checks,):
                require(all(int(check.grid_info()["row"]) == index // 6
                            and int(check.grid_info()["column"]) == index % 6
                            for index, check in enumerate(checks.values())), "信号勾选项不是每行六个")
            report["checks"]["six_columns_for_alerts_and_history_filters"] = True
            require([app.tabs.get(index) for index in range(4)] == ["盯盘设置", "信号", "日志", "设置"]
                    and app.tabs.get() == "盯盘设置"
                    and app.stocks.winfo_ismapped() and not app.history.winfo_ismapped(), "默认页签不正确")
            window_width, window_height = root.winfo_width(), root.winfo_height()
            shorter = max(root.minsize()[1], window_height - 100)
            old_height = app.stocks.winfo_height()
            root.geometry(f"{window_width}x{shorter}")
            root.update()
            require(abs(old_height - app.stocks.winfo_height() - (window_height - shorter)) <= 2,
                    "股票表未随窗口高度调整")
            root.geometry(f"{window_width}x{window_height}")
            root.update()
            report["checks"]["four_tabs_default_watch_and_auto_filling_stock_table"] = True
            app.tabs.set("日志")
            root.update()
            require(app.history.winfo_ismapped() and not app.stocks.winfo_ismapped(), "记录未放入独立页签")
            root.geometry(f"{window_width}x{shorter}")
            root.update()
            old_height = app.history_panel.winfo_height()
            root.geometry(f"{window_width}x{window_height}")
            root.update()
            require(abs(app.history_panel.winfo_height() - old_height - (window_height - shorter)) <= 2,
                    "记录未填满记录页")
            root.geometry(f"{window_width}x{window_height}")
            root.update()
            app.tabs.set("盯盘设置")
            root.update()
            require(all(app.stocks.column(column, "width") == width for column, width in
                        {"enabled": 100, "price": 140, "support": 140, "resistance": 140, "time": 250}.items()),
                    "指定股票列未加宽一倍")
            report["checks"]["records_tab_fill_and_wide_stock_columns"] = True
            # 隔离自检也导入真实公开适配器，检查打包包含新模块；不访问外部服务。
            from public_market import PublicMarket
            from market_http import TencentGateway
            quote = [""] * 35
            for index, value in {1: "公开适配自检", 2: "000628", 3: "10", 4: "10", 5: "9.8",
                                 30: "20200103100130", 33: "11", 34: "9"}.items():
                quote[index] = value
            payload = {"code": 0, "data": {"sz000628": {"qt": {"sz000628": quote},
                "m1": [["202001031000", "10", "10", "10", "10", "100"]],
                "data": {"date": "20200103", "data": ["1000 10 100 100000"]}}}}
            sample_time = datetime(2020, 1, 3, 10, 1, 30, tzinfo=CHINA)
            with patch("public_market.china_now", return_value=sample_time):
                public_snapshot = PublicMarket(TencentGateway(lambda url: payload)).fetch("000628")
            require(public_snapshot.closes == [10] and public_snapshot.averages == [10], "公开分时适配失败")
            require(resource_path("licenses/NOTICE.txt").is_file()
                    and resource_path("licenses/a-stock-data-LICENSE.txt").is_file(), "行情适配来源许可缺失")
            report["checks"]["public_m1_gateway_and_true_average"] = True
            from copy import copy
            from dataclasses import replace
            probe = copy(app.formula)
            probe.conditions = {"dealer": "FILTER(C<DYNAINFO(11),0)"}
            sample = replace(public_snapshot, closes=[9, 10, 11], volumes=[100] * 3,
                             averages=[8, 20, 10], minutes=["0958", "0959", "1000"])
            require(probe.calculate(sample, 0.3)[0]["dealer"] == [1, 0, 0],
                    "DYNAINFO(11) 仍按历史均价序列计算")
            sample.averages[-1] = float("nan")
            require(probe.calculate(sample, 0.3)[0]["dealer"] == [0, 0, 0],
                    "最新真实均价缺失时未暂停分时低吸信号")
            report["checks"]["dynainfo11_constant_and_missing_average_pause"] = True
            board_sample = replace(public_snapshot, closes=[10, 10.001, 10.002], volumes=[100, 200, 300],
                                   averages=[10, 10, 10], minutes=["0930", "0931", "0932"],
                                   minute="0932", opens=[10] * 3, highs=[10, 10.001, 10.002], lows=[10] * 3)
            require("board_ignition" not in app.signal_vars and app.formula.board is None, "抓板信号不应默认加载")
            app.board_import_button.invoke()
            require(app.signal_tag_vars["board_ignition"].get() == "抓板", "抓板信号未自动选择抓板标签")
            from formula_workers import calculate_quote
            board_values = calculate_quote(app.formula, "minute", board_sample, .3, app.imports,
                                           frozenset(app.config["signals"]))[0]
            require(not board_values.errors and board_values["board_ignition"] == [0, 0, 1],
                    "导入的抓板起爆分时信号未正确计算")
            require("board_ignition" in app.signal_vars and "起爆（分时）(抓板)" in app.history_filter_vars,
                    "抓板起爆信号未接入提醒或记录筛选")
            app.delete_imported_signal("board_full")
            require("board_full" not in app.signal_vars and "board_ignition" in app.signal_vars, "抓板信号删除失败")
            report["checks"]["optional_board_intraday_signals"] = True
            from baidu_market import BaiduMarket
            stamp = lambda minute: str(int(sample_time.replace(minute=minute, second=0).timestamp()))
            baidu_data = {"basicinfos": {"code": "000628", "exchange": "SZ", "name": "百度自检"},
                "update": {"time": str(int(sample_time.timestamp()))}, "cur": {"price": "10.2"},
                "pankouinfos": {"origin_pankou": {"preClose": "10", "high": "11", "low": "9"}},
                "newMarketData": {"keys": ["timestamp", "price", "avgPrice", "volume"], "marketData": [
                    {"date": "2020-01-03", "p": f"{stamp(0)},10,10,10000;{stamp(1)},10.1,10.05,5000;{stamp(2)},10.2,10.1,100"}]}}
            baidu_payload = {"ResultCode": "0", "Result": [{"DisplayData": {"resultData": {"tplData": {
                "cardName": "quotation_minute_ab", "result": baidu_data}}}}]}
            def unavailable_tencent(url):
                raise TimeoutError("模拟腾讯不可用")
            market = PublicMarket(TencentGateway(unavailable_tencent), baidu=BaiduMarket(lambda url: baidu_payload))
            with patch("baidu_market.china_now", return_value=sample_time):
                fallback = market.fetch("000628")
            require(fallback.minutes == ["1000", "1001"] and fallback.volumes == [100, 50]
                    and fallback.averages[-1] == 10.05 and "百度财经" in fallback.source_detail
                    and fallback.source == "public", "腾讯不可用时未正确回退百度财经")
            report["checks"]["baidu_finance_fallback_completed_minutes_and_real_average"] = True
            from stock_search import Stock
            with patch("stock_search.public_search", side_effect=AssertionError("内置股票检索不应联网")):
                for query, expected in (("300895", "sz300895"), ("GZMT", "sh600519"), ("gxfz", "sz000628")):
                    results, _ = app.stock_search.search(query, "public")
                    require(results and results[0].code == expected, "内置代码/首字母目录缺失")
                app.code_var.set("300895")
                require(app.stock_picker.results and app.stock_picker.results[0].code == "sz300895",
                        "内置股票候选未立即显示")
                app.code_var.set("")
            report["checks"]["bundled_stock_catalog_and_immediate_lookup"] = True
            app.stock_search.cached["sz000628"] = Stock("sz000628", "高新发展", "GXFZ")
            results, _ = app.stock_search.search("gxfz", "public")
            require(len(results) == 1 and results[0].code == "sz000628", "缓存拼音检索失败")
            app.code_var.set(results[0].code)
            app.pick_stock(results[0])
            app.add_stock()
            require(app.config["stocks"][0]["name"] == "高新发展", "股票添加或名称填入失败")
            report["checks"]["offline_stock_search_and_add"] = True
            app.render_snapshot(replace(public_snapshot, current=10.2), 9, 11)
            require(app.stocks.set("sz000628", "opening") == "9.800"
                    and app.stocks.set("sz000628", "change") == "+2.00%", "开盘价或昨收涨幅显示异常")
            report["checks"]["opening_and_daily_change_columns"] = True
            previous_tab = app.tabs.get()
            app.tabs.set("盯盘设置")
            app.stocks.selection_remove(*app.stocks.selection())
            for current, color in ((10.2, colors.DANGER), (10, colors.SUCCESS), (9.8, colors.SUCCESS)):
                app.render_snapshot(replace(public_snapshot, current=current, previous=10), 9, 11)
                root.update()
                chart = app.stocks.sparkline_views["sz000628"]
                require(chart.winfo_ismapped() and bool(chart.find_withtag("trace")), "分时简图未绘制")
                require(app.stocks["columns"][:4] == ("tag", "code", "name", "sparkline")
                        and app.stocks.bbox("sz000628")[3] == STOCK_ROW_HEIGHT,
                        "分时简图列位置或股票行高度错误")
                require(all(app.stocks.quote_labels[("sz000628", column)].cget("fg") == color
                            for column in ("price", "change")), "价格和当日涨幅未按昨收着色")
            with patch.object(app.radar, "open") as open_radar:
                code_label = app.stocks.code_labels["sz000628"]
                require(code_label.cget("fg") == colors.ACTIVE, "股票代码未恢复主题色")
                code_label.event_generate("<ButtonPress-1>", x=20, y=10, time=10000)
                code_label.event_generate("<ButtonRelease-1>", x=20, y=10, time=10030)
                root.update()
                require(open_radar.call_count == 1 and open_radar.call_args.args == ("sz000628",),
                        "单击股票代码未打开当前股票雷达")
            app.tabs.set(previous_tab)
            root.update()
            report["checks"]["quote_cell_colors_and_single_click_code_radar"] = True
            report["checks"]["taller_stock_rows_with_intraday_sparklines"] = True
            with patch("app.os.cpu_count", return_value=32):
                require(default_quote_workers() == 32, "行情线程数未使用 CPU 核心数")
            with patch("app.os.cpu_count", return_value=None):
                require(default_quote_workers() == 8, "CPU 核心数缺失时未回退为 8")
            with patch("app.os.cpu_count", side_effect=OSError("模拟 CPU 查询失败")):
                require(default_quote_workers() == 8, "CPU 核心数查询失败时未回退为 8")
            report["checks"]["cpu_based_quote_workers_with_fallback_eight"] = True
            with patch.object(app, "poll") as poll:
                app.auto_start_timer = root.after_idle(app.start_automatically)
                root.update()
                require(app.running and poll.call_count == 1, "启动后未自动盯盘")
                app.stop()
                require(not app.running and app.auto_start_timer is None, "停止后自动启动未取消")
            report["checks"]["automatic_monitoring_after_startup"] = True
            # Exercise the bundled RPC server without contacting a market provider.
            try:
                app.market.get("sz000628", source="offline-self-test")
            except ValueError as error:
                require("仅支持公开" in str(error), "行情子进程没有返回请求错误")
            else:
                raise RuntimeError("行情子进程未拒绝无效数据源")
            require(app.market.manager._process.is_alive(), "单次请求失败导致行情子进程退出")
            report["checks"]["isolated_market_process"] = True
            minute_entered, daily_entered = threading.Event(), threading.Event()
            workers = []

            def minute_provider(code):
                workers.append(threading.current_thread().name)
                minute_entered.set()
                require(daily_entered.wait(3), "单股日线被分时请求阻塞")
                return public_snapshot

            def daily_provider(code, *, include_amount=False, include_average=False):
                workers.append(threading.current_thread().name)
                daily_entered.set()
                require(minute_entered.wait(3), "分钟请求未独立运行")
                return DailySnapshot(code, "自检", [DailyBar(day, 10, 10, 10, 10, 100)
                    for day in ("20200102", "20200103")], "20200103100100", "public", "自检日线", current_average=10)

            from concurrent.futures import ThreadPoolExecutor
            with patch.object(app.market, "minute", side_effect=minute_provider), \
                 patch.object(app.market, "get", side_effect=daily_provider), \
                 patch("app.os.cpu_count", return_value=32), patch("app.ThreadPoolExecutor", wraps=ThreadPoolExecutor) as pools:
                app.start()
                deadline = time.monotonic() + 5
                while app.busy and time.monotonic() < deadline:
                    root.update()
                    time.sleep(0.01)
                require(not app.busy and "sz000628" in app.snapshots
                        and any(name.startswith("minute-quote") for name in workers)
                        and any(name.startswith("daily-quote") for name in workers), "多线程行情轮询失败")
                app.stop()
                require(len(pools.call_args_list) == 2
                        and all(call.kwargs["max_workers"] == 32 for call in pools.call_args_list),
                        "线程池上限未使用 CPU 逻辑核心数")
            report["checks"]["independent_minute_and_daily_worker_pools"] = True
            calculate = app.formula_workers.calculate
            def fail_minute(formula, period, *args):
                if period == "minute":
                    raise RuntimeError("模拟单次分时计算异常")
                return calculate(formula, period, *args)

            def wait_for_refresh():
                deadline = time.monotonic() + 10
                while app.busy and time.monotonic() < deadline:
                    root.update()
                    time.sleep(.01)
                require(not app.busy, "单次信号异常阻塞了行情队列")

            with patch.object(app.market, "minute", return_value=public_snapshot), \
                 patch.object(app.market, "get", side_effect=daily_provider):
                with patch.object(app.formula_workers, "calculate", side_effect=fail_minute):
                    app.start()
                    wait_for_refresh()
                require("模拟单次分时计算异常" in app.stocks.set("sz000628", "status")
                        and app.stocks.set("sz000628", "price") != "—"
                        and "2020-01-03" in app.daily_status["sz000628"], "分时计算异常影响了报价或日线")
                app.poll(manual=True)
                wait_for_refresh()
                require("计算失败" not in app.stocks.set("sz000628", "status")
                        and app.stocks.set("sz000628", "support") != "—", "下一次分时计算未恢复")
                app.stop()
            report["checks"]["quote_and_daily_survive_minute_failure"] = True
            check_time = today.replace(hour=10, minute=0, second=30)
            # 工作日固定样本用于验证信号与日内去重，不产生真实股票预警。
            check_time = check_time - timedelta(days=check_time.weekday())
            bars = [DailyBar((check_time - timedelta(days=60 - i)).strftime("%Y%m%d"),
                             10, 10, 10, 10, 100) for i in range(60)]
            bars.append(DailyBar(check_time.strftime("%Y%m%d"), 10, 10.65, 10, 10.6, 100))
            daily_snapshot = DailySnapshot("sz000628", "自检（模拟）", bars,
                                           check_time.strftime("%Y%m%d%H%M%S"), "public", "模拟日线")
            daily_signals = app.daily_formula.calculate(daily_snapshot)
            require(daily_signals["golden_bull"][-1] == 1, "新增日线信号计算失败")
            gate = DailyAlertGate({})
            original_enabled = ["golden_bull"]
            daily_events = gate.process(daily_snapshot, daily_signals, original_enabled, check_time)
            require(len(daily_events) == 1 and not gate.process(daily_snapshot, daily_signals, original_enabled, check_time),
                    "日线信号或去重失败")
            app.tabs.set("信号")
            root.update()
            require(app.signal_table.winfo_ismapped()
                    and ("golden_bull", "toggle") in app.signal_table.actions
                    and ("golden_funds_entry", "toggle") in app.signal_table.actions,
                    "信号表未显示")
            report["checks"]["daily_ohlc_signals_checkboxes_and_deduplication"] = True
            require("low_buy" in app.signal_table.rows and app.daily_formula.uses_zxnh_approximation
                    and "low_buy" not in app.daily_formula.unavailable
                    and "AMOUNT" in daily_signals.errors.get("low_buy", ""), "低买近似指标或真实成交额保护异常")
            low_bars = [DailyBar(bar.date, 10, 12, 8, 10, 100, 100000) for bar in bars]
            low_bars[-1].opening = low_bars[-1].close = 8.5
            low_snapshot = DailySnapshot("sz000628", "自检", low_bars, daily_snapshot.quote_time, "public", "模拟", current_average=8.5)
            low_values = app.daily_formula.calculate(low_snapshot)
            require(low_values["low_buy"][-1] == 1
                    and not (set(low_values.errors) - set(app.daily_formula.unavailable)), "完整低买公式计算失败")
            require(low_values.context["low_buy"]["zxnh_mode"] == "approximate", "未标明直线拟合近似")
            report["checks"]["low_buy_with_zxnh_approximation_and_real_amount_guard"] = True
            from daily import DAILY_SIGNALS, RETIRED_DAILY_SIGNALS
            require(set(DAILY_SIGNALS) <= app.signal_table.rows.keys()
                    and set(DAILY_SIGNALS) == daily_signals.keys()
                    and not (RETIRED_DAILY_SIGNALS & app.signal_table.rows.keys()),
                    "日线信号勾选项异常")
            report["checks"]["golden_daily_signals_only"] = True
            app.log("运行", "sz000628", "", "独立 EXE 日志恢复自检")
            wait_for_refresh()
            require(not app.history_filter_vars["运行"].get()
                    and all(app.history.item(row, "values")[2] != "运行" for row in app.history.get_children()),
                    "运行类型未默认隐藏")
            app.history_filter_checks["运行"].invoke()
            require(any(app.history.item(row, "values")[3] == "独立 EXE 日志恢复自检" for row in app.history.get_children()),
                    "勾选运行后未显示历史记录")
            app.history_filter_checks["运行"].invoke()
            require(all(app.history.item(row, "values")[2] != "运行" for row in app.history.get_children()),
                    "取消勾选后仍显示运行记录")
            report["checks"]["signal_type_filter_and_hidden_runtime_default"] = True
            require(any(row["detail"] == "独立 EXE 日志恢复自检" for row in app.history_store.load()),
                    "运行记录未写入持久化日志")
            from history_store import HistoryStore
            reopened = HistoryStore(settings)
            require(any(row["detail"] == "独立 EXE 日志恢复自检" for row in reopened.load()), "日志重新打开后丢失")
            reopened.close()
            report["checks"]["persistent_signal_and_runtime_history"] = True
            app.log("提醒", "sh688172", "庄", "股票搜索自检", "芯片观察备注")
            app.log("提醒", "sz000628", "庄", "其它股票记录自检", "高新发展")
            wait_for_refresh()
            for query in ("688172", "燕东微", "ydw", "观察备注"):
                app.history_search_var.set(query)
                app.history_search_button.invoke()
                require(len(app.history.get_children()) == 1
                        and "688172" in app.history.set(app.history.get_children()[0], "stock"),
                        "记录股票代码、名称或首字母搜索失败")
            app.history_filter_checks["分时低吸"].invoke()
            require(not app.history.get_children(), "股票搜索与信号类型未联合筛选")
            app.history_filter_checks["分时低吸"].invoke()
            app.history_search_clear.invoke()
            require(not app.history_stock_query and len(app.history.get_children()) >= 2,
                    "清空股票搜索未恢复记录")
            report["checks"]["history_stock_search_and_combined_signal_filter"] = True
            event = {"code": "sz000628", "name": "打包自检（模拟）", "signal": "golden_bull",
                     "change_percent": 1.25, "detail": "独立 EXE 的模拟弹窗测试。"}
            app.config["native"] = True
            app.notify([{**event, "detail": "模拟📈" * 100}])
            require(bool(app.popups), "提醒弹窗未显示")
            app.config["native"] = False
            app.notify([event])
            root.update()
            require(bool(app.popups), "自定义弹窗未显示")
            popup = app.popups[-1]
            popup.geometry("600x350")
            root.update()
            app.notify([event])
            root.update()
            restored = app.popups[-1]
            require((restored.winfo_width(), restored.winfo_height()) == (600, 350),
                    "自定义弹窗尺寸未恢复")
            report["checks"]["popup_and_windows_notification"] = True
            if sys.platform == "win32":
                from ctypes import wintypes
                kernel = ctypes.windll.kernel32
                kernel.GetModuleFileNameW.argtypes = [wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
                kernel.GetModuleFileNameW.restype = wintypes.DWORD
                buffer = ctypes.create_unicode_buffer(32768)
                kernel.GetModuleFileNameW(sys.dllhandle, buffer, len(buffer))
                report["python_dll"] = buffer.value
            if report["frozen"]:
                bundle = Path(sys._MEIPASS).resolve()
                require(Path(report["python_dll"]).resolve().is_relative_to(bundle), "Python DLL 未从 EXE 内置目录加载")
                require(Path(report["tcl_library"]).resolve().is_relative_to(bundle), "界面运行库未从 EXE 加载")
                require(all(path.resolve().is_relative_to(bundle) for path in app.formula_paths + app.daily_paths),
                        "隔离自检意外依赖了外部公式")
                report["checks"]["embedded_python_and_tk"] = True
            app.tabs.set("设置")
            root.update()
            editor = app.tag_editor
            require(editor.winfo_ismapped() and app.popup_monitor_select.winfo_ismapped(), "设置页未显示标签或提醒设置")
            for tag in ("普通", "抓板"):
                require(all(child.winfo_class() != "TButton" for child in editor.chips[tag].winfo_children()),
                        f"默认标签「{tag}」仍显示删除按钮")
            editor.add_button.invoke()
            editor.entry.insert(0, "测试标签")
            editor.entry.event_generate("<FocusOut>")
            root.update()
            require(len({(widget.winfo_width(), widget.winfo_height())
                         for widget in (*editor.chips.values(), editor.add_button)}) == 1,
                    "默认标签与新增标签的宽高不一致")
            app.tabs.set("盯盘设置")
            deadline = time.monotonic() + 2
            while not app.stocks.winfo_ismapped() and time.monotonic() < deadline:
                root.update()
                time.sleep(.01)
            root.update()
            stock_select = app.stocks.tag_selects["sz000628"]
            require(stock_select["values"] == app.signal_table.options == ("普通", "抓板", "测试标签"),
                    "标签设置未同步到两个选择器")
            with patch.object(app.radar, "open") as open_radar:
                stock_select.set("测试标签")
                stock_select.event_generate("<<ComboboxSelected>>")
                root.update()
                require(not open_radar.called and app.stocks.set("sz000628", "tag") == "测试标签", "股票标签选择失败")
            app.choose_signal_tag("dealer", "测试标签")
            for key, width in {"code": 127, "opening": 188, "change": 165}.items():
                app.stocks.column(key, width=width)
            app.save_stock_widths()
            saved_widths = dict(app.config["stock_column_widths"])
            root.state("normal")
            expected_size = (min(1120, root.maxsize()[0]), min(720, root.maxsize()[1]))
            root.geometry(f"{expected_size[0]}x{expected_size[1]}")
            root.update()
            app.save_window_size()
            app.close()
            require(app.notifier.disposed and not app.notifier.added and app.notifier.hwnd is None,
                    "退出后托盘资源未清理")
            app, root = None, None
            root = create_desktop_window()
            app = App(root, settings, auto_start=False)
            cleanup.callback(app.close)
            root.update()
            require(all(app.stocks.column(key, "width") == width for key, width in saved_widths.items()),
                    "重新打开后未恢复股票表列宽")
            report["checks"]["stock_column_widths_restored_after_restart"] = True
            require(app.stocks.set("sz000628", "tag") == app.signal_tag_vars["dealer"].get() == "测试标签"
                    and app.config["tags"] == ["普通", "抓板", "测试标签"]
                    and app.signal_tag_vars["board_ignition"].get() == "抓板", "重新打开后未恢复标签设置")
            report["checks"]["tag_settings_restored_after_restart"] = True
            require((root.winfo_width(), root.winfo_height()) == expected_size,
                    "重新打开后未恢复窗口尺寸")
            report["checks"]["window_size_restored_after_restart"] = True
            require("board_full" not in app.signal_vars and "board_ignition" in app.signal_vars,
                    "重启后抓板导入和删除设置未保留")
            report["popup_burst"] = check_popup_burst(app)
            report["checks"]["concurrent_popup_burst"] = True
            app.close()
            app, root = None, None
        report["success"] = True
    except Exception:
        report["success"] = False
        report["error"] = traceback.format_exc()
    finally:
        if app:
            app.close()
        elif root:
            root.destroy()
        atomic_json(report_path, report)
    return 0 if report["success"] else 1
