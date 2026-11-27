"""百度财经官网公开分时入口；只使用网站返回的价量和真实均价。"""
from __future__ import annotations

import http.client
import math
import threading
import time
import urllib.error
from datetime import datetime, timedelta
from urllib.parse import urlencode

from engine import CHINA, Snapshot, china_now, is_fresh, normalize_code, optional_price
from market_http import read_json


def read_baidu_json(url):
    return read_json(url, headers={"Referer": "https://finance.baidu.com/",
        "Origin": "https://finance.baidu.com", "Accept": "application/vnd.finance-web.v1+json"})


def finite(value):
    if isinstance(value, bool):
        raise ValueError("百度行情数值不能是布尔值")
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("百度行情含非有限数值")
    return value


def minute_result(payload):
    if not isinstance(payload, dict) or str(payload.get("ResultCode")) != "0" or not isinstance(payload.get("Result"), list):
        raise ValueError("百度财经返回失败或要求访问验证")
    for card in payload["Result"]:
        if not isinstance(card, dict):
            continue
        data = card.get("DisplayData", {}).get("resultData", {}).get("tplData", {})
        if data.get("cardName") == "quotation_minute_ab" and isinstance(data.get("result"), dict):
            return data["result"]
    raise ValueError("百度财经没有返回股票分时数据")


def parse_baidu_snapshot(code, payload, now=None):
    now = now or china_now()
    data = minute_result(payload)
    basic = data.get("basicinfos", {})
    exchange = "SH" if code.startswith("sh") else "SZ"
    if str(basic.get("code")) != code[2:] or basic.get("exchange") != exchange:
        raise ValueError("百度行情股票代码或交易所不匹配")
    # cur.time/realUpdateTime 是图表对齐后的分钟边界，update.time 才是实际报价时刻。
    quoted = datetime.fromtimestamp(finite(data.get("update", {}).get("time")), CHINA)
    if quoted > now + timedelta(seconds=60):
        raise ValueError("百度报价时间在未来，请检查系统时间")
    date, quote_time = quoted.strftime("%Y%m%d"), quoted.strftime("%Y%m%d%H%M%S")
    origin = data.get("pankouinfos", {}).get("origin_pankou", {})
    previous, high, low = (finite(origin.get(key)) for key in ("preClose", "high", "low"))
    current = finite(data.get("cur", {}).get("price"))
    if min(previous, high, low, current) <= 0 or not low <= current <= high:
        raise ValueError("百度昨收、最高最低或现价无效")
    market = data.get("newMarketData", {})
    keys, groups = market.get("keys"), market.get("marketData")
    required = {"timestamp", "price", "volume"}
    if (not isinstance(keys, list) or not required.issubset(keys) or len(keys) != len(set(keys))
            or not isinstance(groups, list)):
        raise ValueError("百度分时字段或数据格式变化")
    minutes, closes, volumes, averages = [], [], [], []
    last = None
    for group in groups:
        group_date = datetime.strptime(group["date"], "%Y-%m-%d").strftime("%Y%m%d")
        if group_date != date:
            continue
        rows = group.get("p")
        if not isinstance(rows, str):
            raise ValueError("百度分时记录格式变化")
        for raw in rows.split(";"):
            if not raw:
                continue
            fields = raw.split(",")
            if len(fields) != len(keys):
                raise ValueError("百度分时记录字段不完整")
            row = dict(zip(keys, fields))
            stamp = datetime.fromtimestamp(finite(row["timestamp"]), CHINA)
            if stamp.strftime("%Y%m%d") != group_date or (last is not None and stamp <= last):
                raise ValueError("百度分时日期不一致、重复或乱序")
            last = stamp
            minute = stamp.strftime("%H%M")
            if not ("0930" <= minute <= "1130" or "1301" <= minute <= "1500"):
                continue
            boundary = min(quoted, now).replace(second=0, microsecond=0)
            if stamp > boundary or (minute == "1500" and quote_time[8:12] <= "1500"):
                continue
            price, shares = finite(row["price"]), finite(row["volume"])
            if price <= 0 or shares < 0 or not low * 0.98 <= price <= high * 1.02:
                raise ValueError("百度分时价格或成交量异常")
            average = math.nan
            # avgPrice 是数据源的累计成交均价；缺失时不使用价格或估算成交额代替。
            if row.get("avgPrice") not in (None, "", "--"):
                average = finite(row["avgPrice"])
                if average <= 0 or not low * 0.98 <= average <= high * 1.02:
                    raise ValueError("百度真实分时均价异常")
            minutes.append(minute)
            closes.append(price)
            volumes.append(shares / 100)  # 百度普通 A 股及科创板原始成交量均为股。
            averages.append(average)
    if not minutes or not any(volumes):
        raise ValueError("百度暂无同日报价对应的已完成成交分钟")
    detail = "百度财经分时 · finance.baidu.com"
    if not math.isfinite(averages[-1]):
        detail += " · 最新均价缺失，分时低吸信号暂停"
    snapshot = Snapshot(code, basic.get("name") or code[2:], date, minutes[-1], closes, volumes,
                        averages, previous, high, low, quote_time, minutes, current, source_detail=detail,
                        opening=optional_price(origin.get("open")))
    if (now.weekday() < 5 and ("0931" <= now.strftime("%H%M") <= "1132"
            or "1301" <= now.strftime("%H%M") <= "1503") and not is_fresh(snapshot, now)):
        raise ValueError("百度分时行情已过期，不使用旧报价作为实时行情")
    return snapshot


class BaiduMarket:
    def __init__(self, transport=read_baidu_json, clock=time.monotonic):
        self.transport, self.clock = transport, clock
        self.failures = {}
        self.lock = threading.Lock()

    def fetch(self, value):
        code = normalize_code(value)
        if code.startswith("bj"):
            raise ValueError("百度分时备用源暂不支持北交所股票")
        with self.lock:
            until, reason = self.failures.get(code, (0, ""))
        if until > self.clock():
            raise ValueError(f"百度财经冷却 {int(until - self.clock()) + 1} 秒（{reason}）")
        params = {"resource_id": 5353, "all": 1, "pointType": "string", "group": "quotation_minute_ab",
                  "market_type": "ab", "newFormat": 1, "new_Format": 1, "finClientType": "pc",
                  "code": code[2:], "query": code[2:], "financeType": "stock"}
        try:
            snapshot = parse_baidu_snapshot(code, self.transport("https://finance.baidu.com/opendata?" + urlencode(params)))
        except (ValueError, KeyError, TypeError, AttributeError, IndexError, OverflowError, OSError, http.client.HTTPException) as error:
            cooldown = 30 if isinstance(error, (OSError, http.client.HTTPException)) else 15
            if isinstance(error, urllib.error.HTTPError):
                cooldown = 120
                retry = error.headers.get("Retry-After", "") if error.headers else ""
                if error.code == 429 and retry.isdigit():
                    cooldown = max(cooldown, min(int(retry), 3600))
            reason = str(error)[:180] or type(error).__name__
            with self.lock:
                self.failures[code] = (self.clock() + cooldown, reason)
            raise ValueError(f"百度财经暂不可用：{reason}") from error
        with self.lock:
            self.failures.pop(code, None)
        return snapshot


BAIDU_MARKET = BaiduMarket()
