"""A 股盯盘桌面程序。运行：python app.py。"""
from __future__ import annotations

if __name__ == "__main__":
    from multiprocessing import freeze_support
    freeze_support()

import copy
import ctypes
import json
import math
import os
import queue
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
import tkinter as tk
from collections import deque
from concurrent.futures import CancelledError, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from tkinter import filedialog, ttk

import ctk_kit as kit
from ctk_kit import tokens

from ui_theme import (DEFAULT_SKIN, PAGE_MARGIN, SKIN_LABELS, DesktopCollapsible, DesktopTabs, ElementCheckbutton, TagEditor,
                      ThemedOptionMenu, apply_theme, card_content, colors, create_desktop_window,
                      danger_button, input_entry, primary_button, secondary_button,
                      dialogs as messagebox)

from engine import (AlertGate, BOARD_SIGNALS, BUILTIN_DEFAULT_SIGNAL_ALIASES, BUILTIN_ORIGINAL_SIGNAL_NAMES, Formula, SIGNALS, atomic_json, canonical_signal_label, china_now,
                    is_fresh, normalize_code)
from tdx_watchlist import WATCHLIST, detect_watchlist_root, read_watchlist
from imported_formula import ImportedBoardFormula, ImportedFormula, compile_imports
from formula_workers import FormulaWorkers
from signal_results import SignalResult
from signal_table import SignalRow, SignalTable
from engine import read_text
from stock_picker import StockPicker
from stock_table import STOCK_ROW_HEIGHT, StockTable
from bordered_table import BorderedTreeview
from radar import RadarLauncher
from stock_search import StockSearch
from app_paths import DATA_DIR, prepare_data_directory, default_daily_formula_paths, default_formula_paths, persistent_icon_path, resource_path
from daily import DAILY_SIGNALS, GOLDEN_AMOUNT_SIGNALS, GOLDEN_EXTRA_SIGNALS, RETIRED_DAILY_SIGNALS, ZXNH_PERIOD, DailyFormula
from market_process import MarketClient
from history_store import AlertHistoryWriter, HistoryStore
from windows_shell import TaskbarIdentity, WindowResizeRedraw, WindowsTray, fit_initial_window, normalize_window_size, show_alert_window
from windows_shell import display_monitors, set_startup_enabled, startup_enabled

WATCH_PAGE, SIGNALS_PAGE, RECORDS_PAGE, SETTINGS_PAGE = PAGE_NAMES = ("盯盘设置", "信号", "日志", "设置")
POPUP_POSITIONS = ("右下角", "左下角", "右上角", "左上角")
MULTI_TAG_SIGNALS = {
    "limit_up_seal_reduce", "limit_down_seal_reduce", "open_limit_down", "open_limit_up",
}

DEFAULT_TAG = "普通"
BOARD_TAG = "抓板"
LEGACY_BOARD_TAG = "打板"
DEFAULT_TAGS = (DEFAULT_TAG, BOARD_TAG)
STOCK_COLUMNS = (
    ("tag", "股票标签", 120),
    ("code", "代码", 85), ("name", "股票 / 备注", 110), ("sparkline", "分时简图", 220), ("enabled", "监控", 100),
    ("price", "价格", 140), ("opening", "开盘价", 140), ("change", "当日涨幅", 140),
    ("support", "支撑", 140), ("resistance", "阻力", 140), ("time", "行情时间", 250),
    ("status", "状态", 155), ("daily", "日线信号 / 数据日期", 230),
)
DEFAULTS = {
    "tags": list(DEFAULT_TAGS), "signal_tags": {},
    "ui_skin": DEFAULT_SKIN,
    "settings_version": 19, "stocks": [], "signals": list(SIGNALS), "imported_formulas": [], "signal_aliases": BUILTIN_DEFAULT_SIGNAL_ALIASES,
    "data_source": "public", "tdx_watchlist_root": "",
    "interval": 3, "cooldown": 10, "tolerance": 0.3, "duration": 8,
    "sound": True, "native": True, "speech": False,
    "speech_volume": 100, "speech_speed": "1",
    "popup_position": "右下角",
    "popup_monitor": "",
    "stock_column_widths": {},
    "window_size": None,
    "history_hidden_types": ["运行"],
}


def normalize_signal_tag_values(value, tags, *, default=DEFAULT_TAG):
    values = [value] if isinstance(value, str) else value if isinstance(value, list) else [default]
    result = [item for item in dict.fromkeys(values) if isinstance(item, str) and item in tags]
    return result or [default]


def signal_tag_text(values):
    return "、".join(values) if values else DEFAULT_TAG


def compact_signal_tag_values(values):
    return values[0] if len(values) == 1 else values
SPEECH_RATES = {"1": 0, "1.5": 4, "2": 7}
POPUP_BATCH_SIZE = 64


@dataclass
class QuoteBatch:
    remaining: int
    poll_cancel: threading.Event
    cancelled: bool = False
    retry_manual: bool | None = None

    def is_set(self):
        return self.cancelled or self.poll_cancel.is_set()


def normalize_stock_widths(value):
    if not isinstance(value, dict):
        return {}
    columns = {key for key, _, _ in STOCK_COLUMNS}
    return {key: width for key, width in value.items()
            if key in columns and type(width) is int and 45 <= width <= 10000}


def load_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return copy.deepcopy(default)


def datetime_display(timestamp):
    return f"{timestamp[4:6]}-{timestamp[6:8]} {timestamp[8:10]}:{timestamp[10:12]}:{timestamp[12:]}"


def next_poll_open(now):
    morning = now.replace(hour=9, minute=30, second=0, microsecond=0)
    lunch = morning.replace(hour=11)
    afternoon = morning.replace(hour=13, minute=0)
    close = afternoon.replace(hour=15)
    if now.weekday() < 5:
        if morning <= now < lunch or afternoon <= now < close:
            return None
        if lunch <= now < afternoon:
            return afternoon
        if now < morning:
            return morning
        morning += timedelta(days=1)
    while morning.weekday() >= 5:
        morning += timedelta(days=1)
    return morning


def poll_delay(interval, started, now=None):
    """从上一轮开始时刻计算间隔；慢请求不并发补跑，也不再额外等待整个间隔。"""
    now = time.monotonic() if now is None else now
    return max(100, round((interval - (now - started)) * 1000))


def default_quote_workers():
    """使用系统报告的 CPU 逻辑核心数；无法识别时使用 8 个线程。"""
    try:
        cores = os.cpu_count()
    except (OSError, NotImplementedError):
        cores = None
    return cores if cores is not None and cores > 0 else 8


def apply_app_icon(root, data_dir=None):
    root._app_icon_path = persistent_icon_path(data_dir)
    root._app_icon = tk.PhotoImage(master=root, file=str(resource_path("app.png")))
    root.iconphoto(True, root._app_icon)
    if os.name == "nt":
        root.iconbitmap(str(root._app_icon_path))
        root.iconbitmap(default=str(root._app_icon_path))
        try:
            root._taskbar_identity = TaskbarIdentity(root, root._app_icon_path)
        except OSError:
            root._taskbar_identity = None


def notification_change(event):
    change = event.get("change_percent")
    if change is None:
        return "涨幅 —", "flat"
    if change == 0:
        return "涨幅 0.00%", "flat"
    return f"涨幅 {change:+.2f}%", "up" if change > 0 else "down"


def popup_y(x, width, height, top, bottom, occupied, *, from_top=False):
    """Find space starting from the selected edge, with room for window decorations."""
    gap = 42
    y = top + 18 if from_top else bottom - height - 18
    for ox, oy, ow, oh in sorted(occupied, key=lambda rect: rect[1], reverse=not from_top):
        if oy >= bottom or oy + oh <= top:
            continue
        if x < ox + ow and ox < x + width and y < oy + oh + gap and oy < y + height + gap:
            y = oy + oh + gap if from_top else oy - height - gap
    return y if top <= y <= bottom - height else None


class App:
    def __init__(self, root, data_dir=DATA_DIR, formula_paths=None, daily_paths=None, *, auto_start=True):
        self.root, self.data_dir = root, Path(data_dir)
        self.formula_paths = tuple(Path(p) for p in (formula_paths or default_formula_paths()))
        self.daily_paths = tuple(Path(p) for p in (daily_paths or default_daily_formula_paths()))
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.data_dir / "settings.json"
        self.state_path = self.data_dir / "state.json"
        self.startup_errors = []
        self.config = copy.deepcopy(DEFAULTS)
        try:
            config = load_json(self.config_path, {})
            if not isinstance(config, dict):
                raise ValueError("配置应为 JSON 对象")
            self.config.update(config)
            if self.config["ui_skin"] not in tuple(SKIN_LABELS):
                self.config["ui_skin"] = DEFAULT_SKIN
            if not isinstance(self.config["popup_monitor"], str):
                self.config["popup_monitor"] = DEFAULTS["popup_monitor"]
            # 老版本未配置钱袋子，升级时仅补上新信号，保留原股票与其他勾选状态。
            if config.get("settings_version", 1) < 2:
                if isinstance(self.config["signals"], list) and "moneybag" not in self.config["signals"]:
                    self.config["signals"].append("moneybag")
            if config.get("settings_version", 1) < 4 and isinstance(self.config["signals"], list):
                self.config["signals"].extend(key for key in DAILY_SIGNALS if key not in self.config["signals"])
            if config.get("settings_version", 1) < 7 and isinstance(self.config["signals"], list):
                if "low_buy" not in self.config["signals"]:
                    self.config["signals"].append("low_buy")
            if config.get("settings_version", 1) < 8 and isinstance(self.config["signals"], list):
                if "batch_sell" not in self.config["signals"]:
                    self.config["signals"].append("batch_sell")
            if config.get("settings_version", 1) < 11 and isinstance(self.config["signals"], list):
                self.config["signals"].extend(key for key in GOLDEN_EXTRA_SIGNALS if key not in self.config["signals"])
            if isinstance(self.config["signals"], list):
                if config.get("settings_version", 1) == 11 and "golden_funds_entry" not in self.config["signals"]:
                    self.config["signals"].append("golden_funds_entry")
                self.config["signals"] = [key for key in self.config["signals"]
                                          if key not in RETIRED_DAILY_SIGNALS]
            self.config["settings_version"] = DEFAULTS["settings_version"]
            self.config["data_source"] = "public"
            legacy_tdx_root = self.config.pop("tdx_dir", "")
            if not self.config["tdx_watchlist_root"] and isinstance(legacy_tdx_root, str):
                self.config["tdx_watchlist_root"] = legacy_tdx_root
            if not isinstance(self.config["tdx_watchlist_root"], str):
                self.config["tdx_watchlist_root"] = ""
            self.config.pop("tdx_auto_refresh", None)
            self.config.pop("formula", None)
            self.config.pop("history_height", None)
            self.config.pop("stock_rows", None)
            self.config.pop("short_term_signals", None)
            self.config["stock_column_widths"] = normalize_stock_widths(self.config.get("stock_column_widths"))
            self.config["window_size"] = normalize_window_size(self.config.get("window_size"))
            aliases = self.config["signal_aliases"]
            self.config["signal_aliases"] = {key: value.strip() for key, value in aliases.items()
                                             if isinstance(value, str) and value.strip()} if isinstance(aliases, dict) else {}
            if config.get("settings_version", 1) < 14:
                self.config["signal_aliases"] = {**BUILTIN_DEFAULT_SIGNAL_ALIASES, **self.config["signal_aliases"]}
            if config.get("settings_version", 1) < 18:
                aliases = self.config["signal_aliases"]
                if aliases.get("moneybag") in ("分时买入", "钱袋子", "钱袋子（银河分时）"):
                    aliases["moneybag"] = "分时金叉"
            if config.get("settings_version", 1) < 19 and isinstance(self.config["signals"], list):
                self.config["signals"].extend(key for key in MULTI_TAG_SIGNALS
                                              if key not in self.config["signals"])
            self.imports = compile_imports(self.config["imported_formulas"])
            migrate_board_tag = config.get("settings_version", 1) < 17
            tags = self.config["tags"]
            saved_tags = [tag.strip() for tag in tags if isinstance(tag, str) and tag.strip()] if isinstance(tags, list) else []
            if migrate_board_tag:
                saved_tags = [BOARD_TAG if tag == LEGACY_BOARD_TAG else tag for tag in saved_tags]
            tags = self.config["tags"] = list(dict.fromkeys([*DEFAULT_TAGS, *saved_tags]))
            signal_tags = self.config["signal_tags"]
            if migrate_board_tag and isinstance(signal_tags, dict):
                signal_tags = {key: BOARD_TAG if tag == LEGACY_BOARD_TAG else tag
                               for key, tag in signal_tags.items()}
            self.config["signal_tags"] = {}
            for key in self.signal_labels():
                selected = normalize_signal_tag_values(
                    signal_tags.get(key) if isinstance(signal_tags, dict) else None, tags)
                if key in MULTI_TAG_SIGNALS and (not isinstance(signal_tags, dict) or key not in signal_tags):
                    selected = [DEFAULT_TAG, BOARD_TAG]
                if selected != [DEFAULT_TAG]:
                    self.config["signal_tags"][key] = selected
            if isinstance(self.config["stocks"], list):
                for stock in self.config["stocks"]:
                    if isinstance(stock, dict):
                        stock.pop("short_term", None)
                        if migrate_board_tag and stock.get("tag") == LEGACY_BOARD_TAG:
                            stock["tag"] = BOARD_TAG
                        if stock.get("tag") not in tags:
                            stock.pop("tag", None)
            if isinstance(self.config["signals"], list):
                imported = {key for item in self.imports for key in item.labels}
                self.config["signals"] = [key for key in self.config["signals"]
                                          if key not in BOARD_SIGNALS or key in imported]
            self.validate_config()
            self.config["history_hidden_types"] = list(dict.fromkeys(map(canonical_signal_label, self.config["history_hidden_types"])))
        except (ValueError, TypeError, KeyError) as error:
            self.startup_errors.append(f"设置读取失败，使用默认值；原文件已保留：{error}")
            self.config = copy.deepcopy(DEFAULTS)
            self.imports = ()
        try:
            state = load_json(self.state_path, {})
            if not isinstance(state, dict) or any(not isinstance(v, dict) or
                    not isinstance(v.get("minute"), str) or not isinstance(v.get("last"), dict)
                    for v in state.values()):
                raise ValueError("去重状态格式错误")
        except (ValueError, TypeError) as error:
            state = {}
            self.startup_errors.append(f"去重状态重建：{error}")
        self.saved_signal_state = copy.deepcopy(state)
        self.state_save_timer = None
        self.gate = AlertGate(state)
        self.market = MarketClient(self.data_dir / "crashes")
        self.history_writer = AlertHistoryWriter(self.data_dir)
        self.pending_history = 0
        self.last_popup_time = 0.
        self.last_state_prune = None
        self.daily_status = {}
        self.poll_cancel = threading.Event()
        self.quote_pools = {}
        self.pending_quotes = {}
        self.messages = queue.Queue()
        self.running, self.generation = False, 0
        self.session_since = 0
        self.stock_since = {}
        self.signal_since = {}
        self.stock_by_code = {stock["code"]: stock for stock in self.config["stocks"]}
        self.timer = None
        self.auto_start_timer = None
        self.closing = False
        self.formula = None
        self.formula_workers = FormulaWorkers(self.data_dir / "crashes", min(4, default_quote_workers()))
        self.daily_formula = None
        self.formula_stamp = None
        self.speech_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="speech")
        self.popups = []
        self.popup_timers = {}
        self.pending_popup_events = deque()
        self.snapshots = {}
        self.stock_search = StockSearch(self.data_dir / "stock_catalog.json")
        self.picked_name = ""
        self.stock_width_drag = False
        self.stock_width_timer = None
        self.stock_names_save_timer = None
        self.stock_table_show_timer = None
        self.stock_rows_ready = False
        self.window_size_timer = None
        self.resize_redraw = None
        self.resize_check = None
        self.page_size = None
        self.window_maximized = bool(self.config["window_size"] and self.config["window_size"]["maximized"])
        try:
            self.history_store = HistoryStore(self.data_dir)
            self.history_store.import_alerts()
        except (OSError, sqlite3.Error) as error:
            if hasattr(self, "history_store"):
                self.history_store.close()
            self.history_store = HistoryStore(self.data_dir, memory=True)
            self.startup_errors.append(f"历史记录暂时无法保存，当前日志仅保存在内存：{error}")
        self.history_cursor = None
        self.history_times = {}
        self.history_page_limit = 0
        self.history_stock_query = ""
        self.history_stock_codes = set()
        self.history_search_timer = None
        self.radar = RadarLauncher(root, self.data_dir, self.radar_error)
        self.build_ui()
        self.load_more_history()
        self.notifier = WindowsTray(root, self.show_window, self.close, icon_path=root._app_icon_path)
        if os.name == "nt" and not self.notifier.added:
            self.startup_errors.append("系统托盘暂不可用，主窗口仍可正常使用。")
        self.load_formula()
        self.schedule_stock_table()
        self.drain_timer = self.root.after(150, self.drain)
        self.history_timer = self.root.after(60_000, self.prune_history)
        self.root.protocol("WM_DELETE_WINDOW", self.hide_to_tray)
        self.root.bind("<Control-Return>", lambda _: self.start())
        self.root.bind("<Delete>", lambda _: self.remove_stock() if self.root.focus_get() == self.stocks else None)
        for error in self.startup_errors:
            self.log("设置", "", "", error)
        self.root.update_idletasks()
        # A normal toplevel binding also receives configure events from every child.
        resize_tag = "MainWindowSize"
        self.root.bindtags((resize_tag, *self.root.bindtags()))
        self.root.bind_class(resize_tag, "<Configure>", self.window_configured)
        if os.name == "nt":
            try:
                self.resize_redraw = WindowResizeRedraw(root)
            except OSError:
                pass
        if self.window_maximized and os.name == "nt":
            self.root.state("zoomed")
        if auto_start:
            self.auto_start_timer = self.root.after_idle(self.start_automatically)

    def validate_config(self, settings=None):
        settings = self.config if settings is None else settings
        if settings["data_source"] != "public":
            raise ValueError("仅支持公开行情")
        for field, minimum, maximum in (("interval", 1, 3600), ("cooldown", 0, 86400), ("duration", 3, 120)):
            if not isinstance(settings[field], int) or not minimum <= settings[field] <= maximum:
                raise ValueError(f"{field} 超出范围")
        if not isinstance(settings["tolerance"], (int, float)) or not 0.01 <= settings["tolerance"] <= 10:
            raise ValueError("价位阈值超出范围")
        if not isinstance(settings["signals"], list):
            raise ValueError("信号设置格式错误")
        if not all(isinstance(settings[field], bool) for field in ("sound", "native", "speech")):
            raise ValueError("提醒方式设置格式错误")
        if type(settings["speech_volume"]) is not int or not 0 <= settings["speech_volume"] <= 100:
            raise ValueError("语音音量需在 0–100 之间")
        if settings["speech_speed"] not in SPEECH_RATES:
            raise ValueError("语音倍速需为 1、1.5 或 2")
        if settings["popup_position"] not in POPUP_POSITIONS:
            raise ValueError("弹窗位置需为左下角或右下角")
        if not set(settings["signals"]).issubset(self.signal_labels()):
            raise ValueError("包含未知信号")
        if (not isinstance(settings["history_hidden_types"], list)
                or not all(isinstance(value, str) and value for value in settings["history_hidden_types"])):
            raise ValueError("记录类型筛选设置格式错误")
        if not isinstance(settings["stocks"], list):
            raise ValueError("股票列表格式错误")
        codes = set()
        for stock in settings["stocks"]:
            code = normalize_code(stock["code"])
            if code in codes or code != stock["code"] or not isinstance(stock.get("name"), str):
                raise ValueError("股票重复或格式错误")
            codes.add(code)

    def build_ui(self):
        root = self.root
        apply_app_icon(root, self.data_dir)
        root.title("A 股盯盘 · 分时与日线信号提醒")
        self.initial_size = fit_initial_window(root, self.config["window_size"])
        self.last_normal_size = self.initial_size
        apply_theme(root, STOCK_ROW_HEIGHT, self.config["ui_skin"])
        header = kit.Card(root, fg_color=tokens.COLOR_TITLEBAR)
        header.pack(fill="x", padx=PAGE_MARGIN, pady=(10, 2))
        heading = kit.PageHeader(header, "A 股盯盘")
        heading.pack(padx=22, pady=(7, 8), fill="x")
        self.run_label = heading.info
        self.run_label.configure(text="● 已停止", text_color=colors.WARNING)
        self.status_var = tk.StringVar(value="启动后自动盯盘；关闭窗口将停止监控，最小化可继续运行。")
        self.page_area = ttk.Frame(root, style="Page.TFrame")
        self.page_area.pack(fill="both", expand=True)
        self.tabs = DesktopTabs(self.page_area, values=PAGE_NAMES, fg_color=colors.BG, bg_color=colors.BG,
                                border_width=0)
        self.tabs.place(x=0, y=0)
        self.page_area.bind("<Configure>", self.fit_pages)
        self.watch_tab, self.signals_tab, self.records_tab, self.settings_tab = (
            self.tabs.tab(name) for name in PAGE_NAMES
        )
        actions = ttk.Frame(self.watch_tab, padding=(0, 8), style="Page.TFrame")
        actions.pack(side="bottom", fill="x")
        self.start_button = primary_button(actions, "开始盯盘", self.toggle_monitoring, width=108, height=36)
        self.start_button.pack(side="left")
        secondary_button(actions, "刷新行情", self.refresh_once, width=98, height=34).pack(side="left", padx=6)
        ttk.Label(self.watch_tab, textvariable=self.status_var, foreground=colors.REGULAR,
                  wraplength=1020).pack(side="bottom", fill="x", pady=(4, 0))
        body = ttk.Frame(self.watch_tab, padding=(0, 12), style="Page.TFrame")
        body.pack(fill="both", expand=True)
        market = ttk.Frame(body, style="Page.TFrame")
        market.pack(fill="x", pady=(0, 5))
        ttk.Label(market, text="行情数据").pack(side="left", padx=(0, 8))
        ttk.Label(market, text="公开分时 · 多线程获取", foreground=colors.ACTIVE).pack(side="left")
        ttk.Label(market, text="股票支持代码、名称和首字母搜索", foreground=colors.MUTED).pack(side="left", padx=12)
        self.formula_status = tk.StringVar()
        self.formula_status_label = ttk.Label(body, wraplength=1020, foreground=colors.DANGER)
        group = card_content(body, "盯盘股票（点击代码、名称或双击行查看大单雷达）",
                             fill="both", expand=True)
        toolbar = ttk.Frame(group)
        toolbar.pack(fill="x", pady=(0, 8))
        stock_fields = ttk.Frame(toolbar)
        stock_actions = ttk.Frame(toolbar)
        ttk.Label(stock_fields, text="代码 / 首字母").pack(side="left")
        self.code_var, self.name_var = tk.StringVar(), tk.StringVar()
        self.stock_picker = StockPicker(stock_fields, self.code_var, self.stock_search, self.search_context,
                                        self.pick_stock, self.add_stock, self.clear_picked_name)
        self.stock_picker.pack(side="left", padx=6)
        ttk.Label(stock_fields, text="备注名称（可选）").pack(side="left")
        input_entry(stock_fields, textvariable=self.name_var, width=190, height=34).pack(side="left", padx=6)
        primary_button(stock_actions, "添加", self.add_stock, width=72, height=34).pack(side="left", padx=3)
        secondary_button(stock_actions, "编辑", self.edit_stock, width=72, height=34).pack(side="left", padx=3)
        secondary_button(stock_actions, "启用 / 暂停", self.toggle_stock, width=94, height=34).pack(side="left", padx=3)
        danger_button(stock_actions, "删除", self.remove_stock, width=72, height=34).pack(side="left", padx=3)
        secondary_button(stock_actions, "导入通达信自选", self.import_tdx_watchlist,
                        width=135, height=34).pack(side="left", padx=(9, 3))
        secondary_button(stock_actions, "设置通达信目录", self.configure_tdx_watchlist,
                        width=135, height=34).pack(side="left", padx=3)
        self.place_control_groups(toolbar, stock_fields, stock_actions)
        columns = tuple(key for key, _, _ in STOCK_COLUMNS)
        table = ttk.Frame(group)
        table.pack(fill="both", expand=True)
        self.stocks = StockTable(table, columns=columns, show="headings", tags=self.config["tags"],
                                 change_tag=self.change_stock_tag, height=1,
                                 selectmode="extended", style="Stocks.Treeview")
        for key, label, width in STOCK_COLUMNS:
            self.stocks.heading(key, text=label)
            self.stocks.column(key, width=self.config["stock_column_widths"].get(key, width), minwidth=45, stretch=False)
        horizontal = ttk.Scrollbar(table, orient="horizontal", command=self.stocks.xview)
        horizontal.pack(side="bottom", fill="x")
        self.stocks.configure(xscrollcommand=horizontal.set)
        self.watch_tab.bind("<Map>", self.schedule_stock_table, add="+")
        self.watch_tab.bind("<Unmap>", self.hide_stock_table, add="+")
        self.stocks.bind("<ButtonPress-1>", self.begin_stock_width_resize)
        self.stocks.bind("<ButtonRelease-1>", self.stock_clicked, add="+")
        self.stocks.bind("<Double-1>", self.stock_double_clicked)
        self.stocks.bind("<<StockRowDoubleClick>>", self.stock_double_clicked)
        self.build_signal_table()
        self.build_settings_page()

        def scroll_body(event):
            page = self.tabs.get()
            canvas = self.settings_canvas if page == SETTINGS_PAGE else None
            if page == RECORDS_PAGE and str(event.widget).startswith(str(self.history_filter_canvas)):
                canvas = self.history_filter_canvas
            if (canvas is not None and canvas.yview() != (0.0, 1.0)
                    and not isinstance(event.widget, (ttk.Treeview, ttk.Combobox, ttk.Spinbox))):
                canvas.yview_scroll(-int(event.delta / 120), "units")

        root.bind("<MouseWheel>", scroll_body, add="+")
        history = card_content(self.records_tab, "日志（最近 3 天，双击查看详情）",
                               fill="both", expand=True, pady=10)
        self.history_panel = history.master
        history_search = ttk.Frame(history)
        history_search.pack(fill="x", pady=(0, 8))
        ttk.Label(history_search, text="股票搜索").pack(side="left")
        self.history_search_var = tk.StringVar()
        self.history_search_entry = input_entry(history_search, textvariable=self.history_search_var, width=185)
        self.history_search_entry.pack(side="left", padx=8)
        self.history_search_entry.bind("<Return>", lambda _: self.apply_history_stock_filter())
        self.history_search_entry.bind("<Escape>", lambda _: self.clear_history_stock_filter())
        self.history_search_button = primary_button(history_search, "搜索", self.apply_history_stock_filter, width=72, height=34)
        self.history_search_button.pack(side="left")
        self.history_search_clear = secondary_button(history_search, "清空", self.clear_history_stock_filter, width=72, height=34)
        self.history_search_clear.pack(side="left", padx=6)
        ttk.Label(history_search, text="代码 / 名称 / 首字母", foreground=colors.MUTED).pack(side="left", padx=6)
        self.history_filters = DesktopCollapsible(history, collapsed_text="信号类型筛选",
                                                  expanded_text="信号类型筛选", button_height=28)
        self.history_filters.button.configure(text_color=colors.TEXT)
        self.history_filters.pack(fill="x", pady=(0, 8))
        filter_header = ttk.Frame(self.history_filters.body, padding=(6, 0))
        filter_header.pack(fill="x")
        self.history_filter_canvas, filter_body = self.build_scroll_page(
            self.history_filters.body, height=102, padding=(6, 3))
        ttk.Label(filter_header, text="勾选后在日志中显示", foreground=colors.MUTED).pack(side="left")
        self.history_all_var = tk.IntVar(value=0)
        self.history_all_check = self.checkbox(filter_header, "全选", self.history_all_var, self.toggle_all_history)
        self.history_all_check.configure(tristatevalue=-1)
        self.history_all_check.pack(side="left", padx=12)
        self.history_filter_choices = ttk.Frame(filter_body)
        self.history_filter_choices.pack(fill="x")
        self.configure_check_grid(self.history_filter_choices)
        self.history_filter_vars, self.history_filter_checks = {}, {}
        for label in dict.fromkeys([*self.signal_labels().values(), "运行", *self.config["history_hidden_types"], *self.history_store.signal_types()]):
            self.add_history_filter(label)
        self.history_more = secondary_button(history, "加载更早记录", self.load_more_history, width=118, height=34)
        self.history_more.pack(side="bottom", anchor="e", pady=(6, 0))
        self.history = BorderedTreeview(history, columns=("time", "stock", "signal", "detail"), show="headings", height=5)
        for key, title, width in (("time", "时间", 227), ("stock", "股票", 213), ("signal", "信号", 165), ("detail", "内容", 555)):
            self.history.heading(key, text=title)
            self.history.column(key, width=width, minwidth=70, stretch=key == "detail")
        history_scroll = ttk.Scrollbar(history, command=self.history.yview)
        self.history.configure(yscrollcommand=history_scroll.set)
        history_scroll.pack(side="right", fill="y")
        self.history.pack(fill="both", expand=True)
        self.history.bind("<Double-1>", self.show_record)
        self.history.bind("<<BorderedRowDoubleClick>>", self.show_record)
        self.history_search_trace = self.history_search_var.trace_add("write", self.schedule_history_stock_filter)

    def build_scroll_page(self, page, *, height=276, padding=(0, 12), scrollbar_parent=None):
        area = ttk.Frame(page, style="Page.TFrame")
        area.pack(fill="both", expand=True)
        canvas = tk.Canvas(area, highlightthickness=0, bg=colors.BG, height=height)
        if scrollbar_parent is not None:
            margin = round(PAGE_MARGIN * getattr(self.root, "_get_window_scaling", lambda: 1.0)())
            initial_width = max(1, self.initial_size[0] - 2 * margin)
            canvas.configure(width=initial_width)
        scrollbar = ttk.Scrollbar(scrollbar_parent or area, orient="vertical", command=canvas.yview)
        if scrollbar_parent is None:
            scrollbar.pack(side="right", fill="y")
            canvas.configure(yscrollcommand=scrollbar.set)
        else:
            def update_scrollbar(first, last):
                scrollbar.set(first, last)
                if not canvas.winfo_viewable():
                    return
                overflow = float(first) > 0 or float(last) < 1
                placed = bool(scrollbar.winfo_manager())
                if overflow and not placed:
                    # Place it in the margin so overflow never changes the cards' width.
                    scrollbar.place(in_=area, relx=1, relheight=1)
                elif not overflow and placed:
                    scrollbar.place_forget()

            canvas.configure(yscrollcommand=update_scrollbar)
            canvas.bind("<Map>", lambda _: update_scrollbar(*canvas.yview()), add="+")
        canvas.pack(side="left", fill="both", expand=True)
        body = ttk.Frame(canvas, padding=padding, style="Page.TFrame")
        # A hidden page must not derive its width from wrapping children.
        window_width = canvas.winfo_reqwidth() if scrollbar_parent is None else initial_width
        window = canvas.create_window((0, 0), window=body, anchor="nw", width=window_width)
        self.fit_scrolling_frame(canvas, window, body)
        return canvas, body

    def build_settings_page(self):
        actions = ttk.Frame(self.settings_tab, padding=(0, 8), style="Page.TFrame")
        actions.pack(side="bottom", fill="x")
        primary_button(actions, "保存设置", self.save_settings, width=98, height=34).pack(side="left", padx=6)
        secondary_button(actions, "测试弹窗", self.test_popup, width=98, height=34).pack(side="left", padx=6)
        secondary_button(actions, "打开数据目录", self.open_data_dir, width=114, height=34).pack(side="left", padx=6)
        ttk.Label(self.settings_tab, textvariable=self.status_var, foreground=colors.REGULAR,
                  wraplength=1020).pack(side="bottom", fill="x", pady=(4, 0))
        self.settings_canvas, body = self.build_scroll_page(self.settings_tab, scrollbar_parent=self.tabs)
        appearance = kit.Card(body)
        appearance.pack(fill="x", pady=(0, 12))
        kit.Label(appearance, "界面主题", text_color=colors.TEXT).pack(side="left", padx=16, pady=10)
        self.skin_var = tk.StringVar(value=SKIN_LABELS[self.config["ui_skin"]])
        self.skin_select = ThemedOptionMenu(appearance, variable=self.skin_var, width=96,
                                            values=list(SKIN_LABELS.values()), command=self.change_skin)
        self.skin_select.pack(side="left", pady=10)
        tag_settings = card_content(body, "标签设置", pady=(0, 12))
        self.tag_editor = TagEditor(tag_settings, self.config["tags"], DEFAULT_TAGS, self.add_tag, self.remove_tag)
        self.tag_editor.pack(fill="x")
        settings = card_content(body, "提醒设置")
        options = ttk.Frame(settings)
        options.pack(fill="x", pady=(7, 0))
        switches = ttk.Frame(options)
        speech_controls = ttk.Frame(options)
        ttk.Label(switches, text="提醒方式").pack(side="left", padx=(0, 8))
        self.sound_var = tk.BooleanVar(value=self.config["sound"])
        self.native_var = tk.BooleanVar(value=self.config["native"])
        self.sound_check = self.checkbox(switches, "提示音", self.sound_var)
        self.sound_check.pack(side="left", padx=(0, 12))
        self.native_check = self.checkbox(switches, "系统通知", self.native_var)
        self.native_check.pack(side="left", padx=(0, 12))
        self.speech_var = tk.BooleanVar(value=self.config["speech"])
        self.speech_check = self.checkbox(switches, "语音播报", self.speech_var)
        self.speech_check.pack(side="left", padx=(0, 12))
        ttk.Label(speech_controls, text="语音音量").pack(side="left", padx=(0, 5))
        self.speech_volume_var = tk.StringVar(value=f'{self.config["speech_volume"]}%')
        volume = ThemedOptionMenu(speech_controls, variable=self.speech_volume_var, width=98, height=32,
                                  values=[f"{value}%" for value in range(0, 101, 5)],
                                  command=self.apply_speech_settings)
        volume.pack(side="left", padx=(0, 14))
        ttk.Label(speech_controls, text="倍速").pack(side="left", padx=(0, 5))
        self.speech_speed_var = tk.StringVar(value=f'{self.config["speech_speed"]} 倍')
        speed = ThemedOptionMenu(speech_controls, variable=self.speech_speed_var, width=92, height=32,
                                 values=[f"{value} 倍" for value in SPEECH_RATES],
                                 command=self.apply_speech_settings)
        speed.pack(side="left")
        self.place_control_groups(options, switches, speech_controls)
        controls = ttk.Frame(settings)
        controls.pack(fill="x", pady=(10, 5))
        timing = ttk.Frame(controls)
        placement = ttk.Frame(controls)
        self.setting_vars = {}
        for field, label, width in (("interval", "轮询秒", 5), ("cooldown", "同类提醒间隔秒", 6),
                                    ("tolerance", "接近价位阈值 %", 5), ("duration", "弹窗秒", 5)):
            ttk.Label(timing, text=label).pack(side="left", padx=(0, 5))
            var = tk.StringVar(value=str(self.config[field]))
            self.setting_vars[field] = var
            widget = (ttk.Spinbox(timing, textvariable=var, width=width, from_=1, to=3600)
                      if field == "interval" else input_entry(timing, textvariable=var, width=10 * width + 14, height=32))
            widget.pack(side="left", padx=(0, 14))
        ttk.Label(placement, text="弹窗位置").pack(side="left", padx=(0, 5))
        self.popup_position_var = tk.StringVar(value=self.config["popup_position"])
        self.popup_position_select = ThemedOptionMenu(
            placement, variable=self.popup_position_var, width=106, height=32,
            values=POPUP_POSITIONS, command=self.apply_popup_position)
        self.popup_position_select.pack(side="left", padx=(0, 14))
        ttk.Label(placement, text="弹窗显示器").pack(side="left", padx=(0, 5))
        self.popup_monitor_select = ttk.Combobox(placement, width=10, state="readonly",
                                                 postcommand=self.refresh_popup_monitors)
        self.popup_monitor_select.pack(side="left")
        self.popup_monitor_select.bind("<<ComboboxSelected>>", self.apply_popup_monitor)
        self.refresh_popup_monitors()
        self.place_control_groups(controls, timing, placement)
        self.startup_var = tk.BooleanVar(value=False)
        if os.name == "nt":
            try:
                self.startup_var.set(startup_enabled())
            except OSError as error:
                self.startup_errors.append(f"读取开机启动设置失败：{error}")
            self.checkbox(settings, "开机自动启动", self.startup_var, self.apply_startup_setting).pack(
                anchor="w", pady=(5, 0))
        ttk.Label(settings, text="按已完成分钟计算；首次启动不补弹历史。‘压’表示进入阻力附近，默认距离 ≤ 0.3%。",
                  foreground=colors.MUTED).pack(anchor="w", pady=(5, 0))
        ttk.Label(settings, text="日线：按当日不复权 K 线预警，每股每信号每天一次；盘中未收盘，信号可能变化。旧日线不弹窗。",
                  foreground=colors.MUTED).pack(anchor="w")

    @staticmethod
    def place_control_groups(container, left, right):
        left.grid(row=0, column=0, sticky="w")
        right.grid(row=0, column=1, sticky="w")

        def resize(_event):
            if not container.winfo_viewable():
                return
            inline = container.winfo_width() >= left.winfo_reqwidth() + right.winfo_reqwidth()
            row = 0 if inline else 1
            if right.grid_info()["row"] != row:
                right.grid_configure(row=row, column=1 if inline else 0,
                                     columnspan=1 if inline else 2, pady=0 if inline else (6, 0))

        container.bind("<Configure>", resize)
        container.bind("<Map>", resize, add="+")

    def hold_resize(self):
        if self.resize_redraw and self.resize_redraw.dragging():
            self.resize_redraw.pause()
            if self.resize_check is None:
                self.resize_check = self.root.after(16, self.check_resize_end)
            return True
        return False

    def check_resize_end(self):
        self.resize_check = None
        self.fit_pages()

    def fit_pages(self, _event=None):
        size = (self.page_area.winfo_width(), self.page_area.winfo_height())
        if (self.page_size != size or (self.resize_redraw and self.resize_redraw.paused)) and self.hold_resize():
            return
        if size != self.page_size:
            self.tabs.place_configure(width=size[0], height=size[1])
            self.page_size = size
        if self.resize_redraw:
            self.resize_redraw.resume()

    def window_configured(self, event):
        if self.closing or event.widget != self.root:
            return
        state = self.root.state()
        if state == "normal" and self.root.winfo_ismapped() and event.width > 1 and event.height > 1:
            if (event.width, event.height) == self.last_normal_size and not self.window_maximized and self.config["window_size"]:
                return
            self.hold_resize()
            self.last_normal_size = (event.width, event.height)
            self.window_maximized = False
        elif state == "zoomed":
            self.window_maximized = True
        else:
            return
        if self.window_size_timer:
            self.root.after_cancel(self.window_size_timer)
        self.window_size_timer = self.root.after(300, self.save_window_size)

    def save_window_size(self):
        if self.window_size_timer:
            self.root.after_cancel(self.window_size_timer)
            self.window_size_timer = None
        if self.resize_redraw and self.resize_redraw.paused:
            self.window_size_timer = self.root.after(300, self.save_window_size)
            return
        state = self.root.state()
        if state == "normal" and self.root.winfo_ismapped():
            self.last_normal_size = (self.root.winfo_width(), self.root.winfo_height())
            self.window_maximized = False
        elif state == "zoomed":
            self.window_maximized = True
        # 最小化或隐藏时保留普通窗口尺寸，不能记录为 1×1，也不恢复为隐藏状态。
        width, height = self.last_normal_size
        saved = {"width": width, "height": height, "maximized": self.window_maximized}
        if saved != self.config["window_size"]:
            self.config["window_size"] = saved
            self.persist()

    def begin_stock_width_resize(self, event):
        self.stock_width_drag = self.stocks.identify_region(event.x, event.y) == "separator"

    def end_stock_width_resize(self, _):
        if not self.stock_width_drag:
            return
        self.stock_width_drag = False
        if self.stock_width_timer:
            self.root.after_cancel(self.stock_width_timer)
        # Treeview 的类绑定随后才完成拖动，等待它确定最终宽度再保存。
        self.stock_width_timer = self.root.after_idle(self.save_stock_widths)

    def stock_clicked(self, event):
        resizing = self.stock_width_drag
        self.end_stock_width_resize(event)
        if resizing or self.stocks.identify_region(event.x, event.y) != "cell":
            return
        code = self.stocks.identify_row(event.y)
        column = self.stocks.column(self.stocks.identify_column(event.x), "id")
        if column in ("code", "name"):
            self.open_radar(code)

    def stock_double_clicked(self, event):
        if (self.stocks.identify_region(event.x, event.y) == "cell"
                and self.stocks.column(self.stocks.identify_column(event.x), "id") != "tag"):
            self.open_radar(self.stocks.identify_row(event.y))

    def open_radar(self, code):
        if not code or not self.stocks.exists(code):
            return
        try:
            self.radar.open(code)
        except (OSError, ValueError) as error:
            self.radar_error(str(error))

    def radar_error(self, detail):
        self.log("运行", "", "", detail)
        messagebox.showerror("大单雷达", detail, parent=self.root)

    def save_stock_widths(self):
        self.stock_width_timer = None
        widths = {key: int(self.stocks.column(key, "width")) for key, _, _ in STOCK_COLUMNS}
        if widths != self.config["stock_column_widths"]:
            self.config["stock_column_widths"] = normalize_stock_widths(widths)
            self.persist()

    def configure_check_grid(self, parent):
        for column in range(6):
            parent.columnconfigure(column, weight=1, uniform="checks")

        def rewrap(width):
            wrap = max(24, width // 6 - 40)
            for check in parent.winfo_children():
                if int(check.cget("wraplength")) != wrap:
                    check.configure(wraplength=wrap)

        self.on_width_change(parent, rewrap)

    @staticmethod
    def on_width_change(widget, layout):
        width = None
        def resized(_event):
            nonlocal width
            if not widget.winfo_viewable():
                return
            actual_width = widget.winfo_width()
            if actual_width > 1 and actual_width != width:
                width = actual_width
                layout(width)

        widget.bind("<Configure>", resized, add="+")
        widget.bind("<Map>", resized, add="+")

    def fit_scrolling_frame(self, canvas, item, frame):
        self.on_width_change(canvas, lambda width: canvas.itemconfigure(item, width=width))
        def update_region(_event):
            if canvas.winfo_viewable():
                bounds = canvas.bbox(item)
                if bounds and canvas.cget("scrollregion") != " ".join(map(str, bounds)):
                    canvas.configure(scrollregion=bounds)

        frame.bind("<Configure>", update_region, add="+")
        frame.bind("<Map>", update_region, add="+")
        canvas.bind("<Map>", update_region, add="+")

    def checkbox(self, parent, text, variable, command=None):
        return ElementCheckbutton(parent, text=text, variable=variable,
                                  command=command or self.apply_choices)

    def add_tag(self, tag):
        if tag in self.config["tags"]:
            self.status_var.set(f"标签「{tag}」已存在。")
            return
        if self.save_updates(tags=[*self.config["tags"], tag]):
            self.refresh_tag_selectors()
            self.status_var.set(f"已添加标签「{tag}」。")

    def remove_tag(self, tag):
        previous = self.config
        if tag in DEFAULT_TAGS or tag not in previous["tags"]:
            return
        tags = [item for item in previous["tags"] if item != tag]
        stocks = [{**stock, "tag": DEFAULT_TAG} if stock.get("tag") == tag else stock
                  for stock in previous["stocks"]]
        signal_tags = {}
        for key, value in previous["signal_tags"].items():
            selected = [item for item in normalize_signal_tag_values(value, tags + [tag]) if item != tag]
            if selected != [DEFAULT_TAG]:
                signal_tags[key] = compact_signal_tag_values(selected)
        if not self.save_updates(tags=tags, stocks=stocks, signal_tags=signal_tags):
            return
        refresh = self.watchlist_changed(previous["stocks"])
        self.refresh_tag_selectors()
        if not self.signals_changed(previous) and self.running and refresh:
            self.poll(only=refresh)
        self.status_var.set(f"已删除标签「{tag}」，使用该标签的股票和信号已改为「{DEFAULT_TAG}」。")

    def refresh_tag_selectors(self):
        tags = self.config["tags"]
        self.tag_editor.set_tags(tags)
        self.stocks.set_tag_options(tags)
        self.restore_signal_tags()

    def restore_signal_tags(self):
        for key, variable in self.signal_tag_vars.items():
            values = normalize_signal_tag_values(self.config["signal_tags"].get(key), self.config["tags"])
            if key in MULTI_TAG_SIGNALS and key not in self.config["signal_tags"]:
                values = [DEFAULT_TAG, BOARD_TAG]
            variable.set(signal_tag_text(values))
        self.signal_table.options = tuple(self.config["tags"])
        self.signal_table.redraw()

    def signal_labels(self):
        return {**SIGNALS, **{key: label if key in BOARD_SIGNALS else f"{label}（{formula.name}）"
                              for formula in self.imports for key, label in formula.labels.items()}}

    def display_signal(self, label, event=None):
        aliases = self.config["signal_aliases"]
        key = event.get("signal") if event else next(
            (key for key, original in self.signal_labels().items() if original == label), None)
        return aliases.get(key, BUILTIN_ORIGINAL_SIGNAL_NAMES.get(key, label))

    def edit_signal_alias(self, key):
        aliases = self.config["signal_aliases"]
        value = messagebox.askstring("信号别名", "输入别名，留空恢复原名。",
                                       initialvalue=aliases.get(key, ""), parent=self.root)
        if value is None:
            return
        updated = {**aliases}
        if value.strip():
            updated[key] = value.strip()
        else:
            updated.pop(key, None)
        if not self.save_updates(signal_aliases=updated):
            return
        self.signal_table.rows[key].alias = updated.get(key, "—")
        self.signal_table.redraw()
        for label, check in self.history_filter_checks.items():
            check.configure(text=self.display_signal(label))
        self.apply_history_stock_filter()

    def imported_signal_source(self, key):
        return next(formula.name for formula in self.imports if key in formula.labels)

    def build_signal_table(self):
        toolbar = ttk.Frame(self.signals_tab, padding=(0, 8), style="Page.TFrame")
        toolbar.pack(fill="x")
        self.signal_all_var = tk.IntVar(value=0)
        self.signal_all_check = self.checkbox(toolbar, "全选", self.signal_all_var, self.toggle_all_signals)
        self.signal_all_check.configure(tristatevalue=-1)
        self.signal_all_check.pack(side="left")
        imports = ttk.Frame(toolbar, style="Page.TFrame")
        imports.pack(side="right")
        for label, period in (("导入日线", "daily"), ("导入分时", "minute")):
            secondary_button(imports, label, lambda period=period: self.import_signal_file(period), width=90, height=34).pack(
                side="left", padx=(6, 0))
        self.board_import_button = secondary_button(imports, "导入抓板信号", self.import_board_signals, width=114, height=34)
        self.board_import_button.pack(side="left", padx=(6, 0))
        area = card_content(self.signals_tab, "", fill="both", expand=True, pady=(0, 10))
        self.signal_table = SignalTable(area, self.toggle_signal, self.choose_signal_tag,
                                        self.edit_signal_alias, self.delete_imported_signal)
        scrollbar = ttk.Scrollbar(area, orient="vertical", command=self.signal_table.yview)
        scrollbar.pack(side="right", fill="y")
        horizontal = ttk.Scrollbar(area, orient="horizontal", command=self.signal_table.xview)
        horizontal.pack(side="bottom", fill="x")
        self.signal_table.pack(side="left", fill="both", expand=True)

        def sync_scroll(bar, first, last):
            bar.set(first, last)
            self.signal_table.close_tag_on_scroll()

        self.signal_table.configure(yscrollcommand=lambda *args: sync_scroll(scrollbar, *args),
                                    xscrollcommand=lambda *args: sync_scroll(horizontal, *args))
        self.refresh_signal_table()

    def refresh_signal_table(self):
        rows = {}
        self.signal_vars, self.signal_tag_vars = {}, {}
        source_names = {"accumulate": "●吸筹", "dealer": "●庄", "institution": "●机构",
                        "moneybag": "钱袋子", "golden_main_entry": "主力进场★", "golden_high_sell": "高卖Q"}
        imported = {key: (formula, label) for formula in self.imports for key, label in formula.labels.items()}
        enabled = set(self.config["signals"])
        for key, label in self.signal_labels().items():
            period, source = "分时", self.formula_paths[0].name
            if key in DAILY_SIGNALS:
                period, source = "日线", self.daily_paths[0].name
            elif key == "moneybag":
                source = self.formula_paths[min(1, len(self.formula_paths) - 1)].name
            if key in imported:
                formula, label = imported[key]
                period, source = ("日线" if formula.period == "daily" else "分时"), formula.name
            original = source_names.get(key, BUILTIN_ORIGINAL_SIGNAL_NAMES.get(key, label))
            if key in DAILY_SIGNALS:
                original = original.removesuffix("（日线）")
            rows[key] = SignalRow(original, self.config["signal_aliases"].get(key, "—"), period, source, key in imported)
            self.signal_vars[key] = tk.BooleanVar(master=self.root, value=key in enabled)
            selected = normalize_signal_tag_values(self.config["signal_tags"].get(key), self.config["tags"])
            if key in MULTI_TAG_SIGNALS and key not in self.config["signal_tags"]:
                selected = [DEFAULT_TAG, BOARD_TAG]
            self.signal_tag_vars[key] = tk.StringVar(master=self.root, value=signal_tag_text(selected))
        self.signal_table.set_rows(rows, self.signal_vars, self.signal_tag_vars, tuple(self.config["tags"]))
        self.sync_select_all(self.signal_all_var, self.signal_vars)

    def toggle_signal(self, key):
        variable = self.signal_vars[key]
        variable.set(not variable.get())
        self.apply_choices()

    def choose_signal_tag(self, key, tag):
        values = tag if isinstance(tag, list) else [tag]
        self.signal_tag_vars[key].set(signal_tag_text(values))
        self.apply_choices()

    def update_imported_signals(self, entries, imports, enabled, *, assigned_tags=None):
        previous = self.config
        labels = set(SIGNALS).union(*(item.labels for item in imports))
        signal_tags = {key: value for key, value in previous["signal_tags"].items() if key in labels}
        signal_tags.update({key: compact_signal_tag_values(value if isinstance(value, list) else [value])
                            for key, value in (assigned_tags or {}).items()})
        if not self.save_updates(imported_formulas=entries, signals=enabled, signal_tags=signal_tags):
            return False
        self.imports = imports
        self.signals_changed(previous)
        self.refresh_signal_table()
        for label in self.signal_labels().values():
            self.add_history_filter(label)
        self.sync_select_all(self.history_all_var, self.history_filter_vars)
        return True

    def import_board_signals(self):
        entries = list(self.config["imported_formulas"])
        imports = list(self.imports)
        index = next((i for i, entry in enumerate(entries) if entry.get("preset") == "board"), len(entries))
        existing = imports[index].labels if index < len(imports) else {}
        missing = [key for key in BOARD_SIGNALS if key not in existing]
        assigned_tags = dict.fromkeys(BOARD_SIGNALS, [BOARD_TAG])
        if not missing and all(normalize_signal_tag_values(self.config["signal_tags"].get(key), self.config["tags"]) == [BOARD_TAG]
                               for key in assigned_tags):
            self.status_var.set(f"抓板信号已全部导入，标签为「{BOARD_TAG}」。")
            return
        if missing:
            try:
                formula = ImportedBoardFormula()
            except (OSError, ValueError) as error:
                messagebox.showerror("导入失败", str(error), parent=self.root)
                return
            entries[index:index+1] = [{"preset": "board"}]
            imports[index:index+1] = [formula]
        enabled = [*self.config["signals"], *missing]
        if self.update_imported_signals(entries, tuple(imports), enabled, assigned_tags=assigned_tags):
            message = f"已导入并启用 {len(missing)} 项抓板信号。" if missing else ""
            self.status_var.set(f"{message}抓板信号的标签已设为「{BOARD_TAG}」。")

    def import_signal_file(self, period):
        selected = filedialog.askopenfilename(parent=self.root, title="导入通达信公式",
                                              filetypes=[("TXT 公式", "*.txt")])
        if not selected:
            return
        path = Path(selected)
        if path.suffix.casefold() != ".txt":
            messagebox.showerror("文件格式错误", "请选择后缀为 .txt 的公式文件。", parent=self.root)
            return
        try:
            entry = {"name": path.name, "period": period,
                     "text": read_text(path)}
            formula = ImportedFormula(**entry)
        except (OSError, ValueError, RecursionError, OverflowError) as error:
            messagebox.showerror("导入失败", str(error), parent=self.root)
            return
        if not formula.labels:
            messagebox.showerror("导入失败", "未识别到可计算的信号。\n" +
                                 "\n".join(f"{label}：{error}" for label, error in formula.errors.items()),
                                 parent=self.root)
            return
        if any(item.digest == formula.digest for item in self.imports):
            messagebox.showinfo("已导入", "此公式已导入。", parent=self.root)
            return
        if self.update_imported_signals([*self.config["imported_formulas"], entry], (*self.imports, formula),
                                        [*self.config["signals"], *formula.labels]):
            messagebox.showinfo("导入完成", f"已启用 {len(formula.labels)} 项信号。" +
                                ("\n未导入：\n" + "\n".join(f"{label}：{error}"
                                 for label, error in formula.errors.items()) if formula.errors else ""),
                                parent=self.root)

    def delete_imported_signal(self, key):
        entries = list(self.config["imported_formulas"])
        for index, formula in enumerate(self.imports):
            if key in formula.labels:
                entry = entries[index]
                if len(formula.labels) == 1:
                    del entries[index]
                else:
                    entries[index] = {**entry, "removed": [*entry.get("removed", ()), key]}
                self.update_imported_signals(entries, compile_imports(entries),
                                             [enabled for enabled in self.config["signals"] if enabled != key])
                return

    def signal_choices(self):
        signal_tags = {}
        for key, variable in self.signal_tag_vars.items():
            values = normalize_signal_tag_values(variable.get().split("、"), self.config["tags"])
            if values != [DEFAULT_TAG]:
                signal_tags[key] = compact_signal_tag_values(values)
        return {"signals": [key for key, var in self.signal_vars.items() if var.get()],
                "signal_tags": signal_tags,
                "sound": self.sound_var.get(), "native": self.native_var.get(), "speech": self.speech_var.get()}

    def apply_choices(self):
        self.signal_table.redraw()
        self.sync_select_all(self.signal_all_var, self.signal_vars)
        previous = self.config
        if self.save_updates(**self.signal_choices()):
            self.signals_changed(previous)
            self.status_var.set("信号和提醒设置已保存。")
        else:
            for key, var in self.signal_vars.items():
                var.set(key in previous["signals"])
            self.restore_signal_tags()
            self.sync_select_all(self.signal_all_var, self.signal_vars)
            for key, var in (("sound", self.sound_var), ("native", self.native_var), ("speech", self.speech_var)):
                var.set(self.config[key])

    def signals_changed(self, previous):
        enabled = set(self.config["signals"])
        tags, old_tags = self.config["signal_tags"], previous["signal_tags"]
        reclassified = {key for key in enabled
                        if normalize_signal_tag_values(tags.get(key), self.config["tags"])
                        != normalize_signal_tag_values(old_tags.get(key), self.config["tags"])}
        changed = enabled.symmetric_difference(previous["signals"]) | reclassified
        if not changed:
            return False
        self.generation += 1
        for key in changed:
            if key in enabled:
                self.signal_since[key] = self.generation
            else:
                self.signal_since.pop(key, None)
        self.pending_popup_events = deque(e for e in self.pending_popup_events if e["signal"] not in changed)
        self.poll_cancel.set()
        if self.running:
            self.poll()
        return True

    def apply_startup_setting(self):
        enabled = self.startup_var.get()
        try:
            set_startup_enabled(enabled)
        except OSError as error:
            self.startup_var.set(not enabled)
            messagebox.showerror("开机启动设置失败", str(error), parent=self.root)
            return
        self.status_var.set("已开启开机自动启动。" if enabled else "已关闭开机自动启动。")

    def apply_speech_settings(self, _event):
        self.config.update(speech_volume=int(self.speech_volume_var.get().removesuffix("%")),
                           speech_speed=self.speech_speed_var.get().removesuffix(" 倍"))
        if self.persist():
            self.status_var.set("语音音量和倍速已保存并生效。")

    def apply_popup_position(self, position):
        if self.save_updates(popup_position=position):
            self.status_var.set("弹窗位置已保存并生效。")
        else:
            self.popup_position_var.set(self.config["popup_position"])

    def refresh_popup_monitors(self):
        selected = self.config["popup_monitor"]
        choices = {"主显示器": ""}
        for monitor in sorted(display_monitors(), key=lambda item: item.device):
            if not monitor.primary or monitor.device == selected:
                choices[monitor.label] = monitor.device
        self.popup_monitor_choices = choices
        self.popup_monitor_select.configure(values=tuple(choices))
        label = next((label for label, device in choices.items() if device == selected), "主显示器")
        self.popup_monitor_select.set(label)

    def apply_popup_monitor(self, _event):
        label = self.popup_monitor_select.get()
        if self.save_updates(popup_monitor=self.popup_monitor_choices[label]):
            self.status_var.set(f"弹窗显示器已设为{label}。")
        else:
            self.refresh_popup_monitors()

    def change_skin(self, label):
        skin = next(value for value, name in SKIN_LABELS.items() if name == label)
        previous = self.config["ui_skin"]
        if skin == previous:
            return
        if not self.save_updates(ui_skin=skin):
            self.skin_var.set(SKIN_LABELS[previous])
            return
        self.stocks.close_tag_dropdowns()
        self.signal_table.close_tag_dropdown()
        old_quote_colors = colors.DANGER, colors.SUCCESS
        apply_theme(self.root, STOCK_ROW_HEIGHT, skin)
        for popup in self.popups:
            if popup.winfo_ismapped():
                kit.set_titlebar_dark(popup, skin == "dark")
        self.stocks.refresh_palette(old_quote_colors)
        self.signal_table.refresh_palette()
        self.status_var.set(f"已切换为{label}主题。")

    @staticmethod
    def sync_select_all(variable, choices):
        selected = sum(bool(value.get()) for value in choices.values())
        variable.set(1 if choices and selected == len(choices) else -1 if selected else 0)

    def toggle_all_signals(self):
        selected = self.signal_all_var.get() == 1
        for variable in self.signal_vars.values():
            variable.set(selected)
        self.apply_choices()

    def toggle_all_history(self):
        selected = self.history_all_var.get() == 1
        for variable in self.history_filter_vars.values():
            variable.set(selected)
        self.apply_history_filter()

    def schedule_stock_table(self, _event=None):
        if self.stock_table_show_timer is None and not self.stocks.winfo_manager():
            # 先让 Tk 绘制页签和设置控件，再安排表格映射。
            self.stock_table_show_timer = self.root.after_idle(self.queue_stock_table)

    def queue_stock_table(self):
        self.stock_table_show_timer = self.root.after(1, self.show_stock_table)

    def show_stock_table(self):
        self.stock_table_show_timer = None
        if self.closing or not self.watch_tab.winfo_ismapped():
            return
        if not self.stock_rows_ready:
            self.refresh_stocks()
        self.stocks.pack(fill="both", expand=True)

    def hide_stock_table(self, _event=None):
        self.stocks.close_tag_dropdowns()
        if self.stock_table_show_timer is not None:
            self.root.after_cancel(self.stock_table_show_timer)
            self.stock_table_show_timer = None
        self.stocks.pack_forget()

    def refresh_stocks(self, *, changed_only=False):
        self.stock_rows_ready = True
        previous = self.stock_by_code
        self.stock_by_code = {stock["code"]: stock for stock in self.config["stocks"]}
        rows = set(self.stocks.get_children())
        removed = rows - self.stock_by_code.keys()
        if removed:
            self.stocks.delete(*removed)
        for index, stock in enumerate(self.config["stocks"]):
            code = stock["code"]
            enabled = stock.get("enabled", True)
            tag = stock.get("tag", DEFAULT_TAG)
            daily = self.daily_status.get(code, "等待日线刷新") if enabled else "该股票已暂停"
            if code in rows and changed_only:
                old = previous[code]
                if tag != old.get("tag", DEFAULT_TAG):
                    self.stocks.set(code, "tag", tag)
                    self.stocks.set(code, "daily", daily)
                if stock["name"] != old["name"]:
                    cached = self.snapshots.get(code)
                    self.stocks.set(code, "name", stock["name"] or (cached[0].name if cached else "等待行情识别"))
                if enabled != old.get("enabled", True):
                    self.stocks.set(code, "enabled", "启用" if enabled else "暂停")
                    self.stocks.set(code, "status", "等待刷新" if enabled else "该股票已暂停")
                    self.stocks.set(code, "daily", daily)
                continue
            values = (tag, code, stock["name"] or "等待行情识别", "", "启用" if enabled else "暂停",
                      "—", "—", "—", "—", "—", "—", "等待刷新" if enabled else "该股票已暂停", daily)
            if code in rows:
                self.stocks.item(code, values=values)
            else:
                self.stocks.insert("", index, iid=code, values=values)
            if code in self.snapshots:
                self.render_snapshot(*self.snapshots[code])
        self.stocks.repaint_codes()

    def persist(self, settings=None):
        try:
            atomic_json(self.config_path, self.config if settings is None else settings)
            if self.stock_names_save_timer is not None:
                self.root.after_cancel(self.stock_names_save_timer)
                self.stock_names_save_timer = None
            return True
        except OSError as error:
            messagebox.showerror("设置未保存", str(error), parent=self.root)
            return False

    def save_discovered_stock_names(self):
        self.stock_names_save_timer = None
        self.persist()

    def save_updates(self, **updates):
        settings = {**self.config, **updates}
        if not self.persist(settings):
            return False
        self.config = settings
        return True

    def change_stock_tag(self, code, tag):
        if tag not in self.config["tags"] or code not in self.stock_by_code:
            return False
        if self.stock_by_code[code].get("tag", DEFAULT_TAG) == tag:
            return True
        return self.save_watchlist([{**stock, "tag": tag} if stock["code"] == code else stock
                                    for stock in self.config["stocks"]])

    def save_watchlist(self, stocks, **updates):
        previous = self.config["stocks"]
        if not self.save_updates(stocks=stocks, **updates):
            return False
        refresh = self.watchlist_changed(previous)
        if self.running and refresh:
            self.poll(only=refresh)
        return True

    def watchlist_changed(self, previous_stocks):
        previous = {s["code"] for s in previous_stocks if s.get("enabled", True)}
        stocks = self.config["stocks"]
        enabled = {s["code"] for s in stocks if s.get("enabled", True)}
        changed = previous ^ enabled
        reclassified = {s["code"] for s in stocks if s["code"] in previous and s["code"] in enabled
                        and s.get("tag", DEFAULT_TAG) != self.stock_by_code[s["code"]].get("tag", DEFAULT_TAG)}
        changed |= reclassified
        if changed:
            self.generation += 1
            for code in changed:
                self.daily_status.pop(code, None)
                batch = self.pending_quotes.get(code)
                if batch:
                    batch.cancelled = True
                if code in enabled:
                    self.stock_since[code] = self.generation
                else:
                    self.stock_since.pop(code, None)
            removed = previous - enabled
            self.gate.baselines.difference_update({key for key in self.gate.baselines
                                                   if key.split(":")[-2] in removed})
            self.pending_popup_events = deque(e for e in self.pending_popup_events if e["code"] not in changed)
        present = {s["code"] for s in stocks}
        for cache in (self.snapshots, self.daily_status):
            for code in cache.keys() - present:
                del cache[code]
        self.refresh_stocks(changed_only=True)
        return changed & enabled

    def search_context(self):
        return "public", ""

    def clear_picked_name(self):
        if self.picked_name and self.name_var.get() == self.picked_name:
            self.name_var.set("")
        self.picked_name = ""

    def pick_stock(self, stock):
        if not self.name_var.get().strip() or self.name_var.get() == self.picked_name:
            self.name_var.set(stock.name)
        self.picked_name = stock.name

    def add_stock(self):
        try:
            code = normalize_code(self.code_var.get())
            if any(s["code"] == code for s in self.config["stocks"]):
                raise ValueError("该股票已经在盯盘列表中")
        except ValueError as error:
            messagebox.showerror("无法添加", str(error), parent=self.root)
            return
        stock = {"code": code, "name": self.name_var.get().strip(), "enabled": True}
        if not self.save_watchlist([*self.config["stocks"], stock]):
            return
        self.code_var.set("")
        self.name_var.set("")
        self.picked_name = ""
        self.status_var.set(f"已添加 {code}。")

    def choose_tdx_watchlist_root(self):
        directory = filedialog.askdirectory(title="选择通达信根目录", parent=self.root, mustexist=True)
        if not directory:
            return None
        root = Path(directory)
        if not (root / WATCHLIST).is_file():
            messagebox.showerror("目录无效", f"所选目录下未找到 {WATCHLIST}。", parent=self.root)
            return None
        return root

    def configure_tdx_watchlist(self):
        root = self.choose_tdx_watchlist_root()
        if root is None:
            return
        if self.save_updates(tdx_watchlist_root=str(root)):
            self.status_var.set(f"通达信目录已保存：{root}")

    def import_tdx_watchlist(self):
        configured = self.config["tdx_watchlist_root"]
        root = Path(configured) if configured else None
        if root is None or not (root / WATCHLIST).is_file():
            root = detect_watchlist_root()
        if root is None:
            self.status_var.set("未自动找到通达信自选，请选择通达信根目录。")
            root = self.choose_tdx_watchlist_root()
            if root is None:
                return
        try:
            codes, invalid = read_watchlist(root)
        except (OSError, ValueError) as error:
            messagebox.showerror("导入失败", str(error), parent=self.root)
            return
        existing = {stock["code"] for stock in self.config["stocks"]}
        added = [{"code": code, "name": "", "enabled": True} for code in codes if code not in existing]
        if not self.save_watchlist(self.config["stocks"] + added, tdx_watchlist_root=str(root)):
            return
        self.status_var.set(f"通达信自选导入完成，新增 {len(added)} 只，已存在 {len(codes) - len(added)} 只，"
                            f"跳过无效或不支持的记录 {invalid} 条。")

    def edit_stock(self):
        selected = self.stocks.selection()
        if not selected:
            return
        stock = next(s for s in self.config["stocks"] if s["code"] == selected[0])
        window = tk.Toplevel(self.root)
        window.title("编辑盯盘股票")
        window.configure(bg=colors.SURFACE)
        window.transient(self.root)
        window.resizable(False, False)
        frame = ttk.Frame(window, padding=20)
        frame.pack()
        code, name = tk.StringVar(value=stock["code"]), tk.StringVar(value=stock["name"])
        ttk.Label(frame, text="代码 / 首字母").grid(row=0, column=0, padx=8, pady=8)
        previous_name = [stock["name"]]

        def clear_name():
            if previous_name[0] and name.get() == previous_name[0]:
                name.set("")
            previous_name[0] = ""

        def choose_stock(selected):
            if not name.get().strip() or name.get() == previous_name[0]:
                name.set(selected.name)
            previous_name[0] = selected.name

        picker = StockPicker(frame, code, self.stock_search, self.search_context, choose_stock, on_change=clear_name)
        picker.grid(row=0, column=1, pady=8)
        ttk.Label(frame, text="备注名称").grid(row=1, column=0, padx=8, pady=8)
        ttk.Entry(frame, textvariable=name, width=25).grid(row=1, column=1, pady=8)

        def save():
            try:
                new_code = normalize_code(code.get())
                if any(s is not stock and s["code"] == new_code for s in self.config["stocks"]):
                    raise ValueError("股票已经存在")
            except ValueError as error:
                messagebox.showerror("无法保存", str(error), parent=window)
                return
            updated = {**stock, "code": new_code, "name": name.get().strip()}
            if not self.save_watchlist([updated if s is stock else s for s in self.config["stocks"]]):
                return
            self.stocks.selection_set(new_code)
            window.destroy()

        ttk.Button(frame, text="保存", style="Accent.TButton", command=save).grid(row=2, column=1, sticky="e", pady=8)
        picker.on_submit = save
        window.tk.call("tk::PlaceWindow", window, "widget", self.root)
        window.grab_set()

    def remove_stock(self):
        selected = set(self.stocks.selection())
        if not selected:
            return
        self.save_watchlist([s for s in self.config["stocks"] if s["code"] not in selected])

    def toggle_stock(self):
        selected = set(self.stocks.selection())
        if selected:
            self.save_watchlist([{**s, "enabled": not s.get("enabled", True)} if s["code"] in selected else s
                                 for s in self.config["stocks"]])

    def load_formula(self):
        try:
            stamp = self.current_formula_stamp()
            if self.formula is not None and stamp == self.formula_stamp:
                return True
            formula = Formula(*self.formula_paths)
            daily_formula = DailyFormula(*self.daily_paths)
            self.formula = formula
            self.daily_formula = daily_formula
            self.formula_stamp = stamp
            self.formula_status_label.pack_forget()
            ready = [label for key, label in DAILY_SIGNALS.items() if key not in daily_formula.unavailable]
            self.formula_status.set("已就绪：吸筹、分时低吸、机构、分时买入、支撑 / 阻力、" + "、".join(ready))
            if daily_formula.uses_zxnh_approximation:
                self.formula_status.set(self.formula_status.get() + f"；低买使用 {ZXNH_PERIOD} 日直线拟合近似")
            if daily_formula.unavailable:
                warnings = "；".join(f"{DAILY_SIGNALS[key]}暂停：{error}" for key, error in daily_formula.unavailable.items())
                self.formula_status.set(self.formula_status.get() + "；" + warnings)
                self.formula_status_label.configure(text=warnings)
                self.formula_status_label.pack(anchor="w", pady=(6, 10))
            return True
        except (OSError, ValueError, RecursionError, OverflowError) as error:
            self.formula = None
            self.daily_formula = None
            self.formula_status.set(f"公式不可用：{error}")
            self.formula_status_label.configure(text=self.formula_status.get())
            self.formula_status_label.pack(anchor="w", pady=(6, 10))
            self.log("公式错误", "", "", str(error))
            return False

    def current_formula_stamp(self):
        return tuple((str(path), path.stat().st_mtime_ns, path.stat().st_size)
                     for path in self.formula_paths + self.daily_paths)

    def read_settings(self):
        updates = self.signal_choices()
        try:
            for field, var in self.setting_vars.items():
                updates[field] = float(var.get()) if field == "tolerance" else int(var.get())
            self.validate_config({**self.config, **updates})
        except (ValueError, TypeError, KeyError, OSError) as error:
            messagebox.showerror("设置有误", str(error) + "\n请检查数值设置。\n轮询：1–3600 秒；间隔：0–86400 秒；阈值：0.01–10%；弹窗：3–120 秒。", parent=self.root)
            return False
        previous = self.config
        old_stamp = self.formula_stamp
        if not self.load_formula():
            messagebox.showerror("公式不可用", self.formula_status.get(), parent=self.root)
            return False
        if not self.save_updates(**updates):
            return False
        if self.formula_stamp != old_stamp or any(updates[k] != previous[k] for k in ("cooldown", "tolerance")):
            self.poll_cancel.set()
        self.signals_changed(previous)
        self.signal_table.redraw()
        return True

    def save_settings(self):
        if self.read_settings():
            if self.running:
                self.poll()
            self.status_var.set("设置已保存并生效。")

    def cancel_auto_start(self):
        if self.auto_start_timer:
            self.root.after_cancel(self.auto_start_timer)
            self.auto_start_timer = None

    def start_automatically(self):
        self.auto_start_timer = None
        if self.closing or self.running:
            return
        if not any(s.get("enabled", True) for s in self.config["stocks"]):
            self.status_var.set("请先添加并启用至少一只股票，再点击“开始盯盘”。")
            return
        self.start()

    def toggle_monitoring(self):
        if self.running:
            self.stop()
        else:
            self.start()

    def start(self):
        self.cancel_auto_start()
        if not self.read_settings():
            return
        if not any(s.get("enabled", True) for s in self.config["stocks"]):
            self.status_var.set("请先添加并启用至少一只股票。")
            return
        if not self.running:
            self.gate.baselines.clear()
            self.poll_cancel.set()
        self.running = True
        self.run_label.configure(text="● 正在盯盘", text_color=colors.SUCCESS)
        self.start_button.configure(text="停止盯盘", fg_color=tokens.COLOR_DANGER_SOFT, text_color=colors.DANGER,
                                    hover_color=tokens.COLOR_DANGER_SOFT_HOVER, state="normal")
        self.status_var.set("正在获取行情；分时首次建立基线，日线检查当日信号。")
        self.log("运行", "", "", "已开始盯盘：公开行情，多线程获取")
        # 启动先获取一轮，后续定时轮询再按休市时段暂停。
        self.poll(manual=True)

    def stop(self):
        self.cancel_auto_start()
        self.running = False
        self.pending_popup_events.clear()
        self.poll_cancel.set()
        self.generation += 1
        self.session_since = self.generation
        for batch in self.pending_quotes.values():
            batch.retry_manual = None
        if self.timer:
            self.root.after_cancel(self.timer)
            self.timer = None
        self.run_label.configure(text="● 已停止", text_color=colors.WARNING)
        self.start_button.configure(text="开始盯盘", fg_color=colors.PRIMARY, text_color=tokens.COLOR_ACCENT_TEXT,
                                    hover_color=tokens.COLOR_ACCENT_HOVER, state="normal")
        self.status_var.set("已停止盯盘。")
        self.log("运行", "", "", "已停止盯盘")

    def refresh_once(self):
        if self.read_settings():
            self.poll(manual=True)

    @property
    def busy(self):
        return bool(self.pending_quotes or self.pending_history)

    def poll(self, manual=False, only=None):
        if self.closing:
            return
        if only is None and self.timer:
            self.root.after_cancel(self.timer)
            self.timer = None
        if not self.running and not manual:
            return
        if not manual:
            now = china_now()
            resume = next_poll_open(now)
            if resume is not None:
                if only is not None:
                    return
                delay = math.ceil((resume - now).total_seconds() * 1000)
                self.timer = self.root.after(delay, self.poll)
                self.status_var.set(f"自动轮询已暂停，将于北京时间 {resume:%m-%d %H:%M} 恢复。")
                return
        try:
            stamp = self.current_formula_stamp()
            if stamp != self.formula_stamp:
                if not self.load_formula():
                    self.stop()
                    self.status_var.set("公式文件已变更且无法解析，盯盘已停止；请修正后重新开始。")
                    return
                self.generation += 1
                self.poll_cancel.set()
                self.gate.baselines.clear()
                self.log("公式", "", "", "已重载公式，重新建立信号基线")
        except OSError as error:
            self.stop()
            self.status_var.set(f"公式文件读取失败：{error}")
            return
        groups = {}
        for stock in self.config["stocks"]:
            code = stock["code"]
            if stock.get("enabled", True) and (only is None or code in only):
                groups.setdefault(stock.get("tag", DEFAULT_TAG), []).append(code)
        if not groups:
            if only is not None:
                return
            self.status_var.set("没有启用的股票。")
            if self.running:
                self.timer = self.root.after(self.config["interval"] * 1000, self.poll)
            return
        if self.running and only is None:
            self.timer = self.root.after(self.config["interval"] * 1000, self.poll)
        if self.poll_cancel.is_set():
            self.poll_cancel = threading.Event()
        enabled_by_tag = {}
        signal_tags = self.config["signal_tags"]
        for key in self.config["signals"]:
            selected = normalize_signal_tag_values(signal_tags.get(key), self.config["tags"])
            if key in MULTI_TAG_SIGNALS and key not in signal_tags:
                selected = [DEFAULT_TAG, BOARD_TAG]
            for tag in selected:
                enabled_by_tag.setdefault(tag, set()).add(key)
        for tag, codes in groups.items():
            self.poll_group(codes, manual, frozenset(enabled_by_tag.get(tag, ())))

    def poll_group(self, codes, manual, enabled):
        generation, formula, tolerance = self.generation, self.formula, self.config["tolerance"]
        daily_formula = self.daily_formula
        need_daily_amount = bool(GOLDEN_AMOUNT_SIGNALS.intersection(enabled) - daily_formula.unavailable.keys())
        imports = tuple(item for item in self.imports if enabled & item.labels.keys())
        imported_daily = any(item.period == "daily" for item in imports)
        daily_options = {"include_amount": True} if need_daily_amount or imported_daily else {}
        check_daily = imported_daily or bool(enabled & DAILY_SIGNALS.keys())
        if not check_daily:
            for code in codes:
                self.set_daily_status(code, "无适用的日线提醒")
        allow_alerts = self.running
        messages = self.messages
        cooldown = self.config["cooldown"]
        periods = ("minute", "daily") if check_daily else ("minute",)

        def read_one(code, period, cancel):
            try:
                if cancel.is_set() or (not manual and next_poll_open(china_now()) is not None):
                    return
                if period == "daily":
                    snapshot = self.market.get(code, **daily_options)
                else:
                    snapshot = self.market.minute(code)
                if cancel.is_set():
                    return
                source = "daily" if period == "daily" else snapshot.source
                key = f"{source}:{code}:{snapshot.date}"
                previous = self.gate.state.get(key)
                context = (allow_alerts, cooldown, {key: previous} if previous is not None else {},
                           {key} if key in self.gate.baselines else set(), china_now())
                try:
                    result = self.formula_workers.calculate(
                        daily_formula if period == "daily" else formula,
                        period, snapshot, tolerance, imports, enabled, context, cancel)
                except CancelledError:
                    return
                except Exception as error:
                    result = SignalResult(f"本次信号计算失败：{error}", support=math.nan, resistance=math.nan)
                    messages.put(("signal_error", generation, code, period, str(error)))
                kind = "daily" if period == "daily" else "snapshot"
                messages.put((kind, generation, code if period == "daily" else snapshot, result))
            except Exception as error:
                kind = "daily_error" if period == "daily" else "error"
                messages.put((kind, generation, code, str(error)))
            finally:
                messages.put(("done", generation, code))

        for period in periods:
            if period not in self.quote_pools:
                self.quote_pools[period] = ThreadPoolExecutor(
                    max_workers=default_quote_workers(), thread_name_prefix=f"{period}-quote")
        for code in codes:
            batch = self.pending_quotes.get(code)
            if batch:
                if batch.is_set():
                    batch.retry_manual = manual or bool(batch.retry_manual)
                continue
            # 分时和日线都完成后，这只股票才能参加下一轮。
            batch = self.pending_quotes[code] = QuoteBatch(len(periods), self.poll_cancel)
            for period in periods:
                self.quote_pools[period].submit(read_one, code, period, batch)

    def save_signal_state(self):
        self.state_save_timer = None
        if self.pending_history:
            self.state_save_timer = self.root.after(250, self.save_signal_state)
            return
        today = china_now().date()
        if today != self.last_state_prune:
            cutoff = (today - timedelta(days=7)).strftime("%Y%m%d")
            for key in list(self.gate.state):
                if key.rsplit(":", 1)[-1] < cutoff:
                    del self.gate.state[key]
                    self.gate.baselines.discard(key)
            self.last_state_prune = today
        if self.gate.state == self.saved_signal_state:
            return
        # Completed workers replace each stock's entry as a whole.
        snapshot = self.gate.state.copy()
        self.saved_signal_state = snapshot

        def saved(future):
            error = future.exception()
            if error is not None:
                self.messages.put(("state_error", None, snapshot, str(error)))

        self.history_writer.save_state(self.state_path, snapshot).add_done_callback(saved)

    def drain(self):
        if self.closing:
            return
        notifications = []
        alerts = []
        retries = {False: set(), True: set()}
        history_changed = False
        deadline = time.monotonic() + 0.006
        delay = 10
        try:
            for _ in range(32):
                if time.monotonic() >= deadline:
                    break
                message = self.messages.get_nowait()
                kind, generation = message[:2]
                if kind == "state_error":
                    if self.saved_signal_state is message[2]:
                        self.saved_signal_state = None
                    self.log("存储错误", "", "", message[3])
                    continue
                if kind == "done":
                    code = message[2]
                    batch = self.pending_quotes[code]
                    batch.remaining -= 1
                    if batch.remaining:
                        continue
                    del self.pending_quotes[code]
                    if batch.retry_manual is not None:
                        retries[batch.retry_manual].add(code)
                    if self.state_save_timer is None:
                        self.state_save_timer = self.root.after(250, self.save_signal_state)
                    continue
                if kind == "history_done":
                    self.pending_history -= 1
                    continue
                if kind == "invalid_alert":
                    self.log("信号错误", "", "", message[2])
                    continue
                if kind == "history_record":
                    self.render_record(message[2])
                    history_changed = True
                    continue
                if kind == "log_failed":
                    self.show_log_failure(*message[2])
                    continue
                if kind == "history_pruned":
                    self.remove_expired_rows(message[2])
                    continue
                if kind == "prune_error":
                    self.status_var.set(f"清理过期日志失败：{message[2]}")
                    continue
                if kind == "trace_error":
                    self.status_var.set(f"错误日志保存失败：{message[2]}")
                    continue
                if kind == "notify_alert":
                    event = message[2]
                    if self.alert_is_current(event, generation):
                        notifications.append(event)
                    continue
                item = message[2]
                code = item.code if kind == "snapshot" else item
                batch = self.pending_quotes.get(code)
                stock = self.stock_by_code.get(code)
                if (not stock or not stock.get("enabled", True) or (batch and batch.is_set())
                        or generation < max(self.session_since, self.stock_since.get(code, 0))):
                    continue
                if kind == "signal_error":
                    _, _, code, period, error = message
                    self.log("信号错误", code, "", f"{'日线' if period == 'daily' else '分时'}：{error}")
                    continue
                if kind == "daily_error":
                    _, _, code, error = message
                    previous = self.daily_status.get(code)
                    self.set_daily_status(code, "日线获取失败：" + error)
                    if previous != self.daily_status.get(code):
                        self.log("日线错误", code, "", error)
                    continue
                if kind == "error":
                    _, _, code, error = message
                    if self.stocks.exists(code):
                        self.snapshots.pop(code, None)
                        for field in ("price", "opening", "change", "support", "resistance", "time"):
                            self.stocks.set(code, field, "—")
                        self.stocks.set(code, "status", "获取失败：" + error)
                        self.stocks.set_quote_color(code, None, None)
                        self.stocks.set_sparkline(code)
                    self.log("行情错误", code, "", error)
                    continue
                _, _, item, result = message
                if self.running:
                    self.gate.state.update(result.state)
                    self.gate.baselines.update(result.baselines)
                    alerts.extend(result.events)
                if kind == "daily":
                    self.set_daily_status(item, result.status)
                    continue
                snapshot = item
                self.snapshots[snapshot.code] = (snapshot, result.support, result.resistance)
                self.render_snapshot(snapshot, result.support, result.resistance, signal_status=result.status)
                state = "数据正常" if is_fresh(snapshot) else "休市或数据未更新，不弹窗"
                self.status_var.set(f"检查于 {china_now():%H:%M:%S} · 公开分时 · 行情 {datetime_display(snapshot.quote_time)} · {state}")
        except queue.Empty:
            delay = 15 if self.pending_history else 150
        except Exception as error:
            self.log("运行错误", "", "", str(error))
            self.write_error()
        try:
            if alerts:
                self.store_alerts(alerts)
            if history_changed:
                self.trim_history()
            for manual, codes in retries.items():
                if codes:
                    self.poll(manual=manual, only=codes)
            self.dispatch_popups(notifications)
        except Exception as error:
            self.write_error()
            self.log("弹窗错误", "", "", str(error))
        finally:
            if not self.closing:
                self.drain_timer = self.root.after(delay, self.drain)

    def alert_is_current(self, event, generation):
        code, signal = event["code"], event["signal"]
        stock = self.stock_by_code.get(code)
        signal_tags = normalize_signal_tag_values(self.config["signal_tags"].get(signal), self.config["tags"])
        if signal in MULTI_TAG_SIGNALS and signal not in self.config["signal_tags"]:
            signal_tags = [DEFAULT_TAG, BOARD_TAG]
        return (self.running and stock and stock.get("enabled", True) and signal in self.config["signals"]
                and stock.get("tag", DEFAULT_TAG) in signal_tags
                and generation >= max(self.session_since, self.stock_since.get(code, 0), self.signal_since.get(signal, 0)))

    def store_alerts(self, events):
        labels = self.signal_labels()
        entries = []
        for event in events:
            try:
                entry = dict(category="提醒", code=event["code"], name=event["name"], signal=labels[event["signal"]],
                             detail=event["detail"], event=event)
                entries.append(entry)
                self.messages.put(("notify_alert", self.generation, event))
            except (TypeError, KeyError) as error:
                self.messages.put(("invalid_alert", self.generation, f"跳过无法保存的提醒：{error}"))
        if entries:
            self.queue_records(entries)

    def queue_records(self, entries):
        if self.history_store.memory:
            for entry in entries:
                try:
                    self.render_record(self.history_store.append(**entry))
                except (ValueError, TypeError, sqlite3.Error) as error:
                    self.show_log_failure(entry, str(error))
            self.trim_history()
            return
        self.pending_history += 1
        messages = self.messages

        def deliver(future):
            try:
                for kind, payload in future.result():
                    messages.put((kind, None, payload))
            except Exception as error:
                for entry in entries:
                    messages.put(("log_failed", None, (entry, str(error))))
            finally:
                messages.put(("history_done", None))

        self.history_writer.submit(entries).add_done_callback(deliver)

    def dispatch_popups(self, notifications):
        # ttk combobox dropdowns can hold a grab without a Python widget wrapper.
        pending = self.pending_popup_events
        pending.extend(notifications)
        if not self.root.tk.call("grab", "current", self.root._w):
            for popup in self.popups:
                if popup.state() == "withdrawn":
                    show_alert_window(popup)
            if self.busy and time.monotonic() - self.last_popup_time < .15:
                return
            if pending:
                batch = [pending.popleft() for _ in range(min(POPUP_BATCH_SIZE, len(pending)))]
                self.notify(batch)
                self.last_popup_time = time.monotonic()
        else:
            # 模态窗口持有 Tk 输入时，避免置顶提醒盖住它且无法点击。
            for popup in self.popups:
                if popup.state() != "withdrawn":
                    popup.withdraw()

    def render_snapshot(self, snapshot, support, resistance, *, signal_status=""):
        code = snapshot.code
        if not self.stocks.exists(code):
            return
        stock = self.stock_by_code[code]
        if not stock["name"] and snapshot.name != code[2:]:
            stock["name"] = snapshot.name
            if self.stock_names_save_timer is None:
                self.stock_names_save_timer = self.root.after(300, self.save_discovered_stock_names)
        status = "正常 · 已完成 " + snapshot.minute[:2] + ":" + snapshot.minute[2:]
        if snapshot.source_detail:
            status += " · " + snapshot.source_detail
        if not is_fresh(snapshot):
            status = "休市 / 行情延迟 · 不弹窗"
        if not stock.get("enabled", True):
            status = "该股票已暂停"
        if signal_status:
            status += " · " + signal_status
        change = snapshot.change_percent
        values = (stock.get("tag", DEFAULT_TAG), code, stock["name"] or snapshot.name, "",
                  "启用" if stock.get("enabled", True) else "暂停",
                  f"{snapshot.current:.3f}", f"{snapshot.opening:.3f}" if math.isfinite(snapshot.opening) else "—",
                  f"{change:+.2f}%" if math.isfinite(change) else "—",
                  f"{support:.3f}" if math.isfinite(support) else "—",
                  f"{resistance:.3f}" if math.isfinite(resistance) else "—",
                  datetime_display(snapshot.quote_time), status, self.daily_status.get(code, "等待日线刷新"))
        self.stocks.item(code, values=values)
        self.stocks.set_quote_color(code, snapshot.current, snapshot.previous)
        self.stocks.set_sparkline(code, snapshot)

    def set_daily_status(self, code, text):
        if self.daily_status.get(code) == text:
            return
        self.daily_status[code] = text
        if self.stocks.exists(code):
            self.stocks.set(code, "daily", text)

    def add_history_filter(self, label):
        if label in self.history_filter_vars:
            return
        index = len(self.history_filter_vars)
        variable = tk.BooleanVar(value=label not in self.config["history_hidden_types"])
        check = self.checkbox(self.history_filter_choices, self.display_signal(label), variable, self.apply_history_filter)
        check.configure(wraplength=max(24, self.history_filter_choices.winfo_width() // 6 - 40), justify="left")
        check.grid(row=index // 6, column=index % 6, sticky="w", padx=(0, 8), pady=2)
        self.history_filter_vars[label] = variable
        self.history_filter_checks[label] = check
        self.sync_select_all(self.history_all_var, self.history_filter_vars)

    def apply_history_filter(self):
        self.sync_select_all(self.history_all_var, self.history_filter_vars)
        self.config["history_hidden_types"] = [label for label, variable in self.history_filter_vars.items() if not variable.get()]
        self.persist()
        self.apply_history_stock_filter()

    def schedule_history_stock_filter(self, *_):
        if self.history_search_timer:
            self.root.after_cancel(self.history_search_timer)
        self.history_search_timer = self.root.after(200, self.apply_history_stock_filter)

    def clear_history_stock_filter(self):
        self.history_search_var.set("")
        self.apply_history_stock_filter()

    def apply_history_stock_filter(self):
        if self.history_search_timer:
            self.root.after_cancel(self.history_search_timer)
            self.history_search_timer = None
        self.history_stock_query = self.history_search_var.get().strip()
        self.history_stock_codes = self.stock_search.matching_codes(self.history_stock_query)
        self.history.delete(*self.history.get_children())
        self.history_times.clear()
        self.history_cursor, self.history_page_limit = None, 0
        self.load_more_history()

    def history_detail(self, record):
        detail = record["detail"]
        event = record.get("event") or {}
        key = event.get("signal", "")
        label = record["signal"]
        if key.startswith("import:") and self.display_signal(label, event) != label:
            # 兼容旧版把“信号名（公式文件）”写入详情的记录。
            return detail.replace(f"；公式文件：{label}", "")
        return detail

    def render_record(self, record, index=0):
        self.add_history_filter(record["signal"])
        if not self.history_filter_vars[record["signal"]].get():
            return
        if not self.history_store.matches_stock(record, self.history_stock_query, self.history_stock_codes):
            return
        identity = f"log-{record['id']}"
        if self.history.exists(identity):
            return
        self.history.insert("", index, iid=identity, values=(
            record["time"][:19].replace("T", " "), f"{record['code']} {record['name']}".strip(),
            self.display_signal(record["signal"], record.get("event")), self.history_detail(record)))
        self.history_times[identity] = record["stamp"]

    def load_more_history(self):
        types = [label for label, variable in self.history_filter_vars.items() if variable.get()]
        records = self.history_store.load(before=self.history_cursor, signal_types=types,
                                          stock_query=self.history_stock_query, stock_codes=self.history_stock_codes)
        self.history_page_limit += 500
        for record in records:
            self.render_record(record, "end")
        if records:
            self.history_cursor = (records[-1]["stamp"], records[-1]["id"])
        self.history_more.configure(state="normal" if len(records) == 500 else "disabled")

    def prune_history(self):
        messages = self.messages

        def finished(future):
            try:
                messages.put(("history_pruned", None, future.result()))
            except Exception as error:
                messages.put(("prune_error", None, str(error)))

        if self.history_store.memory:
            self.remove_expired_rows(self.history_store.prune())
        else:
            self.history_writer.prune().add_done_callback(finished)
        if not self.closing:
            self.history_timer = self.root.after(60_000, self.prune_history)

    def remove_expired_rows(self, cutoff):
        expired = [identity for identity, stamp in self.history_times.items() if stamp < cutoff]
        if expired:
            self.history.delete(*expired)
            for identity in expired:
                del self.history_times[identity]

    def trim_history(self):
        if len(self.history_times) <= self.history_page_limit:
            return
        children = self.history.get_children()
        if len(children) > self.history_page_limit:
            # 只限制已展开的界面行数，数据库仍保留完整三天记录，可继续翻页。
            trimmed = children[self.history_page_limit:]
            self.history.delete(*trimmed)
            for identity in trimmed:
                self.history_times.pop(identity, None)
            retained = [identity for identity in children[:self.history_page_limit] if identity in self.history_times]
            if retained:
                last = retained[-1]
                self.history_cursor = (self.history_times[last], int(last[4:]))
            self.history_more.configure(state="normal")

    def log(self, category, code, signal, detail, name="", *, event=None):
        self.queue_records([dict(category=category, code=code, signal=signal, detail=detail, name=name, event=event)])

    def show_log_failure(self, entry, error):
        self.status_var.set(f"日志保存失败：{error}")
        label = canonical_signal_label(entry["signal"] or entry["category"])
        self.add_history_filter(label)
        if self.history_filter_vars[label].get() and self.history_store.matches_stock(
                entry, self.history_stock_query, self.history_stock_codes):
            self.history.insert("", 0, values=(china_now().strftime("%Y-%m-%d %H:%M:%S"),
                f"{entry['code']} {entry['name']}".strip(), self.display_signal(label, entry.get("event")),
                f"{entry['detail']}（日志保存失败：{error}）"))

    def show_record(self, _=None):
        selected = self.history.selection()
        if selected:
            values = self.history.item(selected[0], "values")
            messagebox.showinfo("记录详情", "\n".join(values), parent=self.root)

    def test_popup(self):
        if not self.read_settings():
            return
        self.notify([{"code": "sh600000", "name": "弹窗测试（模拟）", "signal": "moneybag",
                      "change_percent": 1.25,
                      "detail": "这是模拟提醒，用于验证弹窗、提示音和语音播报，不是真实股票信号。"}])

    def speak_signal(self, text):
        if self.closing or not self.config["speech"]:
            return
        powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        volume = self.config["speech_volume"]
        rate = SPEECH_RATES[self.config["speech_speed"]]
        command = (f"$voice = New-Object -ComObject SAPI.SpVoice; "
                   f"$voice.Volume = {volume}; $voice.Rate = {rate}; "
                   "$voice.Speak($env:ASHAREWATCH_SPEECH, 0)")
        try:
            subprocess.run(
                [str(powershell), "-NoProfile", "-NonInteractive", "-Command", command],
                env={**os.environ, "ASHAREWATCH_SPEECH": text}, timeout=60,
                creationflags=subprocess.CREATE_NO_WINDOW,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
            )
        except (OSError, subprocess.SubprocessError):
            traceback.print_exc()

    def notification_stock_name(self, event):
        code = event["code"]
        placeholders = {code.lower(), code[-6:], "未知股票", ""}
        name = (event.get("name") or "").strip()
        if name.lower() not in placeholders:
            return name
        snapshot = self.snapshots.get(code)
        configured = next((stock["name"] for stock in self.config["stocks"] if stock["code"] == code), "")
        for name in (snapshot[0].name if snapshot else None, configured):
            name = (name or "").strip()
            if name.lower() not in placeholders:
                return name
        name = self.stock_search.name_for_code(code).strip()
        return name if name.lower() not in placeholders else code[-6:]

    def notify(self, events):
        rows = []
        labels = self.signal_labels()
        for event in events:
            try:
                name = self.notification_stock_name(event)
                change, tag = notification_change(event)
                detail = event["detail"]
                indicator_file = event.get("indicator", {}).get("indicator_file")
                if indicator_file:
                    detail = detail.replace(f"；指标：{indicator_file}", "", 1)
                rows.append((name, self.display_signal(labels[event["signal"]], event), change, tag, detail))
            except (KeyError, ValueError, TypeError, AttributeError) as error:
                self.log("信号错误", "", "", f"跳过无法显示的提醒：{error}")
        if not rows:
            return
        title = f"A 股盯盘 · {len(rows)} 条信号"
        lines = [f"{name} · {signal}  {change}\n{detail}"
                 for name, signal, change, _, detail in rows]
        if self.config["speech"] and os.name == "nt":
            speech = "。".join(f"{name}，{signal}" for name, signal, *_ in rows)
            self.speech_executor.submit(self.speak_signal, speech)
        if self.config["sound"] and os.name == "nt":
            import winsound
            try:
                winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
            except (OSError, RuntimeError) as error:
                self.log("提示音错误", "", "", str(error))
        if self.config["native"]:
            try:
                self.notifier.notify(title, "\n".join(lines))
            except OSError as error:
                self.log("系统通知", "", "", str(error))

        popup = tk.Toplevel(self.root)
        try:
            self.show_signal_popup(popup, title, rows, lines)
        except Exception:
            self.dismiss_popup(popup)
            raise

    def dismiss_popup(self, popup):
        timer = self.popup_timers.pop(popup, None)
        if timer is not None:
            self.root.after_cancel(timer)
        if popup in self.popups:
            self.popups.remove(popup)
        if popup.winfo_exists():
            popup.destroy()

    def show_signal_popup(self, popup, title, rows, lines):
        popup.withdraw()
        popup.title("A 股盯盘信号")

        def paint_titlebar(event):
            if event.widget is popup:
                kit.set_titlebar_dark(popup, self.config["ui_skin"] == "dark")

        popup.bind("<Map>", paint_titlebar, add="+")
        popup.attributes("-topmost", True)
        popup.configure(bg=colors.SURFACE, highlightbackground=colors.LINE, highlightthickness=1)
        popup.minsize(300, 150)
        tk.Frame(popup, bg=colors.PRIMARY, height=3).pack(fill="x")
        heading = tk.Label(popup, text=title, font=("Microsoft YaHei UI", 13, "bold"),
                           bg=colors.SURFACE, fg=colors.TEXT, anchor="w", padx=18, pady=14)
        heading.pack(fill="x")
        tk.Frame(popup, bg=colors.LINE, height=1).pack(fill="x", padx=18)
        summary = f"另有 {len(lines) - 5} 条，详见主窗口记录。" if len(lines) > 5 else ""
        sample = "\n\n".join(lines[:5] + ([summary] if summary else []))
        measurement = tk.Label(popup, text=sample, font=("Microsoft YaHei UI", 10),
                               wraplength=416, padx=16, pady=14)

        def dismiss():
            self.dismiss_popup(popup)

        button = primary_button(popup, "知道了", dismiss, width=100, height=34)
        button.pack(side="bottom", anchor="e", padx=16, pady=(0, 14))
        popup.protocol("WM_DELETE_WINDOW", dismiss)
        width = round(450 * 1.15)
        # Measure individual controls without flushing the entire main window's idle queue.
        height = round((heading.winfo_reqheight() + button.winfo_reqheight() + 20 +
                        measurement.winfo_reqheight()) * 1.15)
        measurement.destroy()
        saved = self.config.get("popup_size")
        if (isinstance(saved, dict) and type(saved.get("width")) is int and
                type(saved.get("height")) is int and saved["width"] >= 300 and saved["height"] >= 150):
            width, height = saved["width"], saved["height"]

        body = tk.Frame(popup, bg=colors.SURFACE)
        body.pack(fill="both", expand=True, padx=16, pady=(10, 8))
        scrollbar = ttk.Scrollbar(body, orient="vertical")
        content = tk.Text(body, wrap="word", background=colors.SURFACE, foreground=colors.REGULAR,
                          font=("Microsoft YaHei UI", 10), relief="flat", highlightthickness=0,
                          cursor="arrow", takefocus=False, yscrollcommand=scrollbar.set)
        scrollbar.configure(command=content.yview)
        scrollbar.pack(side="right", fill="y")
        content.pack(side="left", fill="both", expand=True)
        content.tag_configure("up", foreground=colors.DANGER)
        content.tag_configure("down", foreground=colors.SUCCESS)
        for name, signal, change, tag, detail in rows[:5]:
            content.insert("end", name, tag)
            content.insert("end", f" · {signal}  ")
            content.insert("end", change, tag)
            content.insert("end", f"\n{detail}\n\n")
        if summary:
            content.insert("end", summary)
        content.configure(state="disabled")
        # 每次弹窗都取当前工作区，拔掉选定的显示器后回到主显示器。
        left, top = 0, 0
        right, bottom = self.root.winfo_screenwidth(), self.root.winfo_screenheight() - 46
        monitors = display_monitors()
        monitor = next((item for item in monitors if item.device == self.config["popup_monitor"]), None)
        if monitor is None:
            monitor = next((item for item in monitors if item.primary), None)
        if monitor is not None:
            left, top, right, bottom = monitor.work_area
        width, height = min(width, right - left - 36), min(height, bottom - top - 36)
        position = self.config["popup_position"]
        x = left + 18 if position.startswith("左") else right - width - 18
        from_top = "上" in position
        # 总是从选中的角寻找第一个空位。
        while True:
            occupied = [(item.winfo_x(), item.winfo_y(), item.winfo_width(), item.winfo_height())
                        if item.winfo_viewable() else item._initial_bounds for item in self.popups]
            y = popup_y(x, width, height, top, bottom, occupied, from_top=from_top)
            if y is not None and len(self.popups) < 3:
                break
            self.dismiss_popup(self.popups[0])
        popup.positionfrom("program")
        geometry = f"{width}x{height}+{x}+{y}"
        popup._initial_bounds = (x, y, width, height)
        popup.geometry(geometry)
        self.popups.append(popup)
        self.popup_timers[popup] = self.root.after(self.config["duration"] * 1000, dismiss)
        show_alert_window(popup)
        # Windows can replace the requested position when mapping a new window.
        popup.geometry(geometry)
        last_size = (width, height)

        def remember_size(event):
            nonlocal last_size
            size = (event.width, event.height)
            if (event.widget != popup or popup.state() != "normal" or size == last_size
                    or event.width < 300 or event.height < 150):
                return
            last_size = size
            self.config["popup_size"] = {"width": event.width, "height": event.height}
            self.persist()

        popup.bind("<Configure>", remember_size)

    def open_data_dir(self):
        if os.name == "nt":
            os.startfile(self.data_dir)

    def write_error(self, detail=None):
        messages = self.messages
        def finished(future):
            if (error := future.exception()) is not None:
                messages.put(("trace_error", None, str(error)))

        text = f"\n{china_now().isoformat()}\n{detail or traceback.format_exc()}"
        self.history_writer.append_error(text).add_done_callback(finished)

    def hide_to_tray(self):
        if self.closing:
            return
        self.stocks.close_tag_dropdowns()
        self.signal_table.close_tag_dropdown()
        self.save_window_size()
        if os.name != "nt":
            self.root.iconify()
            return
        try:
            self.notifier.ensure_visible()
        except OSError as error:
            self.log("系统托盘", "", "", str(error))
            self.close()
            return
        self.root.withdraw()
        self.log("运行", "", "", "主窗口已隐藏到系统托盘，盯盘继续运行；右键托盘图标可退出")

    def show_window(self):
        if self.closing:
            return
        maximized = self.window_maximized
        self.root.deiconify()
        self.root.state("zoomed" if maximized and os.name == "nt" else "normal")
        self.root.lift()
        self.root.focus_force()

    def close(self):
        if self.closing:
            return
        if self.resize_check is not None:
            self.root.after_cancel(self.resize_check)
            self.resize_check = None
        if self.resize_redraw:
            self.resize_redraw.resume()
        self.save_window_size()
        self.radar.close()
        if self.history_search_timer:
            self.root.after_cancel(self.history_search_timer)
            self.history_search_timer = None
        self.history_search_var.trace_remove("write", self.history_search_trace)
        if self.stock_width_timer:
            self.root.after_cancel(self.stock_width_timer)
            self.stock_width_timer = None
        self.save_stock_widths()
        if self.stock_names_save_timer is not None:
            self.root.after_cancel(self.stock_names_save_timer)
            self.save_discovered_stock_names()
        self.cancel_auto_start()
        self.log("运行", "", "", "应用关闭，盯盘已停止")
        self.closing = True
        self.hide_stock_table()
        self.running = False
        self.poll_cancel.set()
        if self.timer:
            self.root.after_cancel(self.timer)
        if self.state_save_timer is not None:
            self.root.after_cancel(self.state_save_timer)
        self.root.after_cancel(self.drain_timer)
        self.root.after_cancel(self.history_timer)
        for timer in self.popup_timers.values():
            self.root.after_cancel(timer)
        for pool in self.quote_pools.values():
            pool.shutdown(wait=False, cancel_futures=True)
        self.market.close()
        self.formula_workers.close()
        self.history_writer.close()
        self.speech_executor.shutdown(wait=False, cancel_futures=True)
        self.notifier.dispose()
        try:
            atomic_json(self.state_path, self.gate.state)
        except OSError:
            pass
        self.history_store.close()
        if getattr(self.root, "_taskbar_identity", None):
            self.root._taskbar_identity.close()
        self.root.destroy()


def main():
    if len(sys.argv) > 1 and sys.argv[1] in ("--radar", "--radar-self-test"):
        from radar import main as radar_main
        raise SystemExit(radar_main(sys.argv[1:]))
    if len(sys.argv) == 3 and sys.argv[1] in ("--self-test", "--self-test-startup"):
        from runtime_check import run_self_test
        raise SystemExit(run_self_test(Path(sys.argv[2]), startup_only=sys.argv[1] == "--self-test-startup"))
    if os.name == "nt":
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("AShareWatch.Desktop")
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
        # 防止双击多次启动造成重复弹窗。
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        kernel.CreateMutexW.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        mutex = kernel.CreateMutexW(None, False, "Local\\AShareWatchDesktop")
        if not mutex:
            raise ctypes.WinError(ctypes.get_last_error())
        if ctypes.get_last_error() == 183:
            kernel.CloseHandle(mutex)
            ctypes.windll.user32.MessageBoxW(None, "盯盘工具已经启动，请双击系统托盘图标打开已有窗口。", "A 股盯盘", 64)
            return
    prepare_data_directory()
    from crash_log import install_crash_logging
    try:
        install_crash_logging(DATA_DIR / "crashes")
    except OSError:
        pass
    root = create_desktop_window()
    app = App(root)

    def callback_error(*args):
        app.write_error("".join(traceback.format_exception(*args)))
        sys.excepthook(*args)
        messagebox.showerror("运行错误", str(args[1]), parent=root)

    root.report_callback_exception = callback_error
    try:
        root.mainloop()
    finally:
        if os.name == "nt":
            kernel.CloseHandle(mutex)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        try:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            (DATA_DIR / "startup-error.log").write_text(traceback.format_exc(), encoding="utf-8")
        except OSError:
            pass
        if os.name == "nt":
            ctypes.windll.user32.MessageBoxW(None, f"启动失败：{error}\n数据目录：{DATA_DIR}", "A 股盯盘", 16)
        raise
