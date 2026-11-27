"""旧版本地文件的兼容读取工具；桌面应用不再使用或打包此模块。"""
from __future__ import annotations

import math
import os
import struct
from datetime import datetime, timedelta
from pathlib import Path

from engine import CHINA, Snapshot, china_now, fetch_snapshot, normalize_code
from tdx_cache import directory_info, read_cache_snapshot

SOURCES = {"public": "公开分时", "tdx": "通达信本地行情"}
MINUTE_RECORD = struct.Struct("<HHfffffII")
DAY_RECORD = struct.Struct("<IIIIIfII")


def vipdoc_directory(directory):
    if not str(directory).strip():
        raise ValueError("请选择通达信安装目录或 vipdoc 目录")
    path = Path(directory).expanduser()
    if (path / "vipdoc").is_dir():
        path = path / "vipdoc"
    if not path.is_dir() or not any((path / market).is_dir() for market in ("sh", "sz", "bj")):
        raise ValueError("该目录没有通达信 vipdoc 行情数据，请选择安装目录或 vipdoc 目录")
    return path


def detect_tdx_directory():
    candidates = []
    if os.environ.get("TDX_HOME"):
        candidates.append(Path(os.environ["TDX_HOME"]))
    for drive in ("C:/", "D:/"):
        for name in ("new_tdx", "tdx", "通达信", "TdxW"):
            candidates.append(Path(drive) / name)
        parent = Path(drive) / "XNG"
        if parent.is_dir():
            candidates.extend(sorted(parent.iterdir()))
    for candidate in candidates:
        try:
            vipdoc_directory(candidate)
            return str(candidate)
        except (ValueError, OSError):
            continue
    return ""


def read_records(path, layout):
    try:
        with path.open("rb") as file:
            raw = file.read(64_000_001)
    except FileNotFoundError:
        raise ValueError(f"本地行情文件不存在：{path}。请先在通达信下载并更新该股票的一分钟数据") from None
    if not raw:
        raise ValueError(f"本地行情文件为空：{path.name}")
    if len(raw) > 64_000_000 or len(raw) % layout.size:
        raise ValueError(f"{path.name} 文件不完整或格式不支持，请等待通达信完成写入后刷新")
    return layout.iter_unpack(raw)


def previous_close(vipdoc, code, date, minute_rows):
    path = vipdoc / code[:2] / "lday" / f"{code}.day"
    candidates = {int(row[0].strftime("%Y%m%d")): row[4] for row in minute_rows
                  if row[0].strftime("%Y%m%d") < date}
    if path.exists():
        for day, _, _, _, close, _, _, _ in read_records(path, DAY_RECORD):
            if day < int(date):
                # 不按本机今天取昨收，而是取分钟文件所属交易日的前一交易日。
                datetime.strptime(str(day), "%Y%m%d")
                if close > 0:
                    candidates[day] = close / 100
    if candidates:
        return candidates[max(candidates)]
    raise ValueError("本地文件缺少前一交易日收盘价，请补充该股票日线或前一交易日的一分钟数据")


def read_lc1_snapshot(code, directory, name="", now=None):
    code = normalize_code(code)
    vipdoc = vipdoc_directory(directory)
    path = vipdoc / code[:2] / "minline" / f"{code}.lc1"
    now = now or china_now()
    rows, last_timestamp = [], None
    for date_value, minute, opening, high, low, close, amount, shares, _ in read_records(path, MINUTE_RECORD):
        year = date_value // 2048 + 2004
        month, day = divmod(date_value % 2048, 100)
        try:
            timestamp = datetime(year, month, day, minute // 60, minute % 60, tzinfo=CHINA)
        except ValueError:
            raise ValueError(f"{path.name} 的日期或分钟格式不支持") from None
        if last_timestamp and timestamp < last_timestamp:
            raise ValueError(f"{path.name} 分钟记录时间倒序，不能用于盯盘")
        last_timestamp = timestamp
        if not (571 <= minute <= 690 or 781 <= minute <= 900):
            continue
        if not all(math.isfinite(x) for x in (opening, high, low, close, amount)):
            raise ValueError(f"{path.name} 包含无效价格或成交额")
        if min(opening, high, low, close) <= 0 or not low <= min(opening, close) <= max(opening, close) <= high or amount < 0:
            raise ValueError(f"{path.name} 价格、最高最低价或成交额异常")
        # lc1 时间为该分钟结束时间，时间未到的记录不可用于信号计算。
        if timestamp > now:
            continue
        row = (timestamp, opening, high, low, close, amount, shares)
        if rows and timestamp == rows[-1][0]:
            rows[-1] = row
        else:
            rows.append(row)
    if not rows:
        raise ValueError("本地文件没有已完成的一分钟行情，等待更新")
    date = rows[-1][0].strftime("%Y%m%d")
    day_rows = [row for row in rows if row[0].strftime("%Y%m%d") == date]
    previous = previous_close(vipdoc, code, date, rows)
    closes, volumes, averages, minutes = [], [], [], []
    total_amount, total_shares = 0.0, 0
    for timestamp, _, _, _, close, amount, shares in day_rows:
        total_amount += amount
        total_shares += shares
        closes.append(close)
        volumes.append(shares / 100)  # lc1 是股；统一为公式使用的“手”。
        averages.append(total_amount / total_shares if total_shares else close)
        # 与公开分时统一使用分钟起始时间，使提醒时间与去重语义一致。
        minutes.append((timestamp - timedelta(minutes=1)).strftime("%H%M"))
    timestamp = day_rows[-1][0]
    return Snapshot(code, name or code[2:], date, minutes[-1], closes, volumes, averages,
                    previous, max(row[2] for row in day_rows), min(row[3] for row in day_rows),
                    timestamp.strftime("%Y%m%d%H%M%S"), minutes, closes[-1], "tdx", "一分钟文件 .lc1")


def read_tdx_snapshot(code, directory, name="", now=None):
    code = normalize_code(code)
    vipdoc = vipdoc_directory(directory)
    now = now or china_now()
    candidates, errors = [], []
    cache_date = None
    try:
        cache_date = directory_info(vipdoc, code)[0].strftime("%Y%m%d")
        if cache_date < (now - timedelta(days=7)).strftime("%Y%m%d"):
            raise ValueError(f"通达信分时缓存交易日 {cache_date} 已过期")
        snapshot = read_cache_snapshot(vipdoc, code,
                                       lambda date: previous_close(vipdoc, code, date, []), name, now)
        candidates.append(snapshot)
    except (OSError, ValueError) as error:
        errors.append(str(error))
    try:
        snapshot = read_lc1_snapshot(code, directory, name, now)
        minimum_date = max(cache_date or "", (now - timedelta(days=7)).strftime("%Y%m%d"))
        if snapshot.date < minimum_date:
            errors.append(f"一分钟文件仅更新到 {snapshot.date[:4]}-{snapshot.date[4:6]}-{snapshot.date[6:]}，不能用于当前盯盘")
        else:
            candidates.append(snapshot)
    except (OSError, ValueError) as error:
        errors.append(str(error))
    if not candidates:
        details = "；".join(error for error in errors if error)
        raise ValueError("没有近期本地行情。请在通达信打开该股票分时图并刷新，或切换公开分时。" + details)
    # 两种文件的分钟标签不同，按已完成分钟的结束时刻比较，不能只比较文件修改时间。
    return max(candidates, key=lambda snapshot: (
        snapshot.quote_time if ".lc1" in snapshot.source_detail else snapshot.date + snapshot.minute + "00",
        ".lc1" in snapshot.source_detail))


def get_snapshot(code, source="public", directory="", name=""):
    if source == "public":
        return fetch_snapshot(code)
    if source == "tdx":
        return read_tdx_snapshot(code, directory, name)
    raise ValueError("请选择公开分时或通达信本地行情")


def read_daily_snapshot(code, directory, name="", now=None):
    from daily import DailyBar, DailySnapshot, validate_bars
    code = normalize_code(code)
    now = now or china_now()
    path = vipdoc_directory(directory) / code[:2] / "lday" / f"{code}.day"
    if not path.is_file():
        raise ValueError(f"缺少 {path.name}，请在通达信下载并更新日线历史")
    stamp = path.stat().st_mtime_ns
    bars = []
    for day, opening, high, low, close, _, shares, _ in read_records(path, DAY_RECORD):
        if str(day) > now.strftime("%Y%m%d"):
            raise ValueError(f"{path.name} 存在未来日期，不能用于日线盯盘")
        bars.append(DailyBar(str(day), opening / 100, high / 100, low / 100, close / 100, shares / 100))
    if path.stat().st_mtime_ns != stamp:
        raise ValueError("日线文件正在写入，等待下一次刷新")
    validate_bars(bars)
    written = datetime.fromtimestamp(stamp / 1e9, CHINA)
    if written > now + timedelta(seconds=60):
        raise ValueError("日线文件修改时间在未来，请检查系统时间")
    # 旧日线即使刚被复制也仍使用旧交易日；绝不拼接 TFZ 分钟收盘价估算日内 H/L。
    timestamp = min(written, now).strftime("%Y%m%d%H%M%S")
    return DailySnapshot(code, name or code[2:], bars, timestamp, "tdx", "通达信日线 .day（不复权）")
