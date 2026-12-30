"""腾讯、百度自动切换的沪深分时和真实均价。"""
from __future__ import annotations

import math
import re
import threading
import time
from datetime import datetime, timedelta

from engine import CHINA, Snapshot, china_now, is_fresh, normalize_code, optional_price
from market_http import GATEWAY
from baidu_market import BAIDU_MARKET


def number(value):
    if isinstance(value, bool):
        raise ValueError("行情数值不能是布尔值")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("行情含非有限数值")
    return result


def stock_item(code, payload):
    if payload.get("code") != 0:
        raise ValueError(f"行情接口返回失败：{payload.get('msg', '未知错误')}")
    data = payload.get("data")
    item = data.get(code) if isinstance(data, dict) else None
    if not isinstance(item, dict) or not isinstance(item.get("qt"), dict):
        raise ValueError("行情缺少股票数据")
    quote = item["qt"].get(code, [])
    if not isinstance(quote, list) or len(quote) < 35 or str(quote[2]) != code[2:]:
        raise ValueError("报价代码不匹配或缺少行情字段")
    timestamp = str(quote[30])
    if not re.fullmatch(r"[0-9]{14}", timestamp):
        raise ValueError("报价时间格式错误")
    datetime.strptime(timestamp, "%Y%m%d%H%M%S")
    return item, quote, timestamp


def parse_kline_snapshot(code, payload, now=None):
    """m1 标签是结束时刻；只保留报价日期、已经结束的交易分钟。"""
    now = now or china_now()
    item, quote, timestamp = stock_item(code, payload)
    quote_stamp = datetime.strptime(timestamp, "%Y%m%d%H%M%S").replace(tzinfo=CHINA)
    if quote_stamp > now + timedelta(seconds=60):
        raise ValueError("报价时间在未来，请检查系统时间")
    rows = item.get("m1")
    if not isinstance(rows, list) or not rows:
        raise ValueError("无 1 分钟 K 线，代码可能不存在、停牌或暂不支持")
    minutes, closes, volumes = [], [], []
    opens, highs, lows = [], [], []
    last = ""
    for row in rows:
        if not isinstance(row, list) or len(row) < 6 or not re.fullmatch(r"[0-9]{12}", str(row[0])):
            raise ValueError("1 分钟 K 线格式变化")
        stamp = str(row[0])
        datetime.strptime(stamp, "%Y%m%d%H%M")
        if stamp <= last:
            raise ValueError("1 分钟 K 线日期重复或乱序")
        last = stamp
        if stamp[:8] != timestamp[:8]:
            continue
        minute = stamp[8:]
        if not ("0930" <= minute <= "1130" or "1301" <= minute <= "1500"):
            continue
        # 最新一根往往标为下一分钟，仍在更新；收盘分钟也等进入 15:01 后确认。
        boundary = min(timestamp[:12], now.strftime("%Y%m%d%H%M"))
        if stamp > boundary or (minute == "1500" and timestamp[8:12] <= "1500"):
            continue
        opening, close, high, low, volume = map(number, row[1:6])
        if (min(opening, close, high, low) <= 0 or volume < 0
                or not low <= min(opening, close) <= max(opening, close) <= high):
            raise ValueError("1 分钟开高低收或成交量异常")
        # 腾讯科创板为股，其他 A 股为手；公式统一使用手。
        volumes.append(volume / 100 if code[2:].startswith(("688", "689")) else volume)
        closes.append(close)
        opens.append(opening)
        highs.append(high)
        lows.append(low)
        minutes.append(minute)
    if not minutes:
        raise ValueError("报价与分钟交易日不同，或暂无已完成分钟，请在 09:31 后重试")
    previous, high, low, current = (number(quote[i]) for i in (4, 33, 34, 3))
    if min(previous, high, low, current) <= 0 or not low <= current <= high:
        raise ValueError("昨收、最高、最低或现价无效，可能停牌")
    if not any(volumes):
        raise ValueError("当日没有真实成交，不计算实时信号")
    # m1 的第八列是换手率基点，不能冒充成交额。均价另从真实累计量额补齐。
    def order_volume(start):
        values = []
        for index in range(start, start + 10, 2):
            try:
                value = number(quote[index])
            except (IndexError, TypeError, ValueError):
                continue
            if value >= 0:
                values.append(value)
        return math.fsum(values) if values else math.nan

    def limit_order_volume(price_start, volume_start, target):
        tolerance = max(.02, target * .002)
        for price_index, volume_index in zip(range(price_start, price_start + 10, 2),
                                             range(volume_start, volume_start + 10, 2)):
            try:
                level, volume = number(quote[price_index]), number(quote[volume_index])
            except (IndexError, TypeError, ValueError):
                continue
            if volume >= 0 and abs(level - target) <= tolerance:
                return volume
        return math.nan

    return Snapshot(code, str(quote[1]), timestamp[:8], minutes[-1], closes, volumes,
                    [math.nan] * len(minutes), previous, high, low, timestamp, minutes, current,
                    source_detail="腾讯 1 分钟 K 线", opening=optional_price(quote[5]),
                    opens=opens, highs=highs, lows=lows,
                    bid_volume=order_volume(10), ask_volume=order_volume(20),
                    limit_bid_volume=limit_order_volume(9, 10, previous * 1.1),
                    limit_ask_volume=limit_order_volume(19, 20, previous * .9))


def parse_averages(code, payload, date):
    item, quote, timestamp = stock_item(code, payload)
    data = item.get("data", {})
    if not isinstance(data, dict):
        raise ValueError("分时均价格式变化")
    if data.get("date") != date or timestamp[:8] != date:
        raise ValueError("均价与分钟交易日不同")
    rows = data.get("data")
    if not isinstance(rows, list) or not rows:
        raise ValueError("真实分时均价为空")
    result, previous_minute, last_volume, last_amount = {}, "", 0.0, 0.0
    for row in rows:
        fields = row.split() if isinstance(row, str) else []
        if len(fields) < 4 or not re.fullmatch(r"[0-9]{4}", fields[0]):
            raise ValueError("分时均价格式变化")
        minute = fields[0]
        datetime.strptime(minute, "%H%M")
        if minute <= previous_minute:
            raise ValueError("分时均价分钟重复或乱序")
        previous_minute = minute
        if not ("0930" <= minute <= "1130" or "1300" <= minute <= "1500"):
            continue
        price, volume, amount = map(number, fields[1:4])
        if price <= 0 or volume < last_volume or amount < last_amount:
            raise ValueError("分时累计成交量额异常")
        # 分时累计量同样是科创板为股、其他 A 股为手；成交额是元。
        shares = volume if code[2:].startswith(("688", "689")) else volume * 100
        average = amount / shares if shares > 0 else math.nan
        if volume > 0 and (not math.isfinite(average) or average <= 0):
            raise ValueError("分时均价无效")
        if volume > 0 and not number(quote[34]) * 0.98 <= average <= number(quote[33]) * 1.02:
            raise ValueError("均价超出当日价格范围，成交量额单位可能变化")
        if minute <= timestamp[8:12]:
            result[minute] = average
        last_volume, last_amount = volume, amount
    if not result:
        raise ValueError("没有有效的真实分时均价")
    return result


class PublicMarket:
    def __init__(self, gateway=GATEWAY, clock=time.monotonic, baidu=BAIDU_MARKET):
        self.gateway, self.clock = gateway, clock
        self.baidu = baidu
        self.averages = {}
        self.lock = threading.Lock()

    def fetch(self, value):
        code = normalize_code(value)
        if code.startswith("bj"):
            raise ValueError("此公开分时方案暂不支持北交所股票")
        try:
            snapshot, domain = self.gateway.fetch(
                f"/appstock/app/kline/mkline?param={code},m1,,320",
                lambda payload: parse_kline_snapshot(code, payload))
            now = china_now()
            if (now.weekday() < 5 and ("0931" <= now.strftime("%H%M") <= "1132"
                    or "1301" <= now.strftime("%H%M") <= "1503") and not is_fresh(snapshot, now)):
                raise ValueError("腾讯分时行情已过期，尝试百度财经")
        except ValueError as primary_error:
            try:
                return self.baidu.fetch(code)
            except ValueError as fallback_error:
                raise ValueError(f"公开分时各数据源均不可用；{primary_error}；{fallback_error}") from primary_error
        key = (code, snapshot.date)
        with self.lock:
            averages, retry_at = self.averages.get(key, ({}, 0))
        if snapshot.minute not in averages and self.clock() >= retry_at:
            try:
                averages, _ = self.gateway.fetch(
                    f"/appstock/app/minute/query?code={code}",
                    lambda payload: parse_averages(code, payload, snapshot.date), kind="average")
                # 补充接口可能更快，尤其 15:00 集合竞价尚未确认时；只缓存已确认的 K 线。
                completed = set(snapshot.minutes)
                averages = {minute: value for minute, value in averages.items() if minute in completed}
                retry_at = self.clock() + 3
            except ValueError:
                # 缺真实均价时仍提供价量；禁止用换手率或估算成交额生成“分时低吸”信号。
                retry_at = self.clock() + 15
            with self.lock:
                self.averages = {k: v for k, v in self.averages.items() if k[1] == snapshot.date}
                self.averages[key] = (averages, retry_at)
        snapshot.averages = [averages.get(minute, math.nan) for minute in snapshot.minutes]
        snapshot.source_detail += f" · {domain}"
        if not math.isfinite(snapshot.averages[-1]):
            snapshot.source_detail += " · 最新均价缺失，分时低吸信号暂停"
        return snapshot


PUBLIC_MARKET = PublicMarket()
